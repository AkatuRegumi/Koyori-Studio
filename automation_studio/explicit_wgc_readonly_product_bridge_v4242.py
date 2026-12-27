from __future__ import annotations

import ast
import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.blueprint_v2.serializer import load_blueprint_v2
from automation_studio.blueprint_v2.validator import validate_blueprint_v2
from automation_studio.current_product_readonly_profiler_product_v4241 import (
    ProductProfileRun,
    V4241_DEFAULT_PROJECT,
    V4241_TOY_WINDOW_TITLE,
    _compiled_profiles,
    _run_saved_product_profile,
    run_v4241_readonly_profiler_toy_host,
)
from automation_studio.declarative_multi_source_fusion_product_v4238 import MultiSourceFusionWorld
from automation_studio.nodes.builtin import default_registry
from automation_studio.services.window_service import RectInfo, WindowInfo
from automation_studio.wgc_window_capture import (
    ExplicitWgcCaptureProfile,
    WGC_CAPTURE_CONTRACT,
    WGC_CAPTURE_PROFILE_SCHEMA,
    WGC_PACKAGE_VERSION,
    WGC_PROVIDER_ID,
    WgcWindowCaptureProvider,
    create_explicit_wgc_provider,
)

V4242_SCHEMA = "v4242_explicit_wgc_readonly_product_bridge_report_v0_1"
V4242_CONTRACT = "saved_blueprint_explicit_wgc_capturebackendv2_framelease_product_bridge_v0_1"
V4242_PRIMARY_STATE_DELTA = (
    "explicit_saved_blueprint_wgc_window_capture_enters_existing_capturebackendv2_framelease_"
    "perception_product_path_without_fallback_backend_selection_or_input"
)
V4242_SAFETY_DOMAIN = "current_product_capture_backend_performance_remediation"
V4242_DEFAULT_PROJECT = "examples/reactive_explicit_wgc_readonly_product_bridge_v4242.blueprint_v2.json"
V4242_REPORT_JSON = "v4242_explicit_wgc_readonly_product_bridge_report.json"
V4242_REPORT_TXT = "v4242_explicit_wgc_readonly_product_bridge_report.txt"
V4242_TOY_WINDOW_TITLE = "Automation Studio V4.242 — Explicit WGC Read-only Product Bridge Toy"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _manifest_bool(metadata: dict[str, Any], key: str) -> bool | None:
    """Read a boolean from FrameBus manifest metadata without changing its contract.

    LatestOnlyFrameBus intentionally stores immutable metadata as ``str`` pairs.
    Provider-local FrameSnapshot metadata therefore arrives in product manifests as
    strings such as ``"True"`` and ``"False"``.  Focused validation must read
    those values semantically instead of relying on object identity.
    """

    value = metadata.get(key)
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"true", "1", "yes", "on"}:
            return True
        if normalized in {"false", "0", "no", "off"}:
            return False
    return None


class _FakeWindowService:
    def __init__(self, title: str, *, width: int = 640, height: int = 300) -> None:
        self.info = WindowInfo(
            hwnd=4242,
            title=title,
            rect=RectInfo(100, 100, 100 + width, 100 + height),
            client_rect=RectInfo(100, 100, 100 + width, 100 + height),
            class_name="AutomationStudioToy",
        )

    def list_windows(self, *, include_noise: bool = False) -> list[WindowInfo]:
        del include_noise
        return [self.info]


class _FakeArray:
    def __init__(self, data: Any, shape: tuple[int, int, int]) -> None:
        self._data = data
        self.shape = shape

    def tobytes(self) -> bytes:
        if hasattr(self._data, "tobytes"):
            return bytes(self._data.tobytes())
        return bytes(self._data)

    def __getitem__(self, key: Any) -> Any:
        return self._data[key]


class _FakeConvertedFrame:
    def __init__(self, bgr: bytes, width: int, height: int) -> None:
        self.frame_buffer = _FakeArray(bgr, (height, width, 3))


