from __future__ import annotations

from pathlib import Path

from automation_studio.capture_benchmark_matrix import (
    CAPTURE_BENCHMARK_MATRIX_CONTRACT,
    CAPTURE_BENCHMARK_MATRIX_SCHEMA,
    render_capture_benchmark_matrix,
    run_capture_benchmark_matrix,
    validate_capture_benchmark_matrix,
    write_capture_benchmark_matrix,
)
from automation_studio.capture_benchmark_profiler import REQUIRED_STAGE_NAMES


def test_capture_benchmark_matrix_self_test_contract(tmp_path: Path) -> None:
    payload = run_capture_benchmark_matrix(self_test=True, iterations=5, warmup=1, output_dir=tmp_path)
    valid, errors = validate_capture_benchmark_matrix(payload)
    assert valid, errors
    assert payload["schema_version"] == CAPTURE_BENCHMARK_MATRIX_SCHEMA
    assert payload["contract"] == CAPTURE_BENCHMARK_MATRIX_CONTRACT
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
    assert payload["no_gpu_capture_host_implemented_yet"] is True
    assert payload["wgc_dxgi_not_implemented_yet"] is True
    assert payload["passed_gates"] == payload["gates"]
    cases = {case["case_id"]: case for case in payload["cases"]}
    assert cases["synthetic_small"]["ok"] is True
    assert cases["synthetic_medium"]["ok"] is True
    assert cases["mss_roi_readonly_small"]["skipped"] is True
    for name in ("synthetic_small", "synthetic_medium"):
        case = cases[name]
        assert case["warmup_iterations"] == 1
        assert case["measured_iterations"] >= 3
        assert case["spike_summary"]["sample_count"] == case["measured_iterations"]
        assert isinstance(case["slowest_frames"], list) and case["slowest_frames"]
        assert case["capture_size"][0] > 0
        assert case["roi_size"][0] > 0
        assert case["resize_size"][0] > 0
        stats = case["stage_stats"]
        assert set(REQUIRED_STAGE_NAMES).issubset(stats)
        assert "p99_ms" in stats["total_pipeline_ms"]
        for stage in REQUIRED_STAGE_NAMES:
            assert stats[stage]["count"] > 0
            assert stats[stage]["min_ms"] >= 0.0
            assert stats[stage]["max_ms"] >= 0.0
    assert len(payload["preview_artifacts"]) <= payload["case_count"]


def test_capture_benchmark_matrix_render_and_write(tmp_path: Path) -> None:
    payload = run_capture_benchmark_matrix(self_test=True, iterations=3, warmup=1, output_dir=tmp_path / "work")
    text = render_capture_benchmark_matrix(payload)
    assert "Capture Benchmark Matrix / Spike Analysis" in text
    assert "spikes=" in text
    assert "p99=" in text
    assert "slowest_frames" in text
    json_path, txt_path = write_capture_benchmark_matrix(payload, tmp_path / "out")
    assert json_path.exists()
    assert txt_path.exists()
    assert CAPTURE_BENCHMARK_MATRIX_SCHEMA in json_path.read_text(encoding="utf-8")
    assert "Matrix timing summary" in txt_path.read_text(encoding="utf-8")


def test_capture_benchmark_matrix_rejects_live_dispatch_drift(tmp_path: Path) -> None:
    payload = run_capture_benchmark_matrix(self_test=True, iterations=3, warmup=1, output_dir=tmp_path)
    payload["ready_for_live_dispatch"] = True
    valid, errors = validate_capture_benchmark_matrix(payload)
    assert not valid
    assert "ready_for_live_dispatch_must_remain_false" in errors
