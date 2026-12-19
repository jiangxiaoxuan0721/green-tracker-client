import json
from pathlib import Path

import pytest
from PIL import Image

from storage import paths

pytestmark = pytest.mark.usefixtures("test_data")


def _make_session(name: str, *, with_image: bool = True, csv_uploaded: bool = True):
    session_dir = Path(paths.ensure_dir(paths.session_dir(name)))
    (session_dir / "meta.json").write_text(
        json.dumps({"mission_name": f"任务-{name}"}), encoding="utf-8")
    if with_image:
        images_dir = session_dir / "images"
        images_dir.mkdir(exist_ok=True)
        Image.new("RGB", (8, 8), (0, 0, 255)).save(images_dir / "s.png")
    csv_path = session_dir / "data.csv"
    csv_path.write_text(
        "timestamp,sensor_id,data_type,value,unit,is_uploaded\n"
        f"2026-12-20T00:00:00,temperature,environmental,25,C,{'True' if csv_uploaded else 'False'}\n",
        encoding="utf-8")


@pytest.fixture
def entry(test_data):
    from PyQt6.QtWidgets import QApplication

    from ui.batch_upload import BatchUploadEntryPage

    qapp = QApplication.instance() or QApplication([])
    page = BatchUploadEntryPage(None)
    yield qapp, page
    page.close()


def test_lists_sessions_with_pending_counts(entry):
    qapp, page = entry
    _make_session("full", with_image=False, csv_uploaded=True)
    _make_session("todo", with_image=True, csv_uploaded=False)
    page.refresh_sessions()
    assert page.table.rowCount() == 2
    names = {page.table.item(r, 0).text() for r in range(2)}
    assert names == {"full", "todo"}
    pending_by_name = {
        page.table.item(r, 0).text(): page.table.item(r, 2).text()
        for r in range(page.table.rowCount())
    }
    assert pending_by_name["todo"] == "2"
    assert pending_by_name["full"] == "0"


def test_open_navigates_to_batch_upload_page(entry, monkeypatch):
    qapp, page = entry
    _make_session("solo", with_image=False, csv_uploaded=False)
    page.refresh_sessions()
    page.table.selectRow(0)
    navigated = []
    monkeypatch.setattr(page, "main_window",
                        type("MW", (), {"show_batch_upload_page": staticmethod(
                            lambda task: navigated.append(task))})())
    page.open_selected()
    assert navigated and navigated[0]["id"] == "solo"
    assert navigated[0]["mission_name"] == "任务-solo"
