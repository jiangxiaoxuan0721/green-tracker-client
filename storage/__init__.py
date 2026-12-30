"""本地文件系统层 — 目录约定、会话落盘与上传状态。

  storage.paths         — 目录/文件路径约定（唯一拼接处）
  storage.batch         — 一个会话的 CSV / meta.json / images 读写
  storage.upload_state  — images_status.json 的上传状态管理
"""
from . import paths
from .batch import (
    CSV_FIELDNAMES,
    CSV_HEADER,
    SessionStore,
    format_unit,
    is_uploaded,
    record_to_row,
)
from .cleanup import (
    CleanupResult,
    SessionStorageStats,
    cleanup_uploaded_data,
    inspect_storage,
)
from .upload_state import UploadState

__all__ = [
    "paths",
    "SessionStore",
    "UploadState",
    "CSV_HEADER",
    "CSV_FIELDNAMES",
    "format_unit",
    "is_uploaded",
    "record_to_row",
    "SessionStorageStats",
    "CleanupResult",
    "inspect_storage",
    "cleanup_uploaded_data",
]
