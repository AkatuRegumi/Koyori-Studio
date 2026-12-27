"""Fog-of-War Belief State, Hypothesis Elimination, and Active Scouting Exam.

Inspired by RTS opening scouting (e.g. Red Alert: Power Plant opening -> unknown
Refinery vs Barracks -> send scout to eliminate wrong hypothesis -> commit counter).
Runs end-to-end over Koyori's real persistent LearnedCapabilityLibrary, Registry,
SemanticIndex, SA1, SC3, SA2, SC4, AP1, AP2, and unique Runner.
"""
from __future__ import annotations

from copy import deepcopy
from typing import Any

import pytest

from automation_studio.cognitive_state import (
    CognitiveStateError,
    CognitiveStateStore,
    ScoutQuestionSpec,
    WorldHypothesisSpec,
    create_cognitive_state,
    update_belief_state,
)
from automation_studio.learned_capability_semantic_contract import CanonicalSceneStatePredicate
from automation_studio.semantic_composition_planner import scene_state_satisfies_predicate
from tests.ic5_fixtures import recording_observation_port
from tests.test_i_goal_reuse import _permit
from tests.test_s4_3b_next_session_installed_skill_reuse import installed, reuse
from tests.test_v4_500_0_verified_gameplay_skill_binding import _services

__all__ = ["installed", "reuse"]


class FogOfWarMatchBoard:
    """Isolated RTS fog-of-war environment. Hidden opponent facts stay None until scouted."""

    intent = "rts_opening_response"

    def __init__(self, hidden_opening: str = "barracks_rush") -> None:
        self.hidden_opening = hidden_opening
        self.reset(hidden_opening)

    def reset(self, hidden_opening: str | None = None) -> None:
        if hidden_opening is not None:
            self.hidden_opening = hidden_opening
        self.events: list[str] = []
        self.power_scouted = False
        self.second_building_scouted = False
        self.anti_rush_built = False
        self.eco_expand_built = False
        self.hedge_radar_built = False

        if self.hidden_opening == "barracks_rush":
            self._truth = {"enemy_power_plant": True, "enemy_barracks": True, "enemy_refinery": False}
        elif self.hidden_opening == "refinery_eco":
            self._truth = {"enemy_power_plant": True, "enemy_barracks": False, "enemy_refinery": True}
        elif self.hidden_opening == "unexpected_all_in":
            self._truth = {"enemy_power_plant": False, "enemy_barracks": False, "enemy_refinery": False}
        else:
            raise ValueError(f"Unknown opening: {self.hidden_opening}")

    def release(self, key: str) -> None:
        self.events.append(key)
        if key == "q":
            self.power_scouted = True
        elif key == "w":
            self.power_scouted = True
            self.second_building_scouted = True
        elif key == "e":
            self.anti_rush_built = True
        elif key == "r":
            self.eco_expand_built = True
        elif key == "t":
            self.hedge_radar_built = True

    def scene_patch(self) -> dict[str, Any]:
        return {
            "intel": {
                "power_scouted": self.power_scouted,
                "second_building_scouted": self.second_building_scouted,
                "enemy_power_plant": self._truth["enemy_power_plant"] if self.power_scouted else None,
                "enemy_barracks": self._truth["enemy_barracks"] if self.second_building_scouted else None,
                "enemy_refinery": self._truth["enemy_refinery"] if self.second_building_scouted else None,
            },
            "base": {
                "anti_rush": {"active": self.anti_rush_built},
                "eco_expand": {"active": self.eco_expand_built},
                "hedge_radar": {"active": self.hedge_radar_built},
            },
        }

    @property
    def won(self) -> bool:
        if self.hidden_opening == "barracks_rush":
            return self.anti_rush_built and not self.eco_expand_built
        if self.hidden_opening == "refinery_eco":
            return self.eco_expand_built and not self.anti_rush_built
        return False


