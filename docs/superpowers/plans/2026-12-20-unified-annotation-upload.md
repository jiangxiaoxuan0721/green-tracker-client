# 统一标注/上传重构实现计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 让采集预览、算法页批量标注、上传时补标三个入口把标注写进同一个本地推理 JSON，上传文件后经现有 `POST /api/raw-data/{raw_data_id}/inference` 上报同一份标注；同时补齐批量上传导航入口与云端下载引导式对话框。

**Architecture:** 以 `paths.inference_json(session_id, image)`（`{DATA_ROOT}/{session}/inference/{stem}.json`）为唯一标注载体，扩展其 schema 增加 `source` / `model_key` 字段；`inference/pipeline.py` 新增手动标注保存与状态查询函数；UI 三处（算法页批量标注对话框、上传页、批量上传入口页）全部经由 pipeline 函数读写，不直接拼 JSON。云端接口零改动。

**Tech Stack:** Python 3 / PyQt6 / pydantic-free 本地 JSON（`inference.manifest.read_json/write_json`）/ pytest（离屏 Qt 测试，`QT_QPA_PLATFORM=offscreen`）。

**Spec:** 本计划实现 2026-12-20 会话中用户确认的设计：标注 JSON 扩展为唯一标注载体 + 上传后经 `/inference` 上报 + 后端零改动；手动标注云端会被记为 AI 来源（`source=ai`、类别固定「病虫害」），第一版接受该近似，后端扩展列入 deferred。

## Global Constraints

- 云端契约（已核对 `backend/api/schemas/raw_data_upload.py:205` `InferenceReportRequest`）：`model`（`arch`、`precision` 必填字符串）、`result`（`label`、`confidence` 必填）、`metrics` / `alert` / `inferred_at` 可为 None 或缺省。手动标注上报使用伪模型 `{"arch": "manual", "precision": "manual"}`。
- 云端 `POST /api/raw-data/upload-file` 不接收任何标注字段，**不改 `api/upload_file_data.py` 的请求体**。
- 所有标注读写必须经过 `inference/pipeline.py`（含 `_lock` 文件锁），UI 层禁止直接 `read_json`/`write_json` 推理 JSON。
- UI 文案一律中文；样式沿用 `ui/theme.py` 的 `card_style` / `card_button_style` / `page_title_style` 等既有函数。
- 测试数据根目录用 `monkeypatch.setenv("GREEN_TRACKER_DATA_DIR", str(tmp_path / "data"))`；Qt 测试设 `QT_QPA_PLATFORM=offscreen`。
- 每个任务完成前运行其测试与既有相关测试，全绿后 `git add` 该任务文件并提交（`feat:` / `test:` 前缀）。
- 不引入新第三方依赖。

---

### Task 1: pipeline 写入标注来源字段（source / model_key）

**Files:**
- Modify: `inference/pipeline.py:72-111`（`infer_and_report`）
- Test: `tests/test_inference_edge.py`（新增一个测试，放在 `test_offline_capture_and_online_retry_through_batch_upload` 之后）

**Interfaces:**
- Consumes: 现有 `engine.predict_with_context` / `engine.predict_context_with_model(model_key, path)`，返回 `(result, model_identity_dict, alert, at)`。
- Produces: 算法标注 JSON 新增两个字段：`"source": "algorithm"`（str）、`"model_key": "resnet50/fp32"`（str，来自 `model["arch"]`/`model["precision"]`）。后续任务的 UI 展示与手动标注覆盖逻辑依赖这两个字段存在。

- [ ] **Step 1: 写失败测试**

在 `tests/test_inference_edge.py` 的导入行加入 `from inference.pipeline import infer_and_report, pending_reports, save_algorithm_annotation, save_manual_annotation, annotation_state`（本任务先只用 `infer_and_report`，其余 Task 2 再加；可一次加齐但测试分任务写）。在 `test_offline_capture_and_online_retry_through_batch_upload` 之后追加：

```python
def test_algorithm_annotation_records_source_and_model_key(platform):
    _install()
    engine = get_engine()
    engine.load("resnet50", "fp32")
    image = _capture_image()
    saved = infer_and_report(SESSION, image)
    assert saved["source"] == "algorithm"
    assert saved["model_key"] == "resnet50/fp32"
    on_disk = json.loads(Path(paths.inference_json(SESSION, "capture.png")).read_text(encoding="utf-8"))
    assert on_disk["source"] == "algorithm"
    assert on_disk["model_key"] == "resnet50/fp32"
```

- [ ] **Step 2: 运行测试确认失败**

Run: `pytest tests/test_inference_edge.py::test_algorithm_annotation_records_source_and_model_key -v`
Expected: FAIL，`KeyError: 'source'`

- [ ] **Step 3: 最小实现**

`inference/pipeline.py` 的 `infer_and_report` 中，构造 `saved` 的字典（当前第 92-97 行）改为：

```python
                saved = {
                    "image": image, "model": model,
                    "result": {key: result[key] for key in _RESULT_FIELDS},
                    "metrics": {key: result[key] for key in _METRIC_FIELDS},
                    "alert": alert, "inferred_at": at, "image_sha256": digest,
                    "source": "algorithm",
                    "model_key": f"{model['arch']}/{model['precision']}",
                }
```

- [ ] **Step 4: 运行测试确认通过**

Run: `pytest tests/test_inference_edge.py -v`
Expected: 全部 PASS（`test_offline_capture_and_online_retry_through_batch_upload` 断言的 payload 键集合是上报 payload `_PAYLOAD_FIELDS`，不受新增本地字段影响）。

- [ ] **Step 5: Commit**

```bash
git add inference/pipeline.py tests/test_inference_edge.py
git commit -m "feat: 算法标注记录来源与模型标识"
```

---

### Task 2: 手动/批量算法标注函数与标注状态查询

**Files:**
- Modify: `inference/pipeline.py`（重构 `infer_and_report` 抽出 `_run_inference`，新增 `save_manual_annotation`、`save_algorithm_annotation`、`annotation_state`、`MANUAL_MODEL`；`_submit` payload 改为跳过缺失键）
- Test: `tests/test_inference_edge.py`（新增三个测试）

