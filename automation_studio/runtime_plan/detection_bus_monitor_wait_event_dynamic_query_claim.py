from __future__ import annotations

import json
import threading
import time
from copy import deepcopy
from pathlib import Path
from typing import Any, Callable

from .detection_bus_preflight import (
    DETECTION_BUS_CLAIM_LEASE_CONTRACT,
    DetectionBusPrototype,
)
from .detection_bus_monitor_wait_event_dynamic_query import release_wait_event_claim
from .models import RuntimeEdge, RuntimeNode, RuntimePlan
from .run_control import RunControl, create_run_control
from .runner import RuntimeRunResult, run_minimal_runtime_plan

DETECTION_BUS_MONITOR_WAIT_EVENT_DYNAMIC_SCHEMA = (
    "detection_bus_monitor_wait_event_dynamic_query_claim_lease_release_report_v0_1"
)
DETECTION_BUS_MONITOR_WAIT_EVENT_DYNAMIC_CONTRACT = (
    "detection_bus_monitor_wait_event_dynamic_query_claim_lease_release_prototype_v0_1"
)
DETECTION_BUS_MONITOR_WAIT_EVENT_DYNAMIC_JSON = (
    "detection_bus_monitor_wait_event_dynamic_query_claim.json"
)
DETECTION_BUS_MONITOR_WAIT_EVENT_DYNAMIC_TXT = (
    "detection_bus_monitor_wait_event_dynamic_query_claim.txt"
)


def _wait_plan(*, case: str, timeout_ms: int = 55, interval_ms: int = 2) -> RuntimePlan:
    return RuntimePlan(
        project_name=f"V4.33.1 Wait Event Dynamic Query {case}",
        entry_node="start",
        settings={"description": "DetectionBus wait-event shadow dynamic query; dry-run only."},
        nodes=[
            RuntimeNode(id="start", op="noop", task_type="diagnostic", source_node="start", spec="core.start"),
            RuntimeNode(
                id="monitor",
                op="monitor_wait_event",
                task_type="monitor",
                params={
                    "mock_event": False,
                    "timeout_ms": timeout_ms,
                    "interval_ms": interval_ms,
                    "monitor_name": f"wait_{case}",
                    "scope": "",
                    "scope_policy": "explicit_or_any",
                },
                source_node="monitor",
                spec="monitor.wait_event",
            ),
            RuntimeNode(id="log_event", op="log", task_type="diagnostic", params={"message": "event"}, source_node="log_event", spec="core.log"),
            RuntimeNode(id="log_timeout", op="log", task_type="diagnostic", params={"message": "timeout"}, source_node="log_timeout", spec="core.log"),
        ],
        edges=[
            RuntimeEdge("e_start_monitor", "exec", "start", "success", "monitor", "exec_in"),
            RuntimeEdge("e_event", "exec", "monitor", "event", "log_event", "exec_in"),
            RuntimeEdge("e_timeout", "exec", "monitor", "timeout", "log_timeout", "exec_in"),
        ],
        meta={
            "source_schema": "runtime_plan_v1",
            "prototype_contract": DETECTION_BUS_MONITOR_WAIT_EVENT_DYNAMIC_CONTRACT,
        },
    )


def _publish(
    bus: DetectionBusPrototype,
    *,
    event_id: str,
    scope: str = "inline",
    state: str = "default",
    ttl_ms: int = 500,
    now: float | None = None,
) -> dict[str, Any]:
    return bus.publish(
        event_id=event_id,
        run_id=bus.run_id,
        frame_id=f"frame_{event_id}",
        source="watcher.template_match",
        source_node="watch_template",
        source_op="watcher_template_match",
        source_port="result",
        source_type="watcher",
        scope=scope,
        state=state,
        ttl_ms=ttl_ms,
        timestamp_monotonic=time.monotonic() if now is None else float(now),
        coordinate_space="screen",
        payload={
            "matched": True,
            "score": 0.97,
            "point": {"x": 370, "y": 213},
            "legacy_event_id": f"legacy_{event_id}",
        },
        target_provenance={"anchor": "box.center", "coordinate_space": "screen"},
    )


def _monitor_output(result: RuntimeRunResult | None) -> dict[str, Any]:
    if result is None:
        return {}
    value = result.data_outputs.get("monitor")
    return dict(value) if isinstance(value, dict) else {}


