from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from automation_studio.declarative_candidate_evaluator import evaluate_declarative_candidate_rules
from automation_studio.intent_arbiter import arbitrate_intent_candidates
from automation_studio.intent_dispatch_admission import admit_intent_dispatch
from automation_studio.nodes.builtin import default_registry
from automation_studio.output_dispatch_final_admission import (
    OUTPUT_DISPATCH_FINAL_ADMISSION_CONTRACT,
    evaluate_output_dispatch_final_admission,
)
from automation_studio.output_dispatch_lifecycle import (
    DISPATCH_PHASE_CANCELLED_BEFORE_ISSUE,
)
from automation_studio.runtime_plan.runner import _input_execution_outcome
from automation_studio.services.input_service import InputRequest, InputResult, InputService
from automation_studio.supervised_desktop_io import (
    SupervisedDesktopIOPolicy,
    SupervisedDesktopInputRuntime,
)

REGRESSION_META = {
    "tiers": ("focused",),
    "area": "output_dispatch_final_admission",
    "serial": True,
    "parallel_safe": False,
    "writes": (),
    "source_chain": True,
    "materializes_shared_artifact": False,
}


def _target_metadata(
    *,
    captured_at: float = 10.0,
    max_age_ms: float = 70.0,
    deadline_ms: int = 0,
    max_revalidated_age_ms: float = 0.0,
    max_scene_observation_age_ms: float = 0.0,
    max_target_delta_px: float = 0.0,
) -> dict[str, Any]:
    return {
        "action_target": {
            "schema_version": "action_target_v1",
            "ok": True,
            "x": 100,
            "y": 200,
            "coordinate_space": "screen",
            "metadata": {
                "target_identity": "track:one",
                "target_track_id": "track:one",
                "arbitration_revision": "arb:1",
                "source_frame_captured_at_monotonic": captured_at,
                "max_dispatch_source_frame_age_ms": max_age_ms,
                "max_revalidated_source_frame_age_ms": max_revalidated_age_ms,
                "max_scene_observation_age_ms": max_scene_observation_age_ms,
                "max_target_revalidation_delta_px": max_target_delta_px,
                "deadline_at_monotonic_ms": deadline_ms,
                "dispatch_final_admission": {
                    "schema_version": "output_dispatch_final_admission_policy_v0_1",
                    "contract": OUTPUT_DISPATCH_FINAL_ADMISSION_CONTRACT,
                    "required": True,
                    "max_source_frame_age_ms": max_age_ms,
                    "max_revalidated_source_frame_age_ms": max_revalidated_age_ms,
                    "max_scene_observation_age_ms": max_scene_observation_age_ms,
                    "max_target_revalidation_delta_px": max_target_delta_px,
                    "source_frame_captured_at_monotonic": captured_at,
                    "deadline_at_monotonic_ms": deadline_ms,
                    "arbitration_revision": "arb:1",
                    "target_identity": "track:one",
                    "scene_identity": {},
                },
            },
        }
    }


def _latest_scene(
    *,
    observed_at_ms: int,
    expires_at_ms: int,
    x: float = 100.0,
    y: float = 200.0,
    captured_at: float = 10.0,
) -> dict[str, Any]:
    return {
        "frame_id": "same",
        "fresh": True,
        "observed_at_ms": observed_at_ms,
        "expires_at_ms": expires_at_ms,
        "coordinate_space": "screen",
        "entities": [{
            "entity_id": "entity:one",
            "track_id": "track:one",
            "stable_identity": "track:one",
            "visible": True,
            "position": {"x": x, "y": y},
        }],
        "perception": {
            "frame_manifest": {
                "frame_id": "same",
                "captured_at_monotonic": captured_at,
            }
        },
    }


def test_exact_issue_boundary_accepts_then_rejects_same_target_by_source_age() -> None:
    metadata = _target_metadata(captured_at=10.0, max_age_ms=70.0)

    accepted = evaluate_output_dispatch_final_admission(
        metadata,
        issue_boundary_monotonic=10.060,
    )
    rejected = evaluate_output_dispatch_final_admission(
        metadata,
        issue_boundary_monotonic=10.080,
    )

    assert accepted.admitted is True
    assert accepted.reason == "exact_pre_issue_checks_passed"
    assert accepted.target_identity == "track:one"
    assert accepted.arbitration_revision == "arb:1"
    assert accepted.max_source_frame_age_ms == 70.0
    assert accepted.source_frame_age_ms == pytest.approx(60.0)
    assert accepted.diagnostics["admitted_target_count"] == 1
    assert rejected.admitted is False
    assert rejected.outcome == "cancelled_before_issue"
    assert rejected.reason == "source_frame_too_old_at_issue"
    assert rejected.source_frame_age_ms == pytest.approx(80.0)


def test_old_source_frame_can_be_revalidated_by_fresh_same_target_scene() -> None:
    metadata = _target_metadata(
        captured_at=10.0,
        max_age_ms=70.0,
        max_revalidated_age_ms=220.0,
        max_scene_observation_age_ms=80.0,
        max_target_delta_px=1.0,
    )
    latest_scene = _latest_scene(
        observed_at_ms=10_120,
        expires_at_ms=11_000,
        captured_at=10.12,
    )

    result = evaluate_output_dispatch_final_admission(
        metadata,
        issue_boundary_monotonic=10.180,
        latest_scene_state=latest_scene,
    )

    assert result.admitted is True
    assert result.reason == "fresh_scene_revalidation_grace"
    assert result.source_age_revalidated is True
    assert result.source_frame_age_ms == pytest.approx(180.0)
    assert result.scene_observation_age_ms == pytest.approx(60.0)
    audit = result.diagnostics["admitted_targets"][0]
    assert audit["latest_scene_fresh"] is True
    assert audit["target_position_delta_px"] == pytest.approx(0.0)


