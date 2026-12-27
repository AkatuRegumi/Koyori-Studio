from __future__ import annotations

import argparse
import json
import sys
import time
import uuid
from dataclasses import asdict, is_dataclass
from pathlib import Path
from typing import Any, Mapping

PROJECT_ROOT = Path(__file__).resolve().parents[3]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_DRY_RUN,
    CanonicalApplicationRunRequest,
    CanonicalApplicationRunService,
)

SCHEMA = "wgc_static_idle_liveness_probe_report_v0_1"
CONTRACT = (
    "diagnostic_only_saved_blueprint_standard_compiler_unique_runner_"
    "wgc_static_content_idle_vs_backend_failure_v0_1"
)
TEMPLATE_RELATIVE_PATH = Path(
    "tools/diagnostics/wgc/assets/wgc_static_idle_liveness_probe.blueprint_v2.json"
)
WINDOW_TITLE_PLACEHOLDER = "__WGC_STATIC_IDLE_WINDOW_TITLE__"
EXPECTATION_PLACEHOLDER = "__WGC_IDLE_EXPECTATION__"
VALID_EXPECTATIONS = {"active_content", "static_content"}


def _jsonable(value: Any) -> Any:
    if is_dataclass(value):
        return _jsonable(asdict(value))
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(item) for item in value]
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    to_dict = getattr(value, "to_dict", None)
    if callable(to_dict):
        return _jsonable(to_dict())
    return repr(value)


def _int(mapping: Mapping[str, Any], key: str, default: int = 0) -> int:
    value = mapping.get(key, default)
    try:
        return int(default if value in (None, "") else value)
    except (TypeError, ValueError):
        return int(default)


def _float(mapping: Mapping[str, Any], key: str, default: float = 0.0) -> float:
    value = mapping.get(key, default)
    try:
        return float(default if value in (None, "") else value)
    except (TypeError, ValueError):
        return float(default)


def _extract_final_accounting(provider: Mapping[str, Any]) -> dict[str, Any]:
    direct = dict(provider.get("native_producer_accounting", {}) or {})
    if direct:
        return direct
    for key in ("final_stop_response", "final_status_response"):
        response = dict(provider.get(key, {}) or {})
        direct = dict(response.get("producer_accounting", {}) or {})
        if direct:
            return direct
        for container_key in ("session", "final_session"):
            container = dict(response.get(container_key, {}) or {})
            direct = dict(container.get("producer_accounting", {}) or {})
            if direct:
                return direct
    return {}


def _device_is_healthy(accounting: Mapping[str, Any]) -> bool:
    code = str(accounting.get("device_removed_hresult", "") or "").strip().lower()
    return code in {"", "0", "0x0", "0x00000000"}


