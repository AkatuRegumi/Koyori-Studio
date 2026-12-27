from __future__ import annotations

import argparse
import json
from pathlib import Path
from types import SimpleNamespace
import time
from typing import Any, Mapping
import webbrowser

from automation_studio.blueprint_runtime_product import RuntimeServiceBundle, compile_saved_blueprint_product
from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
    CanonicalApplicationRunRequest,
    CanonicalApplicationRunService,
)
from automation_studio.nodes.builtin import default_registry
from automation_studio.runtime_plan.capture_contract import FrameSnapshot
from automation_studio.services.input_service import InputResult, InputService

V4318_P1C_SCHEMA = "v4318_p1c_supervised_broad_desktop_real_product_closure_report_v0_1"
V4318_P1C_CONTRACT = (
    "normal_saved_blueprint_dynamic_virtual_desktop_perception_fresh_action_target_"
    "bounded_mouse_goal_newer_real_frame_verification_terminal_cleanup_v0_1"
)
V4318_P1C_PROJECT = "examples/p1c_supervised_broad_desktop_real_goal_v4318.blueprint_v2.json"
V4318_P1C_TARGET = "examples/p1c_broad_desktop_dynamic_target_v4318.html"
V4318_P1C_OUTPUT = "runs/latest/v4318_p1c_broad_desktop_real_closure"
V4318_P1C_ARM_PHRASE = "ARM P1C"
V4318_P1C_WINDOW_TITLE = "Automation Studio P1C Dynamic Desktop Target"


def _root(root: str | Path | None = None) -> Path:
    return Path(root or Path(__file__).resolve().parents[1]).resolve()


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


class _DeterministicWorld:
    def __init__(self, *, target_visible: bool = True) -> None:
        self.success = False
        self.target_visible = bool(target_visible)
        self.capture_count = 0
        self.requests: list[Any] = []


class _DeterministicVirtualDesktopProvider:
    provider_id = "p1c_deterministic_virtual_desktop"

    def __init__(self, world: _DeterministicWorld) -> None:
        self.world = world

    def capture_frame(self, *, region: Any = None, frame_id: int = 1) -> SimpleNamespace:
        if region not in (None, (), []):
            raise ValueError("deterministic P1C provider expects full virtual desktop")
        width, height = 640, 360
        origin_x, origin_y = -400, 50
        pixels = bytearray(width * height * 4)
        if self.world.success:
            pixels[:] = bytes((255, 92, 32, 255)) * (width * height)
        else:
            pixels[:] = bytes((24, 17, 17, 255)) * (width * height)
            if self.world.target_visible:
                for y in range(120, 220):
                    for x in range(250, 350):
                        offset = (y * width + x) * 4
                        pixels[offset:offset + 4] = bytes((95, 220, 38, 255))
        self.world.capture_count += 1
        frame = FrameSnapshot(
            width=width,
            height=height,
            pixel_format="BGRA",
            data=bytes(pixels),
            bytes_per_line=width * 4,
            frame_id=int(frame_id),
            timestamp="2026-07-29T00:00:00+00:00",
            source="p1c_deterministic_virtual_desktop",
            provider_id=self.provider_id,
            coordinate_space="screen",
            region=(origin_x, origin_y, width, height),
            metadata={"deterministic_p1c": True, "backend_generation": 1, "device_generation": 1},
        )
        return SimpleNamespace(ok=True, captured=True, frame=frame, error="")


class _DeterministicInputService:
    def __init__(self, world: _DeterministicWorld) -> None:
        self.world = world

    def backend_spec(self, backend_id: str):
        return InputService().backend_spec(backend_id)

    def preflight_backend_transport_settings(self, backend_id: str, settings):
        return InputService().preflight_backend_transport_settings(backend_id, settings)

    def execute(self, request: Any) -> InputResult:
        self.world.requests.append(request)
        if str(getattr(request, "action", "") or "") == "mouse_click":
            self.world.success = True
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
            dry_run=False,
            requires_foreground=False,
            foreground_activated=False,
            safety_confirmed=True,
            real_input_enabled=True,
            metadata={"deterministic_recording_only": True},
        )


class _DeterministicApplicationService(CanonicalApplicationRunService):
    def __init__(self, *, target_visible: bool = True) -> None:
        super().__init__()
        self.world = _DeterministicWorld(target_visible=target_visible)
        self.capture_provider = _DeterministicVirtualDesktopProvider(self.world)
        self.input_service = _DeterministicInputService(self.world)

    def _build_application_services(self, request: CanonicalApplicationRunRequest) -> RuntimeServiceBundle:
        return RuntimeServiceBundle(
            mss_capture_provider=self.capture_provider,
            input_service=self.input_service,
            input_now_ms=lambda: int(time.time() * 1000),
            input_sleep_fn=lambda _seconds: None,
        )


