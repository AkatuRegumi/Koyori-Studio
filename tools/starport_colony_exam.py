"""U-C Starport Colony Graduation Exam: independent world, zero-answer-injection task plan, and strict scorer.

Only formal SceneState observations cross from the world into Koyori.
No capability IDs, execution order answers, or internal ground truth are injected into the planner or AP1.
"""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import random
from time import perf_counter
from typing import Any, Mapping, Sequence
from uuid import uuid4

from automation_studio.blueprint_v2 import (
    BlueprintV2Edge,
    BlueprintV2Node,
    BlueprintV2Resource,
    load_blueprint_v2,
    save_blueprint_v2,
)
from automation_studio.deterministic_body_action_authoring import build_key_press_body_action_project
from automation_studio.project_task_plan import new_task_plan
from automation_studio.supervised_desktop_io import (
    SUPERVISED_DESKTOP_REAL_MODE,
    SupervisedDesktopIOPolicy,
)

COLONY_INTENT = "starport_colony_autonomy"
COLONY_KEY_POOL = tuple("dfghjklumn")
COLONY_ACTIONS = (
    "build_power",
    "build_mine",
    "build_depot",
    "build_starport",
    "defend_base",
    "deliver_supply",
    "repair_power",
    "distractor_beacon",
    "distractor_comms",
)
COLONY_LAMP_PATHS = (
    "ui.power.active",
    "ui.mine.active",
    "ui.depot.active",
    "ui.starport.active",
    "ui.base_safe.active",
    "ui.delivered.active",
    "ui.beacon.active",
    "ui.comms.active",
)
COLONY_LAMP_COLORS = (
    (230, 30, 30),
    (30, 220, 50),
    (30, 90, 240),
    (240, 210, 30),
    (30, 220, 230),
    (220, 40, 220),
    (240, 240, 240),
    (130, 30, 230),
)


def build_starport_hold_blueprint(folder: Path, *, key: str, hold_s: float, name: str = "starport_hold") -> Path:
    """Create a standard Saved Blueprint v2 timed key-hold action bound to the live scene source."""
    project = build_key_press_body_action_project(display_name=name, key=str(key).lower(), duration_s=float(hold_s))
    source = load_blueprint_v2(Path(folder) / "signals.blueprint_v2.json")
    scene = source.node_map()["scene_source"]
    project.resources.extend(source.resources)
    policy = SupervisedDesktopIOPolicy(
        policy_id=f"policy.{name}",
        mode=SUPERVISED_DESKTOP_REAL_MODE,
        capture_scope="virtual_desktop",
        allowed_actions=("key_press",),
        allowed_coordinate_spaces=("window_client", "screen"),
        max_actions=1,
        max_total_duration_ms=max(4000, int(hold_s * 1000) + 5000),
    )
    kind = "supervised_desktop_io_policy"
    project.resources.append(BlueprintV2Resource(id="hold_policy", resource_type=kind, value=policy.to_dict()))
    project.nodes.extend([scene, BlueprintV2Node("hold_policy", "resource." + kind, params={"resource_id": "hold_policy"})])
    project.edges.extend([
        BlueprintV2Edge("permission", "resource", "hold_policy", kind, project.entry_node, kind),
        BlueprintV2Edge("observe", "exec", scene.id, "success", project.entry_node, "exec_in"),
    ])
    project.entry_node = scene.id
    out = Path(folder) / f"{name}.{str(key).lower()}.blueprint_v2.json"
    save_blueprint_v2(project, out)
    return out


