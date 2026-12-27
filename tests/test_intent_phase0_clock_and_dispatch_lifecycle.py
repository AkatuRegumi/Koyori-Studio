from __future__ import annotations

import sys
from types import SimpleNamespace
from typing import Any

import pytest

from automation_studio.output_dispatch_lifecycle import (
    DISPATCH_PHASE_CANCELLED_BEFORE_ISSUE,
    DISPATCH_PHASE_COMPLETED,
    DISPATCH_PHASE_ISSUED,
    ensure_output_dispatch_lifecycle,
    transition_output_dispatch_lifecycle,
)
from automation_studio.reactive_intent_arbiter_v4212 import build_v4212_arbiter_plan
from automation_studio.runtime_plan.runner import run_minimal_runtime_plan
from automation_studio.services.input_service import InputRequest, InputService

REGRESSION_META = {
    "tiers": ("focused",),
    "area": "intent_arbitration_phase0_clock_and_dispatch_lifecycle",
    "serial": True,
    "parallel_safe": False,
    "writes": (),
    "source_chain": True,
    "materializes_shared_artifact": False,
}


def _candidate(*, expires_at_ms: int) -> dict[str, Any]:
    return {
        "candidate_id": "candidate:clock",
        "intent_kind": "semantic.clock_test",
        "priority": 10,
        "utility": 0,
        "created_at_ms": 100,
        "expires_at_ms": expires_at_ms,
        "dedupe_key": "clock",
        "payload": {},
    }


def test_runner_owned_monotonic_clock_advances_expiry_when_now_ms_is_zero() -> None:
    plan = build_v4212_arbiter_plan(
        candidates=[_candidate(expires_at_ms=1000)],
        now_ms=0,
    )
    result = run_minimal_runtime_plan(
        plan,
        max_steps=8,
        decision_clock_ms=lambda: 2000,
    )

    output = result.data_outputs["arbiter"]
    assert result.ok is True
    assert output["outcome"] == "no_candidate"
    assert output["decision_now_ms"] == 2000
    assert output["decision_clock_source"] == "runner_owned_monotonic_clock"


def test_positive_legacy_now_ms_remains_deterministic_fixture_override() -> None:
    plan = build_v4212_arbiter_plan(
        candidates=[_candidate(expires_at_ms=1000)],
        now_ms=200,
    )
    result = run_minimal_runtime_plan(
        plan,
        max_steps=8,
        decision_clock_ms=lambda: 2000,
    )

    output = result.data_outputs["arbiter"]
    assert result.ok is True
    assert output["outcome"] == "selected"
    assert output["decision_now_ms"] == 200
    assert output["decision_clock_source"] == "legacy_explicit_fixture_override"


def test_dry_run_dispatch_has_formal_terminal_lifecycle_without_fake_issue() -> None:
    result = InputService().execute(
        InputRequest(
            action="mouse_click",
            backend="dry_run",
            x=10,
            y=20,
            metadata={"dispatch_id": "dispatch:dry", "output_transport_id": "output:dry"},
        )
    )

    lifecycle = result.metadata["output_dispatch_lifecycle"]
    assert result.ok is True
    assert lifecycle["dispatch_id"] == "dispatch:dry"
    assert lifecycle["transport_id"] == "output:dry"
    assert lifecycle["phase"] == DISPATCH_PHASE_COMPLETED
    assert lifecycle["issued_at_monotonic"] is None
    assert lifecycle["issue_boundary_available"] is False
    assert lifecycle["terminal"] is True


class _PyAutoGui:
    PAUSE = 0.0
    FAILSAFE = False

    def moveTo(self, _x: int, _y: int, **_kwargs: Any) -> None:
        return None

    def click(self, _x: int, _y: int, **_kwargs: Any) -> None:
        return None


def test_real_backend_publishes_transport_neutral_issued_boundary(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _PyAutoGui()
    monkeypatch.setitem(sys.modules, "pyautogui", fake)

    result = InputService().execute(
        InputRequest(
            action="mouse_click",
            backend="foreground_pyautogui",
            x=10,
            y=20,
            metadata={
                "dispatch_id": "dispatch:real",
                "output_transport_id": "output:foreground",
                "real_input_confirmed": True,
                "output_transport_settings": {"post_action_pause_ms": 0},
            },
        )
    )

    lifecycle = result.metadata["output_dispatch_lifecycle"]
    assert result.ok is True
    assert lifecycle["phase"] == DISPATCH_PHASE_COMPLETED
    assert lifecycle["issued_at_monotonic"] is not None
    assert lifecycle["completed_at_monotonic"] >= lifecycle["issued_at_monotonic"]
    assert lifecycle["issue_boundary_available"] is True
    assert result.metadata["dispatch_issued_at_monotonic"] == lifecycle["issued_at_monotonic"]
    assert result.metadata["input_dispatch_issued_at_monotonic"] == lifecycle["issued_at_monotonic"]


def test_issued_dispatch_cannot_be_rewritten_as_cancelled_before_issue() -> None:
    metadata: dict[str, Any] = {}
    ensure_output_dispatch_lifecycle(metadata, dispatch_id="dispatch:one")
    transition_output_dispatch_lifecycle(metadata, DISPATCH_PHASE_ISSUED, timestamp_monotonic=10.0)

    with pytest.raises(ValueError, match="cannot transition"):
        transition_output_dispatch_lifecycle(
            metadata,
            DISPATCH_PHASE_CANCELLED_BEFORE_ISSUE,
            timestamp_monotonic=11.0,
        )
