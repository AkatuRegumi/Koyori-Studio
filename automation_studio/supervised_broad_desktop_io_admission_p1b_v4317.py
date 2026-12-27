from __future__ import annotations

import argparse
import ast
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import time
from typing import Any, Mapping

from automation_studio.blueprint_runtime_product import RuntimeServiceBundle, compile_saved_blueprint_product
from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
    CanonicalApplicationRunRequest,
    CanonicalApplicationRunService,
)
from automation_studio.capture_source_registry import WindowBindingResource
from automation_studio.nodes.builtin import default_registry
from automation_studio.runtime_plan.models import RuntimeNode
from automation_studio.services.input_service import InputBackend, InputResult, InputService, resolve_bound_window_target_to_screen
from automation_studio.services.window_service import RectInfo, WindowInfo
from automation_studio.supervised_desktop_io import (
    BROAD_DESKTOP_INPUT_ACTIONS,
    BROAD_DESKTOP_RUNTIME_OP_TO_ACTION,
    SUPERVISED_DESKTOP_IO_CONTRACT,
    SUPERVISED_DESKTOP_IO_POLICY_SCHEMA,
    SUPERVISED_DESKTOP_REAL_MODE,
    SupervisedDesktopIOAuthorization,
    SupervisedDesktopIOPolicy,
    materialize_supervised_desktop_io_product,
)

V4317_P1B_SCHEMA = "v4317_p1b_supervised_broad_desktop_io_admission_report_v0_1"
V4317_P1B_CONTRACT = (
    "normal_saved_blueprint_broad_desktop_capture_scope_full_atomic_mouse_keyboard_"
    "canonical_runner_fresh_target_ownership_brakes_terminal_release_v0_1"
)
V4317_P1B_PROJECT = "examples/p1b_supervised_broad_desktop_io_v4317.blueprint_v2.json"
V4317_P1B_FAKE_HWND = 4317
V4317_P1B_WINDOW_TITLE = "Automation Studio P1B Target"


def _jsonable(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_jsonable(item) for item in value]
    if hasattr(value, "to_dict"):
        try:
            return _jsonable(value.to_dict())
        except Exception:
            pass
    if hasattr(value, "__dict__"):
        return _jsonable(vars(value))
    return str(value)


class _DeterministicWindowService:
    def __init__(self, *, available: bool = True) -> None:
        self.available = bool(available)
        # Negative X proves that monitor identity / screen origin is not assumed
        # to start at (0, 0).  144 DPI proves that the resolved target carries a
        # real DPI scale rather than Qt guessing one.
        self.info = WindowInfo(
            hwnd=V4317_P1B_FAKE_HWND,
            title=V4317_P1B_WINDOW_TITLE,
            rect=RectInfo(-1200, 100, 0, 900),
            client_rect=RectInfo(-1188, 138, -12, 876),
            class_name="P1BDeterministicTarget",
            extended_frame_rect=RectInfo(-1200, 100, 0, 900),
            dpi=144,
        )

    def list_windows(self, **_kwargs: Any) -> list[WindowInfo]:
        return [self.info] if self.available else []

    def window_info(self, hwnd: int) -> WindowInfo | None:
        if self.available and int(hwnd or 0) == V4317_P1B_FAKE_HWND:
            return self.info
        return None

    def is_window_minimized(self, _hwnd: int) -> bool:
        return False


