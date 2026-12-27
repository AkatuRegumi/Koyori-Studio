from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .capture_contract import FrameSnapshot
from .headless_multi_template_action_target import _candidates, _display_xy, _jsonable, _match_multi
from .headless_screen_capture import SCREEN_MSS_HEADLESS_PROVIDER_ID
from .headless_template_probe import HEADLESS_TEMPLATE_COORDINATE_CONTRACT, HEADLESS_TEMPLATE_COORDINATE_PARITY_GUARD
from .models import RuntimeEdge, RuntimeInputBinding, RuntimeNode, RuntimePlan
from .runner import RuntimeProbeResult, RuntimeRunResult, run_minimal_runtime_plan

HEADLESS_WAIT_MULTI_TEMPLATE_ACTION_TARGET_POLLING = "headless_wait_multi_template_action_target_polling_v0_1"
HEADLESS_WAIT_MULTI_TEMPLATE_ACTION_TARGET_TIMEOUT_SAFETY = "headless_wait_multi_template_action_target_timeout_safety_v0_1"
HEADLESS_WAIT_MULTI_TEMPLATE_ACTION_TARGET_REPORT_SCHEMA = "headless_wait_multi_template_action_target_polling_report_v0_1"
HEADLESS_WAIT_MULTI_TEMPLATE_ACTION_TARGET_TIMEOUT_REPORT_SCHEMA = "headless_wait_multi_template_action_target_timeout_safety_report_v0_1"
HEADLESS_WAIT_MULTI_TEMPLATE_ACTION_TARGET_JSON = "headless_wait_multi_template_action_target_polling.json"
HEADLESS_WAIT_MULTI_TEMPLATE_ACTION_TARGET_TXT = "headless_wait_multi_template_action_target_polling.txt"
HEADLESS_WAIT_MULTI_TEMPLATE_ACTION_TARGET_TIMEOUT_JSON = "headless_wait_multi_template_action_target_timeout_safety.json"
HEADLESS_WAIT_MULTI_TEMPLATE_ACTION_TARGET_TIMEOUT_TXT = "headless_wait_multi_template_action_target_timeout_safety.txt"

_TARGET_TEMPLATE = "headless_multi_template_target.png"
_MISS_A_TEMPLATE = "headless_multi_template_miss_a.png"
_MISS_B_TEMPLATE = "headless_multi_template_miss_b.png"


