"""P-series regressions: P1 route cost, P2 continuity hysteresis, P3 decision_trace, P4 durability, P5 fog safety."""
from __future__ import annotations

import json
from pathlib import Path
import sqlite3
from typing import Any

import pytest

from automation_studio.blueprint_live_patch import BlueprintPatchProposalStore
from automation_studio.cognition_semantic_composition_activation import (
    CognitionSemanticCompositionActivation,
    DEFAULT_SA1_DELIBERATION_BUDGET,
    DEFAULT_SA1_SEARCH_BUDGET,
)
from automation_studio.cognitive_state import create_cognitive_state
from automation_studio.learned_capability_semantic_contract import CanonicalSceneStatePredicate
from automation_studio.resident_run_journal import ResidentRunJournalRepository, _RECLAIM_PAGES
from automation_studio.semantic_composition_planner import (
    BoundedSemanticCompositionPlanner,
    ROUTE_HYSTERESIS_MARGIN,
)
from tests.test_door_exam import installed, prepare_board, reuse
from tools.starport_exam import StarportBoard

__all__ = ["installed", "reuse"]


def _run_mode(reuse, board: StarportBoard, mode: int):
    board.reset(mode)
    reuse.released_keys.clear()
    reuse.native_calls.clear()
    assert reuse.session.start(reuse.request).accepted
    status = reuse.session.wait_terminal(timeout_s=20)
    records = reuse.episodes.query(session_id=status["session_id"])["records"]
    rows = [r for r in records if r["canonical_run"]["run_id"]]
    return status, rows


def test_p1_p2_p3_starport_exam5_no_superstitious_fuel_detour_and_persists_trace(tmp_path: Path, reuse):
    """Exact reproduction of the Windows Starport Exam 5 cross-session regression.

    After Exam 3 (battery drive fails, fuel drive succeeds) and Exam 4 (fuel drive fails,
    battery drive succeeds), Exam 5 starts with permit=True. After acquiring battery,
    Koyori must directly start drive with battery (4 steps total) instead of detouring
    to fetch fuel first, and every AP2 episode must persist a bounded decision_trace.
    """
    board = StarportBoard()
    # Deterministic wiring matching the Windows incident (1be41313):
    # g=battery(0), f=fuel(1), d=drive-by-battery(2), l=drive-by-fuel(2), h=permit(3), j=deliver(4), k=broadcast(5)
    board.skills = {
        "g": (0, ()),
        "f": (1, ()),
        "d": (2, (0,)),
        "l": (2, (1,)),
        "h": (3, ()),
        "j": (4, (2, 3)),
        "k": (5, ()),
    }
    board.wiring = {k: eff for k, (eff, _) in board.skills.items()}
    board, ids = prepare_board(tmp_path, reuse, board, "starport_p1")

    # Exam 3: d fails at {battery=T, fuel=F}, l succeeds at {battery=T, fuel=T}
    status3, rows3 = _run_mode(reuse, board, 2)
    assert board.grade(status3, rows3, ids), (board.transitions, status3)

    # Exam 4: l fails at {battery=F, fuel=T} -> spare battery arrives -> d succeeds at {battery=T, fuel=T}
    status4, rows4 = _run_mode(reuse, board, 3)
    assert board.grade(status4, rows4, ids), (board.transitions, status4)

    # Exam 5: permit=True initially; starting drive revokes permit.
    # Previously, after g (battery=T, fuel=F), SC3 switched to f (fuel) then switched back to d!
    status5, rows5 = _run_mode(reuse, board, 4)
    assert board.grade(status5, rows5, ids), (board.events, board.transitions, status5)
    assert board.events == ["g", "d", "h", "j"]

    # Exam 6: both drives fail — must test d directly after g (not fetch f before testing d)!
    status6, rows6 = _run_mode(reuse, board, 5)
    assert board.grade(status6, rows6, ids), (board.events, board.transitions, status6)
    assert board.events == ["g", "d", "f", "l"]

    # P3: verify compact decision_trace is persisted in AP2 for Exam 5 attempts
    traces = [r["proposal"].get("decision_trace") for r in rows5]
    assert all(isinstance(t, dict) and t.get("schema") == "sc3_decision_trace_v0_1" for t in traces)
    step1_trace = traces[1]  # decision right after g acquired battery
    assert step1_trace["selected_steps"] == 2  # [d, j]
    assert step1_trace["candidates_considered"] >= 2
    assert step1_trace["continuity_status"] in {"KEPT_COMMITTED_ROUTE", "KEPT_COMMITTED_ROUTE_HYSTERESIS"}
    rejected = [c for c in step1_trace["candidates"] if not c["selected"]]
    assert any(c["steps"] == 3 and c["expected_cost"] > step1_trace["selected_cost"] for c in rejected)


