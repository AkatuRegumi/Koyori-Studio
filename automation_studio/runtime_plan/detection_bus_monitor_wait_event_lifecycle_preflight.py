from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from automation_studio.runtime_plan.detection_bus_preflight import DetectionBusPrototype
from automation_studio.runtime_plan.models import RuntimeEdge, RuntimeInputBinding, RuntimeNode, RuntimePlan
from automation_studio.runtime_plan.run_control import RunControl, create_run_control
from automation_studio.runtime_plan.runner import RuntimeProbeResult, RuntimeRunResult, run_minimal_runtime_plan

DETECTION_BUS_MONITOR_WAIT_EVENT_LIFECYCLE_SCHEMA = (
    "detection_bus_monitor_wait_event_lifecycle_preflight_report_v0_1"
)
DETECTION_BUS_MONITOR_WAIT_EVENT_LIFECYCLE_CONTRACT = (
    "detection_bus_monitor_wait_event_lifecycle_preflight_v0_1"
)
DETECTION_BUS_MONITOR_WAIT_EVENT_LIFECYCLE_JSON = (
    "detection_bus_monitor_wait_event_lifecycle_preflight.json"
)
DETECTION_BUS_MONITOR_WAIT_EVENT_LIFECYCLE_TXT = (
    "detection_bus_monitor_wait_event_lifecycle_preflight.txt"
)

_EXPECTED_BLOCKERS = (
    "dynamic_detection_bus_query_during_wait_not_implemented",
    "claimed_event_release_or_abandon_not_implemented",
)


def _wait_plan(
    *,
    case: str,
    with_watcher: bool,
    timeout_ms: int = 24,
    interval_ms: int = 2,
    max_age_ms: int = 0,
    scope: str = "",
) -> RuntimePlan:
    monitor_params: dict[str, Any] = {
        "mock_event": False,
        "timeout_ms": timeout_ms,
        "interval_ms": interval_ms,
        "monitor_name": f"wait_{case}",
        "max_age_ms": max_age_ms,
        "scope": scope,
        "scope_policy": "explicit_or_any",
    }
    nodes = [
        RuntimeNode(id="start", op="noop", task_type="diagnostic", source_node="start", spec="core.start"),
        RuntimeNode(
            id="monitor",
            op="monitor_wait_event",
            task_type="monitor",
            params=monitor_params,
            source_node="monitor",
            spec="monitor.wait_event",
        ),
        RuntimeNode(
            id="log_event",
            op="log",
            task_type="diagnostic",
            params={"message": "event"},
            source_node="log_event",
            spec="core.log",
        ),
        RuntimeNode(
            id="log_timeout",
            op="log",
            task_type="diagnostic",
            params={"message": "timeout"},
            source_node="log_timeout",
            spec="core.log",
        ),
    ]
    edges = [
        RuntimeEdge("e_event", "exec", "monitor", "event", "log_event", "exec_in"),
        RuntimeEdge("e_timeout", "exec", "monitor", "timeout", "log_timeout", "exec_in"),
    ]
    if with_watcher:
        nodes.insert(
            1,
            RuntimeNode(
                id="watch",
                op="watcher_template_match",
                task_type="watcher",
                params={
                    "threshold": 0.85,
                    "mock_hit": True,
                    "mock_score": 0.97,
                    "mock_x": 0,
                    "mock_y": 0,
                    "mock_width": 0,
                    "mock_height": 0,
                    "watcher_name": f"watch_{case}",
                    "coordinate_space": "screen",
                    "timeout": 0.0,
                    "interval": 0.1,
                    "stable_hits": 1,
                    "cooldown": 0.0,
                    "rearm_on_disappear": False,
                    "scope": "",
                    "scope_policy": "explicit_or_any",
                },
                source_node="watch",
                spec="watcher.template_match",
            ),
        )
        monitor = next(node for node in nodes if node.id == "monitor")
        monitor.input_bindings = {
            "watcher_result": RuntimeInputBinding(
                port="watcher_result",
                source_node="watch",
                source_port="result",
                source_type="recognition_result",
                edge_id="e_result",
            )
        }
        edges.extend(
            [
                RuntimeEdge("e_start_watch", "exec", "start", "success", "watch", "exec_in"),
                RuntimeEdge("e_watch_monitor", "exec", "watch", "success", "monitor", "exec_in"),
            ]
        )
    else:
        edges.append(RuntimeEdge("e_start_monitor", "exec", "start", "success", "monitor", "exec_in"))
    return RuntimePlan(
        project_name=f"V4.33.0 Wait Event Lifecycle {case}",
        entry_node="start",
        settings={"description": "DetectionBus wait-event lifecycle preflight; dry-run only."},
        nodes=nodes,
        edges=edges,
        meta={
            "source_schema": "runtime_plan_v1",
            "preflight_contract": DETECTION_BUS_MONITOR_WAIT_EVENT_LIFECYCLE_CONTRACT,
        },
    )