def _make_wait_multi_assets(output_dir: Path, *, success_attempt: int = 3, total_attempts: int = 3) -> dict[str, Any]:
    try:
        import cv2  # type: ignore
        import numpy as np  # type: ignore
    except Exception as exc:  # pragma: no cover
        raise RuntimeError(f"opencv/numpy unavailable: {exc}") from exc

    output_dir.mkdir(parents=True, exist_ok=True)
    width, height = 128, 96
    region_x, region_y = 320, 180
    local_left, local_top = 41, 26
    tw, th = 19, 15

    def base() -> Any:
        bgr = np.zeros((height, width, 3), dtype=np.uint8)
        bgr[:, :] = (16, 22, 35)
        return bgr

    success_bgr = base()
    success_bgr[local_top : local_top + th, local_left : local_left + tw] = (60, 180, 230)
    success_bgr[local_top, local_left : local_left + tw] = (240, 50, 20)
    success_bgr[local_top : local_top + th, local_left] = (20, 250, 60)
    success_bgr[local_top + th - 1, local_left : local_left + tw] = (120, 20, 250)
    success_bgr[local_top : local_top + th, local_left + tw - 1] = (250, 230, 20)

    yy_f, xx_f = np.indices((height, width))
    miss_bgr = base()
    miss_bgr[:, :, 0] = ((xx_f * 3 + yy_f * 5 + 11) % 97 + 10).astype(np.uint8)
    miss_bgr[:, :, 1] = ((xx_f * 7 + yy_f * 2 + 19) % 83 + 15).astype(np.uint8)
    miss_bgr[:, :, 2] = ((xx_f * 5 + yy_f * 11 + 23) % 71 + 20).astype(np.uint8)

    target = success_bgr[local_top : local_top + th, local_left : local_left + tw].copy()
    yy, xx = np.indices((th, tw))
    miss_a = np.zeros((th, tw, 3), dtype=np.uint8)
    miss_a[:, :, 0] = ((xx * 17 + yy * 5 + 91) % 251).astype(np.uint8)
    miss_a[:, :, 1] = ((xx * 3 + yy * 29 + 43) % 251).astype(np.uint8)
    miss_a[:, :, 2] = ((xx * 11 + yy * 13 + 177) % 251).astype(np.uint8)
    miss_b = np.zeros((th, tw, 3), dtype=np.uint8)
    miss_b[:, :, 0] = ((xx * 7 + yy * 19 + 33) % 251).astype(np.uint8)
    miss_b[:, :, 1] = ((xx * 23 + yy * 2 + 157) % 251).astype(np.uint8)
    miss_b[:, :, 2] = ((xx * 5 + yy * 31 + 71) % 251).astype(np.uint8)

    paths = {
        "target": output_dir / _TARGET_TEMPLATE,
        "miss_a": output_dir / _MISS_A_TEMPLATE,
        "miss_b": output_dir / _MISS_B_TEMPLATE,
    }
    cv2.imwrite(str(paths["target"]), target)
    cv2.imwrite(str(paths["miss_a"]), miss_a)
    cv2.imwrite(str(paths["miss_b"]), miss_b)

    def to_frame(bgr: Any, frame_id: int) -> FrameSnapshot:
        bgra = cv2.cvtColor(bgr, cv2.COLOR_BGR2BGRA)
        return FrameSnapshot(
            width=width,
            height=height,
            pixel_format="bgra8",
            data=bytes(bgra.tobytes()),
            bytes_per_line=width * 4,
            frame_id=frame_id,
            source="synthetic_headless_wait_multi_template_action_target",
            provider_id=SCREEN_MSS_HEADLESS_PROVIDER_ID,
            coordinate_space="screen",
            region=(region_x, region_y, width, height),
            metadata={"no_qpixmap": True, "no_qimage": True, "no_qobject": True, "no_qt_capture_service": True},
        )

    total = max(1, int(total_attempts or 1))
    hit_at = max(1, int(success_attempt or 1))
    frames = [to_frame(success_bgr if i == hit_at else miss_bgr, i) for i in range(1, total + 1)]
    expected = {
        "x": region_x + local_left + tw // 2,
        "y": region_y + local_top + th // 2,
        "local_x": local_left + tw // 2,
        "local_y": local_top + th // 2,
        "offset_x": region_x,
        "offset_y": region_y,
        "template_width": tw,
        "template_height": th,
        "frame_width": width,
        "frame_height": height,
        "success_attempt": hit_at,
        "total_attempts": total,
    }
    return {"frames": frames, "paths": paths, "expected": expected, "assets_dir": output_dir}


def prepare_headless_wait_multi_template_action_target_assets(project_root: str | Path, *, timeout: bool = False) -> dict[str, Any]:
    root = Path(project_root).resolve()
    assets_dir = root / "assets"
    assets = _make_wait_multi_assets(assets_dir, success_attempt=999 if timeout else 3, total_attempts=3)
    assets["project_root"] = root
    return assets


