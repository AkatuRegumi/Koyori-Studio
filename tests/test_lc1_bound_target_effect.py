"""LC1 compatibility and shared Verifier tests, not Windows input acceptance.

The continuous scenes use the formal Compiler/Observer/Temporal projection with
isolated WGC SDK and YOLO boundaries. The terminal Host below is a component
fixture: it does not claim that Resident preserves Tracks across an active run.
"""
from copy import deepcopy
from pathlib import Path
import subprocess
import sys
import time
import types

import pytest

from test_game_observation_g02 import saved_recognition, _author, _runtime, _scene
from test_sc1_semantic_capability_contract_normalization import _manifest_payload
from test_gameplay_effect_verification_robustness import Host
from automation_studio.learned_capability_manifest import LearnedCapabilityManifest
from automation_studio.learned_capability_semantic_contract import (
    normalize_scene_state_verification, project_learned_capability_semantics,
)
from automation_studio.scene_state_postcondition_verification import (
    SceneStatePostconditionVerifier, normalize_scene_state_postcondition_contract,
)
from automation_studio.verified_gameplay_skill_binding import (
    VerifiedGameplaySkillBindingService, _validate_bound_review,
    build_verified_gameplay_semantic_contract,
)
from automation_studio.vision_model_deployment_admission_product import submit_vision_model_admissions


@pytest.mark.parametrize("name", ["panel", "lamp", "indicator", "meter"])
def test_legacy_roundtrip_hash_and_semantic_projection_match_parent(name, monkeypatch):
    root = Path(__file__).resolve().parents[1]
    source = subprocess.check_output(["git", "-c", f"safe.directory={root.as_posix()}",
        "show", "5947e6bf4a7b38318010ce6a2fca2b8fc010dfa5:automation_studio/learned_capability_semantic_contract.py"], cwd=root)
    old = types.ModuleType("_lc1_before_instance_extension")
    monkeypatch.setitem(sys.modules, old.__name__, old)
    exec(compile(source, "parent-lc1", "exec"), old.__dict__)
    payload = _manifest_payload("capability.test." + name)
    manifest = LearnedCapabilityManifest.from_dict(payload)
    serialized = manifest.to_dict()
    assert LearnedCapabilityManifest.from_dict(serialized).to_dict() == serialized
    assert manifest.content_hash == payload["content_hash"]
    assert "scope" not in serialized["effect_signature"]
    assert project_learned_capability_semantics(manifest).to_dict() == old.project_learned_capability_semantics(manifest).to_dict()


def test_scope_changes_fact_identity_and_never_enters_scene_only_planning():
    scene = {"scene_path": "position.x", "operator": "delta_gt", "expected": 5}
    target = {**scene, "scope": "bound_target"}
    assert normalize_scene_state_verification(scene).predicate.fact_key != normalize_scene_state_verification(target).predicate.fact_key
    effect = {"kind": "verified_scene_state_transition", **target}
    payload = _manifest_payload("capability.test.instance", effect_signature=effect, verification=target)
    projection = project_learned_capability_semantics(LearnedCapabilityManifest.from_dict(payload))
    assert projection.ineligibility_reasons == ("bound_target_context_required",)
    assert not projection.planning_eligible
    from automation_studio.learned_capability_semantic_index import _predicate_payload, _predicate_from_payload, effect_satisfies_predicate
    predicate = projection.provided_effects[0]
    assert _predicate_from_payload(_predicate_payload(predicate)) == predicate
    assert not effect_satisfies_predicate(predicate, normalize_scene_state_verification(scene).predicate)
    from automation_studio.semantic_composition_planner import scene_state_satisfies_predicate
    assert not scene_state_satisfies_predicate({"position": {"x": 100}}, predicate)


@pytest.fixture
def pair(saved_recognition, tmp_path, monkeypatch):
    _, _, source, _ = saved_recognition
    derived = Path(_author(source)["blueprint_path"])
    submit_vision_model_admissions(derived, human_confirmed=True)
    runtime, coordinator, _, _ = _runtime(derived, tmp_path, monkeypatch, [[30, 150], [30, 170]])
    try:
        before = _scene(runtime)
        action = time.monotonic()
        time.sleep(max(0.04, time.get_clock_info("monotonic").resolution * 2))
        after = _scene(runtime)
        chosen = min(before["entities"], key=lambda row: row["position"]["x"])
        binding = VerifiedGameplaySkillBindingService._target_binding(before, chosen)
        yield before, after, binding, action
    finally:
        runtime.close()
        coordinator.data_plane.close()