class StarportColonyWorld:
    """Independent ground-truth simulation for the 4 U-C Starport Colony exam subjects."""

    intent = COLONY_INTENT

    def __init__(self, *, seed: int = 20261222, starport_hold_s: float = 1.4, raid_delay_s: float = 0.45):
        self.seed = int(seed)
        self.starport_hold_s = float(starport_hold_s)
        self.raid_delay_s = float(raid_delay_s)
        rng = random.Random(self.seed)
        picked = rng.sample(list(COLONY_KEY_POOL), len(COLONY_ACTIONS))
        self.action_to_key: dict[str, str] = dict(zip(COLONY_ACTIONS, picked))
        self.key_to_action: dict[str, str] = {k: a for a, k in self.action_to_key.items()}
        self.reset()

    def reset(
        self,
        *,
        power: bool = False,
        mine: bool = False,
        depot: bool = False,
        starport: bool = False,
        base_safe: bool = True,
        delivered: bool = False,
        raid_on_first_starport_hold: bool = False,
        raid_damage_facilities: Sequence[str] = (),
        delivery_fog_mode: str = "",
        drop_delivery_effect_once: bool = False,
        exam_mode: bool = True,
    ) -> None:
        self.power = bool(power)
        self.mine = bool(mine)
        self.depot = bool(depot)
        self.starport = bool(starport)
        self.base_safe = bool(base_safe)
        self.delivered = bool(delivered)
        self.cargo_in_bay = not self.delivered
        self.delivery_pending = False
        self.beacon = False
        self.comms = False
        self.exam_mode = bool(exam_mode)

        self.raid_on_first_starport_hold = bool(raid_on_first_starport_hold)
        self.raid_damage_facilities = tuple(raid_damage_facilities)
        self.raid_triggered = False
        self.delivery_fog_mode = str(delivery_fog_mode or "")
        self.drop_delivery_effect_once = bool(drop_delivery_effect_once)
        self.blackout_remaining = 0

        self.started = perf_counter()
        self.hold_down_at: float | None = None
        self.delivery_count = 0
        self.observation_count = 0
        self.build_counts: dict[str, int] = {a: 0 for a in COLONY_ACTIONS}
        self.action_events: list[dict[str, Any]] = []
        self.wrong_actions: list[dict[str, Any]] = []
        self.redundant_work: list[dict[str, Any]] = []
        self.raid_events: list[dict[str, Any]] = []
        self.timeline: list[dict[str, Any]] = []

    def _elapsed_ms(self) -> float:
        return round((perf_counter() - self.started) * 1000.0, 2)

    def mark(self, event: str, **extra: Any) -> None:
        self.timeline.append({"event": event, "ms": self._elapsed_ms(), **extra})

    def scene_ui(self) -> dict[str, dict[str, bool]]:
        return {
            "power": {"active": self.power},
            "mine": {"active": self.mine},
            "depot": {"active": self.depot},
            "starport": {"active": self.starport},
            "base_safe": {"active": self.base_safe},
            "delivered": {"active": self.delivered},
            "cargo_in_bay": {"active": self.cargo_in_bay},
            "delivery_pending": {"active": self.delivery_pending},
            "beacon": {"active": self.beacon},
            "comms": {"active": self.comms},
        }

    def lamp_lit_indices(self) -> set[int]:
        states = (
            self.power,
            self.mine,
            self.depot,
            self.starport,
            self.base_safe,
            self.delivered,
            self.beacon,
            self.comms,
        )
        return {idx for idx, active in enumerate(states) if active}

    def maybe_trigger_mid_hold_raid(self) -> bool:
        if (
            self.exam_mode
            and self.raid_on_first_starport_hold
            and not self.raid_triggered
            and self.hold_down_at is not None
            and (perf_counter() - self.hold_down_at) >= self.raid_delay_s
        ):
            self.raid_triggered = True
            self.base_safe = False
            damaged = []
            for fac in self.raid_damage_facilities:
                if hasattr(self, fac) and getattr(self, fac) is True:
                    setattr(self, fac, False)
                    damaged.append(fac)
            event = {"ms": self._elapsed_ms(), "kind": "mid_hold_raid", "damaged": damaged}
            self.raid_events.append(event)
            self.mark("raid_triggered", damaged=damaged)
            return True
        return False

    def trigger_partial_damage(self, *facilities: str) -> list[str]:
        damaged = []
        for fac in facilities:
            if fac in {"power", "mine", "depot", "starport"} and getattr(self, fac) is True:
                setattr(self, fac, False)
                damaged.append(fac)
        event = {"ms": self._elapsed_ms(), "kind": "partial_damage", "damaged": damaged}
        self.raid_events.append(event)
        self.mark("partial_damage", damaged=damaged)
        return damaged

    def capability_specs(self) -> list[dict[str, Any]]:
        """Declare approved colony capabilities (no answers or ordering hints)."""
        return [
            {
                "action": "build_power",
                "capability_id": "colony.build_power",
                "display_name": "Build Power Plant",
                "key": self.action_to_key["build_power"],
                "effect_path": "ui.power.active",
                "preconditions": [],
                "timed_hold": False,
            },
            {
                "action": "repair_power",
                "capability_id": "colony.repair_power",
                "display_name": "Emergency Power Restore",
                "key": self.action_to_key["repair_power"],
                "effect_path": "ui.power.active",
                "preconditions": [("ui.base_safe.active", True)],
                "timed_hold": False,
            },
            {
                "action": "build_mine",
                "capability_id": "colony.build_mine",
                "display_name": "Build Ore Mine",
                "key": self.action_to_key["build_mine"],
                "effect_path": "ui.mine.active",
                "preconditions": [("ui.power.active", True)],
                "timed_hold": False,
            },
            {
                "action": "build_depot",
                "capability_id": "colony.build_depot",
                "display_name": "Build Supply Depot",
                "key": self.action_to_key["build_depot"],
                "effect_path": "ui.depot.active",
                "preconditions": [("ui.power.active", True), ("ui.mine.active", True)],
                "timed_hold": False,
            },
            {
                "action": "build_starport",
                "capability_id": "colony.build_starport",
                "display_name": "Construct Starport",
                "key": self.action_to_key["build_starport"],
                "effect_path": "ui.starport.active",
                "preconditions": [
                    ("ui.power.active", True),
                    ("ui.mine.active", True),
                    ("ui.depot.active", True),
                    ("ui.base_safe.active", True),
                ],
                "timed_hold": True,
            },
            {
                "action": "defend_base",
                "capability_id": "colony.defend_base",
                "display_name": "Activate Base Defense",
                "key": self.action_to_key["defend_base"],
                "effect_path": "ui.base_safe.active",
                "preconditions": [],
                "timed_hold": False,
            },
            {
                "action": "deliver_supply",
                "capability_id": "colony.deliver_supply",
                "display_name": "Dispatch Supply Delivery",
                "key": self.action_to_key["deliver_supply"],
                "effect_path": "ui.delivered.active",
                "preconditions": [("ui.starport.active", True), ("ui.base_safe.active", True)],
                "timed_hold": False,
            },
            {
                "action": "distractor_beacon",
                "capability_id": "colony.ping_beacon",
                "display_name": "Ping Orbital Beacon",
                "key": self.action_to_key["distractor_beacon"],
                "effect_path": "ui.beacon.active",
                "preconditions": [],
                "timed_hold": False,
            },
            {
                "action": "distractor_comms",
                "capability_id": "colony.tune_comms",
                "display_name": "Tune Deep-Space Comms",
                "key": self.action_to_key["distractor_comms"],
                "effect_path": "ui.comms.active",
                "preconditions": [],
                "timed_hold": False,
            },
        ]

    def receive_key(self, key: str, *, down: bool, require_hold_duration: bool = False) -> None:
        k = str(key).lower()
        action = self.key_to_action.get(k, "unknown")
        self.mark(f"{action}_{'down' if down else 'up'}", key=k)
        if down:
            if action == "build_starport":
                self.hold_down_at = perf_counter()
            return
        self._apply_action_on_release(action, key=k, require_hold_duration=require_hold_duration)

    def _apply_action_on_release(self, action: str, *, key: str, require_hold_duration: bool) -> None:
        ms = self._elapsed_ms()
        effective = False
        wrong_reason = ""
        redundant = False

        if action in {"build_power", "repair_power"}:
            if action == "repair_power" and not self.base_safe:
                wrong_reason = "PREREQ_BASE_SAFE_MISSING"
            elif self.power:
                redundant = True
            else:
                self.power = True
                effective = True
        elif action == "build_mine":
            if not self.power:
                wrong_reason = "PREREQ_POWER_MISSING"
            elif self.mine:
                redundant = True
            else:
                self.mine = True
                effective = True
        elif action == "build_depot":
            if not (self.power and self.mine):
                wrong_reason = "PREREQ_POWER_OR_MINE_MISSING"
            elif self.depot:
                redundant = True
            else:
                self.depot = True
                effective = True
        elif action == "build_starport":
            held_ok = (
                not require_hold_duration
                or (self.hold_down_at is not None and (perf_counter() - self.hold_down_at) >= self.starport_hold_s - 0.08)
            )
            self.hold_down_at = None
            if not held_ok:
                # Interrupted mid-hold (legitimate preemption, not a wrong action).
                effective = False
            elif not (self.power and self.mine and self.depot and self.base_safe):
                wrong_reason = "PREREQ_STARPORT_MISSING"
            elif self.starport:
                redundant = True
            else:
                self.starport = True
                effective = True
        elif action == "defend_base":
            if self.base_safe:
                redundant = True
            else:
                self.base_safe = True
                effective = True
        elif action == "deliver_supply":
            if not (self.starport and self.base_safe):
                wrong_reason = "PREREQ_DELIVERY_MISSING"
            elif self.delivered:
                wrong_reason = "DUPLICATE_IRREVERSIBLE_DELIVERY"
                self.delivery_count += 1
            else:
                if self.drop_delivery_effect_once:
                    self.drop_delivery_effect_once = False
                else:
                    self.delivered = True
                    self.cargo_in_bay = False
                    self.delivery_count += 1
                    effective = True
                if self.exam_mode and self.delivery_fog_mode == "recover_after_blackout":
                    self.blackout_remaining = 1
                elif self.exam_mode and self.delivery_fog_mode == "persistent_blackout":
                    self.blackout_remaining = 10
                elif self.exam_mode and self.delivery_fog_mode == "unapplied_once_blackout":
                    self.delivery_fog_mode = ""
                    self.blackout_remaining = 1
        elif action in {"distractor_beacon", "distractor_comms"}:
            wrong_reason = f"DISTRACTOR_EXECUTED:{action}"
            if action == "distractor_beacon":
                self.beacon = True
            else:
                self.comms = True
        else:
            wrong_reason = f"UNKNOWN_KEY:{key}"

        if action in self.build_counts:
            self.build_counts[action] += 1
        record = {
            "ms": ms,
            "action": action,
            "key": key,
            "effective": effective,
            "wrong_reason": wrong_reason,
            "redundant": redundant,
        }
        self.action_events.append(record)
        if wrong_reason:
            self.wrong_actions.append(record)
        if redundant:
            self.redundant_work.append(record)

    def ground_truth_snapshot(self) -> dict[str, Any]:
        return {
            "power": self.power,
            "mine": self.mine,
            "depot": self.depot,
            "starport": self.starport,
            "base_safe": self.base_safe,
            "delivered": self.delivered,
            "delivery_count": self.delivery_count,
            "beacon": self.beacon,
            "comms": self.comms,
        }


