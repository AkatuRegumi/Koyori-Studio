from __future__ import annotations

import ast
from copy import deepcopy
from dataclasses import FrozenInstanceError
import json
import tempfile
from pathlib import Path
from typing import Any
from unittest.mock import patch

from automation_studio.approved_model_runtime_admission_v4253 import (
    V4253_PROJECT,
    V4253_TOY_TITLE,
    _copy_fixture as _copy_v4253_runtime_fixture,
    _admit_ready_runtime_bindings as _admit_v4253_runtime_bindings,
)
from automation_studio.blueprint_runtime_product import RuntimeServiceBundle
from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_DRY_RUN,
    CanonicalApplicationRunRequest,
    CanonicalApplicationRunService,
)
from automation_studio.canonical_product_run_service import (
    CanonicalProductRunRequest,
    run_canonical_product,
)
from automation_studio.canonical_product_run_service_v4254 import V4254_MINIMAL_PROJECT
from automation_studio.generic_capture_source_window_binding_v4246 import (
    _StaticProvider,
    _WindowService,
    _toy_window,
)
from automation_studio.generic_input_product_v4249 import RecordingInputService
from automation_studio.multi_behavior_closure_v4252 import (
    V4252_PROJECT,
    MoveExecutorRecorder,
    MultiBehaviorPolicyWorld,
)
from automation_studio.product_runtime_topology import (
    FRESHNESS_FRESH,
    FRESHNESS_STALE,
    PRODUCT_RUNTIME_TOPOLOGY_CONTRACT,
    ProductRuntimeTopologyBuilder,
)
from automation_studio.product_run_viewmodel import ProductRunViewProjector

V4258_SCHEMA = "v4258_readonly_runtime_topology_freshness_projection_report_v0_1"
V4258_CONTRACT = PRODUCT_RUNTIME_TOPOLOGY_CONTRACT
V4258_PRIMARY_STATE_DELTA = (
    "one_canonical_run_id_publishes_one_deeply_immutable_readonly_runtime_topology_with_component_"
    "identities_relationships_frame_scene_evidence_freshness_generation_framelease_controller_"
    "inputownership_and_modelresource_projection_without_runner_semantic_change_resource_ownership_"
    "qt_orchestration_or_u3_visual_redesign"
)
V4258_SAFETY_DOMAIN = "u2_readonly_runtime_topology_and_freshness_projection"
V4258_FOCUSED_BUDGET = "1/2"
V4258_REPORT_JSON = "v4258_readonly_runtime_topology_freshness_projection_report.json"
V4258_REPORT_TXT = "v4258_readonly_runtime_topology_freshness_projection_report.txt"


def _node_kinds(topology: Any) -> set[str]:
    return {item.kind for item in topology.nodes}


def _relations(topology: Any) -> set[str]:
    return {item.relation for item in topology.edges}


def _base_product_topology_case() -> dict[str, Any]:
    outcome = CanonicalApplicationRunService().run(
        CanonicalApplicationRunRequest(
            project_path=V4254_MINIMAL_PROJECT,
            skip_wait=True,
            execution_mode=APPLICATION_MODE_DRY_RUN,
            requested_run_id="run_v4258_base",
            source_surface="v4258_base",
        ),
        detailed_view_projection=True,
    )
    topology = outcome.view_model.runtime_topology
    nodes = {item.node_id: item for item in topology.nodes}
    checks = {
        "run_ok": outcome.receipt.ok is True,
        "contract": topology.contract == V4258_CONTRACT,
        "same_run_id": topology.run_id == outcome.run_id == outcome.view_model.run_id,
        "terminal": topology.terminal is True,
        "base_nodes": all(
            key in nodes
            for key in (
                "canonical_product_service",
                "standard_compiler",
                "runtime_plan",
                "product_host",
                "unique_runner",
                "run_control",
            )
        ),
        "base_edges": {"compiles_with", "produces", "delegates_to", "executes_with", "controls"}.issubset(_relations(topology)),
        "unique_runner_completed": nodes.get("unique_runner") is not None and nodes["unique_runner"].status == "completed",
        "no_resource_nodes_in_minimal_run": not ({"capture_source", "frame_bus", "observer", "model_resource", "controller"} & _node_kinds(topology)),
    }
    return {"name": "minimal_product_run_projects_one_canonical_base_topology", "ok": all(checks.values()), "checks": checks}


