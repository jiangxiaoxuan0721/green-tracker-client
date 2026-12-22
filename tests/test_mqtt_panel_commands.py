"""ui.mqtt_panel — 命令列表自动刷新与结果区按宽度换行。

命令的启用状态会在运行时被改变（云端下发策略、本地策略文件改盘），
面板必须自己跟上，而不是等用户点「刷新」。
"""
import time

import pytest
from PyQt6.QtGui import QTextOption
from PyQt6.QtWidgets import QApplication, QTextEdit, QStyleFactory

from mqtt.commands import CommandHandler
from ui.mqtt_panel import MqttPanel, STYLES


def _combo_items(panel) -> list:
    return [panel.combo_command.itemText(i)
            for i in range(panel.combo_command.count())]


def _list_labels(panel) -> list:
    return [panel.cmd_list.item(i).text()
            for i in range(panel.cmd_list.count())]


def _flush_pending_refresh(seconds: float = 1.0):
    """处理 `_refresh_commands_if_changed` 排程的延迟重建（50ms singleShot）。"""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.02)


@pytest.fixture
def registry(monkeypatch):
    """隔离命令策略，避免污染其他用例。"""
    monkeypatch.setattr(CommandHandler, "_policy", {})
    monkeypatch.setattr(CommandHandler, "_file_cache", None)
    yield
    CommandHandler.reset_policy()


# ============================================================
# 结果区换行
# ============================================================

class TestResultViewWrapping:
    def test_wraps_at_widget_width(self, qapp):
        """结果按控件宽度换行，不再出现横向滚动条。"""
        panel = MqttPanel()
        panel.close()
        view = panel.result_view

        assert view.lineWrapMode() == QTextEdit.LineWrapMode.WidgetWidth
        # 超长无空格行（JSON / base64）也要硬断，否则仍会溢出
        assert view.wordWrapMode() == \
            QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere

    def test_content_is_not_truncated(self, qapp):
        panel = MqttPanel()
        panel.close()
        panel._show_result(True, {"stdout": "第一行\n第二行"})

        text = panel.result_view.toPlainText()
        assert "第一行" in text and "第二行" in text


# ============================================================
# 命令列表自动刷新
# ============================================================

class TestCommandListAutoRefresh:
    def test_disabled_command_drops_out_of_combo(self, qapp, registry):
        """云端策略禁用后：下拉框摘掉，左侧清单保留并标注「已禁用」。"""
        panel = MqttPanel()
        panel._refresh_commands()
        assert "cloud_probe" in _combo_items(panel)

        CommandHandler.apply_policy({"cloud_probe": False})
        panel._refresh_commands_if_changed()
        _flush_pending_refresh()

        assert "cloud_probe" not in _combo_items(panel)
        assert any(t.startswith("cloud_probe") and "已禁用" in t
                   for t in _list_labels(panel))

    def test_re_enabled_command_comes_back(self, qapp, registry):
        panel = MqttPanel()
        CommandHandler.apply_policy({"cloud_probe": False})
        panel._refresh_commands()
        assert "cloud_probe" not in _combo_items(panel)

        CommandHandler.apply_policy({"cloud_probe": True})
        panel._refresh_commands_if_changed()
        _flush_pending_refresh()

        assert "cloud_probe" in _combo_items(panel)

    def test_local_policy_file_change_is_picked_up(self, qapp, registry,
                                                   tmp_path, monkeypatch):
        """改本地策略文件后同样能在 2s 轮询内跟上（无需重启）。"""
        policy = tmp_path / "command_policy.json"
        policy.write_text('{"terminal_info": false}', encoding="utf-8")
        monkeypatch.setenv("GREEN_TRACKER_COMMAND_POLICY_FILE", str(policy))

        panel = MqttPanel()
        panel._refresh_commands()
        assert "terminal_info" not in _combo_items(panel)

    def test_no_rebuild_when_nothing_changed(self, qapp, registry, monkeypatch):
        """签名未变时不重建，避免每 2s 打断用户输入。"""
        panel = MqttPanel()
        panel._refresh_commands()

        calls = []
        monkeypatch.setattr(panel, "_refresh_commands", lambda: calls.append(1))
        panel._refresh_commands_if_changed()
        panel._refresh_commands_if_changed()

        assert calls == []

    def test_source_change_also_triggers_rebuild(self, qapp, registry):
        """同一命令的开关来源变化（default -> cloud）也要刷新（tooltip 会变）。"""
        panel = MqttPanel()
        panel._refresh_commands()

        CommandHandler.apply_policy({"cloud_probe": False})
        panel._refresh_commands_if_changed()

        spec = next(s for s in panel.service.describe_commands()
                    if s["name"] == "cloud_probe")
        assert spec["source"] == "cloud"


