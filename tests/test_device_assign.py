import re

from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import QPushButton

from device import get_device_state_manager
from ui.device_assign import DeviceAssignPage
from ui.theme import LEGACY_COLORS as COLORS, ThemeManager


def test_unassign_button_geometry_and_click(qapp, monkeypatch):
    monkeypatch.setattr("device.runtime.get_data_sensor", lambda: None)
    dm = get_device_state_manager()
    ip = "virtual:datagenerator"
    session_id = "082c4777-f577-425c-89fc-04dcfacc6c59"
    dm.register_device(ip=ip, device_type="VirtualSensor (虚拟传感器)")
    dm.assign_device_to_session(ip, session_id, "API_test2")

    ThemeManager.instance().set("light")
    page = DeviceAssignPage(session_id, "API_test2", None)
    try:
        page.resize(980, 640)
        page.show()
        qapp.processEvents()

        table = page.device_table
        assert table.rowCount() >= 1
        target_row = next(
            r for r in range(table.rowCount()) if table.item(r, 1).text() == ip
        )

        assert table.rowHeight(target_row) >= 44
        wrapper = table.cellWidget(target_row, 5)
        assert wrapper is not None
        assert "QWidget#cellActionWrap" in wrapper.styleSheet()

        buttons = [
            b for b in wrapper.findChildren(QPushButton) if b.text() == "取消分配"
        ]
        assert len(buttons) == 1
        btn = buttons[0]
        assert btn.isVisible()
        assert btn.height() >= 28
        assert btn.width() >= 84
        assert table.columnWidth(5) >= btn.width() + 16
        assert wrapper.rect().contains(btn.geometry()), (
            f"wrapper={wrapper.rect()} btn={btn.geometry()}"
        )
        assert btn.height() >= btn.minimumSizeHint().height(), (
            f"btn.height={btn.height()} minHint={btn.minimumSizeHint()}"
        )

        btn.click()
        qapp.processEvents()
        assert all(d.ip != ip for d in dm.get_session_devices(session_id))
        updated_row = next(
            r for r in range(table.rowCount()) if table.item(r, 1).text() == ip
        )
        assert table.cellWidget(updated_row, 5) is None
    finally:
        dm.unassign_device(ip)
        page.close()


def test_status_item_contrast_not_overridden_by_qss(qapp, monkeypatch):
    monkeypatch.setattr("device.runtime.get_data_sensor", lambda: None)
    dm = get_device_state_manager()
    ip = "10.8.8.8"
    session_id = "sess-contrast"
    dm.register_device(ip=ip, device_type="VirtualSensor")
    dm.assign_device_to_session(ip, session_id, "对比度测试")

    ThemeManager.instance().set("light")
    page = DeviceAssignPage(session_id, "对比度测试", None)
    try:
        table = page.device_table
        item_block_match = re.search(
            r"QTableWidget::item\s*\{([^}]*)\}", table.styleSheet()
        )
        assert item_block_match is not None
        assert "color:" not in item_block_match.group(1)

        target_row = next(
            r for r in range(table.rowCount()) if table.item(r, 1).text() == ip
        )
        status_item = table.item(target_row, 3)
        assert status_item.text() == "已分配"
        assert status_item.foreground().color() == QColor(COLORS["text_on_accent"])
    finally:
        dm.unassign_device(ip)
        page.close()
