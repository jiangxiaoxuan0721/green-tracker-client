"""自动升级检查/下载/安装对话框与后台工作线程。"""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Optional

from PyQt6.QtCore import QThread, QUrl, Qt, pyqtSignal
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import (
    QApplication, QDialog, QFrame, QHBoxLayout, QLabel, QMessageBox,
    QPlainTextEdit, QProgressBar, QPushButton, QVBoxLayout,
)

import config
from ui.theme import (
    CARD_PADDING,
    badge_style,
    card_button_style,
    card_meta_style,
    card_style,
    card_title_style,
    tokens,
)
from updater import (
    DownloadProgress,
    ReleaseInfo,
    UpdateCheckResult,
    check_for_updates,
    download_update,
    prepare_and_apply_update,
    set_ignored_version,
)


def _format_size(size: int) -> str:
    if size <= 0:
        return "未知大小"
    for divisor, unit in ((1024 ** 3, "GiB"), (1024 ** 2, "MiB"), (1024, "KiB")):
        if size >= divisor:
            return f"{size / divisor:.1f} {unit}"
    return f"{size} B"


class UpdateCheckWorker(QThread):
    """后台检查 GitHub Releases 最新版本。"""

    finished = pyqtSignal(object)  # UpdateCheckResult

    def __init__(self, *, respect_ignored: bool = True, parent=None):
        super().__init__(parent)
        self._respect_ignored = respect_ignored

    def run(self) -> None:
        result = check_for_updates(respect_ignored=self._respect_ignored)
        self.finished.emit(result)


class UpdateDownloadWorker(QThread):
    """后台流式下载更新包并校验 SHA-256。"""

    progress = pyqtSignal(object)  # DownloadProgress
    finished = pyqtSignal(str)     # 下载完成的文件路径
    failed = pyqtSignal(str)

    def __init__(self, release: ReleaseInfo, parent=None):
        super().__init__(parent)
        self.release = release
        self.cancel_event = threading.Event()

    def cancel(self) -> None:
        self.cancel_event.set()

    def run(self) -> None:
        try:
            path = download_update(
                self.release,
                on_progress=self.progress.emit,
                cancel_event=self.cancel_event,
            )
            self.finished.emit(str(path))
        except Exception as exc:
            self.failed.emit(str(exc))


