# Frontend UI Redesign Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把 GTClient 迁移到“左侧一级导航 + 卡片工作区 + 底部状态条”的新前端，建立可热切换的主题系统、算法模型池、任务/执行单元卡片和下载取消能力，并让全部测试通过。

**Architecture:** 先建立 `ui/theme.py` 作为全局颜色来源，再由 `MainWindow` 统一持有导航、页面栈和状态条。业务页面只实现内容和 `on_enter()`，不再自己管理返回按钮或状态区。推理引擎从单模型改成模型池，任务按 key 使用模型，采集链路切到 `SessionCollector`。

**Tech Stack:** Python 3.12 / PyQt6 / pytest / onnxruntime / requests

**Spec:** `docs/superpowers/specs/2026-12-18-frontend-ui-redesign-design.md`

## Global Constraints

- 左侧导航只有五个一级菜单：任务、执行单元、算法、上传、MQTT。
- 不显示首页，不显示返回主页/返回上一级按钮。
- 主题三套全做：`light`、`dark_sidebar`、`dark`；默认 `dark`；用户可切换并持久化。
- 主题热切换，无需重启；禁止新增写死色号。
- 底部状态条固定一行：`模型 N 已加载 | 任务 N 运行中 | 单元 N | 内存 X MiB | MQTT 状态 | 时间`。
- 算法本地呈现必须是卡片，不允许恢复表格/列表。
- 下载必须串行，下载中可取消；取消是协作式检查点，不强杀线程。
- `卸载` 只从内存移除；`删除` 删磁盘目录，二次确认，已加载或任务占用时禁止。
- 引擎支持多模型驻留；每个任务指定一个模型 key；同一张图不跑多个模型。
- 多任务并发；后台 MQTT/上传线程不因切页停止。
- 进入页面自动执行一次必然操作；同类操作未完成时不得叠加 worker。
- 局域网全量扫描仍为手动按钮。
- 测试环境统一使用 `tests/conftest.py` 的 `qapp` fixture（offscreen）。

---

### Task 1: 实现主题系统

**Files:**
- Create: `ui/theme.py`
- Create: `tests/test_theme.py`
- Modify: `ui/main_window.py`（后续 Task 2 调用，本任务只提供接口）

**Interfaces:**
- Consumes: `config.config_dir()`
- Produces:
  - `Theme` dataclass with token attributes
  - `THEMES: dict[str, Theme]`
  - `ThemeManager.instance() -> ThemeManager`
  - `ThemeManager.current() -> Theme`
  - `ThemeManager.set(name: str) -> None`
  - `ThemeManager.load() -> None`
  - `ThemeManager.theme_changed = pyqtSignal(str)`
  - `tokens() -> Theme`
  - `qss() -> str`
  - `apply(app) -> None`

- [ ] **Step 1: Write failing tests**

