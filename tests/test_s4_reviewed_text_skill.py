"""Formal Canonical/Review/UI with isolated text I/O, never Windows Live evidence."""
from pathlib import Path
from dataclasses import replace

import pytest
from PySide6.QtWidgets import QMessageBox

from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
from automation_studio.canonical_application_run_service import CanonicalApplicationRunRequest
from automation_studio.action_effect_verification import terminal_receipt_truth
from automation_studio.learned_behavior_library import LearnedBehaviorLibraryRepository
from automation_studio.ui_qt.widgets import authored_skill_review_panel as ui
from tests.test_s3_physical_text_blueprint import _owner, _services
from tests.test_s2_text_live_blueprints import _TextBuffer
from tests.test_s1_strategy_memory_product_loop import isolated_product_data
from tests.test_runtime_resources_dialog import qt

REGRESSION_META = {"tiers": ("focused", "brain_embodiment"), "area": "s4_reviewed_text_skill",
    "serial": True, "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True}

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "examples/s4_reviewed_text_skill/delete_left_once.blueprint_v2.json"


def run_skill(tmp_path, *, case="verified", live_boundary=False, metadata_change=""):
    project = load_blueprint_v2(SOURCE)
    # This flag is a controlled observation boundary in isolation, not proof of
    # real perception. Product owners, not tests, generate terminal/effect truth.
    project.settings.update(real_input=False, dry_run=True, real_perception=live_boundary)
    if metadata_change == "expected":
        project.project_capability_exports[0].metadata["verification"]["expected"] = "1369"
        project.project_capability_exports[0].metadata["effect_signature"]["expected"] = "1369"
    elif metadata_change == "settle":
        project.project_capability_exports[0].metadata["verification"]["settle_seconds"] = 1
    for r in project.resources:
        if r.resource_type == "output_transport": r.value.update(backend_id="dry_run", settings={})
    path = tmp_path / "skill.blueprint_v2.json"
    save_blueprint_v2(project, path)
    world = _TextBuffer(cursor=5 if case == "rejected" else 4, condition="unknown" if case == "unknown" else "normal")
    base = _services(world)
    def observe(**kwargs):
        result = world.observe(**kwargs)
        values = result["scene_state"]["text"]
        if "display" in values: values["primary"] = values.pop("display")
        return result
    owner = _owner(tmp_path)
    outcome = owner.run(CanonicalApplicationRunRequest(path, skip_wait=True), services=replace(base, scene_state_provider=observe))
    return owner, outcome, path, world


@pytest.mark.parametrize("case,expected", [("verified", "VERIFIED"), ("rejected", "REJECTED"), ("unknown", "EFFECT_UNKNOWN")])
def test_skill_uses_formal_one_action_verification_and_no_caret_fact(tmp_path, case, expected):
    owner, outcome, path, world = run_skill(tmp_path, case=case)
    try:
        truth = terminal_receipt_truth(outcome.receipt.to_dict())
        assert truth["effect_state"] == expected
        assert world.keys == ["backspace"]
        assert outcome.receipt.unique_runner and not outcome.result.strategy_memory_commit_receipts
        export = load_blueprint_v2(path).project_capability_exports[0]
        assert export.metadata["preconditions"][0]["scene_path"] == "text.primary.value"
        assert "caret" not in str(export.metadata["preconditions"])
        assert "光标" in export.metadata["operator_preparation"]
        assert outcome.receipt.to_dict()["terminal_cleanup_receipt"]["terminal_input_release_confirmed"]
    finally: owner.close_task_journal()


@pytest.mark.parametrize("mode", ["approve", "decline", "dry", "source-change", "owner-lost"])
def test_review_panel_uses_existing_owner_and_exact_candidate(tmp_path, monkeypatch, qt, mode):
    owner, outcome, path, world = run_skill(tmp_path, live_boundary=mode != "dry")
    library = LearnedBehaviorLibraryRepository(tmp_path / "library")
    monkeypatch.setattr(ui, "create_default_learned_behavior_library_repository", lambda: library)
    panel = ui.AuthoredSkillReviewPanel()
    try:
        panel.set_outcome(outcome, owner)
        assert panel.prepare.isEnabled(), panel.text.toPlainText()
        panel.prepare.click()
        assert panel.candidate, panel.text.toPlainText()
        assert not library.path.exists() or library.load().state["revision"] == 0
        if mode == "dry":
            assert not panel.publish.isEnabled()
            return
        assert panel.publish.isEnabled(), panel.text.toPlainText()
        original = path.read_bytes()
        if mode == "source-change": path.write_bytes(original + b' ')
        if mode == "owner-lost":
            # New canonical owner cannot import a historical JSON as execution.
            fresh = _owner(tmp_path / "new-owner")
            panel.owner = fresh
        monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.No if mode == "decline" else QMessageBox.StandardButton.Yes)
        panel.publish.click()
        if mode == "approve":
            assert library.load().state["revision"] == 1, panel.text.toPlainText()
            assert len(library.load().state["entries"]) == 1
            assert path.read_bytes() == original
            from automation_studio.learned_capability_registry import LearnedCapabilityRegistryRepository, LearnedCapabilityRegistryQuery
            registry = LearnedCapabilityRegistryRepository(library.root, library_repository=library)
            registry.synchronize()
            found = registry.query(LearnedCapabilityRegistryQuery.create("reviewed-text", allowed_admission_states=("approved",), semantic_terms=("13579",)), ensure_current=False)
            assert found.matches and found.matches[0].entry.capability_id == "capability.text.delete_left.once"
        else:
            assert not library.path.exists() or library.load().state["revision"] == 0
            if mode != "decline": assert "拒绝" in panel.text.toPlainText()
        if mode == "owner-lost": fresh.close_task_journal()
    finally:
        owner.close_task_journal()
        panel.close()


