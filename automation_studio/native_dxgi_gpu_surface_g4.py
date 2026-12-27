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
    NATIVE_DXGI_GPU_CAPTURE_CONTRACT,
    NATIVE_DXGI_GPU_HOST_PROTOCOL,
    NATIVE_DXGI_GPU_PROVIDER_ID,
    NativeDxgiGpuSurfaceHostClient,
    NativeDxgiGpuSurfaceProfile,
    NativeDxgiGpuSurfaceProvider,
)
from automation_studio.services.window_service import WindowService

G4_SCHEMA = "g4_native_dxgi_gpu_surface_report_v0_1"
G4_CONTRACT = "saved_blueprint_native_dxgi_output_duplication_gpu_surface_no_cpu_readback_v0_1"
G4_BLUEPRINT = "examples/g4_native_dxgi_gpu_surface_readonly.blueprint_v2.json"
G4_PARTIAL_BLUEPRINT = "examples/g4_native_dxgi_gpu_surface_partial_roi_readonly.blueprint_v2.json"
G4_REPORT_JSON = "g4_native_dxgi_gpu_surface_report.json"
G4_REPORT_TXT = "g4_native_dxgi_gpu_surface_report.txt"
G4_TOY_TITLE = "Automation Studio G4 Native DXGI GPU Surface Toy"


