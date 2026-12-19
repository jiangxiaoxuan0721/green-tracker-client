import base64
import hashlib
import io
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZipFile

import numpy as np
import pytest
from PIL import Image

from device.collector import SessionCollector, registry
from device.models.data_types import DataSubType
from device.models.records import LocalFileRecord
from inference.downloader import CHUNK_SIZE, DownloadProgress, download_package
from inference.engine import InferenceEngine, get_engine
from inference.manifest import deployed_model, fetch_manifest, load_cached_manifest, select_model
from inference.metrics import measure_latency, measure_memory, measure_power
from inference.pipeline import (
    annotation_state,
    infer_and_report,
    pending_reports,
    save_algorithm_annotation,
    save_manual_annotation,
)
from inference.preprocess import build_preprocess
from mqtt.commands import CommandHandler
from storage import paths
from ui.batch_upload import UploadWorker

# Opset 17 graph: ReduceMean(image, axes=[2, 3]) * 6. Output is RGB channel logits.
MODEL = base64.b64decode(
    "CAg6zwEKQgoFaW1hZ2USDWNoYW5uZWxfbWVhbnMiClJlZHVjZU1lYW4qDQoEYXhlc0ACQAOgAQcqDwoIa2VlcGRp"
    "bXMYAKABAgojCg1jaGFubmVsX21lYW5zCgVzY2FsZRIGc2NvcmVzIgNNdWwSFnJnYl9jaGFubmVsX2NsYXNzaWZp"
    "ZXIqEQgBEAEiBAAAwEBCBXNjYWxlWh8KBWltYWdlEhYKFAgBEhAKAggBCgIIAwoCCAIKAggCYhgKBnNjb3JlcxIOCgwI"
    "ARIICgIIAQoCCANCBAoAEBE="
)
ALGORITHM = "test-algorithm"
SESSION = "test-session"
BASE = f"/api/algorithms/{ALGORITHM}/edge"
DOWNLOAD = f"{BASE}/packages/resnet50/fp32/download"
UPLOAD = "/api/raw-data/upload-file"
REPORT = "/api/raw-data/raw-test-id/inference"


@pytest.fixture
def model_config():
    return {
        "arch": "resnet50", "precision": "fp32", "format": "onnx", "backend": "cpu",
        "input": {"width": 2, "height": 2, "layout": "NCHW", "dtype": "float32", "color": "RGB",
                  "mean": [0, 0, 0], "std": [1, 1, 1]},
        "classes": ["red", "green", "blue"], "class_names_zh": {"red": "红色"}, "threshold": 0.8,
    }