@pytest.mark.parametrize("change", ["expected", "settle"])
def test_review_does_not_drop_effect_value_or_temporal_contract(tmp_path, monkeypatch, qt, change):
    owner, outcome, path, world = run_skill(tmp_path, live_boundary=True, metadata_change=change)
    library = LearnedBehaviorLibraryRepository(tmp_path / "library")
    monkeypatch.setattr(ui, "create_default_learned_behavior_library_repository", lambda: library)
    panel = ui.AuthoredSkillReviewPanel()
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    try:
        panel.set_outcome(outcome, owner)
        panel.prepare.click()
        assert panel.candidate
        panel.publish.click()
        assert "EFFECT_CONTRACT_MISMATCH" in panel.text.toPlainText()
        assert not library.path.exists() or library.load().state["revision"] == 0
    finally:
        owner.close_task_journal(); panel.close()


def test_normal_workbench_worker_hands_success_to_review_and_retains_source(qt, tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings
    import automation_studio.canonical_application_run_service as canonical
    import automation_studio.ui_qt.main_window as shell
    from automation_studio.canonical_application_run_service import CanonicalApplicationRunService
    from tests.test_s3_workbench_repair import _until
    monkeypatch.setenv("AUTOMATION_STUDIO_RUN_OUTPUT_DIR", str(tmp_path / "ui-runs"))
    monkeypatch.setenv("AUTOMATION_STUDIO_RESIDENT_STATE_DIR", str(tmp_path / "resident"))
    QSettings.setDefaultFormat(QSettings.IniFormat)
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(tmp_path / "settings"))
    monkeypatch.setattr(shell.ModularShellWindow, "_setup_global_runtime_hotkeys", lambda self: None)
    project = load_blueprint_v2(SOURCE)
    project.settings.update(real_input=False, dry_run=True, real_perception=True)
    for r in project.resources:
        if r.resource_type == "output_transport": r.value.update(backend_id="dry_run", settings={})
    path = tmp_path / "ui-skill.blueprint_v2.json"
    save_blueprint_v2(project, path)
    outcomes = []
    class Recording(CanonicalApplicationRunService):
        def execute(self, ticket, **kwargs):
            world = _TextBuffer()
            def observe(**kw):
                result = world.observe(**kw)
                result["scene_state"]["text"]["primary"] = result["scene_state"]["text"].pop("display")
                return result
            value = super().execute(ticket, services=replace(_services(world), scene_state_provider=observe), **kwargs)
            outcomes.append(value)
            return value
    owner = Recording(journal_path=tmp_path / "journal.json")
    monkeypatch.setattr(canonical, "_DEFAULT_APPLICATION_RUN_SERVICE", owner)
    window = shell.ModularShellWindow(project_path=str(path))
    window._confirm_close_document = lambda *_: True
    window._confirm_close_workspace_document = lambda *_: True
    try:
        window.project.name += " edited snapshot"
        window.active_document.dirty = True
        window.runtime_debug.run_requested.emit()
        _until(qt, lambda: outcomes and not window._runtime_worker_is_running())
        panel = window.runtime_debug.skill_review
        assert panel.outcome is outcomes[0] and panel.prepare.isEnabled(), panel.text.toPlainText()
        assert Path(outcomes[0].receipt.to_dict()["source_blueprint_path"]).is_file()
        assert not window.runtime_command_island.live_test_enabled()
        panel.prepare.click()
        assert panel.candidate, panel.text.toPlainText()
        assert "人工准备" in panel.text.toPlainText()
    finally:
        window.close(); window.deleteLater(); qt.processEvents(); owner.close_task_journal()


