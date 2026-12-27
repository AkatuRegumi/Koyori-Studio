"""Resident/P2S5/BE4/Canonical with isolated I/O, never Windows Live evidence."""
from copy import deepcopy
from pathlib import Path
import time

import pytest

from tests.test_s4_selected_skill_execution import execution_owner, request, finish, approve, isolated_product_data
from tests.test_phase15e_resident_environment_observation_context import _FakeObservationRuntime
from automation_studio.resident_environment_context import ResidentEnvironmentContext

ROOT = Path(__file__).resolve().parents[1]
REGRESSION_META = {"tiers": ("focused", "brain_embodiment"), "area": "s4_fresh_scene_admission",
    "serial": True, "parallel_safe": False, "writes": ("tmp_path",)}


@pytest.mark.parametrize("scenario", ("document", "desktop"))
@pytest.mark.parametrize("case,code", [
    ("idle", "P2S5_CAPTURE_IDLE_NO_NEW_FRAME"),
    ("empty", "P2S5_FRESH_SCENE_EMPTY"),
    ("facts", "P2S5_SCENE_FACTS_UNAVAILABLE"),
    ("generation", "P2S5_SOURCE_GENERATION_MISMATCH"),
    ("materialization", "P2S5_SOURCE_MATERIALIZATION_CHANGED"),
    ("expired", "P2S5_FRESH_SCENE_EXPIRED"),
    ("exception", "P2S5_FRESH_SCENE_SUPPLIER_FAILED:RuntimeError"),
    ("window_unavailable", "P2S5_WINDOW_TARGET_UNAVAILABLE"),
    ("not_current", "P2S5_FRESH_SCENE_NOT_CURRENT"),
])
def test_each_pre_input_failure_has_exact_bounded_diagnostics(tmp_path, scenario, case, code):
    service, context, registry, _, family, world, body, calls, activity, application = execution_owner(tmp_path, scenario=scenario)
    handoff = service._player2_action_handoff
    original = handoff._fresh_scene_supplier
    def fresh():
        if case == "exception": raise RuntimeError("isolated supplier unavailable")
        value = original()
        scene = value["scene_state"]
        if case == "empty": value["scene_state"] = {}
        if case == "window_unavailable":
            value.update(ok=False, reason="OBSERVATION_CYCLE_FAILED", scene_state={},
                session_summary={"error": "CAPTURE_SOURCE_TARGET_DESTROYED"})
        if case == "not_current": scene["fresh"] = False
        if case == "idle":
            scene.update(facts={}, text={}, perception={"capture_idle": True, "capture_idle_reason": "capture_provider_no_new_frame", "frame_manifest": {}})
        if case == "facts": scene.update(facts={}, text={})
        if case == "generation": scene["perception"]["frame_manifest"]["device_generation"] += 1
        if case == "materialization": scene["perception"]["frame_manifest"]["materialization_id"] = "other session"
        if case == "expired":
            scene["perception"]["frame_manifest"]["captured_at_monotonic"] -= 2
            scene["observed_at_ms"] -= 2000; scene["expires_at_ms"] -= 2000
        return value
    handoff._fresh_scene_supplier = fresh
    try:
        request(service, family)
        selected = finish(service)
        assert selected["state"] == "ACCEPTED_UNEXECUTED"
        approve(service)
        result = finish(service)
        assert result["reason"] == code
        assert result["state"] == "SCENE_STATE_UNAVAILABLE" and not body.outcomes and not world.keys
        diag = result["action_handoff"]["scene_diagnostics"]
        assert diag["failure_stage"] and "expected_source_ref" in diag and "capture_idle" in diag
        assert not result["action_handoff"]["automatic_retry"]
        assert result["task_session"]["status"] == "PAUSED"
        assert result["task_session"]["outstanding_work"][0]["status"] == "PENDING"
        assert "text" not in diag and "facts" not in diag
    finally:
        service.close(); activity.close(); application.close_task_journal()