def test_p1_p2_hysteresis_keeps_committed_route_on_noise_and_switches_on_significant_gain(tmp_path: Path, reuse):
    """P1 balances steps vs reliability; P2 holds committed route within hysteresis margin and switches beyond it."""
    board = StarportBoard()
    board.skills = {
        "g": (0, ()),
        "f": (1, ()),
        "d": (2, (0,)),
        "l": (2, (1,)),
        "h": (3, ()),
        "j": (4, (2, 3)),
        "k": (5, ()),
    }
    board.wiring = {k: eff for k, (eff, _) in board.skills.items()}
    board, ids = prepare_board(tmp_path, reuse, board, "starport_p2")
    # Build exact entry_key lookup from semantic index public query API
    sem_index = reuse.activation._semantic_index
    by_cap: dict[str, str] = {}
    for p in board.paths:
        for m in sem_index.capabilities_providing(CanonicalSceneStatePredicate(p, "eq", True, require_fresh=True)):
            by_cap[m.entry.capability_id] = m.entry.entry_key
    ek_d, ek_l, ek_f, ek_j = by_cap[ids["d"]], by_cap[ids["l"]], by_cap[ids["f"]], by_cap[ids["j"]]
    product_context = reuse.host.begin_fresh_cognition_applicability_context()

    # Scene: use real fresh host scene identity + override UI flags cleanly
    base_scene = dict(reuse.host.observe_environment_fresh_once().scene_state)
    scene_both_ready = {
        **base_scene,
        "fresh": True,
        "ui": {
            "battery": {"active": True},
            "fuel": {"active": True},
            "drive": {"active": False},
            "permit": {"active": True},
            "delivered": {"active": False},
            "broadcast": {"active": False},
        },
    }
    goal_pred = CanonicalSceneStatePredicate("ui.delivered.active", "eq", True, require_fresh=True)
    context = {
        "learning_scope_id": product_context.learning_scope_id,
        "environment_contract_id": product_context.environment_contract_id,
        "composition_family": reuse.request["goals"][0]["composition_family"],
        "goal_intent": board.intent,
        "side_effect_policy": "SEND_INPUT",
    }

    def _plan(scores: dict[str, dict[str, Any]], preferred: tuple[str, ...] = (), scene=scene_both_ready):
        planner = BoundedSemanticCompositionPlanner(
            initial_state=create_cognitive_state(goal_ref="goal.p2"),
            deliberation_budget=DEFAULT_SA1_DELIBERATION_BUDGET,
            search_budget=DEFAULT_SA1_SEARCH_BUDGET,
            semantic_index=sem_index,
            scene_state=scene,
            planning_context=context,
            permitted_ids=tuple(ids.values()),
            experience_scores=scores,
            preferred_route_keys=preferred,
        )
        return planner.plan(goal_pred, stepwise=True)

    # Case 1 (P2 Hysteresis): committed=(d, j) rel_d=0.60 (cost 1.667+2=3.667) vs l rel_l=0.65 (cost 1.538+2=3.538).
    # Delta = 0.128 < ROUTE_HYSTERESIS_MARGIN (0.35) -> MUST KEEP committed (d, j)!
    res_keep = _plan(
        {ek_d: {"reliability_score": 0.60}, ek_l: {"reliability_score": 0.65}},
        preferred=(ek_d, ek_j),
    )
    assert res_keep.ok and res_keep.proposal is not None
    assert tuple(s.entry_key for s in res_keep.proposal.planned_route) == (ek_d, ek_j)
    assert res_keep.decision_trace["continuity_status"] == "KEPT_COMMITTED_ROUTE_HYSTERESIS"
    assert "ROUTE_CONTINUITY_HYSTERESIS_KEPT" in res_keep.diagnostics

    # Case 2 (P2 Switch on significant gain): rel_d=0.35 (cost 2.857+2=4.857) vs rel_l=0.90 (cost 1.111+2=3.111).
    # Delta = 1.746 > ROUTE_HYSTERESIS_MARGIN -> MUST SWITCH to (l, j)!
    res_switch = _plan(
        {ek_d: {"reliability_score": 0.35}, ek_l: {"reliability_score": 0.90}},
        preferred=(ek_d, ek_j),
    )
    assert res_switch.ok and res_switch.proposal is not None
    assert tuple(s.entry_key for s in res_switch.proposal.planned_route) == (ek_l, ek_j)
    assert res_switch.decision_trace["continuity_status"] == "SWITCHED_SIGNIFICANTLY_BETTER"
    assert "ROUTE_SWITCHED_BETTER_COST" in res_switch.diagnostics

    # Case 3 (P1 Chronically broken shortcut): only battery is ready (fuel=False).
    # [d, j] is 2 steps, [f, l, j] is 3 steps, BUT d is chronically broken (rel=0.15 -> cost 6.67+1.05=7.72)
    # while f & l are rock solid (rel=0.95 -> cost 3*1.05=3.16) -> MUST detour to [f, l, j]!
    scene_battery_only = {
        **base_scene,
        "fresh": True,
        "ui": {
            "battery": {"active": True},
            "fuel": {"active": False},
            "drive": {"active": False},
            "permit": {"active": True},
            "delivered": {"active": False},
            "broadcast": {"active": False},
        },
    }
    res_detour = _plan(
        {
            ek_d: {"reliability_score": 0.15},
            ek_f: {"reliability_score": 0.95},
            ek_l: {"reliability_score": 0.95},
            ek_j: {"reliability_score": 0.95},
        },
        scene=scene_battery_only,
    )
    assert res_detour.ok and res_detour.proposal is not None
    assert tuple(s.entry_key for s in res_detour.proposal.planned_route) == (ek_f, ek_l, ek_j)

    # Case 4 (SA2 revalidation determinism): envelope pins preferred_route_keys so revalidation matches!
    act = reuse.activation
    activated = act.activate(
        scene_state=scene_both_ready,
        product_context=product_context,
        goal_ref=product_context.goal_id,
        goal_predicate=goal_pred,
        goal_intent=board.intent,
        composition_family=context["composition_family"],
        side_effect_policy="SEND_INPUT",
        permitted_ids=tuple(ids.values()),
        experience_scores={ek_d: {"reliability_score": 0.60}, ek_l: {"reliability_score": 0.65}},
        preferred_route_keys=(ek_d, ek_j),
        stepwise=True,
    )
    assert activated.activated
    envelope = act.latest_proposal_envelope()
    assert envelope is not None and envelope.preferred_route_keys == (ek_d, ek_j)
    revalidated = act.plan_for_revalidation(
        envelope=envelope,
        scene_state=scene_both_ready,
        product_context=product_context,
    )
    assert revalidated.ok and revalidated.proposal is not None
    assert revalidated.proposal.steps == envelope.proposal.steps
    assert revalidated.proposal.planned_route == envelope.proposal.planned_route