**Interfaces:**
- Consumes: Task 1 的 `source` / `model_key` 字段；`_image_digest`、`_read`、`_lock`、`_submit`、`read_json`/`write_json`、`paths.inference_json`、`engine.predict_context_with_model(model_key, path)`（`model_key` 为 `(arch, precision)` 元组）。
- Produces（Task 3/4/5 的 UI 与批量上传 worker 都调用这些签名）:
  - `MANUAL_MODEL: dict` = `{"arch": "manual", "precision": "manual"}`
  - `save_manual_annotation(session_id: str, image_path: str, label: str, label_zh: str | None = None, confidence: float = 1.0) -> dict`：写入 `source="manual"`、`model_key=None`、`model=MANUAL_MODEL`、`result={"label", "label_zh", "confidence", "top3": None}`；空 `label` 抛 `ValueError("手动标注内容不能为空")`；若已绑定 `raw_data_id` 则立即重新上报（覆盖 `reported_at`）。
  - `save_algorithm_annotation(session_id: str, image_path: str, model_key: tuple[str, str] | None = None) -> dict | None`：无已加载模型（`model_key` 为 None 且 `engine.active is None`）返回 None；否则与 `infer_and_report` 相同语义（同内容图复用已有结果），`source="algorithm"`。
  - `annotation_state(session_id: str, image: str) -> str`：返回 `"missing" | "local" | "pending" | "reported" | "failed"`。
  - `_submit` 上报 payload 改为 `{key: saved[key] for key in _PAYLOAD_FIELDS if key in saved}`（手动标注 JSON 无 `metrics` / `alert`，云端 schema 二者可选）。

- [ ] **Step 1: 写失败测试**

在 `tests/test_inference_edge.py` 中 `test_algorithm_annotation_records_source_and_model_key` 之后追加（导入行按 Task 1 Step 1 一次补齐 `save_algorithm_annotation, save_manual_annotation, annotation_state`）：

```python
def test_manual_annotation_flows_through_upload(platform):
    image = _capture_image()
    saved = save_manual_annotation(SESSION, image.local_path, "稻瘟病")
    assert saved["source"] == "manual"
    assert saved["model"] == {"arch": "manual", "precision": "manual"}
    assert saved["model_key"] is None
    assert saved["result"]["label_zh"] == "稻瘟病"
    assert saved["result"]["top3"] is None
    assert annotation_state(SESSION, "capture.png") == "local"
    assert platform.reports == []
    assert _run_upload()["success"] == 1
    assert len(platform.reports) == 1
    _, payload = platform.reports[0]
    assert payload["model"] == {"arch": "manual", "precision": "manual"}
    assert payload["result"]["label"] == "稻瘟病"
    assert "metrics" not in payload and "alert" not in payload
    assert annotation_state(SESSION, "capture.png") == "reported"


def test_save_algorithm_annotation_reports_with_chosen_model(platform):
    _install()
    engine = get_engine()
    engine.load("resnet50", "fp32")
    image = _capture_image()
    saved = save_algorithm_annotation(SESSION, image.local_path, ("resnet50", "fp32"))
    assert saved["source"] == "algorithm"
    assert saved["model_key"] == "resnet50/fp32"
    assert annotation_state(SESSION, "capture.png") == "local"
    assert platform.reports == []
    empty = save_manual_annotation(SESSION, image.local_path, "稻瘟病")
    assert empty["source"] == "manual"


def test_manual_annotation_overrides_algorithm_result_and_rereports(platform):
    _install()
    engine = get_engine()
    engine.load("resnet50", "fp32")
    image = _capture_image()
    infer_and_report(SESSION, image)
    assert annotation_state(SESSION, "capture.png") == "local"
    assert _run_upload()["success"] == 1
    assert platform.reports[-1][1]["result"]["label"] == "red"
    assert annotation_state(SESSION, "capture.png") == "reported"

    saved = save_manual_annotation(SESSION, image.local_path, "稻瘟病")
    assert saved["result"]["label"] == "稻瘟病"
    assert saved["raw_data_id"] == "raw-test-id"
    assert len(platform.reports) == 2
    assert platform.reports[-1][1]["result"]["label"] == "稻瘟病"
    assert annotation_state(SESSION, "capture.png") == "reported"


def test_save_algorithm_annotation_requires_loaded_model(test_data):
    image_path = str(test_data / "none.png")
    from PIL import Image as PILImage
    PILImage.new("RGB", (8, 8), (0, 255, 0)).save(image_path)
    assert save_algorithm_annotation(SESSION, image_path) is None
    assert annotation_state(SESSION, "none.png") == "missing"
```

- [ ] **Step 2: 运行测试确认失败**

Run: `pytest tests/test_inference_edge.py -k "manual_annotation or save_algorithm" -v`
Expected: FAIL，`ImportError: cannot import name 'save_manual_annotation'`

- [ ] **Step 3: 实现**

`inference/pipeline.py` 修改：

1. 模块常量区（`_PAYLOAD_FIELDS` 附近）加：

```python
MANUAL_MODEL = {"arch": "manual", "precision": "manual"}
```

2. `_submit` 第 60 行 payload 改为：

```python
        upload_inference(raw_data_id, {key: saved[key] for key in _PAYLOAD_FIELDS if key in saved})
```

3. 把 `infer_and_report` 的函数体（第 72-111 行）重构为共享私有函数 + 两个薄封装。删除原 `infer_and_report`，替换为：

```python
def _run_inference(session_id: str, image_path: str, model_key, raw_data_id: str | None) -> dict | None:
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
            if saved.get("image_sha256") == digest:
                # 同内容图片已有算法标注，直接复用并按需补报。
                if raw_data_id:
                    _submit(path, saved, raw_data_id)
                return saved
            if model_key is None:
                result, model, alert, at = engine.predict_with_context(image_path)
            else:
                result, model, alert, at = engine.predict_context_with_model(model_key, image_path)
            saved = {
                "image": image, "model": model,
                "result": {key: result[key] for key in _RESULT_FIELDS},
                "metrics": {key: result[key] for key in _METRIC_FIELDS},
                "alert": alert, "inferred_at": at, "image_sha256": digest,
                "source": "algorithm",
                "model_key": f"{model['arch']}/{model['precision']}",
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
    """为任意本地图片补跑算法标注，写入统一标注 JSON。"""
    return _run_inference(session_id, image_path, model_key, None)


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
```

注意：原 `infer_and_report` 的语义保留两点——同内容图片（digest 相同）复用已保存结果不重跑；内容变化时旧 `raw_data_id` 不沿用（旧 ID 属于旧内容），仅当传入 `record.server_data_id` 非 None 时覆盖。`save_algorithm_annotation` 传入 `raw_data_id=None`，等价于无 `server_data_id` 的采集记录路径。

- [ ] **Step 4: 运行测试确认通过**

Run: `pytest tests/test_inference_edge.py -v`
Expected: 全部 PASS（含既有 `test_offline_capture_and_online_retry_through_batch_upload`，其 payload 键集合断言 `set(payload) == {"image", "model", "result", "metrics", "alert", "inferred_at"}` 不受 `if key in saved` 影响，因为算法标注 JSON 六个键齐全）。

- [ ] **Step 5: Commit**

```bash
git add inference/pipeline.py tests/test_inference_edge.py
git commit -m "feat: 统一标注存储支持手动标注与状态查询"
```

---

### Task 3: 算法页批量标注对话框与入口按钮

**Files:**
- Create: `ui/annotation_dialog.py`
- Modify: `ui/model_panel.py:131-188`（`__init__` 保存 `self.main_window`，工具条加「批量标注」按钮）与 `ui/model_panel.py` 末尾新增 `_open_annotation_dialog`
- Test: `tests/test_annotation_dialog.py`（新建）

