"""No real API key: isolated vault, HTTP protocol and Qt configuration tests."""
from copy import deepcopy
from dataclasses import replace
import importlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid
import socket
import ssl
from types import SimpleNamespace
from io import BytesIO
from urllib.error import HTTPError, URLError

import pytest
from PySide6.QtWidgets import QApplication, QLineEdit
from PySide6.QtCore import QSettings, QTimer

from automation_studio.goal_model_provider_host import BoundedGoalModelProviderHost, GoalModelProviderWorkerSpec
from automation_studio.provider_credentials import (
    WindowsProviderCredentialStore, DEEPSEEK_PROVIDER as PROVIDER,
    DEEPSEEK_ENDPOINT as ENDPOINT, DEEPSEEK_ENV as ENV,
)

ROOT = Path(__file__).resolve().parents[1]
MODEL = "deepseek-v4-pro"
REGRESSION_META = {"tiers": ("focused",), "area": "s3_deepseek_provider", "serial": True,
    "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True}


class Vault:
    def __init__(self): self.items = {}
    def exists(self, provider, endpoint): return (provider, endpoint) in self.items
    def read(self, provider, endpoint): return self.items.get((provider, endpoint))
    def save(self, provider, endpoint, secret): self.items[provider, endpoint] = secret
    def delete(self, provider, endpoint): self.items.pop((provider, endpoint), None)


def host(vault):
    data = json.loads((ROOT / "config/s3_brain_provider_registry.json").read_text(encoding="utf8"))
    return BoundedGoalModelProviderHost([GoalModelProviderWorkerSpec.from_dict(s) for s in data["providers"]],
        credential_store=vault)


@pytest.fixture
def worker(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "provider_workers"))
    module = importlib.import_module("deepseek_goal_model_worker")
    monkeypatch.setenv(ENV, "isolated-protocol-token")
    return module


def envelope():
    return {"schema": "goal_model_provider_worker_request_v0_1", "provider_id": PROVIDER,
        "model_id": MODEL, "settings": {"api_base_url": ENDPOINT}, "request": {
            "request_id": "request.test", "timeout_ms": 1000,
            "user_goal_text": {"text": "Preserve the declared data goal.", "locale": "en-US"},
            "authoring_projection": {"schema": "safe_projection"},
            "repair_context": {"diagnostic": {"code": "DATA_PARSE_INVALID"}},
            "private_memory": "not part of the authoring projection",
            "response_schema": {"schema_id": "brain_authoring_typed_edit_patch_v0_4",
                "projection_revision_exact": "projection.test", "document_revision_exact": "document.test",
                "authoring_id_allowlist": ["data.parse_scalar"], "connection_kind_enum": ["exec", "data"],
                "edit_op_enum": ["SET_PARAM"], "existing_object_ref_allowlist": ["existing_node_1"],
                "local_ref_pattern": "^new_node_[1-9][0-9]*$", "edit_count": {"min": 1, "max": 2},
                "set_param_targets": [{"existing_ref": "existing_node_1", "parameter": "trim_whitespace",
                    "value_contract": {"accepted_json_types": ["boolean"]}}]}}}


def patch():
    return {"schema": "brain_authoring_typed_edit_patch_v0_4", "projection_revision": "projection.test",
        "document_revision": "document.test", "edits": [{"op": "SET_PARAM",
            "object_ref": {"existing_ref": "existing_node_1"}, "parameter": "trim_whitespace", "value": True}]}


def api_response(value=None):
    return {"model": MODEL, "choices": [{"finish_reason": "stop", "message": {
        "content": json.dumps(patch() if value is None else value)}}]}


def test_real_windows_vault_uses_unique_test_target_and_removes_it():
    if os.name != "nt": pytest.skip("Windows Credential Manager")
    vault = WindowsProviderCredentialStore(namespace="Koyori/ProviderTests/" + uuid.uuid4().hex)
    assert not vault.exists(PROVIDER, ENDPOINT)
    try:
        vault.save(PROVIDER, ENDPOINT, "isolated-non-api-value")
        assert vault.exists(PROVIDER, ENDPOINT) and vault.read(PROVIDER, ENDPOINT) == "isolated-non-api-value"
        vault.save(PROVIDER, ENDPOINT, "updated-non-api-value")
        assert vault.read(PROVIDER, ENDPOINT) == "updated-non-api-value"
    finally: vault.delete(PROVIDER, ENDPOINT)
    assert not vault.exists(PROVIDER, ENDPOINT)