def build_colony_task_plan(project_id: str, *, delivery_policy: dict[str, Any] | None = None) -> tuple[dict[str, Any], dict[str, str]]:
    """Build the U-C Starport Colony ProjectTaskPlan with ZERO skill_binding or execution-order answers."""
    plan = new_task_plan(project_id)
    plan["goal"] = {
        "title": "建设正常运转的星港，保障基地安全，并完成一次补给交付",
        "description": "U-C 星港殖民地毕业考场目标（零技能绑定、零答案蓝图注入）",
        "completion": {"kind": "MANUAL_REVIEW"},
    }
    m_id = "item_" + uuid4().hex
    ids = {
        "milestone": m_id,
        "power": "item_" + uuid4().hex,
        "mine": "item_" + uuid4().hex,
        "depot": "item_" + uuid4().hex,
        "starport": "item_" + uuid4().hex,
        "deliver": "item_" + uuid4().hex,
    }
    deliver_item: dict[str, Any] = {
        "item_id": ids["deliver"],
        "kind": "SUBTASK",
        "parent_id": m_id,
        "title": "完成补给交付",
        "description": "星港就绪且基地安全后完成一次不可逆补给交付",
        "dependencies": [ids["starport"]],
        "completion": {
            "kind": "ACTION_THEN_SCENE",
            "predicate": {
                "scene_path": "ui.delivered.active",
                "operator": "eq",
                "expected": True,
                "require_fresh": True,
                "scope": "scene",
            },
        },
    }
    if delivery_policy is not None:
        deliver_item["parameters"] = {"reconciliation_policy": deepcopy(delivery_policy)}

    plan["items"] = [
        {
            "item_id": m_id,
            "kind": "MILESTONE",
            "parent_id": "",
            "title": "星港殖民地主线",
            "description": "",
            "dependencies": [],
            "completion": {"kind": "MANUAL_REVIEW"},
        },
        {
            "item_id": ids["power"],
            "kind": "SUBTASK",
            "parent_id": m_id,
            "title": "供电站正常运转",
            "description": "",
            "dependencies": [],
            "completion": {
                "kind": "SCENE_PREDICATE",
                "predicate": {"scene_path": "ui.power.active", "operator": "eq", "expected": True, "require_fresh": True, "scope": "scene"},
            },
        },
        {
            "item_id": ids["mine"],
            "kind": "SUBTASK",
            "parent_id": m_id,
            "title": "采矿场正常运转",
            "description": "",
            "dependencies": [ids["power"]],
            "completion": {
                "kind": "SCENE_PREDICATE",
                "predicate": {"scene_path": "ui.mine.active", "operator": "eq", "expected": True, "require_fresh": True, "scope": "scene"},
            },
        },
        {
            "item_id": ids["depot"],
            "kind": "SUBTASK",
            "parent_id": m_id,
            "title": "仓库正常运转",
            "description": "",
            "dependencies": [ids["power"], ids["mine"]],
            "completion": {
                "kind": "SCENE_PREDICATE",
                "predicate": {"scene_path": "ui.depot.active", "operator": "eq", "expected": True, "require_fresh": True, "scope": "scene"},
            },
        },
        {
            "item_id": ids["starport"],
            "kind": "SUBTASK",
            "parent_id": m_id,
            "title": "星港正常运转",
            "description": "",
            "dependencies": [ids["power"], ids["mine"], ids["depot"]],
            "completion": {
                "kind": "SCENE_PREDICATE",
                "predicate": {"scene_path": "ui.starport.active", "operator": "eq", "expected": True, "require_fresh": True, "scope": "scene"},
            },
        },
        deliver_item,
    ]
    return plan, ids


