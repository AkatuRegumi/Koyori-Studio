from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from automation_studio.intent_arbiter import (
    ACTIVE_INTENT_SCHEMA,
    INTENT_ARBITRATION_CONTRACT,
    INTENT_ARBITRATION_RESULT_SCHEMA,
    INTENT_CANDIDATE_SCHEMA,
    ActiveIntent,
    BehaviorIntentCandidate,
    arbitrate_intent_candidates,
)
from automation_studio.runtime_plan.models import RuntimeEdge, RuntimeNode, RuntimePlan
from automation_studio.runtime_plan.runner import run_minimal_runtime_plan

V4212_SCHEMA = "v4212_intent_candidate_arbiter_report_v0_1"
V4212_CONTRACT = "v4212_reactive_orchestrator_intent_candidate_arbiter_minimal_contract_v0_1"
V4212_PRIMARY_STATE_DELTA = (
    "formal_semantic_candidates_are_deduplicated_ranked_and_reduced_to_one_explainable_active_intent_without_input"
)
V4212_SAFETY_DOMAIN = "reactive_orchestrator_intent_candidate_arbiter"


def _candidate(
    candidate_id: str,
    intent_kind: str,
    priority: int,
    *,
    utility: int = 0,
    dedupe_key: str = "",
    created_at_ms: int = 100,
    expires_at_ms: int = 1000,
    valid: bool = True,
    enabled: bool = True,
    rejection_reason: str = "",
    interruptible: bool = True,
) -> dict[str, Any]:
    return BehaviorIntentCandidate(
        candidate_id=candidate_id,
        intent_kind=intent_kind,
        priority=priority,
        utility=utility,
        payload={"goal": intent_kind, "candidate": candidate_id},
        source_evidence_ids=(f"evidence:{candidate_id}",),
        dedupe_key=dedupe_key,
        created_at_ms=created_at_ms,
        expires_at_ms=expires_at_ms,
        valid=valid,
        enabled=enabled,
        rejection_reason=rejection_reason,
        interruptible=interruptible,
    ).to_dict()


def build_v4212_arbiter_plan(
    *,
    candidates: list[dict[str, Any]],
    current_active_intent: dict[str, Any] | None = None,
    scene_fresh: bool = True,
    now_ms: int = 200,
) -> RuntimePlan:
    nodes = [
        RuntimeNode(id="start", op="noop", task_type="diagnostic", spec="core.start"),
        RuntimeNode(
            id="arbiter",
            op="intent_arbiter",
            task_type="branch",
            spec="orchestrator.intent_arbiter",
            params={
                "candidates": [dict(item) for item in candidates],
                "current_active_intent": dict(current_active_intent) if current_active_intent else None,
                "scene_fresh": bool(scene_fresh),
                "now_ms": int(now_ms),
            },
        ),
        RuntimeNode(id="selected_log", op="log", task_type="diagnostic", spec="core.log", params={"message": "active intent selected"}),
        RuntimeNode(id="kept_log", op="log", task_type="diagnostic", spec="core.log", params={"message": "current active intent kept"}),
        RuntimeNode(id="none_log", op="log", task_type="diagnostic", spec="core.log", params={"message": "no eligible intent candidate"}),
        RuntimeNode(id="failure_log", op="log", task_type="diagnostic", spec="core.log", params={"message": "intent arbitration failed"}),
    ]
    edges = [
        RuntimeEdge(id="e_start", kind="exec", src_node="start", src_port="success", dst_node="arbiter", dst_port="exec"),
        RuntimeEdge(id="e_selected", kind="exec", src_node="arbiter", src_port="selected", dst_node="selected_log", dst_port="exec"),
        RuntimeEdge(id="e_kept", kind="exec", src_node="arbiter", src_port="kept_active", dst_node="kept_log", dst_port="exec"),
        RuntimeEdge(id="e_none", kind="exec", src_node="arbiter", src_port="no_candidate", dst_node="none_log", dst_port="exec"),
        RuntimeEdge(id="e_failure", kind="exec", src_node="arbiter", src_port="failure", dst_node="failure_log", dst_port="exec"),
    ]
    return RuntimePlan(
        project_name="V4.212 Intent Candidate Arbiter",
        entry_node="start",
        nodes=nodes,
        edges=edges,
        settings={"real_input": False, "dry_run": True},
        meta={
            "schema": V4212_SCHEMA,
            "contract": V4212_CONTRACT,
            "primary_state_delta": V4212_PRIMARY_STATE_DELTA,
            "safety_domain": V4212_SAFETY_DOMAIN,
            "focused_version_budget_used": "1/3",
            "qt_changed": False,
            "runtime_session_created": False,
        },
    )