**Interfaces:**
- Consumes: Task 2 的 `save_algorithm_annotation(session_id, image_path, model_key=None)`、`save_manual_annotation(session_id, image_path, label)`、`annotation_state(session_id, image)`；`paths.data_root()` / `paths.images_dir(session_id)`；`engine.loaded_models()` 返回 `[{"key": (arch, precision), "arch":..., "precision":..., "loaded_at":...}]`。
- Produces: `AnnotationDialog(parent)` 对话框（父级传 `ModelPanel` 即可，内部经 `main_window` 属性可为 None）；`ModelPanel.annotate_button`。图片状态文案映射 `_STATE_TEXT = {"missing": "未标注", "local": "本地已标注", "pending": "待上报", "reported": "已上报", "failed": "上报失败"}` 放在 `ui/annotation_dialog.py` 顶层，供 Task 4 的上传页复用。

- [ ] **Step 0: 把 `test_data` fixture 移入 `tests/conftest.py`（供本任务与 Task 4/5 的新测试文件共用）**

从 `tests/test_inference_edge.py:54-62` 删除 `test_data` fixture 定义，在 `tests/conftest.py` 末尾（`qapp` fixture 之后）追加（引擎导入放函数内，避免影响收集阶段）：

```python
@pytest.fixture
def test_data(tmp_path, monkeypatch):
    """重定向数据根目录并替换推理引擎单例。"""
    from inference.engine import InferenceEngine
    import inference.engine as engine_module

    monkeypatch.setenv("GREEN_TRACKER_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("GT_EDGE_ALGORITHM_ID", raising=False)
    engine = InferenceEngine()
    monkeypatch.setattr(engine_module, "_engine", engine)
    yield tmp_path
    engine.unload()
    engine.stats(reset=True)
```

`tests/test_inference_edge.py` 里的 `platform` fixture 以 `test_data` 为参数，从 conftest 解析，行为不变。

- [ ] **Step 1: 写失败测试**

新建 `tests/test_annotation_dialog.py`（`dialog` fixture 只准备 qapp 与引擎；对话框在测试内、造完数据之后构造，避免会话列表过期）：

```python
import json
from pathlib import Path

import pytest
from PIL import Image

from inference.pipeline import annotation_state, save_manual_annotation
from storage import paths

SESSION = "sess-anno"


@pytest.fixture
def env(test_data):
    from PyQt6.QtWidgets import QApplication

    from inference.engine import InferenceEngine
    import inference.engine as engine_module

    qapp = QApplication.instance() or QApplication([])
    engine = InferenceEngine()
    engine_module._engine = engine  # test_data 已替换过一次，这里再换成空引擎
    yield qapp, engine
    engine.unload()
    engine.stats(reset=True)


def _make_session_images(count=2):
    directory = Path(paths.ensure_dir(paths.images_dir(SESSION)))
    for index in range(count):
        Image.new("RGB", (8, 8), (200, 0, 0)).save(directory / f"img{index}.png")


def _open_dialog(env):
    from ui.annotation_dialog import AnnotationDialog

    qapp, _ = env
    dialog = AnnotationDialog(None)
    return qapp, dialog


def test_lists_session_images_with_annotation_state(env):
    _make_session_images()
    qapp, dialog = _open_dialog(env)
    assert dialog.session_selector.count() == 1
    dialog.session_selector.setCurrentIndex(0)
    dialog.refresh_table()
    assert dialog.table.rowCount() == 2
    assert dialog.table.item(0, 0).text() == "img0.png"
    assert dialog.table.item(0, 4).text() == "未标注"
    save_manual_annotation(SESSION, str(Path(paths.images_dir(SESSION)) / "img0.png"), "稻瘟病")
    dialog.refresh_table()
    assert dialog.table.item(0, 1).text() == "稻瘟病"
    assert dialog.table.item(0, 3).text() == "手动"
    assert dialog.table.item(0, 4).text() == "本地已标注"
    dialog.close()


def test_manual_annotate_selected_row(env, monkeypatch):
    _make_session_images(1)
    qapp, dialog = _open_dialog(env)
    dialog.session_selector.setCurrentIndex(0)
    dialog.refresh_table()
    dialog.table.selectRow(0)
    monkeypatch.setattr(
        "PyQt6.QtWidgets.QInputDialog.getText",
        lambda *args, **kwargs: ("纹枯病", True),
    )
    dialog.manual_annotate()
    saved = json.loads(
        Path(paths.inference_json(SESSION, "img0.png")).read_text(encoding="utf-8"))
    assert saved["source"] == "manual"
    assert saved["result"]["label"] == "纹枯病"
    assert dialog.table.item(0, 1).text() == "纹枯病"
    dialog.close()


def test_batch_annotate_requires_loaded_model(env):
    _make_session_images(1)
    qapp, dialog = _open_dialog(env)
    dialog.session_selector.setCurrentIndex(0)
    dialog.refresh_table()
    dialog.batch_annotate()
    assert annotation_state(SESSION, "img0.png") == "missing"
    assert "未加载" in dialog.message.text()
    dialog.close()
```

注意：`AnnotationDialog(None)` 的第一个参数是 `main_window`，允许 None（对话框不依赖主窗口跳转）。`env` 里二次替换 `_engine` 是为了拿到可断言的引擎实例；不引入 pytest-qt。

- [ ] **Step 2: 运行测试确认失败**

Run: `pytest tests/test_annotation_dialog.py -v`
Expected: FAIL，`ModuleNotFoundError: No module named 'ui.annotation_dialog'`

- [ ] **Step 3: 实现 `ui/annotation_dialog.py`**