def _request(project_path: str | Path, *, run_id: str, authorized: bool = True, skip_wait: bool = True) -> CanonicalApplicationRunRequest:
    return CanonicalApplicationRunRequest(
        project_path=project_path,
        max_steps=80,
        run_timeout_ms=20_000,
        skip_wait=bool(skip_wait),
        execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
        operator_confirmed_real_input=bool(authorized),
        emergency_stop_armed=bool(authorized),
        human_takeover_priority=bool(authorized),
        requested_run_id=run_id,
        source_surface="p1c_supervised_broad_desktop_real_product",
        event_retention=192,
    )


def _scenario(name: str, ok: bool, **evidence: Any) -> dict[str, Any]:
    return {"name": name, "ok": bool(ok), "evidence": _jsonable(evidence)}


def _proof(outcome: Any, requests: list[Any] | None = None) -> dict[str, Any]:
    result = getattr(outcome, "result", None)
    outputs = dict(getattr(result, "data_outputs", {}) or {}) if result is not None else {}
    target = dict(outputs.get("dynamic_target", {}).get("target", {}) or {})
    condition = dict(outputs.get("success_condition", {}) or {})
    input_diag = dict(outcome.service_diagnostics.get("supervised_desktop_io", {}) or {})
    capture_diag = dict(outcome.service_diagnostics.get("capture_backend_product", {}) or {})
    request_rows = []
    for item in list(requests or []):
        request_rows.append(
            {
                "action": str(getattr(item, "action", "") or ""),
                "x": getattr(item, "x", None),
                "y": getattr(item, "y", None),
                "coordinate_space": str(getattr(item, "coordinate_space", "") or ""),
                "backend": str(getattr(item, "backend", "") or ""),
            }
        )
    return {
        "receipt": outcome.receipt.to_dict(),
        "visited": list(getattr(result, "visited", []) or []) if result is not None else [],
        "error": str(getattr(result, "error", "") or "") if result is not None else "",
        "dynamic_target": target,
        "success_condition": condition,
        "input_requests": request_rows,
        "input_runtime": input_diag,
        "capture_runtime": capture_diag,
    }


