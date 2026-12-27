from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

DEBUG_RUN_BAT = "run_all_debug_to_log.bat"
DEFAULT_EXECUTION_LOG = "runs\\latest\\v41594_debug_run.log"

# V4.14.1.1 Debug Run Coverage Contract
# ------------------------------------------------------------
# This checker exists because the modular branch now relies on one-click debug
# regression before every package. It checks both:
#   1) the batch script contract, and
#   2) the execution log produced by that batch when requested.
#
# It intentionally checks the test harness, not business behavior. It must not
# import UI, legacy PipelineRunner, or any old PipelineProject structure.

DEMO_KINDS: tuple[tuple[str, str, str], ...] = (
    ("minimal", "examples\\minimal_demo.blueprint_v2.json", "runs\\latest\\runtime_plan.json"),
    ("probe", "examples\\probe_action_demo.blueprint_v2.json", "runs\\latest\\probe_action_runtime_plan.json"),
    ("color", "examples\\color_demo.blueprint_v2.json", "runs\\latest\\color_runtime_plan.json"),
    ("logic-branch", "examples\\logic_branch_demo.blueprint_v2.json", "runs\\latest\\logic_branch_runtime_plan.json"),
    ("logic-wait-until", "examples\\logic_wait_until_demo.blueprint_v2.json", "runs\\latest\\logic_wait_until_runtime_plan.json"),
    ("logic-selector", "examples\\logic_selector_demo.blueprint_v2.json", "runs\\latest\\logic_selector_runtime_plan.json"),
    ("variable", "examples\\variable_demo.blueprint_v2.json", "runs\\latest\\variable_runtime_plan.json"),
    ("timer", "examples\\timer_demo.blueprint_v2.json", "runs\\latest\\timer_runtime_plan.json"),
    ("expression", "examples\\expression_demo.blueprint_v2.json", "runs\\latest\\expression_runtime_plan.json"),
    ("action-target-point", "examples\\action_target_point_demo.blueprint_v2.json", "runs\\latest\\action_target_point_runtime_plan.json"),
    ("action-target-resource", "examples\\action_target_resource_demo.blueprint_v2.json", "runs\\latest\\action_target_resource_runtime_plan.json"),
    ("action-target-move", "examples\\action_target_move_demo.blueprint_v2.json", "runs\\latest\\action_target_move_runtime_plan.json"),
    ("complex-input-mouse", "examples\\complex_input_mouse_demo.blueprint_v2.json", "runs\\latest\\complex_input_mouse_runtime_plan.json"),
    ("complex-input-keyboard", "examples\\complex_input_keyboard_demo.blueprint_v2.json", "runs\\latest\\complex_input_keyboard_runtime_plan.json"),
    ("recognition-target-template", "examples\\recognition_target_template_demo.blueprint_v2.json", "runs\\latest\\recognition_target_template_runtime_plan.json"),
    ("recognition-target-offset", "examples\\recognition_target_offset_demo.blueprint_v2.json", "runs\\latest\\recognition_target_offset_runtime_plan.json"),
    ("recognition-target-fallback", "examples\\recognition_target_fallback_demo.blueprint_v2.json", "runs\\latest\\recognition_target_fallback_runtime_plan.json"),
    ("template-match-binding", "examples\\template_match_binding_demo.blueprint_v2.json", "runs\\latest\\template_match_binding_runtime_plan.json"),
    ("template-match-score-branch", "examples\\template_match_score_branch_demo.blueprint_v2.json", "runs\\latest\\template_match_score_branch_runtime_plan.json"),
    ("color-match-binding", "examples\\color_match_binding_demo.blueprint_v2.json", "runs\\latest\\color_match_binding_runtime_plan.json"),
    ("multi-color-binding", "examples\\multi_color_binding_demo.blueprint_v2.json", "runs\\latest\\multi_color_binding_runtime_plan.json"),
    ("color-score-branch", "examples\\color_score_branch_demo.blueprint_v2.json", "runs\\latest\\color_score_branch_runtime_plan.json"),
    ("coordinate-target-offset", "examples\\coordinate_target_offset_demo.blueprint_v2.json", "runs\\latest\\coordinate_target_offset_runtime_plan.json"),
    ("capture-region-recognition-target", "examples\\capture_region_recognition_target_demo.blueprint_v2.json", "runs\\latest\\capture_region_recognition_target_runtime_plan.json"),
    ("target-space-convert", "examples\\target_space_convert_demo.blueprint_v2.json", "runs\\latest\\target_space_convert_runtime_plan.json"),
    ("run-report-template-success", "examples\\run_report_template_success_demo.blueprint_v2.json", "runs\\latest\\run_report_template_success_runtime_plan.json"),
    ("run-report-color-success", "examples\\run_report_color_success_demo.blueprint_v2.json", "runs\\latest\\run_report_color_success_runtime_plan.json"),
    ("run-report-recognition-miss", "examples\\run_report_recognition_miss_demo.blueprint_v2.json", "runs\\latest\\run_report_recognition_miss_runtime_plan.json"),
    ("debug-artifact-template", "examples\\debug_artifact_template_demo.blueprint_v2.json", "runs\\latest\\debug_artifact_template_runtime_plan.json"),
    ("debug-artifact-color", "examples\\debug_artifact_color_demo.blueprint_v2.json", "runs\\latest\\debug_artifact_color_runtime_plan.json"),
    ("debug-artifact-coordinate-target", "examples\\debug_artifact_coordinate_target_demo.blueprint_v2.json", "runs\\latest\\debug_artifact_coordinate_target_runtime_plan.json"),
    ("debug-preview-template", "examples\\debug_preview_template_demo.blueprint_v2.json", "runs\\latest\\debug_preview_template_runtime_plan.json"),
    ("debug-preview-color", "examples\\debug_preview_color_demo.blueprint_v2.json", "runs\\latest\\debug_preview_color_runtime_plan.json"),
    ("debug-preview-coordinate-target", "examples\\debug_preview_coordinate_target_demo.blueprint_v2.json", "runs\\latest\\debug_preview_coordinate_target_runtime_plan.json"),
    ("watcher-template-hit", "examples\\watcher_template_hit_demo.blueprint_v2.json", "runs\\latest\\watcher_template_hit_runtime_plan.json"),
    ("watcher-color-hit", "examples\\watcher_color_hit_demo.blueprint_v2.json", "runs\\latest\\watcher_color_hit_runtime_plan.json"),
    ("monitor-wait-event", "examples\\monitor_wait_event_demo.blueprint_v2.json", "runs\\latest\\monitor_wait_event_runtime_plan.json"),
    ("watcher-target-click", "examples\\watcher_target_click_demo.blueprint_v2.json", "runs\\latest\\watcher_target_click_runtime_plan.json"),
    ("watcher-stable-hits", "examples\\watcher_stable_hits_demo.blueprint_v2.json", "runs\\latest\\watcher_stable_hits_runtime_plan.json"),
    ("watcher-timeout", "examples\\watcher_timeout_demo.blueprint_v2.json", "runs\\latest\\watcher_timeout_runtime_plan.json"),
    ("watcher-cooldown", "examples\\watcher_cooldown_demo.blueprint_v2.json", "runs\\latest\\watcher_cooldown_runtime_plan.json"),
    ("watcher-rearm", "examples\\watcher_rearm_demo.blueprint_v2.json", "runs\\latest\\watcher_rearm_runtime_plan.json"),
    ("watcher-target-click-advanced", "examples\\watcher_target_click_advanced_demo.blueprint_v2.json", "runs\\latest\\watcher_target_click_advanced_runtime_plan.json"),
    ("watcher-target-offset", "examples\\watcher_target_offset_demo.blueprint_v2.json", "runs\\latest\\watcher_target_offset_runtime_plan.json"),
    ("watcher-target-random", "examples\\watcher_target_random_demo.blueprint_v2.json", "runs\\latest\\watcher_target_random_runtime_plan.json"),
    ("watcher-target-fallback", "examples\\watcher_target_fallback_demo.blueprint_v2.json", "runs\\latest\\watcher_target_fallback_runtime_plan.json"),
    ("multi-template-match-best-score", "examples\\multi_template_match_best_score_demo.blueprint_v2.json", "runs\\latest\\multi_template_match_best_score_runtime_plan.json"),
    ("multi-template-match-priority", "examples\\multi_template_match_priority_demo.blueprint_v2.json", "runs\\latest\\multi_template_match_priority_runtime_plan.json"),
    ("multi-template-target-click", "examples\\multi_template_target_click_demo.blueprint_v2.json", "runs\\latest\\multi_template_target_click_runtime_plan.json"),
    ("multi-template-miss-fallback", "examples\\multi_template_miss_fallback_demo.blueprint_v2.json", "runs\\latest\\multi_template_miss_fallback_runtime_plan.json"),
    ("watcher-multi-template", "examples\\watcher_multi_template_demo.blueprint_v2.json", "runs\\latest\\watcher_multi_template_runtime_plan.json"),
    ("watcher-multi-template-resource-input", "examples\\watcher_multi_template_resource_input_demo.blueprint_v2.json", "runs\\latest\\watcher_multi_template_resource_input_runtime_plan.json"),
    ("output-backend-dry-run", "examples\\output_backend_dry_run_demo.blueprint_v2.json", "runs\\latest\\output_backend_dry_run_runtime_plan.json"),
    ("output-backend-bound-window-contract", "examples\\output_backend_bound_window_contract_demo.blueprint_v2.json", "runs\\latest\\output_backend_bound_window_contract_runtime_plan.json"),
    ("strict-port-action-target", "examples\\strict_port_action_target_demo.blueprint_v2.json", "runs\\latest\\strict_port_action_target_runtime_plan.json"),
    ("auto-data-link-recognition-target", "examples\\auto_data_link_recognition_target_demo.blueprint_v2.json", "runs\\latest\\auto_data_link_recognition_target_runtime_plan.json"),
    ("auto-data-link-action-target-click", "examples\\auto_data_link_action_target_click_demo.blueprint_v2.json", "runs\\latest\\auto_data_link_action_target_click_runtime_plan.json"),
    ("flow-sequence-data-fanout", "examples\\flow_sequence_data_fanout_demo.blueprint_v2.json", "runs\\latest\\flow_sequence_data_fanout_runtime_plan.json"),
    ("condition-group-expression", "examples\\condition_group_expression_demo.blueprint_v2.json", "runs\\latest\\condition_group_expression_runtime_plan.json"),
    ("condition-group-recognition-score", "examples\\condition_group_recognition_score_demo.blueprint_v2.json", "runs\\latest\\condition_group_recognition_score_runtime_plan.json"),
    ("condition-group-template-cases", "examples\\condition_group_template_cases_demo.blueprint_v2.json", "runs\\latest\\condition_group_template_cases_runtime_plan.json"),
    ("condition-group-target-click", "examples\\condition_group_target_click_demo.blueprint_v2.json", "runs\\latest\\condition_group_target_click_runtime_plan.json"),
    ("condition-group-none-matched", "examples\\condition_group_none_matched_demo.blueprint_v2.json", "runs\\latest\\condition_group_none_matched_runtime_plan.json"),
    ("condition-predicate-recognition-group", "examples\\condition_predicate_recognition_group_demo.blueprint_v2.json", "runs\\latest\\condition_predicate_recognition_group_runtime_plan.json"),
    ("condition-predicate-target-exists", "examples\\condition_predicate_target_exists_demo.blueprint_v2.json", "runs\\latest\\condition_predicate_target_exists_runtime_plan.json"),
    ("condition-predicate-bool-logic", "examples\\condition_predicate_bool_logic_demo.blueprint_v2.json", "runs\\latest\\condition_predicate_bool_logic_runtime_plan.json"),
    ("condition-group-active-eval", "examples\\condition_group_active_eval_demo.blueprint_v2.json", "runs\\latest\\condition_group_active_eval_runtime_plan.json"),
    ("wait-any-active-eval", "examples\\wait_any_active_eval_demo.blueprint_v2.json", "runs\\latest\\wait_any_active_eval_runtime_plan.json"),
    ("wait-any-timeout", "examples\\wait_any_timeout_demo.blueprint_v2.json", "runs\\latest\\wait_any_timeout_runtime_plan.json"),
    ("state-machine-scope", "examples\\state_machine_scope_demo.blueprint_v2.json", "runs\\latest\\state_machine_scope_runtime_plan.json"),
    ("state-machine-assert-failure", "examples\\state_machine_assert_failure_demo.blueprint_v2.json", "runs\\latest\\state_machine_assert_failure_runtime_plan.json"),
    # Keep watcher-report-preview last so the latest watcher-monitor-report
    # artifacts include both watcher_events and monitor_events for meta checks.
    ("watcher-report-preview", "examples\\watcher_report_preview_demo.blueprint_v2.json", "runs\\latest\\watcher_report_preview_runtime_plan.json"),
)

