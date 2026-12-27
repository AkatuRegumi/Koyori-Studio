from __future__ import annotations

import json
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .bound_window_headless_preflight import BOUND_WINDOW_COORDINATE_CONTRACT
from .bound_window_watcher_template_routing import (
    BOUND_MSS_HEADLESS_PROVIDER_ID,
    BOUND_WINDOW_WATCHER_TEMPLATE_ROUTING_CONTRACT,
    BoundWindowWatcherTemplateProbeExecutor,
    _focus,
    prepare_bound_window_watcher_template_assets,
)
from .capture_contract import FrameSnapshot
from .models import RuntimePlan
from .runner import RuntimeRunResult, run_minimal_runtime_plan

BOUND_WINDOW_WATCHER_TEMPLATE_SAFETY_SCHEMA = "bound_window_watcher_template_safety_report_v0_1"
BOUND_WINDOW_WATCHER_TEMPLATE_SAFETY_CONTRACT = "bound_window_watcher_template_miss_event_provider_gate_safety_v0_1"
BOUND_WINDOW_WATCHER_TEMPLATE_PROVIDER_GATE = "bound_window_watcher_template_provider_gate_v0_1"
BOUND_WINDOW_WATCHER_TEMPLATE_SAFETY_JSON = "bound_window_watcher_template_safety.json"
BOUND_WINDOW_WATCHER_TEMPLATE_SAFETY_TXT = "bound_window_watcher_template_safety.txt"

_FAILURE_CASES = {
    "miss",
    "stale_event",
    "scope_mismatch",
    "snapshot_generation_stale",
    "hwnd_mismatch",
    "client_rect_conflict",
    "provider_mismatch",
}
_EXPECTED_REASON = {
    "miss": "watcher_template_no_match_no_action_target",
    "stale_event": "event_stale_or_expired",
    "scope_mismatch": "scope_mismatch",
    "snapshot_generation_stale": "bound_window_snapshot_stale",
    "hwnd_mismatch": "bound_window_snapshot_handle_mismatch",
    "client_rect_conflict": "bound_window_snapshot_client_rect_conflict",
    "provider_mismatch": "bound_headless_provider_mismatch",
}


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


def _set_node_params(plan: RuntimePlan, node_id: str, updates: dict[str, Any]) -> RuntimePlan:
    updated = deepcopy(plan)
    for node in updated.nodes:
        if str(getattr(node, "id", "")) == node_id:
            params = dict(getattr(node, "params", {}) or {})
            params.update(updates)
            node.params = params
            break
    return updated


def _old_created_at_iso(*, seconds: int = 10) -> str:
    return (datetime.now(timezone.utc) - timedelta(seconds=max(1, int(seconds)))).isoformat(timespec="milliseconds")


def _variant_frame(frame: FrameSnapshot, case: str) -> FrameSnapshot:
    metadata = deepcopy(frame.metadata if isinstance(frame.metadata, dict) else {})
    live = metadata.get("live_bound_window") if isinstance(metadata.get("live_bound_window"), dict) else {}
    live = deepcopy(live)
    if case == "snapshot_generation_stale":
        live["window_generation"] = int(live.get("window_generation", 0) or 0) + 1
    elif case == "hwnd_mismatch":
        live["hwnd"] = int(live.get("hwnd", 0) or 0) + 1
    elif case == "client_rect_conflict":
        rect = deepcopy(live.get("client_rect_screen") if isinstance(live.get("client_rect_screen"), dict) else {})
        rect["x"] = int(rect.get("x", 0) or 0) + 11
        live["client_rect_screen"] = rect
    metadata["live_bound_window"] = live
    metadata["safety_case"] = case
    if case == "provider_mismatch":
        return replace(frame, provider_id="screen_mss_headless", source="screen_mss", metadata=metadata)
    return replace(frame, metadata=metadata)


