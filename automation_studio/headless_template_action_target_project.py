from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from automation_studio.runtime_plan.capture_contract import FrameSnapshot
from automation_studio.runtime_plan.headless_screen_capture import SCREEN_MSS_HEADLESS_PROVIDER_ID
from automation_studio.runtime_plan.headless_template_probe import (
    HEADLESS_TEMPLATE_COORDINATE_CONTRACT,
    HEADLESS_TEMPLATE_COORDINATE_PARITY_GUARD,
)
from automation_studio.runtime_plan.headless_template_runtime import (
    GATED_HEADLESS_TEMPLATE_RUNTIME_ROUTING,
    analyze_gated_headless_template_runtime_routing,
    build_gated_headless_template_probe_executor,
)
from automation_studio.runtime_plan.headless_template_action_target import (
    HEADLESS_TEMPLATE_ACTION_TARGET_DRY_RUN_INTEGRATION,
    _focus_from_result,
    _jsonable,
)
from automation_studio.runtime_plan.runner import run_minimal_runtime_plan

HEADLESS_TEMPLATE_ACTION_TARGET_PROJECT_DRY_RUN_INTEGRATION = "headless_template_action_target_project_dry_run_v0_1"
HEADLESS_TEMPLATE_ACTION_TARGET_PROJECT_REPORT_SCHEMA = "headless_template_action_target_project_report_v0_1"
HEADLESS_TEMPLATE_ACTION_TARGET_PROJECT_JSON = "headless_template_action_target_project_dry_run.json"
HEADLESS_TEMPLATE_ACTION_TARGET_PROJECT_TXT = "headless_template_action_target_project_dry_run.txt"
HEADLESS_TEMPLATE_ACTION_TARGET_PROJECT_PLAN_JSON = "headless_template_action_target_project_runtime_plan.json"
HEADLESS_TEMPLATE_ACTION_TARGET_PROJECT_ASSET = "assets/headless_template_action_target_project_template.png"


def _write_project_demo_template_asset(project_path: Path) -> tuple[FrameSnapshot, dict[str, int], Path]:
    """Write the demo template asset and return the matching synthetic frame.

    The asset path is intentionally relative to the Blueprint v2 project so the
    normal create-demo/compile path remains ordinary project-level data, while
    this checker supplies only the test FrameSnapshot.
    """
    try:
        import cv2  # type: ignore
        import numpy as np  # type: ignore
    except Exception as exc:  # pragma: no cover
        raise RuntimeError(f"opencv/numpy unavailable: {exc}") from exc

    root = project_path.parent
    asset_path = root / HEADLESS_TEMPLATE_ACTION_TARGET_PROJECT_ASSET
    asset_path.parent.mkdir(parents=True, exist_ok=True)

    width, height = 128, 96
    region_x, region_y = 320, 180
    local_left, local_top = 41, 26
    template_w, template_h = 19, 15
    bgr = np.zeros((height, width, 3), dtype=np.uint8)
    bgr[:, :] = (16, 22, 35)
    bgr[local_top : local_top + template_h, local_left : local_left + template_w] = (60, 180, 230)
    bgr[local_top, local_left : local_left + template_w] = (240, 50, 20)
    bgr[local_top : local_top + template_h, local_left] = (20, 250, 60)
    template = bgr[local_top : local_top + template_h, local_left : local_left + template_w].copy()
    cv2.imwrite(str(asset_path), template)
    bgra = cv2.cvtColor(bgr, cv2.COLOR_BGR2BGRA)
    frame = FrameSnapshot(
        width=width,
        height=height,
        pixel_format="bgra8",
        data=bytes(bgra.tobytes()),
        bytes_per_line=width * 4,
        frame_id=1,
        source="synthetic_headless_template_action_target_project",
        provider_id=SCREEN_MSS_HEADLESS_PROVIDER_ID,
        coordinate_space="screen",
        region=(region_x, region_y, width, height),
        metadata={"no_qpixmap": True, "no_qimage": True, "no_qobject": True, "no_qt_capture_service": True},
    )
    expected = {
        "x": region_x + local_left + template_w // 2,
        "y": region_y + local_top + template_h // 2,
        "local_x": local_left + template_w // 2,
        "local_y": local_top + template_h // 2,
        "offset_x": region_x,
        "offset_y": region_y,
        "template_width": template_w,
        "template_height": template_h,
        "frame_width": width,
        "frame_height": height,
    }
    return frame, expected, asset_path


