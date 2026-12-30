"""本地会话数据统计与已上传数据安全清理。"""
from __future__ import annotations

import csv
import json
import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from . import paths

_CSV_FIELDNAMES = ["timestamp", "sensor_id", "data_type", "value", "unit", "is_uploaded"]
_CSV_HEADER = ",".join(_CSV_FIELDNAMES)
_IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png")
_RESERVED_DIRS = {"models", "updates"}


@dataclass(frozen=True)
class SessionStorageStats:
    session_id: str
    mission_name: str
    total_numeric: int = 0
    uploaded_numeric: int = 0
    pending_numeric: int = 0
    total_images: int = 0
    uploaded_images: int = 0
    pending_images: int = 0
    uploaded_bytes: int = 0
    total_bytes: int = 0


@dataclass(frozen=True)
class CleanupResult:
    sessions_touched: int = 0
    removed_numeric: int = 0
    removed_images: int = 0
    removed_inferences: int = 0
    freed_bytes: int = 0
    removed_empty_sessions: int = 0
    skipped_pending_inference: int = 0


def _session_dir(session_id: str, base_dir: Optional[str]) -> Path:
    root = Path(base_dir) if base_dir else Path(paths.data_root())
    return root / str(session_id)


def _read_csv_rows(csv_path: Path) -> list[dict]:
    if not csv_path.exists():
        return []
    try:
        with open(csv_path, "r", encoding="utf-8") as stream:
            first_line = stream.readline().strip()
            if not first_line:
                return []
            has_header = first_line.replace(" ", "") == _CSV_HEADER.replace(" ", "")
            if not has_header and not first_line.startswith("20"):
                has_header = True
            stream.seek(0)
            reader = csv.DictReader(
                stream, fieldnames=_CSV_FIELDNAMES if not has_header else None
            )
            rows = []
            for row in reader:
                if (not has_header and row.get("timestamp") == _CSV_FIELDNAMES[0]) or row.get(
                    "sensor_id"
                ) == "sensor_id":
                    continue
                rows.append(row)
            return rows
    except OSError:
        return []


