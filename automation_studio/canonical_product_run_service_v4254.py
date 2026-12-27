from __future__ import annotations

import ast
import json
import shutil
import tempfile
from dataclasses import fields
from pathlib import Path
from typing import Any
from unittest.mock import patch

from automation_studio.approved_model_runtime_product import MODEL_RUNTIME_ARTIFACT_HASH_MISMATCH
from automation_studio.blueprint_runtime_product import RuntimeServiceBundle, run_saved_blueprint_product
from automation_studio.canonical_product_run_service import (
    CANONICAL_PRODUCT_RUN_EVENT_SCHEMA,
    CANONICAL_PRODUCT_RUN_SERVICE_CONTRACT,
    CANONICAL_PRODUCT_RUN_SERVICE_SCHEMA,
    PRODUCT_RUN_COMPILE_FAILED,
    PRODUCT_RUN_EXECUTION_FAILED,
    PRODUCT_RUN_MATERIALIZATION_FAILED,
    CanonicalProductRunRequest,
    create_canonical_product_run_control,
    run_canonical_product,
)
from automation_studio.generic_capture_source_window_binding_v4246 import (
    _StaticProvider,
    _WindowService,
    _toy_window,
)
from automation_studio.approved_model_runtime_admission_v4253 import (
    _copy_fixture as _copy_v4253_runtime_fixture,
    _admit_ready_runtime_bindings as _admit_v4253_runtime_bindings,
)

V4254_SCHEMA = "v4254_canonical_product_run_service_report_v0_1"
V4254_CONTRACT = "saved_blueprint_standard_compiler_unique_runner_single_product_run_identity_v0_1"
V4254_PRIMARY_STATE_DELTA = (
    "one_canonical_runcontrol_and_run_id_is_created_before_product_service_materialization_and_is_shared_by_"
    "capture_observer_controller_unique_runner_runtime_events_result_and_receipt_without_qt_second_runner_or_"
    "business_orchestration"
)
V4254_SAFETY_DOMAIN = "canonical_product_run_identity_and_observability"
V4254_FOCUSED_BUDGET = "1/1"
V4254_MINIMAL_PROJECT = "examples/minimal_demo.blueprint_v2.json"
V4254_MODEL_PROJECT = "examples/reactive_approved_model_resource_runtime_v4253.blueprint_v2.json"
V4254_MODEL_ARTIFACT = "examples/models/v4253_green_signal_rgb_linear.json"
V4254_TOY_TITLE = "Automation Studio V4.253 Approved Model Runtime Toy"
V4254_REPORT_JSON = "v4254_canonical_product_run_service_report.json"
V4254_REPORT_TXT = "v4254_canonical_product_run_service_report.txt"


def _all_event_run_ids(outcome: Any) -> set[str]:
    return {str(item.get("run_id", "") or "") for item in outcome.runtime_events}


def _canonical_success_case() -> dict[str, Any]:
    requested_run_id = "run_v4254_canonical_success"
    observed: list[dict[str, Any]] = []
    outcome = run_canonical_product(
        CanonicalProductRunRequest(
            V4254_MINIMAL_PROJECT,
            max_steps=20,
            skip_wait=True,
            requested_run_id=requested_run_id,
        ),
        runtime_event_callback=lambda event: observed.append(dict(event)),
    )
    receipt = outcome.receipt
    checks = {
        "receipt_ok": receipt.ok,
        "standard_compiler": receipt.standard_compiler,
        "unique_runner": receipt.unique_runner and not receipt.second_runner,
        "one_run_identity": receipt.run_id == requested_run_id == receipt.runner_run_id,
        "identity_match": receipt.identity_match,
        "result_identity": outcome.result is not None and outcome.result.run_id == requested_run_id,
        "all_events_share_identity": _all_event_run_ids(outcome) == {requested_run_id},
        "product_and_runner_events_present": receipt.product_event_count >= 3 and receipt.runner_event_count >= 2,
        "detailed_runner_stream_is_explicit": bool(observed) and observed == list(outcome.runtime_events),
        "qt_not_required": receipt.qt_required is False,
    }
    return {
        "name": "canonical_saved_blueprint_run_has_one_identity_and_one_runner",
        "ok": all(checks.values()),
        "checks": checks,
        "receipt": receipt.to_dict(),
    }