def _verify(pair, *, damage="", selected_b=False):
    before, after, binding, action = deepcopy(pair)
    if selected_b:
        chosen = max(before["entities"], key=lambda row: row["position"]["x"])
        binding = VerifiedGameplaySkillBindingService._target_binding(before, chosen)
    if damage == "source": after["perception"]["frame_manifest"]["source_generation"] += 1
    if damage == "window": after["perception"]["frame_manifest"]["window_generation"] += 1
    if damage == "materialization": after["perception"]["frame_manifest"]["materialization_id"] += ":new"
    if damage == "missing": after["entities"] = []
    if damage == "evidence": after["perception"]["resolved_evidence"] = []
    if damage == "model": after["temporal_scene"]["source_identity"]["model_bindings"] = []
    if damage == "recycled":
        for rows in (after["entities"], after["temporal_scene"]["current_entities"]):
            for row in rows: row["first_seen_ms"] += 1
    contract = {"scope": "bound_target", "scene_path": "position.x", "operator": "delta_gt", "expected": 10}
    if damage == "attribute":
        # A global field of the same name must not rescue an absent entity leaf.
        contract["scene_path"] = "health"
        before["health"], after["health"] = 0, 100
    host = Host([after])
    original = host.snapshot
    def snapshot(run_id):
        value = original(run_id)
        value.receipt_summary = tuple({**dict(value.receipt_summary), "run_started_monotonic": action}.items())
        return value
    host.snapshot = snapshot
    result = SceneStatePostconditionVerifier(host).verify({"run": {"run_id": "run.generic"},
        "before_scene_state": before, "bound_target": binding, "expected_postcondition": contract})
    return result, binding


def test_selected_instance_consumed_and_other_instance_cannot_substitute(pair):
    # A stays still, B moves by 20. Selecting B proves its own >10 change with
    # the other instance unchanged; selecting A cannot consume B's change.
    a, _ = _verify(pair)
    b, binding = _verify(pair, selected_b=True)
    assert a["observed"] is False and a["outcome"] == "NOT_OBSERVED", a
    assert a["transition_delta"] == 0
    assert b["observed"] is True and b["outcome"] == "CONFIRMED", b
    identity = b["observation_identity"]
    assert identity["bound_target_before"]["track_id"] == identity["bound_target_after"]["track_id"] == binding["track_id"]
    assert identity["bound_target_before"]["entity_id"] != identity["bound_target_after"]["entity_id"]
    assert b["verification_contract"]["scope"] == "bound_target"
    assert b["causal_verification"]["run_id"] == "run.generic"


@pytest.mark.parametrize("damage", ["source", "window", "materialization", "missing", "evidence", "model", "recycled", "attribute"])
def test_missing_or_foreign_instance_proof_is_unknown(pair, damage):
    result, _ = _verify(pair, damage=damage, selected_b=True)
    assert not result["observed"] and result["outcome"] == "OBSERVATION_UNCERTAIN", result


def test_review_preserves_scope_and_rejects_scene_proof_relabelling(pair):
    result, binding = _verify(pair, selected_b=True)
    semantic = build_verified_gameplay_semantic_contract(goal_intent="move_object",
        environment_contract_id="environment.generic", body_action_ref="body.test", physical_control="a",
        expected_postcondition=result["verification_contract"], target_role=binding["entity_role"])
    candidate = {"semantic_contract": semantic, "postcondition_verification": result, "bound_target": binding}
    _validate_bound_review(candidate)
    for change in ("scope", "before", "after", "proof"):
        invalid = deepcopy(candidate)
        if change == "scope": invalid["semantic_contract"]["effect_signature"].pop("scope")
        if change == "before": invalid["bound_target"]["track_id"] = "other"
        if change == "after": invalid["postcondition_verification"]["observation_identity"].pop("bound_target_after")
        if change == "proof": invalid["postcondition_verification"]["observed"] = False
        with pytest.raises(ValueError, match="INSTANCE_REVIEW_EVIDENCE_REQUIRED"):
            _validate_bound_review(invalid)


def test_global_alternative_cannot_prove_bound_instance():
    with pytest.raises(ValueError, match="TARGET_ALTERNATIVE"):
        normalize_scene_state_postcondition_contract({"scope": "bound_target", "scene_path": "health",
            "operator": "delta_lt", "expected": -1, "verification_policy": {
                "alternatives": [{"scene_path": "facts.win", "operator": "eq", "expected": True, "before_expected": False}]}})