def build_report(root: str | Path | None = None) -> dict[str, Any]:
    project_path = _root(root) / V4318_P1C_PROJECT
    target_path = _root(root) / V4318_P1C_TARGET
    compiled = compile_saved_blueprint_product(project_path)
    plan = compiled.plan
    scenarios: list[dict[str, Any]] = []

    scenarios.append(
        _scenario(
            "normal_saved_blueprint_compiles_through_standard_compiler",
            plan.meta.get("compiler") == "blueprint_v2_to_runtime_plan"
            and plan.meta.get("product_path") == "saved_blueprint_v2_to_runtime_plan_to_unique_runner"
            and plan.meta.get("runtime_plan_handbuilt") is False,
            source=str(compiled.source_path),
            product_path=plan.meta.get("product_path"),
            runtime_node_count=len(plan.nodes),
        )
    )

    scene = next(node for node in plan.nodes if node.id == "scene")
    compiled_source = dict(scene.params.get("compiled_capture_source", {}) or {})
    scenarios.append(
        _scenario(
            "virtual_desktop_capture_source_is_saved_and_requires_no_window_binding",
            compiled_source.get("source_kind") == "virtual_desktop"
            and compiled_source.get("coordinate_space") == "screen"
            and not dict(scene.params.get("compiled_window_binding", {}) or {})
            and dict(scene.params.get("compiled_capture_transport", {}) or {}).get("provider_id") == "mss_virtual_desktop",
            compiled_capture_source=compiled_source,
            compiled_capture_transport=scene.params.get("compiled_capture_transport", {}),
            compiled_window_binding=scene.params.get("compiled_window_binding", {}),
        )
    )

    registry = default_registry()
    scenarios.append(
        _scenario(
            "dynamic_scene_target_and_scene_path_condition_are_normal_authorable_nodes",
            registry.has("target.from_scene_state")
            and registry.has("logic.scene_state_path_condition")
            and any(node.op == "target_from_scene_state" for node in plan.nodes)
            and any(node.op == "scene_state_path_condition" for node in plan.nodes),
            target_spec=registry.get("target.from_scene_state").to_dict(),
            condition_spec=registry.get("logic.scene_state_path_condition").to_dict(),
        )
    )

    service = _DeterministicApplicationService()
    outcome = service.run(_request(project_path, run_id="v4318-p1c-deterministic"))
    proof = _proof(outcome, service.world.requests)
    target = dict(proof.get("dynamic_target", {}) or {})
    requests = list(proof.get("input_requests", []) or [])
    scenarios.append(
        _scenario(
            "canonical_application_service_completes_dynamic_observe_move_click_observe_goal",
            outcome.receipt.ok is True
            and outcome.receipt.runner_started is True
            and proof.get("visited") == [
                "start", "gate", "scene", "success_condition", "dynamic_target",
                "mouse_move", "mouse_click", "wait", "gate", "scene", "success_condition", "done",
            ]
            and [item.get("action") for item in requests] == ["mouse_move", "mouse_click"]
            and proof.get("success_condition", {}).get("result") is True,
            proof=proof,
        )
    )

    scenarios.append(
        _scenario(
            "action_coordinates_derive_from_observed_pixels_and_virtual_desktop_origin",
            target.get("x") == -100
            and target.get("y") == 219
            and target.get("coordinate_space") == "screen"
            and target.get("source_kind") == "scene_state_dynamic_target"
            and target.get("metadata", {}).get("frame_id") == "1"
            and all(item.get("x") == -100 and item.get("y") == 219 for item in requests),
            target=target,
            requests=requests,
            saved_blueprint_has_fixed_action_coordinates=False,
        )
    )

    capture_diag = dict(proof.get("capture_runtime", {}) or {})
    input_diag = dict(proof.get("input_runtime", {}) or {})
    scenarios.append(
        _scenario(
            "newer_frame_verifies_success_and_terminal_cleanup_is_clean",
            capture_diag.get("provider", {}).get("capture_count") == 2
            and input_diag.get("action_count") == 2
            and input_diag.get("input_clean") is True
            and input_diag.get("closed") is True
            and capture_diag.get("closed") is True
            and capture_diag.get("provider", {}).get("full_virtual_desktop") is True,
            capture_runtime=capture_diag,
            input_runtime=input_diag,
        )
    )

    unauthorized = _DeterministicApplicationService().run(
        _request(project_path, run_id="v4318-p1c-no-auth", authorized=False)
    )
    scenarios.append(
        _scenario(
            "missing_operator_authorization_fails_before_runner",
            unauthorized.receipt.ok is False
            and unauthorized.receipt.runner_started is False
            and unauthorized.receipt.phase == "materialization",
            receipt=unauthorized.receipt.to_dict(),
        )
    )

    missing_target_service = _DeterministicApplicationService(target_visible=False)
    missing_target = missing_target_service.run(
        _request(project_path, run_id="v4318-p1c-no-target")
    )
    missing_proof = _proof(missing_target, missing_target_service.world.requests)
    scenarios.append(
        _scenario(
            "missing_dynamic_target_fails_closed_without_input_dispatch",
            missing_target.receipt.ok is True
            and "failed" in missing_proof.get("visited", [])
            and len(missing_target_service.world.requests) == 0
            and missing_proof.get("input_runtime", {}).get("input_clean") is True,
            proof=missing_proof,
        )
    )

    target_text = target_path.read_text(encoding="utf-8")
    no_hidden_api = all(token not in target_text for token in ("fetch(", "XMLHttpRequest", "WebSocket", "postMessage(", "ipc", "successApi"))
    all_ok = all(item["ok"] for item in scenarios)
    return {
        "schema": V4318_P1C_SCHEMA,
        "contract": V4318_P1C_CONTRACT,
        "ok": all_ok,
        "scenarios": scenarios,
        "scenario_count": len(scenarios),
        "passed_count": sum(1 for item in scenarios if item["ok"]),
        "target_has_no_hidden_product_success_api": no_hidden_api,
        "boundaries": {
            "saved_blueprint_standard_compiler_unique_runner": True,
            "dynamic_perception": True,
            "hardcoded_action_coordinates": False,
            "hidden_target_api": False,
            "second_runner": False,
            "qt_orchestration": False,
            "provider_business_orchestration": False,
            "real_product_proof_pending_operator": True,
        },
    }


def render_text(payload: Mapping[str, Any]) -> str:
    lines = [
        "Automation Studio V4.318 P1C Supervised Broad-desktop Real Product Closure",
        "============================================================================",
        f"Schema: {payload.get('schema', '')}",
        f"Contract: {payload.get('contract', '')}",
        f"OK: {payload.get('ok')}",
        f"Scenarios: {payload.get('passed_count', 0)}/{payload.get('scenario_count', 0)}",
    ]
    for item in list(payload.get("scenarios", []) or []):
        lines.append(f"[{'OK' if item.get('ok') else 'FAIL'}] {item.get('name', '')}")
    return "\n".join(lines) + "\n"