def _watcher_executor(*, case: str, stale: bool = False) -> Callable[..., RuntimeProbeResult]:
    created_at = datetime.now(timezone.utc)
    if stale:
        created_at -= timedelta(seconds=5)

    def execute(node, plan):
        recognition = {
            "schema_version": "recognition_result_v1",
            "result_type": "watcher_template_match",
            "op": "watcher_template_match",
            "source_node": node.id,
            "source_port": "result",
            "ok": True,
            "matched": True,
            "hit": True,
            "score": 0.97,
            "threshold": 0.85,
            "point": {"x": 370, "y": 213},
            "center": {"x": 370, "y": 213},
            "coordinate_space": "screen",
            "created_at": created_at.isoformat(timespec="milliseconds"),
            "watcher_name": f"watch_{case}",
            "watcher_outcome": "found",
            "watcher_attempts": 1,
            "watcher_elapsed_ms": 0,
            "stable_hits_required": 1,
            "stable_hits_current": 1,
            "metadata": {"watcher_v2": True, "monitor_v2_ready": True},
        }
        return RuntimeProbeResult(True, True, f"wait lifecycle {case}", recognition)

    return execute


def _run_wait(
    *,
    case: str,
    with_watcher: bool,
    stale: bool = False,
    scope: str = "",
    max_age_ms: int = 0,
    timeout_ms: int = 24,
    interval_ms: int = 2,
    control: RunControl | None = None,
) -> RuntimeRunResult:
    plan = _wait_plan(
        case=case,
        with_watcher=with_watcher,
        timeout_ms=timeout_ms,
        interval_ms=interval_ms,
        max_age_ms=max_age_ms,
        scope=scope,
    )
    executor = _watcher_executor(case=case, stale=stale) if with_watcher else None
    return run_minimal_runtime_plan(
        plan,
        watcher_probe_executor=executor,
        run_control=control,
        skip_wait=False,
    )


def _monitor_output(result: RuntimeRunResult) -> dict[str, Any]:
    value = result.data_outputs.get("monitor")
    return dict(value) if isinstance(value, dict) else {}


def _legacy_case(
    *,
    name: str,
    result: RuntimeRunResult,
    expected_outcome: str,
    expected_wait_attempted: bool,
    expected_ok: bool = True,
    expected_error_token: str = "",
) -> dict[str, Any]:
    monitor = _monitor_output(result)
    error_ok = True
    if expected_error_token:
        error_ok = expected_error_token in str(result.error or "")
    passed = bool(
        bool(result.ok) == expected_ok
        and error_ok
        and (not expected_ok or str(monitor.get("monitor_outcome", "")) == expected_outcome)
        and (not expected_ok or bool(monitor.get("wait_attempted", False)) == expected_wait_attempted)
        and not result.action_targets
        and not result.input_results
    )
    return {
        "case": name,
        "category": "legacy_wait_runtime",
        "ok": passed,
        "run_ok": bool(result.ok),
        "run_state": str(result.run_state or ""),
        "error": str(result.error or ""),
        "visited": list(result.visited),
        "monitor_outcome": str(monitor.get("monitor_outcome", "")),
        "terminal_reason": str(monitor.get("terminal_reason", "")),
        "consumption_accepted": bool(monitor.get("consumption_accepted", False)),
        "consumption_rejection_reason": str(monitor.get("consumption_rejection_reason", "")),
        "wait_attempted": bool(monitor.get("wait_attempted", False)),
        "wait_elapsed_ms": int(monitor.get("wait_elapsed_ms", 0) or 0),
        "timeout_ms": int(monitor.get("timeout_ms", 0) or 0),
        "action_target_created": bool(result.action_targets),
        "input_executed": bool(result.input_results),
        "control_events": list(result.control_events),
    }


