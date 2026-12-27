from __future__ import annotations

import argparse
import json
import platform
import time
import uuid
import webbrowser
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Mapping

from automation_studio.blueprint_runtime_product import RuntimeServiceBundle, compile_saved_blueprint_product
from automation_studio.blueprint_v2.serializer import load_blueprint_v2
from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_APPROVED_REAL_INPUT,
    CanonicalApplicationRunRequest,
    CanonicalApplicationRunService,
)
from automation_studio.capture_source_registry import WindowBindingResource, resolve_window_target
from automation_studio.external_bounded_input import (
    INPUT_EXECUTION_POLICY_RESOURCE_TYPE,
    ExternalBoundedInputAuthorization,
    InputExecutionPolicy,
)
from automation_studio.runtime_plan.capture_contract import FrameSnapshot
from automation_studio.services.input_service import InputResult, InputService
from automation_studio.services.window_service import RectInfo, WindowInfo, WindowService

V4316_P1A_SCHEMA = "v4316_p1a_canonical_bound_target_real_closure_report_v0_1"
V4316_P1A_CONTRACT = (
    "normal_saved_blueprint_exact_bound_window_real_capture_one_authorized_keyboard_action_"
    "newer_scene_verification_terminal_cleanup_v0_1"
)
V4316_P1A_PROJECT = "examples/p1a_bound_target_browser_scroll_v4316.blueprint_v2.json"
V4316_P1A_TARGET = "examples/p1a_bound_target_browser_scroll_v4316.html"
V4316_P1A_OUTPUT = "runs/latest/v4316_p1a_bound_target_real_closure"
V4316_P1A_WINDOW_TITLE = "Automation Studio P1A Bound Target"
V4316_P1A_FAKE_HWND = 4316
V4316_P1A_ARM_PHRASE = "ARM P1A"


def _root_path(root: str | Path | None = None) -> Path:
    return Path(root or Path(__file__).resolve().parents[1]).resolve()


def _jsonable(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(item) for item in value]
    if hasattr(value, "to_dict"):
        try:
            return _jsonable(value.to_dict())
        except Exception:
            pass
    if hasattr(value, "__dict__"):
        return _jsonable(vars(value))
    return str(value)


def _resource(project: Any, resource_type: str) -> Any:
    matches = [
        resource
        for resource in list(getattr(project, "resources", []) or [])
        if str(getattr(resource, "resource_type", "") or "") == resource_type
    ]
    if len(matches) != 1:
        raise ValueError(f"expected exactly one {resource_type!r} resource, found {len(matches)}")
    return matches[0]


def _input_policy(project_path: Path) -> InputExecutionPolicy:
    project = load_blueprint_v2(project_path)
    resource = _resource(project, INPUT_EXECUTION_POLICY_RESOURCE_TYPE)
    return InputExecutionPolicy.from_dict(dict(getattr(resource, "value", {}) or {}))


def _window_binding(project_path: Path) -> WindowBindingResource:
    project = load_blueprint_v2(project_path)
    resource = _resource(project, "window_binding")
    return WindowBindingResource.from_blueprint_resource(resource)


def _authorization(project_path: Path, *, now_ms: int) -> ExternalBoundedInputAuthorization:
    policy = _input_policy(project_path)
    return ExternalBoundedInputAuthorization(
        authorization_id=f"p1a_auth_{uuid.uuid4().hex[:16]}",
        policy_id=policy.policy_id,
        window_binding_id=policy.window_binding_id,
        operator_confirmed=True,
        allowed_actions=tuple(policy.allowed_actions),
        max_dispatches=int(policy.max_dispatches),
        issued_at_ms=int(now_ms) - 1,
        expires_at_ms=int(now_ms) + max(30_000, int(policy.max_total_duration_ms) + 10_000),
    )


@dataclass
class _DeterministicP1AWorld:
    post_action: bool = False
    capture_count: int = 0
    dispatch_count: int = 0


