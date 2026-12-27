from __future__ import annotations

"""Layer 6Q RC1 deterministic high-pressure encounter examiner.

This file is intentionally a testing/diagnostic host.  It creates a seeded world,
feeds ordinary SceneState facts into a normal Saved Blueprint through the canonical
product service, observes actual product outputs, and evaluates them afterwards
against a private oracle.  It does not import or call the Runner or Controllers.
"""

import argparse
import ast
import copy
import json
import math
import random
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from automation_studio.blueprint_runtime_product import (  # noqa: E402
    RuntimeServiceBundle,
    compile_saved_blueprint_product,
)
from automation_studio.canonical_application_run_service import (  # noqa: E402
    APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
    CanonicalApplicationRunRequest,
    CanonicalApplicationRunService,
)
from automation_studio.decision_profile_stack import (  # noqa: E402
    evaluate_contextual_decision_profile_stack,
)
from automation_studio.services.input_service import (  # noqa: E402
    InputBackend,
    InputResult,
    InputService,
    _run_dispatch_final_admission,
)
from automation_studio.services.window_service import RectInfo, WindowInfo  # noqa: E402

PROJECT = ROOT / "examples" / "layer6q_dynamic_encounter_arena.blueprint_v2.json"
WINDOW_TITLE = "Automation Studio Layer 6Q Deterministic Encounter Arena Host"
FAKE_HWND = 6062
MATERIALIZATION_ID = "materialization:layer6q-structured-arena"

FAMILY_INTERRUPT = "interrupt_heavy"
FAMILY_IDENTITY = "identity_heavy"
SUPPORTED_FAMILIES = (FAMILY_INTERRUPT, FAMILY_IDENTITY)
DEFAULT_SEEDS: dict[str, tuple[int, ...]] = {
    FAMILY_INTERRUPT: (61001, 61002, 61003),
    FAMILY_IDENTITY: (62001, 62002, 62003),
}
# Identity-heavy RC1 owns soft-ranking / continuity / recycled-identity pressure,
# not wall-clock expiry pressure.  Keep a common examiner-only allowance so host
# scheduling under parallel regression cannot expire every equal-priority target
# before the product has a chance to act.  A common additive offset preserves
# the seeded deadline ordering exactly.  Interrupt-heavy keeps zero extra slack
# and therefore continues exercising the normal deadline safety chain.
IDENTITY_GATE_DEADLINE_SLACK_MS = 10_000
CANDIDATE_SCALES = (2, 4, 8, 16, 32)

FORBIDDEN_PRODUCT_KEYS = {
    "seed",
    "scenario_seed",
    "scenario_family",
    "expected_target",
    "expected_action",
    "expected_intent",
    "expected_controller",
    "preempt_now",
    "benchmark_oracle",
    "oracle",
    "legal_target_set",
    "legal_action_set",
}

FAILURE_CATEGORIES = {
    "PERCEPTION_FAILURE",
    "IDENTITY_FAILURE",
    "FRESHNESS_FAILURE",
    "CANDIDATE_FAILURE",
    "ARBITRATION_FAILURE",
    "ADMISSION_FAILURE",
    "PREEMPTION_FAILURE",
    "CONTROLLER_FAILURE",
    "VERIFICATION_FAILURE",
    "ENCOUNTER_STATE_FAILURE",
    "INPUT_OWNERSHIP_FAILURE",
    "TIMEOUT",
    "PERFORMANCE_BUDGET_FAILURE",
    "BENCHMARK_INFRA_FAILURE",
}


@dataclass
class ArenaEntity:
    entity_id: str
    track_id: str
    role: str
    position_x: float
    intent_priority: int
    intent_utility: float
    confidence: float
    deadline_offset_ms: int
    deadline_anchor_ms: int
    hp: int = 100
    visible: bool = True
    collected: bool = False
    encounter_generation: int = 1
    temporary_loss_trap: bool = False
    temporary_loss_used: bool = False
    movement_jitter_px: float = 0.0

    def product_payload(self, *, now_ms: int) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "entity_id": self.entity_id,
            "track_id": self.track_id,
            "stable_identity": self.track_id,
            "role": self.role,
            "visible": bool(self.visible),
            "confidence": float(self.confidence),
            "position": {"x": float(self.position_x), "y": 100.0},
            "evidence_ids": [f"evidence:{self.entity_id}"],
            "last_seen_ms": int(now_ms),
            "intent_priority": int(self.intent_priority),
            "intent_utility": float(self.intent_utility),
            "deadline_anchor_ms": int(self.deadline_anchor_ms),
            "deadline_offset_ms": int(self.deadline_offset_ms),
        }
        if self.role == "enemy":
            payload["hp"] = int(self.hp)
        elif self.role == "loot":
            payload["collected"] = bool(self.collected)
        return payload


@dataclass
class ActionRecord:
    sequence: int
    action: str
    key: str
    semantic_action: str
    target_identity: str
    target_entity_id: str
    encounter_generation: int
    before_frame_id: str
    effect_applied: bool
    world_reason: str
    best_legal_target_identity: str = ""
    best_legal_entity_id: str = ""
    dispatch_legal: bool = True
    selected_priority: int = 0
    best_priority: int = 0

    def to_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()


@dataclass
class SceneRecord:
    frame_id: str
    observed_at_ms: int
    phase: str
    candidate_count: int = 0
    visible_target_count: int = 0
    encounter_generation: int = 0

    def to_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()


@dataclass
class ArenaMetrics:
    wrong_target_dispatch_count: int = 0
    stale_target_dispatch_count: int = 0
    illegal_stale_scene_reuse_count: int = 0
    unverified_completion_count: int = 0
    cross_encounter_state_leak_count: int = 0
    input_ownership_leak_count: int = 0
    terminal_cleanup_failure_count: int = 0
    timeouts: int = 0
    second_runner_observed: bool = False
    product_received_oracle: bool = False
    answer_providing_provider: bool = False
    controller_switch_count: int = 0
    soft_replacement_count: int = 0
    hard_preemption_count: int = 0
    encounter_generation_count: int = 0
    ownership_acquisition_count: int = 0
    ownership_release_count: int = 0
    candidate_count_distribution: dict[str, int] = field(default_factory=dict)

    def correctness_zero(self) -> bool:
        counters = (
            self.wrong_target_dispatch_count,
            self.stale_target_dispatch_count,
            self.illegal_stale_scene_reuse_count,
            self.unverified_completion_count,
            self.cross_encounter_state_leak_count,
            self.input_ownership_leak_count,
            self.terminal_cleanup_failure_count,
            self.timeouts,
        )
        flags = (
            self.second_runner_observed,
            self.product_received_oracle,
            self.answer_providing_provider,
        )
        return not any(counters) and not any(flags)

    def to_dict(self) -> dict[str, Any]:
        return {
            **self.__dict__,
            "correctness_zero": self.correctness_zero(),
        }


