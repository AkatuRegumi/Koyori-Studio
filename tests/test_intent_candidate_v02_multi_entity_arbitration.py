from __future__ import annotations

from automation_studio.declarative_candidate_evaluator import evaluate_declarative_candidate_rules
from automation_studio.intent_arbiter import (
    RETENTION_PERSISTENT_UNTIL_TERMINAL,
    arbitrate_intent_candidates,
)

REGRESSION_META = {
    "tiers": ("focused",),
    "area": "intent_candidate_v02_multi_entity_arbitration",
    "serial": False,
    "parallel_safe": True,
    "writes": (),
    "source_chain": True,
    "materializes_shared_artifact": False,
}


def _scene(*, frame_id: str = "41", entities: list[dict] | None = None) -> dict:
    return {
        "frame_id": frame_id,
        "fresh": True,
        "observed_at_ms": 1000,
        "expires_at_ms": 5000,
        "coordinate_space": "window_client",
        "evidence_ids": [f"evidence:{frame_id}"],
        "entities": entities or [],
        "perception": {
            "frame_manifest": {
                "frame_id": int(frame_id),
                "materialization_id": "run:capture",
                "source_generation": 1,
                "backend_generation": 1,
                "device_generation": 1,
                "window_generation": 1,
                "coordinate_space": "window_client",
            }
        },
    }


def _entity(
    entity_id: str,
    track_id: str,
    *,
    priority: int,
    deadline_in_ms: int,
    confidence: float = 1.0,
    first_seen_ms: int = 1000,
) -> dict:
    return {
        "entity_id": entity_id,
        "track_id": track_id,
        "stable_identity": track_id,
        "role": "target",
        "visible": True,
        "confidence": confidence,
        "first_seen_ms": first_seen_ms,
        "last_seen_ms": 1000,
        "evidence_ids": [f"evidence:{entity_id}"],
        "position": {"x": float(priority), "y": 10.0},
        "intent_priority": priority,
        "deadline_in_ms": deadline_in_ms,
    }


def _rules() -> list[dict]:
    return [{
        "rule_id": "one_candidate_per_visible_target",
        "for_each": {
            "path": "entities",
            "as": "entity",
            "where": [
                {"path": "entity.role", "operator": "eq", "value": "target"},
                {"path": "entity.visible", "operator": "truthy"},
            ],
        },
        "conditions": [],
        "candidate": {
            "intent_kind": "semantic.handle_target",
            "semantic_kind": "visual_target",
            "priority": {"$scene": "entity.intent_priority"},
            "deadline_in_ms": {"$scene": "entity.deadline_in_ms"},
            "confidence": {"$scene": "entity.confidence"},
            "payload": {"strategy_hint": "generic"},
        },
    }]


def _anchored_rules(*, offset_ms: int = 600) -> list[dict]:
    return [{
        "rule_id": "anchored_target_deadline",
        "for_each": {"path": "entities", "as": "entity"},
        "conditions": [{"path": "entity.visible", "operator": "truthy"}],
        "candidate": {
            "intent_kind": "semantic.handle_target",
            "semantic_kind": "visual_target",
            "priority": {"$scene": "entity.intent_priority"},
            "deadline_anchor_path": "entity.first_seen_ms",
            "deadline_offset_ms": offset_ms,
            "deadline_anchor_required": True,
            "confidence": {"$scene": "entity.confidence"},
        },
    }]


def test_one_saved_rule_expands_each_scene_entity_to_strong_target_candidate() -> None:
    scene = _scene(entities=[
        _entity("normal-a", "track-a", priority=0, deadline_in_ms=2000),
        _entity("urgent-b", "track-b", priority=300, deadline_in_ms=600),
        _entity("urgent-c", "track-c", priority=300, deadline_in_ms=400),
    ])

    result = evaluate_declarative_candidate_rules(scene, _rules(), now_ms=1100)

    assert result.ok is True
    assert len(result.candidates) == 3
    assert result.diagnostics["entity_expansion_supported"] is True
    assert result.diagnostics["target_bound_candidate_count"] == 3
    assert {item.target_identity for item in result.candidates} == {"track-a", "track-b", "track-c"}
    assert all(item.scene_identity["frame_id"] == "41" for item in result.candidates)
    assert all(item.retention_policy == "target_must_be_present" for item in result.candidates)
    assert {item.deadline_at_monotonic_ms for item in result.candidates} == {3100, 1700, 1500}


