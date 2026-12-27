import os

import pytest

from automation_studio.a4_stability_acceptance import AcceptanceReport, main
from automation_studio.device_health_body import SystemDeviceTelemetryProvider
from automation_studio.torture_suite import _handle_count
from dev_harness.a4_scenarios import CASES, run_isolated


def test_a4_canonical_cleanup_and_freshness_matrix(tmp_path):
    report = AcceptanceReport("isolated")
    run_isolated(tmp_path, len(CASES), report)
    summary = report.summary()
    assert summary["passed_checks"], summary["failures"]
    assert summary["qualification"] == "ISOLATED_CHECKS_PASSED"
    assert summary["windows_live"] == "PENDING_OPERATOR_ACCEPTANCE"
    rows = {row["case"]: row for row in summary["runs"]}
    assert rows["timeout"]["run_state"] == "timeout"
    assert rows["stop"]["run_state"] == "stopped"
    assert rows["cancel"]["run_state"] == "cancelled"
    assert rows["window_recorded_input"]["execution_scope"] == "WINDOW"
    assert rows["quarantine"]["new_run_blocked_before_recovery"]
    assert rows["quarantine"]["recovery_confirmed"]
    assert not rows["quarantine"]["terminal_input_release_confirmed"]
    assert summary["runs"][-1]["ownership_clean"]
    assert all(rows[case]["rejected_before_issue"]
               for case in ("expired", "old_generation", "topology", "focus_lost", "closed", "minimized"))
    assert all(rows[case]["post_trigger_dispatches"] == 0 for case in CASES if case.startswith("takeover_"))
    metrics = summary["timing"]["metrics"]
    assert metrics["takeover_to_release_ms"]["all_run_sample_count"] == 4
    assert metrics["handoff_to_fresh_ocr_frame_ms"]["all_run_sample_count"] > 0
    assert metrics["frame_age_at_final_admission_ms"]["all_run_sample_count"] > 0
    assert metrics["capture_to_dispatch_ms"]["all_run_sample_count"] > 0
    assert summary["timing"]["raw_record_count"] <= summary["timing"]["raw_record_limit"]
    assert summary["deltas_after_warmup"]["python_threads"]["final_minus_warmup"] == 0


@pytest.mark.skipif(os.name != "nt", reason="Windows process resource APIs")
def test_a4_reads_real_windows_counters():
    values = SystemDeviceTelemetryProvider(())._process_memory()
    assert values is not None and all(value > 0 for value in values)
    assert _handle_count() > 0


def test_live_probe_requires_explicit_opt_in():
    with pytest.raises(SystemExit) as error:
        main(["--mode", "live-probe", "--blueprint", "example.blueprint_v2.json"])
    assert error.value.code == 2