```python
"""批量标注对话框：对会话图片补跑算法标注或手动标注。"""

import os

from PyQt6.QtCore import QThread, pyqtSignal, Qt
from PyQt6.QtWidgets import (
    QComboBox, QDialog, QFileDialog, QHBoxLayout, QHeaderView, QLabel,
    QMessageBox, QPushButton, QInputDialog, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from inference import get_engine
from inference.pipeline import (
    annotation_state, save_algorithm_annotation, save_manual_annotation,
)
from storage import paths
from ui.theme import tokens

_STATE_TEXT = {
    "missing": "未标注", "local": "本地已标注", "pending": "待上报",
    "reported": "已上报", "failed": "上报失败",
}
_IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png")


def _images_in(session_id: str) -> list[str]:
    directory = paths.images_dir(session_id)
    if not os.path.isdir(directory):
        return []
    return sorted(name for name in os.listdir(directory)
                  if name.lower().endswith(_IMAGE_EXTENSIONS))


class _BatchWorker(QThread):
    """逐张补跑算法标注，完成后发 finished；progress(current, total) 用于状态文案。"""
    progress = pyqtSignal(int, int)
    finished = pyqtSignal(int, int)  # succeeded, failed

    def __init__(self, session_id: str, images: list[str], model_key, parent=None):
        super().__init__(parent)
        self.session_id = session_id
        self.images = images
        self.model_key = model_key
        self.running = True

    def run(self):
        succeeded = failed = 0
        for index, image in enumerate(self.images, start=1):
            if not self.running:
                break
            try:
                result = save_algorithm_annotation(
                    self.session_id, os.path.join(paths.images_dir(self.session_id), image),
                    self.model_key,
                )
                if result is not None and "result" in result:
                    succeeded += 1
                else:
                    failed += 1
            except Exception:
                failed += 1
            self.progress.emit(index, len(self.images))
        self.finished.emit(succeeded, failed)


class AnnotationDialog(QDialog):
    """统一标注入口：选择会话与已加载模型，批量补跑或手动标注。"""

    def __init__(self, main_window, parent=None):
        super().__init__(parent)
        self.main_window = main_window
        self.worker = None
        self.setWindowTitle("批量标注")
        self.setModal(False)
        self.resize(560, 420)

        t = tokens()
        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        title = QLabel("图片标注")
        title.setStyleSheet(f"font-size: 16px; font-weight: 600; color: {t.text};")
        layout.addWidget(title)

        selector_row = QHBoxLayout()
        selector_row.addWidget(QLabel("会话:"))
        self.session_selector = QComboBox()
        for name in self._sessions():
            self.session_selector.addItem(name)
        selector_row.addWidget(self.session_selector, 1)
        self.model_selector = QComboBox()
        self._reload_models()
        selector_row.addWidget(QLabel("模型:"))
        selector_row.addWidget(self.model_selector, 1)
        layout.addLayout(selector_row)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["文件", "标注", "置信度", "来源", "状态"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)  # type: ignore
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        layout.addWidget(self.table, 1)

        self.message = QLabel()
        self.message.setStyleSheet(f"color: {t.text_muted}; font-size: 12px;")
        layout.addWidget(self.message)

        buttons = QHBoxLayout()
        self.btn_rescan = QPushButton("刷新")
        self.btn_rescan.clicked.connect(self.refresh_table)
        self.btn_batch = QPushButton("批量补跑标注")
        self.btn_batch.clicked.connect(self.batch_annotate)
        self.btn_manual = QPushButton("手动标注选中项")
        self.btn_manual.clicked.connect(self.manual_annotate)
        close = QPushButton("关闭")
        close.clicked.connect(self.close)
        for button in (self.btn_rescan, self.btn_batch, self.btn_manual):
            buttons.addWidget(button)
        buttons.addStretch()
        buttons.addWidget(close)
        layout.addLayout(buttons)

        self.session_selector.currentIndexChanged.connect(self.refresh_table)
        self.refresh_table()

    # ---- 数据 ----
    def _sessions(self) -> list[str]:
        root = paths.data_root()
        if not os.path.isdir(root):
            return []
        return sorted(
            name for name in os.listdir(root)
            if os.path.isdir(os.path.join(root, name))
            and (_images_in(name) or os.path.isfile(paths.data_csv(name)))
        )

    def _current_session(self) -> str:
        return self.session_selector.currentText() or ""

    def _reload_models(self):
        self.model_selector.clear()
        self.model_selector.addItem("当前活动模型", None)
        loaded = get_engine().loaded_models()
        for item in loaded:
            self.model_selector.addItem(
                f"{item['arch']}/{item['precision']}", tuple(item["key"]))
        self.model_selector.setEnabled(bool(loaded))

    # ---- 表格 ----
    def refresh_table(self):
        session = self._current_session()
        images = _images_in(session)
        self.table.setRowCount(len(images))
        for row, image in enumerate(images):
            saved = self._saved(session, image)
            result = (saved or {}).get("result") or {}
            state = annotation_state(session, image)
            self.table.setItem(row, 0, QTableWidgetItem(image))
            self.table.setItem(row, 1, QTableWidgetItem(result.get("label_zh") or result.get("label") or "—"))
            confidence = result.get("confidence")
            self.table.setItem(row, 2, QTableWidgetItem(
                f"{confidence:.1%}" if isinstance(confidence, (int, float)) else "—"))
            source = {"algorithm": "算法", "manual": "手动"}.get((saved or {}).get("source"), "—")
            self.table.setItem(row, 3, QTableWidgetItem(source))
            self.table.setItem(row, 4, QTableWidgetItem(_STATE_TEXT[state]))

    @staticmethod
    def _saved(session_id: str, image: str) -> dict | None:
        from inference.manifest import read_json
        try:
            return read_json(paths.inference_json(session_id, image))
        except FileNotFoundError:
            return None

    # ---- 操作 ----
    def batch_annotate(self):
        if self.worker is not None and self.worker.isRunning():
            QMessageBox.information(self, "提示", "批量标注正在进行中")
            return
        session = self._current_session()
        if not session:
            return
        if get_engine().active is None and self.model_selector.currentData() is None:
            self.message.setText("未加载任何模型，无法批量补跑；可先在算法页加载模型，或使用手动标注。")
            return
        model_key = self.model_selector.currentData()
        images = _images_in(session)
        if not images:
            self.message.setText("该会话没有图片")
            return
        self.btn_batch.setEnabled(False)
        self.message.setText("批量标注进行中…")

        self.worker = _BatchWorker(session, images, model_key, parent=self)
        self.worker.progress.connect(
            lambda done, total: self.message.setText(f"批量标注进行中… {done}/{total}"))
        self.worker.finished.connect(self._batch_finished)
        self.worker.start()

    def _batch_finished(self, succeeded: int, failed: int):
        self.btn_batch.setEnabled(True)
        self.message.setText(f"批量标注完成：成功 {succeeded}，失败 {failed}")
        self.refresh_table()
        self.worker = None

    def manual_annotate(self):
        session = self._current_session()
        row = self.table.currentRow()
        if not session or row < 0:
            self.message.setText("请先选择会话并选中一行图片")
            return
        image = self.table.item(row, 0).text()
        image_path = os.path.join(paths.images_dir(session), image)
        label, ok = QInputDialog.getText(self, "手动标注", f"输入 {image} 的标签：")
        if not ok:
            return
        try:
            save_manual_annotation(session, image_path, label)
        except ValueError as exc:
            QMessageBox.warning(self, "无法标注", str(exc))
            return
        self.refresh_table()
```

- [ ] **Step 4: ModelPanel 加入口**

`ui/model_panel.py`：

1. `ModelPanel.__init__` 开头（`self.engine = get_engine()` 之后）加一行 `self.main_window = main_window`。
2. 工具条（`self.cloud_button` 加入 `toolbar` 之后、`layout.addLayout(toolbar)` 之前）加：

```python
        self.annotate_button = QPushButton("批量标注")
        self.annotate_button.setFixedHeight(32)
        self.annotate_button.setStyleSheet(card_button_style("secondary"))
        self.annotate_button.clicked.connect(self._open_annotation_dialog)
        toolbar.addWidget(self.annotate_button)
```

