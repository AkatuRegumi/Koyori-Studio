"""O-Series Graduation Exam: Verified Experience-Guided Planning.

Proves measurable cross-session decision improvement over the real persistent
capability library, AP1, AP2, LF1, SA1, SA2, SC3, SC4, StrategyMemory, and
unique Runner without mutating capabilities, banning alternatives, or admitting
unverified / unconfirmed / interrupted evidence.
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from automation_studio.action_effect_verification import (
    CAUSAL_VERIFICATION_CONTRACT,
    causal_effect_verdict,
)
from automation_studio.activity_ledger import safe_sha256_payload
from automation_studio.autonomous_practice_episode import (
    AUTONOMOUS_PRACTICE_EPISODE_SCHEMA_V0_1,
    OUTCOME_CANCELLED,
    OUTCOME_EMERGENCY_STOPPED,
    OUTCOME_FAILURE,
    OUTCOME_NO_ACTION,
    OUTCOME_OBSERVATION_UNCERTAIN,
    OUTCOME_SUCCESS,
    OUTCOME_TAKEN_OVER,
    build_autonomous_practice_episode,
)
from automation_studio.cognition_candidate_final_admission import (
    CognitionCandidateApplicabilityContext,
)
from automation_studio.cognitive_state import create_cognitive_state
from automation_studio.deliberation_operation_scheduler import DeliberationBudget
from automation_studio.identity_memory_repository import sha256_payload
from automation_studio.learned_capability_semantic_contract import (
    CanonicalSceneStatePredicate,
)
from automation_studio.practice_learning_feedback import (
    PracticeLearningFeedbackService,
    project_capability_experience_scores,
)
from automation_studio.resident_local_control import (
    CONTROL_COGNITION_SEMANTIC_COMPOSITION,
    ResidentLocalControlServer,
)
from automation_studio.semantic_composition_planner import (
    BoundedSemanticCompositionPlanner,
    SemanticCompositionSearchBudget,
)
from automation_studio.strategy_memory import (
    BANDIT_EPISODE_KIND,
    STRATEGY_EPISODE_SCHEMA,
    VerifiedStrategyMemoryStore,
)
from tests.test_door_exam import observe_board, prepared_door
from tests.test_s4_3b_next_session_installed_skill_reuse import installed, reuse

__all__ = ["installed", "prepared_door", "reuse"]


def _clean_receipt(
    run_id: str,
    *,
    run_state: str = "completed",
    ok: bool = True,
    cleanup_complete: bool = True,
    release_confirmed: bool = True,
    cancel_requested: bool = False,
    started_mono: float = 100.0,
) -> dict[str, Any]:
    return {
        "run_id": run_id,
        "phase": "finished",
        "run_state": run_state,
        "ok": ok,
        "error": "" if ok else "EXECUTION_FAILED",
        "runner_run_id": run_id,
        "runner_started": True,
        "identity_match": True,
        "standard_compiler": True,
        "unique_runner": True,
        "second_runner": False,
        "run_started_monotonic": started_mono,
        "terminal_control": {
            "terminal": True,
            "cancel_requested": cancel_requested,
            "stop_requested": False,
        },
        "terminal_cleanup_receipt": {
            "schema": "canonical_terminal_cleanup_receipt_v0_1",
            "run_id": run_id,
            "cleanup_complete": cleanup_complete,
            "terminal_input_release_confirmed": release_confirmed,
        },
    }


def _postcondition_proof(
    run_id: str,
    *,
    confirmed: bool,
    started_mono: float = 100.0,
    scene_path: str = "ui.lock.active",
) -> dict[str, Any]:
    contract = {
        "scene_path": scene_path,
        "operator": "eq",
        "expected": True,
        "require_fresh": True,
    }
    boundary = {
        "contract": CAUSAL_VERIFICATION_CONTRACT,
        "admissible": True,
        "physical_causality_proven": False,
        "run_id": run_id,
        "action_id": run_id,
        "action_started_monotonic": started_mono,
        "before_captured_monotonic": started_mono - 0.1,
        "after_captured_monotonic": started_mono + 0.2,
    }
    proof = causal_effect_verdict(
        boundary,
        before_satisfied=False,
        after_satisfied=confirmed,
        values_observed=True,
        effect_contract=contract,
    )
    return {
        "observed": confirmed,
        "fresh_observation": True,
        "outcome": "CONFIRMED" if confirmed else "NOT_OBSERVED",
        "reason": "SCENE_POSTCONDITION_OBSERVED" if confirmed else "SCENE_POSTCONDITION_NOT_OBSERVED",
        "source_run_id": run_id,
        "verification_contract": contract,
        "causal_verification": proof,
        "evidence_refs": [f"scene:{run_id}"],
    }


def _synthetic_ap2_episode(
    *,
    episode_key: str,
    entry_key: str,
    outcome_class: str,
    run_id: str,
    started_at_ms: int,
    duration_ms: int,
    target_profile_id: str = "window.door",
    goal_intent: str = "open_gate",
    receipt: dict[str, Any] | None = None,
    proof: dict[str, Any] | None = None,
    run_lifecycle: str = "SUCCEEDED",
) -> dict[str, Any]:
    cap_id = entry_key.split("@", 1)[0]
    receipt_payload = receipt if receipt is not None else _clean_receipt(run_id)
    receipt_hash = sha256_payload(receipt_payload) if receipt_payload else ""
    proof_hash = sha256_payload(proof) if proof else ""
    after_hash = sha256_payload({"after": run_id})
    return build_autonomous_practice_episode(
        episode_key=episode_key,
        session_id=f"session.{episode_key}",
        attempt_sequence=1,
        goal_spec_id="goal.unlock",
        goal_spec_hash=sha256_payload({"goal": "unlock"}),
        goal_intent=goal_intent,
        composition_family="atomic_key",
        side_effect_policy="SEND_INPUT",
        permission_profile_id="perm.door",
        permission_revision=1,
        permission_content_hash=sha256_payload({"perm": 1}),
        target_profile_id=target_profile_id,
        binding_generation=1,
        window_generation=1,
        started_at_ms=started_at_ms,
        terminal_at_ms=started_at_ms + duration_ms,
        outcome_class=outcome_class,
        outcome_reason="TEST_OUTCOME",
        before_scene_ref="scene:before",
        before_scene_hash=sha256_payload({"before": run_id}),
        decision_scene_ref="scene:decision",
        decision_scene_hash=sha256_payload({"decision": run_id}),
        after_scene_ref="scene:after",
        after_scene_hash=after_hash,
        postcondition_verification_ref=f"proof:{run_id}" if proof else "",
        postcondition_verification_hash=proof_hash,
        postcondition_observed=bool(proof and proof.get("observed")),
        postcondition_fresh_observation=bool(proof and proof.get("fresh_observation")),
        postcondition_source_run_id=run_id if proof else "",
        postcondition_evidence_refs=(f"scene:{run_id}",) if proof else (),
        proposal_ref=f"prop:{episode_key}",
        proposal_hash=sha256_payload({"prop": episode_key}),
        capability_ids=(cap_id,),
        capability_entry_keys=(entry_key,),
        blueprint_ref=f"bp:{episode_key}",
        blueprint_hash=sha256_payload({"bp": episode_key}),
        canonical_run_id=run_id,
        canonical_lifecycle_state=run_lifecycle,
        result_ref=f"res:{run_id}",
        result_hash=sha256_payload({"res": run_id}),
        receipt_ref=f"rcpt:{run_id}",
        receipt_hash=receipt_hash,
        canonical_terminal_receipt=receipt_payload,
        postcondition_verification=proof,
    )


def test_o_graduation_cross_session_improvement_and_no_permanent_ban(
    reuse, prepared_door, monkeypatch
):
    """Session 1 hits broken unlock A -> succeeds via B (5 actions, 1 failure).
    Session 2 reads AP2 and picks B first -> 3 actions, 0 failures.
    Session 3 flips which unlock works -> tries B first, falls back to A (never banned!)."""
    board, ids = prepared_door
    board.reset(2)

    session_routes: list[list[str]] = []
    session_diagnostics: list[tuple[str, ...]] = []
    real_activate = reuse.activation.activate

    def record_activate(**kwargs):
        result = real_activate(**kwargs)
        if result.activated:
            route = result.proposal.get("planned_route") or result.proposal.get("steps") or ()
            session_routes.append([step["capability_id"] for step in route])
            session_diagnostics.append(tuple(result.planning_result.get("diagnostics", ())))
        return result

    monkeypatch.setattr(reuse.activation, "activate", record_activate)

    # --- Session 1: Cold start (empty AP2), hits broken unlock then recovers ---
    assert reuse.session.start(reuse.request).accepted
    end1 = reuse.session.wait_terminal(timeout_s=15)
    assert end1["state"] == "COMPLETED", end1
    assert end1["action_count"] == 5, end1
    assert end1["failure_count"] == 1, end1
    broken_key = board.failed_key
    assert broken_key is not None
    unlock_keys = [k for k, eff in board.wiring.items() if eff == 1]
    working_key = next(k for k in unlock_keys if k != broken_key)
    assert ids[broken_key] in session_routes[0]

    # Verify AP2 persisted exact capability_entry_keys (capability_id@revision)
    records1 = reuse.episodes.query(session_id=end1["session_id"])["records"]
    assert any(
        row["outcome"]["class"] == OUTCOME_FAILURE
        and any(k.startswith(f"{ids[broken_key]}@") for k in row["proposal"].get("capability_entry_keys", ()))
        for row in records1
    ), records1
    assert any(
        row["outcome"]["class"] == OUTCOME_SUCCESS
        and any(k.startswith(f"{ids[working_key]}@") for k in row["proposal"].get("capability_entry_keys", ()))
        for row in records1
    ), records1

    # Verify LF1 service projects higher reliability for working_key than broken_key
    lf1 = PracticeLearningFeedbackService(reuse.episodes.store)
    ranking = lf1.experience_ranking(goal_intent=board.intent)
    working_score = next(
        v for k, v in ranking["scores"].items() if k.startswith(f"{ids[working_key]}@")
    )
    broken_score = next(
        v for k, v in ranking["scores"].items() if k.startswith(f"{ids[broken_key]}@")
    )
    assert working_score["verified_successes"] == 1
    assert working_score["verified_failures"] == 0
    assert broken_score["verified_successes"] == 0
    assert broken_score["verified_failures"] == 1
    assert working_score["reliability_score"] > broken_score["reliability_score"]

    # --- Session 2: Same environment (same broken_key), fresh session uses AP2 ---
    session_routes.clear()
    session_diagnostics.clear()
    reuse.released_keys.clear()
    board.reset(2)
    board.failed_key = broken_key  # Keep the exact same physical lock broken.

    assert reuse.session.start(reuse.request).accepted
    end2 = reuse.session.wait_terminal(timeout_s=15)
    assert end2["state"] == "COMPLETED", end2
    assert end2["action_count"] == 3, f"Expected 5 -> 3 actions, got {end2}"
    assert end2["failure_count"] == 0, f"Expected 1 -> 0 failures, got {end2}"
    assert ids[working_key] in session_routes[0], session_routes
    assert "EXPERIENCE_RANKING_APPLIED" in session_diagnostics[0]

    # --- Session 3: Flip environment so working_key breaks and broken_key now works ---
    # Proves broken_key was NEVER permanently banned and remains reachable!
    session_routes.clear()
    reuse.released_keys.clear()
    board.reset(2)
    board.failed_key = working_key

    assert reuse.session.start(reuse.request).accepted
    end3 = reuse.session.wait_terminal(timeout_s=15)
    assert end3["state"] == "COMPLETED", end3
    assert ids[working_key] in session_routes[0]  # Tries previously winning route first
    assert broken_key in board.events  # Falls back to previously failed key and succeeds!
    assert board.goal in board.lit


def test_o_speed_tiebreak_prefers_faster_verified_route(reuse, prepared_door):
    """When two alternatives have equal reliability, SC3 prefers lower verified median duration."""
    board, ids = prepared_door
    unlock_keys = sorted(k for k, eff in board.wiring.items() if eff == 1)
    slow_cap, fast_cap = ids[unlock_keys[0]], ids[unlock_keys[1]]

    index_snap = reuse.registry.synchronize(persist=False)
    entry_keys = {
        row["capability_id"]: row["entry_key"]
        for row in index_snap["entries"]
    }
    slow_key, fast_key = entry_keys[slow_cap], entry_keys[fast_cap]
    now = 1_700_000_000_000
    episodes = [
        _synthetic_ap2_episode(
            episode_key="slow-1", entry_key=slow_key, outcome_class=OUTCOME_SUCCESS,
            run_id="run-slow-1", started_at_ms=now - 5000, duration_ms=1200,
            proof=_postcondition_proof("run-slow-1", confirmed=True),
        ),
        _synthetic_ap2_episode(
            episode_key="slow-2", entry_key=slow_key, outcome_class=OUTCOME_SUCCESS,
            run_id="run-slow-2", started_at_ms=now - 4000, duration_ms=1400,
            proof=_postcondition_proof("run-slow-2", confirmed=True),
        ),
        _synthetic_ap2_episode(
            episode_key="fast-1", entry_key=fast_key, outcome_class=OUTCOME_SUCCESS,
            run_id="run-fast-1", started_at_ms=now - 3000, duration_ms=120,
            proof=_postcondition_proof("run-fast-1", confirmed=True),
        ),
        _synthetic_ap2_episode(
            episode_key="fast-2", entry_key=fast_key, outcome_class=OUTCOME_SUCCESS,
            run_id="run-fast-2", started_at_ms=now - 2000, duration_ms=180,
            proof=_postcondition_proof("run-fast-2", confirmed=True),
        ),
    ]
    projected = project_capability_experience_scores(
        practice_episodes=episodes,
        target_profile_id="window.door",
        goal_intent="open_gate",
        now_ms=now,
    )
    assert projected["scores"][slow_key]["reliability_score"] == projected["scores"][fast_key]["reliability_score"]
    assert projected["scores"][fast_key]["median_duration_ms"] == 150.0
    assert projected["scores"][slow_key]["median_duration_ms"] == 1300.0

    # Plan for ui.lock.active == True when key (badge) is already lit
    board.reset(1)
    scene = reuse.host.observe_environment_fresh_once().scene_state
    context = reuse.host.begin_fresh_cognition_applicability_context()
    activated = reuse.activation.activate(
        scene_state=scene,
        product_context=context,
        goal_ref=context.goal_id,
        goal_predicate=board.predicate(1),
        goal_intent=board.intent,
        composition_family=reuse.request["goals"][0]["composition_family"],
        side_effect_policy="SEND_INPUT",
        permitted_ids=tuple(ids.values()),
        experience_scores=projected["scores"],
        stepwise=True,
    )
    assert activated.activated is True, activated
    assert activated.proposal["steps"][0]["entry_key"] == fast_key
    assert "EXPERIENCE_RANKING_APPLIED" in activated.planning_result["diagnostics"]


def test_o_evidence_hygiene_excludes_unverified_uncertain_unconfirmed_and_interrupted():
    """UNVERIFIED, UNKNOWN, uncertain, unconfirmed-release, interrupted, legacy v0.1,
    and bandit/unverified StrategyMemory episodes must NEVER enter experience scores."""
    now = 1_700_000_000_000
    ek = "door.g@rev_1"

    bad_episodes = [
        # 1. Completed run without causal proof (UNVERIFIED / EFFECT_UNKNOWN) marked failure
        _synthetic_ap2_episode(
            episode_key="unverified-1", entry_key=ek, outcome_class=OUTCOME_FAILURE,
            run_id="run-unv-1", started_at_ms=now - 1000, duration_ms=200,
            receipt=_clean_receipt("run-unv-1", run_state="completed", ok=True),
            proof=None,
        ),
        # 2. Observation uncertain
        _synthetic_ap2_episode(
            episode_key="uncertain-1", entry_key=ek, outcome_class=OUTCOME_OBSERVATION_UNCERTAIN,
            run_id="run-unc-1", started_at_ms=now - 1000, duration_ms=200,
            receipt=_clean_receipt("run-unc-1"),
            proof=None,
        ),
        # 3. Cancelled / human_takeover / emergency_stopped / no_action
        _synthetic_ap2_episode(
            episode_key="cancelled-1", entry_key=ek, outcome_class=OUTCOME_CANCELLED,
            run_id="run-can-1", started_at_ms=now - 1000, duration_ms=200,
            receipt=_clean_receipt("run-can-1", run_state="cancelled", ok=False, cancel_requested=True),
            proof=None,
        ),
        _synthetic_ap2_episode(
            episode_key="takeover-1", entry_key=ek, outcome_class=OUTCOME_TAKEN_OVER,
            run_id="run-tak-1", started_at_ms=now - 1000, duration_ms=200,
            receipt=_clean_receipt("run-tak-1", run_state="stopped", ok=False, cancel_requested=True),
            proof=None,
        ),
        _synthetic_ap2_episode(
            episode_key="estop-1", entry_key=ek, outcome_class=OUTCOME_EMERGENCY_STOPPED,
            run_id="run-est-1", started_at_ms=now - 1000, duration_ms=200,
            receipt=_clean_receipt("run-est-1", run_state="stopped", ok=False, cancel_requested=True),
            proof=None,
        ),
        _synthetic_ap2_episode(
            episode_key="noop-1", entry_key=ek, outcome_class=OUTCOME_NO_ACTION,
            run_id="run-noop-1", started_at_ms=now - 1000, duration_ms=50,
            receipt=_clean_receipt("run-noop-1"),
            proof=None,
        ),
        # 4. Unconfirmed terminal input release (MUST NEVER score!)
        _synthetic_ap2_episode(
            episode_key="unreleased-succ", entry_key=ek, outcome_class=OUTCOME_SUCCESS,
            run_id="run-unrel-1", started_at_ms=now - 1000, duration_ms=100,
            receipt=_clean_receipt("run-unrel-1", release_confirmed=False),
            proof=_postcondition_proof("run-unrel-1", confirmed=True),
        ),
        _synthetic_ap2_episode(
            episode_key="unreleased-fail", entry_key=ek, outcome_class=OUTCOME_FAILURE,
            run_id="run-unrel-2", started_at_ms=now - 1000, duration_ms=100,
            receipt=_clean_receipt("run-unrel-2", release_confirmed=False),
            proof=_postcondition_proof("run-unrel-2", confirmed=False),
        ),
        # 5. Cleanup incomplete
        _synthetic_ap2_episode(
            episode_key="dirty-cleanup", entry_key=ek, outcome_class=OUTCOME_FAILURE,
            run_id="run-dirty-1", started_at_ms=now - 1000, duration_ms=100,
            receipt=_clean_receipt("run-dirty-1", cleanup_complete=False),
            proof=_postcondition_proof("run-dirty-1", confirmed=False),
        ),
        # 6. Legacy v0.1 record
        {
            "schema": AUTONOMOUS_PRACTICE_EPISODE_SCHEMA_V0_1,
            "outcome": {"class": OUTCOME_SUCCESS},
            "proposal": {"capability_entry_keys": [ek]},
            "terminal_at_ms": now - 500,
        },
    ]

    bad_strategy_memory = {
        "episodes": [
            {"verified": False, "success": True, "outcome": "verified_success", "strategy_id": "door.g", "strategy_set_revision": "rev_1"},
            {"verified": True, "success": True, "outcome": "unverified", "strategy_id": "door.g", "strategy_set_revision": "rev_1"},
            {"verified": True, "success": True, "outcome": "verified_success", "user_correction_detected": True, "strategy_id": "door.g", "strategy_set_revision": "rev_1"},
            {"verified": True, "success": True, "outcome": "verified_success", "episode_kind": BANDIT_EPISODE_KIND, "strategy_id": "door.g", "strategy_set_revision": "scope:g3:1"},
        ]
    }

    projected = project_capability_experience_scores(
        practice_episodes=bad_episodes,
        strategy_memory_snapshot=bad_strategy_memory,
        now_ms=now,
    )
    assert projected["scores"] == {}
    assert projected["scored_entry_count"] == 0
    assert projected["considered_ap2_episodes"] == 0
    assert projected["considered_strategy_episodes"] == 0
    assert projected["ignored_ap2_episodes"] == len(bad_episodes)
    assert projected["ignored_strategy_episodes"] == 4


def test_o_revision_isolation_context_scoping_and_decay_reexploration():
    """New revisions start neutral; single transient failure re-explores after cooldown;
    stale evidence expires completely; mismatched context is ignored."""
    base_ts = 1_700_000_000_000
    fail_ep = _synthetic_ap2_episode(
        episode_key="rev1-fail",
        entry_key="door.g@rev_1",
        outcome_class=OUTCOME_FAILURE,
        run_id="run-fail-1",
        started_at_ms=base_ts,
        duration_ms=200,
        target_profile_id="window.door",
        goal_intent="open_gate",
        proof=_postcondition_proof("run-fail-1", confirmed=False),
    )

    # Fresh failure penalizes rev_1 ONLY — never rev_2
    recent = project_capability_experience_scores(
        practice_episodes=[fail_ep],
        target_profile_id="window.door",
        goal_intent="open_gate",
        now_ms=base_ts + 5_000,
        max_evidence_age_ms=100_000,
        transient_failure_reexplore_ms=30_000,
    )
    assert recent["scores"]["door.g@rev_1"]["reliability_score"] == round(1.0 / 3.0, 6)
    assert recent["scores"]["door.g@rev_1"]["reexplore_eligible"] is False
    assert "door.g@rev_2" not in recent["scores"]

    # After transient failure cooldown: single failure becomes neutral (re-explorable)
    reexplore = project_capability_experience_scores(
        practice_episodes=[fail_ep],
        target_profile_id="window.door",
        goal_intent="open_gate",
        now_ms=base_ts + 40_000,
        max_evidence_age_ms=100_000,
        transient_failure_reexplore_ms=30_000,
    )
    assert reexplore["scores"]["door.g@rev_1"]["reexplore_eligible"] is True
    assert reexplore["scores"]["door.g@rev_1"]["reliability_score"] == 0.5

    # After max_evidence_age_ms: stale evidence expires completely
    stale = project_capability_experience_scores(
        practice_episodes=[fail_ep],
        target_profile_id="window.door",
        goal_intent="open_gate",
        now_ms=base_ts + 200_000,
        max_evidence_age_ms=100_000,
        transient_failure_reexplore_ms=30_000,
    )
    assert stale["scores"] == {}

    # Different target_profile_id or goal_intent ignores mismatched context
    wrong_target = project_capability_experience_scores(
        practice_episodes=[fail_ep],
        target_profile_id="window.other",
        goal_intent="open_gate",
        now_ms=base_ts + 5_000,
    )
    wrong_intent = project_capability_experience_scores(
        practice_episodes=[fail_ep],
        target_profile_id="window.door",
        goal_intent="other_intent",
        now_ms=base_ts + 5_000,
    )
    assert wrong_target["scores"] == {}
    assert wrong_intent["scores"] == {}


def test_o_strategy_memory_readonly_integration_and_ipc_exposure(
    tmp_path: Path, reuse, prepared_door
):
    """Verified StrategyMemory episodes guide Resident semantic planning read-only without mutation."""
    board, ids = prepared_door
    unlock_keys = sorted(k for k, eff in board.wiring.items() if eff == 1)
    first_cap, second_cap = ids[unlock_keys[0]], ids[unlock_keys[1]]
    index_snap = reuse.registry.synchronize(persist=False)
    revs = {row["capability_id"]: row["revision"] for row in index_snap["entries"]}
    entry_keys = {row["capability_id"]: row["entry_key"] for row in index_snap["entries"]}

    store = VerifiedStrategyMemoryStore()
    now_ns = 1_700_000_000_000_000_000
    commit1 = store.compare_and_swap_commit(
        {
            "schema": STRATEGY_EPISODE_SCHEMA,
            "episode_kind": "retained_capability_run",
            "episode_id": "strategy.retained.run-1",
            "run_id": "run-sm-1",
            "memory_scope_id": "desktop_computer_use",
            "strategy_set_revision": revs[second_cap],
            "strategy_id": second_cap,
            "snapshot_revision": 0,
            "verified": True,
            "success": True,
            "outcome": "verified_success",
            "duration_ms": 180,
            "completed_at_ns": now_ns,
        },
        expected_revision=0,
        max_history_per_signature=32,
    )
    assert commit1["committed"] is True, commit1
    revision_before = store.snapshot()["revision"]

    # Attach read-only strategy_memory_snapshot provider to reuse.host
    board.reset(1)
    server = ResidentLocalControlServer(
        host=SimpleNamespace(
            observe_environment_fresh_once=reuse.host.observe_environment_fresh_once,
            begin_fresh_cognition_applicability_context=reuse.host.begin_fresh_cognition_applicability_context,
            current_cognition_applicability_context=reuse.host.current_cognition_applicability_context,
            strategy_memory_snapshot=store.snapshot,
        ),
        inbox=reuse.session._inbox,
        state_dir=tmp_path / "ipc_state",
        request_process_stop=lambda: None,
        started_at_ms=int(now_ns // 1_000_000),
        now_ms=lambda: int(now_ns // 1_000_000) + 1_000,
        cognition_semantic_composition_activation=reuse.activation,
        cognition_semantic_composition_final_admission=reuse.session._final_admission,
        practice_episode_service=reuse.episodes,
    )
    response = server._dispatch(
        CONTROL_COGNITION_SEMANTIC_COMPOSITION,
        {
            "goal_predicate": board.predicate(1),
            "goal_intent": board.intent,
            "composition_family": reuse.request["goals"][0]["composition_family"],
            "side_effect_policy": "SEND_INPUT",
            "permitted_ids": list(ids.values()),
            "stepwise": True,
        },
    )
    assert response["activated"] is True
    assert response["plan_summary"]["steps"][0]["capability_id"] == second_cap
    exp_summary = response["plan_summary"]["experience_summary"]
    assert exp_summary["ranking_applied"] is True
    assert exp_summary["scored_entry_count"] == 1
    assert exp_summary["planned_step_scores"][0]["entry_key"] == entry_keys[second_cap]
    # StrategyMemory must NEVER be mutated by planning!
    assert store.snapshot()["revision"] == revision_before


def test_o_sa2_revalidation_pinned_deterministic_when_history_changes(reuse, prepared_door):
    """SA2 revalidation uses the envelope's pinned experience_scores so concurrent history updates
    cannot spuriously reject a claimed proposal."""
    board, ids = prepared_door
    unlock_keys = sorted(k for k, eff in board.wiring.items() if eff == 1)
    first_cap, second_cap = ids[unlock_keys[0]], ids[unlock_keys[1]]
    index_snap = reuse.registry.synchronize(persist=False)
    entry_keys = {row["capability_id"]: row["entry_key"] for row in index_snap["entries"]}

    board.reset(1)
    scene1 = reuse.host.observe_environment_fresh_once().scene_state
    context = reuse.host.begin_fresh_cognition_applicability_context()
    scores = {
        entry_keys[second_cap]: {"reliability_score": 0.85, "median_duration_ms": 100.0},
        entry_keys[first_cap]: {"reliability_score": 0.25, "median_duration_ms": 500.0},
    }
    activated = reuse.activation.activate(
        scene_state=scene1,
        product_context=context,
        goal_ref=context.goal_id,
        goal_predicate=board.predicate(1),
        goal_intent=board.intent,
        composition_family=reuse.request["goals"][0]["composition_family"],
        side_effect_policy="SEND_INPUT",
        permitted_ids=tuple(ids.values()),
        experience_scores=scores,
        stepwise=True,
    )
    assert activated.activated is True
    assert activated.proposal["steps"][0]["capability_id"] == second_cap

    # Mutate caller dict AFTER activation to verify defensive pinning inside envelope
    scores[entry_keys[second_cap]]["reliability_score"] = 0.05
    scores[entry_keys[first_cap]]["reliability_score"] = 0.99

    claim = reuse.activation.claim_latest_proposal(expected_proposal_id=activated.proposal["proposal_id"])
    assert claim.claimed and claim.envelope is not None
    scene2 = reuse.host.observe_environment_fresh_once().scene_state
    revalidated = reuse.session._final_admission.revalidate(
        envelope=claim.envelope,
        current_scene_state=scene2,
        current_applicability_context=reuse.host.current_cognition_applicability_context(),
    )
    assert revalidated.admitted is True, revalidated
