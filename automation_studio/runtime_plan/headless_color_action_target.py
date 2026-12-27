from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .capture_contract import FrameSnapshot
from .headless_screen_capture import SCREEN_MSS_HEADLESS_PROVIDER_ID
from .headless_template_probe import HEADLESS_TEMPLATE_COORDINATE_PARITY_GUARD
from .models import RuntimeEdge, RuntimeInputBinding, RuntimeNode, RuntimePlan
from .runner import RuntimeProbeResult, RuntimeRunResult, _color_points_for_node, run_minimal_runtime_plan

HEADLESS_COLOR_ACTION_TARGET = "headless_color_action_target_dry_run_v0_1"
HEADLESS_COLOR_ACTION_TARGET_MISS = "headless_color_action_target_miss_safety_v0_1"
HEADLESS_COLOR_ACTION_TARGET_REPORT_SCHEMA = "headless_color_action_target_dry_run_report_v0_1"
HEADLESS_COLOR_ACTION_TARGET_MISS_REPORT_SCHEMA = "headless_color_action_target_miss_safety_report_v0_1"
HEADLESS_COLOR_ACTION_TARGET_JSON = "headless_color_action_target_dry_run.json"
HEADLESS_COLOR_ACTION_TARGET_TXT = "headless_color_action_target_dry_run.txt"
HEADLESS_COLOR_ACTION_TARGET_MISS_JSON = "headless_color_action_target_miss_safety.json"
HEADLESS_COLOR_ACTION_TARGET_MISS_TXT = "headless_color_action_target_miss_safety.txt"
HEADLESS_COLOR_POINT_COORDINATE_CONTRACT = "screen_point_from_frame_region_offset_v0_1"
_TARGET_COLOR_HEX = "#F0AA5A"  # RGB; synthetic frame stores BGR=(0x5A,0xAA,0xF0)
_MISS_COLOR_HEX = "#203040"


def _jsonable(value: Any) -> Any:
    try:
        json.dumps(value, ensure_ascii=False)
        return value
    except TypeError:
        if isinstance(value, dict):
            return {str(k): _jsonable(v) for k, v in value.items()}
        if isinstance(value, (list, tuple, set)):
            return [_jsonable(v) for v in value]
        if isinstance(value, Path):
            return str(value)
        if isinstance(value, bytes):
            return {"bytes": len(value)}
        return str(value)


def _display_xy(value: dict[str, Any]) -> str:
    if not isinstance(value, dict) or value.get("x") is None or value.get("y") is None:
        return "-"
    return f"({value.get('x')},{value.get('y')})"


def _hex_to_rgb(value: Any) -> tuple[int, int, int]:
    text = str(value or "").strip()
    if text.startswith("#"):
        text = text[1:]
    if len(text) == 3:
        text = "".join(ch * 2 for ch in text)
    if len(text) != 6:
        raise ValueError(f"invalid color hex={value!r}")
    return int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16)


def _make_assets(output_dir: Path) -> dict[str, Any]:
    try:
        import cv2  # type: ignore
        import numpy as np  # type: ignore
    except Exception as exc:  # pragma: no cover
        raise RuntimeError(f"opencv/numpy unavailable: {exc}") from exc

    output_dir.mkdir(parents=True, exist_ok=True)
    width, height = 128, 96
    region_x, region_y = 320, 180
    local_x, local_y = 50, 33
    rgb = _hex_to_rgb(_TARGET_COLOR_HEX)
    bgr = np.zeros((height, width, 3), dtype=np.uint8)
    bgr[:, :] = (15, 21, 34)
    bgr[local_y, local_x] = (rgb[2], rgb[1], rgb[0])
    # Add a small visual patch around the point; the contract still clicks the sample point itself.
    bgr[max(0, local_y - 1): local_y + 2, max(0, local_x - 1): local_x + 2] = (rgb[2], rgb[1], rgb[0])
    bgra = cv2.cvtColor(bgr, cv2.COLOR_BGR2BGRA)
    frame = FrameSnapshot(
        width=width,
        height=height,
        pixel_format="bgra8",
        data=bytes(bgra.tobytes()),
        bytes_per_line=width * 4,
        frame_id=1,
        source="synthetic_headless_color_action_target",
        provider_id=SCREEN_MSS_HEADLESS_PROVIDER_ID,
        coordinate_space="screen",
        region=(region_x, region_y, width, height),
        metadata={"no_qpixmap": True, "no_qimage": True, "no_qobject": True, "no_qt_capture_service": True},
    )
    expected = {
        "x": region_x + local_x,
        "y": region_y + local_y,
        "local_x": local_x,
        "local_y": local_y,
        "offset_x": region_x,
        "offset_y": region_y,
        "frame_width": width,
        "frame_height": height,
        "color": _TARGET_COLOR_HEX,
    }
    return {"frame": frame, "expected": expected, "assets_dir": output_dir}


