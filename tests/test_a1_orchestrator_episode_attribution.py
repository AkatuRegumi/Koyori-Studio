from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import shutil
import time

import pytest

from automation_studio.action_effect_verification import (
    causal_verdict_matches,
    evaluate_orchestrator_episode_verdict,
)
from automation_studio.blueprint_v2 import (
    BlueprintV2Edge,
    BlueprintV2Node,
    BlueprintV2Resource,
    load_blueprint_v2,
    save_blueprint_v2,
)
from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
    CanonicalApplicationRunRequest,
    CanonicalApplicationRunService,
)
from automation_studio.canonical_post_p_services import build_canonical_post_p_services
from automation_studio.run_battle_report import project_run_battle_report
from automation_studio.run_reports import (
    CANONICAL_RUN_EVIDENCE_JSON,
    RUN_SUMMARY_JSON,
    RUN_SUMMARY_TXT,
    write_run_reports,
)
from automation_studio.services.window_service import RectInfo
from automation_studio.strategy_candidate_episode import (
    build_strategy_dispatch_evidence_for_orchestrator_episode,
)
from automation_studio.strategy_memory import VerifiedStrategyMemoryStore
from automation_studio.strategy_memory_repository import (
    DurableStrategyRepository,
    build_durable_strategy_state,
)
from tests.test_scoped_watcher_handoff import (
    COLORS,
    POINTS,
    PanelPixels,
    add_observer,
    recording_services,
    watched_project,
)
from tests.test_task_flow_timed_directional_action import (
    execute,
    isolated_inputs,
    owner,
)

REGRESSION_META = {
    "tiers": ("focused",),
    "area": "a1_orchestrator_episode_attribution",
    "serial": True,
    "parallel_safe": False,
    "writes": ("tmp_path",),
    "source_chain": True,
    "materializes_shared_artifact": False,
}


def _lineage_obs(
    frame_id: str,
    captured_at: float,
    *,
    matched: bool = False,
    ok: bool = True,
    max_age_ms: int = 1500,
    window_generation: int = 1,
    source_generation: int = 1,
    lease_id: str = "lease-1",
    timed_out: bool = False,
    window_completed: bool = False,
) -> dict:
    return {
        "frame_id": frame_id,
        "captured_at_monotonic": captured_at,
        "matched": matched,
        "hit": matched,
        "ok": ok,
        "max_age_ms": max_age_ms,
        "timed_out": timed_out,
        "observation_window_completed": window_completed,
        "metadata": {
            "provider_id": "wgc_window",
            "frame_manifest": {
                "frame_id": frame_id,
                "provider_id": "wgc_window",
                "backend_id": "wgc",
                "coordinate_space": "window_client",
                "source_generation": source_generation,
                "backend_generation": 1,
                "device_generation": 1,
                "window_generation": window_generation,
                "metadata": {
                    "product_window_target_profile_id": "profile-1",
                    "product_binding_generation": 1,
                    "product_window_generation": window_generation,
                    "product_window_target_lease_id": lease_id,
                },
            },
        },
    }


def _make_approved_intent(
    *,
    snapshot: dict,
    strategy_id: str = "strat_fast_cruise",
    scope_id: str = "saved_blueprint:a1_generic_orchestrator:v1",
    set_revision: str = "a1-strategies:v1",
    intent_id: str = "intent:stage:1",
    candidate_id: str = "cand:stage:1",
    arbitration_revision: str = "arb:1",
) -> dict:
    return {
        "schema_version": "active_intent_v0_1",
        "intent_id": intent_id,
        "candidate_id": candidate_id,
        "intent_kind": "custom",
        "priority": 30,
        "utility": 50,
        "base_utility": 50,
        "memory_utility_delta": 0,
        "arbitration_revision": arbitration_revision,
        "scene_identity": {"source": "window_client", "generation": 1},
        "source_evidence_ids": ["ev:1"],
        "strategy_id": strategy_id,
        "memory_scope_id": scope_id,
        "strategy_set_revision": set_revision,
        "strategy_snapshot_revision": int(snapshot["revision"]),
        "strategy_snapshot_hash": str(snapshot["snapshot_hash"]),
        "utility_provenance": {
            "source": "verified_strategy_memory_immutable_snapshot",
            "policy_id": "strategy.memory.default",
        },
    }


# ---------------------------------------------------------------------------
# 1. Verdict Matrix Unit + Contract Tests (Items 1, 4, 5, 6, 7)
# ---------------------------------------------------------------------------


def test_a1_01_watcher_hit_without_postcondition_or_action_stays_unknown():
    now = 100.0
    before = _lineage_obs("f1", now - 0.3, matched=False)
    after = _lineage_obs("f2", now - 0.05, matched=True)

    # No declared postcondition -> strictly UNKNOWN (never infer from watcher hit)
    undeclared = evaluate_orchestrator_episode_verdict(
        run_id="run_1",
        action_id="act_1",
        postcondition={},
        before_observation=before,
        after_observation=after,
        action_started_monotonic=now - 0.2,
        action_completed_monotonic=now - 0.1,
        now_monotonic=now,
        issued_action_count=1,
        input_clean=True,
    )
    assert undeclared["verdict"] == "UNKNOWN"
    assert undeclared["reason"] == "POSTCONDITION_UNDECLARED"

    # Declared postcondition, but zero controlled action issued -> strictly UNKNOWN
    no_action = evaluate_orchestrator_episode_verdict(
        run_id="run_1",
        action_id="act_1",
        postcondition={"kind": "observation_matched", "expected": True, "max_age_ms": 1500},
        before_observation=before,
        after_observation=after,
        action_started_monotonic=0.0,
        action_completed_monotonic=0.0,
        now_monotonic=now,
        issued_action_count=0,
        input_clean=True,
    )
    assert no_action["verdict"] == "UNKNOWN"
    assert no_action["reason"] == "CAUSAL_ACTION_NOT_ISSUED"


def test_a1_04_timeout_without_negative_contract_vs_explicit_negative_and_precondition_unmet():
    now = 200.0
    before = _lineage_obs("f10", now - 0.5, matched=False)
    after_timeout_no_window = _lineage_obs(
        "f11", now - 0.05, matched=False, timed_out=True, window_completed=False
    )
    after_timeout_completed = _lineage_obs(
        "f12", now - 0.05, matched=False, timed_out=True, window_completed=True
    )

    # Timeout WITHOUT timeout_is_negative=True -> UNKNOWN (not strategy failure!)
    r_timeout_unknown = evaluate_orchestrator_episode_verdict(
        run_id="run_t",
        action_id="act_t1",
        postcondition={"kind": "observation_matched", "expected": True, "max_age_ms": 1500},
        before_observation=before,
        after_observation=after_timeout_completed,
        action_started_monotonic=now - 0.4,
        action_completed_monotonic=now - 0.2,
        now_monotonic=now,
        issued_action_count=1,
        input_clean=True,
    )
    assert r_timeout_unknown["verdict"] == "UNKNOWN"
    assert r_timeout_unknown["reason"] == "CAUSAL_TIMEOUT_WITHOUT_NEGATIVE_CONTRACT"

    # Timeout WITH timeout_is_negative=True but observation window not completed -> still UNKNOWN
    r_timeout_partial = evaluate_orchestrator_episode_verdict(
        run_id="run_t",
        action_id="act_t2",
        postcondition={
            "kind": "observation_matched",
            "expected": True,
            "max_age_ms": 1500,
            "timeout_is_negative": True,
        },
        before_observation=before,
        after_observation=after_timeout_no_window,
        action_started_monotonic=now - 0.4,
        action_completed_monotonic=now - 0.2,
        now_monotonic=now,
        issued_action_count=1,
        input_clean=True,
    )
    assert r_timeout_partial["verdict"] == "UNKNOWN"

    # Timeout WITH explicit timeout_is_negative=True AND completed observation window -> REJECTED
    r_timeout_rejected = evaluate_orchestrator_episode_verdict(
        run_id="run_t",
        action_id="act_t3",
        postcondition={
            "kind": "observation_matched",
            "expected": True,
            "max_age_ms": 1500,
            "timeout_is_negative": True,
        },
        before_observation=before,
        after_observation=after_timeout_completed,
        action_started_monotonic=now - 0.4,
        action_completed_monotonic=now - 0.2,
        now_monotonic=now,
        issued_action_count=1,
        input_clean=True,
    )
    assert r_timeout_rejected["verdict"] == "REJECTED"
    assert r_timeout_rejected["business_category"] == "strategy_failed"
    assert causal_verdict_matches(r_timeout_rejected["causal_verification"], run_id="run_t", action_id="act_t3")

    # Environment resource/precondition unmet (e.g. insufficient gold) -> UNKNOWN, NEVER REJECTED
    r_precond = evaluate_orchestrator_episode_verdict(
        run_id="run_t",
        action_id="act_t4",
        postcondition={
            "kind": "observation_matched",
            "expected": False,
            "max_age_ms": 1500,
            "timeout_is_negative": True,
        },
        before_observation=_lineage_obs("f13", now - 0.5, matched=True),
        after_observation=_lineage_obs("f14", now - 0.05, matched=True),
        action_started_monotonic=now - 0.4,
        action_completed_monotonic=now - 0.2,
        now_monotonic=now,
        issued_action_count=4,
        input_clean=True,
        outcome_classification="environment_precondition_unmet",
    )
    assert r_precond["verdict"] == "UNKNOWN"
    assert r_precond["reason"] == "ENVIRONMENT_RESOURCE_OR_PRECONDITION_UNMET"
    assert r_precond["business_category"] == "environment_unmet"


