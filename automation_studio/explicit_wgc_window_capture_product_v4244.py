from __future__ import annotations

import ast
import json
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from automation_studio.blueprint_runtime_product import (
    RuntimeServiceBundle,
    compile_saved_blueprint_product,
    run_saved_blueprint_product,
)
from automation_studio.blueprint_v2.serializer import load_blueprint_v2
from automation_studio.blueprint_v2.validator import validate_blueprint_v2
from automation_studio.capture_backend_product import (
    CAPTURE_BACKEND_PRODUCT_CONTRACT,
    ExplicitCaptureBackendBinding,
)
from automation_studio.current_product_readonly_profiler_product_v4241 import run_v4241_readonly_profiler_toy_host
from automation_studio.declarative_multi_source_fusion_product_v4238 import MultiSourceFusionWorld
from automation_studio.mss_window_capture import MSS_PROVIDER_ID
from automation_studio.nodes.builtin import default_registry
from automation_studio.services.window_service import RectInfo, WindowInfo
from automation_studio.wgc_window_capture import WGC_PROVIDER_ID

V4244_SCHEMA = "v4244_explicit_wgc_window_capture_product_promotion_report_v0_1"
V4244_CONTRACT = "saved_blueprint_explicit_wgc_window_capture_product_promotion_v0_1"
V4244_PRIMARY_STATE_DELTA = (
    "a_normal_saved_blueprint_durably_and_explicitly_binds_the_existing_wgc_window_provider_"
    "through_the_standard_compiler_and_unique_runner_while_mss_remains_supported_and_no_backend_"
    "is_automatically_selected_or_used_as_fallback"
)
V4244_SAFETY_DOMAIN = "explicit_wgc_window_capture_product_promotion"
V4244_WGC_PROJECT = "examples/reactive_explicit_wgc_window_capture_product_v4244.blueprint_v2.json"
V4244_MSS_PROJECT = "examples/reactive_explicit_mss_window_capture_product_v4244.blueprint_v2.json"
V4244_TOY_WINDOW_TITLE = "Automation Studio V4.244 — Explicit WGC Product Toy"
V4244_REPORT_JSON = "v4244_explicit_wgc_window_capture_product_promotion_report.json"
V4244_REPORT_TXT = "v4244_explicit_wgc_window_capture_product_promotion_report.txt"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class _FakeWindowService:
    def __init__(self, title: str, *, width: int, height: int) -> None:
        self.info = WindowInfo(
            hwnd=4244,
            title=title,
            rect=RectInfo(100, 100, 100 + width, 100 + height),
            client_rect=RectInfo(100, 100, 100 + width, 100 + height),
            class_name="AutomationStudioToy",
        )

    def list_windows(self, *, include_noise: bool = False) -> list[WindowInfo]:
        del include_noise
        return [self.info]

    def window_info(self, hwnd: int) -> WindowInfo | None:
        return self.info if int(hwnd) == int(self.info.hwnd) else None


class _FakeWgcFrame:
    def __init__(self, rgb: bytes, width: int, height: int) -> None:
        self.rgb = bytes(rgb)
        self.width = int(width)
        self.height = int(height)

        self.timespan = int(time.perf_counter() * 10_000_000)

    def convert_to_bgr(self) -> Any:
        try:
            import numpy as np

            rgb = np.frombuffer(self.rgb, dtype=np.uint8).reshape(self.height, self.width, 3)
            return SimpleNamespace(frame_buffer=rgb[:, :, ::-1].copy())
        except Exception:
            bgr = bytearray(len(self.rgb))
            for index in range(0, len(self.rgb), 3):
                bgr[index] = self.rgb[index + 2]
                bgr[index + 1] = self.rgb[index + 1]
                bgr[index + 2] = self.rgb[index]
            array = SimpleNamespace(shape=(self.height, self.width, 3), tobytes=lambda: bytes(bgr))
            return SimpleNamespace(frame_buffer=array)