def prepare_headless_color_action_target_assets(project_root: str | Path) -> dict[str, Any]:
    root = Path(project_root).resolve()
    assets = _make_assets(root / "assets")
    assets["project_root"] = root
    return assets


def _make_plan(*, expected: dict[str, Any], project_name: str, miss: bool = False) -> RuntimePlan:
    edges = [
        RuntimeEdge(id="e_start_color", kind="exec", src_node="start", src_port="success", dst_node="color_match", dst_port="in"),
        RuntimeEdge(id="e_color_success_target", kind="exec", src_node="color_match", src_port="success", dst_node="target_from_color", dst_port="in"),
        RuntimeEdge(id="e_color_failure_target", kind="exec", src_node="color_match", src_port="failure", dst_node="target_from_color", dst_port="in"),
        RuntimeEdge(id="e_target_click", kind="exec", src_node="target_from_color", src_port="success", dst_node="click_target", dst_port="in"),
        RuntimeEdge(id="e_target_safe", kind="exec", src_node="target_from_color", src_port="failure", dst_node="log_safe", dst_port="in"),
        RuntimeEdge(id="e_click_done", kind="exec", src_node="click_target", src_port="success", dst_node="log_done", dst_port="in"),
    ]
    color = _MISS_COLOR_HEX if miss else _TARGET_COLOR_HEX
    return RuntimePlan(
        project_name=project_name,
        entry_node="start",
        settings={"input_backend_default": "dry_run"},
        nodes=[
            RuntimeNode(id="start", op="noop"),
            RuntimeNode(id="color_match", op="color_match", params={"mock_x": int(expected["x"]), "mock_y": int(expected["y"]), "color": color, "tolerance": 4, "threshold": 0.99, "coordinate_space": "screen"}),
            RuntimeNode(
                id="target_from_color",
                op="target_from_recognition",
                params={"anchor": "center", "coordinate_space": "source", "require_match": True, "offset_x": 0, "offset_y": 0},
                input_bindings={"recognition": RuntimeInputBinding(port="recognition", source_node="color_match", source_port="result", source_type="recognition_result", edge_id="e_color_result_target")},
            ),
            RuntimeNode(id="click_target", op="mouse_click", params={"target_mode": "connected_action_target", "button": "left"}, input_bindings={"target": RuntimeInputBinding(port="target", source_node="target_from_color", source_port="target", source_type="action_target", edge_id="e_target_data_click")}),
            RuntimeNode(id="log_done", op="log", params={"message": "headless color_match action target dry-run ok"}),
            RuntimeNode(id="log_safe", op="log", params={"message": "headless color_match miss safety: no input executed"}),
        ],
        edges=edges,
    )


