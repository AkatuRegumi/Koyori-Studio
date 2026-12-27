from __future__ import annotations

import argparse
import json
import platform
import time
import uuid
import webbrowser
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Mapping

from automation_studio.blueprint_runtime_product import RuntimeServiceBundle, compile_saved_blueprint_product
from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
    CanonicalApplicationRunRequest,
    CanonicalApplicationRunService,
)
from automation_studio.capture_source_registry import WindowBindingResource, resolve_window_target
from automation_studio.controller_product import (
    AUTHORABLE_CONTINUOUS_MOVE_TO_SPEC,
    CONTINUOUS_STATEFUL_REAL_CONTROLLER_CONTRACT,
)
from automation_studio.nodes.builtin import default_registry
from automation_studio.runtime_plan.capture_contract import FrameSnapshot
from automation_studio.services.input_service import InputBackend, InputResult, InputService, _run_dispatch_final_admission
from automation_studio.output_dispatch_lifecycle import (
    DISPATCH_PHASE_ISSUED,
    transition_output_dispatch_lifecycle,
)
from automation_studio.services.window_service import RectInfo, WindowInfo, WindowService

V4320_P2_SCHEMA = "v4320_p2_continuous_stateful_real_product_closure_report_v0_1"
V4320_P2_CONTRACT = CONTINUOUS_STATEFUL_REAL_CONTROLLER_CONTRACT
V4320_P2_PROJECT = "examples/p2_continuous_stateful_browser_moveto_v4320.blueprint_v2.json"
V4320_P2_TARGET = "examples/p2_continuous_stateful_browser_moveto_v4320.html"
V4320_P2_OUTPUT = "runs/latest/v4320_p2_continuous_stateful_real_product_closure"
V4320_P2_WINDOW_TITLE = "Automation Studio P2 Continuous Stateful Goal"
V4320_P2_ARM_PHRASE = "ARM P2"
V4320_P2_FAKE_HWND = 4320


def _root(root: str | Path | None = None) -> Path:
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


def _scenario(name: str, ok: bool, **evidence: Any) -> dict[str, Any]:
    return {"name": name, "ok": bool(ok), "evidence": _jsonable(evidence)}


@dataclass
class _DeterministicP2World:
    # Keep both markers inside the saved normalized CaptureSource ROI so the
    # deterministic product proof exercises the same cropped-frame contract.
    player_x: int = 300
    target_x: int = 700
    target_visible: bool = True
    move_on_input: bool = True
    capture_count: int = 0
    requests: list[Any] = field(default_factory=list)