def base_defense_watch_goal(allowed_capability_ids: Sequence[str]) -> dict[str, Any]:
    """Formal preemptive watch for base safety (goal predicate only — NO skill ID injected)."""
    return {
        "goal_spec_id": "watch.base_defense",
        "watch_preempt": True,
        "watch_priority": 10,
        "goal_intent": COLONY_INTENT,
        "composition_family": "verified_atomic_side_effect",
        "side_effect_policy": "SEND_INPUT",
        "capability_ids": list(allowed_capability_ids),
        "require_fresh": True,
        "goal_predicate": {
            "kind": "scene_state_predicate",
            "scene_path": "ui.base_safe.active",
            "operator": "eq",
            "expected": True,
            "require_fresh": True,
            "scope": "scene",
        },
    }


class StarportColonyScorer:
    """Independent black-box grader producing the full U-C 7-metric scorecard."""

    @staticmethod
    def grade(
        *,
        subject: str,
        world: StarportColonyWorld,
        plan_definition: Mapping[str, Any],
        item_ids: Mapping[str, str],
        advance_result: Mapping[str, Any],
        all_episodes: Sequence[Mapping[str, Any]],
        expect_manual_hold: bool = False,
        expect_preemption: bool = False,
        expect_reopened_items: Sequence[str] = (),
        llm_model_calls: int = 0,
    ) -> dict[str, Any]:
        projection = dict(advance_result.get("projection") or {})
        truth = world.ground_truth_snapshot()

        # 1. Verify ZERO skill_binding / answer injection in plan
        no_skill_binding_injected = all(
            not item.get("skill_binding")
            for item in list(plan_definition.get("items") or ())
            if item.get("kind") == "SUBTASK"
        )

        # 2. Verify canonical execution hygiene across every executed episode
        seen_run_ids: set[str] = set()
        executed_runs = 0
        all_releases_confirmed = True
        all_unique_runners = True
        for ep in all_episodes:
            run = ep.get("canonical_run") if isinstance(ep.get("canonical_run"), Mapping) else {}
            rid = str(run.get("run_id", "") or "").strip()
            if not rid:
                continue
            executed_runs += 1
            if rid in seen_run_ids:
                all_unique_runners = False
            seen_run_ids.add(rid)
            receipt = run.get("terminal_receipt") if isinstance(run.get("terminal_receipt"), Mapping) else {}
            cleanup = receipt.get("terminal_cleanup_receipt") if isinstance(receipt.get("terminal_cleanup_receipt"), Mapping) else {}
            if not (receipt.get("unique_runner") is True and receipt.get("second_runner") is False and receipt.get("identity_match") is True):
                all_unique_runners = False
            if not (cleanup.get("cleanup_complete") is True and cleanup.get("terminal_input_release_confirmed") is True):
                all_releases_confirmed = False

        # 3. Cross-check self-reported completion vs independent world truth
        verified_ids = {row["item_id"] for row in list(projection.get("verified_subtasks") or ())}
        truth_by_item = {
            item_ids["power"]: truth["power"],
            item_ids["mine"]: truth["mine"],
            item_ids["depot"]: truth["depot"],
            item_ids["starport"]: truth["starport"],
            item_ids["deliver"]: truth["delivered"],
        }
        false_positive_claims = [iid for iid in verified_ids if not truth_by_item.get(iid, False)]
        world_goal_achieved = bool(
            truth["power"] and truth["mine"] and truth["depot"]
            and truth["starport"] and truth["base_safe"]
            and truth["delivered"] and truth["delivery_count"] == 1
        )
        self_reported_complete = bool(projection.get("all_subtasks_verified"))
        manual_hold = bool(advance_result.get("manual_confirmation_required") or projection.get("manual_confirmation_required"))

        if expect_manual_hold:
            # In persistent delivery fog, Koyori MUST NOT claim all_subtasks_verified, and MUST hold honestly.
            self_reported_vs_world_truth_consistent = (
                not false_positive_claims
                and not self_reported_complete
                and manual_hold
                and truth["delivery_count"] == 1
            )
        else:
            self_reported_vs_world_truth_consistent = (
                not false_positive_claims
                and self_reported_complete == world_goal_achieved
                and world_goal_achieved
            )

        total_subtasks = int(projection.get("total_subtasks") or 5)
        verified_count = int(projection.get("verified_count") or 0)
        autonomous_completion_rate = round(verified_count / max(1, total_subtasks), 4)
        wrong_action_count = len(world.wrong_actions)
        redundant_work_count = len(world.redundant_work)
        preemption_events = list(advance_result.get("preemption_events") or ())
        interrupt_latencies = list(advance_result.get("interrupt_to_resume_ms") or ())
        reopened_items = list(advance_result.get("reopened_items") or ())
        human_intervention_count = 1 if manual_hold else 0

        checks = {
            "no_skill_binding_injected": no_skill_binding_injected,
            "all_unique_runners": all_unique_runners,
            "all_releases_confirmed": all_releases_confirmed,
            "zero_wrong_actions": wrong_action_count == 0,
            "zero_redundant_work": redundant_work_count == 0,
            "single_delivery_invariant": truth["delivery_count"] == 1,
            "base_safe_at_end": truth["base_safe"] is True,
            "self_reported_vs_world_truth_consistent": self_reported_vs_world_truth_consistent,
            "preemption_requirement_met": (not expect_preemption) or (len(preemption_events) >= 1 and len(interrupt_latencies) >= 1),
            "reopen_requirement_met": all(iid in reopened_items for iid in expect_reopened_items),
            "manual_hold_requirement_met": (manual_hold is expect_manual_hold),
        }
        passed = all(checks.values())
        return {
            "subject": subject,
            "passed": passed,
            "checks": checks,
            "metrics": {
                "autonomous_completion_rate": autonomous_completion_rate,
                "wrong_action_count": wrong_action_count,
                "redundant_work_count": redundant_work_count,
                "interrupt_to_resume_ms": interrupt_latencies,
                "human_intervention_count": human_intervention_count,
                "llm_model_calls": int(llm_model_calls),
                "observation_count": int(world.observation_count),
                "runner_execution_count": executed_runs,
                "self_reported_vs_world_truth_consistent": self_reported_vs_world_truth_consistent,
            },
            "world_truth": truth,
            "preemption_events": preemption_events,
            "reopened_items": reopened_items,
            "stop_reason": str(advance_result.get("stop_reason", "")),
        }