def _frame_to_bgr(frame: FrameSnapshot):
    try:
        import cv2  # type: ignore
        import numpy as np  # type: ignore
    except Exception as exc:  # pragma: no cover
        raise RuntimeError(f"opencv/numpy unavailable: {exc}") from exc
    fmt = str(frame.pixel_format or "bgra8").lower()
    channels = {"bgra8": 4, "rgba8": 4, "bgr8": 3, "rgb8": 3, "gray8": 1}.get(fmt)
    if channels is None:
        raise RuntimeError(f"unsupported pixel_format={frame.pixel_format}")
    arr = np.frombuffer(frame.data[: frame.width * frame.height * channels], dtype=np.uint8)
    arr = arr.reshape((frame.height, frame.width, channels)) if channels > 1 else arr.reshape((frame.height, frame.width))
    if fmt == "bgra8":
        return cv2.cvtColor(arr, cv2.COLOR_BGRA2BGR)
    if fmt == "rgba8":
        return cv2.cvtColor(arr, cv2.COLOR_RGBA2BGR)
    if fmt == "rgb8":
        return cv2.cvtColor(arr, cv2.COLOR_RGB2BGR)
    if fmt == "gray8":
        return cv2.cvtColor(arr, cv2.COLOR_GRAY2BGR)
    return arr


def _screen_to_local(frame: FrameSnapshot, x: int, y: int) -> tuple[int, int]:
    if frame.region is not None and str(frame.coordinate_space or "screen") == "screen":
        return int(x) - int(frame.region[0]), int(y) - int(frame.region[1])
    return int(x), int(y)


def _match_color(frame: FrameSnapshot, node: RuntimeNode, plan: RuntimePlan | None = None) -> RuntimeProbeResult:
    from .headless_color_probe import match_color_on_headless_frame
    return match_color_on_headless_frame(frame, node, plan)


class _Executor:
    def __init__(self, frame: FrameSnapshot) -> None:
        self.frame = frame

    def __call__(self, node: RuntimeNode, plan: RuntimePlan) -> RuntimeProbeResult:
        if str(node.op) != "color_match":
            return RuntimeProbeResult(False, False, f"headless color executor does not support op={node.op}")
        try:
            return _match_color(self.frame, node, plan)
        except Exception as exc:
            return RuntimeProbeResult(False, False, str(exc))


def _run_plan(plan: RuntimePlan, frame: FrameSnapshot) -> RuntimeRunResult:
    result = run_minimal_runtime_plan(plan, probe_executor=_Executor(frame))
    result.metadata = {"headless_color_action_target": HEADLESS_COLOR_ACTION_TARGET}
    return result


def _focus(result: RuntimeRunResult, *, integration: str) -> dict[str, Any]:
    recognition = dict(result.recognition_results.get("color_match", {}))
    target = dict(result.action_targets.get("target_from_color", {}))
    input_result = dict(result.input_results.get("click_target", {}))
    input_meta = input_result.get("metadata") if isinstance(input_result.get("metadata"), dict) else {}
    target_meta = target.get("metadata") if isinstance(target.get("metadata"), dict) else {}
    raw_input_xy = input_result.get("resolved_xy", input_result.get("requested_xy", {}))
    input_xy = dict(raw_input_xy) if isinstance(raw_input_xy, dict) else {}
    target_xy = {"x": target.get("x"), "y": target.get("y")} if target else {}
    return _jsonable({
        "schema_version": "headless_color_action_target_focus_v0_1",
        "integration": integration,
        "recognition_node": "color_match",
        "target_node": "target_from_color",
        "input_node": "click_target",
        "matched": bool(recognition.get("matched", False)),
        "score": recognition.get("score"),
        "recognition_center": recognition.get("center", {}),
        "point": recognition.get("point", {}),
        "color": recognition.get("color", ""),
        "observed_color": recognition.get("observed_color", ""),
        "tolerance": recognition.get("tolerance", 0),
        "matched_count": recognition.get("matched_count", 0),
        "failed_count": recognition.get("failed_count", 0),
        "target_xy": target_xy,
        "input_xy": input_xy,
        "target_exists": bool(target),
        "input_executed": bool(input_result),
        "target_coordinate_space": target.get("coordinate_space", ""),
        "input_backend": input_result.get("backend", ""),
        "input_dry_run": bool(input_result.get("dry_run", True)) if input_result else True,
        "real_input_enabled": bool(input_result.get("real_input_enabled", False)) if input_result else False,
        "provider": recognition.get("headless_runtime_provider", target_meta.get("headless_runtime_provider", "")),
        "coordinate_contract": recognition.get("coordinate_contract", target_meta.get("coordinate_contract", "")),
        "headless_runtime_route": bool(recognition.get("headless_runtime_route", False)),
        "target_source_kind": target.get("source_kind", ""),
        "input_target_source_kind": input_meta.get("source_kind", ""),
    })