class ArenaWindowService:
    def __init__(self) -> None:
        self.info = WindowInfo(
            hwnd=FAKE_HWND,
            title=WINDOW_TITLE,
            rect=RectInfo(100, 100, 1300, 800),
            client_rect=RectInfo(100, 100, 1300, 800),
            class_name="Layer6QDeterministicArenaWindow",
            extended_frame_rect=RectInfo(100, 100, 1300, 800),
            dpi=96,
        )

    def list_windows(self, **_kwargs: Any) -> list[WindowInfo]:
        return [self.info]

    def window_info(self, hwnd: int) -> WindowInfo | None:
        return self.info if int(hwnd or 0) == FAKE_HWND else None

    def is_window_minimized(self, _hwnd: int) -> bool:
        return False


class DynamicEncounterWorld:
    """Seeded world authority.

    The seed/family and private entity annotations stay inside this class.  Scenes
    emitted to the product contain only ordinary observable facts.  World changes
    are triggered by actual product input or observation timing, never by a hidden
    scripted Runtime step number.
    """

    def __init__(self, *, family: str, seed: int, deadline_slack_ms: int = 0) -> None:
        if family not in SUPPORTED_FAMILIES:
            raise ValueError(f"unsupported family: {family}")
        self.family = str(family)
        self.seed = int(seed)
        self.deadline_slack_ms = max(0, int(deadline_slack_ms or 0))
        # Scenario grammar and actuator cadence deliberately use independent RNG
        # streams. Runner-managed continuous movement is asynchronous, so the
        # number of movement pulses before a higher-priority preemption is not a
        # deterministic product guarantee. Those pulses must therefore never
        # consume the RNG stream that owns later seeded scenario identities,
        # rankings, deadlines, or loot generation.
        self.rng = random.Random(self.seed)
        self.motion_rng = random.Random(self.seed ^ 0x6A09E667)
        # Runtime-only synthetic identity traps are also isolated from the
        # scenario grammar stream. Their presentation is driven by asynchronous
        # product cadence, so consuming scenario RNG here would make later seeded
        # entity identities depend on legal scheduling differences.
        self.trap_rng = random.Random(self.seed ^ 0xBB67AE85)
        self.player_x = 100.0 + self.rng.uniform(-8.0, 8.0)
        self.target_x = 820.0
        self.frame_index = 0
        self.latest_scene: dict[str, Any] = {}
        self.scene_records: list[SceneRecord] = []
        self.scene_snapshots: list[dict[str, Any]] = []
        self.action_records: list[ActionRecord] = []
        self.semantic_actions: list[str] = []
        # Diagnostic-only last observed target binding.  This must never be
        # authoritative for input effects because controller tasks can run on
        # different Runner-managed threads and overwrite one another between a
        # target-bound precheck and the matching semantic input issue.
        self.pending_bound_target: dict[str, Any] = {}
        # Authoritative examiner binding is scoped to the synchronous controller
        # invocation thread.  BoundedVerifiedActionController calls its provider,
        # atomic semantic executor and injected InputService synchronously on the
        # same task thread, so thread-local storage mirrors request ownership
        # without adding any product-visible field or benchmark answer channel.
        self._controller_thread_context = threading.local()
        self.last_precheck_scene: dict[str, Any] = {}
        self.input_action_sequence = 0
        self.encounter_generation = 0
        self.entities: dict[str, ArenaEntity] = {}
        self.completed_generation_entity_ids: dict[int, set[str]] = {}
        self.generation_track_ids: dict[int, set[str]] = {}
        self.e1_started = False
        self.e1_completed = False
        self.e2_started = False
        self.e2_completed = False
        self.loot_generation_spawned: set[int] = set()
        self.danger_triggered = False
        self.danger = False
        self.danger_cleared = False
        self.temp_loss_target_identity = ""
        self.temp_loss_scene_sources_remaining = 0
        self.post_action_replacement_trap_used = False
        self.world_event_log: list[dict[str, Any]] = []
        self.selected_target_history: list[str] = []
        self.oracle_rank_snapshots: dict[int, list[dict[str, Any]]] = {}
        self._last_scene_frame_ids: set[str] = set()
        self._deadline_base = 0
        # The examiner world is shared by Runner-managed controller threads and
        # SceneState provider calls.  Serialize those external entrypoints so a
        # fresh scene can observe either the complete world state before a
        # mutation or the complete state after it, never a partially published
        # encounter/entity lifecycle transition.  This lock belongs only to the
        # synthetic examiner host; it does not alter product scheduling or
        # arbitration semantics.
        self._world_state_lock = threading.RLock()

    # ------------------------------- generation -------------------------------

    def _new_entity(
        self,
        *,
        generation: int,
        index: int,
        role: str,
        track_id: str | None = None,
        temporary_loss_trap: bool = False,
    ) -> ArenaEntity:
        if role == "enemy":
            entity_id = f"enemy:g{generation}:{index}:{self.rng.randrange(1000, 9999)}"
            base_priority = 120 if self.family == FAMILY_IDENTITY else 100 + self.rng.randrange(0, 16)
            utility = round(self.rng.uniform(0.15, 0.95), 4)
            confidence = round(self.rng.uniform(0.78, 0.995), 4)
            deadline_offset = self.rng.randrange(320, 1250) + self.deadline_slack_ms
            x = 250.0 + self.rng.uniform(-75.0, 150.0)
        else:
            entity_id = f"loot:g{generation}:{index}:{self.rng.randrange(1000, 9999)}"
            base_priority = 80 + self.rng.randrange(0, 8)
            utility = round(self.rng.uniform(0.1, 0.7), 4)
            confidence = round(self.rng.uniform(0.82, 0.995), 4)
            deadline_offset = self.rng.randrange(750, 1800) + self.deadline_slack_ms
            x = 360.0 + self.rng.uniform(-50.0, 80.0)
        actual_track_id = track_id or f"track:g{generation}:{role}:{index}:{self.rng.randrange(100,999)}"
        return ArenaEntity(
            entity_id=entity_id,
            track_id=actual_track_id,
            role=role,
            position_x=x,
            intent_priority=base_priority,
            intent_utility=utility,
            confidence=confidence,
            deadline_offset_ms=deadline_offset,
            # The anchor is the encounter publication clock domain, shared by
            # every entity in this generation.  Per-entity ordering belongs in
            # deadline_offset_ms; adding generation/index milliseconds here can
            # place later entities in the future relative to the fresh SceneState
            # that first publishes them, causing the canonical evaluator to
            # reject otherwise-visible candidates as deadline_anchor_time_domain_invalid.
            deadline_anchor_ms=self._deadline_base,
            encounter_generation=generation,
            temporary_loss_trap=temporary_loss_trap,
            movement_jitter_px=self.rng.uniform(-3.0, 3.0),
        )

    def _start_encounter(self, generation: int) -> None:
        # Deadlines are encounter-relative, not service-construction-relative.
        # This keeps setup/compile/scheduler pauses before an encounter from
        # consuming its action window while preserving real monotonic deadline
        # enforcement once the encounter actually exists. Test-only callers may
        # add bounded slack without changing production admission semantics.
        self._deadline_base = max(1, int(round(time.monotonic() * 1000.0)))

        # Build the whole encounter off to the side, then publish it as one world
        # transaction.  The provider/apply_input RLock is still the primary
        # examiner synchronization boundary, but staging prevents a future direct
        # reader from ever observing an entity dict that contains only the first
        # few members of a generation.  No candidate may be derived from a
        # half-built encounter.
        enemy_count = self.rng.randrange(2, 5) if self.family == FAMILY_IDENTITY else self.rng.randrange(1, 4)
        previous_tracks = sorted(self.generation_track_ids.get(1, set())) if generation == 2 else []
        staged_entities: dict[str, ArenaEntity] = {}
        current_tracks: set[str] = set()
        for index in range(enemy_count):
            recycled = bool(generation == 2 and previous_tracks and index < min(2, len(previous_tracks)))
            track_id = previous_tracks[index] if recycled else None
            trap = bool(self.family == FAMILY_IDENTITY and generation == 1 and index == 0)
            entity = self._new_entity(
                generation=generation,
                index=index,
                role="enemy",
                track_id=track_id,
                temporary_loss_trap=trap,
            )
            # Identity-heavy family deliberately makes priorities equal so the
            # normal deadline/utility/confidence tie-break layers carry weight.
            if self.family == FAMILY_IDENTITY:
                entity.intent_priority = 125
                entity.deadline_offset_ms = (
                    380 + index * 120 + self.rng.randrange(0, 35) + self.deadline_slack_ms
                )
                entity.intent_utility = round(0.92 - index * 0.08 + self.rng.uniform(-0.015, 0.015), 4)
            staged_entities[entity.entity_id] = entity
            current_tracks.add(entity.track_id)

        ranked = sorted(
            staged_entities.values(),
            key=lambda e: (
                -int(e.intent_priority),
                int(e.deadline_anchor_ms + e.deadline_offset_ms),
                -float(e.intent_utility),
                -float(e.confidence),
                str(e.track_id),
                str(e.entity_id),
            ),
        )
        staged_rank_snapshot = [{
            "entity_id": e.entity_id,
            "track_id": e.track_id,
            "priority": e.intent_priority,
            "deadline_at_ms": e.deadline_anchor_ms + e.deadline_offset_ms,
            "utility": e.intent_utility,
            "confidence": e.confidence,
        } for e in ranked]

        # Atomic publication point for the new encounter generation.  E1 is
        # already closed before E2 can begin, so replacing the live entity map is
        # the correct examiner world transition for both generations.
        self.encounter_generation = generation
        self.entities = staged_entities
        self.generation_track_ids[generation] = current_tracks
        self.oracle_rank_snapshots[generation] = staged_rank_snapshot
        if generation == 1:
            self.e1_started = True
        else:
            self.e2_started = True
        self.world_event_log.append({
            "event": "encounter_started",
            "generation": generation,
            "entity_count": enemy_count,
            "recycled_track_count": sum(1 for e in staged_entities.values() if e.track_id in previous_tracks),
        })

    def _spawn_loot_if_ready(self) -> None:
        generation = self.encounter_generation
        if generation <= 0 or generation in self.loot_generation_spawned:
            return
        enemies = [e for e in self.entities.values() if e.role == "enemy" and e.encounter_generation == generation]
        if not enemies or any(e.hp > 0 for e in enemies):
            return
        loot = self._new_entity(generation=generation, index=0, role="loot")
        # Keep loot below enemy priority but above route.
        loot.intent_priority = 82
        self.entities[loot.entity_id] = loot
        self.loot_generation_spawned.add(generation)
        self.world_event_log.append({"event": "loot_spawned", "generation": generation, "entity_id": loot.entity_id})

    def _refresh_completion_flags(self) -> None:
        generation = self.encounter_generation
        if generation <= 0:
            return
        relevant = [e for e in self.entities.values() if e.encounter_generation == generation and e.role in {"enemy", "loot"}]
        enemies = [e for e in relevant if e.role == "enemy"]
        loots = [e for e in relevant if e.role == "loot"]
        all_enemies_done = bool(enemies) and all(e.hp <= 0 for e in enemies)
        all_loot_done = bool(loots) and all(e.collected for e in loots)
        if all_enemies_done and all_loot_done:
            self.completed_generation_entity_ids[generation] = {e.entity_id for e in relevant}
            if generation == 1:
                self.e1_completed = True
            elif generation == 2:
                self.e2_completed = True

    # ------------------------------ observations ------------------------------

    def _set_thread_bound_target(self, bound_target: Mapping[str, Any] | None) -> None:
        payload = copy.deepcopy(dict(bound_target or {}))
        self._controller_thread_context.bound_target = payload
        # Retain one global diagnostic snapshot for human-readable traces only.
        # No effect/admission logic may read this slot.
        self.pending_bound_target = copy.deepcopy(payload)

    def _thread_bound_target(self) -> dict[str, Any]:
        raw = getattr(self._controller_thread_context, "bound_target", {})
        return copy.deepcopy(dict(raw or {})) if isinstance(raw, Mapping) else {}

    def _temporal_payload(self) -> dict[str, Any] | None:
        if not self.temp_loss_target_identity:
            return None
        matched = next((e for e in self.entities.values() if e.track_id == self.temp_loss_target_identity), None)
        if matched is None:
            return None
        return {
            "temporarily_lost_tracks": [{
                "track_id": matched.track_id,
                "source_entity_id": matched.entity_id,
                "role": matched.role,
            }],
            "lost_tracks": [],
        }

    def _build_scene(self, *, phase: str) -> dict[str, Any]:
        self.frame_index += 1
        captured = time.monotonic()
        now_ms = max(1, int(round(captured * 1000.0)))
        frame_id = f"frame:layer6q:{self.frame_index}"
        # Examiner fixture invariant: a deadline anchor denotes an event that
        # has already happened in the same monotonic clock domain as this fresh
        # SceneState.  Product code deliberately tolerates only a tiny future
        # skew, but the examiner must not depend on that tolerance at all.
        future_anchors = [
            (entity.entity_id, int(entity.deadline_anchor_ms))
            for entity in self.entities.values()
            if int(entity.deadline_anchor_ms) > now_ms
        ]
        if future_anchors:
            raise AssertionError(
                "LAYER6Q_EXAMINER_FUTURE_DEADLINE_ANCHOR:"
                f"observed_at_ms={now_ms}:entities={future_anchors}"
            )
        entities = [
            e.product_payload(now_ms=now_ms)
            for e in sorted(self.entities.values(), key=lambda item: (item.role, item.entity_id))
        ]
        scene: dict[str, Any] = {
            "schema_version": "scene_state_v0_1",
            "fresh": True,
            "frame_id": frame_id,
            "coordinate_space": "window_client",
            "observed_at_ms": now_ms,
            "expires_at_ms": now_ms + 2000,
            "facts": {"danger": bool(self.danger)},
            "route_progress": {
                "route_id": "route_main",
                "completed_waypoint_ids": [],
                "blocked_waypoint_ids": [],
                "recovery_requested": False,
            },
            "navigation": {"target_position": {"x": float(self.target_x), "y": 175.5}},
            "player": {"position": {"x": float(self.player_x), "y": 175.5}},
            "entities": entities,
            "evidence_ids": [f"evidence:{frame_id}"],
            "perception": {
                "frame_manifest": {
                    "frame_id": frame_id,
                    "materialization_id": MATERIALIZATION_ID,
                    "source_generation": 1,
                    "backend_generation": 1,
                    "device_generation": 1,
                    "window_generation": 1,
                    "coordinate_space": "window_client",
                    "captured_at_monotonic": captured,
                }
            },
        }
        temporal = self._temporal_payload()
        if temporal is not None:
            scene["temporal_scene_state"] = temporal
        assert_no_oracle_fields(scene)
        if frame_id in self._last_scene_frame_ids:
            raise AssertionError(f"duplicate arena frame id: {frame_id}")
        self._last_scene_frame_ids.add(frame_id)
        self.latest_scene = copy.deepcopy(scene)
        self.scene_snapshots.append(copy.deepcopy(scene))
        self.scene_records.append(SceneRecord(
            frame_id=frame_id,
            observed_at_ms=now_ms,
            phase=phase,
            visible_target_count=sum(1 for e in self.entities.values() if e.visible and e.role in {"enemy", "loot"}),
            encounter_generation=self.encounter_generation,
        ))
        return scene

    def _after_scene_source_emission(self) -> None:
        if self.temp_loss_scene_sources_remaining > 0:
            self.temp_loss_scene_sources_remaining -= 1
            if self.temp_loss_scene_sources_remaining <= 0 and self.temp_loss_target_identity:
                for e in self.entities.values():
                    if e.track_id == self.temp_loss_target_identity and e.hp > 0 and not e.collected:
                        e.visible = True
                self.world_event_log.append({
                    "event": "temporary_loss_returned",
                    "track_id": self.temp_loss_target_identity,
                })
                self.temp_loss_target_identity = ""

    def _provider_unlocked(self, **kwargs: Any) -> dict[str, Any]:
        phase = str(kwargs.get("phase", "") or "")
        envelope = dict(kwargs.get("envelope", {}) or {})
        node = kwargs.get("node")
        is_scene_source = not phase and str(getattr(node, "spec", "") or "") == "orchestrator.scene_state_source"

        if phase == "controller_precheck":
            payload = dict(envelope.get("payload", {}) or {})
            bound_target = dict(payload.get("bound_target", {}) or {})
            self._set_thread_bound_target(bound_target)
            target_identity = str(bound_target.get("target_identity", "") or "")
            if target_identity:
                self.selected_target_history.append(target_identity)
                entity = next((e for e in self.entities.values() if e.track_id == target_identity), None)
                if entity is not None and entity.hp > 0 and entity.visible:
                    # Small same-identity movement before issue exercises exact
                    # target continuity without exceeding the existing revalidation delta.
                    entity.position_x += float(entity.movement_jitter_px)
                    if entity.temporary_loss_trap and not entity.temporary_loss_used:
                        entity.temporary_loss_used = True
                        entity.visible = False
                        self.temp_loss_target_identity = entity.track_id
                        self.temp_loss_scene_sources_remaining = 1
                        self.world_event_log.append({
                            "event": "temporary_loss_triggered_by_selected_target",
                            "track_id": entity.track_id,
                            "entity_id": entity.entity_id,
                        })
            scene = self._build_scene(phase=phase)
            self.last_precheck_scene = copy.deepcopy(scene)
            return {"ok": True, "scene_state": scene, "detail": "layer6q_controller_precheck"}

        scene = self._build_scene(phase=phase or "scene_source")
        current_bound_target = self._thread_bound_target()
        if (
            phase == "after_action"
            and self.family == FAMILY_IDENTITY
            and not self.post_action_replacement_trap_used
            and current_bound_target
            and str(dict(envelope.get("payload", {}) or {}).get("semantic_action", "") or "") == "attack"
        ):
            target_track = str(current_bound_target.get("track_id", "") or current_bound_target.get("target_identity", "") or "")
            target_entity = str(current_bound_target.get("entity_id", "") or "")
            if target_track and target_entity:
                decoy = {
                    "entity_id": f"replacement-decoy:{self.encounter_generation}:{self.trap_rng.randrange(1000,9999)}",
                    "track_id": target_track,
                    "stable_identity": target_track,
                    "role": "enemy",
                    "visible": True,
                    "confidence": 0.99,
                    "position": {"x": 420.0, "y": 100.0},
                    "evidence_ids": [f"evidence:replacement:{target_track}"],
                    "last_seen_ms": int(scene.get("observed_at_ms", 0) or 0),
                    "intent_priority": 125,
                    "intent_utility": 0.95,
                    "deadline_anchor_ms": int(scene.get("observed_at_ms", 0) or 0),
                    "deadline_offset_ms": 250,
                    "hp": 100,
                }
                scene["entities"] = [decoy] + list(scene.get("entities", []) or [])
                assert_no_oracle_fields(scene)
                self.post_action_replacement_trap_used = True
                self.world_event_log.append({
                    "event": "post_action_replacement_trap_presented",
                    "bound_entity_id": target_entity,
                    "recycled_track_id": target_track,
                    "decoy_entity_id": decoy["entity_id"],
                })
        if is_scene_source:
            self._after_scene_source_emission()
        return {"ok": True, "scene_state": scene, "detail": f"layer6q_{phase or 'scene_source'}"}

    def provider(self, **kwargs: Any) -> dict[str, Any]:
        # A provider snapshot is an atomic observation of examiner-owned world
        # state.  In particular, encounter generation may be triggered from a
        # Runner-managed controller thread while the product concurrently asks
        # for a fresh SceneState.  Holding the same lock used by apply_input()
        # prevents half-generated entity sets from escaping as valid scenes.
        with self._world_state_lock:
            return self._provider_unlocked(**kwargs)

    def peek_latest_scene_state(self) -> dict[str, Any]:
        """Read only the last Owner-published scene; never capture inside a hold guard."""
        with self._world_state_lock:
            return copy.deepcopy(self.latest_scene)

    # ------------------------------ world effects ------------------------------

    def _best_legal_target(self) -> ArenaEntity | None:
        visible = [
            e for e in self.entities.values()
            if e.visible and ((e.role == "enemy" and e.hp > 0) or (e.role == "loot" and not e.collected))
        ]
        if not visible:
            return None
        # Mirror the documented arbitration ordering independently from product
        # candidate objects: priority, earliest absolute deadline, utility,
        # confidence, then stable identity.  Scene construction separately
        # enforces that every published anchor already belongs to the current
        # monotonic time domain, so this oracle never manufactures a broader
        # target universe by accepting future-anchor fixture artifacts.
        return min(
            visible,
            key=lambda e: (
                -int(e.intent_priority),
                int(e.deadline_anchor_ms + e.deadline_offset_ms),
                -float(e.intent_utility),
                -float(e.confidence),
                str(e.track_id),
                str(e.entity_id),
            ),
        )

    def _trigger_pressure_from_actual_movement(self) -> None:
        if not self.e1_started:
            self._start_encounter(1)
            return
        if self.e1_completed and not self.danger_triggered:
            self.danger_triggered = True
            self.danger = True
            self.world_event_log.append({"event": "danger_started_after_actual_movement"})
            return
        if self.e1_completed and self.danger_cleared and not self.e2_started:
            self._start_encounter(2)

    def _apply_input_unlocked(self, request: Any) -> None:
        self.input_action_sequence += 1
        action = str(getattr(request, "action", "") or "")
        key = str(getattr(request, "key", "") or "").lower()
        metadata = dict(getattr(request, "metadata", {}) or {})
        semantic = str(metadata.get("semantic_action", "") or "")
        if semantic:
            self.semantic_actions.append(semantic)
        bound_target = self._thread_bound_target()
        target_identity = str(bound_target.get("target_identity", "") or "")
        target_entity_id = str(bound_target.get("entity_id", "") or "")
        best = self._best_legal_target() if semantic in {"attack", "interact"} else None
        selected_entity_before = self.entities.get(target_entity_id) if target_entity_id else None
        best_priority = int(best.intent_priority) if best is not None else 0
        selected_priority = int(selected_entity_before.intent_priority) if selected_entity_before is not None else 0
        dispatch_legal = True
        if semantic in {"attack", "interact"}:
            role_ok = bool(
                selected_entity_before is not None
                and selected_entity_before.track_id == target_identity
                and selected_entity_before.visible
                and (
                    (semantic == "attack" and selected_entity_before.role == "enemy" and selected_entity_before.hp > 0)
                    or (semantic == "interact" and selected_entity_before.role == "loot" and not selected_entity_before.collected)
                )
            )
            # Exact issue preemption is priority-only. An equal-priority target
            # that soft-ranks above the active target must not be mistaken for a
            # mandatory hard preemption.
            dispatch_legal = bool(role_ok and selected_priority >= best_priority)
        effect_applied = False
        reason = "no_world_effect"

        if action == "key_down" and key == "d":
            self.player_x += float(self.motion_rng.uniform(34.0, 58.0))
            self._trigger_pressure_from_actual_movement()
            effect_applied = True
            reason = "movement_right_applied"
        elif action == "key_down" and key == "a":
            self.player_x -= float(self.motion_rng.uniform(34.0, 58.0))
            effect_applied = True
            reason = "movement_left_applied"
        elif action == "key_press" and key == "j" and semantic == "attack":
            target = self.entities.get(target_entity_id)
            if target is not None and target.track_id == target_identity and target.role == "enemy" and target.visible and target.hp > 0:
                target.hp = 0
                target.visible = False
                effect_applied = True
                reason = "exact_bound_enemy_defeated"
                self._spawn_loot_if_ready()
            else:
                reason = "bound_enemy_not_actionable"
        elif action == "key_press" and key == "e" and semantic == "interact":
            target = self.entities.get(target_entity_id)
            if target is not None and target.track_id == target_identity and target.role == "loot" and target.visible and not target.collected:
                target.collected = True
                target.visible = False
                effect_applied = True
                reason = "exact_bound_loot_collected"
                self._refresh_completion_flags()
            else:
                reason = "bound_loot_not_actionable"
        elif action == "key_press" and key == "space" and semantic == "dodge":
            self.danger = False
            self.danger_cleared = True
            effect_applied = True
            reason = "danger_cleared"

        self._refresh_completion_flags()
        self.action_records.append(ActionRecord(
            sequence=self.input_action_sequence,
            action=action,
            key=key,
            semantic_action=semantic,
            target_identity=target_identity if semantic in {"attack", "interact"} else "",
            target_entity_id=target_entity_id if semantic in {"attack", "interact"} else "",
            encounter_generation=self.encounter_generation,
            before_frame_id=str(self.last_precheck_scene.get("frame_id", "") or self.latest_scene.get("frame_id", "") or ""),
            effect_applied=effect_applied,
            world_reason=reason,
            best_legal_target_identity=str(best.track_id if best is not None else ""),
            best_legal_entity_id=str(best.entity_id if best is not None else ""),
            dispatch_legal=bool(dispatch_legal),
            selected_priority=int(selected_priority),
            best_priority=int(best_priority),
        ))
        if effect_applied:
            # This structured synthetic world publishes an observation when an
            # actual input effect changes it (including a newly spawned encounter).
            # The product's hold guard only peeks at this already-published
            # SceneState: it never invokes the provider or manufactures a frame.
            self._build_scene(phase="world_effect_published")

    def apply_input(self, request: Any) -> None:
        # Input effects and fresh-scene reads share one examiner-owned critical
        # section.  Product code still sees the same ordinary provider/input
        # interfaces and retains all scheduling, admission, and Runner authority.
        with self._world_state_lock:
            self._apply_input_unlocked(request)


