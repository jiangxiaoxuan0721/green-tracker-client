"""旧模型布局 → 唯一对象布局的幂等迁移测试。"""

import json
from pathlib import Path

from storage import model_layout, paths


def test_migrate_moves_legacy_dirs_with_installation_meta(tmp_path, monkeypatch):
    monkeypatch.setenv("GREEN_TRACKER_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("GT_EDGE_ALGORITHM_ID", raising=False)
    legacy = Path(paths.legacy_model_dir("resnet50", "fp32"))
    legacy.mkdir(parents=True)
    (legacy / "model.onnx").write_bytes(b"weights")
    (legacy / ".installation.json").write_text(
        json.dumps({"algorithm_id": "alg-1", "sha256": "0" * 64, "files": {}}),
        encoding="utf-8")

    model_layout.migrate_legacy_models()

    target = Path(paths.model_dir(("alg-1", "resnet50", "fp32")))
    assert (target / "model.onnx").read_bytes() == b"weights"
    assert (target / ".installation.json").exists()
    assert not legacy.exists()


def test_migrate_attributes_untracked_dirs_to_configured_algorithm(tmp_path, monkeypatch):
    monkeypatch.setenv("GREEN_TRACKER_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("GT_EDGE_ALGORITHM_ID", "alg-env")
    legacy = Path(paths.legacy_model_dir("vit_b16", "int8"))
    legacy.mkdir(parents=True)
    (legacy / "model.zip").write_bytes(b"archive")

    model_layout.migrate_legacy_models()

    assert (Path(paths.model_dir(("alg-env", "vit_b16", "int8"))) / "model.zip").read_bytes() == b"archive"
    assert not legacy.exists()


def test_migrate_keeps_unattributed_legacy_dirs(tmp_path, monkeypatch):
    monkeypatch.setenv("GREEN_TRACKER_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("GT_EDGE_ALGORITHM_ID", raising=False)
    legacy = Path(paths.legacy_model_dir("generic", "fp16"))
    legacy.mkdir(parents=True)

    model_layout.migrate_legacy_models()

    assert legacy.exists()  # 无算法身份：保持原位（不可点名，也不参与枚举）


def test_migrate_copies_manifest_cache_per_algorithm(tmp_path, monkeypatch):
    monkeypatch.setenv("GREEN_TRACKER_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("GT_EDGE_ALGORITHM_ID", raising=False)
    legacy_manifest = Path(paths.legacy_manifest_cache_json())
    legacy_manifest.parent.mkdir(parents=True, exist_ok=True)
    legacy_manifest.write_text(json.dumps(
        {"schema_version": "1.0", "algorithm_id": "alg-9", "models": []}), encoding="utf-8")

    model_layout.migrate_legacy_models()

    assert Path(paths.manifest_cache_json("alg-9")).exists()
    assert legacy_manifest.exists()  # 原文件保留「最近一次拉取」语义


def test_migrate_is_idempotent_and_never_overwrites(tmp_path, monkeypatch):
    monkeypatch.setenv("GREEN_TRACKER_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("GT_EDGE_ALGORITHM_ID", raising=False)
    legacy = Path(paths.legacy_model_dir("resnet50", "fp32"))
    legacy.mkdir(parents=True)
    (legacy / ".installation.json").write_text(
        json.dumps({"algorithm_id": "alg-1", "sha256": "0" * 64, "files": {}}),
        encoding="utf-8")

    model_layout.migrate_legacy_models()
    moved = Path(paths.model_dir(("alg-1", "resnet50", "fp32")))
    assert moved.exists()

    # 目标已存在时再次迁移：保留双方，不覆盖
    legacy.mkdir(parents=True)
    (legacy / "extra.txt").write_text("new", encoding="utf-8")
    model_layout.migrate_legacy_models()
    assert moved.exists() and not (moved / "extra.txt").exists()
    assert (legacy / "extra.txt").exists()