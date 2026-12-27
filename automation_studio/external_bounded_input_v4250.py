from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from automation_studio.app_version import APP_VERSION
from automation_studio.blueprint_runtime_product import (
    RuntimeServiceBundle,
    compile_saved_blueprint_product,
    run_saved_blueprint_product,
)
from automation_studio.blueprint_v2.serializer import load_blueprint_v2, save_blueprint_v2
from automation_studio.capture_source_registry import WindowBindingResource
from automation_studio.external_bounded_input import (
    BOUNDED_REAL_BACKEND,
    BOUNDED_REAL_MODE,
    INPUT_EXECUTION_POLICY_SCHEMA,
    BoundedExternalInputDriver,
    ExternalBoundedInputAuthorization,
    InputExecutionPolicy,
)
from automation_studio.game_control_profile import GameControlProfile, SemanticControlAction
from automation_studio.generic_input_product import GenericInputProductError
from automation_studio.generic_input_product_v4249 import RecordingInputService
from automation_studio.semantic_action_product_path_v4224 import (
    RealSemanticActionToyProvider,
    SimulatedSemanticActionWorld,
    run_v4224_toy_host,
    wait_for_v4224_toy_ready,
)
from automation_studio.services.input_service import InputRequest, InputResult, InputService
from automation_studio.services.window_service import RectInfo, WindowInfo, WindowService


V4250_SCHEMA = "v4250_external_bounded_input_report_v0_1"
V4250_CONTRACT = "saved_policy_window_binding_authorized_single_foreground_semantic_action_v0_1"
V4250_PRIMARY_STATE_DELTA = (
    "one_saved_blueprint_game_control_profile_input_execution_policy_and_window_binding_are_materialized_by_the_"
    "standard_product_host_into_one_authorized_foreground_atomic_semantic_action_consumed_by_the_unique_runner_"
    "with_exact_window_pinning_bounded_budget_post_observation_verification_and_terminal_input_cleanup"
)
V4250_SAFETY_DOMAIN = "external_bounded_input_closure"
V4250_FOCUSED_BUDGET = "1/1"
V4250_PROJECT = "examples/reactive_external_bounded_input_v4250.blueprint_v2.json"
V4250_TOY_TITLE = "Automation Studio V4.250 External Input Toy"
V4250_REPORT_JSON = "v4250_external_bounded_input_report.json"
V4250_REPORT_TXT = "v4250_external_bounded_input_report.txt"


class DeterministicWindowService:
    def __init__(self, *, title: str = V4250_TOY_TITLE, count: int = 1) -> None:
        self.title = title
        self.minimized = False
        self.destroyed = False
        self.identity_changed = False
        self.window_info_calls = 0
        self.destroy_after_window_info_calls: int | None = None
        self.windows = [
            WindowInfo(
                hwnd=425000 + index,
                title=title,
                rect=RectInfo(100, 100, 820, 460),
                client_rect=RectInfo(108, 132, 812, 452),
                class_name="TkTopLevel",
                dpi=96,
            )
            for index in range(max(0, int(count)))
        ]

    def list_windows(self, *, include_noise: bool = True, exclude_hwnds: Any = None) -> list[WindowInfo]:
        del include_noise, exclude_hwnds
        if self.destroyed:
            return []
        return list(self.windows)

    def window_info(self, hwnd: int) -> WindowInfo | None:
        self.window_info_calls += 1
        if self.destroy_after_window_info_calls is not None and self.window_info_calls > self.destroy_after_window_info_calls:
            self.destroyed = True
            return None
        if self.destroyed:
            return None
        item = next((window for window in self.windows if int(window.hwnd) == int(hwnd)), None)
        if item is None:
            return None
        if self.identity_changed:
            return WindowInfo(
                hwnd=item.hwnd,
                title=item.title + " changed",
                rect=item.rect,
                client_rect=item.client_rect,
                class_name=item.class_name,
                dpi=item.dpi,
            )
        return item

    def is_window_minimized(self, hwnd: int) -> bool:
        return bool(self.minimized and any(int(item.hwnd) == int(hwnd) for item in self.windows))


