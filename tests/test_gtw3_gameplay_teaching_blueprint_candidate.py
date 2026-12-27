"""Real Store/draft materializer/Validator/Compiler, no action execution."""
from dataclasses import replace
from pathlib import Path
import json

import pytest
from PySide6.QtWidgets import QFileDialog

from automation_studio.blueprint_v2 import BlueprintV2Project, BlueprintV2Node, load_blueprint_v2, save_blueprint_v2
from automation_studio.blueprint_v2.models import BlueprintV2Resource
from automation_studio.canonical_authoring_contract import validate_blueprint_authoring_document, compile_blueprint_authoring_preview
from automation_studio.game_control_profile import GameControlProfile, ControlBinding
from automation_studio.gameplay_teaching_blueprint_candidate import (
    GameplayTeachingBlueprintCandidate, TeachingCandidateBindings, resource_choices, KEY,
)
from automation_studio.gameplay_strategy_teaching import make_teaching_record
from automation_studio.nodes.builtin import default_registry
from automation_studio.replay_review_workbench import ReplayReviewSession
from automation_studio.ui_qt.replay_review_workbench import ProjectReplayReviewWidget
from tests.test_gtw1_gameplay_replay_timeline import _recorded_project, qapp
from tests.test_vf2_authorized_video_recording import encoded, publish

