"""单活动模型的 ONNX CPU 推理引擎。"""

import logging
import math
import os
import threading
import time
from collections import deque
from concurrent.futures import Future, TimeoutError
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable

from .downloader import MODEL_FIELDS, read_installed_model
from .metrics import percentile, rss_snapshot
from .model_ref import ModelKey, format_key
from .preprocess import build_preprocess

logger = logging.getLogger(__name__)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _threshold(value) -> float:
    if isinstance(value, bool):
        raise ValueError("告警阈值必须在 0 到 1 之间")
    value = float(value)
    if not math.isfinite(value) or not 0 <= value <= 1:
        raise ValueError("告警阈值必须在 0 到 1 之间")
    return value


@dataclass
class _Model:
    identity: dict
    loaded_at: str
    version: tuple
    session: Any
    preprocess: Callable
    classes: tuple[str, ...]
    names: dict
    threshold: float
    load_info: dict
    input_name: str
    output_name: str
    algorithm_id: str = ""


@dataclass
class _LoadDeadline:
    at: float
    cancelled: bool = False
    result: dict | None = None


class NoActiveModelError(RuntimeError):
    """推理开始前没有活动模型。"""


class InferenceEngine:
    def __init__(self) -> None:
        self._state = threading.Lock()
        self._loading = threading.Lock()
        self._model: _Model | None = None
        self._revision = 0
        self._latencies = deque(maxlen=1000)
        self._models: dict[ModelKey, _Model] = {}
        self._default_key: tuple[str, str] | None = None
        self._clear_stats()

    def _clear_stats(self) -> None:
        self._latencies.clear()
        self._total = self._alert_count = 0
        self._total_ms = 0.0
        self._last = None
        self._last_alert = False

    @property
    def active(self) -> dict | None:
        with self._state:
            model = self._model
            if model is None:
                return None
            return {"model": format_key((model.algorithm_id, model.identity["arch"],
                                         model.identity["precision"])),
                    "algorithm_id": model.algorithm_id,
                    "arch": model.identity["arch"], "precision": model.identity["precision"],
                    "loaded_at": model.loaded_at}

    @property
    def load_info(self) -> dict | None:
        with self._state:
            return dict(self._model.load_info) if self._model else None

    @property
    def last_alert(self) -> bool:
        with self._state:
            return self._last_alert

    def _build(self, cfg: dict, weight: str, version: tuple, started: float,
               algorithm_id: str = "") -> _Model:
        before, _ = rss_snapshot()
        import onnxruntime as ort

        preprocess = build_preprocess(cfg)
        classes = cfg["classes"]
        if not isinstance(classes, list) or not classes or any(
            not isinstance(label, str) or not label for label in classes
        ) or len(set(classes)) != len(classes):
            raise ValueError("classes 必须是有序且不重复的类别名称数组")
        names = cfg.get("class_names_zh") or {}
        if not isinstance(names, dict):
            raise ValueError("class_names_zh 必须是类别名称映射")
        threshold = _threshold(cfg.get("threshold", 0.8))
        options = ort.SessionOptions()
        threads = int(os.environ.get("GT_INFER_THREADS", "4"))
        if threads < 1:
            raise ValueError("GT_INFER_THREADS 必须是正整数")
        options.intra_op_num_threads = threads
        options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        session = ort.InferenceSession(weight, sess_options=options, providers=["CPUExecutionProvider"])
        inputs = session.get_inputs()
        output = session.get_outputs()[0]
        expected_dtype = {"float16": "float16", "float32": "float", "float64": "double"}
        if len(inputs) != 1 or inputs[0].type != f"tensor({expected_dtype[cfg['input']['dtype']]})":
            raise ValueError("ONNX 模型输入类型与 input.dtype 不一致")
        spec = cfg["input"]
        height, width = spec["height"], spec["width"]
        shape = (1, 3, height, width) if spec["layout"] == "NCHW" else (1, height, width, 3)
        if len(inputs[0].shape) != 4 or any(
            isinstance(actual, int) and actual != expected
            for actual, expected in zip(inputs[0].shape, shape)
        ):
            raise ValueError("ONNX 模型输入尺寸与模型配置不一致")
        if output.shape and isinstance(output.shape[-1], int) and output.shape[-1] != len(classes):
            raise ValueError("ONNX 模型输出尺寸与 classes 数量不一致")
        after, _ = rss_snapshot()
        identity = {field: cfg[field] for field in MODEL_FIELDS}
        name = format_key((algorithm_id, identity["arch"], identity["precision"]))
        info = {**identity, "model": name, "algorithm_id": algorithm_id,
                "load_ms": (time.perf_counter() - started) * 1000,
                "rss_before_mb": before, "rss_after_mb": after}
        return _Model(identity, utc_now(), version, session, preprocess, tuple(classes), names,
                      threshold, info, inputs[0].name, output.name, algorithm_id)

    def load(self, key: ModelKey, backend: str | None = "cpu") -> dict:
        """加载模型唯一对象 (algorithm_id, arch, precision)。"""
        self._validate_key(key)
        return self._load(key, backend, None)

    def load_with_timeout(self, key: ModelKey, backend: str | None,
                          timeout: float = 30.0, *,
                          prepare: Callable[[Callable[[], float]], None] | None = None) -> dict:
        """为指令的准备和加载共享时限，逾期完成的会话不会激活。"""
        self._validate_key(key)
        future = Future()
        deadline = _LoadDeadline(time.monotonic() + timeout)

        def run() -> None:
            try:
                future.set_result(self._load(key, backend, deadline, prepare=prepare))
            except Exception as exc:
                future.set_exception(exc)

        threading.Thread(target=run, name="gtclient-model-load", daemon=True).start()
        try:
            return future.result(timeout=max(0, deadline.at - time.monotonic()))
        except TimeoutError as exc:
            with self._state:
                if deadline.result is not None:
                    return deadline.result
                deadline.cancelled = True
            logger.warning("模型加载超时: %s", format_key(key))
            raise TimeoutError(f"模型加载超时（{timeout:g} 秒）: {format_key(key)}") from exc

    @staticmethod
    def _validate_key(key: ModelKey) -> None:
        try:
            format_key(key)
        except ValueError as exc:
            raise ValueError(str(exc)) from exc

    def _load(self, key: ModelKey, backend: str | None,
              deadline: _LoadDeadline | None, *,
              prepare: Callable[[Callable[[], float]], None] | None = None) -> dict:
        started = time.perf_counter()
        with self._state:
            revision = self._revision
        if deadline is None:
            self._loading.acquire()
        elif not self._loading.acquire(timeout=max(0, deadline.at - time.monotonic())):
            raise TimeoutError("等待上一次模型加载完成超时")
        try:
            if prepare is not None and deadline is not None:
                def remaining() -> float:
                    with self._state:
                        self._check_load(revision, deadline)
                        seconds = deadline.at - time.monotonic()
                    if seconds <= 0:
                        raise TimeoutError("模型加载超时")
                    return seconds

                prepare(remaining)
                remaining()
                started = time.perf_counter()
            return self._load_locked(key, backend, started, revision, deadline)
        finally:
            self._loading.release()

    def _load_locked(self, key: ModelKey, backend, started, revision, deadline) -> dict:
        algorithm_id, arch, precision = key
        cfg, weight, version = read_installed_model(key)
        requested = cfg.get("backend") if backend is None else backend
        if requested != "cpu" or cfg.get("backend") != "cpu":
            raise NotImplementedError(f"当前仅支持 CPU 后端: {requested}")
        if cfg.get("format") != "onnx":
            logger.warning("暂不支持 %s 模型格式", cfg["format"])
            raise NotImplementedError(f"暂不支持 {cfg['format']} 模型格式")
        with self._state:
            self._check_load(revision, deadline)
            model = self._models.get(key)
            if model and model.version == version:
                self._model = model
                self._default_key = key
                info = {**model.load_info, "load_ms": 0}
                if deadline is not None:
                    deadline.result = info
                logger.info("模型已加载: %s (0 ms)", format_key(key))
                return info

        model = self._build(cfg, weight, version, started, algorithm_id)
        _, _, latest = read_installed_model(key)
        if latest != version:
            raise RuntimeError("加载期间模型包已更新，请重新加载")
        info = dict(model.load_info)
        with self._state:
            self._check_load(revision, deadline)
            self._models[key] = model
            self._model = model
            self._default_key = key
            if deadline is not None:
                deadline.result = info
        logger.info("模型加载完成: %s (%.1f ms)", format_key(key), model.load_info["load_ms"])
        return info

    def _check_load(self, revision: int, deadline: _LoadDeadline | None) -> None:
        if revision != self._revision:
            raise RuntimeError("模型加载已取消")
        if deadline is not None and (deadline.cancelled or time.monotonic() >= deadline.at):
            raise TimeoutError("模型加载超时")

    def set_threshold(self, value) -> float:
        limit = _threshold(value)
        with self._state:
            if self._model is None:
                raise NoActiveModelError("尚未加载模型")
            self._model.threshold = limit
        return limit

    def loaded_models(self) -> list[dict]:
        with self._state:
            return [
                {"key": key, "model": format_key(key), "algorithm_id": key[0],
                 "arch": model.identity["arch"], "precision": model.identity["precision"],
                 "loaded_at": model.loaded_at}
                for key, model in self._models.items()
            ]

    def load_model(self, key: ModelKey) -> dict:
        return self._load(key, None, None)

    def unload_model(self, key: ModelKey) -> dict:
        with self._state:
            model = self._models.pop(key, None)
            if model is None:
                return {"unloaded": False, "model": format_key(key)}
            if self._model is model:
                self._model = None
                self._default_key = None
                self._revision += 1
        return {"unloaded": True, "model": format_key(key),
                "algorithm_id": key[0], "arch": key[1], "precision": key[2]}

    def _model_for(self, key: ModelKey) -> _Model:
        with self._state:
            model = self._models.get(key)
            if model is None:
                raise NoActiveModelError(f"模型未加载: {format_key(key)}")
            return model

    def predict_with_model(self, key: ModelKey, image_path: str) -> dict:
        prediction, _, _, _ = self.predict_context_with_model(key, image_path)
        return prediction

    def predict_context_with_model(
        self, key: ModelKey, image_path: str
    ) -> tuple[dict, dict, dict, str]:
        return _run_prediction_context(self, self._model_for(key), image_path)

    def unload(self) -> dict:
        key = self._default_key
        if key is None:
            return {"unloaded": False, "reason": "no_active_model"}
        return self.unload_model(key)

    def predict(self, image_path: str) -> dict:
        key = self._default_key
        if key is None:
            raise NoActiveModelError("尚未加载模型")
        return self.predict_with_model(key, image_path)

    def predict_with_context(self, image_path: str) -> tuple[dict, dict, dict, str]:
        """随预测返回同一次推理的模型、告警和时间快照。"""
        with self._state:
            model = self._model
            if model is None:
                raise NoActiveModelError("尚未加载模型")
        return _run_prediction_context(self, model, image_path)

    def stats(self, reset: bool = False) -> dict:
        with self._state:
            result = {
                "total": self._total,
                "mean_latency_ms": self._total_ms / self._total if self._total else 0.0,
                "p95_latency_ms": percentile(self._latencies, 0.95),
                "alert_count": self._alert_count, "last": dict(self._last) if self._last else None,
            }
            if reset:
                self._clear_stats()
            return result


