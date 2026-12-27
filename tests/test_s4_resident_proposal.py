"""S4-A production Resident/BE contracts; recording provider, never physical I/O."""
from copy import deepcopy
import json
from pathlib import Path
import time
from types import SimpleNamespace

import pytest

from automation_studio.resident_brain_lifecycle import ResidentBrainLifecycleConfig, ResidentBrainLifecycleService
from automation_studio.resident_local_control import ResidentLocalControlServer, ResidentLocalControlClient, CONTROL_RESIDENT_BRAIN_PROPOSAL, CONTROL_HEALTH
from automation_studio.resident_application_host import ResidentApplicationHost
from automation_studio.resident_request_inbox import ResidentRequestInbox
from automation_studio.canonical_application_run_service import CanonicalApplicationRunService
from tests.test_s1_strategy_memory_product_loop import isolated_product_data
from test_random_target_moveto_acceptance import app

ROOT = Path(__file__).resolve().parents[1]
REGRESSION_META = {"tiers": ("focused", "brain_embodiment"), "area": "s4_resident_proposal",
    "serial": True, "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True}


class Context:
    def __init__(self, scenario):
        self.scenario = scenario
        self.revision = "1"
        self.generation = 1
        self.frame_id = "frame-1"
        self.state = "OBSERVING" if scenario == "desktop" else ("RUNNING" if scenario == "document" else "IDLE")
        self.captured = time.monotonic()
        self.ttl = 1200

    def current(self, *, refresh_observation=False):
        assert not refresh_observation
        observation = {}
        if self.scenario in {"document", "desktop"}:
            observation = {"scene_state": {"schema": "scene_state_v0_1", "fresh": True,
                "observed_at_ms": int(self.captured * 1000), "expires_at_ms": int(self.captured * 1000) + self.ttl,
                "perception": {"frame_manifest": {"frame_id": self.frame_id, "captured_at_monotonic": self.captured,
                    "materialization_id": "recording:" + self.scenario, "source_generation": self.generation,
                    "backend_generation": 1, "device_generation": 1, "window_generation": 1}}}}
        return {"sample": {"sampled_at_ms": int(time.time() * 1000),
            "projection": {"state": self.state, "active_run_id": "run-recording-document" if self.scenario == "document" else "",
                "active_request_kind": "SAVED_BLUEPRINT" if self.scenario == "document" else "", "host_epoch": "recording-epoch",
                "active_request_id": "request-" + self.revision if self.scenario == "document" else ""}, "observation": observation}}


def owner(tmp_path, *, scenario="workspace", intent="RESPOND", delay=100, invalid=False, mode=""):
    worker = str(ROOT / "tools/be2_brain_provider_worker_fixture.py")
    if invalid:
        path = tmp_path / "invalid_worker.py"
        path.write_text('print("not JSON")', encoding="utf-8")
        worker = str(path)
    registry = tmp_path / "registry.json"
    registry.write_text(json.dumps({"schema": "brain_provider_registry_v0_1", "providers": [{
        "provider_id": "recording.brain", "model_id": "recording.s4", "worker_argv": ["{python}", worker],
        "settings": {"intent_kind": intent, "sleep_ms": delay, "mode": mode}, "network_scope": "NONE"}]}), encoding="utf-8")
    context = Context(scenario)
    health = SimpleNamespace(new_work_admission=lambda **kw: {"schema": "device_health_new_work_admission_v0_1",
        "source": "DeviceHealthBodyService", "workload": kw["workload"], "device": kw.get("device", ""),
        "admitted": True, "reason": "HEALTH_ADMITTED"})
    service = ResidentBrainLifecycleService(config=ResidentBrainLifecycleConfig(provider_registry_path=str(registry)),
        project_root=ROOT, context_service=context, visual_context_service=None, device_health_supplier=health)
    return service, context


def submit(service, goal="给出整理工作区的下一步建议，不执行任何操作", *, include_scene=False):
    return service.proposal(action="submit", goal_summary=goal, provider_id="recording.brain", model_id="recording.s4", include_scene=include_scene)["proposal"]


def finish(service):
    assert service.wait(timeout_s=8)
    return service.proposal()["proposal"]


@pytest.mark.parametrize("scenario", ["document", "desktop"])
@pytest.mark.parametrize("intent", ["RESPOND", "ASK_USER"])
def test_task_only_proposal_survives_unselected_1200ms_frame_expiry(tmp_path, scenario, intent):
    service, context = owner(tmp_path, scenario=scenario, intent=intent, delay=1600)
    context.ttl = 1200
    try:
        initial = submit(service, "请给出文档整理建议" if scenario == "document" else "请建议如何安排下一项工作")
        result = finish(service)
        assert (time.monotonic() - context.captured) * 1000 > 1200
        (tmp_path / "real-ttl-evidence.json").write_text(json.dumps({"initial": initial, "result": result}, ensure_ascii=False, indent=2), encoding="utf8")
        assert result["state"] == "ACCEPTED_UNEXECUTED", result
        assert "resident.current-scene" not in {f["ref"] for f in result["snapshot"]["selected"]}
        assert result["provider_result"]["response"]["intent"]["intent_kind"] == intent
        assert result["context_scope"] == "TASK_ONLY"
        assert result["context_validation"]["projection_matches"] and result["context_validation"]["identity_matches"]
        assert result["executed"] is False
    finally:
        service.close()


@pytest.mark.parametrize("scenario", ["workspace", "document"])
def test_two_public_scenarios_accept_one_unexecuted_proposal(tmp_path, scenario):
    service, context = owner(tmp_path, scenario=scenario)
    try:
        initial = submit(service, "提出文档检查的下一步建议" if scenario == "document" else "提出工作区整理建议", include_scene=scenario == "document")
        result = finish(service)
        assert result["state"] == "ACCEPTED_UNEXECUTED", result
        assert result["provider_id"] == "recording.brain" and result["turn_id"] == initial["turn_id"]
        assert result["request_version"] and result["admission"]["admitted"]
        assert result["executed"] is False
        assert result["task_session"]["status"] == "PAUSED"
        assert result["task_session"]["outstanding_work"]
        assert service._provider_host.active_worker_count() == 0
        (tmp_path / "s4-evidence.json").write_text(json.dumps({"level": "RECORDING_PROVIDER_NO_INPUT",
            "scenario": scenario, "result": result}, ensure_ascii=False, indent=2), encoding="utf-8")
    finally:
        assert service.close()


def test_opted_scene_snapshot_version_change_rejects_even_before_expiry(tmp_path):
    service, context = owner(tmp_path, scenario="document", delay=350)
    try:
        submit(service, include_scene=True)
        context.frame_id = "frame-2"
        context.captured = time.monotonic()
        result = finish(service)
        assert result["state"] == "REJECTED", result
        assert result["reason"] == "BE3_CURRENT_CONTEXT_DIGEST_SUPERSEDED"
        assert result["context_validation"]["identity_matches"] is False
        assert result["context_validation"]["projection_matches"] is True
    finally:
        service.close()


@pytest.mark.parametrize("scenario", ["document", "desktop"])
@pytest.mark.parametrize("intent", ["RESPOND", "ASK_USER"])
def test_opted_scene_1200ms_expiry_remains_rejected(tmp_path, scenario, intent):
    service, _ = owner(tmp_path, scenario=scenario, intent=intent, delay=1600)
    try:
        initial = submit(service, include_scene=True)
        result = finish(service)
        scene = next(f for f in initial["snapshot"]["selected"] if f["ref"] == "resident.current-scene")
        assert scene["expires_at_ms"] - scene["observed_at_ms"] == 1200
        assert result["state"] == "REJECTED" and result["reason"] == "BE3_CURRENT_CONTEXT_DIGEST_SUPERSEDED"
        assert result["context_scope"] == "TASK_AND_SCENE"
        assert {"schema": "brain_context_drop_v0_1", "ref": "resident.current-scene", "kind": "FRESH_EVIDENCE", "reason": "EXPIRED"} in result["context_validation"]["dropped"]
        assert result["context_validation"]["identity_matches"] is True
        assert result["executed"] is False
        (tmp_path / "expired-scene-evidence.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf8")
    finally:
        service.close()


@pytest.mark.parametrize("change", ["task_identity", "generation", "state", "request_expiry"])
def test_task_only_keeps_identity_source_version_and_request_expiry_rejection(tmp_path, change):
    service, context = owner(tmp_path, scenario="document", delay=400)
    now = [int(time.time() * 1000)]
    service._now_ms = lambda: now[0]
    try:
        initial = submit(service)
        if change == "task_identity": context.revision = "2"
        if change == "generation": context.generation = 2
        if change == "state": context.state = "QUARANTINED"
        if change == "request_expiry": now[0] += 90001
        result = finish(service)
        assert result["state"] == "REJECTED", result
        assert result["reason"] == ("BE3_REQUEST_EXPIRED" if change == "request_expiry" else "BE3_CURRENT_CONTEXT_DIGEST_SUPERSEDED")
        assert "resident.current-scene" not in {f["ref"] for f in initial["snapshot"]["selected"]}
        assert result["executed"] is False
    finally:
        service.close()


def test_task_only_new_frame_does_not_introduce_visual_dependency(tmp_path):
    service, context = owner(tmp_path, scenario="document", delay=400)
    try:
        submit(service)
        context.frame_id = "frame-2"
        context.captured = time.monotonic()
        assert finish(service)["state"] == "ACCEPTED_UNEXECUTED"
    finally:
        service.close()


def test_task_only_original_world_expiry_is_not_retimestamped(tmp_path):
    service, _ = owner(tmp_path, delay=400)
    now = [int(time.time() * 1000)]
    service._now_ms = lambda: now[0]
    try:
        submit(service)
        now[0] += 31000
        result = finish(service)
        assert result["state"] == "REJECTED" and result["reason"] == "BE3_CURRENT_CONTEXT_DIGEST_SUPERSEDED"
        assert any(item["ref"] == "resident.current-task" and item["reason"] == "EXPIRED" for item in result["context_validation"]["dropped"])
    finally:
        service.close()


@pytest.mark.parametrize("change", ["task_identity", "generation", "expired_scene"])
def test_late_proposal_cannot_route_against_changed_or_expired_context(tmp_path, change):
    service, context = owner(tmp_path, scenario="document", delay=400)
    if change == "expired_scene":
        context.ttl = 150
        context.captured = time.monotonic()
    try:
        submit(service, include_scene=True)
        if change == "task_identity": context.revision = "2"
        if change == "generation": context.generation = 2
        result = finish(service)
        assert result["state"] == "REJECTED", result
        assert "SUPERSEDED" in result["reason"], result
        assert result["executed"] is False
        (tmp_path / "rejected-evidence.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf8")
    finally:
        assert service.close()


def test_cancel_terminates_provider_and_late_response_cannot_reactivate(tmp_path):
    service, _ = owner(tmp_path, delay=5000)
    try:
        p = submit(service)
        started = time.monotonic()
        while service._provider_host.active_worker_count() == 0 and time.monotonic() - started < 2: time.sleep(.01)
        result = service.proposal(action="cancel", session_id=p["session_id"])
        assert result["accepted"] and service.wait(timeout_s=3)
        assert service.proposal()["proposal"]["state"] == "CANCELLED"
        assert service.proposal()["proposal"]["provider_result"]["status"] == "CANCELLED"
        assert service._kernel.session(p["session_id"]).status == "CANCELLED"
        assert service._provider_host.active_worker_count() == 0
        (tmp_path / "cancel-evidence.json").write_text(json.dumps(service.proposal(), ensure_ascii=False, indent=2), encoding="utf8")
    finally:
        assert service.close()


@pytest.mark.parametrize("intent,invalid", [("REQUEST_REASONING", False), ("REQUEST_OBSERVATION", False), ("PROPOSE_ACTION", False), ("RESPOND", True)])
def test_unavailable_capability_action_and_invalid_wire_are_rejected(tmp_path, intent, invalid):
    service, _ = owner(tmp_path, intent=intent, invalid=invalid)
    try:
        submit(service)
        result = finish(service)
        assert result["state"] == "REJECTED", result
        assert result["reason"] and result["executed"] is False
    finally:
        assert service.close()


def test_formal_resident_control_remains_responsive_while_brain_waits(tmp_path):
    service, _ = owner(tmp_path, delay=700)
    application = CanonicalApplicationRunService(journal_path=tmp_path / "qt-journal.json")
    host = ResidentApplicationHost(application_service=application, journal_path=tmp_path / "resident-journal.json",
        unresolved_work_path=tmp_path / "unresolved.json", window_target_profile_path=tmp_path / "target.json")
    inbox = ResidentRequestInbox(host, project_root=ROOT)
    server = ResidentLocalControlServer(host, inbox, state_dir=tmp_path / "control",
        request_process_stop=lambda *_: None, started_at_ms=int(time.time() * 1000),
        resident_brain_proposal_provider=service.proposal)
    try:
        server.start()
        client = ResidentLocalControlClient(tmp_path / "control")
        response = client.request(CONTROL_RESIDENT_BRAIN_PROPOSAL, {"action": "submit", "goal_summary": "给出建议，不执行",
            "provider_id": "recording.brain", "model_id": "recording.s4", "include_scene": False})
        assert response["ok"], response
        health = client.request(CONTROL_HEALTH)
        assert health["ok"], health
        assert service.proposal()["proposal"]["state"] == "REQUESTING"
        result = finish(service)
        assert result["state"] == "ACCEPTED_UNEXECUTED", result
        assert result["context_scope"] == "TASK_ONLY"
        assert not application.active_run_ids()
        assert application.strategy_memory_context_snapshot()["revision"] == 0
        (tmp_path / "control-evidence.json").write_text(json.dumps({"level": "REAL_CONTROL_RECORDING_PROVIDER",
            "submit": response, "concurrent_health": health, "result": result}, ensure_ascii=False, indent=2), encoding="utf8")
    finally:
        service.close()
        server.close()
        host.shutdown()


def test_cloud_without_one_request_consent_does_not_start_worker(tmp_path):
    service = ResidentBrainLifecycleService(config=ResidentBrainLifecycleConfig(), project_root=ROOT,
        context_service=Context("workspace"), visual_context_service=None)
    try:
        with pytest.raises(ValueError, match="CLOUD_PROJECTION_NOT_AUTHORIZED"):
            service.proposal(action="submit", goal_summary="建议", provider_id="provider.deepseek.api", model_id="deepseek-flash")
        assert service._provider_host.active_worker_count() == 0
    finally:
        service.close()


def test_new_goal_after_cancel_has_independent_identity_without_old_work(tmp_path):
    service, _ = owner(tmp_path, delay=200)
    try:
        previous = submit(service)
        service.proposal(action="cancel", session_id=previous["session_id"])
        assert service.wait(timeout_s=3)
        current = submit(service, "请仅建议如何检查文档")
        result = finish(service)
        assert result["state"] == "ACCEPTED_UNEXECUTED" and result["request_id"] == current["request_id"]
        assert current["session_id"] != previous["session_id"] and current["request_version"] != previous["request_version"]
        assert result["task_session"]["turns_started"] == 1
        assert service._provider_host.active_worker_count() == 0
    finally:
        service.close()


def test_legal_no_action_remains_no_proposal_without_protocol_failure(tmp_path):
    service, _ = owner(tmp_path, mode="no_action")
    try:
        submit(service)
        result = finish(service)
        assert result["state"] == "NO_PROPOSAL" and result["reason"] == "provider:no_action"
        assert result["provider_result"]["status"] == "COMPLETED" and "admission" not in result
        assert service._kernel.session(service.session_id).status == "PAUSED"
        assert not service._kernel.session(service.session_id).outstanding_work
    finally:
        service.close()


def test_normal_qt_dialog_uses_resident_owner_and_never_executes(app, tmp_path, monkeypatch):
    from PySide6.QtGui import QFontDatabase, QFont
    QFontDatabase.addApplicationFont("C:/Windows/Fonts/msyh.ttc")
    app.setFont(QFont("Microsoft YaHei", 9))
    from automation_studio.ui_qt.widgets import brain_proposal_dialog as ui
    from tests.test_s3_workbench_repair import _until
    service, _ = owner(tmp_path)
    monkeypatch.setattr(ui, "ResidentLocalControlClient", lambda *_: SimpleNamespace(
        request=lambda operation, payload: {"ok": True, "result": service.proposal(**payload)}))
    dialog = ui.BrainProposalDialog(tmp_path)
    try:
        _until(app, lambda: dialog.worker is None and dialog.providers.count() == 1)
        assert not dialog.scene.isChecked()
        dialog.consent.setChecked(True)
        dialog.scene.setChecked(True)
        assert not dialog.consent.isChecked()
        dialog.scene.setChecked(False)
        dialog.goal.setText("请给出下一步建议，不执行")
        dialog.submit.click()
        _until(app, lambda: dialog.worker is None and "ACCEPTED_UNEXECUTED" in dialog.text.toPlainText())
        assert not dialog.consent.isChecked() and not service._kernel.session(service.session_id).active_request
        assert service.proposal()["proposal"]["context_scope"] == "TASK_ONLY"
        dialog.grab().save(str(tmp_path / "proposal-dialog.png"))
    finally:
        dialog.close()
        assert service.close()