def ensure_headless_template_action_target_project_demo_assets(project_path: str | Path) -> dict[str, Any]:
    project = Path(project_path)
    frame, expected, asset_path = _write_project_demo_template_asset(project)
    return _jsonable({
        "schema_version": "headless_template_action_target_project_assets_v0_1",
        "integration": HEADLESS_TEMPLATE_ACTION_TARGET_PROJECT_DRY_RUN_INTEGRATION,
        "project_path": str(project),
        "asset_path": str(asset_path),
        "asset_exists": asset_path.exists(),
        "expected": expected,
        "frame": {
            "provider_id": frame.provider_id,
            "width": frame.width,
            "height": frame.height,
            "region": list(frame.region) if frame.region else [],
            "coordinate_space": frame.coordinate_space,
        },
    })


def build_headless_template_action_target_project_dry_run(
    *,
    project_path: str | Path,
    output_dir: str | Path = "runs/latest",
) -> dict[str, Any]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    project_file = Path(project_path)
    try:
        from automation_studio.blueprint_v2 import load_blueprint_v2
        from automation_studio.nodes import default_registry
        from automation_studio.runtime_plan import compile_blueprint_v2_to_runtime_plan, save_runtime_plan
        from automation_studio.runtime_plan.service_requirements import analyze_runtime_service_requirements, write_runtime_service_requirements
        from automation_studio.debug_artifacts import write_debug_artifacts
        from automation_studio.run_reports import write_run_reports
        from automation_studio.debug_preview import write_debug_preview
        from automation_studio.debug_surface_summary import (
            build_debug_surface_summary,
            write_debug_surface_summary,
        )
        from automation_studio.watcher_monitor_report import write_watcher_monitor_report

        frame, expected, asset_path = _write_project_demo_template_asset(project_file)
        project = load_blueprint_v2(project_file)
        registry = default_registry()
        plan = compile_blueprint_v2_to_runtime_plan(project, registry)
        plan_path = out / HEADLESS_TEMPLATE_ACTION_TARGET_PROJECT_PLAN_JSON
        save_runtime_plan(plan, plan_path)
        service_audit = analyze_runtime_service_requirements(plan, input_backend="dry_run", main_run=True, source_run_path="headless_template_action_target_project")
        write_runtime_service_requirements(service_audit, output_dir=out)
        routing = analyze_gated_headless_template_runtime_routing(
            plan,
            project_root=project_file.parent,
            input_backend="dry_run",
            main_run=True,
            service_audit=service_audit,
            require_real_capture_provider=False,
            source_run_path="headless_template_action_target_project",
        )
        executor = build_gated_headless_template_probe_executor(
            plan,
            project_root=project_file.parent,
            require_real_capture=False,
            allow_synthetic_fallback=True,
            frame_provider=lambda _request: frame,
            routing_report=routing,
        )
        result = run_minimal_runtime_plan(plan, probe_executor=executor, skip_wait=True)
        result.metadata = dict(getattr(result, "metadata", {}) or {})
        result.metadata.update({
            "headless_template_action_target_project_dry_run": HEADLESS_TEMPLATE_ACTION_TARGET_PROJECT_DRY_RUN_INTEGRATION,
            "headless_template_action_target_dry_run_integration": HEADLESS_TEMPLATE_ACTION_TARGET_DRY_RUN_INTEGRATION,
            "gated_headless_template_runtime_routing": GATED_HEADLESS_TEMPLATE_RUNTIME_ROUTING,
            "runtime_service_requirement_audit": service_audit,
        })
        debug_surface = build_debug_surface_summary(result, project_path=str(project_file))
        write_debug_artifacts(result, project_path=str(project_file), output_dir=out)
        write_run_reports(
            result,
            project_path=str(project_file),
            output_dir=out,
            debug_surface_summary=debug_surface,
        )
        write_debug_preview(result, project_path=str(project_file), output_dir=out)
        write_debug_surface_summary(
            result,
            project_path=str(project_file),
            output_dir=out,
            summary=debug_surface,
        )
        write_watcher_monitor_report(result, project_path=str(project_file), output_dir=out)

        focus = _focus_from_result(result)
        focus["schema_version"] = "headless_template_action_target_project_focus_v0_1"
        focus["project_integration"] = HEADLESS_TEMPLATE_ACTION_TARGET_PROJECT_DRY_RUN_INTEGRATION
        focus["project_path"] = str(project_file)
        focus["runtime_plan_path"] = str(plan_path)
        focus["asset_path"] = str(asset_path)
        errors: list[str] = []
        rec_center = focus.get("recognition_center", {}) if isinstance(focus.get("recognition_center"), dict) else {}
        target_xy = focus.get("target_xy", {}) if isinstance(focus.get("target_xy"), dict) else {}
        input_xy = focus.get("input_xy", {}) if isinstance(focus.get("input_xy"), dict) else {}
        for label, point in (("recognition_center", rec_center), ("target_xy", target_xy), ("input_xy", input_xy)):
            if int(point.get("x", -9999) or -9999) != int(expected["x"]) or int(point.get("y", -9999) or -9999) != int(expected["y"]):
                errors.append(f"{label} mismatch expected=({expected['x']},{expected['y']}) got=({point.get('x')},{point.get('y')})")
        if not bool(focus.get("input_dry_run", False)) or bool(focus.get("real_input_enabled", True)):
            errors.append("input result must be dry_run and real_input_enabled=False")
        if str(focus.get("input_backend", "")) != "dry_run":
            errors.append("input backend must remain dry_run")
        if str(focus.get("target_source_kind", "")) != "headless_template_match":
            errors.append("ActionTarget must identify source_kind=headless_template_match")
        if not bool(routing.get("routing_enabled", False)):
            errors.append("routing must be enabled for the project-level demo: " + str(routing.get("fallback_reason", "")))

        payload = {
            "schema_version": HEADLESS_TEMPLATE_ACTION_TARGET_PROJECT_REPORT_SCHEMA,
            "integration": HEADLESS_TEMPLATE_ACTION_TARGET_PROJECT_DRY_RUN_INTEGRATION,
            "base_integration": HEADLESS_TEMPLATE_ACTION_TARGET_DRY_RUN_INTEGRATION,
            "coordinate_guard": HEADLESS_TEMPLATE_COORDINATE_PARITY_GUARD,
            "coordinate_contract": HEADLESS_TEMPLATE_COORDINATE_CONTRACT,
            "gated_headless_runtime": GATED_HEADLESS_TEMPLATE_RUNTIME_ROUTING,
            "ok": bool(result.ok and not errors),
            "project_path": str(project_file),
            "runtime_plan_path": str(plan_path),
            "asset_path": str(asset_path),
            "expected": expected,
            "focus": focus,
            "visited": list(result.visited),
            "run_state": result.run_state,
            "run_control": dict(result.run_control),
            "routing": routing,
            "service_audit": service_audit,
            "recognition": dict(result.recognition_results.get("template_match", {})),
            "action_target": dict(result.action_targets.get("target_from_match", {})),
            "input_result": dict(result.input_results.get("click_target", {})),
            "errors": errors,
            "boundary": [
                "V4.20.8 promotes the V4.20.7 smoke into an ordinary Blueprint v2 project-level dry-run demo.",
                "The checker compiles the project, runs gated headless template_match on a synthetic FrameSnapshot, writes normal debug/report artifacts, and consumes the ActionTarget with input.click_target dry-run only.",
                "No real mouse click is executed; input backend remains dry_run and real_input_enabled=False.",
                "wait_template_match, color/multi-template, watcher/monitor vision, bound-window capture, YOLO/OCR and real input remain deferred.",
            ],
        }
    except Exception as exc:
        payload = {
            "schema_version": HEADLESS_TEMPLATE_ACTION_TARGET_PROJECT_REPORT_SCHEMA,
            "integration": HEADLESS_TEMPLATE_ACTION_TARGET_PROJECT_DRY_RUN_INTEGRATION,
            "ok": False,
            "project_path": str(project_file),
            "error": str(exc),
            "errors": [str(exc)],
            "boundary": ["V4.20.8 project-level dry-run check failed before validation completed."],
        }
    write_headless_template_action_target_project_report(payload, output_dir=out)
    return _jsonable(payload)