def _dynamic_record(result: RuntimeRunResult | None) -> dict[str, Any]:
    if result is None:
        return {}
    for item in result.detection_bus_v2_monitor_results:
        if isinstance(item, dict) and item.get("contract") == (
            "detection_bus_monitor_wait_event_dynamic_query_claim_lease_release_v0_1"
        ):
            return dict(item)
    return {}


def _run_threaded(
    *,
    case: str,
    bus: DetectionBusPrototype,
    enabled: bool,
    action: Callable[[RunControl, DetectionBusPrototype], None] | None = None,
    timeout_ms: int = 55,
    interval_ms: int = 2,
) -> tuple[RuntimeRunResult | None, RunControl]:
    control = create_run_control(run_id=bus.run_id)
    holder: dict[str, RuntimeRunResult] = {}

    def target() -> None:
        holder["result"] = run_minimal_runtime_plan(
            _wait_plan(case=case, timeout_ms=timeout_ms, interval_ms=interval_ms),
            run_control=control,
            detection_bus_v2=bus,
            detection_bus_v2_monitor_wait_event_dynamic_query_claim=enabled,
            detection_bus_v2_monitor_wait_event_claim_lease_ms=100,
            skip_wait=False,
        )

    thread = threading.Thread(target=target, name=f"wait-dynamic-{case}", daemon=True)
    thread.start()
    deadline = time.monotonic() + 0.5
    while time.monotonic() < deadline:
        if any(event.event == "started" for event in control.events):
            break
        time.sleep(0.001)
    if action is not None:
        action(control, bus)
    thread.join(timeout=1.5)
    return holder.get("result"), control


def _wait_for_claim(bus: DetectionBusPrototype, *, timeout: float = 0.5) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if int(bus.snapshot().get("claimed_event_count", 0) or 0) > 0:
            return True
        time.sleep(0.001)
    return False


def _runtime_case(
    name: str,
    *,
    result: RuntimeRunResult | None,
    bus: DetectionBusPrototype,
    control: RunControl,
    expect_claim: bool,
    expect_release: bool,
    expect_ok: bool = True,
    expected_error_token: str = "",
) -> dict[str, Any]:
    monitor = _monitor_output(result)
    dynamic = _dynamic_record(result)
    snapshot = bus.snapshot()
    error = str(result.error if result is not None else "missing result")
    error_ok = not expected_error_token or expected_error_token in error
    passed = bool(
        result is not None
        and bool(result.ok) == expect_ok
        and error_ok
        and (not expect_ok or str(monitor.get("monitor_outcome", "")) == "timeout")
        and bool(dynamic.get("claim_succeeded", False)) == expect_claim
        and bool(dynamic.get("release_succeeded", False)) == expect_release
        and int(snapshot.get("acked_event_count", 0) or 0) == 0
        and not result.action_targets
        and not result.input_results
    )
    if expect_release:
        passed = passed and int(snapshot.get("claimed_event_count", 0) or 0) == 0
    return {
        "case": name,
        "category": "runtime_shadow_wait",
        "ok": passed,
        "run_ok": bool(result.ok) if result is not None else False,
        "run_state": str(result.run_state if result is not None else ""),
        "error": error,
        "legacy_monitor_outcome": str(monitor.get("monitor_outcome", "")),
        "legacy_wait_attempted": bool(monitor.get("wait_attempted", False)),
        "dynamic_record": dynamic,
        "snapshot": snapshot,
        "control_events": control.events_as_dicts(),
        "action_target_created": bool(result.action_targets) if result is not None else False,
        "input_executed": bool(result.input_results) if result is not None else False,
    }