@pytest.mark.parametrize("failure", ("idle", "capacity"))
def test_ordinary_conversation_reopens_pending_task_and_reapproves_without_cloud(tmp_path, monkeypatch, failure):
    from types import SimpleNamespace
    from tests.test_s3_workbench_repair import _until
    from PySide6.QtWidgets import QApplication, QMessageBox
    import automation_studio.ui_qt.widgets.brain_proposal_dialog as ui
    qt = QApplication.instance() or QApplication([])
    service, context, registry, path, family, world, body, calls, activity, application = execution_owner(tmp_path, text=True)
    handoff = service._player2_action_handoff
    original = handoff._fresh_scene_supplier
    idle = [True]
    def fresh():
        if idle[0] and failure == "idle":
            return {"ok": True, "scene_state": {"facts": {}, "text": {},
                "perception": {"capture_idle": True, "frame_manifest": {}}}}
        value = original()
        if idle[0]: value["scene_state"]["facts"]["statement"] = "semantic-content-" * 1000
        return value
    handoff._fresh_scene_supplier = fresh
    request(service, family); selected = finish(service); approve(service); blocked = finish(service)
    requests = []
    def rpc(operation, payload):
        requests.append(dict(payload))
        return {"ok": True, "result": service.proposal(**payload)}
    monkeypatch.setattr(ui, "ResidentLocalControlClient", lambda *_: SimpleNamespace(request=rpc))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(service._provider_host, "invoke", lambda *a, **k: pytest.fail("Recovery must not invoke a provider"))
    dialog = ui.BrainProposalDialog(tmp_path / "ui")
    try:
        _until(qt, lambda: dialog.worker is None)
        assert dialog.prepare_action.isChecked() and not dialog.live_input.isChecked()
        assert dialog.execute.isEnabled() and "不请求模型" in dialog.execute.text()
        assert "未派发物理输入" in dialog.overview.toPlainText()
        assert "用户本次执行审批已接收" in dialog.overview.toPlainText()
        idle[0] = False
        dialog.execute.click()
        _until(qt, lambda: dialog.worker is None and service.proposal()["proposal"].get("state") == "ACTION_RESULT")
        dialog.refresh.click(); _until(qt, lambda: dialog.worker is None)
        assert len(body.outcomes) == 1 and body.outcomes[0].run_id in dialog.overview.toPlainText()
        assert not any(r.get("action") in {"submit", "continue"} for r in requests)
        assert service.proposal()["proposal"]["request_id"] == selected["request_id"]
        assert not dialog.live_input.isChecked() and not dialog.consent.isChecked()
        dialog._result({"ok": True, "result": {"proposal": {}, "providers": [], "session": {}}})
        assert not dialog.session_id and not dialog.execute.isEnabled()
        assert "不可从 JSON 恢复" in dialog.overview.toPlainText()
    finally:
        dialog.close(); service.close(); activity.close(); application.close_task_journal()


@pytest.mark.parametrize("scenario", ("document", "desktop"))
def test_manual_same_task_reapproval_after_idle_requires_no_new_provider_turn(tmp_path, scenario):
    service, context, registry, _, family, world, body, calls, activity, application = execution_owner(tmp_path, scenario=scenario, text=scenario == "document")
    handoff = service._player2_action_handoff
    original = handoff._fresh_scene_supplier
    idle = [True]
    def fresh():
        if idle[0]: return {"ok": True, "scene_state": {"fresh": True, "facts": {}, "text": {},
            "perception": {"capture_idle": True, "capture_idle_reason": "capture_provider_no_new_frame", "frame_manifest": {}}}}
        return original()
    handoff._fresh_scene_supplier = fresh
    try:
        request(service, family)
        selected = finish(service)
        approve(service)
        blocked = finish(service)
        assert blocked["state"] == "SCENE_STATE_UNAVAILABLE"
        assert blocked["execution_recovery"]["available"]
        assert not body.outcomes and not world.keys
        assert not approve(service, authorized=False)["accepted"]
        assert not body.outcomes
        idle[0] = False
        approve(service)
        result = finish(service)
        assert result["state"] == "ACTION_RESULT", result
        assert result["session_id"] == selected["session_id"] and result["request_id"] == selected["request_id"]
        assert result["turn_id"] == selected["turn_id"] and len(body.outcomes) == 1
        assert result["previous_execution_attempts"][0]["action_handoff"] == blocked["action_handoff"]
        assert result["execution_result"]["effect_verdict"] == ("VERIFIED" if scenario == "document" else "EFFECT_UNKNOWN")
        assert not body.outcomes[0].result.strategy_memory_commit_receipts
    finally:
        service.close(); activity.close(); application.close_task_journal()


