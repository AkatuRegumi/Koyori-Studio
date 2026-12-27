"""Real Owner chain with isolated SDK/YOLO/native boundary; no Windows input.

These are negative publication/qualification proofs. Resident currently closes
the observation session at execution handoff, so no same-instance success is
invented across the resulting capture/Track generation change.
"""
from copy import deepcopy
from hashlib import sha256
import json

import pytest

from test_game_observation_g03 import target_product, saved_recognition, _admit
from automation_studio.verified_gameplay_skill_binding import _candidate_hash


def test_formal_run_cannot_qualify_instance_across_observer_rematerialization(target_product):
    p = target_product
    before = p.host.current_committed_scene_state()["scene_state"]
    binding = p.service._target_binding(before, before["entities"][0])
    observations = []
    original = p.host.observe_environment_fresh_once
    def observe():
        result = original()
        if result.ok:
            observations.append(result.scene_state)
        return result
    p.host.observe_environment_fresh_once = observe
    result = p.service.verify(body_action_ref=p.body_ref,
        backend_id="bound_foreground_sendinput_scancode_pyautogui",
        capability_id="capability.test.instance", display_name="instance proof",
        goal_intent="move_marker", target_role=p.role, bound_target=binding,
        expected_postcondition={"scope": "bound_target", "scene_path": "position.x",
            "operator": "delta_gt", "expected": 5, "require_fresh": True},
        operator_confirmed_real_input=True, operator_confirmed_target_preparation=True)
    assert p.calls == ["key_press"], result
    assert result["run"]["lifecycle_state"] == "SUCCEEDED"
    assert result["candidate_created"] is False and result["learned_capability_mutated"] is False
    verification = result["postcondition_verification"]
    assert verification["observed"] is False and verification["outcome"] == "OBSERVATION_UNCERTAIN"
    assert "BOUND_TARGET_POST_INVALID" in verification["reason"]
    assert len(observations) == 2
    assert observations[0]["perception"]["frame_manifest"]["materialization_id"] != observations[1]["perception"]["frame_manifest"]["materialization_id"]
    assert not any(e.get("track_id") == binding["track_id"] for e in observations[1]["entities"])
    receipt = p.host.revalidate_terminal_evidence(result["run"]["run_id"])
    from automation_studio.action_effect_verification import terminal_receipt_truth
    assert terminal_receipt_truth(receipt)["body_clean"]
    assert not list(p.service.candidate_root.glob("*.json"))


def test_human_review_cannot_relabel_a_scene_proof_as_instance_qualification(target_product):
    p = target_product
    _admit(p)
    candidate = deepcopy(p.service.list_candidates()["candidates"][0])
    # Test fixture tampering is confined to this test's temporary repository.
    # The real four user skills are never opened or edited by this test.
    candidate["semantic_contract"]["effect_signature"]["scope"] = "bound_target"
    candidate["semantic_contract"]["verification"]["scope"] = "bound_target"
    candidate["candidate_hash"] = _candidate_hash(candidate)
    path = p.service._candidate_path(candidate["candidate_id"])
    path.write_text(json.dumps(candidate), encoding="utf-8")
    def library_bytes():
        return {str(f): sha256(f.read_bytes()).hexdigest() for f in p.registry.root.rglob("*") if f.is_file()}
    before = library_bytes()
    with pytest.raises(ValueError, match="INSTANCE_REVIEW_EVIDENCE_REQUIRED"):
        p.service.approve_and_admit(candidate_id=candidate["candidate_id"],
            expected_candidate_hash=candidate["candidate_hash"])
    assert library_bytes() == before
    assert p.calls == []