def _publish(
    bus: DetectionBusPrototype,
    *,
    event_id: str,
    now: float,
    ttl_ms: int = 100,
    scope: str = "battle",
    state: str = "battle",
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
        timestamp_monotonic=now,
        coordinate_space="screen",
        payload={
            "matched": True,
            "score": 0.97,
            "point": {"x": 370, "y": 213},
            "legacy_event_id": f"legacy_{event_id}",
        },
        target_provenance={"anchor": "box.center", "coordinate_space": "screen"},
    )


def _run_threaded_wait(
    *,
    case: str,
    timeout_ms: int,
    action: Callable[[RunControl], None],
) -> tuple[RuntimeRunResult | None, RunControl]:
    control = create_run_control(run_id=f"run_wait_{case}")
    holder: dict[str, RuntimeRunResult] = {}

    def target() -> None:
        holder["result"] = _run_wait(
            case=case,
            with_watcher=False,
            timeout_ms=timeout_ms,
            interval_ms=2,
            control=control,
        )

    thread = threading.Thread(target=target, name=f"wait-lifecycle-{case}", daemon=True)
    thread.start()
    deadline = time.monotonic() + 0.5
    while time.monotonic() < deadline:
        if any(event.event == "started" for event in control.events):
            break
        time.sleep(0.001)
    action(control)
    thread.join(timeout=1.0)
    return holder.get("result"), control


def _control_case(name: str, action: Callable[[RunControl], None], expected_token: str) -> dict[str, Any]:
    result, control = _run_threaded_wait(case=name, timeout_ms=100, action=action)
    if result is None:
        return {
            "case": name,
            "category": "run_control",
            "ok": False,
            "error": "wait thread did not finish",
            "control_events": control.events_as_dicts(),
        }
    item = _legacy_case(
        name=name,
        result=result,
        expected_outcome="",
        expected_wait_attempted=False,
        expected_ok=False,
        expected_error_token=expected_token,
    )
    item["category"] = "run_control"
    item["control_snapshot"] = control.snapshot()
    item["control_events"] = control.events_as_dicts()
    return item


def _pause_resume_case() -> dict[str, Any]:
    def action(control: RunControl) -> None:
        time.sleep(0.008)
        control.request_pause("preflight pause")
        time.sleep(0.012)
        control.resume("preflight resume")

    result, control = _run_threaded_wait(case="pause_resume", timeout_ms=45, action=action)
    if result is None:
        return {
            "case": "pause_resume",
            "category": "run_control",
            "ok": False,
            "error": "wait thread did not finish",
            "control_events": control.events_as_dicts(),
        }
    monitor = _monitor_output(result)
    event_names = [str(item.get("event", "")) for item in control.events_as_dicts()]
    passed = bool(
        result.ok
        and str(monitor.get("monitor_outcome", "")) == "timeout"
        and bool(monitor.get("wait_attempted", False))
        and "pause_requested" in event_names
        and "pause_wait" in event_names
        and "resumed" in event_names
        and not result.action_targets
        and not result.input_results
    )
    return {
        "case": "pause_resume",
        "category": "run_control",
        "ok": passed,
        "run_ok": bool(result.ok),
        "run_state": str(result.run_state or ""),
        "monitor_outcome": str(monitor.get("monitor_outcome", "")),
        "terminal_reason": str(monitor.get("terminal_reason", "")),
        "wait_attempted": bool(monitor.get("wait_attempted", False)),
        "wait_elapsed_ms": int(monitor.get("wait_elapsed_ms", 0) or 0),
        "control_snapshot": control.snapshot(),
        "control_events": control.events_as_dicts(),
        "action_target_created": bool(result.action_targets),
        "input_executed": bool(result.input_results),
    }


