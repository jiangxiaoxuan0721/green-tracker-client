"""采集后的本地结果，以及按图片 ID 重试上报。"""

import hashlib
import logging
import os
import threading
from typing import TYPE_CHECKING

from api.cloud_state import get_cloud_state
from api.upload_inference import upload_inference
from storage import paths

from .downloader import CHUNK_SIZE
from .engine import NoActiveModelError, get_engine, utc_now
from .manifest import read_json, write_json
from .model_ref import format_key

if TYPE_CHECKING:
    from device.models.records import LocalFileRecord

logger = logging.getLogger(__name__)
_PAYLOAD_FIELDS = ("image", "model", "result", "metrics", "alert", "inferred_at")
_RESULT_FIELDS = ("label", "label_zh", "confidence", "top3")
_METRIC_FIELDS = ("preprocess_ms", "inference_ms", "peak_rss_mb")
MANUAL_MODEL = {"arch": "manual", "precision": "manual"}
_locks = tuple(threading.Lock() for _ in range(64))


def _lock(path: str):
    return _locks[hash(os.path.normcase(path)) % len(_locks)]


def _read(path: str, image: str) -> dict:
    try:
        result = read_json(path)
    except FileNotFoundError:
        return {}
    if result.get("image") != image:
        raise ValueError(f"推理结果文件名冲突: {image} / {result.get('image')}")
    return result


