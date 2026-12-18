from ui.mqtt_panel import MqttPanel
from ui.upload_window import UploadPage


def test_secondary_pages_expose_on_enter(qapp):
    assert callable(getattr(UploadPage, "on_enter", None))
    assert callable(getattr(MqttPanel, "on_enter", None))


def test_upload_page_can_be_constructed(qapp):
    page = UploadPage({}, None)
    assert page.info_label is not None
