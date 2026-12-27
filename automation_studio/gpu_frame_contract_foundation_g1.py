from __future__ import annotations

import argparse
import json
from dataclasses import replace
from pathlib import Path
from time import monotonic
from typing import Any

from automation_studio.app_version import APP_VERSION
from automation_studio.capture_backend_v2_runtime import FrameLease
from automation_studio.framebus_latest_only import FrameSnapshot, LatestOnlyFrameBus
from automation_studio.gpu_frame_contract import (
    GPU_FRAME_REPRESENTATION_CONTRACT,
    GpuSurfaceDescriptor,
    GpuSyncDescriptor,
)
from automation_studio.wgc_window_capture import WgcWindowCaptureProvider

GPU_FRAME_CONTRACT_FOUNDATION_SCHEMA = "gpu_frame_contract_foundation_report_v0_1"
GPU_FRAME_CONTRACT_FOUNDATION_CONTRACT = "native_gpu_surface_dual_representation_foundation_v0_1"
GPU_FRAME_CONTRACT_FOUNDATION_JSON = "gpu_frame_contract_foundation.json"
GPU_FRAME_CONTRACT_FOUNDATION_TXT = "gpu_frame_contract_foundation.txt"


def _surface(*, now: float, device_generation: int = 1, expires_delta_ms: float = 500.0) -> GpuSurfaceDescriptor:
    return GpuSurfaceDescriptor(
        surface_token="surface-token-0001",
        native_host_session_id="native-host-session-0001",
        backend_id="wgc_native_gpu_surface",
        backend_generation=1,
        source_generation=1,
        device_generation=device_generation,
        window_generation=1,
        materialization_id="run-gpu-foundation:capture-source:window",
        adapter_luid="adapter-luid-0001",
        pixel_format="B8G8R8A8_UNORM",
        width=1280,
        height=720,
        coordinate_space="window_client",
        capture_region=(0, 0, 1280, 720),
        sync=GpuSyncDescriptor(
            sync_token="sync-token-0001",
            sync_kind="fence",
            producer_value=10,
            consumer_value=9,
            max_wait_ms=25.0,
        ),
        expires_at_monotonic=now + expires_delta_ms / 1000.0,
    )


def _frame(*, now: float, frame_id: int, payload: bytes = b"", surface: GpuSurfaceDescriptor | None = None) -> FrameSnapshot:
    return FrameSnapshot(
        frame_id=frame_id,
        captured_at_monotonic=now - 0.005,
        backend_id="wgc_native_gpu_surface",
        backend_generation=1,
        source_generation=1,
        device_generation=1,
        window_generation=1,
        materialization_id="run-gpu-foundation:capture-source:window",
        coordinate_space="window_client",
        capture_region=(0, 0, 1280, 720),
        content_size=(1280, 720),
        pixel_format="B8G8R8A8_UNORM",
        payload=payload,
        gpu_surface=surface,
        metadata=(("contract", GPU_FRAME_REPRESENTATION_CONTRACT),),
    )


def _wgc_cpu_boundary_probe() -> dict[str, Any]:
    try:
        import numpy as np
    except Exception as exc:  # pragma: no cover - project runtime includes numpy
        return {"ok": False, "reason": f"numpy_unavailable:{type(exc).__name__}:{exc}"}

    class _Converted:
        def __init__(self, buffer: Any) -> None:
            self.frame_buffer = buffer

    class _Frame:
        def __init__(self) -> None:
            self.buffer = np.zeros((8, 12, 3), dtype=np.uint8)
            self.buffer[..., 0] = 3
            self.buffer[..., 1] = 7
            self.buffer[..., 2] = 11

        def convert_to_bgr(self) -> _Converted:
            return _Converted(self.buffer)

    width, height, rgb, mode, timing = WgcWindowCaptureProvider._frame_to_rgb_with_timing(_Frame())
    return {
        "ok": bool(
            width == 12
            and height == 8
            and len(rgb) == 12 * 8 * 3
            and mode == "vectorized_array_channel_reorder"
            and set(timing) >= {
                "native_surface_to_cpu_array_ms",
                "rgb_export_ms",
                "pixel_format_convert_ms",
            }
        ),
        "width": width,
        "height": height,
        "byte_size": len(rgb),
        "mode": mode,
        "timing_keys": sorted(timing),
        "gpu_readback_separately_observable": False,
        "boundary_note": (
            "windows-capture convert_to_bgr combines native surface readback and BGR materialization"
        ),
    }