def build_detection_bus_monitor_wait_event_dynamic_query_claim() -> dict[str, Any]:
    cases: list[dict[str, Any]] = []

    # 1. Default-off baseline remains byte-for-byte legacy behavior.
    bus = DetectionBusPrototype(run_id="run_wait_default_off", default_ttl_ms=500)
    def publish_default_off(_control: RunControl, target_bus: DetectionBusPrototype) -> None:
        time.sleep(0.008)
        _publish(target_bus, event_id="evt_default_off")
    result, control = _run_threaded(case="default_off", bus=bus, enabled=False, action=publish_default_off)
    monitor = _monitor_output(result)
    snapshot = bus.snapshot()
    cases.append({
        "case": "feature_flag_default_off",
        "category": "default_off",
        "ok": bool(result and result.ok)
        and str(monitor.get("monitor_outcome", "")) == "timeout"
        and not result.detection_bus_v2_monitor_results
        and int(snapshot.get("claimed_event_count", 0) or 0) == 0
        and int(snapshot.get("released_claim_count", 0) or 0) == 0,
        "legacy_monitor_outcome": str(monitor.get("monitor_outcome", "")),
        "snapshot": snapshot,
        "control_events": control.events_as_dicts(),
    })

    # 2. Event arriving during wait is shadow-claimed then released on legacy timeout.
    bus = DetectionBusPrototype(run_id="run_wait_dynamic_arrival", default_ttl_ms=500)
    def publish_dynamic(_control: RunControl, target_bus: DetectionBusPrototype) -> None:
        time.sleep(0.010)
        _publish(target_bus, event_id="evt_dynamic_arrival")
    result, control = _run_threaded(case="dynamic_arrival", bus=bus, enabled=True, action=publish_dynamic)
    cases.append(_runtime_case(
        "dynamic_arrival_claim_release_on_timeout",
        result=result, bus=bus, control=control, expect_claim=True, expect_release=True,
    ))

    # 3. A pre-existing event is found by the initial bounded query.
    bus = DetectionBusPrototype(run_id="run_wait_preexisting", default_ttl_ms=500)
    _publish(bus, event_id="evt_preexisting")
    result, control = _run_threaded(case="preexisting", bus=bus, enabled=True)
    item = _runtime_case(
        "preexisting_event_initial_query_claim_release",
        result=result, bus=bus, control=control, expect_claim=True, expect_release=True,
    )
    item["initial_query_found"] = bool(_dynamic_record(result).get("query_attempt_count", 0) >= 1)
    item["ok"] = bool(item["ok"] and item["initial_query_found"])
    cases.append(item)

    # 4-6. Scope/state/TTL isolation remain fail-closed.
    for name, kwargs in (
        ("scope_mismatch_ignored", {"scope": "menu"}),
        ("state_mismatch_ignored", {"state": "battle"}),
        ("expired_event_ignored", {"ttl_ms": 5, "now": time.monotonic() - 1.0}),
    ):
        bus = DetectionBusPrototype(run_id=f"run_wait_{name}", default_ttl_ms=500)
        _publish(bus, event_id=f"evt_{name}", **kwargs)
        result, control = _run_threaded(case=name, bus=bus, enabled=True, timeout_ms=25)
        cases.append(_runtime_case(
            name,
            result=result, bus=bus, control=control, expect_claim=False, expect_release=False,
        ))

    # 7. A competing active claim is excluded from the wait consumer query.
    bus = DetectionBusPrototype(run_id="run_wait_competing", default_ttl_ms=500)
    _publish(bus, event_id="evt_competing")
    competing = bus.claim(
        "evt_competing", consumer_id="other_consumer", run_id=bus.run_id,
        scope="inline", lease_ms=400,
    )
    result, control = _run_threaded(case="competing", bus=bus, enabled=True, timeout_ms=25)
    item = _runtime_case(
        "competing_consumer_claim_excluded",
        result=result, bus=bus, control=control, expect_claim=False, expect_release=False,
    )
    item["competing_claim"] = competing
    item["ok"] = bool(item["ok"] and competing.get("ok") and int(bus.snapshot().get("claimed_event_count", 0) or 0) == 1)
    bus.release(
        "evt_competing", claim_id=str(competing.get("claim_id", "")),
        consumer_id="other_consumer", run_id=bus.run_id, reason="case_cleanup",
    )
    cases.append(item)

    # 8. Explicit release makes an event claimable again.
    t0 = 1000.0
    bus = DetectionBusPrototype(run_id="run_release_reclaim", default_ttl_ms=500)
    _publish(bus, event_id="evt_release", now=t0)
    claim = bus.claim("evt_release", consumer_id="consumer_a", run_id=bus.run_id, scope="inline", now_monotonic=t0 + 0.01, lease_ms=200)
    release = bus.release("evt_release", claim_id=str(claim.get("claim_id", "")), consumer_id="consumer_a", run_id=bus.run_id, now_monotonic=t0 + 0.02, reason="retry")
    reclaim = bus.claim("evt_release", consumer_id="consumer_b", run_id=bus.run_id, scope="inline", now_monotonic=t0 + 0.03, lease_ms=200)
    cases.append({
        "case": "manual_release_allows_reclaim", "category": "claim_lifecycle",
        "ok": bool(claim.get("ok") and release.get("ok") and reclaim.get("ok")),
        "claim": claim, "release": release, "reclaim": reclaim,
    })

    # 9. Abandon is explicit and also makes the event claimable again.
    bus = DetectionBusPrototype(run_id="run_abandon_reclaim", default_ttl_ms=500)
    _publish(bus, event_id="evt_abandon", now=t0)
    claim = bus.claim("evt_abandon", consumer_id="consumer_a", run_id=bus.run_id, scope="inline", now_monotonic=t0 + 0.01, lease_ms=200)
    abandon = bus.abandon("evt_abandon", claim_id=str(claim.get("claim_id", "")), consumer_id="consumer_a", run_id=bus.run_id, now_monotonic=t0 + 0.02, reason="consumer_cancelled")
    reclaim = bus.claim("evt_abandon", consumer_id="consumer_b", run_id=bus.run_id, scope="inline", now_monotonic=t0 + 0.03, lease_ms=200)
    cases.append({
        "case": "abandon_allows_reclaim", "category": "claim_lifecycle",
        "ok": bool(claim.get("ok") and abandon.get("ok") and abandon.get("operation") == "abandon" and reclaim.get("ok")),
        "claim": claim, "abandon": abandon, "reclaim": reclaim,
    })

    # 10. Lease expiry auto-releases a dead consumer claim.
    bus = DetectionBusPrototype(run_id="run_lease_expiry", default_ttl_ms=500)
    _publish(bus, event_id="evt_lease", now=t0)
    claim = bus.claim("evt_lease", consumer_id="dead_consumer", run_id=bus.run_id, scope="inline", now_monotonic=t0 + 0.01, lease_ms=10)
    query = bus.query(run_id=bus.run_id, scope="inline", state="default", unclaimed_only=True, now_monotonic=t0 + 0.03)
    snapshot = bus.snapshot(now_monotonic=t0 + 0.03)
    terminal_cleanup = release_wait_event_claim(
        bus,
        claim=claim,
        run_id=bus.run_id,
        reason="terminal_cleanup_after_lease_expiry",
    )
    cases.append({
        "case": "claim_lease_expiry_auto_release", "category": "claim_lifecycle",
        "ok": bool(
            claim.get("ok")
            and int(query.get("candidate_count", 0) or 0) == 1
            and int(snapshot.get("claimed_event_count", 0) or 0) == 0
            and int(snapshot.get("released_claim_count", 0) or 0) == 1
            and snapshot.get("claim_releases", [{}])[0].get("disposition") == "expired"
            and terminal_cleanup.get("ok")
            and terminal_cleanup.get("already_released")
            and terminal_cleanup.get("reason") == "claim_already_released"
        ),
        "claim": claim, "query": query, "snapshot": snapshot, "terminal_cleanup": terminal_cleanup,
    })

    # 11-12. Stop/cancel abandon an active shadow claim in the same run.
    for name, request, token in (
        ("stop_after_claim", lambda ctl: ctl.request_stop("prototype stop"), "stopped"),
        ("cancel_after_claim", lambda ctl: ctl.request_cancel("prototype cancel"), "cancelled"),
    ):
        bus = DetectionBusPrototype(run_id=f"run_wait_{name}", default_ttl_ms=500)
        def action(control: RunControl, target_bus: DetectionBusPrototype, request=request, name=name) -> None:
            time.sleep(0.008)
            _publish(target_bus, event_id=f"evt_{name}")
            _wait_for_claim(target_bus)
            request(control)
        result, control = _run_threaded(case=name, bus=bus, enabled=True, action=action, timeout_ms=150)
        item = _runtime_case(
            name, result=result, bus=bus, control=control,
            expect_claim=True, expect_release=True, expect_ok=False, expected_error_token=token,
        )
        release = _dynamic_record(result).get("release", {}) if result is not None else {}
        item["ok"] = bool(item["ok"] and release.get("disposition") == "abandoned")
        cases.append(item)

    # 13. Pause suspends polling; resume continues, claims, then releases.
    bus = DetectionBusPrototype(run_id="run_wait_pause_resume", default_ttl_ms=500)
    def pause_resume(control: RunControl, target_bus: DetectionBusPrototype) -> None:
        time.sleep(0.008)
        control.request_pause("prototype pause")
        _publish(target_bus, event_id="evt_pause_resume")
        time.sleep(0.012)
        control.resume("prototype resume")
    result, control = _run_threaded(case="pause_resume", bus=bus, enabled=True, action=pause_resume, timeout_ms=70)
    item = _runtime_case(
        "pause_resume_then_claim_release", result=result, bus=bus, control=control,
        expect_claim=True, expect_release=True,
    )
    events = [str(value.get("event", "")) for value in control.events_as_dicts()]
    item["ok"] = bool(item["ok"] and "pause_wait" in events and "resumed" in events)
    cases.append(item)

    # 14. Claim identity guards prevent a foreign release.
    bus = DetectionBusPrototype(run_id="run_release_guard", default_ttl_ms=500)
    _publish(bus, event_id="evt_guard", now=t0)
    claim = bus.claim("evt_guard", consumer_id="owner", run_id=bus.run_id, scope="inline", now_monotonic=t0 + 0.01, lease_ms=200)
    wrong_claim = bus.release("evt_guard", claim_id="wrong", consumer_id="owner", run_id=bus.run_id, now_monotonic=t0 + 0.02)
    wrong_consumer = bus.release("evt_guard", claim_id=str(claim.get("claim_id", "")), consumer_id="intruder", run_id=bus.run_id, now_monotonic=t0 + 0.03)
    correct = bus.release("evt_guard", claim_id=str(claim.get("claim_id", "")), consumer_id="owner", run_id=bus.run_id, now_monotonic=t0 + 0.04)
    cases.append({
        "case": "release_identity_guards", "category": "claim_lifecycle",
        "ok": bool(claim.get("ok") and wrong_claim.get("reason") == "claim_id_mismatch" and wrong_consumer.get("reason") == "consumer_id_mismatch" and correct.get("ok")),
        "claim": claim, "wrong_claim": wrong_claim, "wrong_consumer": wrong_consumer, "correct_release": correct,
    })

    failed = [str(item.get("case", "")) for item in cases if not bool(item.get("ok", False))]
    payload = {
        "schema_version": DETECTION_BUS_MONITOR_WAIT_EVENT_DYNAMIC_SCHEMA,
        "contract": DETECTION_BUS_MONITOR_WAIT_EVENT_DYNAMIC_CONTRACT,
        "claim_lease_contract": DETECTION_BUS_CLAIM_LEASE_CONTRACT,
        "ok": not failed,
        "case_count": len(cases),
        "passed_case_count": len(cases) - len(failed),
        "failed_case_count": len(failed),
        "failed_cases": failed,
        "case_checks": {str(item.get("case", "")): bool(item.get("ok", False)) for item in cases},
        "cases": cases,
        "resolved_blockers": [
            "dynamic_detection_bus_query_during_wait_not_implemented",
            "claimed_event_release_or_abandon_not_implemented",
        ],
        "resolved_blocker_count": 2,
        "dynamic_detection_bus_query_during_wait": True,
        "claim_lease_supported": True,
        "claimed_event_release_supported": True,
        "claimed_event_abandon_supported": True,
        "feature_flag_default": False,
        "shadow_runtime_integration_enabled": True,
        "authoritative_runtime_integration_enabled": False,
        "legacy_monitor_authoritative": True,
        "monitor_routes_from_detection_bus": False,
        "action_target_consumes_detection_bus": False,
        "ack_enabled": False,
        "projection_enabled": False,
        "controlled_route_enabled": False,
        "runtime_plan_schema_changed": False,
        "real_input": False,
        "safe_no_action_target": not any(bool(item.get("action_target_created", False)) for item in cases),
        "safe_no_input": not any(bool(item.get("input_executed", False)) for item in cases),
        "readiness_status": "READY_FOR_WAIT_EVENT_READ_ONLY_PROJECTION_PROTOTYPE",
        "next_slice": "V4.33.2 DetectionBus Monitor Wait-Event Read-Only Result Projection Prototype",
        "boundary": [
            "The feature is opt-in and defaults off.",
            "DetectionBus is queried cooperatively during monitor.wait_event only in shadow mode.",
            "A successful shadow claim never changes the legacy event/timeout route.",
            "Every owned claim is released or abandoned before the node exits; lease expiry recovers dead claims.",
            "No ack, projection, controlled route, ActionTarget migration, RuntimePlan schema change or real input.",
        ],
        "errors": [],
    }
    payload["errors"] = check_detection_bus_monitor_wait_event_dynamic_query_claim(payload)
    payload["ok"] = not payload["errors"]
    return payload