def _make_plan(*, paths: dict[str, Path], project_name: str) -> RuntimePlan:
    edges = [
        RuntimeEdge(id="e_start_wait_multi", kind="exec", src_node="start", src_port="success", dst_node="wait_multi_template_match", dst_port="in"),
        RuntimeEdge(id="e_wait_multi_success_target", kind="exec", src_node="wait_multi_template_match", src_port="success", dst_node="target_from_wait_multi", dst_port="in"),
        RuntimeEdge(id="e_wait_multi_failure_target", kind="exec", src_node="wait_multi_template_match", src_port="failure", dst_node="target_from_wait_multi", dst_port="in"),
        RuntimeEdge(id="e_target_click", kind="exec", src_node="target_from_wait_multi", src_port="success", dst_node="click_target", dst_port="in"),
        RuntimeEdge(id="e_target_safe", kind="exec", src_node="target_from_wait_multi", src_port="failure", dst_node="log_safe", dst_port="in"),
        RuntimeEdge(id="e_click_done", kind="exec", src_node="click_target", src_port="success", dst_node="log_done", dst_port="in"),
    ]
    return RuntimePlan(
        project_name=project_name,
        entry_node="start",
        settings={"input_backend_default": "dry_run"},
        nodes=[
            RuntimeNode(id="start", op="noop"),
            RuntimeNode(id="wait_multi_template_match", op="wait_multi_template_match", params={"selection_mode": "priority_then_score", "templates": _candidates(paths, miss=False), "coordinate_space": "screen", "timeout": 0.2, "interval": 0.1}),
            RuntimeNode(
                id="target_from_wait_multi",
                op="target_from_recognition",
                params={"anchor": "center", "coordinate_space": "source", "require_match": True, "offset_x": 0, "offset_y": 0},
                input_bindings={"recognition": RuntimeInputBinding(port="recognition", source_node="wait_multi_template_match", source_port="result", source_type="recognition_result", edge_id="e_wait_multi_result_target")},
            ),
            RuntimeNode(id="click_target", op="mouse_click", params={"target_mode": "connected_action_target", "button": "left"}, input_bindings={"target": RuntimeInputBinding(port="target", source_node="target_from_wait_multi", source_port="target", source_type="action_target", edge_id="e_target_data_click")}),
            RuntimeNode(id="log_done", op="log", params={"message": "headless wait_multi_template_match action target dry-run ok"}),
            RuntimeNode(id="log_safe", op="log", params={"message": "headless wait_multi_template_match timeout safety: no input executed"}),
        ],
        edges=edges,
    )


class _Executor:
    def __init__(self, frames: list[FrameSnapshot], project_root: str | Path | None = None) -> None:
        self.frames = frames
        self.project_root = project_root

    def __call__(self, node: RuntimeNode, plan: RuntimePlan) -> RuntimeProbeResult:
        if str(node.op) != "wait_multi_template_match":
            return RuntimeProbeResult(False, False, f"headless wait-multi-template executor does not support op={node.op}")
        timeout_s = max(0.0, float(getattr(node, "params", {}).get("timeout", 0.0) or 0.0))
        interval_s = max(0.0, float(getattr(node, "params", {}).get("interval", 0.0) or 0.0))
        max_attempts = max(1, int(timeout_s / interval_s) + 1) if timeout_s > 0 and interval_s > 0 else 1
        last: RuntimeProbeResult | None = None
        attempt_summaries: list[dict[str, Any]] = []
        matched_at = 0
        for attempt in range(1, max_attempts + 1):
            frame = self.frames[min(attempt - 1, len(self.frames) - 1)]
            try:
                result = _match_multi(frame, node, project_root=self.project_root)
            except Exception as exc:
                return RuntimeProbeResult(False, False, str(exc))
            last = result
            rec = dict(result.recognition_result or {})
            center = rec.get("center") if isinstance(rec.get("center"), dict) else {}
            attempt_summaries.append({
                "attempt": attempt,
                "matched": bool(result.matched),
                "score": rec.get("score"),
                "center": dict(center),
                "matched_template": rec.get("matched_template", ""),
                "matched_index": rec.get("matched_index", -1),
                "candidate_count": len(rec.get("candidates", []) if isinstance(rec.get("candidates"), list) else []),
                "frame_id": frame.frame_id,
            })
            if bool(result.ok and result.matched):
                matched_at = attempt
                break
        if last is None:
            return RuntimeProbeResult(False, False, "headless wait_multi_template produced no attempts")
        recognition = dict(last.recognition_result or {})
        metadata = recognition.setdefault("metadata", {})
        if isinstance(metadata, dict):
            metadata.update({
                "headless_wait_multi_template_action_target_v0_1": True,
                "headless_wait_multi_template_polling_v0_1": True,
                "headless_runtime_route": True,
                "wait_attempts": len(attempt_summaries),
                "wait_attempt_summaries": attempt_summaries,
                "wait_matched_at": matched_at,
                "wait_timeout": bool(not matched_at),
                "wait_timeout_s": timeout_s,
                "wait_interval_s": interval_s,
                "wait_outcome": "found" if matched_at else "timeout",
                "coordinate_contract": HEADLESS_TEMPLATE_COORDINATE_CONTRACT,
                "headless_template_coordinate_guard": HEADLESS_TEMPLATE_COORDINATE_PARITY_GUARD,
            })
        recognition.update({
            "headless_wait_multi_template_polling_v0_1": True,
            "headless_runtime_route": True,
            "wait_attempts": len(attempt_summaries),
            "wait_attempt_summaries": attempt_summaries,
            "wait_matched_at": matched_at,
            "wait_timeout": bool(not matched_at),
            "wait_outcome": "found" if matched_at else "timeout",
            "coordinate_contract": HEADLESS_TEMPLATE_COORDINATE_CONTRACT,
        })
        detail = f"headless_wait_multi_template matched={bool(last.matched)} attempts={len(attempt_summaries)} matched_at={matched_at or '-'}"
        return RuntimeProbeResult(ok=bool(last.ok), matched=bool(last.matched), detail=detail, recognition_result=_jsonable(recognition))