def build_detection_bus_monitor_wait_event_lifecycle_preflight() -> dict[str, Any]:
    cases: list[dict[str, Any]] = []

    cases.append(
        _legacy_case(
            name="fresh_event_immediate_accept",
            result=_run_wait(case="fresh", with_watcher=True),
            expected_outcome="event",
            expected_wait_attempted=False,
        )
    )
    cases.append(
        _legacy_case(
            name="empty_input_timeout",
            result=_run_wait(case="empty", with_watcher=False),
            expected_outcome="timeout",
            expected_wait_attempted=True,
        )
    )
    cases.append(
        _legacy_case(
            name="stale_input_immediate_reject",
            result=_run_wait(case="stale", with_watcher=True, stale=True, max_age_ms=50),
            expected_outcome="timeout",
            expected_wait_attempted=False,
        )
    )
    cases.append(
        _legacy_case(
            name="scope_mismatch_immediate_reject",
            result=_run_wait(case="scope", with_watcher=True, scope="menu"),
            expected_outcome="timeout",
            expected_wait_attempted=False,
        )
    )

    t0 = 1000.0
    run_id = "run_wait_event_lifecycle_preflight"

    fresh_bus = DetectionBusPrototype(run_id=run_id, default_ttl_ms=100)
    published = _publish(fresh_bus, event_id="evt_fresh", now=t0)
    query = fresh_bus.query(
        run_id=run_id,
        scope="battle",
        state="battle",
        source_node="watch_template",
        source_op="watcher_template_match",
        source_type="watcher",
        matched=True,
        require_point=True,
        active_only=True,
        unclaimed_only=True,
        now_monotonic=t0 + 0.01,
    )
    event_id = str(query.get("latest_candidate_event_id", "") or "")
    claim = fresh_bus.claim(
        event_id,
        consumer_id="monitor:wait_event",
        run_id=run_id,
        scope="battle",
        now_monotonic=t0 + 0.02,
    )
    cases.append(
        {
            "case": "fresh_query_single_claim",
            "category": "detection_bus_lifecycle",
            "ok": bool(published.get("ok"))
            and int(query.get("candidate_count", 0) or 0) == 1
            and bool(claim.get("ok")),
            "publish": published,
            "query": query,
            "claim": claim,
            "snapshot": fresh_bus.snapshot(now_monotonic=t0 + 0.03),
        }
    )

    expired_bus = DetectionBusPrototype(run_id=run_id, default_ttl_ms=20)
    _publish(expired_bus, event_id="evt_expired", now=t0, ttl_ms=20)
    expired_query = expired_bus.query(
        run_id=run_id,
        scope="battle",
        state="battle",
        active_only=True,
        unclaimed_only=True,
        now_monotonic=t0 + 0.05,
    )
    expired_reasons = [
        reason
        for item in expired_query.get("rejections", [])
        if isinstance(item, dict)
        for reason in item.get("reasons", [])
    ]
    cases.append(
        {
            "case": "ttl_expired_before_query",
            "category": "detection_bus_lifecycle",
            "ok": int(expired_query.get("candidate_count", 0) or 0) == 0
            and "event_expired" in expired_reasons,
            "query": expired_query,
            "snapshot": expired_bus.snapshot(now_monotonic=t0 + 0.05),
        }
    )

    scope_bus = DetectionBusPrototype(run_id=run_id, default_ttl_ms=100)
    _publish(scope_bus, event_id="evt_scope", now=t0)
    scope_query = scope_bus.query(
        run_id=run_id,
        scope="battle",
        state="battle",
        active_only=True,
        unclaimed_only=True,
        now_monotonic=t0 + 0.01,
    )
    scope_claim = scope_bus.claim(
        str(scope_query.get("latest_candidate_event_id", "") or ""),
        consumer_id="monitor:wait_event",
        run_id=run_id,
        scope="menu",
        now_monotonic=t0 + 0.02,
    )
    cases.append(
        {
            "case": "scope_changed_before_claim",
            "category": "detection_bus_lifecycle",
            "ok": int(scope_query.get("candidate_count", 0) or 0) == 1
            and not bool(scope_claim.get("ok"))
            and scope_claim.get("reason") == "scope_mismatch",
            "query": scope_query,
            "claim": scope_claim,
            "snapshot": scope_bus.snapshot(now_monotonic=t0 + 0.03),
        }
    )

    competition_bus = DetectionBusPrototype(run_id=run_id, default_ttl_ms=100)
    _publish(competition_bus, event_id="evt_compete", now=t0)
    first_claim = competition_bus.claim(
        "evt_compete",
        consumer_id="monitor:wait_a",
        run_id=run_id,
        scope="battle",
        now_monotonic=t0 + 0.01,
    )
    second_claim = competition_bus.claim(
        "evt_compete",
        consumer_id="monitor:wait_b",
        run_id=run_id,
        scope="battle",
        now_monotonic=t0 + 0.02,
    )
    cases.append(
        {
            "case": "duplicate_consumer_competition",
            "category": "detection_bus_lifecycle",
            "ok": bool(first_claim.get("ok"))
            and not bool(second_claim.get("ok"))
            and second_claim.get("reason") == "event_already_claimed",
            "first_claim": first_claim,
            "second_claim": second_claim,
            "snapshot": competition_bus.snapshot(now_monotonic=t0 + 0.03),
        }
    )

    state_bus = DetectionBusPrototype(run_id=run_id, default_ttl_ms=100)
    _publish(state_bus, event_id="evt_old_state", now=t0, state="menu")
    state_query = state_bus.query(
        run_id=run_id,
        scope="battle",
        state="battle",
        active_only=True,
        unclaimed_only=True,
        now_monotonic=t0 + 0.01,
    )
    state_reasons = [
        reason
        for item in state_query.get("rejections", [])
        if isinstance(item, dict)
        for reason in item.get("reasons", [])
    ]
    cases.append(
        {
            "case": "state_transition_old_event_isolation",
            "category": "detection_bus_lifecycle",
            "ok": int(state_query.get("candidate_count", 0) or 0) == 0
            and "state_mismatch" in state_reasons,
            "query": state_query,
            "snapshot": state_bus.snapshot(now_monotonic=t0 + 0.02),
        }
    )

    claimed_failure_bus = DetectionBusPrototype(run_id=run_id, default_ttl_ms=100)
    _publish(claimed_failure_bus, event_id="evt_claimed_failure", now=t0)
    failed_claim = claimed_failure_bus.claim(
        "evt_claimed_failure",
        consumer_id="monitor:wait_failure",
        run_id=run_id,
        scope="battle",
        now_monotonic=t0 + 0.01,
    )
    has_release_api = callable(getattr(claimed_failure_bus, "release", None)) and callable(
        getattr(claimed_failure_bus, "abandon", None)
    )
    # This V4.33.0 baseline command intentionally runs with the V4.33.1
    # runtime feature flag disabled.  The API may exist, but the legacy wait
    # path must still demonstrate its original no-release behavior.
    default_runtime_release_enabled = False
    post_failure_query = claimed_failure_bus.query(
        run_id=run_id,
        scope="battle",
        state="battle",
        active_only=True,
        unclaimed_only=True,
        now_monotonic=t0 + 0.02,
    )
    cases.append(
        {
            "case": "claim_after_wait_failure_release_gap",
            "category": "known_gap",
            "ok": bool(failed_claim.get("ok"))
            and has_release_api
            and not default_runtime_release_enabled
            and int(post_failure_query.get("candidate_count", 0) or 0) == 0,
            "claim": failed_claim,
            "claim_release_supported": default_runtime_release_enabled,
            "claim_release_api_available": has_release_api,
            "post_failure_unclaimed_query": post_failure_query,
            "expected_blocker": "claimed_event_release_or_abandon_not_implemented",
            "snapshot": claimed_failure_bus.snapshot(now_monotonic=t0 + 0.03),
        }
    )

    dynamic_bus = DetectionBusPrototype(run_id="run_dynamic_arrival", default_ttl_ms=100)

    def publish_during_wait(control: RunControl) -> None:
        time.sleep(0.008)
        _publish(dynamic_bus, event_id="evt_during_wait", now=time.monotonic(), ttl_ms=100)

    dynamic_result, dynamic_control = _run_threaded_wait(
        case="dynamic_arrival",
        timeout_ms=35,
        action=publish_during_wait,
    )
    dynamic_monitor = _monitor_output(dynamic_result) if dynamic_result is not None else {}
    dynamic_snapshot = dynamic_bus.snapshot()
    cases.append(
        {
            "case": "event_arrives_during_wait_query_gap",
            "category": "known_gap",
            "ok": dynamic_result is not None
            and bool(dynamic_result.ok)
            and str(dynamic_monitor.get("monitor_outcome", "")) == "timeout"
            and int(dynamic_snapshot.get("event_count", 0) or 0) == 1
            and int(dynamic_snapshot.get("claimed_event_count", 0) or 0) == 0,
            "legacy_monitor_outcome": str(dynamic_monitor.get("monitor_outcome", "")),
            "legacy_wait_attempted": bool(dynamic_monitor.get("wait_attempted", False)),
            "detection_bus_snapshot": dynamic_snapshot,
            "expected_blocker": "dynamic_detection_bus_query_during_wait_not_implemented",
            "control_events": dynamic_control.events_as_dicts(),
        }
    )

    cases.append(_pause_resume_case())

    def stop_action(control: RunControl) -> None:
        time.sleep(0.008)
        control.request_stop("preflight stop")

    cases.append(_control_case("stop_during_wait", stop_action, "stopped"))

    def cancel_action(control: RunControl) -> None:
        time.sleep(0.008)
        control.request_cancel("preflight cancel")

    cases.append(_control_case("cancel_during_wait", cancel_action, "cancelled"))

    blockers = list(_EXPECTED_BLOCKERS)
    failed_cases = [str(item.get("case", "")) for item in cases if not bool(item.get("ok", False))]
    case_checks = {str(item.get("case", "")): bool(item.get("ok", False)) for item in cases}
    payload = {
        "schema_version": DETECTION_BUS_MONITOR_WAIT_EVENT_LIFECYCLE_SCHEMA,
        "contract": DETECTION_BUS_MONITOR_WAIT_EVENT_LIFECYCLE_CONTRACT,
        "ok": not failed_cases,
        "case_count": len(cases),
        "passed_case_count": len(cases) - len(failed_cases),
        "failed_case_count": len(failed_cases),
        "case_checks": case_checks,
        "failed_cases": failed_cases,
        "cases": cases,
        "known_blocker_count": len(blockers),
        "known_blockers": blockers,
        "ready_for_runtime_query_claim_prototype": False,
        "readiness_status": "BLOCKED_BY_KNOWN_WAIT_LIFECYCLE_GAPS",
        "legacy_wait_event_static_input_snapshot": True,
        "dynamic_detection_bus_query_during_wait": False,
        "claimed_event_release_or_abandon_supported": False,
        "legacy_monitor_authoritative": True,
        "monitor_routes_from_detection_bus": False,
        "action_target_consumes_detection_bus": False,
        "feature_flag_default": False,
        "runtime_integration_enabled": False,
        "controlled_route_enabled": False,
        "runtime_plan_schema_changed": False,
        "real_input": False,
        "safe_no_action_target": not any(bool(item.get("action_target_created", False)) for item in cases),
        "safe_no_input": not any(bool(item.get("input_executed", False)) for item in cases),
        "next_slice": "V4.33.1 DetectionBus Monitor Wait-Event Dynamic Query + Claim Lease/Release Prototype",
        "errors": [],
        "boundary": [
            "Preflight/audit only; monitor.wait_event is not migrated to DetectionBus.",
            "The real legacy wait path is exercised for fresh, empty, stale, scope, pause, stop and cancel behavior.",
            "DetectionBus TTL, state/scope isolation and single-claim competition are exercised independently.",
            "Known lifecycle blockers are expected findings, not silently treated as implemented features.",
            "Legacy Monitor and watcher_result remain authoritative; ActionTarget is unchanged.",
            "No controlled route, RuntimePlan schema change or real input dispatch.",
        ],
    }
    payload["errors"] = check_detection_bus_monitor_wait_event_lifecycle_preflight(payload)
    payload["ok"] = not payload["errors"]
    return payload