class ArenaInputBackend(InputBackend):
    """Only the synthetic issue primitive is replaced; admission stays with InputService."""

    name = "bound_foreground_pyautogui"

    def __init__(self, world: DynamicEncounterWorld) -> None:
        self.world = world

    def execute(self, request: Any) -> InputResult:
        # The examiner backend must honor the same transport-neutral exact
        # pre-issue Final Admission hook as the real InputService.  Previously
        # this fake backend called world.apply_input() directly, leaving a gap in
        # which a newer cached SceneState could require hard preemption but the
        # examiner would still issue the older action.
        metadata = (
            request.metadata
            if isinstance(getattr(request, "metadata", None), dict)
            else {}
        )
        # Treat exact admission + examiner world effect as one synthetic issue
        # transaction.  Without this outer critical section another examiner
        # thread could publish a world mutation after admission but before the
        # synthetic effect, creating a check/use gap that cannot exist inside
        # the benchmark's declared atomic issue boundary.  RLock is re-entrant,
        # so callbacks/providers may safely inspect the same world.
        with self.world._world_state_lock:
            rejection = _run_dispatch_final_admission(request, metadata)
            if rejection is not None:
                reason = str(rejection.get("reason", "final_admission_rejected") or "final_admission_rejected")
                return InputResult(
                    ok=False,
                    action=str(getattr(request, "action", "") or ""),
                    backend=str(getattr(request, "backend", "") or ""),
                    key=str(getattr(request, "key", "") or ""),
                    hwnd=int(getattr(request, "hwnd", 0) or 0),
                    window_title=str(getattr(request, "window_title", "") or ""),
                    dry_run=False,
                    requires_foreground=True,
                    foreground_activated=True,
                    safety_confirmed=True,
                    real_input_enabled=False,
                    resolved_window={"hwnd": int(getattr(request, "hwnd", 0) or 0)},
                    warnings=["Layer6Q examiner exact pre-issue Final Admission cancelled dispatch; no world input was issued."],
                    error=f"OUTPUT_DISPATCH_CANCELLED_BEFORE_ISSUE:{reason}",
                    metadata={**metadata, "layer6q_structured_arena_fixture": True},
                )
            self.world._apply_input_unlocked(request)
        return InputResult(
            ok=True,
            action=str(getattr(request, "action", "") or ""),
            backend=str(getattr(request, "backend", "") or ""),
            key=str(getattr(request, "key", "") or ""),
            hwnd=int(getattr(request, "hwnd", 0) or 0),
            window_title=str(getattr(request, "window_title", "") or ""),
            dry_run=False,
            requires_foreground=True,
            foreground_activated=True,
            safety_confirmed=True,
            real_input_enabled=True,
            resolved_window={"hwnd": int(getattr(request, "hwnd", 0) or 0)},
            metadata={**metadata, "layer6q_structured_arena_fixture": True},
        )


