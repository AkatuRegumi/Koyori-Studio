"""U-B isolated acceptance tests: interruption recovery, world reconciliation, and unknown side-effect safety."""
from __future__ import annotations

from copy import deepcopy
from types import SimpleNamespace
import json

import pytest
from PySide6.QtWidgets import QApplication, QPushButton

from automation_studio.blueprint_live_patch import BlueprintPatchProposalStore
from automation_studio.companion_task_awareness import read_companion_task_context
from automation_studio.koyori_mcp_gateway import KoyoriMcpGateway
from automation_studio.learned_behavior_library import LEARNED_BEHAVIOR_LIBRARY_ROOT_ENV
from automation_studio.project_task_agenda import (
    FACT_HISTORICAL_VERIFIED_RETAINED,
    FACT_UNCERTAIN_ACTION_MANUAL_CONFIRM,
    FACT_UNCERTAIN_ACTION_RECONCILED_APPLIED,
    FACT_UNCERTAIN_ACTION_RETRY_ALLOWED,
    FACT_WORLD_STATE_REGRESSED,
    ProjectTaskAgenda,
    read_active_project_task_summary,
)
from automation_studio.project_task_plan import ProjectTaskPlanService, new_task_plan
from automation_studio.ui_qt.widgets.task_agenda_panel import TaskAgendaPanel
from tests.ic5_fixtures import recording_observation_port
from tests.test_b1_project_task_plan import project, save, select
from tests.test_i_goal_reuse import _permit
from tests.test_s4_3b_next_session_installed_skill_reuse import installed, reuse
from tests.test_v4_500_0_verified_gameplay_skill_binding import _services


class _UbColonyMiniWorld:
    """Isolated deterministic world for U-B reconciliation and uncertain side-effect tests."""

    intent = "ub_colony_ops"

    def __init__(self):
        self.power = False
        self.mine = False
        self.depot = False
        self.starport = False
        self.delivered = False
        self.cargo_in_bay = True
        self.delivery_pending = False
        self.beacon = False
        self.delivery_count = 0
        self.build_counts = {"power": 0, "mine": 0, "depot": 0, "starport": 0, "deliver": 0, "beacon": 0}
        self.drop_delivery_effect_once = False
        self.blackout_remaining = 0
        self.events = []

    def reset(self, *, power=False, mine=False, depot=False, starport=False):
        self.power = power
        self.mine = mine
        self.depot = depot
        self.starport = starport
        self.delivered = False
        self.cargo_in_bay = True
        self.delivery_pending = False
        self.beacon = False
        self.delivery_count = 0
        self.build_counts = {"power": 0, "mine": 0, "depot": 0, "starport": 0, "deliver": 0, "beacon": 0}
        self.drop_delivery_effect_once = False
        self.blackout_remaining = 0
        self.events = []

    def scene_ui(self):
        return {
            "power": {"active": self.power},
            "mine": {"active": self.mine},
            "depot": {"active": self.depot},
            "starport": {"active": self.starport},
            "delivered": {"active": self.delivered},
            "cargo_in_bay": {"active": self.cargo_in_bay},
            "delivery_pending": {"active": self.delivery_pending},
            "beacon": {"active": self.beacon},
        }

    def press(self, key: str):
        k = str(key).lower()
        self.events.append(k)
        if k == "d":
            self.power = True
            self.build_counts["power"] += 1
        elif k == "f":
            if self.power:
                self.mine = True
                self.build_counts["mine"] += 1
        elif k == "g":
            if self.power and self.mine:
                self.depot = True
                self.build_counts["depot"] += 1
        elif k == "h":
            if self.power and self.mine and self.depot:
                self.starport = True
                self.build_counts["starport"] += 1
        elif k == "j":
            self.build_counts["deliver"] += 1
            if self.drop_delivery_effect_once:
                self.drop_delivery_effect_once = False
            elif self.starport:
                self.delivered = True
                self.cargo_in_bay = False
                self.delivery_count += 1
        elif k == "k":
            self.beacon = True
            self.build_counts["beacon"] += 1