def check_headless_template_action_target_project_payload(payload: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if payload.get("schema_version") != HEADLESS_TEMPLATE_ACTION_TARGET_PROJECT_REPORT_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("integration") != HEADLESS_TEMPLATE_ACTION_TARGET_PROJECT_DRY_RUN_INTEGRATION:
        errors.append("integration marker mismatch")
    if not bool(payload.get("ok", False)):
        errors.append("payload not ok: " + (";".join(str(x) for x in payload.get("errors", []) or []) or str(payload.get("error", ""))))
    focus = payload.get("focus") if isinstance(payload.get("focus"), dict) else {}
    if focus.get("project_integration") != HEADLESS_TEMPLATE_ACTION_TARGET_PROJECT_DRY_RUN_INTEGRATION:
        errors.append("project focus integration marker missing")
    if not bool(focus.get("input_dry_run", False)):
        errors.append("input focus must be dry_run")
    if bool(focus.get("real_input_enabled", True)):
        errors.append("real input must remain disabled")
    if focus.get("target_coordinate_space") != "screen" or focus.get("input_coordinate_space") != "screen":
        errors.append("target/input coordinate_space must be screen")
    if focus.get("target_source_kind") != "headless_template_match":
        errors.append("target source must be headless_template_match")
    routing = payload.get("routing") if isinstance(payload.get("routing"), dict) else {}
    if not bool(routing.get("routing_enabled", False)):
        errors.append("routing must be enabled")
    return errors


def render_headless_template_action_target_project_text(payload: dict[str, Any]) -> str:
    focus = payload.get("focus") if isinstance(payload.get("focus"), dict) else {}
    exp = payload.get("expected") if isinstance(payload.get("expected"), dict) else {}
    rec = focus.get("recognition_center") if isinstance(focus.get("recognition_center"), dict) else {}
    tgt = focus.get("target_xy") if isinstance(focus.get("target_xy"), dict) else {}
    inp = focus.get("input_xy") if isinstance(focus.get("input_xy"), dict) else {}
    routing = payload.get("routing") if isinstance(payload.get("routing"), dict) else {}
    lines = [
        "Automation Studio Headless Template ActionTarget Project Dry-run v0.1",
        "====================================================================",
        f"Schema: {payload.get('schema_version', '')}",
        f"Integration: {payload.get('integration', '')}",
        f"Base integration: {payload.get('base_integration', '')}",
        f"OK: {payload.get('ok')}",
        f"Project: {payload.get('project_path', '')}",
        f"RuntimePlan: {payload.get('runtime_plan_path', '')}",
        f"Visited: {' -> '.join(str(x) for x in payload.get('visited', []) or []) or '-'}",
        f"Expected target: ({exp.get('x')},{exp.get('y')})",
        f"Recognition center: ({rec.get('x')},{rec.get('y')})",
        f"ActionTarget xy: ({tgt.get('x')},{tgt.get('y')}) source={focus.get('target_source_kind') or '-'} space={focus.get('target_coordinate_space') or '-'}",
        f"Input dry-run xy: ({inp.get('x')},{inp.get('y')}) backend={focus.get('input_backend') or '-'} dry_run={focus.get('input_dry_run')} real_input={focus.get('real_input_enabled')}",
        f"Provider: {focus.get('provider') or '-'} contract={focus.get('coordinate_contract') or '-'} route={focus.get('headless_runtime_route')}",
        f"Routing enabled: {routing.get('routing_enabled')} route_nodes={','.join(str(x) for x in routing.get('route_nodes', []) or []) or '-'} fallback={routing.get('fallback_reason') or '-'}",
        "Errors: " + ("; ".join(str(x) for x in payload.get("errors", []) or []) or "-"),
        "",
        "Boundary:",
    ]
    for item in payload.get("boundary", []) or []:
        lines.append(f"  - {item}")
    return "\n".join(lines).rstrip() + "\n"


def write_headless_template_action_target_project_report(payload: dict[str, Any], *, output_dir: str | Path = "runs/latest") -> dict[str, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / HEADLESS_TEMPLATE_ACTION_TARGET_PROJECT_JSON
    txt_path = out / HEADLESS_TEMPLATE_ACTION_TARGET_PROJECT_TXT
    json_path.write_text(json.dumps(_jsonable(payload), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    txt_path.write_text(render_headless_template_action_target_project_text(payload), encoding="utf-8")
    return {HEADLESS_TEMPLATE_ACTION_TARGET_PROJECT_JSON: json_path, HEADLESS_TEMPLATE_ACTION_TARGET_PROJECT_TXT: txt_path}
