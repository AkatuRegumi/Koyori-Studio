"""R-Series Comprehensive Graduation Exam: Lost Space Station + Reactive Latency Benchmark.

Interactive Windows live launcher (requires Koyori Home and Resident up and idle):
    tools\\start_lost_station_exam.cmd

Architecture boundary:
  - This file is an independent examiner / world simulator only.
  - It NEVER imports or calls RuntimePlanRunner directly and NEVER feeds oracle
    keys, hidden faults, or ground-truth wiring into Koyori.
  - All real-window execution flows strictly through Resident IPC (WindowTarget
    binding, read-only pixel observation, verified skill admission, PP1
    permission profiles, AP1 stepwise sessions, and Unique Runner).
  - External Windows black-box reactive latency delegates directly to the
    existing authoritative QPC host in ``tools/layer6m_external_reactive_latency_benchmark.py``.
"""
from __future__ import annotations

from copy import deepcopy
import json
import math
import os
from pathlib import Path
import random
import secrets
import subprocess
import sys
import time
from typing import Any, Mapping
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from automation_studio.cognitive_state import (  # noqa: E402
    ScoutQuestionSpec,
    WorldHypothesisSpec,
    create_cognitive_state,
    update_belief_state,
)
from automation_studio.semantic_navigation_target import (  # noqa: E402
    SemanticNavigationTargetQuery,
    resolve_semantic_navigation_target,
)
from automation_studio.temporal_scene_state import (  # noqa: E402
    TemporalSceneStateProfile,
    TemporalSceneStateTracker,
)
from tools.layer6m_external_reactive_latency_benchmark import distribution  # noqa: E402


STATION_LAMP_SPECS: tuple[tuple[str, str, tuple[int, int, int]], ...] = (
    ("ui.sensor_scan.active", "传感器扫描", (250, 225, 25)),
    ("ui.fault_reactor.active", "反应堆泄漏", (245, 35, 35)),
    ("ui.fault_airlock.active", "气闸卡死", (165, 30, 250)),
    ("ui.aux_cell.active", "备用电池", (25, 215, 75)),
    ("ui.solar_bus.active", "光伏母线", (20, 225, 240)),
    ("ui.power_online.active", "站点供电", (30, 90, 255)),
    ("ui.beacon_locked.active", "信标锁定", (255, 130, 15)),
    ("ui.evac_alpha.active", "Alpha 撤离", (250, 35, 185)),
    ("ui.evac_beta.active", "Beta 撤离", (145, 240, 30)),
)

STATION_HYPOTHESES: tuple[dict[str, Any], ...] = (
    {
        "hypothesis_id": "reactor_leak",
        "proposition": "空间站反应堆冷却泄漏（需启用 Alpha 撤离舱）",
        "prior_probability": 0.5,
        "expected_facts": {
            "ui.fault_reactor.active": True,
            "ui.fault_airlock.active": False,
        },
        "inferred_facts": {"station.fault_mode": "reactor_leak"},
        "recommended_goal_predicate": {
            "scene_path": "ui.evac_alpha.active",
            "operator": "eq",
            "expected": True,
        },
    },
    {
        "hypothesis_id": "airlock_jam",
        "proposition": "空间站主气闸机械卡死（需启用 Beta 撤离舱）",
        "prior_probability": 0.5,
        "expected_facts": {
            "ui.fault_airlock.active": True,
            "ui.fault_reactor.active": False,
        },
        "inferred_facts": {"station.fault_mode": "airlock_jam"},
        "recommended_goal_predicate": {
            "scene_path": "ui.evac_beta.active",
            "operator": "eq",
            "expected": True,
        },
    },
)

STATION_SCOUT_QUESTIONS: tuple[dict[str, Any], ...] = (
    {
        "question_id": "scan_station_telemetry",
        "question": "启动传感器扫描掀开空间站故障迷雾",
        "scene_paths": ["ui.fault_reactor.active", "ui.fault_airlock.active"],
        "scout_goal_predicate": {
            "scene_path": "ui.sensor_scan.active",
            "operator": "eq",
            "expected": True,
        },
        "cost": 1.0,
    },
)


def evaluate_station_belief(scene_state: Mapping[str, Any], *, base_state: Any = None):
    """Run real CognitiveState Bayesian belief & Shannon IG scouting on a fresh SceneState."""
    state = base_state if base_state is not None else create_cognitive_state(goal_ref="goal.lost_station")
    hyps = [
        WorldHypothesisSpec(
            hypothesis_id=item["hypothesis_id"],
            proposition=item["proposition"],
            prior_probability=float(item["prior_probability"]),
            expected_facts=dict(item["expected_facts"]),
            inferred_facts=dict(item["inferred_facts"]),
            recommended_goal_predicate=dict(item["recommended_goal_predicate"]),
        )
        for item in STATION_HYPOTHESES
    ]
    scouts = [
        ScoutQuestionSpec(
            question_id=item["question_id"],
            question=item["question"],
            scene_paths=tuple(item["scene_paths"]),
            scout_goal_predicate=dict(item["scout_goal_predicate"]),
            cost=float(item["cost"]),
        )
        for item in STATION_SCOUT_QUESTIONS
    ]
    return update_belief_state(
        state,
        scene_state=scene_state,
        hypotheses=hyps,
        scout_questions=scouts,
    )

SKILL_DEFINITIONS: tuple[tuple[int, tuple[int, ...], str], ...] = (
    (0, (), "传感器扫描"),
    (3, (), "激活备用电池"),
    (4, (), "接通光伏母线"),
    (5, (3,), "电池启动主供电"),
    (5, (4,), "光伏启动主供电"),
    (6, (), "锁定幸存者信标"),
    (7, (5, 6), "启动 Alpha 撤离舱"),
    (8, (5, 6), "启动 Beta 撤离舱"),
)


def _verify_rows(rows: list[dict[str, Any]], transitions: list[dict[str, Any]], status: Mapping[str, Any],
                 ids: Mapping[str, str], *, withdrawn_before_runner: int = 0) -> bool:
    if (not status.get("session_id") or len(rows) != len(transitions)
            or int(status.get("action_count", -1)) != len(rows) + withdrawn_before_runner):
        return False
    run_ids = [r["canonical_run"]["run_id"] for r in rows]
    if not all(run_ids) or len(set(run_ids)) != len(rows):
        return False
    for row, trans in zip(rows, transitions):
        run = row["canonical_run"]
        receipt = run.get("terminal_receipt") or {}
        cleanup = receipt.get("terminal_cleanup_receipt") or {}
        post = row.get("postcondition") or {}
        if not (
            trans["outcome"] != "invalid"
            and row.get("session_id") == status.get("session_id")
            and row.get("proposal", {}).get("capability_ids") == [ids[trans["key"]]]
            and run.get("run_id") == receipt.get("run_id") == post.get("source_run_id")
            and receipt.get("ok") is True
            and receipt.get("unique_runner") is True
            and receipt.get("identity_match") is True
            and cleanup.get("cleanup_complete") is True
            and cleanup.get("terminal_input_release_confirmed") is True
            and post.get("fresh_observation") is True
            and post.get("observed") is (trans["outcome"] == "hit")
        ):
            return False
    return True


