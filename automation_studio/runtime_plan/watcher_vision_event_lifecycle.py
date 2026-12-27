from __future__ import annotations

import json
from pathlib import Path
from typing import Any

WATCHER_VISION_EVENT_LIFECYCLE_SCHEMA = "watcher_vision_event_lifecycle_stale_guard_preflight_report_v0_1"
WATCHER_VISION_EVENT_LIFECYCLE_CONTRACT = "watcher_vision_event_lifecycle_stale_guard_preflight_v0_1"
WATCHER_VISION_EVENT_LIFECYCLE_JSON = "watcher_vision_event_lifecycle_stale_guard.json"
WATCHER_VISION_EVENT_LIFECYCLE_TXT = "watcher_vision_event_lifecycle_stale_guard.txt"


def _jsonable(value: Any) -> Any:
    try:
        json.dumps(value, ensure_ascii=False)
        return value
    except TypeError:
        if isinstance(value, dict):
            return {str(k): _jsonable(v) for k, v in value.items()}
        if isinstance(value, (list, tuple, set)):
            return [_jsonable(v) for v in value]
        return str(value)


def _event_case(
    *,
    case: str,
    event_id: str,
    watcher_node: str,
    recognition_source: str,
    frame_id: str,
    event_scope: str,
    active_scope: str,
    produced_at_ms: int,
    consumed_at_ms: int,
    max_age_ms: int,
    expected_accept: bool,
) -> dict[str, Any]:
    age_ms = max(0, int(consumed_at_ms) - int(produced_at_ms))
    is_stale = age_ms > int(max_age_ms)
    scope_matched = str(event_scope or "") == str(active_scope or "")
    accepted = bool((not is_stale) and scope_matched)
    if accepted:
        rejection_reason = ""
    elif is_stale:
        rejection_reason = "event_stale_or_expired"
    else:
        rejection_reason = "scope_mismatch"
    return {
        "schema_version": "watcher_vision_event_lifecycle_case_v0_1",
        "case": case,
        "event_id": event_id,
        "watcher_node": watcher_node,
        "recognition_source": recognition_source,
        "frame_id": frame_id,
        "timestamp_ms": int(produced_at_ms),
        "produced_at_ms": int(produced_at_ms),
        "consumed_at_ms": int(consumed_at_ms),
        "age_ms": age_ms,
        "ttl_ms": int(max_age_ms),
        "max_age_ms": int(max_age_ms),
        "event_scope": event_scope,
        "active_scope": active_scope,
        "scope_matched": scope_matched,
        "is_stale": is_stale,
        "accepted": accepted,
        "expected_accept": bool(expected_accept),
        "rejection_reason": rejection_reason,
        "action_target_created": bool(accepted),
        "input_dry_run_executed": bool(accepted),
        "real_input": False,
    }


def build_watcher_vision_event_lifecycle_preflight(
    *,
    active_scope: str = "battle",
    now_ms: int = 10_000,
    max_age_ms: int = 500,
    input_backend: str = "dry_run",
) -> dict[str, Any]:
    """Build a deterministic synthetic preflight report for watcher event freshness.

    This intentionally does not enable watcher vision runtime routing. It only fixes
    the contract that a future watcher vision event must satisfy before a monitor or
    target bridge may consume it.
    """

    fresh = _event_case(
        case="fresh_event_consumed",
        event_id="evt_fresh_template_001",
        watcher_node="watch_template",
        recognition_source="watcher_template_match",
        frame_id="frame_0003",
        event_scope=active_scope,
        active_scope=active_scope,
        produced_at_ms=now_ms - 120,
        consumed_at_ms=now_ms,
        max_age_ms=max_age_ms,
        expected_accept=True,
    )
    stale = _event_case(
        case="stale_event_rejected",
        event_id="evt_stale_template_001",
        watcher_node="watch_template",
        recognition_source="watcher_template_match",
        frame_id="frame_0001",
        event_scope=active_scope,
        active_scope=active_scope,
        produced_at_ms=now_ms - (max_age_ms + 350),
        consumed_at_ms=now_ms,
        max_age_ms=max_age_ms,
        expected_accept=False,
    )
    scope_mismatch = _event_case(
        case="scope_mismatch_rejected",
        event_id="evt_scope_menu_001",
        watcher_node="watch_menu",
        recognition_source="watcher_color_match",
        frame_id="frame_0004",
        event_scope="menu",
        active_scope=active_scope,
        produced_at_ms=now_ms - 80,
        consumed_at_ms=now_ms,
        max_age_ms=max_age_ms,
        expected_accept=False,
    )
    cases = [fresh, stale, scope_mismatch]
    errors: list[str] = []
    for item in cases:
        if bool(item["accepted"]) != bool(item["expected_accept"]):
            errors.append(f"{item['case']} expected_accept mismatch")
    stale_target_reused = any(
        (not bool(item["accepted"])) and (bool(item["action_target_created"]) or bool(item["input_dry_run_executed"]))
        for item in cases
    )
    if stale_target_reused:
        errors.append("stale_or_rejected_event_created_action_target")
    return _jsonable({
        "schema_version": WATCHER_VISION_EVENT_LIFECYCLE_SCHEMA,
        "contract": WATCHER_VISION_EVENT_LIFECYCLE_CONTRACT,
        "integration": WATCHER_VISION_EVENT_LIFECYCLE_CONTRACT,
        "ok": len(errors) == 0,
        "runtime_routing_enabled": False,
        "input_backend": str(input_backend or "dry_run"),
        "real_input": False,
        "active_scope": active_scope,
        "now_ms": int(now_ms),
        "max_age_ms": int(max_age_ms),
        "event_count": len(cases),
        "fresh_consumed": bool(fresh["accepted"]),
        "stale_rejected": (not bool(stale["accepted"])) and stale.get("rejection_reason") == "event_stale_or_expired",
        "scope_mismatch_rejected": (not bool(scope_mismatch["accepted"])) and scope_mismatch.get("rejection_reason") == "scope_mismatch",
        "stale_target_reused": stale_target_reused,
        "cases": cases,
        "errors": errors,
        "boundary": [
            "V4.25.2 is event lifecycle / stale guard preflight only: watcher vision runtime routing remains disabled.",
            "A watcher vision event may be consumed only when it is within max_age_ms and its scope matches active_scope.",
            "Expired or scope-mismatched events must not create ActionTarget xy or input dry-run xy.",
            "No real mouse click, real input, bound-window headless capture, DetectionBus, YOLO, OCR, or LLM migration is performed.",
        ],
    })


