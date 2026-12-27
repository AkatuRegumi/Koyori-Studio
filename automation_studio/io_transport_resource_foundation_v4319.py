from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path
from typing import Any, Callable, Mapping

from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.blueprint_v2.serializer import load_blueprint_v2
from automation_studio.canonical_bound_target_real_closure_p1a_v4316 import build_report as build_p1a_report
from automation_studio.io_transport_resources import (
    CAPTURE_TRANSPORT_SCHEMA,
    IO_TRANSPORT_FOUNDATION_CONTRACT,
    OUTPUT_TRANSPORT_SCHEMA,
    CaptureProviderRegistry,
    CaptureTransportResource,
    IOTransportContractError,
    OutputTransportResource,
    preflight_output_transport,
)
from automation_studio.nodes.builtin import default_registry
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.services.input_service import InputService
from automation_studio.supervised_broad_desktop_io_admission_p1b_v4317 import build_report as build_p1b_report
from automation_studio.supervised_broad_desktop_real_product_closure_p1c_v4318 import build_report as build_p1c_report

V4319_IO_TRANSPORT_SCHEMA = "v4319_io_transport_resource_foundation_report_v0_1"
V4319_IO_TRANSPORT_CONTRACT = IO_TRANSPORT_FOUNDATION_CONTRACT
V4319_IO_TRANSPORT_OUTPUT = "runs/latest/v4319_io_transport_resource_foundation"

P1A_PROJECT = "examples/p1a_bound_target_browser_scroll_v4316.blueprint_v2.json"
P1B_PROJECT = "examples/p1b_supervised_broad_desktop_io_v4317.blueprint_v2.json"
P1C_PROJECT = "examples/p1c_supervised_broad_desktop_real_goal_v4318.blueprint_v2.json"


def _root(root: str | Path | None = None) -> Path:
    return Path(root or Path(__file__).resolve().parents[1]).resolve()


def _scenario(name: str, fn: Callable[[], Mapping[str, Any]]) -> dict[str, Any]:
    try:
        detail = dict(fn())
        return {"name": name, "ok": bool(detail.pop("ok", True)), "detail": detail}
    except Exception as exc:
        return {
            "name": name,
            "ok": False,
            "detail": {"exception_type": type(exc).__name__, "exception": str(exc)},
        }


def _compiled_nodes(root: Path, project: str) -> list[Any]:
    return list(compile_saved_blueprint_product(root / project).plan.nodes)


def _normal_saved_resources(root: Path) -> dict[str, Any]:
    expectations = {
        P1A_PROJECT: {"capture_transport", "output_transport"},
        P1B_PROJECT: {"output_transport"},
        P1C_PROJECT: {"capture_transport", "output_transport"},
    }
    found: dict[str, list[str]] = {}
    for rel, required in expectations.items():
        project = load_blueprint_v2(root / rel)
        types = {str(item.resource_type or "") for item in project.resources}
        if not required.issubset(types):
            raise AssertionError(f"{rel} missing transport resources: {sorted(required - types)}")
        found[rel] = sorted(types.intersection(required))
    return {"ok": True, "projects": found}


