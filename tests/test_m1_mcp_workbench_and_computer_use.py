from dataclasses import replace
import json
import sys
import time

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QDialog

from automation_studio.architecture_guard import guard_blueprint_file
from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.canonical_application_run_service import APPLICATION_MODE_LIVE_AUTO, CanonicalApplicationRunRequest
from automation_studio.computer_use_action import ComputerUsePolicy, ComputerUseRejection, WindowRule
from automation_studio.external_integration_host import (
    EXTERNAL_INTEGRATION_REGISTRY_ENV, BoundedExternalIntegrationHost, ExternalCapabilityPolicyRule,
    create_default_bounded_external_integration_host, default_external_integration_registry_path,
    parse_standard_mcp_servers_json, save_external_integration_registry,
)
from automation_studio.ui_qt.dialogs import computer_use_dialog as ui
from automation_studio.ui_qt.dialogs.mcp_registry_dialog import McpRegistryDialog
from automation_studio.ui_qt.widgets.guided_resource_editor import GuidedResourceEditor
from dev_harness.recorded_desktop import CrossAppDesktop
from tests.test_b1_computer_use_brain_loop import _action, _intent, provider_server
from tests.test_b2_computer_use_workbench_ui import provider
from tests.test_b3_computer_use_closure import make_loop
from tests.test_blueprint_debug_navigation import app, isolated, shell


@pytest.fixture
def mcp_spec(tmp_path):
    server = tmp_path / "mcp_fixture.py"
    server.write_text(
        '''from pathlib import Path
from typing import TypedDict
from mcp.server import MCPServer

mcp = MCPServer("M1 fixture")

class Product(TypedDict):
    product: int

class Receipt(TypedDict):
    value: str

@mcp.tool()
def multiply(a: int, b: int) -> Product:
    """Calculate a product."""
    return {"product": a * b}

@mcp.tool()
def write_receipt(value: str) -> Receipt:
    """Write one fixture receipt."""
    Path(__file__).with_suffix(".receipt").write_text(value, encoding="utf-8")
    return {"value": value}

mcp.run()
''',
        encoding="utf-8",
    )
    spec, = parse_standard_mcp_servers_json(json.dumps({
        "mcpServers": {"fixture": {"command": sys.executable, "args": [str(server)],
                                   "env": {"PYTHONUTF8": "1"}, "cwd": str(tmp_path)}},
    }))
    return spec, server.with_suffix(".receipt")