REQUIRED_META_COMMANDS: tuple[str, ...] = (
    "main.py runtime-contract --check",
    "main.py feature-parity --check",
    "main.py project-status --check",
    "main.py architecture-guard --root .",
    "tests\\smoke_test.py",
    "main.py debug-artifacts --check",
    "main.py run-report --check",
    "main.py debug-preview --check",
    "main.py debug-surface-summary --check",
    "main.py ui-surface --check",
    "main.py observability-contract --check",
    "main.py ui-debug-surface --check",
    "main.py watcher-monitor-report --check",
    "main.py debug-coverage --check --execution-log",
)

REQUIRED_SCRIPT_MARKERS: tuple[str, ...] = (
    "debug-run",
    "v41593_debug_run.log",
)

REQUIRED_LOG_HEADER_MARKERS: tuple[str, ...] = (
    "Automation Studio V4.15.9.4 debug run",
    "Workdir:",
    "[INFO] PYTHON_EXE=",
)

META_SUCCESS_MARKERS: tuple[tuple[str, str], ...] = (
    ("runtime-contract", "[OK] runtime contract passed:"),
    ("feature-parity", "[OK] feature parity matrix passed:"),
    ("project-status", "[OK] project status docs passed:"),
    ("architecture-guard", "[OK] architecture guard passed:"),
    ("smoke_test", "[OK] smoke_test passed"),
    ("debug-artifacts", "[OK] debug artifacts passed:"),
    ("run-report", "[OK] run report passed:"),
    ("debug-preview", "[OK] debug preview passed:"),
    ("debug-surface-summary", "[OK] debug surface summary passed:"),
    ("ui-surface", "[OK] ui surface passed:"),
    ("observability-contract", "[OK] observability contract passed:"),
    ("ui-debug-surface", "[OK] ui debug surface passed:"),
    ("watcher-monitor-report", "[OK] watcher monitor report passed:"),
)