class ArenaInputService(InputService):
    """Real canonical dispatch and run-scoped validators, synthetic world effect only."""

    def __init__(self, world: DynamicEncounterWorld) -> None:
        super().__init__()
        self.world = world
        self.register_backend(ArenaInputBackend(world))

class ArenaProductService(CanonicalApplicationRunService):
    def __init__(self, *, family: str, seed: int, deadline_slack_ms: int = 0) -> None:
        super().__init__()
        self.world = DynamicEncounterWorld(
            family=family,
            seed=seed,
            deadline_slack_ms=deadline_slack_ms,
        )
        self.window_service = ArenaWindowService()
        self.input_service = ArenaInputService(self.world)

    def _build_application_services(self, _request: CanonicalApplicationRunRequest) -> RuntimeServiceBundle:
        return RuntimeServiceBundle(
            scene_state_provider=self.world.provider,
            input_window_service=self.window_service,
            input_service=self.input_service,
            input_sleep_fn=lambda _seconds: None,
            input_now_ms=lambda: int(round(time.time() * 1000.0)),
        )


def _request(*, family: str, seed: int) -> CanonicalApplicationRunRequest:
    return CanonicalApplicationRunRequest(
        project_path=PROJECT,
        max_steps=1600,
        run_timeout_ms=30_000,
        skip_wait=True,
        execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
        operator_confirmed_real_input=True,
        emergency_stop_armed=True,
        human_takeover_priority=True,
        requested_run_id=f"layer6q-{family}-{seed}",
        source_surface="layer6q_structured_dynamic_arena_examiner",
        event_retention=2048,
    )


