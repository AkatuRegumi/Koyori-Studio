"""P0-02 handoff feasibility evidence, not real Windows/model/input acceptance.

Use the existing formal owners and saved/compiled observation source. Only the
WGC SDK, YOLO and native I/O boundaries are doubles. Counterfactual copies below
are never published as SceneState or submitted for execution/learning.
"""
from copy import deepcopy
import json
import os
from pathlib import Path
import time
from types import SimpleNamespace

import pytest

from test_game_observation_g03 import target_product, saved_recognition, _admit, _preview, _invoke
from test_game_observation_g02 import _SequenceYOLO, _author, _runtime, _scene
from test_layer6n_target_bound_semantic_action_verification import _Profile, _InputSink
from automation_studio.runtime_plan.run_control import RunControl
from automation_studio.resident_environment_context import OBSERVATION_DEFERRED_ACTIVE_TASK
from automation_studio.semantic_action_executor import SemanticActionExecutor
from automation_studio.scene_state_postcondition_verification import read_postcondition_value
from automation_studio.target_bound_semantics import rebind_temporal_target, target_lineage_compatible
from automation_studio.verified_gameplay_skill_binding import VerifiedGameplaySkillBindingService
from automation_studio.vision_model_deployment_admission_product import submit_vision_model_admissions


def _scene_facts(observed):
    scene = observed.scene_state
    manifest = scene["perception"]["frame_manifest"]
    return {"observation_session_id": observed.observation_session_id,
        "frame_id": scene["frame_id"], "observed_at_ms": scene["observed_at_ms"],
        "expires_at_ms": scene["expires_at_ms"],
        "capture": {k: manifest.get(k) for k in ("materialization_id", "backend_id", "source_generation",
            "backend_generation", "device_generation", "window_generation", "coordinate_space", "captured_at_monotonic")},
        "model_bindings": scene["temporal_scene"]["source_identity"]["model_bindings"],
        "entities": [{k: e.get(k) for k in ("track_id", "entity_id", "role", "visible", "position",
            "first_seen_frame_id", "first_seen_ms", "last_seen_frame_id", "continuity")}
            for e in scene["entities"]]}


def _authority(p):
    env = p.env.snapshot().to_dict()
    visual = p.coordinator.snapshot()
    target = p.authority.snapshot().to_dict()
    lease = target.get("runtime_lease") or {}
    return {"at_monotonic": time.monotonic(), "effective_mode": env["effective_mode"],
        "session_present": p.env._session is not None,
        "window_target": {k: target.get(k) for k in ("status", "active_profile_id", "binding_generation", "window_generation")},
        "window_lease": {k: lease.get(k) for k in ("lease_id", "runtime_hwnd", "runtime_pid")},
        "active_run_id": visual["active_run_id"],
        "resident_writer_present": visual["resident_writer_present"],
        "active_run_writer_present": visual["active_run_writer_present"],
        "resident_projection_allowed": visual["resident_projection_allowed"]}


def _save_trace(name, trace, record_property):
    record_property("handoff_trace", json.dumps(trace, sort_keys=True))
    directory = os.environ.get("KOYORI_HANDOFF_AUDIT_DIRECTORY")
    if directory:
        (Path(directory) / (name + ".json")).write_text(json.dumps(trace, indent=2), encoding="utf-8")


@pytest.mark.parametrize("changed_target", ["selected", "other"])
def test_prepared_run_handoff_records_both_instances_and_exclusive_authority(
        target_product, changed_target, record_property):
    p = target_product
    _admit(p)  # Original scene-scoped qualification, never relabelled instance proof.
    _SequenceYOLO.frames = [[30, 150]]
    assert p.host.observe_environment_fresh_once().ok
    preview = _preview(p)
    assert preview["ready"] and len(preview["targets"]) == 2
    observations = []
    original_observe = p.host.observe_environment_fresh_once
    original_handoff = p.host.enter_active_task_observation_handoff
    trace = {"scenario": p.scenario, "changed_target": changed_target, "boundaries": []}

    def observe():
        value = original_observe()
        if value.ok:
            observations.append(value)
        return value

    def handoff(run_id=""):
        trace["boundaries"].append({"stage": "before_handoff", **_authority(p)})
        old_runtime = p.env._session
        result = original_handoff(run_id)
        state = _authority(p)
        assert state["effective_mode"] == "ACTIVE_TASK" and not state["session_present"]
        assert old_runtime.closed
        assert state["active_run_writer_present"] and not state["resident_writer_present"]
        assert state["active_run_id"] == run_id
        trace["boundaries"].append({"stage": "after_handoff", **state})
        return result

    p.host.observe_environment_fresh_once = observe
    p.host.enter_active_task_observation_handoff = handoff

    def at_issue():
        state = _authority(p)
        assert not state["session_present"] and state["effective_mode"] == "ACTIVE_TASK"
        # Existing Owner must refuse even a direct fresh-observe request here.
        denied = p.host.observe_environment_fresh_once()
        assert not denied.ok and denied.reason == OBSERVATION_DEFERRED_ACTIVE_TASK
        trace["boundaries"].append({"stage": "pre_issue", "observation_refusal": denied.reason, **state})

    p.behavior["before_issue"] = at_issue
    p.behavior["after_issue"] = lambda: setattr(_SequenceYOLO, "frames",
        [[50, 150]] if changed_target == "selected" else [[30, 170]])
    result = _invoke(p, preview)
    assert result["executed"] and p.calls == ["key_press"], result
    assert result["input_cleanup"]["body_clean"]
    assert len(observations) == 2
    before, after = observations
    trace.update(run_id=result["run_id"], before=_scene_facts(before), post=_scene_facts(after),
        cleanup=result["input_cleanup"], runner_started=result["run"]["receipt"]["runner_started"],
        run_started_monotonic=result["run"]["receipt"]["run_started_monotonic"],
        selected_instance_effect=result["selected_instance_effect"])
    trace["dispatch_lifecycle"] = deepcopy(p.behavior["request"].metadata.get("output_dispatch_lifecycle", {}))
    trace["release"] = {"confirmed": result["input_cleanup"]["body_clean"],
        "physical_key_up_monotonic": None}  # Not recorded by the isolated native boundary.
    assert trace["before"]["capture"]["materialization_id"] != trace["post"]["capture"]["materialization_id"]
    assert before.observation_session_id != after.observation_session_id
    assert trace["before"]["model_bindings"] == trace["post"]["model_bindings"]
    assert len(trace["post"]["entities"]) == 2 and all(e["visible"] for e in trace["post"]["entities"])
    binding = result["target"]
    assert not target_lineage_compatible(after.scene_state, binding)
    with pytest.raises(ValueError, match="TARGET_TEMPORAL_PROVENANCE_REQUIRED"):
        rebind_temporal_target(after.scene_state, binding)
    # Merely restoring an old Track string cannot repair the independent source contract.
    forged_copy = deepcopy(after.scene_state)
    for rows in (forged_copy["entities"], forged_copy["temporal_scene"]["current_entities"]):
        rows[0]["track_id"] = binding["track_id"]
    assert not target_lineage_compatible(forged_copy, binding)
    with pytest.raises(ValueError): rebind_temporal_target(forged_copy, binding)
    trace["boundaries"].append({"stage": "terminal_reentry", **_authority(p)})
    assert not trace["boundaries"][-1]["active_run_writer_present"]
    assert trace["boundaries"][-1]["resident_projection_allowed"]
    assert result["selected_instance_effect"]["state"] == "UNKNOWN"
    _save_trace(p.scenario + "-" + changed_target, trace, record_property)