class _DeterministicWindowService:
    def __init__(self, *, available: bool = True) -> None:
        self.available = bool(available)
        self.info = WindowInfo(
            hwnd=V4316_P1A_FAKE_HWND,
            title=V4316_P1A_WINDOW_TITLE,
            rect=RectInfo(100, 100, 1300, 900),
            client_rect=RectInfo(100, 100, 1300, 900),
            class_name="P1AFakeBrowserWindow",
            extended_frame_rect=RectInfo(100, 100, 1300, 900),
            dpi=96,
        )

    def list_windows(self, **_kwargs: Any) -> list[WindowInfo]:
        return [self.info] if self.available else []

    def window_info(self, hwnd: int) -> WindowInfo | None:
        if self.available and int(hwnd or 0) == int(self.info.hwnd):
            return self.info
        return None

    def is_window_minimized(self, _hwnd: int) -> bool:
        return False


class _DeterministicMssProvider:
    provider_id = "p1a_deterministic_mss"

    def __init__(self, world: _DeterministicP1AWorld) -> None:
        self.world = world
        self.closed = False

    def capture_frame(self, *, region: Any, frame_id: int) -> SimpleNamespace:
        left, top, width, height = tuple(int(value) for value in region)
        self.world.capture_count += 1
        red, green, blue = ((32, 92, 255) if self.world.post_action else (210, 60, 74))
        bgra = bytes((blue, green, red, 255)) * (width * height)
        frame = FrameSnapshot(
            width=width,
            height=height,
            pixel_format="BGRA",
            data=bgra,
            bytes_per_line=width * 4,
            frame_id=int(frame_id),
            source="p1a_deterministic_mss",
            provider_id=self.provider_id,
            coordinate_space="screen",
            region=(left, top, width, height),
            metadata={"deterministic_p1a": True},
        )
        return SimpleNamespace(ok=True, captured=True, frame=frame, error="")

    def close(self) -> None:
        self.closed = True


class _DeterministicInputService:
    def __init__(self, world: _DeterministicP1AWorld) -> None:
        self.world = world
        self.requests: list[Any] = []

    def backend_spec(self, backend_id: str):
        return InputService().backend_spec(backend_id)

    def preflight_backend_transport_settings(self, backend_id: str, settings):
        return InputService().preflight_backend_transport_settings(backend_id, settings)

    def execute(self, request: Any) -> InputResult:
        self.requests.append(request)
        self.world.dispatch_count += 1
        self.world.post_action = True
        return InputResult(
            ok=True,
            action=str(getattr(request, "action", "") or ""),
            backend=str(getattr(request, "backend", "") or ""),
            key=str(getattr(request, "key", "") or ""),
            hwnd=int(getattr(request, "hwnd", 0) or 0),
            window_title=str(getattr(request, "window_title", "") or ""),
            dry_run=False,
            requires_foreground=True,
            foreground_activated=True,
            safety_confirmed=True,
            real_input_enabled=True,
            resolved_window={"hwnd": int(getattr(request, "hwnd", 0) or 0)},
            metadata={"deterministic_p1a": True},
        )


class _DeterministicApplicationService(CanonicalApplicationRunService):
    def __init__(self, root: Path, *, window_available: bool = True, authorize: bool = True) -> None:
        super().__init__()
        self.root = root
        self.world = _DeterministicP1AWorld()
        self.window_service = _DeterministicWindowService(available=window_available)
        self.mss_provider = _DeterministicMssProvider(self.world)
        self.input_service = _DeterministicInputService(self.world)
        self.authorize = bool(authorize)
        self.clock_ms = 1_000_000

    def _build_application_services(self, request: CanonicalApplicationRunRequest) -> RuntimeServiceBundle:
        authorization = None
        if self.authorize:
            authorization = _authorization(Path(request.project_path), now_ms=self.clock_ms)
        return RuntimeServiceBundle(
            capture_window_service=self.window_service,
            input_window_service=self.window_service,
            mss_capture_provider=self.mss_provider,
            input_service=self.input_service,
            input_sleep_fn=lambda _seconds: None,
            external_input_authorization=authorization,
            input_now_ms=lambda: self.clock_ms,
        )