class _RecordingInputBackend(InputBackend):
    """No-OS-input primitive; dispatch admission is canonical."""

    name = "bound_foreground_pyautogui"

    def __init__(self, requests: list[Any]) -> None:
        self.requests = requests

    def execute(self, request: Any) -> InputResult:
        self.requests.append(request)
        requested = None
        if getattr(request, "x", None) is not None and getattr(request, "y", None) is not None:
            requested = {"x": int(request.x), "y": int(request.y)}
        return InputResult(
            ok=True,
            action=str(getattr(request, "action", "") or ""),
            backend=str(getattr(request, "backend", "") or ""),
            target_mode=str(getattr(request, "target_mode", "") or ""),
            coordinate_space=str(getattr(request, "coordinate_space", "screen") or "screen"),
            requested_xy=requested,
            resolved_xy=dict(requested) if requested is not None else None,
            button=str(getattr(request, "button", "") or ""),
            key=str(getattr(request, "key", "") or ""),
            hwnd=int(getattr(request, "hwnd", 0) or 0) or None,
            window_title=str(getattr(request, "window_title", "") or ""),
            dry_run=False,
            requires_foreground=True,
            foreground_activated=True,
            safety_confirmed=True,
            real_input_enabled=True,
            resolved_window={"hwnd": int(getattr(request, "hwnd", 0) or 0)},
            metadata={"deterministic_recording_only": True, **dict(getattr(request, "metadata", {}) or {})},
        )


class _RecordingInputService(InputService):
    def __init__(self) -> None:
        super().__init__()
        self.requests: list[Any] = []
        self.register_backend(_RecordingInputBackend(self.requests))

class _DeterministicApplicationService(CanonicalApplicationRunService):
    def __init__(
        self,
        *,
        window_available: bool = True,
        emergency_stop: bool = False,
        human_takeover: bool = False,
    ) -> None:
        super().__init__()
        self.window_service = _DeterministicWindowService(available=window_available)
        self.input_service = _RecordingInputService()
        self.emergency_stop = bool(emergency_stop)
        self.human_takeover = bool(human_takeover)

    def _build_application_services(self, request: CanonicalApplicationRunRequest) -> RuntimeServiceBundle:
        return RuntimeServiceBundle(
            capture_window_service=self.window_service,
            input_window_service=self.window_service,
            input_service=self.input_service,
            input_now_ms=lambda: int(time.time() * 1000),
            supervised_desktop_emergency_stop_requested=lambda: self.emergency_stop,
            supervised_desktop_human_takeover_requested=lambda: self.human_takeover,
        )


def _request(*, run_id: str, authorized: bool = True) -> CanonicalApplicationRunRequest:
    return CanonicalApplicationRunRequest(
        project_path=V4317_P1B_PROJECT,
        max_steps=100,
        run_timeout_ms=15_000,
        skip_wait=True,
        execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
        operator_confirmed_real_input=bool(authorized),
        emergency_stop_armed=bool(authorized),
        human_takeover_priority=bool(authorized),
        requested_run_id=run_id,
        source_surface="p1b_supervised_broad_desktop_admission",
        event_retention=128,
    )


def _policy_from_plan(plan: Any) -> tuple[str, SupervisedDesktopIOPolicy]:
    for resource in list(getattr(plan, "resources", []) or []):
        if str(getattr(resource, "resource_type", "") or "") != "supervised_desktop_io_policy":
            continue
        value = dict(getattr(resource, "value", {}) or {})
        if str(value.get("policy_id", "") or "") == "p1b_full_atomic_input":
            return str(getattr(resource, "id", "") or ""), SupervisedDesktopIOPolicy.from_dict(value)
    raise AssertionError("P1B policy resource missing from compiled RuntimePlan")


def _authorization(policy: SupervisedDesktopIOPolicy, *, run_id: str, now_ms: int) -> SupervisedDesktopIOAuthorization:
    return SupervisedDesktopIOAuthorization(
        authorization_id=f"deterministic:{run_id}",
        policy_id=policy.policy_id,
        run_id=run_id,
        operator_confirmed=True,
        emergency_stop_armed=True,
        human_takeover_priority=True,
        allowed_actions=tuple(policy.allowed_actions),
        max_actions=policy.max_actions,
        issued_at_ms=now_ms - 1,
        expires_at_ms=now_ms + max(60_000, policy.max_total_duration_ms + 10_000),
        max_total_duration_ms=policy.max_total_duration_ms,
        max_actions_per_second=policy.max_actions_per_second,
        max_action_burst=policy.max_action_burst,
    )