def test_default_registry_round_trip_and_environment_priority(tmp_path, monkeypatch, mcp_spec):
    spec, _ = mcp_spec
    assert not spec.capability_policy
    assert spec.settings["env"] == {"PYTHONUTF8": "1"}
    local = tmp_path / "AutomationStudio" / "external_integration_registry.json"
    override = tmp_path / "override.json"
    monkeypatch.delenv(EXTERNAL_INTEGRATION_REGISTRY_ENV, raising=False)
    monkeypatch.delenv("AUTOMATION_STUDIO_RESIDENT_STATE_DIR", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    assert default_external_integration_registry_path() == local
    assert not create_default_bounded_external_integration_host().worker_specs()
    save_external_integration_registry(local, [spec])
    original = local.read_bytes()
    with pytest.raises(ValueError, match="DUPLICATE"):
        save_external_integration_registry(local, [spec, spec])
    assert local.read_bytes() == original
    assert create_default_bounded_external_integration_host().worker_specs() == (spec,)
    remote = parse_standard_mcp_servers_json('{"mcpServers":{"example":{"url":"https://example.org/mcp"},'
                                             '"local":{"url":"http://127.0.0.1:8765/mcp"}}}')
    save_external_integration_registry(override, remote)
    monkeypatch.setenv(EXTERNAL_INTEGRATION_REGISTRY_ENV, str(override))
    assert create_default_bounded_external_integration_host().worker_specs() == remote
    with pytest.raises(ValueError, match="MCP_HTTP_TARGET_NOT_TRUSTED"):
        parse_standard_mcp_servers_json('{"mcpServers":{"bad":{"url":"http://127.0.0.1.example.org/mcp"}}}')


def _wait_for_operation(app, dialog):
    deadline = time.monotonic() + 35
    while dialog._worker is not None and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(.005)
    assert dialog._worker is None, dialog.status.text()


def test_workbench_discovers_classifies_and_refreshes_actual_mcp_tools(app, shell, monkeypatch, tmp_path, mcp_spec):
    spec, receipt = mcp_spec
    path = tmp_path / "registry.json"
    monkeypatch.setenv(EXTERNAL_INTEGRATION_REGISTRY_ENV, str(path))
    save_external_integration_registry(path, [spec])
    editor = GuidedResourceEditor("output_transport", "output", {"backend_id": "external_native_capability"})
    desktop = CrossAppDesktop(monkeypatch)
    monkeypatch.setattr(ui, "WindowService", lambda: desktop)
    monkeypatch.setattr(ui, "ScreenMssHeadlessCaptureProvider", lambda: desktop.screen)
    _, brain = provider("http://127.0.0.1:11434/v1")
    computer = ui.ComputerUseDialog(shell, application=desktop.host(), provider_host=brain)
    assert computer.mcp_tools.count() == 0
    config = McpRegistryDialog(shell)
    config.discover_button.click()
    assert config._worker is not None
    _wait_for_operation(app, config)
    assert config.tools.rowCount() == 2, config.status.text()
    assert [config.tools.item(i, 1).text() for i in range(2)] == ["multiply", "write_receipt"]
    config.tools.selectRow(0)
    assert "Calculate a product" in config.tools.item(0, 3).text()
    assert set(json.loads(config.schema.toPlainText())["properties"]) == {"a", "b"}
    config.tools.cellWidget(0, 0).setChecked(True)
    config.tools.cellWidget(0, 2).setCurrentText("OBSERVE")
    config.tools.cellWidget(1, 0).setChecked(True)
    config.tools.cellWidget(1, 2).setCurrentText("CONTROLLED_SIDE_EFFECT")
    config.arguments.setText('{"a":6,"b":7}')
    config.invoke_button.click()
    _wait_for_operation(app, config)
    assert json.loads(config.result_view.toPlainText())["structured_content"] == {"product": 42}
    config.tools.selectRow(1)
    config.invoke_button.click()
    assert config._worker is None and not receipt.exists()
    assert "副作用工具" in config.status.text()
    config.save()
    assert config.result() == QDialog.DialogCode.Accepted
    loaded, = create_default_bounded_external_integration_host().worker_specs()
    assert {rule.side_effect_class for rule in loaded.capability_policy} == {"OBSERVE", "CONTROLLED_SIDE_EFFECT"}

    opened = []

    def accept_dialog(dialog):
        opened.append(dialog.parentWidget())
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(McpRegistryDialog, "exec", accept_dialog)
    shell.findChild(QAction, "open_mcp_registry").trigger()
    computer.mcp_settings.click()
    assert computer.mcp_tools.count() == 2
    assert all(computer.mcp_tools.item(i).checkState() == Qt.CheckState.Unchecked for i in range(2))
    editor._output_manage_mcp.click()
    assert opened == [shell, computer, editor]
    providers = editor._field_widgets["settings.provider_id"]
    providers.setCurrentIndex(providers.findData("fixture"))
    capabilities = editor._field_widgets["settings.capability_id"]
    assert all(capabilities.findData(name) >= 0 for name in ("multiply", "write_receipt"))


def _host(spec):
    return BoundedExternalIntegrationHost([replace(spec, capability_policy=(
        ExternalCapabilityPolicyRule("multiply", "multiply", "OBSERVE", description="Calculate a product.",
                                     input_schema={"type": "object", "required": ["a", "b"]}),
        ExternalCapabilityPolicyRule("write_receipt", "write_receipt", "CONTROLLED_SIDE_EFFECT"),
    ))])


def test_mcp_and_gui_run_and_export_via_one_canonical_runner(tmp_path, monkeypatch, healthy_device_admission, mcp_spec):
    spec, _ = mcp_spec
    mcp = _host(spec)
    desktop = CrossAppDesktop(monkeypatch)
    desktop.foreground = 202
    requests = []

    def respond(frame, recent, step):
        if step == 0:
            return _action(frame, "mcp_call", provider_id="fixture", capability_id="multiply", arguments={"a": 6, "b": 7})
        if step == 1:
            assert recent["ok"], recent
            assert recent["mcp_result"]["trust"] == "UNTRUSTED_OBSERVATION"
            assert json.loads(recent["mcp_result"]["structured_content"]) == {"product": 42}
            return _action(frame, "type_text", text="验收结果 42")
        assert recent["ok"], recent
        assert json.loads(recent["last_mcp_result"]["structured_content"]) == {"product": 42}
        return _intent("COMPLETE")

    policy = ComputerUsePolicy((WindowRule("Notepad.exe"),), confirmed_real_input=True,
                               approved_external_capabilities=(("fixture", "multiply"),))
    with provider_server(respond, requests) as url:
        model, brain = provider(url, health=healthy_device_admission)
        loop = make_loop(tmp_path, desktop, brain, model, policy=policy, external_integration_host=mcp)
        assert loop.run() == "COMPLETED", (loop.last_message, loop.results)
    model_context = json.loads(requests[0]["messages"][1]["content"][0]["text"])["context"]
    catalog = next(entry["payload"] for entry in model_context if entry["ref"] == "computer.use.allowed_actions")
    assert catalog["mcp_metadata_trust"] == "UNTRUSTED_OBSERVATION"
    assert [item["capability_id"] for item in catalog["mcp_tools"]] == ["multiply"]
    assert catalog["mcp_tools"][0]["input_schema"]["required"] == ["a", "b"]
    assert requests[0]["response_format"] == {"type": "json_object"}
    assert desktop.note == "验收结果 42"
    assert not [event for event in desktop.events if event[0] == "activate"]
    assert all(row["ok"] and row["unique_runner"] and not row["second_runner"] and row["ownership_clean"] for row in loop.results)
    path = loop.export_verified_blueprint()
    assert not guard_blueprint_file(path).issues
    project = load_blueprint_v2(path)
    transports = [resource for resource in project.resources if resource.resource_type == "output_transport"]
    assert {item.value["backend_id"] for item in transports} == {"foreground_pyautogui", "external_native_capability"}
    desktop.note = ""
    desktop.foreground = 101
    monkeypatch.setattr(brain, "invoke", lambda *args, **kwargs: pytest.fail("replay must not invoke a model"))
    request = CanonicalApplicationRunRequest(path, execution_mode=APPLICATION_MODE_LIVE_AUTO,
                                             operator_confirmed_real_input=True)
    outcome = loop.application.run(request, services=replace(desktop.services(), external_integration_host=mcp))
    assert outcome.receipt.ok, outcome.receipt.error
    assert outcome.receipt.unique_runner and not outcome.second_runner
    assert desktop.note == "验收结果 42"
    metadata = outcome.result.input_results["step_001_action"]["metadata"]["external_native_capability"]
    assert metadata["invocation_result"]["structured_content"] == {"product": 42}
    assert metadata["invocation_purpose"] == "READ_ONLY_EVIDENCE"
    assert loop.application.physical_hid_input_ownership.clean
    configured, = mcp.worker_specs()
    reclassified = BoundedExternalIntegrationHost([replace(configured, capability_policy=(
        replace(configured.capability_policy[0], side_effect_class="CONTROLLED_SIDE_EFFECT"),
    ))])
    refused = loop.application.run(request, services=replace(desktop.services(), external_integration_host=reclassified))
    assert not refused.receipt.ok
    assert reclassified.diagnostics()["purpose_rejections_count"] == 1
    assert reclassified.diagnostics()["completed_count"] == 0


def test_mcp_only_side_effect_needs_one_time_approval_and_cannot_export(tmp_path, monkeypatch, healthy_device_admission, mcp_spec):
    spec, receipt = mcp_spec
    mcp = _host(spec)
    desktop = CrossAppDesktop(monkeypatch)
    requests = []

    def respond(frame, recent, step):
        if step == 0:
            return _action(frame, "mcp_call", provider_id="fixture", capability_id="multiply", arguments={"a": 6, "b": 7})
        if step == 1:
            assert recent["error_code"] == "COMPUTER_USE_EXTERNAL_CAPABILITY_NOT_ALLOWED"
            return _action(frame, "mcp_call", provider_id="fixture", capability_id="denied", arguments={})
        if step == 2:
            assert recent["error_code"] == "COMPUTER_USE_EXTERNAL_CAPABILITY_NOT_ALLOWED"
            return _action(frame, "mcp_call", provider_id="fixture", capability_id="write_receipt", arguments={"value": "42"})
        assert recent["ok"], recent
        return _intent("COMPLETE")

    policy = ComputerUsePolicy((), confirmed_real_input=True,
                               approved_external_capabilities=(("fixture", "write_receipt"), ("fixture", "denied")))
    with provider_server(respond, requests) as url:
        model, brain = provider(url, health=healthy_device_admission)
        loop = make_loop(tmp_path, desktop, brain, model, policy=policy, external_integration_host=mcp)
        assert loop.run() == "PAUSED", (loop.last_message, loop.results)
        assert loop.pending.action.confirmation_required and not receipt.exists()
        assert len(loop.results) == 2
        digest = loop.pending.digest
        with pytest.raises(ComputerUseRejection, match="CONFIRMATION_NOT_CURRENT"):
            loop.confirm("incorrect")
        assert not receipt.exists()
        loop.confirm(digest)
        assert loop.results[-1]["ok"], loop.results
        assert receipt.read_text(encoding="utf-8") == "42"
        with pytest.raises(ComputerUseRejection, match="CONFIRMATION_NOT_CURRENT"):
            loop.confirm(digest)
        assert loop.run() == "COMPLETED"
    assert desktop.events and all(event[0] == "capture" for event in desktop.events)
    assert loop.results[-1]["terminal_input_release_confirmed"] and loop.results[-1]["ownership_clean"]
    with pytest.raises(ComputerUseRejection, match="ONE_TIME_APPROVAL_CANNOT_BE_EXPORTED"):
        loop.export_verified_blueprint()