def _rts_hypotheses() -> tuple[WorldHypothesisSpec, ...]:
    return (
        WorldHypothesisSpec(
            hypothesis_id="opening.refinery_eco",
            proposition="enemy_opened_power_then_refinery",
            prior_probability=0.50,
            expected_facts={
                "intel.enemy_power_plant": True,
                "intel.enemy_refinery": True,
                "intel.enemy_barracks": False,
            },
            recommended_goal_predicate={
                "kind": "scene_state_predicate",
                "scene_path": "base.eco_expand.active",
                "operator": "eq",
                "expected": True,
                "require_fresh": True,
            },
        ),
        WorldHypothesisSpec(
            hypothesis_id="opening.barracks_rush",
            proposition="enemy_opened_power_then_barracks",
            prior_probability=0.45,
            expected_facts={
                "intel.enemy_power_plant": True,
                "intel.enemy_refinery": False,
                "intel.enemy_barracks": True,
            },
            recommended_goal_predicate={
                "kind": "scene_state_predicate",
                "scene_path": "base.anti_rush.active",
                "operator": "eq",
                "expected": True,
                "require_fresh": True,
            },
        ),
        WorldHypothesisSpec(
            hypothesis_id="opening.early_cheese",
            proposition="enemy_skipped_power_for_instant_cheese",
            prior_probability=0.05,
            expected_facts={
                "intel.enemy_power_plant": False,
                "intel.enemy_refinery": False,
                "intel.enemy_barracks": True,
            },
            time_window_ms=(0, 20_000),
            stale_decay=0.25,
            recommended_goal_predicate={
                "kind": "scene_state_predicate",
                "scene_path": "base.anti_rush.active",
                "operator": "eq",
                "expected": True,
                "require_fresh": True,
            },
        ),
    )


def _rts_scout_questions() -> tuple[ScoutQuestionSpec, ...]:
    return (
        ScoutQuestionSpec(
            question_id="scout.power_plant",
            question="Check whether opponent opened Power Plant",
            scene_paths=("intel.enemy_power_plant",),
            scout_goal_predicate={
                "kind": "scene_state_predicate",
                "scene_path": "intel.power_scouted",
                "operator": "eq",
                "expected": True,
                "require_fresh": True,
            },
            cost=1.0,
        ),
        ScoutQuestionSpec(
            question_id="scout.second_building",
            question="Scout enemy base to distinguish Refinery vs Barracks",
            scene_paths=("intel.enemy_power_plant", "intel.enemy_barracks", "intel.enemy_refinery"),
            scout_goal_predicate={
                "kind": "scene_state_predicate",
                "scene_path": "intel.second_building_scouted",
                "operator": "eq",
                "expected": True,
                "require_fresh": True,
            },
            cost=1.0,
        ),
    )


_HEDGE_PREDICATE = {
    "kind": "scene_state_predicate",
    "scene_path": "base.hedge_radar.active",
    "operator": "eq",
    "expected": True,
    "require_fresh": True,
}


def _observe_rts(host, board: FogOfWarMatchBoard, released) -> None:
    original = host._environment_context.observe_fresh_once

    def observe():
        sample = original()
        for vk in released()[len(board.events):]:
            board.release(chr(vk).lower())
        patch = board.scene_patch()
        sample.scene_state["intel"] = patch["intel"]
        sample.scene_state["base"] = patch["base"]
        return sample

    recording_observation_port(host, observe)


@pytest.fixture
def prepared_rts_board(tmp_path, reuse):
    board = FogOfWarMatchBoard("barracks_rush")
    skills = [
        ("q", "ra.scout_power", "intel.power_scouted"),
        ("w", "ra.scout_second_building", "intel.second_building_scouted"),
        ("e", "ra.build_anti_rush", "base.anti_rush.active"),
        ("r", "ra.build_eco_expand", "base.eco_expand.active"),
        ("t", "ra.build_hedge_radar", "base.hedge_radar.active"),
    ]
    cap_ids: list[str] = []
    for key, cap_id, effect_path in skills:
        service, ref, _, host, *_ = _services(tmp_path, key=key)
        board.reset("barracks_rush")
        _observe_rts(host, board, lambda k=key, h=host: [ord(k.upper())] if h._terminal is not None else [])
        result = service.verify(
            body_action_ref=ref,
            backend_id="targeted_win32_message",
            capability_id=cap_id,
            display_name=cap_id,
            goal_intent=board.intent,
            operator_confirmed_real_input=True,
            expected_postcondition={
                "scene_path": effect_path,
                "operator": "eq",
                "expected": True,
                "require_fresh": True,
                "settle_seconds": 0.2,
            },
            required_scene_preconditions=[],
        )
        assert result["ok"], result
        cand = result["candidate"]
        service.approve_and_admit(
            candidate_id=cand["candidate_id"],
            expected_candidate_hash=cand["candidate_hash"],
        )
        cap_ids.append(cap_id)

    _permit(reuse, *cap_ids, max_actions=4)
    reuse.request["completion_policy"] = "stepwise_verified_goal"
    reuse.request["goals"][0].update(
        goal_intent=board.intent,
        capability_ids=cap_ids,
    )
    _observe_rts(reuse.host, board, lambda: reuse.released_keys)
    return board, cap_ids