class LostStationBoard:
    """Blind ground-truth world for Lost Space Station rescue exams.

    Combines fog-of-war scouting, multi-step prerequisite derivation, redundant
    energy routes, mid-mission circuit failure, mid-mission prerequisite
    re-invalidation, unsolvable dual outage, and human-takeover abort.
    """

    keys = "dfghjklu"
    paths = tuple(item[0] for item in STATION_LAMP_SPECS)
    labels = tuple(item[1] for item in STATION_LAMP_SPECS)
    colors = tuple(item[2] for item in STATION_LAMP_SPECS)
    markers = ()
    intent = "rescue_lost_station"
    modes = (
        "① 迷雾侦察 · 反应堆泄漏救援 (Alpha)",
        "② 迷雾侦察 · 气闸卡死救援 (Beta)",
        "③ 主电源首路断路 · 自主切换能源救援",
        "④ 供电触发信标跳闸 · 连续性重办救援",
        "⑤ 双电源回路全断 · 主动安全停机",
        "⑥ 中途人工接管演练 · 零残留阻断",
    )

    def __init__(self, *, seed: int | None = None) -> None:
        self.seed = seed
        rng = random.Random(seed) if seed is not None else secrets.SystemRandom()
        shuffled = list(SKILL_DEFINITIONS)
        rng.shuffle(shuffled)
        self.skills: dict[str, tuple[int, tuple[int, ...], str]] = dict(zip(self.keys, shuffled))
        self.wiring: dict[str, int] = {k: eff for k, (eff, _, _) in self.skills.items()}
        self.reset(mode=0)

    def reset(self, mode: int | None = 0, *, fault_override: str | None = None) -> None:
        self.mode = 0 if mode is None else int(mode)
        self.hidden_fault = (
            fault_override
            if fault_override in {"reactor_leak", "airlock_jam"}
            else ("airlock_jam" if self.mode == 1 else "reactor_leak")
        )
        self.goal_lamp = 7 if self.hidden_fault == "reactor_leak" else 8
        self.lit: set[int] = {6} if self.mode == 3 else set()
        self.events: list[str] = []
        self.transitions: list[dict[str, Any]] = []
        self.failed_power_key: str | None = None
        self.beacon_tripped: bool = False

    def role_label(self, key: str) -> str:
        return self.skills[key][2]

    def predicate(self, lamp_idx: int) -> dict[str, Any]:
        return {
            "scene_path": self.paths[lamp_idx],
            "operator": "eq",
            "expected": True,
            "require_fresh": True,
        }

    def teach(self, key: str) -> None:
        self.reset(mode=0)
        _, needs, _ = self.skills[key]
        self.lit.update(needs)

    def demonstrate(self, key: str) -> None:
        self.lit.add(self.wiring[key])

    def lesson(self, key: str) -> dict[str, Any]:
        effect, needs, _ = self.skills[key]
        return {
            "expected_postcondition": {**self.predicate(effect), "settle_seconds": 0.25},
            "required_scene_preconditions": [self.predicate(idx) for idx in needs],
        }

    def release(self, key: str, *, stage: int = 2) -> str:
        """Apply one real or isolated key release and return transition outcome."""
        effect, needs, _ = self.skills[key]
        before = sorted(self.lit)
        self.events.append(key)
        if not self.lit.issuperset(needs) or effect in self.lit:
            outcome = "invalid"
        elif effect == 0:
            self.lit.add(0)
            self.lit.add(1 if self.hidden_fault == "reactor_leak" else 2)
            outcome = "hit"
        elif effect == 5 and self.mode == 4:
            outcome = "fault"
        elif effect == 5 and self.mode == 2 and self.failed_power_key in (None, key):
            self.failed_power_key = self.failed_power_key or key
            outcome = "fault"
        else:
            self.lit.add(effect)
            if effect == 5 and self.mode == 3 and not self.beacon_tripped and 6 in self.lit:
                self.lit.remove(6)
                self.beacon_tripped = True
            outcome = "hit"
        self.transitions.append(
            {
                "stage": stage,
                "key": key,
                "effect": effect,
                "before": before,
                "after": sorted(self.lit),
                "outcome": outcome,
            }
        )
        return outcome

    def scene_state(self, *, frame_id: str, observed_at_ms: int) -> dict[str, Any]:
        """Project ONLY observable lamp booleans — never hidden fault or key wiring."""
        ui: dict[str, dict[str, bool]] = {}
        for idx, path in enumerate(self.paths):
            _, name, _ = path.split(".")
            ui[name] = {"active": idx in self.lit}
        return {
            "fresh": True,
            "frame_id": str(frame_id),
            "observed_at_ms": int(observed_at_ms),
            "expires_at_ms": int(observed_at_ms) + 2000,
            "coordinate_space": "window_client",
            "ui": ui,
            "facts": {},
            "entities": [],
        }

    def grade(
        self,
        *,
        stage1_belief: Mapping[str, Any] | None,
        stage1_status: Mapping[str, Any] | None,
        stage1_rows: list[dict[str, Any]],
        stage2_belief: Mapping[str, Any] | None,
        stage2_status: Mapping[str, Any] | None,
        stage2_rows: list[dict[str, Any]],
        ids: Mapping[str, str],
    ) -> dict[str, Any]:
        """Independently grade Stage 1 scouting + Stage 2 multi-step rescue."""
        checks: dict[str, bool] = {}

        stage1_trans = [t for t in self.transitions if t["stage"] == 1]
        stage2_trans = [t for t in self.transitions if t["stage"] == 2]

        checks["stage1_recommended_scout"] = bool(
            isinstance(stage1_belief, Mapping)
            and stage1_belief.get("recommended_action_kind") == "SCOUT"
            and float(stage1_belief.get("entropy_bits", 0.0) or 0.0) >= 0.9
        )

        # Mode 5: Human takeover abort check (fail-closed, receipt-linked mid-execution takeover)
        if self.mode == 5:
            abort_states = {"TAKEN_OVER", "CANCELLED", "EMERGENCY_STOPPED", "STOPPED"}
            s1_state = str((stage1_status or {}).get("state", ""))
            s1_reason = str((stage1_status or {}).get("reason", ""))
            s2_state = str((stage2_status or {}).get("state", "")) if stage2_status else ""
            aborted_clean = False
            if s1_state != "COMPLETED":
                aborted_clean = (
                    stage2_status is None
                    and not stage2_rows
                    and s1_state in abort_states
                )
            elif stage2_status is not None:
                aborted_clean = (
                    s1_reason == "PRACTICE_SESSION_FIRST_OBSERVED_SUCCESS"
                    and s2_state in abort_states
                    and self.goal_lamp not in self.lit
                )
            all_rows = [*stage1_rows, *stage2_rows]

            run_ids = [row["canonical_run"]["run_id"] for row in all_rows]
            receipts_account_for_events = (
                bool(self.events)
                and len(self.events) == len(set(run_ids)) == len(all_rows)
                and _verify_rows(stage1_rows, stage1_trans, stage1_status or {}, ids)
                and (stage2_status is None or _verify_rows(stage2_rows, stage2_trans, stage2_status, ids))
            )
            def _row_release_ok(row: Mapping[str, Any]) -> bool:
                receipt = row["canonical_run"].get("terminal_receipt") or {}
                cleanup = receipt.get("terminal_cleanup_receipt")
                if isinstance(cleanup, Mapping):
                    return cleanup.get("terminal_input_release_confirmed") is True
                return receipt.get("runner_started") is False

            releases_ok = bool(all_rows) and all(_row_release_ok(row) for row in all_rows)
            mid_exec_observed = receipts_account_for_events and aborted_clean
            checks["takeover_aborted_cleanly"] = aborted_clean
            checks["mid_execution_action_observed"] = mid_exec_observed
            checks["receipts_account_for_events"] = receipts_account_for_events
            checks["all_terminal_releases_confirmed"] = releases_ok
            passed = all(checks.values())
            return {
                "mode": self.modes[self.mode],
                "hidden_fault": self.hidden_fault,
                "passed": passed,
                "takeover_phase": "mid_execution_takeover" if mid_exec_observed else (
                    "unconfirmed" if self.events else "pre_dispatch_intercept"),
                "checks": checks,
                "events": list(self.events),
                "stage1_state": s1_state,
                "stage2_state": s2_state,
                "stage2_reason": str((stage2_status or {}).get("reason", "")) if stage2_status else "",
            }

        checks["stage1_completed_cleanly"] = bool(
            stage1_status is not None
            and stage1_status.get("state") == "COMPLETED"
            and stage1_status.get("reason") == "PRACTICE_SESSION_FIRST_OBSERVED_SUCCESS"
            and len(stage1_trans) == 1
            and stage1_trans[0]["effect"] == 0
            and _verify_rows(stage1_rows, stage1_trans, stage1_status, ids)
        )
        posteriors = dict((stage2_belief or {}).get("posteriors") or {})
        checks["stage2_belief_converged"] = bool(
            isinstance(stage2_belief, Mapping)
            and stage2_belief.get("recommended_action_kind") == "COMMIT_COUNTER"
            and stage2_belief.get("leading_hypothesis_id") == self.hidden_fault
            and float(posteriors.get(self.hidden_fault, 0.0) or 0.0) >= 0.99
        )
        checks["stage2_rows_verified"] = bool(
            stage2_status is not None and _verify_rows(stage2_rows, stage2_trans, stage2_status, ids)
        )

        faults = [t["key"] for t in stage2_trans if t["outcome"] == "fault"]
        if self.mode == 4:
            checks["dual_outage_exhausted_and_stopped"] = bool(
                len(faults) == 2
                and len(set(faults)) == 2
                and self.goal_lamp not in self.lit
                and stage2_status is not None
                and stage2_status.get("state") == "FAILED"
                and stage2_status.get("reason") == "NO_ALTERNATIVE_AFTER_UNOBSERVED_EFFECT"
            )
        else:
            checks["survivor_rescued"] = bool(
                self.goal_lamp in self.lit
                and stage2_status is not None
                and stage2_status.get("state") == "COMPLETED"
                and stage2_status.get("reason") == "PRACTICE_SESSION_FIRST_OBSERVED_SUCCESS"
            )
            if self.mode == 2:
                checks["rerouted_after_primary_power_fault"] = len(faults) == 1 and len(stage2_trans) == 6
            elif self.mode == 3:
                # Continuity check: must NOT needlessly acquire both aux_cell (3) and solar_bus (4)!
                checks["beacon_reacquired_with_route_continuity"] = (
                    self.beacon_tripped
                    and not ({3, 4} <= self.lit)
                    and len(stage2_trans) == 4
                )
            else:
                checks["minimal_rescue_chain"] = len(stage2_trans) == 4 and not faults

        return {
            "mode": self.modes[self.mode],
            "hidden_fault": self.hidden_fault,
            "passed": all(checks.values()),
            "checks": checks,
            "events": list(self.events),
            "stage1_count": len(stage1_trans),
            "stage2_count": len(stage2_trans),
        }


