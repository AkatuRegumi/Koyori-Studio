from __future__ import annotations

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
from automation_studio.capture_backend_v2_runtime import (
    CaptureBackendV2Config,
    CaptureBackendV2Session,
)
from automation_studio.execution_authority_guard import build_execution_authority_inventory
from automation_studio.gpu_frame_contract import GpuSurfaceDescriptor, GpuSyncDescriptor
from automation_studio.input_ownership import InputOwnership
from automation_studio.io_transport_resources import OutputTransportResource
from automation_studio.services.input_service import InputService
from automation_studio.supervised_desktop_io import (
    SupervisedDesktopIOPolicy,
    SupervisedDesktopInputRuntime,
)
from automation_studio.runtime_plan.capture_contract import FrameSnapshot
from automation_studio.wgc_window_capture import (
    WGC_TIMING_RETENTION_CAPACITY,
    _BoundedTimingSeries,
)
from tools.check_reproducible_environment_contract import check_environment_contract

REGRESSION_META = {
    "tiers": ("focused",),
    "area": "core_health_closure",
    "serial": True,
    "parallel_safe": False,
    "source_chain": True,
}

ROOT = Path(__file__).resolve().parents[1]


def _gpu_frame(*, frame_id: int = 1, token: str = "health:surface:1") -> FrameSnapshot:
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


def test_whole_package_runner_authority_is_deny_by_default_and_single_product_bridge() -> None:
    inventory = build_execution_authority_inventory(ROOT)
    assert inventory["ok"] is True, inventory["errors"]
    assert inventory["deny_by_default"] is True
    assert inventory["new_undeclared_caller_fails"] is True
    product = [item for item in inventory["callers"] if item["classification"] == "CANONICAL_PRODUCT"]
    assert [item["path"] for item in product] == ["automation_studio/blueprint_runtime_product.py"]
    assert product[0]["call_count"] == 1
    assert all(
        item["product_capability_source"] is False
        for item in inventory["callers"]
        if item["path"] != "automation_studio/blueprint_runtime_product.py"
    )
    assert inventory["main_registered_command_count"] >= 1
    assert inventory["main_runner_reachable_non_product_command_count"] == 0
    assert inventory["historical_main_commands_isolated"] is True
    assert inventory["execution_command_manifest_entry_count"] == (
        inventory["main_runner_reachable_non_product_command_count"] + 1
    )


def test_two_saved_blueprints_prove_canonical_product_provenance() -> None:
    service = CanonicalApplicationRunService()
    for relative in (
        "examples/minimal_demo.blueprint_v2.json",
        "examples/logic_branch_demo.blueprint_v2.json",
    ):
        outcome = service.run(
            CanonicalApplicationRunRequest(
                project_path=str(ROOT / relative),
                max_steps=100,
                self_check=True,
                skip_wait=True,
                execution_mode=APPLICATION_MODE_DRY_RUN,
                operator_confirmed_real_input=False,
                source_surface="core_health_closure_gate",
            )
        )
        receipt = outcome.receipt.to_dict()
        assert receipt["ok"] is True
        assert receipt["standard_compiler"] is True
        assert receipt["unique_runner"] is True
        assert receipt["second_runner"] is False
        assert outcome.canonical_product_service is True
        assert outcome.unique_runner is True
        assert outcome.direct_runner_fallback is False


def test_wgc_timing_retention_is_bounded_with_exact_lifetime_aggregates() -> None:
    series = _BoundedTimingSeries(capacity=64)
    for index in range(10_000):
        series.append(float(index))
    recent, lifetime_count, lifetime_sum, lifetime_min, lifetime_max = series.snapshot()
    assert len(recent) == 64
    assert lifetime_count == 10_000
    assert lifetime_sum == sum(float(index) for index in range(10_000))
    assert lifetime_min == 0.0
    assert lifetime_max == 9999.0
    assert WGC_TIMING_RETENTION_CAPACITY >= 64


def test_gpu_release_failure_is_quarantined_then_recovered_by_shutdown_sweep() -> None:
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
    assert session.capture_once().ok is True
    lease, _ = session.acquire_latest()
    assert lease is not None
    assert session.release_lease(lease.lease_id, "consumer_done") is True
    after_failure = session.summary()
    assert after_failure["frame_resource_release"]["tracked_resource_count"] == 1
    assert after_failure["frame_resource_release_health"]["quarantined_resource_count"] == 1
    assert after_failure["frame_resource_release_health"]["release_attested"] is False

    session.stop()
    final = session.summary()
    assert len(attempts) == 2
    assert final["frame_resource_release"]["tracked_resource_count"] == 0
    assert final["frame_resource_release_health"]["quarantined_resource_count"] == 0
    assert final["frame_resource_release_health"]["recovered_after_failure_count"] == 1
    assert final["frame_resource_release_health"]["release_attested"] is True