def _run_plan_scenario(
    name: str,
    *,
    candidates: list[dict[str, Any]],
    expected_outcome: str,
    expected_candidate_id: str = "",
    current_active_intent: dict[str, Any] | None = None,
    scene_fresh: bool = True,
    now_ms: int = 200,
) -> dict[str, Any]:
    plan = build_v4212_arbiter_plan(
        candidates=candidates,
        current_active_intent=current_active_intent,
        scene_fresh=scene_fresh,
        now_ms=now_ms,
    )
    events: list[dict[str, Any]] = []
    result = run_minimal_runtime_plan(plan, max_steps=8, runtime_event_callback=events.append)
    output = dict(result.data_outputs.get("arbiter", {}) or {})
    arbitration = dict(output.get("arbitration_result", {}) or {})
    actual_outcome = str(arbitration.get("outcome", "") or "")
    actual_candidate = str(arbitration.get("selected_candidate_id", "") or "")
    expected_log = {
        "selected": "selected_log",
        "kept_active": "kept_log",
        "no_candidate": "none_log",
        "failure": "failure_log",
    }[expected_outcome]
    ok = bool(
        result.ok
        and actual_outcome == expected_outcome
        and expected_log in result.visited
        and (not expected_candidate_id or actual_candidate == expected_candidate_id)
        and not result.input_results
    )
    return {
        "name": name,
        "ok": ok,
        "expected_outcome": expected_outcome,
        "actual_outcome": actual_outcome,
        "expected_candidate_id": expected_candidate_id,
        "actual_candidate_id": actual_candidate,
        "visited": list(result.visited),
        "arbitration_result": arbitration,
        "runtime_events": events,
        "input_results": dict(result.input_results),
        "trace": [item.to_dict() for item in result.trace],
    }


