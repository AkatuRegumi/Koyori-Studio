from __future__ import annotations

from pathlib import Path

from automation_studio.nodes import default_registry
from automation_studio.subblueprint_long_run_stability import (
    SUBBLUEPRINT_LONG_RUN_REPORT_JSON,
    SUBBLUEPRINT_LONG_RUN_REPORT_TEXT,
    run_subblueprint_long_run_stability,
    validate_subblueprint_long_run_stability,
)


def test_subblueprint_long_run_matrix_balances_every_temporary_state(tmp_path: Path) -> None:
    result = run_subblueprint_long_run_stability(
        tmp_path,
        default_registry(),
        cycles=18,
        seed=20260615,
    )

    assert result.ok
    assert validate_subblueprint_long_run_stability(result) == []
    assert result.source_immutable
    assert result.call_stack_empty
    assert result.temporary_monitor_state_empty
    assert result.temporary_input_state_empty
    assert result.claim_ledger_balanced
    assert result.thread_delta <= 2
    assert len(result.scenarios) == 6
    assert all(item.ok and item.runs > 0 for item in result.scenarios)
    assert (tmp_path / SUBBLUEPRINT_LONG_RUN_REPORT_JSON).exists()
    assert (tmp_path / SUBBLUEPRINT_LONG_RUN_REPORT_TEXT).exists()


def test_subblueprint_long_run_same_seed_replays_scenario_counts(tmp_path: Path) -> None:
    first = run_subblueprint_long_run_stability(
        tmp_path / "first", default_registry(), cycles=30, seed=777
    )
    second = run_subblueprint_long_run_stability(
        tmp_path / "second", default_registry(), cycles=30, seed=777
    )

    assert first.ok and second.ok
    assert [(item.name, item.runs) for item in first.scenarios] == [
        (item.name, item.runs) for item in second.scenarios
    ]


def test_subblueprint_claim_lease_floor_is_local_and_global_default_unchanged() -> None:
    from automation_studio.runtime_plan.detection_bus_preflight import DetectionBusPrototype
    from automation_studio.subblueprint_recursive_dry_run import (
        SUBBLUEPRINT_DETECTION_CLAIM_LEASE_FLOOR_MS,
    )

    assert SUBBLUEPRINT_DETECTION_CLAIM_LEASE_FLOOR_MS == 5_000
    assert DetectionBusPrototype(run_id="global_default_contract").default_claim_lease_ms == 250