def test_gpu_persistent_release_failure_keeps_owner_and_reports_unconfirmed_shutdown() -> None:
    session = CaptureBackendV2Session(
        CaptureBackendV2Config(
            backend_id="native_wgc_gpu_surface",
            coordinate_space="window_client",
            provider_mode="injected",
            allow_real_capture=True,
        ),
        capture_provider=lambda **_kwargs: _gpu_frame(token="health:surface:persistent"),
        frame_resource_releaser=lambda _frame, _reason: {
            "ok": False,
            "terminal": False,
            "released": False,
            "reason": "persistent_injected_failure",
        },
    )
    session.start()
    assert session.capture_once().ok is True
    lease, _ = session.acquire_latest()
    assert lease is not None
    assert session.release_lease(lease.lease_id, "consumer_done") is True
    session.stop()
    final = session.summary()
    assert final["frame_resource_release"]["tracked_resource_count"] == 1
    assert final["frame_resource_release_health"]["quarantined_resource_count"] == 1
    assert final["frame_resource_release_health"]["shutdown_unconfirmed_resource_count"] == 1
    assert final["frame_resource_release_health"]["release_attested"] is False
    assert final["frame_resource_release_health"]["ownership_disappears_on_release_failure"] is False


def test_gpu_one_failed_resource_does_not_prevent_other_existing_lease_release() -> None:
    frames = iter(
        (
            _gpu_frame(frame_id=1, token="health:surface:fail"),
            _gpu_frame(frame_id=2, token="health:surface:ok"),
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
    assert session.capture_once().ok is True
    first, _ = session.acquire_latest()
    assert first is not None
    assert session.capture_once().ok is True
    second, _ = session.acquire_latest()
    assert second is not None

    assert session.release_lease(first.lease_id, "first_done") is True
    assert session.release_lease(second.lease_id, "second_done") is True
    summary = session.summary()
    assert summary["frame_resource_release"]["terminal_count"] == 1
    assert summary["frame_resource_release_health"]["quarantined_resource_count"] == 1


def test_canonical_application_module_import_is_repository_io_free(tmp_path: Path) -> None:
    impossible_root = tmp_path / "not_a_directory"
    impossible_root.write_text("file blocks directory creation", encoding="utf-8")
    env = dict(os.environ)
    env["AUTOMATION_STUDIO_DATA_ROOT"] = str(impossible_root)
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import automation_studio.canonical_application_run_service as m; "
                "assert m._DEFAULT_APPLICATION_RUN_SERVICE is None; print('IMPORT_OK')"
            ),
        ],
        cwd=str(ROOT),
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "IMPORT_OK" in result.stdout


def test_input_ownership_recent_trace_is_bounded_and_terminal_state_survives() -> None:
    ownership = InputOwnership(trace_capacity=64)
    for index in range(1000):
        owner = f"owner-{index % 2}"
        ownership.acquire(owner)
        ownership.release_all("cycle")
    retention = ownership.trace_retention()
    assert len(ownership.trace) <= 64
    assert retention["bounded"] is True
    assert retention["lifetime_event_count"] > retention["retained_event_count"]
    assert retention["dropped_event_count"] > 0
    assert retention["terminal_state_clean"] is True
    assert ownership.trace[-1].event == "release_all"



def test_supervised_desktop_recent_receipts_are_bounded_without_losing_terminal_summary() -> None:
    policy = SupervisedDesktopIOPolicy(
        policy_id="core-health.receipt-retention",
        mode="real",
        capture_scope="desktop",
        allowed_actions=("key_press",),
        allowed_coordinate_spaces=("desktop",),
        max_actions=16,
        max_total_duration_ms=15000,
        max_actions_per_second=4,
        max_action_burst=4,
    )
    runtime = SupervisedDesktopInputRuntime(
        resource_id="core-health.receipt-retention",
        policy=policy,
        authorization=None,
        run_id="core-health.receipt-retention",
        real_input=False,
        input_service=InputService(),
        backend_id="dry_run",
        output_transport=OutputTransportResource(
            transport_id="output.core-health.retention",
            backend_id="dry_run",
            fallback_policy="none",
            settings={},
        ).to_compiled_dict(),
        owner="core-health",
        now_ms=lambda: 1_000,
        receipt_capacity=64,
    )
    for index in range(1000):
        result = runtime._result(
            action="diagnostic_rejection",
            ok=False,
            reason=f"bounded-{index}",
            metadata={"index": index},
        )
        assert result.ok is False
    summary = runtime.summary()
    assert len(runtime.receipts) == 64
    assert runtime.receipt_lifetime_count == 1000
    assert runtime.receipt_dropped_count == 936
    assert summary["receipt_count"] == 64
    assert summary["receipt_lifetime_count"] == 1000
    assert summary["receipt_dropped_count"] == 936
    assert summary["receipt_retention_capacity"] == 64
    assert summary["receipt_retention_bounded"] is True
    assert runtime.receipts[-1]["reason"] == "bounded-999"

def test_environment_dependency_truth_is_machine_checkable_and_pinned() -> None:
    payload = check_environment_contract(require_current_python=False)
    assert payload["ok"] is True, payload["errors"]
    assert payload["checks"]["contract_python_is_3_11"] is True
    assert payload["checks"]["product_dependencies_exact_pinned"] is True
    assert payload["checks"]["training_dependencies_exact_pinned"] is True
    assert payload["checks"]["mcp_dependency_exact_pinned"] is True
    assert payload["system_python_pollution_allowed"] is False