def run_gpu_frame_contract_foundation(*, self_test: bool = False) -> dict[str, Any]:
    now = monotonic()
    bus = LatestOnlyFrameBus(
        backend_id="wgc_native_gpu_surface",
        backend_generation=1,
        source_generation=1,
        device_generation=1,
        window_generation=1,
        materialization_id="run-gpu-foundation:capture-source:window",
        coordinate_space="window_client",
        max_age_ms=250.0,
    )

    gpu_frame = _frame(now=now, frame_id=1, surface=_surface(now=now))
    gpu_publish = bus.publish(gpu_frame, now=now)
    gpu_manifest = gpu_frame.manifest(now=now)
    lease = FrameLease("gpu-lease-0001", gpu_frame, now)
    lease_before = lease.to_dict(now=now + 0.001)
    lease_invalidated = lease.invalidate("device_generation_changed")
    lease_after = lease.to_dict(now=now + 0.002)

    dual_frame = _frame(
        now=now + 0.010,
        frame_id=2,
        payload=bytes([1, 2, 3]),
        surface=replace(
            _surface(now=now + 0.010),
            surface_token="surface-token-0002",
            sync=replace(_surface(now=now + 0.010).sync, sync_token="sync-token-0002"),
        ),
    )
    dual_publish = bus.publish(dual_frame, now=now + 0.010)

    missing_frame = _frame(now=now + 0.020, frame_id=3)
    missing_publish = bus.publish(missing_frame, now=now + 0.020)

    stale_surface = replace(
        _surface(now=now + 0.030, expires_delta_ms=500.0),
        surface_token="surface-token-stale-generation",
        device_generation=2,
        sync=replace(_surface(now=now + 0.030).sync, sync_token="sync-token-stale-generation"),
    )
    stale_frame = _frame(now=now + 0.030, frame_id=4, surface=stale_surface)
    stale_publish = bus.publish(stale_frame, now=now + 0.030)

    expired_surface = replace(
        _surface(now=now - 1.0, expires_delta_ms=1.0),
        surface_token="surface-token-expired",
        sync=replace(_surface(now=now + 0.040).sync, sync_token="sync-token-expired"),
    )
    expired_frame = _frame(now=now + 0.040, frame_id=5, surface=expired_surface)
    expired_publish = bus.publish(expired_frame, now=now + 0.040)

    manifest_blob = json.dumps(gpu_manifest, ensure_ascii=False, sort_keys=True).lower()
    forbidden_native_tokens = (
        "id3d11texture2d*",
        "native_pointer_value",
        "shared_texture_handle_value",
        "com_interface_pointer",
    )
    wgc_probe = _wgc_cpu_boundary_probe()

    checks = {
        "gpu_only_frame_accepted": gpu_publish.accepted and gpu_frame.representation_kind == "gpu_surface",
        "dual_frame_accepted": dual_publish.accepted and dual_frame.representation_kind == "dual",
        "missing_representation_fail_closed": (
            not missing_publish.accepted and missing_publish.reason == "frame_representation_missing"
        ),
        "generation_mismatch_fail_closed": (
            not stale_publish.accepted and stale_publish.reason == "gpu_surface_device_generation_mismatch"
        ),
        "expired_surface_fail_closed": (
            not expired_publish.accepted and expired_publish.reason == "gpu_surface_expired"
        ),
        "lease_exposes_representation_without_native_pointer": (
            lease_before["has_gpu_surface"] is True
            and lease_before["has_cpu_payload"] is False
            and lease_before["representation_kind"] == "gpu_surface"
        ),
        "lease_generation_invalidation_terminal": (
            lease_invalidated
            and lease_after["released"] is True
            and lease_after["invalidated"] is True
            and lease_after["invalidation_reason"] == "device_generation_changed"
        ),
        "python_owns_no_gpu_resource": (
            gpu_manifest["gpu_surface"]["python_owns_gpu_resource"] is False
            and gpu_manifest["gpu_surface"]["native_pointer_exposed"] is False
        ),
        "manifest_contains_no_raw_native_pointer": all(
            token not in manifest_blob for token in forbidden_native_tokens
        ),
        "wgc_cpu_boundary_probe_ready": wgc_probe.get("ok") is True,
    }

    payload = {
        "schema_version": GPU_FRAME_CONTRACT_FOUNDATION_SCHEMA,
        "contract": GPU_FRAME_CONTRACT_FOUNDATION_CONTRACT,
        "app_version": APP_VERSION,
        "ok": all(checks.values()),
        "primary_state_delta": (
            "FrameSnapshot and FrameLease can carry generation-bound opaque GPU surface metadata "
            "without a CPU payload or Python-owned native pointer, while existing CPU bytes remain "
            "a compatible representation and no Runner or input semantics change."
        ),
        "checks": checks,
        "gpu_only_manifest": gpu_manifest,
        "lease_before_invalidation": lease_before,
        "lease_after_invalidation": lease_after,
        "publish_results": {
            "gpu_only": gpu_publish.to_dict(),
            "dual": dual_publish.to_dict(),
            "missing": missing_publish.to_dict(),
            "generation_mismatch": stale_publish.to_dict(),
            "expired": expired_publish.to_dict(),
        },
        "wgc_cpu_boundary_probe": wgc_probe,
        "capability_state": {
            "gpu_frame_contract_active": True,
            "gpu_surface_metadata_on_framebus": True,
            "native_wgc_gpu_surface_provider_live": False,
            "native_capture_host_process_started": False,
            "gpu_resource_held_by_python": False,
            "whole_frame_cpu_readback_eliminated": False,
            "gpu_observer_live": False,
            "runner_hotpath_changed": False,
            "runtime_plan_changed": False,
            "input_semantics_changed": False,
            "real_input": False,
        },
        "self_test": bool(self_test),
    }
    return payload