@dataclass(frozen=True)
class DebugCoverageIssue:
    severity: str
    code: str
    message: str
    path: str = ""

    def format(self) -> str:
        location = f" {self.path}" if self.path else ""
        return f"[{self.severity}] {self.code}{location}: {self.message}"


@dataclass
class DebugCoverageReport:
    issues: list[DebugCoverageIssue] = field(default_factory=list)

    @property
    def errors(self) -> list[DebugCoverageIssue]:
        return [issue for issue in self.issues if issue.severity == "ERROR"]

    @property
    def warnings(self) -> list[DebugCoverageIssue]:
        return [issue for issue in self.issues if issue.severity == "WARN"]

    @property
    def ok(self) -> bool:
        return not self.errors

    def error(self, code: str, message: str, path: str | Path = "") -> None:
        self.issues.append(DebugCoverageIssue("ERROR", code, message, str(path)))

    def warn(self, code: str, message: str, path: str | Path = "") -> None:
        self.issues.append(DebugCoverageIssue("WARN", code, message, str(path)))

    def summary_line(self) -> str:
        return f"errors={len(self.errors)} warnings={len(self.warnings)}"


def _read_text(path: Path, report: DebugCoverageReport, *, missing_code: str, read_code: str) -> str:
    if not path.exists():
        report.error(missing_code, f"file is missing: {path.name}", path)
        return ""
    for encoding in ("utf-8-sig", "utf-8", "mbcs"):
        try:
            return path.read_text(encoding=encoding)
        except UnicodeDecodeError:
            continue
        except LookupError:  # pragma: no cover - mbcs is Windows only
            continue
        except Exception as exc:  # pragma: no cover - CLI path
            report.error(read_code, f"failed to read file: {exc}", path)
            return ""
    report.error(read_code, "failed to decode text file with utf-8/mbcs", path)
    return ""