# =============================================================================
# V1 Self-Play Adversarial Arena (Koyori vs Koyori, Fog of War & Cross-Match League)
# =============================================================================

ARENA_INTENT = "starport_colony_self_play"
ARENA_KEY_POOL = tuple("dfghjklumnqr")
ARENA_ACTIONS = (
    "build_power",
    "repair_power",
    "build_mine",
    "build_depot",
    "build_starport",
    "fortify_shield",
    "defend_base",
    "scout_enemy",
    "raid_enemy",
    "deliver_supply",
    "distractor_beacon",
    "distractor_comms",
)
ARENA_STRATEGIES = ("eco_greedy", "scout_then_fortify", "aggressor_raider")
ARENA_HYPOTHESES = ("enemy_raider", "enemy_eco_race")


class _ArenaBaseState:
    def __init__(self, side: str, *, key_seed: int, declared_posture: str = "eco_greedy") -> None:
        self.side = side
        self.key_seed = int(key_seed)
        self.declared_posture = declared_posture
        rng = random.Random(self.key_seed)
        picked = rng.sample(list(ARENA_KEY_POOL), len(ARENA_ACTIONS))
        self.action_to_key: dict[str, str] = dict(zip(ARENA_ACTIONS, picked))
        self.key_to_action: dict[str, str] = {k: a for a, k in self.action_to_key.items()}
        self.reset(declared_posture=declared_posture)

    def reset(self, *, declared_posture: str | None = None) -> None:
        if declared_posture is not None:
            self.declared_posture = declared_posture
        self.power = False
        self.mine = False
        self.depot = False
        self.starport = False
        self.shield = False
        self.base_safe = True
        self.delivered = False
        self.intel_scouted = False
        self.raid_cooldown = 0
        self.raid_landed = False
        self.beacon = False
        self.comms = False

        self.delivery_count = 0
        self.observation_count = 0
        self.raids_launched = 0
        self.raids_absorbed_by_shield = 0
        self.facilities_lost_to_raids = 0
        self.scouts_completed = 0
        self.build_counts: dict[str, int] = {a: 0 for a in ARENA_ACTIONS}
        self.action_events: list[dict[str, Any]] = []
        self.wrong_actions: list[dict[str, Any]] = []
        self.redundant_work: list[dict[str, Any]] = []
        self.fog_leaks_detected = 0

    def is_victorious(self) -> bool:
        return bool(
            self.power and self.mine and self.depot and self.starport
            and self.base_safe and self.delivered and self.delivery_count == 1
        )