def _obs_wire(host, world: _UbColonyMiniWorld, released_keys_fn, *, on_after_action=None):
    original = host._environment_context.observe_fresh_once
    cursor = [len(list(released_keys_fn()))]

    def observe():
        sample = original()
        keys = list(released_keys_fn())
        while cursor[0] < len(keys):
            vk = keys[cursor[0]]
            cursor[0] += 1
            k = chr(vk).lower() if isinstance(vk, int) else str(vk).lower()
            world.press(k)
            if callable(on_after_action):
                on_after_action(k, world)
        if world.blackout_remaining > 0:
            world.blackout_remaining -= 1
            sample.scene_state["fresh"] = False
            sample.scene_state["ui"] = {}
            return sample
        sample.scene_state["ui"] = world.scene_ui()
        return sample

    recording_observation_port(host, observe)
    return observe


def _admit_ub_skills(tmp_path, reuse, world: _UbColonyMiniWorld):
    specs = {
        "d": ("ub.build_power", "ui.power.active", [], "Build Power"),
        "f": ("ub.build_mine", "ui.mine.active", [("ui.power.active", True)], "Build Mine"),
        "g": ("ub.build_depot", "ui.depot.active", [("ui.power.active", True), ("ui.mine.active", True)], "Build Depot"),
        "h": (
            "ub.build_starport",
            "ui.starport.active",
            [("ui.power.active", True), ("ui.mine.active", True), ("ui.depot.active", True)],
            "Build Starport",
        ),
        "j": ("ub.deliver_supply", "ui.delivered.active", [("ui.starport.active", True)], "Deliver Supply"),
        "k": ("ub.ping_beacon", "ui.beacon.active", [], "Distractor Beacon"),
    }
    ids = {}
    for key, (cid, eff_path, pres, name) in specs.items():
        world.reset(
            power=any(p == "ui.power.active" for p, _ in pres),
            mine=any(p == "ui.mine.active" for p, _ in pres),
            depot=any(p == "ui.depot.active" for p, _ in pres),
            starport=any(p == "ui.starport.active" for p, _ in pres),
        )
        service, ref, _, host, *_ = _services(tmp_path, key=key)
        _obs_wire(host, world, lambda _k=key, _h=host: [ord(_k.upper())] if _h._terminal is not None else [])
        kw = {
            "expected_postcondition": {
                "scene_path": eff_path,
                "operator": "eq",
                "expected": True,
                "require_fresh": True,
                "settle_seconds": 0.01,
            }
        }
        if pres:
            kw["required_scene_preconditions"] = [
                {"scene_path": p, "operator": "eq", "expected": v, "require_fresh": True}
                for p, v in pres
            ]
        res = service.verify(
            body_action_ref=ref,
            backend_id="targeted_win32_message",
            capability_id=cid,
            display_name=name,
            goal_intent=world.intent,
            operator_confirmed_real_input=True,
            **kw,
        )
        assert res["ok"], res
        c = res["candidate"]
        service.approve_and_admit(candidate_id=c["candidate_id"], expected_candidate_hash=c["candidate_hash"])
        ids[key] = cid
    reuse.registry.synchronize(persist=True)
    return ids


def _permit_profile(reuse, *cap_ids, max_actions=16):
    _permit(reuse, *cap_ids, max_actions=max_actions)
    return reuse.permission.get_profile(reuse.request["permission_profile_id"])


