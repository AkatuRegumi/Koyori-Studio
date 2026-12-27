from dataclasses import replace
from hashlib import sha256

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QLineEdit

from automation_studio.architecture_guard import guard_blueprint_file
from automation_studio.canonical_application_run_service import CanonicalApplicationRunRequest, CanonicalApplicationRunService
from automation_studio.computer_use_action import ComputerUseRejection, WindowRule
from automation_studio.computer_use_capability_retention import (
    deliberate_computer_use_reuse, execute_retained_computer_use_capability, retain_computer_use_blueprint,
)
from automation_studio.external_integration_host import BoundedExternalIntegrationHost, ExternalCapabilityPolicyRule
from automation_studio.koyori_mcp_gateway import KoyoriMcpGateway
from automation_studio.learned_behavior_library import LEARNED_BEHAVIOR_LIBRARY_ROOT_ENV
from automation_studio.learned_capability_registry import create_default_learned_capability_registry_repository
from automation_studio.player1_physical_activity import Player1PhysicalActivityService
from automation_studio.strategy_memory_repository import DurableStrategyRepository
from automation_studio.ui_qt.dialogs import computer_use_dialog as ui
from dev_harness.recorded_desktop import CrossAppDesktop
from tests.test_b1_computer_use_brain_loop import _action, _intent, provider_server
from tests.test_b2_computer_use_workbench_ui import make_dialog, provider, wait_until
from tests.test_b3_computer_use_closure import make_loop
from tests.test_blueprint_debug_navigation import app, isolated, shell  # noqa: F401
from tests.test_m1_mcp_workbench_and_computer_use import mcp_spec  # noqa: F401


@pytest.fixture
def registry(tmp_path, monkeypatch):
    monkeypatch.setenv(LEARNED_BEHAVIOR_LIBRARY_ROOT_ENV, str(tmp_path / "library"))
    return create_default_learned_capability_registry_repository()


def _verified_desktop(frame, _recent, step):
    if step == 0:
        return _action(frame, "focus_window", window="window:ca")
    if step == 1:
        return _action(frame, "type_text", text="验收结果 42")
    if step == 2:
        return _action(frame, "ocr_read", region=None, expected_text="验收结果 42")
    return _intent("COMPLETE")


def _deny_provider(*_args, **_kwargs):
    pytest.fail("D3 must not call a model")


def _owner(desktop, repository):
    return CanonicalApplicationRunService(strategy_memory_repository=repository,
        player1_physical_activity_factory=lambda **kw: Player1PhysicalActivityService(
            backend=desktop.activity, quiet_period_ms=0, **kw))