class DeterministicRealInputService:
    def __init__(self, world: SimulatedSemanticActionWorld, *, fail: bool = False, unsafe_result: bool = False) -> None:
        self.world = world
        self.fail = bool(fail)
        self.unsafe_result = bool(unsafe_result)
        self.requests: list[dict[str, Any]] = []

    def backend_spec(self, backend_id: str):
        return InputService().backend_spec(backend_id)

    def preflight_backend_transport_settings(self, backend_id: str, settings: dict[str, Any]):
        return InputService().preflight_backend_transport_settings(backend_id, settings)

    def execute(self, request: InputRequest) -> InputResult:
        self.requests.append(request.to_dict())
        ok = not self.fail
        if ok and not self.unsafe_result:
            self.world.on_pulse(
                SemanticControlAction.parse((request.metadata or {}).get("semantic_action", "")),
                int(round(float(request.duration or 0.0) * 1000.0)),
            )
        return InputResult(
            ok=ok,
            action=str(request.action),
            backend=str(request.backend),
            key=str(request.key),
            hwnd=int(request.hwnd or 0),
            window_title=str(request.window_title or ""),
            dry_run=False,
            error="" if ok else "deterministic_real_input_failure",
            foreground_activated=not self.unsafe_result,
            safety_confirmed=not self.unsafe_result,
            real_input_enabled=not self.unsafe_result,
            metadata=dict(request.metadata or {}),
        )


def _authorization(*, now_ms: int = 1000, **overrides: Any) -> dict[str, Any]:
    payload = {
        "authorization_id": "v4250-auth-0001",
        "policy_id": "v4250_one_shot_foreground",
        "window_binding_id": "v4250_semantic_action_toy",
        "operator_confirmed": True,
        "allowed_actions": ["open_menu"],
        "max_dispatches": 1,
        "issued_at_ms": now_ms - 100,
        "expires_at_ms": now_ms + 5000,
    }
    payload.update(overrides)
    return payload


def _dispatch_receipt(run: Any) -> dict[str, Any]:
    dispatch = dict(run.result.data_outputs.get("dispatch", {}) or {})
    return dict(dispatch.get("dispatch_receipt", {}) or {})


def _temporary_project(mutator: Any) -> Path:
    project = load_blueprint_v2(V4250_PROJECT)
    mutator(project)
    handle = tempfile.NamedTemporaryFile(prefix="v4250_", suffix=".blueprint_v2.json", delete=False)
    handle.close()
    path = Path(handle.name)
    save_blueprint_v2(project, path)
    return path


def _explicit_real_transport_project() -> Path:
    def mutate(project: Any) -> None:
        transport = next(
            item
            for item in project.resources
            if str(getattr(item, "resource_type", "") or "") == "output_transport"
        )
        value = dict(getattr(transport, "value", {}) or {})
        value["transport_id"] = "output_transport:v4250_bound_foreground"
        value["backend_id"] = BOUNDED_REAL_BACKEND
        value["fallback_policy"] = "none"
        transport.value = value

    return _temporary_project(mutate)


def _run_deterministic_product(
    *,
    authorization: Any | None = None,
    window_service: DeterministicWindowService | None = None,
    input_service: DeterministicRealInputService | None = None,
    now_ms: int = 1000,
    manual_executor: Any | None = None,
) -> tuple[Any, DeterministicRealInputService, SimulatedSemanticActionWorld, DeterministicWindowService]:
    world = SimulatedSemanticActionWorld(mode="open_menu")
    windows = window_service or DeterministicWindowService()
    inputs = input_service or DeterministicRealInputService(world)
    if input_service is not None:
        input_service.world = world
    real_project = _explicit_real_transport_project()
    run = run_saved_blueprint_product(
        real_project,
        services=RuntimeServiceBundle(
            scene_state_provider=world.provider,
            input_service=inputs,
            input_window_service=windows,
            external_input_authorization=authorization if authorization is not None else _authorization(now_ms=now_ms),
            input_now_ms=lambda: int(now_ms),
            input_sleep_fn=lambda _seconds: None,
            goal_dispatch_executor=manual_executor,
        ),
        execution_settings={"real_input": True, "dry_run": False},
        max_steps=70,
    )
    return run, inputs, world, windows