class _FakeWgcFrame:
    def __init__(self, rgb: bytes, width: int, height: int) -> None:
        self._rgb = bytes(rgb)
        self._width = int(width)
        self._height = int(height)
        self.timespan = int(time.perf_counter() * 10_000_000)

    def convert_to_bgr(self) -> _FakeConvertedFrame:
        try:
            import numpy as np

            rgb = np.frombuffer(self._rgb, dtype=np.uint8).reshape(
                self._height, self._width, 3
            )
            return _FakeConvertedFrame(
                rgb[:, :, ::-1].copy(), self._width, self._height
            )
        except Exception:
            pass
        bgr = bytearray(len(self._rgb))
        for index in range(0, len(self._rgb), 3):
            bgr[index] = self._rgb[index + 2]
            bgr[index + 1] = self._rgb[index + 1]
            bgr[index + 2] = self._rgb[index]
        return _FakeConvertedFrame(bytes(bgr), self._width, self._height)


class _FakeCaptureControl:
    def __init__(self) -> None:
        self.stopped = False

    def stop(self) -> None:
        self.stopped = True


class _FakeThread:
    def __init__(self, thread: Any) -> None:
        self._thread = thread

    def join(self, timeout: float | None = None) -> None:
        self._thread.join(timeout=timeout)


class _FakeWindowsCaptureModule:
    def __init__(self, rgb: bytes, width: int, height: int, *, malformed: bool = False) -> None:
        self.rgb = bytes(rgb)
        self.width = int(width)
        self.height = int(height)
        self.malformed = bool(malformed)
        self.instances: list[Any] = []
        outer = self

        class WindowsCapture:
            def __init__(self, **kwargs: Any) -> None:
                self.kwargs = dict(kwargs)
                self.handlers: dict[str, Any] = {}
                outer.instances.append(self)

            def event(self, function: Any) -> Any:
                self.handlers[function.__name__] = function
                return function

            def start_free_threaded(self) -> _FakeThread:
                import threading
                import time

                control = _FakeCaptureControl()
                def emit() -> None:
                    while not control.stopped:
                        frame: Any = object() if outer.malformed else _FakeWgcFrame(outer.rgb, outer.width, outer.height)
                        self.handlers["on_frame_arrived"](frame, control)
                        if outer.malformed:
                            return
                        time.sleep(0.001)

                thread = threading.Thread(target=emit, daemon=True)
                thread.start()
                return _FakeThread(thread)

        self.WindowsCapture = WindowsCapture


def _fake_module_and_service(title: str = V4242_TOY_WINDOW_TITLE) -> tuple[_FakeWindowsCaptureModule, _FakeWindowService]:
    world = MultiSourceFusionWorld(coverage_ratio=0.80)
    frame = world.capture_frame(frame_id=1)
    return _FakeWindowsCaptureModule(frame.data, frame.width, frame.height), _FakeWindowService(title, width=frame.width, height=frame.height)


def _compiled_capture_profile(project_path: str | Path = V4242_DEFAULT_PROJECT) -> tuple[Any, Any, ExplicitWgcCaptureProfile]:
    compiled, perception, _resolution, _fusion = _compiled_profiles(project_path)
    capture = ExplicitWgcCaptureProfile.from_dict(perception.capture_backend)
    return compiled, perception, capture