def _run_plan(plan: RuntimePlan, frames: list[FrameSnapshot], *, project_root: Path) -> RuntimeRunResult:
    result = run_minimal_runtime_plan(plan, probe_executor=_Executor(frames=frames, project_root=project_root))
    result.metadata = {"headless_wait_multi_template_action_target_polling": HEADLESS_WAIT_MULTI_TEMPLATE_ACTION_TARGET_POLLING}
    return result


def _focus(result: RuntimeRunResult, *, integration: str) -> dict[str, Any]:
    recognition = dict(result.recognition_results.get("wait_multi_template_match", {}))
    target = dict(result.action_targets.get("target_from_wait_multi", {}))
    input_result = dict(result.input_results.get("click_target", {}))
    input_meta = input_result.get("metadata") if isinstance(input_result.get("metadata"), dict) else {}
    target_meta = target.get("metadata") if isinstance(target.get("metadata"), dict) else {}
    rec_meta = recognition.get("metadata") if isinstance(recognition.get("metadata"), dict) else {}
    raw_input_xy = input_result.get("resolved_xy", input_result.get("requested_xy", {}))
    input_xy = dict(raw_input_xy) if isinstance(raw_input_xy, dict) else {}
    target_xy = {"x": target.get("x"), "y": target.get("y")} if target else {}
    candidates = recognition.get("candidates") if isinstance(recognition.get("candidates"), list) else []
    return _jsonable({
        "schema_version": "headless_wait_multi_template_action_target_focus_v0_1",
        "integration": integration,
        "recognition_node": "wait_multi_template_match",
        "target_node": "target_from_wait_multi",
        "input_node": "click_target",
        "matched": bool(recognition.get("matched", False)),
        "score": recognition.get("score"),
        "recognition_center": recognition.get("center", {}),
        "matched_template": recognition.get("matched_template", ""),
        "matched_index": recognition.get("matched_index", -1),
        "selection_mode": recognition.get("selection_mode", ""),
        "candidate_count": len(candidates),
        "candidates": candidates,
        "target_xy": target_xy,
        "input_xy": input_xy,
        "target_exists": bool(target),
        "input_executed": bool(input_result),
        "target_coordinate_space": target.get("coordinate_space", ""),
        "input_backend": input_result.get("backend", ""),
        "input_dry_run": bool(input_result.get("dry_run", True)) if input_result else True,
        "real_input_enabled": bool(input_result.get("real_input_enabled", False)) if input_result else False,
        "provider": recognition.get("headless_runtime_provider", target_meta.get("headless_runtime_provider", rec_meta.get("provider_id", ""))),
        "coordinate_contract": recognition.get("coordinate_contract", target_meta.get("coordinate_contract", rec_meta.get("coordinate_contract", ""))),
        "headless_runtime_route": bool(recognition.get("headless_runtime_route", rec_meta.get("headless_runtime_route", False))),
        "wait_attempts": int(recognition.get("wait_attempts", rec_meta.get("wait_attempts", 0)) or 0),
        "wait_matched_at": int(recognition.get("wait_matched_at", rec_meta.get("wait_matched_at", 0)) or 0),
        "wait_timeout": bool(recognition.get("wait_timeout", rec_meta.get("wait_timeout", False))),
        "wait_outcome": str(recognition.get("wait_outcome", rec_meta.get("wait_outcome", "")) or ""),
        "wait_attempt_summaries": list(recognition.get("wait_attempt_summaries", rec_meta.get("wait_attempt_summaries", [])) or []),
        "target_source_kind": target.get("source_kind", ""),
        "input_target_source_kind": input_meta.get("source_kind", ""),
    })