def _read_batch(path: Path, report: DebugCoverageReport) -> str:
    return _read_text(
        path,
        report,
        missing_code="DEBUG_RUN_BAT_MISSING",
        read_code="DEBUG_RUN_BAT_READ_FAILED",
    )


def _read_execution_log(path: Path, report: DebugCoverageReport) -> str:
    return _read_text(
        path,
        report,
        missing_code="DEBUG_RUN_LOG_MISSING",
        read_code="DEBUG_RUN_LOG_READ_FAILED",
    )


def _normalize(text: str) -> str:
    return " ".join(text.replace("/", "\\").split())


def _contains_command(text: str, command: str) -> bool:
    return _normalize(command) in _normalize(text)


def _required_demo_commands(kind: str, project: str, plan: str) -> tuple[str, ...]:
    return (
        f"main.py create-demo --kind {kind} --output {project}",
        f"main.py validate {project}",
        f"main.py compile {project} --output {plan}",
        f"main.py run {project} --trace",
        f"main.py run {project} --self-check --skip-wait --trace",
    )


def _create_marker(kind: str, project: str) -> str:
    return f"[OK] {kind} demo blueprint_v2 saved: {project}"


def _validate_marker(project: str) -> str:
    return f"[OK] valid blueprint_v2: {project}"


