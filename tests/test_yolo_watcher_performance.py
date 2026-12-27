from __future__ import annotations

from pathlib import Path

from automation_studio.yolo_watcher_performance import (
    YOLO_WATCHER_PERFORMANCE_CONTRACT,
    YOLO_WATCHER_PERFORMANCE_REPORT,
    run_yolo_real_model_watcher_soak,
    run_yolo_watcher_performance_self_test,
    validate_yolo_watcher_performance,
    write_yolo_watcher_performance,
)

ROOT = Path(__file__).resolve().parents[1]


def test_yolo_watcher_performance_self_test_passes() -> None:
    result = run_yolo_watcher_performance_self_test(
        cycles=8,
        poll_interval_ms=50,
        performance_budget_ms=20,
    )
    assert result.ok is True
    assert result.contract == YOLO_WATCHER_PERFORMANCE_CONTRACT
    assert result.schema_version == YOLO_WATCHER_PERFORMANCE_REPORT
    assert validate_yolo_watcher_performance(result) == []
    assert len(result.scenarios) == 7
    assert result.backend_calls == 8
    assert result.cache_misses == 1
    assert result.cache_hits == 7
    assert result.model_load_count == 1
    assert result.budget_exceeded_count == 0
    assert result.thread_delta <= 0


def test_yolo_runtime_call_records_expose_cache_and_soft_budget_metrics() -> None:
    result = run_yolo_watcher_performance_self_test(
        cycles=6,
        poll_interval_ms=50,
        performance_budget_ms=20,
    )
    assert result.call_records
    first = result.call_records[0]
    second = result.call_records[1]
    assert first["performance_budget_ms"] == 20
    assert first["backend_timeout_ms"] >= 100
    assert first["performance_budget_exceeded"] is False
    assert first["hard_timeout_enforced"] is False
    assert first["model_cache_hit"] is False
    assert second["model_cache_hit"] is True
    assert second["model_load_count"] == 1
    assert second["detect_count"] == 2
    assert second["read_only"] is True


def test_yolo_watcher_performance_report_roundtrip(tmp_path: Path) -> None:
    result = run_yolo_watcher_performance_self_test(cycles=6, poll_interval_ms=50, performance_budget_ms=20)
    json_path, text_path = write_yolo_watcher_performance(result, tmp_path)
    assert json_path.is_file()
    assert text_path.is_file()
    text = text_path.read_text(encoding="utf-8")
    assert "YOLO Watcher Soak & Performance Budgets" in text
    assert "performance_budget_soft_only=True" in text
    assert "background_thread_created=False" in text


def test_real_model_soak_requires_explicit_local_files(tmp_path: Path) -> None:
    result = run_yolo_real_model_watcher_soak(
        model_path=str(tmp_path / "missing.pt"),
        image_path=str(tmp_path / "missing.png"),
        cycles=2,
    )
    assert result.ok is False
    assert result.backend_calls == 0
    assert any(item.startswith("model_not_found:") for item in result.errors)
    assert any(item.startswith("image_not_found:") for item in result.errors)
