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
from automation_studio.native_wgc_gpu_surface import (
    NATIVE_WGC_GPU_CAPTURE_CONTRACT,
    NATIVE_WGC_GPU_HOST_PROTOCOL,
    NATIVE_WGC_GPU_PROVIDER_ID,
    NativeWgcGpuSurfaceHostClient,
    NativeWgcGpuSurfaceProfile,
    NativeWgcGpuSurfaceProvider,
)
from automation_studio.services.window_service import RectInfo, WindowInfo, WindowService

G2_SCHEMA = "g2_native_wgc_gpu_surface_host_report_v0_1"
G2_CONTRACT = "saved_blueprint_native_wgc_gpu_surface_no_cpu_readback_v0_1"
G2_BLUEPRINT = "examples/g2_native_wgc_gpu_surface_readonly.blueprint_v2.json"
G2_REPORT_JSON = "g2_native_wgc_gpu_surface_host_report.json"
G2_REPORT_TXT = "g2_native_wgc_gpu_surface_host_report.txt"
G2_TOY_TITLE = "Automation Studio G2 Native WGC GPU Surface Toy"


class DeterministicNativeWgcGpuHostTransport:
    """Protocol-faithful deterministic host used only by focused validation."""

    def __init__(self) -> None:
        self.session_id = "g2-deterministic-host-session"
        self.frame_id = 0
        self.released: list[str] = []
        self.surface_tokens: set[str] = set()
        self.closed = False
        self.commands: list[str] = []

    def request(self, payload: Mapping[str, Any], *, timeout_ms: float) -> dict[str, Any]:
        del timeout_ms
        command = str(payload.get("command", "") or "")
        request_id = str(payload.get("request_id", "") or "deterministic-request")
        self.commands.append(command)
        base = {
            "request_id": request_id,
            "ok": True,
            "protocol": NATIVE_WGC_GPU_HOST_PROTOCOL,
        }
        if self.closed and command not in {"shutdown"}:
            return {**base, "ok": False, "error_code": "NATIVE_CAPTURE_HOST_CLOSED", "error": "closed"}
        if command == "hello":
            return {
                **base,
                "capabilities": {
                    "wgc_window": True,
                    "gpu_surface": True,
                    "whole_frame_cpu_readback": False,
                    "opaque_surface_tokens": True,
                    "producer_accounting_status_only": True,
                    "gpu_to_gpu_copy_only": True,
                },
            }
        if command == "start_window":
            return {
                **base,
                "host_session_id": self.session_id,
                "backend_generation": 1,
                "device_generation": 1,
                "window_generation": 1,
                "adapter_luid": "00000000:0000a001",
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
                "width": 320,
                "height": 180,
                "pixel_format": "B8G8R8A8_UNORM",
                "coordinate_space": "window_client",
                "frame_age_ms": 2.0,
                "captured_at_monotonic": time.monotonic() - 0.002,
                "remaining_ttl_ms": 1498.0,
                "backend_generation": 1,
                "source_generation": 1,
                "device_generation": 1,
                "window_generation": 1,
                "adapter_luid": "00000000:0000a001",
                "cpu_payload_present": False,
                "whole_frame_cpu_readback": False,
                "gpu_to_gpu_copy_only": True,
                "frame_arrived_to_publish_ms": 0.7,
                "gpu_copy_submit_ms": 0.2,
            }
        if command == "release_surface":
            token = str(payload.get("surface_token", "") or "")
            released = token in self.surface_tokens
            if released:
                self.surface_tokens.remove(token)
                self.released.append(token)
            return {**base, "released": released, "reason": "released" if released else "surface_not_found"}
        if command == "status":
            return {
                **base,
                "session": {
                    "host_session_id": self.session_id,
                    "started": True,
                    "closed": False,
                    "latest_frame_id": self.frame_id,
                    "surface_count": len(self.surface_tokens),
                    "whole_frame_cpu_readback": False,
                    "gpu_to_gpu_copy_only": True,
                },
            }
        if command == "stop_session":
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


class DeterministicWindowService:
    def __init__(self, title: str = G2_TOY_TITLE) -> None:
        self.info = WindowInfo(
            hwnd=0xA001,
            title=title,
            rect=RectInfo(100, 100, 420, 280),
            client_rect=RectInfo(100, 100, 420, 280),
            class_name="AutomationStudioG2Toy",
            dpi=96,
            process_id=1234,
            process_executable="g2_toy.exe",
        )

    def list_windows(self, **_kwargs: Any) -> list[WindowInfo]:
        return [self.info]

    def window_info(self, hwnd: int) -> WindowInfo | None:
        return self.info if int(hwnd) == self.info.hwnd else None

    def is_window_minimized(self, hwnd: int) -> bool:
        return False


def _deterministic_registry(transport: DeterministicNativeWgcGpuHostTransport) -> CaptureProviderRegistry:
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