def test_on_demand_rematerializes_even_without_an_action(target_product, record_property):
    p = target_product
    _SequenceYOLO.frames = [[30, 150]]
    p.env.configure(mode="ON_DEMAND", source_blueprint_path=p.source)
    before = p.host.observe_environment_fresh_once()
    chosen = min(before.scene_state["entities"], key=lambda e: e["position"]["x"])
    binding = p.service._target_binding(before.scene_state, chosen)
    after = p.host.observe_environment_fresh_once()
    assert before.ok and after.ok and p.calls == []
    assert p.env._session is None
    assert before.observation_session_id != after.observation_session_id
    assert sorted(e["entity_id"] for e in before.scene_state["entities"]) == sorted(
        e["entity_id"] for e in after.scene_state["entities"])
    assert before.scene_state["temporal_scene"]["source_identity"]["model_bindings"] == after.scene_state["temporal_scene"]["source_identity"]["model_bindings"]
    assert not target_lineage_compatible(after.scene_state, binding)
    with pytest.raises(ValueError): rebind_temporal_target(after.scene_state, binding)
    _save_trace(p.scenario + "-on-demand", {"before": _scene_facts(before), "post": _scene_facts(after)}, record_property)


def test_runner_semantic_consumer_cannot_silently_rebind_frame_scoped_entity_id(
        saved_recognition, tmp_path, monkeypatch):
    # A component feasibility probe, not a G03 approval or whole Runner proof.
    # The ordinary canonical Runner already injects this exact executor/provider.
    _, _, source, _ = saved_recognition
    derived = Path(_author(source)["blueprint_path"])
    submit_vision_model_admissions(derived, human_confirmed=True)
    runtime, coordinator, _, _ = _runtime(derived, tmp_path, monkeypatch, [[30, 150], [50, 150]])
    try:
        before = _scene(runtime)
        selected = min(before["entities"], key=lambda e: e["position"]["x"])
        binding = VerifiedGameplaySkillBindingService._target_binding(before, selected)
        post = {}
        def provider(*, phase, **kw):
            if phase == "before_action": return before
            post.update(_scene(runtime))
            return post
        sink = _InputSink()
        executor = SemanticActionExecutor(profile=_Profile(), input_sink=sink, scene_state_provider=provider)
        receipt = executor(envelope={"dispatch_id": "dispatch:handoff-decision", "goal_id": "goal:audit",
            "intent_id": "intent:audit", "binding_id": "binding:audit", "executor_ref": "executor.semantic_action",
            "executor_kind": "atomic_executor", "task_type": "action", "payload": {"semantic_action": "attack",
                "verification": {"scope": "bound_target", "path": "position.x", "operator": "gt_before"},
                "bound_target": binding, "max_verify_attempts": 1, "press_ms": 1}},
            node=SimpleNamespace(id="audit"), plan=SimpleNamespace(), run_control=RunControl(run_id="run:audit"))
        result = receipt.payload["semantic_action_result"]
        assert sink.receipts and result["input_clean"]
        assert not result["verification_ok"] and result["causal_verification"]["outcome"] == "UNKNOWN"
        assert result["diagnostics"]["after_target_lineage_compatible"]
        assert not result["diagnostics"]["after_target_present"]
        # In the SAME formal runtime, the existing explicit accepted-evidence
        # rebinder can prove continuity. SemanticAction does not call it today.
        found, actual, rebound = read_postcondition_value(post,
            {"scope": "bound_target", "scene_path": "position.x"}, binding)
        assert found and actual > selected["position"]["x"]
        assert rebound["track_id"] == binding["track_id"] and rebound["entity_id"] != binding["entity_id"]
    finally:
        runtime.close()
        coordinator.data_plane.close()
