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


def test_close_cancels_running_batch_worker(env, monkeypatch):
    import threading
    from ui.annotation_dialog import AnnotationDialog

    class FakeEngine:
        active = {"arch": "resnet50", "precision": "fp32"}

        def loaded_models(self):
            return []

    import inference.engine as engine_module
    monkeypatch.setattr(engine_module, "_engine", FakeEngine())
    release = threading.Event()
    calls = []

    def slow_annotation(session_id, image_path, model_key=None):
        calls.append(image_path)
        release.wait(3)
        return None

    monkeypatch.setattr("ui.annotation_dialog.save_algorithm_annotation", slow_annotation)
    _make_session_images(2)
    dialog = AnnotationDialog(None)
    dialog.session_selector.setCurrentIndex(0)
    dialog.refresh_table()
    dialog.batch_annotate()
    assert dialog.worker is not None and dialog.worker.isRunning()
    release.set()
    dialog.close()
    assert not dialog.worker.isRunning()


def test_batch_annotate_confirms_before_overwriting(env, monkeypatch):
    """批量标注会覆盖已有标注（含手动）——执行前必须确认，拒绝则原样保留。"""
    from types import SimpleNamespace
    from PyQt6.QtWidgets import QMessageBox

    import inference.engine as engine_module

    _make_session_images(1)
    image_path = str(Path(paths.images_dir(SESSION)) / "img0.png")
    save_manual_annotation(SESSION, image_path, "纹枯病")

    # 假装有活动模型（通过无模型拦截；批量 worker 不会被真正启动）
    fake = SimpleNamespace(active={"arch": "vit_b16"}, loaded_models=lambda: [])
    monkeypatch.setattr(engine_module, "_engine", fake)

    asked = []
    monkeypatch.setattr(
        QMessageBox, "question",
        lambda *a, **k: asked.append(a[2]) or QMessageBox.StandardButton.No)

    qapp, dialog = _open_dialog(env)
    dialog.session_selector.setCurrentIndex(0)
    dialog.refresh_table()
    dialog.batch_annotate()

    assert asked and "已有标注" in asked[0]
    saved = json.loads(
        Path(paths.inference_json(SESSION, "img0.png")).read_text(encoding="utf-8"))
    assert saved["source"] == "manual"  # 拒绝 → 手动标注未被覆盖
    dialog.close()