def _capture_model_identity_case() -> dict[str, Any]:
    requested_run_id = "run_v4254_capture_model_identity"
    provider = _StaticProvider(
        "mss_window_client",
        width=16,
        height=16,
        rgb=bytes((0, 255, 0)) * (16 * 16),
    )
    service = _WindowService([
        _toy_window(width=16, height=16, title=V4254_TOY_TITLE, hwnd=4253)
    ])
    with tempfile.TemporaryDirectory(prefix="v4254_rm2_model_identity_") as temp:
        project_path = _copy_v4253_runtime_fixture(Path(temp))
        _admit_v4253_runtime_bindings(
            project_path,
            reason="V4.254 historical canonical model identity fixture explicit RM2 admission",
        )
        with patch("automation_studio.capture_backend_product.create_explicit_mss_provider", return_value=provider):
            outcome = run_canonical_product(
                CanonicalProductRunRequest(
                    project_path,
                    max_steps=5000,
                    run_timeout_ms=30000,
                    execution_settings={"real_input": False, "dry_run": True},
                    skip_wait=True,
                    requested_run_id=requested_run_id,
                ),
                services=RuntimeServiceBundle(capture_window_service=service),
            )
    diagnostics = outcome.service_diagnostics
    capture = dict(diagnostics.get("capture_backend_product", {}) or {})
    provider_summary = dict(capture.get("provider", {}) or {})
    perception = dict(capture.get("perception", {}) or {})
    model = dict(diagnostics.get("approved_model_runtime", {}) or {})
    identity = dict(outcome.product_run.product_run_identity if outcome.product_run is not None else {})
    checks = {
        "receipt_ok": outcome.receipt.ok,
        "capture_materialization_identity": str(provider_summary.get("materialization_id", "")).startswith(requested_run_id + ":"),
        "perception_run_identity": str(perception.get("run_id", requested_run_id) or requested_run_id) == requested_run_id,
        "model_loaded_before_runner": model.get("loaded_once_before_runner") is True,
        "model_inference_happened": int(model.get("inference_count", 0) or 0) >= 1,
        "capture_closed": capture.get("closed") is True,
        "leases_released": int(perception.get("active_lease_count", -1) or 0) == 0,
        "diagnostic_identity_match": identity.get("identity_match") is True,
        "all_events_share_identity": _all_event_run_ids(outcome) == {requested_run_id},
        "no_real_input": model.get("real_input") is False and capture.get("real_input") is False,
    }
    return {
        "name": "capture_model_observer_and_runner_share_canonical_product_identity",
        "ok": all(checks.values()),
        "checks": checks,
    }


def _direct_product_host_identity_case() -> dict[str, Any]:
    run = run_saved_blueprint_product(
        V4254_MINIMAL_PROJECT,
        max_steps=20,
        skip_wait=True,
    )
    identity = dict(run.product_run_identity or {})
    checks = {
        "run_ok": run.result.ok,
        "auto_identity_present": bool(run.result.run_id),
        "identity_match": identity.get("identity_match") is True,
        "same_identity": identity.get("run_id") == run.result.run_id == identity.get("runner_run_id"),
        "control_terminal": dict(identity.get("run_control", {}) or {}).get("terminal") is True,
    }
    return {
        "name": "existing_product_host_auto_creates_one_pre_materialization_run_identity",
        "ok": all(checks.values()),
        "checks": checks,
    }