def _build_colony_plan(tmp_path, *, delivery_policy=None):
    home, plan_service = project(tmp_path / "ub_colony_project")
    draft = new_task_plan(plan_service.manifest.manifest.project_id)
    draft["goal"]["title"] = "建设星港并完成补给交付"
    m_id = "item_" + "1" * 32
    s_power = "item_" + "a" * 32
    s_mine = "item_" + "b" * 32
    s_depot = "item_" + "c" * 32
    s_port = "item_" + "d" * 32
    s_deliver = "item_" + "e" * 32

    deliver_item = {
        "item_id": s_deliver,
        "kind": "SUBTASK",
        "parent_id": m_id,
        "title": "完成补给交付",
        "description": "不可逆补给交付",
        "dependencies": [s_port],
        "completion": {
            "kind": "ACTION_THEN_SCENE",
            "predicate": {"scene_path": "ui.delivered.active", "operator": "eq", "expected": True, "require_fresh": True, "scope": "scene"},
        },
    }
    if delivery_policy is not None:
        deliver_item["parameters"] = {"reconciliation_policy": delivery_policy}

    # ZERO skill_binding injected — Kojori must plan autonomously from approved library!
    draft["items"] = [
        {
            "item_id": m_id,
            "kind": "MILESTONE",
            "parent_id": "",
            "title": "星港建设与交付",
            "description": "",
            "dependencies": [],
            "completion": {"kind": "MANUAL_REVIEW"},
        },
        {
            "item_id": s_power,
            "kind": "SUBTASK",
            "parent_id": m_id,
            "title": "供电站在线",
            "description": "",
            "dependencies": [],
            "completion": {
                "kind": "SCENE_PREDICATE",
                "predicate": {"scene_path": "ui.power.active", "operator": "eq", "expected": True, "require_fresh": True, "scope": "scene"},
            },
        },
        {
            "item_id": s_mine,
            "kind": "SUBTASK",
            "parent_id": m_id,
            "title": "采矿场在线",
            "description": "",
            "dependencies": [s_power],
            "completion": {
                "kind": "SCENE_PREDICATE",
                "predicate": {"scene_path": "ui.mine.active", "operator": "eq", "expected": True, "require_fresh": True, "scope": "scene"},
            },
        },
        {
            "item_id": s_depot,
            "kind": "SUBTASK",
            "parent_id": m_id,
            "title": "仓库在线",
            "description": "",
            "dependencies": [s_power, s_mine],
            "completion": {
                "kind": "SCENE_PREDICATE",
                "predicate": {"scene_path": "ui.depot.active", "operator": "eq", "expected": True, "require_fresh": True, "scope": "scene"},
            },
        },
        {
            "item_id": s_port,
            "kind": "SUBTASK",
            "parent_id": m_id,
            "title": "星港在线",
            "description": "",
            "dependencies": [s_power, s_mine, s_depot],
            "completion": {
                "kind": "SCENE_PREDICATE",
                "predicate": {"scene_path": "ui.starport.active", "operator": "eq", "expected": True, "require_fresh": True, "scope": "scene"},
            },
        },
        deliver_item,
    ]
    saved = save(plan_service, draft)
    select(plan_service, saved)
    return home, plan_service, (s_power, s_mine, s_depot, s_port, s_deliver)


def _make_agenda(plan_service, reuse):
    return ProjectTaskAgenda(
        plan_service,
        application_service=reuse.host._application_service,
        practice_session_service=reuse.session,
        registry_repository=reuse.registry,
        host=reuse.host,
    )


def test_ub_unbound_goals_skip_already_online_and_reconcile_partial_damage_across_restart(tmp_path, reuse):
    """U-B Core: retain intact historical achievements, reopen ONLY damaged prerequisite, zero rework."""
    world = _UbColonyMiniWorld()
    ids = _admit_ub_skills(tmp_path, reuse, world)
    _, plan_service, (s_power, s_mine, s_depot, s_port, s_deliver) = _build_colony_plan(tmp_path)
    profile = _permit_profile(reuse, *ids.values(), max_actions=16)

    # Phase 1: Power already online in initial state -> 0 actions for power; build mine & depot!
    world.reset(power=True, mine=False, depot=False, starport=False)
    _obs_wire(reuse.host, world, lambda: reuse.released_keys)
    agenda1 = _make_agenda(plan_service, reuse)
    res1 = agenda1.advance_with_practice(permission_profile=profile, max_subtasks=3)
    assert res1["completed_items"] == [s_power, s_mine, s_depot]
    assert world.build_counts["power"] == 0  # already satisfied -> skipped via fresh observe!
    assert world.build_counts["mine"] == 1
    assert world.build_counts["depot"] == 1
    assert world.build_counts["beacon"] == 0  # distractor untouched!
    original_power_hist = deepcopy(agenda1.historical_achievements[s_power])

    # Phase 2: Simulate cross-restart reload AND partial raid damage destroying ONLY power!
    world.power = False
    assert world.mine is True and world.depot is True
    agenda2 = _make_agenda(plan_service, reuse)
    assert agenda2.restored_items == {s_power, s_mine, s_depot}

    res2 = agenda2.advance_with_practice(permission_profile=profile)
    assert res2["stop_reason"] == ""
    assert res2["reopened_items"] == [s_power]
    assert s_power in res2["completed_items"]
    assert s_port in res2["completed_items"]
    assert s_deliver in res2["completed_items"]
    # Intact facilities (mine, depot) retained with ZERO rework!
    assert world.build_counts["power"] == 1
    assert world.build_counts["mine"] == 1
    assert world.build_counts["depot"] == 1
    assert world.build_counts["starport"] == 1
    assert world.delivery_count == 1
    assert world.build_counts["beacon"] == 0
    # Immutable historical record for power preserved untouched!
    assert agenda2.historical_achievements[s_power] == original_power_hist
    assert agenda2.details[s_power]["repaired_in_session"] is True
    assert agenda2.task_status_projection()["all_subtasks_verified"] is True


