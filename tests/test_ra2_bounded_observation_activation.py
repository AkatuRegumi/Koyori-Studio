from __future__ import annotations

import ast
from pathlib import Path
from types import SimpleNamespace

from automation_studio.cognition_activation_ingress import CognitionActivationIngress
from automation_studio.learned_capability_registry import LearnedCapabilityRegistryResult
from automation_studio.resident_cognition_observation_activation import (
    RA2_OBSERVATION_ACTIVATION_FAILED,
    RA2_OBSERVATION_REQUEST_RETAINED,
    ResidentRA2BoundedObservationActivation,
)
from automation_studio.resident_local_control import (
    CONTROL_COGNITION_AMBIGUITY,
    ResidentLocalControlServer,
)
from automation_studio.strategy_memory import STRATEGY_MEMORY_SNAPSHOT_SCHEMA


ROOT = Path(__file__).resolve().parents[1]


class EmptyRegistry:
    def __init__(self) -> None:
        self.calls = 0

    def query(self, query, *, ensure_current=True):
        self.calls += 1
        return LearnedCapabilityRegistryResult(
            query_id=query.query_id,
            registry_revision="registry.ra2-observation.1",
            matches=(),
        )


def _strategy_snapshot() -> dict:
    return {
        "schema": STRATEGY_MEMORY_SNAPSHOT_SCHEMA,
        "revision": 1,
        "captured_at_ns": 1,
        "performance": [],
        "episode_count": 0,
        "snapshot_hash": "sha256:" + "a" * 64,
        "snapshot_id": "strategy.snapshot.ra2-observation",
    }


def _scene(frame: int, *, confidence: float = 0.2, fresh: bool = True) -> dict:
    return {
        "frame_id": f"frame-{frame}",
        "coordinate_space": "screen",
        "observed_at_ms": 10_000 + frame,
        "fresh": fresh,
        "confidence_summary": {"decision_confidence": confidence},
        "perception": {
            "frame_manifest": {
                "frame_id": f"frame-{frame}",
                "materialization_id": f"mat-{frame}",
                "source_generation": frame,
                "backend_generation": 1,
                "device_generation": 1,
                "window_generation": 1,
                "coordinate_space": "screen",
                "captured_at_monotonic": 100.0 + frame,
            },
            "conflict_summary": {"conflicts": [], "held_count": 0, "rejected_count": 0},
        },
    }


def _ingress(registry: EmptyRegistry | None = None) -> tuple[CognitionActivationIngress, EmptyRegistry]:
    actual = registry or EmptyRegistry()
    return (
        CognitionActivationIngress(
            capability_registry=actual,
            strategy_snapshot_provider=_strategy_snapshot,
        ),
        actual,
    )


class RecordingObservationProvider:
    def __init__(self, result) -> None:
        self.result = result
        self.calls = 0

    def __call__(self):
        self.calls += 1
        return self.result


def test_ra2_request_observation_activates_exactly_one_fresh_scene_then_brand_new_ra2() -> None:
    ingress, registry = _ingress()
    provider = RecordingObservationProvider(
        {
            "ok": True,
            "reason": "OBSERVATION_FRESH_CYCLE_OK",
            "observation_session_id": "resident-session-1",
            "scene_state": _scene(2, confidence=0.95, fresh=True),
        }
    )
    mediator = ResidentRA2BoundedObservationActivation(
        cognition_ingress=ingress,
        fresh_observation_provider=provider,
    )

    result = mediator.activate(
        scene_state=_scene(1, confidence=0.2, fresh=False),
        goal_ref="goal:inspect",
        subject_ref="scene:current",
        semantic_terms=("inspect",),
    )

    payload = result.to_dict()
    assert provider.calls == 1
    assert payload["observation_requested"] is True
    assert payload["observation_performed"] is True
    assert payload["observation_attempt_count"] == 1
    assert payload["fresh_scene_verified"] is True
    assert payload["ra2_reactivation_count"] == 1
    assert payload["initial_activation"]["ra2_result"]["disposition"] == "REQUEST_OBSERVATION"
    assert payload["reactivation"]["ra2_result"]["disposition"] == "NO_ACTION"
    assert payload["ra2_result"]["disposition"] == "NO_ACTION"
    assert payload["capture_authority"] is False
    assert payload["framelease_authority"] is False
    assert payload["execution_authority"] is False
    assert payload["arbiter_submission"] is False
    assert payload["automatic_retry"] is False
    assert payload["background_thread_present"] is False
    assert registry.calls == 0