class DeterministicNativeDxgiGpuHostTransport:
    """Protocol-faithful DXGI host used only for focused product validation."""

    def __init__(self, *, left: int = -1920, top: int = 0, width: int = 1920, height: int = 1080) -> None:
        self.session_id = "g4-deterministic-dxgi-session"
        self.left = int(left)
        self.top = int(top)
        self.width = int(width)
        self.height = int(height)
        self.frame_id = 0
        self.surface_tokens: set[str] = set()
        self.released: list[str] = []
        self.commands: list[str] = []
        self.closed = False

    def request(self, payload: Mapping[str, Any], *, timeout_ms: float) -> dict[str, Any]:
        del timeout_ms
        command = str(payload.get("command", "") or "")
        request_id = str(payload.get("request_id", "") or "deterministic-request")
        self.commands.append(command)
        base = {"request_id": request_id, "ok": True, "protocol": NATIVE_DXGI_GPU_HOST_PROTOCOL}
        if self.closed and command != "shutdown":
            return {**base, "ok": False, "error_code": "NATIVE_CAPTURE_HOST_CLOSED", "error": "closed"}
        if command == "hello":
            return {
                **base,
                "host_build": "g4-deterministic-dxgi-output-duplication",
                "capabilities": {
                    "dxgi_output_duplication": True,
                    "gpu_surface": True,
                    "whole_frame_cpu_readback": False,
                    "opaque_surface_tokens": True,
                    "gpu_to_gpu_copy_only": True,
                    "python_owns_gpu_resource": False,
                    "dirty_rects": True,
                    "move_rects": True,
                    "access_lost_fail_closed": True,
                },
            }
        if command == "list_outputs":
            return {
                **base,
                "outputs": [{
                    "output_index": 0,
                    "adapter_index": 0,
                    "adapter_output_index": 0,
                    "adapter_luid": "00000000:0000d001",
                    "adapter_name": "Deterministic GPU",
                    "device_name": "\\\\.\\DISPLAY1",
                    "left": self.left,
                    "top": self.top,
                    "right": self.left + self.width,
                    "bottom": self.top + self.height,
                    "attached_to_desktop": True,
                    "rotation": 1,
                }],
            }
        if command == "start_output":
            return {
                **base,
                "host_session_id": self.session_id,
                "backend_generation": 1,
                "source_generation": 1,
                "device_generation": 1,
                "window_generation": 1,
                "output_index": int(payload.get("output_index", 0) or 0),
                "adapter_luid": "00000000:0000d001",
                "desktop_left": self.left,
                "desktop_top": self.top,
                "desktop_right": self.left + self.width,
                "desktop_bottom": self.top + self.height,
                "whole_frame_cpu_readback": False,
                "gpu_to_gpu_copy_only": True,
            }
        if command == "next_frame":
            self.frame_id += 1
            token = f"{self.session_id}:surface:{self.frame_id}"
            self.surface_tokens.add(token)
            return {
                **base,
                "host_session_id": self.session_id,
                "frame_id": self.frame_id,
                "surface_token": token,
                "sync_token": f"{self.session_id}:sync:{self.frame_id}",
                "sync_kind": "keyed_mutex",
                "producer_sync_value": 1,
                "consumer_sync_value": 1,
                "sync_max_wait_ms": 25.0,
                "width": self.width,
                "height": self.height,
                "pixel_format": "B8G8R8A8_UNORM",
                "coordinate_space": "screen",
                "desktop_left": self.left,
                "desktop_top": self.top,
                "frame_age_ms": 1.5,
                "remaining_ttl_ms": 1498.5,
                "backend_generation": 1,
                "source_generation": 1,
                "device_generation": 1,
                "window_generation": 1,
                "adapter_luid": "00000000:0000d001",
                "cpu_payload_present": False,
                "whole_frame_cpu_readback": False,
                "gpu_to_gpu_copy_only": True,
                "acquire_wait_ms": 0.8,
                "gpu_copy_submit_ms": 0.15,
                "dirty_rect_count": 3,
                "move_rect_count": 1,
                "dirty_rect_bytes": 48,
                "move_rect_bytes": 24,
                "accumulated_frames": 1,
            }
        if command == "release_surface":
            token = str(payload.get("surface_token", "") or "")
            released = token in self.surface_tokens
            if released:
                self.surface_tokens.remove(token)
                self.released.append(token)
            return {**base, "released": released}
        if command == "status":
            return {
                **base,
                "session": {
                    "host_session_id": self.session_id,
                    "started": True,
                    "closed": False,
                    "backend_generation": 1,
                    "device_generation": 1,
                    "latest_frame_id": self.frame_id,
                    "surface_count": len(self.surface_tokens),
                    "output_index": 0,
                    "adapter_luid": "00000000:0000d001",
                    "whole_frame_cpu_readback": False,
                    "gpu_to_gpu_copy_only": True,
                    "dirty_rects_available": True,
                    "move_rects_available": True,
                },
            }
        if command == "stop":
            self.surface_tokens.clear()
            return {**base, "stopped": True}
        if command == "shutdown":
            self.closed = True
            self.surface_tokens.clear()
            return {**base, "shutdown": True}
        return {**base, "ok": False, "error_code": "NATIVE_CAPTURE_HOST_COMMAND_UNKNOWN", "error": command}

    def close(self) -> None:
        self.closed = True
        self.surface_tokens.clear()


def _deterministic_registry(transport: DeterministicNativeDxgiGpuHostTransport) -> CaptureProviderRegistry:
    def factory(perception: Any, *, transport: Any, **_kwargs: Any) -> NativeDxgiGpuSurfaceProvider:
        del perception
        profile = NativeDxgiGpuSurfaceProfile.from_settings(dict(transport.settings or {}))
        client = NativeDxgiGpuSurfaceHostClient(transport=deterministic_transport)
        return NativeDxgiGpuSurfaceProvider(profile=profile, client=client)

    deterministic_transport = transport
    return CaptureProviderRegistry.default(native_dxgi_gpu_provider_factory=factory)