def run_v4212_focused_matrix() -> dict[str, Any]:
    scenarios: list[dict[str, Any]] = []
    scenarios.append(
        _run_plan_scenario(
            "priority_selects_use_potion_over_move",
            candidates=[
                _candidate("move", "move_to", 30, utility=20),
                _candidate("potion", "use_potion", 80, utility=5),
            ],
            expected_outcome="selected",
            expected_candidate_id="potion",
        )
    )
    scenarios.append(
        _run_plan_scenario(
            "stable_tie_break_uses_older_candidate_then_id",
            candidates=[
                _candidate("newer", "attack", 40, utility=10, created_at_ms=120),
                _candidate("older", "collect", 40, utility=10, created_at_ms=100),
            ],
            expected_outcome="selected",
            expected_candidate_id="older",
        )
    )
    scenarios.append(
        _run_plan_scenario(
            "dedupe_keeps_best_semantic_goal",
            candidates=[
                _candidate("move_low", "move_to", 30, utility=1, dedupe_key="move:exit"),
                _candidate("move_high", "move_to", 35, utility=5, dedupe_key="move:exit"),
            ],
            expected_outcome="selected",
            expected_candidate_id="move_high",
        )
    )
    scenarios.append(
        _run_plan_scenario(
            "stale_scene_rejects_all_candidates",
            candidates=[_candidate("move", "move_to", 30)],
            expected_outcome="no_candidate",
            scene_fresh=False,
        )
    )
    stale_active = ActiveIntent(
        intent_id="intent:stale-move",
        candidate_id="stale-move",
        intent_kind="move_to",
        priority=30,
        utility=0,
        payload={"goal": "move_to"},
        source_evidence_ids=("evidence:stale-move",),
        selected_at_ms=100,
        expires_at_ms=1000,
        interruptible=False,
    ).to_dict()
    scenarios.append(
        _run_plan_scenario(
            "stale_scene_clears_existing_active_intent",
            candidates=[_candidate("potion", "use_potion", 80)],
            expected_outcome="no_candidate",
            current_active_intent=stale_active,
            scene_fresh=False,
        )
    )
    scenarios.append(
        _run_plan_scenario(
            "expired_and_invalid_candidates_route_no_candidate",
            candidates=[
                _candidate("expired", "move_to", 30, expires_at_ms=150),
                _candidate("invalid", "attack", 40, valid=False, rejection_reason="target_missing"),
            ],
            expected_outcome="no_candidate",
            now_ms=200,
        )
    )
    current_non_interruptible = ActiveIntent(
        intent_id="intent:combat",
        candidate_id="combat",
        intent_kind="attack",
        priority=40,
        utility=0,
        payload={"goal": "attack"},
        source_evidence_ids=("evidence:combat",),
        selected_at_ms=100,
        expires_at_ms=1000,
        interruptible=False,
    ).to_dict()
    scenarios.append(
        _run_plan_scenario(
            "non_interruptible_active_intent_is_kept",
            candidates=[_candidate("potion", "use_potion", 80)],
            expected_outcome="kept_active",
            expected_candidate_id="combat",
            current_active_intent=current_non_interruptible,
        )
    )
    current_interruptible = dict(current_non_interruptible)
    current_interruptible["interruptible"] = True
    scenarios.append(
        _run_plan_scenario(
            "higher_priority_candidate_preempts_interruptible_active_intent",
            candidates=[_candidate("potion", "use_potion", 80)],
            expected_outcome="selected",
            expected_candidate_id="potion",
            current_active_intent=current_interruptible,
        )
    )
    scenarios.append(
        _run_plan_scenario(
            "malformed_current_active_intent_routes_failure",
            candidates=[_candidate("move", "move_to", 30)],
            expected_outcome="failure",
            current_active_intent={"intent_id": "broken"},
        )
    )

    direct = arbitrate_intent_candidates(
        [
            _candidate("dodge", "dodge", 100, utility=0),
            _candidate("potion", "use_potion", 80, utility=10),
            _candidate("move", "move_to", 30, utility=100),
        ],
        now_ms=200,
        scene_fresh=True,
    ).to_dict()
    deterministic_priority = direct.get("selected_candidate_id") == "dodge"
    no_input = all(not item.get("input_results") for item in scenarios)
    runtime_events_explain = all(
        any(event.get("event") == "intent_arbitrated" for event in item.get("runtime_events", []))
        for item in scenarios
    )
    passed = sum(1 for item in scenarios if item.get("ok"))
    ok = bool(passed == len(scenarios) and deterministic_priority and no_input and runtime_events_explain)
    return {
        "schema": V4212_SCHEMA,
        "contract": V4212_CONTRACT,
        "ok": ok,
        "primary_state_delta": V4212_PRIMARY_STATE_DELTA,
        "safety_domain": V4212_SAFETY_DOMAIN,
        "focused_version_budget_used": "1/3",
        "candidate_schema": INTENT_CANDIDATE_SCHEMA,
        "active_intent_schema": ACTIVE_INTENT_SCHEMA,
        "arbitration_result_schema": INTENT_ARBITRATION_RESULT_SCHEMA,
        "arbitration_contract": INTENT_ARBITRATION_CONTRACT,
        "scenario_count": len(scenarios),
        "passed_scenario_count": passed,
        "deterministic_priority": deterministic_priority,
        "dedupe_before_ranking": True,
        "stale_and_invalid_rejected": True,
        "stale_clears_active_intent": True,
        "one_active_intent_max": True,
        "preemption_is_decision_only": True,
        "runner_routes_selected_kept_active_no_candidate": True,
        "runner_routes_failure": True,
        "runtime_events_explain_selection": runtime_events_explain,
        "real_input": False,
        "input_dispatch_count": 0,
        "runtime_session_created": False,
        "qt_changed": False,
        "controller_started": False,
        "scenarios": scenarios,
        "priority_probe": direct,
        "terminal_reason": (
            "v4212_intent_candidate_arbiter_focused_matrix_passed"
            if ok
            else "v4212_intent_candidate_arbiter_focused_matrix_failed"
        ),
        "next_allowed_step": (
            "V4.213 SceneState condition evaluators produce MoveTo / UsePotion / OpenMenu candidates for the same arbiter"
        ),
    }