def test_ra2_observation_same_scene_fails_closed_without_reactivation_or_retry() -> None:
    ingress, _registry = _ingress()
    same = _scene(10, confidence=0.2, fresh=False)
    provider = RecordingObservationProvider(
        {
            "ok": True,
            "reason": "OBSERVATION_FRESH_CYCLE_OK",
            "observation_session_id": "resident-session-2",
            "scene_state": dict(same),
        }
    )
    mediator = ResidentRA2BoundedObservationActivation(
        cognition_ingress=ingress,
        fresh_observation_provider=provider,
    )

    result = mediator.activate(
        scene_state=same,
        goal_ref="goal:inspect",
        subject_ref="scene:current",
    )
    payload = result.to_dict()
    assert provider.calls == 1
    assert payload["ok"] is False
    assert payload["reason"].startswith(f"{RA2_OBSERVATION_ACTIVATION_FAILED}:RA2_OBSERVATION_SCENE_NOT_FRESH")
    assert payload["ra2_reactivation_count"] == 0
    assert payload["observation_attempt_count"] == 1
    assert ingress.health()["ra2_activation_count"] == 1


def test_ra2_fresh_observation_can_still_be_ambiguous_but_never_requests_second_observation() -> None:
    ingress, registry = _ingress()
    provider = RecordingObservationProvider(
        {
            "ok": True,
            "reason": "OBSERVATION_FRESH_CYCLE_OK",
            "observation_session_id": "resident-session-3",
            "scene_state": _scene(21, confidence=0.2, fresh=True),
        }
    )
    mediator = ResidentRA2BoundedObservationActivation(
        cognition_ingress=ingress,
        fresh_observation_provider=provider,
    )

    result = mediator.activate(
        scene_state=_scene(20, confidence=0.2, fresh=False),
        goal_ref="goal:inspect",
        subject_ref="scene:current",
        semantic_terms=("inspect",),
    )
    payload = result.to_dict()
    assert provider.calls == 1
    assert payload["ra2_reactivation_count"] == 1
    assert payload["ra2_result"]["disposition"] == "QUERY_CAPABILITY_REGISTRY"
    assert payload["observation_budget_exhausted"] is True
    assert registry.calls == 1


def test_ra2_preconsumed_observation_budget_retains_request_without_provider_call() -> None:
    ingress, _registry = _ingress()
    provider = RecordingObservationProvider({"ok": False})
    mediator = ResidentRA2BoundedObservationActivation(
        cognition_ingress=ingress,
        fresh_observation_provider=provider,
    )
    result = mediator.activate(
        scene_state=_scene(30, confidence=0.2, fresh=False),
        goal_ref="goal:inspect",
        subject_ref="scene:current",
        allow_one_observation=False,
    )
    payload = result.to_dict()
    assert provider.calls == 0
    assert payload["reason"] == RA2_OBSERVATION_REQUEST_RETAINED
    assert payload["ra2_result"]["disposition"] == "REQUEST_OBSERVATION"
    assert payload["observation_budget_exhausted"] is True


