"""U-A isolated acceptance tests: ProjectTaskPlan -> B2 Agenda <-> AP1 -> Unique Runner -> Unified Truth & Projections."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from PySide6.QtWidgets import QApplication, QPushButton

from automation_studio.action_effect_verification import (
    canonical_effect_classification,
    terminal_receipt_truth,
)
from automation_studio.blueprint_live_patch import BlueprintPatchProposalStore
from automation_studio.companion_task_awareness import read_companion_task_context
from automation_studio.koyori_mcp_gateway import KoyoriMcpGateway
from automation_studio.learned_behavior_library import (
    LEARNED_BEHAVIOR_LIBRARY_ROOT_ENV,
    LearnedBehaviorLibraryRepository,
)
from automation_studio.learned_capability_registry import LearnedCapabilityRegistryRepository
from automation_studio.project_task_agenda import (
    ProjectTaskAgenda,
    _resolution_ref,
    read_active_project_task_summary,
)
from automation_studio.project_task_plan import ProjectTaskPlanService, TaskPlanError, _hash, new_task_plan
from automation_studio.ui_qt.widgets.task_agenda_panel import TaskAgendaPanel
from tests.ic5_fixtures import recording_observation_port
from tests.test_b1_project_task_plan import project, save, select
from tests.test_b2_persistent_task_continuity import history_asset, republish
from tests.test_i_goal_reuse import _permit
from tests.test_s4_3b_next_session_installed_skill_reuse import installed, reuse
from tests.test_v4_500_0_verified_gameplay_skill_binding import _services


class _FacilityWorld:
    """Isolated 3-stage world with faulty primary unlock and 2 distractors. No answers injected."""
    keys = "fghjkl"
    paths = (
        "ui.power.active",
        "ui.unlock.active",
        "ui.deliver.active",
        "ui.noise_a.active",
        "ui.noise_b.active",
    )
    intent = "operate_facility"
    spec = {
        "f": (0, None, "power", False),
        "g": (1, 0, "unlock_bad", True),
        "h": (1, 0, "unlock_good", False),
        "j": (2, 1, "deliver", False),
        "k": (3, None, "noise_a", False),
        "l": (4, None, "noise_b", False),
    }

    def __init__(self):
        self.reset(exam=False)

    def reset(self, *, exam: bool = True, block_deliver: bool = False):
        self.exam = exam
        self.block_deliver = block_deliver
        self.lit: set[int] = set()
        self.events: list[str] = []

    def teach(self, key: str):
        self.reset(exam=False)
        _, req, _, _ = self.spec[key]
        if req is not None:
            self.lit.add(req)

    def lesson(self, key: str):
        eff, req, _, _ = self.spec[key]
        out = {
            "expected_postcondition": {
                "scene_path": self.paths[eff],
                "operator": "eq",
                "expected": True,
                "require_fresh": True,
                "settle_seconds": 0.01,
            }
        }
        if req is not None:
            out["required_scene_preconditions"] = [
                {"scene_path": self.paths[req], "operator": "eq", "expected": True, "require_fresh": True}
            ]
        return out

    def release(self, key: str):
        self.events.append(key)
        eff, req, _, broken = self.spec[key]
        if req is not None and req not in self.lit:
            return
        if self.exam and broken:
            return
        if self.exam and self.block_deliver and eff == 2:
            return
        self.lit.add(eff)


def _observe_world(host, board: _FacilityWorld, released):
    original = host._environment_context.observe_fresh_once

    def observe():
        sample = original()
        for vk in released()[len(board.events):]:
            board.release(chr(vk).lower())
        sample.scene_state["ui"] = {
            path.split(".")[1]: {"active": i in board.lit}
            for i, path in enumerate(board.paths)
        }
        return sample

    recording_observation_port(host, observe)


def _admit_facility_skills(tmp_path, reuse, board: _FacilityWorld, *, extra_power_rev_key: str = ""):
    ids = {k: f"ua.{board.spec[k][2]}" for k in board.keys}
    for key in board.keys:
        service, ref, _, host, *_ = _services(tmp_path, key=key)
        board.teach(key)
        _observe_world(host, board, lambda k=key, h=host: [ord(k.upper())] if h._terminal is not None else [])
        res = service.verify(
            body_action_ref=ref,
            backend_id="targeted_win32_message",
            capability_id=ids[key],
            display_name=ids[key],
            goal_intent=board.intent,
            operator_confirmed_real_input=True,
            **board.lesson(key),
        )
        assert res["ok"], res
        c = res["candidate"]
        service.approve_and_admit(candidate_id=c["candidate_id"], expected_candidate_hash=c["candidate_hash"])
    first_entries = {e["capability_id"]: e for e in reuse.registry.synchronize()["entries"]}
    second_power_entry = None
    if extra_power_rev_key:
        # Admit a second distinct revision of the exact same capability_id ("ua.power") using another key.
        service, ref, _, host, *_ = _services(tmp_path, key=extra_power_rev_key)
        board.reset(exam=False)
        orig_alt = host._environment_context.observe_fresh_once
        def obs_alt():
            sample = orig_alt()
            if host._terminal is not None:
                board.lit.add(0)
            sample.scene_state["ui"] = {
                path.split(".")[1]: {"active": i in board.lit}
                for i, path in enumerate(board.paths)
            }
            return sample
        recording_observation_port(host, obs_alt)
        res = service.verify(
            body_action_ref=ref,
            backend_id="targeted_win32_message",
            capability_id=ids["f"],
            display_name=ids["f"] + " alt rev",
            goal_intent=board.intent,
            operator_confirmed_real_input=True,
            **board.lesson("f"),
        )
        assert res["ok"], res
        c = res["candidate"]
        service.approve_and_admit(candidate_id=c["candidate_id"], expected_candidate_hash=c["candidate_hash"])
        all_power = [e for e in reuse.registry.synchronize()["entries"] if e["capability_id"] == ids["f"]]
        second_power_entry = next(e for e in all_power if e["revision"] != first_entries[ids["f"]]["revision"])
    return ids, first_entries, second_power_entry


def _build_facility_plan(tmp_path, ids, entries, *, power_rev: str | None = None, deliver_rev: str | None = None):
    home, plan_service = project(tmp_path / "ua-project")
    p = new_task_plan(plan_service.manifest.manifest.project_id)
    ms_id = "item_" + uuid4().hex
    s1_id = "item_" + uuid4().hex
    s2_id = "item_" + uuid4().hex
    s3_id = "item_" + uuid4().hex
    p["goal"] = {"title": "设施三阶段自主交付", "description": "U-A 多依赖任务闭环", "completion": {"kind": "MANUAL_REVIEW"}}
    p["items"] = [
        {"item_id": ms_id, "kind": "MILESTONE", "parent_id": "", "title": "设施主线",
         "description": "", "dependencies": [], "completion": {"kind": "MANUAL_REVIEW"}},
        {"item_id": s1_id, "kind": "SUBTASK", "parent_id": ms_id, "title": "恢复供电",
         "description": "", "dependencies": [],
         "completion": {"kind": "ACTION_THEN_SCENE", "predicate": {"scene_path": "ui.power.active", "operator": "eq", "expected": True, "require_fresh": True, "scope": "scene"}},
         "skill_binding": {"capability_id": ids["f"], "revision": power_rev or entries[ids["f"]]["revision"]}},
        {"item_id": s2_id, "kind": "SUBTASK", "parent_id": ms_id, "title": "解锁通道",
         "description": "", "dependencies": [s1_id],
         "completion": {"kind": "ACTION_THEN_SCENE", "predicate": {"scene_path": "ui.unlock.active", "operator": "eq", "expected": True, "require_fresh": True, "scope": "scene"}}},
        {"item_id": s3_id, "kind": "SUBTASK", "parent_id": ms_id, "title": "完成交付",
         "description": "", "dependencies": [s2_id],
         "completion": {"kind": "ACTION_THEN_SCENE", "predicate": {"scene_path": "ui.deliver.active", "operator": "eq", "expected": True, "require_fresh": True, "scope": "scene"}},
         "skill_binding": {"capability_id": ids["j"], "revision": deliver_rev or entries[ids["j"]]["revision"]}},
    ]
    saved = save(plan_service, p)
    select(plan_service, saved)
    return home, plan_service, (s1_id, s2_id, s3_id)


def _permit_profile(reuse, *cap_ids, max_actions: int = 6):
    _permit(reuse, *cap_ids, max_actions=max_actions)
    return reuse.permission.get_profile(reuse.request["permission_profile_id"])


def _agenda_for(plan_service, reuse):
    return ProjectTaskAgenda(
        plan_service,
        application_service=reuse.host._application_service,
        practice_session_service=reuse.session,
        registry_repository=reuse.registry,
        host=reuse.host,
    )


def test_ua_autonomous_multi_dependency_progress_reroute_and_history_reopen(tmp_path, reuse):
    """Covers Req 1, 2, 5a, 6: autonomous multi-subtask execution, faulty-route failover, exact revision pin, history reopen."""
    board = _FacilityWorld()
    ids, entries, second_power = _admit_facility_skills(tmp_path, reuse, board, extra_power_rev_key="u")
    assert second_power is not None
    home, plan_service, (s1, s2, s3) = _build_facility_plan(tmp_path, ids, entries)
    agenda = _agenda_for(plan_service, reuse)

    # Raw manual Workbench arm_run STILL refuses skill-bound items (cannot bypass exact AP1 verification).
    with pytest.raises(TaskPlanError, match="B2_EXACT_SKILL_BINDING_REQUIRES_AP1_HANDOFF"):
        agenda.arm_run(s1)

    # Task review != real input authorization: disabled PP1 profile is rejected fail-closed.
    profile = _permit_profile(reuse, *ids.values(), max_actions=6)
    disabled_profile = replace(profile, enabled=False)
    with pytest.raises(TaskPlanError, match="B2_EXPLICIT_PRACTICE_PERMISSION_REQUIRED"):
        agenda.advance_with_practice(permission_profile=disabled_profile)
    assert not reuse.native_calls

    board.reset(exam=True)
    _observe_world(reuse.host, board, lambda: reuse.released_keys)
    result = agenda.advance_with_practice(permission_profile=profile)

    assert result["completed_items"] == [s1, s2, s3], result
    assert result["stopped_item"] == "" and result["stop_reason"] == ""
    assert all(agenda.agenda.items[sid].state == "COMPLETED" for sid in (s1, s2, s3))
    # Subtask 1 ran exact rev1 ("f"), NEVER substituted second_power ("u")!
    assert "f" in board.events and "u" not in board.events
    # Subtask 2 autonomously recovered from broken "g" to working "h", never touched distractors "k"/"l".
    assert "h" in board.events and "j" in board.events
    assert "k" not in board.events and "l" not in board.events
    # Every action used an independent Canonical Run ID with confirmed terminal input release.
    run_ids = [o.run_id for o in reuse.outcomes]
    assert len(run_ids) == len(set(run_ids)) and len(run_ids) >= 3
    assert all(
        o.receipt.unique_runner and o.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
        for o in reuse.outcomes
    )
    # Reopen brand-new ProjectTaskAgenda from disk: history re-validates external postcondition_verification & skill_binding!
    reopened = ProjectTaskAgenda(ProjectTaskPlanService(plan_service.manifest.manifest_path))
    assert all(reopened.agenda.items[sid].state == "COMPLETED" for sid in (s1, s2, s3))
    assert reopened.history_status == "RESTORED"
    assert reopened.snapshot()["execution_authorization_restored"] is False
    proj = reopened.task_status_projection(registry=reuse.registry)
    assert proj["all_subtasks_verified"] is True and proj["verified_count"] == 3 and proj["last_effect_state"] == "VERIFIED"

    # Tamper persisted history in 3 ways (stripped summary, mismatched after_scene, wrong bound revision) -> MUST fail closed.
    entry = history_asset(plan_service, agenda)
    hist_path = plan_service.manifest.project_root / entry.locator.relative_path
    original_hist = json.loads(hist_path.read_text(encoding="utf-8"))
    for tamper in ("strip_postcondition", "tamper_after_scene", "wrong_bound_revision"):
        mutated = deepcopy(original_hist)
        ev = mutated["records"][0]["evidence"]
        if tamper == "strip_postcondition":
            ev["postcondition_verification"] = {"baseline_admission": {}}
            ev["postcondition_verification_hash"] = _hash(ev["postcondition_verification"])
        elif tamper == "tamper_after_scene":
            ev["after_scene"]["ui"]["power"]["active"] = False
        elif tamper == "wrong_bound_revision":
            ev["bound_capability"]["revision"] = second_power["revision"]
            ev["bound_capability"]["entry_key"] = second_power["entry_key"]
        mutated["records"][0]["resolution_ref"] = _resolution_ref(ev)
        republish(plan_service, entry, mutated)
        bad_reopened = ProjectTaskAgenda(ProjectTaskPlanService(plan_service.manifest.manifest_path))
        assert bad_reopened.history_status == "UNAVAILABLE", tamper
        assert not bad_reopened.restored_items, tamper
        assert all(bad_reopened.agenda.items[sid].state != "COMPLETED" for sid in (s1, s2, s3))


def test_ua_effect_classification_unverified_rejected_cross_run_expired_and_summary_rejected(tmp_path, reuse):
    """Covers Req 2, 3, 4: 4-way classification, unverified/rejected never advance, cross-run/wrong-action/expired/summary rejected."""
    board = _FacilityWorld()
    ids, entries, _ = _admit_facility_skills(tmp_path, reuse, board)
    _, plan_service, (s1, s2, s3) = _build_facility_plan(tmp_path, ids, entries)
    agenda = _agenda_for(plan_service, reuse)
    profile = _permit_profile(reuse, *ids.values(), max_actions=6)

    # Run with deliver blocked so s1 & s2 succeed, while s3 executes cleanly (ok=True) yet effect is NOT_OBSERVED (REJECTED).
    board.reset(exam=True, block_deliver=True)
    _observe_world(reuse.host, board, lambda: reuse.released_keys)
    result = agenda.advance_with_practice(permission_profile=profile)

    assert result["completed_items"] == [s1, s2]
    assert result["stopped_item"] == s3
    assert agenda.agenda.items[s3].state != "COMPLETED"
    assert agenda.details[s3]["effect_classification"] == "REJECTED"

    # Verify 4-way canonical_effect_classification directly on real receipts.
    s1_sid = result["sessions"][0]["session_id"]
    s3_sid = result["sessions"][2]["session_id"]
    ep_s1 = [r for r in reuse.episodes.query(session_id=s1_sid, summary_only=False)["records"] if r["canonical_run"]["run_id"]][-1]
    ep_s3 = [r for r in reuse.episodes.query(session_id=s3_sid, summary_only=False)["records"] if r["canonical_run"]["run_id"]][-1]
    ep_s1_summary = [r for r in reuse.episodes.query(session_id=s1_sid, summary_only=True)["records"] if r["canonical_run"]["run_id"]][-1]

    rcpt_s1 = ep_s1["canonical_run"]["terminal_receipt"]
    post_s1 = ep_s1["postcondition"]["verification"]
    rcpt_s3 = ep_s3["canonical_run"]["terminal_receipt"]
    post_s3 = ep_s3["postcondition"]["verification"]

    assert canonical_effect_classification(rcpt_s1, postcondition_verification=post_s1) == "VERIFIED"
    assert canonical_effect_classification(rcpt_s3, postcondition_verification=post_s3) == "REJECTED"
    assert canonical_effect_classification(rcpt_s1) == "UNVERIFIED"
    assert canonical_effect_classification(rcpt_s3, postcondition_verification=post_s1) == "UNKNOWN"  # cross-run!
    assert terminal_receipt_truth(rcpt_s3, postcondition_verification=post_s1)["effect_state"] == "EFFECT_UNKNOWN"

    # Reject AP2 summary_only record as incomplete causal proof (never advances s3!).
    assert agenda.accept_practice_episode(s3, session_snapshot={"session_id": s1_sid}, episode=ep_s1_summary) is False
    assert agenda.details[s3]["reason"] == "B2_AP2_SUMMARY_OR_INCOMPLETE_CAUSAL_PROOF"
    assert agenda.agenda.items[s3].state != "COMPLETED"

    # Reject cross-run postcondition (attaching s1's CONFIRMED postcondition to s3's receipt).
    cross_ep = deepcopy(ep_s3)
    cross_ep["postcondition"]["verification"] = deepcopy(post_s1)
    cross_ep["postcondition"].pop("verification_hash", None)
    assert agenda.accept_practice_episode(s3, session_snapshot={"session_id": s3_sid}, episode=cross_ep) is False
    assert agenda.agenda.items[s3].state != "COMPLETED"

    # Reject wrong action_id and expired after_timing.
    bad_action = deepcopy(ep_s3)
    bad_action["postcondition"]["verification"] = deepcopy(post_s3)
    bad_action["postcondition"]["verification"]["causal_verification"]["action_id"] = "wrong-action-id"
    bad_action["postcondition"].pop("verification_hash", None)
    assert agenda.accept_practice_episode(s3, session_snapshot={"session_id": s3_sid}, episode=bad_action) is False

    expired_ep = deepcopy(ep_s3)
    expired_ep["postcondition"]["verification"] = deepcopy(post_s3)
    expired_ep["postcondition"]["verification"]["causal_verification"]["after_timing"]["is_current"] = False
    expired_ep["postcondition"].pop("verification_hash", None)
    assert agenda.accept_practice_episode(s3, session_snapshot={"session_id": s3_sid}, episode=expired_ep) is False
    assert agenda.agenda.items[s3].state != "COMPLETED"


@pytest.mark.parametrize("fault", ["wrong_revision", "tampered_blueprint", "tampered_closure"])
def test_ua_rejects_revision_mismatch_or_tampered_skill_dependency_before_input(tmp_path, reuse, fault):
    """Covers Req 5: exact revision mismatch or tampered blueprint/closure fails closed with zero input."""
    board = _FacilityWorld()
    ids, entries, _ = _admit_facility_skills(tmp_path, reuse, board)
    bad_rev = "999.0.0-nonexistent" if fault == "wrong_revision" else None
    _, plan_service, (s1, s2, _) = _build_facility_plan(tmp_path, ids, entries, power_rev=bad_rev)
    agenda = _agenda_for(plan_service, reuse)
    profile = _permit_profile(reuse, *ids.values(), max_actions=6)

    if fault == "tampered_blueprint":
        bp_path = reuse.registry.root / entries[ids["f"]]["blueprint_relative_path"]
        bp_path.write_text(bp_path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    elif fault == "tampered_closure":
        lib = LearnedBehaviorLibraryRepository(reuse.registry.root).load().state
        raw = next(e for e in lib["entries"] if e["capability_id"] == ids["f"])
        cl_rel = raw.get("dependency_closure_relative_path")
        if cl_rel:
            cl_path = reuse.registry.root / cl_rel
            cl_path.write_text(cl_path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        else:
            # Fallback if fixture entry had no closure file: tamper manifest bytes directly.
            man_path = reuse.registry.root / entries[ids["f"]]["manifest_relative_path"]
            man_path.write_text(man_path.read_text(encoding="utf-8") + "\n", encoding="utf-8")

    board.reset(exam=True)
    _observe_world(reuse.host, board, lambda: reuse.released_keys)
    result = agenda.advance_with_practice(permission_profile=profile)

    assert result["completed_items"] == []
    assert result["stopped_item"] == s1
    assert not reuse.native_calls
    assert agenda.agenda.items[s1].state != "COMPLETED"
    assert agenda.agenda.items[s2].state == "BLOCKED"
    if fault == "wrong_revision":
        assert "B2_SKILL_BINDING_REVISION_MISMATCH" in result["stop_reason"]


@pytest.mark.parametrize("case", ["takeover", "revoke", "window_drift", "release_unconfirmed"])
def test_ua_stops_truthfully_on_takeover_revoke_drift_or_release_failure(tmp_path, reuse, monkeypatch, case):
    """Covers Req 7: takeover, permission revocation, window drift, and unconfirmed release never advance agenda."""
    board = _FacilityWorld()
    ids, entries, _ = _admit_facility_skills(tmp_path, reuse, board)
    _, plan_service, (s1, s2, s3) = _build_facility_plan(tmp_path, ids, entries)
    agenda = _agenda_for(plan_service, reuse)
    profile = _permit_profile(reuse, *ids.values(), max_actions=6)
    board.reset(exam=True)
    _observe_world(reuse.host, board, lambda: reuse.released_keys)

    if case == "release_unconfirmed":
        # Execute s1 normally, then simulate unconfirmed terminal input release on revalidation.
        handoff = agenda.build_practice_handoff(s1, permission_profile=profile)
        assert reuse.session.start(handoff["request"]).accepted
        end = reuse.session.wait_terminal(timeout_s=15)
        ep = reuse.episodes.query(session_id=end["session_id"], summary_only=False)["records"][-1]
        orig_reval = reuse.host._application_service.revalidate_terminal_evidence
        def unconfirmed_reval(run_id, *, expected_receipt=None):
            rec = deepcopy(orig_reval(run_id, expected_receipt=expected_receipt))
            rec["terminal_cleanup_receipt"]["terminal_input_release_confirmed"] = False
            return rec
        monkeypatch.setattr(reuse.host._application_service, "revalidate_terminal_evidence", unconfirmed_reval)
        assert agenda.accept_practice_episode(s1, session_snapshot=end, episode=ep) is False
        assert agenda.agenda.items[s1].state != "COMPLETED"
        assert agenda.agenda.items[s2].state == "BLOCKED"
        assert agenda.details[s1]["body_clean"] is False
        return

    # Trigger fault right after subtask 1 completes (or on subtask 2 start).
    if case == "window_drift":
        orig_accept = agenda.accept_practice_episode
        def accept_then_drift(*args, **kwargs):
            ok = orig_accept(*args, **kwargs)
            drifted = deepcopy(reuse.host.reresolve_window_target())
            drifted["window_generation"] = int(drifted.get("window_generation", 1)) + 5
            monkeypatch.setattr(reuse.host, "reresolve_window_target", lambda **_k: deepcopy(drifted))
            monkeypatch.setattr(reuse.permission, "_window_target_reresolve", lambda **_k: deepcopy(drifted))
            return ok
        monkeypatch.setattr(agenda, "accept_practice_episode", accept_then_drift)
    else:
        orig_start = reuse.session.start
        calls = {"n": 0}
        def hooked_start(request, *, expected_target):
            calls["n"] += 1
            if calls["n"] == 2 and case == "revoke":
                reuse.permission.set_enabled(
                    profile.profile_id,
                    enabled=False,
                    expected_profile_revision=profile.profile_revision,
                )
            assert expected_target is not None
            res = orig_start(request, expected_target=expected_target)
            if calls["n"] == 2 and case == "takeover" and res.accepted:
                reuse.session.takeover(session_id=res.session["session_id"])
            return res
        monkeypatch.setattr(reuse.session, "start", hooked_start)
    result = agenda.advance_with_practice(permission_profile=profile)
    assert result["completed_items"] == [s1]
    assert result["stopped_item"] == s2
    assert agenda.agenda.items[s1].state == "COMPLETED"
    assert agenda.agenda.items[s2].state != "COMPLETED"
    assert agenda.agenda.items[s3].state == "BLOCKED"
    if case == "takeover":
        assert "TAKEOVER" in result["stop_reason"] or "TAKEN_OVER" in result["stop_reason"]
    elif case == "revoke":
        assert "PERMISSION" in result["stop_reason"]
    elif case == "window_drift":
        assert "WINDOW" in result["stop_reason"] or "TARGET" in result["stop_reason"] or "PERMISSION" in result["stop_reason"]


def test_ua_home_mcp_and_companion_projections_match_same_formal_facts(tmp_path, reuse, monkeypatch):
    """Covers Req 8: Home TaskAgendaPanel, MCP koyori_get_task_agenda_status, and Companion read_companion_task_context agree."""
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv(LEARNED_BEHAVIOR_LIBRARY_ROOT_ENV, str(reuse.registry.root))
    board = _FacilityWorld()
    ids, entries, _ = _admit_facility_skills(tmp_path, reuse, board)
    # Give s3 an intentionally mismatched revision so missing_capabilities is populated across all 3 surfaces!
    home, plan_service, (s1, s2, s3) = _build_facility_plan(tmp_path, ids, entries, deliver_rev="9.9.9-missing")
    agenda = _agenda_for(plan_service, reuse)
    profile = _permit_profile(reuse, *ids.values(), max_actions=6)

    board.reset(exam=True)
    _observe_world(reuse.host, board, lambda: reuse.released_keys)
    result = agenda.advance_with_practice(permission_profile=profile)
    assert result["completed_items"] == [s1, s2]
    assert result["stopped_item"] == s3

    # 1. Shared read-only summary
    direct = read_active_project_task_summary(home.state_dir, registry=reuse.registry)
    assert direct["available"] is True
    assert direct["verified_count"] == 2 and direct["total_subtasks"] == 3
    assert direct["current_item"]["item_id"] == s3
    assert direct["missing_capabilities"] and direct["missing_capabilities"][0]["capability_id"] == ids["j"]
    assert direct["missing_capabilities"][0]["reason"] == "SKILL_REVISION_MISMATCH"

    # 2. Home / Workbench TaskAgendaPanel (Qt offscreen)
    app = QApplication.instance() or QApplication([])
    panel = TaskAgendaPanel(controller=SimpleNamespace(state_dir=home.state_dir, observe_fresh_once=lambda: {"ok": False}))
    try:
        panel.findChild(QPushButton, "LoadTaskAgenda").click()
        ui_text = panel.text.toPlainText()
        assert "设施三阶段自主交付" in ui_text
        assert "已验证 2 / 3 项" in ui_text
        assert "完成交付" in ui_text
    finally:
        panel.close()

    # 3. MCP Gateway read-only tool
    gateway = KoyoriMcpGateway(tmp_path, resident_state_dir=home.state_dir)
    mcp_status = gateway.koyori_get_task_agenda_status()
    assert mcp_status["ok"] is True and mcp_status["real_input"] is False and mcp_status["available"] is True
    assert mcp_status["verified_count"] == 2 and mcp_status["total_subtasks"] == 3
    assert mcp_status["current_item"]["item_id"] == s3
    assert mcp_status["missing_capabilities"] == direct["missing_capabilities"]
    assert str(tmp_path) not in json.dumps(mcp_status, ensure_ascii=False)

    # 4. Companion read-only task awareness (zero disk writes, path-free)
    reg_before = reuse.registry.path.read_bytes() if reuse.registry.path.exists() else None
    companion_text = read_companion_task_context(
        SimpleNamespace(
            state_dir=home.state_dir,
            active_run_ids=lambda: (),
            completed_run_summaries=lambda: [],
        ),
        registry=reuse.registry,
        proposals=BlueprintPatchProposalStore(tmp_path / "proposals"),
    )
    assert "任务议程 设施三阶段自主交付" in companion_text
    assert "已验证 2/3" in companion_text
    assert "当前 完成交付" in companion_text
    assert "缺能力 ua.deliver@9.9.9-missing" in companion_text
    assert str(tmp_path) not in companion_text
    if reg_before is not None:
        assert reuse.registry.path.read_bytes() == reg_before