def _canonical_request(project_path: Path, *, run_id: str) -> CanonicalApplicationRunRequest:
    return CanonicalApplicationRunRequest(
        project_path=project_path,
        max_steps=100,
        run_timeout_ms=15_000,
        skip_wait=True,
        execution_mode=APPLICATION_MODE_APPROVED_REAL_INPUT,
        operator_confirmed_real_input=True,
        requested_run_id=run_id,
        source_surface="p1a_bound_target_product",
        event_retention=128,
    )


def _controller_result(outcome: Any) -> dict[str, Any]:
    result = getattr(outcome, "result", None)
    if result is None:
        return {}
    return dict(getattr(result, "data_outputs", {}).get("verified", {}).get("controller_result", {}) or {})


def _product_proof(outcome: Any) -> dict[str, Any]:
    receipt = outcome.receipt.to_dict()
    controller = _controller_result(outcome)
    attempts = list(controller.get("attempts", []) or [])
    attempt = dict(attempts[0] if attempts else {})
    input_diag = dict(outcome.service_diagnostics.get("generic_input_product", {}) or {})
    capture_diag = dict(outcome.service_diagnostics.get("capture_backend_product", {}) or {})
    external = dict(input_diag.get("external_bounded_input", {}) or {})
    input_window = dict(external.get("resolved_window", {}) or {})
    provider = dict(capture_diag.get("provider", {}) or {})
    capture_hwnd = int(provider.get("hwnd", provider.get("target_hwnd", 0)) or 0)
    input_hwnd = int(input_window.get("hwnd", 0) or 0)
    perception = dict(capture_diag.get("perception", {}) or {})
    return {
        "receipt": receipt,
        "visited": list(getattr(getattr(outcome, "result", None), "visited", []) or []),
        "controller_result": controller,
        "first_attempt": attempt,
        "capture_provider": provider,
        "capture_perception": perception,
        "input_runtime": input_diag,
        "capture_hwnd": capture_hwnd,
        "input_hwnd": input_hwnd,
        "same_runtime_hwnd": bool(capture_hwnd and capture_hwnd == input_hwnd),
        "terminal_cleanup": {
            "input_clean": bool(input_diag.get("input_clean", False)),
            "input_closed": bool(input_diag.get("closed", False)),
            "capture_closed": bool(capture_diag.get("closed", False)),
            "active_lease_count": int(perception.get("active_lease_count", -1) or 0),
        },
    }


def _proof_ok(proof: Mapping[str, Any]) -> bool:
    receipt = dict(proof.get("receipt", {}) or {})
    controller = dict(proof.get("controller_result", {}) or {})
    attempt = dict(proof.get("first_attempt", {}) or {})
    attempt_receipt = dict(attempt.get("receipt", {}) or {})
    cleanup = dict(proof.get("terminal_cleanup", {}) or {})
    return bool(
        receipt.get("ok") is True
        and receipt.get("standard_compiler") is True
        and receipt.get("unique_runner") is True
        and receipt.get("second_runner") is False
        and receipt.get("runner_started") is True
        and list(proof.get("visited", []) or []) == ["start", "scene_source", "verified", "done"]
        and controller.get("ok") is True
        and controller.get("reason") == "bounded_verified_action_post_observation_verified"
        and controller.get("attempt_count") == 1
        and controller.get("atomic_action_count") == 1
        and controller.get("real_input") is True
        and controller.get("input_clean") is True
        and attempt.get("newer_scene") is True
        and attempt.get("verified") is True
        and attempt_receipt.get("status") == "SUCCEEDED"
        and proof.get("same_runtime_hwnd") is True
        and cleanup.get("input_clean") is True
        and cleanup.get("input_closed") is True
        and cleanup.get("capture_closed") is True
        and cleanup.get("active_lease_count") == 0
    )