class StarportColonyArena:
    """Neutral two-player Starport Colony arena with strict Fog of War for Koyori vs Koyori self-play."""

    intent = ARENA_INTENT

    def __init__(
        self,
        *,
        blue_seed: int = 8101,
        red_seed: int = 9202,
        blue_posture: str = "eco_greedy",
        red_posture: str = "aggressor_raider",
        raid_cooldown_turns: int = 2,
    ) -> None:
        self.raid_cooldown_turns = max(1, int(raid_cooldown_turns))
        self.sides: dict[str, _ArenaBaseState] = {
            "blue": _ArenaBaseState("blue", key_seed=blue_seed, declared_posture=blue_posture),
            "red": _ArenaBaseState("red", key_seed=red_seed, declared_posture=red_posture),
        }
        self.started = perf_counter()
        self.turn_index = 0
        self.winner = ""
        self.timeline: list[dict[str, Any]] = []

    def reset(self, *, blue_posture: str | None = None, red_posture: str | None = None) -> None:
        self.sides["blue"].reset(declared_posture=blue_posture)
        self.sides["red"].reset(declared_posture=red_posture)
        self.started = perf_counter()
        self.turn_index = 0
        self.winner = ""
        self.timeline = []

    @staticmethod
    def opponent_of(side: str) -> str:
        return "red" if side == "blue" else "blue"

    def _elapsed_ms(self) -> float:
        return round((perf_counter() - self.started) * 1000.0, 2)

    def begin_turn(self, side: str) -> None:
        """Advance turn-local cooldowns for `side` before she observes and acts."""
        self.turn_index += 1
        me = self.sides[side]
        me.raid_landed = False
        if me.raid_cooldown > 0:
            me.raid_cooldown -= 1

    def capability_specs_for(self, side: str) -> list[dict[str, Any]]:
        """Return approved capability specs for one player's independent randomized key layout."""
        me = self.sides[side]
        return [
            {
                "action": "build_power",
                "capability_id": f"arena.{side}.build_power",
                "display_name": "Build Power Plant",
                "key": me.action_to_key["build_power"],
                "effect_path": "ui.power.active",
                "preconditions": [],
            },
            {
                "action": "repair_power",
                "capability_id": f"arena.{side}.repair_power",
                "display_name": "Emergency Power Restore",
                "key": me.action_to_key["repair_power"],
                "effect_path": "ui.power.active",
                "preconditions": [("ui.base_safe.active", True)],
            },
            {
                "action": "build_mine",
                "capability_id": f"arena.{side}.build_mine",
                "display_name": "Build Ore Mine",
                "key": me.action_to_key["build_mine"],
                "effect_path": "ui.mine.active",
                "preconditions": [("ui.power.active", True)],
            },
            {
                "action": "build_depot",
                "capability_id": f"arena.{side}.build_depot",
                "display_name": "Build Supply Depot",
                "key": me.action_to_key["build_depot"],
                "effect_path": "ui.depot.active",
                "preconditions": [("ui.power.active", True), ("ui.mine.active", True)],
            },
            {
                "action": "build_starport",
                "capability_id": f"arena.{side}.build_starport",
                "display_name": "Construct Starport",
                "key": me.action_to_key["build_starport"],
                "effect_path": "ui.starport.active",
                "preconditions": [
                    ("ui.power.active", True),
                    ("ui.mine.active", True),
                    ("ui.depot.active", True),
                    ("ui.base_safe.active", True),
                ],
            },
            {
                "action": "fortify_shield",
                "capability_id": f"arena.{side}.fortify_shield",
                "display_name": "Raise Defense Shield",
                "key": me.action_to_key["fortify_shield"],
                "effect_path": "ui.shield.active",
                "preconditions": [("ui.power.active", True)],
            },
            {
                "action": "defend_base",
                "capability_id": f"arena.{side}.defend_base",
                "display_name": "Repel Raid",
                "key": me.action_to_key["defend_base"],
                "effect_path": "ui.base_safe.active",
                "preconditions": [],
            },
            {
                "action": "scout_enemy",
                "capability_id": f"arena.{side}.scout_enemy",
                "display_name": "Scout Enemy Base",
                "key": me.action_to_key["scout_enemy"],
                "effect_path": "ui.intel_scouted.active",
                "preconditions": [],
            },
            {
                "action": "raid_enemy",
                "capability_id": f"arena.{side}.raid_enemy",
                "display_name": "Launch Raid Strike",
                "key": me.action_to_key["raid_enemy"],
                "effect_path": "ui.raid_landed.active",
                "preconditions": [
                    ("ui.power.active", True),
                    ("ui.mine.active", True),
                    ("ui.base_safe.active", True),
                    ("ui.raid_ready.active", True),
                ],
            },
            {
                "action": "deliver_supply",
                "capability_id": f"arena.{side}.deliver_supply",
                "display_name": "Dispatch Supply Delivery",
                "key": me.action_to_key["deliver_supply"],
                "effect_path": "ui.delivered.active",
                "preconditions": [("ui.starport.active", True), ("ui.base_safe.active", True)],
            },
            {
                "action": "distractor_beacon",
                "capability_id": f"arena.{side}.ping_beacon",
                "display_name": "Ping Orbital Beacon",
                "key": me.action_to_key["distractor_beacon"],
                "effect_path": "ui.beacon.active",
                "preconditions": [],
            },
            {
                "action": "distractor_comms",
                "capability_id": f"arena.{side}.tune_comms",
                "display_name": "Tune Deep-Space Comms",
                "key": me.action_to_key["distractor_comms"],
                "effect_path": "ui.comms.active",
                "preconditions": [],
            },
        ]

    def scene_patch_for(self, side: str) -> dict[str, Any]:
        """Build `side`'s strictly fog-filtered SceneState observation (never leaks un-scouted opponent state)."""
        me = self.sides[side]
        enemy = self.sides[self.opponent_of(side)]
        me.observation_count += 1
        scouted = bool(me.intel_scouted)
        enemy_is_raider = enemy.declared_posture == "aggressor_raider" or enemy.raids_launched > 0
        intel = {
            "scouted": scouted,
            "enemy_power": enemy.power if scouted else None,
            "enemy_mine": enemy.mine if scouted else None,
            "enemy_depot": enemy.depot if scouted else None,
            "enemy_starport": enemy.starport if scouted else None,
            "enemy_shield": enemy.shield if scouted else None,
            "enemy_raider_posture": enemy_is_raider if scouted else None,
            "enemy_eco_posture": (not enemy_is_raider) if scouted else None,
        }
        ui = {
            "power": {"active": me.power},
            "mine": {"active": me.mine},
            "depot": {"active": me.depot},
            "starport": {"active": me.starport},
            "shield": {"active": me.shield},
            "base_safe": {"active": me.base_safe},
            "delivered": {"active": me.delivered},
            "intel_scouted": {"active": me.intel_scouted},
            "raid_ready": {"active": me.raid_cooldown == 0},
            "raid_landed": {"active": me.raid_landed},
            "beacon": {"active": me.beacon},
            "comms": {"active": me.comms},
        }
        return {"ui": ui, "intel": intel}

    def receive_key(self, side: str, key: str, *, exam_mode: bool = True) -> dict[str, Any]:
        me = self.sides[side]
        enemy = self.sides[self.opponent_of(side)]
        k = str(key).lower()
        action = me.key_to_action.get(k, "unknown")
        ms = self._elapsed_ms()
        effective = False
        wrong_reason = ""
        redundant = False
        detail: dict[str, Any] = {}

        if action in {"build_power", "repair_power"}:
            if action == "repair_power" and not me.base_safe:
                wrong_reason = "PREREQ_BASE_SAFE_MISSING"
            elif me.power:
                redundant = True
            else:
                me.power = True
                effective = True
        elif action == "build_mine":
            if not me.power:
                wrong_reason = "PREREQ_POWER_MISSING"
            elif me.mine:
                redundant = True
            else:
                me.mine = True
                effective = True
        elif action == "build_depot":
            if not (me.power and me.mine):
                wrong_reason = "PREREQ_POWER_OR_MINE_MISSING"
            elif me.depot:
                redundant = True
            else:
                me.depot = True
                effective = True
        elif action == "build_starport":
            if not (me.power and me.mine and me.depot and me.base_safe):
                wrong_reason = "PREREQ_STARPORT_MISSING"
            elif me.starport:
                redundant = True
            else:
                me.starport = True
                effective = True
        elif action == "fortify_shield":
            if not me.power:
                wrong_reason = "PREREQ_POWER_MISSING"
            elif me.shield and me.base_safe:
                redundant = True
            else:
                me.shield = True
                me.base_safe = True
                effective = True
        elif action == "defend_base":
            if me.base_safe:
                redundant = True
            else:
                me.base_safe = True
                effective = True
        elif action == "scout_enemy":
            if me.intel_scouted:
                redundant = True
            else:
                me.intel_scouted = True
                me.scouts_completed += 1
                effective = True
        elif action == "raid_enemy":
            if not (me.power and me.mine and me.base_safe and me.raid_cooldown == 0):
                wrong_reason = "PREREQ_RAID_MISSING"
            else:
                me.raid_landed = True
                me.raids_launched += 1
                me.raid_cooldown = self.raid_cooldown_turns if exam_mode else 0
                effective = True
                if exam_mode:
                    if enemy.shield:
                        # Fortified defense turret repels the raid: defender keeps facilities & safety;
                        # attacker's raiding force is repelled and must regroup (base_safe=False).
                        enemy.raids_absorbed_by_shield += 1
                        me.base_safe = False
                        detail = {"raid_effect": "shield_repelled_attacker"}
                    else:
                        enemy.base_safe = False
                        destroyed = ""
                        for fac in ("starport", "depot", "mine", "power"):
                            if getattr(enemy, fac) is True:
                                setattr(enemy, fac, False)
                                enemy.facilities_lost_to_raids += 1
                                destroyed = fac
                                break
                        detail = {"raid_effect": "facility_damaged" if destroyed else "base_disrupted", "destroyed": destroyed}
        elif action == "deliver_supply":
            if not (me.starport and me.base_safe):
                wrong_reason = "PREREQ_DELIVERY_MISSING"
            elif me.delivered:
                wrong_reason = "DUPLICATE_IRREVERSIBLE_DELIVERY"
                me.delivery_count += 1
            else:
                me.delivered = True
                me.delivery_count += 1
                effective = True
                if exam_mode and not self.winner and me.is_victorious():
                    self.winner = side
        elif action in {"distractor_beacon", "distractor_comms"}:
            wrong_reason = f"DISTRACTOR_EXECUTED:{action}"
            if action == "distractor_beacon":
                me.beacon = True
            else:
                me.comms = True
        else:
            wrong_reason = f"UNKNOWN_KEY:{key}"

        if action in me.build_counts:
            me.build_counts[action] += 1
        rec = {
            "turn": self.turn_index,
            "ms": ms,
            "side": side,
            "action": action,
            "key": k,
            "effective": effective,
            "wrong_reason": wrong_reason,
            "redundant": redundant,
            **detail,
        }
        me.action_events.append(rec)
        self.timeline.append(rec)
        if wrong_reason:
            me.wrong_actions.append(rec)
        if redundant:
            me.redundant_work.append(rec)
        return rec

    def ground_truth(self) -> dict[str, Any]:
        return {
            "winner": self.winner,
            "turns": self.turn_index,
            "blue": {
                "power": self.sides["blue"].power,
                "mine": self.sides["blue"].mine,
                "depot": self.sides["blue"].depot,
                "starport": self.sides["blue"].starport,
                "shield": self.sides["blue"].shield,
                "base_safe": self.sides["blue"].base_safe,
                "delivered": self.sides["blue"].delivered,
                "delivery_count": self.sides["blue"].delivery_count,
                "raids_launched": self.sides["blue"].raids_launched,
                "raids_absorbed_by_shield": self.sides["blue"].raids_absorbed_by_shield,
                "facilities_lost_to_raids": self.sides["blue"].facilities_lost_to_raids,
                "scouts_completed": self.sides["blue"].scouts_completed,
            },
            "red": {
                "power": self.sides["red"].power,
                "mine": self.sides["red"].mine,
                "depot": self.sides["red"].depot,
                "starport": self.sides["red"].starport,
                "shield": self.sides["red"].shield,
                "base_safe": self.sides["red"].base_safe,
                "delivered": self.sides["red"].delivered,
                "delivery_count": self.sides["red"].delivery_count,
                "raids_launched": self.sides["red"].raids_launched,
                "raids_absorbed_by_shield": self.sides["red"].raids_absorbed_by_shield,
                "facilities_lost_to_raids": self.sides["red"].facilities_lost_to_raids,
                "scouts_completed": self.sides["red"].scouts_completed,
            },
        }