class _FakeCaptureControl:
    def __init__(self) -> None:
        self.finished = False
        self.wait_count = 0

    def stop(self) -> None:
        self.finished = True

    def is_finished(self) -> bool:
        return self.finished

    def wait(self) -> None:
        if not self.finished:
            raise RuntimeError("capture control wait before stop")
        self.wait_count += 1


class _FakeWindowsCaptureModule:
    def __init__(self, rgb: bytes, width: int, height: int) -> None:
        self.rgb = bytes(rgb)
        self.width = int(width)
        self.height = int(height)
        outer = self

        class WindowsCapture:
            def __init__(self, **kwargs: Any) -> None:
                self.kwargs = dict(kwargs)
                self.handlers: dict[str, Any] = {}

            def event(self, function: Any) -> Any:
                self.handlers[function.__name__] = function
                return function

            def start_free_threaded(self) -> _FakeCaptureControl:
                control = _FakeCaptureControl()

                def emit() -> None:
                    callback_control = SimpleNamespace(stop=lambda: None)
                    while not control.finished:
                        self.handlers["on_frame_arrived"](
                            _FakeWgcFrame(outer.rgb, outer.width, outer.height), callback_control
                        )
                        time.sleep(0.001)

                threading.Thread(target=emit, daemon=True).start()
                return control

        self.WindowsCapture = WindowsCapture


class _FakeMssProvider:
    provider_id = "screen_mss_headless"

    def __init__(self, rgb: bytes, width: int, height: int) -> None:
        self.rgb = bytes(rgb)
        self.width = int(width)
        self.height = int(height)

    def capture_frame(self, *, region: Any = None, frame_id: int = 0) -> Any:
        del region
        frame = SimpleNamespace(
            width=self.width,
            height=self.height,
            pixel_format="RGB",
            data=self.rgb,
            bytes_per_line=self.width * 3,
            frame_id=int(frame_id),
            timestamp=_utc_now(),
            provider_id=self.provider_id,
            metadata={},
        )
        return SimpleNamespace(ok=True, captured=True, frame=frame, error="")

    def is_available(self) -> bool:
        return True


def _fake_environment() -> tuple[_FakeWindowService, _FakeWindowsCaptureModule, _FakeMssProvider]:
    frame = MultiSourceFusionWorld(coverage_ratio=0.80).capture_frame(frame_id=1)
    return (
        _FakeWindowService(V4244_TOY_WINDOW_TITLE, width=frame.width, height=frame.height),
        _FakeWindowsCaptureModule(frame.data, frame.width, frame.height),
        _FakeMssProvider(frame.data, frame.width, frame.height),
    )


def _run_product(project_path: str, *, services: RuntimeServiceBundle, skip_wait: bool) -> Any:
    return run_saved_blueprint_product(
        project_path,
        services=services,
        execution_settings={"real_input": False, "dry_run": True},
        max_steps=5000,
        run_timeout_ms=120000,
        skip_wait=skip_wait,
    )


def _capture_diag(run: Any) -> dict[str, Any]:
    return dict(run.service_diagnostics.get("capture_backend_product", {}) or {})


def _compile_case() -> dict[str, Any]:
    blueprint = load_blueprint_v2(V4244_WGC_PROJECT)
    validation = validate_blueprint_v2(blueprint, default_registry())
    compiled = compile_saved_blueprint_product(V4244_WGC_PROJECT)
    node = compiled.plan.node_map()["scene_source"]
    profile = dict(node.params.get("perception_profile", {}) or {})
    binding = ExplicitCaptureBackendBinding.from_profile(profile)
    checks = {
        "blueprint_valid": validation.ok,
        "standard_compiler": compiled.plan.meta.get("compiler") == "blueprint_v2_to_runtime_plan",
        "runtime_plan_not_handbuilt": compiled.plan.meta.get("runtime_plan_handbuilt") is False,
        "normal_scene_source_transports_binding": bool(profile.get("capture_backend")),
        "explicit_wgc": binding.provider_id == WGC_PROVIDER_ID,
        "window_binding_durable": binding.window_title == V4244_TOY_WINDOW_TITLE,
        "fallback_false": binding.allow_fallback is False,
        "real_capture_explicit": binding.allow_real_capture is True,
    }
    return {"name": "normal_saved_blueprint_compiles_durable_explicit_wgc_product_binding", "ok": all(checks.values()), "checks": checks}