def check_detection_bus_monitor_wait_event_dynamic_query_claim(payload: dict[str, Any]) -> list[str]:
    errors = [str(value) for value in payload.get("errors", [])]
    if payload.get("schema_version") != DETECTION_BUS_MONITOR_WAIT_EVENT_DYNAMIC_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("contract") != DETECTION_BUS_MONITOR_WAIT_EVENT_DYNAMIC_CONTRACT:
        errors.append("contract mismatch")
    if int(payload.get("case_count", 0) or 0) != 14:
        errors.append("expected 14 prototype cases")
    if int(payload.get("passed_case_count", 0) or 0) != 14:
        errors.append("all prototype cases must pass")
    if int(payload.get("failed_case_count", 0) or 0) != 0:
        errors.append("prototype case failures present")
    if int(payload.get("resolved_blocker_count", 0) or 0) != 2:
        errors.append("expected two resolved blockers")
    for key in (
        "dynamic_detection_bus_query_during_wait",
        "claim_lease_supported",
        "claimed_event_release_supported",
        "claimed_event_abandon_supported",
        "shadow_runtime_integration_enabled",
        "legacy_monitor_authoritative",
        "safe_no_action_target",
        "safe_no_input",
    ):
        if not bool(payload.get(key, False)):
            errors.append(f"{key} must be true")
    for key in (
        "feature_flag_default",
        "authoritative_runtime_integration_enabled",
        "monitor_routes_from_detection_bus",
        "action_target_consumes_detection_bus",
        "ack_enabled",
        "projection_enabled",
        "controlled_route_enabled",
        "runtime_plan_schema_changed",
        "real_input",
    ):
        if bool(payload.get(key, True)):
            errors.append(f"{key} must be false")
    if payload.get("readiness_status") != "READY_FOR_WAIT_EVENT_READ_ONLY_PROJECTION_PROTOTYPE":
        errors.append("readiness_status mismatch")
    return list(dict.fromkeys(errors))


