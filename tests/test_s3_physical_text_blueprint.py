"""Shipped S3 configuration through Canonical/Qt, with isolated text/input I/O.

No physical input or model request. The existing product executor, causal
verifier, review owner and unique Runner produce every result and receipt.
"""
from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QSettings

from automation_studio.action_effect_verification import terminal_receipt_truth
from automation_studio.architecture_guard import guard_blueprint_file
from automation_studio.blueprint_runtime_product import RuntimeServiceBundle, compile_saved_blueprint_product
from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
from automation_studio.canonical_application_run_service import CanonicalApplicationRunRequest, CanonicalApplicationRunService
from automation_studio.existing_skill_iterative_edit import load_existing_saved_skill_for_brain_edit
from automation_studio.natural_language_goal_adapter import ConstrainedGoalModelProviderResult
from automation_studio.nodes import default_registry
from automation_studio.services.input_service import InputService
from tests.test_s1_strategy_memory_product_loop import isolated_product_data
from tests.test_s2_text_live_blueprints import _TextBuffer, _TextBackend
from tests.test_s3_workbench_repair import app, _until

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "examples/s3_physical_text_repair/delete_left.blueprint_v2.json"
REGRESSION_META = {"tiers": ("focused",), "area": "s3_physical_text_blueprint",
    "serial": True, "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True}


def _snapshot(path):
    project = load_blueprint_v2(path)
    return load_existing_saved_skill_for_brain_edit(path, default_registry(),
        allowed_authoring_ids=tuple(sorted({n.spec for n in project.nodes if not n.spec.startswith("resource.")})),
        allow_resource_bindings=True, max_resource_refs=9)


def _recording_source(tmp_path):
    project = load_blueprint_v2(SOURCE)
    project.settings.update(real_input=False, dry_run=True)
    for resource in project.resources:
        if resource.resource_type == "output_transport":
            resource.value.update(backend_id="dry_run", settings={})
    path = tmp_path / SOURCE.name
    save_blueprint_v2(project, path)
    return path


def _services(world):
    inputs = InputService()
    inputs.register_backend(_TextBackend(world))
    return RuntimeServiceBundle(scene_state_provider=world.observe,
        input_service=inputs, input_sleep_fn=lambda _: None)


def _owner(tmp_path):
    return CanonicalApplicationRunService(journal_path=tmp_path / "qt-journal.json",
        post_p_environment_provider=lambda *_: {"schema": "desktop_operator_environment_v0_1",
            "environment_identity": "recording:text", "windows": [], "bindings": [], "resources": []})


def _semantic(outcome):
    return outcome.result.goal_dispatch_results["dispatch_a"]["dispatch_receipt"]["payload"]["semantic_action_result"]


def _clean(outcome):
    receipt = outcome.receipt.to_dict()
    assert receipt["standard_compiler"] and receipt["unique_runner"] and not receipt["second_runner"]
    assert receipt["terminal_cleanup_receipt"]["cleanup_complete"]
    assert receipt["terminal_cleanup_receipt"]["terminal_input_release_confirmed"]
    assert not outcome.result.strategy_episode_receipts and not outcome.result.strategy_memory_commit_receipts


def test_shipped_configuration_is_saved_editable_bounded_and_roundtrips(tmp_path):
    before = SOURCE.read_bytes()
    snapshot = _snapshot(SOURCE)
    assert snapshot.project_uid and len(snapshot.candidate["nodes"]) == 9
    assert len(snapshot.candidate["connections"]) == 31
    assert len(snapshot.candidate["resource_refs"]) == 9
    assert not guard_blueprint_file(SOURCE).issues
    compiled = compile_saved_blueprint_product(SOURCE)
    assert compiled.plan.meta["product_path"] == "saved_blueprint_v2_to_runtime_plan_to_unique_runner"
    project = load_blueprint_v2(SOURCE)
    policy = next(r.value for r in project.resources if r.resource_type == "input_execution_policy")
    observer = next(r.value for r in project.resources if r.resource_type == "observer_profile")
    assert policy["max_dispatches"] == 1
    assert observer["state_ttl_ms"] == observer["frame_max_age_ms"] == 1200
    assert not project.watchers and not project.subblueprints
    target = tmp_path / "roundtrip.blueprint_v2.json"
    save_blueprint_v2(project, target)
    assert _snapshot(target).project_uid == snapshot.project_uid
    assert compile_saved_blueprint_product(target).plan.entry_node == compiled.plan.entry_node
    assert SOURCE.read_bytes() == before


@pytest.mark.parametrize("case", ["wrong_action", "unknown_after", "initial_mismatch"])
def test_single_action_truth_without_physical_input(tmp_path, case):
    path = _recording_source(tmp_path)
    world = _TextBuffer(value="24680" if case == "initial_mismatch" else "13579",
        condition="unknown" if case == "unknown_after" else "normal")
    owner = _owner(tmp_path)
    try:
        outcome = owner.run(CanonicalApplicationRunRequest(path, skip_wait=True), services=_services(world))
        _clean(outcome)
        truth = terminal_receipt_truth(outcome.receipt.to_dict())
        assert not outcome.receipt.ok
        assert world.keys == ([] if case == "initial_mismatch" else ["delete"])
        if case == "wrong_action":
            effect = _semantic(outcome)
            assert world.value == "1357" and effect["input_ok"] and effect["input_clean"]
            assert effect["before_value"] == "13579" and effect["after_value"] == "1357"
            assert effect["causal_verification"]["admissible"]
            assert truth["effect_state"] == "REJECTED"
            assert outcome.result.data_outputs["goal_close_a"]["goal_record"]["state"] == "FAILED"
        else:
            assert truth["effect_state"] == "EFFECT_UNKNOWN"
            assert not truth["verified_learning_eligible"]
        (tmp_path / "recording-evidence.json").write_text(json.dumps({"level": "RECORDING_ONLY",
            "receipt": outcome.receipt.to_dict(), "keys": world.keys, "value": world.value,
            "dispatches": outcome.result.goal_dispatch_results}, ensure_ascii=False, indent=2), encoding="utf8")
    finally:
        owner.close_task_journal()


def _recording_patch(payload, seen):
    """Deterministic regression provider, never used by the shipped product."""
    seen.append(deepcopy(payload))
    node = next(n for n in payload["repair_context"]["current_candidate"]["nodes"]
        if n["authoring_id"] == "orchestrator.active_goal_dispatch")
    bindings = deepcopy(node["params"]["executor_bindings"])
    bindings[0]["payload_defaults"]["semantic_action"] = "delete_backward"
    patch = {"schema": payload["response_schema"]["schema_id"],
        "projection_revision": payload["response_schema"]["projection_revision_exact"],
        "document_revision": payload["response_schema"]["document_revision_exact"],
        "edits": [{"op": "SET_PARAM", "object_ref": {"existing_ref": node["existing_ref"]},
            "parameter": "executor_bindings", "value": bindings}]}
    return ConstrainedGoalModelProviderResult(ok=True, provider_id=payload["provider_id"],
        model_id=payload["model_id"], request_id=payload["request_id"], candidate=patch,
        candidate_count=1, finish_reason="schema_complete", schema_constrained=True,
        direct_execution=False, side_effect_performed=False)


def test_normal_workbench_rejected_review_candidate_open_and_revalidate(app, tmp_path, monkeypatch):
    import automation_studio.canonical_application_run_service as canonical
    import automation_studio.ui_qt.main_window as qt
    monkeypatch.setenv("AUTOMATION_STUDIO_RUN_OUTPUT_DIR", str(tmp_path / "ui-runs"))
    monkeypatch.setenv("AUTOMATION_STUDIO_RESIDENT_STATE_DIR", str(tmp_path / "resident"))
    QSettings.setDefaultFormat(QSettings.IniFormat)
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(tmp_path / "settings"))
    monkeypatch.setattr(qt.ModularShellWindow, "_setup_global_runtime_hotkeys", lambda self: None)
    worlds, outcomes = [], []
    class RecordingApplication(CanonicalApplicationRunService):
        def execute(self, ticket, **kwargs):
            world = _TextBuffer()
            worlds.append(world)
            outcome = super().execute(ticket, services=_services(world), **kwargs)
            outcomes.append(outcome)
            return outcome
    owner = RecordingApplication(journal_path=tmp_path / "resident/qt_run_journal.json",
        post_p_environment_provider=lambda *_: {"schema": "desktop_operator_environment_v0_1",
            "environment_identity": "recording:text", "windows": [], "bindings": [], "resources": []})
    monkeypatch.setattr(canonical, "_DEFAULT_APPLICATION_RUN_SERVICE", owner)
    path = _recording_source(tmp_path)
    original = path.read_bytes()
    window = qt.ModularShellWindow(project_path=str(path))
    window._confirm_close_document = lambda *_: True
    window._confirm_close_workspace_document = lambda *_: True
    panel = window.runtime_debug.failure_repair
    seen = []
    panel.host = SimpleNamespace(resolve=lambda *_: lambda payload: _recording_patch(payload, seen),
        diagnostics=lambda: {"registered_identities": [{"provider_id": "recording.constrained", "model_id": "recording"}]})
    panel._refresh_providers()
    try:
        window.runtime_debug.run_requested.emit()
        _until(app, lambda: len(outcomes) == 1 and not window._runtime_worker_is_running())
        assert terminal_receipt_truth(outcomes[0].receipt.to_dict())["effect_state"] == "REJECTED"
        assert panel.snapshot and panel.propose.isEnabled(), panel.text.toPlainText()
        assert "REJECTED" in panel.text.toPlainText()
        panel.propose.click()
        _until(app, lambda: panel.thread is None)
        assert panel.artifact and panel.review["decision"] == "PENDING", panel.text.toPlainText()
        candidate = Path(panel.artifact.blueprint_path)
        assert candidate != path and path.read_bytes() == original
        revised = load_blueprint_v2(candidate)
        old = load_blueprint_v2(path)
        assert [r.to_dict() for r in revised.resources] == [r.to_dict() for r in old.resources]
        before = next(n for n in old.nodes if n.id == "dispatch_a").params["executor_bindings"][0]["payload_defaults"]
        after = next(n for n in revised.nodes if n.id == "dispatch_a").params["executor_bindings"][0]["payload_defaults"]
        assert before["verification"] == after["verification"]
        assert before["semantic_action"] == "delete_forward" and after["semantic_action"] == "delete_backward"
        for node, revised_node in zip(old.nodes, revised.nodes):
            expected_params = deepcopy(node.params)
            if node.id == "dispatch_a":
                expected_params["executor_bindings"][0]["payload_defaults"]["semantic_action"] = "delete_backward"
            assert revised_node.params == expected_params
        assert revised.settings == old.settings and revised.edges == old.edges
        # Workers are launched as scripts with provider_workers on sys.path.
        monkeypatch.syspath_prepend(str(ROOT / "provider_workers"))
        from deepseek_goal_model_worker import _check_cloud_values
        for field in ("goal", "authoring_projection", "repair_context"):
            _check_cloud_values(seen[0][field])
        panel.accept.click()
        assert panel.review["decision"] == "APPROVED" and panel.review["permission"] == "DRY_RUN_TEST_ONLY"
        panel.test.click()
        _until(app, lambda: len(outcomes) == 2 and not window._runtime_worker_is_running())
        assert outcomes[1].receipt.ok and terminal_receipt_truth(outcomes[1].receipt.to_dict())["effect_state"] == "VERIFIED"
        assert worlds[0].keys == ["delete"] and worlds[1].keys == ["backspace"]
        assert worlds[1].value == "1359" and "新旧结果" in panel.text.toPlainText()
        assert outcomes[0].run_id != outcomes[1].run_id
        for outcome in outcomes:
            _clean(outcome)
            assert outcome.receipt.to_dict()["execution_settings"]["real_input"] is False
        assert window.load_project(candidate, quiet=True) is not None
        assert Path(window.active_document.project_path) == candidate
        assert not window.runtime_command_island.live_test_enabled()
        assert not owner.active_run_ids()
        (tmp_path / "workbench-evidence.json").write_text(json.dumps({"level": "OFFSCREEN_QT_RECORDING_ONLY",
            "original": outcomes[0].receipt.to_dict(), "candidate": outcomes[1].receipt.to_dict(),
            "artifact": panel.artifact.to_dict(), "review": panel.review,
            "requests": seen, "comparison_text": panel.text.toPlainText()}, ensure_ascii=False, indent=2), encoding="utf8")
        assert path.read_bytes() == original
        # Also open the unmodified live artifact in the ordinary editor without
        # executing it. Recording transport changes exist only in tmp_path.
        assert window.load_project(SOURCE, quiet=True) is not None
        assert window.active_document.project_path == SOURCE
        assert not window.runtime_command_island.live_test_enabled()
    finally:
        window.close()
        owner.close_task_journal()
        app.processEvents()
