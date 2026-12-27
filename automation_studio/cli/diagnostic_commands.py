from __future__ import annotations

import argparse
import contextlib
import io
import os
import sys
import time
import uuid
from pathlib import Path
from typing import Iterator

from automation_studio import APP_VERSION
from automation_studio.disposable_product_workspace import (
    RESIDENT_STATE_DIR_ENV,
    DisposableProductWorkspace,
)
from automation_studio.debug_coverage import (
    DEBUG_RUN_EXPECTED_HOST_CAPABILITY_FAIL_CLOSED_PREFIX,
    DEMO_KINDS,
    DEFAULT_EXECUTION_LOG,
)
from automation_studio.nodes import default_registry
from automation_studio.nodes.execution_context import (
    runtime_plan_execution_context_requirements,
)
from automation_studio.nodes.specs import (
    EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
    EXECUTION_CONTEXT_SELF_CHECK,
)
from automation_studio.resource_manager import print_resource_audit
from automation_studio.watcher_monitor_report import print_watcher_monitor_report
from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.runtime_plan import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.contract import describe_runtime_contract, validate_runtime_plan_contract

from .command_registry import ArgumentSpec, RegisteredCommand
from .command_spec import CommandCategory, CommandSpec, RegistrationMode


def cmd_version(args: argparse.Namespace) -> int:
    del args
    print(APP_VERSION)
    return 0


def cmd_architecture_guard(args: argparse.Namespace) -> int:
    # Import inside the command path so the CLI uses the current module object
    # and never depends on a stale main.py binding.
    from automation_studio import architecture_guard as _architecture_guard

    report = _architecture_guard.run_architecture_guard(
        root=args.root,
        blueprint_paths=args.project or [],
        runtime_plan_paths=args.runtime_plan or [],
        include_examples=not args.no_examples,
        include_user_examples=bool(getattr(args, "include_user_examples", False)),
    )
    _architecture_guard.print_guard_report(report)
    return 0 if report.ok else 1


def cmd_runtime_contract(args: argparse.Namespace) -> int:
    print(describe_runtime_contract())
    if not args.check:
        return 0
    registry = default_registry()
    projects = list(args.project or [])
    if not projects:
        projects = [project for _kind, project, _plan in DEMO_KINDS]
    failed = False
    for project_path in projects:
        project = load_blueprint_v2(project_path)
        plan = compile_blueprint_v2_to_runtime_plan(project, registry, source_path=project_path)
        report = validate_runtime_plan_contract(plan, path=project_path)
        for issue in report.issues:
            print(issue.format())
        if report.ok:
            print(
                f"[OK] runtime contract passed: {project_path} "
                f"nodes={len(plan.nodes)} edges={len(plan.edges)} resources={len(plan.resources)}"
            )
        else:
            failed = True
            print(f"[ERROR] runtime contract failed: {project_path} {report.summary_line()}")
    return 1 if failed else 0


def cmd_resource_audit(args: argparse.Namespace) -> int:
    return int(print_resource_audit(
        projects=list(args.project or []),
        check=bool(args.check),
        output_dir=args.output_dir,
        strict_missing=bool(args.strict_missing),
    ))


def _root_cli_parser():
    # Avoid importing root main.py a second time when it is executing as
    # __main__. The command registry owns handlers; root main owns only parser
    # composition during this maintenance stage.
    import importlib

    for module_name in ("main", "__main__"):
        module = sys.modules.get(module_name)
        builder = getattr(module, "build_parser", None) if module is not None else None
        if callable(builder):
            return builder()
    module = importlib.import_module("main")
    return module.build_parser()


def _declared_host_capabilities_for_normal_debug_run(
    argv: list[str],
) -> tuple[str, ...]:
    """Return canonical-live host capabilities declared by one debug demo run.

    The debug harness may intentionally exercise a normal canonical run without
    provisioning fixture-only host executors. In that case a materialization
    fail-closed result is expected only when the current NodeSpec contract
    actually declares host capabilities for the compiled Saved Blueprint.
    """
    if (
        len(argv) < 3
        or argv[0] != "main.py"
        or argv[1] != "run"
        or "--self-check" in argv
    ):
        return ()
    registry = default_registry()
    project_path = Path(argv[2])
    project = load_blueprint_v2(project_path)
    plan = compile_blueprint_v2_to_runtime_plan(project, registry)
    live_requirements = runtime_plan_execution_context_requirements(
        plan,
        registry,
        EXECUTION_CONTEXT_CANONICAL_LIVE_PRODUCT,
    )
    self_check_requirements = runtime_plan_execution_context_requirements(
        plan,
        registry,
        EXECUTION_CONTEXT_SELF_CHECK,
    )
    self_check_required = {
        str(item) for item in self_check_requirements.required_host_capabilities
    }
    return tuple(
        str(item)
        for item in live_requirements.required_host_capabilities
        if str(item) not in self_check_required
    )