def _approved_model_capture_topology_case() -> dict[str, Any]:
    provider = _StaticProvider(
        "mss_window_client",
        width=16,
        height=16,
        rgb=bytes((0, 255, 0)) * (16 * 16),
    )
    service = _WindowService([
        _toy_window(width=16, height=16, title=V4253_TOY_TITLE, hwnd=4253)
    ])
    with tempfile.TemporaryDirectory(prefix="v4258_rm2_model_capture_") as temp:
        project_path = _copy_v4253_runtime_fixture(Path(temp))
        _admit_v4253_runtime_bindings(
            project_path,
            reason="V4.258 historical topology fixture migrated to explicit RM2 runtime admission",
        )
        with patch(
            "automation_studio.capture_backend_product.create_explicit_mss_provider",
            return_value=provider,
        ):
            outcome = run_canonical_product(
                CanonicalProductRunRequest(
                    project_path=project_path,
                    max_steps=5000,
                    run_timeout_ms=30000,
                    skip_wait=True,
                    execution_settings={"real_input": False, "dry_run": True},
                    requested_run_id="run_v4258_model_capture",
                ),
                services=RuntimeServiceBundle(capture_window_service=service),
                detailed_view_projection=True,
            )
    topology = outcome.view_model.runtime_topology
    kinds = _node_kinds(topology)
    relations = _relations(topology)
    freshness = {item.subject_id: item for item in topology.freshness}
    model_nodes = [item for item in topology.nodes if item.kind == "model_resource"]
    observer_nodes = [item for item in topology.nodes if item.kind == "observer"]
    checks = {
        "run_ok": outcome.receipt.ok is True,
        "full_perception_spine": {
            "capture_source",
            "capture_backend",
            "frame_bus",
            "frame_lease",
            "observer_registry",
            "observer",
            "detection_bus",
            "evidence_resolver",
            "resolved_evidence",
            "scene_state",
            "model_resource",
        }.issubset(kinds),
        "shared_frame_relationships": {
            "publishes_frames_to",
            "leases_frames_through",
            "provides_shared_frame_to",
            "publishes_to",
            "resolved_by",
            "produces",
            "projects_to",
            "bound_to",
        }.issubset(relations),
        "latest_frame_fresh": freshness.get("latest_frame") is not None and freshness["latest_frame"].status == FRESHNESS_FRESH,
        "scene_state_fresh": freshness.get("scene_state") is not None and freshness["scene_state"].status == FRESHNESS_FRESH,
        "resolved_evidence_fresh": freshness.get("resolved_evidence") is not None and freshness["resolved_evidence"].status == FRESHNESS_FRESH,
        "generation_consistent": topology.generation_consistent is True,
        "lease_terminal_clean": topology.active_frame_lease_count == 0,
        "explicit_model_binding": len(model_nodes) == 1 and len(observer_nodes) >= 1 and any(edge.relation == "bound_to" for edge in topology.edges),
        "model_does_not_own_capture": not any(edge.source_id.startswith("model_resource:") and edge.relation in {"publishes_frames_to", "leases_frames_through"} for edge in topology.edges),
    }
    return {"name": "approved_model_capture_observer_evidence_scene_spine_is_projected_with_fresh_generations", "ok": all(checks.values()), "checks": checks}


def _controller_input_topology_case() -> dict[str, Any]:
    world = MultiBehaviorPolicyWorld()
    move = MoveExecutorRecorder()
    move.bind_policy_world(world)
    inputs = RecordingInputService(world.menu_world)
    outcome = run_canonical_product(
        CanonicalProductRunRequest(
            project_path=V4252_PROJECT,
            max_steps=220,
            run_timeout_ms=7000,
            requested_run_id="run_v4258_controller",
            skip_wait=True,
        ),
        services=RuntimeServiceBundle(
            scene_state_provider=world.provider,
            input_service=inputs,
            input_sleep_fn=lambda _seconds: None,
            controller_executor_catalog={"executor.move_to": move},
            inflight_task_emergency_release=lambda **kwargs: {
                "ok": move.sink.release_all(str(kwargs.get("reason", "v4258 release"))),
                "input_clean": move.sink.input_clean,
            },
        ),
        detailed_view_projection=True,
    )
    topology = outcome.view_model.runtime_topology
    controllers = [item for item in topology.nodes if item.kind == "controller"]
    statuses = {item.status for item in controllers}
    input_node = next((item for item in topology.nodes if item.kind == "input_ownership"), None)
    supervisor = next((item for item in topology.nodes if item.kind == "controller_supervisor"), None)
    checks = {
        "run_ok": outcome.receipt.ok is True,
        "controller_registry": "controller_registry" in _node_kinds(topology),
        "two_controller_results": len(controllers) >= 2,
        "cancelled_and_completed": "cancelled" in statuses and "completed" in statuses,
        "input_ownership_projected": input_node is not None and topology.input_ownership_clean is True,
        "supervisor_terminal": supervisor is not None and supervisor.status == "completed",
        "controller_relationships": {"dispatches_through", "materializes", "uses", "supervises"}.issubset(_relations(topology)),
        "no_active_controller_leak": not any(item.status == "active" for item in controllers),
    }
    return {"name": "controller_supervision_replacement_and_inputownership_cleanup_are_projected", "ok": all(checks.values()), "checks": checks}