def test_a1_05_stale_lineage_window_interrupt_and_input_clean_guards():
    now = 300.0
    postcond = {"kind": "observation_matched", "expected": True, "max_age_ms": 1000}
    good_before = _lineage_obs("f20", now - 0.4, matched=False, max_age_ms=1000)
    good_after = _lineage_obs("f21", now - 0.05, matched=True, max_age_ms=1000)

    # 1. Stale Before
    stale_before = _lineage_obs("f19", now - 3.0, matched=False, max_age_ms=1000)
    res = evaluate_orchestrator_episode_verdict(
        run_id="run_g", action_id="a1", postcondition=postcond,
        before_observation=stale_before, after_observation=good_after,
        action_started_monotonic=now - 0.3, action_completed_monotonic=now - 0.1,
        now_monotonic=now, issued_action_count=1, input_clean=True,
    )
    assert res["verdict"] == "UNKNOWN" and res["reason"] == "CAUSAL_BASELINE_NOT_CURRENT_AT_ACTION"

    # 2. Stale After
    stale_after = _lineage_obs("f22", now - 2.0, matched=True, max_age_ms=1000)
    res = evaluate_orchestrator_episode_verdict(
        run_id="run_g", action_id="a2", postcondition=postcond,
        before_observation=_lineage_obs("f18", now - 2.5, matched=False, max_age_ms=1000),
        after_observation=stale_after,
        action_started_monotonic=now - 2.4, action_completed_monotonic=now - 2.2,
        now_monotonic=now, issued_action_count=1, input_clean=True,
    )
    assert res["verdict"] == "UNKNOWN" and res["reason"] == "CAUSAL_POST_OBSERVATION_NOT_CURRENT"

    # 3. Lineage / window generation change
    diff_gen_after = _lineage_obs("f23", now - 0.05, matched=True, window_generation=2)
    res = evaluate_orchestrator_episode_verdict(
        run_id="run_g", action_id="a3", postcondition=postcond,
        before_observation=good_before, after_observation=diff_gen_after,
        action_started_monotonic=now - 0.3, action_completed_monotonic=now - 0.1,
        now_monotonic=now, issued_action_count=1, input_clean=True,
    )
    assert res["verdict"] == "UNKNOWN" and res["reason"] == "CAUSAL_GENERATION_OR_LINEAGE_CHANGED"

    # 4. Window focus lost
    res = evaluate_orchestrator_episode_verdict(
        run_id="run_g", action_id="a4", postcondition=postcond,
        before_observation=good_before, after_observation=good_after,
        action_started_monotonic=now - 0.3, action_completed_monotonic=now - 0.1,
        now_monotonic=now, issued_action_count=1, input_clean=True,
        window_blocked_reason="FOREGROUND_WINDOW_MISMATCH",
    )
    assert res["verdict"] == "UNKNOWN" and "CAUSAL_WINDOW_OR_FOCUS_LOST" in res["reason"]

    # 5. Interrupted / Player-1 takeover
    res = evaluate_orchestrator_episode_verdict(
        run_id="run_g", action_id="a5", postcondition=postcond,
        before_observation=good_before, after_observation=good_after,
        action_started_monotonic=now - 0.3, action_completed_monotonic=now - 0.1,
        now_monotonic=now, issued_action_count=1, input_clean=True,
        interrupted=True,
    )
    assert res["verdict"] == "UNKNOWN" and res["reason"] == "CAUSAL_RUN_INTERRUPTED"

    # 6. Input release not clean
    res = evaluate_orchestrator_episode_verdict(
        run_id="run_g", action_id="a6", postcondition=postcond,
        before_observation=good_before, after_observation=good_after,
        action_started_monotonic=now - 0.3, action_completed_monotonic=now - 0.1,
        now_monotonic=now, issued_action_count=1, input_clean=False,
    )
    assert res["verdict"] == "UNKNOWN" and res["reason"] == "HANDOFF_OR_RETURN_INPUT_NOT_CLEAN"

    # 7. Already true before action
    already_true_before = _lineage_obs("f24", now - 0.4, matched=True, max_age_ms=1000)
    res = evaluate_orchestrator_episode_verdict(
        run_id="run_g", action_id="a7", postcondition=postcond,
        before_observation=already_true_before, after_observation=good_after,
        action_started_monotonic=now - 0.3, action_completed_monotonic=now - 0.1,
        now_monotonic=now, issued_action_count=1, input_clean=True,
    )
    assert res["verdict"] == "UNKNOWN" and res["reason"] == "CAUSAL_EFFECT_ALREADY_TRUE_BEFORE_ACTION"


# ---------------------------------------------------------------------------
# 2. Mid-Run Strategy Memory Checkpoint CAS Contract (Items 8, 9, 10, 11, 13)
# ---------------------------------------------------------------------------