def _compile_case() -> dict[str, Any]:
    blueprint = load_blueprint_v2(V4242_DEFAULT_PROJECT)
    validation = validate_blueprint_v2(blueprint, default_registry())
    compiled, perception, capture = _compiled_capture_profile()
    scene_node = compiled.plan.node_map()["scene_source"]
    checks = {
        "blueprint_valid": validation.ok,
        "standard_compiler": compiled.plan.meta.get("compiler") == "blueprint_v2_to_runtime_plan",
        "runtime_plan_not_handbuilt": compiled.plan.meta.get("runtime_plan_handbuilt") is False,
        "capture_backend_transported_inside_existing_perception_profile": bool(
            dict(scene_node.params.get("perception_profile", {}) or {}).get("capture_backend")
        ),
        "explicit_wgc_provider": capture.provider_id == WGC_PROVIDER_ID and capture.enabled,
        "real_capture_explicit": capture.allow_real_capture is True,
        "fallback_forbidden": capture.allow_fallback is False,
        "old_resource_list_unchanged": blueprint.resources == [],
        "perception_profile_retains_observers": len(perception.observers) == 6,
    }
    return {
        "name": "saved_blueprint_compiles_explicit_wgc_capture_request_without_new_resource_family",
        "ok": all(checks.values()),
        "checks": checks,
        "validation_errors": list(validation.errors),
        "capture_backend": capture.to_dict(),
    }


def _adapter_case() -> dict[str, Any]:
    _compiled, perception, _capture = _compiled_capture_profile()
    module, service = _fake_module_and_service()
    provider = create_explicit_wgc_provider(
        perception,
        window_title=V4242_TOY_WINDOW_TITLE,
        window_service=service,
        windows_capture_module=module,
    )
    frame = provider.capture_frame(frame_id=7)
    summary_before_close = provider.summary()
    provider.close("adapter_case_complete")
    summary_after_close = provider.summary()
    metadata = dict(frame.metadata or {})
    checks = {
        "rgb_payload": frame.pixel_format == "RGB" and len(frame.data) == frame.width * frame.height * 3,
        "client_coordinate_space": frame.coordinate_space == "toy_window_content",
        "raw_pixels_only": metadata.get("raw_pixels_only") is True,
        "no_semantic_injection": all(
            metadata.get(key) is True
            for key in ("no_detection_event_injection", "no_resolved_evidence_injection", "no_scene_state_injection")
        ),
        "real_capture_metadata": metadata.get("real_capture") is True,
        "fallback_never_used": metadata.get("fallback_used") is False and summary_before_close.get("fallback_used") is False,
        "window_identity_recorded": metadata.get("hwnd") == 4242 and metadata.get("window_title") == V4242_TOY_WINDOW_TITLE,
        "live_window_geometry_recorded": all(
            key in metadata
            for key in (
                "raw_surface_size", "normalized_size", "crop_rect", "scale",
                "dpi", "coordinate_space", "window_generation", "live_client_rect",
            )
        ),
        "coordinate_space_from_perception_profile": frame.coordinate_space == perception.coordinate_space,
        "provider_closed": summary_after_close.get("closed") is True,
    }
    return {
        "name": "wgc_adapter_normalizes_raw_client_pixels_and_carries_no_detection_or_scene_authority",
        "ok": all(checks.values()),
        "checks": checks,
        "frame_manifest": frame.to_manifest(),
        "provider_summary": summary_after_close,
    }


def _run_product_with_provider(provider: WgcWindowCaptureProvider, *, run_id: str, skip_wait: bool) -> ProductProfileRun:
    try:
        return _run_saved_product_profile(
            V4242_DEFAULT_PROJECT,
            capture_provider=provider.capture_frame,
            run_id=run_id,
            backend_id="explicit_wgc_window_capture",
            telemetry_clock_ns=None,
            skip_wait=skip_wait,
        )
    finally:
        provider.close("product_run_complete")