@pytest.fixture
def platform(test_data, model_config, monkeypatch):
    updated = "2026-12-06T01:00:00Z"
    manifest = {"schema_version": "1.0", "algorithm_id": ALGORITHM, "models": [],
                "updated_at": updated, "deployed_model": None}
    state = SimpleNamespace(manifest=manifest, downloaded=[], image_count=0, reports=[],
                            envelope=False, fail_report=False, server=None, thread=None, port=0,
                            write_package=None, serve_package=None)
    packages = {}

    def add_variant(precision, *, model_format="onnx", files=None):
        config = {**model_config, "precision": precision, "format": model_format}
        if files is None:
            files = {"config.json": json.dumps(config), "model.onnx": MODEL,
                     "../outside.txt": "must be ignored"}
        archive = io.BytesIO()
        with ZipFile(archive, "w") as package:
            for path, content in files.items():
                package.writestr(path, content)
        contents = archive.getvalue()
        url = f"{BASE}/packages/resnet50/{precision}/download"
        packages[url] = contents
        state.manifest["models"].append({**config, "download_url": url, "file_size": len(contents),
                                         "sha256": hashlib.sha256(contents).hexdigest(),
                                         "created_at": updated, "deployed": False})
        return url

    def deploy(precision):
        state.manifest["deployed_model"] = None
        for entry in state.manifest["models"]:
            entry["deployed"] = entry["precision"] == precision
            if entry["deployed"]:
                state.manifest["deployed_model"] = {name: entry[name] for name in ("arch", "precision", "download_url")}

    state.add_variant, state.deploy = add_variant, deploy
    add_variant("fp32")
    deploy("fp32")

    class Handler(BaseHTTPRequestHandler):
        def send_data(self, value, code=200, content_type="application/json", write_body=None, headers=None):
            data = value if isinstance(value, bytes) else json.dumps(value).encode()
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            for name, header in (headers or {}).items():
                self.send_header(name, header)
            self.end_headers()
            if write_body is None:
                self.wfile.write(data)
            else:
                write_body(self.wfile, data)

        def do_GET(self):
            if self.path == "/api/algorithms/edge/list":
                self.send_data({"items": [{"id": ALGORITHM, "name": "水稻识别", "version": "1.0",
                                            "manifest_url": f"{BASE}/manifest",
                                            "edge_package_count": len(state.manifest["models"])}], "total": 1})
            elif self.path == f"{BASE}/manifest":
                response = {"code": 200, "data": state.manifest} if state.envelope else state.manifest
                self.send_data(response)
            elif self.path in packages:
                state.downloaded.append(self.path)
                data = packages[self.path]
                if state.serve_package is not None:
                    state.serve_package(self, data)
                else:
                    self.send_data(data, content_type="application/zip", write_body=state.write_package)
            else:
                self.send_error(404)

        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            if self.path == UPLOAD:
                state.image_count += 1
                self.send_data({"code": 200, "data": {"data_id": "raw-test-id"}})
            elif self.path == REPORT:
                state.reports.append((self.headers, json.loads(body)))
                if state.fail_report:
                    self.send_error(503)
                else:
                    self.send_data({"code": 200, "message": "success", "data": {
                        "raw_data_id": "raw-test-id", "tag_id": "test-tag", "ai_status": "completed",
                    }})
            else:
                self.send_error(404)

        def log_message(self, *_):
            pass

    def start():
        state.server = ThreadingHTTPServer(("127.0.0.1", state.port), Handler)
        state.port = state.server.server_port
        state.thread = threading.Thread(target=state.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        state.thread.start()
        monkeypatch.setenv("API_BASE_URL", f"http://127.0.0.1:{state.port}")

    def stop():
        if state.server:
            state.server.shutdown()
            state.server.server_close()
            state.thread.join()
            state.server = None

    state.start, state.stop = start, stop
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("SECRET_KEY", "test-key")
    monkeypatch.setenv("MQTT_DEVICE_ID", "test-device")
    start()
    yield state
    stop()


def _install():
    manifest = fetch_manifest(ALGORITHM)
    return download_package(ALGORITHM, "resnet50", "fp32", select_model(manifest, "resnet50", "fp32"))


def _capture_image():
    directory = Path(paths.ensure_dir(paths.images_dir(SESSION)))
    filename = directory / "capture.png"
    Image.new("RGB", (12, 8), (255, 0, 0)).save(filename)
    return LocalFileRecord(session_id=SESSION, data_subtype=DataSubType.RGB, local_path=str(filename),
                           file_size_bytes=filename.stat().st_size)


def _run_upload():
    results = []
    worker = UploadWorker(SESSION, paths.session_dir(SESSION), lambda *args: None, results.append)
    worker.start()
    worker.join(6)
    assert not worker.is_alive()
    return results[0]


def test_preprocess_applies_config_without_fixed_shape(test_data, model_config):
    filename = test_data / "input.png"
    Image.new("L", (9, 3), 128).save(filename)
    model_config["input"].update(width=5, height=4, layout="NHWC", dtype="float16",
                                 mean=[0, 0.25, 0.5], std=[1, 0.5, 0.25])
    tensor = build_preprocess(model_config)(str(filename))
    assert tensor.shape == (1, 4, 5, 3)
    assert tensor.dtype == np.float16
    levels = np.array([128 / 255, (128 / 255 - 0.25) / 0.5, (128 / 255 - 0.5) / 0.25])
    np.testing.assert_allclose(tensor[0, 2, 3], levels, atol=0.001)


def test_manifest_uses_newest_and_preserves_cache_for_unknown_schema(platform):
    platform.envelope = True
    fresh = platform.manifest["models"][0]
    older = {**fresh, "created_at": "2026-12-06T08:00:00+08:00", "sha256": "0" * 64}
    platform.manifest["models"].append(older)
    loaded = fetch_manifest(ALGORITHM)
    assert select_model(loaded, "resnet50", "fp32") == fresh
    assert deployed_model(loaded) == fresh
    platform.manifest = {**loaded, "schema_version": "2.0", "models": []}
    assert fetch_manifest(ALGORITHM) == {}
    assert load_cached_manifest() == loaded
    platform.manifest = {**loaded, "deployed_model": {**loaded["deployed_model"], "download_url": "/other"}}
    with pytest.raises(ValueError, match="云端部署版本与清单条目不一致"):
        fetch_manifest(ALGORITHM)
    assert load_cached_manifest() == loaded


def test_hash_mismatch_discards_staging_and_preserves_installed_model(platform):
    entry = {**platform.manifest["models"][0], "sha256": "0" * 64}
    updates = []
    with pytest.raises(ValueError, match="SHA-256"):
        download_package(ALGORITHM, "resnet50", "fp32", entry, on_progress=updates.append)
    assert updates[-1].failed and updates[-1].stage == "verify"
    assert updates[-1].received == updates[-1].total == entry["file_size"]
    assert platform.manifest["models"][0]["sha256"] in updates[-1].detail
    assert not Path(paths.model_dir("resnet50", "fp32")).exists()
    directory = Path(_install())
    assert (directory / "model.onnx").read_bytes() == MODEL
    assert _install() == str(directory)
    assert platform.downloaded == [DOWNLOAD] * 3
    with pytest.raises(ValueError, match="SHA-256"):
        download_package(ALGORITHM, "resnet50", "fp32", entry)
    assert platform.downloaded == [DOWNLOAD] * 5
    assert (directory / "model.onnx").read_bytes() == MODEL
    assert not list(Path(paths.models_root()).rglob("*.part"))
    assert not list(Path(paths.models_root()).rglob("outside.txt"))


def test_download_reports_http_status_without_url_query(platform):
    from requests import HTTPError

    entry = {**platform.manifest["models"][0], "download_url": "/missing?tracking=do-not-show"}
    updates = []
    with pytest.raises(HTTPError):
        download_package(ALGORITHM, "resnet50", "fp32", entry, on_progress=updates.append)
    assert updates[0].detail == "GET /missing"
    assert updates[-1].failed and updates[-1].stage == "connect"
    assert "HTTP 404" in updates[-1].detail


@pytest.mark.parametrize("mode", ["interrupted", "timeout", "full_response", "corrupt_prefix", "invalid_range"])
def test_download_resumes_from_written_bytes_and_verifies_whole_zip(platform, monkeypatch, mode):
    platform.add_variant("int8", model_format="pth", files={"weights.pt": b"p" * (CHUNK_SIZE * 3)})
    entry = platform.manifest["models"][-1]
    ranges = []
    release = threading.Event()
    if mode == "timeout":
        monkeypatch.setattr("inference.downloader._READ_TIMEOUT", 0.3)

    def serve_package(handler, data):
        requested = handler.headers.get("Range")
        ranges.append(requested)

        def send_prefix(stream, body):
            prefix = body[:CHUNK_SIZE]
            if mode == "corrupt_prefix":
                prefix = b"\x00" + prefix[1:]
            stream.write(prefix)
            stream.flush()
            if mode == "timeout":
                release.wait(3)

        if len(ranges) == 1:
            handler.send_data(data, write_body=send_prefix)
        elif requested is None or mode == "full_response":
            handler.send_data(data)
        else:
            release.set()
            start = int(requested.removeprefix("bytes=").removesuffix("-"))
            if mode == "invalid_range":
                start += 1
            handler.send_data(
                data[start:], code=206, headers={"Content-Range": f"bytes {start}-{len(data) - 1}/{len(data)}"},
                write_body=send_prefix if mode == "interrupted" and len(ranges) == 2 else None,
            )

    platform.serve_package = serve_package
    updates = []
    try:
        if mode == "invalid_range":
            with pytest.raises(ValueError, match="Content-Range 与下载进度不符"):
                download_package(ALGORITHM, "resnet50", "int8", entry, on_progress=updates.append)
            assert updates[-1].failed and updates[-1].received == CHUNK_SIZE
            assert not Path(paths.model_dir("resnet50", "int8")).exists()
            assert not list(Path(paths.models_root()).rglob("*.part"))
            return
        directory = Path(download_package(ALGORITHM, "resnet50", "int8", entry, on_progress=updates.append))
    finally:
        release.set()

    expected_ranges = [None, f"bytes={CHUNK_SIZE}-"]
    if mode == "interrupted":
        expected_ranges.append(f"bytes={CHUNK_SIZE * 2}-")
    elif mode == "corrupt_prefix":
        expected_ranges.append(None)
    assert ranges == expected_ranges
    assert hashlib.sha256((directory / "model.zip").read_bytes()).hexdigest() == entry["sha256"]
    assert updates[-1].stage == "complete"
    assert any(update.stage == "resume" and update.received == CHUNK_SIZE for update in updates)
    if mode == "timeout":
        assert any(update.stage == "retry" and "响应超时" in update.detail for update in updates)
    if mode in {"full_response", "corrupt_prefix"}:
        assert any(update.stage == "restart" and update.received == 0 for update in updates)


def test_registered_commands_use_contract_and_real_onnx(platform):
    expected = {"list_models", "load_model", "unload_model", "get_inference_stats"}
    assert expected <= set(CommandHandler.execute("list_commands")["result"]["commands"])
    model_param = {"arch": "resnet50", "precision": "fp32"}
    missing = CommandHandler.execute("load_model", model_param)
    assert missing == {"success": False, "error": "模型未安装: resnet50/fp32"}
    _install()
    listing = CommandHandler.execute("list_models")["result"]
    assert set(listing) == {"installed", "active", "manifest_updated_at", "backend"}
    assert listing["installed"][0]["verified"] is True
    assert listing["active"] is None
    loaded = CommandHandler.execute("load_model", model_param)["result"]
    assert set(loaded) == {"arch", "precision", "format", "backend", "load_ms",
                           "rss_before_mb", "rss_after_mb"}
    assert loaded["load_ms"] > 0
    assert CommandHandler.execute("load_model", model_param)["result"]["load_ms"] == 0
    image = _capture_image()
    prediction = get_engine().predict(image.local_path)
    assert prediction["label"] == "red"
    assert prediction["label_zh"] == "红色"
    assert prediction["confidence"] > 0.99
    stats = CommandHandler.execute("get_inference_stats", {"reset": True})["result"]
    assert stats["total"] == stats["alert_count"] == 1
    assert stats["last"]["image"] == "capture.png"
    assert CommandHandler.execute("get_inference_stats")["result"]["last"] is None
    assert CommandHandler.execute("unload_model")["result"]["unloaded"] is True
    assert CommandHandler.execute("unload_model")["result"] == {"unloaded": False, "reason": "no_active_model"}


def test_mqtt_load_downloads_missing_variant_and_acks(platform, monkeypatch):
    from mqtt.client import DeviceMQTTClient

    url = platform.add_variant("int8")
    monkeypatch.setenv("GT_EDGE_ALGORITHM_ID", ALGORITHM)
    replies, receipts = [], []
    device = DeviceMQTTClient.__new__(DeviceMQTTClient)
    device.device_id = "test-device"
    device._client = SimpleNamespace(publish=lambda topic, message, **kwargs: replies.append(json.loads(message)))
    monkeypatch.setattr("api.device_commands.report_result", lambda *args: receipts.append(args))

    params = {"arch": "resnet50", "precision": "int8", "backend": "cpu"}
    message = {"command": "load_model", "params": params, "command_id": "cloud-load-1"}
    device._handle_command(message)
    result = replies[-1]["result"]
    assert replies[-1]["success"] and result["precision"] == "int8"
    assert receipts[-1] == ("cloud-load-1", "acked", result, None)
    assert platform.downloaded == [url]
    assert Path(paths.model_dir("resnet50", "int8"), "model.onnx").read_bytes() == MODEL

    device._handle_command({**message, "command_id": "cloud-load-2"})
    assert replies[-1]["result"]["load_ms"] == 0
    assert platform.downloaded == [url]

    device._handle_command({**message, "command_id": "cloud-load-3",
                            "params": {**params, "precision": "fp16"}})
    assert replies[-1]["success"] is False
    assert receipts[-1] == ("cloud-load-3", "failed", None, "模型未安装: resnet50/fp16")
    assert get_engine().active["precision"] == "int8"


def test_list_models_refreshes_verification_and_falls_back_to_cache(platform):
    _install()
    current = CommandHandler.execute("list_models")["result"]
    assert current["installed"][0]["verified"] is True
    updated = "2026-12-07T01:00:00Z"
    platform.manifest["models"][0]["sha256"] = "0" * 64
    platform.manifest["updated_at"] = updated

    refreshed = CommandHandler.execute("list_models")["result"]
    assert refreshed["manifest_updated_at"] == updated
    assert refreshed["installed"][0]["verified"] is False
    platform.stop()
    assert CommandHandler.execute("list_models")["result"] == refreshed
    assert platform.downloaded == [DOWNLOAD]


def test_timeout_never_activates_late_model(platform, monkeypatch):
    _install()
    engine = InferenceEngine()
    release = threading.Event()
    real = engine._build

    def slow(*args):
        assert release.wait(5)
        return real(*args)

    monkeypatch.setattr(engine, "_build", slow)
    try:
        with pytest.raises(TimeoutError, match="模型加载超时"):
            engine.load_with_timeout("resnet50", "fp32", None, timeout=0.05)
    finally:
        release.set()
    assert engine._loading.acquire(timeout=5)
    engine._loading.release()
    assert engine.active is None


def test_model_preparation_shares_command_deadline(platform):
    _install()
    engine = InferenceEngine()
    release = threading.Event()
    checked = threading.Event()

    def prepare(remaining):
        assert release.wait(5)
        with pytest.raises(TimeoutError):
            remaining()
        checked.set()

    try:
        with pytest.raises(TimeoutError, match="模型加载超时"):
            engine.load_with_timeout("resnet50", "fp32", None, timeout=0.05, prepare=prepare)
    finally:
        release.set()
    assert checked.wait(5)
    assert engine._loading.acquire(timeout=5)
    engine._loading.release()
    assert engine.active is None


def test_offline_capture_and_online_retry_through_batch_upload(platform, monkeypatch):
    _install()
    engine = get_engine()
    image = _capture_image()
    assert infer_and_report(SESSION, image) is None
    assert not Path(paths.inference_dir(SESSION)).exists()
    engine.load("resnet50", "fp32")
    platform.stop()
    source = SimpleNamespace(collect=lambda **kwargs: SimpleNamespace(records=[image]))
    monkeypatch.setattr(registry, "create", lambda info: source)
    assert SessionCollector(SESSION)._collect_device(None) == 1
    saved_path = Path(paths.inference_json(SESSION, "capture.png"))
    local = json.loads(saved_path.read_text(encoding="utf-8"))
    assert local["result"]["label_zh"] == "红色"
    assert local["alert"] == {"triggered": True, "threshold": 0.8}
    assert infer_and_report(SESSION, image) == local
    assert engine.stats()["total"] == 1
    assert platform.reports == []
    assert _run_upload()["failed"] == 1
    assert saved_path.exists()

    platform.start()
    platform.fail_report = True
    upload_result = _run_upload()
    assert upload_result["success"] == 1 and upload_result["failed"] == 0
    status = json.loads(Path(paths.images_status_json(SESSION)).read_text(encoding="utf-8"))
    assert status["capture.png"]["uploaded"] is True
    failed = json.loads(saved_path.read_text(encoding="utf-8"))
    assert failed["raw_data_id"] == "raw-test-id"
    assert failed["report_error"] and pending_reports(SESSION) == ["capture.png"]

    platform.fail_report = False
    assert _run_upload()["details"][0]["type"] == "inference"
    assert platform.image_count == 1
    assert len(platform.reports) == 2
    headers, payload = platform.reports[-1]
    assert headers["X-API-Key"] == "test-key" and headers["X-Device-Id"] == "test-device"
    assert set(payload) == {"image", "model", "result", "metrics", "alert", "inferred_at"}
    assert payload["image"] == "capture.png"
    assert set(payload["metrics"]) == {"preprocess_ms", "inference_ms", "peak_rss_mb"}
    final = json.loads(saved_path.read_text(encoding="utf-8"))
    assert final.get("reported_at") and "report_error" not in final
    assert pending_reports(SESSION) == []
    assert _run_upload()["details"] == []
    assert len(platform.reports) == 2


def test_algorithm_annotation_records_source_and_model_key(platform):
    _install()
    engine = get_engine()
    engine.load("resnet50", "fp32")
    image = _capture_image()
    saved = infer_and_report(SESSION, image)
    assert saved["source"] == "algorithm"
    assert saved["model_key"] == "resnet50/fp32"
    on_disk = json.loads(Path(paths.inference_json(SESSION, "capture.png")).read_text(encoding="utf-8"))
    assert on_disk["source"] == "algorithm"
    assert on_disk["model_key"] == "resnet50/fp32"


def test_manual_annotation_flows_through_upload(platform):
    image = _capture_image()
    saved = save_manual_annotation(SESSION, image.local_path, "稻瘟病")
    assert saved["source"] == "manual"
    assert saved["model"] == {"arch": "manual", "precision": "manual"}
    assert saved["model_key"] is None
    assert saved["result"]["label_zh"] == "稻瘟病"
    assert saved["result"]["top3"] is None
    assert annotation_state(SESSION, "capture.png") == "local"
    assert platform.reports == []
    assert _run_upload()["success"] == 1
    assert len(platform.reports) == 1
    _, payload = platform.reports[0]
    assert payload["model"] == {"arch": "manual", "precision": "manual"}
    assert payload["result"]["label"] == "稻瘟病"
    assert "metrics" not in payload and "alert" not in payload
    assert annotation_state(SESSION, "capture.png") == "reported"


def test_save_algorithm_annotation_reports_with_chosen_model(platform):
    _install()
    engine = get_engine()
    engine.load("resnet50", "fp32")
    image = _capture_image()
    saved = save_algorithm_annotation(SESSION, image.local_path, ("resnet50", "fp32"))
    assert saved["source"] == "algorithm"
    assert saved["model_key"] == "resnet50/fp32"
    assert annotation_state(SESSION, "capture.png") == "local"
    assert platform.reports == []
    empty = save_manual_annotation(SESSION, image.local_path, "稻瘟病")
    assert empty["source"] == "manual"


def test_manual_annotation_overrides_algorithm_result_and_rereports(platform):
    _install()
    engine = get_engine()
    engine.load("resnet50", "fp32")
    image = _capture_image()
    infer_and_report(SESSION, image)
    assert annotation_state(SESSION, "capture.png") == "local"
    assert _run_upload()["success"] == 1
    assert platform.reports[-1][1]["result"]["label"] == "red"
    assert annotation_state(SESSION, "capture.png") == "reported"

    saved = save_manual_annotation(SESSION, image.local_path, "稻瘟病")
    assert saved["result"]["label"] == "稻瘟病"
    assert saved["raw_data_id"] == "raw-test-id"
    assert len(platform.reports) == 2
    assert platform.reports[-1][1]["result"]["label"] == "稻瘟病"
    assert annotation_state(SESSION, "capture.png") == "reported"


def test_legacy_annotation_file_without_source_still_reports(platform):
    from inference.manifest import write_json
    from inference.pipeline import _image_digest

    # 直接写入旧版 JSON，不加载引擎：本用例只验证旧 schema 的读取与上报兼容性。
    image = _capture_image()
    legacy = {
        "image": "capture.png",
        "model": {"arch": "resnet50", "precision": "fp32", "format": "onnx", "backend": "cpu"},
        "result": {"label": "red", "label_zh": "红色", "confidence": 0.99, "top3": None},
        "metrics": {"preprocess_ms": 1.0, "inference_ms": 2.0, "peak_rss_mb": 3.0},
        "alert": {"triggered": False, "threshold": 0.8},
        "inferred_at": "2026-01-01T00:00:00Z",
        "image_sha256": _image_digest(image.local_path),
        "raw_data_id": "raw-test-id",
    }
    write_json(paths.inference_json(SESSION, "capture.png"), legacy)
    assert annotation_state(SESSION, "capture.png") == "pending"
    assert platform.reports == []
    upload = _run_upload()  # 图片尚未上传，本次先传图片并顺带上报推理结果
    assert len(upload["details"]) == 1 and upload["details"][0]["type"] == "file"
    assert upload["details"][0]["status"] == "success"
    assert len(platform.reports) == 1
    _, payload = platform.reports[0]
    assert set(payload) == {"image", "model", "result", "metrics", "alert", "inferred_at"}
    assert annotation_state(SESSION, "capture.png") == "reported"


def test_save_algorithm_annotation_requires_loaded_model(test_data):
    image_path = str(test_data / "none.png")
    from PIL import Image as PILImage
    PILImage.new("RGB", (8, 8), (0, 255, 0)).save(image_path)
    assert save_algorithm_annotation(SESSION, image_path) is None
    assert annotation_state(SESSION, "none.png") == "missing"


def test_benchmark_c5_counts_and_fields(platform):
    _install()
    engine = get_engine()
    engine.load("resnet50", "fp32")
    record = _capture_image()
    latency = measure_latency(engine, [record.local_path])
    assert engine.stats()["total"] == 110
    assert set(latency) == {"min", "max", "mean", "p50", "p95"}
    assert 0 < latency["min"] <= latency["p50"] <= latency["p95"] <= latency["max"]
    assert measure_memory()["rss_before_mb"] == engine.load_info["rss_before_mb"]
    assert measure_memory()["rss_peak_mb"] > 0
    assert measure_power() is None


@pytest.fixture
def qt_window(monkeypatch):
    from PyQt6.QtWidgets import QApplication
    from ui.main_window import MainWindow
    from ui.model_panel import ModelPanel

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setattr("ui.main_window.init_data_sensor", lambda **kwargs: None)
    monkeypatch.setattr(MainWindow, "_auto_start_mqtt", lambda self: None)
    monkeypatch.setattr(ModelPanel, "AUTO_REFRESH", False)
    qapp = QApplication.instance() or QApplication([])
    window = MainWindow()

    def finish():
        panel = window.model_panel_page
        deadline = time.monotonic() + 5
        while panel.busy and time.monotonic() < deadline:
            qapp.processEvents()
            time.sleep(0.005)
        assert not panel.busy

    yield window, finish
    window.close()


def test_model_management_lists_three_precisions_and_loads_in_background(platform, qt_window):
    selected_url = platform.add_variant("fp16")
    platform.add_variant("int8")
    window, finish = qt_window
    window.show_model_panel_page()
    panel = window.model_panel_page
    panel.algorithm_id.setText(ALGORITHM)
    panel.refresh_button.click()
    finish()
    assert panel.table.rowCount() == 3
    assert panel.table.currentRow() == 0
    assert panel.table.item(0, 7).text() == "已部署"
    assert panel.precision_selector.count() == 3
    assert panel.precision_selector.isEnabled()
    assert panel.precision_selector.currentText() == "FP32（云端默认）"

    panel.table.selectRow(2)
    assert panel.precision_selector.currentData() == ("resnet50", "int8")
    panel.precision_selector.setCurrentIndex(1)
    assert panel.table.currentRow() == 1
    panel.refresh_button.click()
    finish()
    assert panel.precision_selector.currentData() == ("resnet50", "fp16")

    panel.download_button.click()
    finish()
    assert panel.table.item(1, 6).text() == "已安装"
    panel.load_button.click()
    finish()
    assert panel.engine.active["precision"] == "fp16"
    panel.unload_button.click()
    finish()
    assert panel.engine.active is None
    assert platform.downloaded == [selected_url]


def test_cloud_discovery_downloads_only_selected_pytorch_archive(platform, qt_window):
    selected_url = platform.add_variant("int8", model_format="pth", files={
        "algorithm.yaml": "name: rice",
        "src/predict.py": "raise AssertionError('container code must stay in the archive')",
        "src/weights/rice.pt": b"PyTorch fixture",
    })
    window, finish = qt_window
    window.show_model_panel_page()
    panel = window.model_panel_page
    panel.cloud_button.click()
    finish()
    assert panel.cloud_algorithms.currentIndex() == -1
    assert panel.cloud_algorithms.itemData(0) == ALGORITHM
    assert "水稻识别" in panel.cloud_algorithms.itemText(0)
    panel.cloud_algorithms.activated.emit(0)
    finish()
    assert panel.cloud_stack.currentIndex() == 1
    assert panel.algorithm_id.text() == ALGORITHM
    assert panel.table.rowCount() == 2
    assert [panel.precision_selector.itemData(i) for i in range(panel.precision_selector.count())] == [
        ("resnet50", "fp32"), ("resnet50", "int8")
    ]
    assert platform.downloaded == []

    panel.precision_selector.setCurrentIndex(1)
    panel.download_button.click()
    finish()
    assert platform.downloaded == [selected_url]
    assert panel.table.item(1, 6).text() == "已校验 ZIP"
    assert not panel.load_button.isEnabled()
    directory = Path(paths.model_dir("resnet50", "int8"))
    entry = select_model(panel.manifest, "resnet50", "int8")
    assert hashlib.sha256((directory / "model.zip").read_bytes()).hexdigest() == entry["sha256"]
    assert not (directory / "src").exists()
    with ZipFile(directory / "model.zip") as package:
        assert package.read("src/weights/rice.pt") == b"PyTorch fixture"
    with pytest.raises(NotImplementedError, match="pth"):
        get_engine().load("resnet50", "int8")

    panel.algorithm_id.setText("another-algorithm")
    assert not panel.download_button.isEnabled()
    panel.refresh_button.click()
    finish()
    assert panel.precision_selector.count() == 0
    assert not panel.precision_selector.isEnabled()
    panel.back_button.click()
    assert panel.cloud_stack.currentIndex() == 0


def test_variant_label_updates_when_precision_changes(platform, qt_window):
    platform.add_variant("int8", files={"model.onnx": b"int8-weights" * 64, "config.json": "{}"})
    window, finish = qt_window
    window.show_model_panel_page()
    panel = window.model_panel_page
    panel.algorithm_id.setText(ALGORITHM)
    panel.refresh_button.click()
    finish()
    panel.cloud_button.click()
    panel.cloud_algorithms.activated.emit(0)
    finish()
    first = panel.variant_label.text()
    assert first != "—"
    panel.precision_selector.setCurrentIndex(1)
    assert panel.variant_label.text() != first or panel.precision_selector.count() == 1


@pytest.mark.parametrize("truncate", [False, True], ids=["success", "interrupted"])
def test_model_download_shows_live_progress_and_diagnostics(platform, qt_window, truncate):
    from PyQt6.QtWidgets import QApplication

    platform.add_variant("int8", model_format="pth", files={"weights.pt": b"p" * (CHUNK_SIZE * 3)})
    entry = platform.manifest["models"][-1]
    # Exercise the fallback to Content-Length as well as size from the manifest.
    size = entry["file_size"] if truncate else entry.pop("file_size")
    resume = threading.Event()

    def write_package(stream, data):
        stream.write(data[:CHUNK_SIZE])
        stream.flush()
        if resume.wait(5) and not truncate:
            stream.write(data[CHUNK_SIZE:])

    platform.write_package = write_package
    window, finish = qt_window
    window.show_model_panel_page()
    panel = window.model_panel_page
    panel.algorithm_id.setText(ALGORITHM)
    panel.refresh_button.click()
    finish()
    panel.precision_selector.setCurrentIndex(1)
    panel.download_button.click()

    live_percent = CHUNK_SIZE * 100 // size
    try:
        deadline = time.monotonic() + 3
        while panel.download_bar.value() < live_percent and time.monotonic() < deadline:
            QApplication.instance().processEvents()
            time.sleep(0.005)
        assert panel.busy
        assert panel.download_bar.value() == live_percent
        assert "接收模型文件" in panel.download_status.text()
        assert "1.0 MiB" in panel.download_status.text()
    finally:
        resume.set()
        finish()

    details = panel.download_details.toPlainText()
    archive = Path(paths.model_dir("resnet50", "int8")) / "model.zip"
    assert "HTTP 200" in details
    if truncate:
        assert panel.download_bar.value() == live_percent
        assert "下载失败" in panel.download_status.text()
        assert panel.download_detail_toggle.isChecked()
        assert f"已接收 {CHUNK_SIZE:,} 字节，预期 {size:,} 字节" in details
        assert "响应在传完文件前中断" in details
        assert not archive.exists()
    else:
        assert panel.download_bar.value() == 100
        assert "下载并安装完成" in panel.download_status.text()
        assert "SHA-256 校验通过" in details
        assert archive.stat().st_size == size


def test_model_download_shows_speed_estimate_and_marks_idle_transfer(test_data, qt_window, monkeypatch):
    window, _ = qt_window
    window.show_model_panel_page()
    panel = window.model_panel_page
    now = 0.0
    monkeypatch.setattr("ui.model_panel.monotonic", lambda: now)

    panel._show_download_progress(DownloadProgress("receive", 0, CHUNK_SIZE))
    assert panel.download_rate_hint.text() == ""
    now = 2.0
    panel._show_download_progress(DownloadProgress("receive", 128 * 1024, CHUNK_SIZE))
    assert panel.download_rate_hint.text() == "下载速度 64.0 KiB/s · 预计剩余 14 秒"

    now = 17.0
    panel._refresh_download_rate()
    assert panel.download_rate_hint.text() == "已连续 15 秒无新数据写入"
    panel._show_download_progress(DownloadProgress("receive", 256 * 1024, CHUNK_SIZE))
    assert panel.download_rate_hint.text() == ""

    now = 19.0
    panel._show_download_progress(DownloadProgress("receive", 384 * 1024, None))
    assert panel.download_rate_hint.text() == "下载速度 64.0 KiB/s"
    panel._show_download_progress(DownloadProgress("resume", 384 * 1024, CHUNK_SIZE))
    assert panel.download_rate_hint.text() == ""


def test_whole_onnx_archive_uses_selected_precision_and_manifest_metadata(platform):
    desired_url = platform.add_variant("int8", files={
        "algorithm.yaml": "name: rice",
        "src/predict.py": "unused container source",
        "fp32/model.onnx": b"wrong precision",
        "int8/src/rice.onnx": MODEL,
    })
    manifest = fetch_manifest(ALGORITHM)
    entry = select_model(manifest, "resnet50", "int8")
    directory = Path(download_package(ALGORITHM, "resnet50", "int8", entry))
    assert platform.downloaded == [desired_url]
    assert (directory / "model.onnx").read_bytes() == MODEL
    assert json.loads((directory / "config.json").read_text(encoding="utf-8"))["input"] == entry["input"]
    assert get_engine().load("resnet50", "int8")["precision"] == "int8"


def test_startup_loads_only_deployed_variant_and_allows_local_override(platform, monkeypatch, request):
    bf16_url = platform.add_variant("bf16")
    deployed_url = platform.add_variant("int8")
    platform.deploy("int8")
    monkeypatch.setenv("GT_EDGE_ALGORITHM_ID", ALGORITHM)
    window, finish = request.getfixturevalue("qt_window")
    assert window._current_page() is None
    finish()
    panel = window.model_panel_page
    assert panel.engine.active["precision"] == "int8"
    assert platform.downloaded == [deployed_url]
    assert panel.table.item(2, 7).text() == "已部署"

    panel.table.selectRow(1)
    panel.download_button.click()
    finish()
    params = {"arch": "resnet50", "precision": "bf16"}
    assert CommandHandler.execute("load_model", params)["success"] is True
    assert panel.engine.active["precision"] == "bf16"
    assert panel.table.item(2, 7).text() == "已部署"
    assert load_cached_manifest()["deployed_model"]["precision"] == "int8"
    assert platform.downloaded == [deployed_url, bf16_url]


def test_startup_with_no_deployment_does_not_use_previously_deployed_model(platform, request):
    _install()
    platform.deploy(None)
    window, finish = request.getfixturevalue("qt_window")
    finish()
    panel = window.model_panel_page
    assert panel.engine.active is None
    assert panel.table.rowCount() == 1
    assert panel.table.item(0, 7).text() == "—"
    assert panel.precision_selector.currentData() == ("resnet50", "fp32")
    assert not panel.precision_selector.isEnabled()
    assert panel.message.text() == "云端未部署任何边缘版本"
    assert platform.downloaded == [DOWNLOAD]


def test_startup_uses_verified_cached_deployment_when_offline(platform, request):
    _install()
    platform.stop()
    window, finish = request.getfixturevalue("qt_window")
    finish()
    panel = window.model_panel_page
    assert panel.engine.active["precision"] == "fp32"
    assert "缓存" in panel.message.text()
    assert platform.downloaded == [DOWNLOAD]