def _write_csv_rows(csv_path: Path, rows: list[dict]) -> None:
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    with open(csv_path, "w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=_CSV_FIELDNAMES, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def _is_row_uploaded(row: dict) -> bool:
    return (row.get("is_uploaded") or "False").strip().lower() == "true"


def _load_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _file_size(path: Path) -> int:
    try:
        return path.stat().st_size if path.is_file() else 0
    except OSError:
        return 0


def _inference_is_pending_report(inf_path: Path) -> bool:
    if not inf_path.is_file():
        return False
    saved = _load_json(inf_path)
    return bool("result" in saved and not saved.get("reported_at"))


def iter_session_ids(base_dir: Optional[str] = None) -> list[str]:
    """列出数据根目录下所有合法会话 ID（跳过 models / updates 等保留目录）。"""
    root = Path(base_dir) if base_dir else Path(paths.data_root())
    if not root.is_dir():
        return []
    result: list[str] = []
    for entry in sorted(root.iterdir(), key=lambda p: p.name):
        if not entry.is_dir() or entry.name in _RESERVED_DIRS:
            continue
        has_images = (entry / paths.IMAGES_DIRNAME).is_dir()
        has_csv = (entry / paths.DATA_CSV_FILENAME).is_file()
        if has_images or has_csv:
            result.append(entry.name)
    return result


def inspect_storage(
    session_id: Optional[str] = None,
    *,
    base_dir: Optional[str] = None,
    include_empty: bool = False,
) -> list[SessionStorageStats]:
    """统计一个或全部会话的已上传/未上传数据数量与占用空间。

    默认 `include_empty=False`，自动隐藏既无数值也无图片的空目录。
    """
    if session_id is not None:
        sdir = _session_dir(session_id, base_dir)
        targets = [session_id] if sdir.is_dir() else []
    else:
        targets = iter_session_ids(base_dir)

    stats: list[SessionStorageStats] = []
    for sid in targets:
        sdir = _session_dir(sid, base_dir)
        meta = _load_json(sdir / paths.META_FILENAME)
        mission_name = str(meta.get("mission_name") or sid)

        csv_path = sdir / paths.DATA_CSV_FILENAME
        rows = _read_csv_rows(csv_path)
        uploaded_numeric = sum(1 for r in rows if _is_row_uploaded(r))
        total_numeric = len(rows)
        pending_numeric = total_numeric - uploaded_numeric

        images_dir = sdir / paths.IMAGES_DIRNAME
        image_status = _load_json(sdir / paths.IMAGE_STATUS_FILENAME)
        inf_dir = sdir / paths.INFERENCE_DIRNAME

        image_files: list[str] = []
        if images_dir.is_dir():
            image_files = sorted(
                name
                for name in os.listdir(images_dir)
                if name.lower().endswith(_IMAGE_EXTENSIONS)
                and (images_dir / name).is_file()
            )

        uploaded_images = 0
        uploaded_bytes = 0
        total_bytes = _file_size(csv_path)

        for name in image_files:
            img_path = images_dir / name
            size = _file_size(img_path)
            total_bytes += size
            stem = Path(name).stem
            inf_path = inf_dir / f"{stem}.json"
            inf_size = _file_size(inf_path)
            total_bytes += inf_size

            if bool(image_status.get(name, {}).get("uploaded", False)):
                uploaded_images += 1
                uploaded_bytes += size
                if inf_path.is_file() and not _inference_is_pending_report(inf_path):
                    uploaded_bytes += inf_size

        total_images = len(image_files)
        pending_images = total_images - uploaded_images

        if not include_empty and total_numeric == 0 and total_images == 0:
            continue

        stats.append(
            SessionStorageStats(
                session_id=sid,
                mission_name=mission_name,
                total_numeric=total_numeric,
                uploaded_numeric=uploaded_numeric,
                pending_numeric=pending_numeric,
                total_images=total_images,
                uploaded_images=uploaded_images,
                pending_images=pending_images,
                uploaded_bytes=uploaded_bytes,
                total_bytes=total_bytes,
            )
        )
    return stats


def cleanup_uploaded_data(
    session_id: Optional[str] = None,
    *,
    base_dir: Optional[str] = None,
    remove_empty_sessions: bool = False,
) -> CleanupResult:
    """安全清理已上传数据（数值行、图片文件与已上报推理 JSON），绝不删除未上传数据。"""
    if session_id is not None:
        sdir = _session_dir(session_id, base_dir)
        targets = [session_id] if sdir.is_dir() else []
    else:
        targets = iter_session_ids(base_dir)

    sessions_touched = 0
    removed_numeric = 0
    removed_images = 0
    removed_inferences = 0
    freed_bytes = 0
    removed_empty_sessions = 0
    skipped_pending_inference = 0

    for sid in targets:
        sdir = _session_dir(sid, base_dir)
        touched = False

        # 1. 清理 CSV 中已上传的行，保留所有未上传行
        csv_path = sdir / paths.DATA_CSV_FILENAME
        remaining_rows: list[dict] = []
        if csv_path.is_file():
            rows = _read_csv_rows(csv_path)
            for row in rows:
                if _is_row_uploaded(row):
                    removed_numeric += 1
                    touched = True
                else:
                    remaining_rows.append(row)
            if touched:
                _write_csv_rows(csv_path, remaining_rows)

        # 2. 清理已上传图片及其已上报的推理结果 JSON
        images_dir = sdir / paths.IMAGES_DIRNAME
        status_path = sdir / paths.IMAGE_STATUS_FILENAME
        inf_dir = sdir / paths.INFERENCE_DIRNAME
        status = _load_json(status_path)
        status_dirty = False

        for name, entry in list(status.items()):
            is_uploaded = bool(entry.get("uploaded", False)) if isinstance(entry, dict) else False
            if not is_uploaded:
                continue
            img_path = images_dir / name
            if img_path.is_file():
                freed_bytes += _file_size(img_path)
                img_path.unlink(missing_ok=True)
                removed_images += 1
                touched = True

                inf_path = inf_dir / f"{Path(name).stem}.json"
                if inf_path.is_file():
                    if _inference_is_pending_report(inf_path):
                        skipped_pending_inference += 1
                    else:
                        freed_bytes += _file_size(inf_path)
                        inf_path.unlink(missing_ok=True)
                        removed_inferences += 1
            status.pop(name, None)
            status_dirty = True

        if status_dirty and status_path.exists():
            _save_json(status_path, status)

        if touched:
            sessions_touched += 1

        # 3. 可选：清理已完全为空的会话目录
        if remove_empty_sessions:
            has_left_images = images_dir.is_dir() and any(
                p.is_file() and p.name.lower().endswith(_IMAGE_EXTENSIONS)
                for p in images_dir.iterdir()
            )
            has_left_inf = inf_dir.is_dir() and any(
                p.is_file() and p.suffix.lower() == ".json" for p in inf_dir.iterdir()
            )
            if not remaining_rows and not has_left_images and not has_left_inf:
                shutil.rmtree(sdir, ignore_errors=True)
                removed_empty_sessions += 1

    return CleanupResult(
        sessions_touched=sessions_touched,
        removed_numeric=removed_numeric,
        removed_images=removed_images,
        removed_inferences=removed_inferences,
        freed_bytes=freed_bytes,
        removed_empty_sessions=removed_empty_sessions,
        skipped_pending_inference=skipped_pending_inference,
    )
