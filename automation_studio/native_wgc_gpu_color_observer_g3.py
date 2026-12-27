from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Mapping

from automation_studio.app_version import APP_VERSION
from automation_studio.blueprint_runtime_product import RuntimeServiceBundle, run_saved_blueprint_product
from automation_studio.io_transport_resources import CaptureProviderRegistry
from automation_studio.native_gpu_observer import NATIVE_GPU_COLOR_OBSERVER_CORE_CONTRACT
from automation_studio.native_wgc_gpu_surface import (
    NATIVE_WGC_GPU_COLOR_OBSERVER_CONTRACT,
    NATIVE_WGC_GPU_HOST_PROTOCOL,
    NATIVE_WGC_GPU_PROVIDER_ID,
    NATIVE_WGC_GPU_REDUCTION_READBACK_BYTES,
    NativeWgcGpuSurfaceHostClient,
    NativeWgcGpuSurfaceProfile,
    NativeWgcGpuSurfaceProvider,
)
from automation_studio.native_wgc_gpu_surface_g2 import DeterministicNativeWgcGpuHostTransport
from automation_studio.services.window_service import RectInfo, WindowInfo, WindowService

G3_SCHEMA = "g3_native_wgc_gpu_color_observer_report_v0_1"
G3_CONTRACT = "saved_blueprint_native_wgc_gpu_color_coverage_scalar_readback_v0_1"
G3_BLUEPRINT = "examples/g3_native_wgc_gpu_color_observer_readonly.blueprint_v2.json"
G3_ALT_BLUEPRINT = "examples/g3_native_wgc_gpu_color_observer_alt_readonly.blueprint_v2.json"
G3_REPORT_JSON = "g3_native_wgc_gpu_color_observer_report.json"
G3_REPORT_TXT = "g3_native_wgc_gpu_color_observer_report.txt"
G3_TOY_TITLE = "Automation Studio G3 Native WGC GPU Color Observer Toy"
G3_REDUCTION_BYTES = NATIVE_WGC_GPU_REDUCTION_READBACK_BYTES