def _expected_declared_host_capability_fail_closed(
    argv: list[str],
    output: str,
    return_code: int,
) -> tuple[str, ...]:
    if int(return_code) == 0:
        return ()
    if "NODE_EXECUTION_HOST_CAPABILITY_MISSING" not in str(output or ""):
        return ()
    try:
        capabilities = _declared_host_capabilities_for_normal_debug_run(argv)
    except Exception:
        return ()
    if not capabilities:
        return ()
    if not any(f"missing={capability}" in output for capability in capabilities):
        return ()
    return capabilities


def _run_internal_cli(argv: list[str]) -> int:
    if argv == ["--version"]:
        print(sys.version.split()[0])
        return 0
    if len(argv) >= 2 and argv[0] == "-m":
        import importlib

        module_name = argv[1]
        module = importlib.import_module(module_name)
        module_main = getattr(module, "main", None)
        if not callable(module_main):
            raise RuntimeError(f"debug-run module entrypoint has no callable main(argv): {module_name}")
        return int(module_main(argv[2:]))
    if len(argv) == 1 and argv[0].replace("/", "\\") == "tests\\smoke_test.py":
        import runpy

        try:
            runpy.run_path("tests/smoke_test.py", run_name="__main__")
            return 0
        except SystemExit as exc:
            return int(exc.code or 0)
    if argv and argv[0] == "main.py":
        argv = argv[1:]
    parser = _root_cli_parser()
    ns = parser.parse_args(argv)
    return int(ns.func(ns))


@contextlib.contextmanager
def isolated_diagnostic_environment(
    root: Path,
    *,
    apply_process_env: bool = False,
) -> Iterator[dict[str, str]]:
    """Isolate diagnostic demo runs from the user's live resident_state."""
    if str(os.environ.get(RESIDENT_STATE_DIR_ENV, "") or "").strip():
        yield dict(os.environ)
        return
    workspace_parent = Path(root).resolve() / "runs"
    workspace_parent.mkdir(parents=True, exist_ok=True)
    workspace = DisposableProductWorkspace.create(
        workspace_parent / f".diag_workspace_{os.getpid()}_{uuid.uuid4().hex[:8]}"
    )
    saved_env = dict(os.environ) if apply_process_env else None
    canonical_mod = sys.modules.get("automation_studio.canonical_application_run_service") if apply_process_env else None
    prev_service = getattr(canonical_mod, "_DEFAULT_APPLICATION_RUN_SERVICE", None) if canonical_mod is not None else None
    isolated_env = workspace.environment(os.environ)
    try:
        if apply_process_env:
            if canonical_mod is not None and prev_service is not None:
                canonical_mod._DEFAULT_APPLICATION_RUN_SERVICE = None
            os.environ.clear()
            os.environ.update(isolated_env)
        yield isolated_env
    finally:
        if apply_process_env:
            active_mod = sys.modules.get("automation_studio.canonical_application_run_service")
            if active_mod is not None:
                active_service = getattr(active_mod, "_DEFAULT_APPLICATION_RUN_SERVICE", None)
                if active_service is not None and active_service is not prev_service:
                    try:
                        active_mod.close_canonical_application_run_service()
                    finally:
                        active_mod._DEFAULT_APPLICATION_RUN_SERVICE = prev_service
                elif canonical_mod is not None:
                    active_mod._DEFAULT_APPLICATION_RUN_SERVICE = prev_service
            assert saved_env is not None
            os.environ.clear()
            os.environ.update(saved_env)
        workspace.cleanup()


def cmd_watcher_monitor_report(args: argparse.Namespace) -> int:
    if bool(getattr(args, "seed_demo", False)):
        root = Path(args.root).resolve()
        old_cwd = Path.cwd()
        with isolated_diagnostic_environment(root, apply_process_env=True):
            try:
                os.chdir(root)
                rc = _run_internal_cli([
                    "main.py",
                    "create-demo",
                    "--kind",
                    "watcher-report-preview",
                    "--output",
                    "examples\\watcher_report_preview_demo.blueprint_v2.json",
                ])
                if rc != 0:
                    return rc
                rc = _run_internal_cli(["main.py", "run", "examples\\watcher_report_preview_demo.blueprint_v2.json", "--self-check", "--skip-wait", "--trace"])
                if rc != 0:
                    return rc
            finally:
                os.chdir(old_cwd)
    return int(print_watcher_monitor_report(root=args.root, check=bool(args.check), report_dir=args.report_dir, print_text=bool(args.print)))