3. 类末尾（`refresh_status` 之后）加：

```python
    def _open_annotation_dialog(self):
        from ui.annotation_dialog import AnnotationDialog

        dialog = AnnotationDialog(self.main_window, parent=self)
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
```

- [ ] **Step 5: 运行测试确认通过**

Run: `pytest tests/test_annotation_dialog.py tests/test_inference_edge.py tests/test_model_panel_cards.py tests/test_model_panel_layout.py -v`
Expected: 全部 PASS。若 `test_model_panel_*` 因新增按钮失败（如遍历工具条子控件的断言），按最小改动修测试期望，不得删按钮。

- [ ] **Step 6: Commit**

```bash
git add ui/annotation_dialog.py ui/model_panel.py tests/test_annotation_dialog.py
git commit -m "feat: 算法页批量标注对话框"
```

---

### Task 4: 上传页标注展示、自动补标与上报回填

**Files:**
- Modify: `ui/upload_window.py`（`UploadDataThread.run` 加补标与上报；`UploadPage` 文件区加标注状态行与「补标」按钮）
- Test: `tests/test_upload_page_annotation.py`（新建）

**Interfaces:**
- Consumes: Task 2 的 `annotation_state` / `save_algorithm_annotation` / `save_manual_annotation`；`inference.pipeline.report_image(session_id, image, raw_data_id)`；`_STATE_TEXT`（from `ui.annotation_dialog`）。
- Produces: `UploadDataThread("file", file_path=..., session_id=..., data_subtype=..., description=...)` 行为扩展（签名不变）：上传前若标注缺失且已加载模型则自动 `save_algorithm_annotation`；上传成功后取 `data.data_id` 调 `report_image`。`UploadPage.label_annotation`（状态 QLabel）与 `UploadPage.btn_annotate`（补标按钮）。

- [ ] **Step 1: 写失败测试**

新建 `tests/test_upload_page_annotation.py`：

```python
import json
from pathlib import Path

import pytest
from PIL import Image

from inference.pipeline import annotation_state
from storage import paths

SESSION = "sess-upload"


@pytest.fixture
def page(test_data, monkeypatch):
    from PyQt6.QtWidgets import QApplication

    import ui.upload_window as uw

    monkeypatch.setenv("SECRET_KEY", "test-key")
    qapp = QApplication.instance() or QApplication([])
    directory = Path(paths.ensure_dir(paths.images_dir(SESSION)))
    image_path = directory / "photo.png"
    Image.new("RGB", (8, 8), (10, 200, 10)).save(image_path)

    uploaded = {}

    def fake_upload(**kwargs):
        uploaded.update(kwargs)
        return {"code": 200, "data": {"data_id": "raw-upload-1"}}

    monkeypatch.setattr(uw, "upload_file_data", fake_upload)
    reported = []

    def fake_report(session_id, image, raw_data_id=None):
        reported.append((session_id, image, raw_data_id))
        return True

    monkeypatch.setattr(uw, "report_image", fake_report)
    page = uw.UploadPage({"id": SESSION, "mission_name": "测试任务"}, None)
    page.selected_file = str(image_path)
    page.combo_type.setCurrentText("文件数据")
    yield qapp, page, uploaded, reported, image_path
    page.close()


def test_file_upload_backfills_annotation_and_reports(page, monkeypatch):
    qapp, page, uploaded, reported, image_path = page

    class FakeEngine:
        active = {"arch": "resnet50", "precision": "fp32"}

        def predict_with_context(self, path):
            return ({"label": "healthy", "label_zh": "健康", "confidence": 0.9,
                     "top3": [], "preprocess_ms": 1.0, "inference_ms": 1.0,
                     "peak_rss_mb": 1.0},
                    {"arch": "resnet50", "precision": "fp32", "format": "onnx",
                     "backend": "cpu"},
                    {"triggered": True, "threshold": 0.8}, "2026-12-20T00:00:00Z")

    import inference.engine as engine_module
    monkeypatch.setattr(engine_module, "_engine", FakeEngine())

    page.upload_data()
    assert page.thread.wait(5000)
    assert uploaded["session_id"] == SESSION
    assert reported and reported[0] == (SESSION, "photo.png", "raw-upload-1")
    saved = json.loads(
        Path(paths.inference_json(SESSION, "photo.png")).read_text(encoding="utf-8"))
    assert saved["source"] == "algorithm"
    assert annotation_state(SESSION, "photo.png") == "local"


def test_annotate_button_uses_manual_label(page, monkeypatch):
    qapp, page, uploaded, reported, image_path = page
    page.refresh_annotation()
    assert "未标注" in page.label_annotation.text()
    monkeypatch.setattr(
        "PyQt6.QtWidgets.QInputDialog.getText", lambda *a, **k: ("稻曲病", True))
    page.annotate_selected()
    saved = json.loads(
        Path(paths.inference_json(SESSION, "photo.png")).read_text(encoding="utf-8"))
    assert saved["source"] == "manual"
    assert saved["result"]["label"] == "稻曲病"
    page.refresh_annotation()
    assert "本地已标注" in page.label_annotation.text()
```

打桩说明：`ui/upload_window` 在导入时绑定了 `upload_file_data` 与 `report_image`，因此打桩目标是 `uw` 命名空间（`monkeypatch.setattr(uw, ...)`），而不是 `inference.pipeline`；引擎单例打桩 `inference.engine._engine` 生效，因为 `pipeline.get_engine()` 每次读取该模块全局。

- [ ] **Step 2: 运行测试确认失败**

Run: `pytest tests/test_upload_page_annotation.py -v`
Expected: FAIL（`fake_upload` 未被调用 / `UploadPage` 无 `label_annotation` 属性）

- [ ] **Step 3: 实现**

`ui/upload_window.py`：

1. 顶部导入改为：

```python
import os

from PyQt6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QLabel,
                             QComboBox, QLineEdit, QFileDialog, QTextEdit, QMessageBox,
                             QFrame, QInputDialog)
from PyQt6.QtCore import QThread, pyqtSignal
from api import upload_numeric_data, upload_file_data
from api.cloud_state import get_cloud_state
from inference.pipeline import annotation_state, report_image, save_algorithm_annotation, save_manual_annotation
from ui.annotation_dialog import _STATE_TEXT
```

2. `UploadDataThread.run` 改为：

```python
    def run(self):
        try:
            if self.data_type == "numeric":
                result = upload_numeric_data(**self.kwargs)
            else:
                session_id = self.kwargs["session_id"]
                file_path = self.kwargs["file_path"]
                image = os.path.basename(file_path)
                if annotation_state(session_id, image) == "missing":
                    save_algorithm_annotation(session_id, file_path)
                result = upload_file_data(**self.kwargs)
                data = result.get("data", result) if isinstance(result, dict) else {}
                raw_data_id = data.get("data_id") if isinstance(data, dict) else None
                report_image(session_id, image, raw_data_id)
            self.finished.emit(result)
        except Exception as e:
            self.error.emit(str(e))
```

