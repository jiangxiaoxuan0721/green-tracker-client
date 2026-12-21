from ui.collection_monitor import TaskCard


def test_task_card_has_model_key(qapp):
    card = TaskCard("s1", "任务A", "/tmp/data")
    assert card.model_key is None
    card.set_model_key(("alg-1", "resnet50", "fp32"))
    assert card.model_key == ("alg-1", "resnet50", "fp32")
    card.set_model_key(None)
    assert card.model_key is None


def test_fetch_error_shows_page_message(qapp):
    from types import SimpleNamespace

    from ui.collection_monitor import CollectionMonitorPage

    page = CollectionMonitorPage(SimpleNamespace(_cloud_tasks=[]))
    page._on_cloud_tasks_error("502 Server Error: Bad Gateway")
    text = page.message.text()
    assert "云端不可达" in text and "502" in text and "请稍后重试" in text
    assert page.btn_fetch_cloud.isEnabled()

    page._on_cloud_tasks([])  # 成功后清除失败提示
    assert page.message.text() == ""
    assert page.btn_fetch_cloud.isEnabled()
    page.close()
