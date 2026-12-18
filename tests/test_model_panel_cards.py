import threading

import pytest

import inference.downloader as downloader_mod


def test_download_package_honours_cancel_event(monkeypatch):
    event = threading.Event()
    event.set()

    def fake_receive(self, partial, relative, path, expected):
        raise AssertionError("cancel 后不应开始接收")

    monkeypatch.setattr(downloader_mod._PackageDownload, "receive", fake_receive)
    entry = {
        "arch": "resnet50", "precision": "fp32", "sha256": "0" * 64,
        "download_url": "/api/x", "file_size": 1,
    }
    with pytest.raises(RuntimeError, match="下载已取消"):
        downloader_mod.download_package("a", "resnet50", "fp32", entry, cancel_event=event)


def test_remove_installed_model_deletes_directory(tmp_path, monkeypatch):
    directory = tmp_path / "model"
    directory.mkdir()
    (directory / "config.json").write_text("{}")
    monkeypatch.setattr(downloader_mod.paths, "model_dir", lambda arch, precision: str(directory))
    downloader_mod.remove_installed_model("resnet50", "fp32")
    assert not directory.exists()