class DeterministicNativeWgcGpuColorHostTransport(DeterministicNativeWgcGpuHostTransport):
    """Protocol-faithful deterministic G3 host used by focused product tests."""

    def __init__(self) -> None:
        super().__init__()
        self.session_id = "g3-deterministic-host-session"
        self.observations: list[dict[str, Any]] = []
        self.result_readback_bytes = 0

    def request(self, payload: Mapping[str, Any], *, timeout_ms: float) -> dict[str, Any]:
        command = str(payload.get("command", "") or "")
        if command == "hello":
            response = super().request(payload, timeout_ms=timeout_ms)
            capabilities = dict(response.get("capabilities", {}) or {})
            capabilities.update(
                {
                    "gpu_color_region_observer": True,
                    "gpu_region_coverage_observer": True,
                    "gpu_roi_preprocess": True,
                    "scalar_reduction_readback_only": True,
                    "backend_neutral_gpu_observer": True,
                    "gpu_observer_timing_opt_in": True,
                    "gpu_observer_core_contract": NATIVE_GPU_COLOR_OBSERVER_CORE_CONTRACT,
                }
            )
            response["capabilities"] = capabilities
            response["host_build"] = "g3-deterministic-gpu-color-observer"
            return response
        if command == "next_frame":
            response = super().request(payload, timeout_ms=timeout_ms)
            response.update(
                {
                    "width": 720,
                    "height": 420,
                    "remaining_ttl_ms": 4998.0,
                    "frame_age_ms": 2.0,
                }
            )
            return response
        if command == "observe_color_region":
            request_id = str(payload.get("request_id", "") or "deterministic-request")
            base = {
                "request_id": request_id,
                "ok": True,
                "protocol": NATIVE_WGC_GPU_HOST_PROTOCOL,
                "host_session_id": self.session_id,
            }
            token = str(payload.get("surface_token", "") or "")
            if token not in self.surface_tokens:
                return {
                    **base,
                    "ok": False,
                    "error_code": "NATIVE_GPU_OBSERVER_SURFACE_NOT_FOUND_OR_EXPIRED",
                    "error": "unknown surface token",
                }
            observer_type = str(payload.get("observer_type", "") or "")
            if observer_type not in {"rgb_color_region", "rgb_region_coverage"}:
                return {
                    **base,
                    "ok": False,
                    "error_code": "NATIVE_GPU_OBSERVER_TYPE_UNSUPPORTED",
                    "error": observer_type,
                }
            left = max(0, int(payload.get("region_x", 0) or 0))
            top = max(0, int(payload.get("region_y", 0) or 0))
            width = max(1, int(payload.get("region_width", 1) or 1))
            height = max(1, int(payload.get("region_height", 1) or 1))
            sample_count = width * height
            bbox_x = max(left, min(left + width - 1, 160))
            bbox_y = max(top, min(top + height - 1, 150))
            bbox_width = max(1, min(120, left + width - bbox_x))
            bbox_height = max(1, min(120, top + height - bbox_y))
            match_count = bbox_width * bbox_height
            coverage = match_count / sample_count
            result = {
                **base,
                "surface_token": token,
                "observer_type": observer_type,
                "frame_id": self.frame_id,
                "window_generation": 1,
                "matched": True,
                "point_present": True,
                "bbox_present": True,
                "match_count": match_count,
                "sample_count": sample_count,
                "point_x": bbox_x + (bbox_width - 1) / 2.0,
                "point_y": bbox_y + (bbox_height - 1) / 2.0,
                "bbox_x": bbox_x,
                "bbox_y": bbox_y,
                "bbox_width": bbox_width,
                "bbox_height": bbox_height,
                "confidence": 1.0,
                "reason": "gpu_measured" if observer_type == "rgb_region_coverage" else "gpu_matched",
                "result_readback_bytes": G3_REDUCTION_BYTES,
                "whole_frame_cpu_readback": False,
                "gpu_roi_executed": True,
                "native_pointer_exposed": False,
            }
            if bool(payload.get("collect_timing", False)):
                result["timing_ms"] = {
                    "gpu_setup_ms": 0.04,
                    "gpu_dispatch_ms": 0.12,
                    "gpu_result_readback_ms": 0.06,
                    "gpu_dispatch_and_readback_ms": 0.18,
                }
            if observer_type == "rgb_region_coverage":
                result["scalar_value"] = coverage
            self.commands.append(command)
            self.observations.append(
                {
                    "observer_type": observer_type,
                    "surface_token": token,
                    "target_rgb": [
                        int(payload.get("target_r", 0) or 0),
                        int(payload.get("target_g", 0) or 0),
                        int(payload.get("target_b", 0) or 0),
                    ],
                    "region": [left, top, width, height],
                    "result_readback_bytes": G3_REDUCTION_BYTES,
                    "whole_frame_cpu_readback": False,
                }
            )
            self.result_readback_bytes += G3_REDUCTION_BYTES
            return result
        if command == "status":
            response = super().request(payload, timeout_ms=timeout_ms)
            session = dict(response.get("session", {}) or {})
            session.update(
                {
                    "gpu_color_observer": True,
                    "gpu_observer_dispatch_count": len(self.observations),
                    "gpu_observer_result_readback_bytes": self.result_readback_bytes,
                }
            )
            response["session"] = session
            return response
        return super().request(payload, timeout_ms=timeout_ms)


class DeterministicG3WindowService:
    def __init__(self) -> None:
        self.info = WindowInfo(
            hwnd=0xA003,
            title=G3_TOY_TITLE,
            rect=RectInfo(100, 100, 820, 520),
            client_rect=RectInfo(100, 100, 820, 520),
            class_name="AutomationStudioG3Toy",
            dpi=96,
            process_id=1234,
            process_executable="g3_toy.exe",
        )

    def list_windows(self, **_kwargs: Any) -> list[WindowInfo]:
        return [self.info]

    def window_info(self, hwnd: int) -> WindowInfo | None:
        return self.info if int(hwnd) == self.info.hwnd else None

    def is_window_minimized(self, hwnd: int) -> bool:
        del hwnd
        return False