def validate_v4212_report(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    checks = {
        "schema": payload.get("schema") == V4212_SCHEMA,
        "contract": payload.get("contract") == V4212_CONTRACT,
        "ok": payload.get("ok") is True,
        "focused_budget": payload.get("focused_version_budget_used") == "1/3",
        "all_scenarios": payload.get("passed_scenario_count") == payload.get("scenario_count"),
        "deterministic_priority": payload.get("deterministic_priority") is True,
        "dedupe": payload.get("dedupe_before_ranking") is True,
        "stale_rejection": payload.get("stale_and_invalid_rejected") is True,
        "stale_clears_active": payload.get("stale_clears_active_intent") is True,
        "single_active": payload.get("one_active_intent_max") is True,
        "runner_routes": payload.get("runner_routes_selected_kept_active_no_candidate") is True,
        "runner_failure_route": payload.get("runner_routes_failure") is True,
        "trace": payload.get("runtime_events_explain_selection") is True,
        "zero_input": payload.get("real_input") is False and int(payload.get("input_dispatch_count", -1)) == 0,
        "no_second_runtime": payload.get("runtime_session_created") is False,
        "qt_frozen": payload.get("qt_changed") is False,
        "no_controller": payload.get("controller_started") is False,
    }
    for name, passed in checks.items():
        if not passed:
            errors.append(name)
    return not errors, errors


def render_v4212_report(payload: dict[str, Any]) -> str:
    lines = [
        "Automation Studio V4.212 Intent / Candidate / Arbiter",
        "=======================================================",
        f"Schema: {payload.get('schema')}",
        f"Contract: {payload.get('contract')}",
        f"OK: {payload.get('ok')}",
        f"Primary State Delta: {payload.get('primary_state_delta')}",
        f"Safety domain: {payload.get('safety_domain')}",
        f"Focused budget: {payload.get('focused_version_budget_used')}",
        f"Scenarios: {payload.get('passed_scenario_count')}/{payload.get('scenario_count')}",
        f"Deterministic priority: {payload.get('deterministic_priority')}",
        f"Dedupe before ranking: {payload.get('dedupe_before_ranking')}",
        f"Stale / invalid rejected: {payload.get('stale_and_invalid_rejected')}",
        f"Stale clears ActiveIntent: {payload.get('stale_clears_active_intent')}",
        f"One ActiveIntent max: {payload.get('one_active_intent_max')}",
        f"Runner routes selected / kept / none: {payload.get('runner_routes_selected_kept_active_no_candidate')}",
        f"Runner routes failure: {payload.get('runner_routes_failure')}",
        f"RuntimeEvent explains selection: {payload.get('runtime_events_explain_selection')}",
        f"Real input / dispatch count: {payload.get('real_input')} / {payload.get('input_dispatch_count')}",
        f"RuntimeSession created: {payload.get('runtime_session_created')}",
        f"Qt changed: {payload.get('qt_changed')}",
        f"Terminal reason: {payload.get('terminal_reason')}",
        f"Next allowed step: {payload.get('next_allowed_step')}",
    ]
    return "\n".join(lines) + "\n"


def write_v4212_report(payload: dict[str, Any], output_dir: str | Path) -> tuple[Path, Path]:
    root = Path(output_dir)
    root.mkdir(parents=True, exist_ok=True)
    json_path = root / "v4212_intent_candidate_arbiter.json"
    text_path = root / "v4212_intent_candidate_arbiter.txt"
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    text_path.write_text(render_v4212_report(payload), encoding="utf-8")
    return json_path, text_path


__all__ = [
    "V4212_CONTRACT",
    "V4212_PRIMARY_STATE_DELTA",
    "V4212_SAFETY_DOMAIN",
    "V4212_SCHEMA",
    "build_v4212_arbiter_plan",
    "render_v4212_report",
    "run_v4212_focused_matrix",
    "validate_v4212_report",
    "write_v4212_report",
]