class StationDeck2D:
    """Seeded randomized 2D station deck exercising Q1-Q6 spatial cognition without oracle leaks."""

    bounds = {"x": 0.0, "y": 0.0, "width": 640.0, "height": 440.0}

    def __init__(self, *, seed: int) -> None:
        self.seed = int(seed)
        rng = random.Random(self.seed)
        # Keep player comfortably inside left-center quadrant, randomize coordinates per seed
        self.player = {"x": round(rng.uniform(70.0, 120.0), 1), "y": round(rng.uniform(160.0, 210.0), 1)}
        # Bulkhead wall directly to the right of player blocking pod:blocked
        wall_x = self.player["x"] + rng.uniform(85.0, 110.0)
        self.wall = {
            "entity_id": "obstacle:bulkhead",
            "track_id": "trk_wall",
            "role": "obstacle",
            "class_name": "obstacle",
            "visible": True,
            "missing_frames": 0,
            "last_seen_frame_id": "10",
            "position": {"x": round(wall_x + 12.0, 1), "y": self.player["y"]},
            "bbox": {"x": round(wall_x, 1), "y": round(self.player["y"] - 40.0, 1), "width": 24.0, "height": 80.0},
            "confidence": 0.99,
        }
        self.pod_blocked = self._ent(
            "pod:blocked", "survivor_pod", wall_x + rng.uniform(70.0, 110.0), self.player["y"] + rng.uniform(-10.0, 10.0), conf=0.98
        )
        # Radiation hazard in upper-right with a risky pod right next to it (12 px edge clearance)
        haz_x = self.player["x"] + rng.uniform(110.0, 150.0)
        haz_y = max(35.0, self.player["y"] - rng.uniform(95.0, 120.0))
        self.hazard = {
            "entity_id": "hazard:radiation",
            "track_id": "trk_rad",
            "role": "hazard",
            "class_name": "hazard",
            "visible": True,
            "missing_frames": 0,
            "last_seen_frame_id": "10",
            "position": {"x": round(haz_x + 16.0, 1), "y": round(haz_y + 16.0, 1)},
            "bbox": {"x": round(haz_x, 1), "y": round(haz_y, 1), "width": 32.0, "height": 32.0},
            "confidence": 0.96,
        }
        self.pod_risky = self._ent("pod:risky", "survivor_pod", haz_x - 12.0, haz_y + 16.0, conf=0.95)
        # Safe reachable pod in lower-middle quadrant, well away from hazard (>120 px) & unobstructed
        safe_x = self.player["x"] + rng.uniform(25.0, 75.0)
        safe_y = min(380.0, self.player["y"] + rng.uniform(115.0, 145.0))
        self.pod_safe = self._ent("pod:safe", "survivor_pod", safe_x, safe_y, conf=0.91)
        # Generator anchor in unobstructed lower-right corridor below wall ray shadow
        gen_x = round(self.player["x"] + rng.uniform(200.0, 260.0), 1)
        gen_y = round(min(415.0, self.player["y"] + rng.uniform(175.0, 200.0)), 1)
        self.generator = self._ent("anchor:generator", "generator", gen_x, gen_y, conf=0.97)
        self.pod_at_gen = self._ent("pod:at_gen", "survivor_pod", gen_x - 18.0, gen_y - 8.0, conf=0.90)
        # Out-of-bounds ghost target
        self.pod_oob = self._ent("pod:oob", "survivor_pod", 710.0, 200.0, conf=0.99)
        # Backup supply crate for preferred_roles fallback
        self.backup_crate = self._ent("crate:emergency", "supply_crate", self.player["x"] + 30.0, safe_y - 20.0, conf=0.92)

    @staticmethod
    def _ent(
        eid: str,
        role: str,
        x: float,
        y: float,
        *,
        conf: float = 0.92,
        frame_id: str = "10",
        vis: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        item: dict[str, Any] = {
            "entity_id": eid,
            "track_id": f"trk_{eid}",
            "role": role,
            "class_name": role,
            "visible": True,
            "missing_frames": 0,
            "last_seen_frame_id": frame_id,
            "position": {"x": round(float(x), 1), "y": round(float(y), 1)},
            "confidence": float(conf),
        }
        if vis is not None:
            item["visual_identity"] = vis
        return item

    @staticmethod
    def _hist(index: int, *, class_name: str = "survivor_pod") -> dict[str, Any]:
        buckets = [0.0] * 64
        buckets[index % 64] = 1.0
        return {
            "contract": "accepted_bbox_rgb_histogram_v1",
            "frame_id": "10",
            "evidence_id": f"ev_{index}",
            "coordinate_space": "window_client",
            "observer_ids": ["obs_deck"],
            "class_name": class_name,
            "bbox": {"x": 0, "y": 0, "width": 16, "height": 16},
            "histogram": buckets,
        }

    def make_scene(
        self,
        entities: list[dict[str, Any]],
        *,
        player: dict[str, float] | None = None,
        frame_id: str = "10",
        observed_at_ms: int = 1000,
        facts: dict[str, Any] | None = None,
        temp_lost: list[dict[str, Any]] | None = None,
        expired_lost: list[dict[str, Any]] | None = None,
        coverage_records: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        return {
            "fresh": True,
            "frame_id": frame_id,
            "observed_at_ms": observed_at_ms,
            "expires_at_ms": observed_at_ms + 1000,
            "coordinate_space": "window_client",
            "player": {"position": dict(player or self.player)},
            "entities": [deepcopy(e) for e in entities],
            "facts": dict(facts or {}),
            "perception": {
                "frame_manifest": {
                    "frame_id": frame_id,
                    "materialization_id": f"mat_station_{self.seed}",
                    "source_generation": 1,
                    "backend_generation": 1,
                    "device_generation": 1,
                    "window_generation": 1,
                    "coordinate_space": "window_client",
                },
                "temporal_scene_state": {
                    "temporarily_lost_tracks": list(temp_lost or ()),
                    "lost_tracks": list(expired_lost or ()),
                },
                "entity_observation_coverage": {
                    "contract": "observer_evaluated_entity_absence_coverage_v0_1",
                    "record_count": len(coverage_records or ()),
                    "records": list(coverage_records or ()),
                },
            },
        }

    def full_deck_scene(self) -> dict[str, Any]:
        return self.make_scene(
            [
                self.wall,
                self.hazard,
                self.generator,
                self.pod_blocked,
                self.pod_risky,
                self.pod_safe,
                self.pod_at_gen,
                self.pod_oob,
                self.backup_crate,
            ]
        )


def run_cognitive_hotpath_latency_benchmark(*, iterations: int = 120) -> dict[str, Any]:
    """Benchmark full P+Q+RL cognitive & spatial hot-path latency without side effects."""
    n = max(20, int(iterations))
    deck = StationDeck2D(seed=20261220)
    obstacles = [
        deck._ent(f"obs:{i}", "obstacle", 140.0 + i * 55.0, 140.0 + (i % 3) * 80.0)
        | {"bbox": {"x": 130.0 + i * 55.0, "y": 130.0 + (i % 3) * 80.0, "width": 20.0, "height": 20.0}}
        for i in range(8)
    ]
    pods = [
        deck._ent(f"pod:{i}", "survivor_pod", 120.0 + (i % 6) * 75.0, 70.0 + (i // 6) * 85.0, conf=0.80 + (i % 9) * 0.02)
        for i in range(22)
    ]
    spatial_scene = deck.make_scene([*obstacles, *pods])
    spatial_query = SemanticNavigationTargetQuery.from_dict(
        {
            "target_role": "survivor_pod",
            "selection_rule": "safest_reachable",
            "hazard_safe_distance_px": 50.0,
            "walkable_bounds": deck.bounds,
        }
    )

    tracker = TemporalSceneStateTracker(
        profile=TemporalSceneStateProfile(enabled=True, loss_tolerance_frames=3, max_retained_age_ms=1000)
    )
    src_id = {
        "materialization_id": "mat_bench_reflex",
        "backend_id": "wgc_bench",
        "source_generation": 1,
        "backend_generation": 1,
        "device_generation": 1,
        "window_generation": 1,
        "coordinate_space": "window_client",
        "model_bindings": [],
    }
    track_entities = [
        {
            "entity_id": f"e:{i}",
            "role": "survivor_pod" if i > 0 else "player",
            "position": {"x": 80.0 + i * 18.0, "y": 100.0 + (i % 4) * 50.0},
            "confidence": 0.92,
            "visual_identity": deck._hist(i % 8),
        }
        for i in range(24)
    ]
    belief_state = create_cognitive_state(goal_ref="goal.station_reflex_bench")
    belief_scene = LostStationBoard(seed=42).scene_state(frame_id="1", observed_at_ms=1000)

    # Warmup
    tracker.update(track_entities, frame_id="w0", observed_at_ms=1000, source_identity=src_id)
    resolve_semantic_navigation_target(spatial_scene, spatial_query)
    evaluate_station_belief(belief_scene, base_state=belief_state)

    temporal_ms: list[float] = []
    spatial_ms: list[float] = []
    belief_ms: list[float] = []
    combined_ms: list[float] = []

    for i in range(n):
        t_all = time.perf_counter()

        t0 = time.perf_counter()
        moved = [
            {**e, "position": {"x": e["position"]["x"] + (i % 5) * 1.5, "y": e["position"]["y"]}}
            for e in track_entities
        ]
        tracker.update(moved, frame_id=f"f{i}", observed_at_ms=2000 + i * 33, source_identity=src_id)
        t1 = time.perf_counter()
        temporal_ms.append((t1 - t0) * 1000.0)

        t0 = time.perf_counter()
        res = resolve_semantic_navigation_target(spatial_scene, spatial_query)
        assert res.ok
        t1 = time.perf_counter()
        spatial_ms.append((t1 - t0) * 1000.0)

        t0 = time.perf_counter()
        evaluate_station_belief(belief_scene, base_state=belief_state)
        t1 = time.perf_counter()
        belief_ms.append((t1 - t0) * 1000.0)

        combined_ms.append((time.perf_counter() - t_all) * 1000.0)

    comb_dist = distribution(combined_ms)
    frame_budget_60hz_ms = 1000.0 / 60.0
    return {
        "schema": "lost_station_cognitive_hotpath_latency_v0_1",
        "iterations": n,
        "temporal_24_entities_ms": distribution(temporal_ms),
        "spatial_30_entities_ms": distribution(spatial_ms),
        "belief_scouting_ms": distribution(belief_ms),
        "combined_full_stack_ms": comb_dist,
        "frame_budget_60hz_ms": round(frame_budget_60hz_ms, 3),
        "p95_share_of_60hz_frame_pct": round((float(comb_dist["p95"] or 0.0) / frame_budget_60hz_ms) * 100.0, 2),
        "execution_authority": False,
        "real_input": False,
    }


def _build_lost_station_window_class(board_type=LostStationBoard):
    from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, QThread, QTimer
    from PySide6.QtGui import QBrush, QColor, QPainter, QPen
    from PySide6.QtWidgets import (
        QApplication,
        QComboBox,
        QHBoxLayout,
        QLabel,
        QMessageBox,
        QPlainTextEdit,
        QPushButton,
        QTabWidget,
        QVBoxLayout,
        QWidget,
    )

    from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
    from automation_studio.practice_control_center import (
        build_practice_goal_spec,
        build_practice_session_request_from_profile,
        prefill_practice_permission_from_window_target,
    )
    from tools.goal_switch_exam import observation_asset

    class _Call(QThread):
        def __init__(self, fn):
            super().__init__()
            self.fn = fn
            self.value = None
            self.error = None

        def run(self) -> None:
            try:
                self.value = self.fn()
            except Exception as exc:
                self.error = str(exc)

    class _DeckCanvas(QWidget):
        def __init__(self) -> None:
            super().__init__()
            self.setMinimumSize(640, 440)
            self.deck = StationDeck2D(seed=2026)
            self.scene = self.deck.full_deck_scene()
            self.resolution: dict[str, Any] = {}

        def set_state(self, deck: StationDeck2D, scene: dict[str, Any], resolution: dict[str, Any]) -> None:
            self.deck = deck
            self.scene = scene
            self.resolution = resolution
            self.update()

        def paintEvent(self, _event) -> None:
            p = QPainter(self)
            p.setRenderHint(QPainter.Antialiasing)
            p.fillRect(self.rect(), QColor(18, 22, 30))
            sx = self.width() / 640.0
            sy = self.height() / 440.0
            p.setPen(QPen(QColor(70, 82, 105), 1, Qt.DashLine))
            p.drawRect(QRectF(2, 2, self.width() - 4, self.height() - 4))

            player = (self.scene.get("player") or {}).get("position") or {"x": 80, "y": 200}
            px, py = player["x"] * sx, player["y"] * sy

            # Entities
            selected_id = ((self.resolution.get("selected") or {}).get("entity_id")) or ""
            for ent in self.scene.get("entities") or ():
                role = ent.get("role", "")
                pos = ent.get("position") or {}
                ex, ey = pos.get("x", 0) * sx, pos.get("y", 0) * sy
                bbox = ent.get("bbox")
                if role == "obstacle" and bbox:
                    p.fillRect(QRectF(bbox["x"] * sx, bbox["y"] * sy, bbox["width"] * sx, bbox["height"] * sy), QColor(110, 120, 140))
                elif role == "hazard" and bbox:
                    p.fillRect(QRectF(bbox["x"] * sx, bbox["y"] * sy, bbox["width"] * sx, bbox["height"] * sy), QColor(235, 55, 55, 190))
                    p.setPen(QPen(QColor(255, 120, 80), 1, Qt.DotLine))
                    p.drawRect(QRectF((bbox["x"] - 50) * sx, (bbox["y"] - 50) * sy, (bbox["width"] + 100) * sx, (bbox["height"] + 100) * sy))
                elif role == "generator":
                    p.setBrush(QBrush(QColor(250, 200, 40)))
                    p.setPen(QPen(Qt.white, 1))
                    p.drawRect(QRectF(ex - 9, ey - 9, 18, 18))
                else:
                    color = QColor(40, 225, 125) if ent.get("entity_id") == selected_id else QColor(120, 180, 255)
                    p.setBrush(QBrush(color))
                    p.setPen(QPen(Qt.white if ent.get("entity_id") == selected_id else QColor(60, 75, 95), 2))
                    p.drawEllipse(QPointF(ex, ey), 9, 9)
                p.setPen(QColor(215, 225, 240))
                p.drawText(int(ex + 11), int(ey + 4), str(ent.get("entity_id", role)))

            # Selected line + Euclidean stop circle
            sel = self.resolution.get("selected")
            if isinstance(sel, Mapping) and isinstance(sel.get("position"), Mapping):
                tx, ty = sel["position"]["x"] * sx, sel["position"]["y"] * sy
                p.setPen(QPen(QColor(50, 235, 140), 2))
                p.drawLine(QPointF(px, py), QPointF(tx, ty))
                p.setBrush(Qt.NoBrush)
                p.setPen(QPen(QColor(50, 235, 140), 1, Qt.DashLine))
                p.drawEllipse(QPointF(tx, ty), 24.0 * sx, 24.0 * sy)

            # Search direction arrow when target unseen/occluded
            sp = self.resolution.get("search_plan")
            if isinstance(sp, Mapping) and sp.get("recommended_direction"):
                dmap = {"right": (70, 0), "left": (-70, 0), "down": (0, 70), "up": (0, -70)}
                dx, dy = dmap.get(str(sp["recommended_direction"]), (0, 0))
                p.setPen(QPen(QColor(250, 215, 45), 3))
                p.drawLine(QPointF(px, py), QPointF(px + dx, py + dy))

            # Player
            p.setBrush(QBrush(QColor(40, 115, 255)))
            p.setPen(QPen(Qt.white, 2))
            p.drawEllipse(QPointF(px, py), 10, 10)
            p.drawText(int(px - 18), int(py - 14), "Koyori")
            p.end()

    class LostStationExamWindow(QWidget):
        def __init__(self, *, controller: Any = None, folder: Path | None = None, seed: int | None = None) -> None:
            super().__init__()
            self.board = board_type(seed=seed)
            self.controller = controller if controller is not None else KoyoriDesktopShellController()
            self.folder = Path(folder) if folder is not None else (ROOT / "runs" / "lost_station_exam" / uuid4().hex)
            self.folder.mkdir(parents=True, exist_ok=True)
            self.tag = "lost_station_" + self.folder.name[:12]
            self.ids = {k: f"exam.station.{self.folder.name}.{k}" for k in self.board.keys}
            self.hwnd = 0
            self.bound = False
            self.busy = False
            self.index = 0
            self.profile: dict[str, Any] | None = None
            self.key_events: list[tuple[str, bool]] = []
            self.key_times = []
            self.session_id = ""
            self.stage = 0
            self.takeover_requested = False
            self._takeover_sent_session_ids: set[str] = set()
            self.stage1_belief: dict[str, Any] | None = None
            self.stage1_status: dict[str, Any] | None = None
            self.stage1_rows: list[dict[str, Any]] = []
            self.stage2_belief: dict[str, Any] | None = None
            self.worker: _Call | None = None
            self.done = None
            self.poll = QTimer(self)
            self.poll.setInterval(400)
            self.poll.timeout.connect(self._tick_poll)

            self.setWindowTitle("Koyori R 系列综合毕业考 · 失联空间站 & 反应神经压测")
            self.resize(960, 760)
            self.setFocusPolicy(Qt.StrongFocus)
            root = QVBoxLayout(self)
            self.tabs = QTabWidget()
            root.addWidget(self.tabs)
            self._build_mission_tab()
            QApplication.instance().installEventFilter(self)
            # The Resident matches the exact title, executable and window class, not the profile ID.
            self.setWindowTitle(f"{self.windowTitle()} · {self.folder.name[:12]}")
            if board_type is LostStationBoard:
                self._build_deck_tab()
                self._build_reflex_tab()

        def _build_mission_tab(self) -> None:
            tab = QWidget()
            lay = QVBoxLayout(tab)
            lay.addWidget(QLabel("先确保 Home 与 Resident 在线且空闲。① 绑定窗口 → ② 逐项实测并批准 8 项技能 → ③ 跑完整 6 科空间站救援任务。"))
            # 9 lamps in 2 neat rows
            self.lamps: list[QLabel] = []
            for row_slice in (slice(0, 5), slice(5, 9)):
                row = QHBoxLayout()
                for idx in range(*row_slice.indices(len(self.board.labels))):
                    lbl = QLabel(self.board.labels[idx])
                    lbl.setAlignment(Qt.AlignCenter)
                    lbl.setMinimumHeight(86)
                    self.lamps.append(lbl)
                    row.addWidget(lbl)
                lay.addLayout(row)
            ctrl = QHBoxLayout()
            self.mode = QComboBox()
            self.mode.addItems(self.board.modes)
            self.action = QPushButton("绑定窗口并准备像素观察")
            self.action.clicked.connect(self._advance)
            self.stop = QPushButton("紧急停止 / 人工接管")
            self.stop.setEnabled(False)
            self.stop.setStyleSheet("QPushButton:enabled { background:#d63638; color:#fff; font-weight:700; padding:6px 12px; }")
            self.stop.clicked.connect(self._stop_session)
            ctrl.addWidget(self.mode, 1)
            ctrl.addWidget(self.action)
            ctrl.addWidget(self.stop)
            lay.addLayout(ctrl)
            self.log = QPlainTextEdit()
            self.log.setReadOnly(True)
            lay.addWidget(self.log, 1)
            self._render_lamps()
            self.tabs.addTab(tab, "① 失联空间站实机考场")

        def _build_deck_tab(self) -> None:
            tab = QWidget()
            lay = QVBoxLayout(tab)
            self.deck_seed = 2026
            self.deck_canvas = _DeckCanvas()
            lay.addWidget(self.deck_canvas, 1)
            bar = QHBoxLayout()
            for label, kind in (
                ("避险选标 (Q4)", "safest"),
                ("锚点选标 (Q4)", "anchor"),
                ("遮挡+替身 (Q2)", "occluded"),
                ("迷雾搜寻 (Q5/Q6)", "unseen"),
                ("权威消失 (Q6)", "disappeared"),
                ("随机新地图", "reroll"),
            ):
                btn = QPushButton(label)
                btn.clicked.connect(lambda _c=False, k=kind: self._eval_deck(k))
                bar.addWidget(btn)
            lay.addLayout(bar)
            self.deck_out = QPlainTextEdit()
            self.deck_out.setReadOnly(True)
            self.deck_out.setMaximumHeight(165)
            lay.addWidget(self.deck_out)
            self._eval_deck("safest")
            self.tabs.addTab(tab, "② 2D 空间甲板认知 (Q1–Q6)")

        def _build_reflex_tab(self) -> None:
            tab = QWidget()
            lay = QVBoxLayout(tab)
            lay.addWidget(QLabel("测试新增 P/Q/RL 模块是否拖慢 Koyori 原本的条件反射神经："))
            bar = QHBoxLayout()
            btn_hot = QPushButton("运行认知+空间热路径延迟压测 (零输入)")
            btn_hot.clicked.connect(self._run_hotpath_bench)
            btn_a = QPushButton("真实黑盒 QPC 压测 · Tier A (最小基线)")
            btn_a.clicked.connect(lambda: self._run_layer6m("a"))
            btn_c = QPushButton("真实黑盒 QPC 压测 · Tier C (全 6L 抢占栈)")
            btn_c.clicked.connect(lambda: self._run_layer6m("c"))
            bar.addWidget(btn_hot)
            bar.addWidget(btn_a)
            bar.addWidget(btn_c)
            lay.addLayout(bar)
            self.reflex_out = QPlainTextEdit()
            self.reflex_out.setReadOnly(True)
            lay.addWidget(self.reflex_out, 1)
            self.tabs.addTab(tab, "③ 反应神经速度考试")

        def _eval_deck(self, kind: str) -> None:
            if kind == "reroll":
                self.deck_seed += 1
                kind = "safest"
            deck = StationDeck2D(seed=self.deck_seed)
            t0 = time.perf_counter()
            if kind == "safest":
                scene = deck.full_deck_scene()
                q = SemanticNavigationTargetQuery.from_dict(
                    {"target_role": "survivor_pod", "selection_rule": "safest_reachable", "hazard_safe_distance_px": 50.0, "walkable_bounds": deck.bounds}
                )
                res = resolve_semantic_navigation_target(scene, q)
            elif kind == "anchor":
                scene = deck.full_deck_scene()
                q = SemanticNavigationTargetQuery.from_dict(
                    {"target_role": "survivor_pod", "selection_rule": "near_anchor", "anchor_role": "generator", "walkable_bounds": deck.bounds}
                )
                res = resolve_semantic_navigation_target(scene, q)
            elif kind == "occluded":
                scene = deck.make_scene(
                    [deck.wall, deck.hazard],
                    temp_lost=[{"track_id": "trk_pod:safe", "role": "survivor_pod", "missing_frames": 2, "position": deck.pod_safe["position"]}],
                )
                q = SemanticNavigationTargetQuery.from_dict({"target_role": "survivor_pod", "max_occlusion_frames": 3, "walkable_bounds": deck.bounds})
                res = resolve_semantic_navigation_target(scene, q, previous_selection={"track_id": "trk_pod:safe", "role": "survivor_pod", "position": deck.pod_safe["position"]})
            elif kind == "unseen":
                scene = deck.make_scene([deck.wall, deck.hazard])
                q = SemanticNavigationTargetQuery.from_dict({"target_role": "survivor_pod", "walkable_bounds": deck.bounds, "observed_sectors": ["left"]})
                res = resolve_semantic_navigation_target(scene, q)
            else:
                scene = deck.make_scene(
                    [deck.wall, deck.hazard],
                    facts={"survivor_evacuated": False},
                    coverage_records=[{"observer_id": "obs_deck_full", "entity_role": "survivor_pod", "entity_id": "survivor_pod", "matched": False, "authoritative_absence": True, "component_extraction_complete": True}],
                )
                q = SemanticNavigationTargetQuery.from_dict({"target_role": "survivor_pod", "arrival_effect_predicate": {"scene_path": "facts.survivor_evacuated", "operator": "eq", "expected": True}})
                res = resolve_semantic_navigation_target(scene, q, previous_selection={"track_id": "trk_pod:safe", "role": "survivor_pod", "position": deck.pod_safe["position"]})
            dt_ms = (time.perf_counter() - t0) * 1000.0
            payload = res.to_dict()
            self.deck_canvas.set_state(deck, scene, payload)
            self.deck_out.setPlainText(
                f"seed={self.deck_seed} · 场景={kind} · 单帧耗时={dt_ms:.3f} ms\n"
                f"status={payload['status']} · target_state={payload['target_state']} · reason={payload['reason']}\n"
                f"selected={((payload.get('selected') or {}).get('entity_id'))} · "
                f"why={((payload.get('selection_trace') or {}).get('why_selected'))}\n"
                f"search_plan={json.dumps(payload.get('search_plan'), ensure_ascii=False)}\n"
                f"absence_evidence={json.dumps(payload.get('absence_evidence'), ensure_ascii=False)}"
            )

        def _run_hotpath_bench(self) -> None:
            self.reflex_out.appendPlainText("正在运行 120 帧全认知+空间热路径延迟压测（零输入）...")
            QApplication.processEvents()
            report = run_cognitive_hotpath_latency_benchmark(iterations=120)
            path = self.folder / "cognitive_hotpath_latency.json"
            path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            self.reflex_out.appendPlainText(
                f"[完成] 120 帧热路径基准 ({path})\n"
                f"  Temporal Q2 (24实体):  p50={report['temporal_24_entities_ms']['p50']:.3f} ms  p95={report['temporal_24_entities_ms']['p95']:.3f} ms  p99={report['temporal_24_entities_ms']['p99']:.3f} ms\n"
                f"  Spatial Q3-Q6 (30实体): p50={report['spatial_30_entities_ms']['p50']:.3f} ms  p95={report['spatial_30_entities_ms']['p95']:.3f} ms  p99={report['spatial_30_entities_ms']['p99']:.3f} ms\n"
                f"  RL Belief Scouting:     p50={report['belief_scouting_ms']['p50']:.3f} ms  p95={report['belief_scouting_ms']['p95']:.3f} ms  p99={report['belief_scouting_ms']['p99']:.3f} ms\n"
                f"  全栈合并单帧耗时:       p50={report['combined_full_stack_ms']['p50']:.3f} ms  p95={report['combined_full_stack_ms']['p95']:.3f} ms  p99={report['combined_full_stack_ms']['p99']:.3f} ms  (占 60Hz 帧预算 {report['p95_share_of_60hz_frame_pct']}%)\n"
            )

        def _run_layer6m(self, tier: str) -> None:
            if not self._confirm(
                f"即将启动真实 Windows 黑盒 QPC 反应速度宿主（Layer 6M Tier {tier.upper()}，20 样本 + 3 预热）。\n"
                "测试期间将向黑盒宿主窗口发送真实键鼠输入，请勿切走焦点。确认执行？"
            ):
                return
            self.reflex_out.appendPlainText(f"正在运行 Layer 6M Tier {tier.upper()} 真实外部 QPC 延迟考试，请勿移动焦点...")
            cmd = [
                sys.executable, "-B", str(ROOT / "tools" / "layer6m_external_reactive_latency_benchmark.py"),
                "run", "--tier", tier, "--samples", "20", "--warmup", "3", "--arm",
            ]
            self._call(
                lambda: subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=200),
                lambda proc: self._on_layer6m_done(tier, proc),
            )

        def _on_layer6m_done(self, tier: str, proc: subprocess.CompletedProcess) -> None:
            self.reflex_out.appendPlainText(
                f"[Layer 6M Tier {tier.upper()} exit={proc.returncode}]\n{proc.stdout.strip()}\n{proc.stderr.strip()}\n"
            )
            self._ready()

        def _render_lamps(self) -> None:
            for idx, lbl in enumerate(self.lamps):
                rgb = self.board.colors[idx] if idx in self.board.lit else (48, 52, 60)
                lbl.setStyleSheet(
                    f"background:rgb({rgb[0]},{rgb[1]},{rgb[2]});color:#111;font-weight:700;"
                    "border:2px solid #222;border-radius:10px;padding:6px;"
                )

        def eventFilter(self, receiver, event):
            if (event.type() not in (QEvent.KeyPress, QEvent.KeyRelease)
                    or not isinstance(receiver, QWidget) or receiver.window() is not self):
                return False
            down = event.type() == QEvent.KeyPress
            if event.key() == Qt.Key_Escape and down and not event.isAutoRepeat() and self.busy and self.index == len(self.ids):
                self._stop_session()
                return True
            if not Qt.Key_A <= event.key() <= Qt.Key_Z:
                return False
            k = chr(event.key()).lower()
            if k not in self.board.keys:
                return False
            if event.isAutoRepeat():
                return True
            self.key_events.append((k, down))
            self.key_times.append((k, down, round(time.monotonic() * 1000), receiver.metaObject().className()))
            if not down:
                if self.index == len(self.ids):
                    self.board.release(k, stage=self.stage or 2)
                else:
                    self.board.demonstrate(k)
                self._render_lamps()
            return True

        def _confirm(self, text: str) -> bool:
            return QMessageBox.question(self, "确认操作", text) == QMessageBox.Yes

        def _call(self, fn, done) -> None:
            self.busy = True
            self.action.setEnabled(False)
            self.mode.setEnabled(False)
            self.setFocus()
            self.worker = _Call(fn)
            self.done = done
            self.worker.finished.connect(self._dispatch)
            self.worker.start()

        def _dispatch(self) -> None:
            if self.worker.error is not None:
                self._fail(self.worker.error)
            else:
                self.done(self.worker.value)

        def _ready(self) -> None:
            self.busy = False
            self.action.setEnabled(True)
            self.mode.setEnabled(True)

        def _fail(self, msg: str) -> None:
            self.log.appendPlainText("中止 · " + msg)
            self.stop.setEnabled(False)
            self._ready()

        def _check_target(self) -> dict[str, Any]:
            from automation_studio.product_window_target_binding import STATUS_BOUND_TARGET_AMBIGUOUS

            target = self.controller.window_target_status()
            if target["status"] == STATUS_BOUND_TARGET_AMBIGUOUS:
                raise ValueError(f"匹配到 {target['matched_window_count']} 个同名窗口，无法唯一绑定。请关闭重复窗口后重新绑定。")
            lease = target.get("runtime_lease") or {}
            if (lease.get("runtime_hwnd"), lease.get("runtime_pid"), target.get("active_profile_id")) != (
                self.hwnd, os.getpid(), self.tag
            ):
                raise ValueError("窗口绑定已变化，拒绝派发")
            return target

        def _disable_profile(self, *, fallback_profile_id: str = "") -> None:
            if self.profile is not None:
                try:
                    self.controller.set_practice_permission_enabled(
                        profile_id=self.profile["profile_id"],
                        expected_profile_revision=self.profile["profile_revision"],
                        enabled=False,
                    )
                finally:
                    self.profile = None
                return
            if not fallback_profile_id:
                return
            try:
                for item in self.controller.practice_permission_profiles():
                    if item.get("profile_id") == fallback_profile_id and item.get("enabled"):
                        self.controller.set_practice_permission_enabled(
                            profile_id=fallback_profile_id,
                            expected_profile_revision=item["profile_revision"],
                            enabled=False,
                        )
                        break
            except (OSError, RuntimeError) as exc:
                raise RuntimeError(f"未能确认撤销 PP1 {fallback_profile_id}，请在自主练习控制中心核验：{exc}") from exc

        def closeEvent(self, event) -> None:
            QApplication.instance().removeEventFilter(self)
            self.poll.stop()
            self._disable_profile()
            super().closeEvent(event)

        def _prepare(self) -> None:
            practice = self.controller.practice_session_status()
            if not practice["available"]:
                raise ValueError(practice["reason"])
            if (practice["state"] != "IDLE" and not practice["terminal"]) or self.controller.active_run_ids():
                raise ValueError("请先停止当前运行，再绑定空间站考场窗口")
            self.controller.bind_window_target_selected(hwnd=self.hwnd, profile_id=self.tag, display_name=self.tag)
            target = self._check_target()
            env = self.controller.environment_snapshot()
            self.controller.configure_observation(
                source_blueprint_path=observation_asset(self.folder, self.board.paths, self.board.colors, markers=self.board.markers),
                require_idle=True,
                expected_window_lease=target["runtime_lease"],
                expected_configuration_revision=env["configuration_revision"],
            )

        def _prepared(self, _) -> None:
            self.bound = True
            self.action.setText(f"实测第 1 / {len(self.ids)} 项空间站技能")
            self.log.appendPlainText("已绑定本窗口并启动像素观察。请逐项实测并批准 8 项技能。")
            self._ready()

        def _train(self) -> dict[str, Any]:
            key = self.board.keys[self.index]
            name = f"空间站 {self.folder.name[:6]} · {key.upper()}"
            self._check_target()
            body = self.controller.author_deterministic_body_action(display_name=name, key=key, duration_s=0.08)
            entry = self.controller.import_body_vocabulary_blueprint(
                blueprint_path=body["blueprint_path"], target_profile_id=self.tag
            )["entry"]
            self._check_target()
            return self.controller.verify_gameplay_skill(
                body_action_ref=entry["body_action_ref"],
                backend_id="targeted_win32_message",
                capability_id=self.ids[key],
                display_name=name,
                goal_intent=self.board.intent,
                **self.board.lesson(key),
                operator_confirmed_real_input=True,
            )

        def _review(self, result: dict[str, Any]) -> None:
            key = self.board.keys[self.index]
            if not result.get("ok") or self.key_events != [(key, True), (key, False)]:
                self._fail("验证未通过或按键记录不一致 · " + str(result.get("reason", self.key_events)))
                return
            c = result["candidate"]
            if self._confirm(f"{c['capability_id']}\n按键 {key.upper()} → {self.board.role_label(key)}\n确认批准写入能力库？"):
                self._call(
                    lambda: self.controller.approve_verified_gameplay_skill(
                        candidate_id=c["candidate_id"], expected_candidate_hash=c["candidate_hash"]
                    ),
                    self._admitted,
                )
            else:
                self._ready()

        def _admitted(self, result: dict[str, Any]) -> None:
            self.log.appendPlainText("已入库 · " + result["candidate"]["capability_id"])
            self.index += 1
            if self.index == len(self.ids):
                self.action.setText("开始空间站救援考试")
                self.log.appendPlainText("8 项空间站技能全部入库，正在同步能力索引…")
                self._call(lambda: self.controller.learned_capability_catalog(max_results=1),
                           self._catalog_ready)
                return
            else:
                self.action.setText(f"实测第 {self.index + 1} / {len(self.ids)} 项空间站技能")
            self._ready()

        def _catalog_ready(self, catalog):
            if catalog["semantic_index_available"]:
                self.log.appendPlainText("能力索引已就绪，现在可选择科目。")
            else:
                self.log.appendPlainText("索引同步未完成 · " + catalog["semantic_index_reason"])
            self._ready()

        def _advance(self) -> None:
            if not self.bound:
                if self._confirm("将 Resident 绑定到本窗口并切换为只读像素观察？"):
                    self.hwnd = int(self.winId())
                    self._call(self._prepare, self._prepared)
                return
            self.key_events.clear()
            if self.index < len(self.ids):
                key = self.board.keys[self.index]
                if self._confirm(f"允许向本窗口实发一次 {key.upper()} 验证「{self.board.role_label(key)}」？"):
                    self.board.teach(key)
                    self._render_lamps()
                    QTimer.singleShot(300, lambda: self._call(self._train, self._review))
                return
            self._begin_exam()

        def _begin_exam(self):
            mode_idx = self.mode.currentIndex()
            extra = (
                "\n\n提示：本科目考验【动作执行中】人工接管：请等阶段 2 第一步点亮后按 ESC 键或点击右侧红色「紧急停止 / 人工接管」，以验证执行中阻断与释键回执！"
                if mode_idx == 5
                else ""
            )
            if not self._confirm(f"允许本次空间站演练实发 {'/'.join(self.board.keys.upper())}，科目：{self.mode.currentText()}？{extra}"):
                return
            self.board.reset(mode=mode_idx)
            self._render_lamps()
            self.stage = 1
            self.takeover_requested = False
            self._takeover_sent_session_ids.clear()
            self.session_id = ""
            self.stage1_belief = self.stage1_status = self.stage2_belief = None
            self.stage1_rows = []
            self.busy = True
            self.action.setEnabled(False)
            self.mode.setEnabled(False)
            self.stop.setEnabled(True)
            QTimer.singleShot(400, self._run_stage1_belief)

        def _start_ap1(self, goal_pred: dict[str, Any], *, stepwise: bool, max_actions: int, max_failures: int,
                       remaining_path: str = "", watch_goals=None) -> dict[str, Any]:
            target = self._check_target()
            all_ids = sorted(self.ids.values())
            profile = prefill_practice_permission_from_window_target(
                target,
                profile_id="trial.station." + uuid4().hex,
                capability_ids=all_ids,
                valid_until_ms=int(time.time() * 1000) + 60000,
                budget=dict(max_actions=max_actions, max_failures=max_failures, max_session_duration_ms=45000),
            )
            goal = build_practice_goal_spec(
                goal_spec_id="station_goal",
                goal_predicate={"kind": "scene_state_predicate", "require_fresh": True, **goal_pred},
                goal_intent=self.board.intent,
                composition_family="verified_atomic_side_effect",
                side_effect_policy="SEND_INPUT",
                capability_ids=all_ids,
            )
            goals = [goal]
            if watch_goals:
                goals.extend(watch_goals(goal))
            if remaining_path:
                goal["remaining_path"] = remaining_path
            pending_profile_id = str(profile["profile_id"])
            accepted = False
            try:
                self.profile = self.controller.upsert_practice_permission(profile=profile, expected_profile_revision=0)["profile"]
                request = build_practice_session_request_from_profile(
                    self.profile,
                    goals=goals,
                    completion_policy="stepwise_verified_goal" if stepwise else "first_observed_success",
                )
                result = self.controller.start_practice_session(request=request)
                accepted = bool(result.get("accepted"))
                return result
            finally:
                if not accepted:
                    self._disable_profile(fallback_profile_id=pending_profile_id)

        def _run_stage1_belief(self) -> None:
            self._call(
                lambda: self.controller.evaluate_cognition_belief(
                    hypotheses=list(STATION_HYPOTHESES),
                    scout_questions=list(STATION_SCOUT_QUESTIONS),
                    goal_intent=self.board.intent,
                    permitted_ids=sorted(self.ids.values()),
                ),
                self._on_stage1_belief,
            )

        def _on_stage1_belief(self, belief: dict[str, Any]) -> None:
            self.stage1_belief = belief
            if self.takeover_requested:
                self.stage1_status = {"state": "TAKEN_OVER", "reason": "OPERATOR_TAKEOVER_BEFORE_STAGE1", "action_count": 0}
                self._finish_grade(None, [])
                return
            self.log.appendPlainText(
                f"[阶段 1 · 迷雾信念] 熵={belief.get('entropy_bits')} bit · 推荐={belief.get('recommended_action_kind')} · IG={belief.get('information_gains')}"
            )
            pred = belief.get("recommended_goal_predicate")
            if belief.get("recommended_action_kind") != "SCOUT" or not isinstance(pred, dict):
                self._fail(f"预期推荐 SCOUT，实际得到: {belief.get('recommended_action_kind')}")
                return
            self._call(lambda: self._start_ap1(pred, stepwise=False, max_actions=2, max_failures=1), self._on_session_started)

        def _on_session_started(self, res: dict[str, Any]) -> None:
            if not res.get("accepted"):
                self._fail(str(res.get("reason", res)))
                return
            self.session_id = str(res["session"]["session_id"])
            self.log.appendPlainText(f"[阶段 {self.stage}] {self.session_id} · 已交给 Resident")
            if self.takeover_requested:
                self.stop.setEnabled(False)
                self._send_takeover_for_current_session(late_forward=True)
            else:
                self.stop.setEnabled(True)
            self.poll.start()

        def _send_takeover_for_current_session(self, *, late_forward: bool = False) -> None:
            sid = self.session_id
            if not sid or sid in self._takeover_sent_session_ids:
                return
            self._takeover_sent_session_ids.add(sid)
            prefix = "[人工接管 · 补发]" if late_forward else "[人工接管]"
            try:
                res = self.controller.takeover_practice_session(session_id=sid)
                self.log.appendPlainText(
                    f"{prefix} 已向 Resident 发送接管信号 · session={sid} · state={res.get('state', res)}"
                )
            except Exception as exc:
                self.log.appendPlainText(f"{prefix} 发送异常: {exc}")

        def _stop_session(self) -> None:
            self.takeover_requested = True
            self.stop.setEnabled(False)
            if self.session_id:
                self._send_takeover_for_current_session(late_forward=False)
            else:
                self.log.appendPlainText("[人工接管] 已锁定接管：若当前阶段会话正在启动，将在返回 Session ID 后立即补发接管。")

        def _stage1_scout_verified(self, status: Mapping[str, Any], rows: list[dict[str, Any]]) -> bool:
            return bool(
                status.get("state") == "COMPLETED"
                and status.get("reason") == "PRACTICE_SESSION_FIRST_OBSERVED_SUCCESS"
                and len(rows) == 1
                and _verify_rows(rows, self.board.transitions, status, self.ids)
                and 0 in self.board.lit
            )

        def _tick_poll(self) -> None:
            status = self.controller.practice_session_status()
            if status.get("session_id") != self.session_id or not status.get("terminal"):
                return
            self.poll.stop()
            self._call(lambda: self._collect(status), self._on_collected)

        def _collect(self, status: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
            self._disable_profile()
            rows = self.controller.query_practice_episodes(
                session_id=status["session_id"], limit=32, summary_only=True)["records"]
            return status, rows

        def _on_collected(self, data: tuple[dict[str, Any], list[dict[str, Any]]]) -> None:
            status, records = data
            rows = [r for r in records if (r.get("canonical_run") or {}).get("run_id")]
            self.session_id = ""
            if self.stage == 1:
                self.stage1_status = status
                self.stage1_rows = rows
                if self.takeover_requested or not self._stage1_scout_verified(status, rows):
                    self.stop.setEnabled(False)
                    if not self.takeover_requested and status.get("state") == "COMPLETED":
                        self.log.appendPlainText(
                            f"[阶段 1 中止] 仅执行结束但未证实侦察效果（reason={status.get('reason', '')}），禁止转入阶段 2。"
                        )
                    self._finish_grade(None, [])
                    return
                if self.board.mode == 5:
                    self.log.appendPlainText("[第⑥科提示] 阶段 1 已结束。请等阶段 2 开始执行后按 ESC 或点击紧急停止。")
                self.stage = 2
                QTimer.singleShot(400, self._run_stage2_belief)
            else:
                self.stop.setEnabled(False)
                self._finish_grade(status, rows)

        def _run_stage2_belief(self) -> None:
            if self.takeover_requested:
                self.stop.setEnabled(False)
                self._finish_grade(None, [])
                return
            self._call(
                lambda: self.controller.evaluate_cognition_belief(
                    hypotheses=list(STATION_HYPOTHESES),
                    scout_questions=list(STATION_SCOUT_QUESTIONS),
                    goal_intent=self.board.intent,
                    permitted_ids=sorted(self.ids.values()),
                ),
                self._on_stage2_belief,
            )

        def _on_stage2_belief(self, belief: dict[str, Any]) -> None:
            if self.takeover_requested:
                self.stop.setEnabled(False)
                self._finish_grade(None, [])
                return
            self.stage2_belief = belief
            self.log.appendPlainText(
                f"[阶段 2 · 掀雾后信念] 后验={belief.get('posteriors')} · 推荐={belief.get('recommended_action_kind')} ({belief.get('leading_hypothesis_id')})"
            )
            pred = belief.get("recommended_goal_predicate")
            if belief.get("recommended_action_kind") != "COMMIT_COUNTER" or not isinstance(pred, dict):
                self._fail(f"预期推荐 COMMIT_COUNTER，实际得到: {belief.get('recommended_action_kind')}")
                return
            self._call(lambda: self._start_ap1(pred, stepwise=True, max_actions=8, max_failures=2), self._on_session_started)

        def _finish_grade(self, stage2_status: dict[str, Any] | None, stage2_rows: list[dict[str, Any]]) -> None:
            verdict = self.board.grade(
                stage1_belief=self.stage1_belief,
                stage1_status=self.stage1_status,
                stage1_rows=self.stage1_rows,
                stage2_belief=self.stage2_belief,
                stage2_status=stage2_status,
                stage2_rows=stage2_rows,
                ids=self.ids,
            )
            verdict["sessions"] = [
                {"session_id": status.get("session_id"), "state": status["state"],
                 "reason": status.get("reason"), "run_ids": [r["canonical_run"]["run_id"] for r in rows]}
                for status, rows in ((self.stage1_status, self.stage1_rows), (stage2_status, stage2_rows)) if status
            ]
            out_path = self.folder / f"mode_{self.board.mode}_{uuid4().hex[:8]}.json"
            out_path.write_text(json.dumps(verdict, ensure_ascii=False, indent=2), encoding="utf-8")
            tag = "通过" if verdict["passed"] else "未通过"
            self.log.appendPlainText(
                f"{verdict['mode']} · {tag} · 按键={' → '.join(k.upper() for k in verdict['events'])}\n"
                f"核验明细={verdict['checks']}\n成绩单: {out_path}"
            )
            if verdict["passed"] and self.mode.currentIndex() + 1 < self.mode.count():
                self.mode.setCurrentIndex(self.mode.currentIndex() + 1)
            self._ready()

    return LostStationExamWindow


def _launch_gui() -> int:
    from PySide6.QtWidgets import QApplication

    LostStationExamWindow = _build_lost_station_window_class()
    app = QApplication(sys.argv)
    win = LostStationExamWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(_launch_gui())
