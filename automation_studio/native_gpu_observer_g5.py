from __future__ import annotations

import argparse
import copy
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Mapping

from automation_studio.app_version import APP_VERSION
from automation_studio.blueprint_runtime_product import RuntimeServiceBundle, run_saved_blueprint_product
from automation_studio.io_transport_resources import CaptureProviderRegistry
from automation_studio.native_dxgi_gpu_surface import (
    NATIVE_DXGI_GPU_HOST_PROTOCOL,
    NATIVE_DXGI_GPU_PROVIDER_ID,
    NativeDxgiGpuSurfaceHostClient,
    NativeDxgiGpuSurfaceProfile,
    NativeDxgiGpuSurfaceProvider,
)
from automation_studio.native_dxgi_gpu_surface_g4 import DeterministicNativeDxgiGpuHostTransport
from automation_studio.native_gpu_observer import (
    NATIVE_GPU_COLOR_OBSERVER_CONTRACT,
    NATIVE_GPU_COLOR_OBSERVER_CORE_CONTRACT,
    NATIVE_GPU_REDUCTION_READBACK_BYTES,
)
from automation_studio.native_wgc_gpu_color_observer_g3 import (
    DeterministicNativeWgcGpuColorHostTransport,
    _per_observer_spans,
)
from automation_studio.native_wgc_gpu_surface import (
    NATIVE_WGC_GPU_PROVIDER_ID,
    NativeWgcGpuSurfaceHostClient,
    NativeWgcGpuSurfaceProfile,
    NativeWgcGpuSurfaceProvider,
)
from automation_studio.services.window_service import RectInfo, WindowInfo, WindowService

G5_SCHEMA = "g5_backend_neutral_gpu_observer_report_v0_1"
G5_CONTRACT = "saved_blueprint_backend_neutral_gpu_observer_live_product_readonly_closure_v0_1"
G5_WGC_BLUEPRINT = "examples/g5_backend_neutral_gpu_observer_wgc_readonly.blueprint_v2.json"
G5_DXGI_BLUEPRINT = "examples/g5_backend_neutral_gpu_observer_dxgi_readonly.blueprint_v2.json"
G5_REPORT_JSON = "g5_backend_neutral_gpu_observer_report.json"
G5_REPORT_TXT = "g5_backend_neutral_gpu_observer_report.txt"
G5_TOY_TITLE = "Automation Studio G5 Backend-Neutral GPU Observer Toy"
G5_REDUCTION_BYTES = NATIVE_GPU_REDUCTION_READBACK_BYTES