def test_ub_uncertain_delivery_reconciled_already_applied_zero_duplicate_and_reloads_cleanly(tmp_path, reuse):
    """U-B Delivery Fog Case A: delivery succeeds, post-obs blacks out, reconcile confirms applied -> 0 duplicate press."""
    world = _UbColonyMiniWorld()
    ids = _admit_ub_skills(tmp_path, reuse, world)
    _, plan_service, (s_power, s_mine, s_depot, s_port, s_deliver) = _build_colony_plan(tmp_path)
    profile = _permit_profile(reuse, *ids.values(), max_actions=16)

    world.reset(power=True, mine=True, depot=True, starport=True)
    blacked_once = [False]

    def on_action(key, w):
        if key == "j" and not blacked_once[0]:
            blacked_once[0] = True
            # Black out ONLY AP1's post-action observation; reconciliation observation will see delivered=True!
            w.blackout_remaining = 1

    _obs_wire(reuse.host, world, lambda: reuse.released_keys, on_after_action=on_action)
    agenda = _make_agenda(plan_service, reuse)
    res = agenda.advance_with_practice(permission_profile=profile)

    assert res["stop_reason"] == ""
    assert res["manual_confirmation_required"] is False
    assert world.delivery_count == 1  # CRITICAL: NEVER double-delivered!
    assert world.build_counts["deliver"] == 1
    uncertain_recs = [r for r in res["reconciliations"] if r.get("kind") == "uncertain_action_reconciliation"]
    assert len(uncertain_recs) == 1
    assert uncertain_recs[0]["outcome"] == FACT_UNCERTAIN_ACTION_RECONCILED_APPLIED
    assert agenda.details[s_deliver]["evidence"]["verified_learning_eligible"] is False
    assert agenda.task_status_projection()["all_subtasks_verified"] is True

    # Reload across restart -> reconciled completion evidence passes strict history verification!
    reloaded = _make_agenda(plan_service, reuse)
    assert reloaded.history_status == "RESTORED"
    assert s_deliver in reloaded.restored_items