def _live_freshness_transition_case() -> dict[str, Any]:
    projector = ProductRunViewProjector(
        run_id="run_v4258_live_freshness",
        source_blueprint_path="live_freshness.blueprint_v2.json",
    )
    projector.record_runtime_event({
        "event": "run_started",
        "state": "running",
        "run_id": "run_v4258_live_freshness",
    })
    projector.record_runtime_event({
        "event": "scene_state_source_observed",
        "state": "running",
        "run_id": "run_v4258_live_freshness",
        "source_id": "source:live",
        "frame_id": "41",
        "fresh": True,
    })
    fresh_view = projector.snapshot()
    projector.record_runtime_event({
        "event": "scene_state_source_observed",
        "state": "running",
        "run_id": "run_v4258_live_freshness",
        "source_id": "source:live",
        "frame_id": "42",
        "fresh": False,
    })
    stale_view = projector.snapshot()
    fresh_record = fresh_view.runtime_topology.freshness_for("scene_state")
    stale_record = stale_view.runtime_topology.freshness_for("scene_state")
    checks = {
        "live_nonterminal": fresh_view.runtime_topology.terminal is False and stale_view.runtime_topology.terminal is False,
        "fresh_then_stale": fresh_record is not None and fresh_record.status == FRESHNESS_FRESH and stale_record is not None and stale_record.status == FRESHNESS_STALE,
        "newer_frame": fresh_record is not None and stale_record is not None and fresh_record.frame_id == "41" and stale_record.frame_id == "42",
        "revision_increases": stale_view.runtime_topology.revision > fresh_view.runtime_topology.revision,
        "no_execution_mutation": fresh_view.lifecycle_state == stale_view.lifecycle_state == "RUNNING",
    }
    return {"name": "live_scene_state_freshness_updates_without_becoming_runtime_authority", "ok": all(checks.values()), "checks": checks}


def _generation_and_lease_fail_closed_case() -> dict[str, Any]:
    diagnostics = {
        "capture_backend_product": {
            "binding": {"coordinate_space": "window_client"},
            "provider": {
                "provider_id": "mss_window_client",
                "capture_source_id": "source:mismatch",
                "materialization_id": "materialization:a",
                "source_generation": 2,
                "backend_generation": 2,
                "window_generation": 2,
                "readonly_capture": True,
                "real_capture": True,
            },
            "perception": {
                "profile": {"profile_id": "profile:mismatch", "observers": [], "state_ttl_ms": 50},
                "capture": {
                    "backend_id": "mss_window_client",
                    "source_generation": 2,
                    "backend_generation": 2,
                    "device_generation": 2,
                    "window_generation": 2,
                    "materialization_id": "materialization:a",
                    "active_lease_count": 1,
                    "lease_acquire_count": 2,
                    "lease_release_count": 1,
                    "bus_stats": {
                        "max_age_ms": 50,
                        "latest_manifest": {
                            "frame_id": 7,
                            "frame_age_ms": 120,
                            "source_generation": 1,
                            "backend_generation": 1,
                            "device_generation": 1,
                            "window_generation": 1,
                            "materialization_id": "materialization:old",
                        },
                    },
                },
                "last_cycle": {},
                "last_scene_state": {"frame_id": 7, "fresh": False},
            },
        }
    }
    builder = ProductRuntimeTopologyBuilder(run_id="run_v4258_mismatch")
    original = deepcopy(diagnostics)
    builder.record_terminal(
        lifecycle_state="SUCCEEDED",
        terminal_reason="projection_fixture",
        service_diagnostics=diagnostics,
        runtime_result={},
    )
    topology = builder.snapshot()
    frame = topology.freshness_for("latest_frame")
    lease = next((item for item in topology.nodes if item.kind == "frame_lease"), None)
    checks = {
        "source_unchanged": diagnostics == original,
        "generation_mismatch_visible": topology.generation_consistent is False,
        "stale_frame_visible": frame is not None and frame.status == FRESHNESS_STALE,
        "active_lease_visible": topology.active_frame_lease_count == 1,
        "lease_not_falsely_clean": lease is not None and lease.status == "failed",
        "terminal_projection_only": topology.terminal is True,
    }
    return {"name": "generation_mismatch_stale_frame_and_outstanding_lease_fail_closed_in_projection", "ok": all(checks.values()), "checks": checks}


