"""算法卡片「用此算法标注」与任务卡片「分配标注模型」的 UI 测试。"""

import json
import time
from pathlib import Path

import pytest
from PyQt6.QtWidgets import QApplication

from inference.manifest import algorithm_name, load_cached_manifest
from inference.model_ref import format_key
from storage import paths

ALG = "alg-test"
ALG_NAME = "水稻识别"
KEY = (ALG, "resnet50", "fp32")

_CONFIG = {
    "arch": "resnet50", "precision": "fp32", "format": "onnx", "backend": "cpu",
    "input": {"width": 2, "height": 2, "layout": "NCHW", "dtype": "float32", "color": "RGB",
              "mean": [0, 0, 0], "std": [1, 1, 1]},
    "classes": ["red", "green"], "class_names_zh": {}, "threshold": 0.8,
}


def _install_fake(key=KEY, name=ALG_NAME):
    """直接落盘一个"已安装"的模型唯一对象与按算法清单缓存（不涉及 ONNX）。"""
    algorithm_id, arch, precision = key
    directory = Path(paths.model_dir(key))
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "config.json").write_text(json.dumps(_CONFIG), encoding="utf-8")
    (directory / "model.onnx").write_bytes(b"weights")
    (directory / ".installation.json").write_text(json.dumps(
        {"algorithm_id": algorithm_id, "sha256": "0" * 64, "files": {}}), encoding="utf-8")
    manifest = {"schema_version": "1.0", "algorithm_id": algorithm_id, "name": name,
                "models": [], "updated_at": "2026-12-21T00:00:00Z", "deployed_model": None}
    Path(paths.manifest_cache_json(algorithm_id)).write_text(json.dumps(manifest), encoding="utf-8")
    return key


class FakeEngine:
    """内存版推理引擎桩：loaded_models 可控，load_model 只改内存状态。"""

    load_info = None

    def __init__(self, loaded_keys=()):
        self.loaded_keys = {tuple(k) for k in loaded_keys}

    def stats(self, reset: bool = False):
        return {"total": 0, "mean_latency_ms": 0.0, "p95_latency_ms": 0.0,
                "alert_count": 0, "last": None}

    def loaded_models(self):
        return [{"key": key, "model": format_key(key), "algorithm_id": key[0],
                 "arch": key[1], "precision": key[2], "loaded_at": "t"}
                for key in self.loaded_keys]

    @property
    def active(self):
        return None

    def load_model(self, key):
        self.loaded_keys.add(tuple(key))
        return {"model": format_key(tuple(key))}


class FakeDialog:
    instances = []

    def __init__(self, main_window=None, parent=None, initial_model_key=None):
        self.initial_model_key = initial_model_key
        FakeDialog.instances.append(self)

    def show(self):
        pass

    def raise_(self):
        pass

    def activateWindow(self):
        pass


@pytest.fixture
def panel(qapp, monkeypatch):
    from ui.model_panel import ModelPanel

    _install_fake()
    engine = FakeEngine()
    panel = ModelPanel(None)
    panel.engine = engine
    panel._populate()
    yield panel, engine
    panel.close()


# ---------------------------------------------------------------------------
# 算法卡片：算法 ID 展示 + 「用此算法标注」
# ---------------------------------------------------------------------------

def test_model_card_shows_algorithm_id_and_annotate_button(panel):
    from PyQt6.QtWidgets import QLabel, QPushButton

    panel, _engine = panel
    panel._populate()
    assert KEY in panel.cards
    card = panel.cards[KEY]
    texts = [c.text() for c in card.findChildren(QLabel)]
    assert any("算法ID" in text and ALG in text for text in texts)
    buttons = [c.text() for c in card.findChildren(QPushButton)]
    assert "用此算法标注" in buttons


def test_annotate_button_loads_model_then_opens_dialog_preselected(panel, monkeypatch):
    import ui.annotation_dialog as annotation_dialog_mod

    panel, engine = panel
    assert KEY not in {tuple(item["key"]) for item in engine.loaded_models()}
    monkeypatch.setattr(annotation_dialog_mod, "AnnotationDialog", FakeDialog)
    FakeDialog.instances.clear()

    panel._annotate_with_model(KEY)

    assert KEY in engine.loaded_keys  # 未加载 → 先加载
    assert FakeDialog.instances, "应打开批量标注对话框"
    assert FakeDialog.instances[-1].initial_model_key == KEY


