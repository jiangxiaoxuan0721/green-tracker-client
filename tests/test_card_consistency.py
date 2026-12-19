"""跨页面卡片样式、字号、圆角与间距一致性测试。"""
from types import SimpleNamespace

from PyQt6.QtWidgets import QFrame, QGridLayout, QLabel, QWidget

from device.models.state import DeviceStatus
from ui.collection_monitor import TaskCard
from ui.device_manager import DeviceManagerPage
from ui.env_panel import EnvironmentPanel
from ui.model_panel import ModelPanel
from ui.mqtt_panel import MqttPanel
from ui.theme import (
    CARD_HEIGHT,
    CARD_MAX_WIDTH,
    CARD_MIN_WIDTH,
    CARD_PADDING,
    CARD_RADIUS,
    ElidedLabel,
    FORM_CARD_MAX_WIDTH,
    FORM_CARD_MIN_WIDTH,
    reflow_card_grid,
    responsive_card_columns,
    tokens,
)
from ui.upload_window import UploadPage


def _margins_tuple(widget) -> tuple[int, int, int, int]:
    m = widget.layout().contentsMargins()
    return (m.left(), m.top(), m.right(), m.bottom())


def test_grid_cards_share_height_padding_border_and_title_font(qapp):
    task_card = TaskCard("session-1234567890", "任务A", "/tmp/data")

    dm = DeviceManagerPage.__new__(DeviceManagerPage)
    device = SimpleNamespace(
        ip="192.168.1.10",
        device_type="ESP32-CAM",
        status=DeviceStatus.IDLE,
        assigned_session_id=None,
        is_virtual=False,
    )
    device_card = dm._create_device_card(device)

    model_panel = ModelPanel(None)
    model_card = model_panel._create_model_card(
        ("resnet50", "fp32"),
        {"file_size": 1024 * 1024},
        False,
        tokens(),
    )

    for card in (task_card, device_card, model_card):
        assert card.height() == CARD_HEIGHT
        assert card.minimumWidth() == CARD_MIN_WIDTH
        assert card.maximumWidth() == CARD_MAX_WIDTH
        assert _margins_tuple(card) == CARD_PADDING
        sheet = card.styleSheet()
        assert "border: 1px solid" in sheet
        assert f"border-radius: {CARD_RADIUS}px;" in sheet

        title = card.findChild(QLabel, "cardTitle")
        assert title is not None
        assert "font-size: 15px;" in title.styleSheet()
        assert "font-weight: 600;" in title.styleSheet()

        badge = card.findChild(QLabel, "cardBadge")
        assert badge is not None
        assert "font-size: 11px;" in badge.styleSheet()

        meta = card.findChild(QLabel, "cardMeta")
        assert meta is not None
        assert "font-size: 12px;" in meta.styleSheet()


def test_env_mqtt_and_upload_cards_share_padding_and_radius(qapp, tmp_path, monkeypatch):
    monkeypatch.setenv("GREEN_TRACKER_CONFIG_DIR", str(tmp_path / "cfg"))

    env_panel = EnvironmentPanel(None)
    env_cards = [f for f in env_panel.findChildren(QFrame) if f.objectName() == "envCard"]
    assert env_cards
    for card in env_cards:
        assert _margins_tuple(card) == CARD_PADDING
        assert card.minimumWidth() == FORM_CARD_MIN_WIDTH
        assert card.maximumWidth() == FORM_CARD_MAX_WIDTH
        assert f"border-radius: {CARD_RADIUS}px;" in card.styleSheet()
        assert "border: 1px solid" in card.styleSheet()

    mqtt_panel = MqttPanel()
    try:
        mqtt_cards = [f for f in mqtt_panel.findChildren(QFrame) if f.objectName() == "mqttCard"]
        assert mqtt_cards
        for card in mqtt_cards:
            assert _margins_tuple(card) == CARD_PADDING
        assert f"border-radius: {CARD_RADIUS}px;" in mqtt_panel.styleSheet()
        assert "border: 1px solid" in mqtt_panel.styleSheet()
    finally:
        mqtt_panel._refresh_timer.stop()
        mqtt_panel._cmd_poll_timer.stop()
        mqtt_panel._status_poll_timer.stop()
        mqtt_panel.deleteLater()

    upload_page = UploadPage({}, None)
    upload_cards = [
        f for f in upload_page.findChildren(QFrame)
        if f.objectName() in ("uploadFormCard", "uploadLogCard")
    ]
    assert len(upload_cards) == 2
    for card in upload_cards:
        assert _margins_tuple(card) == CARD_PADDING
        assert card.minimumWidth() == FORM_CARD_MIN_WIDTH
        assert card.maximumWidth() == FORM_CARD_MAX_WIDTH
        assert f"border-radius: {CARD_RADIUS}px;" in card.styleSheet()
        assert "border: 1px solid" in card.styleSheet()


def test_elided_label_only_truncates_when_narrow(qapp):
    full = "d6fc209d-c2bf-49a2-be9e-75c048f68745"
    label = ElidedLabel(full)
    label.show()
    try:
        label.resize(600, 24)
        qapp.processEvents()
        assert label.text() == full
        assert label.toolTip() == ""

        label.resize(80, 24)
        qapp.processEvents()
        assert "…" in label.text()
        assert label.toolTip() == full
    finally:
        label.close()


def test_task_card_shows_full_session_id_when_wide_enough(qapp):
    uuid = "d6fc209d-c2bf-49a2-be9e-75c048f68745"
    card = TaskCard(uuid, "任务A", "/tmp/data")
    id_label = card.findChild(QLabel, "cardMeta")
    assert id_label is not None
    assert id_label.full_text() == f"ID: {uuid}"
    id_label.resize(480, 24)
    assert id_label.text() == f"ID: {uuid}"
    assert "..." not in id_label.text()


def test_responsive_card_columns_and_reflow(qapp):
    assert responsive_card_columns(760) == 2
    assert responsive_card_columns(900) == 2
    assert responsive_card_columns(1200) == 3
    assert responsive_card_columns(1700) == 4

    holder = QWidget()
    grid = QGridLayout(holder)
    cards = [QFrame() for _ in range(4)]

    cols_narrow = reflow_card_grid(grid, cards, 900)
    assert cols_narrow == 2
    assert grid.itemAtPosition(0, 0).widget() is cards[0]
    assert grid.itemAtPosition(1, 1).widget() is cards[3]

    cols_wide = reflow_card_grid(grid, cards, 1700)
    assert cols_wide == 4
    for idx, card in enumerate(cards):
        assert grid.itemAtPosition(0, idx).widget() is card
    assert grid.columnStretch(0) == 1
    assert grid.columnStretch(3) == 1