def _write_payload(payload: Mapping[str, Any], output_dir: Path, *, stem: str) -> dict[str, str]:
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / f"{stem}.json"
    text_path = output_dir / f"{stem}.txt"
    json_path.write_text(json.dumps(_jsonable(payload), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    text_path.write_text(render_text(payload), encoding="utf-8")
    return {"json": str(json_path), "text": str(text_path)}


def run_real_product_proof(root: str | Path | None = None, *, output_dir: str | Path | None = None) -> dict[str, Any]:
    root_path = _root(root)
    project_path = root_path / V4318_P1C_PROJECT
    target_path = root_path / V4318_P1C_TARGET
    output_path = Path(output_dir or root_path / V4318_P1C_OUTPUT).resolve()

    if not target_path.is_file():
        raise FileNotFoundError(target_path)
    webbrowser.open(target_path.as_uri(), new=1, autoraise=True)
    print("Opened the local P1C dynamic desktop target.")
    print("Maximize the browser and keep the bright green OPEN TARGET button visible.")
    print("The Blueprint will find its screen position from virtual-desktop pixels; no pointer coordinates are saved.")
    armed = input(f"Type '{V4318_P1C_ARM_PHRASE}' to arm this bounded move+click run: ").strip()
    if armed != V4318_P1C_ARM_PHRASE:
        payload = {
            "schema": V4318_P1C_SCHEMA,
            "contract": V4318_P1C_CONTRACT,
            "ok": False,
            "terminal_reason": "operator_arm_phrase_rejected",
            "runner_started": False,
            "real_input": False,
        }
        payload["outputs"] = _write_payload(payload, output_path, stem="p1c_real_product_proof")
        return payload

    time.sleep(0.5)
    service = CanonicalApplicationRunService()
    outcome = service.run(
        _request(
            project_path,
            run_id=f"p1c-real-{int(time.time() * 1000)}",
            authorized=True,
            skip_wait=False,
        )
    )
    proof = _proof(outcome)
    target = dict(proof.get("dynamic_target", {}) or {})
    capture = dict(proof.get("capture_runtime", {}) or {})
    desktop_input = dict(proof.get("input_runtime", {}) or {})
    visited = list(proof.get("visited", []) or [])
    ok = bool(
        outcome.receipt.ok is True
        and outcome.receipt.runner_started is True
        and visited[-1:] == ["done"]
        and target.get("source_kind") == "scene_state_dynamic_target"
        and target.get("coordinate_space") == "screen"
        and desktop_input.get("action_count") == 2
        and desktop_input.get("real_input") is True
        and desktop_input.get("input_clean") is True
        and desktop_input.get("closed") is True
        and capture.get("provider", {}).get("capture_count", 0) >= 2
        and capture.get("closed") is True
        and proof.get("success_condition", {}).get("result") is True
    )
    payload = {
        "schema": V4318_P1C_SCHEMA,
        "contract": V4318_P1C_CONTRACT,
        "ok": ok,
        "target_window_title": V4318_P1C_WINDOW_TITLE,
        "normal_saved_blueprint": str(project_path),
        "dynamic_target": target,
        "proof": proof,
        "terminal_reason": outcome.receipt.terminal_reason,
        "runner_started": outcome.receipt.runner_started,
        "real_input": bool(desktop_input.get("real_input", False)),
        "hardcoded_action_coordinates": False,
        "hidden_target_api": False,
        "second_runner": False,
        "qt_orchestration": False,
    }
    payload["outputs"] = _write_payload(payload, output_path, stem="p1c_real_product_proof")
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="V4.318 P1C supervised broad-desktop real product closure")
    parser.add_argument("--root", default="")
    parser.add_argument("--output-dir", default="")
    parser.add_argument("--real", action="store_true", help="run the operator-armed real desktop proof")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if args.real:
        payload = run_real_product_proof(args.root or None, output_dir=args.output_dir or None)
    else:
        payload = build_report(args.root or None)
        if args.output_dir:
            payload["outputs"] = _write_payload(payload, Path(args.output_dir), stem="p1c_safe_focused_report")
    if args.json:
        print(json.dumps(_jsonable(payload), ensure_ascii=False, indent=2))
    else:
        print(render_text(payload), end="")
        if args.real and payload.get("outputs"):
            print(f"Output JSON: {payload['outputs']['json']}")
    return 0 if payload.get("ok") is True else 1


if __name__ == "__main__":
    raise SystemExit(main())