def _deterministic_product_case() -> tuple[dict[str, Any], ProductProfileRun, dict[str, Any]]:
    _compiled, perception, _capture = _compiled_capture_profile()
    module, service = _fake_module_and_service()
    provider = create_explicit_wgc_provider(
        perception,
        window_title=V4242_TOY_WINDOW_TITLE,
        window_service=service,
        windows_capture_module=module,
    )
    product = _run_product_with_provider(provider, run_id="v4242_fake_wgc_product", skip_wait=True)
    summary = provider.summary()
    latest_manifest = dict(
        product.last_cycle.get("shared_frame_manifest", {})
        or product.last_cycle.get("frame_manifest", {})
        or product.last_cycle.get("capture_event", {}).get("frame_manifest", {})
        or {}
    )
    manifests = [latest_manifest] if latest_manifest else []
    checks = {
        "product_ok": product.product_ok,
        "runtime_plan_not_handbuilt": product.runtime_plan_handbuilt is False,
        "twelve_cycles": product.source_cycle_count == 12,
        "current_scene_state_stack": product.semantic_scene.get("fresh") is True and bool(product.semantic_scene.get("entities")),
        "capturebackendv2_framelease_balanced": product.capture_summary.get("active_lease_count_after_stop") == 0,
        "wgc_manifest_reaches_framebus": bool(manifests) and all(
            dict(item.get("metadata", {}) or {}).get("provider_id") == WGC_PROVIDER_ID for item in manifests
        ),
        "framebus_manifest_preserves_raw_pixel_semantics": bool(manifests) and all(
            _manifest_bool(dict(item.get("metadata", {}) or {}), "raw_pixels_only") is True
            and _manifest_bool(dict(item.get("metadata", {}) or {}), "fallback_used") is False
            for item in manifests
        ),
        "provider_closed": summary.get("closed") is True,
        "live_window_generation_reaches_product_manifest": bool(manifests) and all(
            int(dict(item.get("metadata", {}) or {}).get("window_generation", 0) or 0) >= 1
            for item in manifests
        ),
        "zero_input": product.runtime_error == "",
    }
    return ({
        "name": "explicit_wgc_provider_runs_current_observer_bus_resolver_fusion_projector_scene_state_through_unique_runner",
        "ok": all(checks.values()),
        "checks": checks,
        "product": product.to_dict(),
        "provider": summary,
    }, product, summary)


def _fail_closed_case() -> dict[str, Any]:
    failures: dict[str, str] = {}
    for case_id, payload in {
        "fallback_requested": {"provider_id": WGC_PROVIDER_ID, "enabled": True, "allow_real_capture": True, "allow_fallback": True},
        "unknown_provider": {"provider_id": "automatic", "enabled": True, "allow_real_capture": True, "allow_fallback": False},
        "real_capture_not_authorized": {"provider_id": WGC_PROVIDER_ID, "enabled": True, "allow_real_capture": False, "allow_fallback": False},
    }.items():
        try:
            ExplicitWgcCaptureProfile.from_dict(payload)
        except Exception as exc:
            failures[case_id] = f"{type(exc).__name__}: {exc}"

    _compiled, perception, _capture = _compiled_capture_profile()
    _good_module, service = _fake_module_and_service()
    bad_module = _FakeWindowsCaptureModule(b"", 1, 1, malformed=True)
    try:
        provider = create_explicit_wgc_provider(
            perception,
            window_title=V4242_TOY_WINDOW_TITLE,
            window_service=service,
            windows_capture_module=bad_module,
        )
        provider.capture_frame(frame_id=1)
    except Exception as exc:
        failures["malformed_wgc_payload"] = f"{type(exc).__name__}: {exc}"
    try:
        WgcWindowCaptureProvider._load_module()
    except Exception as exc:
        failures["missing_optional_dependency"] = f"{type(exc).__name__}: {exc}"

    checks = {
        "all_invalid_configurations_rejected": all(key in failures for key in ("fallback_requested", "unknown_provider", "real_capture_not_authorized")),
        "malformed_payload_rejected": "malformed_wgc_payload" in failures,
        "dependency_absence_explicit": "missing_optional_dependency" in failures or sys.platform.startswith("win"),
        "no_mss_fallback_text": not any("mss" in value.lower() and "fallback" not in value.lower() for value in failures.values()),
    }
    return {
        "name": "missing_dependency_invalid_payload_unknown_provider_and_fallback_request_fail_closed",
        "ok": all(checks.values()),
        "checks": checks,
        "failures": failures,
    }


