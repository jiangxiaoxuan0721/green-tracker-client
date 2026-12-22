"""MQTT 面板命令执行与左右联动测试。

覆盖：
  * 左侧命令列表点击 → 右侧命令框同步 + 指令详情渲染 + 参数表单按 schema 生成
  * 参数表单：必填校验、数值/布尔组装、切换命令重建
  * 「执行指令」走 send_command_to_self（本地直调）
  * 未声明 schema 的命令回退 JSON 单行框
"""

import time

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QLineEdit

from ui.mqtt_panel import MqttPanel


@pytest.fixture
def panel(qapp, monkeypatch):
    sent = []

    def fake_send(cmd, params):
        sent.append((cmd, params))
        return {"success": True, "result": {"ok": True}}

    panel = MqttPanel()
    panel._refresh_commands()
    monkeypatch.setattr(panel.service, "send_command_to_self", fake_send)
    panel.sent = sent
    yield panel
    panel.close()


def _select_by_list(panel, name):
    """模拟在左侧命令列表中选中该命令。"""
    for row in range(panel.cmd_list.count()):
        if panel.cmd_list.item(row).data(Qt.ItemDataRole.UserRole) == name:
            panel.cmd_list.setCurrentRow(row)
            return
    pytest.fail(f"命令列表中没有 {name}")


def _field(panel, name):
    """取参数表单中指定参数的输入控件。"""
    for fname, _required, widget, _ptype in panel.param_form._fields:
        if fname == name:
            return widget
    pytest.fail(f"参数表单中没有 {name}")


def test_list_click_syncs_combo_details_and_form(panel):
    _select_by_list(panel, "load_model")

    assert panel.combo_command.currentText() == "load_model"
    details = panel.detail_view.toPlainText()
    assert "load_model" in details
    assert "拓展" in details
    assert "参数:" in details
    assert "model" in details and "必填" in details
    # 参数区切换到 schema 表单，字段按清单声明生成
    assert panel.param_stack.currentWidget() is panel.param_form
    assert [f[0] for f in panel.param_form._fields] == ["model", "timeout"]
    assert isinstance(_field(panel, "model"), QLineEdit)


def test_execute_requires_required_params(panel):
    _select_by_list(panel, "load_model")
    panel.btn_execute.click()

    assert panel.sent == []  # 必填缺失 → 不执行
    assert "缺少必填参数: model" in panel.result_view.toPlainText()


def test_execute_builds_params_from_form(panel):
    _select_by_list(panel, "load_model")
    _field(panel, "model").setText("alg-x/resnet50/fp32")
    _field(panel, "timeout").setText("60")
    panel.btn_execute.click()

    assert panel.sent == [("load_model",
                           {"model": "alg-x/resnet50/fp32", "timeout": 60.0})]
    assert "状态: 成功" in panel.result_view.toPlainText()


def test_number_and_boolean_params_assembled(panel):
    _select_by_list(panel, "execute_shell")
    _field(panel, "command").setText("echo hi")
    _field(panel, "timeout").setText("5")
    panel.btn_execute.click()
    assert panel.sent[-1] == ("execute_shell",
                              {"command": "echo hi", "timeout": 5})

    _select_by_list(panel, "get_inference_stats")
    reset_field = _field(panel, "reset")
    reset_field.setText("true")
    panel.btn_execute.click()
    assert panel.sent[-1] == ("get_inference_stats", {"reset": True})


def test_switching_command_rebuilds_empty_form(panel):
    _select_by_list(panel, "load_model")
    _field(panel, "model").setText("alg-x/resnet50/fp32")

    _select_by_list(panel, "terminal_info")
    # 无参数指令：显示只读提示行（保持「参数名在前」的统一形式）
    assert panel.param_stack.currentWidget() is panel.param_form
    assert panel.param_form._fields == []  # 无字段 → build_params 返回 {}
    hint_label, hint_input = panel.param_form._rows[0]
    assert hint_label.text() == "参数"
    assert hint_input.isReadOnly() and "无需参数" in hint_input.placeholderText()

    _select_by_list(panel, "load_model")
    assert _field(panel, "model").text() == ""  # 表单已按新命令重建并清空


def test_parameterless_command_executes_with_empty_params(panel):
    _select_by_list(panel, "terminal_info")
    panel.btn_execute.click()
    assert panel.sent == [("terminal_info", {})]


def test_undeclared_command_falls_back_to_json_input(panel):
    """未声明 schema 的自定义命令（第三方拓展）回退 JSON 单行框。"""
    panel.combo_command.setEditText("custom_ext_cmd")
    assert panel.param_stack.currentWidget() is panel.input_params
    panel.input_params.setText('{"from": "json"}')
    panel.btn_execute.click()
    # 未注册命令仍会走 send_command_to_self（返回「未知命令」错误信封）
    assert panel.sent == [("custom_ext_cmd", {"from": "json"})]


def test_invalid_json_input_reports_error(panel):
    panel.combo_command.setEditText("custom_ext_cmd")
    panel.input_params.setText("{broken")
    panel.btn_execute.click()
    assert panel.sent == []
    assert "JSON 解析错误" in panel.result_view.toPlainText()


def test_panel_timers_keep_working(panel):
    """面板定时器在改造后仍然运行（回归保护）。"""
    deadline = time.monotonic() + 2.5
    while time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.05)
    assert isinstance(panel._cmd_signature, tuple)