def _wgc_product_case(*, real: bool = False) -> dict[str, Any]:
    if real:
        services = RuntimeServiceBundle()
    else:
        window_service, wgc_module, _mss = _fake_environment()
        services = RuntimeServiceBundle(
            capture_window_service=window_service,
            windows_capture_module=wgc_module,
        )
    run = _run_product(V4244_WGC_PROJECT, services=services, skip_wait=not real)
    diag = _capture_diag(run)
    provider = dict(diag.get("provider", {}) or {})
    perception = dict(diag.get("perception", {}) or {})
    scene = dict(perception.get("last_scene_state", {}) or {})
    checks = {
        "product_ok": run.result.ok,
        "automatic_materialization": bool(diag),
        "existing_wgc_provider": provider.get("provider_id") == WGC_PROVIDER_ID,
        "twelve_cycles": int(perception.get("cycle_count", 0) or 0) == 12,
        "current_perception_stack": bool(scene.get("fresh")) and len(list(scene.get("entities", []) or [])) >= 2,
        "demand_driven_efficiency": float(provider.get("conversion_to_return_ratio", 99.0) or 99.0) <= 1.25,
        "max_pending_one": int(provider.get("max_pending_request_count", 99) or 99) <= 1,
        "bounded_close": all(provider.get(key) is expected for key, expected in {
            "close_completed": True,
            "control_stop_requested": True,
            "control_is_finished": True,
            "control_wait_completed": True,
            "capture_thread_joined": True,
            "capture_thread_alive_after_close": False,
            "quiescent": True,
        }.items()),
        "no_post_close_callback": int(provider.get("post_close_callback_count", 0) or 0) == 0,
        "framelease_zero": int(perception.get("active_lease_count", 0) or 0) == 0,
        "no_fallback": provider.get("fallback_used") is False,
        "real_input_false": provider.get("real_input") is False,
    }
    return {"name": "normal_product_entry_materializes_existing_wgc_provider_and_closes_cleanly", "ok": all(checks.values()), "checks": checks, "provider": provider, "scene": scene}


def _mss_compatibility_case() -> dict[str, Any]:
    window_service, _wgc_module, mss_provider = _fake_environment()
    run = _run_product(
        V4244_MSS_PROJECT,
        services=RuntimeServiceBundle(
            capture_window_service=window_service,
            mss_capture_provider=mss_provider,
        ),
        skip_wait=True,
    )
    diag = _capture_diag(run)
    provider = dict(diag.get("provider", {}) or {})
    perception = dict(diag.get("perception", {}) or {})
    checks = {
        "product_ok": run.result.ok,
        "mss_still_supported": provider.get("provider_id") == MSS_PROVIDER_ID,
        "twelve_cycles": int(perception.get("cycle_count", 0) or 0) == 12,
        "raw_pixels": provider.get("raw_pixels_only") is True,
        "fallback_false": provider.get("fallback_used") is False,
        "closed": provider.get("closed") is True,
        "framelease_zero": int(perception.get("active_lease_count", 0) or 0) == 0,
    }
    return {"name": "mss_window_client_remains_supported_through_the_same_normal_product_boundary", "ok": all(checks.values()), "checks": checks, "provider": provider}


