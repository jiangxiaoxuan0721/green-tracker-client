from ui.collection_monitor import TaskCard


def test_task_card_has_model_key(qapp):
    card = TaskCard("s1", "任务A", "/tmp/data")
    assert card.model_key is None
    card.set_model_key(("alg-1", "resnet50", "fp32"))
    assert card.model_key == ("alg-1", "resnet50", "fp32")
    card.set_model_key(None)
    assert card.model_key is None