def materialize_saved_blueprint(
    *,
    project_root: str | Path,
    window_title: str,
    expectation: str,
    output_dir: str | Path,
) -> Path:
    expectation = str(expectation or "").strip()
    if expectation not in VALID_EXPECTATIONS:
        raise ValueError(f"unsupported expectation: {expectation!r}")
    title = str(window_title or "").strip()
    if not title:
        raise ValueError("window title substring is required")

    root = Path(project_root).resolve()
    output = Path(output_dir).resolve()
    payload = json.loads((root / TEMPLATE_RELATIVE_PATH).read_text(encoding="utf-8"))
    for resource in payload.get("resources", []):
        if resource.get("resource_type") != "window_binding":
            continue
        title_match = resource.setdefault("value", {}).setdefault("title_match", {})
        if title_match.get("value") == WINDOW_TITLE_PLACEHOLDER:
            title_match["value"] = title
    payload.setdefault("meta", {})["expected_case"] = expectation
    payload["meta"]["materialized_window_title_substring"] = title
    payload["meta"].pop("expected_case_placeholder", None)
    for node in payload.get("nodes", []):
        if node.get("spec") != "orchestrator.scene_state_source":
            continue
        diagnostic = (
            node.setdefault("params", {})
            .setdefault("perception_profile", {})
            .setdefault("diagnostics", {})
            .setdefault("wgc_static_idle_liveness_probe", {})
        )
        if diagnostic.get("expected_case") == EXPECTATION_PLACEHOLDER:
            diagnostic["expected_case"] = expectation

    output.mkdir(parents=True, exist_ok=True)
    path = output / f"materialized_wgc_{expectation}_liveness_probe.blueprint_v2.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def evaluate_case(
    *,
    expectation: str,
    receipt: Mapping[str, Any],
    result_summary: Mapping[str, Any],
    provider: Mapping[str, Any],
    capture_runtime: Mapping[str, Any],
    topology_active_frame_leases: int,
) -> dict[str, Any]:
    if expectation not in VALID_EXPECTATIONS:
        raise ValueError(f"unsupported expectation: {expectation!r}")

    history = [int(value) for value in list(provider.get("host_frame_history", []) or [])]
    liveness = dict(provider.get("capture_liveness", {}) or {})
    ownership = dict(provider.get("surface_ownership_observability", {}) or {})
    accounting = _extract_final_accounting(provider)
    perception = dict(capture_runtime.get("perception", {}) or {})
    cycle_count = int(perception.get("cycle_count", 0) or 0)
    idle_count = int(provider.get("transient_idle_count", 0) or 0)
    host_frame_count = len(history)
    distinct_host_frame_count = len(set(history))
    hard_native_error = str(accounting.get("last_native_error", "") or "").strip()
    final_stop = dict(provider.get("final_stop_response", {}) or {})
    surface_created = _int(accounting, "surface_created_count")
    surface_destroyed = _int(accounting, "surface_destroyed_count")
    active_registry = _int(accounting, "active_surface_registry_size", -1)
    handles_created = _int(accounting, "shared_handle_created_count")
    handles_closed = _int(accounting, "shared_handle_closed_count")
    handles_outstanding = _int(accounting, "shared_handle_outstanding_count", -1)
    python_active_leases = int(perception.get("active_lease_count", topology_active_frame_leases) or 0)

    common_checks = {
        "canonical_receipt_ok": receipt.get("ok") is True,
        "result_ok": result_summary.get("ok") is True,
        "standard_compiler": receipt.get("standard_compiler") is True,
        "unique_runner": receipt.get("unique_runner") is True,
        "second_runner_absent": receipt.get("second_runner") is False,
        "diagnostic_completed_all_cycles": cycle_count == 12,
        "session_restart_disabled_and_unused": (
            _int(liveness, "session_restart_attempt_count") == 0
            and _int(liveness, "session_restart_count") == 0
        ),
        "host_rebuild_disabled_and_unused": (
            _int(liveness, "host_rebuild_attempt_count") == 0
            and _int(liveness, "host_rebuild_count") == 0
        ),
        "device_healthy": _device_is_healthy(accounting),
        "native_error_empty": not hard_native_error,
        "final_stop_succeeded": final_stop.get("ok") is True and final_stop.get("stopped") is True,
        "native_accounting_present": bool(accounting),
        "producer_acquire_publish_consistent": (
            _int(accounting, "frame_acquired_count") == _int(accounting, "frame_publish_count")
            and _int(accounting, "frame_publish_count") <= _int(accounting, "frame_arrived_count")
        ),
        "python_frame_leases_released": python_active_leases == 0 and int(topology_active_frame_leases) == 0,
        "native_surface_registry_empty": active_registry == 0,
        "native_surface_accounting_balanced": surface_created - surface_destroyed == active_registry,
        "shared_handles_empty": handles_outstanding == 0,
        "shared_handle_accounting_balanced": handles_created - handles_closed == handles_outstanding,
        "native_release_not_found_zero": _int(accounting, "release_not_found_count") == 0,
        "native_release_failed_zero": _int(accounting, "release_failed_count") == 0,
        "python_release_failure_zero": _int(ownership, "release_failure_count") == 0,
        "python_wrong_owner_zero": _int(ownership, "wrong_owner_count") == 0,
        "python_unknown_owner_zero": _int(ownership, "unknown_owner_count") == 0,
        "python_known_outstanding_zero": _int(ownership, "known_outstanding_token_count") == 0,
        "background_polling_absent": accounting.get("background_polling") is False,
        "product_release_contract_supported": (
            (
                accounting.get("surface_release_contract")
                == "framelease_bound_idempotent_native_surface_release_v0_1"
                and ownership.get("release_routing_contract")
                == "framelease_bound_exact_owner_native_surface_release_v0_1"
            )
            or (
                accounting.get("surface_release_semantics_changed") is False
                and ownership.get("release_routing_semantics_changed") is False
            )
        ),
    }

    if expectation == "active_content":
        classification = "ACTIVE_CONTENT_FRAME_PRODUCTION"
        expectation_checks = {
            "active_content_produced_fresh_frames": host_frame_count >= 10,
            "active_content_unique_frames": distinct_host_frame_count == host_frame_count,
            "active_content_idle_is_rare": idle_count <= 2,
        }
    else:
        classification = "STATIC_CONTENT_IDLE_NOT_BACKEND_FAILURE"
        expectation_checks = {
            "static_content_observed_initial_frame": host_frame_count >= 1,
            "static_content_no_new_frame_idle_observed": idle_count >= 6,
            "static_content_idle_dominates_frame_production": (
                idle_count > host_frame_count and host_frame_count <= max(6, cycle_count // 2)
            ),
            "static_content_kept_same_generations": (
                _int(liveness, "provider_generation_epoch") == 0
                and _int(provider, "backend_generation", 1) > 0
                and _int(provider, "device_generation", 1) > 0
                and _int(provider, "window_generation", 1) > 0
            ),
        }

    checks = {**common_checks, **expectation_checks}
    return {
        "ok": all(checks.values()),
        "classification": classification if all(expectation_checks.values()) else "EXPECTATION_NOT_OBSERVED",
        "checks": checks,
        "cycle_count": cycle_count,
        "host_frame_count": host_frame_count,
        "unique_host_frame_count": distinct_host_frame_count,
        "transient_idle_count": idle_count,
        "last_transient_idle_reason": str(provider.get("last_transient_idle_reason", "") or ""),
        "longest_idle_streak_ms": _float(liveness, "longest_idle_streak_ms"),
        "last_frame_arrived_age_ms": _float(accounting, "last_frame_arrived_age_ms"),
        "frame_arrived_count": _int(accounting, "frame_arrived_count"),
        "frame_acquired_count": _int(accounting, "frame_acquired_count"),
        "frame_publish_count": _int(accounting, "frame_publish_count"),
        "device_removed_hresult": str(accounting.get("device_removed_hresult", "") or ""),
        "last_native_error": hard_native_error,
        "native_producer_accounting": accounting,
        "surface_ownership_observability": ownership,
        "python_active_frame_lease_count": python_active_leases,
        "topology_active_frame_lease_count": int(topology_active_frame_leases),
    }


def run_case(
    *,
    project_root: str | Path,
    window_title: str,
    expectation: str,
    output_dir: str | Path,
) -> dict[str, Any]:
    root = Path(project_root).resolve()
    output = Path(output_dir).resolve()
    started = time.monotonic()
    materialized = materialize_saved_blueprint(
        project_root=root,
        window_title=window_title,
        expectation=expectation,
        output_dir=output,
    )

    outcome = None
    error = ""
    try:
        request = CanonicalApplicationRunRequest(
            project_path=materialized,
            max_steps=None,
            run_timeout_ms=35_000,
            self_check=False,
            skip_wait=False,
            execution_mode=APPLICATION_MODE_DRY_RUN,
            operator_confirmed_real_input=False,
            requested_run_id=f"wgc-idle-{expectation}-{uuid.uuid4().hex[:12]}",
            source_surface="tools_diagnostics_wgc_static_idle_liveness_probe",
            event_retention=64,
        )
        outcome = CanonicalApplicationRunService().run(request)
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"

    receipt: dict[str, Any] = {}
    provider: dict[str, Any] = {}
    capture_runtime: dict[str, Any] = {}
    topology_active_leases = -1
    result_summary: dict[str, Any] = {}
    runtime_events: list[Any] = []
    if outcome is not None:
        receipt = _jsonable(outcome.receipt.to_dict())
        capture_runtime = dict(outcome.service_diagnostics.get("capture_backend_product", {}) or {})
        provider = dict(capture_runtime.get("provider", {}) or {})
        topology_active_leases = int(outcome.view_model.runtime_topology.active_frame_lease_count)
        result = outcome.result
        result_summary = {
            "ok": bool(getattr(result, "ok", False)) if result is not None else False,
            "error": str(getattr(result, "error", "") or "") if result is not None else "",
            "visited": list(getattr(result, "visited", []) or []) if result is not None else [],
        }
        runtime_events = [_jsonable(item) for item in list(outcome.runtime_events or [])[-32:]]

    evaluation = evaluate_case(
        expectation=expectation,
        receipt=receipt,
        result_summary=result_summary,
        provider=provider,
        capture_runtime=capture_runtime,
        topology_active_frame_leases=topology_active_leases,
    )
    report = {
        "schema": SCHEMA,
        "contract": CONTRACT,
        "ok": bool(outcome is not None and not error and evaluation["ok"]),
        "expectation": expectation,
        "classification": evaluation["classification"],
        "window_title_substring": str(window_title),
        "elapsed_ms": max(0.0, (time.monotonic() - started) * 1000.0),
        "materialized_saved_blueprint": str(materialized),
        "canonical_path": (
            "Saved Blueprint v2 -> standard compiler -> Canonical Application/Product Run Service -> unique Runner"
        ),
        "diagnostic_isolation": {
            "module_location": "tools/diagnostics/wgc",
            "ordinary_product_import": False,
            "background_monitor": False,
            "product_behavior_changed": False,
            "recovery_masking": {"session_restart_budget": 0, "host_rebuild_budget": 0},
        },
        "error": error,
        "receipt": receipt,
        "result": result_summary,
        "evaluation": evaluation,
        "capture_runtime": _jsonable(capture_runtime),
        "runtime_events_tail": runtime_events,
    }

    output.mkdir(parents=True, exist_ok=True)
    json_path = output / f"wgc_static_idle_liveness_{expectation}.json"
    text_path = output / f"wgc_static_idle_liveness_{expectation}.txt"
    json_path.write_text(json.dumps(_jsonable(report), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    failed_checks = [name for name, passed in evaluation["checks"].items() if not passed]
    text_path.write_text(
        "\n".join(
            [
                "Automation Studio WGC Static Content Idle Liveness Probe",
                f"OK: {report['ok']}",
                f"Expectation: {expectation}",
                f"Classification: {report['classification']}",
                f"Cycles: {evaluation['cycle_count']}/12",
                f"Host frames: {evaluation['host_frame_count']}",
                f"Transient idle cycles: {evaluation['transient_idle_count']}",
                f"Session restart / host rebuild: 0 / 0 required",
                f"Failed checks: {failed_checks or '<none>'}",
                f"Error: {error or '<none>'}",
                f"JSON: {json_path}",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    report["output_json"] = str(json_path)
    report["output_text"] = str(text_path)
    return report


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Run one diagnostic-only formal WGC liveness case using the normal Saved Blueprint, "
            "standard compiler, Canonical Product Service and unique Runner path."
        )
    )
    parser.add_argument("--window-title", required=True)
    parser.add_argument("--expectation", choices=sorted(VALID_EXPECTATIONS), required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--project-root", default=str(Path.cwd()))
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    report = run_case(
        project_root=args.project_root,
        window_title=args.window_title,
        expectation=args.expectation,
        output_dir=args.output_dir,
    )
    evaluation = report["evaluation"]
    print(f"Schema: {report['schema']}")
    print(f"Contract: {report['contract']}")
    print(f"OK: {report['ok']}")
    print(f"Classification: {report['classification']}")
    print(f"Cycles: {evaluation['cycle_count']}/12")
    print(f"Host frames: {evaluation['host_frame_count']}")
    print(f"Transient idle cycles: {evaluation['transient_idle_count']}")
    print(f"JSON: {report['output_json']}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