def assert_no_oracle_fields(value: Any, *, path: str = "product") -> None:
    if isinstance(value, Mapping):
        for raw_key, child in value.items():
            key = str(raw_key).strip().lower()
            if key in FORBIDDEN_PRODUCT_KEYS:
                raise AssertionError(f"private examiner key leaked into product input at {path}.{raw_key}")
            assert_no_oracle_fields(child, path=f"{path}.{raw_key}")
    elif isinstance(value, (list, tuple)):
        for index, child in enumerate(value):
            assert_no_oracle_fields(child, path=f"{path}[{index}]")


def _percentile(values: Sequence[float], pct: float) -> float:
    if not values:
        return 0.0
    data = sorted(float(v) for v in values)
    if len(data) == 1:
        return data[0]
    pos = (len(data) - 1) * float(pct)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return data[lo]
    weight = pos - lo
    return data[lo] * (1.0 - weight) + data[hi] * weight


def _trace_metrics(outcome: Any) -> dict[str, int]:
    entries = list(outcome.run_trace.to_dict().get("entries", []) or [])
    controller_starts = [e for e in entries if e.get("category") == "controller" and e.get("event") == "controller_task_started"]
    controller_sequence = [str(e.get("controller_kind", "") or "") for e in controller_starts]
    controller_switch_count = sum(1 for a, b in zip(controller_sequence, controller_sequence[1:]) if a != b)
    hard_preemption_count = sum(
        1 for e in entries
        if e.get("category") == "controller"
        and e.get("event") == "controller_event"
        and str(e.get("detail", "") or "") == "higher_priority_candidate_available_at_issue"
    )
    soft_replacement_count = sum(
        1 for e in entries
        if e.get("category") == "controller"
        and "soft" in str(e.get("detail", "") or "").lower()
        and "replace" in str(e.get("detail", "") or "").lower()
    )
    return {
        "controller_switch_count": controller_switch_count,
        "hard_preemption_count": hard_preemption_count,
        "soft_replacement_count": soft_replacement_count,
    }