@pytest.mark.parametrize("hidden_opening", ["barracks_rush", "refinery_eco"])
def test_fog_of_war_end_to_end_beats_blind_guess_via_real_ap1_unique_runner(
    reuse, prepared_rts_board, hidden_opening: str
):
    """Under fog-of-war, Koyori infers common Power Plant opening (without treating it
    as observed truth), chooses the highest-IG scouting capability over redundant scouting,
    executes scouting through real AP1/Unique Runner, prunes refuted hypotheses, and
    commits the exact verified counter — achieving 100% win rate vs 50% blind guessing."""
    board, _ = prepared_rts_board
    board.reset(hidden_opening)
    reuse.released_keys.clear()

    store = CognitiveStateStore()
    cog = store.initialize(create_cognitive_state(goal_ref="goal.rts.opening", now_ms=10_000))
    hyps = _rts_hypotheses()
    scouts = _rts_scout_questions()

    # --- Turn 0: t = 25s, fog intact ---
    scene_t0 = reuse.host.observe_environment_fresh_once().scene_state
    update0 = update_belief_state(
        cog,
        scene_state=scene_t0,
        hypotheses=hyps,
        scout_questions=scouts,
        elapsed_ms=25_000,
        hedge_goal_predicate=_HEDGE_PREDICATE,
        now_ms=11_000,
    )
    cog = store.compare_and_swap(update0.cognitive_state, expected_revision=cog.state_revision)

    # 1. Prediction works: Power Plant is inferred with > 95% confidence, STRICTLY as INFERRED
    assert "intel.enemy_power_plant" not in update0.observed_facts
    inferred_power_val, inferred_power_conf = update0.inferred_facts["intel.enemy_power_plant"]
    assert inferred_power_val is True and inferred_power_conf > 0.95
    assert any(
        b.belief_id == "belief.inferred.intel.enemy_power_plant"
        and b.source_kind == "inferred"
        and b.freshness == "UNKNOWN"
        for b in cog.beliefs
    )
    # Temporal decay demoted expired early_cheese window (0..20s) at 25s
    assert update0.posteriors["opening.early_cheese"] < 0.02

    # 2. Information-gain scouting picks scout.second_building over redundant scout.power_plant
    assert update0.recommended_action_kind == "SCOUT"
    assert update0.recommended_question_id == "scout.second_building"
    assert update0.information_gains["scout.second_building"] > 5.0 * update0.information_gains["scout.power_plant"]
    assert cog.active_investigation is not None
    assert cog.active_investigation.target_ref == "scout.second_building"
    assert update0.execution_authority is False

    # 3. Execute scouting through REAL AP1 -> SA1/SC3/SA2/SC4 -> Unique Runner
    reuse.request["goals"][0]["goal_predicate"] = dict(update0.recommended_goal_predicate)
    assert reuse.session.start(reuse.request).accepted
    scout_end = reuse.session.wait_terminal(timeout_s=15)
    assert scout_end["state"] == "COMPLETED", scout_end
    assert board.events == ["w"]
    assert reuse.outcomes[-1].receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"] is True

    # --- Turn 1: Fresh post-scout SceneState eliminates wrong hypotheses ---
    scene_t1 = reuse.host.observe_environment_fresh_once().scene_state
    update1 = update_belief_state(
        cog,
        scene_state=scene_t1,
        hypotheses=hyps,
        scout_questions=scouts,
        elapsed_ms=28_000,
        hedge_goal_predicate=_HEDGE_PREDICATE,
        now_ms=12_000,
    )
    cog = store.compare_and_swap(update1.cognitive_state, expected_revision=cog.state_revision)

    expected_winner = f"opening.{hidden_opening}"
    assert update1.leading_hypothesis_id == expected_winner
    assert update1.leading_confidence == 1.0
    assert update1.entropy_bits == 0.0
    assert len(update1.eliminated_ids) == 2
    assert all(c.status == "RESOLVED" for c in cog.contradictions)
    assert len(cog.contradictions) == 2
    assert update1.recommended_action_kind == "COMMIT_COUNTER"

    # 4. Execute targeted counter through REAL AP1 -> SA1/SC3/SA2/SC4 -> Unique Runner
    reuse.request["goals"][0]["goal_predicate"] = dict(update1.recommended_goal_predicate)
    assert reuse.session.start(reuse.request).accepted
    counter_end = reuse.session.wait_terminal(timeout_s=15)
    assert counter_end["state"] == "COMPLETED", counter_end
    assert reuse.outcomes[-1].receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"] is True

    # 5. Match won cleanly with 2 real actions (scout + exact counter)
    expected_counter_key = "e" if hidden_opening == "barracks_rush" else "r"
    assert board.events == ["w", expected_counter_key]
    assert board.won is True