def _fail_closed_case() -> dict[str, Any]:
    failures: dict[str, str] = {}
    base = {
        "provider_id": WGC_PROVIDER_ID,
        "enabled": True,
        "allow_real_capture": True,
        "allow_fallback": False,
        "coordinate_space": "toy_window_content",
        "window_binding": {"title": V4244_TOY_WINDOW_TITLE},
    }
    for name, changes in {
        "fallback_requested": {"allow_fallback": True},
        "automatic_provider": {"provider_id": "automatic"},
        "missing_window_binding": {"window_binding": {}},
        "capture_not_authorized": {"allow_real_capture": False},
    }.items():
        payload = dict(base)
        payload.update(changes)
        try:
            ExplicitCaptureBackendBinding.from_profile({"coordinate_space": "toy_window_content", "capture_backend": payload})
        except Exception as exc:
            failures[name] = f"{type(exc).__name__}: {exc}"
    checks = {
        "all_invalid_bindings_rejected": len(failures) == 4,
        "no_fallback_manager": not any("fallback manager" in item.lower() for item in failures.values()),
        "structured_errors": all(":" in item for item in failures.values()),
    }
    return {"name": "invalid_unknown_automatic_or_fallback_capture_bindings_fail_closed", "ok": all(checks.values()), "checks": checks, "failures": failures}


def _restart_and_architecture_case() -> dict[str, Any]:
    first = _wgc_product_case(real=False)
    second = _wgc_product_case(real=False)
    files = [Path("automation_studio/capture_backend_product.py"), Path("automation_studio/blueprint_runtime_product.py")]
    trees = [ast.parse(path.read_text(encoding="utf-8"), filename=str(path)) for path in files]
    class_names = {node.name for tree in trees for node in ast.walk(tree) if isinstance(node, ast.ClassDef)}
    imports = {alias.name for tree in trees for node in ast.walk(tree) if isinstance(node, (ast.Import, ast.ImportFrom)) for alias in node.names}
    forbidden = {"RuntimeSession", "WgcRunner", "MssOrWgcAutoSelector", "FallbackCaptureManager", "ProfilerSession", "TelemetryBus"}
    checks = {
        "first_session_clean": first.get("ok") is True,
        "second_session_clean": second.get("ok") is True,
        "no_second_runtime_or_selector": class_names.isdisjoint(forbidden),
        "no_qt_dependency": not any("ui_qt" in name for name in imports),
        "no_input_dependency": not any("InputService" in name or "pyautogui" in name for name in imports),
        "product_contract_generic": CAPTURE_BACKEND_PRODUCT_CONTRACT == "explicit_capture_backend_product_binding_v0_1",
    }
    return {"name": "same_process_wgc_restart_is_clean_and_product_boundary_has_no_second_runtime_selector_or_input", "ok": all(checks.values()), "checks": checks}


def _build_report(scenarios: list[dict[str, Any]], *, real_capture_attempted: bool, real_capture: bool) -> dict[str, Any]:
    passed = sum(item.get("ok") is True for item in scenarios)
    ok = passed == len(scenarios)
    wgc_provider = dict(next((item.get("provider", {}) for item in scenarios if item.get("name", "").startswith("normal_product_entry")), {}) or {})
    return {
        "schema": V4244_SCHEMA,
        "contract": V4244_CONTRACT,
        "generated_at_utc": _utc_now(),
        "ok": ok,
        "primary_state_delta": V4244_PRIMARY_STATE_DELTA,
        "safety_domain": V4244_SAFETY_DOMAIN,
        "focused_version_budget_used": "1/1",
        "scenario_count": len(scenarios),
        "passed_scenario_count": passed,
        "scenarios": scenarios,
        "provider_summary": wgc_provider,
        "saved_blueprint_v2": True,
        "standard_compiler": True,
        "unique_runner": True,
        "durable_capture_backend_contract": True,
        "wgc_product_supported": True,
        "mss_product_supported": True,
        "backend_auto_select": False,
        "fallback": False,
        "dxgi": False,
        "model_inference": False,
        "gpu_preprocess": False,
        "real_input": False,
        "qt_execution_route": False,
        "qt_backend_selector_implementation": False,
        "runtime_session": False,
        "second_runner": False,
        "profiler_session": False,
        "telemetry_bus": False,
        "new_capture_bus": False,
        "provider_business_orchestration": False,
        "real_capture_attempted": bool(real_capture_attempted),
        "real_capture": bool(real_capture),
        "section_closure": True,
        "full_regression_required": True,
        "terminal_reason": "v4244_explicit_wgc_window_capture_product_promotion_passed" if ok else "v4244_explicit_wgc_window_capture_product_promotion_failed",
        "next_allowed_step": "after user focused PASS and full local regression PASS, enter approved_model_resource_registry_and_observer_profile_binding",
        "forbidden_continuations": ["V4.244 readiness", "V4.244 promotion review", "V4.244 closure review", "automatic capture backend selection", "capture fallback manager"],
    }