def test_a1_06_mid_run_checkpoint_cas_snapshot_advance_idempotency_conflict_and_stop(tmp_path):
    repo_path = tmp_path / "strategy_memory" / "verified_strategy_memory_v1.json"
    repo = DurableStrategyRepository(repo_path)
    store = VerifiedStrategyMemoryStore(durable_repository=repo)

    from automation_studio.blueprint_v2 import make_blank_project
    from automation_studio.strategy_memory import StrategyEpisodeCommitService, StrategySelectionService
    from automation_studio.strategy_decision_projection import StrategyUtilityProjectionService

    initial_snap = store.immutable_snapshot()
    assert initial_snap["revision"] == 0
    selector = StrategySelectionService(store, run_snapshot=initial_snap)
    projector = StrategyUtilityProjectionService(initial_snap)

    def _on_advance(new_snap):
        selector.advance_snapshot(new_snap)
        projector.advance_snapshot(new_snap)

    committer = StrategyEpisodeCommitService(
        store,
        defer_until_run_terminal=True,
        run_snapshot=initial_snap,
        on_snapshot_advanced=_on_advance,
        commit_authorized=True,
        checkpoint_history_limit=16,
    )

    # Episode 1: VERIFIED -> rev 0 -> 1
    now = 400.0
    eval1 = evaluate_orchestrator_episode_verdict(
        run_id="run_cas",
        action_id="disp_1",
        postcondition={"kind": "observation_matched", "expected": True, "max_age_ms": 1500},
        before_observation=_lineage_obs("f1", now - 0.4, matched=False),
        after_observation=_lineage_obs("f2", now - 0.05, matched=True),
        action_started_monotonic=now - 0.3,
        action_completed_monotonic=now - 0.1,
        now_monotonic=now,
        issued_action_count=1,
        input_clean=True,
    )
    assert eval1["verdict"] == "VERIFIED"
    intent1 = _make_approved_intent(snapshot=initial_snap, intent_id="intent:1", candidate_id="cand:1", arbitration_revision="arb:1")
    ep1 = {
        "episode_id": "run_cas:stage_cycle:1",
        "episode_kind": "stage_cycle",
        "dispatch_id": "disp_1",
        "dispatch_receipt_id": "receipt:disp_1",
        "goal_id": "goal:cruise",
        "intent_id": "intent:1",
        "binding_id": "bind:cruise",
        "executor_ref": "executor.timed_directional_action",
        "verdict": "VERIFIED",
        "reason": eval1["reason"],
        "input_clean": True,
        "issued_action_count": 1,
        "started_at_ms": 1000,
        "finished_at_ms": 2200,
        "causal_verification": eval1["causal_verification"],
    }
    ev1 = build_strategy_dispatch_evidence_for_orchestrator_episode(ep1, active_intent=intent1)
    res1 = committer.commit_orchestrator_episode_checkpoint(
        intent1, ev1, None,
        run_id="run_cas", node_id="gate_retry", episode_kind="orchestrator_stage_cycle",
        orchestrator_episode_id=ep1["episode_id"], verdict="VERIFIED", interrupted=False, duration_ms=1200,
    )
    assert res1.ok and res1.commit_receipt["committed"] is True
    assert res1.commit_receipt["committed_revision"] == 1
    assert res1.commit_receipt["cas_duration_ms"] >= 0.0
    assert projector.snapshot_revision == 1
    assert selector._run_snapshot["revision"] == 1

    # Idempotent retry of exact same Episode 1 -> NO revision increment, NO double count!
    res1_retry = committer.commit_orchestrator_episode_checkpoint(
        intent1, ev1, None,
        run_id="run_cas", node_id="gate_retry", episode_kind="orchestrator_stage_cycle",
        orchestrator_episode_id=ep1["episode_id"], verdict="VERIFIED", interrupted=False, duration_ms=1200,
    )
    assert res1_retry.ok and res1_retry.commit_receipt["idempotent"] is True
    assert res1_retry.commit_receipt["cas_applied"] is False
    assert store.immutable_snapshot()["revision"] == 1

    # Duplicate causal_evidence_ref across Handoff & Stage Cycle layers for same strategy -> REJECTED!
    snap1 = selector._run_snapshot
    intent1_dup = _make_approved_intent(snapshot=snap1, intent_id="intent:1h", candidate_id="cand:1h", arbitration_revision="arb:1h")
    ep1_dup = {**ep1, "episode_id": "run_cas:handoff:1", "episode_kind": "handoff", "intent_id": "intent:1h"}
    ev1_dup = build_strategy_dispatch_evidence_for_orchestrator_episode(ep1_dup, active_intent=intent1_dup)
    res_dup_causal = committer.commit_orchestrator_episode_checkpoint(
        intent1_dup, ev1_dup, None,
        run_id="run_cas", node_id="return_retry", episode_kind="orchestrator_handoff",
        orchestrator_episode_id=ep1_dup["episode_id"], verdict="VERIFIED", interrupted=False, duration_ms=200,
    )
    assert not res_dup_causal.ok
    assert res_dup_causal.error_code == "STRATEGY_DUPLICATE_CAUSAL_EVIDENCE_REJECTED"
    assert store.immutable_snapshot()["revision"] == 1

    # Stale in-flight dispatch created under old snapshot rev 0 -> fail-closed!
    eval_stale = evaluate_orchestrator_episode_verdict(
        run_id="run_cas",
        action_id="disp_stale",
        postcondition={"kind": "observation_matched", "expected": True, "max_age_ms": 1500},
        before_observation=_lineage_obs("f3", now - 0.4, matched=False),
        after_observation=_lineage_obs("f4", now - 0.05, matched=True),
        action_started_monotonic=now - 0.3,
        action_completed_monotonic=now - 0.1,
        now_monotonic=now,
        issued_action_count=1,
        input_clean=True,
    )
    intent_stale = _make_approved_intent(snapshot=initial_snap, intent_id="intent:stale", candidate_id="cand:stale", arbitration_revision="arb:stale")
    ep_stale = {**ep1, "episode_id": "run_cas:stage_cycle:stale", "dispatch_id": "disp_stale", "intent_id": "intent:stale", "causal_verification": eval_stale["causal_verification"]}
    ev_stale = build_strategy_dispatch_evidence_for_orchestrator_episode(ep_stale, active_intent=intent_stale)
    res_stale = committer.commit_orchestrator_episode_checkpoint(
        intent_stale, ev_stale, None,
        run_id="run_cas", node_id="gate_retry", episode_kind="orchestrator_stage_cycle",
        orchestrator_episode_id=ep_stale["episode_id"], verdict="VERIFIED", interrupted=False,
    )
    assert not res_stale.ok and res_stale.error_code == "STRATEGY_STALE_INFLIGHT_SNAPSHOT_REJECTED"
    assert store.immutable_snapshot()["revision"] == 1

    # Episode 2: REJECTED under advanced snapshot rev 1 -> rev 1 -> 2
    eval2 = evaluate_orchestrator_episode_verdict(
        run_id="run_cas",
        action_id="disp_2",
        postcondition={"kind": "observation_matched", "expected": True, "max_age_ms": 1500, "timeout_is_negative": True},
        before_observation=_lineage_obs("f5", now - 0.4, matched=False),
        after_observation=_lineage_obs("f6", now - 0.05, matched=False, timed_out=True, window_completed=True),
        action_started_monotonic=now - 0.3,
        action_completed_monotonic=now - 0.1,
        now_monotonic=now,
        issued_action_count=1,
        input_clean=True,
    )
    assert eval2["verdict"] == "REJECTED"
    intent2 = _make_approved_intent(snapshot=snap1, intent_id="intent:2", candidate_id="cand:2", arbitration_revision="arb:2")
    ep2 = {
        **ep1, "episode_id": "run_cas:stage_cycle:2", "dispatch_id": "disp_2",
        "dispatch_receipt_id": "receipt:disp_2", "intent_id": "intent:2",
        "verdict": "REJECTED", "reason": eval2["reason"], "causal_verification": eval2["causal_verification"],
    }
    wrong_hash_intent = {**intent2, "strategy_snapshot_hash": "sha256:" + "a" * 64}
    wrong_hash_evidence = build_strategy_dispatch_evidence_for_orchestrator_episode(ep2, active_intent=wrong_hash_intent)
    state_before_wrong_hash = repo.load().state
    result_wrong_hash = committer.commit_orchestrator_episode_checkpoint(
        wrong_hash_intent, wrong_hash_evidence, None,
        run_id="run_cas", node_id="gate_retry", episode_kind="orchestrator_stage_cycle",
        orchestrator_episode_id=ep2["episode_id"], verdict="REJECTED", interrupted=False, duration_ms=1500,
    )
    assert not result_wrong_hash.ok and result_wrong_hash.error_code == "STRATEGY_RUN_SNAPSHOT_HASH_MISMATCH"
    assert selector._run_snapshot == snap1
    observed_snapshot = store.immutable_snapshot()
    for field in ("schema", "revision", "performance", "episode_count"):
        assert observed_snapshot[field] == snap1[field]
    assert repo.load().state == state_before_wrong_hash

    ev2 = build_strategy_dispatch_evidence_for_orchestrator_episode(ep2, active_intent=intent2)
    res2 = committer.commit_orchestrator_episode_checkpoint(
        intent2, ev2, None,
        run_id="run_cas", node_id="gate_retry", episode_kind="orchestrator_stage_cycle",
        orchestrator_episode_id=ep2["episode_id"], verdict="REJECTED", interrupted=False, duration_ms=1500,
    )
    assert res2.ok and res2.commit_receipt["committed"] is True
    assert res2.commit_receipt["committed_revision"] == 2
    assert projector.snapshot_revision == 2

    # External concurrent modification to disk -> next CAS fails closed without silent overwrite!
    external_state = repo.load().state
    bumped = build_durable_strategy_state(
        revision=external_state["revision"] + 1,
        episodes=external_state["episodes"],
        performance=external_state["performance"],
        commit_receipts=external_state["commit_receipts"],
    )
    ext_write = repo.compare_and_swap_write(bumped, expected_revision=2)
    assert ext_write.ok and ext_write.committed

    snap2 = selector._run_snapshot
    eval3 = evaluate_orchestrator_episode_verdict(
        run_id="run_cas",
        action_id="disp_3",
        postcondition={"kind": "observation_matched", "expected": True, "max_age_ms": 1500},
        before_observation=_lineage_obs("f7", now - 0.4, matched=False),
        after_observation=_lineage_obs("f8", now - 0.05, matched=True),
        action_started_monotonic=now - 0.3,
        action_completed_monotonic=now - 0.1,
        now_monotonic=now,
        issued_action_count=1,
        input_clean=True,
    )
    intent3 = _make_approved_intent(snapshot=snap2, intent_id="intent:3", candidate_id="cand:3", arbitration_revision="arb:3")
    ep3 = {
        **ep1, "episode_id": "run_cas:stage_cycle:3", "dispatch_id": "disp_3",
        "dispatch_receipt_id": "receipt:disp_3", "intent_id": "intent:3",
        "verdict": "VERIFIED", "reason": eval3["reason"], "causal_verification": eval3["causal_verification"],
    }
    ev3 = build_strategy_dispatch_evidence_for_orchestrator_episode(ep3, active_intent=intent3)
    res3 = committer.commit_orchestrator_episode_checkpoint(
        intent3, ev3, None,
        run_id="run_cas", node_id="gate_retry", episode_kind="orchestrator_stage_cycle",
        orchestrator_episode_id=ep3["episode_id"], verdict="VERIFIED", interrupted=False, duration_ms=900,
    )
    assert not res3.ok
    assert res3.commit_receipt["committed"] is False
    assert "CAS" in res3.error_code or "CONFLICT" in res3.error_code
    # Business verdict on ep3 itself is never rewritten into a strategy failure!
    assert ep3["verdict"] == "VERIFIED"

    # Simulated user Stop at terminal -> finalize_run_terminal preserves committed checkpoints!
    term = committer.finalize_run_terminal(run_succeeded=False)
    assert term["checkpoint_commits"]["committed_total"] == 2
    assert term["checkpoint_commits"]["idempotent_total"] == 1
    assert term["checkpoint_commits"]["failed_total"] >= 3
    # Disk still holds the 2 committed episodes from this run (+ external rev bump, never overwritten)
    reloaded = DurableStrategyRepository(repo_path).load()
    assert reloaded.ok and reloaded.found
    assert reloaded.state["episode_count"] == 2