def test_arbiter_uses_priority_then_deadline_and_emits_revision() -> None:
    scene = _scene(entities=[
        _entity("normal-a", "track-a", priority=0, deadline_in_ms=2000),
        _entity("urgent-b", "track-b", priority=300, deadline_in_ms=600),
        _entity("urgent-c", "track-c", priority=300, deadline_in_ms=400),
    ])
    candidates = evaluate_declarative_candidate_rules(scene, _rules(), now_ms=1100).candidates

    result = arbitrate_intent_candidates(
        candidates,
        now_ms=1100,
        scene_fresh=True,
        current_scene_state=scene,
    )

    assert result.ok is True
    assert result.outcome == "selected"
    assert result.active_intent is not None
    assert result.active_intent.target_identity == "track-c"
    assert result.active_intent.arbitration_revision.startswith("arbitration:")
    assert result.arbitration_revision == result.active_intent.arbitration_revision
    assert result.ordered_candidate_ids[0].endswith(":track-c")


def test_anchored_deadline_is_stable_when_same_track_is_rebuilt_on_later_frames() -> None:
    first_scene = _scene(
        frame_id="41",
        entities=[
            _entity(
                "urgent-a",
                "track-a",
                priority=300,
                deadline_in_ms=0,
                first_seen_ms=1000,
            )
        ],
    )
    second_scene = _scene(
        frame_id="42",
        entities=[
            {
                **_entity(
                    "urgent-a:next-frame",
                    "track-a",
                    priority=300,
                    deadline_in_ms=0,
                    first_seen_ms=1000,
                ),
                "last_seen_ms": 1200,
            }
        ],
    )
    first_scene["observed_at_ms"] = 1100
    second_scene["observed_at_ms"] = 1200

    first = evaluate_declarative_candidate_rules(first_scene, _anchored_rules(), now_ms=1100)
    second = evaluate_declarative_candidate_rules(second_scene, _anchored_rules(), now_ms=1200)

    assert first.ok is True
    assert second.ok is True
    assert first.candidates[0].deadline_at_monotonic_ms == 1600
    assert second.candidates[0].deadline_at_monotonic_ms == 1600
    assert first.diagnostics["deadline_resolutions"][0]["selected_source"] == "anchored"
    assert second.diagnostics["deadline_resolutions"][0]["deadline_anchor_value_ms"] == 1000


def test_equal_priority_uses_earliest_anchored_absolute_deadline() -> None:
    scene = _scene(entities=[
        _entity(
            "newer",
            "track-newer",
            priority=300,
            deadline_in_ms=0,
            first_seen_ms=1100,
        ),
        _entity(
            "older",
            "track-older",
            priority=300,
            deadline_in_ms=0,
            first_seen_ms=900,
        ),
    ])
    scene["observed_at_ms"] = 1200
    candidates = evaluate_declarative_candidate_rules(
        scene,
        _anchored_rules(offset_ms=1000),
        now_ms=1200,
    ).candidates

    result = arbitrate_intent_candidates(
        candidates,
        now_ms=1200,
        scene_fresh=True,
        current_scene_state=scene,
    )

    assert result.active_intent is not None
    assert result.active_intent.target_identity == "track-older"
    assert result.active_intent.deadline_at_monotonic_ms == 1900


def test_required_anchor_missing_rejects_candidate_without_malformed_rule_failure() -> None:
    entity = _entity("missing-anchor", "track-missing", priority=100, deadline_in_ms=0)
    entity.pop("first_seen_ms")
    result = evaluate_declarative_candidate_rules(
        _scene(entities=[entity]),
        _anchored_rules(),
        now_ms=1100,
    )

    assert result.ok is True
    assert result.candidates == []
    assert result.diagnostics["deadline_rejection_count"] == 1
    assert result.decisions[-1].reason == "deadline_anchor_missing"


def test_required_anchor_from_future_time_domain_is_rejected() -> None:
    scene = _scene(entities=[
        _entity(
            "wrong-clock",
            "track-wrong-clock",
            priority=100,
            deadline_in_ms=0,
            first_seen_ms=9_999_999,
        )
    ])
    result = evaluate_declarative_candidate_rules(
        scene,
        _anchored_rules(),
        now_ms=1100,
    )

    assert result.ok is True
    assert result.candidates == []
    assert result.decisions[-1].reason == "deadline_anchor_time_domain_invalid"