def test_revalidation_grace_rejects_stale_scene_or_target_drift() -> None:
    metadata = _target_metadata(
        captured_at=10.0,
        max_age_ms=70.0,
        max_revalidated_age_ms=220.0,
        max_scene_observation_age_ms=80.0,
        max_target_delta_px=1.0,
    )
    stale_scene = _latest_scene(observed_at_ms=10_000, expires_at_ms=11_000, captured_at=10.12)
    stale = evaluate_output_dispatch_final_admission(
        metadata,
        issue_boundary_monotonic=10.180,
        latest_scene_state=stale_scene,
    )
    assert stale.admitted is False
    assert stale.reason == "source_frame_too_old_at_issue"
    assert stale.scene_observation_age_ms == pytest.approx(180.0)

    moved_scene = _latest_scene(observed_at_ms=10_120, expires_at_ms=11_000, x=103.0, captured_at=10.12)
    moved = evaluate_output_dispatch_final_admission(
        metadata,
        issue_boundary_monotonic=10.180,
        latest_scene_state=moved_scene,
    )
    assert moved.admitted is False
    assert moved.reason == "source_frame_too_old_at_issue"
    assert moved.diagnostics["target_position_delta_px"] == pytest.approx(3.0)


def test_deadline_remains_hard_when_fresh_scene_revalidation_is_available() -> None:
    metadata = _target_metadata(
        captured_at=10.0,
        max_age_ms=70.0,
        deadline_ms=10_150,
        max_revalidated_age_ms=220.0,
        max_scene_observation_age_ms=80.0,
        max_target_delta_px=1.0,
    )
    latest_scene = _latest_scene(observed_at_ms=10_120, expires_at_ms=11_000, captured_at=10.12)
    result = evaluate_output_dispatch_final_admission(
        metadata,
        issue_boundary_monotonic=10.180,
        latest_scene_state=latest_scene,
    )
    assert result.admitted is False
    assert result.reason == "target_deadline_expired_at_issue"


def test_exact_issue_boundary_rejects_expired_monotonic_deadline() -> None:
    metadata = _target_metadata(captured_at=10.0, max_age_ms=1000.0, deadline_ms=10_050)
    result = evaluate_output_dispatch_final_admission(
        metadata,
        issue_boundary_monotonic=10.060,
    )

    assert result.admitted is False
    assert result.reason == "target_deadline_expired_at_issue"
    assert result.deadline_at_monotonic_ms == 10_050


def test_exact_deadline_boundary_is_expired_not_one_more_tick_valid() -> None:
    metadata = _target_metadata(captured_at=10.0, max_age_ms=1000.0, deadline_ms=10_050)
    result = evaluate_output_dispatch_final_admission(
        metadata,
        issue_boundary_monotonic=10.050,
    )

    assert result.admitted is False
    assert result.reason == "target_deadline_expired_at_issue"


def test_newer_committed_scene_can_invalidate_target_without_new_capture() -> None:
    metadata = _target_metadata(captured_at=10.0, max_age_ms=1000.0)
    latest_scene = {
        "frame_id": "later",
        "fresh": True,
        "entities": [],
        "perception": {
            "frame_manifest": {
                "captured_at_monotonic": 10.050,
            }
        },
    }
    result = evaluate_output_dispatch_final_admission(
        metadata,
        issue_boundary_monotonic=10.060,
        latest_scene_state=latest_scene,
    )

    assert result.admitted is False
    assert result.reason == "target_invalidated_by_newer_scene_at_issue"
    assert result.latest_scene_checked is True
    assert result.latest_scene_is_newer is True


class _PyAutoGui:
    PAUSE = 0.0
    FAILSAFE = False

    def __init__(self) -> None:
        self.click_calls: list[tuple[int, int]] = []

    def click(self, x: int, y: int, **_kwargs: Any) -> None:
        self.click_calls.append((int(x), int(y)))


