from __future__ import annotations

from types import SimpleNamespace

from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product  # import-order guard
from automation_studio.controller_product import BoundedVerifiedActionControllerExecutor
from automation_studio.game_control_profile import ControlBinding, GameControlProfile, SemanticControlAction
from automation_studio.semantic_action_executor import SemanticActionExecutor

REGRESSION_META = {
    "tiers": ("focused",),
    "area": "maintenance_unknown_freshness_contract",
    "serial": False,
    "parallel_safe": True,
    "writes": (),
    "source_chain": True,
    "materializes_shared_artifact": False,
}


class _Sink:
    real_input = True

    def __init__(self) -> None:
        self.pulse_count = 0
        self.release_count = 0
        self._receipts: list[dict] = []
        self._clean = True

    def pulse(self, action, duration_ms: int) -> bool:
        self.pulse_count += 1
        self._receipts.append({
            "action": str(getattr(action, "value", action)),
            "duration_ms": int(duration_ms),
        })
        return True

    def release_all(self, reason: str) -> bool:
        self.release_count += 1
        self._clean = True
        return True

    @property
    def input_clean(self) -> bool:
        return self._clean

    @property
    def receipts(self) -> list[dict]:
        return list(self._receipts)


PROFILE = GameControlProfile(
    profile_id="controls:maintenance",
    bindings=(
        ControlBinding(
            semantic_action=SemanticControlAction.OPEN_MENU,
            device_type="keyboard",
            binding="escape",
            action_mode="press",
            release_policy="after_press",
        ),
    ),
)


def _semantic_envelope(*, expected=True) -> dict:
    return {
        "dispatch_id": "dispatch:maintenance",
        "goal_id": "goal:maintenance",
        "intent_id": "intent:maintenance",
        "binding_id": "binding:maintenance",
        "executor_ref": "executor.semantic_action",
        "executor_kind": "atomic_executor",
        "task_type": "action",
        "payload": {
            "semantic_action": "open_menu",
            "press_ms": 1,
            "verification": {
                "path": "ui.menu_open",
                "operator": "eq",
                "expected": expected,
                "required_fresh": True,
            },
            "max_verify_attempts": 1,
            "verify_interval_ms": 0,
        },
    }


def test_atomic_semantic_action_missing_freshness_never_dispatches_input() -> None:
    sink = _Sink()
    before = {"ui": {"menu_open": False}, "frame_id": "frame:unknown-freshness"}
    executor = SemanticActionExecutor(
        profile=PROFILE,
        input_sink=sink,
        scene_state_provider=lambda **_kwargs: before,
        sleep_fn=lambda _seconds: None,
        now_ms=lambda: 1000,
    )

    receipt = executor(
        envelope=_semantic_envelope(expected=True),
        node=SimpleNamespace(id="open_menu"),
        plan=SimpleNamespace(),
        run_control=None,
    )

    result = dict(receipt.payload["semantic_action_result"])
    assert receipt.status == "FAILED"
    assert result["detail"] == "SEMANTIC_ACTION_BEFORE_SCENE_NOT_FRESH"
    assert sink.pulse_count == 0
    assert sink.input_clean is True


def test_atomic_semantic_action_missing_verification_path_never_dispatches_even_when_expected_none() -> None:
    sink = _Sink()
    before = {
        "fresh": True,
        "observed_at_ms": 900,
        "expires_at_ms": 2000,
        "frame_id": "frame:path-missing",
        "ui": {},
        "perception": {"frame_manifest": {"captured_at_monotonic": 0.9}},
    }
    envelope = _semantic_envelope(expected=None)
    executor = SemanticActionExecutor(
        profile=PROFILE,
        input_sink=sink,
        scene_state_provider=lambda **_kwargs: before,
        sleep_fn=lambda _seconds: None,
        now_ms=lambda: 1000,
    )

    receipt = executor(
        envelope=envelope,
        node=SimpleNamespace(id="open_menu"),
        plan=SimpleNamespace(),
        run_control=None,
    )

    result = dict(receipt.payload["semantic_action_result"])
    assert receipt.status == "FAILED"
    assert result["detail"] == "SEMANTIC_ACTION_VERIFICATION_PATH_UNOBSERVED_BEFORE_INPUT"
    assert result["diagnostics"]["before_path_present"] is False
    assert sink.pulse_count == 0