def debug_run_steps(log_path: str) -> list[tuple[str, list[str]]]:
    from automation_studio.debug_runner import build_debug_run_steps

    return [(step.label, list(step.args)) for step in build_debug_run_steps(log_path)]


def cmd_debug_run(args: argparse.Namespace) -> int:
    root = Path(args.root).resolve()
    log = Path(args.log or DEFAULT_EXECUTION_LOG)
    if not log.is_absolute():
        log = root / log
    log.parent.mkdir(parents=True, exist_ok=True)
    log_arg = str(log.relative_to(root)) if log.is_relative_to(root) else str(log)

    executable_label = ".venv\\Scripts\\python.exe" if (root / ".venv" / "Scripts" / "python.exe").exists() else sys.executable
    header = f"Automation Studio {APP_VERSION} debug run"
    log.write_text(f"{header}\nWorkdir: {root}\n\n", encoding="utf-8")

    def write(line: str = "") -> None:
        with log.open("a", encoding="utf-8") as f:
            f.write(line + "\n")

    print(header)
    print(f"Workdir: {root}")
    print(f"[INFO] PYTHON_EXE={executable_label}")
    write(f"[INFO] PYTHON_EXE={executable_label}")

    old_cwd = Path.cwd()
    with isolated_diagnostic_environment(root, apply_process_env=True):
        try:
            os.chdir(root)
            step_timings: list[tuple[str, int]] = []
            for label, argv in debug_run_steps(log_arg):
                display = " ".join([executable_label, *argv])
                print(f"\n> {display}")
                write()
                write(f"> {display}")
                write(f"[TIMING_START] debug-step label={label!r} command={display}")
                start_time = time.perf_counter()
                buffer = io.StringIO()
                with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(buffer):
                    try:
                        rc = _run_internal_cli(list(argv))
                    except SystemExit as exc:  # argparse-compatible path
                        rc = int(exc.code or 0)
                duration_ms = int(round((time.perf_counter() - start_time) * 1000))
                step_timings.append((label, duration_ms))
                output = buffer.getvalue()
                if output:
                    with log.open("a", encoding="utf-8") as f:
                        f.write(output)
                        if not output.endswith("\n"):
                            f.write("\n")
                write(f"[TIMING_FINISH] debug-step label={label!r} duration_ms={duration_ms}")
                if rc != 0:
                    expected_capabilities = _expected_declared_host_capability_fail_closed(
                        list(argv),
                        output,
                        rc,
                    )
                    if expected_capabilities:
                        # The full in-process output was already written to
                        # local_debug_run.log. Retain its exact fail-closed marker
                        # here without duplicating a potentially huge trace into
                        # the outer Full Local Regression log.
                        marker = (
                            f"{DEBUG_RUN_EXPECTED_HOST_CAPABILITY_FAIL_CLOSED_PREFIX} "
                            f"project={argv[2]} "
                            f"required={','.join(expected_capabilities)}"
                        )
                        print(marker)
                        write(marker)
                        continue
                    if output:
                        # Keep the authoritative full trace on disk; only the
                        # duplicate console output is bounded. This still shows
                        # the terminal failure while avoiding multi-million-line
                        # copies in local_regression_latest.log.
                        tail = output[-12000:]
                        if len(tail) < len(output):
                            print(f"[INFO] full failed-step output saved at {log_arg}; showing last {len(tail)} characters")
                        print(tail, end="" if tail.endswith("\n") else "\n")
                    msg = f"[ERROR] command failed with code {rc}: {display}"
                    print(msg)
                    write(msg)
                    return int(rc)
                print(f"[OK] {label} ({duration_ms} ms)")
            write()
            write("Debug run timing summary")
            write("========================")
            for index, (label, duration_ms) in enumerate(sorted(step_timings, key=lambda item: item[1], reverse=True)[:20], start=1):
                write(f"  {index:02d}. {label}: {duration_ms} ms")
        finally:
            os.chdir(old_cwd)

    done = f"[DONE] Debug run finished. Open {log_arg} if needed."
    print("\n" + done)
    write(done)
    return 0