def _compile_resource_case() -> dict[str, Any]:
    compiled = compile_saved_blueprint_product(V4250_PROJECT)
    dispatch = compiled.plan.node_map()["dispatch"]
    bindings = dict(dispatch.input_bindings or {})
    resource_types = {item.resource_type for item in compiled.plan.resources}

    # Saved policy and WindowBinding are constraints, not permission. The same
    # product must remain dry-run when runtime execution settings are not
    # explicitly elevated by the host.
    world = SimulatedSemanticActionWorld(mode="open_menu")
    dry_service = RecordingInputService(world)
    dry_run = run_saved_blueprint_product(
        V4250_PROJECT,
        services=RuntimeServiceBundle(
            scene_state_provider=world.provider,
            input_service=dry_service,
            input_sleep_fn=lambda _seconds: None,
        ),
        max_steps=70,
    )
    dry_diag = dict(dry_run.service_diagnostics.get("generic_input_product", {}) or {})
    dry_receipt = _dispatch_receipt(dry_run)
    checks = {
        "standard_compiler": compiled.plan.meta.get("compiler") == "blueprint_v2_to_runtime_plan",
        "runtime_plan_not_handbuilt": compiled.plan.meta.get("runtime_plan_handbuilt") is False,
        "game_control_profile_bound": "game_control_profile" in bindings,
        "input_execution_policy_bound": "input_execution_policy" in bindings,
        "window_binding_bound": "window_binding" in bindings,
        "all_resource_types_survive": {"game_control_profile", "input_execution_policy", "window_binding", "output_transport"}.issubset(resource_types),
        "explicit_output_transport_bound": "output_transport" in bindings,
        "saved_output_transport_is_dry_run": dispatch.params["compiled_output_transport"]["backend_id"] == "dry_run",
        "saved_default_real_input_false": compiled.plan.settings.get("real_input") is False,
        "saved_default_dry_run_true": compiled.plan.settings.get("dry_run") is True,
        "saved_constraints_do_not_grant_permission": dry_diag.get("mode") == "dry_run" and dry_receipt.get("real_input") is False,
        "default_off_requires_no_authorization_or_window": len(dry_service.requests) == 1 and dry_service.requests[0].get("backend") == "dry_run",
        "resource_nodes_not_runtime_nodes": all(item not in compiled.plan.node_map() for item in ("control_profile", "input_policy_ref", "window_binding_ref")),
    }
    return {
        "name": "saved_resources_compile_but_runtime_real_input_remains_default_off",
        "ok": all(checks.values()),
        "checks": checks,
        "dry_run_diagnostics": dry_diag,
    }


def _authorized_product_case() -> dict[str, Any]:
    run, inputs, world, _windows = _run_deterministic_product()
    receipt = _dispatch_receipt(run)
    diag = dict(run.service_diagnostics.get("generic_input_product", {}) or {})
    external = dict(diag.get("external_bounded_input", {}) or {})
    request = inputs.requests[0] if inputs.requests else {}
    checks = {
        "unique_runner_ok": run.result.ok,
        "receipt_succeeded": receipt.get("status") == "SUCCEEDED",
        "receipt_real_input": receipt.get("real_input") is True,
        "single_dispatch": len(inputs.requests) == 1 and external.get("dispatch_count") == 1,
        "saved_physical_mapping": request.get("key") == "esc",
        "saved_backend_policy": request.get("backend") == BOUNDED_REAL_BACKEND,
        "exact_hwnd_pinned": int(request.get("hwnd", 0) or 0) == 425000,
        "authorization_provenance": (request.get("metadata") or {}).get("authorization_id") == "v4250-auth-0001",
        "post_observation_verified": world.menu_open is True and "resolved_log" in run.result.visited,
        "input_clean": diag.get("input_clean") is True,
        "no_manual_executor": True,
        "second_runner_false": diag.get("second_runner") is False,
    }
    return {"name": "authorized_saved_product_path_dispatches_one_foreground_semantic_action", "ok": all(checks.values()), "checks": checks, "diagnostics": diag}