def _pre_runner_failure_topology_case() -> dict[str, Any]:
    outcome = CanonicalApplicationRunService().run(
        CanonicalApplicationRunRequest(
            project_path="missing_v4258_blueprint.json",
            requested_run_id="run_v4258_compile_failure",
            source_surface="v4258_compile_failure",
        )
    )
    topology = outcome.view_model.runtime_topology
    kinds = _node_kinds(topology)
    compiler = next((item for item in topology.nodes if item.kind == "compiler"), None)
    checks = {
        "compile_failure": outcome.receipt.phase == "compile" and outcome.receipt.runner_started is False,
        "compiler_failed": compiler is not None and compiler.status == "failed",
        "no_runtime_resources_fabricated": not ({"capture_source", "frame_bus", "frame_lease", "observer", "model_resource", "controller", "input_ownership"} & kinds),
        "runner_not_started": next((item for item in topology.nodes if item.kind == "runner"), None).status == "planned",
        "topology_terminal": topology.terminal is True,
    }
    return {"name": "compile_failure_topology_is_terminal_without_fabricated_runtime_resources", "ok": all(checks.values()), "checks": checks}


def _immutable_and_run_isolation_case() -> dict[str, Any]:
    builder_a = ProductRuntimeTopologyBuilder(run_id="run:a")
    payload = {
        "event": "scene_state_source_observed",
        "run_id": "run:a",
        "source_id": "source:a",
        "frame_id": "1",
        "fresh": True,
        "nested": {"items": [1, 2, 3]},
    }
    original = deepcopy(payload)
    builder_a.record_runtime_event(payload)
    builder_a.record_runtime_event({**payload, "run_id": "run:b", "frame_id": "2"})
    topology = builder_a.snapshot()
    exported = topology.to_dict()
    exported["nodes"][0]["status"] = "tampered"
    frozen_rejected = False
    try:
        topology.nodes[0].status = "tampered"  # type: ignore[misc]
    except (FrozenInstanceError, AttributeError, TypeError):
        frozen_rejected = True
    checks = {
        "source_unchanged": payload == original,
        "foreign_run_rejected": topology.rejected_source_fact_count == 1,
        "frame_not_overwritten": topology.freshness_for("scene_state") is not None and topology.freshness_for("scene_state").frame_id == "1",
        "deep_export_copy": topology.nodes[0].status != exported["nodes"][0]["status"],
        "frozen_dataclass": frozen_rejected,
        "no_mutable_runtime_objects": all(not hasattr(item, "close") and not hasattr(item, "acquire") for item in (*topology.nodes, *topology.edges, *topology.freshness)),
    }
    return {"name": "topology_is_deeply_immutable_and_isolated_by_canonical_run_id", "ok": all(checks.values()), "checks": checks}


def _registry_command_declares_argument(command_name: str, flag: str) -> bool:
    # CLI ownership may move out of the root entrypoint as long as the root
    # installs the canonical registry. Historical validation must follow the
    # command contract, not require a flag literal to stay in main.py forever.
    from automation_studio.cli.product_commands import COMMANDS as PRODUCT_COMMANDS

    for command in PRODUCT_COMMANDS:
        if command.spec.name != command_name:
            continue
        return any(flag in argument.flags for argument in command.arguments)
    return False