# ---------------------------------------------------------------------------
# 3. Canonical Product Chain Tests: Separation, Auxiliary Preemption, Unbound Receipts
# ---------------------------------------------------------------------------


def test_a1_02_03_07_canonical_separation_auxiliary_suspend_and_unbound_receipts(owner, tmp_path, monkeypatch):
    """Canonical Saved Blueprint -> Compiler -> Unique Runner verifying:
    - Continuous double_tap_hold reentries stay inside ONE Stage Cycle (not multiple episodes).
    - Auxiliary watcher (auxiliary_suspend_stage_cycle=True) suspends & resumes the SAME Stage Cycle.
    - Stage Cycle settles VERIFIED at goal watcher handoff independently of child subblueprint outcome.
    - When child subblueprint FAILS its postcondition, Stage Cycle stays VERIFIED while Handoff settles REJECTED.
    - Unbound VERIFIED local episodes produce business receipts ONLY (zero Strategy Memory writes)
      and NEVER promote top-level CanonicalProductRunReceipt.semantic_verification to VERIFIED.
    """
    bp_dir = tmp_path / "generic_a1_sep"
    path = watched_project(bp_dir)
    project = load_blueprint_v2(path)

    # Add a 2nd watcher: w_aux (priority 70, auxiliary suspend) vs w_goal (priority 50, settles stage cycle)
    nodes = {n.id: n for n in project.nodes}
    policy_res = next(r for r in project.resources if r.id == "policy")
    if "key_press" not in policy_res.value.get("allowed_actions", []):
        policy_res.value.setdefault("allowed_actions", []).append("key_press")
    if "f" not in policy_res.value.get("allowed_keys", []):
        policy_res.value.setdefault("allowed_keys", []).append("f")
    nodes["module"].params.update(
        direction="右", hold_ms=80, action_mode="double_tap_hold", tap_hold_ms=20, tap_gap_ms=20
    )
    nodes["invoke"].params["default_execution_mode"] = "continuous"
    # Existing watcher w_goal: settles stage_cycle as goal_reached with explicit stage_goal_predicate
    goal_watcher = project.watchers[0]
    goal_watcher.id = "w_goal"
    goal_watcher.priority = 50
    goal_watcher.interval_ms = 50
    goal_watcher.stable_hits = 1
    goal_watcher.cooldown_ms = 100

    gate_goal = nodes["yield_default"]
    gate_goal.params.update(
        stage_cycle_resolution="goal_reached",
        stage_goal_predicate={"kind": "observation_matched", "expected": True, "max_age_ms": 2000},
    )
    # watched_project already wires child -> postcondition (checks 'ack') -> postcondition_failed when 'ack' is absent.
    # Bind postcondition.result -> postcondition_failed.post_observation with explicit negative_on_fresh_mismatch=True
    # so the failed child postcondition settles the Handoff Episode as REJECTED while Stage Cycle stays VERIFIED!
    post_failed = nodes["postcondition_failed"]
    post_failed.params.update(
        resume_default=False,
        handoff_postcondition={
            "kind": "observation_matched",
            "expected": True,
            "max_age_ms": 2000,
            "before_check_mode": "distinct_trigger",
            "negative_on_fresh_mismatch": True,
        },
    )
    project.edges.append(
        BlueprintV2Edge("e_pc_obs", "data", "postcondition", "result", "postcondition_failed", "post_observation")
    )

    # Add auxiliary watcher w_aux (priority 70, suspends stage cycle and resumes!)
    add_observer(project, "obs_aux", "b", watcher=True)
    add_observer(project, "aux_check", "b", watcher=False)
    project.nodes.extend([
        BlueprintV2Node(
            "gate_aux", "task.default_handoff", "辅助交接",
            params={"trigger_mode": "watcher", "auxiliary_suspend_stage_cycle": True},
        ),
        BlueprintV2Node("aux_down", "input.key_down", "辅助按下", params={"key": "f"}),
        BlueprintV2Node("aux_up", "input.key_up", "辅助抬起", params={"key": "f"}),
        BlueprintV2Node(
            "ret_aux", "task.default_return", "辅助返回",
            params={
                "resume_default": True,
                "handoff_postcondition": {"kind": "observation_matched", "expected": False, "max_age_ms": 2000},
            },
        ),
    ])
    project.edges.extend([
        BlueprintV2Edge("e_aux_disp", "data", "invoke", "inflight_task", "gate_aux", "default_dispatch"),
        BlueprintV2Edge("e_aux_skip", "exec", "gate_aux", "skipped", "done", "exec_in"),
        BlueprintV2Edge("e_aux_rel", "exec", "gate_aux", "released", "aux_down", "exec_in"),
        BlueprintV2Edge("e_aux_pol_d", "resource", "policy_ref", "supervised_desktop_io_policy", "aux_down", "supervised_desktop_io_policy"),
        BlueprintV2Edge("e_aux_out_d", "resource", "output_ref", "output_transport", "aux_down", "output_transport"),
        BlueprintV2Edge("e_aux_up_exec", "exec", "aux_down", "success", "aux_up", "exec_in"),
        BlueprintV2Edge("e_aux_pol_u", "resource", "policy_ref", "supervised_desktop_io_policy", "aux_up", "supervised_desktop_io_policy"),
        BlueprintV2Edge("e_aux_out_u", "resource", "output_ref", "output_transport", "aux_up", "output_transport"),
        BlueprintV2Edge("e_aux_chk_exec", "exec", "aux_up", "success", "aux_check", "exec_in"),
        BlueprintV2Edge("e_aux_chk_ok", "exec", "aux_check", "success", "ret_aux", "exec_in"),
        BlueprintV2Edge("e_aux_chk_no", "exec", "aux_check", "failure", "ret_aux", "exec_in"),
        BlueprintV2Edge("e_aux_h", "data", "gate_aux", "handoff", "ret_aux", "handoff"),
        BlueprintV2Edge("e_aux_obs", "data", "aux_check", "result", "ret_aux", "post_observation"),
        BlueprintV2Edge("e_aux_res", "exec", "ret_aux", "resume", "invoke", "exec_in"),
        BlueprintV2Edge("e_aux_fin", "exec", "ret_aux", "finished", "done", "exec_in"),
    ])
    from automation_studio.blueprint_v2 import BlueprintV2Watcher

    project.watchers.append(
        BlueprintV2Watcher(
            id="w_aux", name="辅助弹窗", watch_node="obs_aux", action="handoff",
            target_node="gate_aux", scope="inline", interval_ms=50,
            stable_hits=1, cooldown_ms=100, priority=70, rearm_on_disappear=True,
        )
    )
    project.settings["run_budget_mode"] = "continuous"
    save_blueprint_v2(project, path)

    service, ports = isolated_inputs(monkeypatch)
    # Scene script:
    # Phase 0: blank for 4 frames (lets continuous double_tap_hold run + reenter, records clean Before)
    # Phase 1: show aux color 'b' -> w_aux preempts, presses 'f', aux color disappears -> ret_aux VERIFIED & resumes SAME cycle!
    # Phase 2: blank 2 frames, then show goal color 'a' -> w_goal settles Stage Cycle VERIFIED!
    #          Child runs, post_check_goal looks for 'c' which NEVER appears -> post_check times out -> Handoff REJECTED!
    state = {"phase": 0, "frames": 0}

    def panel_colors(_frame):
        state["frames"] += 1
        if state["phase"] == 0:
            if state["frames"] >= 5:
                state["phase"] = 1
            return ()
        if state["phase"] == 1:
            return ("b",)
        if state["phase"] == 2:
            if state["frames"] >= 3:
                state["phase"] = 3
            return ()
        if state["phase"] == 3:
            return ("a",)
        return ()

    provider = PanelPixels(panel_colors)
    orig_down = ports.keyDown

    def on_down(key):
        orig_down(key)
        if key == "f" and state["phase"] == 1:
            state["phase"] = 2
            state["frames"] = 0

    ports.keyDown = on_down
    services = recording_services(service, provider)
    outcome = execute(owner, path, services, timeout_ms=8000)

    assert outcome.receipt.ok, outcome.receipt.error
    episodes = outcome.result.orchestrator_episode_results
    stage_eps = [e for e in episodes if e["episode_kind"] == "stage_cycle"]
    handoff_eps = [e for e in episodes if e["episode_kind"] == "handoff"]

    # Exactly ONE Stage Cycle (continuous reentries + aux suspend/resume did NOT split it!)
    assert len(stage_eps) == 1, f"expected 1 stage cycle, got {stage_eps}"
    assert stage_eps[0]["verdict"] == "VERIFIED"
    assert stage_eps[0]["suspended_handoff_count"] == 1
    assert stage_eps[0]["segment_dispatch_count"] >= 2
    assert stage_eps[0]["learnable_eligible"] is False
    assert stage_eps[0]["strategy_attribution_status"] == "UNBOUND_BUSINESS_RECEIPT_ONLY"

    # Two Handoff Episodes: w_aux VERIFIED, w_goal REJECTED (failed child NEVER polluted verified stage cycle!)
    by_watcher = {e["watcher_id"]: e for e in handoff_eps}
    assert by_watcher["w_aux"]["verdict"] == "VERIFIED"
    assert by_watcher["w_goal"]["verdict"] == "REJECTED"
    assert stage_eps[0]["verdict"] == "VERIFIED"  # Confirmed NOT retroactively revoked!

    # Top-level semantic_verification MUST NOT be polluted to VERIFIED by local episodes!
    assert outcome.receipt.semantic_verification["state"] == "UNVERIFIED"
    summary = outcome.receipt.episode_verification_summary
    assert summary["total_episodes"] == 3
    assert summary["verified_count"] == 2
    assert summary["rejected_count"] == 1
    assert summary["unknown_count"] == 0
    assert summary["learnable_eligible_count"] == 0
    assert summary["committed_count"] == 0

    # Verify reports surface episode_verification_summary cleanly
    report_dir = tmp_path / "reports"
    written = write_run_reports(
        outcome.result,
        output_dir=report_dir,
        project_path=str(path),
        canonical_outcome=outcome,
    )
    summary_json = json.loads(written[RUN_SUMMARY_JSON].read_text(encoding="utf-8"))
    assert summary_json["episode_verification_summary"]["verified_count"] == 2
    assert summary_json["episode_verification_summary"]["rejected_count"] == 1
    assert "Local episodes: total=3 verified=2 rejected=1 unknown=0" in written[RUN_SUMMARY_TXT].read_text(encoding="utf-8")
    evidence = json.loads(written[CANONICAL_RUN_EVIDENCE_JSON].read_text(encoding="utf-8"))
    battle = project_run_battle_report(evidence, evidence_path=written[CANONICAL_RUN_EVIDENCE_JSON])
    assert battle["episode_verification_summary"]["verified_count"] == 2