def check_detection_bus_monitor_wait_event_lifecycle_preflight(payload: dict[str, Any]) -> list[str]:
    errors = [str(item) for item in payload.get("errors", [])]
    if payload.get("schema_version") != DETECTION_BUS_MONITOR_WAIT_EVENT_LIFECYCLE_SCHEMA:
        errors.append("schema_version mismatch")
    if payload.get("contract") != DETECTION_BUS_MONITOR_WAIT_EVENT_LIFECYCLE_CONTRACT:
        errors.append("contract mismatch")
    if int(payload.get("case_count", 0) or 0) != 14:
        errors.append("expected 14 lifecycle cases")
    if int(payload.get("passed_case_count", 0) or 0) != 14:
        errors.append("all lifecycle cases must match the expected current behavior")
    if int(payload.get("failed_case_count", 0) or 0) != 0:
        errors.append("lifecycle case failures present")
    if list(payload.get("known_blockers", [])) != list(_EXPECTED_BLOCKERS):
        errors.append("known blocker set mismatch")
    if int(payload.get("known_blocker_count", 0) or 0) != len(_EXPECTED_BLOCKERS):
        errors.append("known blocker count mismatch")
    if bool(payload.get("ready_for_runtime_query_claim_prototype", True)):
        errors.append("wait-event query/claim prototype must remain blocked in V4.33.0")
    if payload.get("readiness_status") != "BLOCKED_BY_KNOWN_WAIT_LIFECYCLE_GAPS":
        errors.append("readiness status mismatch")
    if not bool(payload.get("legacy_wait_event_static_input_snapshot", False)):
        errors.append("legacy wait static-input fact must be recorded")
    if bool(payload.get("dynamic_detection_bus_query_during_wait", True)):
        errors.append("dynamic DetectionBus wait query must remain disabled")
    if bool(payload.get("claimed_event_release_or_abandon_supported", True)):
        errors.append("claim release/abandon must remain unsupported in this preflight")
    if not bool(payload.get("legacy_monitor_authoritative", False)):
        errors.append("legacy Monitor must remain authoritative")
    if bool(payload.get("monitor_routes_from_detection_bus", True)):
        errors.append("Monitor must not route from DetectionBus")
    if bool(payload.get("action_target_consumes_detection_bus", True)):
        errors.append("ActionTarget must not consume DetectionBus")
    if bool(payload.get("feature_flag_default", True)):
        errors.append("feature flag default must remain false")
    if bool(payload.get("runtime_integration_enabled", True)):
        errors.append("runtime integration must remain disabled")
    if bool(payload.get("controlled_route_enabled", True)):
        errors.append("controlled route must remain disabled")
    if bool(payload.get("runtime_plan_schema_changed", True)):
        errors.append("RuntimePlan schema must not change")
    if bool(payload.get("real_input", True)):
        errors.append("real input must remain false")
    if not bool(payload.get("safe_no_action_target", False)):
        errors.append("preflight created ActionTarget")
    if not bool(payload.get("safe_no_input", False)):
        errors.append("preflight executed input")
    return list(dict.fromkeys(errors))