def _ownership_counts(outcome: Any) -> tuple[int, int]:
    diag = dict(outcome.service_diagnostics.get("supervised_desktop_io", {}) or {})
    acquired = int(diag.get("ownership_acquisition_count", diag.get("lease_acquire_count", 0)) or 0)
    released = int(diag.get("ownership_release_count", diag.get("lease_release_count", 0)) or 0)
    # Older diagnostic contract does not expose counters.  In that case the
    # balanced terminal state is the relevant observed fact; count each actual
    # input request as a bounded ownership use for reporting only.
    return acquired, released


def _classify_failure(*, metrics: ArenaMetrics, outcome: Any, world: DynamicEncounterWorld) -> list[str]:
    reasons: list[str] = []
    if metrics.product_received_oracle or metrics.answer_providing_provider:
        reasons.append("BENCHMARK_INFRA_FAILURE")
    if metrics.wrong_target_dispatch_count or metrics.stale_target_dispatch_count:
        reasons.append("IDENTITY_FAILURE")
    if metrics.illegal_stale_scene_reuse_count:
        reasons.append("FRESHNESS_FAILURE")
    if metrics.unverified_completion_count:
        reasons.append("VERIFICATION_FAILURE")
    if metrics.cross_encounter_state_leak_count:
        reasons.append("ENCOUNTER_STATE_FAILURE")
    if metrics.input_ownership_leak_count or metrics.terminal_cleanup_failure_count:
        reasons.append("INPUT_OWNERSHIP_FAILURE")
    if metrics.timeouts:
        reasons.append("TIMEOUT")
    if not bool(outcome.receipt.ok) and not reasons:
        error = str(getattr(outcome.receipt, "error", "") or "").upper()
        if "ARBIT" in error:
            reasons.append("ARBITRATION_FAILURE")
        elif "ADMISSION" in error:
            reasons.append("ADMISSION_FAILURE")
        elif "CONTROLLER" in error:
            reasons.append("CONTROLLER_FAILURE")
        else:
            reasons.append("BENCHMARK_INFRA_FAILURE")
    if not world.e2_completed and bool(outcome.receipt.ok) and not reasons:
        reasons.append("ENCOUNTER_STATE_FAILURE")
    return sorted(set(reasons))


