"""本地数据页面（ui/local_data_page.py）行为测试。"""
import importlib
import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from PyQt6.QtWidgets import QApplication, QListWidget
from PIL import Image

SESSION = "sess-local"
CSV_HEADER = "timestamp,sensor_id,data_type,value,unit,is_uploaded"


@pytest.fixture
def env(test_data):
    """造一个会话：两行 CSV（一行未上传）、两张图片（一张已上传）。"""
    from storage import paths

    images_dir = Path(paths.ensure_dir(paths.images_dir(SESSION)))
    Image.new("RGB", (16, 16), (10, 200, 10)).save(images_dir / "photo_rgb.png")
    Image.new("RGB", (16, 16), (10, 10, 200)).save(images_dir / "photo_nir.png")
    (images_dir / "photo_rgb.png").parent.parent  # images dir 存在
    csv_file = Path(paths.data_csv(SESSION))
    csv_file.write_text(
        f"{CSV_HEADER}\n"
        "2026-12-20 10:00:00,temperature,environmental,25.5,℃,False\n"
        "2026-12-20 10:01:00,humidity,environmental,60.0,%,True\n",
        encoding="utf-8",
    )
    Path(paths.meta_json(SESSION)).write_text(
        json.dumps({"mission_name": "测试任务"}), encoding="utf-8")
    Path(paths.images_status_json(SESSION)).write_text(
        json.dumps({"photo_nir.png": {"uploaded": True,
                                      "upload_time": "2026-12-20T00:00:00"}}),
        encoding="utf-8")
    return test_data


@pytest.fixture
def page(env):
    from ui.local_data_page import LocalDataPage

    qapp = QApplication.instance() or QApplication([])
    page = LocalDataPage(None)
    assert page.session_selector.count() >= 1
    yield page
    # 等待 worker 线程真正退出，避免销毁仍在运行的 QThread 破坏后续用例的 Qt 状态
    worker = page._worker
    if worker is not None:
        worker.wait(5000)
    page.close()
    page.deleteLater()
    qapp.processEvents()


def _finish_page(page, timeout=5):
    """等待页面上传 worker 结束（processEvents 轮询，同 test_inference_edge）。"""
    qapp = QApplication.instance()
    deadline = time.monotonic() + timeout
    while page.busy and time.monotonic() < deadline:
        qapp.processEvents()
        time.sleep(0.005)
    assert not page.busy


def _uploaded_flags(item):
    from PyQt6.QtCore import Qt

    return bool(item.flags() & Qt.ItemFlag.ItemIsEditable)


# ---- 1. 会话选择器与数值表 ----
def test_session_selector_lists_sessions_and_numeric_table(env, page):
    selector = page.session_selector
    assert selector.count() == 1
    assert selector.itemText(0) == "测试任务"
    assert selector.itemData(0) == SESSION

    table = page.numeric_table
    assert table.rowCount() == 2
    assert table.item(0, 1).text() == "temperature"
    assert table.item(1, 1).text() == "humidity"

    # 未上传行：数值/单位可编辑，其余列只读
    assert _uploaded_flags(table.item(0, 2))
    assert _uploaded_flags(table.item(0, 3))
    assert not _uploaded_flags(table.item(0, 0))
    assert not _uploaded_flags(table.item(0, 1))
    assert not _uploaded_flags(table.item(0, 4))
    assert table.item(0, 4).text() == "未上传"

    # 已上传行：整行只读
    for col in range(5):
        assert not _uploaded_flags(table.item(1, col))
    assert table.item(1, 4).text() == "已上传"


# ---- 2. 数值上传 ----
def test_numeric_upload_sends_edited_value_and_updates_csv(env, page, monkeypatch):
    import ui.local_data_page as ldp

    calls = []

    def fake_upload_numeric(**kwargs):
        calls.append(kwargs)
        return {"code": 200}

    monkeypatch.setattr(ldp, "upload_numeric_data", fake_upload_numeric)

    page.numeric_table.item(0, 2).setText("30.1")
    page.btn_upload_all.click()
    _finish_page(page)

    assert calls == [{
        "session_id": SESSION,
        "data_subtype": "temperature",
        "data_value": "30.1",
    }]

    from storage import paths

    text = Path(paths.data_csv(SESSION)).read_text(encoding="utf-8")
    lines = [line for line in text.strip().splitlines() if line]
    assert lines[0] == CSV_HEADER
    assert "2026-12-20 10:00:00,temperature,environmental,30.1,℃,True" in lines[1]
    assert lines[2].endswith(",True")

    assert page.numeric_table.item(0, 4).text() == "已上传"
    assert not _uploaded_flags(page.numeric_table.item(0, 2))


# ---- 3. 图片列表与手动标注 ----
def test_image_list_detail_and_manual_annotation(env, page, monkeypatch):
    from storage import paths

    page.tabs.setCurrentWidget(page.images_tab)
    page.image_list.setCurrentRow(0)
    assert page.image_list.count() == 2
    assert page.image_list.movement() == QListWidget.Movement.Static  # 缩略图不可拖动
    assert page.image_list.currentItem().text() == ""  # 文件名不显示在缩略图内
    assert page.image_list.currentItem().toolTip() == "photo_nir.png"
    assert page._current_image() == "photo_nir.png"  # 排序后 nir 在前

    page.image_list.setCurrentRow(1)
    assert page._current_image() == "photo_rgb.png"
    assert page.detail_name.text() == "photo_rgb.png"
    assert not page.image_preview.pixmap().isNull()  # 右侧显示大图预览
    assert page.badge_upload.text() == "未上传"
    assert page.badge_annotation.text() == "未标注"

    monkeypatch.setattr(
        "PyQt6.QtWidgets.QInputDialog.getText", lambda *a, **k: ("稻曲病", True))
    page.btn_manual.click()

    saved = json.loads(
        Path(paths.inference_json(SESSION, "photo_rgb.png")).read_text(encoding="utf-8"))
    assert saved["source"] == "manual"
    assert saved["result"]["label"] == "稻曲病"

    assert page.badge_annotation.text() == "本地已标注"
    assert "稻曲病" in page.detail_annotation_content.text()