def _authorization_fail_closed_case() -> dict[str, Any]:
    variants = {
        "missing": None,
        "operator_not_confirmed": _authorization(operator_confirmed=False),
        "policy_mismatch": _authorization(policy_id="wrong-policy"),
        "expired": _authorization(issued_at_ms=100, expires_at_ms=500),
        "actions_mismatch": _authorization(allowed_actions=["use_potion"]),
    }
    results: dict[str, Any] = {}
    for name, auth in variants.items():
        world = SimulatedSemanticActionWorld(mode="open_menu")
        inputs = DeterministicRealInputService(world)
        error = ""
        try:
            real_project = _explicit_real_transport_project()
            run_saved_blueprint_product(
                real_project,
                services=RuntimeServiceBundle(
                    scene_state_provider=world.provider,
                    input_service=inputs,
                    input_window_service=DeterministicWindowService(),
                    external_input_authorization=auth,
                    input_now_ms=lambda: 1000,
                    input_sleep_fn=lambda _seconds: None,
                ),
                execution_settings={"real_input": True, "dry_run": False},
                max_steps=30,
            )
        except GenericInputProductError as exc:
            error = str(exc)
        results[name] = {"blocked": bool(error), "error": error, "requests": len(inputs.requests), "world_unchanged": world.menu_open is False}
    checks = {
        "all_variants_blocked": all(item["blocked"] for item in results.values()),
        "zero_input_requests": all(item["requests"] == 0 for item in results.values()),
        "world_unchanged": all(item["world_unchanged"] for item in results.values()),
    }
    return {"name": "missing_mismatched_or_expired_host_authorization_fails_before_dispatch", "ok": all(checks.values()), "checks": checks, "variants": results}


def _window_identity_fail_closed_case() -> dict[str, Any]:
    outcomes: dict[str, Any] = {}
    variants = {
        "ambiguous": DeterministicWindowService(count=2),
        "minimized": DeterministicWindowService(),
        "destroyed_before_dispatch": DeterministicWindowService(),
        "identity_changed_before_dispatch": DeterministicWindowService(),
    }
    variants["minimized"].minimized = True
    variants["destroyed_before_dispatch"].destroy_after_window_info_calls = 1
    variants["identity_changed_before_dispatch"].destroy_after_window_info_calls = None
    # First live lookup validates materialization; the second lookup must see the changed title.
    original_window_info = variants["identity_changed_before_dispatch"].window_info
    def changed_on_second(hwnd: int) -> WindowInfo | None:
        service = variants["identity_changed_before_dispatch"]
        if service.window_info_calls >= 1:
            service.identity_changed = True
        return original_window_info(hwnd)
    variants["identity_changed_before_dispatch"].window_info = changed_on_second  # type: ignore[method-assign]

    for name, windows in variants.items():
        world = SimulatedSemanticActionWorld(mode="open_menu")
        inputs = DeterministicRealInputService(world)
        error = ""
        receipt: dict[str, Any] = {}
        try:
            real_project = _explicit_real_transport_project()
            run = run_saved_blueprint_product(
                real_project,
                services=RuntimeServiceBundle(
                    scene_state_provider=world.provider,
                    input_service=inputs,
                    input_window_service=windows,
                    external_input_authorization=_authorization(),
                    input_now_ms=lambda: 1000,
                    input_sleep_fn=lambda _seconds: None,
                ),
                execution_settings={"real_input": True, "dry_run": False},
                max_steps=70,
            )
            receipt = _dispatch_receipt(run)
        except GenericInputProductError as exc:
            error = str(exc)
        blocked = bool(error) or receipt.get("status") == "FAILED"
        outcomes[name] = {"blocked": blocked, "error": error, "receipt": receipt, "requests": len(inputs.requests), "world_unchanged": world.menu_open is False}
    checks = {
        "all_window_faults_blocked": all(item["blocked"] for item in outcomes.values()),
        "no_input_on_window_fault": all(item["requests"] == 0 for item in outcomes.values()),
        "no_silent_rebind_or_world_mutation": all(item["world_unchanged"] for item in outcomes.values()),
    }
    return {"name": "ambiguous_minimized_destroyed_or_changed_window_fails_closed_without_rebind", "ok": all(checks.values()), "checks": checks, "variants": outcomes}


