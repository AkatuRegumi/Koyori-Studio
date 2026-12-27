from __future__ import annotations

from automation_studio.active_goal_lifecycle import resolve_active_goal_lifecycle
from automation_studio.declarative_candidate_evaluator import evaluate_declarative_candidate_rules
from automation_studio.intent_arbiter import arbitrate_intent_candidates

REGRESSION_META = {
    "tiers": ("focused",),
    "area": "intent_arbitration_nonvisual_toy_scenario",
    "serial": False,
    "parallel_safe": True,
    "writes": (),
    "source_chain": True,
    "materializes_shared_artifact": False,
}


def _scene(*, emergency: bool, frame: int) -> dict:
    entities = [{
        "entity_id": "toy:task:normal",
        "track_id": "toy-track:normal",
        "role": "task",
        "visible": True,
        "confidence": 1.0,
        "position": {"x": 1.0, "y": 1.0},
        "semantic_kind": "normal_keyboard_task",
        "first_seen_ms": 1000,
    }]
    if emergency:
        entities.append({
            "entity_id": "toy:menu:emergency",
            "track_id": "toy-track:emergency",
            "role": "task",
            "visible": True,
            "confidence": 1.0,
            "position": {"x": 2.0, "y": 2.0},
            "semantic_kind": "emergency_menu_state",
            "first_seen_ms": 1000,
        })
    return {
        "frame_id": str(frame),
        "fresh": True,
        "observed_at_ms": 1000 + frame,
        "expires_at_ms": 5000,
        "coordinate_space": "toy_state",
        "entities": entities,
        "perception": {"frame_manifest": {
            "frame_id": frame,
            "materialization_id": "toy-host:1",
            "source_generation": 1,
            "backend_generation": 1,
            "device_generation": 1,
            "window_generation": 1,
            "coordinate_space": "toy_state",
        }},
    }


RULES = [{
    "rule_id": "normal_task",
    "for_each": {"path": "entities", "as": "entity", "where": [
        {"path": "entity.semantic_kind", "operator": "eq", "expected": "normal_keyboard_task"},
    ]},
    "candidate": {
        "intent_kind": "toy.keyboard_task",
        "semantic_kind": "normal_keyboard_task",
        "priority": 10,
        "deadline_anchor_path": "entity.first_seen_ms",
        "deadline_offset_ms": 5000,
        "deadline_anchor_required": True,
    },
}, {
    "rule_id": "emergency_menu",
    "for_each": {"path": "entities", "as": "entity", "where": [
        {"path": "entity.semantic_kind", "operator": "eq", "expected": "emergency_menu_state"},
    ]},
    "candidate": {
        "intent_kind": "toy.menu_emergency",
        "semantic_kind": "emergency_menu_state",
        "priority": 300,
        "deadline_anchor_path": "entity.first_seen_ms",
        "deadline_offset_ms": 900,
        "deadline_anchor_required": True,
    },
}]


def _arbitrate(scene: dict, now: int, active=None):
    evaluated = evaluate_declarative_candidate_rules(scene, RULES, now_ms=now)
    assert evaluated.ok
    return arbitrate_intent_candidates(
        evaluated.candidates,
        now_ms=now,
        scene_fresh=True,
        current_active_intent=active,
        current_scene_state=scene,
    )


def test_nonvisual_emergency_preempts_interruptible_normal_goal_and_normal_recovers() -> None:
    normal_scene = _scene(emergency=False, frame=1)
    normal = _arbitrate(normal_scene, 1100)
    assert normal.active_intent is not None
    assert normal.active_intent.semantic_kind == "normal_keyboard_task"
    normal_goal = resolve_active_goal_lifecycle(normal.active_intent, now_ms=1100)
    assert normal_goal.outcome == "activated"

    emergency_scene = _scene(emergency=True, frame=2)
    emergency = _arbitrate(emergency_scene, 1200, active=normal.active_intent)
    assert emergency.active_intent is not None
    assert emergency.active_intent.semantic_kind == "emergency_menu_state"
    assert emergency.preempted_intent_id == normal.active_intent.intent_id
    replaced = resolve_active_goal_lifecycle(
        emergency.active_intent,
        current_active_goal=normal_goal.current_active_goal,
        now_ms=1200,
    )
    assert replaced.outcome == "replaced"
    assert replaced.closed_goal is not None
    assert replaced.closed_goal.state == "CANCELLED"

    recovered_scene = _scene(emergency=False, frame=3)
    recovered = _arbitrate(recovered_scene, 1300, active=emergency.active_intent)
    assert recovered.active_intent is not None
    assert recovered.active_intent.semantic_kind == "normal_keyboard_task"
    assert recovered.invalidated_intent_id == emergency.active_intent.intent_id