# ============================================================
# 前景色必须显式指定（Windows 深色主题下曾出现白字白底）
# ============================================================

class TestExplicitForeground:
    def test_combo_and_text_widgets_declare_text_color(self):
        """下拉框 / 输入框 / 结果区都要写明前景色。

        只写背景不写前景时，Windows 深色主题下系统 palette 给出白色文字，
        与浅色卡片背景重合，命令列表几乎看不清（Linux 浅色主题不受影响）。
        """
        sheet = STYLES["panel"]
        for selector in ("QLineEdit, QComboBox {",
                         "QTextEdit, QListWidget {",
                         "QComboBox QAbstractItemView {"):
            block = sheet.split(selector, 1)[1].split("}", 1)[0]
            assert "color:" in block, selector
            assert "background-color:" in block, selector

    def test_combo_popup_items_have_own_color(self):
        """下拉列表是独立弹出窗口，不继承 QComboBox 自身的前景色。"""
        sheet = STYLES["panel"]
        assert "QComboBox QAbstractItemView" in sheet
        assert "selection-color:" in sheet


class TestLightTheme:
    def test_palette_pins_dark_text(self, qapp):
        """应用启动时钉住浅色调色板，避免系统深色主题改写前景色。"""
        import main

        main._apply_light_theme(qapp)

        text = qapp.palette().color(main.QPalette.ColorRole.Text)
        assert text.name().lower() == "#2d2d2d"
        if "Fusion" in QStyleFactory.keys():
            assert qapp.style().objectName().lower() == "fusion"


# ============================================================
# 执行结果 YAML 风格渲染（嵌套结构便于查看）
# ============================================================

class TestResultYamlishFormatting:
    def test_nested_list_of_dicts_renders_indented(self, qapp):
        panel = MqttPanel()
        panel._show_result(True, {
            "installed": [
                {"arch": "resnet50", "precision": "int8", "verified": True},
                {"arch": "vit_b16", "precision": "fp32", "verified": False},
            ],
            "active": None,
            "backend": "cpu",
        })
        text = panel.result_view.toPlainText()

        assert "状态: 成功" in text
        assert "installed:" in text
        assert "- arch: resnet50" in text
        assert "precision: int8" in text
        assert "verified: true" in text
        assert "- arch: vit_b16" in text
        assert "verified: false" in text
        assert "active: null" in text
        assert "backend: cpu" in text
        panel.close()

    def test_field_order_is_preserved(self, qapp):
        panel = MqttPanel()
        panel._show_result(True, {
            "backend": "cpu",
            "installed": [{"sha256": "abc"}],
            "active": {"arch": "vit_b16"},
        })
        lines = panel.result_view.toPlainText().splitlines()

        assert lines[0] == "状态: 成功"
        assert lines[1] == "backend: cpu"
        assert lines[2] == "installed:"
        assert lines[3] == "  - sha256: abc"
        panel.close()

    def test_multiline_string_renders_as_block(self, qapp):
        panel = MqttPanel()
        panel._show_result(True, {"stdout": "第一行\n第二行"})
        text = panel.result_view.toPlainText()

        assert "stdout: |" in text
        assert "第一行" in text and "第二行" in text
        panel.close()

    def test_empty_containers_render_inline(self, qapp):
        panel = MqttPanel()
        panel._show_result(True, {"result": [], "extra": {}})
        text = panel.result_view.toPlainText()

        assert "result: []" in text and "extra: {}" in text
        panel.close()
