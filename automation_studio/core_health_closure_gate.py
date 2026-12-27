from __future__ import annotations

"""Core Health Closure focused product gate.

No physical input is issued.  The gate proves the urgent architecture-health
repairs without adding a new capability phase: execution authority is
fail-closed, long-running diagnostics are bounded, failed GPU release retains
an owner through retry/final sweep, canonical imports are I/O-free, and the
environment contract is machine-checkable.
"""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from time import monotonic
from typing import Any, Mapping

from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_DRY_RUN,
    CanonicalApplicationRunRequest,
    CanonicalApplicationRunService,
)
from automation_studio.capture_backend_v2_runtime import CaptureBackendV2Config, CaptureBackendV2Session
from automation_studio.execution_authority_guard import build_execution_authority_inventory
from automation_studio.gpu_frame_contract import GpuSurfaceDescriptor, GpuSyncDescriptor
from automation_studio.input_ownership import InputOwnership
from automation_studio.runtime_plan.capture_contract import FrameSnapshot
from automation_studio.wgc_window_capture import WGC_TIMING_RETENTION_CAPACITY, _BoundedTimingSeries
from tools.check_reproducible_environment_contract import check_environment_contract

SCHEMA = "core_health_closure_gate_v0_1"
CONTRACT = (
    "green_phase18k_baseline_then_execution_authority_deny_default_canonical_provenance_"
    "bounded_wgc_diagnostics_gpu_failed_release_owned_retry_final_sweep_import_io_free_"
    "reproducible_environment_bounded_input_diagnostics_no_new_runtime_no_physical_input_v0_1"
)
REPORT_NAME = "core_health_closure_report.json"


def _root() -> Path:
    return Path(__file__).resolve().parents[1]


def _gpu_frame(*, frame_id: int = 1, token: str = "core-health:surface:1") -> FrameSnapshot:
    now = monotonic()
    surface = GpuSurfaceDescriptor(
        surface_token=token,
        native_host_session_id="core-health-session",
        backend_id="native_wgc_gpu_surface",
        backend_generation=1,
        source_generation=1,
        device_generation=1,
        window_generation=1,
        materialization_id="",
        adapter_luid="00000000:00000001",
        pixel_format="B8G8R8A8_UNORM",
        width=64,
        height=64,
        coordinate_space="window_client",
        capture_region=(0, 0, 64, 64),
        sync=GpuSyncDescriptor(
            sync_token=f"{token}:sync",
            sync_kind="keyed_mutex",
            producer_value=1,
            consumer_value=1,
            max_wait_ms=25.0,
        ),
        expires_at_monotonic=now + 30.0,
    )
    return FrameSnapshot(
        width=64,
        height=64,
        pixel_format="B8G8R8A8_UNORM",
        data=b"",
        frame_id=frame_id,
        source="core_health_gpu_frame",
        provider_id="native_wgc_gpu_surface",
        coordinate_space="window_client",
        region=(0, 0, 64, 64),
        metadata={
            "backend_generation": 1,
            "source_generation": 1,
            "device_generation": 1,
            "window_generation": 1,
            "captured_at_monotonic": now,
        },
        gpu_surface=surface,
    )


def _product_provenance(root: Path, relative: str) -> dict[str, Any]:
    service = CanonicalApplicationRunService()
    outcome = service.run(
        CanonicalApplicationRunRequest(
            project_path=str(root / relative),
            max_steps=100,
            self_check=True,
            skip_wait=True,
            execution_mode=APPLICATION_MODE_DRY_RUN,
            operator_confirmed_real_input=False,
            source_surface="core_health_closure_gate",
        )
    )
    receipt = outcome.receipt.to_dict()
    return {
        "project": relative,
        "ok": bool(receipt.get("ok")),
        "standard_compiler": bool(receipt.get("standard_compiler")),
        "unique_runner": bool(receipt.get("unique_runner")),
        "second_runner": bool(receipt.get("second_runner")),
        "canonical_product_service": bool(outcome.canonical_product_service),
        "direct_runner_fallback": bool(outcome.direct_runner_fallback),
        "receipt": receipt,
    }