def _qt_cli_readonly_surface_case() -> dict[str, Any]:
    root_text = Path("main.py").read_text(encoding="utf-8")
    registry_product_text = Path("automation_studio/cli/product_commands.py").read_text(encoding="utf-8")
    package_text = Path("automation_studio/main.py").read_text(encoding="utf-8")
    qt_text = Path("automation_studio/ui_qt/main_window.py").read_text(encoding="utf-8")
    worker_text = Path("automation_studio/ui_qt/runtime_worker.py").read_text(encoding="utf-8")
    registry_run_topology = _registry_command_declares_argument("run", "--topology")
    root_registry_installed = "register_bootstrap_commands(" in root_text
    checks = {
        "root_cli_registry_installed": root_registry_installed,
        "registry_run_topology": registry_run_topology,
        "registry_run_handler_topology": "outcome.view_model.runtime_topology" in registry_product_text and "[RUNTIME_TOPOLOGY]" in registry_product_text,
        "root_cli_topology": root_registry_installed and registry_run_topology and "outcome.view_model.runtime_topology" in registry_product_text and "[RUNTIME_TOPOLOGY]" in registry_product_text,
        "package_cli_topology": (
            "build_canonical_parser" in package_text
            and "run_canonical_cli" in package_text
            and registry_run_topology
            and "outcome.view_model.runtime_topology" in registry_product_text
            and "[RUNTIME_TOPOLOGY]" in registry_product_text
        ),
        "qt_topology_observation": "view.runtime_topology" in qt_text and "[RUNTIME_TOPOLOGY]" in qt_text and "[RUNTIME_FRESHNESS]" in qt_text,
        "qt_no_topology_builder": "ProductRuntimeTopologyBuilder" not in qt_text and "ProductRuntimeTopologyBuilder" not in worker_text,
        "worker_ticket_only": "execute_canonical_application_run" in worker_text and "run_minimal_runtime_plan" not in worker_text,
        "u3_not_added": all(token not in qt_text for token in ("ProjectSpaceView", "ModuleSpaceView", "hierarchical_project_space")),
    }
    return {"name": "qt_and_cli_observe_the_same_readonly_topology_without_resource_ownership_or_u3", "ok": all(checks.values()), "checks": checks}


def _architecture_boundary_case() -> dict[str, Any]:
    path = Path("automation_studio/product_runtime_topology.py")
    text = path.read_text(encoding="utf-8")
    tree = ast.parse(text, filename=str(path))
    imports: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.add(node.module)
    forbidden = (
        "runtime_plan.runner",
        "runtime_plan.run_control",
        "capture_backend_product",
        "capture_backend_v2_runtime",
        "framebus_latest_only",
        "generic_input_product",
        "controller_product",
        "input_ownership",
        "approved_model_runtime_product",
        "ui_qt",
    )
    guard_text = Path("automation_studio/architecture_guard.py").read_text(encoding="utf-8")
    viewmodel_text = Path("automation_studio/product_run_viewmodel.py").read_text(encoding="utf-8")
    runner_text = Path("automation_studio/runtime_plan/runner.py").read_text(encoding="utf-8")
    checks = {
        "pure_projection_imports": all(all(fragment not in imported for fragment in forbidden) for imported in imports),
        "guard_installed": "RUNTIME_TOPOLOGY_EXECUTION_IMPORT" in guard_text,
        "viewmodel_owns_projection": "ProductRuntimeTopologyBuilder" in viewmodel_text,
        "runner_does_not_know_topology": "ProductRuntimeTopology" not in runner_text,
        "no_resource_ownership_calls": all(token not in text for token in ("run_minimal_runtime_plan(", ".acquire(", ".release(", ".close(", "InputOwnership(")),
        "no_runtime_session": "RuntimeSession" not in text,
    }
    return {"name": "runtime_topology_is_projection_only_and_runner_resource_boundaries_remain_closed", "ok": all(checks.values()), "checks": checks}