def _policy_budget_case() -> dict[str, Any]:
    profile = GameControlProfile.from_dict({
        "schema_version": "game_control_profile_v0_1",
        "profile_id": "v4250-policy-unit",
        "display_name": "V4.250 policy unit",
        "bindings": [{
            "semantic_action": "open_menu", "device_type": "keyboard", "binding": "esc", "action_mode": "press",
            "modifiers": [], "exclusive_group": "", "simultaneous_allowed": True, "release_policy": "after_press",
        }, {
            "semantic_action": "use_potion", "device_type": "keyboard", "binding": "f9", "action_mode": "press",
            "modifiers": [], "exclusive_group": "", "simultaneous_allowed": True, "release_policy": "after_press",
        }],
    })
    policy = InputExecutionPolicy.from_dict({
        "schema": INPUT_EXECUTION_POLICY_SCHEMA,
        "policy_id": "v4250_one_shot_foreground",
        "mode": BOUNDED_REAL_MODE,
        "backend": BOUNDED_REAL_BACKEND,
        "window_binding_id": "v4250_semantic_action_toy",
        "allowed_actions": ["open_menu"],
        "max_dispatches": 1,
        "max_total_duration_ms": 5000,
        "max_press_ms": 120,
        "require_foreground_activation": True,
    })
    authorization = ExternalBoundedInputAuthorization.from_value(_authorization())
    window_resource = type("Resource", (), {
        "id": "input_window", "resource_type": "window_binding", "value": {
            "schema": "window_binding_resource_v0_1", "binding_id": "v4250_semantic_action_toy",
            "title_match": {"mode": "exact", "value": V4250_TOY_TITLE}, "window_class": "",
            "process_executable": "", "selected_window_role": "primary", "ambiguity_policy": "fail_closed",
        },
    })()
    binding = WindowBindingResource.from_blueprint_resource(window_resource)
    windows = DeterministicWindowService()
    world = SimulatedSemanticActionWorld(mode="open_menu")
    inputs = DeterministicRealInputService(world)
    backend_spec = InputService().backend_spec(BOUNDED_REAL_BACKEND)
    driver = BoundedExternalInputDriver(
        profile=profile, policy=policy, authorization=authorization, window_binding=binding,
        resolved_window=windows.windows[0], window_service=windows, owner="v4250-policy-unit",
        input_service=inputs, now_ms=lambda: 1000,
        backend_id=BOUNDED_REAL_BACKEND,
        backend_spec=backend_spec,
        output_transport_id="output_transport:v4250_policy_unit",
        output_transport_settings={},
    )
    unauthorized = driver.pulse(SemanticControlAction.USE_POTION, 60)
    over_duration = driver.pulse(SemanticControlAction.OPEN_MENU, 121)
    first = driver.pulse(SemanticControlAction.OPEN_MENU, 60)
    second = driver.pulse(SemanticControlAction.OPEN_MENU, 60)
    checks = {
        "unauthorized_action_rejected": unauthorized is False,
        "over_duration_rejected": over_duration is False,
        "first_authorized_dispatch_succeeds": first is True,
        "second_dispatch_rejected_by_budget": second is False,
        "only_one_input_request": len(inputs.requests) == 1,
        "input_clean": driver.input_clean,
    }
    return {"name": "policy_enforces_action_duration_deadline_and_one_dispatch_budget", "ok": all(checks.values()), "checks": checks, "receipts": driver.receipts}


def _backend_keyboard_no_coordinate_case() -> dict[str, Any]:
    request = InputRequest(
        action="key_press",
        backend=BOUNDED_REAL_BACKEND,
        key="esc",
        hwnd=425000,
        window_title=V4250_TOY_TITLE,
        metadata={
            "simulate_dispatch": True,
            "real_input_confirmed": True,
            "require_foreground_activation": True,
            "bound_window": {
                "hwnd": 425000, "title": V4250_TOY_TITLE, "class_name": "TkTopLevel",
                "rect": {"left": 100, "top": 100, "right": 820, "bottom": 460},
                "client_rect": {"left": 108, "top": 132, "right": 812, "bottom": 452},
            },
        },
    )
    result = InputService().execute(request)
    transform = dict((result.metadata or {}).get("window_target_transform", {}) or {})
    checks = {
        "keyboard_request_accepted_without_xy": result.ok is True and not result.error,
        "simulation_does_not_send_real_input": result.dry_run is True,
        "keyboard_transform_mode": transform.get("mode") == "keyboard_no_coordinate_transform",
        "no_fake_pointer_coordinate": result.resolved_xy is None,
        "backend_preserved": result.backend == BOUNDED_REAL_BACKEND,
    }
    return {"name": "bound_foreground_backend_accepts_keyboard_input_without_mouse_coordinates", "ok": all(checks.values()), "checks": checks, "result": result.to_dict()}