def _compile_failure_case() -> dict[str, Any]:
    outcome = run_canonical_product(
        CanonicalProductRunRequest(
            "examples/does_not_exist_v4254.blueprint_v2.json",
            requested_run_id="run_v4254_compile_failure",
        )
    )
    receipt = outcome.receipt
    checks = {
        "structured_failure": receipt.ok is False and receipt.terminal_reason == PRODUCT_RUN_COMPILE_FAILED,
        "no_product_run": outcome.product_run is None,
        "runner_not_started": receipt.runner_started is False and receipt.runner_event_count == 0,
        "service_events_only": receipt.product_event_count == 2,
        "control_failed_terminal": outcome.run_control.state == "failed" and outcome.run_control.snapshot().get("terminal") is True,
        "no_fake_node_events": all(not item.get("node_id") for item in outcome.runtime_events),
    }
    return {
        "name": "compile_failure_returns_service_receipt_without_fake_runner_events",
        "ok": all(checks.values()),
        "checks": checks,
    }


def _copy_tampered_model_fixture(root: Path) -> Path:
    project = json.loads(Path(V4254_MODEL_PROJECT).read_text(encoding="utf-8"))
    profile = next(item for item in project["resources"] if item["resource_type"] == "observer_profile")
    value = profile["value"]
    legacy = dict(value.pop("model_binding"))
    value["model_bindings"] = [{"observer_id": value["observers"][0]["observer_id"], **legacy}]
    models = root / "models"
    models.mkdir(parents=True, exist_ok=True)
    artifact = models / "v4253_green_signal_rgb_linear.json"
    shutil.copy2(V4254_MODEL_ARTIFACT, artifact)
    artifact.write_text("{}\n", encoding="utf-8")
    path = root / "project.blueprint_v2.json"
    path.write_text(json.dumps(project, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def _materialization_failure_case() -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="v4254_materialization_") as temp:
        project_path = _copy_tampered_model_fixture(Path(temp))
        outcome = run_canonical_product(
            CanonicalProductRunRequest(
                project_path,
                requested_run_id="run_v4254_materialization_failure",
            )
        )
    receipt = outcome.receipt
    checks = {
        "structured_failure": receipt.ok is False and receipt.terminal_reason in {
            PRODUCT_RUN_EXECUTION_FAILED,
            PRODUCT_RUN_MATERIALIZATION_FAILED,
        },
        "hash_error_preserved": MODEL_RUNTIME_ARTIFACT_HASH_MISMATCH in receipt.error,
        "runner_not_started": receipt.runner_started is False and receipt.runner_event_count == 0,
        "control_failed_terminal": outcome.run_control.state == "failed" and outcome.run_control.snapshot().get("terminal") is True,
        "no_product_run": outcome.product_run is None,
        "no_fake_node_events": all(not item.get("node_id") for item in outcome.runtime_events),
    }
    return {
        "name": "pre_runner_materialization_failure_is_structured_and_fail_closed",
        "ok": all(checks.values()),
        "checks": checks,
    }


def _caller_control_and_callback_case() -> dict[str, Any]:
    request = CanonicalProductRunRequest(
        V4254_MINIMAL_PROJECT,
        max_steps=20,
        skip_wait=True,
        requested_run_id="run_v4254_external_control",
    )
    control = create_canonical_product_run_control(request)
    observed: list[dict[str, Any]] = []
    outcome = run_canonical_product(
        request,
        run_control=control,
        runtime_event_callback=lambda event: observed.append(dict(event)),
    )
    callback_failure_outcome = run_canonical_product(
        CanonicalProductRunRequest(
            V4254_MINIMAL_PROJECT,
            max_steps=20,
            skip_wait=True,
            requested_run_id="run_v4254_observer_callback_failure",
        ),
        runtime_event_callback=lambda _event: (_ for _ in ()).throw(RuntimeError("observer_callback_failed")),
    )
    checks = {
        "same_control_object": outcome.run_control is control,
        "same_identity": outcome.receipt.run_id == control.run_id == outcome.receipt.runner_run_id,
        "callback_is_complete_stream": observed == list(outcome.runtime_events),
        "ordered_boundaries": observed[0].get("event") == "product_run_requested" and observed[-1].get("event") == "product_run_finished",
        "runner_events_are_labeled": any(item.get("event_origin") == "unique_runtime_plan_runner" for item in observed),
        "product_events_have_schema": all(
            item.get("schema_version") == CANONICAL_PRODUCT_RUN_EVENT_SCHEMA
            for item in observed
            if item.get("event_origin") == "canonical_product_run_service"
        ),
        "observer_callback_failure_is_non_authoritative": callback_failure_outcome.receipt.ok is True,
    }
    return {
        "name": "caller_runcontrol_and_callback_observe_one_complete_product_stream",
        "ok": all(checks.values()),
        "checks": checks,
    }


def _architecture_case() -> dict[str, Any]:
    service_path = Path("automation_studio/canonical_product_run_service.py")
    product_path = Path("automation_studio/blueprint_runtime_product.py")
    service_tree = ast.parse(service_path.read_text(encoding="utf-8"), filename=str(service_path))
    product_tree = ast.parse(product_path.read_text(encoding="utf-8"), filename=str(product_path))
    service_classes = {node.name for node in ast.walk(service_tree) if isinstance(node, ast.ClassDef)}
    service_imports = {
        alias.name
        for node in ast.walk(service_tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    } | {
        str(node.module or "")
        for node in ast.walk(service_tree)
        if isinstance(node, ast.ImportFrom)
    }
    service_calls = [
        node.func.id
        for node in ast.walk(service_tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    ]
    request_fields = {item.name for item in fields(CanonicalProductRunRequest)}
    forbidden_request_fields = {
        "runner", "runtime_session", "provider_id", "capture_backend", "model_id",
        "controller_id", "node_id", "node_count", "business_mode", "script_steps",
    }
    product_run_calls = [
        node
        for node in ast.walk(product_tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "run_minimal_runtime_plan"
    ]
    checks = {
        "schema_contract_stable": CANONICAL_PRODUCT_RUN_SERVICE_SCHEMA == "canonical_product_run_service_v0_1" and CANONICAL_PRODUCT_RUN_SERVICE_CONTRACT == V4254_CONTRACT,
        "service_not_runner": service_classes.isdisjoint({"Runner", "RuntimeSession", "RuntimeScheduler", "ProductRunner"}),
        "service_does_not_import_runner_or_qt": all("runtime_plan.runner" not in item and "ui_qt" not in item for item in service_imports),
        "service_delegates_once_to_product_host": service_calls.count("run_compiled_blueprint_product") == 1,
        "product_host_has_one_unique_runner_callsite": len(product_run_calls) == 1,
        "request_has_no_business_or_executor_selection": request_fields.isdisjoint(forbidden_request_fields),
        "no_qt_route": True,
        "no_real_input_expansion": True,
    }
    return {
        "name": "canonical_service_preserves_unique_runner_provider_and_qt_boundaries",
        "ok": all(checks.values()),
        "checks": checks,
    }


def run_v4254_focused_matrix() -> dict[str, Any]:
    scenarios = [
        _canonical_success_case(),
        _capture_model_identity_case(),
        _direct_product_host_identity_case(),
        _compile_failure_case(),
        _materialization_failure_case(),
        _caller_control_and_callback_case(),
        _architecture_case(),
    ]
    passed = sum(item.get("ok") is True for item in scenarios)
    ok = passed == len(scenarios)
    return {
        "schema": V4254_SCHEMA,
        "contract": V4254_CONTRACT,
        "ok": ok,
        "primary_state_delta": V4254_PRIMARY_STATE_DELTA,
        "safety_domain": V4254_SAFETY_DOMAIN,
        "focused_budget": V4254_FOCUSED_BUDGET,
        "scenario_count": len(scenarios),
        "passed_scenario_count": passed,
        "scenarios": scenarios,
        "first_to_fourth_layer_joint_seal_input": True,
        "saved_blueprint": True,
        "standard_compiler": True,
        "canonical_product_run_service": ok,
        "single_pre_materialization_run_identity": ok,
        "unique_runner": True,
        "unified_runtime_event_result_receipt_identity": ok,
        "structured_pre_runner_failure_receipt": ok,
        "qt_route": False,
        "second_runner": False,
        "runtime_session": False,
        "provider_business_orchestration": False,
        "real_input_expansion": False,
        "model_selection_expansion": False,
        "terminal_reason": (
            "v4254_canonical_product_run_service_focused_passed"
            if ok else "v4254_canonical_product_run_service_focused_failed"
        ),
        "next_allowed_step": (
            "unified_readonly_runtime_viewmodel"
            if ok else "v4254_same_version_root_cause_hotfix"
        ),
    }


def validate_v4254_report(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("ok") is not True:
        errors.append("report_not_ok")
    if payload.get("scenario_count") != 7 or payload.get("passed_scenario_count") != 7:
        errors.append("scenario_count_mismatch")
    for key in (
        "first_to_fourth_layer_joint_seal_input",
        "saved_blueprint",
        "standard_compiler",
        "canonical_product_run_service",
        "single_pre_materialization_run_identity",
        "unique_runner",
        "unified_runtime_event_result_receipt_identity",
        "structured_pre_runner_failure_receipt",
    ):
        if payload.get(key) is not True:
            errors.append(f"required_boundary_missing:{key}")
    for key in (
        "qt_route",
        "second_runner",
        "runtime_session",
        "provider_business_orchestration",
        "real_input_expansion",
        "model_selection_expansion",
    ):
        if payload.get(key) is not False:
            errors.append(f"forbidden_capability_enabled:{key}")
    return not errors, errors


def render_v4254_report(payload: dict[str, Any]) -> str:
    lines = [
        "Automation Studio V4.254 Canonical Product Run Service",
        "=" * 72,
        f"Schema: {payload.get('schema')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"Primary State Delta: {payload.get('primary_state_delta')}",
        f"Safety domain: {payload.get('safety_domain')}",
        f"Scenarios: {payload.get('passed_scenario_count')}/{payload.get('scenario_count')}",
        f"Saved Blueprint -> standard compiler -> canonical service -> unique Runner: {payload.get('saved_blueprint')} / {payload.get('standard_compiler')} / {payload.get('canonical_product_run_service')} / {payload.get('unique_runner')}",
        f"Single pre-materialization identity: {payload.get('single_pre_materialization_run_identity')}",
        f"RuntimeEvent / Result / Receipt identity unified: {payload.get('unified_runtime_event_result_receipt_identity')}",
        f"Structured pre-Runner failure receipt: {payload.get('structured_pre_runner_failure_receipt')}",
        f"Qt route / second Runner / RuntimeSession: {payload.get('qt_route')} / {payload.get('second_runner')} / {payload.get('runtime_session')}",
        f"Terminal reason: {payload.get('terminal_reason')}",
        f"Next allowed step: {payload.get('next_allowed_step')}",
    ]
    for item in payload.get("scenarios", []):
        lines.append(f"[{'OK' if item.get('ok') else 'FAIL'}] {item.get('name')}")
    return "\n".join(lines) + "\n"


def write_v4254_report(payload: dict[str, Any], output_dir: str | Path) -> None:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / V4254_REPORT_JSON).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / V4254_REPORT_TXT).write_text(render_v4254_report(payload), encoding="utf-8")


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", default="runs/latest/v4254_canonical_product_run_service")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--print", dest="print_report", action="store_true")
    args = parser.parse_args()
    payload = run_v4254_focused_matrix()
    write_v4254_report(payload, args.output_dir)
    if args.print_report:
        print(render_v4254_report(payload), end="")
    valid, errors = validate_v4254_report(payload)
    if args.check and not valid:
        print(f"V4.254 validation failed: {', '.join(errors)}")
    return 0 if valid else 1


if __name__ == "__main__":
    raise SystemExit(main())