def _wgc_retention() -> dict[str, Any]:
    capacity = 64
    total = 10_000
    series = _BoundedTimingSeries(capacity=capacity)
    for index in range(total):
        series.append(float(index))
    recent, lifetime_count, lifetime_sum, lifetime_min, lifetime_max = series.snapshot()
    return {
        "configured_product_capacity": WGC_TIMING_RETENTION_CAPACITY,
        "test_capacity": capacity,
        "appended": total,
        "retained": len(recent),
        "lifetime_count": lifetime_count,
        "lifetime_sum": lifetime_sum,
        "lifetime_min": lifetime_min,
        "lifetime_max": lifetime_max,
        "bounded": len(recent) <= capacity,
        "lifetime_exact": (
            lifetime_count == total
            and lifetime_sum == sum(float(i) for i in range(total))
            and lifetime_min == 0.0
            and lifetime_max == float(total - 1)
        ),
    }


def _gpu_retry_then_recover() -> dict[str, Any]:
    attempts: list[str] = []

    def releaser(_frame: Any, reason: str) -> Mapping[str, Any]:
        attempts.append(reason)
        if len(attempts) == 1:
            return {"ok": False, "terminal": False, "released": False, "reason": "injected_failure"}
        return {"ok": True, "terminal": True, "released": True, "reason": "released"}

    session = CaptureBackendV2Session(
        CaptureBackendV2Config(
            backend_id="native_wgc_gpu_surface",
            coordinate_space="window_client",
            provider_mode="injected",
            allow_real_capture=True,
        ),
        capture_provider=lambda **_kwargs: _gpu_frame(),
        frame_resource_releaser=releaser,
    )
    session.start()
    captured = session.capture_once().ok is True
    lease, _ = session.acquire_latest()
    released_lease = bool(lease is not None and session.release_lease(lease.lease_id, "consumer_done"))
    after_failure = session.summary()
    session.stop()
    final = session.summary()
    return {
        "captured": captured,
        "lease_retired": released_lease,
        "attempt_count": len(attempts),
        "after_failure": after_failure.get("frame_resource_release_health", {}),
        "final": final.get("frame_resource_release_health", {}),
        "tracked_final": final.get("frame_resource_release", {}).get("tracked_resource_count"),
        "recovered": (
            len(attempts) == 2
            and final.get("frame_resource_release", {}).get("tracked_resource_count") == 0
            and final.get("frame_resource_release_health", {}).get("release_attested") is True
        ),
    }


def _gpu_persistent_failure() -> dict[str, Any]:
    session = CaptureBackendV2Session(
        CaptureBackendV2Config(
            backend_id="native_wgc_gpu_surface",
            coordinate_space="window_client",
            provider_mode="injected",
            allow_real_capture=True,
        ),
        capture_provider=lambda **_kwargs: _gpu_frame(token="core-health:surface:persistent"),
        frame_resource_releaser=lambda _frame, _reason: {
            "ok": False,
            "terminal": False,
            "released": False,
            "reason": "persistent_injected_failure",
        },
    )
    session.start()
    captured = session.capture_once().ok is True
    lease, _ = session.acquire_latest()
    lease_retired = bool(lease is not None and session.release_lease(lease.lease_id, "consumer_done"))
    session.stop()
    final = session.summary()
    health = final.get("frame_resource_release_health", {})
    return {
        "captured": captured,
        "lease_retired": lease_retired,
        "tracked_final": final.get("frame_resource_release", {}).get("tracked_resource_count"),
        "health": health,
        "ownership_preserved": (
            final.get("frame_resource_release", {}).get("tracked_resource_count") == 1
            and health.get("quarantined_resource_count") == 1
            and health.get("shutdown_unconfirmed_resource_count") == 1
            and health.get("ownership_disappears_on_release_failure") is False
            and health.get("release_attested") is False
        ),
    }