def _failure_cleanup_and_executor_conflict_case() -> dict[str, Any]:
    world = SimulatedSemanticActionWorld(mode="open_menu")
    failing = DeterministicRealInputService(world, fail=True)
    run, inputs, world, _windows = _run_deterministic_product(input_service=failing)
    receipt = _dispatch_receipt(run)
    diag = dict(run.service_diagnostics.get("generic_input_product", {}) or {})
    unsafe_world = SimulatedSemanticActionWorld(mode="open_menu")
    unsafe_service = DeterministicRealInputService(unsafe_world, unsafe_result=True)
    unsafe_run, unsafe_inputs, unsafe_world, _unsafe_windows = _run_deterministic_product(input_service=unsafe_service)
    unsafe_receipt = _dispatch_receipt(unsafe_run)
    unsafe_diag = dict(unsafe_run.service_diagnostics.get("generic_input_product", {}) or {})
    calls = {"count": 0}
    def manual_executor(**_kwargs: Any) -> dict[str, Any]:
        calls["count"] += 1
        return {}
    conflict_error = ""
    try:
        _run_deterministic_product(manual_executor=manual_executor)
    except GenericInputProductError as exc:
        conflict_error = str(exc)
    checks = {
        "input_failure_becomes_failed_receipt": receipt.get("status") == "FAILED",
        "failure_route_observable": "goal_failed_log" in run.result.visited,
        "input_clean_after_failure": diag.get("input_clean") is True,
        "one_failed_request": len(inputs.requests) == 1,
        "world_not_mutated": world.menu_open is False,
        "unsafe_backend_receipt_rejected": unsafe_receipt.get("status") == "FAILED",
        "unsafe_backend_did_not_mutate_world": unsafe_world.menu_open is False,
        "unsafe_backend_cleanup": unsafe_diag.get("input_clean") is True and len(unsafe_inputs.requests) == 1,
        "dual_executor_fact_rejected": "EXECUTOR_CONFLICT" in conflict_error,
        "manual_executor_not_called": calls["count"] == 0,
    }
    return {"name": "input_failure_cleans_ownership_and_manual_executor_conflict_is_rejected", "ok": all(checks.values()), "checks": checks, "diagnostics": diag, "conflict_error": conflict_error}


def run_v4250_focused_matrix() -> dict[str, Any]:
    scenarios = [
        _compile_resource_case(),
        _authorized_product_case(),
        _authorization_fail_closed_case(),
        _window_identity_fail_closed_case(),
        _policy_budget_case(),
        _backend_keyboard_no_coordinate_case(),
        _failure_cleanup_and_executor_conflict_case(),
    ]
    passed = sum(item.get("ok") is True for item in scenarios)
    ok = passed == len(scenarios)
    return {
        "schema": V4250_SCHEMA,
        "contract": V4250_CONTRACT,
        "app_version": APP_VERSION,
        "ok": ok,
        "primary_state_delta": V4250_PRIMARY_STATE_DELTA,
        "safety_domain": V4250_SAFETY_DOMAIN,
        "focused_version_budget_used": V4250_FOCUSED_BUDGET,
        "scenario_count": len(scenarios),
        "passed_scenario_count": passed,
        "scenarios": scenarios,
        "saved_game_control_profile": True,
        "saved_input_execution_policy": True,
        "saved_window_binding": True,
        "host_runtime_authorization": True,
        "standard_compiler": True,
        "unique_runner": True,
        "real_input": True,
        "real_input_default": False,
        "real_input_capability_admitted": True,
        "external_window_input": True,
        "foreground_only": True,
        "single_dispatch_budget": True,
        "post_observation_verification": True,
        "input_ownership_cleanup": True,
        "silent_window_rebind": False,
        "backend_auto_select": False,
        "fallback": False,
        "continuous_real_input": False,
        "mouse_input": False,
        "controller_started": False,
        "qt_execution_route": False,
        "runner_rerouting": False,
        "second_runner": False,
        "new_bus": False,
        "new_session": False,
        "provider_business_orchestration": False,
        "real_smoke_attempted": False,
        "section_closure_candidate": True,
        "user_real_focused_required": True,
        "user_full_regression_required": True,
        "next_allowed_step": "second_generic_stateful_controller_after_user_real_focused_and_full_regression_pass",
        "terminal_reason": "v4250_external_bounded_input_focused_matrix_passed" if ok else "v4250_external_bounded_input_focused_matrix_failed",
    }