def test_actual_reviewed_asset_reaches_resident_selection_canonical_and_next_turn(tmp_path):
    """No approved-manifest fixture: original Review creates the isolated entry."""
    import json
    import time
    from automation_studio.learned_capability_registry import LearnedCapabilityRegistryRepository
    from automation_studio.reviewed_learned_capability_admission import ReviewedLearnedCapabilityAdmissionService
    from automation_studio.resident_player2_single_capture_handoff import ResidentSingleCapturePlayer2ActionHandoffService
    from automation_studio.resident_player2_live_execution import ResidentPlayer2LiveExecutionMaterializer
    from automation_studio.player1_physical_activity import Player1PhysicalActivityService
    from tests.test_s4_resident_proposal import owner as brain_owner, finish
    from tests.test_s4_grounded_action_preparation import WORKER
    from tests.test_s4_selected_skill_execution import approve
    from tests.test_v4_481_0_p2s8_supervised_broad_desktop_learned_skill import _ActivityBackend

    application, certification, source, _ = run_skill(tmp_path, live_boundary=True)
    library = LearnedBehaviorLibraryRepository(tmp_path / "library")
    review = ReviewedLearnedCapabilityAdmissionService(library_repository=library)
    export = load_blueprint_v2(source).project_capability_exports[0]
    candidate = review.propose_authored_candidate(blueprint_path=str(source),
        blueprint_sha256=certification.receipt.source_blueprint_sha256, run_ref=certification.run_id,
        proposer=export.metadata["proposer"], capability_id=export.capability_id,
        semantic_contract={k: export.metadata[k] for k in (*ui.SEMANTIC_FIELDS, "semantic_tags", "role_tags")},
        postcondition_verification={}, evidence_owner=application)
    review.approve_authored_candidate(candidate_id=candidate["candidate_id"],
        expected_candidate_hash=candidate["candidate_hash"], human_review_confirmed=True,
        review_ref="isolated-test-human-review", evidence_owner=application)
    registry = LearnedCapabilityRegistryRepository(library.root, library_repository=library)
    registry.synchronize()
    service, context = brain_owner(tmp_path, scenario="document")
    world = _TextBuffer()
    current = context.current
    def text_context(**kwargs):
        value = current(**kwargs)
        scene = value["sample"]["observation"]["scene_state"]
        scene["facts"] = {}
        scene["text"] = {"primary": {"value": world.value}}
        return value
    context.current = text_context
    def fresh():
        context.captured = time.monotonic()
        return {"ok": True, "scene_state": context.current()["sample"]["observation"]["scene_state"]}
    outcomes = []
    class Body:
        physical_hid_input_ownership = application.physical_hid_input_ownership
        def run(self, req, **kwargs):
            isolated = _services(world)
            def observe(**kw):
                value = isolated.scene_state_provider(**kw)
                text = value["scene_state"]["text"]
                if "display" in text: text["primary"] = text.pop("display")
                return value
            services = replace(kwargs["services"], scene_state_provider=observe,
                input_service=isolated.input_service, input_sleep_fn=isolated.input_sleep_fn)
            result = application.run(req, services=services, detailed_view_projection=True)
            outcomes.append(result)
            return result
    clock = [int(time.time() * 1000)]
    activity = Player1PhysicalActivityService(quiet_period_ms=1000, now_ms=lambda: clock[0], backend=_ActivityBackend())
    activity.start(); clock[0] += 1001
    live = ResidentPlayer2LiveExecutionMaterializer(session_permission=False,
        window_target_lease_provider=None, window_target_lease_validator=None)
    service._player2_action_handoff = ResidentSingleCapturePlayer2ActionHandoffService(
        registry, fresh, activity, live, application_run_owner=Body())
    worker = tmp_path / "recording-selection.py"
    worker.write_text(WORKER, encoding="utf8")
    config = tmp_path / "selection-registry.json"
    config.write_text(json.dumps({"schema": "brain_provider_registry_v0_1", "providers": [{
        "provider_id": "recording.brain", "model_id": "recording.s4", "network_scope": "NONE",
        "worker_argv": ["{python}", str(worker)],
        "settings": {"sleep_ms": 0, "family": "text_edit.delete_backward"}}]}), encoding="utf8")
    service._config = type(service._config)(provider_registry_path=str(config))
    service._ensure_provider_host()
    try:
        service.proposal(action="submit", provider_id="recording.brain", model_id="recording.s4",
            goal_summary="Delete the left character: manually prepared 1357|9; expected 1359",
            include_scene=True, prepare_action=True)
        selected = finish(service)
        assert selected["state"] == "ACCEPTED_UNEXECUTED", selected.get("reason")
        assert selected["action_preparation"]["registry_identity"]["capability_id"] == export.capability_id
        assert not outcomes and world.keys == []
        approve(service)  # Isolated explicit approval; no physical-input permission.
        result = finish(service)
        assert result["state"] == "ACTION_RESULT", result.get("reason")
        assert result["execution_result"]["effect_verdict"] == "VERIFIED", result
        assert len(outcomes) == 1 and world.keys == ["backspace"] and world.value == "1359"
        assert not outcomes[0].result.strategy_memory_commit_receipts
        service.proposal(action="continue", session_id=service.session_id, provider_id="recording.brain",
            model_id="recording.s4", prepare_action=True, include_scene=True)
        next_turn = finish(service)
        assert next_turn["session_id"] == selected["session_id"]
        assert any(f["kind"] == "RECENT_ACTION_RESULT" for f in next_turn["snapshot"]["selected"])
        assert len(outcomes) == 1 and library.load().state["revision"] == 1
    finally:
        service.close(); activity.close(); application.close_task_journal()