def test_real_backend_cancels_before_issue_and_never_calls_pyautogui(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _PyAutoGui()
    monkeypatch.setitem(sys.modules, "pyautogui", fake)
    callback_moments: list[float] = []

    def reject(issue_boundary: float) -> dict[str, Any]:
        callback_moments.append(issue_boundary)
        return {
            "ok": True,
            "admitted": False,
            "outcome": "cancelled_before_issue",
            "reason": "source_frame_too_old_at_issue",
            "issue_boundary_monotonic": issue_boundary,
            "schema_version": "output_dispatch_final_admission_result_v0_1",
            "contract": OUTPUT_DISPATCH_FINAL_ADMISSION_CONTRACT,
            "real_input": False,
        }

    result = InputService().execute(
        InputRequest(
            action="mouse_click",
            backend="foreground_pyautogui",
            x=10,
            y=20,
            metadata={
                "dispatch_id": "dispatch:cancel",
                "output_transport_id": "output:test",
                "real_input_confirmed": True,
                "output_transport_settings": {"post_action_pause_ms": 0},
                **_target_metadata(),
            },
            dispatch_final_admission=reject,
        )
    )

    lifecycle = result.metadata["output_dispatch_lifecycle"]
    assert result.ok is False
    assert fake.click_calls == []
    assert len(callback_moments) == 1
    assert lifecycle["phase"] == DISPATCH_PHASE_CANCELLED_BEFORE_ISSUE
    assert lifecycle["issued_at_monotonic"] is None
    assert lifecycle["terminal"] is True
    assert result.metadata["input_not_issued"] is True
    assert result.metadata["output_dispatch_final_admission"]["reason"] == "source_frame_too_old_at_issue"
    assert _input_execution_outcome(result.to_dict(), bridge_ok=False) == "cancelled_before_issue"


@pytest.mark.parametrize(
    "decision, expected_outcome, expected_reason",
    [
        ({"ok": True, "admitted": True}, "admitted", "final_admission_admitted"),
        ({"ok": False, "admitted": False}, "cancelled_before_issue", "final_admission_rejected"),
        (
            {"ok": False, "admitted": False, "outcome": "cancelled_before_issue",
             "reason": "APPLICATION_INPUT_INTERRUPTED"},
            "cancelled_before_issue", "APPLICATION_INPUT_INTERRUPTED",
        ),
    ],
)
def test_scoped_final_admission_metadata_matches_the_same_input_attempt(
    monkeypatch: pytest.MonkeyPatch,
    decision: dict[str, Any],
    expected_outcome: str,
    expected_reason: str,
) -> None:
    fake = _PyAutoGui()
    fake.moveTo = lambda *_args, **_kwargs: None
    monkeypatch.setitem(sys.modules, "pyautogui", fake)
    service = InputService().with_dispatch_validator(
        lambda _request, _moment: dict(decision)
    )
    result = service.execute(InputRequest(
        action="mouse_click", backend="foreground_pyautogui", x=10, y=20,
        metadata={"dispatch_id": "dispatch:scoped_metadata", "real_input_confirmed": True,
                  "output_transport_settings": {"post_action_pause_ms": 0}},
    ))

    admitted = bool(decision["admitted"])
    final = result.metadata["output_dispatch_final_admission"]
    lifecycle = result.metadata["output_dispatch_lifecycle"]
    assert result.ok is admitted
    assert fake.click_calls == ([(10, 20)] if admitted else [])
    assert result.metadata["dispatch_id"] == "dispatch:scoped_metadata"
    assert lifecycle["phase"] == ("COMPLETED" if admitted else DISPATCH_PHASE_CANCELLED_BEFORE_ISSUE)
    assert (lifecycle["issued_at_monotonic"] is not None) is admitted
    assert final["admitted"] is admitted
    assert final["outcome"] == expected_outcome
    assert final["reason"] == expected_reason


def test_input_request_to_dict_never_serializes_run_scoped_validator() -> None:
    request = InputRequest(
        action="mouse_click",
        dispatch_final_admission=lambda _moment: {"admitted": True},
    )
    payload = request.to_dict()
    assert "dispatch_final_admission" not in payload


def test_intent_dispatch_admission_carries_final_policy_to_action_target() -> None:
    scene = {
        "frame_id": "7",
        "fresh": True,
        "observed_at_ms": 1000,
        "expires_at_ms": 5000,
        "coordinate_space": "window_client",
        "entities": [{
            "entity_id": "target:instance",
            "track_id": "track:target",
            "stable_identity": "track:target",
            "role": "target",
            "visible": True,
            "position": {"x": 123.0, "y": 456.0},
            "evidence_ids": ["evidence:target"],
        }],
        "perception": {"frame_manifest": {
            "frame_id": 7,
            "captured_at_monotonic": 1.0,
            "materialization_id": "run:capture",
            "source_generation": 1,
            "backend_generation": 1,
            "device_generation": 1,
            "window_generation": 1,
        }},
    }
    active_intent = {
        "intent_id": "intent:one",
        "candidate_id": "candidate:one",
        "intent_kind": "semantic.handle_target",
        "priority": 100,
        "utility": 0.0,
        "created_at_ms": 1000,
        "expires_at_ms": 2000,
        "deadline_at_monotonic_ms": 1800,
        "target_ref": {
            "entity_id": "target:instance",
            "track_id": "track:target",
        },
        "scene_identity": {
            "materialization_id": "run:capture",
            "source_generation": 1,
            "backend_generation": 1,
            "device_generation": 1,
            "window_generation": 1,
            "coordinate_space": "window_client",
            "frame_id": "7",
        },
        "arbitration_revision": "arb:one",
        "retention_policy": "target_must_be_present",
        "target_bound": True,
        "semantic_kind": "level1",
    }
    admission = admit_intent_dispatch(
        active_intent,
        scene,
        now_ms=1060,
        expected_arbitration_revision="arb:one",
        max_source_frame_age_ms=70.0,
        max_revalidated_source_frame_age_ms=220.0,
        max_scene_observation_age_ms=80.0,
        max_target_revalidation_delta_px=2.0,
    )

    assert admission.admitted is True
    assert admission.action_target is not None
    meta = admission.action_target["metadata"]
    policy = meta["dispatch_final_admission"]
    assert meta["source_frame_captured_at_monotonic"] == 1.0
    assert meta["max_dispatch_source_frame_age_ms"] == 70.0
    assert policy["required"] is True
    assert policy["deadline_at_monotonic_ms"] == 1800
    assert policy["arbitration_revision"] == "arb:one"
    assert policy["target_identity"] == "track:target"
    assert policy["max_revalidated_source_frame_age_ms"] == 220.0
    assert policy["max_scene_observation_age_ms"] == 80.0
    assert policy["max_target_revalidation_delta_px"] == 2.0
    assert policy["scene_observed_at_ms"] == 1000

    final = evaluate_output_dispatch_final_admission(
        {"action_target": admission.action_target},
        issue_boundary_monotonic=1.060,
    )
    assert final.admitted is True
    assert final.deadline_at_monotonic_ms == 1800
    assert final.target_identity == "track:target"
    assert final.arbitration_revision == "arb:one"
    assert final.to_dict()["deadline_at_monotonic_ms"] == policy["deadline_at_monotonic_ms"]


def test_anchored_deadline_does_not_drift_candidate_to_exact_issue_receipt() -> None:
    scene = {
        "frame_id": "8",
        "fresh": True,
        "observed_at_ms": 1050,
        "expires_at_ms": 5000,
        "coordinate_space": "window_client",
        "entities": [{
            "entity_id": "target:anchored",
            "track_id": "track:anchored",
            "stable_identity": "track:anchored",
            "role": "target",
            "visible": True,
            "first_seen_ms": 1000,
            "last_seen_ms": 1050,
            "confidence": 0.95,
            "position": {"x": 123.0, "y": 456.0},
        }],
        "perception": {"frame_manifest": {
            "frame_id": 8,
            "captured_at_monotonic": 1.0,
            "materialization_id": "run:capture",
            "source_generation": 1,
            "backend_generation": 1,
            "device_generation": 1,
            "window_generation": 1,
            "coordinate_space": "window_client",
        }},
    }
    rules = [{
        "rule_id": "anchored",
        "for_each": {"path": "entities", "as": "entity"},
        "candidate": {
            "intent_kind": "semantic.handle_target",
            "priority": 100,
            "deadline_anchor_path": "entity.first_seen_ms",
            "deadline_offset_ms": 800,
            "deadline_anchor_required": True,
        },
    }]
    evaluation = evaluate_declarative_candidate_rules(scene, rules, now_ms=1050)
    arbitration = arbitrate_intent_candidates(
        evaluation.candidates,
        now_ms=1050,
        current_scene_state=scene,
    )
    assert arbitration.active_intent is not None
    admission = admit_intent_dispatch(
        arbitration.active_intent,
        scene,
        now_ms=1060,
        expected_arbitration_revision=arbitration.arbitration_revision,
        max_source_frame_age_ms=70.0,
    )
    assert admission.action_target is not None
    final = evaluate_output_dispatch_final_admission(
        {"action_target": admission.action_target},
        issue_boundary_monotonic=1.060,
    )

    expected_deadline = 1800
    assert evaluation.candidates[0].deadline_at_monotonic_ms == expected_deadline
    assert arbitration.active_intent.deadline_at_monotonic_ms == expected_deadline
    assert admission.action_target["metadata"]["deadline_at_monotonic_ms"] == expected_deadline
    assert admission.action_target["metadata"]["dispatch_final_admission"]["deadline_at_monotonic_ms"] == expected_deadline
    assert final.deadline_at_monotonic_ms == expected_deadline
    assert final.to_dict()["deadline_at_monotonic_ms"] == expected_deadline


def test_all_input_nodes_expose_cancelled_before_issue_exec_port() -> None:
    registry = default_registry()
    input_specs = [
        spec for spec in registry.all()
        if "input_action" in set(spec.capabilities or [])
    ]
    assert input_specs
    for spec in input_specs:
        output_names = {port.name for port in spec.outputs}
        assert "cancelled_before_issue" in output_names, spec.spec_id


def test_closure_blueprint_routes_cancelled_before_issue_back_to_wait() -> None:
    path = Path(__file__).resolve().parents[1] / "examples" / "intent_arbitration_observatory_wgc_v4332_hotfix9.blueprint_v2.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert any(
        edge.get("src_node") == "mouse_click"
        and edge.get("src_port") == "cancelled_before_issue"
        and edge.get("dst_node") == "wait"
        for edge in payload["edges"]
    )