def _compile_marker(plan: str) -> str:
    return f"[OK] runtime_plan saved: {plan}"


def _count(text: str, marker: str) -> int:
    return text.count(marker)


def check_batch_contract(root: str | Path = ".") -> DebugCoverageReport:
    root = Path(root)
    report = DebugCoverageReport()
    path = root / DEBUG_RUN_BAT
    text = _read_batch(path, report)
    if not text:
        return report

    for marker in REQUIRED_SCRIPT_MARKERS:
        if marker not in text:
            report.error("DEBUG_RUN_MARKER_MISSING", f"required debug-run script marker missing: {marker!r}", path)

    if not _contains_command(text, "main.py debug-run --log runs\\latest\\v41593_debug_run.log"):
        report.error(
            "DEBUG_RUN_DELEGATE_MISSING",
            "run_all_debug_to_log.bat must delegate to Python debug-run so execution order has one source of truth",
            path,
        )
    if "exit /b %RC%" not in text:
        report.error("DEBUG_RUN_NO_FAIL_FAST", "debug runner must exit with the failed command return code", path)
    if "[DONE] Debug run finished" not in text:
        report.warn(
            "DEBUG_RUN_DONE_MARKER_DELEGATED",
            "DONE marker is printed by Python debug-run; batch wrapper may not print it directly",
            path,
        )
    return report