3. `UploadPage.init_ui` 的文件区：在 `subtype_file_layout` 加入 `file_layout` 之后、`self.file_widget.setLayout(file_layout)` 之前，追加标注状态行：

```python
        annotate_layout = QHBoxLayout()
        annotate_label = QLabel("标注状态:")
        annotate_label.setObjectName("cardMeta")
        annotate_label.setStyleSheet(card_meta_style())
        annotate_layout.addWidget(annotate_label)
        self.label_annotation = QLabel("未选择文件")
        self.label_annotation.setObjectName("cardMeta")
        self.label_annotation.setStyleSheet(card_meta_style())
        annotate_layout.addWidget(self.label_annotation, 1)
        self.btn_annotate = QPushButton("补标")
        self.btn_annotate.setFixedHeight(30)
        self.btn_annotate.setStyleSheet(card_button_style("secondary"))
        self.btn_annotate.clicked.connect(self.annotate_selected)
        annotate_layout.addWidget(self.btn_annotate)
        file_layout.addLayout(annotate_layout)
```

4. `UploadPage` 新增方法（`select_file` 之后）：

```python
    def _session_id(self) -> str:
        return self.task.get("id", "")

    def refresh_annotation(self):
        session = self._session_id()
        if not self.selected_file or not session:
            self.label_annotation.setText("未选择文件")
            return
        state = annotation_state(session, os.path.basename(self.selected_file))
        self.label_annotation.setText(_STATE_TEXT[state])

    def annotate_selected(self):
        session = self._session_id()
        if not self.selected_file or not session:
            QMessageBox.warning(self, "提示", "请先选择文件")
            return
        label, ok = QInputDialog.getText(
            self, "手动标注", f"输入 {os.path.basename(self.selected_file)} 的标签：")
        if not ok:
            return
        try:
            save_manual_annotation(session, self.selected_file, label)
        except ValueError as exc:
            QMessageBox.warning(self, "无法标注", str(exc))
            return
        self.refresh_annotation()
```

5. `select_file` 在保存路径后追加 `self.refresh_annotation()`；`upload_data` 文件分支在 `self.log_text.append(...)` 前追加 `self.refresh_annotation()`（可选，仅为状态新鲜）。

- [ ] **Step 4: 运行测试确认通过**

Run: `pytest tests/test_upload_page_annotation.py tests/test_inference_edge.py -v`
Expected: 全部 PASS。

- [ ] **Step 5: Commit**

```bash
git add ui/upload_window.py tests/test_upload_page_annotation.py
git commit -m "feat: 上传页统一标注补标与上报回填"
```

---

### Task 5: 批量上传导航入口页

**Files:**
- Modify: `ui/batch_upload.py`（文件末尾新增 `BatchUploadEntryPage`）
- Modify: `ui/main_window.py:20-36`（`NAV_ITEMS` / `_NAV_ICONS`）与 `ui/main_window.py:412-434`（`_create_page` 加分支）
- Test: `tests/test_batch_upload_entry.py`（新建）

**Interfaces:**
- Consumes: `paths.data_root()` / `paths.session_dir` / `paths.images_dir` / `paths.data_csv` / `paths.images_status_json` / `paths.meta_json`；`inference.pipeline.pending_reports`；`main_window.show_batch_upload_page(task)`（已存在于 `ui/main_window.py:514`）。
- Produces: `BatchUploadEntryPage(main_window)` 页面（含 `refresh_sessions()` 方法）；导航项 `("batch_upload", "批量上传")`，页面键 `"batch_upload"`。每行数据结构 `{"id": session_id, "name": str, "pending": int}`。

- [ ] **Step 1: 写失败测试**

新建 `tests/test_batch_upload_entry.py`：

```python
import json
from pathlib import Path

import pytest
from PIL import Image

from storage import paths

pytestmark = pytest.mark.usefixtures("test_data")


def _make_session(name: str, *, with_image: bool = True, csv_uploaded: bool = True):
    session_dir = Path(paths.ensure_dir(paths.session_dir(name)))
    (session_dir / "meta.json").write_text(
        json.dumps({"mission_name": f"任务-{name}"}), encoding="utf-8")
    if with_image:
        images_dir = session_dir / "images"
        images_dir.mkdir(exist_ok=True)
        Image.new("RGB", (8, 8), (0, 0, 255)).save(images_dir / "s.png")
    csv_path = session_dir / "data.csv"
    csv_path.write_text(
        "timestamp,sensor_id,data_type,value,unit,is_uploaded\n"
        f"2026-12-20T00:00:00,temperature,environmental,25,C,{'True' if csv_uploaded else 'False'}\n",
        encoding="utf-8")


@pytest.fixture
def entry(test_data):
    from PyQt6.QtWidgets import QApplication

    from ui.batch_upload import BatchUploadEntryPage

    qapp = QApplication.instance() or QApplication([])
    page = BatchUploadEntryPage(None)
    yield qapp, page
    page.close()


def test_lists_sessions_with_pending_counts(entry):
    qapp, page = entry
    _make_session("full", with_image=False, csv_uploaded=True)
    _make_session("todo", with_image=True, csv_uploaded=False)
    page.refresh_sessions()
    assert page.table.rowCount() == 2
    names = {page.table.item(r, 0).text() for r in range(2)}
    assert names == {"full", "todo"}


def test_open_navigates_to_batch_upload_page(entry, monkeypatch):
    qapp, page = entry
    _make_session("solo", with_image=False, csv_uploaded=False)
    page.refresh_sessions()
    page.table.selectRow(0)
    navigated = []
    monkeypatch.setattr(page, "main_window",
                        type("MW", (), {"show_batch_upload_page": staticmethod(
                            lambda task: navigated.append(task))})())
    page.open_selected()
    assert navigated and navigated[0]["id"] == "solo"
    assert navigated[0]["mission_name"] == "任务-solo"
```

注意 `_make_session` 的 `with_image` 用显式 mkdir + save 两步，避免表达式短路陷阱；`entry` fixture 依赖 Task 3 Step 0 已移入 conftest 的 `test_data`。会话列表在每次 `refresh_sessions()` 时扫描，因此先造数据再刷新即可。

- [ ] **Step 2: 运行测试确认失败**

Run: `pytest tests/test_batch_upload_entry.py -v`
Expected: FAIL，`ImportError: cannot import name 'BatchUploadEntryPage'`

- [ ] **Step 3: 实现**

`ui/batch_upload.py` 文件末尾追加：