def _success_errors(result: RuntimeRunResult, focus: dict[str, Any], expected: dict[str, int]) -> list[str]:
    errors: list[str] = []
    for label in ("recognition_center", "target_xy", "input_xy"):
        point = focus.get(label) if isinstance(focus.get(label), dict) else {}
        if int(point.get("x", -9999) or -9999) != int(expected["x"]) or int(point.get("y", -9999) or -9999) != int(expected["y"]):
            errors.append(f"{label} mismatch expected=({expected['x']},{expected['y']}) got=({point.get('x')},{point.get('y')})")
    if focus.get("matched_template") != "target_button":
        errors.append("selected template must be target_button")
    if int(focus.get("wait_attempts", 0) or 0) < 2:
        errors.append("wait_multi_template_match must record multiple attempts")
    if int(focus.get("wait_matched_at", 0) or 0) <= 1:
        errors.append("wait_multi_template_match must match after at least one miss attempt")
    if not bool(focus.get("target_exists")) or not bool(focus.get("input_executed")):
        errors.append("success path must create ActionTarget and input dry-run")
    if not bool(focus.get("input_dry_run", False)) or bool(focus.get("real_input_enabled", True)):
        errors.append("input result must be dry_run and real_input_enabled=False")
    if not result.ok:
        errors.append(str(result.error or "runtime result not ok"))
    return errors