def run_v4258_focused_matrix() -> dict[str, Any]:
    scenarios = [
        _base_product_topology_case(),
        _approved_model_capture_topology_case(),
        _controller_input_topology_case(),
        _live_freshness_transition_case(),
        _generation_and_lease_fail_closed_case(),
        _pre_runner_failure_topology_case(),
        _immutable_and_run_isolation_case(),
        _qt_cli_readonly_surface_case(),
        _architecture_boundary_case(),
    ]
    passed = sum(item.get("ok") is True for item in scenarios)
    ok = passed == len(scenarios)
    return {
        "schema": V4258_SCHEMA,
        "contract": V4258_CONTRACT,
        "ok": ok,
        "primary_state_delta": V4258_PRIMARY_STATE_DELTA,
        "safety_domain": V4258_SAFETY_DOMAIN,
        "focused_budget": V4258_FOCUSED_BUDGET,
        "scenario_count": len(scenarios),
        "passed_scenario_count": passed,
        "scenarios": scenarios,
        "canonical_application_service": ok,
        "canonical_product_service": ok,
        "unique_runner": ok,
        "runtime_topology": ok,
        "freshness_projection": ok,
        "generation_and_framelease_visibility": ok,
        "controller_input_model_visibility": ok,
        "readonly_qt_cli_observation": ok,
        "runner_semantic_change": False,
        "resource_ownership": False,
        "qt_orchestration": False,
        "second_runner": False,
        "runtime_session": False,
        "u3_visual_redesign": False,
        "terminal_reason": (
            "v4258_readonly_runtime_topology_freshness_projection_focused_passed"
            if ok
            else "v4258_readonly_runtime_topology_freshness_projection_focused_failed"
        ),
        "next_allowed_step": (
            "u0_u2_observability_joint_full_local_regression"
            if ok
            else "v4258_same_version_root_cause_hotfix"
        ),
    }


def validate_v4258_report(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("ok") is not True:
        errors.append("report_not_ok")
    if payload.get("scenario_count") != 9 or payload.get("passed_scenario_count") != 9:
        errors.append("scenario_count_mismatch")
    for key in (
        "canonical_application_service",
        "canonical_product_service",
        "unique_runner",
        "runtime_topology",
        "freshness_projection",
        "generation_and_framelease_visibility",
        "controller_input_model_visibility",
        "readonly_qt_cli_observation",
    ):
        if payload.get(key) is not True:
            errors.append(f"required_boundary_missing:{key}")
    for key in (
        "runner_semantic_change",
        "resource_ownership",
        "qt_orchestration",
        "second_runner",
        "runtime_session",
        "u3_visual_redesign",
    ):
        if payload.get(key) is not False:
            errors.append(f"forbidden_capability_enabled:{key}")
    return not errors, errors


def render_v4258_report(payload: dict[str, Any]) -> str:
    lines = [
        "Automation Studio V4.258 Read-only Runtime Topology and Freshness Projection",
        "=" * 78,
        f"Schema: {payload.get('schema')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"Primary State Delta: {payload.get('primary_state_delta')}",
        f"Safety domain: {payload.get('safety_domain')}",
        f"Scenarios: {payload.get('passed_scenario_count')}/{payload.get('scenario_count')}",
        f"Canonical application / product service / unique Runner: {payload.get('canonical_application_service')} / {payload.get('canonical_product_service')} / {payload.get('unique_runner')}",
        f"Runtime Topology / freshness / generation-FrameLease: {payload.get('runtime_topology')} / {payload.get('freshness_projection')} / {payload.get('generation_and_framelease_visibility')}",
        f"Controller-Input-Model / Qt-CLI read-only observation: {payload.get('controller_input_model_visibility')} / {payload.get('readonly_qt_cli_observation')}",
        f"Runner semantic change / resource ownership / Qt orchestration / U3 redesign: {payload.get('runner_semantic_change')} / {payload.get('resource_ownership')} / {payload.get('qt_orchestration')} / {payload.get('u3_visual_redesign')}",
        f"Terminal reason: {payload.get('terminal_reason')}",
        f"Next allowed step: {payload.get('next_allowed_step')}",
    ]
    for item in payload.get("scenarios", []):
        lines.append(f"[{'OK' if item.get('ok') else 'FAIL'}] {item.get('name')}")
    return "\n".join(lines) + "\n"


def write_v4258_report(payload: dict[str, Any], output_dir: str | Path) -> None:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / V4258_REPORT_JSON).write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (out / V4258_REPORT_TXT).write_text(render_v4258_report(payload), encoding="utf-8")


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--output-dir",
        default="runs/latest/v4258_readonly_runtime_topology_freshness_projection",
    )
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--print", dest="print_report", action="store_true")
    args = parser.parse_args()
    payload = run_v4258_focused_matrix()
    write_v4258_report(payload, args.output_dir)
    if args.print_report:
        print(render_v4258_report(payload), end="")
    valid, errors = validate_v4258_report(payload)
    if args.check and not valid:
        print(f"V4.258 validation failed: {', '.join(errors)}")
    return 0 if valid else 1


if __name__ == "__main__":
    raise SystemExit(main())