class DeterministicNativeDxgiGpuObserverHostTransport(DeterministicNativeDxgiGpuHostTransport):
    """Protocol-faithful DXGI transport consuming the same G5 observer contract as WGC."""

    def __init__(
        self,
        *,
        left: int = -1920,
        top: int = 0,
        width: int = 1920,
        height: int = 1080,
    ) -> None:
        super().__init__(left=left, top=top, width=width, height=height)
        self.session_id = "g5-deterministic-dxgi-session"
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
            response["host_build"] = "g5-deterministic-dxgi-backend-neutral-observer"
            return response
        if command == "observe_color_region":
            self.commands.append(command)
            request_id = str(payload.get("request_id", "") or "deterministic-request")
            base = {
                "request_id": request_id,
                "ok": True,
                "protocol": NATIVE_DXGI_GPU_HOST_PROTOCOL,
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
            coverage = float(match_count) / float(sample_count)
            result = {
                **base,
                "surface_token": token,
                "observer_type": observer_type,
                "frame_id": self.frame_id,
                "source_generation": 1,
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
                "result_readback_bytes": G5_REDUCTION_BYTES,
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
            observation = {
                "observer_type": observer_type,
                "surface_token": token,
                "target_rgb": [
                    int(payload.get("target_r", 0) or 0),
                    int(payload.get("target_g", 0) or 0),
                    int(payload.get("target_b", 0) or 0),
                ],
                "region": [left, top, width, height],
                "result_readback_bytes": G5_REDUCTION_BYTES,
                "whole_frame_cpu_readback": False,
            }
            self.observations.append(observation)
            self.result_readback_bytes += G5_REDUCTION_BYTES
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


class DeterministicG5WindowService:
    def __init__(self) -> None:
        self.info = WindowInfo(
            hwnd=0xA005,
            title=G5_TOY_TITLE,
            rect=RectInfo(100, 100, 820, 520),
            client_rect=RectInfo(100, 100, 820, 520),
            class_name="AutomationStudioG5Toy",
            dpi=96,
            process_id=1234,
            process_executable="g5_toy.exe",
        )

    def list_windows(self, **_kwargs: Any) -> list[WindowInfo]:
        return [self.info]

    def window_info(self, hwnd: int) -> WindowInfo | None:
        return self.info if int(hwnd) == self.info.hwnd else None

    def is_window_minimized(self, hwnd: int) -> bool:
        del hwnd
        return False


def _wgc_registry(transport: DeterministicNativeWgcGpuColorHostTransport) -> CaptureProviderRegistry:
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

    deterministic_transport = transport
    return CaptureProviderRegistry.default(native_wgc_gpu_provider_factory=factory)


def _dxgi_registry(transport: DeterministicNativeDxgiGpuObserverHostTransport) -> CaptureProviderRegistry:
    def factory(perception: Any, *, transport: Any, **_kwargs: Any) -> NativeDxgiGpuSurfaceProvider:
        del perception
        profile = NativeDxgiGpuSurfaceProfile.from_settings(dict(transport.settings or {}))
        client = NativeDxgiGpuSurfaceHostClient(transport=deterministic_transport)
        return NativeDxgiGpuSurfaceProvider(profile=profile, client=client)

    deterministic_transport = transport
    return CaptureProviderRegistry.default(native_dxgi_gpu_provider_factory=factory)


def _extract_product(run: Any, transport: Any) -> dict[str, Any]:
    diagnostics = dict(run.service_diagnostics.get("capture_backend_product", {}) or {})
    perception = dict(diagnostics.get("perception", {}) or {})
    capture = dict(perception.get("capture", {}) or {})
    latest = dict(dict(capture.get("bus_stats", {}) or {}).get("latest_manifest", {}) or {})
    provider = dict(diagnostics.get("provider", {}) or {})
    return {
        "run_ok": bool(run.result.ok),
        "run_error": str(run.result.error or ""),
        "diagnostics": diagnostics,
        "capture": capture,
        "latest_manifest": latest,
        "provider": provider,
        "scene_state": dict(perception.get("last_scene_state", {}) or {}),
        "observer_registry": dict(perception.get("observer_runtime_registry", {}) or {}),
        "telemetry": dict(perception.get("perception_telemetry_summary", {}) or {}),
        "commands": list(getattr(transport, "commands", []) or []),
        "observations": list(getattr(transport, "observations", []) or []),
        "result_readback_bytes": int(getattr(transport, "result_readback_bytes", 0) or 0),
        "released_surface_count": len(getattr(transport, "released", []) or []),
        "host_closed": bool(getattr(transport, "closed", False)),
    }


def _run_wgc_deterministic() -> dict[str, Any]:
    transport = DeterministicNativeWgcGpuColorHostTransport()
    run = run_saved_blueprint_product(
        G5_WGC_BLUEPRINT,
        services=RuntimeServiceBundle(
            capture_window_service=DeterministicG5WindowService(),
            capture_provider_registry=_wgc_registry(transport),
        ),
        execution_settings={"real_input": False, "dry_run": True},
        max_steps=200,
        run_timeout_ms=30000,
        skip_wait=True,
    )
    return _extract_product(run, transport)


def _run_dxgi_deterministic() -> dict[str, Any]:
    transport = DeterministicNativeDxgiGpuObserverHostTransport()
    run = run_saved_blueprint_product(
        G5_DXGI_BLUEPRINT,
        services=RuntimeServiceBundle(capture_provider_registry=_dxgi_registry(transport)),
        execution_settings={"real_input": False, "dry_run": True},
        max_steps=200,
        run_timeout_ms=30000,
        skip_wait=True,
    )
    return _extract_product(run, transport)


def _observer_profiles(path: str | Path) -> list[dict[str, Any]]:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    scene = next(node for node in payload.get("nodes", []) if node.get("id") == "scene")
    params = dict(scene.get("params", {}) or {})
    inline = dict(params.get("perception_profile", {}) or {})
    if inline.get("observers"):
        return copy.deepcopy(list(inline.get("observers", []) or []))
    profile_id = str(params.get("observer_profile_id", "") or "")
    resource = next(
        item
        for item in payload.get("resources", [])
        if item.get("resource_type") == "observer_profile"
        and str(dict(item.get("value", {}) or {}).get("profile_id", item.get("id", "")) or "") == profile_id
    )
    return copy.deepcopy(list(dict(resource.get("value", {}) or {}).get("observers", []) or []))


def _scene_has_entity(scene: Mapping[str, Any], entity_id: str) -> bool:
    return any(
        str(item.get("entity_id", "") or "") == entity_id
        for item in list(scene.get("entities", []) or [])
        if isinstance(item, Mapping)
    )


def _scene_has_measurement(scene: Mapping[str, Any], measurement_id: str) -> bool:
    measurement = dict(scene.get("measurements", {}) or {}).get(measurement_id)
    return isinstance(measurement, Mapping) and float(measurement.get("value", 0.0) or 0.0) > 0.0


def _entity_position(scene: Mapping[str, Any], entity_id: str) -> tuple[float, float] | None:
    for item in list(scene.get("entities", []) or []):
        if isinstance(item, Mapping) and str(item.get("entity_id", "") or "") == entity_id:
            position = dict(item.get("position", {}) or {})
            if "x" in position and "y" in position:
                return float(position["x"]), float(position["y"])
    return None


def _product_checks(product: Mapping[str, Any], provider_id: str) -> dict[str, bool]:
    latest = dict(product.get("latest_manifest", {}) or {})
    provider = dict(product.get("provider", {}) or {})
    capture = dict(product.get("capture", {}) or {})
    registry = dict(product.get("observer_registry", {}) or {})
    scene = dict(product.get("scene_state", {}) or {})
    spans = _per_observer_spans(dict(product.get("telemetry", {}) or {}))
    position = _entity_position(scene, "g5_target")
    frame_region = tuple(int(value) for value in latest.get("capture_region", []) or [])
    geometry_ok = position is not None
    if geometry_ok and provider_id == NATIVE_DXGI_GPU_PROVIDER_ID:
        geometry_ok = len(frame_region) == 4 and position[0] >= frame_region[0] and position[1] >= frame_region[1]
    elif geometry_ok:
        geometry_ok = position[0] >= 0.0 and position[1] >= 0.0
    return {
        "run_ok": product.get("run_ok") is True,
        "provider_selected": dict(dict(product.get("diagnostics", {}) or {}).get("binding", {}) or {}).get("provider_id") == provider_id,
        "gpu_only_frame": latest.get("representation_kind") == "gpu_surface" and latest.get("has_cpu_payload") is False and int(latest.get("byte_size", -1)) == 0,
        "two_gpu_observers": int(registry.get("gpu_dispatch_count", 0) or 0) == 2 and len(list(product.get("observations", []) or [])) == 2,
        "fixed_scalar_readback": int(product.get("result_readback_bytes", 0) or 0) == 2 * G5_REDUCTION_BYTES and int(provider.get("gpu_observer_result_readback_bytes", 0) or 0) == 2 * G5_REDUCTION_BYTES,
        "scene_closed": _scene_has_entity(scene, "g5_target") and _scene_has_measurement(scene, "g5_coverage"),
        "coordinate_projection_consistent": bool(geometry_ok),
        "default_perception_telemetry_detached": (
            dict(product.get("telemetry", {}) or {}).get("enabled") is False
            and dict(product.get("telemetry", {}) or {}).get("internal_stage_telemetry_enabled") is False
            and int(dict(product.get("telemetry", {}) or {}).get("internal_raw_record_count", -1)) == 0
            and spans == []
            and dict(registry.get("last_gpu_dispatch", {}) or {}).get("execution_backend") in {"native_gpu", "native_gpu_batch"}
        ),
        "no_whole_frame_cpu_readback": provider.get("whole_frame_cpu_readback") is False and provider.get("cpu_payload_exported") is False,
        "opaque_resource_ownership": provider.get("native_pointer_exposed") is False and provider.get("python_owns_gpu_resource") is False,
        "lease_balanced": int(capture.get("active_lease_count", -1)) == 0 and int(capture.get("lease_acquire_count", 0) or 0) == 1 and int(capture.get("lease_release_count", 0) or 0) == 1,
        "host_cleanup": product.get("host_closed") is True and int(product.get("released_surface_count", 0) or 0) >= 1,
    }


def run_g5_foundation(*, self_test: bool = False) -> dict[str, Any]:
    wgc = _run_wgc_deterministic()
    dxgi = _run_dxgi_deterministic()
    wgc_checks = _product_checks(wgc, NATIVE_WGC_GPU_PROVIDER_ID)
    dxgi_checks = _product_checks(dxgi, NATIVE_DXGI_GPU_PROVIDER_ID)
    wgc_profiles = _observer_profiles(G5_WGC_BLUEPRINT)
    dxgi_profiles = _observer_profiles(G5_DXGI_BLUEPRINT)
    wgc_observations = list(wgc.get("observations", []) or [])
    dxgi_observations = list(dxgi.get("observations", []) or [])
    checks = {
        "wgc_saved_blueprint_passed": all(wgc_checks.values()),
        "dxgi_saved_blueprint_passed": all(dxgi_checks.values()),
        "observer_profiles_identical": wgc_profiles == dxgi_profiles,
        "only_capture_resources_select_backend": (
            dict(wgc["diagnostics"].get("binding", {}) or {}).get("provider_id") == NATIVE_WGC_GPU_PROVIDER_ID
            and dict(dxgi["diagnostics"].get("binding", {}) or {}).get("provider_id") == NATIVE_DXGI_GPU_PROVIDER_ID
        ),
        "shared_observer_contract": (
            NATIVE_GPU_COLOR_OBSERVER_CONTRACT == "native_gpu_color_region_scalar_reduction_v0_2"
            and NATIVE_GPU_COLOR_OBSERVER_CORE_CONTRACT == "native_gpu_color_observer_core_v0_2"
        ),
        "same_observer_types_and_results": (
            [item.get("observer_type") for item in wgc_observations]
            == [item.get("observer_type") for item in dxgi_observations]
            == ["rgb_color_region", "rgb_region_coverage"]
        ),
        "fixed_72_bytes_per_backend": (
            int(wgc.get("result_readback_bytes", 0) or 0) == 72
            and int(dxgi.get("result_readback_bytes", 0) or 0) == 72
        ),
        "dxgi_texture_local_observer_then_explicit_screen_projection": (
            _entity_position(dict(dxgi.get("scene_state", {}) or {}), "g5_target") is not None
            and (_entity_position(dict(dxgi.get("scene_state", {}) or {}), "g5_target") or (0.0, 0.0))[0] < 0.0
            and all(int(item.get("region", [0])[0]) >= 0 for item in dxgi_observations)
        ),
        "no_input_or_fallback": (
            bool(dict(wgc.get("latest_manifest", {}).get("metadata", {}) or {}).get("no_input") in {True, "True"})
            and bool(dict(dxgi.get("latest_manifest", {}).get("metadata", {}) or {}).get("no_input") in {True, "True"})
            and wgc["diagnostics"].get("fallback") is False
            and dxgi["diagnostics"].get("fallback") is False
        ),
    }
    return {
        "schema_version": G5_SCHEMA,
        "contract": G5_CONTRACT,
        "app_version": APP_VERSION,
        "ok": all(checks.values()),
        "primary_state_delta": (
            "The same declarative ObserverProfile is now consumed through CaptureSource and CaptureTransport "
            "resource nodes by both WGC and DXGI GPU-only surfaces. Both backends call one shared native GPU "
            "color/coverage core, return the same DetectionEvent/SceneState contract and fixed scalar readback, "
            "and keep native texture-local observer geometry separate from the CaptureSource-declared coordinate projection without Runner or input changes."
        ),
        "checks": checks,
        "wgc_checks": wgc_checks,
        "dxgi_checks": dxgi_checks,
        "wgc_product": wgc,
        "dxgi_product": dxgi,
        "capability_state": {
            "capture_source_resource_node_live": True,
            "capture_transport_resource_node_live": True,
            "declarative_observer_profile_resource_live": True,
            "wgc_backend_neutral_gpu_observer_live": True,
            "dxgi_backend_neutral_gpu_observer_live": True,
            "shared_native_gpu_observer_core_live": True,
            "fixed_reduction_readback_bytes_per_observer": G5_REDUCTION_BYTES,
            "whole_frame_cpu_readback_required": False,
            "automatic_capture_fallback": False,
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
    root.title(G5_TOY_TITLE)
    root.geometry("720x420+180+140")
    canvas = tk.Canvas(root, width=720, height=420, bg="#111827", highlightthickness=0)
    canvas.pack(fill="both", expand=True)
    canvas.create_text(360, 42, text="Automation Studio G5 — Backend-Neutral GPU Observer", fill="#f8fafc", font=("Segoe UI", 16, "bold"))
    canvas.create_text(360, 76, text="Same ObserverProfile: WGC window or DXGI display → shared GPU core → SceneState", fill="#94a3b8", font=("Segoe UI", 10))
    rect = canvas.create_rectangle(80, 145, 200, 265, fill="#22d3ee", outline="#f8fafc", width=2)
    label = canvas.create_text(360, 350, text="Waiting for G5 live product probe...", fill="#86efac", font=("Consolas", 12))
    state = {"x": 80, "dx": 5, "tick": 0}

    def animate() -> None:
        state["x"] += state["dx"]
        if state["x"] >= 520 or state["x"] <= 80:
            state["dx"] *= -1
        canvas.coords(rect, state["x"], 145, state["x"] + 120, 265)
        state["tick"] += 1
        canvas.itemconfigure(label, text=f"Live read-only GPU observation frame {state['tick']:05d}")
        root.after(16, animate)

    root.after(16, animate)
    root.mainloop()
    return 0


def _select_output_for_window(client: NativeDxgiGpuSurfaceHostClient, window: Any) -> int:
    rect = getattr(window, "rect", None)
    if rect is None:
        return 0
    center_x = (int(rect.left) + int(rect.right)) // 2
    center_y = (int(rect.top) + int(rect.bottom)) // 2
    for item in client.list_outputs():
        if int(item.get("left", 0)) <= center_x < int(item.get("right", 0)) and int(item.get("top", 0)) <= center_y < int(item.get("bottom", 0)):
            return int(item.get("output_index", 0) or 0)
    return 0


def _write_dxgi_runtime_blueprint(output_dir: Path, output_index: int) -> Path:
    payload = json.loads(Path(G5_DXGI_BLUEPRINT).read_text(encoding="utf-8"))
    for resource in payload.get("resources", []):
        if resource.get("resource_type") == "capture_transport":
            settings = dict(resource.get("value", {}).get("settings", {}) or {})
            settings["output_index"] = int(output_index)
            resource["value"]["settings"] = settings
    runtime_dir = output_dir / "runtime_saved_blueprint"
    runtime_dir.mkdir(parents=True, exist_ok=True)
    path = runtime_dir / "g5_dxgi_runtime.blueprint_v2.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def _real_product_checks(run: Any, provider_id: str) -> tuple[dict[str, bool], dict[str, Any]]:
    diagnostics = dict(run.service_diagnostics.get("capture_backend_product", {}) or {})
    perception = dict(diagnostics.get("perception", {}) or {})
    capture = dict(perception.get("capture", {}) or {})
    latest = dict(dict(capture.get("bus_stats", {}) or {}).get("latest_manifest", {}) or {})
    provider = dict(diagnostics.get("provider", {}) or {})
    registry = dict(perception.get("observer_runtime_registry", {}) or {})
    scene = dict(perception.get("last_scene_state", {}) or {})
    spans = _per_observer_spans(dict(perception.get("perception_telemetry_summary", {}) or {}))
    checks = {
        "run_ok": bool(run.result.ok),
        "provider_selected": dict(diagnostics.get("binding", {}) or {}).get("provider_id") == provider_id,
        "gpu_only_frame": latest.get("representation_kind") == "gpu_surface" and latest.get("has_cpu_payload") is False,
        "two_gpu_observers": int(registry.get("gpu_dispatch_count", 0) or 0) == 2,
        "fixed_72_byte_readback": int(provider.get("gpu_observer_result_readback_bytes", 0) or 0) == 72,
        "scene_closed": _scene_has_entity(scene, "g5_target") and _scene_has_measurement(scene, "g5_coverage"),
        "coordinate_projection_present": _entity_position(scene, "g5_target") is not None,
        "default_perception_telemetry_detached": (
            dict(perception.get("perception_telemetry_summary", {}) or {}).get("enabled") is False
            and dict(perception.get("perception_telemetry_summary", {}) or {}).get("internal_stage_telemetry_enabled") is False
            and int(dict(perception.get("perception_telemetry_summary", {}) or {}).get("internal_raw_record_count", -1)) == 0
            and spans == []
        ),
        "no_whole_frame_cpu_readback": provider.get("whole_frame_cpu_readback") is False and provider.get("cpu_payload_exported") is False,
        "opaque_resource_ownership": provider.get("native_pointer_exposed") is False and provider.get("python_owns_gpu_resource") is False,
        "lease_cleanup": int(capture.get("active_lease_count", -1)) == 0,
    }
    return checks, diagnostics


def run_real_windows_validation(*, output_dir: Path, spawn_toy: bool = True) -> dict[str, Any]:
    if not sys.platform.startswith("win"):
        return {"ok": False, "error": "G5 real backend-neutral GPU observer validation requires Windows"}
    wgc_host = Path("native/capture_host_wgc_gpu/bin/Release/automation_capture_host_wgc_gpu.exe")
    dxgi_host = Path("native/capture_host_dxgi_gpu/bin/Release/automation_capture_host_dxgi_gpu.exe")
    if not wgc_host.is_file() or not dxgi_host.is_file():
        return {"ok": False, "error": "both WGC and DXGI native hosts must be clean-built before G5 validation"}
    toy: subprocess.Popen[str] | None = None
    try:
        service = WindowService()
        window = None
        if spawn_toy:
            toy = subprocess.Popen([sys.executable, "-m", "automation_studio.native_gpu_observer_g5", "--toy-host"], text=True)
            deadline = time.monotonic() + 10.0
            while time.monotonic() < deadline:
                window = next((item for item in service.list_windows(include_noise=True) if G5_TOY_TITLE in item.title), None)
                if window is not None:
                    break
                time.sleep(0.1)
            if window is None:
                raise RuntimeError("G5 toy window did not become bindable")

        discovery = NativeDxgiGpuSurfaceHostClient.from_profile(NativeDxgiGpuSurfaceProfile())
        try:
            discovery.hello()
            output_index = _select_output_for_window(discovery, window) if window is not None else 0
            outputs = discovery.list_outputs()
        finally:
            discovery.close()
        runtime_dxgi = _write_dxgi_runtime_blueprint(output_dir, output_index)

        wgc_run = run_saved_blueprint_product(
            G5_WGC_BLUEPRINT,
            services=RuntimeServiceBundle(),
            execution_settings={"real_input": False, "dry_run": True},
            max_steps=200,
            run_timeout_ms=30000,
            skip_wait=True,
        )
        dxgi_run = run_saved_blueprint_product(
            runtime_dxgi,
            services=RuntimeServiceBundle(),
            execution_settings={"real_input": False, "dry_run": True},
            max_steps=200,
            run_timeout_ms=30000,
            skip_wait=True,
        )
        wgc_checks, wgc_diagnostics = _real_product_checks(wgc_run, NATIVE_WGC_GPU_PROVIDER_ID)
        dxgi_checks, dxgi_diagnostics = _real_product_checks(dxgi_run, NATIVE_DXGI_GPU_PROVIDER_ID)
        checks = {
            "wgc_live_product": all(wgc_checks.values()),
            "dxgi_live_product": all(dxgi_checks.values()),
            "same_observer_profile": _observer_profiles(G5_WGC_BLUEPRINT) == _observer_profiles(runtime_dxgi),
            "no_input": True,
        }
        return {
            "schema_version": G5_SCHEMA,
            "contract": G5_CONTRACT,
            "app_version": APP_VERSION,
            "ok": all(checks.values()),
            "real_native_windows_execution_verified_here": True,
            "selected_output_index": output_index,
            "enumerated_outputs": outputs,
            "checks": checks,
            "wgc_checks": wgc_checks,
            "dxgi_checks": dxgi_checks,
            "wgc_run_error": str(wgc_run.result.error or ""),
            "dxgi_run_error": str(dxgi_run.result.error or ""),
            "wgc_diagnostics": wgc_diagnostics,
            "dxgi_diagnostics": dxgi_diagnostics,
        }
    except Exception as exc:
        return {
            "schema_version": G5_SCHEMA,
            "contract": G5_CONTRACT,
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
    json_path = output_dir / G5_REPORT_JSON
    txt_path = output_dir / G5_REPORT_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    checks = dict(payload.get("checks", {}) or {})
    lines = [
        "Automation Studio G5 Backend-Neutral GPU Observer",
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
    parser.add_argument("--real-live", action="store_true")
    parser.add_argument("--toy-host", action="store_true")
    parser.add_argument("--no-spawn-toy", action="store_true")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--print", dest="print_report", action="store_true")
    parser.add_argument("--output-dir", default="runs/latest/g5_backend_neutral_gpu_observer")
    args = parser.parse_args(argv)
    if args.toy_host:
        return _toy_host()
    output_dir = Path(args.output_dir)
    payload = (
        run_real_windows_validation(output_dir=output_dir, spawn_toy=not args.no_spawn_toy)
        if args.real_live
        else run_g5_foundation(self_test=args.self_test)
    )
    json_path, txt_path = _write_report(payload, output_dir)
    if args.print_report:
        print(txt_path.read_text(encoding="utf-8"), end="")
        print(f"JSON: {json_path}")
    if args.check and payload.get("ok") is not True:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