def _timeout_errors(result: RuntimeRunResult, focus: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if not result.ok:
        errors.append(str(result.error or "runtime result not ok"))
    if bool(focus.get("matched", True)):
        errors.append("wait_multi_template_match unexpectedly matched")
    if not bool(focus.get("wait_timeout", False)):
        errors.append("wait_timeout must be true on timeout path")
    if bool(focus.get("target_exists", False)):
        errors.append("ActionTarget was created on wait_multi_template_match timeout")
    if bool(focus.get("input_executed", False)):
        errors.append("input dry-run was executed on wait_multi_template_match timeout")
    if "click_target" in list(getattr(result, "visited", []) or []):
        errors.append("click_target was visited on wait_multi_template_match timeout")
    if isinstance(focus.get("target_xy"), dict) and focus.get("target_xy"):
        errors.append(f"target_xy must be empty on timeout, got={focus.get('target_xy')}")
    if isinstance(focus.get("input_xy"), dict) and focus.get("input_xy"):
        errors.append(f"input_xy must be empty on timeout, got={focus.get('input_xy')}")
    return errors


def build_headless_wait_multi_template_action_target(*, plan: RuntimePlan | None = None, project_root: str | Path | None = None, project_path: str | Path | None = None, project_name: str = "", output_dir: str | Path = "runs/latest") -> dict[str, Any]:
    out = Path(output_dir); out.mkdir(parents=True, exist_ok=True)
    try:
        if plan is not None and project_root is not None:
            root = Path(project_root).resolve(); assets = prepare_headless_wait_multi_template_action_target_assets(root, timeout=False); project_path_text = str(project_path or "")
        else:
            assets = _make_wait_multi_assets(out, success_attempt=3, total_attempts=3); root = out; plan = _make_plan(paths=assets["paths"], project_name="headless_wait_multi_template_action_target_polling_smoke"); project_path_text = ""; project_name = plan.project_name
        result = _run_plan(plan, assets["frames"], project_root=root)
        focus = _focus(result, integration=HEADLESS_WAIT_MULTI_TEMPLATE_ACTION_TARGET_POLLING)
        errors = _success_errors(result, focus, assets["expected"])
        payload = {"schema_version": HEADLESS_WAIT_MULTI_TEMPLATE_ACTION_TARGET_REPORT_SCHEMA, "integration": HEADLESS_WAIT_MULTI_TEMPLATE_ACTION_TARGET_POLLING, "coordinate_guard": HEADLESS_TEMPLATE_COORDINATE_PARITY_GUARD, "coordinate_contract": HEADLESS_TEMPLATE_COORDINATE_CONTRACT, "ok": bool(result.ok and not errors), "project_path": project_path_text, "project_name": project_name or getattr(plan, "project_name", ""), "expected": dict(assets["expected"]), "focus": focus, "visited": list(result.visited), "run_control": dict(result.run_control), "recognition": dict(result.recognition_results.get("wait_multi_template_match", {})), "action_target": dict(result.action_targets.get("target_from_wait_multi", {})), "input_result": dict(result.input_results.get("click_target", {})), "errors": errors, "boundary": ["V4.22.1 validates wait_multi_template_match headless polling -> ActionTarget -> input.mouse_click dry-run only.", "Early polling attempts may miss all candidates; only the matched selected template may create ActionTarget xy and input dry-run xy.", "No real mouse click is executed; input backend remains dry_run and real_input_enabled=False.", "Color/multi-color, watcher, bound-window capture, YOLO/OCR, LLM and real input remain deferred."]}
    except Exception as exc:
        payload = {"schema_version": HEADLESS_WAIT_MULTI_TEMPLATE_ACTION_TARGET_REPORT_SCHEMA, "integration": HEADLESS_WAIT_MULTI_TEMPLATE_ACTION_TARGET_POLLING, "ok": False, "project_path": str(project_path or ""), "error": str(exc), "errors": [str(exc)], "boundary": ["V4.22.1 wait_multi_template_match polling failed before ActionTarget dry-run validation completed."]}
    return _jsonable(payload)


def build_headless_wait_multi_template_action_target_timeout(*, plan: RuntimePlan | None = None, project_root: str | Path | None = None, project_path: str | Path | None = None, project_name: str = "", output_dir: str | Path = "runs/latest") -> dict[str, Any]:
    out = Path(output_dir); out.mkdir(parents=True, exist_ok=True)
    try:
        if plan is not None and project_root is not None:
            root = Path(project_root).resolve(); assets = prepare_headless_wait_multi_template_action_target_assets(root, timeout=True); project_path_text = str(project_path or "")
        else:
            assets = _make_wait_multi_assets(out, success_attempt=999, total_attempts=3); root = out; plan = _make_plan(paths=assets["paths"], project_name="headless_wait_multi_template_action_target_timeout_smoke"); project_path_text = ""; project_name = plan.project_name
        result = _run_plan(plan, assets["frames"], project_root=root)
        focus = _focus(result, integration=HEADLESS_WAIT_MULTI_TEMPLATE_ACTION_TARGET_TIMEOUT_SAFETY)
        errors = _timeout_errors(result, focus)
        safe = bool(not focus.get("target_exists") and not focus.get("input_executed") and "click_target" not in list(result.visited))
        payload = {"schema_version": HEADLESS_WAIT_MULTI_TEMPLATE_ACTION_TARGET_TIMEOUT_REPORT_SCHEMA, "integration": HEADLESS_WAIT_MULTI_TEMPLATE_ACTION_TARGET_TIMEOUT_SAFETY, "coordinate_guard": HEADLESS_TEMPLATE_COORDINATE_PARITY_GUARD, "coordinate_contract": HEADLESS_TEMPLATE_COORDINATE_CONTRACT, "ok": bool(result.ok and not errors), "project_path": project_path_text, "project_name": project_name or getattr(plan, "project_name", ""), "expected_success_target": dict(assets["expected"]), "focus": focus, "safe_no_input": safe, "stale_target_reused": bool(focus.get("target_exists") or focus.get("input_executed")), "reason": "wait_multi_template_timeout_no_action_target", "visited": list(result.visited), "run_control": dict(result.run_control), "recognition": dict(result.recognition_results.get("wait_multi_template_match", {})), "action_target": dict(result.action_targets.get("target_from_wait_multi", {})), "input_result": dict(result.input_results.get("click_target", {})), "errors": errors, "boundary": ["V4.22.1 validates wait_multi_template_match timeout safety for the headless polling -> ActionTarget -> input dry-run chain.", "The timeout path must not create ActionTarget xy, must not execute input dry-run xy, and must not reuse stale coordinates.", "The target_from_recognition node receives the timeout RecognitionResult and routes to failure with require_match=True.", "No real mouse click is executed; input backend remains dry_run and real_input_enabled=False.", "Color/multi-color, watcher, bound-window capture, YOLO/OCR, LLM and real input remain deferred."]}
    except Exception as exc:
        payload = {"schema_version": HEADLESS_WAIT_MULTI_TEMPLATE_ACTION_TARGET_TIMEOUT_REPORT_SCHEMA, "integration": HEADLESS_WAIT_MULTI_TEMPLATE_ACTION_TARGET_TIMEOUT_SAFETY, "ok": False, "project_path": str(project_path or ""), "error": str(exc), "errors": [str(exc)], "boundary": ["V4.22.1 wait_multi_template_match timeout safety failed before no-input validation completed."]}
    return _jsonable(payload)


def check_headless_wait_multi_template_action_target_payload(payload: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if payload.get("schema_version") != HEADLESS_WAIT_MULTI_TEMPLATE_ACTION_TARGET_REPORT_SCHEMA: errors.append("schema_version mismatch")
    if payload.get("integration") != HEADLESS_WAIT_MULTI_TEMPLATE_ACTION_TARGET_POLLING: errors.append("integration marker mismatch")
    if not bool(payload.get("ok", False)): errors.append("payload not ok: " + (";".join(str(x) for x in payload.get("errors", []) or []) or str(payload.get("error", ""))))
    focus = payload.get("focus") if isinstance(payload.get("focus"), dict) else {}
    if not bool(focus.get("matched", False)): errors.append("wait-multi focus must be matched")
    if focus.get("matched_template") != "target_button": errors.append("matched_template must be target_button")
    if int(focus.get("wait_attempts", 0) or 0) < 2: errors.append("wait_attempts must be >=2")
    if int(focus.get("wait_matched_at", 0) or 0) <= 1: errors.append("wait_matched_at must be >1")
    if not bool(focus.get("target_exists", False)): errors.append("success focus must include ActionTarget")
    if not bool(focus.get("input_executed", False)): errors.append("success focus must include input dry-run")
    if not bool(focus.get("input_dry_run", False)) or bool(focus.get("real_input_enabled", True)): errors.append("input focus must be dry_run and real_input_enabled=False")
    return errors


def check_headless_wait_multi_template_action_target_timeout_payload(payload: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if payload.get("schema_version") != HEADLESS_WAIT_MULTI_TEMPLATE_ACTION_TARGET_TIMEOUT_REPORT_SCHEMA: errors.append("schema_version mismatch")
    if payload.get("integration") != HEADLESS_WAIT_MULTI_TEMPLATE_ACTION_TARGET_TIMEOUT_SAFETY: errors.append("integration marker mismatch")
    if not bool(payload.get("ok", False)): errors.append("payload not ok: " + (";".join(str(x) for x in payload.get("errors", []) or []) or str(payload.get("error", ""))))
    focus = payload.get("focus") if isinstance(payload.get("focus"), dict) else {}
    if bool(focus.get("matched", True)): errors.append("timeout focus must not be matched")
    if not bool(focus.get("wait_timeout", False)): errors.append("wait_timeout must be true")
    if bool(focus.get("target_exists", False)): errors.append("timeout focus must not include ActionTarget")
    if bool(focus.get("input_executed", False)): errors.append("timeout focus must not include input dry-run")
    if not bool(payload.get("safe_no_input", False)): errors.append("safe_no_input must be true")
    if bool(payload.get("stale_target_reused", True)): errors.append("stale_target_reused must be false")
    return errors


def render_headless_wait_multi_template_action_target_text(payload: dict[str, Any]) -> str:
    focus = payload.get("focus") if isinstance(payload.get("focus"), dict) else {}
    exp = payload.get("expected") if isinstance(payload.get("expected"), dict) else {}
    rec = focus.get("recognition_center") if isinstance(focus.get("recognition_center"), dict) else {}
    tgt = focus.get("target_xy") if isinstance(focus.get("target_xy"), dict) else {}
    inp = focus.get("input_xy") if isinstance(focus.get("input_xy"), dict) else {}
    lines = ["Automation Studio Headless WaitMultiTemplate ActionTarget Polling v0.1", "=======================================================================", f"Schema: {payload.get('schema_version', '')}", f"Integration: {payload.get('integration', '')}", f"OK: {payload.get('ok')}", f"Project: {payload.get('project_path') or '-'}", f"Visited: {' -> '.join(str(x) for x in payload.get('visited', []) or []) or '-'}", f"Expected target: {_display_xy(exp)}", f"Wait attempts: {focus.get('wait_attempts')} matched_at={focus.get('wait_matched_at')} timeout={focus.get('wait_timeout')}", f"Selected template: {focus.get('matched_template') or '-'} index={focus.get('matched_index')} candidates={focus.get('candidate_count')}", f"Recognition center: {_display_xy(rec)} score={focus.get('score')}", f"ActionTarget xy: {_display_xy(tgt)} source={focus.get('target_source_kind') or '-'} space={focus.get('target_coordinate_space') or '-'}", f"Input dry-run xy: {_display_xy(inp)} backend={focus.get('input_backend') or '-'} dry_run={focus.get('input_dry_run')} real_input={focus.get('real_input_enabled')}", f"Provider: {focus.get('provider') or '-'} contract={focus.get('coordinate_contract') or '-'} route={focus.get('headless_runtime_route')}", "Errors: " + ("; ".join(str(x) for x in payload.get("errors", []) or []) or "-"), "", "Boundary:"]
    for item in payload.get("boundary", []) or []: lines.append(f"  - {item}")
    return "\n".join(lines).rstrip() + "\n"


def render_headless_wait_multi_template_action_target_timeout_text(payload: dict[str, Any]) -> str:
    focus = payload.get("focus") if isinstance(payload.get("focus"), dict) else {}
    rec = focus.get("recognition_center") if isinstance(focus.get("recognition_center"), dict) else {}
    tgt = focus.get("target_xy") if isinstance(focus.get("target_xy"), dict) else {}
    inp = focus.get("input_xy") if isinstance(focus.get("input_xy"), dict) else {}
    lines = ["Automation Studio Headless WaitMultiTemplate Timeout Safety v0.1", "================================================================", f"Schema: {payload.get('schema_version', '')}", f"Integration: {payload.get('integration', '')}", f"OK: {payload.get('ok')}", f"Project: {payload.get('project_path') or '-'}", f"Visited: {' -> '.join(str(x) for x in payload.get('visited', []) or []) or '-'}", f"WaitMultiTemplate hit: {focus.get('matched')} candidates={focus.get('candidate_count')}", f"Wait attempts: {focus.get('wait_attempts')} matched_at={focus.get('wait_matched_at')} timeout={focus.get('wait_timeout')}", f"Recognition center: {_display_xy(rec)} score={focus.get('score')}", f"ActionTarget xy: {_display_xy(tgt)} exists={focus.get('target_exists')}", f"Input dry-run xy: {_display_xy(inp)} executed={focus.get('input_executed')} backend={focus.get('input_backend') or '-'} real_input={focus.get('real_input_enabled')}", f"safe_no_input={payload.get('safe_no_input')} stale_target_reused={payload.get('stale_target_reused')} reason={payload.get('reason') or '-'}", f"Provider: {focus.get('provider') or '-'} contract={focus.get('coordinate_contract') or '-'} route={focus.get('headless_runtime_route')}", "Errors: " + ("; ".join(str(x) for x in payload.get("errors", []) or []) or "-"), "", "Boundary:"]
    for item in payload.get("boundary", []) or []: lines.append(f"  - {item}")
    return "\n".join(lines).rstrip() + "\n"


def _write_report(payload: dict[str, Any], *, output_dir: str | Path, json_name: str, txt_name: str, text: str) -> dict[str, Path]:
    out = Path(output_dir); out.mkdir(parents=True, exist_ok=True)
    json_path = out / json_name; txt_path = out / txt_name
    json_path.write_text(json.dumps(_jsonable(payload), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    txt_path.write_text(text, encoding="utf-8")
    return {json_name: json_path, txt_name: txt_path}


def write_headless_wait_multi_template_action_target_report(payload: dict[str, Any], *, output_dir: str | Path = "runs/latest") -> dict[str, Path]:
    return _write_report(payload, output_dir=output_dir, json_name=HEADLESS_WAIT_MULTI_TEMPLATE_ACTION_TARGET_JSON, txt_name=HEADLESS_WAIT_MULTI_TEMPLATE_ACTION_TARGET_TXT, text=render_headless_wait_multi_template_action_target_text(payload))


def write_headless_wait_multi_template_action_target_timeout_report(payload: dict[str, Any], *, output_dir: str | Path = "runs/latest") -> dict[str, Path]:
    return _write_report(payload, output_dir=output_dir, json_name=HEADLESS_WAIT_MULTI_TEMPLATE_ACTION_TARGET_TIMEOUT_JSON, txt_name=HEADLESS_WAIT_MULTI_TEMPLATE_ACTION_TARGET_TIMEOUT_TXT, text=render_headless_wait_multi_template_action_target_timeout_text(payload))
