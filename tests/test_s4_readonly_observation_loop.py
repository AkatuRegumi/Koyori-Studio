"""S4-B actual BE2/BE3/BE4/EC1, isolated perception I/O; never real input/cloud."""
import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.test_s4_resident_proposal import owner, finish, ROOT, isolated_product_data, app
from tests.test_s3_workbench_repair import _until
from tests.test_s4_deepseek_brain_worker import wire

REGRESSION_META = {"tiers": ("focused", "brain_embodiment"), "area": "s4_readonly_observation_loop",
    "serial": True, "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True}


class Perception:
    def __init__(self, context, *, failed=False, block=None):
        self.context, self.failed, self.block = context, failed, block
        self.calls = 0
        self.started = threading.Event()

    def materialize_cognition_evidence(self):
        self.calls += 1
        self.started.set()
        if self.block is not None: assert self.block.wait(5)
        if self.failed: return {"ok": False, "reason": "CAPTURE_SOURCE_UNKNOWN", "scene_state": {}}
        self.context.captured = time.monotonic()
        self.context.frame_id = "observed-" + str(self.calls)
        scene = self.context.current()["sample"]["observation"]["scene_state"]
        scene["frame_id"] = self.context.frame_id
        scene["facts"] = {"entry_length": 5} if self.context.scenario == "document" else {"dialog_visible": True}
        scene["perception"]["frame_manifest"]["private_path"] = "C:/private/not-for-cloud"
        return {"ok": True, "scene_state": scene, "artifacts": []}


def setup_owner(tmp_path, *, scenario="document", delay=50, failed=False, block=None):
    service, context = owner(tmp_path, scenario=scenario, delay=delay, mode="resident_lifecycle_observe_then_complete")
    vision = Perception(context, failed=failed, block=block)
    service._visual_context_service = vision
    environment = {"source_blueprint_path": "configured-readonly.blueprint_v2.json", "configured_mode": "ON_DEMAND", "closed": False,
        "configuration_revision": 1, "configured_source_identity": {"sha256": "recording-source-1"}}
    current = context.current
    def context_with_environment(**kwargs):
        value = current(**kwargs)
        value["sample"]["environment"] = environment
        if getattr(context, "without_frame", False) and vision.calls == 0:
            value["sample"]["observation"] = {}
        return value
    context.current = context_with_environment
    service._resident_host = SimpleNamespace(environment_snapshot=lambda: environment)
    return service, context, vision


def request(service, *, continuation=False, **kwargs):
    return service.proposal(action="continue" if continuation else "submit", goal_summary="请先只读观察，再根据观察给出建议。",
        session_id=service.session_id if continuation else "", provider_id="recording.brain", model_id="recording.s4",
        allow_observation=True, **kwargs)["proposal"]


@pytest.mark.parametrize("scenario", ["document", "desktop"])
def test_same_task_observation_and_expired_history_next_turn(tmp_path, scenario):
    service, _, vision = setup_owner(tmp_path, scenario=scenario)
    try:
        initial = request(service)
        observed = finish(service)
        assert observed["state"] == "OBSERVED", observed
        assert vision.calls == 1 and observed["observation_result"]["status"] == "OBSERVED"
        assert observed["task_session"]["outstanding_work"][0]["status"] == "RESOLVED"
        time.sleep(1.25)  # Real producer TTL is 1200ms; no synthetic clock refresh.
        second = request(service, continuation=True)
        result = finish(service)
        assert result["state"] == "ACCEPTED_UNEXECUTED", result
        assert initial["session_id"] == second["session_id"] == result["session_id"]
        assert initial["task_id"] == second["task_id"] and initial["request_id"] != second["request_id"]
        history = [f for f in result["snapshot"]["selected"] if f.get("payload", {}).get("historical_only")]
        assert len(history) == 1 and history[0]["effective_freshness"] == "STALE"
        assert history[0]["expires_at_ms"] - history[0]["observed_at_ms"] == 1200
        assert history[0]["expires_at_ms"] < result["snapshot"]["generated_at_ms"]
        assert "C:/private" not in json.dumps(result["snapshot"])
        assert result["previous_turns"][0]["observation_result"]["result_id"] == result["observation_result"]["result_id"]
        assert result["executed"] is False and vision.calls == 1
        (tmp_path / "recording-ec1-loop.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf8")
    finally:
        assert service.close()


def test_fresh_scene_dependency_still_rejects_after_1200ms(tmp_path):
    service, _, _ = setup_owner(tmp_path, delay=1600)
    try:
        request(service)
        assert finish(service)["state"] == "OBSERVED"
        request(service, continuation=True, include_scene=True)
        result = finish(service)
        assert result["state"] == "REJECTED" and result["reason"] == "BE3_CURRENT_CONTEXT_DIGEST_SUPERSEDED"
    finally:
        service.close()


@pytest.mark.parametrize("change", ["generation", "configuration", "task", "cancel"])
def test_old_observation_cannot_reenter_changed_source_task_or_cancelled_session(tmp_path, change):
    service, context, vision = setup_owner(tmp_path)
    try:
        request(service)
        first = finish(service)
        if change == "generation": context.generation += 1
        if change == "configuration": service._resident_host.environment_snapshot()["configuration_revision"] += 1
        if change == "task": context.revision = "changed"
        if change == "cancel": service.proposal(action="cancel", session_id=first["session_id"])
        with pytest.raises(ValueError): request(service, continuation=True)
        assert service._kernel.session(service.session_id).turns_started == 1 and vision.calls == 1
        assert service._provider_host.active_worker_count() == 0
    finally:
        service.close()


def test_failed_unknown_observation_returns_actual_ec1_result_without_scene_truth(tmp_path):
    service, _, vision = setup_owner(tmp_path, failed=True)
    try:
        request(service)
        result = finish(service)
        assert result["state"] == "OBSERVATION_FAILED", result
        assert result["observation_result"]["reason"] == "CAPTURE_SOURCE_UNKNOWN"
        assert not result["observation_result"]["ok"] and not result["observation_result"]["evidence_refs"]
        request(service, continuation=True)
        followup = finish(service)
        assert followup["state"] == "ACCEPTED_UNEXECUTED" and vision.calls == 1
        assert any(f.get("payload", {}).get("reason") == "CAPTURE_SOURCE_UNKNOWN" for f in followup["snapshot"]["selected"])
    finally:
        service.close()


def test_no_configured_observation_source_never_advertises_or_invokes(tmp_path):
    service, _, vision = setup_owner(tmp_path)
    service._resident_host = SimpleNamespace(environment_snapshot=lambda: {"configured_mode": "DISABLED", "source_blueprint_path": ""})
    try:
        snapshot = service.proposal(allow_observation=True)
        assert not snapshot["observation_availability"]["available"]
        assert not any(f["kind"] == "AVAILABLE_CAPABILITY" for f in snapshot["public_context"])
        with pytest.raises(ValueError, match="SOURCE_UNAVAILABLE"): request(service)
        assert vision.calls == 0 and service._provider_host.active_worker_count() == 0
    finally:
        service.close()


def test_cancellation_during_ec1_discards_late_result(tmp_path):
    release = threading.Event()
    service, _, vision = setup_owner(tmp_path, block=release)
    try:
        initial = request(service)
        assert vision.started.wait(3)
        service.proposal(action="cancel", session_id=initial["session_id"])
        release.set()
        assert service.wait(timeout_s=3)
        assert service.proposal()["proposal"]["state"] == "CANCELLED"
        assert service._kernel.session(service.session_id).status == "CANCELLED"
        assert not service._observation.recent_observation_source_facts(service.session_id)
    finally:
        release.set()
        assert service.close()


def test_next_cloud_turn_never_reuses_previous_consent(tmp_path):
    service, _, _ = setup_owner(tmp_path)
    registry_path = Path(service._config.provider_registry_path)
    registry = json.loads(registry_path.read_text(encoding="utf8"))
    registry["providers"].append(json.loads((ROOT / "config/resident_brain_provider_registry.json").read_text(encoding="utf8"))["providers"][0])
    registry_path.write_text(json.dumps(registry), encoding="utf8")
    try:
        request(service, cloud_consent=True)
        first = finish(service)
        with pytest.raises(ValueError, match="CLOUD_PROJECTION_NOT_AUTHORIZED"):
            service.proposal(action="continue", session_id=first["session_id"], allow_observation=True,
                provider_id="provider.deepseek.api", model_id="deepseek-flash", cloud_consent=False)
        assert service._kernel.session(service.session_id).turns_started == 1
        assert service._provider_host.active_worker_count() == 0
    finally:
        service.close()


@pytest.mark.parametrize("case", ["wrong_session", "expired_request"])
def test_continuation_preserves_session_and_request_expiry_fences(tmp_path, case):
    service, _, vision = setup_owner(tmp_path, delay=200)
    try:
        request(service)
        initial = finish(service)
        if case == "wrong_session":
            with pytest.raises(ValueError, match="SESSION_MISMATCH"):
                service.proposal(action="continue", session_id=initial["session_id"] + "-old", allow_observation=True,
                    provider_id="recording.brain", model_id="recording.s4")
        else:
            now = [int(time.time() * 1000)]
            service._now_ms = lambda: now[0]
            request(service, continuation=True)
            now[0] += 90001
            result = finish(service)
            assert result["state"] == "REJECTED" and result["reason"] == "BE3_REQUEST_EXPIRED"
        assert vision.calls == 1 and service._provider_host.active_worker_count() == 0
    finally:
        service.close()


def test_normal_qt_reaches_observation_and_same_task_next_turn(app, tmp_path, monkeypatch):
    from PySide6.QtGui import QFontDatabase, QFont
    QFontDatabase.addApplicationFont("C:/Windows/Fonts/msyh.ttc")
    app.setFont(QFont("Microsoft YaHei", 9))
    from automation_studio.ui_qt.widgets import brain_proposal_dialog as ui
    service, _, vision = setup_owner(tmp_path)
    monkeypatch.setattr(ui, "ResidentLocalControlClient", lambda *_: SimpleNamespace(
        request=lambda operation, payload: {"ok": True, "result": service.proposal(**payload)}))
    dialog = ui.BrainProposalDialog(tmp_path)
    try:
        _until(app, lambda: dialog.worker is None and dialog.providers.count() == 1)
        assert dialog.observation.isEnabled()
        dialog.observation.setChecked(True)
        dialog.goal.setText("请先观察现有来源，再继续建议")
        dialog.submit.click()
        _until(app, lambda: dialog.worker is None and "OBSERVED" in dialog.text.toPlainText())
        assert dialog.next_turn.isEnabled() and vision.calls == 1 and not dialog.consent.isChecked()
        session = service.session_id
        dialog.next_turn.click()
        _until(app, lambda: dialog.worker is None and "ACCEPTED_UNEXECUTED" in dialog.text.toPlainText())
        assert service.session_id == session and vision.calls == 1
        dialog.grab().save(str(tmp_path / "s4b-dialog.png"))
    finally:
        dialog.close()
        service.close()


@pytest.mark.parametrize("invalid", ["", "unknown_capability", "coordinates", "no_capability"])
def test_real_deepseek_semantic_adapter_observation_choice_is_exact_product_binding(wire, tmp_path, monkeypatch, invalid):
    from automation_studio.brain_context_projection import project_brain_context
    from automation_studio.brain_provider_host import BrainProviderHost
    from automation_studio.brain_embodiment_contract import validate_brain_provider_candidate
    from automation_studio.brain_intent_admission_routing import BrainIntentAdmissionRouter, BrainIntentAdmissionScope
    from automation_studio.resident_brain_lifecycle import DEFAULT_OBSERVATION_CAPABILITY_REF, DEFAULT_OBSERVATION_BINDING_ID
    service, _, _ = setup_owner(tmp_path)
    try:
        service.proposal(allow_observation=True)
        facts, _, _ = service._proposal_context(allow_observation=invalid != "no_capability")
        projection = project_brain_context(goal_ref="goal:readonly-test", goal_summary="先观察再建议", source_facts=facts,
            constraints=("Read-only observation only",))
        request = projection.build_turn_request(session_id="session:protocol-test", constraints=("Read-only observation only",))
        worker, envelope, response, _, _ = wire
        envelope["turn"] = BrainProviderHost._provider_turn_input(projection, request)
        semantics = json.loads(response["choices"][0]["message"]["content"])
        semantics["intent"].update(intent_kind="REQUEST_OBSERVATION", capability_handle=DEFAULT_OBSERVATION_CAPABILITY_REF)
        if invalid == "unknown_capability": semantics["intent"]["capability_handle"] += "-unknown"
        if invalid == "coordinates": semantics["intent"]["arguments"] = {"hwnd": 1, "x": 20}
        response["choices"][0]["message"]["content"] = json.dumps(semantics)
        monkeypatch.setattr(worker, "_http", lambda *_: response)
        result = worker.handle(envelope)
        if invalid:
            assert not result["ok"] and result["candidate"] is None
        else:
            assert result["ok"], result
            candidate = validate_brain_provider_candidate(request, result["candidate"],
                provider_id="provider.deepseek.api", model_id="deepseek-flash")
            assert candidate.intent.subject_ref == DEFAULT_OBSERVATION_CAPABILITY_REF
            assert candidate.intent.candidate_ref == DEFAULT_OBSERVATION_BINDING_ID
            admitted = BrainIntentAdmissionRouter().admit(request, candidate,
                current_scope=BrainIntentAdmissionScope.from_request(request,
                    authoritative_subject_refs=service._observation.authoritative_capability_refs()))
            assert admitted.admitted, admitted
    finally:
        service.close()


def test_adapter_cannot_extend_expired_source_ttl(tmp_path):
    service, context, vision = setup_owner(tmp_path)
    context.captured = time.monotonic() - 2
    scene = context.current()["sample"]["observation"]["scene_state"]
    vision.materialize_cognition_evidence = lambda: {"ok": True, "scene_state": scene, "artifacts": []}
    try:
        request(service)
        result = finish(service)
        assert result["state"] == "OBSERVATION_FAILED", result
        assert "EC1_LOCAL_EVIDENCE_EXPIRED" in result["reason"]
        assert not result["observation_result"]["evidence_refs"]
    finally:
        service.close()


def test_expired_history_is_visible_but_never_fresh_action_grounding():
    from automation_studio.brain_context_projection import create_brain_context_source_fact, project_brain_context, BrainContextProjectionPolicy
    from automation_studio.brain_embodiment_contract import validate_brain_provider_candidate
    from automation_studio.brain_intent_admission_routing import BrainIntentAdmissionRouter, BrainIntentAdmissionScope
    now = int(time.time() * 1000)
    fact = create_brain_context_source_fact(kind="FRESH_EVIDENCE", ref="recorded-scene", source_schema="scene_state_v0_1",
        payload={"historical_only": True, "observation": {"facts": {"visible": True}}},
        summary="Historical observation only", observed_at_ms=now - 3000, expires_at_ms=now - 1800, freshness="STALE")
    projection = project_brain_context(goal_ref="goal:history", goal_summary="请仅参考历史记录", source_facts=(fact,),
        policy=BrainContextProjectionPolicy(include_stale=True), now_ms=now)
    request = projection.build_turn_request(session_id="session:history")
    assert next(i for i in request.context_items if i.ref == fact.ref).freshness == "STALE"
    response = validate_brain_provider_candidate(request, {"schema": "brain_provider_candidate_v0_1",
        "request_id": request.request_id, "session_id": request.session_id, "turn_id": request.turn_id,
        "goal_ref": request.goal_ref, "context_digest": request.context_digest, "disposition": "CANDIDATE", "summary": "untrusted action",
        "intent": {"schema": "brain_intent_candidate_v0_1", "intent_kind": "PROPOSE_ACTION", "summary": "untrusted action",
            "subject_ref": request.goal_ref, "candidate_ref": "candidate:history", "evidence_refs": [fact.ref],
            "confidence": .9, "arguments": {}}, "error_code": ""}, provider_id="recording.brain", model_id="recording")
    result = BrainIntentAdmissionRouter().admit(request, response, current_scope=BrainIntentAdmissionScope.from_request(request))
    assert not result.admitted and result.reason == "BE3_GROUNDED_EVIDENCE_REQUIRED"


@pytest.mark.parametrize("change", ["task", "configuration", "generation"])
def test_change_during_observation_is_not_absorbed_as_new_task_identity(tmp_path, change):
    release = threading.Event()
    service, context, vision = setup_owner(tmp_path, block=release)
    try:
        request(service)
        assert vision.started.wait(3)
        if change == "task": context.revision = "changed-during-observation"
        if change == "configuration": service._resident_host.environment_snapshot()["configuration_revision"] += 1
        if change == "generation": context.generation += 1
        release.set()
        result = finish(service)
        assert result["state"] == "REJECTED" and result["reason"] == "RESIDENT_BRAIN_OBSERVATION_CONTEXT_SUPERSEDED"
        assert result["observation_result"]["status"] == "OBSERVED"  # Keep the actual read-only fact.
        with pytest.raises(ValueError, match="CONTEXT_SUPERSEDED"): request(service, continuation=True)
        assert service._kernel.session(service.session_id).turns_started == 1
    finally:
        release.set()
        service.close()


def test_first_observation_can_establish_initial_frame_for_configured_source(tmp_path):
    service, context, _ = setup_owner(tmp_path)
    context.without_frame = True
    try:
        request(service)
        first = finish(service)
        assert first["state"] == "OBSERVED", first
        request(service, continuation=True)
        assert finish(service)["state"] == "ACCEPTED_UNEXECUTED"
    finally:
        service.close()
