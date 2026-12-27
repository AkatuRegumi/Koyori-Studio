from automation_studio.active_goal_dispatch import (
    controller_task_node_from_dispatch_envelope,
    resolve_active_goal_dispatch,
)
from automation_studio.active_goal_lifecycle import resolve_active_goal_lifecycle
from automation_studio.intent_arbiter import ActiveIntent


def _intent() -> ActiveIntent:
    return ActiveIntent(
        intent_id="intent:urgent",
        candidate_id="candidate:urgent:track-7",
        intent_kind="handle_target",
        priority=300,
        utility=8,
        payload={"controller_kind": "handle_target"},
        source_evidence_ids=("evidence:7",),
        selected_at_ms=100,
        expires_at_ms=800,
        semantic_kind="urgent_target",
        target_ref={"track_id": "track-7", "entity_id": "entity:7"},
        scene_identity={
            "materialization_id": "mat:1",
            "source_generation": 1,
            "backend_generation": 1,
            "device_generation": 1,
            "window_generation": 1,
            "coordinate_space": "window_client",
            "frame_id": "41",
        },
        observed_at_ms=100,
        deadline_at_monotonic_ms=700,
        confidence=0.97,
        retention_policy="target_must_be_present",
        arbitration_revision="arbitration:abc",
    )


def test_v02_target_and_arbitration_provenance_survive_goal_and_dispatch_bridge() -> None:
    lifecycle = resolve_active_goal_lifecycle(_intent(), now_ms=101)
    assert lifecycle.ok and lifecycle.outcome == "activated"
    goal = lifecycle.current_active_goal
    assert goal is not None
    assert goal.target_ref["track_id"] == "track-7"
    assert goal.scene_identity["frame_id"] == "41"
    assert goal.arbitration_revision == "arbitration:abc"
    assert goal.deadline_at_monotonic_ms == 700

    dispatch = resolve_active_goal_dispatch(
        goal,
        bindings=[{
            "binding_id": "binding:controller",
            "intent_kind": "handle_target",
            "executor_ref": "controller.handle_target",
            "executor_kind": "stateful_controller",
            "task_type": "controller",
        }],
        now_ms=102,
    )
    assert dispatch.ok and dispatch.outcome == "bound"
    envelope = dispatch.dispatch_envelope
    assert envelope is not None
    assert envelope.target_ref == goal.target_ref
    assert envelope.scene_identity == goal.scene_identity
    assert envelope.arbitration_revision == goal.arbitration_revision

    task = controller_task_node_from_dispatch_envelope(envelope)
    assert task.params["target_ref"]["track_id"] == "track-7"
    assert task.params["scene_identity"]["frame_id"] == "41"
    assert task.params["arbitration_revision"] == "arbitration:abc"


def test_same_semantic_goal_refreshes_scene_and_revision_without_changing_goal_identity() -> None:
    first = _intent()
    activated = resolve_active_goal_lifecycle(first, now_ms=101)
    goal = activated.current_active_goal
    assert goal is not None
    updated_payload = first.to_dict()
    updated_payload["intent_id"] = "intent:urgent:refresh"
    updated_payload["candidate_id"] = "candidate:urgent:track-7:frame42"
    updated_payload["dedupe_key"] = first.dedupe_key or "urgent:track-7"
    # Make both records share a semantic dedupe key, while carrying new frame provenance.
    first_payload = first.to_dict()
    first_payload["dedupe_key"] = updated_payload["dedupe_key"]
    activated = resolve_active_goal_lifecycle(first_payload, now_ms=101)
    goal = activated.current_active_goal
    assert goal is not None
    updated_payload["scene_identity"]["frame_id"] = "42"
    updated_payload["arbitration_revision"] = "arbitration:def"
    refreshed = resolve_active_goal_lifecycle(
        updated_payload,
        current_active_goal=goal,
        now_ms=202,
    )
    assert refreshed.outcome == "kept_active"
    assert refreshed.current_active_goal is not None
    assert refreshed.current_active_goal.goal_id == goal.goal_id
    assert refreshed.current_active_goal.scene_identity["frame_id"] == "42"
    assert refreshed.current_active_goal.arbitration_revision == "arbitration:def"
    assert refreshed.diagnostics["selection_provenance_refreshed"] is True