def _deterministic_registry(
    deterministic_transport: DeterministicNativeWgcGpuColorHostTransport,
) -> CaptureProviderRegistry:
    def factory(
        perception: Any,
        *,
        transport: Any,
        window_title: str,
        window_hwnd: int | None,
        **_kwargs: Any,
    ) -> NativeWgcGpuSurfaceProvider:
        del perception
        profile = NativeWgcGpuSurfaceProfile.from_settings(dict(transport.settings or {}))
        client = NativeWgcGpuSurfaceHostClient(transport=deterministic_transport)
        return NativeWgcGpuSurfaceProvider(
            profile=profile,
            window_hwnd=int(window_hwnd or 0),
            window_title=window_title,
            client=client,
        )

    return CaptureProviderRegistry.default(native_wgc_gpu_provider_factory=factory)


def _run_saved_product_with_deterministic_host(blueprint_path: str = G3_BLUEPRINT) -> dict[str, Any]:
    transport = DeterministicNativeWgcGpuColorHostTransport()
    run = run_saved_blueprint_product(
        blueprint_path,
        services=RuntimeServiceBundle(
            capture_window_service=DeterministicG3WindowService(),
            capture_provider_registry=_deterministic_registry(transport),
        ),
        execution_settings={"real_input": False, "dry_run": True},
        max_steps=200,
        run_timeout_ms=30000,
        skip_wait=True,
    )
    diagnostics = dict(run.service_diagnostics.get("capture_backend_product", {}) or {})
    perception = dict(diagnostics.get("perception", {}) or {})
    capture = dict(perception.get("capture", {}) or {})
    latest = dict(dict(capture.get("bus_stats", {}) or {}).get("latest_manifest", {}) or {})
    provider = dict(diagnostics.get("provider", {}) or {})
    scene = dict(perception.get("last_scene_state", {}) or {})
    registry = dict(perception.get("observer_runtime_registry", {}) or {})
    telemetry = dict(perception.get("perception_telemetry_summary", {}) or {})
    return {
        "run_ok": bool(run.result.ok),
        "run_error": str(run.result.error or ""),
        "diagnostics": diagnostics,
        "latest_manifest": latest,
        "provider": provider,
        "scene_state": scene,
        "observer_registry": registry,
        "telemetry": telemetry,
        "commands": list(transport.commands),
        "observations": list(transport.observations),
        "result_readback_bytes": transport.result_readback_bytes,
        "released_surface_count": len(transport.released),
        "host_closed": transport.closed,
    }


def _scene_has_entity(scene: Mapping[str, Any], entity_id: str) -> bool:
    return any(
        str(item.get("entity_id", "") or "") == entity_id
        for item in list(scene.get("entities", []) or [])
        if isinstance(item, Mapping)
    )


def _scene_has_measurement(scene: Mapping[str, Any], measurement_id: str) -> bool:
    measurements = dict(scene.get("measurements", {}) or {})
    measurement = measurements.get(measurement_id)
    return isinstance(measurement, Mapping) and float(measurement.get("value", -1.0) or 0.0) > 0.0


def _scene_has_cyan_entity(scene: Mapping[str, Any]) -> bool:
    return _scene_has_entity(scene, "cyan_target")


def _scene_has_coverage(scene: Mapping[str, Any]) -> bool:
    return _scene_has_measurement(scene, "cyan_coverage")


def _per_observer_spans(telemetry: Mapping[str, Any]) -> list[dict[str, Any]]:
    records = list(telemetry.get("raw_cycle_records", []) or [])
    spans: list[dict[str, Any]] = []
    for record in records:
        spans.extend(dict(item) for item in list(dict(record).get("per_observer_spans", []) or []))
    return spans


