"""S4-C inert product preparation. Recording protocol; no network or physical I/O."""
import json
from pathlib import Path
import time
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from automation_studio.brain_provider_host import BrainProviderHost
from automation_studio.input_ownership import InputOwnership
from automation_studio.player2_input_coexistence import Player2InputCoexistenceCoordinator
from automation_studio.player2_resident_action_handoff import Player2ResidentActionHandoffService
from automation_studio.learned_behavior_library import LearnedBehaviorLibraryRepository
from automation_studio.learned_capability_registry import LearnedCapabilityRegistryRepository
from tests.test_s4_resident_proposal import owner, finish, isolated_product_data, app
from tests.test_v4_473_0_p2s0_resident_learned_skill_dispatch import _register_skill
from automation_studio.learned_capability_manifest import (
    build_promoted_learned_capability_manifest, compute_learned_capability_content_hash,
    LearnedCapabilityManifest, learned_capability_revision_id,
)
from tests.test_s4_deepseek_brain_worker import wire

REGRESSION_META = {"tiers": ("focused", "brain_embodiment"), "area": "s4_grounded_action_preparation",
    "serial": True, "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True}


WORKER = '''import json,sys,time
e=json.load(sys.stdin); t=e['turn']; time.sleep(e['settings']['sleep_ms']/1000)
card=next(i for i in t['context'] if i['source_schema']=='learned_capability_registry_entry_v0_1' and i['payload']['intent_family']==e['settings']['family'])
ref=card['ref'] if not e['settings'].get('invent') else 'invented.skill@revision'
print(json.dumps({'schema':'brain_provider_worker_result_v0_1','ok':True,'error_code':'','detail':'Recording only','provider_id':e['provider_id'],'model_id':e['model_id'],'request_id':t['request_id'],
'candidate':{'schema':'brain_provider_candidate_v0_1','request_id':t['request_id'],'session_id':t['session_id'],'turn_id':t['turn_id'],'goal_ref':t['goal_ref'],'context_digest':t['context_digest'],
'disposition':'CANDIDATE','summary':'Recording skill choice','error_code':'','intent':{'schema':'brain_intent_candidate_v0_1','intent_kind':'SELECT_SKILL','summary':'Use the supplied skill','subject_ref':ref,'candidate_ref':ref,'evidence_refs':['resident.current-scene'],'confidence':0.9,'arguments':{}}}}))
'''


def setup(tmp_path, scenario="document", delay=0, invent=False, admission_state="approved"):
    service, context = owner(tmp_path, scenario=scenario)
    family = "clear_entry" if scenario == "document" else "open_menu"
    library = LearnedBehaviorLibraryRepository(tmp_path / "library")
    def approved_recording_manifest(**kwargs):
        # Fixture metadata only, before normal Library registration. This is not
        # a user review, effect receipt, or approval of a production skill.
        data = build_promoted_learned_capability_manifest(**kwargs).to_dict()
        data["admission_state"] = admission_state
        data["content_hash"] = compute_learned_capability_content_hash(data)
        data["revision"] = learned_capability_revision_id(capability_id=kwargs["capability_id"],
            behavior_revision_id=kwargs["behavior_revision_id"], content_hash=data["content_hash"])
        return LearnedCapabilityManifest.from_dict(data)
    with patch("tests.test_v4_473_0_p2s0_resident_learned_skill_dispatch.build_promoted_learned_capability_manifest", approved_recording_manifest):
        path = _register_skill(library, capability_id="capability." + family,
            display_name=family, semantic_tag=family, message="inert formal skill")
    registry = LearnedCapabilityRegistryRepository(library.root, library_repository=library)
    registry.synchronize()
    class NoRun:
        def submit(self, *args, **kwargs):
            pytest.fail("Preparation must not submit a Canonical run")
    def no_capture():
        pytest.fail("Preparation must not capture implicitly")
    service._player2_action_handoff = Player2ResidentActionHandoffService(registry,
        Player2InputCoexistenceCoordinator(InputOwnership(), cancel_player2=lambda **_: pytest.fail("No action exists to cancel"),
            release_player2_input=lambda **_: pytest.fail("Preparation owns no input")),
        no_capture, application_run_owner=NoRun())
    current = context.current
    def with_facts(**kwargs):
        value = current(**kwargs)
        value["sample"]["observation"]["scene_state"]["facts"] = {family: {"text": "dynamic-475", "needed": True}}
        return value
    context.current = with_facts
    worker = tmp_path / "recording_action_worker.py"
    worker.write_text(WORKER, encoding="utf8")
    registry_file = tmp_path / "action_provider.json"
    registry_file.write_text(json.dumps({"schema": "brain_provider_registry_v0_1", "providers": [{
        "provider_id": "recording.brain", "model_id": "recording.s4", "network_scope": "NONE",
        "worker_argv": ["{python}", str(worker)], "settings": {"sleep_ms": delay, "family": family, "invent": invent}}]}), encoding="utf8")
    service._config = type(service._config)(provider_registry_path=str(registry_file))
    service._ensure_provider_host()
    return service, context, registry, path, family


def request(service, family):
    return service.proposal(action="submit", provider_id="recording.brain", model_id="recording.s4",
        goal_summary="Use " + family + " based on the current observation", include_scene=True, prepare_action=True)


@pytest.mark.parametrize("scenario", ["document", "desktop"])
def test_formal_semantic_context_to_be3_be4_and_existing_player2_plan(tmp_path, scenario):
    service, context, registry, path, family = setup(tmp_path, scenario)
    original = path.read_bytes()
    try:
        context.captured = time.monotonic()
        request(service, family)
        result = finish(service)
        assert result["state"] == "ACCEPTED_UNEXECUTED", result.get("reason")
        prepared = result["action_preparation"]
        assert prepared["registry_identity"]["capability_id"] == "capability." + family
        assert prepared["blueprint_path"] == str(path.resolve())
        assert prepared["execution_available"] and not prepared["live_input_authorized"]
        assert prepared["reason"] == "INDEPENDENT_USER_EXECUTION_APPROVAL_REQUIRED"
        scene = next(i for i in result["snapshot"]["selected"] if i["ref"] == "resident.current-scene")
        assert scene["payload"]["facts"][family]["text"] == "dynamic-475"
        assert scene["expires_at_ms"] - scene["observed_at_ms"] == 1200
        assert "materialization_id" not in scene["payload"]["generations"]
        assert result["admission"]["admitted"] and result["task_session"]["status"] == "PAUSED"
        assert result["task_session"]["outstanding_work"][0]["work_kind"] == "SKILL_SELECTION"
        assert result["task_session"]["outstanding_work"][0]["status"] == "PENDING"
        assert not result["executed"] and path.read_bytes() == original
        assert service._player2_action_handoff.diagnostics()["handoff_count"] == 0
        from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
        compiled = compile_saved_blueprint_product(path)
        assert compiled.plan is not None
    finally:
        service.close()


@pytest.mark.parametrize("scenario", ["document", "desktop"])
def test_slow_selection_preserves_expired_1200ms_history_without_action_authority(tmp_path, scenario):
    service, context, _, _, family = setup(tmp_path, scenario, delay=1600)
    try:
        context.captured = time.monotonic()
        request(service, family)
        result = finish(service)
        assert result["state"] == "ACCEPTED_UNEXECUTED", result.get("reason")
        scene = next(i for i in result["snapshot"]["selected"] if i["ref"] == "resident.current-scene")
        assert scene["effective_freshness"] == "STALE" and scene["payload"]["historical_only"]
        assert scene["expires_at_ms"] < int(time.time()*1000)
        assert scene["expires_at_ms"] - scene["observed_at_ms"] == 1200
        assert not result["executed"] and not result["action_preparation"]["live_input_authorized"]
    finally:
        service.close()


@pytest.mark.parametrize("change", ["generation", "task", "cancel"])
def test_inflight_identity_change_or_cancel_rejects(tmp_path, change):
    service, context, _, _, family = setup(tmp_path, delay=350)
    try:
        request(service, family)
        if change == "generation": context.generation += 1
        if change == "task": context.revision = "changed"
        if change == "facts":
            current = context.current
            def changed_facts(**kwargs):
                value = current(**kwargs)
                value["sample"]["observation"]["scene_state"]["facts"] = {"different": True}
                return value
            context.current = changed_facts
        if change == "cancel": service.proposal(action="cancel", session_id=service.session_id)
        result = finish(service)
        assert result["state"] in {"CANCELLED", "REJECTED"}
        assert "action_preparation" not in result and not result["executed"]
    finally:
        service.close()


def test_missing_semantics_do_not_allocate_a_task(tmp_path):
    service, context, registry, _, family = setup(tmp_path)
    try:
        context.current = lambda **_: {"sample": {"observation": {}, "projection": {}}}
        with pytest.raises(ValueError, match="SEMANTIC_FACTS_REQUIRED"):
            request(service, family)
        assert service._provider_host.active_worker_count() == 0
        assert not service.session_id
    finally:
        service.close()


@pytest.mark.parametrize("state", ["promoted", "draft", "rejected"])
def test_nonapproved_registry_entries_are_not_cloud_choices(tmp_path, state):
    service, _, _, _, family = setup(tmp_path, admission_state=state)
    try:
        with pytest.raises(ValueError, match="NO_ADMITTED_LEARNED_SKILL"):
            request(service, family)
        assert not service.session_id and service._provider_host.active_worker_count() == 0
    finally:
        service.close()


def test_normal_qt_preparation_uses_real_owner_and_resets_cloud_consent(app, tmp_path, monkeypatch):
    from automation_studio.ui_qt.widgets import brain_proposal_dialog as ui
    from tests.test_s3_workbench_repair import _until
    service, context, _, path, family = setup(tmp_path)
    monkeypatch.setattr(ui, "ResidentLocalControlClient", lambda *_: SimpleNamespace(
        request=lambda operation, payload: {"ok": True, "result": service.proposal(**payload)}))
    dialog = ui.BrainProposalDialog(tmp_path)
    try:
        _until(app, lambda: dialog.worker is None and dialog.providers.count() > 0)
        dialog.goal.setText("Use " + family)
        dialog.consent.setChecked(True)
        dialog.prepare_action.setChecked(True)
        assert dialog.scene.isChecked() and not dialog.consent.isChecked()
        dialog.consent.setChecked(True)
        context.captured = time.monotonic()
        dialog.submit.click()
        _until(app, lambda: dialog.worker is None and service.proposal()["proposal"].get("state") != "REQUESTING")
        dialog.refresh.click()
        _until(app, lambda: dialog.worker is None)
        assert json.loads(dialog.diagnostics.toPlainText())["action_preparation"]["blueprint_path"] == str(path.resolve())
        assert "INDEPENDENT_USER_EXECUTION_APPROVAL_REQUIRED" in dialog.overview.toPlainText()
        assert not dialog.consent.isChecked()
        assert service.proposal()["proposal"]["executed"] is False
    finally:
        dialog.close()
        service.close()


def test_unknown_skill_identity_is_rejected_without_substitution(tmp_path):
    service, _, _, _, family = setup(tmp_path, invent=True)
    try:
        request(service, family)
        result = finish(service)
        assert result["reason"] == "RESIDENT_BRAIN_ACTION_SELECTION_NOT_AUTHORIZED"
        assert result["state"] == "REJECTED" and "action_preparation" not in result
    finally:
        service.close()


@pytest.mark.parametrize("invalid", ["", "unknown", "arguments", "internal_wiring"])
def test_deepseek_worker_only_binds_supplied_registry_choice(wire, monkeypatch, tmp_path, invalid):
    worker, envelope, response, _, _ = wire
    service, context, _, _, family = setup(tmp_path)
    try:
        # No invocation: build the same official BE1 projection and BE0 turn.
        from automation_studio.brain_context_projection import project_brain_context, BrainContextProjectionPolicy
        context.captured = time.monotonic()
        facts, _, _ = service._proposal_context(include_scene=True, prepare_action=True)
        projection = project_brain_context(goal_ref="goal:action", goal_summary=family, source_facts=facts,
            policy=BrainContextProjectionPolicy(include_stale=True))
        request = projection.build_turn_request(session_id="recording-session")
        envelope["turn"] = BrainProviderHost._provider_turn_input(projection, request)
        choice = next(f.ref for f in facts if f.source_schema == "learned_capability_registry_entry_v0_1")
        semantics = {"disposition": "CANDIDATE", "summary": family,
            "intent": {"intent_kind": "SELECT_SKILL", "summary": family, "capability_handle": choice,
                "arguments": {}, "confidence": .9}, "error_code": ""}
        if invalid == "unknown": semantics["intent"]["capability_handle"] = "invented-skill"
        if invalid == "arguments": semantics["intent"]["arguments"] = {"key": "esc"}
        if invalid == "internal_wiring": semantics["intent"]["candidate_ref"] = choice
        response["choices"][0]["message"]["content"] = json.dumps(semantics)
        monkeypatch.setattr(worker, "_http", lambda *_: response)
        result = worker.handle(envelope)
        if invalid:
            assert not result["ok"] and result["candidate"] is None
            return
        assert result["ok"], result
        intent = result["candidate"]["intent"]
        assert intent["candidate_ref"] == intent["subject_ref"] == choice
        assert intent["evidence_refs"] == ["resident.current-scene"]
        assert not intent["arguments"]
    finally:
        service.close()
