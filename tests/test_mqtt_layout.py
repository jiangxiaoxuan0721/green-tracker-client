"""ui.mqtt_panel — 极简布局结构测试。

验证左侧 Tab 收纳、统一卡片容器、整体留白，以及原有控件属性保持不变。
"""
import re
from pathlib import Path

import pytest
from PyQt6.QtWidgets import QFrame, QGroupBox, QSplitter, QTabWidget

from ui.mqtt_panel import MqttPanel


@pytest.fixture
def panel(qapp):
    page = MqttPanel()
    yield page
    page._refresh_timer.stop()
    page._cmd_poll_timer.stop()
    page._status_poll_timer.stop()
    page.deleteLater()


def _cards(panel) -> list:
    return [frame for frame in panel.findChildren(QFrame)
            if frame.objectName() == "mqttCard"]


def test_left_side_uses_tab_widget(panel):
    tabs = panel.findChild(QTabWidget)
    assert tabs is not None
    assert tabs.objectName() == "mqttTabs"
    assert [tabs.tabText(i) for i in range(tabs.count())] == [
        "设备信息", "命令", "日志"
    ]


def test_uses_card_frames_instead_of_group_box(panel):
    assert panel.findChildren(QGroupBox) == []
    assert len(_cards(panel)) >= 4  # 3 个 Tab 页卡片 + 右侧命令调试卡片


def test_splitter_keeps_left_tabs_and_right_debug_card(panel):
    splitter = panel.findChild(QSplitter)
    assert splitter is not None
    assert splitter.count() == 2
    left = splitter.widget(0)
    right = splitter.widget(1)
    assert left.findChild(QTabWidget) is not None
    assert right.objectName() == "mqttCard"


def test_layout_spacing_and_card_padding(panel):
    margins = panel.layout().contentsMargins()
    assert (margins.left(), margins.top(),
            margins.right(), margins.bottom()) == (20, 20, 20, 20)
    assert panel.layout().spacing() == 16

    for card in _cards(panel):
        card_margins = card.layout().contentsMargins()
        assert (card_margins.left(), card_margins.top(),
                card_margins.right(), card_margins.bottom()) == (16, 16, 16, 16)


def test_existing_controls_are_preserved(panel):
    assert set(panel.info_labels) == {
        "device_id", "broker", "client_id", "ip", "uptime"
    }
    for attr in (
        "cmd_list", "log_viewer", "result_view", "combo_command",
        "input_params", "btn_toggle", "status_badge", "cloud_badge",
    ):
        assert getattr(panel, attr, None) is not None, attr


def test_panel_module_has_no_hardcoded_hex_colors():
    source = Path(__file__).resolve().parent.parent.joinpath(
        "ui", "mqtt_panel.py").read_text(encoding="utf-8")
    assert not re.search(r"#[0-9A-Fa-f]{3,8}\b", source)


def test_mqtt_info_displays_full_uuid_without_premature_ellipsis(panel):
    uuid = "d6fc209d-c2bf-49a2-be9e-75c048f68745"
    panel._set_info("device_id", uuid)
    label = panel.info_labels["device_id"]
    label.resize(480, 24)
    assert label.text() == uuid
    assert label.toolTip() == ""

    splitter = panel.findChild(QSplitter)
    assert splitter.widget(0).minimumWidth() >= 360
    assert splitter.widget(1).minimumWidth() >= 360