REGRESSION_META = {"tiers": ("focused",), "area": "gameplay_authoring", "serial": True,
    "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True}


def resource_seed(path, family=0):
    trigger, result = (("facts.cue", "facts.safe"), ("ui.notice", "ui.accepted"))[family]
    action, key = (("dodge", "k"), ("interact", "enter"))[family]
    profile = GameControlProfile("control", (ControlBinding(action, "keyboard", key,
        action_mode="press", release_policy="after_press"),))
    resources = [BlueprintV2Resource("transport", "capture_transport", value={"schema": "capture_transport_resource_v0_1",
        "transport_id": "transport", "provider_id": "wgc_window", "enabled": True, "allow_real_capture": True, "fallback_policy": "none"}),
        BlueprintV2Resource("capture", "capture_source", value={
        "schema": "capture_source_resource_v0_1", "source_id": "capture", "source_kind": "window_client",
        "target_role": "primary", "coordinate_space": "window_client", "roi": {"x": 0, "y": 0, "width": 1, "height": 1}}),
        BlueprintV2Resource("observer", "observer_profile", value={"schema_version": "unified_perception_profile_v0_2",
            "profile_id": "observer", "source_id": "capture", "coordinate_space": "window_client", "observers": [
                {"observer_id": name, "observer_type": "rgb_color_region", "params": {"target_rgb": color, "min_pixels": 3},
                 "output": {"kind": "presence_flag", "scene_path": scene_path}}
                for name, color, scene_path in (("cue", [10, 30, 50], trigger), ("result", [70, 90, 110], result))]}),
        BlueprintV2Resource("control", "game_control_profile", value=profile.to_dict())]
    seed = BlueprintV2Project("Explicit resource configuration", "start", resources=resources,
        nodes=[BlueprintV2Node("start", "core.start"), *[BlueprintV2Node("res_" + r.id,
            "resource." + r.resource_type, params={"resource_id": r.id}) for r in resources]])
    save_blueprint_v2(seed, path)
    return trigger, result, action, key


def saved_teaching(root, *, sequence=0):
    replay = ReplayReviewSession(root)
    seq = replay.capture_sequences()[sequence]
    records = []
    for kind, position in zip(("observation", "danger_action", "result_verification"), (0, 1, 2)):
        replay.seek_index(seq.frame_indices[position])
        record = make_teaching_record(replay.project, sequence_id=seq.sequence_id,
            start_frame_id=replay.current_frame_id, end_frame_id=replay.current_frame_id,
            kind=kind, description="Independent teaching " + kind,
            suggestion="unbound natural language; never a physical key", review_status="human_reviewed")
        replay.save_gameplay_teaching(record, expected_revision=replay.project.revision,
            expected_project_hash=replay.project.project_hash)
        records.append(record)
    return replay, seq, records


@pytest.fixture(params=[0, 1])
def scenario(tmp_path, request):
    family = request.param
    fixture = _recorded_project(tmp_path)
    replay, seq, records = saved_teaching(fixture["store"].root, sequence=family)
    seed_path = tmp_path / "resources.blueprint_v2.json"
    trigger, result, action, key = resource_seed(seed_path, family)
    candidate = GameplayTeachingBlueprintCandidate(replay.store.root, replay.project.project_id, seq.sequence_id)
    candidate.select_resources(seed_path)
    bindings = TeachingCandidateBindings(*(r.record_id for r in records), trigger_path=trigger,
        verification_path=result, semantic_action=action, timing="immediate", targetless_confirmed=True,
        human_confirmed=True)
    return candidate, bindings, replay, records, tmp_path / "candidate.blueprint_v2.json", key


def test_two_sources_real_materialization_save_reopen_and_standard_compile(scenario):
    candidate, bindings, replay, records, target, key = scenario
    dataset_before = replay.store.path.read_bytes()
    for item in candidate.evidence["records"]:
        frame = next(f for f in replay.project.frames if f.frame_id == item["record"]["start_frame_id"])
        assert item["source_start_frame"] == frame.to_dict()
        assert item["source_end_frame"] == frame.to_dict()
        assert item["video_start_capture"] is None
    assert candidate.build(bindings, target_path=target) == "COMPILE_OK", candidate.gaps
    assert candidate.compile_result is not None
    candidate.save(target)
    project = load_blueprint_v2(target)
    assert validate_blueprint_authoring_document(project, default_registry(), source_path=target).ok
    plan = compile_blueprint_authoring_preview(project, default_registry(), source_path=target)
    assert any(n.op == "controller_task" for n in plan.nodes)
    action = next(n for n in project.nodes if n.id == "gtw_action")
    assert action.params["semantic_action"] == bindings.semantic_action and action.params["max_attempts"] == 1
    assert action.params["retry_policy"] == "single_attempt" and action.params["required_newer_scene"] is True
    assert not any("key" in n.params for n in project.nodes)
    assert next(r for r in project.resources if r.id == "control").value["bindings"][0]["binding"] == key
    assert replay.store.path.read_bytes() == dataset_before
    reopened = GameplayTeachingBlueprintCandidate.open(target)
    assert reopened.state == "COMPILE_OK" and reopened.evidence == candidate.evidence
    reopened.build(replace(bindings, timing="wait_reobserve", wait_ms=150), target_path=target)
    reopened.save(target)
    assert GameplayTeachingBlueprintCandidate.open(target).state == "COMPILE_OK"
    assert next(n for n in load_blueprint_v2(target).nodes if n.id == "gtw_wait").params["seconds"] == .15
    assert project.meta[KEY]["live_verification"] == "PENDING"
    replay.close()


@pytest.mark.parametrize("field,value", [("trigger_path", "facts.invented"), ("semantic_action", "jump"),
    ("verification_path", "measurements.invented.value"), ("human_confirmed", False),
    ("targetless_confirmed", False), ("timing", ""), ("result_record", "foreign-record")])
def test_missing_contract_never_compiles_executable_candidate(scenario, field, value):
    candidate, bindings, replay, records, target, _ = scenario
    assert candidate.build(replace(bindings, **{field: value}), target_path=target) == "BINDINGS_MISSING"
    assert candidate.compile_result is None and candidate.gaps
    candidate.save(target)
    reopened = GameplayTeachingBlueprintCandidate.open(target)
    assert reopened.state == "BINDINGS_MISSING"
    assert all(n.spec != "controller.bounded_verified_action_task" for n in reopened.project.nodes)
    assert any(n.spec == "core.fail" for n in reopened.project.nodes)
    replay.close()


def test_no_resources_semantics_remain_unresolved_and_saved(scenario):
    candidate, bindings, replay, records, target, _ = scenario
    fresh = GameplayTeachingBlueprintCandidate(replay.store.root, replay.project.project_id, candidate.evidence["sequence_id"])
    assert fresh.state == "EVIDENCE_VALID"
    assert fresh.build(TeachingCandidateBindings(), target_path=target) == "BINDINGS_MISSING"
    assert any("识别" in gap for gap in fresh.gaps)
    fresh.save(target)
    assert GameplayTeachingBlueprintCandidate.open(target).state == "BINDINGS_MISSING"
    replay.close()


@pytest.mark.parametrize("drift", ["teaching", "pixels", "resource", "graph", "binding"])
def test_drift_revokes_compile_and_prevents_silent_save(scenario, drift):
    candidate, bindings, replay, records, target, _ = scenario
    assert candidate.build(bindings, target_path=target) == "COMPILE_OK", candidate.gaps
    candidate.save(target)
    before = target.read_bytes()
    if drift == "teaching":
        replay.save_gameplay_teaching(replace(records[0], description="changed human explanation"),
            expected_revision=replay.project.revision, expected_project_hash=replay.project.project_hash, expected_record_revision=1)
    if drift == "pixels":
        frame = replay.project.frames[0]
        path = replay.store.root / frame.relative_path
        path.write_bytes(path.read_bytes() + b"modified")
    if drift == "resource":
        seed = load_blueprint_v2(candidate.seed_path); seed.resources[-1].value["display_name"] = "revision drift"
        save_blueprint_v2(seed, candidate.seed_path)
    if drift == "graph": candidate.project.nodes[-1].params["reason"] = "unreviewed graph change"
    if drift == "binding": candidate.bindings = replace(bindings, press_ms=150)
    assert candidate.compile(source_path=target) == "STALE"
    assert candidate.compile_result is None
    with pytest.raises(Exception): candidate.save(target)
    assert target.read_bytes() == before
    replay.close()


def test_invalid_params_real_compiler_diagnostics_not_fake_success(scenario):
    candidate, bindings, replay, records, target, _ = scenario
    assert candidate.build(replace(bindings, trigger_operator="invalid"), target_path=target) == "COMPILE_FAILED"
    assert candidate.compile_result is None and any("param" in gap.lower() for gap in candidate.gaps)
    assert not target.exists()
    replay.close()


@pytest.mark.parametrize("defect", ["unreviewed", "order"])
def test_saved_review_and_cross_frame_order_are_not_inferred(scenario, defect):
    candidate, bindings, replay, records, target, _ = scenario
    changed = replace(records[0], review_status="draft") if defect == "unreviewed" else replace(records[0],
        start_frame_id=records[-1].start_frame_id, end_frame_id=records[-1].end_frame_id)
    replay.save_gameplay_teaching(changed, expected_revision=replay.project.revision,
        expected_project_hash=replay.project.project_hash, expected_record_revision=1)
    candidate = GameplayTeachingBlueprintCandidate(replay.store.root, replay.project.project_id, candidate.evidence["sequence_id"])
    candidate.select_resources(target.parent / "resources.blueprint_v2.json")
    assert candidate.build(bindings, target_path=target) == "BINDINGS_MISSING"
    assert any(("复核" if defect == "unreviewed" else "顺序") in gap for gap in candidate.gaps)
    assert candidate.compile_result is None
    replay.close()


def test_save_failure_collision_and_foreign_editor_never_overwrite(scenario, monkeypatch):
    candidate, bindings, replay, records, target, _ = scenario
    assert candidate.build(bindings, target_path=target) == "COMPILE_OK", candidate.gaps
    target.write_bytes(b"user-private-file")
    with pytest.raises(ValueError, match="已存在"): candidate.save(target)
    assert target.read_bytes() == b"user-private-file"
    target.unlink()
    import automation_studio.gameplay_teaching_blueprint_candidate as module
    original = module.save_blueprint_v2
    monkeypatch.setattr(module, "save_blueprint_v2", lambda *_: (_ for _ in ()).throw(OSError("disk failure")))
    with pytest.raises(OSError, match="disk failure"): candidate.save(target)
    assert not target.exists() and not list(target.parent.glob(".gtw3-save-*"))
    monkeypatch.setattr(module, "save_blueprint_v2", original)
    candidate.save(target)
    before = load_blueprint_v2(target); before.name = "changed externally"; save_blueprint_v2(before, target)
    changed = target.read_bytes()
    with pytest.raises(ValueError, match="其他编辑器"): candidate.save(target)
    assert target.read_bytes() == changed
    replay.close()


def test_existing_dependency_owner_rejects_artifact_hash_drift(scenario):
    from hashlib import sha256
    candidate, bindings, replay, records, target, _ = scenario
    artifact = target.parent / "declared-dependency.bin"
    artifact.write_bytes(b"non-executable dependency contract fixture")
    seed = load_blueprint_v2(candidate.seed_path)
    seed.resources.append(BlueprintV2Resource("unused_model_dependency", "model_resource", value={
        "schema": "model_resource_metadata_v0_1", "model_resource_id": "dependency", "model_role": "detector",
        "scope": {}, "approval_status": "approved", "approval_source": "manual", "resource_revision": "rev1",
        "compatible_observer_types": ["yolo"], "artifact_descriptor": {"path": artifact.name,
            "sha256": sha256(artifact.read_bytes()).hexdigest()}}))
    save_blueprint_v2(seed, candidate.seed_path)
    candidate.select_resources(candidate.seed_path)
    assert candidate.seed_identity["dependency_count"] == 1
    artifact.write_bytes(b"drift")
    with pytest.raises(Exception, match="HASH_MISMATCH"): candidate.revalidate()
    assert candidate.state == "STALE" and candidate.compile_result is None
    replay.close()


def test_video_pts_and_teaching_identity_survive_candidate(encoded, tmp_path):
    store, _ = publish(encoded, tmp_path / "video-dataset")
    replay, sequence, records = saved_teaching(store.root)
    candidate = GameplayTeachingBlueprintCandidate(store.root, replay.project.project_id, sequence.sequence_id)
    assert [r["start_pts_us"] for r in candidate.evidence["records"]] == [0, 39000, 111000]
    assert [r["start_index"] for r in candidate.evidence["records"]] == [0, 1, 2]
    assert [r["video_start_capture"][2] for r in candidate.evidence["records"]] == ["frame.0", "frame.1", "frame.2"]
    assert [r["video_start_capture"][3] for r in candidate.evidence["records"]] == [1, 2, 3]
    assert all(r["video_start_capture"] == r["video_end_capture"] for r in candidate.evidence["records"])
    assert all(r["source_start_frame"]["source_kind"] == "recorded_video" for r in candidate.evidence["records"])
    assert candidate.evidence["video_source"] == encoded[3]["source"]
    seed = tmp_path / "resources.json"; trigger, result, action, _ = resource_seed(seed)
    candidate.select_resources(seed)
    bindings = TeachingCandidateBindings(*(r.record_id for r in records), trigger_path=trigger,
        verification_path=result, semantic_action=action, timing="immediate", targetless_confirmed=True, human_confirmed=True)
    target = tmp_path / "video-candidate.json"
    assert candidate.build(bindings, target_path=target) == "COMPILE_OK", candidate.gaps
    candidate.save(target)
    assert GameplayTeachingBlueprintCandidate.open(target).evidence == candidate.evidence
    video = next(iter(store.load().extras["gameplay_video_recordings"]))
    path = store.root / video["index_path"]; path.write_bytes(path.read_bytes() + b" ")
    assert candidate.compile(source_path=target) == "STALE"
    replay.close()


def test_ui_existing_replay_unsaved_text_fenced_and_human_review_to_saved_blueprint(scenario, qapp, monkeypatch):
    candidate, bindings, replay, records, target, _ = scenario
    panel = ProjectReplayReviewWidget(lambda: None)
    panel.set_active(True); panel.open_saved_sequence(replay.store.root, candidate.evidence["sequence_id"])
    editor = panel.teaching_editor.candidate_editor
    panel.teaching_editor._dirty = True
    editor.create_from_saved()
    assert editor.candidate is None and "未保存" in editor.status.text()
    panel.teaching_editor._dirty = False
    editor.create_from_saved()
    assert editor.candidate is not None and editor.candidate.state == "EVIDENCE_VALID"
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(candidate.seed_path), ""))
    editor.select_resources()
    for combo, record in zip(editor.record_boxes, records): combo.setCurrentIndex(combo.findData(record.record_id))
    for combo, value in ((editor.trigger, bindings.trigger_path), (editor.result, bindings.verification_path),
            (editor.action, bindings.semantic_action), (editor.timing, bindings.timing)):
        combo.setCurrentIndex(combo.findData(value))
    editor.confirm.setChecked(True); editor.targetless.setChecked(True)
    editor.build_candidate()
    assert editor.candidate.state == "COMPILE_OK", editor.candidate.gaps
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: (str(target), ""))
    editor.save_candidate()
    assert GameplayTeachingBlueprintCandidate.open(target).state == "COMPILE_OK"
    editor.press_ms.setValue(100)
    assert editor.candidate.compile_result is None and not editor.save_button.isEnabled()
    editor.build_candidate(); editor.save_candidate()
    assert GameplayTeachingBlueprintCandidate.open(target).bindings.press_ms == 100
    panel.set_active(False)
    assert editor.candidate is None
    replay.close(); panel.close()