def test_pure_admission_and_exact_issue_budgets_are_independent() -> None:
    scene = {
        "frame_id": "7",
        "fresh": True,
        "observed_at_ms": 1000,
        "expires_at_ms": 5000,
        "coordinate_space": "window_client",
        "entities": [{
            "entity_id": "target:instance",
            "track_id": "track:target",
            "stable_identity": "track:target",
            "role": "target",
            "visible": True,
            "position": {"x": 123.0, "y": 456.0},
        }],
        "perception": {"frame_manifest": {
            "frame_id": 7,
            "captured_at_monotonic": 1.0,
            "materialization_id": "run:capture",
            "source_generation": 1,
            "backend_generation": 1,
            "device_generation": 1,
            "window_generation": 1,
            "coordinate_space": "window_client",
        }},
    }
    active_intent = {
        "intent_id": "intent:one",
        "candidate_id": "candidate:one",
        "intent_kind": "semantic.handle_target",
        "priority": 100,
        "utility": 0.0,
        "created_at_ms": 1000,
        "expires_at_ms": 3000,
        "deadline_at_monotonic_ms": 2800,
        "target_ref": {"entity_id": "target:instance", "track_id": "track:target"},
        "scene_identity": {
            "materialization_id": "run:capture",
            "source_generation": 1,
            "backend_generation": 1,
            "device_generation": 1,
            "window_generation": 1,
            "coordinate_space": "window_client",
            "frame_id": "7",
        },
        "arbitration_revision": "arb:one",
        "retention_policy": "target_must_be_present",
        "target_bound": True,
        "semantic_kind": "level1",
    }
    admission = admit_intent_dispatch(
        active_intent,
        scene,
        now_ms=1150,
        max_source_frame_age_ms=0.0,
        max_issue_source_frame_age_ms=130.0,
    )

    assert admission.admitted is True
    assert admission.action_target is not None
    assert admission.diagnostics["max_source_frame_age_ms"] == 0.0
    assert admission.diagnostics["max_issue_source_frame_age_ms"] == 130.0
    assert admission.action_target["metadata"]["dispatch_final_admission"]["max_source_frame_age_ms"] == 130.0


def test_input_service_enforces_serialized_final_policy_without_run_scoped_callback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _PyAutoGui()
    monkeypatch.setitem(sys.modules, "pyautogui", fake)
    metadata = _target_metadata(captured_at=1.0, max_age_ms=1.0)
    metadata.update({
        "dispatch_id": "dispatch:auto",
        "output_transport_id": "output:auto",
        "real_input_confirmed": True,
        "output_transport_settings": {"post_action_pause_ms": 0},
    })

    result = InputService().execute(
        InputRequest(
            action="mouse_click",
            backend="foreground_pyautogui",
            x=10,
            y=20,
            metadata=metadata,
        )
    )

    assert result.ok is False
    assert fake.click_calls == []
    assert result.metadata["dispatch_phase"] == DISPATCH_PHASE_CANCELLED_BEFORE_ISSUE
    assert result.metadata["output_dispatch_final_admission"]["reason"] == "source_frame_too_old_at_issue"