def _fixed_controller(*, scene: dict, verification: dict, atomic_calls: list[dict]):
    def atomic_executor(*, envelope, **_kwargs):
        atomic_calls.append(dict(envelope))
        raise AssertionError("atomic executor must not be reached")

    executor = BoundedVerifiedActionControllerExecutor(
        profile=SimpleNamespace(
            profile_id="controller:maintenance",
            max_attempts=1,
            max_duration_ms=5000,
            required_newer_scene=True,
            verification=dict(verification),
        ),
        atomic_executor=atomic_executor,
        scene_state_provider=lambda **_kwargs: dict(scene),
        now_ms=lambda: 1000,
    )
    node = SimpleNamespace(
        id="verified_action",
        params={
            "semantic_action_mode": "fixed",
            "semantic_action": "open_menu",
            "retry_policy": "single_attempt",
            "max_attempts": 1,
            "max_duration_ms": 5000,
            "required_newer_scene": True,
        },
    )
    return executor, node


def test_bounded_controller_missing_freshness_cannot_precheck_succeed_or_issue_input() -> None:
    atomic_calls: list[dict] = []
    scene = {"frame_id": "frame:unknown-freshness", "ui": {"menu_open": True}}
    verification = {
        "path": "ui.menu_open",
        "operator": "eq",
        "expected": True,
        "required_fresh": True,
    }
    executor, node = _fixed_controller(scene=scene, verification=verification, atomic_calls=atomic_calls)

    result = executor(node=node, plan=SimpleNamespace(), run_control=None, event_callback=lambda _event: None)

    assert result.ok is False
    assert result.outcome == "cancelled"
    assert result.detail == "BOUNDED_VERIFIED_ACTION_SCENE_NOT_FRESH_BEFORE_INPUT"
    assert result.controller_result["atomic_action_count"] == 0
    assert result.controller_result["cancelled_before_issue"] is True
    assert atomic_calls == []


def test_bounded_controller_missing_path_cannot_turn_unknown_into_falsy_success() -> None:
    atomic_calls: list[dict] = []
    scene = {"fresh": True, "frame_id": "frame:path-missing", "ui": {}}
    verification = {
        "path": "ui.menu_open",
        "operator": "falsy",
        "expected": False,
        "required_fresh": True,
    }
    executor, node = _fixed_controller(scene=scene, verification=verification, atomic_calls=atomic_calls)

    result = executor(node=node, plan=SimpleNamespace(), run_control=None, event_callback=lambda _event: None)

    assert result.ok is False
    assert result.outcome == "cancelled"
    assert result.detail == "BOUNDED_VERIFIED_ACTION_VERIFICATION_PATH_UNOBSERVED_BEFORE_INPUT"
    assert result.controller_result["atomic_action_count"] == 0
    assert result.controller_result["cancelled_before_issue"] is True
    assert atomic_calls == []


def test_scene_condition_evaluator_missing_freshness_produces_no_candidates() -> None:
    from automation_studio.scene_condition_evaluator import evaluate_scene_state_conditions

    scene = {
        "frame_id": "frame:unknown-freshness",
        "observed_at_ms": 100,
        "navigation": {
            "move_requested": True,
            "target_visible": True,
            "target_id": "target",
            "target_position": {"x": 20, "y": 20},
        },
        "player": {"position": {"x": 0, "y": 0}},
        "inventory": {"potion_available": True, "potion_cooldown_ready": True},
        "ui": {"open_menu_requested": True, "menu_open": False},
    }
    result = evaluate_scene_state_conditions(scene, now_ms=110)
    assert result.scene_fresh is False
    assert result.candidates == []
    assert result.detail == "scene_state_freshness_unknown"


def test_scene_condition_evaluator_unknown_semantics_fail_closed_per_candidate() -> None:
    from automation_studio.scene_condition_evaluator import evaluate_scene_state_conditions

    scene = {
        "frame_id": "frame:semantic-unknowns",
        "observed_at_ms": 100,
        "fresh": True,
        "player": {"hp_ratio": 0.1, "position": {"x": 0, "y": 0}},
        "navigation": {
            "move_requested": True,
            "target_id": "target",
            "target_position": {"x": 20, "y": 20},
        },
        "inventory": {"potion_available": True},
        "ui": {"open_menu_requested": True},
        "requests": {},
    }
    result = evaluate_scene_state_conditions(scene, now_ms=110)
    assert result.candidates == []
    reasons = {item.reason for item in result.decisions}
    assert "potion_cooldown_unknown" in reasons
    assert "move_target_visibility_unknown" in reasons
    assert "menu_state_unknown" in reasons