# ---------------------------------------------------------------------------
# 4. Scenario 1: DNF Event-Driven Orchestrator (Historical Compat + Explicit A-1)
# ---------------------------------------------------------------------------


def test_a1_08_dnf_event_driven_orchestrator_compat_and_explicit_attribution_with_user_stop(owner, tmp_path, monkeypatch):
    """Primary DNF scenario over the real DNF event-driven blueprint:
    Part A: Unmodified historical DNF blueprint -> compatible execution, all episodes conservatively UNKNOWN.
    Part B: Copy with explicit generic A-1 postcondition declarations ->
      - Merchant gold-insufficient 4-attempt exit -> UNKNOWN (ENVIRONMENT_RESOURCE_OR_PRECONDITION_UNMET), NOT REJECTED;
      - Retry challenge settles Stage Cycle VERIFIED independently of child retry handoff;
      - User Stop mid-cycle -> prior settled episodes preserved, in-flight cycle aborted as UNKNOWN.
    """
    fixture = pytest.importorskip("tests.test_event_driven_orchestrator_closure",
                                  reason="Requires private orchestrator assets")
    work_dir = tmp_path / "dnf_a1_work"
    shutil.copytree(fixture.DNF_ORCHESTRATOR_PATH.parent, work_dir)
    main_path = work_dir / fixture.DNF_ORCHESTRATOR_PATH.name

    for sub_path in (work_dir / "modules").glob("*.blueprint_v2.json"):
        sub = load_blueprint_v2(sub_path)
        for node in sub.nodes:
            if node.spec == "core.wait":
                node.params["seconds"] = 0.015
            elif node.spec in {"vision.wait_template_match", "vision.wait_multi_template_match"}:
                node.params["interval"] = 0.015
                node.params["timeout"] = 0.25
            elif node.spec == "input.click_target":
                node.params["duration"] = 0.0
        save_blueprint_v2(sub, sub_path)

    project = load_blueprint_v2(main_path)
    next(r for r in project.resources if r.id == "dnf_output_transport").value["backend_id"] = "bound_foreground_pyautogui"
    nodes = {n.id: n for n in project.nodes}
    nodes["module_abyss_run"].params.update(hold_ms=300, tap_hold_ms=15, tap_gap_ms=15)
    for w in project.watchers:
        w.interval_ms = 50
        w.cooldown_ms = 80
        w.stable_hits = 4 if w.id == "w_gray_stuck" else 1

    # Part A: Historical unmodified params (no explicit postcondition) -> MUST stay conservatively UNKNOWN
    save_blueprint_v2(project, main_path)
    service_a, ports_a = isolated_inputs(monkeypatch)
    st_a = {"frames": 0, "retry_done": False}

    def scene_a(_frame):
        st_a["frames"] += 1
        if st_a["frames"] <= 2:
            return ()
        return ("retry",) if not st_a["retry_done"] else ()

    prov_a = fixture.DnfSyntheticCanvasProvider(work_dir / "assets", scene_a)
    svc_a = recording_services(service_a, prov_a)
    svc_a.input_window_service.info = replace(
        svc_a.input_window_service.info, rect=RectInfo(0, 0, 1600, 800), client_rect=RectInfo(0, 0, 1600, 800)
    )
    ticket_a = execute(owner, main_path, svc_a, timeout_ms=8000, reserved=True)
    orig_down_a = ports_a.keyDown

    def on_down_a(key):
        orig_down_a(key)
        if key == "num1" and not st_a["retry_done"]:
            st_a["retry_done"] = True
            owner.command(ticket_a.run_id, "stop", reason="stop after 1 historical retry")

    ports_a.keyDown = on_down_a
    out_a = owner.execute(ticket_a, services=svc_a)
    assert out_a.receipt.run_state == "stopped"
    assert out_a.receipt.episode_verification_summary["verified_count"] == 0
    assert out_a.receipt.episode_verification_summary["rejected_count"] == 0
    assert out_a.receipt.episode_verification_summary["unknown_count"] >= 1

    # Part B: Configure explicit generic A-1 postconditions on the DNF copy
    nodes["gate_merchant"].params.update(auxiliary_suspend_stage_cycle=True)
    # Merchant purchase cap branch: mark merchant return as environment_precondition_unmet in this scenario
    # (when testing gold-insufficient 4-attempt exit) and retry gate with explicit stage_goal_predicate!
    nodes["return_merchant"].params.update(outcome_classification="environment_precondition_unmet")
    nodes["gate_retry"].params.update(
        stage_cycle_resolution="goal_reached",
        stage_goal_predicate={"kind": "observation_matched", "expected": True, "max_age_ms": 2000},
    )
    save_blueprint_v2(project, main_path)

    service_b, ports_b = isolated_inputs(monkeypatch)
    # 0: blank 3 frames (cruise Before) -> 1: merchant popup with unbuyable ticket (4 clicks -> ESC)
    # -> 2: blank 2 frames (resume SAME cruise cycle) -> 3: retry appears -> stage cycle VERIFIED!
    # -> 4: num1 pressed -> blank -> user Stop mid next cycle!
    st_b = {"phase": 0, "frames": 0, "esc_seen": False, "num1_seen": 0}

    def scene_b(_frame):
        st_b["frames"] += 1
        if st_b["phase"] == 0:
            if st_b["frames"] >= 3:
                st_b["phase"] = 1
            return ()
        if st_b["phase"] == 1:
            return ("merchant", "ticket_bird", "confirm")
        if st_b["phase"] == 2:
            if st_b["frames"] >= 3:
                st_b["phase"] = 3
            return ()
        if st_b["phase"] == 3:
            return ("retry",)
        return ()

    prov_b = fixture.DnfSyntheticCanvasProvider(work_dir / "assets", scene_b)
    svc_b = recording_services(service_b, prov_b)
    svc_b.input_window_service.info = replace(
        svc_b.input_window_service.info, rect=RectInfo(0, 0, 1600, 800), client_rect=RectInfo(0, 0, 1600, 800)
    )
    ticket_b = execute(owner, main_path, svc_b, timeout_ms=10000, reserved=True)
    orig_down_b = ports_b.keyDown

    def on_down_b(key):
        orig_down_b(key)
        if key in {"esc", "escape"} and st_b["phase"] == 1:
            st_b["esc_seen"] = True
            st_b["phase"] = 2
            st_b["frames"] = 0
        elif key == "num1" and st_b["phase"] == 3:
            st_b["num1_seen"] += 1
            st_b["phase"] = 4
            st_b["frames"] = 0
        elif st_b["phase"] == 4 and st_b["num1_seen"] >= 1 and key == "right":
            # Stop right after re-entering next abyss cruise!
            owner.command(ticket_b.run_id, "stop", reason="user stop mid-cycle 2")

    ports_b.keyDown = on_down_b
    out_b = owner.execute(ticket_b, services=svc_b)
    assert out_b.receipt.run_state == "stopped", out_b.receipt.error
    assert not ports_b.held
    assert st_b["esc_seen"] and st_b["num1_seen"] == 1

    eps = out_b.result.orchestrator_episode_results
    stage_verified = [e for e in eps if e["episode_kind"] == "stage_cycle" and e["verdict"] == "VERIFIED"]
    merchant_eps = [e for e in eps if e["episode_kind"] == "handoff" and e["watcher_id"] == "w_merchant_popup"]
    aborted_eps = [e for e in eps if e.get("aborted_inflight") is True]

    assert len(stage_verified) == 1
    assert stage_verified[0]["suspended_handoff_count"] == 1
    assert len(merchant_eps) == 1
    assert merchant_eps[0]["verdict"] == "UNKNOWN"
    assert merchant_eps[0]["reason"] == "ENVIRONMENT_RESOURCE_OR_PRECONDITION_UNMET"
    assert len(aborted_eps) >= 1 and all(e["verdict"] == "UNKNOWN" for e in aborted_eps)
    # Top-level receipt stays honest stopped / UNVERIFIED while local summary records the verified cycle!
    assert out_b.receipt.semantic_verification["state"] == "UNVERIFIED"
    assert out_b.receipt.episode_verification_summary["verified_count"] == 1
    assert out_b.receipt.episode_verification_summary["rejected_count"] == 0
    assert out_b.receipt.episode_verification_summary["aborted_inflight_count"] >= 1