@pytest.mark.parametrize("change", ["provider", "endpoint", "worker", "allowlist", "unregistered"])
def test_secret_only_enters_exact_registered_child_environment(monkeypatch, change):
    vault = Vault(); h = host(vault)
    vault.save(PROVIDER, ENDPOINT, "isolated-saved-token")
    monkeypatch.setenv(ENV, "isolated-environment-token")
    spec = h._registered_spec(PROVIDER, MODEL)
    child = h._sanitized_environment(spec)
    assert child[ENV] == "isolated-saved-token" and os.environ[ENV] == "isolated-environment-token"
    local = h._registered_spec("provider.ollama.local", "qwen2.5:7b-instruct")
    assert ENV not in h._sanitized_environment(local)
    changes = {"provider": {"provider_id": "provider.other"},
        "endpoint": {"settings": {"api_base_url": "https://other.example"}},
        "worker": {"worker_argv": (sys.executable, "other_worker.py")},
        "allowlist": {"env_allowlist": ()}, "unregistered": {}}
    altered = replace(spec, **changes[change])
    if change != "unregistered": h._specs[(altered.provider_id, altered.model_id)] = altered
    with pytest.raises(ValueError): h._sanitized_environment(altered)


def test_worker_complete_schema_and_only_safe_projection_sent(worker, monkeypatch):
    seen = []
    def http(path, key, timeout, body=None):
        seen.append(body); return api_response()
    monkeypatch.setattr(worker, "_http", http)
    result = worker.handle(envelope())
    assert result["ok"] and result["finish_reason"] == "schema_complete"
    assert result["candidate"] == patch() and result["candidate_count"] == 1
    assert result["schema_constrained"] and result["request_id"] == "request.test"
    body = seen[0]
    assert body["response_format"] == {"type": "json_object"} and "tools" not in body
    text = json.dumps(body)
    assert "private_memory" not in text and "isolated-protocol-token" not in text


@pytest.mark.parametrize("case", ["empty", "length", "invalid_json", "invalid_patch", "tools", "different_model", "secret_echo"])
def test_worker_does_not_attest_incomplete_or_illegal_output(worker, monkeypatch, case):
    response = api_response(); row = response["choices"][0]
    if case == "empty": row["message"]["content"] = "  "
    if case == "length": row["finish_reason"] = "length"
    if case == "invalid_json": row["message"]["content"] = "{"
    if case == "invalid_patch": row["message"]["content"] = json.dumps(dict(patch(), document_revision="wrong"))
    if case == "tools": row["message"]["tool_calls"] = [{"function": "forbidden"}]
    if case == "different_model": response["model"] = "other-model"
    if case == "secret_echo": row["message"]["content"] = "isolated-protocol-token"
    monkeypatch.setattr(worker, "_http", lambda *_: response)
    result = worker.handle(envelope())
    assert not result["ok"] and not result["schema_constrained"] and result["finish_reason"] != "schema_complete"
    assert "isolated-protocol-token" not in json.dumps(result)
    if case == "tools": assert result["tool_call_count"] == 1


@pytest.mark.parametrize("private", ["C:\\Users\\private\\data.json", {"hwnd": 12345},
    {"schema": "blueprint_v2", "nodes": []}, {"memory_repository": "private"}])
def test_cloud_rejects_local_identity_in_projected_parameter_before_http(worker, monkeypatch, private):
    calls = []
    monkeypatch.setattr(worker, "_http", lambda *args: calls.append(args))
    env = envelope(); env["request"]["repair_context"]["current_candidate"] = {"params": {"value": private}}
    result = worker.handle(env)
    assert not calls and result["error_code"] == "DEEPSEEK_LOCAL_IDENTITY_NOT_FOR_CLOUD"