def run_g3_foundation(*, self_test: bool = False) -> dict[str, Any]:
    product = _run_saved_product_with_deterministic_host(G3_BLUEPRINT)
    alternate_product = _run_saved_product_with_deterministic_host(G3_ALT_BLUEPRINT)
    latest = product["latest_manifest"]
    provider = product["provider"]
    scene = product["scene_state"]
    registry = product["observer_registry"]
    diagnostics = product["diagnostics"]
    perception = dict(diagnostics.get("perception", {}) or {})
    capture = dict(perception.get("capture", {}) or {})
    spans = _per_observer_spans(product["telemetry"])
    alternate_scene = alternate_product["scene_state"]
    alternate_observations = list(alternate_product["observations"])
    checks = {
        "saved_blueprint_canonical_product_path_passed": product["run_ok"] is True,
        "second_independent_saved_blueprint_scene_passed": (
            alternate_product["run_ok"] is True
            and len(alternate_observations) == 2
            and all(item.get("target_rgb") == [244, 114, 182] for item in alternate_observations)
            and all(item.get("region") == [72, 42, 576, 336] for item in alternate_observations)
            and _scene_has_entity(alternate_scene, "magenta_target")
            and _scene_has_measurement(alternate_scene, "magenta_coverage")
            and int(alternate_product["result_readback_bytes"]) == 2 * G3_REDUCTION_BYTES
        ),
        "native_provider_selected_explicitly": (
            dict(diagnostics.get("binding", {}) or {}).get("provider_id") == NATIVE_WGC_GPU_PROVIDER_ID
        ),
        "gpu_only_frame_reached_existing_framebus": (
            latest.get("representation_kind") == "gpu_surface"
            and latest.get("has_cpu_payload") is False
            and latest.get("has_gpu_surface") is True
            and int(latest.get("byte_size", -1)) == 0
        ),
        "two_generic_gpu_observers_dispatched": (
            int(registry.get("gpu_dispatch_count", 0) or 0) == 2
            and [item.get("observer_type") for item in product["observations"]]
            == ["rgb_color_region", "rgb_region_coverage"]
        ),
        "only_fixed_scalar_reduction_read_back": (
            int(product["result_readback_bytes"]) == 2 * G3_REDUCTION_BYTES
            and int(provider.get("gpu_observer_result_readback_bytes", 0) or 0) == 2 * G3_REDUCTION_BYTES
            and all(int(item.get("result_readback_bytes", 0) or 0) == G3_REDUCTION_BYTES for item in product["observations"])
        ),
        "whole_frame_cpu_readback_absent": (
            provider.get("whole_frame_cpu_readback") is False
            and provider.get("cpu_payload_exported") is False
            and all(item.get("whole_frame_cpu_readback") is False for item in product["observations"])
        ),
        "detection_event_to_scene_state_closed": _scene_has_cyan_entity(scene) and _scene_has_coverage(scene),
        "default_perception_telemetry_detached": (
            product["telemetry"].get("enabled") is False
            and product["telemetry"].get("internal_stage_telemetry_enabled") is False
            and int(product["telemetry"].get("internal_raw_record_count", -1)) == 0
            and int(product["telemetry"].get("hot_path_diagnostic_clock_reads", -1)) == 0
            and spans == []
            and dict(registry.get("last_gpu_dispatch", {}) or {}).get("execution_backend") in {"native_gpu", "native_gpu_batch"}
        ),
        "framelease_balanced_after_scene": (
            int(capture.get("active_lease_count", -1)) == 0
            and int(capture.get("lease_acquire_count", 0)) == 1
            and int(capture.get("lease_release_count", 0)) == 1
        ),
        "native_resource_ownership_not_exposed": (
            registry.get("native_pointer_exposed") is False
            and provider.get("native_pointer_exposed") is False
            and provider.get("python_owns_gpu_resource") is False
        ),
        "host_lifecycle_closed": (
            product["host_closed"] is True
            and product["released_surface_count"] >= 1
            and product["commands"][-2:] == ["stop_session", "shutdown"]
        ),
        "no_real_input_or_runner_fork": bool(dict(latest.get("metadata", {}) or {}).get("no_input") in {True, "True"}),
    }
    return {
        "schema_version": G3_SCHEMA,
        "contract": G3_CONTRACT,
        "app_version": APP_VERSION,
        "ok": all(checks.values()),
        "primary_state_delta": (
            "A normal Saved Blueprint now executes generic rgb_color_region and rgb_region_coverage observers "
            "inside the Native WGC/D3D11 host against a generation-bound GPU-only FrameLease, reads back only "
            "one fixed 36-byte reduction record per observer, and publishes the resulting DetectionEvent/SceneState "
            "through the existing canonical perception path without whole-frame CPU readback or input semantics; "
            "a second independent magenta/partial-ROI Saved Blueprint proves the implementation is not cyan-scene-specific."
        ),
        "checks": checks,
        "product": product,
        "alternate_product": alternate_product,
        "capability_state": {
            "native_wgc_gpu_surface_provider_live": True,
            "generic_gpu_color_region_observer_live": True,
            "generic_gpu_region_coverage_observer_live": True,
            "gpu_roi_preprocess_live": True,
            "fixed_reduction_readback_bytes_per_observer": G3_REDUCTION_BYTES,
            "whole_frame_cpu_readback_required": False,
            "cpu_frame_compatibility_path_retained": True,
            "dxgi_backend_live": False,
            "runner_hotpath_changed": False,
            "runtime_plan_family_changed": False,
            "input_semantics_changed": False,
            "real_native_windows_execution_verified_here": False,
        },
        "self_test": bool(self_test),
    }