def _run_deterministic(blueprint_path: str) -> dict[str, Any]:
    transport = DeterministicNativeDxgiGpuHostTransport()
    run = run_saved_blueprint_product(
        blueprint_path,
        services=RuntimeServiceBundle(capture_provider_registry=_deterministic_registry(transport)),
        execution_settings={"real_input": False, "dry_run": True},
        max_steps=200,
        run_timeout_ms=30000,
        skip_wait=True,
    )
    diagnostics = dict(run.service_diagnostics.get("capture_backend_product", {}) or {})
    perception = dict(diagnostics.get("perception", {}) or {})
    capture = dict(perception.get("capture", {}) or {})
    latest = dict(dict(capture.get("bus_stats", {}) or {}).get("latest_manifest", {}) or {})
    return {
        "run_ok": bool(run.result.ok),
        "run_error": str(run.result.error or ""),
        "diagnostics": diagnostics,
        "capture": capture,
        "latest": latest,
        "gpu": dict(latest.get("gpu_surface", {}) or {}),
        "provider": dict(diagnostics.get("provider", {}) or {}),
        "commands": list(transport.commands),
        "released": len(transport.released),
        "host_closed": transport.closed,
    }


def run_g4_foundation(*, self_test: bool = False) -> dict[str, Any]:
    full = _run_deterministic(G4_BLUEPRINT)
    partial = _run_deterministic(G4_PARTIAL_BLUEPRINT)
    latest = full["latest"]
    gpu = full["gpu"]
    provider = full["provider"]
    full_capture = full["capture"]
    partial_gpu = partial["gpu"]
    partial_region = tuple(int(v) for v in partial_gpu.get("capture_region", []))
    checks = {
        "two_saved_blueprints_passed": full["run_ok"] is True and partial["run_ok"] is True,
        "native_dxgi_provider_selected": dict(full["diagnostics"].get("binding", {}) or {}).get("provider_id") == NATIVE_DXGI_GPU_PROVIDER_ID,
        "gpu_only_frame_reached_framebus": latest.get("representation_kind") == "gpu_surface" and latest.get("has_cpu_payload") is False and latest.get("has_gpu_surface") is True and int(latest.get("byte_size", -1)) == 0,
        "screen_coordinate_origin_preserved": tuple(int(v) for v in gpu.get("capture_region", [])) == (-1920, 0, 1920, 1080),
        "partial_roi_projects_in_screen_space": partial_region == (-1680, 108, 960, 648),
        "generation_bound_opaque_surface": gpu.get("backend_id") == NATIVE_DXGI_GPU_PROVIDER_ID and int(gpu.get("backend_generation", 0)) == 1 and int(gpu.get("source_generation", 0)) == 1 and int(gpu.get("device_generation", 0)) == 1 and int(gpu.get("window_generation", -1)) == 1 and str(gpu.get("materialization_id", "")).startswith("run_"),
        "dirty_and_move_rect_metadata_present": int(provider.get("dirty_rect_count", -1)) == 3 and int(provider.get("move_rect_count", -1)) == 1 and int(provider.get("dirty_rect_bytes", -1)) == 48 and int(provider.get("move_rect_bytes", -1)) == 24,
        "whole_frame_cpu_readback_absent": provider.get("whole_frame_cpu_readback") is False and provider.get("cpu_payload_exported") is False and provider.get("gpu_to_gpu_copy_only") is True,
        "dxgi_summary_promoted": full_capture.get("dxgi_backend_enabled") is True and full_capture.get("wgc_backend_enabled") is False,
        "framelease_balanced": int(full_capture.get("active_lease_count", -1)) == 0 and int(full_capture.get("lease_acquire_count", 0)) == 1 and int(full_capture.get("lease_release_count", 0)) == 1,
        "host_and_surface_cleanup": full["host_closed"] is True and full["released"] >= 1 and "stop" in full["commands"] and "shutdown" in full["commands"],
        "no_observer_or_input_added": bool(dict(latest.get("metadata", {}) or {}).get("no_input") in {True, "True"}) and provider.get("gpu_color_observer_live") in {None, False},
    }
    return {
        "schema_version": G4_SCHEMA,
        "contract": G4_CONTRACT,
        "app_version": APP_VERSION,
        "ok": all(checks.values()),
        "primary_state_delta": (
            "A normal Saved Blueprint can select a display-output CaptureSource and the separate native DXGI "
            "Desktop Duplication host publishes a generation-bound GPU-only surface, screen-space origin and "
            "dirty/move-rect telemetry into the existing FrameBus/FrameLease/neutral SceneState path without "
            "whole-frame CPU readback, Runner fork, GPU Observer or input semantics."
        ),
        "checks": checks,
        "full_output_product": full,
        "partial_roi_product": partial,
        "capability_state": {
            "native_dxgi_output_duplication_provider_live": True,
            "dirty_rect_telemetry_live": True,
            "move_rect_telemetry_live": True,
            "whole_frame_cpu_readback_required": False,
            "gpu_observer_on_dxgi_live": False,
            "wgc_g3_path_retained": True,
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
    root.title(G4_TOY_TITLE)
    root.geometry("760x440+160+120")
    canvas = tk.Canvas(root, width=760, height=440, bg="#111827", highlightthickness=0)
    canvas.pack(fill="both", expand=True)
    canvas.create_text(380, 46, text="Automation Studio G4 — DXGI Output Duplication", fill="#f8fafc", font=("Segoe UI", 18, "bold"))
    canvas.create_text(380, 82, text="Display-output GPU surface / dirty rect / move rect / no input", fill="#94a3b8", font=("Segoe UI", 11))
    rect = canvas.create_rectangle(80, 150, 220, 290, fill="#f472b6", outline="#f8fafc", width=3)
    label = canvas.create_text(380, 370, text="Generating desktop updates...", fill="#86efac", font=("Consolas", 13))
    state = {"x": 80, "dx": 9, "tick": 0}

    def animate() -> None:
        state["x"] += state["dx"]
        if state["x"] >= 540 or state["x"] <= 80:
            state["dx"] *= -1
        canvas.coords(rect, state["x"], 150, state["x"] + 140, 290)
        state["tick"] += 1
        canvas.itemconfigure(label, text=f"Desktop update frame {state['tick']:05d}")
        root.after(16, animate)

    root.after(16, animate)
    root.mainloop()
    return 0


def _write_runtime_blueprint(output_dir: Path, output_index: int) -> Path:
    source = Path(G4_BLUEPRINT)
    payload = json.loads(source.read_text(encoding="utf-8"))
    for resource in payload.get("resources", []):
        if resource.get("resource_type") == "capture_transport":
            settings = dict(resource.get("value", {}).get("settings", {}) or {})
            settings["output_index"] = int(output_index)
            resource["value"]["settings"] = settings
    runtime_dir = output_dir / "runtime_saved_blueprint"
    runtime_dir.mkdir(parents=True, exist_ok=True)
    target = runtime_dir / "g4_native_dxgi_gpu_surface_runtime.blueprint_v2.json"
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return target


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


def run_real_windows_validation(*, output_dir: Path, spawn_toy: bool = True) -> dict[str, Any]:
    if not sys.platform.startswith("win"):
        return {"ok": False, "error": "real native DXGI GPU validation requires Windows"}
    host_path = Path("native/capture_host_dxgi_gpu/bin/Release/automation_capture_host_dxgi_gpu.exe")
    if not host_path.is_file():
        return {"ok": False, "error": f"native host missing: {host_path}; run scripts/build_native_dxgi_gpu_surface_host_keep_open.bat first"}
    toy: subprocess.Popen[str] | None = None
    try:
        service = WindowService()
        window = None
        if spawn_toy:
            toy = subprocess.Popen([sys.executable, "-m", "automation_studio.native_dxgi_gpu_surface_g4", "--toy-host"], text=True)
            deadline = time.monotonic() + 10.0
            while time.monotonic() < deadline:
                window = next((item for item in service.list_windows(include_noise=True) if G4_TOY_TITLE in item.title), None)
                if window is not None:
                    break
                time.sleep(0.1)
            if window is None:
                raise RuntimeError("G4 toy window did not become bindable")
        discovery_profile = NativeDxgiGpuSurfaceProfile()
        discovery = NativeDxgiGpuSurfaceHostClient.from_profile(discovery_profile)
        try:
            discovery.hello()
            output_index = _select_output_for_window(discovery, window) if window is not None else 0
            outputs = discovery.list_outputs()
        finally:
            discovery.close()
        runtime_blueprint = _write_runtime_blueprint(output_dir, output_index)
        run = run_saved_blueprint_product(
            runtime_blueprint,
            services=RuntimeServiceBundle(),
            execution_settings={"real_input": False, "dry_run": True},
            max_steps=200,
            run_timeout_ms=30000,
            skip_wait=True,
        )
        diagnostics = dict(run.service_diagnostics.get("capture_backend_product", {}) or {})
        perception = dict(diagnostics.get("perception", {}) or {})
        capture = dict(perception.get("capture", {}) or {})
        latest = dict(dict(capture.get("bus_stats", {}) or {}).get("latest_manifest", {}) or {})
        gpu = dict(latest.get("gpu_surface", {}) or {})
        provider = dict(diagnostics.get("provider", {}) or {})
        checks = {
            "run_ok": bool(run.result.ok),
            "provider_id": dict(diagnostics.get("binding", {}) or {}).get("provider_id") == NATIVE_DXGI_GPU_PROVIDER_ID,
            "gpu_surface": latest.get("representation_kind") == "gpu_surface" and latest.get("has_gpu_surface") is True,
            "zero_cpu_bytes": int(latest.get("byte_size", -1)) == 0 and latest.get("has_cpu_payload") is False,
            "screen_space": gpu.get("coordinate_space") == "screen" and len(gpu.get("capture_region", [])) == 4,
            "no_whole_frame_cpu_readback": provider.get("whole_frame_cpu_readback") is False,
            "dirty_move_telemetry": int(provider.get("dirty_rect_count", -1)) >= 0 and int(provider.get("move_rect_count", -1)) >= 0,
            "dxgi_summary": capture.get("dxgi_backend_enabled") is True and capture.get("wgc_backend_enabled") is False,
            "opaque_only": gpu.get("native_pointer_exposed") is False and gpu.get("python_owns_gpu_resource") is False,
            "lease_cleanup": int(capture.get("active_lease_count", -1)) == 0,
        }
        return {
            "schema_version": G4_SCHEMA,
            "contract": G4_CONTRACT,
            "app_version": APP_VERSION,
            "ok": all(checks.values()),
            "real_native_windows_execution_verified_here": True,
            "selected_output_index": output_index,
            "enumerated_outputs": outputs,
            "checks": checks,
            "run_error": str(run.result.error or ""),
            "diagnostics": diagnostics,
        }
    except Exception as exc:
        return {
            "schema_version": G4_SCHEMA,
            "contract": G4_CONTRACT,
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
    json_path = output_dir / G4_REPORT_JSON
    txt_path = output_dir / G4_REPORT_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    checks = dict(payload.get("checks", {}) or {})
    lines = [
        "Automation Studio G4 Native DXGI GPU Surface",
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
    parser.add_argument("--real-output", action="store_true")
    parser.add_argument("--toy-host", action="store_true")
    parser.add_argument("--no-spawn-toy", action="store_true")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--print", dest="print_report", action="store_true")
    parser.add_argument("--output-dir", default="runs/latest/g4_native_dxgi_gpu_surface")
    args = parser.parse_args(argv)
    if args.toy_host:
        return _toy_host()
    output_dir = Path(args.output_dir)
    payload = (
        run_real_windows_validation(output_dir=output_dir, spawn_toy=not args.no_spawn_toy)
        if args.real_output
        else run_g4_foundation(self_test=args.self_test)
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