def check_watcher_vision_event_lifecycle_preflight(payload: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if payload.get("schema_version") != WATCHER_VISION_EVENT_LIFECYCLE_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("contract") != WATCHER_VISION_EVENT_LIFECYCLE_CONTRACT:
        errors.append("contract mismatch")
    if bool(payload.get("runtime_routing_enabled", True)):
        errors.append("runtime_routing_enabled must remain False in preflight")
    if not bool(payload.get("fresh_consumed", False)):
        errors.append("fresh event was not consumed")
    if not bool(payload.get("stale_rejected", False)):
        errors.append("stale event was not rejected")
    if not bool(payload.get("scope_mismatch_rejected", False)):
        errors.append("scope mismatch event was not rejected")
    if bool(payload.get("stale_target_reused", True)):
        errors.append("stale_target_reused must be False")
    cases = payload.get("cases") if isinstance(payload.get("cases"), list) else []
    if len(cases) != 3:
        errors.append("expected exactly 3 lifecycle cases")
    for item in cases:
        if not isinstance(item, dict):
            errors.append("case item must be object")
            continue
        if (not bool(item.get("accepted"))) and (bool(item.get("action_target_created")) or bool(item.get("input_dry_run_executed"))):
            errors.append(f"rejected case created target/input: {item.get('case')}")
        if bool(item.get("real_input")):
            errors.append(f"case unexpectedly enables real input: {item.get('case')}")
    errors.extend(str(e) for e in payload.get("errors", []) or [])
    return errors


def render_watcher_vision_event_lifecycle_text(payload: dict[str, Any]) -> str:
    lines = [
        "Automation Studio Watcher Vision Event Lifecycle / Stale Guard Preflight v0.1",
        "=============================================================================",
        f"Schema: {payload.get('schema_version', '')}",
        f"Contract: {payload.get('contract', '')}",
        f"OK: {payload.get('ok')}",
        f"Runtime routing enabled: {payload.get('runtime_routing_enabled')}",
        f"Active scope: {payload.get('active_scope')} max_age_ms={payload.get('max_age_ms')}",
        f"fresh_consumed={payload.get('fresh_consumed')} stale_rejected={payload.get('stale_rejected')} scope_mismatch_rejected={payload.get('scope_mismatch_rejected')}",
        f"stale_target_reused={payload.get('stale_target_reused')} real_input={payload.get('real_input')}",
        "",
        "Lifecycle cases:",
    ]
    for item in payload.get("cases", []) or []:
        if not isinstance(item, dict):
            continue
        lines.append(
            "  - "
            f"case={item.get('case')} event={item.get('event_id')} watcher={item.get('watcher_node')} "
            f"source={item.get('recognition_source')} frame={item.get('frame_id')} "
            f"age_ms={item.get('age_ms')} max_age_ms={item.get('max_age_ms')} "
            f"scope={item.get('event_scope')} active_scope={item.get('active_scope')} "
            f"accepted={item.get('accepted')} stale={item.get('is_stale')} reason={item.get('rejection_reason') or '-'}"
        )
    if not payload.get("cases"):
        lines.append("  - none")
    lines.extend(["", "Boundary:"])
    for item in payload.get("boundary", []) or []:
        lines.append(f"  - {item}")
    errors = payload.get("errors", []) or []
    if errors:
        lines.extend(["", "Errors:"])
        for item in errors:
            lines.append(f"  - {item}")
    return "\n".join(lines).rstrip() + "\n"


def write_watcher_vision_event_lifecycle_report(payload: dict[str, Any], *, output_dir: str | Path = "runs/latest") -> dict[str, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / WATCHER_VISION_EVENT_LIFECYCLE_JSON
    txt_path = out / WATCHER_VISION_EVENT_LIFECYCLE_TXT
    json_path.write_text(json.dumps(_jsonable(payload), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    txt_path.write_text(render_watcher_vision_event_lifecycle_text(payload), encoding="utf-8")
    return {WATCHER_VISION_EVENT_LIFECYCLE_JSON: json_path, WATCHER_VISION_EVENT_LIFECYCLE_TXT: txt_path}
