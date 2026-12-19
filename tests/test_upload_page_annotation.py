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
