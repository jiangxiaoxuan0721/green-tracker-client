"""本地数据页增强功能测试：状态筛选、手动添加/导入上传与已上传数据清理。"""
from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from PIL import Image
from PyQt6.QtWidgets import QApplication

from storage import cleanup_uploaded_data, inspect_storage, paths
from ui.local_data_page import LocalDataPage, _AddNumericDialog, _open_local_directory

SESSION = "sess-manage"
CSV_HEADER = "timestamp,sensor_id,data_type,value,unit,is_uploaded"


def _finish(page: LocalDataPage, timeout: float = 5.0) -> None:
    qapp = QApplication.instance()
    deadline = time.monotonic() + timeout
    while page.busy and time.monotonic() < deadline:
        qapp.processEvents()
        time.sleep(0.005)
    assert not page.busy


@pytest.fixture
def seed(test_data):
    images_dir = Path(paths.ensure_dir(paths.images_dir(SESSION)))
    Image.new("RGB", (24, 24), (20, 180, 20)).save(images_dir / "pending_rgb.png")
    Image.new("RGB", (24, 24), (20, 20, 200)).save(images_dir / "done_rgb.png")
    Image.new("RGB", (24, 24), (200, 20, 20)).save(images_dir / "done_keep_inf.png")

    csv_file = Path(paths.data_csv(SESSION))
    csv_file.write_text(
        f"{CSV_HEADER}\n"
        "2026-12-30 10:00:00,humidity,environmental,55.0,%,True\n"
        "2026-12-30 10:01:00,temperature,environmental,24.0,°C,False\n",
        encoding="utf-8",
    )
    Path(paths.meta_json(SESSION)).write_text(
        json.dumps({"mission_name": "管理测试会话"}), encoding="utf-8"
    )
    Path(paths.images_status_json(SESSION)).write_text(
        json.dumps({
            "done_rgb.png": {"uploaded": True, "upload_time": "2026-12-30T10:00:00"},
            "done_keep_inf.png": {"uploaded": True, "upload_time": "2026-12-30T10:00:05"},
        }),
        encoding="utf-8",
    )
    inf_dir = Path(paths.ensure_dir(paths.inference_dir(SESSION)))
    (inf_dir / "done_rgb.json").write_text(
        json.dumps({
            "image": "done_rgb.png",
            "result": {"label": "ok"},
            "reported_at": "2026-12-30T10:00:02Z",
        }),
        encoding="utf-8",
    )
    # 尚未上报的推理结果在清理图片时必须保留
    (inf_dir / "done_keep_inf.json").write_text(
        json.dumps({"image": "done_keep_inf.png", "result": {"label": "pending"}}),
        encoding="utf-8",
    )
    return test_data


@pytest.fixture
def page(seed):
    qapp = QApplication.instance() or QApplication([])
    widget = LocalDataPage(None)
    yield widget
    if widget._worker is not None:
        widget._worker.wait(5000)
    widget.close()
    widget.deleteLater()
    qapp.processEvents()


def test_filter_numeric_and_images_and_edit_filtered_row(seed, page, monkeypatch):
    import ui.local_data_page as ldp

    # 默认显示全部
    assert page.numeric_table.rowCount() == 2
    assert page.image_list.count() == 3

    # 切到「已上传」
    page.filter_selector.setCurrentIndex(page.filter_selector.findData("uploaded"))
    assert page.numeric_table.rowCount() == 1
    assert page.numeric_table.item(0, 1).text() == "humidity"
    assert page.image_list.count() == 2
    assert page.btn_upload_all.isEnabled() is False

    # 切到「未上传」
    page.filter_selector.setCurrentIndex(page.filter_selector.findData("pending"))
    assert page.numeric_table.rowCount() == 1
    assert page.numeric_table.item(0, 1).text() == "temperature"
    assert page.image_list.count() == 1
    assert page._current_image() == "pending_rgb.png"

    # 在筛选态下修改并上传，只应更新对应的未上传行，不影响原本已上传行
    calls = []
    monkeypatch.setattr(ldp, "upload_numeric_data", lambda **kw: calls.append(kw) or {"code": 200})
    page.numeric_table.item(0, 2).setText("28.8")
    page.btn_upload_all.click()
    _finish(page)

    assert calls == [{"session_id": SESSION, "data_subtype": "temperature", "data_value": "28.8"}]
    csv_text = Path(paths.data_csv(SESSION)).read_text(encoding="utf-8")
    assert "humidity,environmental,55.0,%,True" in csv_text
    assert "temperature,environmental,28.8,°C,True" in csv_text
    # 已全部上传后「未上传」视图应为空
    assert page.numeric_table.rowCount() == 0