def test_explicit_retention_model_free_replay_and_m2(shell, tmp_path, monkeypatch, healthy_device_admission, registry):
    desktop = CrossAppDesktop(monkeypatch)
    repository = DurableStrategyRepository(tmp_path / "memory.json")
    owner = _owner(desktop, repository)
    requests = []
    with provider_server(_verified_desktop, requests) as url:
        spec, brain = provider(url, health=healthy_device_admission)
        first = make_loop(tmp_path / "first", desktop, brain, spec, application=owner,
                          prefer_retained=True, capability_registry=registry)
        assert first.run() == "COMPLETED" and first.can_retain(), first.results
    assert not registry.path.exists() and not registry.library_repository.path.exists()
    assert any("0 命中" in step for step in first.cognition_trace)
    with pytest.raises(ComputerUseRejection, match="CONFIRMATION_REQUIRED"):
        retain_computer_use_blueprint(first, confirmed=False, display_name="Save result", registry=registry)
    assert not registry.path.exists()

    monkeypatch.setattr(ui, "WindowService", lambda: desktop)
    monkeypatch.setattr(ui, "ScreenMssHeadlessCaptureProvider", lambda: desktop.screen)

    def confirm(dialog):
        name, tags = dialog.findChildren(QLineEdit)
        name.setText("Save verified result")
        tags.setText("保存验收结果")
        return QDialog.DialogCode.Accepted

    with monkeypatch.context() as interaction:
        interaction.setattr(QDialog, "exec", confirm)
        dialog = ui.ComputerUseDialog(shell, application=owner, provider_host=brain)
        dialog.loop = first
        dialog.render_session()
        assert "REQUEST_MODEL_REASONING" in dialog.cognition.toPlainText()
        assert dialog.retain.isEnabled() and dialog.prefer_retained.isChecked()
        assert not dialog.escalate_retained_failure.isChecked()
        dialog.retain.click()
        assert "已收入能力库" in dialog.status.text(), dialog.status.text()
        dialog.close()
    state = registry.peek_metadata()
    row, = state["entries"]
    repeated = retain_computer_use_blueprint(first, confirmed=True, display_name="Save verified result",
                                            semantic_tags=["保存验收结果"], registry=registry)
    assert repeated.revision == row["revision"] and registry.peek_metadata() == state
    saved = registry.root / row["blueprint_relative_path"]
    original = saved.read_bytes()
    assert row["blueprint_sha256"] == "sha256:" + sha256(original).hexdigest()
    assert row["intent_family"] == "desktop_computer_use" and row["admission_state"] == "approved"
    assert not guard_blueprint_file(saved).issues
    projected, = KoyoriMcpGateway(tmp_path).koyori_query_learned_capabilities("保存验收结果")["capabilities"]
    assert projected["capability_id"] == row["capability_id"] and projected["revision"] == row["revision"]

    monkeypatch.setattr(brain, "invoke", _deny_provider)
    desktop.note = ""
    desktop.foreground = None
    second = make_loop(tmp_path / "second", desktop, brain, spec, application=owner,
                       prefer_retained=True, capability_registry=registry, goal="保存验收结果")
    decision = deliberate_computer_use_reuse(second, registry=registry)
    assert decision.entry is not None, decision.rejection
    assert decision.entry.content_hash == row["content_hash"]
    assert decision.deliberation.operation_sequence == (
        "ASSESS_STATE", "QUERY_CAPABILITY_REGISTRY", "QUERY_STRATEGY_MEMORY",
        "FORM_PLAN_CANDIDATE", "COMMIT_INTENT_CANDIDATE",
    )
    outcomes = []
    run = owner.run

    def observe(*args, **kwargs):
        outcome = run(*args, **kwargs)
        outcomes.append(outcome)
        return outcome

    monkeypatch.setattr(owner, "run", observe)
    _cloud_spec, cloud = provider("http://127.0.0.1:1", cloud=True, health=healthy_device_admission)
    monkeypatch.setattr(cloud, "invoke", _deny_provider)
    parent, window = make_dialog(tmp_path / "offline", monkeypatch, desktop, cloud, owner)
    try:
        window.goal.setText("保存验收结果")
        for index in range(window.window_list.count()):
            item = window.window_list.item(index)
            item.setCheckState(Qt.CheckState.Checked if item.data(Qt.ItemDataRole.UserRole).hwnd == 202
                               else Qt.CheckState.Unchecked)
        assert not window.cloud.isChecked()
        window.start.click()
        wait_until(lambda: window.worker is None)
        # Legacy retention records successful steps and OCR, without an
        # action-bound effect assertion for the new Run.
        assert window.loop.session.status == "PAUSED", window.cognition.toPlainText()
        assert window.loop.paused_after_retained_failure
        assert window.loop.spec is None and window.loop.session.turns_started == 0
        assert "执行完成，目标效果未证实（UNVERIFIED）" in window.status.text()
    finally:
        window.close()
        parent.close()
    outcome, = outcomes
    assert outcome.receipt.runner_started and outcome.receipt.unique_runner and not outcome.second_runner
    assert outcome.receipt.ok and outcome.receipt.semantic_verification["state"] == "UNVERIFIED"
    assert desktop.note == "验收结果 42" and owner.physical_hid_input_ownership.clean
    assert len(requests) == 4 and saved.read_bytes() == original
    memory = _owner(desktop, repository).strategy_memory_context_snapshot()
    assert memory["revision"] == 0 and not memory["performance"]

    not_allowed = make_loop(tmp_path / "blocked", desktop, brain, spec, application=owner,
                            policy=replace(first.policy, windows=(WindowRule("ApplicationFrameHost.exe"),)))
    rejected = deliberate_computer_use_reuse(not_allowed, registry=registry)
    assert rejected.entry is None and "WINDOW_NOT_ALLOWED" in rejected.rejection
    not_allowed.policy = replace(first.policy, windows=(WindowRule("Notepad.exe", hwnd=999),))
    rejected = deliberate_computer_use_reuse(not_allowed, registry=registry)
    assert rejected.entry is None and "WINDOW_NOT_ALLOWED" in rejected.rejection
    saved.write_bytes(original + b" ")
    with pytest.raises(ValueError, match="BLUEPRINT_HASH_MISMATCH"):
        execute_retained_computer_use_capability(second, decision, registry=registry)
    assert len(outcomes) == 1
    rejected_compile = run(CanonicalApplicationRunRequest(saved, expected_source_sha256=row["blueprint_sha256"]))
    assert not rejected_compile.receipt.runner_started
    assert "CANONICAL_COMPILE_SOURCE_HASH_MISMATCH" in rejected_compile.receipt.error