def _gpu_mixed_release() -> dict[str, Any]:
    frames = iter(
        (
            _gpu_frame(frame_id=1, token="core-health:surface:fail"),
            _gpu_frame(frame_id=2, token="core-health:surface:ok"),
        )
    )

    def releaser(frame: Any, _reason: str) -> Mapping[str, Any]:
        if frame.gpu_surface.surface_token.endswith(":fail"):
            return {"ok": False, "terminal": False, "released": False, "reason": "injected_failure"}
        return {"ok": True, "terminal": True, "released": True, "reason": "released"}

    session = CaptureBackendV2Session(
        CaptureBackendV2Config(
            backend_id="native_wgc_gpu_surface",
            coordinate_space="window_client",
            provider_mode="injected",
            allow_real_capture=True,
        ),
        capture_provider=lambda **_kwargs: next(frames),
        frame_resource_releaser=releaser,
    )
    session.start()
    first_capture = session.capture_once().ok is True
    first, _ = session.acquire_latest()
    second_capture = session.capture_once().ok is True
    second, _ = session.acquire_latest()
    first_release = bool(first is not None and session.release_lease(first.lease_id, "first_done"))
    second_release = bool(second is not None and session.release_lease(second.lease_id, "second_done"))
    summary = session.summary()
    # Stop after evidence collection so the persistent injected failure remains
    # an explicit quarantined ownership fact instead of silently disappearing.
    session.stop()
    return {
        "first_capture": first_capture,
        "second_capture": second_capture,
        "first_release": first_release,
        "second_release": second_release,
        "terminal_release_count_before_stop": summary.get("frame_resource_release", {}).get("terminal_count"),
        "quarantined_before_stop": summary.get("frame_resource_release_health", {}).get("quarantined_resource_count"),
        "independent": (
            first_capture and second_capture and first_release and second_release
            and summary.get("frame_resource_release", {}).get("terminal_count") == 1
            and summary.get("frame_resource_release_health", {}).get("quarantined_resource_count") == 1
        ),
    }


def _import_is_io_free(root: Path, output_dir: Path) -> dict[str, Any]:
    impossible = output_dir / "not_a_directory"
    impossible.write_text("file blocks directory creation", encoding="utf-8")
    env = dict(os.environ)
    env["AUTOMATION_STUDIO_DATA_ROOT"] = str(impossible)
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import automation_studio.canonical_application_run_service as m; "
                "assert m._DEFAULT_APPLICATION_RUN_SERVICE is None; print('IMPORT_OK')"
            ),
        ],
        cwd=str(root),
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    return {
        "ok": result.returncode == 0 and "IMPORT_OK" in result.stdout,
        "returncode": result.returncode,
        "stdout": result.stdout[-2000:],
        "stderr": result.stderr[-4000:],
        "data_root_was_unusable": True,
    }


def _input_retention() -> dict[str, Any]:
    ownership = InputOwnership(trace_capacity=64)
    for index in range(1000):
        owner = f"owner-{index % 2}"
        ownership.acquire(owner)
        ownership.release_all("cycle")
    retention = ownership.trace_retention()
    return {
        **retention,
        "retained_list_length": len(ownership.trace),
        "last_event": ownership.trace[-1].event if ownership.trace else "",
        "bounded_and_clean": (
            len(ownership.trace) <= 64
            and retention.get("bounded") is True
            and retention.get("dropped_event_count", 0) > 0
            and retention.get("terminal_state_clean") is True
            and bool(ownership.trace)
            and ownership.trace[-1].event == "release_all"
        ),
    }