def _fresh_target(*, run_id: str = "", age_ms: int = 0) -> dict[str, Any]:
    created = datetime.now(timezone.utc) - timedelta(milliseconds=max(0, int(age_ms)))
    return {
        "schema_version": "action_target_v1",
        "ok": True,
        "target_type": "point",
        "coordinate_space": "window_client",
        "x": 120,
        "y": 140,
        "run_id": run_id,
        "created_at": created.isoformat(timespec="milliseconds"),
        "metadata": {"fresh": True},
    }


def _synthetic_input_node(action: str, *, target: dict[str, Any] | None = None, key: str = "") -> RuntimeNode:
    params: dict[str, Any] = {
        "target_mode": "action_target_v1" if target is not None else "keyboard",
        "coordinate_space": "window_client" if target is not None else "screen",
        "x": int((target or {}).get("x", 0) or 0) if target is not None else None,
        "y": int((target or {}).get("y", 0) or 0) if target is not None else None,
        "button": "left",
        "key": key,
        "__output_metadata": {"action_target": target} if target is not None else {},
    }
    return RuntimeNode(id=f"synthetic_{action}", op=action, task_type="action", params=params, spec=f"input.{action}")


def _scenario(name: str, ok: bool, **evidence: Any) -> dict[str, Any]:
    return {"name": name, "ok": bool(ok), "evidence": _jsonable(evidence)}