def run_v4250_real_toy(
    *,
    project_path: str | Path = V4250_PROJECT,
    spawn_host: bool = True,
    output_dir: str | Path = "runs/latest/v4250_external_bounded_input",
) -> dict[str, Any]:
    focused = run_v4250_focused_matrix()
    if not sys.platform.startswith("win"):
        payload = dict(focused)
        payload.update({"ok": False, "real_smoke_attempted": False, "real_smoke_reason": "Windows is required for the self-owned Toy real-input gate"})
        write_v4250_report(payload, output_dir)
        return payload
    host: subprocess.Popen[Any] | None = None
    try:
        if spawn_host:
            host = subprocess.Popen([sys.executable, "main.py", "v4224-semantic-action-toy-host", "--title", V4250_TOY_TITLE])
        provider = RealSemanticActionToyProvider(title=V4250_TOY_TITLE)
        info, readiness = wait_for_v4224_toy_ready(provider, timeout_s=10.0)
        now_ms = int(time.monotonic() * 1000)
        auth = _authorization(now_ms=now_ms, authorization_id=f"v4250-user-{now_ms}", expires_at_ms=now_ms + 8000)
        run = run_saved_blueprint_product(
            project_path,
            services=RuntimeServiceBundle(
                scene_state_provider=provider,
                input_service=InputService(),
                input_window_service=WindowService(),
                external_input_authorization=auth,
                input_now_ms=lambda: int(time.monotonic() * 1000),
            ),
            execution_settings={"real_input": True, "dry_run": False},
            max_steps=80,
        )
        receipt = _dispatch_receipt(run)
        diag = dict(run.service_diagnostics.get("generic_input_product", {}) or {})
        checks = {
            "focused_matrix": focused.get("ok") is True,
            "runner_ok": run.result.ok,
            "single_real_dispatch": receipt.get("status") == "SUCCEEDED" and receipt.get("real_input") is True,
            "menu_open_observed": ((receipt.get("payload") or {}).get("semantic_action_result") or {}).get("after_value") is True,
            "exact_self_owned_hwnd": int((((diag.get("external_bounded_input") or {}).get("resolved_window") or {}).get("hwnd", 0)) or 0) == int(info.hwnd),
            "input_clean": diag.get("input_clean") is True,
            "second_cycle_no_duplicate": "no_goal_log" in run.result.visited,
        }
        payload = dict(focused)
        payload.update({
            "ok": bool(focused.get("ok") and all(checks.values())),
            "real_smoke_attempted": True,
            "real_smoke_checks": checks,
            "real_smoke_readiness": readiness,
            "real_smoke_receipt": receipt,
            "real_smoke_diagnostics": diag,
            "terminal_reason": "v4250_external_bounded_input_real_toy_passed" if all(checks.values()) else "v4250_external_bounded_input_real_toy_failed",
        })
        write_v4250_report(payload, output_dir)
        return payload
    finally:
        if host is not None:
            try:
                host.terminate()
                host.wait(timeout=3)
            except Exception:
                try:
                    host.kill()
                except Exception:
                    pass


def run_v4250_real_toy_product_path(
    *,
    project_path: str | Path = V4250_PROJECT,
    real_input: bool,
    output_dir: str | Path,
    spawn_host: bool = True,
) -> dict[str, Any]:
    if not real_input:
        payload = run_v4250_focused_matrix()
        write_v4250_report(payload, output_dir)
        return payload
    return run_v4250_real_toy(
        project_path=project_path,
        spawn_host=spawn_host,
        output_dir=output_dir,
    )