@pytest.mark.parametrize("escalate", [False, True])
def test_clean_reuse_failure_without_causal_proof_only_runs_d4_when_authorized(
    tmp_path, monkeypatch, healthy_device_admission, registry, escalate,
):
    desktop = CrossAppDesktop(monkeypatch)
    repository = DurableStrategyRepository(tmp_path / "memory.json")
    owner = _owner(desktop, repository)
    requests = []
    with provider_server(_verified_desktop, requests) as url:
        spec, brain = provider(url, health=healthy_device_admission)
        first = make_loop(tmp_path / "first", desktop, brain, spec, application=owner)
        assert first.run() == "COMPLETED"
        retain_computer_use_blueprint(first, confirmed=True, display_name="Save", registry=registry)
    del desktop.windows[202]
    requests.clear()
    outcomes = []
    run = owner.run

    def observe(*args, **kwargs):
        outcome = run(*args, **kwargs)
        outcomes.append(outcome)
        return outcome

    monkeypatch.setattr(owner, "run", observe)
    with provider_server(lambda *_: _intent("COMPLETE"), requests) as url:
        spec, brain = provider(url, health=healthy_device_admission)
        second = make_loop(tmp_path / "second", desktop, brain, spec, application=owner,
                           prefer_retained=True, escalate_retained_failure=escalate, capability_registry=registry)
        assert second.run() == ("COMPLETED" if escalate else "PAUSED"), second.cognition_trace
        assert any("RA1" in step for step in second.cognition_trace)
        assert len(requests) == int(escalate)
        if not escalate:
            assert not any("REQUEST_MODEL_REASONING" in step for step in second.cognition_trace)
            second.resume_paused()
            assert second.run() == "COMPLETED"
    failure, = outcomes
    assert not failure.receipt.ok and failure.receipt.runner_started
    assert failure.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
    memory = _owner(desktop, repository).strategy_memory_context_snapshot()
    assert memory["revision"] == 0 and not memory["performance"]
    assert len(requests) == 1 and owner.physical_hid_input_ownership.clean