@pytest.mark.parametrize("failure,expected", [(401, "DEEPSEEK_HTTP_401"), (429, "DEEPSEEK_HTTP_429"),
    (TimeoutError(), "DEEPSEEK_HTTP_TIMEOUT"), (URLError("unavailable"), "DEEPSEEK_NETWORK_ERROR")])
def test_worker_http_errors_are_truthful_and_do_not_echo_bodies(worker, monkeypatch, failure, expected):
    def http(*_):
        if isinstance(failure, int): raise HTTPError(ENDPOINT, failure, "isolated-protocol-token", {}, None)
        raise failure
    monkeypatch.setattr(worker, "_http", http)
    result = worker.handle(envelope())
    assert result["error_code"] == expected and not result["ok"]
    assert "isolated-protocol-token" not in json.dumps(result)


def test_connection_check_has_no_authoring_payload_and_no_candidate(worker, monkeypatch):
    seen = []
    monkeypatch.setattr(worker, "_http", lambda *args, **kwargs: seen.append(args) or {"data": [{"id": MODEL}]})
    env = envelope(); env["request"] = {"request_id": "connection", "timeout_ms": 1000,
        "response_schema": {"schema_id": worker.CONNECTION_SCHEMA}}
    result = worker.handle(env)
    assert seen[0][0] == "/models" and len(seen[0]) == 3
    assert result["ok"] and result["candidate_count"] == 0 and not result["schema_constrained"]


def test_worker_cli_missing_key_keeps_existing_abi():
    env = dict(os.environ); env.pop(ENV, None)
    result = subprocess.run([sys.executable, str(ROOT / "provider_workers/deepseek_goal_model_worker.py")],
        input=json.dumps(envelope()), text=True, encoding="utf8", env=env, capture_output=True, timeout=10)
    value = json.loads(result.stdout)
    assert result.returncode == 0 and value["error_code"] == "DEEPSEEK_API_KEY_MISSING"


def test_connection_uses_original_host_worker_without_a_key(monkeypatch):
    import automation_studio.device_health_admission as health
    monkeypatch.delenv(ENV, raising=False)
    monkeypatch.setattr(health, "require_device_health_admission", lambda **_: {"admitted": True})
    h = host(Vault())
    result = h.test_provider_connection(PROVIDER, MODEL)
    assert not result["ok"] and result["error_code"] == "DEEPSEEK_API_KEY_MISSING"
    assert h.active_worker_count() == 0


def test_worker_rejects_other_endpoint_before_http(worker, monkeypatch):
    calls = []
    monkeypatch.setattr(worker, "_http", lambda *args: calls.append(args))
    env = envelope(); env["settings"]["api_base_url"] = "https://other.example"
    result = worker.handle(env)
    assert not calls and result["error_code"] == "DEEPSEEK_WORKER_IDENTITY_INVALID"


def test_ui_masked_save_update_delete_and_connection_result(tmp_path, monkeypatch):
    from automation_studio.ui_qt.widgets.brain_provider_dialog import BrainProviderDialog
    app = QApplication.instance() or QApplication([])
    vault = Vault(); h = host(vault)
    monkeypatch.delenv(ENV, raising=False)
    dialog = BrainProviderDialog(h, (PROVIDER, MODEL))
    assert dialog.key.echoMode() == QLineEdit.Password and not dialog.key.text()
    dialog.key.setText("isolated-ui-token"); dialog.save.click()
    assert not dialog.key.text() and "已保存" in dialog.state.text()
    dialog.key.setText("isolated-ui-token-updated"); dialog.save.click()
    assert vault.read(PROVIDER, ENDPOINT) == "isolated-ui-token-updated"
    monkeypatch.setattr(h, "test_provider_connection", lambda *_: {"ok": False, "error_code": "DEEPSEEK_HTTP_429"})
    dialog.test.click()
    assert not dialog.key.isEnabled()
    deadline = time.monotonic() + 3
    while dialog.thread is not None and time.monotonic() < deadline: app.processEvents(); time.sleep(.01)
    assert dialog.thread is None and "429" in dialog.result.text()
    from PySide6.QtGui import QFontDatabase, QFont
    QFontDatabase.addApplicationFont("C:/Windows/Fonts/msyh.ttc")
    dialog.setFont(QFont("Microsoft YaHei", 9))
    dialog.resize(680, 340)
    dialog.grab().save(str(tmp_path / "brain-provider-config.png"))
    dialog.delete.click(); assert not vault.exists(PROVIDER, ENDPOINT)
    dialog.key.setText("must-not-follow-selection")
    dialog.provider.setCurrentText("provider.ollama.local")
    assert not dialog.key.text() and not dialog.save.isEnabled()
    dialog.close()