def run_v4244_deterministic_focused_matrix() -> dict[str, Any]:
    scenarios = [_compile_case(), _wgc_product_case(), _mss_compatibility_case(), _fail_closed_case(), _restart_and_architecture_case()]
    return _build_report(scenarios, real_capture_attempted=False, real_capture=False)


def run_v4244_explicit_wgc_window_capture_product_promotion(*, require_real_toy: bool = False, spawn_host: bool = True) -> dict[str, Any]:
    deterministic = run_v4244_deterministic_focused_matrix()
    if not require_real_toy:
        return deterministic
    if not sys.platform.startswith("win"):
        payload = dict(deterministic)
        payload.update({"ok": False, "real_capture_attempted": False, "real_capture": False, "terminal_reason": "v4244_real_wgc_capture_requires_windows"})
        return payload
    host: subprocess.Popen[Any] | None = None
    try:
        if spawn_host:
            host = subprocess.Popen(
                [sys.executable, str(Path(__file__).resolve().parents[1] / "main.py"), "v4244-wgc-product-toy-host", "--title", V4244_TOY_WINDOW_TITLE],
                cwd=str(Path(__file__).resolve().parents[1]),
            )
        from automation_studio.semantic_real_toy_moveto_v4209 import wait_for_toy_window

        wait_for_toy_window(V4244_TOY_WINDOW_TITLE, timeout_seconds=10.0)
        time.sleep(0.35)
        real_case = _wgc_product_case(real=True)
        scenarios = [dict(item) for item in deterministic.get("scenarios", [])]
        scenarios[1] = real_case
        provider = dict(real_case.get("provider", {}) or {})
        return _build_report(scenarios, real_capture_attempted=True, real_capture=provider.get("real_capture") is True)
    except Exception as exc:
        payload = dict(deterministic)
        payload.update({"ok": False, "real_capture_attempted": True, "real_capture": False, "wgc_error": f"{type(exc).__name__}: {exc}", "terminal_reason": "v4244_explicit_wgc_window_capture_product_promotion_failed"})
        return payload
    finally:
        if host is not None:
            try:
                host.terminate(); host.wait(timeout=3.0)
            except Exception:
                try: host.kill()
                except Exception: pass


def validate_v4244_report(payload: dict[str, Any], *, require_real_capture: bool) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema") != V4244_SCHEMA: errors.append("schema_mismatch")
    if payload.get("contract") != V4244_CONTRACT: errors.append("contract_mismatch")
    if payload.get("ok") is not True: errors.append("report_not_ok")
    if payload.get("scenario_count") != 5 or payload.get("passed_scenario_count") != 5: errors.append("scenario_count_mismatch")
    for key in ("saved_blueprint_v2", "standard_compiler", "unique_runner", "durable_capture_backend_contract", "wgc_product_supported", "mss_product_supported", "section_closure", "full_regression_required"):
        if payload.get(key) is not True: errors.append(f"{key}_required")
    for key in ("backend_auto_select", "fallback", "dxgi", "model_inference", "gpu_preprocess", "real_input", "qt_execution_route", "qt_backend_selector_implementation", "runtime_session", "second_runner", "profiler_session", "telemetry_bus", "new_capture_bus", "provider_business_orchestration"):
        if payload.get(key) is not False: errors.append(f"{key}_must_be_false")
    if require_real_capture and (payload.get("real_capture_attempted") is not True or payload.get("real_capture") is not True): errors.append("real_wgc_capture_required")
    return not errors, errors