def run_gate(*, output_dir: str | Path, root: str | Path | None = None) -> dict[str, Any]:
    root_path = Path(root or _root()).resolve()
    output = Path(output_dir).expanduser().resolve(strict=False)
    output.mkdir(parents=True, exist_ok=True)
    data: dict[str, Any] = {}
    error = ""
    try:
        data["execution_authority"] = build_execution_authority_inventory(root_path)
        data["product_provenance"] = [
            _product_provenance(root_path, "examples/minimal_demo.blueprint_v2.json"),
            _product_provenance(root_path, "examples/logic_branch_demo.blueprint_v2.json"),
        ]
        data["wgc_retention"] = _wgc_retention()
        data["gpu_retry_recovery"] = _gpu_retry_then_recover()
        data["gpu_persistent_failure"] = _gpu_persistent_failure()
        data["gpu_mixed_release"] = _gpu_mixed_release()
        data["import_side_effect"] = _import_is_io_free(root_path, output)
        data["environment_contract"] = check_environment_contract(require_current_python=False)
        data["input_retention"] = _input_retention()
    except Exception as exc:  # preserve all evidence already collected
        error = f"{type(exc).__name__}:{exc}"

    authority = data.get("execution_authority", {})
    provenance = data.get("product_provenance", [])
    checks = {
        "runner_authority_deny_by_default": authority.get("ok") is True and authority.get("deny_by_default") is True,
        "single_canonical_product_runner_caller": (
            authority.get("canonical_product_runner_caller") == "automation_studio/blueprint_runtime_product.py"
            and authority.get("classification_counts", {}).get("CANONICAL_PRODUCT") == 1
        ),
        "historical_cli_runner_surfaces_isolated": authority.get("historical_main_commands_isolated") is True,
        "two_saved_blueprint_canonical_provenance": (
            len(provenance) == 2
            and all(
                item.get("ok") is True
                and item.get("standard_compiler") is True
                and item.get("unique_runner") is True
                and item.get("second_runner") is False
                and item.get("canonical_product_service") is True
                and item.get("direct_runner_fallback") is False
                for item in provenance
            )
        ),
        "wgc_long_run_retention_bounded": data.get("wgc_retention", {}).get("bounded") is True,
        "wgc_lifetime_aggregates_exact": data.get("wgc_retention", {}).get("lifetime_exact") is True,
        "gpu_release_retry_recovers": data.get("gpu_retry_recovery", {}).get("recovered") is True,
        "gpu_persistent_failure_keeps_owner": data.get("gpu_persistent_failure", {}).get("ownership_preserved") is True,
        "gpu_mixed_release_independent": data.get("gpu_mixed_release", {}).get("independent") is True,
        "canonical_import_has_no_repository_io": data.get("import_side_effect", {}).get("ok") is True,
        "environment_contract_structural_reproducibility": data.get("environment_contract", {}).get("ok") is True,
        "input_diagnostics_retention_bounded": data.get("input_retention", {}).get("bounded_and_clean") is True,
        "no_physical_input": True,
    }
    ok = not error and all(checks.values())
    report = {
        "schema": SCHEMA,
        "contract": CONTRACT,
        "ok": ok,
        "checks": checks,
        "error": error,
        **data,
        "physical_input_issued": False,
        "product_capability_delta": "NONE_ARCHITECTURE_HEALTH_CLOSURE_ONLY",
        "new_runner_created": False,
        "blueprint_v2_semantics_changed": False,
        "mcp_core_dependency_added": False,
        "next_allowed_after_user_full_regression": "RESUME_ADVANCED_CAPABILITY_FROM_PHASE18K_SEALED_BASELINE",
    }
    (output / REPORT_NAME).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Core Health Closure focused gate")
    parser.add_argument("--output-dir", default="runs/latest/core_health_closure")
    args = parser.parse_args(argv)
    report = run_gate(output_dir=args.output_dir)
    if report["ok"]:
        print(
            "[PASS] runner_authority=true wgc_bounded=true gpu_release_owned=true "
            "import_io_free=true env_contract=true input_bounded=true no_physical_input=true"
        )
        return 0
    print("[FAIL] Core Health Closure gate failed.")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