# ---------------------------------------------------------------------------
# 5. Scenario 2: Generic Multi-Cycle Orchestrator + Mid-Run CAS Persistence & Perf
# ---------------------------------------------------------------------------


def test_a1_09_second_independent_scenario_mid_run_cas_persistence_stop_and_bounded_memory(tmp_path, monkeypatch):
    """Second independent generic scenario (zero DNF assets/logic):
    - Multi-cycle continuous desktop orchestrator with approved Strategy Memory checkpointing.
    - Commits 3 consecutive settled Stage Cycle episodes mid-run (rev 0 -> 1 -> 2 -> 3) via DurableStrategyRepository.
    - User stops mid-cycle 4: cycles 1..3 persist across fresh process reload; cycle 4 is aborted UNKNOWN and never committed.
    - Reports real measurable CAS latency (avg & p95 ms) and proves bounded memory retention.
    """
    bp_dir = tmp_path / "generic_a1_cas"
    path = watched_project(bp_dir)
    project = load_blueprint_v2(path)

    nodes = {n.id: n for n in project.nodes}
    nodes["module"].params.update(
        direction="右", hold_ms=120, action_mode="double_tap_hold", tap_hold_ms=15, tap_gap_ms=15
    )
    nodes["invoke"].params["default_execution_mode"] = "continuous"
    project.watchers[0].id = "w_cycle_done"
    project.watchers[0].interval_ms = 50
    project.watchers[0].stable_hits = 1
    project.watchers[0].cooldown_ms = 60
    project.watchers[0].rearm_on_disappear = True

    # Build a canonical decision stack / arbiter / strategy policy resource inside the generic blueprint
    # OR supply an approved active_intent literal? Wait: use canonical contextual_decision_profile_stack -> intent_arbiter!
    scope = "saved_blueprint:a1_generic_desktop_orchestrator:v1"
    set_rev = "generic-desktop-strategies:v1"
    project.meta["strategy_memory_scope_id"] = scope
    project.resources.extend([
        BlueprintV2Resource(
            id="behavior_a1",
            resource_type="behavior_profile",
            name="A1 Generic Strategy Profile",
            value={
                "schema_version": "behavior_profile_v0_1",
                "profile_id": "behavior:a1_generic",
                "display_name": "A1 Generic",
                "scope": {},
                "default_candidate_ttl_ms": 60_000,
                "candidate_rules": [
                    {
                        "rule_id": "strat_desktop_v1",
                        "conditions": [{"path": "facts.ready", "operator": "truthy"}],
                        "candidate": {
                            "intent_kind": "custom",
                            "semantic_kind": "navigation",
                            "priority": 30,
                            "utility": 50,
                            "dedupe_key": "a1:strat_desktop_v1",
                            "payload": {"mode": "v1"},
                            "strategy_decision_context": {
                                "schema": "strategy_decision_context_v0_1",
                                "memory_scope_id": scope,
                                "strategy_set_revision": set_rev,
                                "strategy_id": "strat_desktop_v1",
                                "approved_strategy_ids": ["strat_desktop_v1", "strat_desktop_v2"],
                                "scope_source": {"kind": "saved_blueprint", "source_id": "a1.generic", "revision": "1"},
                            },
                            "strategy_utility_policy": {
                                "policy_id": "strategy.utility.a1",
                                "max_abs_delta": 25,
                                "min_verified_episodes": 1,
                                "evidence_saturation_episodes": 1,
                                "state_bias": 0,
                            },
                        },
                    }
                ],
            },
        ),
        BlueprintV2Resource(
            id="stack_a1",
            resource_type="decision_profile_stack",
            name="A1 Decision Stack",
            value={
                "schema_version": "decision_profile_stack_v0_1",
                "stack_id": "decision_profile_stack:a1_generic",
                "display_name": "A1 Stack",
                "scope": {},
                "selection_mode": "most_specific_per_kind",
                "profile_bindings": [
                    {
                        "binding_id": "behavior:a1_generic",
                        "profile_kind": "behavior_profile",
                        "profile_resource_id": "behavior_a1",
                        "scope": {},
                        "priority": 10,
                        "enabled": True,
                    }
                ],
            },
        ),
    ])

    # Wire: start -> phase -> scene_src -> dec_stack -> arbiter -> goal -> module -> invoke -> gate -> child -> ret -> scene_src (re-selects under advanced snapshot!)
    project.nodes.extend([
        BlueprintV2Node("res_beh_a1", "resource.behavior_profile", "BehRes", params={"resource_id": "behavior_a1"}),
        BlueprintV2Node("res_stack_a1", "resource.decision_profile_stack", "StackRes", params={"resource_id": "stack_a1"}),
        BlueprintV2Node(
            "res_opt_policy", "resource.strategy_optimization_policy", "OptPolicy",
            params={
                "schema": "strategy_optimization_policy_v0_1",
                "policy_id": "strategy.utility.a1",
                "min_verified_episodes": 1,
                "minimum_stable_window_ms": 0,
                "max_history_per_signature": 64,
                "reliability_first": True,
                "reject_user_correction": True,
                "require_downstream_consumption": False,
                "require_binding_verified": False,
                "cas_commit_required": True,
                "bounded_promotion_demotion": True,
                "recent_window_size": 4,
                "promotion_min_recent_successes": 2,
                "promotion_recent_reliability_floor": 0.75,
                "demotion_consecutive_failures": 2,
                "rehabilitation_consecutive_successes": 2,
            },
        ),
        BlueprintV2Node("scene_src", "orchestrator.scene_state_source", "SceneSrc", params={}),
        BlueprintV2Node("dec_stack", "orchestrator.contextual_decision_profile_stack", "DecStack", params={}),
        BlueprintV2Node("arbiter", "orchestrator.intent_arbiter", "Arbiter", params={}),
        BlueprintV2Node("goal_lc", "orchestrator.active_goal_lifecycle", "GoalLC", params={}),
    ])

    # Entry starts at scene_src -> dec_stack -> arbiter -> goal_lc -> module -> invoke!
    project.entry_node = "scene_src"
    # Rewire goal's outgoing data edge (active_goal -> invoke.active_goal) to come from goal_lc.goal_record
    # so invoke dispatches the EXACT ActiveIntent selected by arbiter!
    project.nodes = [n for n in project.nodes if n.id != "goal"]
    project.edges = [
        e for e in project.edges
        if not (e.src_node == "goal" or e.dst_node == "goal")
    ]
    # On yield_default: enable stage_cycle_resolution="goal_reached" + stage_checkpoint_commit=True
    nodes["yield_default"].params.update(
        stage_cycle_resolution="goal_reached",
        stage_goal_predicate={"kind": "observation_matched", "expected": True, "max_age_ms": 2000},
        stage_checkpoint_commit=True,
    )
    # Keep return_default.resume -> invoke intact (compiler invariant); use resume_default=False + finished -> cycle_step -> scene_src
    # so each new cycle advances phase_identity and re-arbitrates under the NEW advanced Strategy Memory snapshot!
    nodes["return_default"].params.update(resume_default=False)
    project.nodes.append(
        BlueprintV2Node("cycle_step", "state.transition", "下一轮次", params={"to_state": "inline", "scope": "inline"})
    )
    for edge in project.edges:
        if edge.src_node == "return_default" and edge.src_port == "finished" and edge.kind == "exec":
            edge.dst_node = "cycle_step"

    project.edges.extend([
        BlueprintV2Edge("e_cyc_ss", "exec", "cycle_step", "success", "scene_src", "exec_in"),
        BlueprintV2Edge("e_ss_ds", "exec", "scene_src", "success", "dec_stack", "exec_in"),
        BlueprintV2Edge("e_ds_arb", "exec", "dec_stack", "success", "arbiter", "exec_in"),
        BlueprintV2Edge("e_arb_glc_sel", "exec", "arbiter", "selected", "goal_lc", "exec_in"),
        BlueprintV2Edge("e_arb_glc_keep", "exec", "arbiter", "kept_active", "goal_lc", "exec_in"),
        BlueprintV2Edge("e_glc_mod_act", "exec", "goal_lc", "activated", "module", "exec_in"),
        BlueprintV2Edge("e_glc_mod_keep", "exec", "goal_lc", "kept_active", "module", "exec_in"),
        BlueprintV2Edge("e_glc_mod_rep", "exec", "goal_lc", "replaced", "module", "exec_in"),
        BlueprintV2Edge("d_arb_glc_int", "data", "arbiter", "active_intent", "goal_lc", "active_intent"),
        BlueprintV2Edge("d_glc_inv_goal", "data", "goal_lc", "goal_record", "invoke", "active_goal"),
        BlueprintV2Edge("d_ss_ds", "data", "scene_src", "scene_state", "dec_stack", "scene_state"),
        BlueprintV2Edge("r_st_ds", "resource", "res_stack_a1", "decision_profile_stack", "dec_stack", "decision_profile_stack"),
        BlueprintV2Edge("d_ds_arb_c", "data", "dec_stack", "candidates", "arbiter", "candidates"),
        BlueprintV2Edge("d_ds_arb_f", "data", "dec_stack", "scene_fresh", "arbiter", "scene_fresh"),
        BlueprintV2Edge("d_ss_arb", "data", "scene_src", "scene_state", "arbiter", "scene_state"),
        BlueprintV2Edge("d_arb_gate_int", "data", "arbiter", "active_intent", "yield_default", "active_intent"),
        BlueprintV2Edge("r_pol_gate", "resource", "res_opt_policy", "strategy_optimization_policy", "yield_default", "optimization_policy"),
    ])
    project.settings["run_budget_mode"] = "continuous"
    save_blueprint_v2(project, path)

    repo_path = tmp_path / "strategy_memory" / "verified_strategy_memory_v1.json"
    app_service = CanonicalApplicationRunService(strategy_memory_repository=DurableStrategyRepository(repo_path))

    service, ports = isolated_inputs(monkeypatch)
    # 3 full cycles (blank -> 'a' -> child key 'q' -> 'ack' -> blank -> ...) then Stop during cycle 4!
    cy = {"cycle": 0, "phase": "blank", "blank_frames": 0, "ack_frames": 0, "stopped": False}

    def panel_colors(_frame):
        if cy["phase"] == "goal":
            return ("a",)
        if cy["phase"] == "ack":
            cy["ack_frames"] += 1
            if cy["ack_frames"] >= 2:
                cy["phase"] = "blank"
                cy["blank_frames"] = 0
            return ("ack",)
        cy["blank_frames"] += 1
        if cy["blank_frames"] >= 3 and cy["cycle"] < 3:
            cy["phase"] = "goal"
        return ()

    provider = PanelPixels(panel_colors)
    services = recording_services(service, provider)
    scene_counter = {"n": 0}

    def _scene_provider(node, plan, **kwargs):
        scene_counter["n"] += 1
        now_m = time.monotonic()
        obs_ms = int(now_m * 1000)
        return {
            "ok": True,
            "fresh": True,
            "scene_state": {
                "schema_version": "scene_state_v0_1",
                "frame_id": f"scene_{scene_counter['n']}",
                "fresh": True,
                "observed_at_ms": obs_ms,
                "expires_at_ms": obs_ms + 5000,
                "facts": {"ready": True},
                "perception": {
                    "frame_manifest": {
                        "frame_id": f"scene_{scene_counter['n']}",
                        "captured_at_monotonic": now_m,
                        "source_generation": 1,
                        "backend_generation": 1,
                        "device_generation": 1,
                        "window_generation": 1,
                    }
                },
            },
        }

    services = replace(services, scene_state_provider=_scene_provider)
    req = CanonicalApplicationRunRequest(
        project_path=path,
        execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
        operator_confirmed_real_input=True,
        emergency_stop_armed=True,
        human_takeover_priority=True,
        run_timeout_ms=10000,
        strategy_memory_commit_authorized=True,
    )
    ticket = app_service.reserve(req)
    orig_down = ports.keyDown

    def on_down(key):
        orig_down(key)
        # Child subblueprint presses 'q' on each cycle handoff
        if key == "q" and cy["phase"] == "goal":
            cy["cycle"] += 1
            cy["phase"] = "ack"
            cy["ack_frames"] = 0
        elif cy["cycle"] >= 3 and cy["phase"] == "blank" and not cy["stopped"] and key == "d":
            # Stop right after Cycle 4 begins!
            cy["stopped"] = True
            app_service.command(ticket.run_id, "stop", reason="user stop during cycle 4")

    ports.keyDown = on_down
    outcome = app_service.execute(ticket, services=services)

    assert outcome.receipt.run_state == "stopped", outcome.receipt.error
    assert not ports.held
    summary = outcome.receipt.episode_verification_summary
    assert summary["stage_cycle_count"] == 4  # 3 settled VERIFIED + 1 aborted inflight UNKNOWN
    assert summary["verified_count"] == 3
    assert summary["learnable_eligible_count"] == 3
    assert summary["committed_count"] == 3
    assert summary["commit_failed_count"] == 0
    assert summary["aborted_inflight_count"] == 1
    assert summary["cas_commit_count"] == 3
    assert summary["cas_duration_p95_ms"] >= 0.0
    # Top-level semantic_verification MUST stay UNVERIFIED when run was stopped!
    assert outcome.receipt.semantic_verification["state"] == "UNVERIFIED"

    # Fresh DurableStrategyRepository reload proves all 3 mid-run checkpoints survived Stop!
    reloaded = DurableStrategyRepository(repo_path).load()
    assert reloaded.ok and reloaded.found
    assert reloaded.state["revision"] == 3
    assert reloaded.state["episode_count"] == 3
    assert [e["strategy_id"] for e in reloaded.state["episodes"]] == ["strat_desktop_v1"] * 3
    assert reloaded.state["performance"][0]["verified_successes"] == 3
    assert reloaded.state["performance"][0]["optimization_state"] == "promoted"

    # Bounded history check: continuous run has explicit retention cap for orchestrator_episode_results
    assert "orchestrator_episode_results" in outcome.result.history_retention
    ret = outcome.result.history_retention["orchestrator_episode_results"]
    assert ret["total"] == summary["total_episodes"]
    assert ret["retained"] == summary["retained_count"]
    assert ret["omitted"] == summary["omitted_count"]
    assert outcome.result.run_budget["mode"] == "continuous"
    assert outcome.result.history_retention["controller_task_results"]["limit"] == 1024
    print(
        f"[A1_SCENARIO2_E2E] cycles=3+1stop cas_commits={summary['cas_commit_count']} "
        f"cas_avg_ms={summary['cas_duration_avg_ms']:.3f} cas_p95_ms={summary['cas_duration_p95_ms']:.3f} "
        f"disk_rev={reloaded.state['revision']}"
    )