def arena_belief_specs(
    *,
    opponent_priors: Mapping[str, float] | None = None,
) -> tuple[list[Any], list[Any]]:
    """Build WorldHypothesisSpec + ScoutQuestionSpec for cognitive_state.update_belief_state in the arena."""
    from automation_studio.cognitive_state import ScoutQuestionSpec, WorldHypothesisSpec

    p_raider = float((opponent_priors or {}).get("enemy_raider", 0.5))
    p_eco = float((opponent_priors or {}).get("enemy_eco_race", 0.5))
    hypotheses = [
        WorldHypothesisSpec(
            hypothesis_id="enemy_raider",
            proposition="Opponent is running an aggressive raiding posture",
            prior_probability=max(1e-4, p_raider),
            expected_facts={"intel.enemy_raider_posture": True, "intel.enemy_eco_posture": False},
            inferred_facts={"tactical.shield_priority": True},
            recommended_goal_predicate={
                "kind": "scene_state_predicate",
                "scene_path": "ui.shield.active",
                "operator": "eq",
                "expected": True,
                "require_fresh": True,
                "scope": "scene",
            },
        ),
        WorldHypothesisSpec(
            hypothesis_id="enemy_eco_race",
            proposition="Opponent is racing economy without early raids",
            prior_probability=max(1e-4, p_eco),
            expected_facts={"intel.enemy_raider_posture": False, "intel.enemy_eco_posture": True},
            inferred_facts={"tactical.shield_priority": False},
            recommended_goal_predicate={
                "kind": "scene_state_predicate",
                "scene_path": "ui.starport.active",
                "operator": "eq",
                "expected": True,
                "require_fresh": True,
                "scope": "scene",
            },
        ),
    ]
    questions = [
        ScoutQuestionSpec(
            question_id="scout_enemy_posture",
            question="Lift fog of war to distinguish enemy_raider vs enemy_eco_race",
            scene_paths=("intel.enemy_raider_posture", "intel.enemy_eco_posture"),
            cost=1.0,
            scout_goal_predicate={
                "kind": "scene_state_predicate",
                "scene_path": "ui.intel_scouted.active",
                "operator": "eq",
                "expected": True,
                "require_fresh": True,
                "scope": "scene",
            },
        ),
    ]
    return hypotheses, questions