def _priority_revalidation_scene(*, frame_id: int, captured_at: float, include_level3: bool) -> dict[str, Any]:
    entities = [
        {
            "entity_id": "entity:normal",
            "track_id": "track:normal",
            "stable_identity": "track:normal",
            "visible": True,
            "confidence": 0.95,
            "first_seen_ms": 10_000,
            "position": {"x": 100.0, "y": 200.0},
            "source_observer_ids": ["normal_targets"],
        }
    ]
    if include_level3:
        entities.append(
            {
                "entity_id": "entity:level3",
                "track_id": "track:level3",
                "stable_identity": "track:level3",
                "visible": True,
                "confidence": 0.99,
                "first_seen_ms": 10_040,
                "position": {"x": 300.0, "y": 400.0},
                "source_observer_ids": ["level3_targets"],
            }
        )
    return {
        "frame_id": str(frame_id),
        "fresh": True,
        "observed_at_ms": int(round(captured_at * 1000.0)),
        "expires_at_ms": int(round(captured_at * 1000.0)) + 1000,
        "coordinate_space": "window_client",
        "entities": entities,
        "perception": {
            "frame_manifest": {
                "frame_id": frame_id,
                "captured_at_monotonic": captured_at,
                "materialization_id": "run:priority-revalidation",
                "source_generation": 1,
                "backend_generation": 1,
                "device_generation": 1,
                "window_generation": 1,
                "coordinate_space": "window_client",
            }
        },
    }


def _priority_revalidation_rules() -> list[dict[str, Any]]:
    return [
        {
            "rule_id": "normal",
            "for_each": {
                "path": "entities",
                "as": "entity",
                "where": [
                    {
                        "path": "entity.source_observer_ids",
                        "operator": "contains",
                        "expected": "normal_targets",
                    }
                ],
            },
            "candidate": {
                "intent_kind": "semantic.click_target",
                "semantic_kind": "normal",
                "priority": 10,
                "retention_policy": "target_must_be_present",
            },
        },
        {
            "rule_id": "level3",
            "for_each": {
                "path": "entities",
                "as": "entity",
                "where": [
                    {
                        "path": "entity.source_observer_ids",
                        "operator": "contains",
                        "expected": "level3_targets",
                    }
                ],
            },
            "candidate": {
                "intent_kind": "semantic.click_target",
                "semantic_kind": "level3",
                "priority": 300,
                "retention_policy": "target_must_be_present",
            },
        },
    ]


def _priority_revalidation_admission() -> tuple[dict[str, Any], dict[str, Any]]:
    initial_scene = _priority_revalidation_scene(
        frame_id=1,
        captured_at=10.0,
        include_level3=False,
    )
    rules = _priority_revalidation_rules()
    evaluation = evaluate_declarative_candidate_rules(
        initial_scene,
        rules,
        now_ms=10_000,
        default_candidate_ttl_ms=800,
    )
    arbitration = arbitrate_intent_candidates(
        evaluation.candidates,
        now_ms=10_000,
        current_scene_state=initial_scene,
    )
    assert arbitration.active_intent is not None
    evaluation_payload = evaluation.to_dict()
    evaluation_payload["revalidation_context"] = {
        "schema_version": "declarative_candidate_revalidation_context_v0_1",
        "contract": "saved_rules_exact_pre_issue_priority_revalidation_v0_1",
        "evaluator_op": "declarative_candidate_evaluator",
        "rules": rules,
        "default_candidate_ttl_ms": 800,
        "source_node_id": "candidates",
        "business_intent_names_hardcoded": False,
    }
    admission = admit_intent_dispatch(
        arbitration.active_intent,
        initial_scene,
        now_ms=10_010,
        expected_arbitration_revision=arbitration.arbitration_revision,
        candidate_revalidation_context=evaluation_payload["revalidation_context"],
        require_latest_priority_revalidation=True,
        max_issue_source_frame_age_ms=1000.0,
    )
    assert admission.admitted is True
    assert admission.action_target is not None
    return admission.action_target, evaluation_payload