def build_report(root: str | Path | None = None) -> dict[str, Any]:
    root_path = _root_path(root)
    project_path = root_path / V4316_P1A_PROJECT
    target_path = root_path / V4316_P1A_TARGET
    scenarios: list[dict[str, Any]] = []

    compiled = compile_saved_blueprint_product(project_path)
    verified = compiled.plan.node_map()["verified"]
    scenarios.append(
        {
            "name": "normal_saved_blueprint_compiles_through_standard_compiler",
            "ok": bool(
                compiled.plan.meta.get("compiler") == "blueprint_v2_to_runtime_plan"
                and compiled.plan.meta.get("product_path") == "saved_blueprint_v2_to_runtime_plan_to_unique_runner"
                and verified.spec == "controller.bounded_verified_action_task"
                and not any(node.op == "active_goal_dispatch" for node in compiled.plan.nodes)
            ),
            "detail": {"plan_meta": dict(compiled.plan.meta), "verified": verified.to_dict()},
        }
    )

    params = dict(verified.params or {})
    scenarios.append(
        {
            "name": "single_action_and_bounded_post_action_observation_budget_are_authored",
            "ok": bool(
                params.get("semantic_action") == "interact"
                and params.get("verification_path") == "measurements.post_state_blue_coverage.value"
                and params.get("max_attempts") == 1
                and params.get("post_action_verify_attempts") == 10
                and params.get("post_action_verify_interval_ms") == 120
            ),
            "detail": params,
        }
    )

    raw_html = target_path.read_text(encoding="utf-8")
    scenarios.append(
        {
            "name": "static_external_target_has_no_hidden_product_success_api",
            "ok": bool(
                V4316_P1A_WINDOW_TITLE in raw_html
                and "rgb(210, 60, 74)" in raw_html
                and "rgb(32, 92, 255)" in raw_html
                and not any(token in raw_html for token in ("fetch(", "XMLHttpRequest", "WebSocket", "postMessage("))
            ),
            "detail": str(target_path),
        }
    )

    service = _DeterministicApplicationService(root_path)
    outcome = service.run(_canonical_request(project_path, run_id="v4316-p1a-deterministic-success"))
    proof = _product_proof(outcome)
    scenarios.append(
        {
            "name": "canonical_application_service_executes_one_bound_target_observe_action_observe_closure",
            "ok": bool(_proof_ok(proof) and service.world.dispatch_count == 1),
            "detail": proof,
        }
    )

    scenarios.append(
        {
            "name": "real_input_receipt_and_newer_scene_proof_share_one_exact_hwnd",
            "ok": bool(
                proof.get("same_runtime_hwnd") is True
                and proof.get("input_hwnd") == V4316_P1A_FAKE_HWND
                and proof.get("capture_hwnd") == V4316_P1A_FAKE_HWND
                and service.world.capture_count >= 2
                and service.world.dispatch_count == 1
            ),
            "detail": {
                "capture_hwnd": proof.get("capture_hwnd"),
                "input_hwnd": proof.get("input_hwnd"),
                "capture_count": service.world.capture_count,
                "dispatch_count": service.world.dispatch_count,
            },
        }
    )

    scenarios.append(
        {
            "name": "terminal_cleanup_releases_input_and_capture_leases",
            "ok": bool(
                proof.get("terminal_cleanup", {}).get("input_clean") is True
                and proof.get("terminal_cleanup", {}).get("input_closed") is True
                and proof.get("terminal_cleanup", {}).get("capture_closed") is True
                and proof.get("terminal_cleanup", {}).get("active_lease_count") == 0
            ),
            "detail": proof.get("terminal_cleanup", {}),
        }
    )

    no_auth = _DeterministicApplicationService(root_path, authorize=False)
    no_auth_outcome = no_auth.run(_canonical_request(project_path, run_id="v4316-p1a-no-auth"))
    scenarios.append(
        {
            "name": "missing_operator_authorization_fails_before_runner",
            "ok": bool(
                no_auth_outcome.receipt.ok is False
                and no_auth_outcome.receipt.runner_started is False
                and "EXTERNAL_BOUNDED_INPUT_AUTHORIZATION_REQUIRED" in no_auth_outcome.receipt.error
                and no_auth.world.dispatch_count == 0
            ),
            "detail": no_auth_outcome.receipt.to_dict(),
        }
    )

    no_window = _DeterministicApplicationService(root_path, window_available=False)
    no_window_outcome = no_window.run(_canonical_request(project_path, run_id="v4316-p1a-no-window"))
    scenarios.append(
        {
            "name": "missing_bound_window_fails_closed_before_runner",
            "ok": bool(
                no_window_outcome.receipt.ok is False
                and no_window_outcome.receipt.runner_started is False
                and "WINDOW_TARGET_NOT_FOUND" in no_window_outcome.receipt.error
                and no_window.world.dispatch_count == 0
            ),
            "detail": no_window_outcome.receipt.to_dict(),
        }
    )

    return {
        "schema": V4316_P1A_SCHEMA,
        "contract": V4316_P1A_CONTRACT,
        "section": "Post-U P1A",
        "safety_domain": "canonical_bound_target_real_closure",
        "validation_tier": "T1 deterministic canonical product support; T2 user real target required",
        "primary_state_delta": (
            "one normal saved Blueprint resolves one exact external window, captures its pixels, dispatches "
            "one operator-authorized atomic keyboard action, observes a newer frame, verifies the declared "
            "postcondition, emits canonical receipts and releases all input/capture runtime resources"
        ),
        "project": V4316_P1A_PROJECT,
        "target": V4316_P1A_TARGET,
        "ok": all(item["ok"] for item in scenarios),
        "scenarios": scenarios,
        "product_seal_requires": [
            "user real browser target proof",
            "user full local regression PASS",
        ],
        "next_allowed_step": "P1B supervised broad-desktop I/O admission after user seal",
        "must_remain_false": {
            "second_runner": False,
            "qt_orchestration": False,
            "hidden_target_success_api": False,
            "silent_window_rebind": False,
            "real_input_by_default": False,
            "t1_support_treated_as_p1a_product_seal": False,
        },
    }