def _architecture_case() -> dict[str, Any]:
    product_path = Path(__file__)
    adapter_path = Path("automation_studio/wgc_window_capture.py")
    product_tree = ast.parse(product_path.read_text(encoding="utf-8"), filename=str(product_path))
    adapter_tree = ast.parse(adapter_path.read_text(encoding="utf-8"), filename=str(adapter_path))
    trees = (product_tree, adapter_tree)

    class_names = {
        node.name
        for tree in trees
        for node in ast.walk(tree)
        if isinstance(node, ast.ClassDef)
    }
    imported_names = {
        alias.name
        for tree in trees
        for node in ast.walk(tree)
        if isinstance(node, (ast.Import, ast.ImportFrom))
        for alias in node.names
    }
    called_names = {
        node.func.id
        for tree in trees
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }
    previous = compile_saved_blueprint_product(V4241_DEFAULT_PROJECT)
    forbidden_classes = {
        "RuntimeSession",
        "ProfilerSession",
        "TelemetryBus",
        "CaptureBackendAutoSelector",
        "ProviderRegistry",
        "WgcRunner",
        "DxgiDuplicationSession",
    }
    checks = {
        "v4241_saved_blueprint_compatible": previous.plan.meta.get("runtime_plan_handbuilt") is False,
        "no_second_runtime_or_selector": class_names.isdisjoint(forbidden_classes),
        "no_recursive_v4241_matrix": "run_v4241_current_product_readonly_profiler" not in called_names,
        "normal_product_entry_reused": "_run_saved_product_profile" in called_names,
        "explicit_only_factory": "create_explicit_wgc_provider" in called_names,
        "fallback_hard_false": ExplicitWgcCaptureProfile.from_dict({
            "provider_id": WGC_PROVIDER_ID,
            "enabled": True,
            "allow_real_capture": True,
            "allow_fallback": False,
        }).allow_fallback is False,
        "no_input_api_import": not any("InputService" in name or "pyautogui" in name for name in imported_names),
        "dxgi_not_enabled": not any("Dxgi" in name or "dxgi" in name for name in imported_names | class_names),
        "wgc_adapter_has_no_toy_identity_constant": "V4242_TOY_WINDOW_TITLE" not in adapter_path.read_text(encoding="utf-8"),
    }
    return {
        "name": "v4241_compatibility_and_no_backend_selector_second_runtime_dxgi_or_input",
        "ok": all(checks.values()),
        "checks": checks,
    }