def test_cloud_projection_requires_fresh_explicit_ui_consent(tmp_path):
    from automation_studio.ui_qt.widgets.failure_repair_panel import FailureRepairPanel
    app = QApplication.instance() or QApplication([])
    QSettings.setDefaultFormat(QSettings.IniFormat)
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(tmp_path / "settings"))
    panel = FailureRepairPanel()
    panel.snapshot = object()
    panel.source_revision = "same"; panel.current_revision = lambda: "same"
    panel.select_provider((PROVIDER, MODEL))
    panel.request_proposal()
    assert panel.thread is None and "云端投影尚未授权" in panel.text.toPlainText()
    panel.cloud_consent.setChecked(True)
    panel.request_proposal()
    assert panel.thread is None and not panel.cloud_consent.isChecked()
    panel.cloud_consent.setChecked(True)
    panel.select_provider(("provider.ollama.local", "qwen2.5:7b-instruct"))
    assert not panel.cloud_consent.isChecked()
    panel.close()


def test_ui_remembers_exact_selected_model_without_saving_a_secret(tmp_path):
    from automation_studio.ui_qt.widgets.failure_repair_panel import FailureRepairPanel
    from automation_studio.ui_qt.widgets.brain_provider_dialog import BrainProviderDialog
    app = QApplication.instance() or QApplication([])
    QSettings.setDefaultFormat(QSettings.IniFormat)
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(tmp_path / "settings"))
    panel = FailureRepairPanel(); panel.host = host(Vault()); panel._refresh_providers()
    def choose():
        dialog = next(w for w in app.topLevelWidgets() if isinstance(w, BrainProviderDialog) and w.isVisible())
        dialog.provider.setCurrentText(PROVIDER); dialog.model.setCurrentIndex(dialog.model.findData("deepseek-flash"))
        dialog.accept()
    QTimer.singleShot(0, choose)
    panel.configure_provider()
    assert tuple(panel.providers.currentData()) == (PROVIDER, "deepseek-flash")
    second = FailureRepairPanel()
    assert tuple(second.providers.currentData()) == (PROVIDER, "deepseek-flash")
    settings = QSettings()
    assert set(settings.allKeys()) == {"s3/brain_provider", "s3/brain_model"}
    second.close(); panel.close()


def _catalog_result(models):
    return SimpleNamespace(ok=MODEL in models, error_code="" if MODEL in models else "DEEPSEEK_MODEL_UNAVAILABLE",
        finish_reason="connection_test_complete", detail=json.dumps({"http_status": 200, "available_model_ids": models}))


@pytest.mark.parametrize("models", [[MODEL], ["deepseek-flash"]])
def test_connection_budget_accepts_api_catalog_and_keeps_registration_separate(monkeypatch, models):
    h = host(Vault()); before = h.diagnostics()["registered_identities"]
    seen = []
    monkeypatch.setattr(h, "invoke_bounded", lambda spec, request, budget:
        seen.append((request, budget)) or (_catalog_result(models), 10516, False, None))
    result = h.test_provider_connection(PROVIDER, MODEL)
    assert seen[0][1] > 10516 > 8000
    assert seen[0][0]["timeout_ms"] < seen[0][1] and seen[0][1] == 30000
    assert result["http_budget_ms"] == 25000 and result["elapsed_ms"] == 10516
    rows = {row["model_id"]: row for row in h.diagnostics()["model_availability"]}
    assert rows[MODEL]["state"] == ("API_AVAILABLE" if MODEL in models else "API_UNAVAILABLE")
    assert rows["deepseek-flash"]["state"] == ("API_AVAILABLE" if "deepseek-flash" in models else "API_UNAVAILABLE")
    assert all(row["source"] == "api_models_response" for row in rows.values())
    assert before == h.diagnostics()["registered_identities"]
    h.save_provider_credential(PROVIDER, MODEL, "isolated-new-token")
    assert not h.diagnostics()["model_availability"]