class _DeterministicWindowService:
    def __init__(self, *, available: bool = True) -> None:
        self.available = bool(available)
        self.info = WindowInfo(
            hwnd=V4320_P2_FAKE_HWND,
            title=V4320_P2_WINDOW_TITLE,
            rect=RectInfo(100, 100, 1100, 700),
            client_rect=RectInfo(100, 100, 1100, 700),
            class_name="P2FakeBrowserWindow",
            extended_frame_rect=RectInfo(100, 100, 1100, 700),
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
    provider_id = "p2_deterministic_mss"

    def __init__(self, world: _DeterministicP2World) -> None:
        self.world = world
        self.closed = False

    def capture_frame(self, *, region: Any, frame_id: int) -> SimpleNamespace:
        left, top, width, height = tuple(int(value) for value in region)
        self.world.capture_count += 1
        pixels = bytearray(bytes((30, 24, 20, 255)) * (width * height))

        def draw_rect(x: int, bgra: tuple[int, int, int, int]) -> None:
            marker_top = max(0, int(height * 0.42))
            marker_bottom = min(height, marker_top + 64)
            for y in range(marker_top, marker_bottom):
                for px in range(max(0, int(x)), min(width, int(x) + 58)):
                    offset = (y * width + px) * 4
                    pixels[offset : offset + 4] = bytes(bgra)

        # BGRA values for RGB(0,220,255) and RGB(255,210,0).
        draw_rect(self.world.player_x, (255, 220, 0, 255))
        if self.world.target_visible:
            draw_rect(self.world.target_x, (0, 210, 255, 255))

        frame = FrameSnapshot(
            width=width,
            height=height,
            pixel_format="BGRA",
            data=bytes(pixels),
            bytes_per_line=width * 4,
            frame_id=int(frame_id),
            source="p2_deterministic_mss",
            provider_id=self.provider_id,
            coordinate_space="screen",
            region=(left, top, width, height),
            metadata={
                "deterministic_p2": True,
                "backend_generation": 1,
                "device_generation": 1,
            },
        )
        return SimpleNamespace(ok=True, captured=True, frame=frame, error="")

    def close(self) -> None:
        self.closed = True


class _DeterministicInputBackend(InputBackend):
    """Recording-only issue primitive under the canonical InputService."""

    name = "bound_foreground_pyautogui"

    def __init__(self, world: _DeterministicP2World) -> None:
        self.world = world

    def execute(self, request: Any) -> InputResult:
        # The host recording backend replaces only the irreversible OS primitive.
        # A pulse's preparation-completed callback and exact issue guard must
        # run at this boundary, just as they do in the real transport.
        if request.action not in {"key_up", "mouse_up"}:
            rejection = _run_dispatch_final_admission(request, request.metadata)
            if rejection is not None:
                return InputResult(
                    ok=False,
                    action=request.action,
                    backend=request.backend,
                    key=request.key,
                    hwnd=request.hwnd,
                    window_title=request.window_title,
                    dry_run=False,
                    real_input_enabled=False,
                    error="OUTPUT_DISPATCH_CANCELLED_BEFORE_ISSUE:"
                        + str(rejection.get("reason", "final_admission_rejected")),
                    metadata=dict(request.metadata),
                )
        # The synthetic world mutation is the irreversible issue primitive.
        # Preserve the same transport-neutral ISSUED boundary as real backends.
        transition_output_dispatch_lifecycle(
            request.metadata,
            DISPATCH_PHASE_ISSUED,
            transport_id=str(request.metadata.get("output_transport_id", self.name) or self.name),
            action=request.action,
            atomic_after_issue=True,
            detail="deterministic P2 world primitive entered",
        )
        self.world.requests.append(request)
        action = str(getattr(request, "action", "") or "")
        key = str(getattr(request, "key", "") or "").lower()
        if action == "key_down" and self.world.move_on_input:
            if key == "d":
                self.world.player_x += 44
            elif key == "a":
                self.world.player_x -= 44
        return InputResult(
            ok=True,
            action=action,
            backend=str(getattr(request, "backend", "") or ""),
            key=key,
            hwnd=int(getattr(request, "hwnd", 0) or 0),
            window_title=str(getattr(request, "window_title", "") or ""),
            dry_run=False,
            requires_foreground=True,
            foreground_activated=True,
            safety_confirmed=True,
            real_input_enabled=True,
            resolved_window={"hwnd": int(getattr(request, "hwnd", 0) or 0)},
            metadata={"deterministic_p2": True, **dict(getattr(request, "metadata", {}) or {})},
        )


class _DeterministicInputService(InputService):
    def __init__(self, world: _DeterministicP2World) -> None:
        super().__init__()
        self.world = world
        self.register_backend(_DeterministicInputBackend(world))

class _DeterministicApplicationService(CanonicalApplicationRunService):
    def __init__(
        self,
        *,
        target_visible: bool = True,
        move_on_input: bool = True,
        window_available: bool = True,
        human_takeover: bool = False,
    ) -> None:
        super().__init__()
        self.world = _DeterministicP2World(
            target_visible=target_visible,
            move_on_input=move_on_input,
        )
        self.window_service = _DeterministicWindowService(available=window_available)
        self.capture_provider = _DeterministicMssProvider(self.world)
        self.input_service = _DeterministicInputService(self.world)
        self.human_takeover = bool(human_takeover)

    def _build_application_services(self, _request: CanonicalApplicationRunRequest) -> RuntimeServiceBundle:
        return RuntimeServiceBundle(
            capture_window_service=self.window_service,
            input_window_service=self.window_service,
            mss_capture_provider=self.capture_provider,
            input_service=self.input_service,
            input_sleep_fn=lambda _seconds: None,
            input_now_ms=lambda: int(time.time() * 1000),
            supervised_desktop_human_takeover_requested=lambda: self.human_takeover,
        )


def _request(
    project_path: str | Path,
    *,
    run_id: str,
    authorized: bool = True,
    skip_wait: bool = True,
) -> CanonicalApplicationRunRequest:
    return CanonicalApplicationRunRequest(
        project_path=project_path,
        max_steps=100,
        run_timeout_ms=30_000,
        skip_wait=bool(skip_wait),
        execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
        operator_confirmed_real_input=bool(authorized),
        emergency_stop_armed=bool(authorized),
        human_takeover_priority=bool(authorized),
        requested_run_id=run_id,
        source_surface="p2_continuous_stateful_real_product",
        event_retention=320,
    )


def _proof(outcome: Any, requests: list[Any] | None = None) -> dict[str, Any]:
    result = getattr(outcome, "result", None)
    outputs = dict(getattr(result, "data_outputs", {}) or {}) if result is not None else {}
    controller = dict(outputs.get("continuous", {}).get("controller_result", {}) or {})
    request_rows = [
        {
            "action": str(getattr(item, "action", "") or ""),
            "key": str(getattr(item, "key", "") or ""),
            "backend": str(getattr(item, "backend", "") or ""),
            "hwnd": int(getattr(item, "hwnd", 0) or 0),
        }
        for item in list(requests or [])
    ]
    return {
        "receipt": outcome.receipt.to_dict(),
        "visited": list(getattr(result, "visited", []) or []) if result is not None else [],
        "error": str(getattr(result, "error", "") or "") if result is not None else "",
        "controller_result": controller,
        "input_requests": request_rows,
        "controller_runtime": dict(outcome.service_diagnostics.get("controller_product", {}) or {}),
        "input_runtime": dict(outcome.service_diagnostics.get("supervised_desktop_io", {}) or {}),
        "capture_runtime": dict(outcome.service_diagnostics.get("capture_backend_product", {}) or {}),
    }


def _proof_ok(proof: Mapping[str, Any]) -> bool:
    receipt = dict(proof.get("receipt", {}) or {})
    controller = dict(proof.get("controller_result", {}) or {})
    input_runtime = dict(proof.get("input_runtime", {}) or {})
    capture_runtime = dict(proof.get("capture_runtime", {}) or {})
    return bool(
        receipt.get("ok") is True
        and receipt.get("runner_started") is True
        and receipt.get("standard_compiler") is True
        and receipt.get("unique_runner") is True
        and receipt.get("second_runner") is False
        and list(proof.get("visited", []) or []) == ["start", "scene_source", "continuous", "done"]
        and controller.get("ok") is True
        and controller.get("outcome") == "success"
        and controller.get("reason") == "continuous_move_to_arrived"
        and int(controller.get("atomic_action_count", 0) or 0) >= 3
        and int(controller.get("ticks", 0) or 0) == int(controller.get("atomic_action_count", 0) or 0)
        and float(controller.get("final_distance", 999999) or 999999) <= 72.0
        and controller.get("input_clean") is True
        and controller.get("real_input") is True
        and input_runtime.get("input_clean") is True
        and input_runtime.get("closed") is True
        and capture_runtime.get("closed") is True
    )


def build_report(root: str | Path | None = None) -> dict[str, Any]:
    root_path = _root(root)
    project_path = root_path / V4320_P2_PROJECT
    target_path = root_path / V4320_P2_TARGET
    compiled = compile_saved_blueprint_product(project_path)
    plan = compiled.plan
    controller_node = plan.node_map()["continuous"]
    scenarios: list[dict[str, Any]] = []

    scenarios.append(
        _scenario(
            "normal_saved_blueprint_compiles_to_one_runtimeplan_and_unique_runner",
            plan.meta.get("compiler") == "blueprint_v2_to_runtime_plan"
            and plan.meta.get("product_path") == "saved_blueprint_v2_to_runtime_plan_to_unique_runner"
            and plan.meta.get("runtime_plan_handbuilt") is False
            and controller_node.spec == AUTHORABLE_CONTINUOUS_MOVE_TO_SPEC,
            plan_meta=plan.meta,
            controller_node=controller_node.to_dict(),
        )
    )

    registry = default_registry()
    spec = registry.get(AUTHORABLE_CONTINUOUS_MOVE_TO_SPEC)
    scenarios.append(
        _scenario(
            "normal_node_library_exposes_bounded_continuous_controller_authoring",
            spec.runtime is not None
            and spec.runtime.op == "controller_task"
            and {port.name for port in spec.inputs}.issuperset(
                {"game_control_profile", "supervised_desktop_io_policy", "output_transport", "window_binding"}
            ),
            node_spec=spec.to_dict(),
        )
    )

    scenarios.append(
        _scenario(
            "compiler_preserves_exact_capture_output_policy_control_and_window_resources",
            controller_node.params.get("output_transport_id") == "output_transport:p2_bound_foreground"
            and dict(controller_node.params.get("compiled_output_transport", {}) or {}).get("backend_id")
            == "bound_foreground_pyautogui"
            and plan.node_map()["scene_source"].params.get("capture_transport_id")
            == "capture_transport:p2_mss_window"
            and set(controller_node.input_bindings)
            == {"game_control_profile", "supervised_desktop_io_policy", "output_transport", "window_binding"},
            controller_params=controller_node.params,
            input_bindings={key: value.to_dict() if hasattr(value, "to_dict") else _jsonable(value) for key, value in controller_node.input_bindings.items()},
        )
    )

    service = _DeterministicApplicationService()
    outcome = service.run(_request(project_path, run_id="v4320-p2-deterministic-success"))
    proof = _proof(outcome, service.world.requests)
    scenarios.append(
        _scenario(
            "canonical_product_completes_multi_frame_multi_action_continuous_goal",
            _proof_ok(proof)
            and service.world.capture_count > int(proof["controller_result"].get("atomic_action_count", 0) or 0)
            and len(service.world.requests) == int(proof["controller_result"].get("atomic_action_count", 0) or 0) * 2,
            proof=proof,
            capture_count=service.world.capture_count,
        )
    )

    actions = [str(getattr(item, "action", "") or "") for item in service.world.requests]
    scenarios.append(
        _scenario(
            "every_semantic_correction_uses_owned_key_down_key_up_and_terminal_release",
            bool(actions)
            and actions == [value for _ in range(len(actions) // 2) for value in ("key_down", "key_up")]
            and proof["input_runtime"].get("held_keys") == []
            and proof["input_runtime"].get("held_mouse_buttons") == []
            and proof["input_runtime"].get("action_count") <= proof["input_runtime"].get("action_budget"),
            actions=actions,
            input_runtime=proof["input_runtime"],
        )
    )

    no_target_service = _DeterministicApplicationService(target_visible=False)
    no_target = no_target_service.run(_request(project_path, run_id="v4320-p2-no-target"))
    no_target_proof = _proof(no_target, no_target_service.world.requests)
    scenarios.append(
        _scenario(
            "missing_target_fails_closed_without_input",
            no_target_proof.get("visited") == ["start", "scene_source", "continuous", "failed"]
            and no_target_proof.get("controller_result", {}).get("reason") == "CONTINUOUS_MOVE_TO_TARGET_MISSING"
            and not no_target_service.world.requests
            and no_target_proof.get("input_runtime", {}).get("input_clean") is True,
            proof=no_target_proof,
        )
    )

    stuck_service = _DeterministicApplicationService(move_on_input=False)
    stuck = stuck_service.run(_request(project_path, run_id="v4320-p2-no-progress"))
    stuck_proof = _proof(stuck, stuck_service.world.requests)
    scenarios.append(
        _scenario(
            "no_progress_fails_closed_with_clean_input",
            stuck_proof.get("visited") == ["start", "scene_source", "continuous", "failed"]
            and "ATOMIC_ACTION_FAILED" in str(stuck_proof.get("controller_result", {}).get("reason", ""))
            and stuck_proof.get("input_runtime", {}).get("input_clean") is True
            and stuck_proof.get("input_runtime", {}).get("closed") is True,
            proof=stuck_proof,
        )
    )

    takeover_service = _DeterministicApplicationService(human_takeover=True)
    takeover = takeover_service.run(_request(project_path, run_id="v4320-p2-human-takeover"))
    takeover_proof = _proof(takeover, takeover_service.world.requests)
    scenarios.append(
        _scenario(
            "human_takeover_preempts_continuous_input_and_routes_cancelled_cleanly",
            takeover_proof.get("visited") == ["start", "scene_source", "continuous", "cancelled"]
            and "USER_TAKEOVER" in str(takeover_proof.get("controller_result", {}).get("reason", ""))
            and takeover_proof.get("input_runtime", {}).get("input_clean") is True
            and takeover_proof.get("input_runtime", {}).get("closed") is True,
            proof=takeover_proof,
        )
    )

    raw_html = target_path.read_text(encoding="utf-8")
    scenarios.append(
        _scenario(
            "real_browser_target_has_no_hidden_success_api_or_ipc",
            V4320_P2_WINDOW_TITLE in raw_html
            and "rgb(0, 220, 255)" in raw_html
            and "rgb(255, 210, 0)" in raw_html
            and not any(token in raw_html for token in ("fetch(", "XMLHttpRequest", "WebSocket", "postMessage(", "successApi", "ipc")),
            target=str(target_path),
        )
    )

    return {
        "schema": V4320_P2_SCHEMA,
        "contract": V4320_P2_CONTRACT,
        "section": "Post-U P2",
        "safety_domain": "continuous_stateful_real_product_closure",
        "primary_state_delta": (
            "one normal Saved Blueprint keeps one Runner-managed ControllerTask alive across fresh real SceneState frames, "
            "issues multiple bounded semantic corrections through the existing supervised OutputTransport path, verifies "
            "newer-frame progress and arrival, and releases all input/capture state at every terminal outcome"
        ),
        "ok": all(item["ok"] for item in scenarios),
        "scenarios": scenarios,
        "scenario_count": len(scenarios),
        "passed_count": sum(1 for item in scenarios if item["ok"]),
        "project": V4320_P2_PROJECT,
        "target": V4320_P2_TARGET,
        "product_seal_requires": ["user real browser continuous goal proof", "user full local regression PASS"],
        "next_allowed_step": "P3 bounded single-project recovery closure after user seal",
        "must_remain_false": {
            "second_runner": False,
            "qt_orchestration": False,
            "provider_business_orchestration": False,
            "hardcoded_action_coordinates": False,
            "hidden_target_success_api": False,
            "real_input_by_default": False,
        },
    }


def _window_binding(project_path: Path) -> WindowBindingResource:
    from automation_studio.blueprint_v2.serializer import load_blueprint_v2

    project = load_blueprint_v2(project_path)
    resource = next(item for item in project.resources if item.resource_type == "window_binding")
    return WindowBindingResource.from_blueprint_resource(resource)


def _wait_for_target(project_path: Path, *, wait_seconds: float) -> WindowInfo:
    service = WindowService()
    binding = _window_binding(project_path)
    deadline = time.monotonic() + max(1.0, float(wait_seconds))
    last_error = ""
    while time.monotonic() < deadline:
        try:
            target = resolve_window_target(service, binding.to_compiled_dict())
            info = service.window_info(int(target.hwnd))
            if info is None:
                raise RuntimeError("resolved HWND no longer exists")
            if service.is_window_minimized(int(target.hwnd)):
                raise RuntimeError("target window is minimized")
            client = info.client_rect
            if client is None or client.width < 850 or client.height < 520:
                raise RuntimeError("maximize the P2 browser target before running")
            return info
        except Exception as exc:
            last_error = f"{type(exc).__name__}: {exc}"
            time.sleep(0.25)
    raise RuntimeError(f"P2 target window was not ready within {wait_seconds:.1f}s: {last_error}")


def _wait_for_operator_target_foreground(
    target: WindowInfo,
    *,
    wait_seconds: float = 20.0,
    settle_seconds: float = 0.75,
    window_service: WindowService | None = None,
    monotonic_fn: Any = time.monotonic,
    sleep_fn: Any = time.sleep,
) -> WindowInfo:
    """Require the exact capture target to be visible before live capture starts.

    MSS window-client capture is screen-pixel based and therefore occlusion
    sensitive.  The ARM phrase is typed into the launcher, which necessarily
    brings the launcher in front of the browser.  Starting the canonical run
    immediately can hide the small player marker behind the launcher and make
    the first valid SceneState look like a missing-player failure.

    This is an operator-presence admission handshake only: it sends no input,
    captures no frame, changes no Blueprint fact and owns no product behavior.
    The Saved Blueprint and unique Runner still perform every observation,
    semantic correction and post-action verification.
    """

    service = window_service or WindowService()
    expected_hwnd = int(target.hwnd)
    deadline = float(monotonic_fn()) + max(1.0, float(wait_seconds))
    last_foreground = "<none>"
    while float(monotonic_fn()) < deadline:
        current = service.foreground_window()
        if current is not None:
            last_foreground = f"{current.title} [{current.hwnd_hex}]"
            if int(current.hwnd) == expected_hwnd and not service.is_window_minimized(expected_hwnd):
                sleep_fn(max(0.0, float(settle_seconds)))
                confirmed = service.foreground_window()
                if confirmed is not None and int(confirmed.hwnd) == expected_hwnd:
                    return confirmed
        sleep_fn(0.10)
    raise RuntimeError(
        "P2 exact target did not become the foreground window after arming; "
        f"expected={target.title} [{target.hwnd_hex}] last_foreground={last_foreground}"
    )


def _write_payload(payload: Mapping[str, Any], output_dir: Path, *, stem: str) -> dict[str, str]:
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / f"{stem}.json"
    text_path = output_dir / f"{stem}.txt"
    json_path.write_text(json.dumps(_jsonable(payload), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    text_path.write_text(render_text(payload), encoding="utf-8")
    return {"json": str(json_path), "text": str(text_path)}


def run_real_product(
    root: str | Path | None = None,
    *,
    open_target: bool = False,
    operator_confirmed: bool = False,
    wait_seconds: float = 45.0,
) -> dict[str, Any]:
    root_path = _root(root)
    project_path = root_path / V4320_P2_PROJECT
    target_path = root_path / V4320_P2_TARGET
    output_path = root_path / V4320_P2_OUTPUT

    if platform.system().lower() != "windows":
        raise RuntimeError("P2 real product proof currently requires Windows")
    if open_target:
        webbrowser.open(target_path.resolve().as_uri() + f"?run={int(time.time() * 1000)}", new=1, autoraise=True)
        print("Opened the local P2 continuous movement target.")
    print("Maximize the browser and click the movement board once so it receives A/D input.")
    target = _wait_for_target(project_path, wait_seconds=wait_seconds)
    print(f"Resolved exact target: {target.title} [{target.hwnd_hex}] {target.client_rect.width}x{target.client_rect.height}")

    if not operator_confirmed:
        phrase = input(f"Type {V4320_P2_ARM_PHRASE!r} to arm this bounded continuous run: ").strip()
        if phrase != V4320_P2_ARM_PHRASE:
            raise RuntimeError("P2 operator arm phrase did not match; no run was started")

    print(
        "Armed. Click the P2 movement board now; the run starts only after the exact browser "
        "window is foreground and the launcher no longer occludes its pixels."
    )
    foreground_target = _wait_for_operator_target_foreground(
        target,
        wait_seconds=min(30.0, max(8.0, float(wait_seconds))),
    )
    print(f"Foreground confirmed: {foreground_target.title} [{foreground_target.hwnd_hex}]")

    outcome = CanonicalApplicationRunService().run(
        _request(
            project_path,
            run_id=f"p2-real-{uuid.uuid4().hex[:16]}",
            authorized=True,
            skip_wait=False,
        )
    )
    proof = _proof(outcome)
    proof.update(
        {
            "schema": V4320_P2_SCHEMA,
            "contract": V4320_P2_CONTRACT,
            "validation_tier": "T5 real continuous task",
            "target_preflight": {
                "hwnd": int(target.hwnd),
                "title": target.title,
                "client_rect": list(target.client_rect.to_xywh()) if target.client_rect else None,
                "dpi": int(target.dpi),
                "operator_foreground_confirmed": True,
                "foreground_hwnd": int(foreground_target.hwnd),
                "capture_occlusion_sensitive": True,
            },
        }
    )
    proof["ok"] = _proof_ok(proof)
    proof["product_seal_candidate"] = bool(proof["ok"])
    proof["full_local_regression_required"] = True
    proof["outputs"] = _write_payload(proof, output_path, stem="p2_real_product_proof")
    return proof


def render_text(payload: Mapping[str, Any]) -> str:
    lines = [
        "Automation Studio V4.320 P2 Continuous Stateful Real Product Closure",
        "=====================================================================",
        f"Schema: {payload.get('schema', '')}",
        f"Contract: {payload.get('contract', '')}",
        f"OK: {payload.get('ok')}",
    ]
    if "scenarios" in payload:
        scenarios = list(payload.get("scenarios", []) or [])
        lines.append(f"Scenarios: {sum(1 for item in scenarios if item.get('ok'))}/{len(scenarios)}")
        lines.extend(f"[{'OK' if item.get('ok') else 'FAIL'}] {item.get('name', '')}" for item in scenarios)
    else:
        controller = dict(payload.get("controller_result", {}) or {})
        lines.extend(
            [
                f"Visited: {payload.get('visited', [])}",
                f"Controller reason: {controller.get('reason', '')}",
                f"Ticks/actions: {controller.get('ticks', 0)}/{controller.get('atomic_action_count', 0)}",
                (
                    "Observations direct/reused: "
                    f"{controller.get('direct_observation_count', 0)}/"
                    f"{controller.get('reused_post_action_scene_count', 0)}"
                ),
                f"Controller elapsed: {controller.get('elapsed_ms', 0)} ms",
                f"Final distance: {controller.get('final_distance')}",
            ]
        )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--real", action="store_true")
    parser.add_argument("--open-target", action="store_true")
    parser.add_argument("--operator-confirmed", action="store_true")
    parser.add_argument("--wait-seconds", type=float, default=45.0)
    args = parser.parse_args(argv)
    try:
        report = (
            run_real_product(
                open_target=bool(args.open_target),
                operator_confirmed=bool(args.operator_confirmed),
                wait_seconds=float(args.wait_seconds),
            )
            if args.real
            else build_report()
        )
    except Exception as exc:
        report = {
            "schema": V4320_P2_SCHEMA,
            "contract": V4320_P2_CONTRACT,
            "ok": False,
            "error": f"{type(exc).__name__}: {exc}",
        }
    if args.json:
        print(json.dumps(_jsonable(report), ensure_ascii=False, indent=2))
    else:
        print(render_text(report), end="")
        if report.get("error"):
            print(f"Error: {report['error']}")
    return 0 if report.get("ok") is True else 1


if __name__ == "__main__":
    raise SystemExit(main())