def test_a1_10_bounded_memory_and_measurable_cas_latency_benchmark(tmp_path):
    """Verify bounded memory retention (retained <= limit while totals stay exact)
    and measure real DurableStrategyRepository mid-run CAS latency across 24 consecutive commits.
    """
    from automation_studio.strategy_decision_projection import StrategyUtilityProjectionService
    from automation_studio.strategy_memory import StrategyEpisodeCommitService, StrategySelectionService

    repo_path = tmp_path / "strategy_memory" / "verified_strategy_memory_v1.json"
    repo = DurableStrategyRepository(repo_path)
    store = VerifiedStrategyMemoryStore(durable_repository=repo)
    initial_snap = store.immutable_snapshot()
    selector = StrategySelectionService(store, run_snapshot=initial_snap)
    projector = StrategyUtilityProjectionService(initial_snap)

    def _on_advance(new_snap):
        selector.advance_snapshot(new_snap)
        projector.advance_snapshot(new_snap)

    committer = StrategyEpisodeCommitService(
        store,
        defer_until_run_terminal=True,
        run_snapshot=initial_snap,
        on_snapshot_advanced=_on_advance,
        commit_authorized=True,
        checkpoint_history_limit=8,
    )

    cas_durations_ms: list[float] = []
    total_cycles = 24
    base_t = 500.0
    for idx in range(1, total_cycles + 1):
        snap = selector._run_snapshot
        t = base_t + idx * 1.0
        ev_eval = evaluate_orchestrator_episode_verdict(
            run_id="run_bench",
            action_id=f"disp_{idx}",
            postcondition={"kind": "observation_matched", "expected": True, "max_age_ms": 1500},
            before_observation=_lineage_obs(f"bf_{idx}", t - 0.4, matched=False),
            after_observation=_lineage_obs(f"af_{idx}", t - 0.05, matched=True),
            action_started_monotonic=t - 0.3,
            action_completed_monotonic=t - 0.1,
            now_monotonic=t,
            issued_action_count=1,
            input_clean=True,
        )
        assert ev_eval["verdict"] == "VERIFIED"
        intent = _make_approved_intent(
            snapshot=snap,
            intent_id=f"intent:{idx}",
            candidate_id=f"cand:{idx}",
            arbitration_revision=f"arb:{idx}",
        )
        ep = {
            "episode_id": f"run_bench:stage_cycle:{idx}",
            "episode_kind": "stage_cycle",
            "dispatch_id": f"disp_{idx}",
            "dispatch_receipt_id": f"receipt:disp_{idx}",
            "goal_id": "goal:bench",
            "intent_id": f"intent:{idx}",
            "binding_id": "bind:bench",
            "executor_ref": "executor.timed_directional_action",
            "verdict": "VERIFIED",
            "reason": ev_eval["reason"],
            "input_clean": True,
            "issued_action_count": 1,
            "started_at_ms": idx * 1000,
            "finished_at_ms": idx * 1000 + 800,
            "causal_verification": ev_eval["causal_verification"],
        }
        ev = build_strategy_dispatch_evidence_for_orchestrator_episode(ep, active_intent=intent)
        res = committer.commit_orchestrator_episode_checkpoint(
            intent, ev, None,
            run_id="run_bench", node_id="yield_default", episode_kind="orchestrator_stage_cycle",
            orchestrator_episode_id=ep["episode_id"], verdict="VERIFIED", interrupted=False, duration_ms=800,
        )
        assert res.ok and res.commit_receipt["committed"] is True
        assert res.commit_receipt["committed_revision"] == idx
        cas_durations_ms.append(float(res.commit_receipt["cas_duration_ms"]))

    summary = committer.checkpoint_commit_summary()
    assert summary["committed_total"] == total_cycles
    assert summary["retained_receipts"] == 8
    assert summary["omitted_receipts"] == total_cycles - 8
    assert len(committer._checkpoint_causal_keys) == 8
    assert projector.snapshot_revision == total_cycles
    assert selector._run_snapshot["revision"] == total_cycles

    ordered = sorted(cas_durations_ms)
    avg_ms = sum(ordered) / len(ordered)
    p95_ms = ordered[min(len(ordered) - 1, max(0, int(round(0.95 * len(ordered) - 1))))]
    assert len(ordered) == total_cycles
    assert avg_ms >= 0.0 and p95_ms >= 0.0
    print(
        f"[A1_CAS_BENCH] commits={total_cycles} avg_ms={avg_ms:.3f} p95_ms={p95_ms:.3f} "
        f"max_ms={ordered[-1]:.3f} retained={summary['retained_receipts']} omitted={summary['omitted_receipts']}"
    )

    reloaded = DurableStrategyRepository(repo_path).load()
    assert reloaded.ok and reloaded.found
    assert reloaded.state["revision"] == total_cycles
    assert reloaded.state["episode_count"] == total_cycles


