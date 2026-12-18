from ui.device_manager import DeviceManagerPage


def test_device_manager_has_card_grid(qapp):
    page = DeviceManagerPage.__new__(DeviceManagerPage)
    page.build_unit_cards()
    assert hasattr(page, "cards_grid")