```python
# tests/test_theme.py
import json

import pytest

import ui.theme as theme_mod


def test_all_themes_have_required_tokens():
    required = {
        "bg", "surface", "surface_alt", "border",
        "text", "text_muted", "text_on_accent",
        "accent", "accent_hover", "success", "warning", "danger",
        "nav_bg", "nav_text", "nav_active_bg", "nav_active_text",
        "statusbar_bg", "card_bg", "card_border",
    }
    for name, theme in theme_mod.THEMES.items():
        missing = required - set(vars(theme))
        assert not missing, f"{name} missing {missing}"


def test_default_theme_is_dark(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    manager = theme_mod.ThemeManager.instance()
    manager.load()
    assert manager.name == "dark"


def test_set_persists_theme(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    manager = theme_mod.ThemeManager.instance()
    manager.set("light")
    path = manager._config_path()
    assert json.loads(path.read_text()) == {"theme": "light"}


def test_invalid_config_falls_back_to_dark(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    manager = theme_mod.ThemeManager.instance()
    manager._config_path().write_text(json.dumps({"theme": "purple"}))
    manager.load()
    assert manager.name == "dark"


def test_qss_contains_theme_colors():
    theme_mod.ThemeManager.instance().set("dark_sidebar")
    style = theme_mod.qss()
    assert theme_mod.THEMES["dark_sidebar"].bg in style
    assert "QPushButton" in style
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `/home/jiangxiaoxuan/miniconda3/envs/green-client/bin/python -m pytest tests/test_theme.py -q`

Expected: FAIL with `ModuleNotFoundError: No module named 'ui.theme'`

- [ ] **Step 3: Implement `ui/theme.py`**

```python
"""全局主题系统：所有颜色从 token 取值，禁止在控件里写死色号。"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, asdict

from PyQt6.QtCore import QObject, pyqtSignal

from config import config_dir


@dataclass(frozen=True)
class Theme:
    bg: str
    surface: str
    surface_alt: str
    border: str
    text: str
    text_muted: str
    text_on_accent: str
    accent: str
    accent_hover: str
    success: str
    warning: str
    danger: str
    nav_bg: str
    nav_text: str
    nav_active_bg: str
    nav_active_text: str
    statusbar_bg: str
    card_bg: str
    card_border: str


THEMES = {
    "light": Theme(
        bg="#F5F5F5", surface="#FFFFFF", surface_alt="#EFF6F7", border="#BDBDBD",
        text="#2D2D2D", text_muted="#757575", text_on_accent="#FFFFFF",
        accent="#4A90A4", accent_hover="#3D7A8C", success="#66BB6A",
        warning="#FFA726", danger="#EF5350",
        nav_bg="#FFFFFF", nav_text="#2D2D2D", nav_active_bg="#4A90A4",
        nav_active_text="#FFFFFF", statusbar_bg="#FFFFFF",
        card_bg="#FFFFFF", card_border="#BDBDBD",
    ),
    "dark_sidebar": Theme(
        bg="#F5F5F5", surface="#FFFFFF", surface_alt="#EFF6F7", border="#BDBDBD",
        text="#2D2D2D", text_muted="#757575", text_on_accent="#FFFFFF",
        accent="#4A90A4", accent_hover="#3D7A8C", success="#66BB6A",
        warning="#FFA726", danger="#EF5350",
        nav_bg="#2D2D2D", nav_text="#CFD8DA", nav_active_bg="#4A90A4",
        nav_active_text="#FFFFFF", statusbar_bg="#FFFFFF",
        card_bg="#FFFFFF", card_border="#BDBDBD",
    ),
    "dark": Theme(
        bg="#1E2A2E", surface="#26363B", surface_alt="#314449", border="#3A4A4F",
        text="#E3EBEC", text_muted="#9FB1B5", text_on_accent="#FFFFFF",
        accent="#5BAFC6", accent_hover="#7FC4D6", success="#66BB6A",
        warning="#FFB74D", danger="#EF6B65",
        nav_bg="#171F22", nav_text="#CFD8DA", nav_active_bg="#4A90A4",
        nav_active_text="#FFFFFF", statusbar_bg="#26363B",
        card_bg="#26363B", card_border="#3A4A4F",
    ),
}


class ThemeManager(QObject):
    theme_changed = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self.name = "dark"

    @classmethod
    def instance(cls) -> "ThemeManager":
        global _manager
        if _manager is None:
            _manager = cls()
        return _manager

    def _config_path(self):
        return os.path.join(config_dir(), "theme.json")

    def load(self) -> None:
        try:
            with open(self._config_path(), encoding="utf-8") as stream:
                value = json.load(stream).get("theme")
        except (OSError, ValueError):
            value = None
        self.name = value if value in THEMES else "dark"

    def set(self, name: str) -> None:
        if name not in THEMES:
            raise ValueError(f"未知主题: {name}")
        self.name = name
        path = self._config_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as stream:
            json.dump({"theme": name}, stream)
        self.theme_changed.emit(name)


_manager: ThemeManager | None = None


def tokens() -> Theme:
    return THEMES[ThemeManager.instance().name]


def qss() -> str:
    t = tokens()
    return f"""