def test_manual_add_numeric_local_and_upload_now(seed, page, monkeypatch):
    import ui.local_data_page as ldp

    page.add_numeric_record("co2", "420", "ppm", upload_now=False)
    assert page.numeric_table.rowCount() == 3
    csv_text = Path(paths.data_csv(SESSION)).read_text(encoding="utf-8")
    assert "co2,environmental,420,ppm,False" in csv_text

    calls = []
    monkeypatch.setattr(ldp, "upload_numeric_data", lambda **kw: calls.append(kw) or {"code": 200})
    page.add_numeric_record("ph", "6.8", "pH", upload_now=True)
    _finish(page)

    assert calls == [{"session_id": SESSION, "data_subtype": "ph", "data_value": "6.8"}]
    csv_text = Path(paths.data_csv(SESSION)).read_text(encoding="utf-8")
    assert "ph,soil,6.8,pH,True" in csv_text


def test_manual_add_creates_manual_session_when_empty(test_data, qapp):
    page = LocalDataPage(None)
    try:
        assert page.session_selector.count() == 0
        page.add_numeric_record("temperature", "22.5", "°C", upload_now=False)
        assert page._current_session() == "manual"
        assert Path(paths.data_csv("manual")).is_file()
    finally:
        page.close()
        page.deleteLater()
        qapp.processEvents()


def test_manual_import_images_dedup_and_upload(seed, page, tmp_path, monkeypatch):
    import ui.local_data_page as ldp

    src = tmp_path / "pending_rgb.png"  # 故意与会话内已有图片同名
    Image.new("RGB", (20, 20), (100, 100, 100)).save(src)

    imported_local = page.import_images([str(src)], upload_now=False)
    assert len(imported_local) == 1
    assert imported_local[0] != "pending_rgb.png"  # 自动重命名，不覆盖原图
    assert (Path(paths.images_dir(SESSION)) / imported_local[0]).is_file()

    src2 = tmp_path / "leaf_extra.jpg"
    Image.new("RGB", (20, 20), (50, 150, 50)).save(src2)
    uploads = []
    monkeypatch.setattr(
        ldp,
        "upload_file_data",
        lambda **kw: uploads.append(kw) or {"code": 200, "data": {"data_id": "raw-m1"}},
    )
    monkeypatch.setattr(ldp, "report_image", lambda *a, **kw: True)

    imported_up = page.import_images([str(src2)], subtype="thermal", upload_now=True)
    _finish(page)

    assert len(uploads) == 1
    assert uploads[0]["data_subtype"] == "thermal"
    status = json.loads(Path(paths.images_status_json(SESSION)).read_text(encoding="utf-8"))
    assert status[imported_up[0]]["uploaded"] is True


def test_storage_inspect_and_cleanup_preserves_pending(seed):
    stats = inspect_storage()
    assert len(stats) == 1
    st = stats[0]
    assert st.total_numeric == 2 and st.uploaded_numeric == 1 and st.pending_numeric == 1
    assert st.total_images == 3 and st.uploaded_images == 2 and st.pending_images == 1
    assert st.uploaded_bytes > 0

    res = cleanup_uploaded_data()
    assert res.removed_numeric == 1
    assert res.removed_images == 2
    assert res.removed_inferences == 1
    assert res.skipped_pending_inference == 1
    assert res.freed_bytes > 0

    # 未上传数值行与未上传图片必须完好无损
    csv_text = Path(paths.data_csv(SESSION)).read_text(encoding="utf-8")
    assert "humidity" not in csv_text
    assert "temperature,environmental,24.0,°C,False" in csv_text
    assert (Path(paths.images_dir(SESSION)) / "pending_rgb.png").is_file()
    assert not (Path(paths.images_dir(SESSION)) / "done_rgb.png").exists()
    assert not (Path(paths.images_dir(SESSION)) / "done_keep_inf.png").exists()
    # 已上报推理已删，待上报推理保留
    assert not Path(paths.inference_json(SESSION, "done_rgb.png")).exists()
    assert Path(paths.inference_json(SESSION, "done_keep_inf.png")).is_file()


def test_cleanup_removes_empty_session_when_requested(test_data):
    sid = "sess-all-done"
    images_dir = Path(paths.ensure_dir(paths.images_dir(sid)))
    Image.new("RGB", (8, 8), (0, 0, 0)).save(images_dir / "only.png")
    Path(paths.data_csv(sid)).write_text(
        f"{CSV_HEADER}\n2026-12-30 10:00:00,co2,environmental,400,ppm,True\n",
        encoding="utf-8",
    )
    Path(paths.images_status_json(sid)).write_text(
        json.dumps({"only.png": {"uploaded": True}}), encoding="utf-8"
    )
    res = cleanup_uploaded_data(session_id=sid, remove_empty_sessions=True)
    assert res.removed_empty_sessions == 1
    assert not Path(paths.session_dir(sid)).exists()