def _toy_host() -> int:
    import tkinter as tk

    root = tk.Tk()
    root.title(G3_TOY_TITLE)
    root.geometry("720x420+180+140")
    canvas = tk.Canvas(root, width=720, height=420, bg="#111827", highlightthickness=0)
    canvas.pack(fill="both", expand=True)
    canvas.create_text(
        360,
        42,
        text="Automation Studio G3 — Native GPU Color Observer",
        fill="#f8fafc",
        font=("Segoe UI", 17, "bold"),
    )
    canvas.create_text(
        360,
        76,
        text="WGC GPU texture → GPU ROI/reduction → 36-byte result → SceneState",
        fill="#94a3b8",
        font=("Segoe UI", 10),
    )
    rect = canvas.create_rectangle(80, 145, 200, 265, fill="#22d3ee", outline="#f8fafc", width=2)
    label = canvas.create_text(360, 350, text="Waiting for G3 observer...", fill="#86efac", font=("Consolas", 12))
    state = {"x": 80, "dx": 5, "tick": 0}

    def animate() -> None:
        state["x"] += state["dx"]
        if state["x"] >= 520 or state["x"] <= 80:
            state["dx"] *= -1
        canvas.coords(rect, state["x"], 145, state["x"] + 120, 265)
        state["tick"] += 1
        canvas.itemconfigure(label, text=f"Native GPU observation source — frame {state['tick']:05d}")
        root.after(16, animate)

    root.after(16, animate)
    root.mainloop()
    return 0


def _extract_real_checks(run: Any) -> tuple[dict[str, bool], dict[str, Any]]:
    diagnostics = dict(run.service_diagnostics.get("capture_backend_product", {}) or {})
    perception = dict(diagnostics.get("perception", {}) or {})
    capture = dict(perception.get("capture", {}) or {})
    latest = dict(dict(capture.get("bus_stats", {}) or {}).get("latest_manifest", {}) or {})
    provider = dict(diagnostics.get("provider", {}) or {})
    registry = dict(perception.get("observer_runtime_registry", {}) or {})
    scene = dict(perception.get("last_scene_state", {}) or {})
    telemetry = dict(perception.get("perception_telemetry_summary", {}) or {})
    spans = _per_observer_spans(telemetry)
    checks = {
        "run_ok": bool(run.result.ok),
        "native_provider": dict(diagnostics.get("binding", {}) or {}).get("provider_id") == NATIVE_WGC_GPU_PROVIDER_ID,
        "gpu_only_frame": latest.get("representation_kind") == "gpu_surface" and latest.get("has_cpu_payload") is False,
        "two_gpu_observers": int(registry.get("gpu_dispatch_count", 0) or 0) == 2,
        "fixed_72_byte_total_readback": int(provider.get("gpu_observer_result_readback_bytes", 0) or 0) == 72,
        "no_whole_frame_cpu_readback": provider.get("whole_frame_cpu_readback") is False and provider.get("cpu_payload_exported") is False,
        "cyan_entity_detected": _scene_has_cyan_entity(scene),
        "cyan_coverage_measured": _scene_has_coverage(scene),
        "default_perception_telemetry_detached": (
            telemetry.get("enabled") is False
            and telemetry.get("internal_stage_telemetry_enabled") is False
            and int(telemetry.get("internal_raw_record_count", -1)) == 0
            and spans == []
        ),
        "lease_cleanup": int(capture.get("active_lease_count", -1)) == 0,
        "opaque_native_ownership": provider.get("native_pointer_exposed") is False and provider.get("python_owns_gpu_resource") is False,
    }
    return checks, diagnostics