def test_fog_of_war_stale_scene_fails_closed():
    cog = create_cognitive_state(goal_ref="goal.rts.stale", now_ms=1_000)
    with pytest.raises(CognitiveStateError, match="BELIEF_UPDATE_REQUIRES_FRESH_SCENE"):
        update_belief_state(
            cog,
            scene_state={"fresh": False, "intel": {"enemy_barracks": True}},
            hypotheses=_rts_hypotheses(),
            scout_questions=_rts_scout_questions(),
            now_ms=2_000,
        )


def test_fog_of_war_all_contradicted_fails_closed_zero_action():
    cog = create_cognitive_state(goal_ref="goal.rts.unexpected", now_ms=1_000)
    board = FogOfWarMatchBoard("unexpected_all_in")
    board.release("w")
    scene = {"fresh": True, **board.scene_patch()}
    result = update_belief_state(
        cog,
        scene_state=scene,
        hypotheses=_rts_hypotheses(),
        scout_questions=_rts_scout_questions(),
        hedge_goal_predicate=_HEDGE_PREDICATE,
        now_ms=2_000,
    )
    assert result.recommended_action_kind == "ALL_CONTRADICTED"
    assert result.recommended_goal_predicate is None
    assert result.leading_hypothesis_id == ""
    assert result.leading_confidence == 0.0
    assert set(result.eliminated_ids) == {"opening.refinery_eco", "opening.barracks_rush", "opening.early_cheese"}


def test_fog_of_war_hedges_when_no_useful_scout_remains():
    cog = create_cognitive_state(goal_ref="goal.rts.hedge", now_ms=1_000)
    # Only enemy_power_plant=True is observed -> refinery_eco (0.53) vs barracks_rush (0.47),
    # and only scout.power_plant is available (already observed -> IG == 0.0) -> must HEDGE!
    scene = {
        "fresh": True,
        "intel": {
            "enemy_power_plant": True,
            "enemy_barracks": None,
            "enemy_refinery": None,
        },
    }
    result = update_belief_state(
        cog,
        scene_state=scene,
        hypotheses=_rts_hypotheses(),
        scout_questions=(_rts_scout_questions()[0],),
        hedge_goal_predicate=_HEDGE_PREDICATE,
        now_ms=2_000,
    )
    assert result.information_gains["scout.power_plant"] == 0.0
    assert result.recommended_action_kind == "HEDGE"
    assert result.recommended_goal_predicate == _HEDGE_PREDICATE


def test_fog_of_war_inferred_belief_never_pollutes_observed_scene_or_sc3():
    cog = create_cognitive_state(goal_ref="goal.rts.hygiene", now_ms=1_000)
    scene = {
        "fresh": True,
        "intel": {"enemy_power_plant": None, "enemy_barracks": None, "enemy_refinery": None},
    }
    snapshot_before = deepcopy(scene)
    result = update_belief_state(
        cog,
        scene_state=scene,
        hypotheses=_rts_hypotheses(),
        scout_questions=_rts_scout_questions(),
        elapsed_ms=25_000,
        now_ms=2_000,
    )
    # SceneState dict must remain untouched; inferred Power Plant cannot satisfy SC3 predicate!
    assert scene == snapshot_before
    assert "intel.enemy_power_plant" in result.inferred_facts
    assert "intel.enemy_power_plant" not in result.observed_facts
    pred = CanonicalSceneStatePredicate("intel.enemy_power_plant", "eq", True, require_fresh=True)
    assert scene_state_satisfies_predicate(scene, pred) is False


def test_fog_of_war_cost_weighted_scouting_prefers_cheaper_equal_info_scout():
    cog = create_cognitive_state(goal_ref="goal.rts.cost", now_ms=1_000)
    scene = {"fresh": True, "intel": {"enemy_barracks": None, "enemy_refinery": None}}
    expensive = ScoutQuestionSpec(
        question_id="scout.expensive_air",
        question="Expensive aerial recon",
        scene_paths=("intel.enemy_barracks", "intel.enemy_refinery"),
        scout_goal_predicate={"scene_path": "intel.air_scouted", "operator": "eq", "expected": True, "require_fresh": True},
        cost=3.0,
    )
    cheap = ScoutQuestionSpec(
        question_id="scout.cheap_dog",
        question="Cheap scout dog",
        scene_paths=("intel.enemy_barracks", "intel.enemy_refinery"),
        scout_goal_predicate={"scene_path": "intel.dog_scouted", "operator": "eq", "expected": True, "require_fresh": True},
        cost=1.0,
    )
    result = update_belief_state(
        cog,
        scene_state=scene,
        hypotheses=_rts_hypotheses(),
        scout_questions=(expensive, cheap),
        now_ms=2_000,
    )
    assert result.information_gains["scout.expensive_air"] == result.information_gains["scout.cheap_dog"]
    assert result.recommended_action_kind == "SCOUT"
    assert result.recommended_question_id == "scout.cheap_dog"
