from __future__ import annotations

from automation_studio.runtime_plan.run_control import RunControl

from automation_studio.game_control_profile import SemanticControlAction, default_wasd_game_control_profile
from automation_studio.semantic_action_executor import SemanticActionExecutor
from automation_studio.semantic_action_product_path_v4224 import SimulatedSemanticActionWorld, _make_executor


def _envelope(*, intent_kind: str, verification: dict) -> dict:
    return {
        "dispatch_id": f"dispatch:{intent_kind}",
        "goal_id": f"goal:{intent_kind}",
        "intent_id": f"intent:{intent_kind}",
        "binding_id": f"binding:{intent_kind}",
        "executor_ref": "executor.semantic_action",
        "executor_kind": "atomic_executor",
        "task_type": "action",
        "intent_kind": intent_kind,
        "payload": {
            "semantic_action": intent_kind,
            "press_ms": 10,
            "verification": verification,
            "max_verify_attempts": 2,
            "verify_interval_ms": 0,
        },
    }


def test_default_profile_exposes_open_menu_and_use_potion_semantics() -> None:
    profile = default_wasd_game_control_profile()
    assert profile.resolve(SemanticControlAction.OPEN_MENU).binding == "esc"
    assert profile.resolve(SemanticControlAction.USE_POTION).binding == "h"


def test_semantic_action_executor_verifies_open_menu_and_releases_input() -> None:
    world = SimulatedSemanticActionWorld(mode="open_menu")
    executor, driver = _make_executor(world, owner="test_open_menu")
    receipt = executor(
        envelope=_envelope(
            intent_kind="open_menu",
            verification={"path": "ui.menu_open", "operator": "eq", "expected": True},
        ),
        node=None,
        plan=None,
        run_control=RunControl(run_id="unit-semantic-action"),
    )
    assert receipt.status == "SUCCEEDED"
    assert receipt.controller_started is False
    assert receipt.real_input is False
    assert receipt.payload["semantic_action_result"]["verification_ok"] is True
    assert world.menu_open is True
    assert driver.input_clean is True


def test_semantic_action_executor_verifies_use_potion_with_same_contract() -> None:
    world = SimulatedSemanticActionWorld(mode="use_potion")
    executor, driver = _make_executor(world, owner="test_use_potion")
    receipt = executor(
        envelope=_envelope(
            intent_kind="use_potion",
            verification={"path": "player.hp_ratio", "operator": "gt_before", "expected": None},
        ),
        node=None,
        plan=None,
        run_control=RunControl(run_id="unit-semantic-action"),
    )
    assert receipt.status == "SUCCEEDED"
    assert world.hp_ratio > 0.30
    assert world.potion_count == 1
    assert driver.input_clean is True


def test_semantic_action_executor_fails_when_post_observation_does_not_change() -> None:
    world = SimulatedSemanticActionWorld(mode="open_menu", mutate=False)
    executor, driver = _make_executor(world, owner="test_verification_failure")
    receipt = executor(
        envelope=_envelope(
            intent_kind="open_menu",
            verification={"path": "ui.menu_open", "operator": "eq", "expected": True},
        ),
        node=None,
        plan=None,
        run_control=RunControl(run_id="unit-semantic-action"),
    )
    assert receipt.status == "TIMEOUT"
    assert receipt.payload["semantic_action_result"]["verification_ok"] is False
    assert driver.input_clean is True


def test_semantic_action_executor_truthy_falsy_require_fresh_boolean_transition() -> None:
    for operator, path, expected_before, expected_after in (
        ("truthy", "ui.menu_open", False, True),
        ("falsy", "ui.open_menu_requested", True, False),
    ):
        world = SimulatedSemanticActionWorld(mode="open_menu")
        executor, driver = _make_executor(world, owner=f"test_{operator}_transition")
        receipt = executor(
            envelope=_envelope(
                intent_kind="open_menu",
                verification={"path": path, "operator": operator, "expected": True},
            ),
            node=None,
            plan=None,
            run_control=RunControl(run_id=f"unit-semantic-{operator}"),
        )
        result = receipt.payload["semantic_action_result"]
        assert receipt.status == "SUCCEEDED", result
        assert result["before_value"] is expected_before
        assert result["after_value"] is expected_after
        assert result["input_ok"] is True
        assert result["verification_ok"] is True
        assert result["causal_verification"]["outcome"] == "CONFIRMED"
        assert driver.input_clean is True


def test_semantic_action_executor_truthy_falsy_do_not_verify_unchanged_state() -> None:
    for operator, path in (
        ("truthy", "ui.menu_open"),
        ("falsy", "ui.open_menu_requested"),
    ):
        world = SimulatedSemanticActionWorld(mode="open_menu", mutate=False)
        executor, driver = _make_executor(world, owner=f"test_{operator}_unchanged")
        receipt = executor(
            envelope=_envelope(
                intent_kind="open_menu",
                verification={"path": path, "operator": operator, "expected": True},
            ),
            node=None,
            plan=None,
            run_control=RunControl(run_id=f"unit-semantic-{operator}-unchanged"),
        )
        result = receipt.payload["semantic_action_result"]
        assert receipt.status == "TIMEOUT", result
        assert result["input_ok"] is True
        assert result["verification_ok"] is False
        assert driver.input_clean is True


def test_semantic_action_executor_is_not_imported_by_runner() -> None:
    from pathlib import Path

    text = Path("automation_studio/runtime_plan/runner.py").read_text(encoding="utf-8")
    assert "semantic_action_executor" not in text
    assert "semantic_action_product_path_v4224" not in text