def check_execution_log(root: str | Path = ".", execution_log: str | Path = DEFAULT_EXECUTION_LOG) -> DebugCoverageReport:
    root = Path(root)
    log_path = Path(execution_log)
    if not log_path.is_absolute():
        log_path = root / log_path

    report = DebugCoverageReport()
    text = _read_execution_log(log_path, report)
    if not text:
        return report

    for marker in REQUIRED_LOG_HEADER_MARKERS:
        if marker not in text:
            report.error("DEBUG_RUN_LOG_HEADER_MISSING", f"required execution-log header marker missing: {marker!r}", log_path)

    for kind, project, plan in DEMO_KINDS:
        for command in _required_demo_commands(kind, project, plan):
            if not _contains_command(text, command):
                report.error("DEBUG_RUN_LOG_COMMAND_MISSING", f"execution log missing {kind!r} command: {command}", log_path)
        for marker in (_create_marker(kind, project), _validate_marker(project), _compile_marker(plan)):
            if marker not in text:
                report.error("DEBUG_RUN_LOG_SUCCESS_MARKER_MISSING", f"execution log missing {kind!r} success marker: {marker}", log_path)

    expected_demo_count = len(DEMO_KINDS)
    if _count(text, "[OK] run finished mode=normal") < expected_demo_count:
        report.error(
            "DEBUG_RUN_LOG_NORMAL_RUN_COUNT_LOW",
            f"expected at least {expected_demo_count} normal run success markers, got {_count(text, '[OK] run finished mode=normal')}",
            log_path,
        )
    if _count(text, "[OK] run finished mode=self_check") < expected_demo_count:
        report.error(
            "DEBUG_RUN_LOG_SELF_CHECK_COUNT_LOW",
            f"expected at least {expected_demo_count} self-check run success markers, got {_count(text, '[OK] run finished mode=self_check')}",
            log_path,
        )

    for command in REQUIRED_META_COMMANDS:
        if not _contains_command(text, command):
            report.error("DEBUG_RUN_LOG_META_COMMAND_MISSING", f"execution log missing meta-check command: {command}", log_path)
    for name, marker in META_SUCCESS_MARKERS:
        if marker not in text:
            report.error("DEBUG_RUN_LOG_META_SUCCESS_MISSING", f"execution log missing {name!r} success marker: {marker}", log_path)

    if "[ERROR] command failed" in text or "Traceback (most recent call last)" in text:
        report.error("DEBUG_RUN_LOG_HAS_FAILURE", "execution log contains a failure/traceback marker", log_path)
    # Do not require the final DONE marker during in-batch verification.
    # run_all_debug_to_log.bat calls this checker before it prints DONE, so
    # requiring that marker here would create a false warning.
    return report


def merge_reports(*reports: DebugCoverageReport) -> DebugCoverageReport:
    merged = DebugCoverageReport()
    for report in reports:
        merged.issues.extend(report.issues)
    return merged


def check_debug_coverage(
    root: str | Path = ".",
    *,
    execution_log: str | Path | None = None,
) -> DebugCoverageReport:
    reports = [check_batch_contract(root)]
    if execution_log:
        reports.append(check_execution_log(root, execution_log))
    return merge_reports(*reports)


def describe_debug_coverage() -> str:
    lines = [
        "Debug Run Coverage v2",
        "=====================",
        "",
        f"batch={DEBUG_RUN_BAT}",
        f"default_execution_log={DEFAULT_EXECUTION_LOG}",
        "",
        "Required demo coverage:",
    ]
    for kind, project, _plan in DEMO_KINDS:
        lines.append(f"  - {kind}: create / validate / compile / run / self-check ({project})")
    lines.extend(["", "Required meta checks:"])
    for command in REQUIRED_META_COMMANDS:
        lines.append(f"  - {command}")
    lines.extend([
        "",
        "Execution-log verification:",
        "  - command lines must appear in the produced log",
        "  - create / validate / compile success markers must appear for each demo",
        "  - normal/self-check run success count must cover all demos",
        "  - meta-check success markers must appear",
    ])
    return "\n".join(lines)


def print_debug_coverage(
    root: str | Path = ".",
    *,
    check: bool = False,
    execution_log: str | Path | None = None,
) -> int:
    print(describe_debug_coverage())
    if not check:
        return 0
    report = check_debug_coverage(root, execution_log=execution_log)
    for issue in report.issues:
        print(issue.format())
    if report.ok:
        mode = "batch+execution-log" if execution_log else "batch"
        print(f"[OK] debug coverage passed: mode={mode} {report.summary_line()}")
        return 0
    print(f"[ERROR] debug coverage failed: {report.summary_line()}")
    return 1