@pytest.mark.parametrize("scenario", ("document", "desktop"))
@pytest.mark.parametrize("change", ("none", "generation", "window", "source", "configuration"))
def test_formal_on_demand_rematerialization_preserves_source_contract(tmp_path, scenario, change):
    service, context, registry, _, family, world, body, calls, activity, application = execution_owner(tmp_path, scenario=scenario)
    changed = [False]
    window = {"status": "BOUND_RESOLVED", "active_profile_id": "isolated-window", "binding_generation": 1,
        "window_generation": 1, "runtime_lease": {"lease_id": "isolated-lease", "runtime_hwnd": 1, "runtime_pid": 2}}
    class Runtime(_FakeObservationRuntime):
        @property
        def scene_state_provider(self):
            def observe():
                mono = time.monotonic(); stamp = int(mono * 1000)
                return {"ok": True, "scene_state": {"fresh": True, "observed_at_ms": stamp, "expires_at_ms": stamp + 1200,
                    "facts": {"current_need": family}, "text": {}, "perception": {"frame_manifest": {
                        "frame_id": self.session_id, "captured_at_monotonic": mono,
                        "materialization_id": "resident_observation:" + self.session_id,
                        "source_generation": 1, "backend_generation": 1,
                        "device_generation": 2 if change == "generation" and changed[0] else 1, "window_generation": 1}}}}
            return observe
    env = ResidentEnvironmentContext(session_factory=lambda p, sid: Runtime(sid), window_target_snapshot_provider=lambda: deepcopy(window))
    source = "koyori_primary_window_wgc_ocr_observation.blueprint_v2.json" if scenario == "document" else "koyori_resident_virtual_desktop_context.blueprint_v2.json"
    source_path = tmp_path / "observation.blueprint_v2.json"
    source_path.write_bytes((ROOT / "examples" / source).read_bytes())
    env.configure(mode="ON_DEMAND", source_blueprint_path=source_path)
    env.observe_once()
    current = context.current
    def snapshot(**kwargs):
        value = current(**kwargs)
        value["sample"]["environment"] = env.snapshot().to_dict()
        value["sample"]["observation"] = env.snapshot().to_dict()["last_observation"]
        return value
    context.current = snapshot
    def fresh():
        changed[0] = True
        if change == "window": window["binding_generation"] += 1
        if change == "source": source_path.write_bytes(source_path.read_bytes() + b'\n')
        if change == "configuration": env.configure(mode="ON_DEMAND", source_blueprint_path=source_path)
        return env.observe_fresh_once()
    service._player2_action_handoff._fresh_scene_supplier = fresh
    try:
        request(service, family)
        selected = finish(service)
        assert selected["state"] == "ACCEPTED_UNEXECUTED", selected
        approve(service)
        result = finish(service)
        if change != "none":
            assert result["reason"] == {"generation": "P2S5_SOURCE_GENERATION_MISMATCH",
                "window": "P2S5_WINDOW_TARGET_IDENTITY_CHANGED", "source": "P2S5_RESIDENT_SOURCE_IDENTITY_CHANGED",
                "configuration": "P2S5_OBSERVATION_CONFIGURATION_CHANGED"}[change]
            assert not body.outcomes and not world.keys
            return
        assert result["state"] == "ACTION_RESULT", result.get("reason")
        diag = result["action_handoff"]["scene_diagnostics"]
        assert diag["materialization_changed"] and diag["resident_source_continuity_verified"]
        assert diag["expected_source_ref"] != diag["actual_source_ref"]
        assert len(body.outcomes) == 1 and body.outcomes[0].receipt.unique_runner
    finally:
        env.close(); service.close(); activity.close(); application.close_task_journal()


@pytest.mark.parametrize("change", ("cancel", "expired", "request", "registry", "blueprint"))
@pytest.mark.parametrize("failure", ("idle", "capacity"))
def test_reapproval_does_not_resurrect_invalid_task_or_artifact(tmp_path, change, failure):
    service, context, registry, path, family, world, body, calls, activity, application = execution_owner(tmp_path)
    original = service._player2_action_handoff._fresh_scene_supplier
    def fresh():
        if failure == "idle":
            return {"ok": True, "scene_state": {"perception": {"capture_idle": True, "frame_manifest": {}}, "facts": {}, "text": {}}}
        value = original()
        value["scene_state"]["facts"]["statement"] = "semantic-content-" * 1000
        return value
    service._player2_action_handoff._fresh_scene_supplier = fresh
    try:
        request(service, family)
        selected = finish(service)
        approve(service); blocked = finish(service)
        assert blocked["execution_recovery"]["available"]
        if change == "cancel": service.proposal(action="cancel", session_id=service.session_id)
        if change == "expired":
            session = service._kernel.session(service.session_id)
            service._now_ms = lambda: session.created_at_ms + session.policy.max_elapsed_ms + 1
        if change == "registry": service._proposal["action_preparation"]["registry_revision"] = "other-registry-revision"
        if change == "blueprint": path.write_bytes(path.read_bytes() + b' ')
        with pytest.raises(ValueError):
            if change == "request":
                service.proposal(action="execute", session_id=service.session_id, request_id="wrong-request",
                    blueprint_sha256=selected["action_preparation"]["blueprint_sha256"], execution_approved=True, live_input=False)
            else: approve(service)
        assert not body.outcomes and not world.keys
        assert service._kernel.session(service.session_id).status != "RUNNING"
    finally:
        service.close(); activity.close(); application.close_task_journal()