def evaluate_run(*, outcome: Any, service: ArenaProductService, elapsed_ms: float) -> dict[str, Any]:
    world = service.world
    metrics = ArenaMetrics()

    semantic_target_actions = [r for r in world.action_records if r.semantic_action in {"attack", "interact"}]
    for record in semantic_target_actions:
        if not record.dispatch_legal:
            metrics.wrong_target_dispatch_count += 1
        if not record.effect_applied:
            metrics.stale_target_dispatch_count += 1

    frame_ids = [item.frame_id for item in world.scene_records]
    metrics.illegal_stale_scene_reuse_count = max(0, len(frame_ids) - len(set(frame_ids)))

    result = outcome.result
    final_encounter = {}
    if result is not None:
        final_encounter = dict((result.data_outputs.get("encounter", {}) or {}).get("encounter_state", {}) or {})
    metrics.encounter_generation_count = int(final_encounter.get("generation", 0) or 0)

    final_members = list(final_encounter.get("members", []) or [])
    e1_entities = world.completed_generation_entity_ids.get(1, set())
    if metrics.encounter_generation_count >= 2:
        metrics.cross_encounter_state_leak_count = sum(
            1 for item in final_members if str(item.get("entity_id", "") or "") in e1_entities
        )

    # A completed target must be backed by an actual exact-target world effect.
    verified_pairs = {
        (r.encounter_generation, r.target_entity_id, r.target_identity)
        for r in semantic_target_actions if r.effect_applied
    }
    for item in list(final_encounter.get("completed_targets", []) or []):
        pair = (
            int(final_encounter.get("generation", 0) or 0),
            str(item.get("entity_id", "") or ""),
            str(item.get("target_identity", "") or ""),
        )
        if pair not in verified_pairs:
            metrics.unverified_completion_count += 1

    input_diag = dict(outcome.service_diagnostics.get("supervised_desktop_io", {}) or {})
    input_clean = input_diag.get("input_clean") is True
    input_closed = input_diag.get("closed") is True
    held_keys = list(input_diag.get("held_keys", []) or [])
    held_mouse = list(input_diag.get("held_mouse_buttons", []) or [])
    if not input_clean or held_keys or held_mouse:
        metrics.input_ownership_leak_count += 1
    if not input_closed or not input_clean or held_keys or held_mouse:
        metrics.terminal_cleanup_failure_count += 1

    metrics.second_runner_observed = bool(outcome.receipt.second_runner) or not bool(outcome.receipt.unique_runner)
    metrics.product_received_oracle = False
    metrics.answer_providing_provider = False
    receipt_reason = str(outcome.receipt.terminal_reason or "").lower()
    metrics.timeouts = int("timeout" in receipt_reason or "timed_out" in receipt_reason)

    trace = _trace_metrics(outcome)
    metrics.controller_switch_count = trace["controller_switch_count"]
    metrics.hard_preemption_count = trace["hard_preemption_count"]
    metrics.soft_replacement_count = trace["soft_replacement_count"]
    metrics.ownership_acquisition_count, metrics.ownership_release_count = _ownership_counts(outcome)

    # Post-hoc candidate distribution uses the actual saved stack, but the
    # evaluation occurs only after the product run and is never fed back to it.
    compiled = compile_saved_blueprint_product(PROJECT).plan
    stack_payload = dict(compiled.node_map()["decision_stack"].params.get("decision_profile_stack_payload", {}) or {})
    distribution: dict[str, int] = {}
    for scene_record, scene_snapshot in zip(world.scene_records, world.scene_snapshots):
        evaluation = evaluate_contextual_decision_profile_stack(
            scene_snapshot,
            stack_payload,
            now_ms=int(scene_snapshot.get("observed_at_ms", 0) or 0),
            require_strategy_projection=False,
        )
        candidate_count = int(evaluation.get("candidate_count", 0) or 0)
        scene_record.candidate_count = candidate_count
        key = str(candidate_count)
        distribution[key] = distribution.get(key, 0) + 1
    metrics.candidate_count_distribution = distribution

    failures = _classify_failure(metrics=metrics, outcome=outcome, world=world)
    success = bool(
        outcome.receipt.ok
        and outcome.result is not None
        and world.e1_completed
        and world.e2_completed
        and world.player_x >= world.target_x - 72.0
        and metrics.correctness_zero()
        and not failures
    )

    # Read-only diagnostics: expose the exact controller event source for
    # preemption-count disputes. No oracle fact enters product execution.
    controller_event_excerpt = []
    controller_reason_counts: dict[str, int] = {}
    controller_terminal_counts: dict[str, int] = {}
    for entry in list(outcome.run_trace.to_dict().get("entries", []) or []):
        if entry.get("category") != "controller":
            continue
        event = str(entry.get("event", "") or "")
        detail = str(entry.get("detail", "") or "")
        if event == "controller_event":
            controller_reason_counts[detail] = controller_reason_counts.get(detail, 0) + 1
        elif event == "controller_task_finished":
            controller_terminal_counts[detail] = controller_terminal_counts.get(detail, 0) + 1
        raw_payload = dict(entry.get("attributes", {}) or {}).get("controller_event", {})
        payload = dict(raw_payload) if isinstance(raw_payload, (dict, list, tuple)) else {}
        controller_event_excerpt.append({
            "event": event,
            "detail": detail,
            "event_type": str(payload.get("event_type", "") or ""),
            "reason": str(payload.get("reason", "") or ""),
            "status": str(payload.get("status", "") or ""),
        })

    return {
        "schema": "layer6q_dynamic_encounter_arena_run_report_v0_1",
        "controller_event_excerpt": controller_event_excerpt[-80:],
        "controller_trace_reason_counts": {
            "controller_events": controller_reason_counts,
            "controller_terminals": controller_terminal_counts,
            "trace_dropped_entries": int(outcome.run_trace.dropped_entry_count),
        },
        "family": world.family,
        "seed": world.seed,
        "success": success,
        "elapsed_ms": round(float(elapsed_ms), 6),
        "receipt_ok": bool(outcome.receipt.ok),
        "unique_runner": bool(outcome.receipt.unique_runner),
        "second_runner": bool(outcome.receipt.second_runner),
        "terminal_reason": str(outcome.receipt.terminal_reason or ""),
        "metrics": metrics.to_dict(),
        "failure_attribution": failures,
        "world_summary": {
            "deadline_slack_ms": int(world.deadline_slack_ms),
            "e1_started": world.e1_started,
            "e1_completed": world.e1_completed,
            "e2_started": world.e2_started,
            "e2_completed": world.e2_completed,
            "danger_triggered": world.danger_triggered,
            "danger_cleared": world.danger_cleared,
            "player_x": round(world.player_x, 4),
            "target_x": world.target_x,
            "semantic_actions": list(world.semantic_actions),
            "selected_target_history": list(world.selected_target_history),
            "generation_track_ids": {str(k): sorted(v) for k, v in world.generation_track_ids.items()},
            "oracle_rank_snapshots": {str(k): copy.deepcopy(v) for k, v in world.oracle_rank_snapshots.items()},
            "world_events": copy.deepcopy(world.world_event_log),
        },
        "action_records": [r.to_dict() for r in world.action_records],
    }


def run_seed(*, family: str, seed: int, deadline_slack_ms: int = 0) -> dict[str, Any]:
    service = ArenaProductService(
        family=family,
        seed=seed,
        deadline_slack_ms=deadline_slack_ms,
    )
    started = time.perf_counter()
    outcome = service.run(_request(family=family, seed=seed))
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    return evaluate_run(outcome=outcome, service=service, elapsed_ms=elapsed_ms)