def test_typed_resident_control_uses_bounded_observation_mediator_and_preserves_single_budget(tmp_path: Path) -> None:
    ingress, _registry = _ingress()

    class Snapshot:
        def to_dict(self):
            return {"last_observation": _scene(40, confidence=0.2, fresh=False)}

    class FakeHost:
        def __init__(self) -> None:
            self.fresh_calls = 0

        def environment_snapshot(self):
            return Snapshot()

        def observe_environment_fresh_once(self):
            self.fresh_calls += 1
            return SimpleNamespace(
                ok=True,
                reason="OBSERVATION_FRESH_CYCLE_OK",
                scene_state=_scene(41, confidence=0.95, fresh=True),
                to_dict=lambda: {
                    "ok": True,
                    "reason": "OBSERVATION_FRESH_CYCLE_OK",
                    "observation_session_id": "resident-session-control",
                    "scene_state": _scene(41, confidence=0.95, fresh=True),
                },
            )

    host = FakeHost()
    mediator = ResidentRA2BoundedObservationActivation(
        cognition_ingress=ingress,
        fresh_observation_provider=host.observe_environment_fresh_once,
    )
    server = ResidentLocalControlServer(
        host,
        object(),
        state_dir=tmp_path,
        request_process_stop=lambda _reason: None,
        started_at_ms=1,
        cognition_activation_ingress=ingress,
        ra2_observation_activation=mediator,
    )
    response = server._dispatch(
        CONTROL_COGNITION_AMBIGUITY,
        {
            "goal_ref": "goal:control-scene",
            "subject_ref": "scene:current",
            "semantic_terms": ["scene"],
            "refresh_observation": False,
        },
    )
    assert host.fresh_calls == 1
    assert response["initial_activation"]["ra2_result"]["disposition"] == "REQUEST_OBSERVATION"
    assert response["ra2_result"]["disposition"] == "NO_ACTION"
    assert response["observation_attempt_count"] == 1
    assert response["ra2_reactivation_count"] == 1
    assert response["proposal_only"] is True
    assert response["capture_authority"] is False
    assert response["input_authority"] is False


def test_ra2_observation_activation_module_imports_no_execution_or_capture_ownership() -> None:
    path = ROOT / "automation_studio" / "resident_cognition_observation_activation.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    modules = set()
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            modules.add(str(node.module or ""))
            names.update(alias.name for alias in node.names)
    assert not any(module.endswith("runtime_plan.runner") for module in modules)
    assert "RuntimePlan" not in names
    assert "InputService" not in names
    assert "IntentArbiter" not in names
    assert not any("capture_backend" in module for module in modules)


def test_ra2_observation_provider_exception_fails_closed_without_retry() -> None:
    ingress, _registry = _ingress()

    class RaisingProvider:
        def __init__(self) -> None:
            self.calls = 0

        def __call__(self):
            self.calls += 1
            raise RuntimeError("capture temporarily unavailable")

    provider = RaisingProvider()
    mediator = ResidentRA2BoundedObservationActivation(
        cognition_ingress=ingress,
        fresh_observation_provider=provider,
    )
    result = mediator.activate(
        scene_state=_scene(60, confidence=0.2, fresh=False),
        goal_ref="goal:inspect",
        subject_ref="scene:current",
    )
    payload = result.to_dict()
    assert provider.calls == 1
    assert payload["ok"] is False
    assert payload["reason"].startswith(f"{RA2_OBSERVATION_ACTIVATION_FAILED}:RuntimeError:")
    assert payload["observation_attempt_count"] == 1
    assert payload["ra2_reactivation_count"] == 0
    assert payload["automatic_retry"] is False


def test_ra2_fresh_flag_alone_does_not_prove_newer_scene() -> None:
    ingress, _registry = _ingress()
    initial = _scene(70, confidence=0.2, fresh=False)
    candidate = _scene(70, confidence=0.2, fresh=True)
    provider = RecordingObservationProvider(
        {
            "ok": True,
            "reason": "OBSERVATION_FRESH_CYCLE_OK",
            "observation_session_id": "resident-session-same-identity",
            "scene_state": candidate,
        }
    )
    mediator = ResidentRA2BoundedObservationActivation(
        cognition_ingress=ingress,
        fresh_observation_provider=provider,
    )
    result = mediator.activate(
        scene_state=initial,
        goal_ref="goal:inspect",
        subject_ref="scene:current",
    )
    payload = result.to_dict()
    assert provider.calls == 1
    assert payload["ok"] is False
    assert "RA2_OBSERVATION_SCENE_NOT_NEWER" in payload["reason"]
    assert payload["observation_recency"]["is_newer"] is False
    assert payload["ra2_reactivation_count"] == 0