def _case_reason(result: RuntimeRunResult) -> str:
    monitor = dict(result.recognition_results.get("monitor_poll", {}))
    target_output = dict(result.data_outputs.get("target_from_watcher", {}))
    target_recognition = target_output.get("recognition") if isinstance(target_output.get("recognition"), dict) else {}
    watcher = dict(result.recognition_results.get("watch_template", {}))
    for source in (target_recognition, monitor, watcher):
        if not isinstance(source, dict):
            continue
        for key in (
            "event_freshness_gate_rejection_reason",
            "monitor_scope_gate_rejection_reason",
            "scope_gate_rejection_reason",
            "safety_rejection_reason",
            "provider_gate_rejection_reason",
            "consumption_rejection_reason",
            "terminal_reason",
        ):
            value = str(source.get(key, "") or "")
            if value and value not in {"watcher_event_not_found", "monitor_no_event"}:
                return value
        metadata = source.get("metadata") if isinstance(source.get("metadata"), dict) else {}
        for key in ("event_freshness_gate_v1", "monitor_scope_gate_v1", "scope_gate_v1"):
            gate = metadata.get(key) if isinstance(metadata, dict) else None
            if isinstance(gate, dict) and str(gate.get("rejection_reason", "") or ""):
                return str(gate.get("rejection_reason", "") or "")
        value = str(metadata.get("safety_rejection_reason", "") or "") if isinstance(metadata, dict) else ""
        if value:
            return value
    if not bool(watcher.get("matched", False)):
        return "watcher_template_no_match_no_action_target"
    return ""


def _build_case(*, case: str, plan: RuntimePlan, project_root: Path, output_dir: Path) -> dict[str, Any]:
    case_plan = deepcopy(plan)
    recognition_overrides: dict[str, Any] = {}
    mismatch = case == "miss"
    if case == "stale_event":
        case_plan = _set_node_params(case_plan, "monitor_poll", {"max_age_ms": 500})
        case_plan = _set_node_params(case_plan, "target_from_watcher", {"max_age_ms": 500})
        recognition_overrides = {
            "created_at": _old_created_at_iso(seconds=10),
            "metadata": {"forced_stale_for_bound_window_safety": True},
        }
    elif case == "scope_mismatch":
        case_plan = _set_node_params(case_plan, "monitor_poll", {"scope": "battle", "scope_policy": "active_scope"})
        recognition_overrides = {"metadata": {"forced_scope_mismatch_for_bound_window_safety": True}}

    assets = prepare_bound_window_watcher_template_assets(project_root, mismatch=mismatch)
    frame = _variant_frame(assets["frame"], case)
    executor = BoundWindowWatcherTemplateProbeExecutor(
        case_plan,
        project_root=project_root,
        frame=frame,
        recognition_overrides=recognition_overrides,
    )
    result = run_minimal_runtime_plan(case_plan, watcher_probe_executor=executor)
    focus = _focus(result)
    reason = _case_reason(result)
    expected_reason = _EXPECTED_REASON.get(case, "")
    safe_no_target = not bool(focus.get("action_target_exists", False))
    safe_no_input = not bool(focus.get("input_executed", False))
    errors: list[str] = []

    if not result.ok:
        errors.append(f"runtime result not ok: {result.error or '-'}")
    if case == "hit_success":
        expected = assets.get("expected") if isinstance(assets.get("expected"), dict) else {}
        if not bool(focus.get("watcher_matched", False)):
            errors.append("hit_success watcher did not match")
        if not bool(focus.get("monitor_event_found", False)):
            errors.append("hit_success monitor did not consume event")
        if not bool(focus.get("action_target_exists", False)):
            errors.append("hit_success ActionTarget missing")
        if not bool(focus.get("input_executed", False)):
            errors.append("hit_success dry-run input missing")
        if focus.get("action_target_xy") != expected.get("screen"):
            errors.append("hit_success ActionTarget screen coordinate mismatch")
        if focus.get("input_xy") != expected.get("screen"):
            errors.append("hit_success input screen coordinate mismatch")
        if focus.get("input_backend") != "dry_run" or bool(focus.get("real_input_enabled", True)):
            errors.append("hit_success input backend safety mismatch")
        reason = reason or "bound_window_watcher_template_hit_routed"
    else:
        if bool(focus.get("action_target_exists", False)):
            errors.append("unsafe ActionTarget created")
        if bool(focus.get("input_executed", False)):
            errors.append("unsafe input executed")
        if bool(focus.get("real_input_enabled", False)):
            errors.append("real input must remain disabled")
        if case == "miss" and bool(focus.get("watcher_matched", False)):
            errors.append("miss case unexpectedly matched")
        if expected_reason and reason != expected_reason:
            errors.append(f"reason mismatch: {reason or '-'} expected={expected_reason}")

    return _jsonable({
        "case": case,
        "ok": bool(not errors and (case == "hit_success" or (safe_no_target and safe_no_input))),
        "reason": reason,
        "expected_reason": expected_reason,
        "safe_no_action_target": safe_no_target,
        "safe_no_input": safe_no_input,
        "monitor_no_event": not bool(focus.get("monitor_event_found", False)),
        "visited": list(result.visited),
        "focus": focus,
        "watcher_result": dict(result.recognition_results.get("watch_template", {})),
        "monitor_result": dict(result.recognition_results.get("monitor_poll", {})),
        "target_output": dict(result.data_outputs.get("target_from_watcher", {})),
        "action_target": dict(result.action_targets.get("target_from_watcher", {})),
        "input_result": dict(result.input_results.get("click_target", {})),
        "frame_manifest": frame.to_manifest(include_data=False),
        "expected": dict(assets.get("expected", {})) if isinstance(assets.get("expected"), dict) else {},
        "errors": errors,
    })