def render_v4244_report(payload: dict[str, Any]) -> str:
    provider = dict(payload.get("provider_summary", {}) or {})
    lines = [
        "Automation Studio V4.244 Explicit WGC Window Capture Product Promotion",
        "=" * 88,
        f"Schema: {payload.get('schema')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"Primary State Delta: {payload.get('primary_state_delta')}",
        f"Safety domain / budget: {payload.get('safety_domain')} / {payload.get('focused_version_budget_used')}",
        f"Scenarios: {payload.get('passed_scenario_count')}/{payload.get('scenario_count')}",
        f"Saved Blueprint → standard compiler → unique Runner: {payload.get('saved_blueprint_v2')} / {payload.get('standard_compiler')} / {payload.get('unique_runner')}",
        f"WGC supported / MSS retained / durable product contract: {payload.get('wgc_product_supported')} / {payload.get('mss_product_supported')} / {payload.get('durable_capture_backend_contract')}",
        f"Auto-select / fallback / real input: {payload.get('backend_auto_select')} / {payload.get('fallback')} / {payload.get('real_input')}",
        f"Real capture / conversions-returned / max pending: {payload.get('real_capture')} / {provider.get('converted_count', 0)}-{provider.get('returned_count', 0)} / {provider.get('max_pending_request_count', 0)}",
        f"Close completed / quiescent / FrameLease zero: {provider.get('close_completed')} / {provider.get('quiescent')} / {dict(next((item.get('checks', {}) for item in payload.get('scenarios', []) if item.get('name', '').startswith('normal_product_entry')), {})).get('framelease_zero')}",
        f"Section closure / full regression required: {payload.get('section_closure')} / {payload.get('full_regression_required')}",
        f"Terminal reason: {payload.get('terminal_reason')}",
        f"Next allowed step: {payload.get('next_allowed_step')}",
    ]
    for scenario in list(payload.get("scenarios", []) or []):
        lines.append(f"  - {scenario.get('name')}: {'PASS' if scenario.get('ok') else 'FAIL'}")
        if scenario.get("ok") is not True:
            lines.append("    failed: " + ", ".join(str(k) for k, v in dict(scenario.get("checks", {}) or {}).items() if v is not True))
    if payload.get("wgc_error"): lines.append(f"WGC error: {payload.get('wgc_error')}")
    return "\n".join(lines) + "\n"


def write_v4244_report(payload: dict[str, Any], output_dir: str | Path) -> tuple[Path, Path]:
    directory = Path(output_dir); directory.mkdir(parents=True, exist_ok=True)
    json_path = directory / V4244_REPORT_JSON; text_path = directory / V4244_REPORT_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    text_path.write_text(render_v4244_report(payload), encoding="utf-8")
    return json_path, text_path


def run_v4244_wgc_product_toy_host(*, title: str = V4244_TOY_WINDOW_TITLE) -> int:
    return run_v4241_readonly_profiler_toy_host(title=title)


__all__ = [
    "V4244_CONTRACT", "V4244_PRIMARY_STATE_DELTA", "V4244_SAFETY_DOMAIN", "V4244_SCHEMA",
    "V4244_TOY_WINDOW_TITLE", "V4244_WGC_PROJECT", "V4244_MSS_PROJECT",
    "render_v4244_report", "run_v4244_deterministic_focused_matrix",
    "run_v4244_explicit_wgc_window_capture_product_promotion", "run_v4244_wgc_product_toy_host",
    "validate_v4244_report", "write_v4244_report",
]