def render_detection_bus_monitor_wait_event_lifecycle_preflight(payload: dict[str, Any]) -> str:
    lines = [
        "DetectionBus Monitor Wait-Event Lifecycle Preflight",
        "===================================================",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"Cases: {payload.get('passed_case_count')}/{payload.get('case_count')}",
        f"Known blockers: {payload.get('known_blocker_count')}",
        f"Readiness: {payload.get('readiness_status')}",
        f"Legacy Monitor authoritative: {payload.get('legacy_monitor_authoritative')}",
        f"Runtime integration enabled: {payload.get('runtime_integration_enabled')}",
        f"Controlled route enabled: {payload.get('controlled_route_enabled')}",
        f"RuntimePlan schema changed: {payload.get('runtime_plan_schema_changed')}",
        f"Real input: {payload.get('real_input')}",
        "",
        "Cases:",
    ]
    for item in payload.get("cases", []):
        if not isinstance(item, dict):
            continue
        detail = ""
        if item.get("monitor_outcome"):
            detail += f" outcome={item.get('monitor_outcome')}"
        if item.get("legacy_monitor_outcome"):
            detail += f" outcome={item.get('legacy_monitor_outcome')}"
        if item.get("expected_blocker"):
            detail += f" blocker={item.get('expected_blocker')}"
        lines.append(
            f"  - {item.get('case')}: ok={item.get('ok')} category={item.get('category')}{detail}"
        )
    lines.extend(["", "Known blockers:"])
    lines.extend(f"  - {item}" for item in payload.get("known_blockers", []))
    lines.extend(["", "Boundary:"])
    lines.extend(f"  - {item}" for item in payload.get("boundary", []))
    if payload.get("errors"):
        lines.extend(["", "Errors:"])
        lines.extend(f"  - {item}" for item in payload.get("errors", []))
    return "\n".join(lines) + "\n"


def write_detection_bus_monitor_wait_event_lifecycle_preflight(
    payload: dict[str, Any],
    *,
    output_dir: str | Path = "runs/latest",
) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / DETECTION_BUS_MONITOR_WAIT_EVENT_LIFECYCLE_JSON
    txt_path = out / DETECTION_BUS_MONITOR_WAIT_EVENT_LIFECYCLE_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    txt_path.write_text(
        render_detection_bus_monitor_wait_event_lifecycle_preflight(payload),
        encoding="utf-8",
    )
    return json_path, txt_path