COMMANDS = (
    RegisteredCommand(
        spec=CommandSpec(
            name="version",
            handler_name="cmd_version",
            category=CommandCategory.DIAGNOSTIC,
            authority_class="READ_ONLY_OR_REPORTING",
            registration_mode=RegistrationMode.REGISTRY,
            owner_module="automation_studio.cli.diagnostic_commands",
            help="print the Automation Studio application version",
        ),
    ),
    RegisteredCommand(
        spec=CommandSpec(
            name="architecture-guard",
            handler_name="cmd_architecture_guard",
            category=CommandCategory.DIAGNOSTIC,
            authority_class="READ_ONLY_OR_REPORTING",
            registration_mode=RegistrationMode.REGISTRY,
            owner_module="automation_studio.cli.diagnostic_commands",
            help="check modular architecture guardrails and legacy pollution boundaries",
        ),
        arguments=(
            ArgumentSpec(("--root",), {"default": ".", "help": "project root to scan"}),
            ArgumentSpec(("--project",), {"action": "append", "default": [], "help": "extra blueprint_v2 json to check; can be passed multiple times"}),
            ArgumentSpec(("--runtime-plan",), {"action": "append", "default": [], "help": "runtime_plan json to check; can be passed multiple times"}),
            ArgumentSpec(("--no-examples",), {"action": "store_true", "help": "do not auto-scan managed demo examples"}),
            ArgumentSpec(("--include-user-examples",), {"action": "store_true", "help": "also scan unmanaged examples/*.json scratch/user projects"}),
        ),
    ),
    RegisteredCommand(
        spec=CommandSpec(
            name="runtime-contract",
            handler_name="cmd_runtime_contract",
            category=CommandCategory.DIAGNOSTIC,
            authority_class="READ_ONLY_OR_REPORTING",
            registration_mode=RegistrationMode.REGISTRY,
            owner_module="automation_studio.cli.diagnostic_commands",
            help="print/check RuntimePlan Contract v1 boundaries",
        ),
        arguments=(
            ArgumentSpec(("--check",), {"action": "store_true", "help": "compile demo/projects and validate RuntimePlan contract"}),
            ArgumentSpec(("--project",), {"action": "append", "default": [], "help": "blueprint_v2 project to compile/check; can be passed multiple times"}),
        ),
    ),
    RegisteredCommand(
        spec=CommandSpec(
            name="watcher-monitor-report",
            handler_name="cmd_watcher_monitor_report",
            category=CommandCategory.DIAGNOSTIC,
            authority_class="READ_ONLY_OR_REPORTING",
            registration_mode=RegistrationMode.REGISTRY,
            owner_module="automation_studio.cli.diagnostic_commands",
            help="print/check Watcher / Monitor event log and UI report files",
        ),
        arguments=(
            ArgumentSpec(("--root",), {"default": ".", "help": "project root containing runs/latest"}),
            ArgumentSpec(("--check",), {"action": "store_true", "help": "verify watcher/monitor report files and fields"}),
            ArgumentSpec(("--print",), {"action": "store_true", "help": "print watcher_monitor_summary.txt after the header"}),
            ArgumentSpec(("--report-dir",), {"default": "runs/latest", "help": "directory containing watcher/monitor report files"}),
            ArgumentSpec(("--seed-demo",), {"action": "store_true", "help": "create and run watcher-report-preview demo before checking/printing reports"}),
        ),
    ),
    RegisteredCommand(
        spec=CommandSpec(
            name="resource-audit",
            handler_name="cmd_resource_audit",
            category=CommandCategory.DIAGNOSTIC,
            authority_class="READ_ONLY_OR_REPORTING",
            registration_mode=RegistrationMode.REGISTRY,
            owner_module="automation_studio.cli.diagnostic_commands",
            help="audit blueprint_v2 resource/path references and write runs/latest/resource_audit.*",
        ),
        arguments=(
            ArgumentSpec(("--project",), {"action": "append", "default": [], "help": "blueprint_v2 project to audit; can be passed multiple times"}),
            ArgumentSpec(("--check",), {"action": "store_true", "help": "fail on audit errors; missing external files are warnings unless --strict-missing is set"}),
            ArgumentSpec(("--strict-missing",), {"action": "store_true", "help": "treat missing external path references as errors"}),
            ArgumentSpec(("--output-dir",), {"default": "runs/latest", "help": "directory for resource_audit.json/txt"}),
        ),
    ),
    RegisteredCommand(
        spec=CommandSpec(
            name="debug-run",
            handler_name="cmd_debug_run",
            category=CommandCategory.DIAGNOSTIC,
            authority_class="READ_ONLY_OR_REPORTING",
            registration_mode=RegistrationMode.REGISTRY,
            owner_module="automation_studio.cli.diagnostic_commands",
            help="run the canonical full debug regression and write a verifiable log",
        ),
        arguments=(
            ArgumentSpec(("--root",), {"default": ".", "help": "project root to run regression in"}),
            ArgumentSpec(("--log",), {"default": "runs/latest/v4180_debug_run.log", "help": "debug execution log path"}),
        ),
    ),
)


__all__ = [
    "COMMANDS",
    "cmd_version",
    "cmd_architecture_guard",
    "cmd_project_status",
    "cmd_runtime_contract",
]