def _run_prediction_context(
    engine: InferenceEngine, model: _Model, image_path: str
) -> tuple[dict, dict, dict, str]:
    import numpy as np

    with engine._state:
        threshold = model.threshold

    started = time.perf_counter()
    tensor = model.preprocess(image_path)
    preprocessed = time.perf_counter()
    scores = model.session.run([model.output_name], {model.input_name: tensor})[0]
    inferred = time.perf_counter()
    logits = np.asarray(scores, dtype=np.float64)
    if logits.shape == (1, len(model.classes)):
        logits = logits[0]
    if logits.shape != (len(model.classes),) or not np.isfinite(logits).all():
        raise ValueError("ONNX 输出与 classes 数量不一致或包含无效数值")
    probabilities = np.exp(logits - logits.max())
    probabilities /= probabilities.sum()
    indexes = np.argsort(-probabilities, kind="stable")[:3]
    top = [{"label": model.classes[index], "confidence": float(probabilities[index])}
           for index in indexes]
    label, confidence = top[0]["label"], top[0]["confidence"]
    _, peak = rss_snapshot()
    result = {
        "label": label, "label_zh": model.names.get(label, label), "confidence": confidence,
        "top3": top, "preprocess_ms": (preprocessed - started) * 1000,
        "inference_ms": (inferred - preprocessed) * 1000, "peak_rss_mb": peak,
    }
    alert = {"triggered": confidence >= threshold, "threshold": threshold}
    at = utc_now()
    latency = (time.perf_counter() - started) * 1000
    with engine._state:
        engine._latencies.append(latency)
        engine._total += 1
        engine._total_ms += latency
        engine._alert_count += int(alert["triggered"])
        engine._last_alert = alert["triggered"]
        engine._last = {"image": os.path.basename(image_path), "label": label,
                        "confidence": confidence, "latency_ms": latency, "at": at}
    return result, dict(model.identity), alert, at


_engine = InferenceEngine()


def get_engine() -> InferenceEngine:
    return _engine