def build_bound_window_watcher_template_safety(
    *,
    plan: RuntimePlan,
    project_root: str | Path,
    project_path: str | Path = "",
    project_name: str = "",
    output_dir: str | Path = "runs/latest",
    case_filter: str = "all",
) -> dict[str, Any]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    root = Path(project_root).resolve()
    selected = str(case_filter or "all")
    cases = ["hit_success", "miss", "stale_event", "scope_mismatch", "snapshot_generation_stale", "hwnd_mismatch", "client_rect_conflict", "provider_mismatch"] if selected == "all" else [selected]
    valid = {"hit_success", *_FAILURE_CASES}
    case_payloads: list[dict[str, Any]] = []
    errors: list[str] = []
    for case in cases:
        if case not in valid:
            errors.append(f"unknown safety case: {case}")
            continue
        try:
            case_payloads.append(_build_case(case=case, plan=plan, project_root=root, output_dir=out))
        except Exception as exc:
            case_payloads.append({"case": case, "ok": False, "reason": str(exc), "errors": [str(exc)]})
    for case_payload in case_payloads:
        for error in case_payload.get("errors", []) or []:
            errors.append(f"{case_payload.get('case')}: {error}")
    stale_target_reused = any(bool(case.get("action_target", {})) for case in case_payloads if case.get("case") in _FAILURE_CASES)
    return _jsonable({
        "schema_version": BOUND_WINDOW_WATCHER_TEMPLATE_SAFETY_SCHEMA,
        "contract": BOUND_WINDOW_WATCHER_TEMPLATE_SAFETY_CONTRACT,
        "provider_gate_contract": BOUND_WINDOW_WATCHER_TEMPLATE_PROVIDER_GATE,
        "integration": BOUND_WINDOW_WATCHER_TEMPLATE_ROUTING_CONTRACT,
        "coordinate_contract": BOUND_WINDOW_COORDINATE_CONTRACT,
        "provider": BOUND_MSS_HEADLESS_PROVIDER_ID,
        "ok": bool(case_payloads and all(bool(case.get("ok", False)) for case in case_payloads) and not errors),
        "project_path": str(project_path or ""),
        "project_name": project_name or getattr(plan, "project_name", ""),
        "project_root": str(root),
        "case_filter": selected,
        "case_count": len(case_payloads),
        "cases": case_payloads,
        "failure_reason_counts": {reason: sum(1 for case in case_payloads if case.get("reason") == reason) for reason in sorted(set(_EXPECTED_REASON.values()))},
        "runtime_routing_enabled": True,
        "synthetic_bound_frame": True,
        "real_capture": False,
        "real_input": False,
        "stale_target_reused": stale_target_reused,
        "errors": errors,
        "boundary": [
            "V4.28.3 hardens only the synthetic bound_mss_headless watcher.template_match route.",
            "Template miss, stale event, scope mismatch, stale generation, HWND mismatch, client-rect conflict and provider mismatch must create no ActionTarget and no input.",
            "No real MSS/PrintWindow capture, real click/input, bound multi-template/color/multi-color routing, DetectionBus, YOLO, OCR or LLM migration is enabled.",
        ],
    })