def test_ub_uncertain_delivery_stays_obscured_stops_for_human_and_projects_consistently(tmp_path, reuse, monkeypatch):
    """U-B Delivery Fog Case B: feedback stays obscured -> STOP + ask human, 0 duplicate press, all 3 surfaces agree."""
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv(LEARNED_BEHAVIOR_LIBRARY_ROOT_ENV, str(reuse.registry.root))
    world = _UbColonyMiniWorld()
    ids = _admit_ub_skills(tmp_path, reuse, world)
    home, plan_service, (s_power, s_mine, s_depot, s_port, s_deliver) = _build_colony_plan(tmp_path)
    profile = _permit_profile(reuse, *ids.values(), max_actions=16)

    world.reset(power=True, mine=True, depot=True, starport=True)

    def on_action(key, w):
        if key == "j":
            # Black out BOTH AP1 post-obs AND reconciliation observe!
            w.blackout_remaining = 10

    _obs_wire(reuse.host, world, lambda: reuse.released_keys, on_after_action=on_action)
    agenda = _make_agenda(plan_service, reuse)
    res = agenda.advance_with_practice(permission_profile=profile)

    assert res["stopped_item"] == s_deliver
    assert res["manual_confirmation_required"] is True
    assert "MANUAL_CONFIRM_REQUIRED" in res["stop_reason"]
    assert world.delivery_count == 1  # CRITICAL: NEVER double-delivered!
    assert world.build_counts["deliver"] == 1
    proj = res["projection"]
    assert proj["manual_confirmation_required"] is True
    assert proj["reconciliation_state"] == FACT_UNCERTAIN_ACTION_MANUAL_CONFIRM
    assert proj["all_subtasks_verified"] is False

    # Check live Workbench TaskAgendaPanel shows manual confirmation clearly
    app = QApplication.instance() or QApplication([])
    panel = TaskAgendaPanel(controller=SimpleNamespace(state_dir=home.state_dir, observe_fresh_once=lambda: {"ok": False}))
    try:
        panel.coordinator = agenda
        panel.refresh()
        assert "需人工确认" in panel.text.toPlainText()
    finally:
        panel.close()

    # Check MCP & Companion read-only summary agree on remaining unverified delivery
    gateway = KoyoriMcpGateway(tmp_path, resident_state_dir=home.state_dir)
    mcp = gateway.koyori_get_task_agenda_status()
    assert mcp["ok"] is True and mcp["verified_count"] == 4 and mcp["total_subtasks"] == 5
    assert mcp["current_item"]["item_id"] == s_deliver
    comp = read_companion_task_context(
        SimpleNamespace(state_dir=home.state_dir, active_run_ids=lambda: (), completed_run_summaries=lambda: []),
        registry=reuse.registry,
        proposals=BlueprintPatchProposalStore(tmp_path / "proposals"),
    )
    assert "已验证 4/5" in comp and "完成补给交付" in comp


def test_ub_at_most_once_holds_on_unapplied_unknown_while_explicit_retryable_retries_once(tmp_path, reuse):
    """U-B Delivery Fog Case C: AT_MOST_ONCE fails closed; explicit RETRY_IF_CONFIRMED_UNAPPLIED retries once if not in_progress."""
    # Sub-case 1: AT_MOST_ONCE (default) -> even if delivery didn't apply, uncertain post-obs holds for human!
    world1 = _UbColonyMiniWorld()
    ids1 = _admit_ub_skills(tmp_path, reuse, world1)
    base_observe = reuse.host._environment_context.observe_fresh_once
    _, plan1, (_, _, _, _, s_deliver1) = _build_colony_plan(tmp_path / "c1")
    profile1 = _permit_profile(reuse, *ids1.values(), max_actions=16)

    world1.reset(power=True, mine=True, depot=True, starport=True)
    world1.drop_delivery_effect_once = True

    def on_action1(key, w):
        if key == "j":
            w.blackout_remaining = 1  # post-obs obscured, reconcile sees delivered=False

    _obs_wire(reuse.host, world1, lambda: reuse.released_keys, on_after_action=on_action1)
    agenda1 = _make_agenda(plan1, reuse)
    res1 = agenda1.advance_with_practice(permission_profile=profile1)
    assert res1["stopped_item"] == s_deliver1
    assert res1["manual_confirmation_required"] is True
    assert res1["stop_reason"] == "B2_IRREVERSIBLE_UNKNOWN_SIDE_EFFECT_HOLD"
    assert world1.build_counts["deliver"] == 1

    # Sub-case 2: Explicit RETRY_IF_CONFIRMED_UNAPPLIED with negative_proof + in_progress guard
    policy = {
        "reversibility": "RETRY_IF_CONFIRMED_UNAPPLIED",
        "max_reconcile_retries": 1,
        "in_progress_scene_path": "ui.delivery_pending.active",
        "negative_proof_predicate": {
            "scene_path": "ui.cargo_in_bay.active",
            "operator": "eq",
            "expected": True,
            "require_fresh": True,
            "scope": "scene",
        },
    }
    world2 = _UbColonyMiniWorld()
    _, plan2, (_, _, _, _, s_deliver2) = _build_colony_plan(tmp_path / "c2", delivery_policy=policy)

    # 2a: When in_progress=True during reconciliation -> MUST HOLD, NOT retry!
    world2.reset(power=True, mine=True, depot=True, starport=True)
    world2.drop_delivery_effect_once = True

    def on_action2a(key, w):
        if key == "j":
            w.blackout_remaining = 1
            w.delivery_pending = True

    reuse.host._environment_context.observe_fresh_once = base_observe
    _obs_wire(reuse.host, world2, lambda: reuse.released_keys, on_after_action=on_action2a)
    agenda2a = _make_agenda(plan2, reuse)
    res2a = agenda2a.advance_with_practice(permission_profile=profile1)
    assert res2a["stopped_item"] == s_deliver2
    assert res2a["manual_confirmation_required"] is True
    assert res2a["stop_reason"] == "B2_UNCERTAIN_ACTION_STILL_IN_PROGRESS"
    assert world2.build_counts["deliver"] == 1

    # 2b: When in_progress=False AND cargo_in_bay=True AND delivered=False -> safely retries ONCE and succeeds!
    world2.reset(power=True, mine=True, depot=True, starport=True)
    world2.drop_delivery_effect_once = True
    blacked = [False]

    def on_action2b(key, w):
        if key == "j" and not blacked[0]:
            blacked[0] = True
            w.blackout_remaining = 1

    reuse.host._environment_context.observe_fresh_once = base_observe
    _obs_wire(reuse.host, world2, lambda: reuse.released_keys, on_after_action=on_action2b)
    _, plan2b, (_, _, _, _, s_deliver2b) = _build_colony_plan(tmp_path / "c2b", delivery_policy=policy)
    agenda2b = _make_agenda(plan2b, reuse)
    res2b = agenda2b.advance_with_practice(permission_profile=profile1)
    assert res2b["stop_reason"] == ""
    assert world2.build_counts["deliver"] == 2
    assert world2.delivery_count == 1
    retry_recs = [r for r in res2b["reconciliations"] if r.get("outcome") == FACT_UNCERTAIN_ACTION_RETRY_ALLOWED]
    assert len(retry_recs) == 1
    assert s_deliver2b in res2b["completed_items"]