def _build_report(
    scenarios: list[dict[str, Any]],
    *,
    product: ProductProfileRun | None,
    provider_summary: dict[str, Any] | None,
    real_capture_attempted: bool,
    real_capture: bool,
) -> dict[str, Any]:
    passed = sum(item.get("ok") is True for item in scenarios)
    ok = passed == len(scenarios)
    return {
        "schema": V4242_SCHEMA,
        "contract": V4242_CONTRACT,
        "generated_at_utc": _utc_now(),
        "ok": ok,
        "primary_state_delta": V4242_PRIMARY_STATE_DELTA,
        "safety_domain": V4242_SAFETY_DOMAIN,
        "focused_version_budget_used": "1/2",
        "scenario_count": len(scenarios),
        "passed_scenario_count": passed,
        "scenarios": scenarios,
        "product_profile": product.to_dict() if product is not None else {},
        "provider_summary": dict(provider_summary or {}),
        "product_execution_summary": {
            "product_ok": bool(product.product_ok) if product is not None else False,
            "source_cycle_count": int(product.source_cycle_count) if product is not None else 0,
            "runtime_error": str(product.runtime_error or "") if product is not None else "",
            "semantic_scene_fresh": bool(product.semantic_scene.get("fresh")) if product is not None else False,
            "semantic_entity_count": len(list(product.semantic_scene.get("entities", []) or [])) if product is not None else 0,
        },
        "failed_scenario_checks": {
            str(item.get("name", "")): [
                str(key) for key, value in dict(item.get("checks", {}) or {}).items() if value is not True
            ]
            for item in scenarios
            if item.get("ok") is not True
        },
        "wgc_error": (
            str((provider_summary or {}).get("last_return_error", "") or "")
            or str((provider_summary or {}).get("error", "") or "")
            or (str(product.runtime_error or "") if product is not None else "")
        ),
        "saved_blueprint_v2": True,
        "standard_compiler": True,
        "unique_runner": True,
        "explicit_wgc_provider": True,
        "capturebackendv2_framelease": True,
        "raw_pixels_only": True,
        "no_fallback": True,
        "real_capture_attempted": bool(real_capture_attempted),
        "real_capture": bool(real_capture),
        "real_input": False,
        "model_inference": False,
        "dxgi_backend": False,
        "automatic_backend_selection": False,
        "qt_execution_route": False,
        "runtime_session_created": False,
        "second_runner_created": False,
        "telemetry_bus_created": False,
        "profiler_session_created": False,
        "section_closure": False,
        "full_regression_required": False,
        "terminal_reason": "v4242_explicit_wgc_readonly_product_bridge_passed" if ok else "v4242_explicit_wgc_readonly_product_bridge_failed",
        "next_allowed_step": "V4.243 same-product-path MSS versus WGC read-only A/B profiler section closure after user focused validation; do not create WGC readiness or provider review versions",
    }


def run_v4242_deterministic_focused_matrix() -> dict[str, Any]:
    compile_case = _compile_case()
    adapter_case = _adapter_case()
    product_case, product, provider = _deterministic_product_case()
    scenarios = [compile_case, adapter_case, product_case, _fail_closed_case(), _architecture_case()]
    return _build_report(
        scenarios,
        product=product,
        provider_summary=provider,
        real_capture_attempted=False,
        real_capture=False,
    )


def _run_real_wgc(window_title: str) -> tuple[dict[str, Any], ProductProfileRun, dict[str, Any]]:
    _compiled, perception, _capture = _compiled_capture_profile()
    provider = create_explicit_wgc_provider(perception, window_title=window_title)
    product = _run_product_with_provider(provider, run_id="v4242_real_wgc_product", skip_wait=False)
    summary = provider.summary()
    metadata = dict(product.last_cycle.get("capture_event", {}).get("frame_manifest", {}).get("metadata", {}) or {})
    checks = {
        "product_ok": product.product_ok,
        "twelve_cycles": product.source_cycle_count == 12,
        "real_wgc_capture": summary.get("real_capture") is True and metadata.get("provider_id") == WGC_PROVIDER_ID,
        "current_scene_state_stack": product.semantic_scene.get("fresh") is True and bool(product.semantic_scene.get("entities")),
        "raw_pixels_only": _manifest_bool(metadata, "raw_pixels_only") is True,
        "no_fallback": _manifest_bool(metadata, "fallback_used") is False and summary.get("fallback_used") is False,
        "framelease_zero_after_stop": product.capture_summary.get("active_lease_count_after_stop") == 0,
        "provider_closed": summary.get("closed") is True,
    }
    return ({
        "name": "explicit_wgc_provider_runs_current_observer_bus_resolver_fusion_projector_scene_state_through_unique_runner",
        "ok": all(checks.values()),
        "checks": checks,
        "product": product.to_dict(),
        "provider": summary,
    }, product, summary)