def test_p4_patch_store_skips_resolved_files_and_run_journal_reclaims_proportionally(tmp_path: Path, monkeypatch):
    """P4 durability: list_pending skips resolved files; run journal drains large freelists proportionally."""
    store = BlueprintPatchProposalStore(tmp_path)
    store.directory.mkdir(parents=True, exist_ok=True)
    # Seed 12 resolved proposals + 1 pending proposal
    for idx in range(12):
        pid = f"{idx:032x}"
        (store.directory / f"{pid}.json").write_text(
            json.dumps({
                "proposal_id": pid,
                "status": "rejected" if idx % 2 else "applied",
                "blueprint_path": str(tmp_path / "b.blueprint_v2.json"),
                "created_at": f"2026-12-20T00:{idx:02d}:00+00:00",
                "template_assets": {"big.png": "A" * 1024},
            }, indent=2),
            encoding="utf-8",
        )
    pending_id = "f" * 32
    (store.directory / f"{pending_id}.json").write_text(
        json.dumps({
            "proposal_id": pending_id,
            "status": "pending",
            "blueprint_path": str(tmp_path / "b.blueprint_v2.json"),
            "created_at": "2026-12-20T01:00:00+00:00",
        }, indent=2),
        encoding="utf-8",
    )

    loaded_ids: list[str] = []
    orig_get = store.get_proposal

    def _spy_get(proposal_id):
        loaded_ids.append(proposal_id)
        return orig_get(proposal_id)

    monkeypatch.setattr(store, "get_proposal", _spy_get)
    pending = store.list_pending()
    assert [r["proposal_id"] for r in pending] == [pending_id]
    assert loaded_ids == [pending_id]  # 0 resolved files JSON-parsed!

    # Run journal proportional incremental vacuum when freelist >> _RECLAIM_PAGES
    db_path = tmp_path / "journal.sqlite3"
    con = sqlite3.connect(db_path)
    try:
        con.execute("PRAGMA auto_vacuum=INCREMENTAL")
        con.execute("CREATE TABLE blob_pad (id INTEGER PRIMARY KEY, body BLOB)")
        chunk = b"x" * 3500
        con.executemany("INSERT INTO blob_pad VALUES (?, ?)", [(i, chunk) for i in range(2200)])
        con.commit()
        con.execute("DELETE FROM blob_pad WHERE id > 10")
        con.commit()
        before_free = con.execute("PRAGMA freelist_count").fetchone()[0]
        assert before_free >= 1600
        ResidentRunJournalRepository._reclaim_pruned_pages(con)
        after_free = con.execute("PRAGMA freelist_count").fetchone()[0]
        reclaimed = before_free - after_free
        assert reclaimed > _RECLAIM_PAGES  # proportionally faster than old 256-page cap!
    finally:
        con.close()