```python
class BatchUploadEntryPage(QWidget):
    """批量上传入口：列出本地会话与待上传数量，选择后进入批量上传页。"""

    def __init__(self, main_window):
        super().__init__()
        self.main_window = main_window
        self.setObjectName("batchUploadEntryPage")
        self.setStyleSheet("QWidget#batchUploadEntryPage { background: transparent; }")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(*PAGE_MARGINS)
        layout.setSpacing(PAGE_SPACING)

        title = QLabel("批量上传")
        title.setObjectName("pageTitle")
        title.setStyleSheet(page_title_style())
        layout.addWidget(title)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["会话", "任务名", "待上传", "操作"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)  # type: ignore
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.doubleClicked.connect(lambda _index: self.open_selected())
        layout.addWidget(self.table, 1)

        actions = QHBoxLayout()
        self.btn_refresh = QPushButton("刷新")
        self.btn_refresh.setFixedHeight(32)
        self.btn_refresh.setStyleSheet(card_button_style("secondary"))
        self.btn_refresh.clicked.connect(self.refresh_sessions)
        actions.addWidget(self.btn_refresh)
        self.btn_open = QPushButton("进入批量上传")
        self.btn_open.setFixedHeight(32)
        self.btn_open.setStyleSheet(card_button_style("primary"))
        self.btn_open.clicked.connect(self.open_selected)
        actions.addWidget(self.btn_open)
        actions.addStretch()
        layout.addLayout(actions)

        self.refresh_sessions()

    def _session_rows(self) -> list[dict]:
        root = paths.data_root()
        if not os.path.isdir(root):
            return []
        rows = []
        for name in sorted(os.listdir(root)):
            directory = os.path.join(root, name)
            if not os.path.isdir(directory):
                continue
            has_images = os.path.isdir(paths.images_dir(name))
            has_csv = os.path.isfile(paths.data_csv(name))
            if not (has_images or has_csv):
                continue
            pending = self._pending_count(name)
            mission_name = name
            try:
                meta = json.loads(Path(paths.meta_json(name)).read_text(encoding="utf-8"))
                mission_name = meta.get("mission_name") or name
            except (OSError, ValueError):
                pass
            rows.append({"id": name, "name": mission_name, "pending": pending})
        return rows

    @staticmethod
    def _pending_count(session_id: str) -> int:
        pending = len(pending_reports(session_id))
        csv_file = paths.data_csv(session_id)
        if os.path.isfile(csv_file):
            try:
                with open(csv_file, "r", encoding="utf-8") as stream:
                    for row in csv.DictReader(stream):
                        if row.get("is_uploaded", "False").strip().lower() != "true":
                            pending += 1
            except OSError:
                pass
        images_dir = paths.images_dir(session_id)
        status_file = paths.images_status_json(session_id)
        status = {}
        try:
            status = json.loads(Path(status_file).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        if os.path.isdir(images_dir):
            for name in os.listdir(images_dir):
                if name.lower().endswith((".jpg", ".png", ".jpeg")) \
                        and not status.get(name, {}).get("uploaded", False):
                    pending += 1
        return pending

    def refresh_sessions(self):
        rows = self._session_rows()
        self.table.setRowCount(len(rows))
        for row_index, row in enumerate(rows):
            self.table.setItem(row_index, 0, QTableWidgetItem(row["id"]))
            self.table.setItem(row_index, 1, QTableWidgetItem(row["name"]))
            self.table.setItem(row_index, 2, QTableWidgetItem(str(row["pending"])))
            self.table.setItem(row_index, 3, QTableWidgetItem("双击或点「进入批量上传」"))

    def open_selected(self):
        row = self.table.currentRow()
        if row < 0 or self.main_window is None:
            return
        task = {"id": self.table.item(row, 0).text(),
                "mission_name": self.table.item(row, 1).text()}
        self.main_window.show_batch_upload_page(task)
```

需要的导入已在文件头部（`os, csv, json, paths, pending_reports, PAGE_MARGINS 等`），仅 `Path` 需要在顶部补 `from pathlib import Path`；`QTableWidgetItem` / `QHeaderView` 已导入。

`ui/main_window.py`：

1. `NAV_ITEMS` 在 `("upload", "上传")` 后加 `("batch_upload", "批量上传")`；`_NAV_ICONS` 加 `"batch_upload": "⇉"`。
2. `_create_page` 在 `if name == "upload":` 分支后加：

```python
        if name == "batch_upload":
            from ui.batch_upload import BatchUploadEntryPage
            self.batch_upload_entry_page = BatchUploadEntryPage(self)
            return self.batch_upload_entry_page
```

- [ ] **Step 4: 运行测试确认通过**

Run: `pytest tests/test_batch_upload_entry.py tests/test_main_window_shell.py tests/test_secondary_pages_theme.py -v`
Expected: 全部 PASS（`test_main_window_shell` 若断言导航项数量/文案，更新期望为 7 项）。

- [ ] **Step 5: Commit**

```bash
git add ui/batch_upload.py ui/main_window.py tests/test_batch_upload_entry.py
git commit -m "feat: 批量上传导航入口页"
```

---

### Task 6: 云端下载引导式对话框

**Files:**
- Modify: `ui/model_panel.py:313-370`（`_build_cloud_dialog` 改为两步 `QStackedWidget` 流程）与 `ui/model_panel.py:820-824`（`_select_cloud_algorithm` 选完算法后自动进入第二步）、`ui/model_panel.py:557-597`（`_populate` 更新精度说明标签）
- Test: `tests/test_inference_edge.py` 中 `test_cloud_discovery_downloads_only_selected_pytorch_archive` 追加两处断言

**Interfaces:**
- Consumes: 现有 `refresh_cloud_algorithms` / `_select_cloud_algorithm` / `refresh_manifest` / `_populate` / `_update_controls` / `download_selected`；既有测试依赖的控件名 `cloud_algorithms`、`precision_selector`、`download_button`、`cancel_button` 保持不变。
- Produces: `ModelPanel.cloud_stack`（`QStackedWidget`，第 0 页选算法、第 1 页选精度并下载）；`ModelPanel.variant_label`（当前精度变体的说明：大小 / Top-1 / 参考延迟 / 格式与后端）；`back_button`（返回第一步）。

- [ ] **Step 1: 写失败测试**

在 `tests/test_inference_edge.py` 的 `test_cloud_discovery_downloads_only_selected_pytorch_archive` 中，`panel.cloud_algorithms.activated.emit(0)` 与 `finish()` 之后、`assert panel.algorithm_id.text() == ALGORITHM` 之前插入：

```python
    assert panel.cloud_stack.currentIndex() == 1
```

并在测试末尾（`assert not panel.precision_selector.isEnabled()` 之后）追加：

```python
    panel.back_button.click()
    assert panel.cloud_stack.currentIndex() == 0
```

- [ ] **Step 2: 运行测试确认失败**

Run: `pytest tests/test_inference_edge.py::test_cloud_discovery_downloads_only_selected_pytorch_archive -v`
Expected: FAIL，`AttributeError: 'ModelPanel' object has no attribute 'cloud_stack'`

- [ ] **Step 3: 实现**

`ui/model_panel.py` 的 `_build_cloud_dialog` 整体替换为：

