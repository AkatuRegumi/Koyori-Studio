from __future__ import annotations

import argparse

from automation_studio.canonical_application_cli_contract import format_canonical_application_run_success
from automation_studio.debug_artifacts import write_debug_artifacts
from automation_studio.debug_preview import write_debug_preview
from automation_studio.debug_surface_summary import (
    build_debug_surface_summary,
    write_debug_surface_summary,
)
from automation_studio.run_reports import write_run_reports
from automation_studio.watcher_monitor_report import write_watcher_monitor_report

from .command_registry import ArgumentSpec, RegisteredCommand
from .command_spec import CommandCategory, CommandSpec, RegistrationMode


def cmd_run(args: argparse.Namespace) -> int:
    from automation_studio.canonical_application_run_service import (
        APPLICATION_MODE_DRY_RUN,
        CanonicalApplicationRunRequest,
        run_canonical_application,
    )

    outcome = run_canonical_application(
        CanonicalApplicationRunRequest(
            project_path=args.project,
            max_steps=100,
            run_timeout_ms=int(getattr(args, "run_timeout_ms", 0) or 0),
            self_check=bool(args.self_check),
            skip_wait=bool(args.skip_wait),
            execution_mode=APPLICATION_MODE_DRY_RUN,
            operator_confirmed_real_input=False,
            source_surface="root_product_cli",
        )
    )

    def _print_canonical_run_trace() -> None:
        for entry in outcome.view_model.run_trace.entries:
            cause = (f" cause=#{entry.caused_by_sequence}" if entry.caused_by_sequence is not None else "")
            entity = (f" entity={entry.entity_id}" if entry.entity_id else "")
            print(
                f"[RUN_TRACE] #{entry.sequence} {entry.category} {entry.event} "
                f"phase={entry.phase or '-'} state={entry.state or '-'}"
                f"{entity}{cause} {entry.detail}".rstrip()
            )

    def _print_runtime_topology() -> None:
        topology = outcome.view_model.runtime_topology
        print(
            f"[RUNTIME_TOPOLOGY] revision={topology.revision} nodes={len(topology.nodes)} "
            f"edges={len(topology.edges)} stale={topology.stale_subject_count} "
            f"unknown={topology.unknown_subject_count} active_leases={topology.active_frame_lease_count} "
            f"generation_consistent={topology.generation_consistent} "
            f"input_clean={topology.input_ownership_clean}"
        )
        for node in topology.nodes:
            freshness = f" freshness={node.freshness_subject_id}" if node.freshness_subject_id else ""
            print(
                f"[RUNTIME_TOPOLOGY_NODE] {node.node_id} kind={node.kind} "
                f"status={node.status}{freshness} identity={node.identity or '-'}"
            )
        for item in topology.freshness:
            print(
                f"[RUNTIME_FRESHNESS] {item.subject_id} status={item.status} "
                f"frame={item.frame_id or '-'} age_ms={item.age_ms} max_age_ms={item.max_age_ms} "
                f"reason={item.reason or '-'}"
            )

    result = outcome.result
    if result is None:
        if args.trace:
            _print_canonical_run_trace()
        if args.topology:
            _print_runtime_topology()
        receipt = outcome.receipt
        print(
            f"[ERROR] canonical product run failed before Runner "
            f"run_id={receipt.run_id} phase={receipt.phase} "
            f"reason={receipt.terminal_reason}: {receipt.error}"
        )
        return 1

    result.metadata = dict(getattr(result, "metadata", {}) or {})
    result.metadata.update(
        {
            "canonical_application_entry": outcome.contract,
            "canonical_application_run_id": outcome.run_id,
            "canonical_application_receipt": outcome.receipt.to_dict(),
            "canonical_application_view_revision": outcome.view_model.revision,
            "canonical_application_view_lifecycle": outcome.view_model.lifecycle_state,
            "product_run_trace_contract": outcome.view_model.run_trace.contract,
            "product_run_trace_revision": outcome.view_model.run_trace.revision,
            "product_run_trace_entry_count": len(outcome.view_model.run_trace.entries),
            "product_run_terminal_explanation": outcome.view_model.run_trace.terminal_explanation.to_dict(),
            "runtime_topology_contract": outcome.view_model.runtime_topology.contract,
            "runtime_topology_revision": outcome.view_model.runtime_topology.revision,
            "runtime_topology_node_count": len(outcome.view_model.runtime_topology.nodes),
            "runtime_topology_edge_count": len(outcome.view_model.runtime_topology.edges),
            "runtime_topology_generation_consistent": outcome.view_model.runtime_topology.generation_consistent,
            "runtime_topology_active_frame_lease_count": outcome.view_model.runtime_topology.active_frame_lease_count,
            "direct_runner_fallback": False,
            "mutable_runcontrol_exposed": False,
        }
    )
    debug_surface = build_debug_surface_summary(result, project_path=args.project)
    write_debug_artifacts(result, project_path=args.project, output_dir="runs/latest")
    write_run_reports(
        result,
        project_path=args.project,
        output_dir="runs/latest",
        debug_surface_summary=debug_surface,
    )
    write_debug_preview(result, project_path=args.project, output_dir="runs/latest")
    write_debug_surface_summary(
        result,
        project_path=args.project,
        output_dir="runs/latest",
        summary=debug_surface,
    )
    write_watcher_monitor_report(result, project_path=args.project, output_dir="runs/latest")
    if args.self_check:
        print("[INFO] self-check mode enabled: product execution remains dry-run.")
    for line in result.log_lines:
        print(f"[LOG] {line}")
    if args.trace:
        _print_canonical_run_trace()
        for event in result.trace:
            print(f"[TRACE] {event.node_id} op={event.op} outcome={event.outcome} {event.detail}".rstrip())
    if args.topology:
        _print_runtime_topology()
    if result.ok and outcome.receipt.ok:
        print(
            format_canonical_application_run_success(
                mode=result.mode,
                run_id=result.run_id,
                state=result.run_state,
                elapsed_ms=result.run_elapsed_ms,
                visited=result.visited,
            )
        )
        return 0
    if str(result.run_state).lower() == "timeout":
        print(
            f"[TIMEOUT] canonical run stopped by RunControl timeout mode={result.mode} "
            f"run_id={result.run_id} state={result.run_state} elapsed_ms={result.run_elapsed_ms}: {result.error}"
        )
        return 1
    if str(result.run_state).lower() in {"stopped", "cancelled"}:
        print(
            f"[STOPPED] canonical run controlled stop mode={result.mode} "
            f"run_id={result.run_id} state={result.run_state} elapsed_ms={result.run_elapsed_ms}: {result.error}"
        )
        return 1
    print(
        f"[ERROR] canonical run failed mode={result.mode} run_id={result.run_id} "
        f"state={result.run_state} elapsed_ms={result.run_elapsed_ms}: {result.error}"
    )
    return 1


COMMANDS = (
    RegisteredCommand(
        spec=CommandSpec(
            name="run",
            handler_name="cmd_run",
            category=CommandCategory.PRODUCT,
            authority_class="CANONICAL_PRODUCT",
            product_capability_source=True,
            canonical_execution_required=True,
            registration_mode=RegistrationMode.REGISTRY,
            owner_module="automation_studio.cli.product_commands",
            help="run blueprint_v2 with minimal clean RuntimePlan runner",
        ),
        arguments=(
            ArgumentSpec(("project",), {}),
            ArgumentSpec(("--trace",), {"action": "store_true", "help": "print RuntimePlan trace events"}),
            ArgumentSpec(("--topology",), {"action": "store_true", "help": "print read-only runtime topology and freshness projection"}),
            ArgumentSpec(("--self-check",), {"action": "store_true", "help": "force probes to success and dry-run input actions for structural self-check"}),
            ArgumentSpec(("--skip-wait",), {"action": "store_true", "help": "skip wait sleep in runtime smoke/self-check runs"}),
            ArgumentSpec(("--run-timeout-ms",), {"type": int, "default": 0, "help": "optional global RunControl timeout in milliseconds"}),
        ),
    ),
)


__all__ = ["COMMANDS", "cmd_run"]