def test_annotate_button_reports_load_failure(panel, monkeypatch):
    import ui.annotation_dialog as annotation_dialog_mod

    panel, engine = panel

    def broken_load(key):
        raise RuntimeError("ONNX 损坏")

    engine.load_model = broken_load
    monkeypatch.setattr(annotation_dialog_mod, "AnnotationDialog", FakeDialog)
    FakeDialog.instances.clear()

    panel._annotate_with_model(KEY)

    assert "加载模型失败" in panel.message.text()
    assert FakeDialog.instances == []


def test_annotation_dialog_preselects_initial_model(qapp, monkeypatch):
    import ui.annotation_dialog as annotation_dialog_mod

    _install_fake()
    engine = FakeEngine(loaded_keys=[KEY])
    monkeypatch.setattr(annotation_dialog_mod, "get_engine", lambda: engine)

    dialog = annotation_dialog_mod.AnnotationDialog(None, initial_model_key=KEY)
    assert dialog.model_selector.currentData() == KEY
    assert ALG_NAME in dialog.windowTitle()
    dialog.close()


def test_algorithm_name_falls_back_to_id(tmp_path, monkeypatch):
    monkeypatch.setenv("GREEN_TRACKER_DATA_DIR", str(tmp_path / "data"))
    assert algorithm_name("ghost-alg") == "ghost-alg"
    manifest = {"schema_version": "1.0", "algorithm_id": "named-alg", "name": "有名字的算法",
                "models": [], "deployed_model": None}
    cache = Path(paths.manifest_cache_json("named-alg"))
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(manifest), encoding="utf-8")
    assert algorithm_name("named-alg") == "有名字的算法"
    assert load_cached_manifest("named-alg").get("name") == "有名字的算法"


# ---------------------------------------------------------------------------
# 任务卡片：分配实时打标模型（持久化 + 恢复 + 采集传参）
# ---------------------------------------------------------------------------

def _task_card(session_id="s-assign"):
    from ui.collection_monitor import TaskCard

    data_dir = str(paths.session_dir(session_id))
    return TaskCard(session_id, "测试任务", data_dir)


def test_task_card_assign_persists_to_session_meta(qapp):
    from storage.batch import SessionStore

    card = _task_card()
    card.set_model_key(KEY, persist=True)
    assert card.model_key == KEY
    meta = SessionStore(card.session_id, card.session_name).read_meta()
    assert meta["annotate_model"] == format_key(KEY)

    rebuilt = _task_card()  # 重建卡片（模拟重启）应从 meta.json 恢复
    assert rebuilt.model_key == KEY
    assert KEY[1] in rebuilt.btn_model.text() and KEY[2].upper() in rebuilt.btn_model.text()
    rebuilt.close()


def test_task_card_clear_assignment_removes_meta(qapp):
    from storage.batch import SessionStore

    card = _task_card()
    card.set_model_key(KEY, persist=True)
    card.set_model_key(None, persist=True)
    assert card.model_key is None
    assert card.btn_model.text() == "分配标注模型"
    assert "annotate_model" not in SessionStore(card.session_id, card.session_name).read_meta()


def test_task_card_restore_ignores_invalid_meta(qapp):
    from storage.batch import SessionStore

    card = _task_card()
    store = SessionStore(card.session_id, card.session_name)
    store.ensure()
    meta = store.read_meta()
    meta["annotate_model"] = "not-a-valid-name"
    store.write_meta(meta)

    rebuilt = _task_card()
    assert rebuilt.model_key is None  # 非法分配安全忽略
    rebuilt.close()


def test_task_card_collect_uses_assigned_model(qapp, monkeypatch):
    calls = []

    class FakeCollector:
        def __init__(self, session_id, session_name="", file_subtype=None, **kwargs):
            calls.append(("init", session_id))

        def prepare(self):
            pass

        def collect_once(self, model_key=None):
            calls.append(model_key)
            return 0

    # TaskCard._collect_loop 内 `from device.collector import SessionCollector`，
    # 因此打桩目标是 device.collector 模块属性。
    monkeypatch.setattr("device.collector.SessionCollector", FakeCollector)

    card = _task_card()
    card.set_model_key(KEY)
    card.start()
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline and KEY not in calls:
        QApplication.processEvents()
        time.sleep(0.02)
    card.stop()

    assert ("init", card.session_id) in calls
    assert KEY in calls  # 采集循环把分配的模型唯一对象传给推理链路
    card.close()