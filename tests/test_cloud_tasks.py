from ui.collection_monitor import CollectionMonitorPage


def test_tasks_page_exposes_cloud_fetch():
    assert callable(getattr(CollectionMonitorPage, "fetch_cloud_tasks", None))