class UpdateDialog(QDialog):
    """展示新版本信息、更新日志，并提供下载 / 校验 / 安装重启 / 忽略操作。"""

    def __init__(self, release: ReleaseInfo, parent=None):
        super().__init__(parent)
        self.release = release
        self.downloaded_path: Optional[Path] = None
        self._worker: Optional[UpdateDownloadWorker] = None

        self.setWindowTitle("发现新版本")
        self.setMinimumWidth(520)
        self.setModal(False)
        self._build_ui()

    def _build_ui(self) -> None:
        t = tokens()
        self.setObjectName("updateDialog")
        self.setStyleSheet(f"QDialog#updateDialog {{ background: {t.bg}; color: {t.text}; }}")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 20, 20, 20)
        outer.setSpacing(14)

        card = QFrame()
        card.setObjectName("updateCard")
        card.setStyleSheet(card_style("updateCard", hoverable=False))
        layout = QVBoxLayout(card)
        layout.setContentsMargins(*CARD_PADDING)
        layout.setSpacing(10)

        header = QHBoxLayout()
        header.setSpacing(8)
        title = QLabel(self.release.title or f"v{self.release.version}")
        title.setObjectName("cardTitle")
        title.setStyleSheet(card_title_style())
        header.addWidget(title, 1)

        badge = QLabel(f"v{config.APP_VERSION} → v{self.release.version}")
        badge.setObjectName("updateBadge")
        badge.setStyleSheet(badge_style("accent", object_name="updateBadge"))
        header.addWidget(badge)
        layout.addLayout(header)

        meta_parts: list[str] = []
        if self.release.published_at:
            meta_parts.append(f"发布日期：{self.release.published_at[:10]}")
        if self.release.prerelease:
            meta_parts.append("预发布版")
        if self.release.asset is not None:
            meta_parts.append(
                f"安装包：{self.release.asset.name}（{_format_size(self.release.asset.size)}）"
            )
        else:
            meta_parts.append("未找到适配当前平台的安装包，可打开 GitHub 发布页手动下载")
        meta = QLabel(" · ".join(meta_parts))
        meta.setObjectName("cardMeta")
        meta.setWordWrap(True)
        meta.setStyleSheet(card_meta_style())
        layout.addWidget(meta)

        self.notes_view = QPlainTextEdit()
        self.notes_view.setReadOnly(True)
        self.notes_view.setMinimumHeight(140)
        self.notes_view.setPlainText(self.release.notes.strip() or "（该版本未填写更新说明）")
        layout.addWidget(self.notes_view)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setFixedHeight(8)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.hide()
        self.progress_bar.setStyleSheet(
            f"QProgressBar {{ background: {t.surface_alt}; border: 1px solid {t.border}; border-radius: 4px; }}"
            f"QProgressBar::chunk {{ background: {t.accent}; border-radius: 3px; }}"
        )
        layout.addWidget(self.progress_bar)

        self.status_label = QLabel("")
        self.status_label.setObjectName("cardMeta")
        self.status_label.setWordWrap(True)
        self.status_label.setStyleSheet(card_meta_style())
        layout.addWidget(self.status_label)

        outer.addWidget(card)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)

        self.ignore_button = QPushButton("忽略此版本")
        self.ignore_button.setFixedHeight(32)
        self.ignore_button.setStyleSheet(card_button_style("secondary"))
        self.ignore_button.clicked.connect(self._on_ignore)
        btn_row.addWidget(self.ignore_button)

        self.browser_button = QPushButton("打开发布页")
        self.browser_button.setFixedHeight(32)
        self.browser_button.setStyleSheet(card_button_style("secondary"))
        self.browser_button.setEnabled(bool(self.release.html_url))
        self.browser_button.clicked.connect(self._on_open_browser)
        btn_row.addWidget(self.browser_button)

        btn_row.addStretch()

        self.cancel_button = QPushButton("取消下载")
        self.cancel_button.setFixedHeight(32)
        self.cancel_button.setStyleSheet(card_button_style("secondary"))
        self.cancel_button.setEnabled(False)
        self.cancel_button.hide()
        self.cancel_button.clicked.connect(self._on_cancel)
        btn_row.addWidget(self.cancel_button)

        self.later_button = QPushButton("稍后提醒")
        self.later_button.setFixedHeight(32)
        self.later_button.setStyleSheet(card_button_style("secondary"))
        self.later_button.clicked.connect(self.close)
        btn_row.addWidget(self.later_button)

        self.download_button = QPushButton("下载并更新")
        self.download_button.setFixedHeight(32)
        self.download_button.setStyleSheet(card_button_style("primary"))
        self.download_button.setEnabled(self.release.asset is not None)
        self.download_button.clicked.connect(self._on_primary_action)
        btn_row.addWidget(self.download_button)

        outer.addLayout(btn_row)

    def _on_primary_action(self) -> None:
        if self.downloaded_path is not None:
            self._apply_downloaded_update()
            return
        self._start_download()

    def _start_download(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            return
        self.download_button.setEnabled(False)
        self.ignore_button.setEnabled(False)
        self.cancel_button.show()
        self.cancel_button.setEnabled(True)
        self.progress_bar.show()
        self.progress_bar.setRange(0, 0)
        self.status_label.setText("正在连接 GitHub Releases…")

        worker = UpdateDownloadWorker(self.release, self)
        worker.progress.connect(self._on_progress)
        worker.finished.connect(self._on_download_finished)
        worker.failed.connect(self._on_download_failed)
        self._worker = worker
        worker.start()

    def _on_progress(self, progress: DownloadProgress) -> None:
        if progress.stage == "connect":
            self.progress_bar.setRange(0, 0)
            self.status_label.setText("正在连接下载服务器…")
        elif progress.stage == "download":
            if progress.total > 0:
                self.progress_bar.setRange(0, 100)
                pct = min(100, int(progress.downloaded * 100 / progress.total))
                self.progress_bar.setValue(pct)
                self.status_label.setText(
                    f"正在下载：{_format_size(progress.downloaded)} / {_format_size(progress.total)}（{pct}%）"
                )
            else:
                self.progress_bar.setRange(0, 0)
                self.status_label.setText(f"正在下载：{_format_size(progress.downloaded)}")
        elif progress.stage == "verify":
            self.progress_bar.setRange(0, 0)
            self.status_label.setText("正在校验安装包 SHA-256…")
        elif progress.stage == "complete":
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setValue(100)

    def _on_download_finished(self, path_str: str) -> None:
        self.downloaded_path = Path(path_str)
        self.cancel_button.setEnabled(False)
        self.cancel_button.hide()
        self.download_button.setEnabled(True)
        self.download_button.setText("立即安装并重启")
        self.ignore_button.setEnabled(True)
        self.status_label.setText(f"下载并校验完成：{path_str}")

    def _on_download_failed(self, error: str) -> None:
        self.cancel_button.setEnabled(False)
        self.cancel_button.hide()
        self.download_button.setEnabled(self.release.asset is not None)
        self.ignore_button.setEnabled(True)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.status_label.setText(f"更新失败：{error}")

    def _apply_downloaded_update(self) -> None:
        if self.downloaded_path is None:
            return
        try:
            plan = prepare_and_apply_update(self.downloaded_path, launch=True)
        except Exception as exc:
            self.status_label.setText(f"启动安装失败：{exc}")
            return

        if plan.requires_exit:
            self.status_label.setText(plan.message)
            app = QApplication.instance()
            if app is not None:
                app.quit()
        else:
            self.status_label.setText(plan.message)
            QMessageBox.information(self, "更新已准备就绪", plan.message)

    def _on_cancel(self) -> None:
        if self._worker is not None:
            self._worker.cancel()
            self.status_label.setText("正在取消下载…")
            self.cancel_button.setEnabled(False)

    def _on_ignore(self) -> None:
        set_ignored_version(self.release.version)
        self.accept()

    def _on_open_browser(self) -> None:
        if self.release.html_url:
            QDesktopServices.openUrl(QUrl(self.release.html_url))

    def closeEvent(self, event) -> None:
        if self._worker is not None and self._worker.isRunning():
            self._worker.cancel()
            self._worker.wait(1500)
        super().closeEvent(event)