@pytest.mark.parametrize("code,timed_out", [("DEEPSEEK_HTTP_401", False), ("DEEPSEEK_HTTP_429", False),
    ("DEEPSEEK_HTTP_TIMEOUT", False), ("", True)])
def test_failed_connection_is_unverified_not_model_unavailable(monkeypatch, code, timed_out):
    h = host(Vault())
    monkeypatch.setattr(h, "invoke_bounded", lambda *_: (_catalog_result([MODEL]), 1, False, None))
    h.test_provider_connection(PROVIDER, MODEL)
    assert h.diagnostics()["model_availability"]
    failed = SimpleNamespace(ok=False, error_code=code, detail="HTTP failure", finish_reason="provider_error")
    monkeypatch.setattr(h, "invoke_bounded", lambda *_: (failed, 30000, timed_out, None))
    result = h.test_provider_connection(PROVIDER, MODEL)
    assert not result["ok"] and not h.diagnostics()["model_availability"]


def test_http_progress_uses_existing_proxy_once_and_never_logs_credentials(worker, monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(worker.request, "getproxies", lambda: {"https": "http://user:private-proxy-token@proxy.invalid:1"})
    # A diagnostic must not add another slow Windows bypass/reverse-DNS query.
    monkeypatch.setattr(worker.request, "proxy_bypass", lambda *_: pytest.fail("extra bypass lookup"))
    class Response(BytesIO):
        status = 200
    class Opener:
        def open(self, req, timeout):
            calls.append((req.full_url, req.method, timeout))
            return Response(b'{"data":[]}')
    monkeypatch.setattr(worker.request, "build_opener", lambda *handlers: Opener())
    diagnostics = {}
    assert worker._http("/models", "isolated-api-token", 1, diagnostics=diagnostics) == {"data": []}
    stderr = capsys.readouterr().err
    assert len(calls) == 1 and calls[0][1] == "GET"
    assert diagnostics["phase"] == "response_decode" and diagnostics["http_status"] == 200
    assert diagnostics["https_proxy_configured"] is True
    assert "isolated-api-token" not in stderr and "private-proxy-token" not in stderr


@pytest.mark.parametrize("reason,code", [(socket.gaierror(-2, "private-reason"), "DEEPSEEK_DNS_ERROR"),
    (ssl.SSLError(1, "private-reason"), "DEEPSEEK_TLS_ERROR")])
def test_connection_network_error_classification_without_raw_messages(worker, monkeypatch, capsys, reason, code):
    def http(*args, **kwargs): raise URLError(reason)
    monkeypatch.setattr(worker, "_http", http)
    env = envelope(); env["request"]["response_schema"] = {"schema_id": worker.CONNECTION_SCHEMA}
    result = worker.handle(env)
    assert result["error_code"] == code and not result["ok"]
    assert "private-reason" not in json.dumps(result) + capsys.readouterr().err


def test_host_timeout_keeps_safe_last_phase_and_closes_worker(monkeypatch):
    import automation_studio.goal_model_provider_host as module
    import automation_studio.device_health_admission as health
    monkeypatch.setattr(health, "require_device_health_admission", lambda **_: {"admitted": True})
    closed = []
    monkeypatch.setattr(module, "attach_process_to_parent_lifetime", lambda *_args, **_kwargs:
        SimpleNamespace(close=lambda: closed.append(True)))
    class Process:
        def __init__(self, args, **kwargs): self.args, self.returncode, self.calls = args, None, 0
        def communicate(self, input=None, timeout=None):
            self.calls += 1
            if self.calls == 1: raise subprocess.TimeoutExpired(self.args, timeout)
            return b'', b'DEEPSEEK_CONNECTION {"phase":"https_open","https_proxy_configured":true,"password":"isolated-secret"}\n'
        def poll(self): return self.returncode
        def terminate(self): self.returncode = -15
        def wait(self, timeout=None): return self.returncode
        def kill(self): self.returncode = -9
    monkeypatch.setattr(module.subprocess, "Popen", Process)
    h = host(Vault()); result = h.test_provider_connection(PROVIDER, MODEL)
    assert result["error_code"] == "PROVIDER_CONNECTION_TIMEOUT"
    assert result["diagnostics"]["worker_phase"] == "https_open"
    assert "isolated-secret" not in json.dumps(result)
    assert h.active_worker_count() == 0 and closed == [True]


def test_ui_model_source_labels_never_change_actual_model_identity(tmp_path, monkeypatch):
    from automation_studio.ui_qt.widgets.brain_provider_dialog import BrainProviderDialog
    from automation_studio.ui_qt.widgets.failure_repair_panel import FailureRepairPanel
    app = QApplication.instance() or QApplication([])
    monkeypatch.setenv("AUTOMATION_STUDIO_DATA_ROOT", str(tmp_path / "data"))
    QSettings.setDefaultFormat(QSettings.IniFormat)
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(tmp_path / "settings"))
    h = host(Vault()); dialog = BrainProviderDialog(h, (PROVIDER, MODEL))
    assert dialog.identity() == (PROVIDER, MODEL) and "已注册但未验证" in dialog.model.currentText()
    monkeypatch.setattr(h, "invoke_bounded", lambda *_: (_catalog_result([MODEL]), 10, False, None))
    result = h.test_provider_connection(PROVIDER, MODEL)
    dialog._tested(result); dialog._refresh()
    assert dialog.identity() == (PROVIDER, MODEL) and "返回可用" in dialog.model.currentText()
    index = dialog.model.findData("deepseek-flash")
    assert "返回不可用" in dialog.model.itemText(index)
    panel = FailureRepairPanel(); panel.host = h; panel._refresh_providers(); panel.select_provider((PROVIDER, MODEL))
    assert tuple(panel.providers.currentData()) == (PROVIDER, MODEL) and "返回可用" in panel.providers.currentText()
    dialog.close(); panel.close()


