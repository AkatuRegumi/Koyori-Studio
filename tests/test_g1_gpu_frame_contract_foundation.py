from __future__ import annotations

from dataclasses import replace
from time import monotonic

from automation_studio.capture_backend_v2_runtime import FrameLease
from automation_studio.framebus_latest_only import FrameSnapshot, LatestOnlyFrameBus
from automation_studio.gpu_frame_contract import GpuSurfaceDescriptor, GpuSyncDescriptor
from automation_studio.gpu_frame_contract_foundation_g1 import run_gpu_frame_contract_foundation


def _surface(now: float, *, device_generation: int = 1) -> GpuSurfaceDescriptor:
    return GpuSurfaceDescriptor(
        surface_token="surface-test",
        native_host_session_id="host-test",
        backend_id="gpu-test",
        backend_generation=1,
        source_generation=1,
        device_generation=device_generation,
        window_generation=1,
        materialization_id="materialization-test",
        adapter_luid="adapter-test",
        pixel_format="B8G8R8A8_UNORM",
        width=64,
        height=48,
        coordinate_space="window_client",
        capture_region=(0, 0, 64, 48),
        sync=GpuSyncDescriptor(sync_token="sync-test", sync_kind="fence"),
        expires_at_monotonic=now + 1.0,
    )


def _frame(now: float, *, frame_id: int, payload: bytes = b"", surface=None) -> FrameSnapshot:
    return FrameSnapshot(
        frame_id=frame_id,
        captured_at_monotonic=now,
        backend_id="gpu-test",
        backend_generation=1,
        source_generation=1,
        device_generation=1,
        window_generation=1,
        materialization_id="materialization-test",
        coordinate_space="window_client",
        capture_region=(0, 0, 64, 48),
        content_size=(64, 48),
        pixel_format="B8G8R8A8_UNORM",
        payload=payload,
        gpu_surface=surface,
    )


def _bus() -> LatestOnlyFrameBus:
    return LatestOnlyFrameBus(
        backend_id="gpu-test",
        backend_generation=1,
        source_generation=1,
        device_generation=1,
        window_generation=1,
        materialization_id="materialization-test",
        coordinate_space="window_client",
        max_age_ms=500.0,
    )


def test_g1_gpu_only_and_dual_representations_are_normal_framebus_facts() -> None:
    now = monotonic()
    bus = _bus()
    gpu = _frame(now, frame_id=1, surface=_surface(now))
    dual = _frame(now + 0.01, frame_id=2, payload=b"rgb", surface=replace(_surface(now), surface_token="surface-2"))

    assert bus.publish(gpu, now=now).accepted is True
    assert gpu.representation_kind == "gpu_surface"
    assert gpu.manifest(now=now)["has_cpu_payload"] is False
    assert bus.publish(dual, now=now + 0.01).accepted is True
    assert dual.representation_kind == "dual"


def test_g1_missing_expired_and_generation_mismatched_gpu_frames_fail_closed() -> None:
    now = monotonic()
    missing = _bus().publish(_frame(now, frame_id=1), now=now)
    assert missing.accepted is False
    assert missing.reason == "frame_representation_missing"

    expired_surface = replace(_surface(now), expires_at_monotonic=now - 0.001)
    expired = _bus().publish(_frame(now, frame_id=1, surface=expired_surface), now=now)
    assert expired.accepted is False
    assert expired.reason == "gpu_surface_expired"

    bad_generation = replace(_surface(now), device_generation=2)
    mismatch = _bus().publish(_frame(now, frame_id=1, surface=bad_generation), now=now)
    assert mismatch.accepted is False
    assert mismatch.reason == "gpu_surface_device_generation_mismatch"


def test_g1_framelease_manifest_is_opaque_and_generation_invalidation_is_terminal() -> None:
    now = monotonic()
    lease = FrameLease("lease-test", _frame(now, frame_id=1, surface=_surface(now)), now)
    manifest = lease.to_dict(now=now)
    assert manifest["representation_kind"] == "gpu_surface"
    assert manifest["gpu_surface"]["native_pointer_exposed"] is False
    assert manifest["gpu_surface"]["python_owns_gpu_resource"] is False
    assert lease.invalidate("device_generation_changed") is True
    assert lease.valid is False
    assert lease.released is True
    assert lease.invalidated is True


def test_g1_foundation_report_keeps_native_gpu_execution_false() -> None:
    report = run_gpu_frame_contract_foundation(self_test=True)
    assert report["ok"] is True
    assert all(report["checks"].values())
    state = report["capability_state"]
    assert state["gpu_frame_contract_active"] is True
    assert state["native_wgc_gpu_surface_provider_live"] is False
    assert state["native_capture_host_process_started"] is False
    assert state["gpu_resource_held_by_python"] is False
    assert state["gpu_observer_live"] is False
    assert state["runner_hotpath_changed"] is False
    assert state["runtime_plan_changed"] is False
    assert state["input_semantics_changed"] is False


def test_g1_current_wgc_cpu_path_exposes_native_to_cpu_and_rgb_export_boundaries() -> None:
    from automation_studio.blueprint_runtime_product import RuntimeServiceBundle, run_saved_blueprint_product
    from automation_studio.explicit_wgc_window_capture_product_v4244 import V4244_WGC_PROJECT, _fake_environment

    window_service, wgc_module, _mss = _fake_environment()
    run = run_saved_blueprint_product(
        V4244_WGC_PROJECT,
        services=RuntimeServiceBundle(
            capture_window_service=window_service,
            windows_capture_module=wgc_module,
        ),
        execution_settings={"real_input": False, "dry_run": True},
        max_steps=5000,
        run_timeout_ms=120000,
        skip_wait=True,
    )
    assert run.result.ok, run.result.error
    provider = run.service_diagnostics["capture_backend_product"]["provider"]
    assert provider["native_surface_to_cpu_array_ms"]["count"] == provider["returned_count"]
    assert provider["rgb_export_ms"]["count"] == provider["returned_count"]
    assert provider["client_normalization_ms"]["count"] == provider["returned_count"]
    assert provider["capture_frame_total_ms"]["count"] == provider["returned_count"]
    assert provider["gpu_readback_separately_observable"] is False