def build_report() -> dict[str, Any]:
    compiled = compile_saved_blueprint_product(V4317_P1B_PROJECT)
    policy_resource_id, policy = _policy_from_plan(compiled.plan)
    action_nodes = [
        node for node in compiled.plan.nodes
        if "supervised_desktop_io_policy" in dict(node.input_bindings or {})
    ]

    scenarios: list[dict[str, Any]] = []
    scenarios.append(
        _scenario(
            "normal_saved_blueprint_compiles_through_standard_compiler",
            compiled.plan.meta.get("compiler") == "blueprint_v2_to_runtime_plan"
            and compiled.plan.meta.get("product_path") == "saved_blueprint_v2_to_runtime_plan_to_unique_runner"
            and compiled.plan.meta.get("runtime_plan_handbuilt") is False,
            source=str(compiled.source_path),
            compiler=compiled.plan.meta.get("compiler"),
            product_path=compiled.plan.meta.get("product_path"),
            runtime_node_count=len(compiled.plan.nodes),
        )
    )

    registry = default_registry()
    authored_runtime_ops = {
        str(spec.runtime.op)
        for spec in registry.all()
        if spec.runtime is not None
        and any(port.name == "supervised_desktop_io_policy" for port in spec.inputs)
    }
    authored_actions = {
        BROAD_DESKTOP_RUNTIME_OP_TO_ACTION[op]
        for op in authored_runtime_ops
        if op in BROAD_DESKTOP_RUNTIME_OP_TO_ACTION
    }
    scenarios.append(
        _scenario(
            "full_atomic_mouse_keyboard_families_are_normal_authorable_nodes",
            set(BROAD_DESKTOP_INPUT_ACTIONS).issubset(authored_actions)
            and len(action_nodes) == len(BROAD_DESKTOP_INPUT_ACTIONS)
            and all("supervised_desktop_io_policy" in node.input_bindings for node in action_nodes),
            expected_actions=sorted(BROAD_DESKTOP_INPUT_ACTIONS),
            authorable_actions=sorted(authored_actions),
            authorable_runtime_ops=sorted(authored_runtime_ops),
            saved_action_node_count=len(action_nodes),
            policy_resource_id=policy_resource_id,
        )
    )

    service = _DeterministicApplicationService()
    outcome = service.run(_request(run_id="v4317-p1b-full-matrix"))
    diagnostics = dict(outcome.service_diagnostics.get("supervised_desktop_io", {}) or {})
    actual_actions = [str(item.action or "") for item in service.input_service.requests]
    scenarios.append(
        _scenario(
            "canonical_application_service_and_unique_runner_dispatch_full_atomic_matrix",
            outcome.receipt.ok is True
            and bool(outcome.receipt.runner_started)
            and set(actual_actions) == set(BROAD_DESKTOP_INPUT_ACTIONS)
            and len(actual_actions) == len(BROAD_DESKTOP_INPUT_ACTIONS)
            and diagnostics.get("action_count") == len(BROAD_DESKTOP_INPUT_ACTIONS)
            and diagnostics.get("real_input") is True,
            receipt=outcome.receipt.to_dict(),
            actions=actual_actions,
            visited=list(getattr(outcome.result, "visited", []) or []),
            diagnostics=diagnostics,
        )
    )

    scope_results: dict[str, bool] = {}
    base = policy.to_dict()
    for scope in ("virtual_desktop", "monitor", "window", "roi"):
        value = dict(base)
        value["capture_scope"] = scope
        value["monitor_index"] = 1 if scope == "monitor" else 0
        value["window_binding_id"] = policy.window_binding_id if scope in {"window", "roi"} else ""
        # Backend authority is intentionally absent here: this scenario validates only
        # supervision/capture-scope policy shape. OutputTransport owns backend selection.
        try:
            SupervisedDesktopIOPolicy.from_dict(value)
            scope_results[scope] = True
        except Exception:
            scope_results[scope] = False
    transform = resolve_bound_window_target_to_screen(
        x=120,
        y=140,
        coordinate_space="window_client",
        metadata={
            "bound_window": {
                "hwnd": V4317_P1B_FAKE_HWND,
                "title": V4317_P1B_WINDOW_TITLE,
                "client_rect": {"left": -1188, "top": 138, "right": -12, "bottom": 876},
                "dpi": 144,
            }
        },
    )
    scenarios.append(
        _scenario(
            "capture_scopes_coordinate_space_dpi_and_multimonitor_identity_are_explicit",
            all(scope_results.values())
            and transform[0] == -1068
            and transform[1] == 278
            and transform[2] == "screen"
            and diagnostics.get("resolved_window", {}).get("dpi_scale") == 1.5
            and diagnostics.get("resolved_window", {}).get("rect", {}).get("left") == -1200,
            capture_scopes=scope_results,
            transformed_xy={"x": transform[0], "y": transform[1], "space": transform[2]},
            transform=transform[3],
            resolved_window=diagnostics.get("resolved_window", {}),
        )
    )

    now_ms = int(time.time() * 1000)
    direct_service = _RecordingInputService()
    runtime = materialize_supervised_desktop_io_product(
        compiled.plan,
        run_id="v4317-stale-target",
        real_requested=True,
        input_service=direct_service,
        input_window_service=_DeterministicWindowService(),
        authorization=_authorization(policy, run_id="v4317-stale-target", now_ms=now_ms),
        now_ms=lambda: now_ms,
    )
    assert runtime is not None
    stale_result = runtime.execute(
        _synthetic_input_node("mouse_click", target=_fresh_target(run_id="v4317-stale-target", age_ms=policy.max_target_age_ms + 10)),
        compiled.plan,
    )
    runtime.close()
    scenarios.append(
        _scenario(
            "stale_or_cross_run_action_target_is_blocked_before_input_service",
            stale_result.ok is False
            and "STALE_ACTION_TARGET" in stale_result.detail
            and len(direct_service.requests) == 0
            and runtime.ownership.clean,
            result=stale_result.input_result,
            detail=stale_result.detail,
            request_count=len(direct_service.requests),
        )
    )

    budget_policy = replace(policy, max_actions=1, max_total_duration_ms=100)
    budget_service = _RecordingInputService()
    clock = [now_ms]
    budget_runtime = replace(
        runtime,
        policy=budget_policy,
        authorization=_authorization(budget_policy, run_id="v4317-budget", now_ms=now_ms),
        run_id="v4317-budget",
        input_service=budget_service,
        owner="supervised_desktop_io:v4317-budget:policy",
        now_ms=lambda: clock[0],
        ownership=type(runtime.ownership)(),
        action_count=0,
        receipts=[],
        terminal_reason="",
        closed=False,
    )
    budget_runtime.__post_init__()
    first = budget_runtime.execute(_synthetic_input_node("key_press", key="f6"), compiled.plan)
    second = budget_runtime.execute(_synthetic_input_node("key_press", key="f6"), compiled.plan)
    timeout_runtime = replace(
        budget_runtime,
        policy=replace(budget_policy, max_actions=2),
        authorization=_authorization(replace(budget_policy, max_actions=2), run_id="v4317-timeout", now_ms=now_ms),
        run_id="v4317-timeout",
        owner="supervised_desktop_io:v4317-timeout:policy",
        ownership=type(runtime.ownership)(),
        action_count=0,
        receipts=[],
        terminal_reason="",
        closed=False,
    )
    timeout_runtime.__post_init__()
    clock[0] = timeout_runtime.deadline_ms + 1
    timed_out = timeout_runtime.execute(_synthetic_input_node("key_press", key="f6"), compiled.plan)
    budget_runtime.close()
    timeout_runtime.close()
    scenarios.append(
        _scenario(
            "action_and_time_budgets_fail_closed",
            first.ok is True
            and second.ok is False
            and "ACTION_BUDGET_EXHAUSTED" in second.detail
            and timed_out.ok is False
            and "TIME_BUDGET_EXHAUSTED" in timed_out.detail
            and budget_runtime.ownership.clean
            and timeout_runtime.ownership.clean,
            first=first.input_result,
            second=second.input_result,
            timed_out=timed_out.input_result,
        )
    )

    brake_results: dict[str, Any] = {}
    for brake_name in ("cancel", "emergency_stop", "human_takeover"):
        brake_service = _RecordingInputService()
        callbacks = {
            "cancel_requested": (lambda value=brake_name == "cancel": value),
            "emergency_stop_requested": (lambda value=brake_name == "emergency_stop": value),
            "human_takeover_requested": (lambda value=brake_name == "human_takeover": value),
        }
        brake_runtime = materialize_supervised_desktop_io_product(
            compiled.plan,
            run_id=f"v4317-{brake_name}",
            real_requested=True,
            input_service=brake_service,
            input_window_service=_DeterministicWindowService(),
            authorization=_authorization(policy, run_id=f"v4317-{brake_name}", now_ms=now_ms),
            now_ms=lambda: now_ms,
            **callbacks,
        )
        assert brake_runtime is not None
        result = brake_runtime.execute(_synthetic_input_node("key_press", key="f6"), compiled.plan)
        brake_runtime.close()
        brake_results[brake_name] = {
            "ok": result.ok,
            "detail": result.detail,
            "request_count": len(brake_service.requests),
            "input_clean": brake_runtime.ownership.clean,
        }

    release_service = _RecordingInputService()
    release_runtime = materialize_supervised_desktop_io_product(
        compiled.plan,
        run_id="v4317-terminal-release",
        real_requested=True,
        input_service=release_service,
        input_window_service=_DeterministicWindowService(),
        authorization=_authorization(policy, run_id="v4317-terminal-release", now_ms=now_ms),
        now_ms=lambda: now_ms,
    )
    assert release_runtime is not None
    key_down = release_runtime.execute(_synthetic_input_node("key_down", key="shift"), compiled.plan)
    mouse_down = release_runtime.execute(
        _synthetic_input_node("mouse_down", target=_fresh_target(run_id="v4317-terminal-release")),
        compiled.plan,
    )
    release_runtime.close("terminal_matrix_cleanup")
    released_actions = [str(item.action or "") for item in release_service.requests]
    scenarios.append(
        _scenario(
            "cancel_emergency_stop_human_takeover_and_terminal_release_are_admitted",
            all(not item["ok"] and item["request_count"] == 0 and item["input_clean"] for item in brake_results.values())
            and key_down.ok is True
            and mouse_down.ok is True
            and release_runtime.ownership.clean
            and released_actions[-2:] == ["key_up", "mouse_up"],
            brakes=brake_results,
            release_actions=released_actions,
            release_summary=release_runtime.summary(),
        )
    )

    unauthorized = _DeterministicApplicationService().run(
        _request(run_id="v4317-missing-authorization", authorized=False)
    )
    source = Path("automation_studio/supervised_broad_desktop_io_admission_p1b_v4317.py").read_text(encoding="utf-8")
    imported = set()
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add(str(node.module or ""))
    scenarios.append(
        _scenario(
            "missing_authorization_fails_before_runner_and_no_second_runtime_exists",
            unauthorized.receipt.ok is False
            and unauthorized.receipt.runner_started is False
            and "SUPERVISED_DESKTOP_IO_AUTHORIZATION_REQUIRED" in unauthorized.receipt.error
            and "automation_studio.runtime_plan.runner" not in imported
            and not any(name.startswith("automation_studio.ui_qt") for name in imported),
            receipt=unauthorized.receipt.to_dict(),
            imported=sorted(imported),
        )
    )

    report = {
        "schema": V4317_P1B_SCHEMA,
        "contract": V4317_P1B_CONTRACT,
        "ok": all(item["ok"] for item in scenarios),
        "scenarios": scenarios,
        "validation_tier": "T1 deterministic admission only; no operating-system input is sent",
        "p1a_sealed_by_user": True,
        "p1b_product_scope": {
            "capture_scopes": ["virtual_desktop", "monitor", "window", "roi"],
            "mouse": ["move", "click", "double_click", "down", "up", "press", "drag", "wheel"],
            "keyboard": ["press", "down", "up", "hotkey", "sequence", "text"],
        },
        "must_remain_false": {
            "second_runner": False,
            "qt_business_orchestration": False,
            "pilot_product_path": False,
            "arbitrary_shell_capability": False,
            "p1c_real_broad_desktop_goal_sealed": False,
            "continuous_controller_p2": False,
        },
        "next_allowed_step": "user focused and full local regression then P1C supervised broad-desktop real product closure",
        "runtime_contract": SUPERVISED_DESKTOP_IO_CONTRACT,
        "policy_schema": SUPERVISED_DESKTOP_IO_POLICY_SCHEMA,
        "mode": SUPERVISED_DESKTOP_REAL_MODE,
    }
    return report