def test_device_health_rejection_is_identified_before_http_and_worker(monkeypatch):
    import automation_studio.device_health_admission as health
    import automation_studio.goal_model_provider_host as module
    from automation_studio.ui_qt.widgets.brain_provider_dialog import BrainProviderDialog
    def reject(**_):
        raise health.DeviceHealthAdmissionError({"reason": "HEALTH_OWNER_UNAVAILABLE", "admitted": False})
    monkeypatch.setattr(health, "require_device_health_admission", reject)
    monkeypatch.setattr(module.subprocess, "Popen", lambda *args, **kwargs: pytest.fail("must not start Worker"))
    h = host(Vault()); result = h.test_provider_connection(PROVIDER, MODEL)
    assert result["error_code"] == "HEALTH_OWNER_UNAVAILABLE"
    assert result["diagnostics"]["phase"] == "device_health_admission"
    assert not h.diagnostics()["model_availability"] and h.active_worker_count() == 0
    app = QApplication.instance() or QApplication([])
    dialog = BrainProviderDialog(h, (PROVIDER, MODEL)); dialog._tested(result)
    assert "尚未发送HTTP" in dialog.result.text()
    dialog.close()


def test_health_budget_exhaustion_does_not_blame_credentials_or_http(monkeypatch):
    import automation_studio.device_health_admission as health
    import automation_studio.goal_model_provider_host as module
    monkeypatch.setattr(module, "PROVIDER_CONNECTION_HOST_TIMEOUT_MS", 10)
    monkeypatch.setattr(module, "PROVIDER_CONNECTION_HTTP_TIMEOUT_MS", 5)
    def late_health(**_): time.sleep(.02)
    monkeypatch.setattr(health, "require_device_health_admission", late_health)
    monkeypatch.setattr(module.subprocess, "Popen", lambda *args, **kwargs: pytest.fail("must not start Worker"))
    h = host(Vault()); result = h.test_provider_connection(PROVIDER, MODEL)
    assert result["error_code"] == "PROVIDER_CONNECTION_TIMEOUT"
    assert result["diagnostics"]["phase"] == "device_health_admission"
    assert result["diagnostics"]["device_health_ms"] >= 10