def _success_errors(result: RuntimeRunResult, focus: dict[str, Any], expected: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    for label in ("recognition_center", "target_xy", "input_xy"):
        point = focus.get(label) if isinstance(focus.get(label), dict) else {}
        if int(point.get("x", -9999) or -9999) != int(expected["x"]) or int(point.get("y", -9999) or -9999) != int(expected["y"]):
            errors.append(f"{label} mismatch expected=({expected['x']},{expected['y']}) got=({point.get('x')},{point.get('y')})")
    if not bool(focus.get("matched", False)):
        errors.append("color_match focus must be matched")
    if int(focus.get("matched_count", 0) or 0) != 1:
        errors.append("color_match success must have matched_count=1")
    if not bool(focus.get("target_exists")) or not bool(focus.get("input_executed")):
        errors.append("success path must create ActionTarget and input dry-run")
    if not bool(focus.get("input_dry_run", False)) or bool(focus.get("real_input_enabled", True)):
        errors.append("input result must be dry_run and real_input_enabled=False")
    if not result.ok:
        errors.append(str(result.error or "runtime result not ok"))
    return errors


def _miss_errors(result: RuntimeRunResult, focus: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if not result.ok:
        errors.append(str(result.error or "runtime result not ok"))
    if bool(focus.get("matched", True)):
        errors.append("color_match unexpectedly matched")
    if bool(focus.get("target_exists", False)):
        errors.append("ActionTarget was created on color miss")
    if bool(focus.get("input_executed", False)):
        errors.append("input dry-run was executed on color miss")
    if "click_target" in list(getattr(result, "visited", []) or []):
        errors.append("click_target was visited on color miss")
    if isinstance(focus.get("target_xy"), dict) and focus.get("target_xy"):
        errors.append(f"target_xy must be empty on miss, got={focus.get('target_xy')}")
    if isinstance(focus.get("input_xy"), dict) and focus.get("input_xy"):
        errors.append(f"input_xy must be empty on miss, got={focus.get('input_xy')}")
    return errors


def build_headless_color_action_target(*, plan: RuntimePlan | None = None, project_root: str | Path | None = None, project_path: str | Path | None = None, project_name: str = "", output_dir: str | Path = "runs/latest") -> dict[str, Any]:
    out = Path(output_dir); out.mkdir(parents=True, exist_ok=True)
    try:
        if plan is not None and project_root is not None:
            root = Path(project_root).resolve(); assets = prepare_headless_color_action_target_assets(root); project_path_text = str(project_path or "")
        else:
            assets = prepare_headless_color_action_target_assets(out); root = out; plan = _make_plan(expected=assets["expected"], project_name="headless_color_action_target_smoke", miss=False); project_path_text = ""; project_name = plan.project_name
        result = _run_plan(plan, assets["frame"])
        focus = _focus(result, integration=HEADLESS_COLOR_ACTION_TARGET)
        errors = _success_errors(result, focus, assets["expected"])
        payload = {"schema_version": HEADLESS_COLOR_ACTION_TARGET_REPORT_SCHEMA, "integration": HEADLESS_COLOR_ACTION_TARGET, "coordinate_guard": HEADLESS_TEMPLATE_COORDINATE_PARITY_GUARD, "coordinate_contract": HEADLESS_COLOR_POINT_COORDINATE_CONTRACT, "ok": bool(result.ok and not errors), "project_path": project_path_text, "project_name": project_name or getattr(plan, "project_name", ""), "expected": dict(assets["expected"]), "focus": focus, "visited": list(result.visited), "run_control": dict(result.run_control), "recognition": dict(result.recognition_results.get("color_match", {})), "action_target": dict(result.action_targets.get("target_from_color", {})), "input_result": dict(result.input_results.get("click_target", {})), "errors": errors, "boundary": ["V4.23.2.1 validates single-point color_match headless -> ActionTarget -> input.mouse_click dry-run with optional color_points resource input.", "The connected resource.color_point_set first enabled point becomes ActionTarget xy; node params remain fallback only. Region scan, multi-color and wait-color remain deferred.", "No real mouse click is executed; input backend remains dry_run and real_input_enabled=False.", "Watcher, bound-window capture, YOLO/OCR, LLM and real input remain deferred."]}
    except Exception as exc:
        payload = {"schema_version": HEADLESS_COLOR_ACTION_TARGET_REPORT_SCHEMA, "integration": HEADLESS_COLOR_ACTION_TARGET, "ok": False, "project_path": str(project_path or ""), "error": str(exc), "errors": [str(exc)], "boundary": ["V4.23.2.1 color_match dry-run failed before ActionTarget validation completed."]}
    return _jsonable(payload)


def build_headless_color_action_target_miss(*, plan: RuntimePlan | None = None, project_root: str | Path | None = None, project_path: str | Path | None = None, project_name: str = "", output_dir: str | Path = "runs/latest") -> dict[str, Any]:
    out = Path(output_dir); out.mkdir(parents=True, exist_ok=True)
    try:
        if plan is not None and project_root is not None:
            root = Path(project_root).resolve(); assets = prepare_headless_color_action_target_assets(root); project_path_text = str(project_path or "")
        else:
            assets = prepare_headless_color_action_target_assets(out); root = out; plan = _make_plan(expected=assets["expected"], project_name="headless_color_action_target_miss_smoke", miss=True); project_path_text = ""; project_name = plan.project_name
        result = _run_plan(plan, assets["frame"])
        focus = _focus(result, integration=HEADLESS_COLOR_ACTION_TARGET_MISS)
        errors = _miss_errors(result, focus)
        safe = bool(not focus.get("target_exists") and not focus.get("input_executed") and "click_target" not in list(result.visited))
        payload = {"schema_version": HEADLESS_COLOR_ACTION_TARGET_MISS_REPORT_SCHEMA, "integration": HEADLESS_COLOR_ACTION_TARGET_MISS, "coordinate_guard": HEADLESS_TEMPLATE_COORDINATE_PARITY_GUARD, "coordinate_contract": HEADLESS_COLOR_POINT_COORDINATE_CONTRACT, "ok": bool(result.ok and not errors), "project_path": project_path_text, "project_name": project_name or getattr(plan, "project_name", ""), "expected_success_target": dict(assets["expected"]), "focus": focus, "safe_no_input": safe, "stale_target_reused": bool(focus.get("target_exists") or focus.get("input_executed")), "reason": "color_match_no_match_no_action_target", "visited": list(result.visited), "run_control": dict(result.run_control), "recognition": dict(result.recognition_results.get("color_match", {})), "action_target": dict(result.action_targets.get("target_from_color", {})), "input_result": dict(result.input_results.get("click_target", {})), "errors": errors, "boundary": ["V4.23.2.1 validates color_match miss safety for the headless -> ActionTarget -> input dry-run chain with optional color_points resource input.", "The miss path may keep the connected/configured sample point and observed color for debugging, but must not create ActionTarget xy or input dry-run xy.", "No real mouse click is executed; input backend remains dry_run and real_input_enabled=False.", "Multi-color, wait-color, watcher, bound-window capture, YOLO/OCR, LLM and real input remain deferred."]}
    except Exception as exc:
        payload = {"schema_version": HEADLESS_COLOR_ACTION_TARGET_MISS_REPORT_SCHEMA, "integration": HEADLESS_COLOR_ACTION_TARGET_MISS, "ok": False, "project_path": str(project_path or ""), "error": str(exc), "errors": [str(exc)], "boundary": ["V4.23.2.1 color_match miss safety failed before no-input validation completed."]}
    return _jsonable(payload)


def check_headless_color_action_target_payload(payload: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if payload.get("schema_version") != HEADLESS_COLOR_ACTION_TARGET_REPORT_SCHEMA: errors.append("schema_version mismatch")
    if payload.get("integration") != HEADLESS_COLOR_ACTION_TARGET: errors.append("integration marker mismatch")
    if not bool(payload.get("ok", False)): errors.append("payload not ok: " + (";".join(str(x) for x in payload.get("errors", []) or []) or str(payload.get("error", ""))))
    focus = payload.get("focus") if isinstance(payload.get("focus"), dict) else {}
    if not bool(focus.get("matched", False)): errors.append("color focus must be matched")
    if int(focus.get("matched_count", 0) or 0) != 1: errors.append("matched_count must be 1")
    if not bool(focus.get("target_exists", False)): errors.append("success focus must include ActionTarget")
    if not bool(focus.get("input_executed", False)): errors.append("success focus must include input dry-run")
    if not bool(focus.get("input_dry_run", False)) or bool(focus.get("real_input_enabled", True)): errors.append("input focus must be dry_run and real_input_enabled=False")
    return errors


def check_headless_color_action_target_miss_payload(payload: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if payload.get("schema_version") != HEADLESS_COLOR_ACTION_TARGET_MISS_REPORT_SCHEMA: errors.append("schema_version mismatch")
    if payload.get("integration") != HEADLESS_COLOR_ACTION_TARGET_MISS: errors.append("integration marker mismatch")
    if not bool(payload.get("ok", False)): errors.append("payload not ok: " + (";".join(str(x) for x in payload.get("errors", []) or []) or str(payload.get("error", ""))))
    focus = payload.get("focus") if isinstance(payload.get("focus"), dict) else {}
    if bool(focus.get("matched", True)): errors.append("miss focus must not be matched")
    if bool(focus.get("target_exists", False)): errors.append("miss focus must not include ActionTarget")
    if bool(focus.get("input_executed", False)): errors.append("miss focus must not include input dry-run")
    if not bool(payload.get("safe_no_input", False)): errors.append("safe_no_input must be true")
    if bool(payload.get("stale_target_reused", True)): errors.append("stale_target_reused must be false")
    return errors


def render_headless_color_action_target_text(payload: dict[str, Any]) -> str:
    focus = payload.get("focus") if isinstance(payload.get("focus"), dict) else {}
    exp = payload.get("expected") if isinstance(payload.get("expected"), dict) else {}
    rec = focus.get("recognition_center") if isinstance(focus.get("recognition_center"), dict) else {}
    tgt = focus.get("target_xy") if isinstance(focus.get("target_xy"), dict) else {}
    inp = focus.get("input_xy") if isinstance(focus.get("input_xy"), dict) else {}
    lines = ["Automation Studio Headless ColorMatch ActionTarget Dry-run v0.1", "=================================================================", f"Schema: {payload.get('schema_version', '')}", f"Integration: {payload.get('integration', '')}", f"OK: {payload.get('ok')}", f"Project: {payload.get('project_path') or '-'}", f"Visited: {' -> '.join(str(x) for x in payload.get('visited', []) or []) or '-'}", f"Expected point: {_display_xy(exp)} color={exp.get('color') or '-'}", f"ColorMatch hit: {focus.get('matched')} matched_count={focus.get('matched_count')} failed_count={focus.get('failed_count')}", f"Recognition point: {_display_xy(rec)} score={focus.get('score')} color={focus.get('color') or '-'} observed={focus.get('observed_color') or '-'} tolerance={focus.get('tolerance')}", f"ActionTarget xy: {_display_xy(tgt)} source={focus.get('target_source_kind') or '-'} space={focus.get('target_coordinate_space') or '-'}", f"Input dry-run xy: {_display_xy(inp)} backend={focus.get('input_backend') or '-'} dry_run={focus.get('input_dry_run')} real_input={focus.get('real_input_enabled')}", f"Provider: {focus.get('provider') or '-'} contract={focus.get('coordinate_contract') or '-'} route={focus.get('headless_runtime_route')}", "Errors: " + ("; ".join(str(x) for x in payload.get("errors", []) or []) or "-"), "", "Boundary:"]
    for item in payload.get("boundary", []) or []: lines.append(f"  - {item}")
    return "\n".join(lines).rstrip() + "\n"


def render_headless_color_action_target_miss_text(payload: dict[str, Any]) -> str:
    focus = payload.get("focus") if isinstance(payload.get("focus"), dict) else {}
    rec = focus.get("recognition_center") if isinstance(focus.get("recognition_center"), dict) else {}
    tgt = focus.get("target_xy") if isinstance(focus.get("target_xy"), dict) else {}
    inp = focus.get("input_xy") if isinstance(focus.get("input_xy"), dict) else {}
    lines = ["Automation Studio Headless ColorMatch Miss Safety v0.1", "======================================================", f"Schema: {payload.get('schema_version', '')}", f"Integration: {payload.get('integration', '')}", f"OK: {payload.get('ok')}", f"Project: {payload.get('project_path') or '-'}", f"Visited: {' -> '.join(str(x) for x in payload.get('visited', []) or []) or '-'}", f"ColorMatch hit: {focus.get('matched')} matched_count={focus.get('matched_count')} failed_count={focus.get('failed_count')}", f"Recognition point: {_display_xy(rec)} score={focus.get('score')} color={focus.get('color') or '-'} observed={focus.get('observed_color') or '-'} tolerance={focus.get('tolerance')}", f"ActionTarget xy: {_display_xy(tgt)} exists={focus.get('target_exists')}", f"Input dry-run xy: {_display_xy(inp)} executed={focus.get('input_executed')} backend={focus.get('input_backend') or '-'} real_input={focus.get('real_input_enabled')}", f"safe_no_input={payload.get('safe_no_input')} stale_target_reused={payload.get('stale_target_reused')} reason={payload.get('reason') or '-'}", f"Provider: {focus.get('provider') or '-'} contract={focus.get('coordinate_contract') or '-'} route={focus.get('headless_runtime_route')}", "Errors: " + ("; ".join(str(x) for x in payload.get("errors", []) or []) or "-"), "", "Boundary:"]
    for item in payload.get("boundary", []) or []: lines.append(f"  - {item}")
    return "\n".join(lines).rstrip() + "\n"


def _write_report(payload: dict[str, Any], *, output_dir: str | Path, json_name: str, txt_name: str, text: str) -> dict[str, Path]:
    out = Path(output_dir); out.mkdir(parents=True, exist_ok=True)
    json_path = out / json_name; txt_path = out / txt_name
    json_path.write_text(json.dumps(_jsonable(payload), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    txt_path.write_text(text, encoding="utf-8")
    return {json_name: json_path, txt_name: txt_path}


def write_headless_color_action_target_report(payload: dict[str, Any], *, output_dir: str | Path = "runs/latest") -> dict[str, Path]:
    return _write_report(payload, output_dir=output_dir, json_name=HEADLESS_COLOR_ACTION_TARGET_JSON, txt_name=HEADLESS_COLOR_ACTION_TARGET_TXT, text=render_headless_color_action_target_text(payload))


def write_headless_color_action_target_miss_report(payload: dict[str, Any], *, output_dir: str | Path = "runs/latest") -> dict[str, Path]:
    return _write_report(payload, output_dir=output_dir, json_name=HEADLESS_COLOR_ACTION_TARGET_MISS_JSON, txt_name=HEADLESS_COLOR_ACTION_TARGET_MISS_TXT, text=render_headless_color_action_target_miss_text(payload))