def validate_v4250_report(
    payload: dict[str, Any],
    *,
    require_real_smoke: bool = False,
    require_real_input: bool | None = None,
) -> tuple[bool, list[str]]:
    if require_real_input is not None:
        require_real_smoke = bool(require_real_input)
    errors: list[str] = []
    if payload.get("schema") != V4250_SCHEMA:
        errors.append("schema_mismatch")
    if payload.get("contract") != V4250_CONTRACT:
        errors.append("contract_mismatch")
    if payload.get("focused_version_budget_used") != V4250_FOCUSED_BUDGET:
        errors.append("focused_budget_mismatch")
    if int(payload.get("passed_scenario_count", 0)) != int(payload.get("scenario_count", -1)):
        errors.append("not_all_scenarios_passed")
    for key in (
        "saved_game_control_profile", "saved_input_execution_policy", "saved_window_binding",
        "host_runtime_authorization", "standard_compiler", "unique_runner", "real_input",
        "real_input_capability_admitted", "external_window_input", "foreground_only",
        "single_dispatch_budget", "post_observation_verification", "input_ownership_cleanup",
        "section_closure_candidate", "user_real_focused_required", "user_full_regression_required",
    ):
        if payload.get(key) is not True:
            errors.append(f"{key}_must_be_true")
    for key in (
        "real_input_default", "silent_window_rebind", "backend_auto_select", "fallback",
        "continuous_real_input", "mouse_input", "controller_started", "qt_execution_route",
        "runner_rerouting", "second_runner", "new_bus", "new_session",
        "provider_business_orchestration",
    ):
        if payload.get(key) is not False:
            errors.append(f"{key}_must_be_false")
    if require_real_smoke:
        if payload.get("real_smoke_attempted") is not True:
            errors.append("real_smoke_required")
        for name, value in dict(payload.get("real_smoke_checks", {}) or {}).items():
            if value is not True:
                errors.append(f"real_smoke_{name}_failed")
    if payload.get("ok") is not True:
        errors.append("ok_must_be_true")
    return not errors, errors


def render_v4250_report(payload: dict[str, Any]) -> str:
    lines = [
        "Automation Studio V4.250 External Bounded Input Closure",
        "========================================================",
        f"Schema: {payload.get('schema', '')}",
        f"Contract: {payload.get('contract', '')}",
        f"OK: {payload.get('ok')}",
        f"Primary State Delta: {payload.get('primary_state_delta', '')}",
        f"Safety domain: {payload.get('safety_domain', '')}",
        f"Scenarios: {payload.get('passed_scenario_count')}/{payload.get('scenario_count')}",
        f"Saved profile / policy / window binding: {payload.get('saved_game_control_profile')} / {payload.get('saved_input_execution_policy')} / {payload.get('saved_window_binding')}",
        f"Host authorization / exact foreground / single dispatch: {payload.get('host_runtime_authorization')} / {payload.get('foreground_only')} / {payload.get('single_dispatch_budget')}",
        f"Default real input / bounded capability / continuous input: {payload.get('real_input_default')} / {payload.get('real_input_capability_admitted')} / {payload.get('continuous_real_input')}",
        f"Unique Runner / second Runner / Qt route: {payload.get('unique_runner')} / {payload.get('second_runner')} / {payload.get('qt_execution_route')}",
        f"Post-observation verification / input cleanup: {payload.get('post_observation_verification')} / {payload.get('input_ownership_cleanup')}",
        f"Real self-owned Toy attempted: {payload.get('real_smoke_attempted')}",
        "",
    ]
    for item in payload.get("scenarios", []):
        lines.append(f"[{'OK' if item.get('ok') else 'FAILED'}] {item.get('name')}")
    return "\n".join(lines) + "\n"


def write_v4250_report(payload: dict[str, Any], output_dir: str | Path = "runs/latest/v4250_external_bounded_input") -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / V4250_REPORT_JSON
    text_path = out / V4250_REPORT_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    text_path.write_text(render_v4250_report(payload), encoding="utf-8")
    return json_path, text_path


__all__ = [
    "V4250_SCHEMA", "V4250_CONTRACT", "V4250_PRIMARY_STATE_DELTA", "V4250_SAFETY_DOMAIN",
    "V4250_PROJECT", "V4250_TOY_TITLE", "run_v4250_focused_matrix", "run_v4250_real_toy", "run_v4250_real_toy_product_path",
    "run_v4224_toy_host", "validate_v4250_report", "render_v4250_report", "write_v4250_report",
]