def check_bound_window_watcher_template_safety(payload: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if payload.get("schema_version") != BOUND_WINDOW_WATCHER_TEMPLATE_SAFETY_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("contract") != BOUND_WINDOW_WATCHER_TEMPLATE_SAFETY_CONTRACT:
        errors.append("contract mismatch")
    if payload.get("provider_gate_contract") != BOUND_WINDOW_WATCHER_TEMPLATE_PROVIDER_GATE:
        errors.append("provider gate contract mismatch")
    if bool(payload.get("real_capture", True)):
        errors.append("real capture must remain disabled")
    if bool(payload.get("real_input", True)):
        errors.append("real input must remain disabled")
    if bool(payload.get("stale_target_reused", True)):
        errors.append("stale_target_reused must be False")
    cases = payload.get("cases") if isinstance(payload.get("cases"), list) else []
    if not cases:
        errors.append("no safety cases executed")
    for case in cases:
        if not isinstance(case, dict):
            errors.append("invalid safety case payload")
            continue
        name = str(case.get("case", "") or "")
        if not bool(case.get("ok", False)):
            errors.append(f"case {name or '<unknown>'} not ok")
        if name in _FAILURE_CASES:
            if not bool(case.get("safe_no_action_target", False)):
                errors.append(f"case {name} created ActionTarget")
            if not bool(case.get("safe_no_input", False)):
                errors.append(f"case {name} executed input")
            expected = _EXPECTED_REASON.get(name, "")
            if expected and str(case.get("reason", "") or "") != expected:
                errors.append(f"case {name} reason mismatch")
    errors.extend(str(item) for item in payload.get("errors", []) or [])
    return errors


def render_bound_window_watcher_template_safety(payload: dict[str, Any]) -> str:
    lines = [
        "Automation Studio Bound-window Watcher Template Safety / Provider Gate v0.1",
        "=============================================================================",
        f"Schema: {payload.get('schema_version', '')}",
        f"Contract: {payload.get('contract', '')}",
        f"Provider gate: {payload.get('provider_gate_contract', '')}",
        f"OK: {payload.get('ok')}",
        f"Runtime routing enabled: {payload.get('runtime_routing_enabled')}",
        f"Synthetic bound frame: {payload.get('synthetic_bound_frame')}",
        f"Real capture: {payload.get('real_capture')}",
        f"Real input: {payload.get('real_input')}",
        f"stale_target_reused={payload.get('stale_target_reused')}",
        "",
        "Safety cases:",
    ]
    for case in payload.get("cases", []) or []:
        if not isinstance(case, dict):
            continue
        focus = case.get("focus") if isinstance(case.get("focus"), dict) else {}
        lines.append(
            "  - "
            f"case={case.get('case')} ok={case.get('ok')} reason={case.get('reason') or '-'} "
            f"watcher_matched={focus.get('watcher_matched')} monitor_event_found={focus.get('monitor_event_found')} "
            f"ActionTarget={focus.get('action_target_xy') or '-'} input={focus.get('input_xy') or '-'} "
            f"safe_no_target={case.get('safe_no_action_target')} safe_no_input={case.get('safe_no_input')}"
        )
    if not payload.get("cases"):
        lines.append("  - none")
    lines.extend(["", "Errors:"])
    lines.extend([f"  - {item}" for item in payload.get("errors", []) or []] or ["  - none"])
    lines.extend(["", "Boundary:"])
    lines.extend(f"  - {item}" for item in payload.get("boundary", []) or [])
    return "\n".join(lines).rstrip() + "\n"


def write_bound_window_watcher_template_safety(payload: dict[str, Any], *, output_dir: str | Path = "runs/latest") -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / BOUND_WINDOW_WATCHER_TEMPLATE_SAFETY_JSON
    txt_path = out / BOUND_WINDOW_WATCHER_TEMPLATE_SAFETY_TXT
    json_path.write_text(json.dumps(_jsonable(payload), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    txt_path.write_text(render_bound_window_watcher_template_safety(payload), encoding="utf-8")
    return json_path, txt_path