@pytest.mark.parametrize(
    "terminal_state",
    ["HUMAN_TAKEOVER", "CANCELLED", "EMERGENCY_STOP", "FAILED", "OBSERVATION_UNCERTAIN"],
)
def test_p5_fog_live_exam_never_requests_stage2_after_non_completed_stage1(tmp_path: Path, monkeypatch, terminal_state):
    """P5 safety: fog exam Stage 1 interruption/takeover must fail closed and never trigger Stage 2."""
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication
    from tools.rl_base_live_exam import RLBaseLiveExamWindow

    app = QApplication.instance() or QApplication([])
    win = RLBaseLiveExamWindow(controller=object(), folder=tmp_path)  # type: ignore[arg-type]
    stage2_scheduled = []
    monkeypatch.setattr(QTimer, "singleShot", lambda ms, cb: stage2_scheduled.append((ms, cb)))
    monkeypatch.setattr(win, "run_fog_stage_2_belief", lambda: stage2_scheduled.append(("direct", None)))

    win.fog_stage = 1
    win.session = "practice.session.stage1"
    win.terminal = {"session_id": "practice.session.stage1", "state": terminal_state, "reason": f"REASON_{terminal_state}"}
    win.on_collected([])

    assert stage2_scheduled == []
    assert win.fog_stage == 0
    assert win.session == ""
    assert win.busy is False
    assert terminal_state in win.log.toPlainText()
    win.close()
    app.processEvents()


def test_p1_sc3_avoids_redundant_disk_syncs_per_dfs_fact_while_preserving_final_guard(tmp_path: Path, reuse):
    """SC3 must sync at entry + final guard only, not re-sync the entire capability library per DFS fact."""
    board = StarportBoard()
    board.skills = {
        "g": (0, ()),
        "f": (1, ()),
        "d": (2, (0,)),
        "l": (2, (1,)),
        "h": (3, ()),
        "j": (4, (2, 3)),
        "k": (5, ()),
    }
    board.wiring = {k: eff for k, (eff, _) in board.skills.items()}
    board, ids = prepare_board(tmp_path, reuse, board, "starport_sync")
    sem_index = reuse.activation._semantic_index
    product_context = reuse.host.begin_fresh_cognition_applicability_context()
    base_scene = dict(reuse.host.observe_environment_fresh_once().scene_state)
    scene = {
        **base_scene,
        "fresh": True,
        "ui": {p.split(".")[1]: {"active": False} for p in board.paths},
    }

    sync_snapshots: list[bool] = []
    provider_calls: list[tuple[str, bool]] = []

    class _CountingIndex:
        def snapshot(self, *, ensure_current=True):
            sync_snapshots.append(bool(ensure_current))
            return sem_index.snapshot(ensure_current=ensure_current)

        def capabilities_providing(self, predicate, *, expected_registry_revision="", ensure_current=True):
            provider_calls.append((predicate.scene_path, bool(ensure_current)))
            return sem_index.capabilities_providing(
                predicate,
                expected_registry_revision=expected_registry_revision,
                ensure_current=ensure_current,
            )

    planner = BoundedSemanticCompositionPlanner(
        initial_state=create_cognitive_state(goal_ref="goal.sync"),
        deliberation_budget=DEFAULT_SA1_DELIBERATION_BUDGET,
        search_budget=DEFAULT_SA1_SEARCH_BUDGET,
        semantic_index=_CountingIndex(),
        scene_state=scene,
        planning_context={
            "learning_scope_id": product_context.learning_scope_id,
            "environment_contract_id": product_context.environment_contract_id,
            "composition_family": reuse.request["goals"][0]["composition_family"],
            "goal_intent": board.intent,
            "side_effect_policy": "SEND_INPUT",
        },
        permitted_ids=tuple(ids.values()),
    )
    res = planner.plan(CanonicalSceneStatePredicate("ui.delivered.active", "eq", True, require_fresh=True), stepwise=True)
    assert res.ok and res.decision_trace["candidates_considered"] == 2
    assert sync_snapshots == [True, True]  # entry + _final_revision_guard ONLY
    assert all(ensure is False for _, ensure in provider_calls)
    # ui.permit.active is shared across both routes and must be queried from disk at most once
    assert [p for p, _ in provider_calls].count("ui.permit.active") == 1