def _canonical_rank_revalidation_case(
    *,
    selected_deadline_ms: int,
    challenger_deadline_ms: int,
    selected_utility: int = 0,
    challenger_utility: int = 0,
    selected_confidence: float = 0.5,
    challenger_confidence: float = 0.5,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    rules = _priority_revalidation_rules()
    normal_rule = next(item for item in rules if item["rule_id"] == "normal")
    challenger_rule = next(item for item in rules if item["rule_id"] == "level3")
    normal_rule["candidate"].update(
        {
            "priority": 100,
            "utility": selected_utility,
            "confidence": selected_confidence,
            "deadline_at_monotonic_ms": selected_deadline_ms,
        }
    )
    challenger_rule["candidate"].update(
        {
            "priority": 100,
            "utility": challenger_utility,
            "confidence": challenger_confidence,
            "deadline_at_monotonic_ms": challenger_deadline_ms,
        }
    )
    initial_scene = _priority_revalidation_scene(
        frame_id=1,
        captured_at=10.0,
        include_level3=False,
    )
    initial_evaluation = evaluate_declarative_candidate_rules(
        initial_scene,
        rules,
        now_ms=10_000,
        default_candidate_ttl_ms=800,
    )
    initial_arbitration = arbitrate_intent_candidates(
        initial_evaluation.candidates,
        now_ms=10_000,
        current_scene_state=initial_scene,
    )
    assert initial_arbitration.active_intent is not None
    assert initial_arbitration.active_intent.target_identity == "track:normal"
    revalidation_context = {
        "schema_version": "declarative_candidate_revalidation_context_v0_1",
        "contract": "saved_rules_exact_pre_issue_priority_revalidation_v0_1",
        "evaluator_op": "declarative_candidate_evaluator",
        "rules": rules,
        "default_candidate_ttl_ms": 800,
        "source_node_id": "candidates",
        "business_intent_names_hardcoded": False,
    }
    admission = admit_intent_dispatch(
        initial_arbitration.active_intent,
        initial_scene,
        now_ms=10_010,
        expected_arbitration_revision=initial_arbitration.arbitration_revision,
        candidate_revalidation_context=revalidation_context,
        require_latest_priority_revalidation=True,
        max_issue_source_frame_age_ms=1000.0,
    )
    assert admission.admitted is True
    assert admission.action_target is not None

    latest_scene = _priority_revalidation_scene(
        frame_id=2,
        captured_at=10.05,
        include_level3=True,
    )
    latest_evaluation = evaluate_declarative_candidate_rules(
        latest_scene,
        rules,
        now_ms=10_050,
        default_candidate_ttl_ms=800,
    )
    latest_arbitration = arbitrate_intent_candidates(
        latest_evaluation.candidates,
        now_ms=10_050,
        current_scene_state=latest_scene,
    )
    return admission.action_target, latest_scene, latest_arbitration.to_dict()


def test_exact_pre_issue_revalidation_cancels_when_newer_scene_has_higher_priority_candidate() -> None:
    action_target, _ = _priority_revalidation_admission()
    latest_scene = _priority_revalidation_scene(
        frame_id=2,
        captured_at=10.05,
        include_level3=True,
    )

    result = evaluate_output_dispatch_final_admission(
        {"action_target": action_target},
        issue_boundary_monotonic=10.06,
        latest_scene_state=latest_scene,
    )

    assert result.admitted is False
    assert result.reason == "higher_priority_candidate_available_at_issue"
    assert result.latest_scene_checked is True
    assert result.latest_scene_is_newer is True
    assert result.diagnostics["selected_priority"] == 10
    assert result.diagnostics["highest_latest_priority"] == 300
    assert result.diagnostics["higher_priority_candidate_count"] == 1
    assert result.diagnostics["higher_priority_candidates"][0]["target_identity"] == "track:level3"


def test_exact_issue_soft_rank_earlier_deadline_does_not_hard_preempt_equal_priority() -> None:
    action_target, latest_scene, latest_arbitration = _canonical_rank_revalidation_case(
        selected_deadline_ms=10_500,
        challenger_deadline_ms=10_300,
        selected_utility=10,
        challenger_utility=10,
    )
    assert latest_arbitration["selected_candidate_id"].endswith(":track:level3")

    result = evaluate_output_dispatch_final_admission(
        {"action_target": action_target},
        issue_boundary_monotonic=10.06,
        latest_scene_state=latest_scene,
    )

    # A normal fresh arbitration prefers the earlier-deadline challenger, but
    # exact-issue admission is intentionally a hard-priority brake. Equal
    # priority soft ranking may influence the next arbitration cycle; it must not
    # revoke an already admitted input.
    assert result.admitted is True
    assert result.reason == "exact_pre_issue_checks_passed"
    audit = result.diagnostics["admitted_targets"][0]
    assert audit["selected_priority"] == 100
    assert audit["higher_priority_candidate_count"] == 0
    assert audit["canonical_candidate_ranking_used"] is True
    assert audit["outranking_candidate_count"] == 1
    assert audit["soft_outranking_candidate_count"] == 1
    assert audit["hard_preemption_rule"] == "strict_priority_only"


def test_exact_issue_soft_rank_higher_utility_does_not_hard_preempt_equal_priority() -> None:
    action_target, latest_scene, latest_arbitration = _canonical_rank_revalidation_case(
        selected_deadline_ms=10_500,
        challenger_deadline_ms=10_500,
        selected_utility=10,
        challenger_utility=20,
    )
    assert latest_arbitration["selected_candidate_id"].endswith(":track:level3")

    result = evaluate_output_dispatch_final_admission(
        {"action_target": action_target},
        issue_boundary_monotonic=10.06,
        latest_scene_state=latest_scene,
    )

    assert result.admitted is True
    assert result.reason == "exact_pre_issue_checks_passed"
    audit = result.diagnostics["admitted_targets"][0]
    assert audit["higher_priority_candidate_count"] == 0
    assert audit["canonical_candidate_ranking_used"] is True
    assert audit["outranking_candidate_count"] == 1
    assert audit["soft_outranking_candidate_count"] == 1
    assert audit["hard_preemption_rule"] == "strict_priority_only"


def test_exact_issue_does_not_let_higher_utility_override_arbiter_deadline_order() -> None:
    action_target, latest_scene, latest_arbitration = _canonical_rank_revalidation_case(
        selected_deadline_ms=10_300,
        challenger_deadline_ms=10_500,
        selected_utility=10,
        challenger_utility=999,
    )
    assert latest_arbitration["selected_candidate_id"].endswith(":track:normal")

    result = evaluate_output_dispatch_final_admission(
        {"action_target": action_target},
        issue_boundary_monotonic=10.06,
        latest_scene_state=latest_scene,
    )

    assert result.admitted is True
    assert result.reason == "exact_pre_issue_checks_passed"
    audit = result.diagnostics["admitted_targets"][0]
    assert audit["canonical_candidate_ranking_used"] is True
    assert audit["outranking_candidate_count"] == 0
    assert audit["soft_outranking_candidate_count"] == 0
    assert audit["hard_preemption_rule"] == "strict_priority_only"


def test_distinct_same_generation_frame_with_equal_capture_timestamp_still_revalidates_priority() -> None:
    action_target, _ = _priority_revalidation_admission()
    latest_scene = _priority_revalidation_scene(
        frame_id=2,
        captured_at=10.0,
        include_level3=True,
    )

    result = evaluate_output_dispatch_final_admission(
        {"action_target": action_target},
        issue_boundary_monotonic=10.06,
        latest_scene_state=latest_scene,
    )

    assert result.admitted is False
    assert result.reason == "higher_priority_candidate_available_at_issue"
    assert result.latest_scene_checked is True
    assert result.latest_scene_is_newer is True
    assert result.diagnostics["higher_priority_candidate_count"] == 1


def test_exact_pre_issue_revalidation_allows_newer_scene_without_higher_priority_candidate() -> None:
    action_target, _ = _priority_revalidation_admission()
    latest_scene = _priority_revalidation_scene(
        frame_id=2,
        captured_at=10.05,
        include_level3=False,
    )

    result = evaluate_output_dispatch_final_admission(
        {"action_target": action_target},
        issue_boundary_monotonic=10.06,
        latest_scene_state=latest_scene,
    )

    assert result.admitted is True
    assert result.reason == "exact_pre_issue_checks_passed"
    audit = result.diagnostics["admitted_targets"][0]
    assert audit["priority_revalidation_required"] is True
    assert audit["priority_revalidation_checked"] is True
    assert audit["higher_priority_candidate_count"] == 0


def test_pure_admission_rejects_required_priority_revalidation_without_saved_context() -> None:
    initial_scene = _priority_revalidation_scene(
        frame_id=1,
        captured_at=10.0,
        include_level3=False,
    )
    evaluation = evaluate_declarative_candidate_rules(
        initial_scene,
        _priority_revalidation_rules(),
        now_ms=10_000,
    )
    arbitration = arbitrate_intent_candidates(
        evaluation.candidates,
        now_ms=10_000,
        current_scene_state=initial_scene,
    )
    assert arbitration.active_intent is not None

    admission = admit_intent_dispatch(
        arbitration.active_intent,
        initial_scene,
        now_ms=10_010,
        expected_arbitration_revision=arbitration.arbitration_revision,
        candidate_revalidation_context={},
        require_latest_priority_revalidation=True,
        max_issue_source_frame_age_ms=1000.0,
    )

    assert admission.admitted is False
    assert admission.reason == "priority_revalidation_context_missing"



def test_same_scene_uses_direct_nonblocking_path_without_priority_revalidation() -> None:
    action_target, _ = _priority_revalidation_admission()
    same_scene = _priority_revalidation_scene(
        frame_id=1,
        captured_at=10.0,
        include_level3=False,
    )

    result = evaluate_output_dispatch_final_admission(
        {"action_target": action_target},
        issue_boundary_monotonic=10.04,
        latest_scene_state=same_scene,
    )

    assert result.admitted is True
    assert result.outcome == "admitted"
    assert result.reason == "exact_pre_issue_checks_passed"
    assert result.latest_scene_checked is True
    assert result.latest_scene_is_newer is False
    audit = result.diagnostics["admitted_targets"][0]
    assert audit["priority_revalidation_configured"] is True
    assert audit["priority_revalidation_required"] is False
    assert audit["priority_revalidation_checked"] is False
    assert audit["blocking_wait_performed"] is False


def test_newer_scene_suppresses_lower_priority_when_higher_target_is_expired_but_visible() -> None:
    action_target, _ = _priority_revalidation_admission()
    policy = action_target["metadata"]["dispatch_final_admission"]
    rules = policy["priority_revalidation"]["revalidation_context"]["rules"]
    level3_rule = next(item for item in rules if item["rule_id"] == "level3")
    level3_rule["candidate"].update(
        {
            "deadline_anchor_path": "entity.first_seen_ms",
            "deadline_offset_ms": 40,
            "deadline_anchor_required": True,
        }
    )
    latest_scene = _priority_revalidation_scene(
        frame_id=2,
        captured_at=10.05,
        include_level3=True,
    )

    result = evaluate_output_dispatch_final_admission(
        {"action_target": action_target},
        issue_boundary_monotonic=10.10,
        latest_scene_state=latest_scene,
    )

    assert result.admitted is False
    assert result.reason == "higher_priority_expired_visible_suppression_at_issue"
    assert result.diagnostics["higher_priority_candidate_count"] == 0
    assert result.diagnostics["expired_visible_suppression_count"] == 1
    suppression = result.diagnostics["expired_visible_suppressions"][0]
    assert suppression["target_identity"] == "track:level3"
    assert suppression["suppression_reason"] == "candidate_deadline_expired_but_target_visible"


class _NoDispatchInputService:
    def __init__(self) -> None:
        self.requests: list[InputRequest] = []

    def execute(self, request: InputRequest) -> InputResult:
        self.requests.append(request)
        return InputResult(
            ok=True,
            action=request.action,
            backend=request.backend,
            dry_run=True,
            metadata=dict(request.metadata),
        )


def test_normal_dispatch_never_calls_fresh_scene_awaiter_and_uses_exact_issue_peek() -> None:
    action_target, _ = _priority_revalidation_admission()
    now = time.monotonic()
    action_target["metadata"]["source_frame_captured_at_monotonic"] = now - 0.01
    policy_payload = action_target["metadata"]["dispatch_final_admission"]
    policy_payload["source_frame_captured_at_monotonic"] = now - 0.01
    policy_payload["max_source_frame_age_ms"] = 1000.0
    same_scene = _priority_revalidation_scene(
        frame_id=1,
        captured_at=now - 0.01,
        include_level3=False,
    )
    policy = SupervisedDesktopIOPolicy.from_dict(
        {
            "schema": "supervised_desktop_io_policy_resource_v0_1",
            "policy_id": "priority-revalidation-direct",
            "mode": "supervised_broad_desktop_real",
            "capture_scope": "virtual_desktop",
            "allowed_actions": ["mouse_click"],
            "allowed_coordinate_spaces": ["window_client"],
            "max_actions": 5,
            "max_total_duration_ms": 10_000,
            "max_actions_per_second": 20,
            "max_action_burst": 2,
            "max_target_age_ms": 5_000,
            "require_fresh_action_target": True,
            "require_operator_presence": True,
            "require_emergency_stop": True,
            "allow_human_takeover": True,
        }
    )

    class _ExactIssueAwareInputService:
        def __init__(self) -> None:
            self.requests: list[InputRequest] = []

        def backend_spec(self, backend_id: str):
            return InputService().backend_spec(backend_id)

        def execute(self, request: InputRequest) -> InputResult:
            self.requests.append(request)
            assert request.dispatch_final_admission is not None
            final = request.dispatch_final_admission(time.monotonic())
            payload = final.to_dict() if hasattr(final, "to_dict") else dict(final)
            if not payload["admitted"]:
                return InputResult(
                    ok=False,
                    action=request.action,
                    backend=request.backend,
                    dry_run=True,
                    error=f"OUTPUT_DISPATCH_CANCELLED_BEFORE_ISSUE:{payload['reason']}",
                    metadata={**dict(request.metadata), "output_dispatch_final_admission": payload},
                )
            return InputResult(
                ok=True,
                action=request.action,
                backend=request.backend,
                dry_run=True,
                metadata={**dict(request.metadata), "output_dispatch_final_admission": payload},
            )

    service = _ExactIssueAwareInputService()
    runtime = SupervisedDesktopInputRuntime(
        resource_id="policy",
        policy=policy,
        authorization=None,
        run_id="priority-revalidation-direct",
        real_input=False,
        input_service=service,
        backend_id="dry_run",
        output_transport_id="output:priority-revalidation-direct",
        output_transport={
            "transport_id": "output:priority-revalidation-direct",
            "backend_id": "dry_run",
            "settings": {"post_action_pause_ms": 0},
        },
        owner="owner",
        now_ms=lambda: int(time.time() * 1000.0),
        latest_scene_state_peek=lambda: same_scene,
        fresh_scene_state_awaiter=lambda **_kwargs: (_ for _ in ()).throw(
            AssertionError("normal path must not await a second SceneState")
        ),
    )
    node = SimpleNamespace(
        op="mouse_click",
        params={
            "x": int(action_target["x"]),
            "y": int(action_target["y"]),
            "button": "left",
            "coordinate_space": "window_client",
            "__output_metadata": {"action_target": action_target},
        },
    )

    result = runtime.execute(node, None)

    assert result.ok is True
    assert len(service.requests) == 1
    assert runtime.ownership.clean is True
    assert runtime.action_count == 1
    assert runtime.priority_revalidation_wait_count == 0
    assert runtime.dispatch_final_admission_count == 1
    final = runtime.last_dispatch_final_admission
    assert final["admitted"] is True
    audit = final["diagnostics"]["admitted_targets"][0]
    assert audit["priority_revalidation_configured"] is True
    assert audit["priority_revalidation_required"] is False
    assert audit["priority_revalidation_checked"] is False
    assert audit["blocking_wait_performed"] is False



def test_keyboard_nodes_expose_optional_action_target_for_dispatch_admission() -> None:
    registry = default_registry()
    for spec_id in ("input.key_press", "input.key_down", "input.key_up"):
        spec = registry.get(spec_id)
        target = next((port for port in spec.inputs if port.name == "target"), None)
        assert target is not None, spec_id
        assert target.port_type == "action_target"
        assert target.layer == "data"
        assert target.required is False
        assert "action_target_consumer" in spec.capabilities


def test_keyboard_key_down_uses_same_exact_issue_priority_revalidation_and_rolls_back_ownership(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    action_target, _ = _priority_revalidation_admission()
    now = time.monotonic()
    action_target["created_at"] = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime())
    action_target["metadata"]["source_frame_captured_at_monotonic"] = now - 0.01
    policy_payload = action_target["metadata"]["dispatch_final_admission"]
    policy_payload["source_frame_captured_at_monotonic"] = now - 0.01
    policy_payload["max_source_frame_age_ms"] = 1000.0
    latest_scene = _priority_revalidation_scene(
        frame_id=2,
        captured_at=now,
        include_level3=True,
    )
    policy = SupervisedDesktopIOPolicy.from_dict(
        {
            "schema": "supervised_desktop_io_policy_resource_v0_1",
            "policy_id": "keyboard-priority-revalidation",
            "mode": "supervised_broad_desktop_real",
            "capture_scope": "virtual_desktop",
            "allowed_actions": ["key_down"],
            "allowed_coordinate_spaces": ["window_client"],
            "max_actions": 5,
            "max_total_duration_ms": 10_000,
            "max_actions_per_second": 20,
            "max_action_burst": 2,
            "max_target_age_ms": 5_000,
            "require_fresh_action_target": True,
            "require_operator_presence": True,
            "require_emergency_stop": True,
            "allow_human_takeover": True,
        }
    )

    fake = _PyAutoGui()
    monkeypatch.setitem(sys.modules, "pyautogui", fake)
    service = InputService()
    runtime = SupervisedDesktopInputRuntime(
        resource_id="policy",
        policy=policy,
        authorization=None,
        run_id="keyboard-priority-revalidation",
        real_input=True,
        input_service=service,
        backend_id="foreground_pyautogui",
        output_transport_id="output:keyboard-priority-revalidation",
        output_transport={
            "transport_id": "output:keyboard-priority-revalidation",
            "backend_id": "foreground_pyautogui",
            "settings": {"post_action_pause_ms": 0},
        },
        owner="keyboard-owner",
        now_ms=lambda: int(time.time() * 1000.0),
        latest_scene_state_peek=lambda: latest_scene,
    )
    node = SimpleNamespace(
        op="key_down",
        params={
            "key": "d",
            "coordinate_space": "window_client",
            "__output_metadata": {"action_target": action_target},
        },
    )

    result = runtime.execute(node, None)

    assert result.ok is False
    result_metadata = result.input_result["metadata"]
    assert result_metadata["dispatch_phase"] == DISPATCH_PHASE_CANCELLED_BEFORE_ISSUE
    assert result_metadata["input_not_issued"] is True
    assert result_metadata["output_dispatch_lifecycle"]["issued_at_monotonic"] is None
    assert result_metadata["output_dispatch_final_admission"]["reason"] == "higher_priority_candidate_available_at_issue"
    assert fake.click_calls == []
    assert runtime.dispatch_final_admission_count == 1
    assert runtime.dispatch_final_admission_cancelled_count == 1
    assert runtime.ownership.clean is True
    assert runtime.ownership.held_keys == set()