def render_detection_bus_monitor_wait_event_dynamic_query_claim(payload: dict[str, Any]) -> str:
    lines = [
        "DetectionBus Monitor Wait-Event Dynamic Query + Claim Lease/Release Prototype",
        "===========================================================================",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"Cases: {payload.get('passed_case_count')}/{payload.get('case_count')}",
        f"Resolved blockers: {payload.get('resolved_blocker_count')}",
        f"Readiness: {payload.get('readiness_status')}",
        f"Feature flag default: {payload.get('feature_flag_default')}",
        f"Legacy Monitor authoritative: {payload.get('legacy_monitor_authoritative')}",
        f"Routes from DetectionBus: {payload.get('monitor_routes_from_detection_bus')}",
        f"Ack enabled: {payload.get('ack_enabled')}",
        f"Projection enabled: {payload.get('projection_enabled')}",
        f"Controlled route enabled: {payload.get('controlled_route_enabled')}",
        f"Real input: {payload.get('real_input')}",
        "",
        "Cases:",
    ]
    for item in payload.get("cases", []):
        if isinstance(item, dict):
            lines.append(f"  - {item.get('case')}: ok={item.get('ok')} category={item.get('category')}")
    lines.extend(["", "Resolved blockers:"])
    lines.extend(f"  - {item}" for item in payload.get("resolved_blockers", []))
    lines.extend(["", "Boundary:"])
    lines.extend(f"  - {item}" for item in payload.get("boundary", []))
    if payload.get("errors"):
        lines.extend(["", "Errors:"])
        lines.extend(f"  - {item}" for item in payload.get("errors", []))
    return "\n".join(lines) + "\n"


def write_detection_bus_monitor_wait_event_dynamic_query_claim(
    payload: dict[str, Any],
    *,
    output_dir: str | Path = "runs/latest",
) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / DETECTION_BUS_MONITOR_WAIT_EVENT_DYNAMIC_JSON
    txt_path = out / DETECTION_BUS_MONITOR_WAIT_EVENT_DYNAMIC_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    txt_path.write_text(render_detection_bus_monitor_wait_event_dynamic_query_claim(payload), encoding="utf-8")
    return json_path, txt_path
