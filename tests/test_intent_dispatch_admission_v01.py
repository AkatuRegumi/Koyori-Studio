from __future__ import annotations

from automation_studio.declarative_candidate_evaluator import evaluate_declarative_candidate_rules
from automation_studio.intent_arbiter import arbitrate_intent_candidates
from automation_studio.intent_dispatch_admission import admit_intent_dispatch

REGRESSION_META = {
    "tiers": ("focused",),
    "area": "intent_dispatch_admission_v01",
    "serial": False,
    "parallel_safe": True,
    "writes": (),
    "source_chain": True,
    "materializes_shared_artifact": False,
}


def _scene(*, frame_id: str = "7", source_generation: int = 1, x: float = 123.0, visible: bool = True) -> dict:
    return {
        "frame_id": frame_id,
        "fresh": True,
        "observed_at_ms": 1000,
        "expires_at_ms": 5000,
        "coordinate_space": "window_client",
        "entities": [{
            "entity_id": "target:instance",
            "track_id": "track:target",
            "stable_identity": "track:target",
            "role": "target",
            "visible": visible,
            "confidence": 0.9,
            "position": {"x": x, "y": 456.0},
            "evidence_ids": ["evidence:target"],
            "intent_priority": 100,
        }],
        "perception": {"frame_manifest": {
            "frame_id": int(frame_id),
            "materialization_id": "run:capture",
            "source_generation": source_generation,
            "backend_generation": 1,
            "device_generation": 1,
            "window_generation": 1,
            "coordinate_space": "window_client",
        }},
    }


def _selected(scene: dict, *, now_ms: int = 1100):
    rules = [{
        "rule_id": "target",
        "for_each": {"path": "entities", "as": "entity"},
        "conditions": [{"path": "entity.visible", "operator": "truthy"}],
        "candidate": {
            "intent_kind": "semantic.handle_target",
            "priority": {"$scene": "entity.intent_priority"},
            "deadline_in_ms": 800,
        },
    }]
    candidates = evaluate_declarative_candidate_rules(scene, rules, now_ms=now_ms).candidates
    result = arbitrate_intent_candidates(candidates, now_ms=now_ms, current_scene_state=scene)
    assert result.active_intent is not None
    return result


def test_dispatch_admission_reresolves_current_entity_position() -> None:
    scene = _scene(x=123)
    selected = _selected(scene)
    scene["entities"][0]["position"]["x"] = 137

    admission = admit_intent_dispatch(
        selected.active_intent,
        scene,
        now_ms=1150,
        expected_arbitration_revision=selected.arbitration_revision,
    )

    assert admission.ok is True
    assert admission.admitted is True
    assert admission.action_target is not None
    assert admission.action_target["x"] == 137
    assert admission.action_target["metadata"]["target_track_id"] == "track:target"
    assert admission.action_target["metadata"]["arbitration_revision"] == selected.arbitration_revision
    assert admission.diagnostics["target_coordinate_frozen_in_candidate"] is False


def test_dispatch_admission_rejects_superseded_revision() -> None:
    scene = _scene()
    selected = _selected(scene)
    admission = admit_intent_dispatch(
        selected.active_intent,
        scene,
        now_ms=1150,
        expected_arbitration_revision="arbitration:newer",
    )
    assert admission.admitted is False
    assert admission.reason == "arbitration_revision_superseded"


def test_dispatch_admission_rejects_generation_change() -> None:
    scene = _scene()
    selected = _selected(scene)
    changed = _scene(source_generation=2)
    admission = admit_intent_dispatch(selected.active_intent, changed, now_ms=1150)
    assert admission.admitted is False
    assert admission.reason == "scene_identity_changed"


def test_dispatch_admission_rejects_target_disappearance_and_deadline() -> None:
    scene = _scene()
    selected = _selected(scene)
    disappeared = _scene()
    disappeared["entities"] = []
    missing = admit_intent_dispatch(selected.active_intent, disappeared, now_ms=1150)
    assert missing.admitted is False
    assert missing.reason == "target_not_present"

    expired_at_exact_boundary = admit_intent_dispatch(selected.active_intent, scene, now_ms=1900)
    assert expired_at_exact_boundary.admitted is False
    assert expired_at_exact_boundary.reason == "intent_deadline_expired"

    expired = admit_intent_dispatch(selected.active_intent, scene, now_ms=2000)
    assert expired.admitted is False
    assert expired.reason == "intent_deadline_expired"


def test_dispatch_admission_enforces_source_frame_age_budget() -> None:
    scene = _scene()
    scene["perception"]["frame_manifest"]["captured_at_monotonic"] = 1.000
    selected = _selected(scene, now_ms=1050)

    accepted = admit_intent_dispatch(
        selected.active_intent,
        scene,
        now_ms=1060,
        max_source_frame_age_ms=70.0,
    )
    assert accepted.admitted is True
    assert accepted.diagnostics["source_frame_age_ms"] == 60.0

    rejected = admit_intent_dispatch(
        selected.active_intent,
        scene,
        now_ms=1080,
        max_source_frame_age_ms=70.0,
    )
    assert rejected.admitted is False
    assert rejected.reason == "source_frame_too_old_for_dispatch"
    assert rejected.diagnostics["source_frame_age_ms"] == 80.0


def test_dispatch_admission_fails_closed_when_frame_timestamp_is_missing_under_budget() -> None:
    scene = _scene()
    selected = _selected(scene)
    admission = admit_intent_dispatch(
        selected.active_intent,
        scene,
        now_ms=1150,
        max_source_frame_age_ms=70.0,
    )
    assert admission.admitted is False
    assert admission.reason == "source_frame_timestamp_missing"