def test_manual_annotation_rejects_empty_label(env, page, monkeypatch):
    monkeypatch.setattr(
        "PyQt6.QtWidgets.QInputDialog.getText", lambda *a, **k: ("", True))
    warned = []
    monkeypatch.setattr("PyQt6.QtWidgets.QMessageBox.warning",
                        lambda *a, **k: warned.append(k) or warned.append(a))
    page.image_list.setCurrentRow(1)
    page.btn_manual.click()
    assert warned  # 弹出空标签警告
    from storage import paths

    assert not Path(paths.inference_json(SESSION, "photo_rgb.png")).exists()


# ---- 4. 图片上传 ----
def test_image_upload_reports_and_marks_uploaded(env, page, monkeypatch):
    import ui.local_data_page as ldp
    from storage import paths

    uploads = []

    def fake_upload_file(**kwargs):
        uploads.append(kwargs)
        return {"code": 200, "data": {"data_id": "raw-x"}}

    reports = []

    def fake_report(session_id, image, raw_data_id=None):
        reports.append((session_id, image, raw_data_id))
        return True

    monkeypatch.setattr(ldp, "upload_file_data", fake_upload_file)
    monkeypatch.setattr(ldp, "report_image", fake_report)

    page.tabs.setCurrentWidget(page.images_tab)
    page.image_list.setCurrentRow(1)  # photo_rgb.png（未上传）
    page.btn_upload_image.click()
    _finish_page(page)

    assert len(uploads) == 1
    assert uploads[0]["session_id"] == SESSION
    assert uploads[0]["file_path"].endswith("photo_rgb.png")
    assert uploads[0]["data_subtype"] == "rgb"
    assert reports == [(SESSION, "photo_rgb.png", "raw-x")]

    status = json.loads(
        Path(paths.images_status_json(SESSION)).read_text(encoding="utf-8"))
    assert status["photo_rgb.png"]["uploaded"] is True
    assert not page.btn_upload_image.isEnabled()
    assert page.badge_upload.text() == "已上传"


def test_image_upload_guesses_nir_subtype(env, page, monkeypatch):
    import ui.local_data_page as ldp

    uploads = []
    monkeypatch.setattr(ldp, "upload_file_data",
                        lambda **kwargs: uploads.append(kwargs)
                        or {"code": 200, "data": {"data_id": "raw-y"}})
    monkeypatch.setattr(ldp, "report_image", lambda *a, **k: True)

    page.tabs.setCurrentWidget(page.images_tab)
    page._image_status = {}  # 视 photo_nir.png 为未上传
    page.image_list.setCurrentRow(1)
    page.image_list.setCurrentRow(0)  # photo_nir.png
    page.btn_upload_image.click()
    _finish_page(page)

    assert uploads and uploads[0]["data_subtype"] == "nir"


# ---- 5. 导航接线与旧页面删除 ----
def test_navigation_wiring_and_upload_window_removed(test_data, qapp):
    import ui.main_window as main_window_mod
    from ui.local_data_page import LocalDataPage
    from ui.main_window import MainWindow, NAV_ITEMS

    assert ("upload", "本地数据") in NAV_ITEMS
    # _create_page 仅把页面挂到 self 属性上，用轻量替身避免构造完整主窗口
    holder = SimpleNamespace()
    page = MainWindow._create_page(holder, "upload")
    assert isinstance(page, LocalDataPage)
    assert holder.local_data_page is page
    page.deleteLater()
    QApplication.instance().processEvents()
    assert not hasattr(MainWindow, "show_upload_page")
    assert not hasattr(main_window_mod, "show_upload_page")

    with pytest.raises(ModuleNotFoundError):
        importlib.import_module("ui.upload_window")


# ---- 6. 权限拒绝 ----
def test_permission_denied_blocks_uploads(env, page, monkeypatch):
    import ui.local_data_page as ldp

    state = SimpleNamespace(can_upload=lambda: False, revoke_reason="测试拒绝")
    monkeypatch.setattr(ldp, "get_cloud_state", lambda: state)

    numeric_calls, file_calls = [], []

    def fail_numeric(**kwargs):
        numeric_calls.append(kwargs)
        return {"code": 200}

    def fail_file(**kwargs):
        file_calls.append(kwargs)
        return {"code": 200, "data": {"data_id": "raw-z"}}

    monkeypatch.setattr(ldp, "upload_numeric_data", fail_numeric)
    monkeypatch.setattr(ldp, "upload_file_data", fail_file)

    warnings = []
    monkeypatch.setattr("PyQt6.QtWidgets.QMessageBox.warning",
                        lambda *a, **k: warnings.append((a, k)))

    page.btn_upload_all.click()
    assert QApplication.instance()
    QApplication.instance().processEvents()
    assert numeric_calls == []
    assert warnings and "测试拒绝" in str(warnings[-1])

    page.tabs.setCurrentWidget(page.images_tab)
    page.image_list.setCurrentRow(1)
    page.btn_upload_image.click()
    QApplication.instance().processEvents()
    assert file_calls == []