def test_a1_11_disarmed_rearm_carryover_frame_does_not_poison_next_stage_cycle_baseline(owner, tmp_path, monkeypatch):
    """Regression for live DNF run_4afa6a1811be:
    When a rearm_on_disappear=True watcher triggers at Round N end and enters Round N+1 while
    still disarmed (previous round's trigger banner fading out for 1-2 frames), those disarmed
    carryover matched=True frames MUST NOT freeze as Round N+1's Before baseline.
    Once the trigger disappears and re-arms the watcher, that non-matching frame becomes the
    armed Before baseline so Round N+1 settles VERIFIED.
    Conversely, if the watcher IS ALREADY ARMED at Round 1 start and the trigger is already
    present on frame 1, CAUSAL_EFFECT_ALREADY_TRUE_BEFORE_ACTION must still fail closed.
    """
    bp_dir = tmp_path / "carryover_rearm"
    path = watched_project(bp_dir)
    project = load_blueprint_v2(path)
    nodes = {n.id: n for n in project.nodes}
    nodes["module"].params.update(
        direction="右", hold_ms=120, action_mode="double_tap_hold", tap_hold_ms=15, tap_gap_ms=15
    )
    nodes["invoke"].params["default_execution_mode"] = "continuous"
    nodes["yield_default"].params.update(
        stage_cycle_resolution="goal_reached",
        stage_goal_predicate={"kind": "observation_matched", "expected": True, "max_age_ms": 2000},
    )
    w = project.watchers[0]
    w.id = "w_goal"
    w.interval_ms = 50
    w.stable_hits = 1
    w.cooldown_ms = 60
    w.rearm_on_disappear = True
    project.settings["run_budget_mode"] = "continuous"
    save_blueprint_v2(project, path)

    # Part A: Round 1 (blank -> 'a') -> Round 2 starts with 2 disarmed carryover 'a' frames -> blank (rearm) -> 'a' -> Stop!
    service_a, ports_a = isolated_inputs(monkeypatch)
    st_a = {"phase": "r1_blank", "frames": 0, "q_count": 0, "stopped": False}

    def panel_a(_frame):
        st_a["frames"] += 1
        ph = st_a["phase"]
        if ph == "r1_blank":
            if st_a["frames"] >= 3:
                st_a["phase"] = "r1_goal"
                st_a["frames"] = 0
            return ()
        if ph == "r1_goal":
            return ("a",)
        if ph == "r1_ack":
            # After child presses 'q', postcondition sees 'ack', AND 'a' lingers into Round 2 start!
            return ("a", "ack")
        if ph == "r2_carryover":
            # 2 disarmed carryover frames of lingering 'a' at start of Round 2, then disappears!
            if st_a["frames"] >= 2:
                st_a["phase"] = "r2_blank"
                st_a["frames"] = 0
            return ("a",)
        if ph == "r2_blank":
            if st_a["frames"] >= 3:
                st_a["phase"] = "r2_goal"
                st_a["frames"] = 0
            return ()
        if ph == "r2_goal":
            return ("a",)
        return ("ack",)

    svc_a = recording_services(service_a, PanelPixels(panel_a))
    ticket_a = execute(owner, path, svc_a, timeout_ms=8000, reserved=True)
    orig_down_a = ports_a.keyDown

    def on_down_a(key):
        orig_down_a(key)
        if key == "q":
            st_a["q_count"] += 1
            if st_a["q_count"] == 1:
                st_a["phase"] = "r1_ack"
                st_a["frames"] = 0
            elif st_a["q_count"] == 2 and not st_a["stopped"]:
                st_a["stopped"] = True
                owner.command(ticket_a.run_id, "stop", reason="stop after round 2 carryover verified")
        elif key == "d" and st_a["phase"] == "r1_ack":
            # Round 2 default action started -> enter lingering carryover phase
            st_a["phase"] = "r2_carryover"
            st_a["frames"] = 0

    ports_a.keyDown = on_down_a
    out_a = owner.execute(ticket_a, services=svc_a)
    assert out_a.receipt.run_state == "stopped", out_a.receipt.error
    sc_a = [e for e in out_a.result.orchestrator_episode_results if e["episode_kind"] == "stage_cycle"]
    assert len(sc_a) == 2, sc_a
    assert sc_a[0]["verdict"] == "VERIFIED", sc_a[0]
    assert sc_a[1]["verdict"] == "VERIFIED", sc_a[1]
    assert sc_a[1]["reason"] == "CAUSAL_EFFECT_TRANSITION_OBSERVED"

    # Part B: Watcher IS ARMED from frame 1 (stable_hits=2) while 'a' is already present -> MUST stay UNKNOWN (ALREADY_TRUE_BEFORE_ACTION)!
    w.stable_hits = 2
    save_blueprint_v2(project, path)
    service_b, ports_b = isolated_inputs(monkeypatch)
    st_b = {"stopped": False}
    svc_b = recording_services(service_b, PanelPixels(lambda _f: ("a",)))
    ticket_b = execute(owner, path, svc_b, timeout_ms=6000, reserved=True)
    orig_down_b = ports_b.keyDown

    def on_down_b(key):
        orig_down_b(key)
        if key == "q" and not st_b["stopped"]:
            st_b["stopped"] = True
            owner.command(ticket_b.run_id, "stop", reason="stop after armed already-true round")

    ports_b.keyDown = on_down_b
    out_b = owner.execute(ticket_b, services=svc_b)
    assert out_b.receipt.run_state == "stopped", out_b.receipt.error
    sc_b = [e for e in out_b.result.orchestrator_episode_results if e["episode_kind"] == "stage_cycle"]
    assert len(sc_b) == 1
    assert sc_b[0]["verdict"] == "UNKNOWN"
    assert sc_b[0]["reason"] == "CAUSAL_EFFECT_ALREADY_TRUE_BEFORE_ACTION"
