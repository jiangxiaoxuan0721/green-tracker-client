from ui.local_data_page import LocalDataPage
from ui.mqtt_panel import MqttPanel


def test_secondary_pages_expose_on_enter(qapp):
    assert callable(getattr(LocalDataPage, "on_enter", None))
    assert callable(getattr(MqttPanel, "on_enter", None))


def test_local_data_page_can_be_constructed(qapp):
    page = LocalDataPage(None)
    assert page.session_selector is not None