def _compiler_exact_bindings(root: Path) -> dict[str, Any]:
    p1a = _compiled_nodes(root, P1A_PROJECT)
    p1b = _compiled_nodes(root, P1B_PROJECT)
    p1c = _compiled_nodes(root, P1C_PROJECT)
    p1a_scene = next(item for item in p1a if item.id == "scene_source")
    p1a_action = next(item for item in p1a if item.id == "verified")
    p1c_scene = next(item for item in p1c if item.id == "scene")
    p1c_actions = [item for item in p1c if item.id in {"mouse_move", "mouse_click"}]
    p1b_inputs = [item for item in p1b if str(item.op or "") in {
        "mouse_move", "mouse_click", "double_click_target", "mouse_down", "mouse_up",
        "press_target", "drag_target", "scroll_target", "key_press", "key_down", "key_up",
        "hotkey", "key_sequence", "type_text",
    }]
    assert p1a_scene.params["capture_transport_id"] == "capture_transport:p1a_mss_window"
    assert p1a_action.params["output_transport_id"] == "output_transport:p1a_bound_foreground"
    assert p1c_scene.params["capture_transport_id"] == "capture_transport:p1c_mss_virtual_desktop"
    assert {item.params["output_transport_id"] for item in p1c_actions} == {"output_transport:p1c_foreground"}
    assert p1b_inputs and {item.params["output_transport_id"] for item in p1b_inputs} == {"output_transport:p1b_bound_foreground"}
    return {
        "ok": True,
        "p1a_capture": p1a_scene.params["compiled_capture_transport"],
        "p1a_output": p1a_action.params["compiled_output_transport"],
        "p1b_output_consumer_count": len(p1b_inputs),
        "p1c_capture": p1c_scene.params["compiled_capture_transport"],
        "p1c_output_consumer_count": len(p1c_actions),
    }


def _registry_and_input_service() -> dict[str, Any]:
    capture = CaptureProviderRegistry.default().available()
    capture_ids = {item["provider_id"] for item in capture}
    assert capture_ids == {"mss_window_client", "wgc_window", "native_wgc_gpu_surface", "native_dxgi_gpu_surface", "mss_virtual_desktop"}
    service = InputService()
    output_ids = {item["backend_id"] for item in service.available_backends()}
    assert {"dry_run", "activate_foreground_pyautogui", "foreground_pyautogui", "bound_foreground_pyautogui"}.issubset(output_ids)
    transport = OutputTransportResource(
        transport_id="output_transport:registry_proof",
        backend_id="foreground_pyautogui",
    )
    spec = preflight_output_transport(
        transport,
        input_service=service,
        actions=("mouse_move", "mouse_click", "key_press", "type_text"),
        real_requested=True,
        window_binding_present=False,
    )
    assert spec["backend_id"] == "foreground_pyautogui"
    return {"ok": True, "capture_providers": capture, "output_backends": service.available_backends()}


def _legacy_policy_annotation_cannot_override_explicit_transport(root: Path) -> dict[str, Any]:
    project = copy.deepcopy(load_blueprint_v2(root / P1A_PROJECT))
    policy = next(item for item in project.resources if item.resource_type == "input_execution_policy")
    policy.value["backend"] = "bound_foreground_pyautogui"
    explicit = next(item for item in project.resources if item.resource_type == "output_transport")
    explicit.value["backend_id"] = "foreground_pyautogui"
    plan = compile_blueprint_v2_to_runtime_plan(
        project,
        default_registry(),
        source_path=root / P1A_PROJECT,
    )
    compiled = plan.node_map()["verified"].params["compiled_output_transport"]
    assert compiled["backend_id"] == "foreground_pyautogui"
    assert policy.value["backend"] == "bound_foreground_pyautogui"
    return {
        "ok": True,
        "legacy_annotation": policy.value["backend"],
        "effective_backend_id": compiled["backend_id"],
        "explicit_output_transport_only": True,
    }


def _unsupported_provider_fails_closed() -> dict[str, Any]:
    transport = CaptureTransportResource(
        transport_id="capture_transport:unsupported",
        provider_id="missing_provider",
    )
    try:
        CaptureProviderRegistry.default().preflight(
            transport,
            source_kind="window_client",
            coordinate_space="window_client",
        )
    except IOTransportContractError as exc:
        assert exc.code == "TRANSPORT_PROVIDER_UNAVAILABLE"
        return {"ok": True, "code": exc.code, "detail": exc.detail}
    raise AssertionError("unsupported capture provider did not fail closed")