def run_real_windows_validation(*, spawn_toy: bool = True) -> dict[str, Any]:
    if not sys.platform.startswith("win"):
        return {"ok": False, "error": "real native WGC GPU color validation requires Windows"}
    host_path = Path("native/capture_host_wgc_gpu/bin/Release/automation_capture_host_wgc_gpu.exe")
    if not host_path.is_file():
        return {"ok": False, "error": f"native host missing: {host_path}; build it first"}
    toy: subprocess.Popen[str] | None = None
    try:
        if spawn_toy:
            toy = subprocess.Popen(
                [sys.executable, "-m", "automation_studio.native_wgc_gpu_color_observer_g3", "--toy-host"],
                text=True,
            )
            service = WindowService()
            deadline = time.monotonic() + 10.0
            while time.monotonic() < deadline:
                if any(G3_TOY_TITLE in item.title for item in service.list_windows(include_noise=True)):
                    break
                time.sleep(0.1)
            else:
                raise RuntimeError("G3 toy window did not become bindable")
        run = run_saved_blueprint_product(
            G3_BLUEPRINT,
            services=RuntimeServiceBundle(),
            execution_settings={"real_input": False, "dry_run": True},
            max_steps=200,
            run_timeout_ms=30000,
            skip_wait=True,
        )
        checks, diagnostics = _extract_real_checks(run)
        return {
            "schema_version": G3_SCHEMA,
            "contract": G3_CONTRACT,
            "app_version": APP_VERSION,
            "ok": all(checks.values()),
            "real_native_windows_execution_verified_here": True,
            "checks": checks,
            "run_error": str(run.result.error or ""),
            "diagnostics": diagnostics,
        }
    except Exception as exc:
        return {
            "schema_version": G3_SCHEMA,
            "contract": G3_CONTRACT,
            "app_version": APP_VERSION,
            "ok": False,
            "real_native_windows_execution_verified_here": False,
            "error": f"{type(exc).__name__}: {exc}",
        }
    finally:
        if toy is not None:
            try:
                toy.terminate()
                toy.wait(timeout=3.0)
            except Exception:
                try:
                    toy.kill()
                except Exception:
                    pass


def _write_report(payload: Mapping[str, Any], output_dir: Path) -> tuple[Path, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / G3_REPORT_JSON
    txt_path = output_dir / G3_REPORT_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    checks = dict(payload.get("checks", {}) or {})
    lines = [
        "Automation Studio G3 Native WGC GPU Color Observer",
        "=" * 72,
        f"APP_VERSION: {payload.get('app_version')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        "",
        "Checks:",
    ]
    lines.extend(f"  {'PASS' if ok else 'FAIL'}  {name}" for name, ok in checks.items())
    if payload.get("error"):
        lines.extend(["", f"Error: {payload.get('error')}"])
    txt_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return json_path, txt_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--real-window", action="store_true")
    parser.add_argument("--toy-host", action="store_true")
    parser.add_argument("--no-spawn-toy", action="store_true")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--print", dest="print_report", action="store_true")
    parser.add_argument("--output-dir", default="runs/latest/g3_native_wgc_gpu_color_observer")
    args = parser.parse_args(argv)
    if args.toy_host:
        return _toy_host()
    payload = (
        run_real_windows_validation(spawn_toy=not args.no_spawn_toy)
        if args.real_window
        else run_g3_foundation(self_test=args.self_test)
    )
    json_path, txt_path = _write_report(payload, Path(args.output_dir))
    if args.print_report:
        print(txt_path.read_text(encoding="utf-8"), end="")
        print(f"JSON: {json_path}")
    if args.check and payload.get("ok") is not True:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
