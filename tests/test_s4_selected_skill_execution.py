"""Explicit selection -> user approval -> P2S9/BE5/Canonical. Isolated I/O only."""
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import time
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from tests.test_s4_grounded_action_preparation import setup, request, finish, isolated_product_data, app
from tests.test_s3_physical_text_blueprint import _recording_source, _services, _owner
from tests.test_s2_text_live_blueprints import _TextBuffer
from tests.test_v4_473_0_p2s0_resident_learned_skill_dispatch import _skill_project
from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.project_capability_authoring import derive_current_capability_export
from automation_studio.resident_player2_single_capture_handoff import ResidentSingleCapturePlayer2ActionHandoffService
from automation_studio.resident_player2_live_execution import ResidentPlayer2LiveExecutionMaterializer
from automation_studio.player1_physical_activity import Player1PhysicalActivityService
from tests.test_v4_481_0_p2s8_supervised_broad_desktop_learned_skill import _ActivityBackend

REGRESSION_META = {"tiers": ("focused", "brain_embodiment"), "area": "s4_selected_skill_execution",
    "serial": True, "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True}


def execution_owner(tmp_path, *, scenario="document", text=False, wrong=False, unknown=False, source_changed=False, expired=False, takeover=False, inapplicable=False):
    if text:
        source = _recording_source(tmp_path)
        def text_project(**kwargs):
            template = _skill_project(**kwargs)
            project = load_blueprint_v2(source)
            project.blueprint_interface = template.blueprint_interface
            project.blueprint_interface.bindings[0].internal_node_id = "scene_source_a"
            project.blueprint_interface.bindings[1].internal_node_id = "complete_log_a"
            if not wrong:
                node = next(n for n in project.nodes if n.id == "dispatch_a")
                node.params["executor_bindings"][0]["payload_defaults"]["semantic_action"] = "delete_backward"
            export = derive_current_capability_export(project, capability_id=kwargs["capability_id"])
            export.display_name = kwargs["display_name"]
            export.description = "Text clear_entry 13579 delete character"
            export.metadata = template.project_capability_exports[0].metadata
            project.project_capability_exports = [export]
            return project
        with patch("tests.test_v4_473_0_p2s0_resident_learned_skill_dispatch._skill_project", text_project):
            service, context, registry, path, family = setup(tmp_path, scenario)
    else:
        service, context, registry, path, family = setup(tmp_path, scenario)
    world = _TextBuffer(condition="unknown" if unknown else "normal")
    application = _owner(tmp_path)
    class Body:
        physical_hid_input_ownership = application.physical_hid_input_ownership
        outcomes = []
        requests = []
        def run(self, req, **kwargs):
            self.requests.append(req)
            isolated = _services(world)
            services = replace(kwargs["services"], scene_state_provider=isolated.scene_state_provider,
                input_service=isolated.input_service, input_sleep_fn=isolated.input_sleep_fn)
            out = application.run(req, services=services, detailed_view_projection=True)
            self.outcomes.append(out)
            return out
    body = Body()
    activity_clock = [int(time.time()*1000)]
    activity = Player1PhysicalActivityService(quiet_period_ms=1000, now_ms=lambda: activity_clock[0], backend=_ActivityBackend())
    activity.start()
    activity_clock[0] += 1001
    calls = []
    def fresh():
        calls.append(1)
        context.captured = time.monotonic() - (2 if expired else 0)
        scene = deepcopy(context.current()["sample"]["observation"]["scene_state"])
        scene["facts"] = {"current_need": "unrelated_state" if inapplicable else family}
        if source_changed: scene["perception"]["frame_manifest"]["window_generation"] += 1
        if takeover: activity._backend.physical("mouse")
        return {"ok": True, "scene_state": scene}
    live = ResidentPlayer2LiveExecutionMaterializer(session_permission=False,
        window_target_lease_provider=None, window_target_lease_validator=None)
    service._player2_action_handoff = ResidentSingleCapturePlayer2ActionHandoffService(
        registry, fresh, activity, live, application_run_owner=body)
    return service, context, registry, path, family, world, body, calls, activity, application


def approve(service, *, authorized=True, live=False, sha=None):
    proposal = service.proposal()["proposal"]
    return service.proposal(action="execute", session_id=proposal["session_id"], request_id=proposal["request_id"],
        blueprint_sha256=sha or proposal["action_preparation"]["blueprint_sha256"], execution_approved=authorized, live_input=live)


@pytest.mark.parametrize("scenario", ["document", "desktop"])
def test_two_scenarios_explicit_approval_runs_unique_canonical_and_returns_same_task(tmp_path, scenario):
    service, context, registry, path, family, world, body, calls, activity, application = execution_owner(tmp_path, scenario=scenario)
    try:
        request(service, family)
        selected = finish(service)
        assert not calls and not body.outcomes
        assert not approve(service, authorized=False)["accepted"]
        assert not calls and not body.outcomes
        approve(service)
        result = finish(service)
        assert result["state"] == "ACTION_RESULT", result.get("reason")
        assert len(calls) == len(body.outcomes) == 1
        receipt = body.outcomes[0].receipt
        assert receipt.standard_compiler and receipt.unique_runner and not receipt.second_runner
        assert result["execution_result"]["run_id"] == receipt.run_id
        assert result["execution_result"]["effect_verdict"] == "EFFECT_UNKNOWN"
        assert body.requests[0].strategy_memory_commit_authorized is False
        assert result["task_session"]["session_id"] == selected["session_id"]
        assert application.strategy_memory_context_snapshot()["revision"] == 0
        assert receipt.terminal_cleanup_receipt["cleanup_complete"]
        # Same legal task, a fresh explicit turn receives the real safe result.
        service.proposal(action="continue", session_id=service.session_id, provider_id="recording.brain", model_id="recording.s4",
            prepare_action=True, include_scene=True)
        next_turn = finish(service)
        assert any(f["kind"] == "RECENT_ACTION_RESULT" for f in next_turn["snapshot"]["selected"])
        assert next_turn["session_id"] == selected["session_id"] and len(body.outcomes) == 1
    finally:
        service.close(); activity.close(); application.close_task_journal()


@pytest.mark.parametrize("case", ["verified", "rejected", "unknown"])
def test_real_verifier_truth_from_isolated_text_io_not_handwritten_terminal(tmp_path, case):
    service, _, _, _, family, world, body, calls, activity, application = execution_owner(tmp_path,
        text=True, wrong=case == "rejected", unknown=case == "unknown")
    try:
        request(service, family)
        assert finish(service)["state"] == "ACCEPTED_UNEXECUTED"
        approve(service)
        result = finish(service)
        assert result["state"] == "ACTION_RESULT", result.get("reason")
        expected = {"verified": "VERIFIED", "rejected": "REJECTED", "unknown": "EFFECT_UNKNOWN"}[case]
        (tmp_path / "execution-evidence.json").write_text(json.dumps({"proposal": result,
            "receipt": body.outcomes[0].receipt.to_dict(), "keys": world.keys,
            "dispatch": getattr(body.outcomes[0].result, "goal_dispatch_results", {})}, default=str, ensure_ascii=False, indent=2), encoding="utf8")
        assert result["execution_result"]["effect_verdict"] == expected, (body.outcomes[0].receipt.error, world.keys, result["execution_result"])
        assert world.keys == (["delete"] if case == "rejected" else ["backspace"])
        assert not body.outcomes[0].result.strategy_memory_commit_receipts
        assert result["execution_result"]["terminal_cleanup_receipt"]["terminal_input_release_confirmed"]
    finally:
        service.close(); activity.close(); application.close_task_journal()


def test_rejected_effect_with_successful_input_is_carried_without_reexecution(tmp_path):
    service, _, _, _, family, world, body, _, activity, application=execution_owner(tmp_path,text=True,wrong=True)
    try:
        request(service,family);finish(service);approve(service);result=finish(service)
        assert result['state']=='ACTION_RESULT' and result['executed']
        record=result['execution_result']
        assert record['status']=='FAILED' and record['effect_verdict']=='REJECTED' and not record['retry_safe']
        dispatch=record['local_execution_evidence']['dispatches']['dispatch_a']['dispatch_receipt']['payload']['semantic_action_result']
        assert dispatch['input_ok'] and dispatch['input_clean'] and not dispatch['verification_ok']
        assert record['terminal_cleanup_receipt']['terminal_input_release_confirmed']
        service.proposal(action='continue',session_id=service.session_id,provider_id='recording.brain',model_id='recording.s4',
            prepare_action=True,include_scene=True)
        next_turn=finish(service)
        fact=next(f for f in next_turn['snapshot']['selected'] if f['kind']=='RECENT_ACTION_RESULT')
        assert fact['payload']['result_ref']==record['result_id'] and fact['payload']['status']=='FAILED'
        assert record['run_id']==body.outcomes[0].receipt.run_id
        assert not fact['payload']['blind_retry_allowed'] and len(body.outcomes)==1 and len(world.keys)==1
    finally:
        service.close();activity.close();application.close_task_journal()


@pytest.mark.parametrize("case", ["source", "expired", "sha", "live_without_permission", "cancel", "takeover", "inapplicable"])
def test_rejections_never_dispatch_or_reuse_cloud_consent_as_execution_permission(tmp_path, case):
    service, _, _, _, family, _, body, calls, activity, application = execution_owner(tmp_path,
        source_changed=case == "source", expired=case == "expired", takeover=case == "takeover", inapplicable=case == "inapplicable")
    try:
        request(service, family)
        assert finish(service)["state"] == "ACCEPTED_UNEXECUTED"
        if case == "cancel": service.proposal(action="cancel", session_id=service.session_id)
        if case in {"sha", "live_without_permission", "cancel"}:
            with pytest.raises(ValueError): approve(service, sha="sha256:" + "0"*64 if case == "sha" else None, live=case == "live_without_permission")
        else:
            approve(service)
            finish(service)
        if case == "takeover":
            assert not body.outcomes or body.outcomes[0].receipt.run_state == "cancelled"
        else:
            assert not body.outcomes
    finally:
        service.close(); activity.close(); application.close_task_journal()


@pytest.mark.parametrize("family", ["panel_open", "scalar_increase"])
def test_canonical_memory_write_permission_blocks_otherwise_eligible_learning(tmp_path, family):
    from functools import partial
    from tests import test_s1_strategy_memory_product_loop as s1
    from automation_studio.canonical_application_run_service import CanonicalApplicationRunRequest
    path = s1._saved_task(tmp_path, family)
    with patch.object(s1, "CanonicalApplicationRunRequest", partial(CanonicalApplicationRunRequest,
        strategy_memory_commit_authorized=False)):
        evidence = s1._run_once(path, tmp_path / "memory.json", family)
    assert evidence["actions"]
    assert evidence["after"]["revision"] == evidence["before"]["revision"] == 0
    assert evidence["receipt"]["terminal_cleanup_receipt"]["cleanup_complete"]
    assert "STRATEGY_COMMIT_NOT_AUTHORIZED" in json.dumps(evidence["commits"])


def test_normal_qt_review_executes_once_and_displays_canonical_result(app, tmp_path, monkeypatch):
    from automation_studio.ui_qt.widgets import brain_proposal_dialog as ui
    from tests.test_s3_workbench_repair import _until
    service, _, _, _, family, _, body, _, activity, application = execution_owner(tmp_path)
    monkeypatch.setattr(ui, "ResidentLocalControlClient", lambda *_: SimpleNamespace(
        request=lambda operation, payload: {"ok": True, "result": service.proposal(**payload)}))
    monkeypatch.setattr(ui.QMessageBox, "question", lambda *_: ui.QMessageBox.StandardButton.Yes)
    dialog = ui.BrainProposalDialog(tmp_path)
    try:
        _until(app, lambda: dialog.worker is None and dialog.providers.count())
        dialog.goal.setText("Use " + family)
        dialog.prepare_action.setChecked(True)
        dialog.submit.click()
        _until(app, lambda: dialog.worker is None and service.proposal()["proposal"].get("state") == "ACCEPTED_UNEXECUTED")
        dialog.refresh.click()
        _until(app, lambda: dialog.worker is None)
        assert dialog.execute.isEnabled() and not dialog.live_input.isChecked()
        dialog.execute.click()
        _until(app, lambda: dialog.worker is None and service.proposal()["proposal"].get("state") == "ACTION_RESULT")
        dialog.refresh.click()
        _until(app, lambda: dialog.worker is None)
        assert len(body.outcomes) == 1
        assert body.outcomes[0].run_id in dialog.overview.toPlainText()
        assert "EFFECT_UNKNOWN" in dialog.summary.text() and not dialog.execute.isEnabled()
    finally:
        dialog.close(); service.close(); activity.close(); application.close_task_journal()


def test_formal_ocr_text_is_projected_without_inventing_facts(tmp_path):
    service, context, _, _, family, _, _, _, activity, application = execution_owner(tmp_path)
    current = context.current
    def text_only(**kwargs):
        value = current(**kwargs)
        scene = value["sample"]["observation"]["scene_state"]
        scene["facts"] = {}
        scene["text"] = {"display": {"value": "7531", "confidence": .98, "evidence_ids": ["ocr-frame-1"]}}
        return value
    context.current = text_only
    try:
        request(service, family)
        result = finish(service)
        assert result["state"] == "ACCEPTED_UNEXECUTED"
        fact = next(f for f in result["snapshot"]["selected"] if f["ref"] == "resident.current-scene")
        assert fact["payload"]["facts"] == {}
        assert fact["payload"]["text"]["display"]["value"] == "7531"
        assert fact["effective_freshness"] == "STALE" and not result["executed"]
    finally:
        service.close(); activity.close(); application.close_task_journal()


def test_cancel_during_canonical_after_observation_keeps_cleanup_and_never_retries(tmp_path):
    import threading
    service, _, _, _, family, world, body, _, activity, application = execution_owner(tmp_path, text=True)
    started, release = threading.Event(), threading.Event()
    observe = world.observe
    def blocking_observe(phase="", **kwargs):
        if phase == "after_action":
            started.set()
            assert release.wait(5)
        return observe(phase=phase, **kwargs)
    world.observe = blocking_observe
    try:
        request(service, family)
        assert finish(service)["state"] == "ACCEPTED_UNEXECUTED"
        approve(service)
        assert started.wait(5)
        service.proposal(action="cancel", session_id=service.session_id)
        release.set()
        result = finish(service)
        assert result["state"] == "CANCELLED" and len(body.outcomes) == 1
        assert service.health()["state"] == "CANCELLED"
        assert body.outcomes[0].receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
        assert application.strategy_memory_context_snapshot()["revision"] == 0
        assert world.keys == ["backspace"]
    finally:
        release.set(); service.close(); activity.close(); application.close_task_journal()


def test_observation_duration_is_not_subtracted_twice_from_capture_ttl(tmp_path):
    service, context, _, _, family, _, body, _, activity, application = execution_owner(tmp_path)
    original = service._player2_action_handoff._fresh_scene_supplier
    def slow_observation():
        value = original()
        time.sleep(.65)  # Producer work, within the real 1200ms capture TTL.
        return value
    service._player2_action_handoff._fresh_scene_supplier = slow_observation
    try:
        request(service, family)
        assert finish(service)["state"] == "ACCEPTED_UNEXECUTED"
        approve(service)
        result = finish(service)
        assert result["state"] == "ACTION_RESULT", result.get("reason")
        assert len(body.outcomes) == 1
    finally:
        service.close(); activity.close(); application.close_task_journal()