def test_embedded_data_management_view_and_empty_dirs_hidden(seed, page, monkeypatch):
    # 制造一个只有表头 CSV 和空 images/ 的空会话目录：不应出现在下拉框和数据管理列表中
    empty_sid = "sess-empty-hidden"
    paths.ensure_dir(paths.images_dir(empty_sid))
    Path(paths.data_csv(empty_sid)).write_text(f"{CSV_HEADER}\n", encoding="utf-8")

    visible_stats = inspect_storage(include_empty=False)
    assert [s.session_id for s in visible_stats] == [SESSION]
    page.refresh_sessions()
    assert page.session_selector.count() == 1
    assert page.session_selector.itemData(0) == SESSION

    # 打开数据管理应切换为内嵌视图，而非弹窗
    page.open_data_management_dialog()
    assert page.view_stack.currentWidget() is page.manage_view
    assert page.manage_view.stats_table.rowCount() == 1
    assert page.manage_view.btn_clean_all.isEnabled() is True
    assert page.manage_view.btn_clean_current.isEnabled() is True

    # 返回浏览视图
    page.manage_view.btn_back.click()
    assert page.view_stack.currentWidget() is page.browse_view

    # 验证 WSL 打开目录走 explorer.exe，避免 WSLg "Unable to detect a launcher"
    monkeypatch.setenv("WSL_DISTRO_NAME", "Ubuntu-24.04")
    monkeypatch.setattr("ui.local_data_page.shutil.which", lambda name: f"/usr/bin/{name}")
    popen_calls = []

    class FakeRunResult:
        returncode = 0
        stdout = "\\\\wsl.localhost\\Ubuntu-24.04\\home\\user\\green_tracker_data\n"

    monkeypatch.setattr("ui.local_data_page.subprocess.run", lambda *a, **kw: FakeRunResult())
    monkeypatch.setattr(
        "ui.local_data_page.subprocess.Popen",
        lambda cmd, **kw: popen_calls.append(cmd),
    )
    ok, msg = _open_local_directory(paths.data_root())
    assert ok is True
    assert popen_calls and popen_calls[0][0] == "/usr/bin/explorer.exe"
    assert "wsl.localhost" in popen_calls[0][1]

    # 无 launcher 时回退为复制路径到剪贴板且不报错
    monkeypatch.delenv("WSL_DISTRO_NAME", raising=False)
    monkeypatch.delenv("WSL_INTEROP", raising=False)
    monkeypatch.setattr("ui.local_data_page.shutil.which", lambda _name: None)
    ok_fb, msg_fb = _open_local_directory(paths.data_root())
    assert ok_fb is False
    assert "剪贴板" in msg_fb

    res = page.cleanup_uploaded_data_ui(session_id=None, confirm=False)
    assert res is not None and res.removed_numeric == 1 and res.removed_images == 2
    assert page.numeric_table.rowCount() == 1
    assert page.image_list.count() == 1
    assert "已清理" in page.status_label.text()


def test_add_numeric_dialog_uses_preset_dropdown_and_readonly_type_unit(seed, page):
    dialog = _AddNumericDialog(page)
    try:
        assert dialog.sensor_combo.isEditable() is False
        assert dialog.type_edit.isReadOnly() is True
        assert dialog.unit_edit.isReadOnly() is True

        # 默认温度 -> 环境数据 / °C
        assert dialog.sensor_combo.currentData() == "temperature"
        assert "environmental" in dialog.type_edit.text()
        assert dialog.unit_edit.text() == "°C"

        # 切换到土壤 pH -> 土壤数据 / pH
        dialog.sensor_combo.setCurrentIndex(dialog.sensor_combo.findData("ph"))
        assert "soil" in dialog.type_edit.text()
        assert dialog.unit_edit.text() == "pH"

        # 切换到 CO2 -> 环境数据 / ppm
        dialog.sensor_combo.setCurrentIndex(dialog.sensor_combo.findData("co2"))
        assert "environmental" in dialog.type_edit.text()
        assert dialog.unit_edit.text() == "ppm"
    finally:
        dialog.close()


def test_local_data_page_backfills_dash_units_for_display(test_data, qapp):
    sid = "sess-dash-units"
    paths.ensure_dir(paths.images_dir(sid))
    Path(paths.data_csv(sid)).write_text(
        f"{CSV_HEADER}\n"
        "2026-12-30T12:10:07,humidity,environmental,52.46,-,False\n"
        "2026-12-30T12:10:08,light,environmental,304.26,-,False\n"
        "2026-12-30T12:10:09,co2,environmental,738.5,-,False\n"
        "2026-12-30T12:10:10,ec,soil,1743.98,-,False\n"
        "2026-12-30T12:10:11,temperature,environmental,25.0,℃,False\n",
        encoding="utf-8",
    )
    page = LocalDataPage(None)
    try:
        idx = page.session_selector.findData(sid)
        assert idx >= 0
        page.session_selector.setCurrentIndex(idx)
        table = page.numeric_table
        assert table.rowCount() == 5
        assert table.item(0, 3).text() == "%"
        assert table.item(1, 3).text() == "lux"
        assert table.item(2, 3).text() == "ppm"
        assert table.item(3, 3).text() == "\u03bcS/cm"
        assert table.item(4, 3).text() == "℃"
    finally:
        page.close()
        page.deleteLater()
        qapp.processEvents()

    with pytest.raises(ValueError, match="不支持"):
        page.add_numeric_record("unknown_sensor", "12.3")

    # 即使传入错误单位，也会强制绑定为预设标准单位与类型
    row = page.add_numeric_record("temperature", "25.0", "wrong_unit", data_type="soil")
    assert row["data_type"] == "environmental"
    assert row["unit"] == "°C"