def _image_digest(image_path: str) -> str:
    digest = hashlib.sha256()
    with open(image_path, "rb") as stream:
        for chunk in iter(lambda: stream.read(CHUNK_SIZE), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _submit(path: str, saved: dict, raw_data_id: str) -> bool:
    if saved.get("raw_data_id") != raw_data_id:
        saved["raw_data_id"] = raw_data_id
        saved.pop("reported_at", None)
        saved.pop("report_error", None)
        write_json(path, saved)
    if saved.get("reported_at"):
        return True
    try:
        if not get_cloud_state().can_upload():
            raise RuntimeError("云端未向本设备开放数据上传能力")
        upload_inference(raw_data_id, {key: saved[key] for key in _PAYLOAD_FIELDS if key in saved})
    except Exception as exc:
        logger.warning("推理结果上报失败 %s: %s", saved["image"], exc)
        saved["report_error"] = str(exc)
        write_json(path, saved)
        return False
    saved["reported_at"] = utc_now()
    saved.pop("report_error", None)
    write_json(path, saved)
    return True


def _run_inference(session_id: str, image_path: str, model_key, raw_data_id: str | None,
                  *, reuse_existing: bool = True) -> dict | None:
    engine = get_engine()
    if engine.active is None:
        return None
    image = os.path.basename(image_path)
    path = paths.inference_json(session_id, image)
    try:
        with _lock(path):
            saved = _read(path, image)
            digest = _image_digest(image_path)
            # 内容变化（digest 不同）时旧 raw_data_id 属于旧内容，不沿用（与原 infer_and_report 语义一致）。
            if raw_data_id is None and saved.get("image_sha256") in (None, digest):
                raw_data_id = saved.get("raw_data_id")
            if reuse_existing and saved.get("image_sha256") == digest and "result" in saved:
                # 采集/上传自动流程：同内容图片已有标注（含手动）→ 复用并按需补报。
                # 显式标注动作（reuse_existing=False）不进此分支，总是重跑覆盖。
                if raw_data_id:
                    _submit(path, saved, raw_data_id)
                return saved
            if model_key is None:
                result, model, alert, at = engine.predict_with_context(image_path)
                algorithm_id = (engine.active or {}).get("algorithm_id", "")
            else:
                result, model, alert, at = engine.predict_context_with_model(model_key, image_path)
                algorithm_id = model_key[0]
            model_key_name = format_key((algorithm_id, model["arch"], model["precision"]))
            saved = {
                "image": image, "model": model,
                "result": {key: result[key] for key in _RESULT_FIELDS},
                "metrics": {key: result[key] for key in _METRIC_FIELDS},
                "alert": alert, "inferred_at": at, "image_sha256": digest,
                "source": "algorithm",
                "model_key": model_key_name,
                "algorithm_id": algorithm_id or None,
            }
            if raw_data_id:
                saved["raw_data_id"] = raw_data_id
            write_json(path, saved)
            if alert["triggered"]:
                logger.warning("本地告警 %s: %s (%.1f%%)", image, result["label_zh"],
                               result["confidence"] * 100)
            if raw_data_id:
                _submit(path, saved, raw_data_id)
            return saved
    except NoActiveModelError:
        return None
    except Exception:
        logger.exception("图像边缘推理失败: %s", image)
        return None


def infer_and_report(session_id: str, record: "LocalFileRecord", model_key=None) -> dict | None:
    return _run_inference(session_id, record.local_path, model_key, record.server_data_id)


def save_algorithm_annotation(session_id: str, image_path: str,
                              model_key: tuple[str, str] | None = None) -> dict | None:
    """显式算法标注：**总是重新推理并覆盖已有标注**（含手动标注）。

    已绑定 raw_data_id 的图片覆盖后立即重新上报。「同内容复用旧结果」
    只属于采集/上传自动流程（infer_and_report / report_image），显式
    重标（批量标注、用此算法标注）必须真正重跑——换模型重标才有意义。
    """
    return _run_inference(session_id, image_path, model_key, None, reuse_existing=False)


def save_manual_annotation(session_id: str, image_path: str, label: str,
                           label_zh: str | None = None, confidence: float = 1.0) -> dict:
    """写入手动标注（覆盖已有算法标注）；已绑定服务器 ID 时立即重新上报。"""
    if not label or not str(label).strip():
        raise ValueError("手动标注内容不能为空")
    label = str(label).strip()
    image = os.path.basename(image_path)
    path = paths.inference_json(session_id, image)
    digest = _image_digest(image_path)
    with _lock(path):
        saved = _read(path, image)
        raw_data_id = saved.get("raw_data_id")
        saved = {
            "image": image, "model": MANUAL_MODEL,
            "result": {"label": label, "label_zh": label_zh or label,
                       "confidence": float(confidence), "top3": None},
            "source": "manual", "model_key": None,
            "inferred_at": utc_now(), "image_sha256": digest,
        }
        if raw_data_id:
            saved["raw_data_id"] = raw_data_id
        saved.pop("reported_at", None)
        saved.pop("report_error", None)
        write_json(path, saved)
        if raw_data_id:
            _submit(path, saved, raw_data_id)
        return saved


def read_annotation(session_id: str, image: str) -> dict | None:
    """读取统一标注 JSON（只读，供 UI 展示）；文件不存在返回 None。"""
    try:
        return read_json(paths.inference_json(session_id, image))
    except FileNotFoundError:
        return None


def annotation_state(session_id: str, image: str) -> str:
    """统一标注状态：missing=未标注 local=本地已标注 pending=待上报 reported=已上报 failed=上报失败。"""
    try:
        saved = read_json(paths.inference_json(session_id, image))
    except FileNotFoundError:
        return "missing"
    if "result" not in saved:
        return "missing"
    if not saved.get("raw_data_id"):
        return "local"
    if saved.get("report_error"):
        return "failed"
    return "reported" if saved.get("reported_at") else "pending"


def report_image(session_id: str, image: str, raw_data_id: str | None = None) -> bool | None:
    """在图片上传后绑定服务器 ID，或重试已有 ID 的结果。"""
    path = paths.inference_json(session_id, image)
    try:
        with _lock(path):
            saved = _read(path, image)
            if not saved:
                if raw_data_id and get_engine().active is not None:
                    # 图片上传可能先于同一张图的采集回调完成。
                    write_json(path, {"image": image, "raw_data_id": raw_data_id})
                return None
            if "result" not in saved:
                if raw_data_id and saved.get("raw_data_id") != raw_data_id:
                    write_json(path, {**saved, "raw_data_id": raw_data_id})
                return None
            target = raw_data_id or saved.get("raw_data_id")
            if not target:
                saved["report_error"] = "图片上传响应缺少 data_id"
                logger.warning("%s: %s", image, saved["report_error"])
                write_json(path, saved)
                return False
            return _submit(path, saved, target)
    except Exception:
        logger.exception("保存或上报推理结果失败: %s", image)
        return False


def pending_reports(session_id: str) -> list[str]:
    try:
        with os.scandir(paths.inference_dir(session_id)) as entries:
            pending = []
            for entry in entries:
                if not entry.name.endswith(".json") or not entry.is_file():
                    continue
                try:
                    saved = read_json(entry.path)
                    if ("result" in saved and saved.get("raw_data_id") and not saved.get("reported_at")
                            and saved.get("image")):
                        pending.append(saved["image"])
                except (OSError, ValueError) as exc:
                    logger.warning("无法读取推理结果 %s: %s", entry.path, exc)
            return pending
    except FileNotFoundError:
        return []
    except OSError as exc:
        logger.warning("扫描待上报推理结果失败: %s", exc)
        return []
