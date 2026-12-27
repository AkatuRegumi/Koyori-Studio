"""Safe Hierarchical RL-Base Closed-Loop Graduation Exam.

Proves all three RL-base pillars end-to-end without new fragment files or safety regressions:
1. State-conditioned Contextual Bandit policy learning (pi(a | s)) over AP2 + LF1 + SC3 + AP1 + Unique Runner.
2. Verifiable bounded Environment Reward + Done evaluation with anti-reward-hacking hygiene.
3. Low-friction Observation/Reward Blueprint authoring + Belief Scouting over Resident IPC & MCP Gateway.
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

from PIL import Image
import pytest

from automation_studio.action_effect_verification import evaluate_verifiable_environment_reward
from automation_studio.blueprint_runtime_product import compile_blueprint_product
from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.koyori_mcp_gateway import KoyoriMcpGateway
from automation_studio.nodes import default_registry
from automation_studio.practice_learning_feedback import (
    extract_scene_context_features,
    project_capability_experience_scores,
)
from automation_studio.resident_local_control import ResidentLocalControlServer
from tests.ic5_fixtures import recording_observation_port
from tests.test_fog_of_war_belief_scouting_exam import (
    _HEDGE_PREDICATE,
    _rts_hypotheses,
    _rts_scout_questions,
    prepared_rts_board,
)
from tests.test_i_goal_reuse import _permit
from tests.test_o_experience_guided_planning import (
    _clean_receipt,
    _postcondition_proof,
    _synthetic_ap2_episode,
)
from tests.test_s4_3b_next_session_installed_skill_reuse import installed, reuse
from tests.test_v4_500_0_verified_gameplay_skill_binding import _services

__all__ = ["installed", "prepared_rts_board", "reuse"]


class ContextualCombatBoard:
    """Two-regime combat world where global averages tie 50/50 and only pi(a | s) wins cleanly."""

    intent = "resolve_combat_encounter"

    def __init__(self) -> None:
        self.enemy_shielded = True
        self.resolved = False
        self.events: list[str] = []

    def reset(self, *, enemy_shielded: bool) -> None:
        self.enemy_shielded = bool(enemy_shielded)
        self.resolved = False
        self.events = []

    def release(self, key: str) -> None:
        self.events.append(key)
        if key == "a" and not self.enemy_shielded:
            self.resolved = True
        elif key == "b" and self.enemy_shielded:
            self.resolved = True

    def scene_patch(self) -> dict[str, Any]:
        return {
            "combat": {
                "enemy_shielded": self.enemy_shielded,
                "resolved": self.resolved,
            }
        }


def _observe_combat(host, board: ContextualCombatBoard, released) -> None:
    original = host._environment_context.observe_fresh_once

    def observe():
        sample = original()
        for vk in released()[len(board.events):]:
            board.release(chr(vk).lower())
        sample.scene_state["combat"] = board.scene_patch()["combat"]
        return sample

    recording_observation_port(host, observe)


def test_rl_base_contextual_bandit_learns_state_dependent_policy_end_to_end(tmp_path, reuse):
    """Session 1 & 2 give both skills 1 win + 1 loss globally (50/50 tie).
    Session 3 (shielded=True) & Session 4 (shielded=False) use context-conditioned
    AP2 history to pick the exact right skill on the first try (1 action, 0 failures each)."""
    board = ContextualCombatBoard()
    skills = [
        ("a", "combat.heavy_combo", False),
        ("b", "combat.shield_break", True),
    ]
    cap_ids: list[str] = []
    for key, cap_id, shielded_mode in skills:
        service, ref, _, host, *_ = _services(tmp_path, key=key)
        board.reset(enemy_shielded=shielded_mode)
        _observe_combat(host, board, lambda k=key, h=host: [ord(k.upper())] if h._terminal is not None else [])
        res = service.verify(
            body_action_ref=ref,
            backend_id="targeted_win32_message",
            capability_id=cap_id,
            display_name=cap_id,
            goal_intent=board.intent,
            operator_confirmed_real_input=True,
            expected_postcondition={
                "scene_path": "combat.resolved",
                "operator": "eq",
                "expected": True,
                "require_fresh": True,
                "settle_seconds": 0.2,
            },
            required_scene_preconditions=[],
        )
        assert res["ok"], res
        cand = res["candidate"]
        service.approve_and_admit(candidate_id=cand["candidate_id"], expected_candidate_hash=cand["candidate_hash"])
        cap_ids.append(cap_id)

    _permit(reuse, *cap_ids, max_actions=4)
    reuse.request["completion_policy"] = "stepwise_verified_goal"
    reuse.request["goals"][0].update(
        goal_intent=board.intent,
        capability_ids=cap_ids,
        goal_predicate={
            "kind": "scene_state_predicate",
            "scene_path": "combat.resolved",
            "operator": "eq",
            "expected": True,
            "require_fresh": True,
        },
    )
    _observe_combat(reuse.host, board, lambda: reuse.released_keys)

    # Session 1 (shielded=True): cold start tries 'a' (fail) -> recovers with 'b' (win)
    board.reset(enemy_shielded=True)
    reuse.released_keys.clear()
    assert reuse.session.start(reuse.request).accepted
    end1 = reuse.session.wait_terminal(timeout_s=15)
    assert end1["state"] == "COMPLETED" and end1["action_count"] == 2 and end1["failure_count"] == 1
    assert board.events == ["a", "b"]

    # Session 2 (shielded=False): after Session 1, 'b' had 1 win so tries 'b' (fail) -> recovers with 'a' (win)
    board.reset(enemy_shielded=False)
    reuse.released_keys.clear()
    assert reuse.session.start(reuse.request).accepted
    end2 = reuse.session.wait_terminal(timeout_s=15)
    assert end2["state"] == "COMPLETED" and end2["action_count"] == 2 and end2["failure_count"] == 1
    assert board.events == ["b", "a"]

    # Verify AP2 captured context_features on episodes
    all_records = reuse.episodes.query(limit=20)["records"]
    assert any(
        r["environment"].get("context_features", {}).get("combat.enemy_shielded") is True
        for r in all_records
    )
    assert any(
        r["environment"].get("context_features", {}).get("combat.enemy_shielded") is False
        for r in all_records
    )

    # Session 3 (shielded=True): contextual bandit picks 'b' immediately -> 1 action, 0 failures!
    board.reset(enemy_shielded=True)
    reuse.released_keys.clear()
    assert reuse.session.start(reuse.request).accepted
    end3 = reuse.session.wait_terminal(timeout_s=15)
    assert end3["state"] == "COMPLETED" and end3["action_count"] == 1 and end3["failure_count"] == 0, end3
    assert board.events == ["b"]

    # Session 4 (shielded=False): contextual bandit picks 'a' immediately -> 1 action, 0 failures!
    board.reset(enemy_shielded=False)
    reuse.released_keys.clear()
    assert reuse.session.start(reuse.request).accepted
    end4 = reuse.session.wait_terminal(timeout_s=15)
    assert end4["state"] == "COMPLETED" and end4["action_count"] == 1 and end4["failure_count"] == 0, end4
    assert board.events == ["a"]


def test_rl_base_ucb_exploration_boosts_undersampled_candidate():
    now = 1_700_000_000_000
    episodes = [
        _synthetic_ap2_episode(
            episode_key=f"a-{i}", entry_key="skill.a@r1", outcome_class="success",
            run_id=f"run-a-{i}", started_at_ms=now - 10_000 + i * 100, duration_ms=100,
            proof=_postcondition_proof(f"run-a-{i}", confirmed=True),
        )
        for i in range(6)
    ] + [
        _synthetic_ap2_episode(
            episode_key="a-fail", entry_key="skill.a@r1", outcome_class="failure",
            run_id="run-a-f", started_at_ms=now - 5_000, duration_ms=100,
            proof=_postcondition_proof("run-a-f", confirmed=False),
        ),
        _synthetic_ap2_episode(
            episode_key="b-1", entry_key="skill.b@r1", outcome_class="success",
            run_id="run-b-1", started_at_ms=now - 4_000, duration_ms=100,
            proof=_postcondition_proof("run-b-1", confirmed=True),
        ),
    ]
    # Without exploration bonus: skill.a (7/9=0.778) > skill.b (2/3=0.667)
    greedy = project_capability_experience_scores(practice_episodes=episodes, now_ms=now, exploration_bonus=0.0)
    assert greedy["scores"]["skill.a@r1"]["reliability_score"] > greedy["scores"]["skill.b@r1"]["reliability_score"]
    assert greedy["scores"]["skill.b@r1"]["ucb_bonus"] == 0.0

    # With UCB1 exploration bonus: undersampled skill.b receives larger bonus and overtakes skill.a
    explore = project_capability_experience_scores(practice_episodes=episodes, now_ms=now, exploration_bonus=0.35)
    assert explore["scores"]["skill.b@r1"]["ucb_bonus"] > explore["scores"]["skill.a@r1"]["ucb_bonus"]
    assert explore["scores"]["skill.b@r1"]["reliability_score"] > explore["scores"]["skill.a@r1"]["reliability_score"]


def test_rl_base_verifiable_environment_reward_and_anti_hacking_guards():
    terms = [
        {"scene_path": "combat.score", "direction": "increase", "weight": 0.5, "scale": 100.0},
        {"scene_path": "combat.boss_hp", "direction": "decrease", "weight": 0.3, "scale": 50.0},
        {"scene_path": "combat.victory", "equals": True, "require_transition": True, "weight": 0.4},
    ]
    done = [{"scene_path": "combat.victory", "operator": "eq", "expected": True}]
    before = {"fresh": True, "combat": {"score": 100, "boss_hp": 40, "victory": False}}
    after = {"fresh": True, "combat": {"score": 200, "boss_hp": 0, "victory": True}}
    clean = _clean_receipt("run-rw-1")

    ok_res = evaluate_verifiable_environment_reward(before, after, clean, reward_terms=terms, done_predicates=done)
    assert ok_res["verifiable"] is True
    assert ok_res["done"] is True
    assert ok_res["reward"] > 0.8 and ok_res["reward"] <= 1.0

    # Stale scene or unconfirmed release or interrupted run must refuse reward (zero reward hacking!)
    assert evaluate_verifiable_environment_reward({**before, "fresh": False}, after, clean, reward_terms=terms)["verifiable"] is False
    assert evaluate_verifiable_environment_reward(before, {**after, "fresh": False}, clean, reward_terms=terms)["verifiable"] is False
    assert evaluate_verifiable_environment_reward(before, after, _clean_receipt("r2", release_confirmed=False), reward_terms=terms)["verifiable"] is False
    assert evaluate_verifiable_environment_reward(before, after, _clean_receipt("r3", cleanup_complete=False), reward_terms=terms)["verifiable"] is False
    assert evaluate_verifiable_environment_reward(before, after, _clean_receipt("r4", cancel_requested=True), reward_terms=terms)["verifiable"] is False

    # Context feature extractor strips volatile perception/frame keys cleanly
    feats = extract_scene_context_features({
        "fresh": True,
        "observed_at_ms": 123456,
        "perception": {"frame_manifest": {"sequence": 9}},
        "combat": {"enemy_shielded": True, "hp_ratio": 0.6543},
    })
    assert feats == {"combat.enemy_shielded": True, "combat.hp_ratio": 0.65}


def test_rl_base_low_friction_env_authoring_via_mcp_gateway_compiles_cleanly(tmp_path: Path):
    workspace = tmp_path / "workspace"
    runs_dir = workspace / "runs"
    runs_dir.mkdir(parents=True)
    tpl_path = runs_dir / "boss_icon.png"
    Image.new("RGB", (24, 24), (210, 40, 40)).save(tpl_path)

    gateway = KoyoriMcpGateway(workspace, allowed_roots=[runs_dir])
    try:
        target_rel = "runs/red_alert_env.blueprint_v2.json"
        target_abs = workspace / target_rel
        resp = gateway.koyori_propose_observation_environment(
            target_blueprint_path=target_rel,
            window_title="Red Alert 2",
            name="RA2 Opening Env",
            signals=[
                {"id": "hp_bar", "kind": "rgb_ratio", "scene_path": "base.hp_ratio", "region": [10, 10, 120, 12], "target_rgb": [0, 220, 0]},
                {"id": "credits", "kind": "ocr_text", "scene_path": "base.credits", "region": [600, 10, 120, 28]},
                {"id": "boss_flag", "kind": "template_present", "scene_path": "intel.enemy_barracks", "template_path": str(tpl_path), "region": [200, 200, 180, 180]},
            ],
            reward_terms=[
                {"scene_path": "base.credits.value", "direction": "increase", "weight": 0.5, "scale": 1000.0},
                {"scene_path": "intel.enemy_barracks", "equals": True, "weight": 0.5},
            ],
            done_predicates=[
                {"scene_path": "base.hp_ratio", "operator": "lte", "expected": 0.0},
            ],
        )
        assert resp["ok"] is True
        assert resp["human_review_required"] is True
        assert resp["real_input"] is False
        assert resp["execution_authority"] is False
        assert resp["signal_count"] == 3
        assert resp["reward_term_count"] == 2
        assert resp["done_predicate_count"] == 1
        assert not target_abs.exists()  # Must not write to disk before human review!

        # Approve in Home proposal store -> writes valid Saved Blueprint v2 + template asset -> compiles!
        gateway.patch_store.mark_status(str(resp["proposal_id"]), "applied")
        assert target_abs.is_file()
        loaded = load_blueprint_v2(target_abs)
        assert loaded.settings["execution_scope"] == "WINDOW"
        assert loaded.settings["dry_run"] is True and loaded.settings["real_input"] is False
        assert len(loaded.meta["rl_environment_contract"]["reward_terms"]) == 2
        assert len(loaded.meta["rl_environment_contract"]["done_predicates"]) == 1
        compiled = compile_blueprint_product(loaded, source_path=target_abs, registry=default_registry())
        assert compiled.plan is not None
    finally:
        gateway.close()


def test_rl_base_belief_scouting_closed_loop_over_resident_ipc_and_mcp_gateway(
    tmp_path: Path, reuse, prepared_rts_board
):
    board, cap_ids = prepared_rts_board
    board.reset("barracks_rush")
    reuse.released_keys.clear()

    server = ResidentLocalControlServer(
        host=reuse.host,
        inbox=reuse.session._inbox,
        state_dir=tmp_path / "ipc_state",
        request_process_stop=lambda: None,
        started_at_ms=10_000,
        now_ms=lambda: 11_000,
        cognition_semantic_composition_activation=reuse.activation,
        cognition_semantic_composition_final_admission=reuse.session._final_admission,
        practice_episode_service=reuse.episodes,
    )
    gateway = KoyoriMcpGateway(tmp_path, allowed_roots=[tmp_path])
    gateway._resident_call = lambda op, payload: server._dispatch(op, payload)

    hyps_payload = [
        {
            "hypothesis_id": h.hypothesis_id,
            "proposition": h.proposition,
            "prior_probability": h.prior_probability,
            "expected_facts": dict(h.expected_facts),
            "time_window_ms": list(h.time_window_ms) if h.time_window_ms else None,
            "stale_decay": h.stale_decay,
            "recommended_goal_predicate": dict(h.recommended_goal_predicate) if h.recommended_goal_predicate else None,
        }
        for h in _rts_hypotheses()
    ]
    scouts_payload = [
        {
            "question_id": q.question_id,
            "question": q.question,
            "scene_paths": list(q.scene_paths),
            "scout_goal_predicate": dict(q.scout_goal_predicate),
            "cost": q.cost,
        }
        for q in _rts_scout_questions()
    ]

    try:
        # Step 1: MCP Brain evaluates belief under fog-of-war -> SCOUT + SC3 route preview!
        before_resp = gateway.koyori_evaluate_belief_scouting(
            hypotheses=hyps_payload,
            scout_questions=scouts_payload,
            elapsed_ms=25_000,
            hedge_goal_predicate=_HEDGE_PREDICATE,
            goal_intent=board.intent,
            composition_family=reuse.request["goals"][0]["composition_family"],
            side_effect_policy="SEND_INPUT",
            permitted_ids=cap_ids,
        )
        assert before_resp["ok"] is True
        assert before_resp["execution_authority"] is False and before_resp["real_input"] is False
        assert before_resp["recommended_action_kind"] == "SCOUT"
        assert before_resp["recommended_question_id"] == "scout.second_building"
        assert before_resp["inferred_facts"]["intel.enemy_power_plant"]["source_kind"] == "inferred"
        assert before_resp["recommended_plan_preview"]["activated"] is True
        assert before_resp["recommended_plan_preview"]["steps"][0]["capability_id"] == "ra.scout_second_building"

        # Step 2: Execute scout through real AP1 + Unique Runner
        reuse.request["goals"][0]["goal_predicate"] = dict(before_resp["recommended_goal_predicate"])
        assert reuse.session.start(reuse.request).accepted
        assert reuse.session.wait_terminal(timeout_s=15)["state"] == "COMPLETED"
        assert board.events == ["w"]

        # Step 3: MCP Brain re-evaluates belief after scout -> pruned to 1.0 + COMMIT_COUNTER route preview!
        after_resp = gateway.koyori_evaluate_belief_scouting(
            hypotheses=hyps_payload,
            scout_questions=scouts_payload,
            elapsed_ms=28_000,
            hedge_goal_predicate=_HEDGE_PREDICATE,
            goal_intent=board.intent,
            composition_family=reuse.request["goals"][0]["composition_family"],
            side_effect_policy="SEND_INPUT",
            permitted_ids=cap_ids,
        )
        assert after_resp["ok"] is True
        assert after_resp["leading_hypothesis_id"] == "opening.barracks_rush"
        assert after_resp["leading_confidence"] == 1.0
        assert len(after_resp["eliminated_ids"]) == 2
        assert after_resp["recommended_action_kind"] == "COMMIT_COUNTER"
        assert after_resp["recommended_plan_preview"]["steps"][0]["capability_id"] == "ra.build_anti_rush"
    finally:
        gateway.close()


def test_real_unified_perception_scene_state_extracts_ui_features_without_envelope_pollution():
    """Real UnifiedPerceptionEngine SceneStates have bulky telemetry envelopes before `ui`."""
    from automation_studio.practice_learning_feedback import (
        extract_scene_context_features,
        project_capability_experience_scores,
    )

    def _real_like_scene(shield_on: bool) -> dict:
        return {
            "schema_version": "unified_perception_scene_v0_2",
            "contract": "unified_perception_resolved_evidence_v0_1",
            "frame_id": "frame_000123",
            "observation_id": "obs_99999",
            "observed_at_ms": 1_770_000_123_000,
            "expires_at_ms": 1_770_000_124_000,
            "fresh": True,
            "coordinate_space": "window_client",
            "scene_id": "",
            "room_id": "",
            "phase_id": "",
            "ui_state": "",
            "scene_context": {},
            "evidence_ids": ["ev1", "ev2", "ev3"],
            "entities": [],
            "player": {"position": None, "evidence_ids": []},
            "navigation": {
                "target_id": "",
                "target_track_id": "",
                "target_continuity": "",
                "target_temporarily_lost": False,
                "target_position": None,
            },
            # 25+ bulky observer telemetry records that previously exhausted max_keys=32 before `ui`!
            "observations": {
                f"signal_{i}": {
                    "observer_id": f"signal_{i}",
                    "observer_type": "rgb_color_region",
                    "matched": False,
                    "score": 1.0,
                    "confidence": 1.0,
                }
                for i in range(12)
            },
            "perception": {
                "source_id": "dr_graduation_indicator_state",
                "profile_schema": "unified_perception_profile_v0_2",
                "observation_mode": "observer_scene",
            },
            "facts": {},
            "measurements": {},
            "ui": {
                "boss_shield": {"active": shield_on},
                "target_down": {"active": False},
                "scout_done": {"active": False},
                "intel_barracks": {"active": False},
                "intel_refinery": {"active": False},
                "counter_rush": {"active": False},
                "counter_eco": {"active": False},
            },
        }

    shielded_feats = extract_scene_context_features(_real_like_scene(True))
    unshielded_feats = extract_scene_context_features(_real_like_scene(False))
    assert shielded_feats["ui.boss_shield.active"] is True
    assert unshielded_feats["ui.boss_shield.active"] is False
    assert all(not k.startswith(("observations.", "perception.", "schema", "contract", "expires_at", "navigation.")) for k in shielded_feats)

    # Even in asymmetric Case A (f: 1 win shielded + 1 fail unshielded; g: 1 win unshielded, 0 trials shielded)
    # with 6 constant background UI flags, mismatch-sensitive weighting still selects f in shielded & g in unshielded!
    now_ms = 1_770_000_120_000

    def _ep(ep_id: str, cap: str, ok: bool, feats: dict) -> dict:
        run_id = f"run_{ep_id}"
        ep = _synthetic_ap2_episode(
            episode_key=ep_id,
            entry_key=f"{cap}@rev1",
            outcome_class="success" if ok else "failure",
            run_id=run_id,
            started_at_ms=now_ms - 10_000,
            duration_ms=100,
            proof=_postcondition_proof(run_id, confirmed=ok),
        )
        ep["goal_intent"] = "defeat_boss"
        ep["environment"]["context_features"] = dict(feats)
        return ep

    episodes = [
        _ep("e1", "cap.f", True, shielded_feats),
        _ep("e2", "cap.f", False, unshielded_feats),
        _ep("e3", "cap.g", True, unshielded_feats),
    ]
    shielded_scores = project_capability_experience_scores(
        practice_episodes=episodes,
        goal_intent="defeat_boss",
        current_context_features=shielded_feats,
        now_ms=now_ms,
    )["scores"]
    unshielded_scores = project_capability_experience_scores(
        practice_episodes=episodes,
        goal_intent="defeat_boss",
        current_context_features=unshielded_feats,
        now_ms=now_ms,
    )["scores"]
    assert shielded_scores["cap.f@rev1"]["reliability_score"] > shielded_scores["cap.g@rev1"]["reliability_score"]
    assert unshielded_scores["cap.g@rev1"]["reliability_score"] > unshielded_scores["cap.f@rev1"]["reliability_score"]


def test_real_presence_flag_fog_masking_and_live_exam_arena(tmp_path: Path):
    """Verify real visual presence_flag fog masking + tools/rl_base_live_exam.py end-to-end."""
    from PySide6.QtWidgets import QApplication
    from automation_studio.cognitive_state import (
        ScoutQuestionSpec,
        WorldHypothesisSpec,
        create_cognitive_state,
        update_belief_state,
    )
    from tools.goal_switch_exam import observation_asset
    from tools.rl_base_live_exam import (
        FOG_HYPOTHESES,
        FOG_SCOUT_QUESTIONS,
        RLArenaBoard,
        RLBaseLiveExamWindow,
        grade_combat_exam,
        grade_fog_exam,
    )

    hyps = [
        WorldHypothesisSpec(
            hypothesis_id=h["hypothesis_id"],
            proposition=h["proposition"],
            prior_probability=h["prior_probability"],
            expected_facts=h["expected_facts"],
            inferred_facts=h["inferred_facts"],
            recommended_goal_predicate=h["recommended_goal_predicate"],
        )
        for h in FOG_HYPOTHESES
    ]
    scouts = [
        ScoutQuestionSpec(
            question_id=q["question_id"],
            question=q["question"],
            scene_paths=tuple(q["scene_paths"]),
            scout_goal_predicate=q["scout_goal_predicate"],
            cost=q["cost"],
        )
        for q in FOG_SCOUT_QUESTIONS
    ]

    # Before scouting: real presence_flag observers emit False for scout_done, intel_barracks, intel_refinery!
    fogged_scene = {
        "fresh": True,
        "ui": {
            "scout_done": {"active": False},
            "intel_barracks": {"active": False},
            "intel_refinery": {"active": False},
        },
    }
    base = create_cognitive_state(goal_ref="goal.live_fog", now_ms=1_770_000_000_000)
    before = update_belief_state(base, scene_state=fogged_scene, hypotheses=hyps, scout_questions=scouts, now_ms=1_770_000_001_000)
    assert before.recommended_action_kind == "SCOUT"
    assert before.recommended_question_id == "scout_enemy_base"
    assert before.posteriors == {"barracks_rush": 0.5, "refinery_eco": 0.5}
    assert before.information_gains["scout_enemy_base"] == 1.0

    # After scouting reveals enemy barracks: scout_done=True, intel_barracks=True, intel_refinery=False
    revealed_scene = {
        "fresh": True,
        "ui": {
            "scout_done": {"active": True},
            "intel_barracks": {"active": True},
            "intel_refinery": {"active": False},
        },
    }
    after = update_belief_state(before.cognitive_state, scene_state=revealed_scene, hypotheses=hyps, scout_questions=scouts, now_ms=1_770_000_002_000)
    assert after.recommended_action_kind == "COMMIT_COUNTER"
    assert after.leading_hypothesis_id == "barracks_rush"
    assert after.eliminated_ids == ("refinery_eco",)
    assert after.recommended_goal_predicate["scene_path"] == "ui.counter_rush.active"

    # Exercise real-window arena board, observation asset, graders, and offscreen Qt UI construction.
    board = RLArenaBoard(shuffle=False)
    obs_path = observation_asset(tmp_path, board.paths, board.colors)
    assert obs_path.is_file()
    ids = {k: f"exam.rl.test.{k}" for k in board.keys}

    # Mode 2 (strict shielded first hit)
    board.reset_mode(2)
    board.release(board.shield_breaker_key)
    fake_ep = {
        "session_id": "s1",
        "environment": {"context_features": {"ui.boss_shield.active": True}},
        "proposal": {"capability_ids": [ids[board.shield_breaker_key]]},
        "postcondition": {"fresh_observation": True, "observed": True, "source_run_id": "r1"},
        "canonical_run": {
            "run_id": "r1",
            "terminal_receipt": {
                "run_id": "r1",
                "ok": True,
                "unique_runner": True,
                "identity_match": True,
                "terminal_cleanup_receipt": {"cleanup_complete": True, "terminal_input_release_confirmed": True},
            },
        },
    }
    combat_rep = grade_combat_exam(
        board, ids,
        {"session_id": "s1", "state": "COMPLETED", "reason": "PRACTICE_SESSION_FIRST_OBSERVED_SUCCESS", "action_count": 1},
        [fake_ep],
    )
    assert combat_rep["passed"] is True

    # Mode 4 (fog barracks_rush)
    board.reset_mode(4)
    board.release("h")
    board.release("j")
    scout_ep = {
        "session_id": "s_scout",
        "proposal": {"capability_ids": [ids["h"]]},
        "postcondition": {"fresh_observation": True, "observed": True, "source_run_id": "r_scout"},
        "canonical_run": {
            "run_id": "r_scout",
            "terminal_receipt": {
                "run_id": "r_scout", "ok": True, "unique_runner": True, "identity_match": True,
                "terminal_cleanup_receipt": {"cleanup_complete": True, "terminal_input_release_confirmed": True},
            },
        },
    }
    counter_ep = {
        "session_id": "s_counter",
        "proposal": {"capability_ids": [ids["j"]]},
        "postcondition": {"fresh_observation": True, "observed": True, "source_run_id": "r_counter"},
        "canonical_run": {
            "run_id": "r_counter",
            "terminal_receipt": {
                "run_id": "r_counter",
                "runner_run_id": "r_counter",
                "phase": "finished",
                "run_state": "completed",
                "ok": True,
                "runner_started": True,
                "standard_compiler": True,
                "unique_runner": True,
                "second_runner": False,
                "identity_match": True,
                "terminal_control": {"terminal": True, "cancel_requested": False, "stop_requested": False},
                "terminal_cleanup_receipt": {
                    "schema": "canonical_terminal_cleanup_receipt_v0_1",
                    "run_id": "r_counter",
                    "cleanup_complete": True,
                    "terminal_input_release_confirmed": True,
                },
            },
        },
    }
    fog_rep = grade_fog_exam(
        board,
        ids,
        {
            "posteriors": before.posteriors,
            "entropy_bits": before.entropy_bits,
            "recommended_action_kind": before.recommended_action_kind,
            "recommended_question_id": before.recommended_question_id,
            "information_gains": before.information_gains,
        },
        {"session_id": "s_scout", "state": "COMPLETED"},
        [scout_ep],
        {
            "posteriors": after.posteriors,
            "eliminated_ids": list(after.eliminated_ids),
            "leading_hypothesis_id": after.leading_hypothesis_id,
            "recommended_action_kind": after.recommended_action_kind,
        },
        {"session_id": "s_counter", "state": "COMPLETED"},
        [counter_ep],
    )
    assert fog_rep["passed"] is True
    assert fog_rep["verifiable_reward"]["reward"] == 1.0

    app = QApplication.instance() or QApplication([])
    win = RLBaseLiveExamWindow(controller=object(), folder=tmp_path)  # type: ignore[arg-type]
    assert len(win.lamps) == 7
    assert win.mode.count() == 6
    win.close()
    app.processEvents()