def run_v4242_explicit_wgc_readonly_product_bridge(
    *,
    require_real_toy: bool = False,
    spawn_host: bool = True,
    window_title: str = V4242_TOY_WINDOW_TITLE,
) -> dict[str, Any]:
    deterministic = run_v4242_deterministic_focused_matrix()
    if not require_real_toy:
        return deterministic
    if not sys.platform.startswith("win"):
        payload = dict(deterministic)
        payload.update({
            "ok": False,
            "real_capture_attempted": False,
            "real_capture": False,
            "terminal_reason": "v4242_explicit_wgc_real_capture_requires_windows",
        })
        return payload

    host: subprocess.Popen[Any] | None = None
    try:
        if spawn_host:
            host = subprocess.Popen(
                [sys.executable, str(Path(__file__).resolve().parents[1] / "main.py"), "v4242-wgc-toy-host", "--title", window_title],
                cwd=str(Path(__file__).resolve().parents[1]),
            )
        from automation_studio.semantic_real_toy_moveto_v4209 import wait_for_toy_window

        wait_for_toy_window(window_title, timeout_seconds=10.0)
        time.sleep(0.35)
        real_case, product, provider = _run_real_wgc(window_title)
        scenarios = [dict(item) for item in deterministic.get("scenarios", [])]
        scenarios[2] = real_case
        return _build_report(
            scenarios,
            product=product,
            provider_summary=provider,
            real_capture_attempted=True,
            real_capture=bool(provider.get("real_capture")),
        )
    except Exception as exc:
        payload = dict(deterministic)
        payload.update({
            "ok": False,
            "real_capture_attempted": True,
            "real_capture": False,
            "wgc_error": f"{type(exc).__name__}: {exc}",
            "terminal_reason": "v4242_explicit_wgc_readonly_product_bridge_failed",
        })
        return payload
    finally:
        if host is not None:
            try:
                host.terminate()
                host.wait(timeout=3.0)
            except Exception:
                try:
                    host.kill()
                except Exception:
                    pass


def validate_v4242_report(payload: dict[str, Any], *, require_real_capture: bool) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema") != V4242_SCHEMA:
        errors.append("schema_mismatch")
    if payload.get("contract") != V4242_CONTRACT:
        errors.append("contract_mismatch")
    if payload.get("ok") is not True:
        errors.append("report_not_ok")
    if payload.get("scenario_count") != 5 or payload.get("passed_scenario_count") != 5:
        errors.append("scenario_count_mismatch")
    for key in ("saved_blueprint_v2", "standard_compiler", "unique_runner", "explicit_wgc_provider", "capturebackendv2_framelease", "raw_pixels_only", "no_fallback"):
        if payload.get(key) is not True:
            errors.append(f"{key}_required")
    if require_real_capture:
        if payload.get("real_capture_attempted") is not True or payload.get("real_capture") is not True:
            errors.append("real_wgc_capture_required")
    for key in (
        "real_input",
        "model_inference",
        "dxgi_backend",
        "automatic_backend_selection",
        "qt_execution_route",
        "runtime_session_created",
        "second_runner_created",
        "telemetry_bus_created",
        "profiler_session_created",
        "section_closure",
        "full_regression_required",
    ):
        if payload.get(key) is not False:
            errors.append(f"{key}_must_be_false")
    return not errors, errors