def test_ub_reconcile_refuses_when_terminal_release_unconfirmed_or_takeover(tmp_path, reuse):
    """Safety boundary: unconfirmed release or human takeover NEVER reconciles or retries."""
    world = _UbColonyMiniWorld()
    ids = _admit_ub_skills(tmp_path, reuse, world)
    _, plan_service, (_, _, _, _, s_deliver) = _build_colony_plan(tmp_path)
    profile = _permit_profile(reuse, *ids.values(), max_actions=8)
    world.reset(power=True, mine=True, depot=True, starport=True)
    _obs_wire(reuse.host, world, lambda: reuse.released_keys)
    agenda = _make_agenda(plan_service, reuse)
    agenda.advance_with_practice(permission_profile=profile, max_subtasks=4)

    # Run delivery once to obtain a genuine canonical receipt
    res = agenda.advance_with_practice(permission_profile=profile)
    assert res["stop_reason"] == ""
    real_sid = res["sessions"][-1]["session_id"]
    real_ep = reuse.episodes.query(session_id=real_sid, summary_only=False)["records"][-1]

    # Build a fresh agenda at delivery step and test takeover + unconfirmed release rejections
    _, plan2, (_, _, _, _, s_del2) = _build_colony_plan(tmp_path / "t2")
    agenda2 = _make_agenda(plan2, reuse)
    rec_takeover = agenda2.reconcile_uncertain_action(
        s_del2, session_snapshot={"session_id": real_sid, "state": "TAKEN_OVER"}, episode=real_ep, host=reuse.host,
    )
    assert rec_takeover["outcome"] == FACT_UNCERTAIN_ACTION_MANUAL_CONFIRM
    assert rec_takeover["reason"] == "B2_RECONCILE_BLOCKED_BY_TAKEN_OVER"
    assert rec_takeover["retry_allowed"] is False

    bad_ep = deepcopy(real_ep)
    bad_ep["canonical_run"]["terminal_receipt"]["terminal_cleanup_receipt"]["terminal_input_release_confirmed"] = False
    rec_unclean = agenda2.reconcile_uncertain_action(
        s_del2, session_snapshot={"session_id": real_sid, "state": "OBSERVATION_UNCERTAIN"}, episode=bad_ep, host=reuse.host,
    )
    assert rec_unclean["outcome"] == FACT_UNCERTAIN_ACTION_MANUAL_CONFIRM
    assert rec_unclean["retry_allowed"] is False
