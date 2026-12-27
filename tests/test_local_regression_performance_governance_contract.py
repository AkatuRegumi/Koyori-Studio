from pathlib import Path

from automation_studio.local_regression_timing import compute_durations, read_timing_rows, render_timing_summary


def _assert_crlf_only(path: Path) -> None:
    data = path.read_bytes()
    assert data, f"{path} is empty"
    assert b"\r\n" in data
    assert b"\n" not in data.replace(b"\r\n", b"")


def test_local_regression_records_section_timing_and_pytest_slow_report() -> None:
    root = Path(__file__).resolve().parents[1]
    path = root / "scripts" / "local_regression_latest.bat"
    _assert_crlf_only(path)
    text = path.read_text(encoding="ascii")
    assert "setlocal EnableExtensions EnableDelayedExpansion" in text
    assert "local_regression_timing.tsv" in text
    assert "local_regression_parallel_latest.log" in text
    assert "local_regression_parallel_timing.tsv" in text
    assert "[TIMING_START] PYTEST" in text
    assert "[TIMING_FINISH] PYTEST" in text
    assert "[TIMING_START] DEBUG_COVERAGE" in text
    assert "[TIMING_FINISH] DEBUG_COVERAGE" in text
    assert "=== TIMING_SUMMARY ===" in text
    assert "local-regression-timing-summary --timing-file" in text
    assert "-m pytest -q --durations=80 --durations-min=0.5" in text
    assert "skip" not in text.lower()
    assert "xfail" not in text.lower()


def test_optional_parallel_regression_tier_is_explicit_and_fallback_safe() -> None:
    root = Path(__file__).resolve().parents[1]
    wrapper = root / "scripts" / "run_local_regression_parallel_experimental.bat"
    _assert_crlf_only(wrapper)
    wrapper_text = wrapper.read_text(encoding="ascii")
    assert "parallel-experimental" in wrapper_text
    assert "does not replace the default authoritative full local regression" in wrapper_text

    text = (root / "scripts" / "local_regression_latest.bat").read_text(encoding="ascii")
    assert '"%MODE%"=="parallel-experimental"' in text
    assert "importlib.util.find_spec('xdist')" in text
    assert "pytest-xdist is not installed; falling back to watchdog-bounded serial pytest" in text
    assert "REGRESSION_META.parallel_safe=True files may enter xdist" in text
    assert "every unclassified file remains in the serial execution manifest" in text
    assert "regression_pytest_plan_runner" in text
    assert "--bucket parallel" in text
    assert "--bucket serial" in text
    assert "regression_pytest_watchdog" in text
    assert "PYTEST_HARD_TIMEOUT_SECONDS" in text
    assert "PYTEST_INACTIVITY_TIMEOUT_SECONDS" in text
    assert "regression_pytest_progress_plugin" in text
    assert "cleanup_stale_regression_pytest.ps1" in text
    assert "regression_bytecode_hygiene" in text
    assert "Unsupported parallel worker value" in text
    assert '"%PARALLEL_WORKERS%"=="24"' in text
    assert "run_local_regression_parallel_experimental.bat 24" in wrapper_text
    assert "--ignore-glob=" not in text
    assert "taskkill /IM python.exe" not in text

def test_local_regression_timing_summary_parses_windows_time(tmp_path: Path) -> None:
    timing = tmp_path / "local_regression_timing.tsv"
    timing.write_text(
        "section\tevent\tdate\ttime\n"
        "APP_VERSION\tSTART\t2026/07/01 周三\t18:42:09.05\n"
        "APP_VERSION\tFINISH\t2026/07/01 周三\t18:42:10.55\n"
        "PYTEST\tSTART\t2026/07/01 周三\t18:50:00.00\n"
        "PYTEST\tFINISH\t2026/07/01 周三\t19:05:30.50\n",
        encoding="utf-8",
    )
    durations = compute_durations(read_timing_rows(timing))
    assert [item.section for item in durations] == ["APP_VERSION", "PYTEST"]
    assert durations[0].duration_ms == 1500
    assert durations[1].duration_ms == 930500
    summary = render_timing_summary(timing, top=1)
    assert "Top slow sections" in summary
    assert "PYTEST: 930500 ms" in summary


def test_debug_run_emits_per_command_timing() -> None:
    root = Path(__file__).resolve().parents[1]
    text = (root / "automation_studio" / "cli" / "diagnostic_commands.py").read_text(encoding="utf-8")
    assert "[TIMING_START] debug-step" in text
    assert "[TIMING_FINISH] debug-step" in text
    assert "Debug run timing summary" in text
    assert "time.perf_counter()" in text


def test_debug_coverage_prints_execution_log_timing_summary() -> None:
    root = Path(__file__).resolve().parents[1]
    text = (root / "automation_studio" / "debug_coverage.py").read_text(encoding="utf-8")
    assert "extract_execution_log_timings" in text
    assert "Execution-log timing summary" in text
    assert "Top slow debug steps" in text
    assert "per-command timing markers are summarized when present" in text


def test_debug_coverage_streams_and_bounds_command_marker_checks() -> None:
    root = Path(__file__).resolve().parents[1]
    text = (root / "automation_studio" / "debug_coverage.py").read_text(encoding="utf-8")
    scan_body = text.split("def _scan_execution_log", 1)[1].split("def check_execution_log", 1)[0]
    assert 'path.open("r", encoding=encoding)' in scan_body
    assert "for line in handle" in scan_body
    assert "pending_commands" in scan_body
    assert "pending_markers" in scan_body
    assert "normalized_log = _normalize(text)" not in text
    assert ".read_text(" not in scan_body
    assert "DEBUG_RUN_LOG_COMMAND_MISSING" in text
    assert "DEBUG_RUN_LOG_META_COMMAND_MISSING" in text


def test_parallel_experimental_pytest_uses_explicit_parallel_allowlist_and_serial_default_plan() -> None:
    root = Path(__file__).resolve().parents[1]
    text = (root / "scripts" / "local_regression_latest.bat").read_text(encoding="ascii")
    assert "PYTEST_SERIAL_ONLY_PATTERNS" in text
    assert "regression_parallel_safety_discovery" in text
    assert "regression_plan.json" in text
    assert "--bucket parallel" in text
    assert "--bucket serial" in text
    assert "REGRESSION_META.parallel_safe=True" in text
    assert "every unclassified file remains in the serial execution manifest" in text
    assert 'set "LAST_RC=!ERRORLEVEL!"' in text
    assert 'set "RC=!LAST_RC!"' in text
    assert "exit=!RC!" in text
    assert "echo PYTEST\tFINISH" in text.replace("	", "\t")

def test_pattern_based_serial_only_runner_expands_release_and_source_chain_patterns() -> None:
    from automation_studio.regression_parallel_pytest_serial import expand_patterns

    root = Path(__file__).resolve().parents[1]
    files = set(
        expand_patterns(
            [
                "tests/test_b4_*.py",
                "tests/test_detection_bus_monitor_wait_event_*.py",
            ],
            root=root,
        )
    )
    assert "tests/test_b4_g04_timing.py" in files
    assert "tests/test_detection_bus_monitor_wait_event_dynamic_query_claim.py" in files