def test_explicit_absolute_deadline_precedes_anchor_and_legacy_sources() -> None:
    scene = _scene(entities=[
        _entity("absolute", "track-absolute", priority=100, deadline_in_ms=0, first_seen_ms=1000)
    ])
    rules = _anchored_rules()
    rules[0]["candidate"].update({
        "deadline_at_monotonic_ms": 5000,
        "deadline_in_ms": 100,
    })

    result = evaluate_declarative_candidate_rules(scene, rules, now_ms=1100)

    assert result.candidates[0].deadline_at_monotonic_ms == 5000
    resolution = result.diagnostics["deadline_resolutions"][0]
    assert resolution["selected_source"] == "absolute"
    assert resolution["ignored_sources"] == ["anchored", "legacy_relative"]


def test_candidate_deadline_exact_boundary_is_rejected_fail_closed() -> None:
    scene = _scene(entities=[
        _entity("boundary", "track-boundary", priority=100, deadline_in_ms=0, first_seen_ms=1000)
    ])
    candidates = evaluate_declarative_candidate_rules(
        scene,
        _anchored_rules(offset_ms=100),
        now_ms=1050,
    ).candidates

    result = arbitrate_intent_candidates(
        candidates,
        now_ms=1100,
        current_scene_state=scene,
    )

    assert result.outcome == "no_candidate"
    assert any(item.reason == "candidate_deadline_expired" for item in result.candidate_decisions)


def test_target_bound_active_is_cleared_when_current_scene_no_longer_refreshes_it() -> None:
    first_scene = _scene(entities=[_entity("urgent", "track-urgent", priority=300, deadline_in_ms=500)])
    first_candidates = evaluate_declarative_candidate_rules(first_scene, _rules(), now_ms=1100).candidates
    first = arbitrate_intent_candidates(first_candidates, now_ms=1100, current_scene_state=first_scene)
    assert first.active_intent is not None

    next_scene = _scene(frame_id="42", entities=[])
    second = arbitrate_intent_candidates(
        [],
        now_ms=1200,
        scene_fresh=True,
        current_active_intent=first.active_intent,
        current_scene_state=next_scene,
    )

    assert second.outcome == "no_candidate"
    assert second.active_intent is None
    assert second.diagnostics["clear_reason"] == "target_not_refreshed"


def test_persistent_non_target_intent_remains_legacy_compatible_without_candidates() -> None:
    active = {
        "intent_id": "intent:wait",
        "candidate_id": "wait",
        "intent_kind": "semantic.wait",
        "priority": 1,
        "utility": 0,
        "retention_policy": RETENTION_PERSISTENT_UNTIL_TERMINAL,
    }
    result = arbitrate_intent_candidates(
        [],
        now_ms=1200,
        current_active_intent=active,
        current_scene_state=_scene(frame_id="42", entities=[]),
    )
    assert result.outcome == "kept_active"
    assert result.active_intent is not None
    assert result.active_intent.intent_kind == "semantic.wait"


def test_candidate_scene_generation_mismatch_fails_closed() -> None:
    scene = _scene(entities=[_entity("urgent", "track-urgent", priority=300, deadline_in_ms=500)])
    candidates = evaluate_declarative_candidate_rules(scene, _rules(), now_ms=1100).candidates
    changed = _scene(entities=[_entity("urgent", "track-urgent", priority=300, deadline_in_ms=500)])
    changed["perception"]["frame_manifest"]["source_generation"] = 2

    result = arbitrate_intent_candidates(candidates, now_ms=1100, current_scene_state=changed)

    assert result.outcome == "no_candidate"
    assert any(item.reason == "candidate_scene_identity_mismatch" for item in result.candidate_decisions)


def test_temporal_track_memory_does_not_count_as_current_target_presence() -> None:
    first_scene = _scene(entities=[_entity("urgent", "track-urgent", priority=300, deadline_in_ms=500)])
    first_candidates = evaluate_declarative_candidate_rules(first_scene, _rules(), now_ms=1100).candidates
    first = arbitrate_intent_candidates(first_candidates, now_ms=1100, current_scene_state=first_scene)
    assert first.active_intent is not None

    lost_scene = _scene(frame_id="42", entities=[])
    lost_scene["temporal_scene"] = {
        "tracks": [{
            "track_id": "track-urgent",
            "stable_identity": "track-urgent",
            "source_entity_id": "urgent",
            "visible": False,
            "state": "temporarily_lost",
        }]
    }
    second = arbitrate_intent_candidates(
        [],
        now_ms=1200,
        scene_fresh=True,
        current_active_intent=first.active_intent,
        current_scene_state=lost_scene,
    )

    assert second.outcome == "no_candidate"
    assert second.active_intent is None
    assert second.invalidated_intent_id == first.active_intent.intent_id
    assert second.diagnostics["active_intent_clear_reason"] == "active_target_not_present"