def _print_report(report: Mapping[str, Any]) -> None:
    print("Automation Studio V4.317 P1B Supervised Broad-desktop I/O Admission - Safe Focused")
    print("=" * 86)
    print("This launcher validates formal admission with a deterministic recording service.")
    print("It sends no operating-system mouse or keyboard input.")
    print(f"Schema: {report.get('schema')}")
    print(f"Contract: {report.get('contract')}")
    print(f"OK: {report.get('ok')}")
    scenarios = list(report.get("scenarios", []) or [])
    print(f"Scenarios: {sum(1 for item in scenarios if item.get('ok'))}/{len(scenarios)}")
    for item in scenarios:
        print(f"[{'OK' if item.get('ok') else 'FAIL'}] {item.get('name')}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        report = build_report()
    except Exception as exc:
        report = {
            "schema": V4317_P1B_SCHEMA,
            "contract": V4317_P1B_CONTRACT,
            "ok": False,
            "error": f"{type(exc).__name__}: {exc}",
        }
    if args.json:
        print(json.dumps(_jsonable(report), ensure_ascii=False, indent=2))
    else:
        _print_report(report)
        if report.get("error"):
            print(f"Error: {report['error']}")
    return 0 if report.get("ok") is True else 1


if __name__ == "__main__":
    raise SystemExit(main())