def _wait_for_real_target(project_path: Path, *, wait_seconds: float) -> WindowInfo:
    service = WindowService()
    binding = _window_binding(project_path)
    deadline = time.monotonic() + max(1.0, float(wait_seconds))
    last_error = ""
    while time.monotonic() < deadline:
        try:
            target = resolve_window_target(service, binding.to_compiled_dict())
            hwnd = int(getattr(target, "hwnd", 0) or 0)
            info = service.window_info(hwnd)
            if info is None:
                raise RuntimeError("resolved HWND no longer exists")
            if service.is_window_minimized(hwnd):
                raise RuntimeError("target window is minimized")
            client = info.client_rect
            if client is None or client.width < 800 or client.height < 500:
                raise RuntimeError(
                    f"target client area is too small ({client.width if client else 0}x{client.height if client else 0}); maximize the browser"
                )
            return info
        except Exception as exc:
            last_error = f"{type(exc).__name__}: {exc}"
            time.sleep(0.25)
    raise RuntimeError(f"P1A target window was not ready within {wait_seconds:.1f}s: {last_error}")


def run_real_product(
    root: str | Path | None = None,
    *,
    open_target: bool = False,
    operator_confirmed: bool = False,
    wait_seconds: float = 45.0,
) -> dict[str, Any]:
    root_path = _root_path(root)
    project_path = root_path / V4316_P1A_PROJECT
    target_path = root_path / V4316_P1A_TARGET
    output_path = root_path / V4316_P1A_OUTPUT
    output_path.mkdir(parents=True, exist_ok=True)

    if platform.system().lower() != "windows":
        raise RuntimeError("P1A real product proof currently requires Windows")
    if open_target:
        webbrowser.open(target_path.resolve().as_uri(), new=1, autoraise=True)
        print("Opened the local P1A browser target.")
    print("Maximize the browser window and click the red page once so it can receive PageDown.")
    target = _wait_for_real_target(project_path, wait_seconds=wait_seconds)
    print(f"Resolved exact target: {target.title} [{target.hwnd_hex}] {target.client_rect.width}x{target.client_rect.height}")

    if not operator_confirmed:
        phrase = input(f"Type {V4316_P1A_ARM_PHRASE!r} to arm exactly one real PageDown dispatch: ").strip()
        if phrase != V4316_P1A_ARM_PHRASE:
            raise RuntimeError("P1A operator arm phrase did not match; no run was started")

    run_id = f"p1a-real-{uuid.uuid4().hex[:16]}"
    outcome = CanonicalApplicationRunService().run(
        _canonical_request(project_path, run_id=run_id)
    )
    proof = _product_proof(outcome)
    proof["schema"] = V4316_P1A_SCHEMA
    proof["contract"] = V4316_P1A_CONTRACT
    proof["validation_tier"] = "T2 real bound external target"
    proof["target_preflight"] = {
        "hwnd": int(target.hwnd),
        "title": target.title,
        "client_rect": list(target.client_rect.to_xywh()) if target.client_rect else None,
        "dpi": int(target.dpi),
    }
    proof["ok"] = _proof_ok(proof)
    proof["product_seal_candidate"] = bool(proof["ok"])
    proof["full_local_regression_required"] = True

    json_path = output_path / "p1a_real_product_proof.json"
    text_path = output_path / "p1a_real_product_proof.txt"
    json_path.write_text(json.dumps(_jsonable(proof), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    text_path.write_text(
        "\n".join(
            [
                "Automation Studio P1A Canonical Bound-target Real Closure",
                f"OK: {proof['ok']}",
                f"Run ID: {outcome.run_id}",
                f"Target HWND: {proof.get('input_hwnd')}",
                f"Same capture/input HWND: {proof.get('same_runtime_hwnd')}",
                f"Visited: {proof.get('visited')}",
                f"Controller reason: {proof.get('controller_result', {}).get('reason')}",
                f"Terminal cleanup: {proof.get('terminal_cleanup')}",
                f"JSON: {json_path}",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    proof["output_json"] = str(json_path)
    proof["output_text"] = str(text_path)
    return proof


def _print_report(report: Mapping[str, Any]) -> None:
    print(f"Schema: {report.get('schema')}")
    print(f"Contract: {report.get('contract')}")
    print(f"OK: {report.get('ok')}")
    if "scenarios" in report:
        scenarios = list(report.get("scenarios", []) or [])
        print(f"Scenarios: {sum(1 for item in scenarios if item.get('ok'))}/{len(scenarios)}")
        for item in scenarios:
            print(f"[{'OK' if item.get('ok') else 'FAIL'}] {item.get('name')}")
    else:
        print(f"Target HWND: {report.get('input_hwnd')}")
        print(f"Same capture/input HWND: {report.get('same_runtime_hwnd')}")
        print(f"Controller reason: {report.get('controller_result', {}).get('reason')}")
        print(f"Output JSON: {report.get('output_json', '')}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--real", action="store_true")
    parser.add_argument("--open-target", action="store_true")
    parser.add_argument("--operator-confirmed", action="store_true")
    parser.add_argument("--wait-seconds", type=float, default=45.0)
    args = parser.parse_args(argv)

    try:
        if args.real:
            report = run_real_product(
                open_target=bool(args.open_target),
                operator_confirmed=bool(args.operator_confirmed),
                wait_seconds=float(args.wait_seconds),
            )
        else:
            report = build_report()
    except Exception as exc:
        report = {
            "schema": V4316_P1A_SCHEMA,
            "contract": V4316_P1A_CONTRACT,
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