def test_retained_mcp_checks_current_allowlist_and_one_time_approval_is_not_retained(
    tmp_path, monkeypatch, healthy_device_admission, registry, mcp_spec,
):
    desktop = CrossAppDesktop(monkeypatch)
    descriptor, _ = mcp_spec
    descriptor = replace(descriptor, capability_policy=(
        ExternalCapabilityPolicyRule("multiply", "multiply", allow_invoke=True, side_effect_class="OBSERVE"),
    ))
    tools = BoundedExternalIntegrationHost((descriptor,))
    pair = (descriptor.provider_id, "multiply")
    requests = []

    def respond(frame, _recent, step):
        return (_action(frame, "mcp_call", provider_id=pair[0], capability_id=pair[1], arguments={"a": 6, "b": 7})
                if step == 0 else _intent("COMPLETE"))

    with provider_server(respond, requests) as url:
        spec, brain = provider(url, health=healthy_device_admission)
        base = make_loop(tmp_path / "base", desktop, brain, spec, external_integration_host=tools)
        policy = replace(base.policy, approved_external_capabilities=(pair,))
        first = make_loop(tmp_path / "first", desktop, brain, spec, policy=policy, external_integration_host=tools)
        assert first.run() == "COMPLETED" and first.results[0]["mcp_result"]["status"] == "SUCCEEDED", first.results
        requests.clear()
        sensitive = make_loop(tmp_path / "sensitive", desktop, brain, spec, external_integration_host=tools,
                              policy=replace(policy, sensitive_actions=("mcp_call",)))
        assert sensitive.run() == "PAUSED" and sensitive.pending is not None
        sensitive.confirm(sensitive.pending.digest)
        assert sensitive.run() == "COMPLETED"
        with pytest.raises(ComputerUseRejection, match="VERIFIED_STEPS_REQUIRED"):
            retain_computer_use_blueprint(sensitive, confirmed=True, display_name="Do not store", registry=registry)
    manifest = retain_computer_use_blueprint(first, confirmed=True, display_name="Multiply", registry=registry)
    assert manifest.applicability["read_only_mcp"] == [list(pair)]
    blocked = deliberate_computer_use_reuse(base, registry=registry)
    assert blocked.entry is None and "MCP_NOT_ALLOWED" in blocked.rejection
    monkeypatch.setattr(brain, "invoke", _deny_provider)
    replay = make_loop(tmp_path / "replay", desktop, brain, spec, policy=policy, external_integration_host=tools,
                       prefer_retained=True, capability_registry=registry)
    assert replay.run() == "PAUSED", "\n".join(replay.cognition_trace)
    assert replay.paused_after_retained_failure
    assert replay.session.turns_started == 0


def test_retained_keyboard_only_replay_uses_shared_scene_source_without_ocr(
    tmp_path, monkeypatch, healthy_device_admission, registry,
):
    from types import SimpleNamespace
    from automation_studio.blueprint_v2 import load_blueprint_v2
    from automation_studio.capture_backend_product import _single_capture_scene_node

    desktop = CrossAppDesktop(monkeypatch)
    repository = DurableStrategyRepository(tmp_path / "memory.json")
    owner = _owner(desktop, repository)
    requests = []

    def respond(frame, _recent, step):
        steps = [
            ("focus_window", {"window": "window:65"}),
            ("key_sequence", {"keys": ["6", "*", "7", "enter"]}),
            ("focus_window", {"window": "window:ca"}),
            ("type_text", {"text": "42"}),
        ]
        if step < len(steps):
            kind, params = steps[step]
            return _action(frame, kind, **params)
        return _intent("COMPLETE")

    with provider_server(respond, requests) as url:
        spec, brain = provider(url, health=healthy_device_admission)
        first = make_loop(tmp_path / "first", desktop, brain, spec, application=owner)
        assert first.run() == "COMPLETED", first.results
        manifest = retain_computer_use_blueprint(first, confirmed=True, display_name="Calc to Note", registry=registry)

    row, = registry.peek_metadata()["entries"]
    saved = load_blueprint_v2(registry.root / row["blueprint_relative_path"])
    assert all(node.spec != "vision.ocr_read" for node in saved.nodes)
    assert sum(node.spec == "orchestrator.scene_state_source" for node in saved.nodes) == 4

    monkeypatch.setattr(brain, "invoke", _deny_provider)
    monkeypatch.setattr(desktop, "recognize", lambda *_args, **_kwargs: pytest.fail("keyboard-only replay must not run OCR"))
    desktop.foreground = None
    desktop.calc = desktop.note = ""
    replay = make_loop(tmp_path / "replay", desktop, brain, spec, application=owner,
                       prefer_retained=True, capability_registry=registry)
    assert replay.run() == "PAUSED", "\n".join(replay.cognition_trace)
    assert replay.paused_after_retained_failure
    assert replay.session.turns_started == 0
    assert desktop.calc == "42" and desktop.note == "42"
    assert owner.physical_hid_input_ownership.clean

    conflicting = SimpleNamespace(nodes=[
        SimpleNamespace(enabled=True, op="scene_state_source", params={
            "compiled_capture_transport": {"enabled": True, "provider_id": "mss_virtual_desktop"},
            "perception_profile": {"coordinate_space": "screen", "observers": [{"observer_id": "a"}]},
        }),
        SimpleNamespace(enabled=True, op="scene_state_source", params={
            "compiled_capture_transport": {"enabled": True, "provider_id": "mss_virtual_desktop"},
            "perception_profile": {"coordinate_space": "screen", "observers": [{"observer_id": "b"}]},
        }),
    ])
    with pytest.raises(ValueError, match="requires exactly one enabled scene source"):
        _single_capture_scene_node(conflicting)