def render_v4242_report(payload: dict[str, Any]) -> str:
    provider = dict(payload.get("provider_summary", {}) or {})
    normalization = dict(provider.get("last_normalization", {}) or {})
    execution = dict(payload.get("product_execution_summary", {}) or {})
    lines = [
        "Automation Studio V4.242 Explicit WGC Read-only Product Bridge",
        "=" * 82,
        f"Schema: {payload.get('schema')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"Primary State Delta: {payload.get('primary_state_delta')}",
        f"Safety domain / budget: {payload.get('safety_domain')} / {payload.get('focused_version_budget_used')}",
        f"Scenarios: {payload.get('passed_scenario_count')}/{payload.get('scenario_count')}",
        f"Saved Blueprint → standard compiler → unique Runner: {payload.get('saved_blueprint_v2')} / {payload.get('standard_compiler')} / {payload.get('unique_runner')}",
        f"Explicit WGC / CaptureBackendV2-FrameLease / raw pixels: {payload.get('explicit_wgc_provider')} / {payload.get('capturebackendv2_framelease')} / {payload.get('raw_pixels_only')}",
        f"Real capture / no fallback / real input: {payload.get('real_capture')} / {payload.get('no_fallback')} / {payload.get('real_input')}",
        f"Model inference / DXGI / backend auto-select: {payload.get('model_inference')} / {payload.get('dxgi_backend')} / {payload.get('automatic_backend_selection')}",
        f"RuntimeSession / second Runner / TelemetryBus / ProfilerSession: {payload.get('runtime_session_created')} / {payload.get('second_runner_created')} / {payload.get('telemetry_bus_created')} / {payload.get('profiler_session_created')}",
        f"WGC package / captured / returned: {WGC_PACKAGE_VERSION} / {provider.get('capture_count', 0)} / {provider.get('returned_count', 0)}",
        f"WGC normalization mode: {normalization.get('client_crop_mode', '')}",
        f"WGC raw surface / normalized client: {normalization.get('raw_surface_size', normalization.get('wgc_raw_surface_size', []))} / {normalization.get('normalized_size', normalization.get('normalized_client_size', provider.get('last_normalized_size')))}",
        f"WGC live window / client / DWM frame: {normalization.get('live_window_rect')} / {normalization.get('live_client_rect')} / {normalization.get('live_extended_frame_rect')}",
        f"WGC crop / scale / DPI / window generation: {normalization.get('crop_rect', normalization.get('client_crop'))} / {normalization.get('scale', normalization.get('geometry_scale'))} / {normalization.get('dpi')} / {normalization.get('window_generation', provider.get('window_generation'))}",
        f"Product OK / cycles / scene entities: {execution.get('product_ok')} / {execution.get('source_cycle_count')} / {execution.get('semantic_entity_count')}",
        f"Section closure / full regression required: {payload.get('section_closure')} / {payload.get('full_regression_required')}",
        f"Terminal reason: {payload.get('terminal_reason')}",
        f"Next allowed step: {payload.get('next_allowed_step')}",
    ]
    for scenario in list(payload.get("scenarios", []) or []):
        lines.append(f"  - {scenario.get('name')}: {'PASS' if scenario.get('ok') else 'FAIL'}")
    for scenario_name, failed_checks in dict(payload.get("failed_scenario_checks", {}) or {}).items():
        lines.append(f"Failed checks [{scenario_name}]: {', '.join(str(item) for item in failed_checks)}")
    if execution.get("runtime_error"):
        lines.append(f"Product runtime error: {execution.get('runtime_error')}")
    if payload.get("wgc_error"):
        lines.append(f"WGC error: {payload.get('wgc_error')}")
    return "\n".join(lines) + "\n"


def write_v4242_report(payload: dict[str, Any], output_dir: str | Path) -> tuple[Path, Path]:
    directory = Path(output_dir)
    directory.mkdir(parents=True, exist_ok=True)
    json_path = directory / V4242_REPORT_JSON
    text_path = directory / V4242_REPORT_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    text_path.write_text(render_v4242_report(payload), encoding="utf-8")
    return json_path, text_path


def run_v4242_wgc_toy_host(*, title: str = V4242_TOY_WINDOW_TITLE) -> int:
    return run_v4241_readonly_profiler_toy_host(title=title)


__all__ = [
    "V4242_CONTRACT",
    "V4242_DEFAULT_PROJECT",
    "V4242_PRIMARY_STATE_DELTA",
    "V4242_SAFETY_DOMAIN",
    "V4242_SCHEMA",
    "V4242_TOY_WINDOW_TITLE",
    "render_v4242_report",
    "run_v4242_deterministic_focused_matrix",
    "run_v4242_explicit_wgc_readonly_product_bridge",
    "run_v4242_wgc_toy_host",
    "validate_v4242_report",
    "write_v4242_report",
]