def _coordinate_mismatch_fails_closed() -> dict[str, Any]:
    transport = CaptureTransportResource(
        transport_id="capture_transport:coordinate_mismatch",
        provider_id="mss_virtual_desktop",
    )
    try:
        CaptureProviderRegistry.default().preflight(
            transport,
            source_kind="virtual_desktop",
            coordinate_space="window_client",
        )
    except IOTransportContractError as exc:
        assert exc.code == "TRANSPORT_COORDINATE_SPACE_MISMATCH"
        return {"ok": True, "code": exc.code, "detail": exc.detail}
    raise AssertionError("coordinate-space mismatch did not fail closed")


def _equivalence(name: str, report: Mapping[str, Any]) -> dict[str, Any]:
    payload = dict(report)
    if payload.get("ok") is not True:
        raise AssertionError(f"{name} deterministic product report failed")
    return {
        "ok": True,
        "schema": payload.get("schema"),
        "contract": payload.get("contract"),
        "scenario_count": len(payload.get("scenarios", []) or []),
    }


def build_report(root: str | Path | None = None) -> dict[str, Any]:
    base = _root(root)
    scenarios = [
        _scenario("normal_saved_blueprint_transport_resources", lambda: _normal_saved_resources(base)),
        _scenario("standard_compiler_preserves_exact_transport_bindings", lambda: _compiler_exact_bindings(base)),
        _scenario("capture_registry_and_input_service_are_host_owned", _registry_and_input_service),
        _scenario("legacy_policy_annotation_cannot_override_explicit_output_transport", lambda: _legacy_policy_annotation_cannot_override_explicit_transport(base)),
        _scenario("unsupported_capture_provider_fails_before_runner", _unsupported_provider_fails_closed),
        _scenario("capture_coordinate_space_mismatch_fails_closed", _coordinate_mismatch_fails_closed),
        _scenario("p1a_equivalence", lambda: _equivalence("P1A", build_p1a_report(base))),
        _scenario("p1b_equivalence", lambda: _equivalence("P1B", build_p1b_report())),
        _scenario("p1c_equivalence", lambda: _equivalence("P1C", build_p1c_report(base))),
    ]
    ok = all(item["ok"] for item in scenarios)
    return {
        "schema": V4319_IO_TRANSPORT_SCHEMA,
        "contract": V4319_IO_TRANSPORT_CONTRACT,
        "ok": ok,
        "primary_state_delta": (
            "Normal Saved Blueprints bind backend-neutral CaptureTransport and OutputTransport resources; "
            "the standard compiler preserves exact bindings and canonical product materialization resolves "
            "them through host-owned provider registries without changing the unique Runner."
        ),
        "resources": {
            "capture_schema": CAPTURE_TRANSPORT_SCHEMA,
            "output_schema": OUTPUT_TRANSPORT_SCHEMA,
            "silent_fallback": False,
            "policy_backend_authority": "explicit_output_transport_only",
        },
        "scenarios": scenarios,
        "scenario_count": len(scenarios),
        "passed": sum(1 for item in scenarios if item["ok"]),
        "failed": sum(1 for item in scenarios if not item["ok"]),
        "architecture": {
            "saved_blueprint_v2": True,
            "standard_compiler": True,
            "runtime_plan": True,
            "unique_runner": True,
            "second_runner": False,
            "qt_orchestration": False,
            "capture_provider_business_orchestration": False,
            "output_dispatcher": "InputService",
        },
    }


def _print_report(report: Mapping[str, Any]) -> None:
    print("Automation Studio V4.319.0 I/O Transport Resource Foundation")
    print("=" * 78)
    print(f"Schema: {report.get('schema')}")
    print(f"Contract: {report.get('contract')}")
    print(f"OK: {report.get('ok')}")
    print(f"Scenarios: {report.get('passed')}/{report.get('scenario_count')}")
    for item in report.get("scenarios", []) or []:
        print(f"  [{'PASS' if item.get('ok') else 'FAIL'}] {item.get('name')}")
        if not item.get("ok"):
            print("    " + str(item.get("detail")))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default=None)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    report = build_report(args.root)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        _print_report(report)
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
