from __future__ import annotations

from pathlib import Path

from automation_studio.blueprint_v2 import (
    make_probe_action_demo_project,
    save_blueprint_v2,
)
from automation_studio.cli.diagnostic_commands import (
    _expected_declared_host_capability_fail_closed,
)
from automation_studio.debug_coverage import (
    DEBUG_RUN_EXPECTED_HOST_CAPABILITY_FAIL_CLOSED_PREFIX,
    check_execution_log,
)
from automation_studio.canonical_application_cli_contract import (
    format_canonical_application_run_success,
)
from automation_studio import debug_coverage


def test_probe_normal_debug_run_accepts_only_declared_missing_probe_executor(
    tmp_path: Path,
) -> None:
    project_path = tmp_path / "probe_action_demo.blueprint_v2.json"
    save_blueprint_v2(make_probe_action_demo_project(), project_path)
    argv = ["main.py", "run", str(project_path), "--trace"]

    capabilities = _expected_declared_host_capability_fail_closed(
        argv,
        (
            "NodeExecutionContextAdmissionError: "
            "NODE_EXECUTION_HOST_CAPABILITY_MISSING:"
            "node=probe_button:spec=vision.template_match:"
            "context=canonical_live_product:"
            "reason=NODE_EXECUTION_HOST_CAPABILITY_MISSING:"
            "missing=probe_executor"
        ),
        1,
    )

    assert "probe_executor" in capabilities
    assert _expected_declared_host_capability_fail_closed(
        argv,
        "unrelated runtime failure",
        1,
    ) == ()


def test_debug_coverage_counts_declared_host_capability_fail_closed_as_normal_outcome(
    tmp_path: Path,
) -> None:
    lines: list[str] = list(debug_coverage.REQUIRED_LOG_HEADER_MARKERS)
    for kind, project, plan in debug_coverage.DEMO_KINDS:
        lines.extend(debug_coverage._required_demo_commands(kind, project, plan))
        lines.extend(
            (
                debug_coverage._create_marker(kind, project),
                debug_coverage._validate_marker(project),
                debug_coverage._compile_marker(plan),
            )
        )
        if kind == "probe":
            lines.append(
                f"{DEBUG_RUN_EXPECTED_HOST_CAPABILITY_FAIL_CLOSED_PREFIX} "
                f"project={project} required=probe_executor"
            )
        else:
            lines.append(
                format_canonical_application_run_success(
                    mode="normal",
                    run_id=f"normal-{kind}",
                    state="completed",
                    elapsed_ms=1,
                    visited=["entry"],
                )
            )
        lines.append(
            format_canonical_application_run_success(
                mode="self_check",
                run_id=f"self-check-{kind}",
                state="completed",
                elapsed_ms=1,
                visited=["entry"],
            )
        )

    lines.extend(debug_coverage.REQUIRED_META_COMMANDS)
    lines.extend(marker for _name, marker in debug_coverage.META_SUCCESS_MARKERS)
    log_path = tmp_path / "local_debug_run.log"
    log_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    report = check_execution_log(tmp_path, log_path)

    assert report.ok, [issue.format() for issue in report.issues]