def test_architecture_authoring_never_executes_captures_or_promotes():
    import ast
    root = Path(__file__).resolve().parents[1]
    for name in ("gameplay_teaching_blueprint_candidate", "ui_qt/gameplay_teaching_candidate"):
        tree = ast.parse((root / "automation_studio" / (name + ".py")).read_text(encoding="utf-8"))
        imports = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        assert not imports.intersection({"automation_studio.runtime_plan.runner", "automation_studio.canonical_product_run_service",
            "automation_studio.input_ownership", "automation_studio.learned_capability_registry", "automation_studio.strategy_memory"})
        assert not any(isinstance(n, ast.Attribute) and n.attr in {"capture_frame", "run_canonical_product", "execute", "dispatch_input"} for n in ast.walk(tree))


def test_authoring_standard_path_cannot_cross_execution_owner(scenario, monkeypatch):
    candidate, bindings, replay, records, target, _ = scenario
    from automation_studio.canonical_application_run_service import CanonicalApplicationRunService
    import automation_studio.runtime_plan.runner as runner
    import automation_studio.canonical_product_run_service as product
    deny = lambda *_args, **_kwargs: pytest.fail("GTW3 authoring crossed execution/input boundary")
    monkeypatch.setattr(CanonicalApplicationRunService, "reserve", deny)
    monkeypatch.setattr(runner, "run_minimal_runtime_plan", deny)
    monkeypatch.setattr(product, "run_canonical_product", deny)
    assert candidate.build(bindings, target_path=target) == "COMPILE_OK", candidate.gaps
    candidate.save(target)
    assert GameplayTeachingBlueprintCandidate.open(target).state == "COMPILE_OK"
    assert not candidate.project.project_capability_exports
    assert "learned_capability" not in candidate.project.meta
    replay.close()