def test_retained_pointer_ocr_cold_prepare_does_not_expire_freshness_gate(
    tmp_path, monkeypatch, healthy_device_admission, registry,
):
    import time
    from automation_studio.runtime_adapters import OCRBackendRegistry, OCRBackendStatus

    desktop = CrossAppDesktop(monkeypatch)
    repository = DurableStrategyRepository(tmp_path / "memory.json")
    owner = _owner(desktop, repository)
    requests = []

    def respond(frame, _recent, step):
        if step == 0:
            return _action(frame, "focus_window", window="window:65")
        if step == 1:
            return _action(frame, "click", point={"space": "screen", "x": 300, "y": 190})
        return _intent("COMPLETE")

    with provider_server(respond, requests) as url:
        spec, brain = provider(url, health=healthy_device_admission)
        first = make_loop(tmp_path / "first", desktop, brain, spec, application=owner)
        assert first.run() == "COMPLETED", first.results
        retain_computer_use_blueprint(first, confirmed=True, display_name="Click Calc", registry=registry)

    real_monotonic = time.monotonic
    offset = [0.0]

    def shifted_monotonic():
        return real_monotonic() + offset[0]

    events = []
    monkeypatch.setattr(time, "monotonic", shifted_monotonic)
    monkeypatch.setattr("automation_studio.capture_backend_v2_runtime.monotonic", shifted_monotonic)
    monkeypatch.setattr("automation_studio.runtime_plan.headless_screen_capture.monotonic", shifted_monotonic)

    class SlowInitOCR:
        backend_id = "rapidocr"

        def __init__(self):
            self.ready = False

        def probe(self):
            return OCRBackendStatus(self.backend_id, "Slow Init OCR", True, "fixture")

        def prepare(self, *, width=320, height=48):
            if not self.ready:
                events.append(("prepare", offset[0]))
                offset[0] += 6.0  # Exceeds 5000ms max_target_age_ms if run after capture.
                self.ready = True
            return True, ""

        def recognize(self, frame, request):
            if not self.ready:
                self.prepare()
            events.append(("recognize", offset[0]))
            offset[0] += 0.2
            return desktop.recognize(frame, request)

    services = replace(desktop.services(), ocr_backend_registry=OCRBackendRegistry([SlowInitOCR()]))
    monkeypatch.setattr(brain, "invoke", _deny_provider)
    desktop.foreground = None
    desktop.events.clear()
    replay = make_loop(tmp_path / "replay", desktop, brain, spec, application=owner,
                       services=services, prefer_retained=True, capability_registry=registry)
    assert replay.run() == "PAUSED", "\n".join(replay.cognition_trace)
    assert replay.paused_after_retained_failure
    assert replay.session.turns_started == 0
    assert events == [("prepare", 0.0), ("recognize", 6.0)]
    assert ("move", 300, 190) in desktop.events
    assert owner.physical_hid_input_ownership.clean
