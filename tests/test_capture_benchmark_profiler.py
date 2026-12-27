from __future__ import annotations

from pathlib import Path

from automation_studio.capture_benchmark_profiler import (
    CAPTURE_BENCHMARK_PROFILER_CONTRACT,
    CAPTURE_BENCHMARK_PROFILER_SCHEMA,
    REQUIRED_STAGE_NAMES,
    render_capture_benchmark_profiler,
    run_capture_benchmark_profiler,
    validate_capture_benchmark_profiler,
    write_capture_benchmark_profiler,
)


def test_capture_benchmark_profiler_self_test_contract(tmp_path: Path) -> None:
    payload = run_capture_benchmark_profiler(self_test=True, iterations=3, output_dir=tmp_path)
    valid, errors = validate_capture_benchmark_profiler(payload)
    assert valid, errors
    assert payload["schema_version"] == CAPTURE_BENCHMARK_PROFILER_SCHEMA
    assert payload["contract"] == CAPTURE_BENCHMARK_PROFILER_CONTRACT
    assert payload["ok"] is True
    assert payload["real_capture_allowed"] is False
    assert payload["real_capture_performed"] is False
    assert payload["real_input"] is False
    assert payload["continuous_real_input"] is False
    assert payload["ordinary_runner_integration"] is False
    assert payload["live_window_required"] is False
    assert payload["ready_for_live_dispatch"] is False
    assert payload["runtime_semantics_changed"] is False
    assert payload["blueprint_v2_changed"] is False
    assert payload["runtime_plan_changed"] is False
    assert payload["runner_v2_changed"] is False
    assert payload["detection_bus_changed"] is False
    assert payload["framebus_contract_candidate"] is True
    assert payload["capture_backend_v2_planning_preserved"] is True
    assert payload["no_gpu_capture_host_implemented_yet"] is True
    assert payload["wgc_dxgi_not_implemented_yet"] is True
    assert payload["passed_gates"] == payload["gates"]
    cases = {case["case_id"]: case for case in payload["cases"]}
    assert cases["synthetic_full_frame"]["ok"] is True
    assert cases["synthetic_roi"]["ok"] is True
    assert cases["mss_roi_readonly"]["skipped"] is True
    for name in ("synthetic_full_frame", "synthetic_roi"):
        stats = cases[name]["stage_stats"]
        assert set(REQUIRED_STAGE_NAMES).issubset(stats)
        for stage in REQUIRED_STAGE_NAMES:
            assert stats[stage]["count"] > 0
            assert stats[stage]["min_ms"] >= 0.0
            assert stats[stage]["max_ms"] >= 0.0
    assert len(payload["preview_artifacts"]) <= 3


def test_capture_benchmark_profiler_render_and_write(tmp_path: Path) -> None:
    payload = run_capture_benchmark_profiler(self_test=True, iterations=2, output_dir=tmp_path / "work")
    text = render_capture_benchmark_profiler(payload)
    assert "Capture Benchmark / Profiler Foundation" in text
    assert "synthetic_full_frame" in text
    assert "synthetic_roi" in text
    assert "Real input: False" in text
    json_path, txt_path = write_capture_benchmark_profiler(payload, tmp_path / "out")
    assert json_path.exists()
    assert txt_path.exists()
    assert CAPTURE_BENCHMARK_PROFILER_SCHEMA in json_path.read_text(encoding="utf-8")
    assert "Case timing summary" in txt_path.read_text(encoding="utf-8")


def test_capture_benchmark_profiler_rejects_live_dispatch_drift(tmp_path: Path) -> None:
    payload = run_capture_benchmark_profiler(self_test=True, iterations=2, output_dir=tmp_path)
    payload["ready_for_live_dispatch"] = True
    valid, errors = validate_capture_benchmark_profiler(payload)
    assert not valid
    assert "ready_for_live_dispatch_must_remain_false" in errors