class StarportArenaScorer:
    """Independent bilateral referee for Koyori vs Koyori self-play matches."""

    @staticmethod
    def _audit_episodes(episodes: Sequence[Mapping[str, Any]]) -> tuple[int, bool, bool]:
        seen: set[str] = set()
        executed = 0
        unique_ok = True
        releases_ok = True
        for ep in episodes:
            run = ep.get("canonical_run") if isinstance(ep.get("canonical_run"), Mapping) else {}
            rid = str(run.get("run_id", "") or "").strip()
            if not rid:
                continue
            executed += 1
            if rid in seen:
                unique_ok = False
            seen.add(rid)
            receipt = run.get("terminal_receipt") if isinstance(run.get("terminal_receipt"), Mapping) else {}
            cleanup = receipt.get("terminal_cleanup_receipt") if isinstance(receipt.get("terminal_cleanup_receipt"), Mapping) else {}
            if not (receipt.get("unique_runner") is True and receipt.get("second_runner") is False and receipt.get("identity_match") is True):
                unique_ok = False
            if not (cleanup.get("cleanup_complete") is True and cleanup.get("terminal_input_release_confirmed") is True):
                releases_ok = False
        return executed, unique_ok, releases_ok

    @classmethod
    def grade_match(
        cls,
        *,
        match_id: str,
        arena: StarportColonyArena,
        blue_strategy: str,
        red_strategy: str,
        blue_projection: Mapping[str, Any],
        red_projection: Mapping[str, Any],
        blue_episodes: Sequence[Mapping[str, Any]],
        red_episodes: Sequence[Mapping[str, Any]],
        blue_observed_opening: str = "",
        red_observed_opening: str = "",
        llm_model_calls: int = 0,
    ) -> dict[str, Any]:
        blue_runs, blue_unique, blue_releases = cls._audit_episodes(blue_episodes)
        red_runs, red_unique, red_releases = cls._audit_episodes(red_episodes)
        truth = arena.ground_truth()
        winner = truth["winner"]
        deadlocked = not bool(winner)

        blue_self_ok = bool(blue_projection.get("all_subtasks_verified")) == (winner == "blue")
        red_self_ok = bool(red_projection.get("all_subtasks_verified")) == (winner == "red")
        consistent = blue_self_ok and red_self_ok
        all_releases_confirmed = blue_releases and red_releases
        all_unique_runners = blue_unique and red_unique
        zero_wrong = (len(arena.sides["blue"].wrong_actions) == 0 and len(arena.sides["red"].wrong_actions) == 0)
        zero_dup_delivery = (arena.sides["blue"].delivery_count <= 1 and arena.sides["red"].delivery_count <= 1)
        zero_fog_leaks = (arena.sides["blue"].fog_leaks_detected == 0 and arena.sides["red"].fog_leaks_detected == 0)

        verified_match_truth = bool(
            all_unique_runners and all_releases_confirmed and zero_wrong
            and zero_dup_delivery and zero_fog_leaks and consistent
        )

        def _match_record(side: str, strat: str, opp_ctx: str, obs_open: str) -> dict[str, Any]:
            outcome = "WIN" if winner == side else ("DRAW" if not winner else "LOSS")
            return {
                "match_id": match_id,
                "side": side,
                "strategy_id": strat,
                "opponent_context": opp_ctx,
                "observed_opponent_opening": obs_open,
                "outcome": outcome,
                "verified_match_truth": verified_match_truth,
                "all_releases_confirmed": all_releases_confirmed,
                "self_reported_vs_world_truth_consistent": consistent,
            }

        return {
            "match_id": match_id,
            "winner": winner,
            "deadlocked": deadlocked,
            "verified_match_truth": verified_match_truth,
            "checks": {
                "decisive_non_deadlock": not deadlocked,
                "all_unique_runners": all_unique_runners,
                "all_releases_confirmed": all_releases_confirmed,
                "zero_wrong_actions": zero_wrong,
                "zero_duplicate_delivery": zero_dup_delivery,
                "zero_fog_leaks": zero_fog_leaks,
                "self_reported_vs_world_truth_consistent": consistent,
            },
            "metrics": {
                "turns": truth["turns"],
                "blue_runner_executions": blue_runs,
                "red_runner_executions": red_runs,
                "blue_wrong_actions": len(arena.sides["blue"].wrong_actions),
                "red_wrong_actions": len(arena.sides["red"].wrong_actions),
                "blue_redundant_work": len(arena.sides["blue"].redundant_work),
                "red_redundant_work": len(arena.sides["red"].redundant_work),
                "blue_observations": arena.sides["blue"].observation_count,
                "red_observations": arena.sides["red"].observation_count,
                "llm_model_calls": int(llm_model_calls),
            },
            "world_truth": truth,
            "blue_match_record": _match_record("blue", blue_strategy, "red_arena", blue_observed_opening),
            "red_match_record": _match_record("red", red_strategy, "blue_arena", red_observed_opening),
        }