QWidget {{ background: {t.bg}; color: {t.text}; }}
QPushButton {{
    background: {t.surface}; color: {t.text};
    border: 2px solid {t.border}; border-radius: 6px; padding: 6px 14px;
}}
QPushButton:hover {{ border-color: {t.accent}; }}
QPushButton:disabled {{ color: {t.text_muted}; background: {t.surface_alt}; }}
QLineEdit, QComboBox, QPlainTextEdit {{
    background: {t.surface}; color: {t.text};
    border: 1px solid {t.border}; border-radius: 4px; padding: 4px 8px;
}}
QStatusBar {{ background: {t.statusbar_bg}; color: {t.text}; }}
QToolTip {{ background: {t.surface}; color: {t.text}; border: 1px solid {t.border}; }}
"""


def apply(app) -> None:
    app.setStyleSheet(qss())
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `/home/jiangxiaoxuan/miniconda3/envs/green-client/bin/python -m pytest tests/test_theme.py -q`

Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add ui/theme.py tests/test_theme.py
git commit -m "feat(theme): 添加可切换主题系统"
```

---

### Task 2: 重构主窗口外壳

**Files:**
- Modify: `ui/main_window.py`
- Create: `tests/test_main_window_shell.py`

**Interfaces:**
- Consumes: `ui.theme.ThemeManager.instance()`, `tokens()`, `apply()`, `qss()`
- Produces:
  - `MainWindow.show_page(name: str) -> None`
  - `MainWindow.on_page_enter(name: str) -> None`
  - `MainWindow.refresh_status_bar() -> None`

- [ ] **Step 1: Write failing tests**

```python
# tests/test_main_window_shell.py
from PyQt6.QtWidgets import QApplication

from ui.main_window import MainWindow


def test_shell_has_five_navigation_buttons(qapp):
    window = MainWindow()
    assert window.nav_buttons.keys() == {
        "tasks", "units", "algorithms", "upload", "mqtt"
    }
    assert "home" not in window.nav_buttons


def test_show_page_activates_stack_and_calls_enter(qapp, monkeypatch):
    window = MainWindow()
    entered = []
    monkeypatch.setattr(window, "on_page_enter", entered.append)
    window.show_page("algorithms")
    assert window.stack.currentWidget() is window.nav_pages["algorithms"]
    assert entered == ["algorithms"]
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `/home/jiangxiaoxuan/miniconda3/envs/green-client/bin/python -m pytest tests/test_main_window_shell.py -q`

Expected: FAIL with `AttributeError: 'MainWindow' object has no attribute 'nav_buttons'`

- [ ] **Step 3: Add shell helpers to `ui/main_window.py`**

```python
from PyQt6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QMenu,
    QPushButton, QStackedWidget, QStatusBar, QToolButton, QVBoxLayout, QWidget,
)
from ui.theme import ThemeManager, apply, qss, tokens

NAV_ITEMS = [
    ("tasks", "任务"),
    ("units", "执行单元"),
    ("algorithms", "算法"),
    ("upload", "上传"),
    ("mqtt", "MQTT"),
]


class MainWindow(QWidget):
    def __init__(self):
        super().__init__()
        init_data_sensor(interval=5.0)
        self._auto_start_mqtt()
        self._cloud_tasks: list[dict] = []
        self.nav_pages: dict[str, QWidget] = {}
        self.nav_buttons: dict[str, QPushButton] = {}
        self._status_labels: dict[str, QLabel] = {}
        self._build_shell()
        self.init_ui()
        self._start_edge_deployment()

    def _build_shell(self) -> None:
        apply(QApplication.instance())
        root = QHBoxLayout(self)
        sidebar = QFrame()
        sidebar.setFixedWidth(150)
        side_layout = QVBoxLayout(sidebar)
        side_layout.setContentsMargins(8, 12, 8, 12)

        for key, label in NAV_ITEMS:
            button = QPushButton(label)
            button.setObjectName("navButton")
            button.clicked.connect(lambda _checked=False, k=key: self.show_page(k))
            self.nav_buttons[key] = button
            side_layout.addWidget(button)

        side_layout.addStretch()
        theme_button = QToolButton()
        theme_button.setText("主题")
        theme_menu = QMenu(theme_button)
        for name, text in (("light", "浅色"), ("dark_sidebar", "深色侧栏"), ("dark", "全深色")):
            action = theme_menu.addAction(text)
            action.setCheckable(True)
            action.setData(name)
            action.triggered.connect(lambda _checked=False, n=name: ThemeManager.instance().set(n))
        theme_button.setMenu(theme_menu)
        ThemeManager.instance().theme_changed.connect(self._refresh_theme)
        side_layout.addWidget(theme_button)

        root.addWidget(sidebar)

        self.stack = QStackedWidget()
        root.addWidget(self.stack, 1)

        outer = QVBoxLayout()
        outer.addLayout(root)
        self.status_bar = QStatusBar()
        outer.addWidget(self.status_bar)
        self.setLayout(outer)

        for key in ("models", "tasks", "units", "memory", "mqtt", "clock"):
            label = QLabel()
            self._status_labels[key] = label
            self.status_bar.addWidget(label)

        self.status_timer = QTimer(self)
        self.status_timer.timeout.connect(self.refresh_status_bar)
        self.status_timer.start(1000)
        self._refresh_theme(ThemeManager.instance().name)

    def _refresh_theme(self, _name: str) -> None:
        apply(QApplication.instance())
        self.setStyleSheet(qss())
        t = tokens()
        for key, button in self.nav_buttons.items():
            button.setStyleSheet(
                f"QPushButton {{ background: {t.nav_active_bg if key == self._current_page() else t.nav_bg}; "
                f"color: {t.nav_active_text if key == self._current_page() else t.nav_text}; "
                f"border: none; padding: 10px; text-align: left; }}"
            )

    def _current_page(self) -> str | None:
        widget = self.stack.currentWidget()
        for key, page in self.nav_pages.items():
            if page is widget:
                return key
        return None

    def show_page(self, name: str) -> None:
        if name not in NAV_ITEMS:
            raise ValueError(f"未知页面: {name}")
        if name not in self.nav_pages:
            self.nav_pages[name] = self._create_page(name)
            self.stack.addWidget(self.nav_pages[name])
        self.stack.setCurrentWidget(self.nav_pages[name])
        self._refresh_theme(ThemeManager.instance().name)
        self.on_page_enter(name)

    def _create_page(self, name: str) -> QWidget:
        if name == "tasks":
            from ui.collection_monitor import CollectionMonitorPage
            return CollectionMonitorPage(self)
        if name == "units":
            from ui.device_manager import DeviceManagerPage
            return DeviceManagerPage(self)
        if name == "algorithms":
            from ui.model_panel import ModelPanel
            return ModelPanel(self)
        if name == "upload":
            from ui.upload_window import UploadPage
            return UploadPage({}, self)
        from ui.mqtt_panel import MqttPanel
        return MqttPanel(self)

    def on_page_enter(self, name: str) -> None:
        page = self.nav_pages.get(name)
        enter = getattr(page, "on_enter", None)
        if callable(enter):
            enter()

    def refresh_status_bar(self) -> None:
        from device import get_device_state_manager
        from inference import get_engine
        from inference.metrics import rss_snapshot

        engine = get_engine()
        tasks = [card for card in getattr(self.nav_pages.get("tasks"), "task_cards", {}).values()
                 if getattr(card, "is_running", False)]
        devices = [d for d in get_device_state_manager().get_all_devices()
                   if not getattr(d, "is_virtual", False)]
        current, _ = rss_snapshot()
        values = {
            "models": f"◉ 模型 {len(engine.loaded_models())} 已加载",
            "tasks": f"任务 {len(tasks)} 运行中",
            "units": f"单元 {len(devices)}",
            "memory": f"内存 {current:.0f} MiB",
            "mqtt": "MQTT 已连接" if getattr(self, "_mqtt_connected", False) else "MQTT 未连接",
            "clock": QTime.currentTime().toString("HH:mm"),
        }
        for key, label in self._status_labels.items():
            label.setText(values[key])
```

- [ ] **Step 4: Remove old HomePage navigation and back buttons**

In `ui/main_window.py`, delete `home_page = HomePage(self)`, `self.stack.addWidget(self.home_page)`, and `show_home_page()`. In `ui/collection_monitor.py`, `ui/device_manager.py`, `ui/device_assign.py`, `ui/model_panel.py`, `ui/upload_window.py`, and `ui/mqtt_panel.py`, remove every `QPushButton("← 返回")` / `QPushButton("返回主页")` and the following `clicked.connect` line that calls `show_home_page`, `go_back`, or `show_monitor_page` for the purpose of returning.

- [ ] **Step 5: Add lifecycle hooks**

```python
# in ui/collection_monitor.py
class CollectionMonitorPage(QWidget):
    def on_enter(self):
        self.refresh_tasks()

    def refresh_tasks(self):
        from task.manager import get_task_manager
        tasks = get_task_manager().get_all_tasks()
        for session_id, task in tasks.items():
            if session_id not in self.task_cards:
                self._add_task_card(session_id, task.session_name)
```

```python
# in ui/model_panel.py
class ModelPanel(QWidget):
    def on_enter(self):
        self.refresh_cloud_algorithms()
        self.refresh_manifest()
        self._populate()
```

```python
# in ui/device_manager.py
class DeviceManagerPage(QWidget):
    def on_enter(self):
        self.on_page_show()
```

- [ ] **Step 6: Run tests to verify they pass**

Run: `/home/jiangxiaoxuan/miniconda3/envs/green-client/bin/python -m pytest tests/test_main_window_shell.py -q`

Expected: PASS

- [ ] **Step 7: Commit**

```bash
git add ui/main_window.py ui/collection_monitor.py ui/device_manager.py ui/device_assign.py ui/model_panel.py ui/upload_window.py ui/mqtt_panel.py tests/test_main_window_shell.py
git commit -m "feat(ui): 重构主窗口为新外壳"
```

---

### Task 3: 实现引擎模型池

**Files:**
- Modify: `inference/engine.py`
- Create: `tests/test_engine_pool.py`

**Interfaces:**
- Consumes: existing `_load`, `_Model`, `NoActiveModelError`
- Produces:
  - `InferenceEngine.load_model(key: tuple[str, str]) -> dict`
  - `InferenceEngine.unload_model(key: tuple[str, str]) -> dict`
  - `InferenceEngine.predict_with_model(key: tuple[str, str], image_path: str) -> dict`
  - `InferenceEngine.predict_context_with_model(key: tuple[str, str], image_path: str) -> tuple[dict, dict, dict, str]`
  - `InferenceEngine.loaded_models() -> list[dict]`

- [ ] **Step 1: Write failing tests**

```python
# tests/test_engine_pool.py
from types import SimpleNamespace

import inference.engine as engine_mod


def _fake_model(precision):
    return SimpleNamespace(
        identity={"arch": "resnet50", "precision": precision},
        loaded_at="2026-12-18T00:00:00Z",
    )


def test_two_models_can_be_loaded_and_unloaded_independently():
    engine = engine_mod.InferenceEngine()
    engine._models[("resnet50", "fp32")] = _fake_model("fp32")
    engine._models[("resnet50", "int8")] = _fake_model("int8")

    assert {m["precision"] for m in engine.loaded_models()} == {"fp32", "int8"}
    assert engine.unload_model(("resnet50", "fp32"))["unloaded"] is True
    assert len(engine.loaded_models()) == 1
    assert engine.loaded_models()[0]["key"] == ("resnet50", "int8")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `/home/jiangxiaoxuan/miniconda3/envs/green-client/bin/python -m pytest tests/test_engine_pool.py -q`

Expected: FAIL with `AttributeError: 'InferenceEngine' object has no attribute '_models'`

- [ ] **Step 3: Implement model pool in `inference/engine.py`**

```python
    def __init__(self) -> None:
        self._state = threading.Lock()
        self._loading = threading.Lock()
        self._model: _Model | None = None
        self._revision = 0
        self._latencies = deque(maxlen=1000)
        self._models: dict[tuple[str, str], _Model] = {}
        self._default_key: tuple[str, str] | None = None
        self._clear_stats()

    def loaded_models(self) -> list[dict]:
        with self._state:
            return [
                {"key": key, "arch": model.identity["arch"],
                 "precision": model.identity["precision"], "loaded_at": model.loaded_at}
                for key, model in self._models.items()
            ]

    def load_model(self, key: tuple[str, str]) -> dict:
        arch, precision = key
        return self._load(arch, precision, None, None)

    def unload_model(self, key: tuple[str, str]) -> dict:
        with self._state:
            model = self._models.pop(key, None)
            if model is None:
                return {"unloaded": False, "key": key}
            if self._model is model:
                self._model = None
                self._revision += 1
        return {"unloaded": True, "arch": key[0], "precision": key[1]}

    def _model_for(self, key: tuple[str, str]) -> _Model:
        with self._state:
            model = self._models.get(key)
            if model is None:
                raise NoActiveModelError(f"模型未加载: {key[0]}/{key[1]}")
            return model

    def predict_with_model(self, key: tuple[str, str], image_path: str) -> dict:
        return _run_prediction(self._model_for(key), image_path)

    def predict_context_with_model(self, key: tuple[str, str], image_path: str) -> tuple[dict, dict, dict, str]:
        return _run_prediction_context(self, self._model_for(key), image_path)
```

`_run_prediction(model, image_path)` 和 `_run_prediction_context(engine, model, image_path)` 由现有 `predict()` / `predict_with_context()` 的方法体抽取成模块级函数；两个旧方法改为调用它们。抽取时保持现有统计、告警和耗时逻辑不变。

- [ ] **Step 4: Keep compatibility wrappers**

```python
    def load(self, arch: str, precision: str, backend: str | None = "cpu") -> dict:
        result = self._load(arch, precision, backend, None)
        self._default_key = (arch, precision)
        return result

    def unload(self) -> dict:
        key = getattr(self, "_default_key", None)
        if key:
            return self.unload_model(key)
        return {"unloaded": False, "reason": "no_active_model"}

    def predict(self, image_path: str) -> dict:
        key = getattr(self, "_default_key", None)
        if key is None:
            raise NoActiveModelError("尚未加载模型")
        return self.predict_with_model(key, image_path)
```

- [ ] **Step 5: Run tests**

Run: `/home/jiangxiaoxuan/miniconda3/envs/green-client/bin/python -m pytest tests/test_engine_pool.py tests/test_inference_edge.py -q`

Expected: PASS

- [ ] **Step 6: Commit**

```bash
git add inference/engine.py tests/test_engine_pool.py
git commit -m "feat(inference): 支持多模型池"
```

---

### Task 4: 算法中心卡片与下载取消

**Files:**
- Modify: `inference/downloader.py`
- Rewrite: `ui/model_panel.py`
- Create: `tests/test_model_panel_cards.py`

**Interfaces:**
- Consumes: `ThemeManager`, `InferenceEngine.load_model/unload_model/loaded_models`, `download_package`
- Produces:
  - `download_package(algorithm_id, arch, precision, entry, *, remaining=None, on_progress=None, cancel_event=None)`
  - `remove_installed_model(arch: str, precision: str) -> None`
  - `ModelPanel.download_selected()` (queued)
  - `ModelPanel.cancel_download()`
  - `ModelPanel.delete_selected()`

- [ ] **Step 1: Add cancel/delete tests**

```python
# tests/test_model_panel_cards.py
import threading

import pytest

import inference.downloader as downloader_mod


def test_download_package_honours_cancel_event(monkeypatch, tmp_path):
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
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `/home/jiangxiaoxuan/miniconda3/envs/green-client/bin/python -m pytest tests/test_model_panel_cards.py -q`

Expected: FAIL with `unexpected keyword argument 'cancel_event'`

- [ ] **Step 3: Implement downloader changes**

在 `inference/downloader.py` 的 `download_package()` 中增加参数 `cancel_event=None`，并在函数体开头加入：

```python
    def check_cancel():
        if cancel_event is not None and cancel_event.is_set():
            raise RuntimeError("下载已取消")

    check_cancel()
```

然后在以下三个现有位置各插入一行 `check_cancel()`：

1. `transfer.receive(partial, relative, location.path, expected_size)` 之后
2. SHA-256 校验循环中 `remaining()` 调用之后
3. `transfer.report("install")` 之前

保留原有 `try/except` 失败上报逻辑，不要改动重试和校验顺序。

追加删除函数：

```python
def remove_installed_model(arch: str, precision: str) -> None:
    directory = paths.model_dir(arch, precision)
    if os.path.isdir(directory):
        shutil.rmtree(directory)
```

- [ ] **Step 4: Rewrite `ui/model_panel.py` layout**

Replace the table with:

```python
from PyQt6.QtWidgets import QGridLayout, QScrollArea

class ModelPanel(QWidget):
    def __init__(self, main_window):
        super().__init__()
        self.engine = get_engine()
        self.cancel_event = threading.Event()
        self.download_queue: list[dict] = []
        self.cards: dict[tuple[str, str], QWidget] = {}
        self._build_cards_ui()

    def _build_cards_ui(self):
        from ui.theme import tokens
        t = tokens()
        outer = QVBoxLayout(self)
        title = QLabel("算法")
        title.setStyleSheet(f"font-size: 20px; color: {t.text};")
        outer.addWidget(title)

        self.cloud_area = QVBoxLayout()
        outer.addLayout(self.cloud_area)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        holder = QWidget()
        self.cards_grid = QGridLayout(holder)
        scroll.setWidget(holder)
        outer.addWidget(scroll, 1)

    def _make_card(self, key, entry, installed):
        from ui.theme import tokens
        t = tokens()
        card = QFrame()
        card.setStyleSheet(
            f"QFrame {{ background:{t.card_bg}; border:2px solid {t.card_border}; border-radius:8px; }}"
        )
        layout = QVBoxLayout(card)
        layout.addWidget(QLabel(f"{key[0]} / {key[1].upper()}"))
        state = "已加载" if key in {m["key"] for m in self.engine.loaded_models()} else "已安装"
        layout.addWidget(QLabel(state))
        load = QPushButton("加载")
        load.clicked.connect(lambda: self.engine.load_model(key))
        unload = QPushButton("卸载")
        unload.clicked.connect(lambda: self.engine.unload_model(key))
        delete = QPushButton("删除")
        delete.clicked.connect(lambda: self.delete_selected(key))
        for button in (load, unload, delete):
            layout.addWidget(button)
        return card
```

- [ ] **Step 5: Implement queue and cancel**

```python
    def download_selected(self, entry):
        self.download_queue.append(entry)
        if len(self.download_queue) == 1:
            self._run_next_download()

    def _run_next_download(self):
        if not self.download_queue:
            return
        entry = self.download_queue[0]
        self.cancel_event = threading.Event()
        key = (entry["arch"], entry["precision"])
        algorithm = self.manifest["algorithm_id"]

        def action(progress):
            return download_package(algorithm, *key, entry, on_progress=progress,
                                    cancel_event=self.cancel_event)

        def done(_result):
            self.download_queue.pop(0)
            self._populate()
            self._run_next_download()

        self._start(action, f"下载 {key[0]}/{key[1]}…", done, download_variant=key)

    def cancel_download(self):
        self.cancel_event.set()

    def delete_selected(self, key):
        if key in {m["key"] for m in self.engine.loaded_models()}:
            raise RuntimeError("请先卸载模型再删除")
        remove_installed_model(*key)
        self._populate()
```

- [ ] **Step 6: Run tests**

Run: `/home/jiangxiaoxuan/miniconda3/envs/green-client/bin/python -m pytest tests/test_model_panel_cards.py tests/test_api.py -q`

Expected: PASS

- [ ] **Step 7: Commit**

```bash
git add inference/downloader.py ui/model_panel.py tests/test_model_panel_cards.py
git commit -m "feat(models): 卡片化算法中心与取消下载"
```

---

### Task 5: 任务中心与采集推理接入

**Files:**
- Modify: `ui/collection_monitor.py`
- Modify: `device/collector.py`
- Create: `tests/test_task_cards.py`

**Interfaces:**
- Consumes: `InferenceEngine.predict_with_model`, `SessionCollector`
- Produces:
  - `TaskCard.model_key: tuple[str, str] | None`
  - `CollectionMonitorPage.refresh_tasks()`

- [ ] **Step 1: Write failing test**

```python
# tests/test_task_cards.py
from ui.collection_monitor import TaskCard


def test_task_card_has_model_key(qapp):
    card = TaskCard("s1", "任务A", "/tmp/data")
    assert card.model_key is None
    card.set_model_key(("resnet50", "fp32"))
    assert card.model_key == ("resnet50", "fp32")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `/home/jiangxiaoxuan/miniconda3/envs/green-client/bin/python -m pytest tests/test_task_cards.py -q`

Expected: FAIL with `AttributeError: 'TaskCard' object has no attribute 'model_key'`

- [ ] **Step 3: Add model binding and collector wiring**

在 `ui/collection_monitor.py` 的 `TaskCard.__init__()` 末尾追加一行：

```python
        self.model_key = None
```

并追加方法：

```python
# ui/collection_monitor.py
class TaskCard(QFrame):
    def set_model_key(self, key):
        self.model_key = key

    def _collect_loop(self):
        from device.collector import SessionCollector

        collector = SessionCollector(
            session_id=self.session_id,
            session_name=self.session_name,
            file_subtype=DataSubType.RGB,
        )
        collector.prepare()
        while self.is_running and not self.stop_event.is_set():
            try:
                count = collector.collect_once(model_key=self.model_key)
                self.collected_count += count
                self.count_label.setText(f"{self.collected_count} 条")
            except Exception as exc:
                print(f"采集错误: {exc}")
            time.sleep(1.0)
```

```python
# device/collector.py
    def collect_once(self, model_key=None) -> int:
        total = 0
        for info in self.state_manager.get_session_devices(self.session_id):
            total += self._collect_device(info, model_key=model_key)
        return total
```

在 `_collect_device()` 中，把现有 `for record in batch.records:` 循环里的文件分支替换为：

```python
            elif isinstance(record, LocalFileRecord):
                written += 1
                infer_and_report(self.session_id, record, model_key=model_key)
```

- [ ] **Step 4: Update pipeline signature**

把 `inference/pipeline.py` 的函数签名改为：

```python
def infer_and_report(session_id: str, record, model_key=None) -> dict | None:
```

并把现有的：

```python
result, model, alert, at = engine.predict_with_context(record.local_path)
```

替换为：

```python
if model_key is None:
    result, model, alert, at = engine.predict_with_context(record.local_path)
else:
    result, model, alert, at = engine.predict_context_with_model(model_key, record.local_path)
```

其余保存、上报逻辑保持不变。

- [ ] **Step 5: Run tests**

Run: `/home/jiangxiaoxuan/miniconda3/envs/green-client/bin/python -m pytest tests/test_task_cards.py tests/test_inference_edge.py tests/test_session_collector.py -q`

Expected: PASS

- [ ] **Step 6: Commit**

```bash
git add ui/collection_monitor.py device/collector.py inference/pipeline.py tests/test_task_cards.py
git commit -m "feat(tasks): 任务卡绑定算法并接入推理"
```

---

### Task 6: 执行单元中心卡片化

**Files:**
- Modify: `ui/device_manager.py`
- Create: `tests/test_device_cards.py`

**Interfaces:**
- Consumes: `DeviceManagerPage.on_enter()`, `get_device_state_manager()`
- Produces: `DeviceManagerPage.build_unit_cards()`

- [ ] **Step 1: Write failing test**

```python
# tests/test_device_cards.py
from ui.device_manager import DeviceManagerPage


def test_device_manager_has_card_grid(qapp):
    page = DeviceManagerPage.__new__(DeviceManagerPage)
    page.build_unit_cards()
    assert hasattr(page, "cards_grid")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `/home/jiangxiaoxuan/miniconda3/envs/green-client/bin/python -m pytest tests/test_device_cards.py -q`

Expected: FAIL with `AttributeError: build_unit_cards`

- [ ] **Step 3: Implement card grid**

```python
# ui/device_manager.py
    def build_unit_cards(self):
        from ui.theme import tokens
        t = tokens()
        if not hasattr(self, "cards_grid"):
            holder = QWidget()
            self.cards_grid = QGridLayout(holder)
            self._device_scroll.setWidget(holder)
        while self.cards_grid.count():
            item = self.cards_grid.takeAt(0)
            widget = item.widget()
            if widget:
                widget.deleteLater()

        devices = self.device_manager.get_all_devices()
        for index, device in enumerate(devices):
            card = QFrame()
            card.setStyleSheet(
                f"QFrame {{ background:{t.card_bg}; border:2px solid {t.card_border}; border-radius:8px; }}"
            )
            layout = QVBoxLayout(card)
            layout.addWidget(QLabel(device.ip))
            layout.addWidget(QLabel(device.device_type or "Unknown Device"))
            layout.addWidget(QLabel(device.status.value))
            self.cards_grid.addWidget(card, index // 2, index % 2)
```

- [ ] **Step 4: Run tests**

Run: `/home/jiangxiaoxuan/miniconda3/envs/green-client/bin/python -m pytest tests/test_device_cards.py tests/test_device_scanner.py tests/test_device_state.py -q`

Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add ui/device_manager.py tests/test_device_cards.py
git commit -m "feat(devices): 执行单元卡片化"
```

---

### Task 7: 上传与 MQTT 页面适配

**Files:**
- Modify: `ui/upload_window.py`
- Modify: `ui/mqtt_panel.py`
- Create: `tests/test_secondary_pages_theme.py`

**Interfaces:**
- Consumes: `ui.theme.tokens()`
- Produces: `UploadPage.on_enter()`, `MqttPanel.on_enter()`

- [ ] **Step 1: Write failing test**

```python
# tests/test_secondary_pages_theme.py
from ui.upload_window import UploadPage
from ui.mqtt_panel import MqttPanel


def test_secondary_pages_expose_on_enter(qapp):
    assert callable(getattr(UploadPage, "on_enter", None))
    assert callable(getattr(MqttPanel, "on_enter", None))
```

- [ ] **Step 2: Run test to verify it fails**

Run: `/home/jiangxiaoxuan/miniconda3/envs/green-client/bin/python -m pytest tests/test_secondary_pages_theme.py -q`

Expected: FAIL with `AssertionError`

- [ ] **Step 3: Add hooks and token-based colors**

```python
# ui/upload_window.py
    def on_enter(self):
        self.refresh_pending()

    def refresh_pending(self):
        from storage import paths
        self.status_label.setText(f"待上传目录: {paths.data_root()}")
```

```python
# ui/mqtt_panel.py
    def on_enter(self):
        self.refresh_status()

    def refresh_status(self):
        self.status_label.setText(
            f"MQTT {'已连接' if getattr(self, 'connected', False) else '未连接'}"
        )
```

Replace literal color strings in these two files with `tokens()` values.

- [ ] **Step 4: Run tests**

Run: `/home/jiangxiaoxuan/miniconda3/envs/green-client/bin/python -m pytest tests/test_secondary_pages_theme.py -q`

Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add ui/upload_window.py ui/mqtt_panel.py tests/test_secondary_pages_theme.py
git commit -m "feat(ui): 上传与 MQTT 页面接入主题"
```

---

### Task 8: 全量验证与收尾

**Files:**
- Modify: none unless a failing test reveals a defect
- Test: full suite

**Interfaces:**
- Consumes: all previous tasks

- [ ] **Step 1: Check for hardcoded colors**

Run: `grep -R "#[0-9A-Fa-f]\{6\}" ui --include="*.py" | grep -v "ui/theme.py"`

Expected: no output

- [ ] **Step 2: Run full test suite**

Run: `QT_QPA_PLATFORM=offscreen /home/jiangxiaoxuan/miniconda3/envs/green-client/bin/python -m pytest -q`

Expected: all tests pass, exit code 0

- [ ] **Step 3: Check spec acceptance criteria manually**

Verify:
- `ui/main_window.py` has exactly five `NAV_ITEMS`
- no `HomePage` in navigation
- `ui/theme.py` contains three themes and default dark
- `ui/model_panel.py` has `QGridLayout` and no `QTableWidget`
- `inference/engine.py` has `loaded_models`
- `inference/downloader.py` has `remove_installed_model`
- `device/collector.py` calls `infer_and_report`

- [ ] **Step 4: Commit fixups if needed**

```bash
git add -A
git commit -m "fix(ui): 收尾修正"
```

- [ ] **Step 5: Final status**

Run: `git status -sb`

Expected: clean working tree except intentionally untracked `.superpowers/`