def _run_saved_product_with_deterministic_host() -> dict[str, Any]:
    transport = DeterministicNativeWgcGpuHostTransport()
    run = run_saved_blueprint_product(
        G2_BLUEPRINT,
        services=RuntimeServiceBundle(
            capture_window_service=DeterministicWindowService(),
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
    bus = dict(capture.get("bus_stats", {}) or {})
    latest = dict(bus.get("latest_manifest", {}) or {})
    gpu = dict(latest.get("gpu_surface", {}) or {})
    provider = dict(diagnostics.get("provider", {}) or {})
    return {
        "run_ok": bool(run.result.ok),
        "run_error": str(run.result.error or ""),
        "diagnostics": diagnostics,
        "latest_manifest": latest,
        "gpu_surface": gpu,
        "provider": provider,
        "commands": list(transport.commands),
        "released_surface_count": len(transport.released),
        "host_closed": transport.closed,
    }


def run_g2_foundation(*, self_test: bool = False) -> dict[str, Any]:
    product = _run_saved_product_with_deterministic_host()
    latest = product["latest_manifest"]
    gpu = product["gpu_surface"]
    provider = product["provider"]
    diagnostics = product["diagnostics"]
    perception = dict(diagnostics.get("perception", {}) or {})
    capture = dict(perception.get("capture", {}) or {})
    checks = {
        "saved_blueprint_canonical_product_path_passed": product["run_ok"] is True,
        "native_provider_selected_explicitly": (
            dict(diagnostics.get("binding", {}) or {}).get("provider_id") == NATIVE_WGC_GPU_PROVIDER_ID
        ),
        "gpu_only_frame_reached_framebus": (
            latest.get("representation_kind") == "gpu_surface"
            and latest.get("has_cpu_payload") is False
            and latest.get("has_gpu_surface") is True
            and int(latest.get("byte_size", -1)) == 0
        ),
        "opaque_surface_generation_bound": (
            gpu.get("backend_id") == NATIVE_WGC_GPU_PROVIDER_ID
            and int(gpu.get("backend_generation", 0)) == 1
            and int(gpu.get("source_generation", 0)) == 1
            and int(gpu.get("device_generation", 0)) == 1
            and int(gpu.get("window_generation", 0)) == 1
            and str(gpu.get("materialization_id", "")).startswith("run_")
        ),
        "whole_frame_cpu_readback_absent": (
            provider.get("whole_frame_cpu_readback") is False
            and provider.get("cpu_payload_exported") is False
            and provider.get("gpu_to_gpu_copy_only") is True
        ),
        "python_owns_no_native_gpu_resource": (
            gpu.get("python_owns_gpu_resource") is False
            and gpu.get("native_pointer_exposed") is False
            and gpu.get("opaque_token_only") is True
        ),
        "framelease_balanced_after_scene": (
            int(capture.get("active_lease_count", -1)) == 0
            and int(capture.get("lease_acquire_count", 0)) == 1
            and int(capture.get("lease_release_count", 0)) == 1
        ),
        "host_lifecycle_closed": product["host_closed"] is True,
        "surface_release_or_terminal_stop_observed": (
            product["released_surface_count"] >= 1
            and "stop_session" in product["commands"]
            and "shutdown" in product["commands"]
        ),
        "no_gpu_observer_or_input_added": (
            not dict(latest.get("metadata", {}) or {}).get("gpu_observer_live")
            and bool(dict(latest.get("metadata", {}) or {}).get("no_input") in {True, "True"})
        ),
    }
    payload = {
        "schema_version": G2_SCHEMA,
        "contract": G2_CONTRACT,
        "app_version": APP_VERSION,
        "ok": all(checks.values()),
        "primary_state_delta": (
            "A normal Saved Blueprint explicitly selects a Native WGC host that publishes a generation-bound "
            "opaque GPU-only surface into the existing FrameBus/FrameLease/neutral SceneState path without "
            "whole-frame CPU readback, GPU Observer, Runner fork or input semantics."
        ),
        "checks": checks,
        "product": product,
        "capability_state": {
            "native_wgc_gpu_surface_provider_live_in_product_contract": True,
            "native_host_process_protocol_implemented": True,
            "whole_frame_cpu_readback_required": False,
            "cpu_frame_compatibility_path_retained": True,
            "gpu_observer_live": False,
            "dxgi_backend_live": False,
            "runner_hotpath_changed": False,
            "runtime_plan_family_changed": False,
            "input_semantics_changed": False,
            "real_native_windows_execution_verified_here": False,
        },
        "self_test": bool(self_test),
    }
    return payload


def _toy_host() -> int:
    import tkinter as tk

    root = tk.Tk()
    root.title(G2_TOY_TITLE)
    root.geometry("720x420+180+140")
    canvas = tk.Canvas(root, width=720, height=420, bg="#111827", highlightthickness=0)
    canvas.pack(fill="both", expand=True)
    canvas.create_text(360, 46, text="Automation Studio G2 — Native WGC GPU Surface", fill="#f8fafc", font=("Segoe UI", 18, "bold"))
    canvas.create_text(360, 82, text="GPU-only frame lease / no whole-frame CPU readback / no input", fill="#94a3b8", font=("Segoe UI", 11))
    rect = canvas.create_rectangle(80, 150, 200, 270, fill="#22d3ee", outline="#f8fafc", width=3)
    label = canvas.create_text(360, 350, text="Waiting for Native Capture Host...", fill="#86efac", font=("Consolas", 13))
    state = {"x": 80, "dx": 7, "tick": 0}

    def animate() -> None:
        state["x"] += state["dx"]
        if state["x"] >= 520 or state["x"] <= 80:
            state["dx"] *= -1
        canvas.coords(rect, state["x"], 150, state["x"] + 120, 270)
        state["tick"] += 1
        canvas.itemconfigure(label, text=f"Live GPU surface source — frame animation {state['tick']:05d}")
        root.after(16, animate)

    root.after(16, animate)
    root.mainloop()
    return 0


def run_real_windows_validation(*, spawn_toy: bool = True) -> dict[str, Any]:
    if not sys.platform.startswith("win"):
        return {"ok": False, "error": "real native WGC GPU validation requires Windows"}
    host_path = Path("native/capture_host_wgc_gpu/bin/Release/automation_capture_host_wgc_gpu.exe")
    if not host_path.is_file():
        return {"ok": False, "error": f"native host missing: {host_path}; run scripts/build_native_wgc_gpu_surface_host_keep_open.bat first"}
    toy: subprocess.Popen[str] | None = None
    try:
        if spawn_toy:
            toy = subprocess.Popen(
                [sys.executable, "-m", "automation_studio.native_wgc_gpu_surface_g2", "--toy-host"],
                text=True,
            )
            service = WindowService()
            deadline = time.monotonic() + 10.0
            while time.monotonic() < deadline:
                if any(G2_TOY_TITLE in item.title for item in service.list_windows(include_noise=True)):
                    break
                time.sleep(0.1)
            else:
                raise RuntimeError("G2 toy window did not become bindable")
        run = run_saved_blueprint_product(
            G2_BLUEPRINT,
            services=RuntimeServiceBundle(),
            execution_settings={"real_input": False, "dry_run": True},
            max_steps=200,
            run_timeout_ms=30000,
            skip_wait=True,
        )
        diagnostics = dict(run.service_diagnostics.get("capture_backend_product", {}) or {})
        latest = dict(
            dict(dict(diagnostics.get("perception", {}) or {}).get("capture", {}) or {})
            .get("bus_stats", {})
            .get("latest_manifest", {})
            or {}
        )
        gpu = dict(latest.get("gpu_surface", {}) or {})
        provider = dict(diagnostics.get("provider", {}) or {})
        checks = {
            "run_ok": bool(run.result.ok),
            "provider_id": dict(diagnostics.get("binding", {}) or {}).get("provider_id") == NATIVE_WGC_GPU_PROVIDER_ID,
            "gpu_surface": latest.get("representation_kind") == "gpu_surface" and latest.get("has_gpu_surface") is True,
            "zero_cpu_bytes": int(latest.get("byte_size", -1)) == 0 and latest.get("has_cpu_payload") is False,
            "no_whole_frame_cpu_readback": provider.get("whole_frame_cpu_readback") is False,
            "opaque_only": gpu.get("native_pointer_exposed") is False and gpu.get("python_owns_gpu_resource") is False,
            "lease_cleanup": int(dict(diagnostics.get("perception", {}) or {}).get("active_lease_count", -1)) == 0,
        }
        return {
            "schema_version": G2_SCHEMA,
            "contract": G2_CONTRACT,
            "app_version": APP_VERSION,
            "ok": all(checks.values()),
            "real_native_windows_execution_verified_here": True,
            "checks": checks,
            "run_error": str(run.result.error or ""),
            "diagnostics": diagnostics,
        }
    except Exception as exc:
        return {
            "schema_version": G2_SCHEMA,
            "contract": G2_CONTRACT,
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
    json_path = output_dir / G2_REPORT_JSON
    txt_path = output_dir / G2_REPORT_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    checks = dict(payload.get("checks", {}) or {})
    lines = [
        "Automation Studio G2 Native WGC GPU Surface Host",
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
    parser.add_argument("--output-dir", default="runs/latest/g2_native_wgc_gpu_surface_host")
    args = parser.parse_args(argv)
    if args.toy_host:
        return _toy_host()
    payload = (
        run_real_windows_validation(spawn_toy=not args.no_spawn_toy)
        if args.real_window
        else run_g2_foundation(self_test=args.self_test)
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
