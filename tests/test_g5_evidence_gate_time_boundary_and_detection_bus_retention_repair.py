from __future__ import annotations

import json
from pathlib import Path

from automation_studio.bounded_cycle_gate import advance_bounded_cycle_gate
from automation_studio.nodes.builtin import default_registry
from automation_studio.runtime_plan.detection_bus_preflight import DetectionBusPrototype

ROOT = Path(__file__).resolve().parents[1]
BLUEPRINTS = (
    "g5_evidence_gate_wgc_ui.blueprint_v2.json",
    "g5_evidence_gate_dxgi_ui.blueprint_v2.json",
)


def _blueprint(name: str) -> dict:
    return json.loads((ROOT / "examples" / name).read_text(encoding="utf-8"))


def test_bounded_cycle_gate_supports_monotonic_normal_completion_without_timeout() -> None:
    first = advance_bounded_cycle_gate(
        gate_id="evidence_gate",
        max_cycles=10_000,
        max_elapsed_ms=305_000,
        dispatch_count=0,
        max_dispatches=0,
        now_monotonic=100.0,
    )
    assert first.outcome == "continue"
    assert first.started_cycles == 1
    assert first.elapsed_ms == 0
    assert first.remaining_elapsed_ms == 305_000

    almost = advance_bounded_cycle_gate(
        gate_id="evidence_gate",
        previous_state=first.to_dict(),
        max_cycles=10_000,
        max_elapsed_ms=305_000,
        dispatch_count=0,
        max_dispatches=0,
        now_monotonic=404.999,
    )
    assert almost.outcome == "continue"
    assert almost.elapsed_ms == 304_999

    completed = advance_bounded_cycle_gate(
        gate_id="evidence_gate",
        previous_state=almost.to_dict(),
        max_cycles=10_000,
        max_elapsed_ms=305_000,
        dispatch_count=0,
        max_dispatches=0,
        now_monotonic=405.0,
    )
    assert completed.outcome == "completed"
    assert completed.detail == "bounded_elapsed_budget_completed"
    assert completed.remaining_elapsed_ms == 0



def test_dispatch_budget_completion_is_explicit_opt_in() -> None:
    first = advance_bounded_cycle_gate(
        gate_id="dispatch_gate",
        max_cycles=5000,
        max_elapsed_ms=120_000,
        dispatch_count=0,
        max_dispatches=2,
        complete_on_dispatch_budget=True,
        now_monotonic=100.0,
    )
    assert first.outcome == "continue"
    assert first.remaining_dispatches == 2

    completed = advance_bounded_cycle_gate(
        gate_id="dispatch_gate",
        previous_state=first.to_dict(),
        max_cycles=5000,
        max_elapsed_ms=120_000,
        dispatch_count=2,
        max_dispatches=2,
        complete_on_dispatch_budget=True,
        now_monotonic=100.2,
    )
    assert completed.outcome == "completed"
    assert completed.detail == "bounded_dispatch_budget_completed"
    assert completed.dispatch_allowed is False
    assert completed.remaining_dispatches == 0

    historical_default = advance_bounded_cycle_gate(
        gate_id="post_dispatch_observation_gate",
        previous_state=first.to_dict(),
        max_cycles=5000,
        max_elapsed_ms=120_000,
        dispatch_count=2,
        max_dispatches=2,
        now_monotonic=100.2,
    )
    assert historical_default.outcome == "continue"
    assert historical_default.dispatch_allowed is False


def test_bounded_cycle_nodespec_exposes_optional_monotonic_time_budget() -> None:
    spec = default_registry().get("orchestrator.bounded_cycle_gate")
    params = {item.name: item for item in spec.params}
    assert "max_elapsed_ms" in params
    assert params["max_elapsed_ms"].default == 0
    assert params["complete_on_dispatch_budget"].default is False
    assert "monotonic_time_budget" in spec.capabilities
    assert "dispatch_budget_completion" in spec.capabilities


def test_evidence_blueprints_complete_by_elapsed_time_and_bound_ui_telemetry() -> None:
    for name in BLUEPRINTS:
        project = _blueprint(name)
        assert project["settings"]["run_timeout_ms"] == 360_000
        gate = next(node for node in project["nodes"] if node["id"] == "gate")
        assert gate["params"]["max_elapsed_ms"] == 305_000
        assert gate["params"]["max_cycles"] == 10_000

        observer_resource = next(
            item for item in project["resources"]
            if item["resource_type"] == "observer_profile"
        )
        telemetry = observer_resource["value"]["diagnostics"]["telemetry"]
        assert telemetry["sample_every_n_cycles"] == 5
        assert telemetry["raw_cycle_record_limit"] == 256
        assert telemetry["max_runtime_events"] == 256


def test_evidence_page_has_one_exact_target_surface_and_one_shot_sequence() -> None:
    source = (ROOT / "tools" / "g5_evidence_gate_live_probe.html").read_text(encoding="utf-8")
    assert source.count("background: var(--target);") == 1
    assert "target-swatch" not in source
    assert "Only the animated cyan rectangle uses the exact observer color." in source
    assert "if (elapsed >= sequenceSeconds)" in source
    assert "name: 'complete'" in source
    assert "sequence_complete: Boolean(state.complete)" in source


def test_detection_bus_current_frame_query_is_indexed_and_expired_storage_is_retired() -> None:
    bus = DetectionBusPrototype(
        run_id="long_run",
        default_ttl_ms=100,
        expired_retention_ms=200,
        diagnostic_history_limit=32,
    )
    last_query = None
    for frame in range(1, 2001):
        now = 1000.0 + frame * 0.05
        frame_id = str(frame)
        for observer in ("target", "coverage"):
            result = bus.publish(
                event_id=f"evt_{frame}_{observer}",
                frame_id=frame_id,
                source="g5_evidence",
                source_node=observer,
                source_op="rgb_color_region" if observer == "target" else "rgb_region_coverage",
                source_type="observer",
                scope="perception",
                state="observed",
                timestamp_monotonic=now,
                payload={"matched": True, "score": 1.0},
            )
            assert result["ok"] is True
        last_query = bus.query(
            run_id="long_run",
            scope="perception",
            source="g5_evidence",
            source_type="observer",
            frame_id=frame_id,
            matched=True,
            active_only=True,
            unclaimed_only=True,
            now_monotonic=now,
        )
        assert last_query["candidate_count"] == 2
        assert last_query["frame_index_used"] is True
        assert last_query["scanned_event_count"] == 2

    assert last_query is not None
    assert last_query["retained_event_count"] < 32
    snapshot = bus.snapshot(now_monotonic=1101.0)
    assert snapshot["total_published_event_count"] == 4000
    assert snapshot["retired_event_count"] == 4000
    assert snapshot["retired_expired_event_count"] == 4000
    assert snapshot["event_count"] == 0
    assert snapshot["frame_index_size"] == 0