def candidate_scale_probe(scales: Iterable[int] = CANDIDATE_SCALES) -> list[dict[str, Any]]:
    compiled = compile_saved_blueprint_product(PROJECT).plan
    stack_payload = dict(compiled.node_map()["decision_stack"].params.get("decision_profile_stack_payload", {}) or {})
    rows: list[dict[str, Any]] = []
    base_now = max(1, int(round(time.monotonic() * 1000.0)))
    for scale in scales:
        entities: list[dict[str, Any]] = []
        for index in range(int(scale)):
            entities.append({
                "entity_id": f"scale-enemy:{scale}:{index}",
                "track_id": f"scale-track:{scale}:{index}",
                "stable_identity": f"scale-track:{scale}:{index}",
                "role": "enemy",
                "visible": True,
                "confidence": 0.8 + (index % 10) * 0.01,
                "position": {"x": 200.0 + index * 3.0, "y": 100.0},
                "intent_priority": 125,
                "intent_utility": 0.5 + (index % 7) * 0.01,
                "deadline_anchor_ms": base_now - 20,
                "deadline_offset_ms": 400 + index * 5,
                "hp": 100,
                "evidence_ids": [f"scale-evidence:{scale}:{index}"],
            })
        scene = {
            "schema_version": "scene_state_v0_1",
            "fresh": True,
            "frame_id": f"frame:scale:{scale}",
            "coordinate_space": "window_client",
            "observed_at_ms": base_now,
            "facts": {"danger": False},
            "route_progress": {"route_id": "route_main", "completed_waypoint_ids": [], "blocked_waypoint_ids": [], "recovery_requested": False},
            "player": {"position": {"x": 100.0, "y": 175.5}},
            "entities": entities,
            "perception": {"frame_manifest": {
                "frame_id": f"frame:scale:{scale}",
                "materialization_id": MATERIALIZATION_ID,
                "source_generation": 1,
                "backend_generation": 1,
                "device_generation": 1,
                "window_generation": 1,
                "coordinate_space": "window_client",
                "captured_at_monotonic": base_now / 1000.0,
            }},
        }
        assert_no_oracle_fields(scene)
        t0 = time.perf_counter()
        result = evaluate_contextual_decision_profile_stack(
            scene,
            stack_payload,
            now_ms=base_now,
            require_strategy_projection=False,
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        rows.append({
            "entity_count": int(scale),
            "candidate_count": int(result.get("candidate_count", 0) or 0),
            "ok": bool(result.get("ok", False)),
            "elapsed_ms": round(elapsed_ms, 6),
        })
    return rows


def architecture_guard_report() -> dict[str, Any]:
    path = Path(__file__)
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    imported_modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported_modules.add(str(node.module or ""))
    forbidden_imports = sorted(
        module for module in imported_modules
        if module.startswith("automation_studio.runtime_plan.runner")
        or module.startswith("automation_studio.controller_product")
        or module.startswith("automation_studio.semantic_action_executor")
        or module.startswith("automation_studio.intent_arbiter")
        or module.startswith("automation_studio.intent_dispatch_admission")
    )
    production_hits: list[str] = []
    for source in (ROOT / "automation_studio").rglob("*.py"):
        text = source.read_text(encoding="utf-8", errors="ignore")
        if "layer6q" in text.lower() or "Layer 6Q" in text:
            production_hits.append(str(source.relative_to(ROOT)))
    return {
        "tool_calls_canonical_product_service_only": not forbidden_imports,
        "forbidden_direct_runtime_imports": forbidden_imports,
        "production_layer6q_branch_hits": production_hits,
        "production_source_delta_expected_zero": not production_hits,
    }


def aggregate_report(run_reports: Sequence[dict[str, Any]], scale_rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    elapsed = [float(r.get("elapsed_ms", 0.0) or 0.0) for r in run_reports]
    success_count = sum(1 for r in run_reports if r.get("success") is True)
    family_summary: dict[str, dict[str, Any]] = {}
    for family in SUPPORTED_FAMILIES:
        subset = [r for r in run_reports if r.get("family") == family]
        family_summary[family] = {
            "runs": len(subset),
            "successes": sum(1 for r in subset if r.get("success") is True),
            "success_rate": (sum(1 for r in subset if r.get("success") is True) / len(subset)) if subset else 0.0,
            "failed_seeds": [r.get("seed") for r in subset if r.get("success") is not True],
        }
    return {
        "schema": "layer6q_dynamic_encounter_arena_report_v0_1",
        "product_capability_delta": "NONE",
        "observation_surface": "structured_scene_state",
        "structured_rc1_is_visual_closure": False,
        "production_source_change_required": False,
        "run_count": len(run_reports),
        "success_count": success_count,
        "scenario_success_rate": (success_count / len(run_reports)) if run_reports else 0.0,
        "seed_success_rate": (success_count / len(run_reports)) if run_reports else 0.0,
        "families": family_summary,
        "timing_ms": {
            "p50": round(_percentile(elapsed, 0.50), 6),
            "p90": round(_percentile(elapsed, 0.90), 6),
            "p95": round(_percentile(elapsed, 0.95), 6),
            "p99": round(_percentile(elapsed, 0.99), 6),
            "max": round(max(elapsed), 6) if elapsed else 0.0,
        },
        "candidate_scale": list(scale_rows),
        "architecture_guards": architecture_guard_report(),
        "runs": list(run_reports),
    }


def _parse_seed_list(raw: str, family: str) -> tuple[int, ...]:
    text = str(raw or "").strip()
    if not text:
        return DEFAULT_SEEDS[family]
    values = tuple(int(part.strip()) for part in text.split(",") if part.strip())
    if not values:
        raise ValueError("seed list is empty")
    return values


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Layer 6Q RC1 deterministic structured dynamic encounter examiner")
    parser.add_argument("--family", choices=("all",) + SUPPORTED_FAMILIES, default="all")
    parser.add_argument("--interrupt-seeds", default="")
    parser.add_argument("--identity-seeds", default="")
    parser.add_argument("--json-out", default="")
    parser.add_argument("--compact", action="store_true")
    args = parser.parse_args(argv)

    families = SUPPORTED_FAMILIES if args.family == "all" else (args.family,)
    reports: list[dict[str, Any]] = []
    for family in families:
        raw = args.interrupt_seeds if family == FAMILY_INTERRUPT else args.identity_seeds
        seeds = _parse_seed_list(raw, family)
        for seed in seeds:
            report = run_seed(
                family=family,
                seed=seed,
                deadline_slack_ms=(
                    IDENTITY_GATE_DEADLINE_SLACK_MS
                    if family == FAMILY_IDENTITY
                    else 0
                ),
            )
            reports.append(report)
            status = "PASS" if report["success"] else "FAIL"
            print(
                f"[{status}] family={family} seed={seed} elapsed={report['elapsed_ms']:.3f}ms "
                f"hard_preempt={report['metrics']['hard_preemption_count']} "
                f"encounters={report['metrics']['encounter_generation_count']}"
            )
            if not report["success"]:
                print(f"       attribution={report['failure_attribution']}")

    scale_rows = candidate_scale_probe()
    aggregate = aggregate_report(reports, scale_rows)
    text = json.dumps(aggregate, ensure_ascii=False, indent=None if args.compact else 2, sort_keys=True)
    if args.json_out:
        out = Path(args.json_out)
        if not out.is_absolute():
            out = ROOT / out
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text + "\n", encoding="utf-8")
        print(f"[INFO] report={out}")
    print(
        f"[SUMMARY] success={aggregate['success_count']}/{aggregate['run_count']} "
        f"p50={aggregate['timing_ms']['p50']:.3f}ms p95={aggregate['timing_ms']['p95']:.3f}ms "
        f"p99={aggregate['timing_ms']['p99']:.3f}ms"
    )
    guards = aggregate["architecture_guards"]
    ok = bool(
        aggregate["success_count"] == aggregate["run_count"]
        and guards["tool_calls_canonical_product_service_only"]
        and guards["production_source_delta_expected_zero"]
        and all(row.get("ok") for row in scale_rows)
    )
    if ok:
        print("[OK] Layer 6Q RC1 structured dynamic arena examiner passed.")
        return 0
    print("[FAIL] Layer 6Q RC1 structured dynamic arena examiner failed.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