```python
    def _build_cloud_dialog(self):
        """云端下载对话框：非模态、引导式两步（选算法 → 选精度并下载）。"""
        t = tokens()
        dialog = QDialog(self)
        dialog.setWindowTitle("云端下载")
        dialog.setModal(False)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(16)

        self.cloud_stack = QStackedWidget()

        # 第一步：选择云端算法
        step1 = QWidget()
        step1_layout = QVBoxLayout(step1)
        step1_layout.setSpacing(12)
        heading1 = QLabel("第一步：从云端选择算法")
        heading1.setStyleSheet(f"font-size: 16px; font-weight: 600; color: {t.text};")
        step1_layout.addWidget(heading1)
        catalog_label = QLabel("云端算法")
        catalog_label.setStyleSheet(f"color: {t.text_muted};")
        step1_layout.addWidget(catalog_label)
        self.cloud_algorithms = _model_selector("云端算法")
        self.cloud_algorithms.setPlaceholderText("选择云端算法")
        self.cloud_algorithms.activated.connect(self._select_cloud_algorithm)
        step1_layout.addWidget(self.cloud_algorithms)
        note1 = QLabel("选中算法后会自动列出可下载的精度版本。")
        note1.setWordWrap(True)
        note1.setStyleSheet(f"color: {t.text_muted}; font-size: 12px;")
        step1_layout.addWidget(note1)
        step1_layout.addStretch()
        self.cloud_stack.addWidget(step1)

        # 第二步：选择精度并下载
        step2 = QWidget()
        step2_layout = QVBoxLayout(step2)
        step2_layout.setSpacing(12)
        heading2 = QLabel("第二步：选择精度并下载")
        heading2.setStyleSheet(f"font-size: 16px; font-weight: 600; color: {t.text};")
        step2_layout.addWidget(heading2)
        precision_label = QLabel("模型精度")
        precision_label.setStyleSheet(f"color: {t.text_muted};")
        self.precision_selector = _model_selector(precision_label.text())
        self.precision_selector.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.precision_selector.currentIndexChanged.connect(self._select_precision)
        precision_label.setBuddy(self.precision_selector)
        step2_layout.addWidget(precision_label)
        step2_layout.addWidget(self.precision_selector)
        self.variant_label = QLabel("—")
        self.variant_label.setWordWrap(True)
        self.variant_label.setStyleSheet(f"color: {t.text_muted}; font-size: 12px;")
        step2_layout.addWidget(self.variant_label)
        self.download_button = QPushButton("下载选中项")
        self.download_button.clicked.connect(self.download_selected)
        self.cancel_button = QPushButton("取消下载")
        self.cancel_button.setEnabled(False)
        self.cancel_button.clicked.connect(self.cancel_download)
        self.back_button = QPushButton("返回")
        self.back_button.clicked.connect(lambda: self.cloud_stack.setCurrentIndex(0))
        close_button = QPushButton("关闭")
        close_button.clicked.connect(dialog.close)
        buttons = QHBoxLayout()
        buttons.setSpacing(12)
        buttons.addWidget(self.download_button)
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.back_button)
        buttons.addStretch()
        buttons.addWidget(close_button)
        step2_layout.addLayout(buttons)
        note2 = QLabel("一次只下载一个模型；下载进度与详情显示在主页面底部状态条。")
        note2.setWordWrap(True)
        note2.setStyleSheet(f"color: {t.text_muted}; font-size: 12px;")
        step2_layout.addWidget(note2)
        step2_layout.addStretch()
        self.cloud_stack.addWidget(step2)

        layout.addWidget(self.cloud_stack)
        self.cloud_dialog = dialog
```

`_select_cloud_algorithm` 改为（选中算法后刷新清单并进入第二步）：

```python
    def _select_cloud_algorithm(self, index):
        algorithm_id = self.cloud_algorithms.itemData(index)
        if algorithm_id:
            self.algorithm_id.setText(algorithm_id)
            self.cloud_stack.setCurrentIndex(1)
            self.refresh_manifest()
```

`_populate` 在 `self._refresh_cards()` 之前加变体说明刷新：

```python
        self._update_variant_label()
```

类中新增：

```python
    def _update_variant_label(self):
        if not hasattr(self, "variant_label"):
            return
        entry = self._selected() if self._matches_algorithm() else None
        if not entry:
            self.variant_label.setText("—")
            return
        parts = []
        if entry.get("file_size"):
            parts.append(f"大小 {_format_bytes(entry['file_size'])}")
        if entry.get("top1") is not None:
            parts.append(f"Top-1 {entry['top1']:.1%}")
        if entry.get("latency_ms_ref") is not None:
            parts.append(f"参考延迟 {entry['latency_ms_ref']:.0f} ms")
        parts.append(f"{entry.get('format') or '未知格式'} / {entry.get('backend') or '未知后端'}")
        self.variant_label.setText(" · ".join(parts))
```

`QStackedWidget` / `QWidget` 已在文件头部 PyQt6.QtWidgets 导入列表中（确认 `QStackedWidget`；若无则在第 10-15 行导入列表补上）。

- [ ] **Step 4: 运行测试确认通过**

Run: `pytest tests/test_inference_edge.py tests/test_model_panel_cards.py tests/test_model_panel_layout.py -v`
Expected: 全部 PASS。注意既有测试 `panel.download_button.click()` 发生在第二步页面上（`activated.emit(0)` 已自动切页），`download_selected` 逻辑未变。

- [ ] **Step 5: Commit**

```bash
git add ui/model_panel.py tests/test_inference_edge.py
git commit -m "feat: 云端下载改为两步引导式对话框"
```

---

### Task 7: 全量回归与收尾

**Files:** 无新增；只跑全量测试。

- [ ] **Step 1: 全量测试**

Run: `pytest -v`
Expected: 全部 PASS。若有与本计划无关的既有失败，先在未修改代码上复跑确认是既有问题，再如实报告，不在本计划内修复。

- [ ] **Step 2: 手动冒烟（可选，需桌面环境）**

启动应用（`python main.py` 或项目既有入口），确认：算法页工具条出现「批量标注」；导航出现「批量上传」；云端下载对话框为两步引导；上传页选择文件后显示标注状态。

- [ ] **Step 3: Commit（如有测试期望微调）**

```bash
git status --short
# 若有未提交的测试期望修正：
git add -A && git commit -m "test: 统一标注/上传重构回归修正"
```

---

## Deferred（本次不做，已与用户确认）

- 云端 `/inference` 上报的标签类别固定「病虫害」、`source` 固定 `ai`：手动标注在云端被记为 AI 来源。后端后续可在 `InferenceReportRequest` 增加 `source` 字段并泛化 `tag_category`。
- 云端 `upload-file` 直接接收标注字段（省一次 `/inference` 往返）。
- 算法卡片挂载/卸载/删除已存在；「批处理」（多模型批量推理对比）另行立项。
