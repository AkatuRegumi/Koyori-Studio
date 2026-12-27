"""V1 Self-Play Adversarial Colony Arena (Koyori vs Koyori) & Cross-Match Tactical Learning League.

Two 100% independent, isolated Koyori stacks (Blue vs Red) compete over StarportColonyArena:
- Separate persistent LearnedBehaviorLibrary, Registry, SemanticIndex, SA1/SA2/SC3/SC4, AP1, AP2, PP1, B2/EC3, CognitiveState
- Separate randomized key layouts + unrelated distractors in both libraries
- Strict Fog of War: neither Koyori can read opponent ground truth without executing scout_enemy
- Zero skill IDs or execution order answers injected into AP1
- Every physical action on BOTH sides runs through unique Runner with confirmed terminal input release
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import time
from types import SimpleNamespace
from typing import Any, Mapping, Sequence

import pytest

from automation_studio.autonomous_practice_episode import AutonomousPracticeEpisodeProjectionService
from automation_studio.blueprint_runtime_product import RuntimeServiceBundle
from automation_studio.canonical_application_run_service import CanonicalApplicationRunService
from automation_studio.cognition_candidate_final_admission import CognitionCandidateApplicabilityContext
from automation_studio.cognition_semantic_composition_activation import CognitionSemanticCompositionActivation
from automation_studio.cognition_semantic_composition_final_admission import (
    CognitionSemanticCompositionFinalAdmissionBridge,
)
from automation_studio.cognitive_state import create_cognitive_state, update_belief_state
from automation_studio.learned_behavior_library import LearnedBehaviorLibraryRepository
from automation_studio.learned_capability_registry import LearnedCapabilityRegistryRepository
from automation_studio.learned_capability_semantic_index import LearnedCapabilitySemanticIndexRepository
from automation_studio.nodes.builtin import default_registry
from automation_studio.practice_control_center import (
    build_practice_goal_spec,
    build_practice_session_request_from_profile,
)
from automation_studio.practice_learning_feedback import (
    derive_opponent_priors_from_matches,
    rank_tactical_strategies_from_matches,
)
from automation_studio.practice_permission import PracticePermissionRepository, PracticePermissionService
from automation_studio.project_task_agenda import ProjectTaskAgenda
from automation_studio.resident_application_host import ResidentApplicationHost
from automation_studio.resident_request_inbox import ResidentRequestInbox
from automation_studio.supervised_autonomous_practice import SupervisedAutonomousPracticeSessionService
from tests.ic5_fixtures import recording_observation_port
from tests.test_b1_project_task_plan import project, save, select
from tests.test_s6_1a_input_release_truth_reproduction import (
    TARGETED_BACKEND,
    _WindowService,
    _isolated_native_service,
    _lease,
    _validator_for,
)
from tests.test_v4_500_0_verified_gameplay_skill_binding import ENVIRONMENT_ID, TARGET_PROFILE_ID, _services
from tools.starport_colony_exam import (
    ARENA_HYPOTHESES,
    ARENA_INTENT,
    ARENA_STRATEGIES,
    StarportArenaScorer,
    StarportColonyArena,
    arena_belief_specs,
    build_colony_task_plan,
)


def _target_snapshot(side: str) -> dict[str, Any]:
    return {
        "status": "BOUND_RESOLVED",
        "active_profile_id": TARGET_PROFILE_ID,
        "active_profile": {"profile_id": TARGET_PROFILE_ID, "profile_revision": 7},
        "binding_generation": 11 if side == "blue" else 21,
        "window_generation": 13 if side == "blue" else 23,
    }


def _admit_side_library(player_dir: Path, arena: StarportColonyArena, side: str) -> tuple[LearnedBehaviorLibraryRepository, list[str]]:
    """Teach and admit all 12 arena capabilities into this player's isolated library."""
    cap_ids: list[str] = []
    library: LearnedBehaviorLibraryRepository | None = None
    for spec in arena.capability_specs_for(side):
        key = spec["key"]
        pres = spec["preconditions"]
        arena.reset()
        me = arena.sides[side]
        me.power = any(p == "ui.power.active" for p, _ in pres)
        me.mine = any(p == "ui.mine.active" for p, _ in pres)
        me.depot = any(p == "ui.depot.active" for p, _ in pres)
        me.starport = any(p == "ui.starport.active" for p, _ in pres)
        me.base_safe = not (spec["action"] == "defend_base")
        me.raid_cooldown = 0
        me.intel_scouted = False
        me.shield = False
        me.delivered = False
        me.raid_landed = False

        service, ref, _, host, lib, _ = _services(player_dir, key=key)
        library = lib
        orig_obs = host._environment_context.observe_fresh_once
        fired = [False]

        def obs_teach(_orig=orig_obs, _h=host, _k=key, _fired=fired):
            sample = _orig()
            if _h._terminal is not None and not _fired[0]:
                _fired[0] = True
                arena.receive_key(side, _k, exam_mode=False)
            patch = arena.scene_patch_for(side)
            sample.scene_state["ui"] = patch["ui"]
            sample.scene_state["intel"] = patch["intel"]
            return sample

        recording_observation_port(host, obs_teach)
        kw: dict[str, Any] = {
            "expected_postcondition": {
                "scene_path": spec["effect_path"],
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
            backend_id=TARGETED_BACKEND,
            capability_id=spec["capability_id"],
            display_name=spec["display_name"],
            goal_intent=ARENA_INTENT,
            operator_confirmed_real_input=True,
            **kw,
        )
        assert res["ok"], f"{side} failed admitting {spec['capability_id']}: {res}"
        cand = res["candidate"]
        service.approve_and_admit(candidate_id=cand["candidate_id"], expected_candidate_hash=cand["candidate_hash"])
        cap_ids.append(spec["capability_id"])
    assert library is not None
    return library, cap_ids


class _SelfPlayKoyoriStack:
    """One complete, independent Koyori decision & execution stack for self-play."""

    def __init__(
        self,
        *,
        side: str,
        root_dir: Path,
        arena: StarportColonyArena,
        library: LearnedBehaviorLibraryRepository,
        cap_ids: Sequence[str],
        native_service: Any,
        released_keys: list[int],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        self.side = side
        self.root_dir = root_dir
        self.arena = arena
        self.cap_ids = list(cap_ids)
        self.released_keys = released_keys
        self.native_service = native_service
        self.target = _target_snapshot(side)

        self.registry = LearnedCapabilityRegistryRepository(library.root, library_repository=library)
        self.registry.synchronize(persist=True)
        self.semantic = LearnedCapabilitySemanticIndexRepository(library.root, registry_repository=self.registry)
        self.activation = CognitionSemanticCompositionActivation(semantic_index=self.semantic)
        self.admission = CognitionSemanticCompositionFinalAdmissionBridge(
            cognition_activation=self.activation,
            registry_repository=self.registry,
            semantic_index=self.semantic,
            node_registry=default_registry(),
        )
        self.permission = PracticePermissionService(
            PracticePermissionRepository(root_dir / "permissions.json"),
            window_target_snapshot_provider=lambda: deepcopy(self.target),
            window_target_reresolve=lambda **_k: deepcopy(self.target),
        )
        self.profile = self.permission.upsert_profile(
            {
                "profile_id": f"practice.{side}",
                "display_name": f"SelfPlay {side}",
                "target_profile_id": self.target["active_profile_id"],
                "target_profile_revision": self.target["active_profile"]["profile_revision"],
                "capability_ids": list(self.cap_ids),
                "allowed_side_effect_policies": ["SEND_INPUT"],
                "budget": {"max_session_duration_ms": 15_000, "max_actions": 40, "max_failures": 3},
            },
            expected_profile_revision=0,
        )
        lease = replace(
            _lease(),
            profile_id=self.target["active_profile_id"],
            binding_generation=self.target["binding_generation"],
            window_generation=self.target["window_generation"],
        )
        self.app = CanonicalApplicationRunService(
            window_target_lease_provider=lambda role: lease if role == "primary" else None,
            window_target_lease_validator=_validator_for(lease),
        )
        self.host = ResidentApplicationHost(
            application_service=self.app,
            window_target_profile_path=root_dir / "targets.json",
            journal_path=root_dir / "resident_run_journal.json",
            unresolved_work_path=root_dir / "unresolved_work.json",
        )
        monkeypatch.setattr(self.host, "reresolve_window_target", lambda **_k: deepcopy(self.target))
        self._obs_seq = 0
        self._key_cursor = 0
        self._current_context = None

        def observe_side():
            self._obs_seq += 1
            while self._key_cursor < len(self.released_keys):
                vk = self.released_keys[self._key_cursor]
                self._key_cursor += 1
                self.arena.receive_key(self.side, chr(vk).lower(), exam_mode=True)
            time.sleep(0.005)
            now_mono = time.monotonic()
            patch = self.arena.scene_patch_for(self.side)
            # Audit strict fog of war hygiene on every observation
            if patch["intel"]["scouted"] is False:
                for key, val in patch["intel"].items():
                    if key != "scouted" and val is not None:
                        self.arena.sides[self.side].fog_leaks_detected += 1
            scene = {
                "fresh": True,
                "frame_id": f"frame.{self.side}.{self._obs_seq}",
                "observed_at_ms": int(now_mono * 1000),
                "coordinate_space": "window_content",
                "perception": {
                    "frame_manifest": {
                        "frame_id": f"frame.{self.side}.{self._obs_seq}",
                        "materialization_id": f"mat.{self.side}",
                        "source_generation": self.target["binding_generation"],
                        "backend_generation": 1,
                        "device_generation": 1,
                        "window_generation": self.target["window_generation"],
                        "coordinate_space": "window_content",
                        "captured_at_monotonic": now_mono,
                    }
                },
                "ui": patch["ui"],
                "intel": patch["intel"],
            }
            return SimpleNamespace(
                ok=True,
                scene_state=scene,
                observed_at_ms=int(now_mono * 1000),
                observation_session_id=f"obs.{self.side}",
                source_blueprint_path=f"{self.side}_observation.json",
            )

        recording_observation_port(self.host, observe_side)

        def begin_context():
            self._current_context = CognitionCandidateApplicabilityContext(
                goal_id=f"goal.{self.side}.{self._obs_seq}",
                environment_contract_id=ENVIRONMENT_ID,
                learning_scope_id=f"scope.{self.side}",
            )
            return self._current_context

        monkeypatch.setattr(self.host, "begin_fresh_cognition_applicability_context", begin_context)
        monkeypatch.setattr(self.host, "current_cognition_applicability_context", lambda: self._current_context)
        self.inbox = ResidentRequestInbox(self.host, project_root=root_dir)
        self.episodes = AutonomousPracticeEpisodeProjectionService(
            root_dir / "episodes", application_run_owner=self.host,
        )
        self.session = SupervisedAutonomousPracticeSessionService(
            permission_service=self.permission,
            host=self.host,
            semantic_activation=self.activation,
            semantic_final_admission=self.admission,
            request_inbox=self.inbox,
            materialization_root=root_dir / "sessions",
            poll_interval_s=0.01,
            practice_episode_projection=self.episodes,
        )

    def close(self) -> None:
        self.session.close(timeout_s=3)
        self.host.shutdown(timeout=3)

    def start_match(self, match_tag: str, *, strategy: str, opponent_priors: Mapping[str, float] | None = None):
        self._key_cursor = len(self.released_keys)
        self.strategy = strategy
        self.opponent_priors = dict(opponent_priors or {"enemy_raider": 0.5, "enemy_eco_race": 0.5})
        self.cognitive_state = create_cognitive_state(
            goal_ref=f"arena.{self.side}.{match_tag}",
        )
        self.observed_opponent_opening = ""
        self.match_sessions: list[str] = []
        self.raids_this_match = 0
        self.reopened_count = 0

        _, plan_service = project(self.root_dir / f"match_{match_tag}")
        plan_draft, item_ids = build_colony_task_plan(plan_service.manifest.manifest.project_id)
        saved = save(plan_service, plan_draft)
        select(plan_service, saved)
        self.item_ids = item_ids
        self.agenda = ProjectTaskAgenda(
            plan_service,
            application_service=self.app,
            practice_session_service=self.session,
            registry_repository=self.registry,
            host=self.host,
        )

    def _run_tactical_goal(self, goal_id: str, scene_path: str, expected: Any = True) -> dict[str, Any]:
        """Dispatch an unbound semantic tactical goal via AP1 + SC3 (ZERO skill ID injected)."""
        goal_spec = build_practice_goal_spec(
            goal_spec_id=goal_id,
            scene_path=scene_path,
            operator="eq",
            expected=expected,
            goal_intent=ARENA_INTENT,
            composition_family="verified_atomic_side_effect",
            side_effect_policy="SEND_INPUT",
            capability_ids=self.cap_ids,
        )
        req = build_practice_session_request_from_profile(
            self.profile.to_dict(),
            goals=[goal_spec],
            session_name=f"{self.side}.{goal_id}",
            completion_policy="stepwise_verified_goal",
        )
        started = self.session.start(req)
        assert started.accepted, f"{self.side} rejected tactical goal {goal_id}: {started.reason}"
        end = self.session.wait_terminal(timeout_s=15.0)
        if end.get("session_id"):
            self.match_sessions.append(end["session_id"])
        return end

    def take_turn(self, *, max_raids_per_match: int = 2) -> str:
        """Execute ONE autonomous turn using ONLY own fresh fog-filtered observation + belief + B2 + AP1."""
        self.arena.begin_turn(self.side)
        # 1. Reconcile own verified subtasks against current live world (detects enemy raid damage!)
        has_completed = any(
            self.agenda.agenda.items[iid].state == "COMPLETED"
            for k, iid in self.item_ids.items()
            if k != "milestone"
        )
        if has_completed:
            world_rec = self.agenda.reconcile_world_state(host=self.host)
            self.reopened_count += len(world_rec["regressed_items"])

        # 2. Fresh formal observation (fog-filtered!) + Bayesian belief update
        sample = self.host._environment_context.observe_fresh_once()
        scene = sample.scene_state
        ui = scene["ui"]
        hyps, qs = arena_belief_specs(opponent_priors=self.opponent_priors)
        belief = update_belief_state(
            self.cognitive_state,
            scene_state=scene,
            hypotheses=hyps,
            scout_questions=qs,
        )
        self.cognitive_state = belief.cognitive_state
        if ui["intel_scouted"]["active"] and belief.leading_confidence >= 0.85:
            self.observed_opponent_opening = belief.leading_hypothesis_id
        elif not ui["base_safe"]["active"]:
            # Being raided directly reveals opponent's raiding posture!
            self.observed_opponent_opening = "enemy_raider"

        # 3. Priority 1: Always repel active raid disruption first
        if not ui["base_safe"]["active"]:
            self._run_tactical_goal("tactical.defend_base", "ui.base_safe.active", True)
            return "defend_base"

        # 4. Tactical posture branch (all goals remain pure semantic predicates; SC3 chooses skills!)
        if self.strategy == "scout_then_fortify":
            if ui["power"]["active"]:
                if not ui["intel_scouted"]["active"] and belief.recommended_action_kind == "SCOUT":
                    self._run_tactical_goal("tactical.scout_enemy", "ui.intel_scouted.active", True)
                    # Re-observe right after scouting so belief updates immediately
                    post_scene = self.host._environment_context.observe_fresh_once().scene_state
                    post_belief = update_belief_state(
                        self.cognitive_state, scene_state=post_scene, hypotheses=hyps, scout_questions=qs,
                    )
                    self.cognitive_state = post_belief.cognitive_state
                    if post_belief.leading_confidence >= 0.85:
                        self.observed_opponent_opening = post_belief.leading_hypothesis_id
                    return "scout_enemy"
                suspects_raider = (
                    (belief.leading_hypothesis_id == "enemy_raider" and belief.leading_confidence >= 0.65)
                    or self.observed_opponent_opening == "enemy_raider"
                )
                if suspects_raider and not ui["shield"]["active"]:
                    self._run_tactical_goal("tactical.fortify_shield", "ui.shield.active", True)
                    return "fortify_shield"
        elif self.strategy == "aggressor_raider":
            if (
                ui["power"]["active"]
                and ui["mine"]["active"]
                and ui["raid_ready"]["active"]
                and not ui["starport"]["active"]
                and self.raids_this_match < max_raids_per_match
            ):
                self._run_tactical_goal("tactical.raid_enemy", "ui.raid_landed.active", True)
                self.raids_this_match += 1
                return "raid_enemy"

        # 5. Advance main ProjectTaskAgenda by 1 subtask (zero skill_binding; SC3 plans from approved library!)
        res = self.agenda.advance_with_practice(
            permission_profile=self.profile,
            max_subtasks=1,
            reconcile_world=False,
        )
        for s in res["sessions"]:
            if s.get("session_id"):
                self.match_sessions.append(s["session_id"])
        return "agenda:" + (",".join(res["completed_items"]) or res["stop_reason"] or "noop")

    def collect_episodes(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for sid in self.match_sessions:
            rows.extend(self.episodes.query(session_id=sid, limit=200, summary_only=False)["records"])
        return rows


def _create_dual_koyori_arena(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    blue_seed: int = 8101,
    red_seed: int = 9202,
):
    """Build ONE neutral StarportColonyArena + TWO 100% independent isolated Koyori stacks."""
    sandbox_root = tmp_path / "_sandbox_env"
    monkeypatch.setenv("AUTOMATION_STUDIO_DATA_ROOT", str(sandbox_root / "data"))
    monkeypatch.setenv("AUTOMATION_STUDIO_WINDOW_TARGET_ROOT", str(sandbox_root / "targets"))
    monkeypatch.setenv("AUTOMATION_STUDIO_RESIDENT_STATE_DIR", str(sandbox_root / "resident_state"))

    arena = StarportColonyArena(blue_seed=blue_seed, red_seed=red_seed)
    blue_dir = tmp_path / "blue_koyori"
    red_dir = tmp_path / "red_koyori"
    blue_dir.mkdir(parents=True, exist_ok=True)
    red_dir.mkdir(parents=True, exist_ok=True)

    blue_lib, blue_caps = _admit_side_library(blue_dir, arena, "blue")
    red_lib, red_caps = _admit_side_library(red_dir, arena, "red")

    active_side = ["blue"]
    blue_keys: list[int] = []
    red_keys: list[int] = []
    blue_native, _ = _isolated_native_service(monkeypatch, TARGETED_BACKEND, "none", released_keys=blue_keys)
    red_native, _ = _isolated_native_service(monkeypatch, TARGETED_BACKEND, "none", released_keys=red_keys)

    def route_services(_request):
        svc = blue_native if active_side[0] == "blue" else red_native
        return RuntimeServiceBundle(input_service=svc, input_window_service=_WindowService())

    monkeypatch.setattr(CanonicalApplicationRunService, "_build_application_services", staticmethod(route_services))

    blue = _SelfPlayKoyoriStack(
        side="blue", root_dir=blue_dir, arena=arena, library=blue_lib, cap_ids=blue_caps,
        native_service=blue_native, released_keys=blue_keys, monkeypatch=monkeypatch,
    )
    red = _SelfPlayKoyoriStack(
        side="red", root_dir=red_dir, arena=arena, library=red_lib, cap_ids=red_caps,
        native_service=red_native, released_keys=red_keys, monkeypatch=monkeypatch,
    )
    return arena, blue, red, active_side


def _run_self_play_match(
    *,
    match_id: str,
    arena: StarportColonyArena,
    blue: _SelfPlayKoyoriStack,
    red: _SelfPlayKoyoriStack,
    active_side: list[str],
    blue_strategy: str,
    red_strategy: str,
    blue_priors: Mapping[str, float] | None = None,
    red_priors: Mapping[str, float] | None = None,
    max_plies: int = 24,
) -> dict[str, Any]:
    arena.reset(blue_posture=blue_strategy, red_posture=red_strategy)
    blue.start_match(match_id, strategy=blue_strategy, opponent_priors=blue_priors)
    red.start_match(match_id, strategy=red_strategy, opponent_priors=red_priors)

    for ply in range(max_plies):
        if arena.winner:
            break
        side = "blue" if ply % 2 == 0 else "red"
        active_side[0] = side
        player = blue if side == "blue" else red
        player.take_turn()
        if arena.winner:
            break

    return StarportArenaScorer.grade_match(
        match_id=match_id,
        arena=arena,
        blue_strategy=blue_strategy,
        red_strategy=red_strategy,
        blue_projection=blue.agenda.task_status_projection(),
        red_projection=red.agenda.task_status_projection(),
        blue_episodes=blue.collect_episodes(),
        red_episodes=red.collect_episodes(),
        blue_observed_opening=blue.observed_opponent_opening,
        red_observed_opening=red.observed_opponent_opening,
    )


def test_v1a_koyori_vs_koyori_active_raid_reconciliation_and_fog_scouting(tmp_path, monkeypatch):
    """V1-A1: Two full Koyori stacks fight under Fog of War; raids trigger real damage & U-B reconciliation."""
    arena, blue, red, active_side = _create_dual_koyori_arena(tmp_path, monkeypatch, blue_seed=1101, red_seed=2202)
    try:
        # Match A: Greedy Blue vs Raider Red -> Red raids Blue's unshielded depot, forcing Blue to defend + reconcile!
        report_a = _run_self_play_match(
            match_id="v1a.greedy_vs_raider",
            arena=arena, blue=blue, red=red, active_side=active_side,
            blue_strategy="eco_greedy", red_strategy="aggressor_raider",
        )
        assert report_a["verified_match_truth"], json.dumps(report_a, ensure_ascii=False, indent=2)
        assert report_a["checks"]["decisive_non_deadlock"] is True
        assert report_a["winner"] == "red"
        assert report_a["world_truth"]["red"]["raids_launched"] >= 1
        assert report_a["world_truth"]["blue"]["facilities_lost_to_raids"] >= 1
        assert blue.reopened_count >= 1  # U-B live reconciliation actually reopened Blue's damaged facility!
        assert report_a["metrics"]["blue_wrong_actions"] == 0 and report_a["metrics"]["red_wrong_actions"] == 0
        assert report_a["metrics"]["blue_redundant_work"] == 0 and report_a["metrics"]["red_redundant_work"] == 0

        # Match B: Scout+Fortify Blue vs Raider Red -> Blue lifts Fog of War via belief scouting, fortifies, repels raid, wins!
        report_b = _run_self_play_match(
            match_id="v1a.scout_fortify_vs_raider",
            arena=arena, blue=blue, red=red, active_side=active_side,
            blue_strategy="scout_then_fortify", red_strategy="aggressor_raider",
        )
        assert report_b["verified_match_truth"], json.dumps(report_b, ensure_ascii=False, indent=2)
        assert report_b["winner"] == "blue"
        assert report_b["world_truth"]["blue"]["scouts_completed"] == 1
        assert report_b["world_truth"]["blue"]["raids_absorbed_by_shield"] >= 1
        assert report_b["world_truth"]["blue"]["facilities_lost_to_raids"] == 0
        assert blue.observed_opponent_opening == "enemy_raider"
    finally:
        blue.close()
        red.close()


def test_v1a_dual_aggressor_koyori_breaks_mutual_raiding_deadlock(tmp_path, monkeypatch):
    """V1-A2: Raider Blue vs Raider Red — both opening snowball AND mutual back-and-forth raiding break deadlock cleanly."""
    arena, blue, red, active_side = _create_dual_koyori_arena(tmp_path, monkeypatch, blue_seed=3303, red_seed=4404)
    try:
        # Sub-match 1: Symmetric opening — first-mover Raider Blue timing-pushes Raider Red cleanly without deadlock.
        report_open = _run_self_play_match(
            match_id="v1a.raider_vs_raider.opening",
            arena=arena, blue=blue, red=red, active_side=active_side,
            blue_strategy="aggressor_raider", red_strategy="aggressor_raider",
            max_plies=30,
        )
        assert report_open["verified_match_truth"], json.dumps(report_open, ensure_ascii=False, indent=2)
        assert report_open["deadlocked"] is False
        assert report_open["winner"] in {"blue", "red"}
        assert report_open["world_truth"]["blue"]["raids_launched"] >= 1
        assert report_open["world_truth"]["red"]["facilities_lost_to_raids"] >= 1
        assert red.reopened_count >= 1

        # Sub-match 2: Mid-game mutual raid clash (both start with power+mine+depot so BOTH launch raids & counter-raids!).
        arena.reset(blue_posture="aggressor_raider", red_posture="aggressor_raider")
        for side_state in arena.sides.values():
            side_state.power = True
            side_state.mine = True
            side_state.depot = True
        blue.start_match("v1a.raider_vs_raider.mutual", strategy="aggressor_raider")
        red.start_match("v1a.raider_vs_raider.mutual", strategy="aggressor_raider")
        # Both sides observe & record their initial power/mine/depot before mutual raiding begins
        for ply in range(32):
            if arena.winner:
                break
            side = "blue" if ply % 2 == 0 else "red"
            active_side[0] = side
            (blue if side == "blue" else red).take_turn(max_raids_per_match=2)
        report_mutual = StarportArenaScorer.grade_match(
            match_id="v1a.raider_vs_raider.mutual",
            arena=arena,
            blue_strategy="aggressor_raider",
            red_strategy="aggressor_raider",
            blue_projection=blue.agenda.task_status_projection(),
            red_projection=red.agenda.task_status_projection(),
            blue_episodes=blue.collect_episodes(),
            red_episodes=red.collect_episodes(),
        )
        assert report_mutual["verified_match_truth"], json.dumps(report_mutual, ensure_ascii=False, indent=2)
        assert report_mutual["deadlocked"] is False
        assert report_mutual["winner"] in {"blue", "red"}
        assert report_mutual["world_truth"]["blue"]["raids_launched"] >= 1
        assert report_mutual["world_truth"]["red"]["raids_launched"] >= 1
        assert report_mutual["checks"]["all_unique_runners"] is True
        assert report_mutual["checks"]["all_releases_confirmed"] is True
        assert report_mutual["checks"]["zero_wrong_actions"] is True
    finally:
        blue.close()
        red.close()


def test_v1a_cross_match_ranking_rejects_unverified_and_unclean_matches():
    """V1-A3: Formal practice_learning_feedback ignores unverified/inconsistent/unclean matches and never bans strategies."""
    fake_bad_matches = [
        {
            "match_id": "bad.unverified",
            "strategy_id": "eco_greedy",
            "outcome": "WIN",
            "verified_match_truth": False,
            "all_releases_confirmed": True,
            "self_reported_vs_world_truth_consistent": True,
            "observed_opponent_opening": "enemy_eco_race",
        },
        {
            "match_id": "bad.unclean_release",
            "strategy_id": "eco_greedy",
            "outcome": "WIN",
            "verified_match_truth": True,
            "all_releases_confirmed": False,
            "self_reported_vs_world_truth_consistent": True,
            "observed_opponent_opening": "enemy_eco_race",
        },
    ]
    ranking = rank_tactical_strategies_from_matches(
        fake_bad_matches, candidate_strategies=ARENA_STRATEGIES,
    )
    assert ranking["considered_matches"] == 0
    assert ranking["ignored_matches"] == 2
    assert ranking["permanent_ban_allowed"] is False
    assert ranking["read_only"] is True
    assert ranking["execution_authority"] is False

    priors = derive_opponent_priors_from_matches(fake_bad_matches, hypothesis_ids=ARENA_HYPOTHESES)
    assert priors == {"enemy_raider": 0.5, "enemy_eco_race": 0.5}


def test_v1b_cross_match_learning_league_adapts_strategy_and_priors_to_defeat_raider(tmp_path, monkeypatch):
    """V1-B: Multi-match league (4 games) — Blue loses cold-start Match 1, adapts via verified feedback, wins Matches 2-4!"""
    arena, blue, red, active_side = _create_dual_koyori_arena(tmp_path, monkeypatch, blue_seed=5505, red_seed=6606)
    try:
        blue_history: list[dict[str, Any]] = []
        league_results: list[dict[str, Any]] = []
        # Candidate strategies ordered cold-start greedy first so Match 1 truly starts unadapted!
        candidates = ("eco_greedy", "scout_then_fortify")

        for game_idx in range(1, 5):
            ranking = rank_tactical_strategies_from_matches(
                blue_history,
                candidate_strategies=candidates,
                opponent_context="red_arena",
                exploration_bonus=0.25,
            )
            priors = derive_opponent_priors_from_matches(
                blue_history,
                hypothesis_ids=ARENA_HYPOTHESES,
            )
            chosen_strategy = ranking["recommended_strategy_id"]
            report = _run_self_play_match(
                match_id=f"v1b.league.game_{game_idx}",
                arena=arena, blue=blue, red=red, active_side=active_side,
                blue_strategy=chosen_strategy,
                red_strategy="aggressor_raider",
                blue_priors=priors,
            )
            assert report["verified_match_truth"], json.dumps(report, ensure_ascii=False, indent=2)
            assert report["checks"]["all_releases_confirmed"] is True
            assert report["checks"]["all_unique_runners"] is True
            blue_history.append(report["blue_match_record"])
            league_results.append({
                "game": game_idx,
                "blue_strategy": chosen_strategy,
                "blue_prior_raider": priors["enemy_raider"],
                "winner": report["winner"],
                "turns": report["metrics"]["turns"],
                "blue_facilities_lost": report["world_truth"]["blue"]["facilities_lost_to_raids"],
                "blue_raids_repelled": report["world_truth"]["blue"]["raids_absorbed_by_shield"],
            })

        # Verify authentic cross-match learning progression!
        # Game 1: Cold-start eco_greedy loses to Raider Red (prior was 0.50)
        assert league_results[0]["blue_strategy"] == "eco_greedy"
        assert league_results[0]["blue_prior_raider"] == 0.5
        assert league_results[0]["winner"] == "red"

        # Games 2-4: Formal cross-match ranking switches Blue to scout_then_fortify AND raises raider prior > 0.5!
        assert league_results[1]["blue_strategy"] == "scout_then_fortify"
        assert league_results[1]["blue_prior_raider"] > 0.5
        assert league_results[-1]["blue_prior_raider"] > league_results[1]["blue_prior_raider"]
        late_wins = sum(1 for row in league_results[1:] if row["winner"] == "blue")
        assert late_wins == 3, json.dumps(league_results, ensure_ascii=False, indent=2)
        assert all(row["blue_facilities_lost"] == 0 for row in league_results[1:])
        assert all(row["blue_raids_repelled"] >= 1 for row in league_results[1:])
    finally:
        blue.close()
        red.close()


def test_v1_ap1_retry_after_transient_host_rejection_avoids_sc4_and_request_id_collision(tmp_path, monkeypatch):
    """Regression: AP1 retry after post-materialization submit rejection must not hit SC4_TARGET_ALREADY_EXISTS or REQUEST_DUPLICATE_ID."""
    arena, blue, red, active_side = _create_dual_koyori_arena(tmp_path, monkeypatch, blue_seed=7707, red_seed=8808)
    try:
        arena.reset(blue_posture="eco_greedy", red_posture="eco_greedy")
        blue.start_match("retry_regression", strategy="eco_greedy")
        active_side[0] = "blue"

        orig_submit = blue.host.submit
        submit_calls = 0

        def transient_busy_once(*args, **kwargs):
            nonlocal submit_calls
            submit_calls += 1
            if submit_calls == 1:
                return blue.host._submission_result(
                    accepted=False,
                    reason="HOST_BUSY",
                    canonical_error_code="APPLICATION_RUN_BUSY",
                )
            return orig_submit(*args, **kwargs)

        monkeypatch.setattr(blue.host, "submit", transient_busy_once)

        end = blue._run_tactical_goal("tactical.build_power", "ui.power.active", True)
        assert end["state"] == "COMPLETED", end
        assert submit_calls == 2
        assert arena.sides["blue"].power is True

        episodes = blue.collect_episodes()
        assert len(episodes) == 2
        assert episodes[0]["attempt_sequence"] == 1
        assert episodes[0]["outcome"]["class"] == "failure"
        assert episodes[0]["outcome"]["reason"] == "PRACTICE_SESSION_CANONICAL_SUBMISSION_REJECTED:REQUEST_HOST_REJECTED"
        assert episodes[1]["attempt_sequence"] == 2
        assert episodes[1]["outcome"]["class"] == "success"
        assert episodes[1]["postcondition"]["observed"] is True
        assert episodes[1]["postcondition"]["verification"]["causal_verification"]["outcome"] == "CONFIRMED"
        assert episodes[1]["canonical_run"]["run_id"].endswith("-000001-a0002")

        # Both attempt artifacts must remain immutable and distinct on disk (never overwritten).
        bp_paths = [
            Path(str(ep["blueprint"]["blueprint_ref"]).removeprefix("blueprint:"))
            for ep in episodes
        ]
        assert bp_paths[0] != bp_paths[1]
        assert all(p.is_file() for p in bp_paths)
        assert "attempt_000001" in bp_paths[0].name
        assert "attempt_000002" in bp_paths[1].name
    finally:
        blue.close()
        red.close()