def write_gpu_frame_contract_foundation_report(
    payload: dict[str, Any], *, output_dir: str | Path = "runs/latest"
) -> tuple[Path, Path]:
    root = Path(output_dir)
    root.mkdir(parents=True, exist_ok=True)
    json_path = root / GPU_FRAME_CONTRACT_FOUNDATION_JSON
    text_path = root / GPU_FRAME_CONTRACT_FOUNDATION_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    checks = payload.get("checks") or {}
    lines = [
        "Automation Studio V4.332.0 G1 GPU Frame Contract Foundation",
        "=" * 66,
        f"OK: {payload.get('ok')}",
        f"Contract: {payload.get('contract')}",
        f"GPU-only FrameBus: {checks.get('gpu_only_frame_accepted')}",
        f"Dual representation: {checks.get('dual_frame_accepted')}",
        f"Generation fail-closed: {checks.get('generation_mismatch_fail_closed')}",
        f"Expiry fail-closed: {checks.get('expired_surface_fail_closed')}",
        f"WGC CPU boundary profiler: {checks.get('wgc_cpu_boundary_probe_ready')}",
        "Native WGC GPU provider remains disabled in this foundation.",
    ]
    text_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return json_path, text_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate the G1 GPU frame contract foundation")
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--output-dir", default="runs/latest")
    args = parser.parse_args(argv)
    payload = run_gpu_frame_contract_foundation(self_test=bool(args.self_test))
    json_path, text_path = write_gpu_frame_contract_foundation_report(payload, output_dir=args.output_dir)
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
    print(f"JSON: {json_path}")
    print(f"Text: {text_path}")
    return 0 if payload.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
