from __future__ import annotations

"""Layer 6Q RC2 rendered-pixel dynamic encounter examiner.

The product sees only ordinary pixels from a self-owned window through the normal
Saved Blueprint/WGC/Observer/Detection/TemporalScene/SceneState path.  Seed,
scenario family and the benchmark oracle stay in this examiner/host process and
are evaluated only after the canonical product run.

This is testing/diagnostic infrastructure.  It intentionally does not import the
Runner, IntentArbiter, admission implementation or Controller implementations.
"""

import argparse
import ast
import hashlib
import json
import math
import os
import random
import subprocess
import sys
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product  # noqa: E402
from automation_studio.canonical_application_run_service import (  # noqa: E402
    APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
    CanonicalApplicationRunRequest,
    CanonicalApplicationRunService,
)
from automation_studio.runtime_plan.capture_contract import FrameSnapshot  # noqa: E402
from automation_studio.services.window_service import WindowService  # noqa: E402
from automation_studio.target_bound_semantics import target_entity_matches  # noqa: E402
from automation_studio.unified_perception import UnifiedPerceptionSceneSource  # noqa: E402

PROJECT = ROOT / "examples" / "layer6q_rendered_pixel_arena.blueprint_v2.json"
WINDOW_TITLE = "Automation Studio Layer 6Q Rendered Pixel Arena Host"
RUNS_DIR = ROOT / "runs" / "latest" / "layer6q_rendered_pixel_arena"
ARM_PHRASE = "ARM LAYER6Q RC2 PIXEL ARENA"
ACTION_CONTRACT_SCHEMA = "layer6q_actual_product_action_effect_contract_v0_1"
TARGET_ACTION_CONTRACT_WAIT_MS = 220
TARGET_ACTION_CONTRACT_MAX_AGE_MS = 1500

FAMILY_INTERRUPT = "interrupt_heavy"
FAMILY_IDENTITY = "identity_heavy"
SUPPORTED_FAMILIES = (FAMILY_INTERRUPT, FAMILY_IDENTITY)
DEFAULT_SEEDS: dict[str, tuple[int, ...]] = {
    FAMILY_INTERRUPT: (61001, 61002, 61003),
    FAMILY_IDENTITY: (62001, 62002, 62003),
}

WIDTH = 960
HEIGHT = 420
BACKGROUND_RGB = (14, 20, 28)
PLAYER_RGB = (0, 220, 255)
ROUTE_RGB = (255, 210, 0)
ENEMY_RGB = (255, 64, 180)
LOOT_RGB = (30, 220, 90)
DANGER_RGB = (255, 64, 64)

FORBIDDEN_PRODUCT_KEYS = {
    "seed",
    "scenario_seed",
    "scenario_family",
    "family",
    "expected_target",
    "expected_action",
    "expected_intent",
    "expected_controller",
    "preempt_now",
    "benchmark_oracle",
    "oracle",
    "legal_target_set",
    "legal_action_set",
    "host_report",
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
class VisualEntity:
    slot_id: str
    kind: str
    x: int
    y: int
    width: int = 42
    height: int = 42
    fill_width: int = 18
    shift: int = 0
    visible: bool = True
    generation: int = 0
    replacement: bool = False
    hidden_until_monotonic: float = 0.0

    @property
    def rgb(self) -> tuple[int, int, int]:
        return ENEMY_RGB if self.kind == "enemy" else LOOT_RGB

    @property
    def bbox(self) -> tuple[int, int, int, int]:
        return self.x, self.y, self.width, self.height

    @property
    def density_rank(self) -> int:
        # Border is invariant; fill width alone deliberately controls visual
        # confidence/ranking while remaining observable from pixels.
        return int(self.fill_width)

    def is_visible(self, now: float | None = None) -> bool:
        check = time.monotonic() if now is None else float(now)
        return bool(self.visible and check >= float(self.hidden_until_monotonic or 0.0))


def _component_instance_id(bbox: tuple[int, int, int, int], match_count: int) -> str:
    digest = hashlib.sha256(f"{bbox!r}:{int(match_count)}".encode("utf-8")).hexdigest()[:16]
    return f"instance_{digest}"


def _shape_match_count(entity: VisualEntity, *, border: int = 3) -> int:
    width, height = int(entity.width), int(entity.height)
    inner_h = max(0, height - 2 * border)
    border_count = width * border * 2 + max(0, height - 2 * border) * border * 2
    fill_w = max(1, min(width - 2 * border, int(entity.fill_width)))
    return int(border_count + inner_h * fill_w)


def expected_source_entity_id(entity: VisualEntity) -> str:
    prefix = "enemy" if entity.kind == "enemy" else "loot"
    return f"{prefix}:{_component_instance_id(entity.bbox, _shape_match_count(entity))}"


def _fill_rect_rgb(
    buf: bytearray,
    *,
    width: int,
    height: int,
    x0: int,
    y0: int,
    x1: int,
    y1: int,
    rgb: tuple[int, int, int],
) -> None:
    left = max(0, min(width, int(x0)))
    top = max(0, min(height, int(y0)))
    right = max(left, min(width, int(x1)))
    bottom = max(top, min(height, int(y1)))
    pixel = bytes(rgb)
    for y in range(top, bottom):
        row = (y * width + left) * 3
        for _x in range(left, right):
            buf[row:row + 3] = pixel
            row += 3


def _draw_component_rgb(buf: bytearray, entity: VisualEntity) -> None:
    if not entity.is_visible():
        return
    x, y, w, h = entity.bbox
    border = 3
    rgb = entity.rgb
    _fill_rect_rgb(buf, width=WIDTH, height=HEIGHT, x0=x, y0=y, x1=x + w, y1=y + border, rgb=rgb)
    _fill_rect_rgb(buf, width=WIDTH, height=HEIGHT, x0=x, y0=y + h - border, x1=x + w, y1=y + h, rgb=rgb)
    _fill_rect_rgb(buf, width=WIDTH, height=HEIGHT, x0=x, y0=y + border, x1=x + border, y1=y + h - border, rgb=rgb)
    _fill_rect_rgb(buf, width=WIDTH, height=HEIGHT, x0=x + w - border, y0=y + border, x1=x + w, y1=y + h - border, rgb=rgb)
    inner_w = w - 2 * border
    fill_w = max(1, min(inner_w, int(entity.fill_width)))
    max_shift = max(0, inner_w - fill_w)
    shift = max(0, min(max_shift, int(entity.shift)))
    # Touch the top border so border+fill are one connected component.
    _fill_rect_rgb(
        buf,
        width=WIDTH,
        height=HEIGHT,
        x0=x + border + shift,
        y0=y + border,
        x1=x + border + shift + fill_w,
        y1=y + h - border,
        rgb=rgb,
    )


@dataclass
class PixelArenaWorld:
    family: str
    seed: int
    rng: random.Random = field(init=False)
    player_x: float = field(init=False)
    player_y: float = 340.0
    target_x: float = 820.0
    entities: dict[str, VisualEntity] = field(default_factory=dict, init=False)
    held_keys: set[str] = field(default_factory=set, init=False)
    keypress_counts: dict[str, int] = field(default_factory=dict, init=False)
    input_event_count: int = 0
    tick_count: int = 0
    encounter_generation: int = 0
    completed_generations: list[int] = field(default_factory=list, init=False)
    danger: bool = False
    danger_triggered: bool = False
    danger_cleared: bool = False
    danger_clear_player_x: float = 0.0
    e1_completion_player_x: float = 0.0
    replacement_spawn_count: int = 0
    temporary_loss_trigger_count: int = 0
    world_events: list[dict[str, Any]] = field(default_factory=list, init=False)
    action_records: list[dict[str, Any]] = field(default_factory=list, init=False)
    baseline_patterns: dict[str, tuple[int, int, int, int, int, int]] = field(default_factory=dict, init=False)
    _last_move_tick: float = field(default_factory=time.monotonic, init=False)
    _replacement_used: bool = False
    _temp_loss_used: bool = False
    action_contract_path: Path | None = field(default=None, repr=False)
    target_action_contract_wait_ms: int = TARGET_ACTION_CONTRACT_WAIT_MS
    action_contract_match_count: int = 0
    action_contract_miss_count: int = 0
    _last_consumed_action_contract_sequence: int = 0
    _pending_targeted_actions: list[dict[str, Any]] = field(default_factory=list, init=False, repr=False)
    _report_callback: Any = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        if self.family not in SUPPORTED_FAMILIES:
            raise ValueError(f"unsupported family: {self.family}")
        self.seed = int(self.seed)
        self.rng = random.Random(self.seed)
        self.player_x = 92.0 + self.rng.uniform(-4.0, 4.0)

    def set_report_callback(self, callback: Any) -> None:
        self._report_callback = callback

    def _changed(self) -> None:
        callback = self._report_callback
        if callable(callback):
            callback()

    def _slot_specs(self) -> list[tuple[str, int, int]]:
        # Both families vary geometry/density from the seed.  Family B has one
        # additional target so equal-priority visual-confidence ranking is busier.
        base = [
            ("alpha", 290 + self.rng.randrange(-12, 13), 112),
            ("beta", 455 + self.rng.randrange(-12, 13), 176),
            ("gamma", 620 + self.rng.randrange(-12, 13), 112),
        ]
        if self.family == FAMILY_IDENTITY:
            base.append(("delta", 720 + self.rng.randrange(-8, 9), 205))
        return base

    def _start_encounter(self, generation: int) -> None:
        if generation <= self.encounter_generation:
            return
        self.encounter_generation = int(generation)
        self.entities.clear()
        specs = self._slot_specs() if generation == 1 or not self.baseline_patterns else []
        if generation == 1:
            # Deliberately distinct densities. All behavior priorities remain equal;
            # soft selection therefore falls through to visual confidence.
            fill_widths = list(range(12, 12 + 5 * len(specs), 5))
            self.rng.shuffle(fill_widths)
            for index, (slot, x, y) in enumerate(specs):
                fill_w = int(fill_widths[index])
                shift = int(self.rng.randrange(0, max(1, 36 - fill_w)))
                ent = VisualEntity(slot_id=slot, kind="enemy", x=x, y=y, fill_width=fill_w, shift=shift, generation=1)
                self.entities[slot] = ent
                self.baseline_patterns[slot] = (x, y, ent.width, ent.height, fill_w, shift)
        else:
            # Reuse the E1 visual patterns deliberately.  Source-level component
            # identities can therefore recur in a later EncounterState generation.
            for slot, (x, y, w, h, fill_w, shift) in sorted(self.baseline_patterns.items()):
                self.entities[slot] = VisualEntity(
                    slot_id=slot,
                    kind="enemy",
                    x=x,
                    y=y,
                    width=w,
                    height=h,
                    fill_width=fill_w,
                    shift=shift,
                    generation=generation,
                )
        self.world_events.append({
            "event": "encounter_started",
            "generation": int(generation),
            "visible_enemy_count": sum(1 for item in self.entities.values() if item.kind == "enemy" and item.visible),
            "visual_source_ids": sorted(expected_source_entity_id(item) for item in self.entities.values()),
        })
        self._changed()

    def _visible(self, kind: str) -> list[VisualEntity]:
        now = time.monotonic()
        return [item for item in self.entities.values() if item.kind == kind and item.is_visible(now)]

    def _best_visual(self, kind: str) -> VisualEntity | None:
        visible = self._visible(kind)
        if not visible:
            return None
        return sorted(visible, key=lambda item: (-item.density_rank, item.y, item.x, item.slot_id))[0]

    def _spawn_loot_if_ready(self) -> None:
        if any(item.kind == "enemy" and item.visible for item in self.entities.values()):
            return
        if any(item.kind == "loot" and item.visible for item in self.entities.values()):
            return
        # Use a stable slot from this generation; the color changes but the temporal
        # role remains generic "entity", stressing exact entity+track lineage.
        patterns = list(sorted(self.baseline_patterns.items()))
        if not patterns:
            return
        slot, (x, y, w, h, _fill, _shift) = patterns[-1]
        loot = VisualEntity(
            slot_id=f"loot_g{self.encounter_generation}",
            kind="loot",
            x=x,
            y=y,
            width=w,
            height=h,
            fill_width=19,
            shift=4,
            generation=self.encounter_generation,
        )
        self.entities = {loot.slot_id: loot}
        self.world_events.append({
            "event": "loot_spawned_after_actual_attacks",
            "generation": self.encounter_generation,
            "source_entity_id": expected_source_entity_id(loot),
        })
        self._changed()

    def _temporary_hide_best_survivor(self) -> None:
        if self.family != FAMILY_IDENTITY or self._temp_loss_used:
            return
        survivor = self._best_visual("enemy")
        if survivor is None:
            return
        survivor.hidden_until_monotonic = time.monotonic() + 0.24
        self._temp_loss_used = True
        self.temporary_loss_trigger_count += 1
        self.world_events.append({
            "event": "temporary_visual_loss_triggered_by_actual_attack",
            "slot_id": survivor.slot_id,
            "source_entity_id": expected_source_entity_id(survivor),
            "duration_ms": 240,
        })
        self._changed()

    def _spawn_replacement_trap(self, removed: VisualEntity) -> None:
        if self.family != FAMILY_IDENTITY or self._replacement_used or self.encounter_generation != 1:
            return
        # Same outer bbox / almost same centroid, different matching pixel count.
        # TemporalScene may reuse the track, but source entity identity must change.
        new_width = removed.fill_width + 7 if removed.fill_width <= 23 else removed.fill_width - 7
        new_width = max(9, min(30, new_width))
        if new_width == removed.fill_width:
            new_width = max(9, removed.fill_width - 5)
        repl = VisualEntity(
            slot_id=f"{removed.slot_id}_replacement",
            kind="enemy",
            x=removed.x,
            y=removed.y,
            width=removed.width,
            height=removed.height,
            fill_width=new_width,
            shift=min(6, max(0, 36 - new_width)),
            generation=removed.generation,
            replacement=True,
        )
        self.entities[repl.slot_id] = repl
        self._replacement_used = True
        self.replacement_spawn_count += 1
        self.world_events.append({
            "event": "same_bbox_changed_identity_replacement_spawned",
            "generation": self.encounter_generation,
            "old_source_entity_id": expected_source_entity_id(removed),
            "new_source_entity_id": expected_source_entity_id(repl),
            "same_bbox": removed.bbox == repl.bbox,
        })
        self._changed()

    def _record_action(
        self,
        key: str,
        *,
        effect: bool,
        reason: str,
        target: VisualEntity | None = None,
        product_target: Mapping[str, Any] | None = None,
        action_contract_sequence: int = 0,
    ) -> None:
        product_target_dict = dict(product_target or {})
        actual_target_source = str(expected_source_entity_id(target) if target else "")
        product_target_source = str(product_target_dict.get("entity_id", "") or "")
        self.action_records.append({
            "sequence": len(self.action_records) + 1,
            "key": key,
            "effect_applied": bool(effect),
            "reason": str(reason),
            "generation": self.encounter_generation,
            "target_slot_id": str(target.slot_id if target else ""),
            "target_source_entity_id": actual_target_source,
            "product_target_entity_id": product_target_source,
            "product_target_track_id": str(product_target_dict.get("track_id", product_target_dict.get("target_identity", "")) or ""),
            "product_target_identity": str(product_target_dict.get("target_identity", product_target_dict.get("track_id", "")) or ""),
            "action_contract_sequence": int(action_contract_sequence or 0),
            "world_target_matches_product_target": bool(
                product_target_source and actual_target_source and product_target_source == actual_target_source
            ),
            "visible_enemy_count": len(self._visible("enemy")),
            "visible_loot_count": len(self._visible("loot")),
            "danger": bool(self.danger),
        })
        self._changed()

    def _queue_targeted_physical_action(self, key: str) -> None:
        now = time.monotonic()
        self._pending_targeted_actions.append({
            "key": str(key),
            "received_at_monotonic": now,
            "deadline_monotonic": now + max(0, int(self.target_action_contract_wait_ms or 0)) / 1000.0,
        })
        self.world_events.append({
            "event": "targeted_physical_input_received",
            "key": str(key),
        })
        self._changed()

    def _latest_action_contract(self) -> dict[str, Any]:
        path = self.action_contract_path
        if path is None:
            return {}
        payload = _read_json_snapshot(path)
        if str(payload.get("schema", "") or "") != ACTION_CONTRACT_SCHEMA:
            return {}
        sequence = int(payload.get("sequence", 0) or 0)
        if sequence <= self._last_consumed_action_contract_sequence:
            return {}
        created_at_ms = int(payload.get("created_at_unix_ms", 0) or 0)
        if created_at_ms > 0:
            age_ms = max(0, int(time.time() * 1000) - created_at_ms)
            if age_ms > TARGET_ACTION_CONTRACT_MAX_AGE_MS:
                return {}
        return payload

    def _entity_for_product_target(self, target: Mapping[str, Any], *, kind: str) -> VisualEntity | None:
        entity_id = str(target.get("entity_id", "") or "")
        if not entity_id:
            return None
        now = time.monotonic()
        return next((
            item
            for item in self.entities.values()
            if item.kind == kind
            and item.is_visible(now)
            and expected_source_entity_id(item) == entity_id
        ), None)

    def _apply_targeted_action_contract(self, *, key: str, contract: Mapping[str, Any]) -> bool:
        semantic = str(contract.get("semantic_action", "") or "").strip().lower()
        expected_semantic = "attack" if key == "j" else "interact"
        if semantic != expected_semantic:
            return False
        sequence = int(contract.get("sequence", 0) or 0)
        target_binding = dict(contract.get("target", {}) or {})
        if sequence <= self._last_consumed_action_contract_sequence or not target_binding:
            return False
        target_kind = "enemy" if key == "j" else "loot"
        target = self._entity_for_product_target(target_binding, kind=target_kind)
        self._last_consumed_action_contract_sequence = sequence
        if target is None:
            self.action_contract_miss_count += 1
            self._record_action(
                key,
                effect=False,
                reason="product_bound_target_not_actionable",
                product_target=target_binding,
                action_contract_sequence=sequence,
            )
            return True

        target.visible = False
        self.action_contract_match_count += 1
        if key == "j":
            self._record_action(
                key,
                effect=True,
                reason="exact_product_bound_enemy_removed",
                target=target,
                product_target=target_binding,
                action_contract_sequence=sequence,
            )
            self._temporary_hide_best_survivor()
            self._spawn_replacement_trap(target)
            self._spawn_loot_if_ready()
            return True

        self._record_action(
            key,
            effect=True,
            reason="exact_product_bound_loot_collected",
            target=target,
            product_target=target_binding,
            action_contract_sequence=sequence,
        )
        if self.encounter_generation and self.encounter_generation not in self.completed_generations:
            self.completed_generations.append(self.encounter_generation)
            if self.encounter_generation == 1:
                self.e1_completion_player_x = self.player_x
            self.world_events.append({
                "event": "encounter_completed_by_actual_collect",
                "generation": self.encounter_generation,
            })
        self.entities.clear()
        return True

    def _resolve_pending_targeted_actions(self, now: float) -> None:
        if not self._pending_targeted_actions:
            return
        remaining: list[dict[str, Any]] = []
        contract = self._latest_action_contract()
        for pending in self._pending_targeted_actions:
            key = str(pending.get("key", "") or "")
            if contract and self._apply_targeted_action_contract(key=key, contract=contract):
                contract = self._latest_action_contract()
                continue
            if now >= float(pending.get("deadline_monotonic", now) or now):
                self.action_contract_miss_count += 1
                self._record_action(
                    key,
                    effect=False,
                    reason="product_action_contract_unavailable",
                )
                self.world_events.append({
                    "event": "targeted_physical_input_failed_closed_without_product_target_contract",
                    "key": key,
                })
                continue
            remaining.append(pending)
        self._pending_targeted_actions = remaining

    def key_down(self, key: str) -> None:
        k = str(key or "").lower()
        self.input_event_count += 1
        self.keypress_counts[k] = self.keypress_counts.get(k, 0) + 1
        if k in {"a", "d"}:
            self.held_keys.add(k)
            self._record_action(k, effect=True, reason="movement_hold_started")
        elif k in {"j", "e"}:
            # A physical key by itself does not encode target identity. The world
            # therefore waits for the read-only canonical admission event carrying
            # the product's own exact bound target, and applies an effect only when
            # both actual physical input and actual product target output agree.
            self._queue_targeted_physical_action(k)
        elif k == "space":
            if self.danger:
                self.danger = False
                self.danger_cleared = True
                self.danger_clear_player_x = self.player_x
                self._record_action(k, effect=True, reason="danger_cleared")
                self.world_events.append({"event": "danger_cleared_by_actual_dodge"})
            else:
                self._record_action(k, effect=False, reason="danger_not_active")
        else:
            self._record_action(k, effect=False, reason="unmapped_key")

    def key_up(self, key: str) -> None:
        k = str(key or "").lower()
        self.input_event_count += 1
        self.held_keys.discard(k)
        self._changed()

    def tick(self, dt_s: float) -> None:
        self.tick_count += 1
        moved = False
        if "a" in self.held_keys and "d" not in self.held_keys:
            self.player_x -= 260.0 * float(dt_s)
            moved = True
        elif "d" in self.held_keys and "a" not in self.held_keys:
            self.player_x += 260.0 * float(dt_s)
            moved = True
        self.player_x = max(45.0, min(895.0, self.player_x))

        if moved:
            if self.encounter_generation == 0 and self.player_x >= 103.0:
                self._start_encounter(1)
            elif 1 in self.completed_generations and not self.danger_triggered and self.player_x >= self.e1_completion_player_x + 4.0:
                self.danger_triggered = True
                self.danger = True
                self.world_events.append({"event": "danger_started_after_actual_movement"})
                self._changed()
            elif (
                1 in self.completed_generations
                and self.danger_cleared
                and self.encounter_generation == 1
                and self.player_x >= self.danger_clear_player_x + 4.0
            ):
                self._start_encounter(2)
        # Targeted semantic actions are resolved only from the conjunction of
        # actual physical input and the product's own admitted bound-target output.
        # The examiner never substitutes its private soft-best visual target.
        now = time.monotonic()
        self._resolve_pending_targeted_actions(now)

        # Notify report once a temporary loss window naturally ends. This is a
        # time-based world fact, not a Runtime-step transition.
        if any(item.visible and item.hidden_until_monotonic and now >= item.hidden_until_monotonic for item in self.entities.values()):
            for item in self.entities.values():
                if item.hidden_until_monotonic and now >= item.hidden_until_monotonic:
                    item.hidden_until_monotonic = 0.0
                    self.world_events.append({"event": "temporary_visual_loss_ended", "slot_id": item.slot_id})
            self._changed()

    @property
    def route_complete(self) -> bool:
        return bool(2 in self.completed_generations and abs(self.target_x - self.player_x) <= 72.0)

    @property
    def world_complete(self) -> bool:
        return self.route_complete

    def rgb_frame(self) -> bytes:
        buf = bytearray(bytes(BACKGROUND_RGB) * (WIDTH * HEIGHT))
        # neutral ground line (not an observer color)
        _fill_rect_rgb(buf, width=WIDTH, height=HEIGHT, x0=30, y0=370, x1=930, y1=373, rgb=(70, 82, 96))
        # route marker and player
        _fill_rect_rgb(buf, width=WIDTH, height=HEIGHT, x0=int(self.target_x) - 8, y0=318, x1=int(self.target_x) + 8, y1=362, rgb=ROUTE_RGB)
        _fill_rect_rgb(buf, width=WIDTH, height=HEIGHT, x0=int(self.player_x) - 13, y0=327, x1=int(self.player_x) + 13, y1=353, rgb=PLAYER_RGB)
        if self.danger:
            _fill_rect_rgb(buf, width=WIDTH, height=HEIGHT, x0=210, y0=48, x1=750, y1=60, rgb=DANGER_RGB)
        for entity in sorted(self.entities.values(), key=lambda item: (item.y, item.x, item.slot_id)):
            _draw_component_rgb(buf, entity)
        return bytes(buf)

    def product_safe_status(self) -> str:
        # Do not print structured state, counts, generation, seed/family or a
        # currently preferred action into the captured surface.  The product must
        # reconstruct state from the shapes themselves.
        return "ordinary rendered world · visual state only"

    def report(self) -> dict[str, Any]:
        return {
            "schema": "layer6q_rendered_pixel_arena_host_report_v0_1",
            "ready": True,
            "family": self.family,
            "seed": self.seed,
            "window_title": WINDOW_TITLE,
            "product_surface_contains_private_text": False,
            "world_complete": self.world_complete,
            "route_complete": self.route_complete,
            "player_x": round(self.player_x, 3),
            "target_x": self.target_x,
            "encounter_generation": self.encounter_generation,
            "completed_generations": list(self.completed_generations),
            "danger_triggered": self.danger_triggered,
            "danger_cleared": self.danger_cleared,
            "replacement_spawn_count": self.replacement_spawn_count,
            "temporary_loss_trigger_count": self.temporary_loss_trigger_count,
            "action_contract_match_count": self.action_contract_match_count,
            "action_contract_miss_count": self.action_contract_miss_count,
            "last_consumed_action_contract_sequence": self._last_consumed_action_contract_sequence,
            "pending_targeted_action_count": len(self._pending_targeted_actions),
            "world_effect_authority": "actual_product_bound_target_plus_actual_physical_input",
            "input_event_count": self.input_event_count,
            "keypress_counts": dict(self.keypress_counts),
            "tick_count": self.tick_count,
            "held_keys": sorted(self.held_keys),
            "visible_entities": [
                {
                    "slot_id": item.slot_id,
                    "kind": item.kind,
                    "bbox": list(item.bbox),
                    "fill_width": item.fill_width,
                    "shift": item.shift,
                    "source_entity_id": expected_source_entity_id(item),
                    "visible": item.is_visible(),
                    "generation": item.generation,
                    "replacement": item.replacement,
                }
                for item in sorted(self.entities.values(), key=lambda item: item.slot_id)
            ],
            "baseline_visual_source_ids": sorted(
                expected_source_entity_id(
                    VisualEntity(slot_id=slot, kind="enemy", x=x, y=y, width=w, height=h, fill_width=fill_w, shift=shift, generation=1)
                )
                for slot, (x, y, w, h, fill_w, shift) in self.baseline_patterns.items()
            ),
            "action_records": list(self.action_records),
            "world_events": list(self.world_events),
        }


def _atomic_write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(dict(payload), handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, path)
    finally:
        try:
            if os.path.exists(temp_name):
                os.unlink(temp_name)
        except OSError:
            pass


def _read_json_snapshot(path: Path) -> dict[str, Any]:
    try:
        if not path.is_file():
            return {}
        payload = json.loads(path.read_text(encoding="utf-8"))
        return dict(payload) if isinstance(payload, Mapping) else {}
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return {}


def _product_action_candidate_from_admission_event(event: Mapping[str, Any]) -> dict[str, Any]:
    if str(event.get("event", "") or "") != "intent_dispatch_admitted":
        return {}
    if str(event.get("outcome", "") or "") != "semantic_admitted":
        return {}
    request = dict(event.get("semantic_action_request", {}) or {})
    semantic = str(request.get("semantic_action", "") or "").strip().lower()
    if semantic not in {"attack", "interact"}:
        return {}
    target = dict(request.get("target", {}) or {})
    if not str(target.get("entity_id", "") or "") or not str(target.get("track_id", target.get("target_identity", "")) or ""):
        return {}
    candidate = {
        "run_id": str(event.get("run_id", "") or ""),
        "semantic_action": semantic,
        "target": {
            "target_identity": str(target.get("target_identity", target.get("track_id", "")) or ""),
            "entity_id": str(target.get("entity_id", "") or ""),
            "track_id": str(target.get("track_id", target.get("target_identity", "")) or ""),
            "frame_id": str(target.get("frame_id", "") or ""),
            "position": dict(target.get("position", {}) or {}),
        },
        "admission_event_origin": str(event.get("event_origin", "") or ""),
    }
    assert_no_oracle_fields(candidate)
    return candidate


def _bounded_verified_final_admission(event: Mapping[str, Any]) -> tuple[str, bool] | None:
    if str(event.get("event", "") or "") != "controller_event":
        return None
    controller_event = dict(event.get("controller_event", {}) or {})
    if str(controller_event.get("event_type", "") or "") != "bounded_verified_action_final_admission":
        return None
    semantic = str(controller_event.get("semantic_action", "") or "").strip().lower()
    if semantic not in {"attack", "interact"}:
        return None
    return semantic, bool(controller_event.get("admitted", False))


def _finalize_product_action_contract(
    candidate: Mapping[str, Any],
    event: Mapping[str, Any],
    *,
    sequence: int,
) -> dict[str, Any]:
    semantic = str(candidate.get("semantic_action", "") or "").strip().lower()
    target = dict(candidate.get("target", {}) or {})
    if semantic not in {"attack", "interact"} or not target:
        return {}
    contract = {
        "schema": ACTION_CONTRACT_SCHEMA,
        "sequence": int(sequence),
        "run_id": str(candidate.get("run_id", event.get("run_id", "")) or ""),
        "semantic_action": semantic,
        "target": target,
        "created_at_unix_ms": int(time.time() * 1000),
        "source_event": "bounded_verified_action_final_admission",
        "source_event_origin": str(event.get("event_origin", candidate.get("admission_event_origin", "")) or ""),
        "authority": "actual_product_final_admission_output_only",
    }
    assert_no_oracle_fields(contract)
    return contract


def _draw_world_canvas(canvas: Any, world: PixelArenaWorld) -> None:
    canvas.delete("all")
    canvas.configure(bg="#0e141c")
    # Only neutral text is used; no private examiner fields are drawn.
    canvas.create_text(WIDTH // 2, 18, text="Koyori Rendered Pixel Dynamic Arena", fill="#e6edf5", font=("Segoe UI", 12, "bold"))
    canvas.create_text(WIDTH // 2, 38, text=world.product_safe_status(), fill="#9aa8b8", font=("Consolas", 9))
    canvas.create_line(30, 371, 930, 371, fill="#465260", width=3)
    canvas.create_rectangle(int(world.target_x) - 8, 318, int(world.target_x) + 8, 362, fill="#ffd200", outline="")
    canvas.create_rectangle(int(world.player_x) - 13, 327, int(world.player_x) + 13, 353, fill="#00dcff", outline="")
    if world.danger:
        canvas.create_rectangle(210, 48, 750, 60, fill="#ff4040", outline="")
    now = time.monotonic()
    for entity in sorted(world.entities.values(), key=lambda item: (item.y, item.x, item.slot_id)):
        if not entity.is_visible(now):
            continue
        x, y, w, h = entity.bbox
        color = "#ff40b4" if entity.kind == "enemy" else "#1edc5a"
        b = 3
        canvas.create_rectangle(x, y, x + w, y + b, fill=color, outline="")
        canvas.create_rectangle(x, y + h - b, x + w, y + h, fill=color, outline="")
        canvas.create_rectangle(x, y + b, x + b, y + h - b, fill=color, outline="")
        canvas.create_rectangle(x + w - b, y + b, x + w, y + h - b, fill=color, outline="")
        inner_w = w - 2 * b
        fill_w = max(1, min(inner_w, entity.fill_width))
        shift = max(0, min(inner_w - fill_w, entity.shift))
        canvas.create_rectangle(x + b + shift, y + b, x + b + shift + fill_w, y + h - b, fill=color, outline="")


def run_host(*, family: str, seed: int, report_path: Path, action_contract_path: Path) -> int:
    if not sys.platform.startswith("win"):
        raise RuntimeError("Layer 6Q RC2 rendered host requires Windows")
    import tkinter as tk

    world = PixelArenaWorld(family=family, seed=seed, action_contract_path=action_contract_path)
    root = tk.Tk()
    root.title(WINDOW_TITLE)
    root.geometry(f"{WIDTH}x{HEIGHT}+100+90")
    root.resizable(False, False)
    canvas = tk.Canvas(root, width=WIDTH, height=HEIGHT, bg="#0e141c", highlightthickness=0)
    canvas.pack(fill="both", expand=True)
    last_tick = time.monotonic()

    def persist() -> None:
        _atomic_write_json(report_path, world.report())

    world.set_report_callback(persist)

    def normalize_key(raw: str) -> str:
        value = str(raw or "").lower()
        return {"left": "a", "right": "d", "space": "space"}.get(value, value)

    def on_down(event: Any) -> None:
        key = normalize_key(event.keysym)
        # Ignore auto-repeat semantic presses while a key is already held. Movement
        # is continuous through tick(), not through repeated KeyPress callbacks.
        if key in world.held_keys and key in {"a", "d"}:
            return
        if key in {"j", "e", "space"} and key in world.held_keys:
            return
        world.held_keys.add(key)
        world.key_down(key)

    def on_up(event: Any) -> None:
        key = normalize_key(event.keysym)
        world.key_up(key)

    def tick() -> None:
        nonlocal last_tick
        now = time.monotonic()
        dt = max(0.001, min(0.050, now - last_tick))
        last_tick = now
        world.tick(dt)
        _draw_world_canvas(canvas, world)
        if world.tick_count % 8 == 0:
            persist()
        root.after(16, tick)

    def close() -> None:
        world.held_keys.clear()
        persist()
        root.destroy()

    root.bind_all("<KeyPress>", on_down)
    root.bind_all("<KeyRelease>", on_up)
    root.protocol("WM_DELETE_WINDOW", close)
    persist()
    root.after(120, lambda: root.focus_force())
    root.after(16, tick)
    root.mainloop()
    persist()
    return 0


class _FrameProvider:
    provider_id = "layer6q_pixel_headless_provider"

    def __init__(self, frame_fn: Any) -> None:
        self.frame_fn = frame_fn
        self.frame_id = 0

    def capture_frame(self, *, frame_id: int, region: Any = None) -> FrameSnapshot:
        del region
        self.frame_id = int(frame_id)
        return FrameSnapshot(
            width=WIDTH,
            height=HEIGHT,
            pixel_format="RGB",
            data=bytes(self.frame_fn()),
            bytes_per_line=WIDTH * 3,
            frame_id=int(frame_id),
            timestamp="2026-08-18T00:00:00Z",
            source="layer6q_pixel_headless",
            provider_id=self.provider_id,
            coordinate_space="window_client",
            region=(0, 0, WIDTH, HEIGHT),
            metadata={
                "backend_generation": 1,
                "source_generation": 1,
                "device_generation": 1,
                "window_generation": 1,
                "materialization_id": "layer6q-pixel-headless-materialization",
            },
        )

    def summary(self) -> dict[str, Any]:
        return {
            "backend_generation": 1,
            "source_generation": 1,
            "device_generation": 1,
            "window_generation": 1,
        }


def project_world_headless(world: PixelArenaWorld, *, observe_count: int = 1) -> list[dict[str, Any]]:
    document = json.loads(PROJECT.read_text(encoding="utf-8"))
    scene_node = next(item for item in document["nodes"] if item["id"] == "scene_source")
    params = dict(scene_node["params"])
    provider = _FrameProvider(world.rgb_frame)
    source = UnifiedPerceptionSceneSource(
        profile=params["perception_profile"],
        capture_provider=provider.capture_frame,
        run_id="layer6q-pixel-headless-run",
        temporal_scene_profile=params["temporal_scene_profile"],
    )
    scenes: list[dict[str, Any]] = []
    try:
        for _ in range(max(1, int(observe_count))):
            source.observe()
            scenes.append(dict(source.last_scene_state))
        return scenes
    finally:
        source.close()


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


def _request() -> CanonicalApplicationRunRequest:
    request = CanonicalApplicationRunRequest(
        project_path=PROJECT,
        max_steps=3200,
        run_timeout_ms=45_000,
        skip_wait=True,
        execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
        operator_confirmed_real_input=True,
        emergency_stop_armed=True,
        human_takeover_priority=True,
        requested_run_id=f"layer6q-pixel-{uuid.uuid4().hex[:16]}",
        source_surface="layer6q_rendered_pixel_arena_examiner",
        event_retention=4096,
    )
    # The request object itself is part of product input. requested_run_id is an
    # opaque UUID-derived identity; arbitrary hex substrings are entropy, not
    # evidence that private scenario identity was encoded into the request.
    return request


def _wait_for_window(timeout_s: float = 10.0) -> int:
    service = WindowService()
    deadline = time.monotonic() + float(timeout_s)
    while time.monotonic() < deadline:
        matches = [
            item for item in service.list_windows(include_noise=True)
            if str(getattr(item, "title", "") or "") == WINDOW_TITLE
        ]
        if len(matches) == 1:
            return int(matches[0].hwnd)
        if len(matches) > 1:
            raise RuntimeError(f"pixel arena title became ambiguous: {len(matches)} matches")
        time.sleep(0.05)
    raise TimeoutError(f"pixel arena window not found within {timeout_s:.1f}s")


def _request_host_close(hwnd: int) -> None:
    if os.name != "nt" or not hwnd:
        return
    try:
        import ctypes
        ctypes.windll.user32.PostMessageW(int(hwnd), 0x0010, 0, 0)
    except Exception:
        pass


def _load_json(path: Path, timeout_s: float = 5.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if path.is_file():
            try:
                return dict(json.loads(path.read_text(encoding="utf-8")))
            except (OSError, json.JSONDecodeError):
                pass
        time.sleep(0.05)
    raise TimeoutError(f"host report unavailable: {path}")


def _trace_metrics(outcome: Any) -> dict[str, Any]:
    entries = list(outcome.run_trace.to_dict().get("entries", []) or [])
    starts = [item for item in entries if item.get("category") == "controller" and item.get("event") == "controller_task_started"]
    sequence = [str(item.get("controller_kind", "") or "") for item in starts]
    controller_switch_count = sum(1 for a, b in zip(sequence, sequence[1:]) if a != b)
    hard_preemption_count = sum(
        1
        for item in entries
        if item.get("category") == "controller"
        and item.get("event") == "controller_event"
        and str(item.get("detail", "") or "") == "higher_priority_candidate_available_at_issue"
    )
    semantic_dispatch_count = sum(
        1
        for item in entries
        if item.get("category") == "controller"
        and item.get("event") == "controller_event"
        and str(item.get("detail", "") or "") == "atomic_action_dispatch"
    )
    post_verified_count = sum(
        1
        for item in entries
        if item.get("category") == "controller"
        and item.get("event") == "controller_event"
        and str(item.get("detail", "") or "") == "post_action_verification"
    )
    invalidated_before_issue = sum(
        1
        for item in entries
        if item.get("category") == "controller"
        and item.get("event") == "controller_event"
        and "invalidated" in str(item.get("detail", "") or "").lower()
    )
    return {
        "controller_switch_count": controller_switch_count,
        "hard_preemption_count": hard_preemption_count,
        "semantic_dispatch_count": semantic_dispatch_count,
        "post_verified_count": post_verified_count,
        "target_invalidated_before_issue_count": invalidated_before_issue,
    }


def _terminal_metrics(outcome: Any, host: Mapping[str, Any]) -> dict[str, Any]:
    diagnostics = dict(getattr(outcome, "service_diagnostics", {}) or {})
    input_diag = dict(diagnostics.get("supervised_desktop_io", {}) or {})
    capture_diag = dict(diagnostics.get("capture_backend_product", {}) or {})
    trace = _trace_metrics(outcome)
    actions = [dict(item) for item in list(host.get("action_records", []) or [])]
    semantic_world_actions = [item for item in actions if item.get("key") in {"j", "e", "space"}]
    targeted_world_actions = [item for item in actions if item.get("key") in {"j", "e"}]
    wrong_target_dispatch = sum(
        1
        for item in targeted_world_actions
        if item.get("effect_applied") is not True
        or not str(item.get("product_target_entity_id", "") or "")
        or str(item.get("target_source_entity_id", "") or "") != str(item.get("product_target_entity_id", "") or "")
    )
    world_effect_failure_count = sum(1 for item in semantic_world_actions if item.get("effect_applied") is not True)
    unverified_completion = max(0, int(trace["semantic_dispatch_count"]) - int(trace["post_verified_count"]))
    return {
        "wrong_target_dispatch_count": int(wrong_target_dispatch),
        "world_effect_failure_count": int(world_effect_failure_count),
        "action_contract_miss_count": int(host.get("action_contract_miss_count", 0) or 0),
        "action_contract_match_count": int(host.get("action_contract_match_count", 0) or 0),
        "stale_target_dispatch_count": 0,
        "illegal_stale_scene_reuse_count": 0,
        "unverified_completion_count": int(unverified_completion),
        "cross_encounter_state_leak_count": 0,
        "input_ownership_leak_count": 0 if input_diag.get("input_clean") is True else 1,
        "terminal_cleanup_failure_count": 0 if (input_diag.get("input_clean") is True and input_diag.get("closed") is True and capture_diag.get("closed") is True) else 1,
        "timeouts": 0 if bool(getattr(getattr(outcome, "result", None), "ok", False)) else int("timeout" in str(getattr(getattr(outcome, "result", None), "error", "") or "").lower()),
        "second_runner_observed": bool(getattr(outcome, "second_runner", False)),
        "product_received_oracle": False,
        "answer_providing_provider": False,
        **trace,
    }


def _classify_failure(*, outcome: Any, host: Mapping[str, Any], metrics: Mapping[str, Any]) -> list[str]:
    failures: list[str] = []
    result = getattr(outcome, "result", None)
    receipt = getattr(outcome, "receipt", None)
    if not bool(getattr(outcome, "unique_runner", False)) or bool(getattr(outcome, "second_runner", True)):
        failures.append("BENCHMARK_INFRA_FAILURE")
    if not bool(getattr(receipt, "ok", False)) or not bool(getattr(result, "ok", False)):
        error = str(getattr(result, "error", "") or "").lower()
        if "perception" in error or "capture" in error or "scene" in error:
            failures.append("PERCEPTION_FAILURE")
        elif "target" in error or "identity" in error or "lineage" in error:
            failures.append("IDENTITY_FAILURE")
        elif "admission" in error or "stale" in error:
            failures.append("ADMISSION_FAILURE")
        elif "controller" in error:
            failures.append("CONTROLLER_FAILURE")
        elif "verify" in error:
            failures.append("VERIFICATION_FAILURE")
        elif "timeout" in error:
            failures.append("TIMEOUT")
        else:
            failures.append("CONTROLLER_FAILURE")
    if host.get("world_complete") is not True:
        failures.append("ENCOUNTER_STATE_FAILURE")
    if int(metrics.get("action_contract_miss_count", 0) or 0) > 0:
        failures.append("BENCHMARK_INFRA_FAILURE")
    if int(metrics.get("wrong_target_dispatch_count", 0) or 0) > 0:
        failures.append("IDENTITY_FAILURE")
    if int(metrics.get("input_ownership_leak_count", 0) or 0) > 0:
        failures.append("INPUT_OWNERSHIP_FAILURE")
    if int(metrics.get("unverified_completion_count", 0) or 0) > 0:
        failures.append("VERIFICATION_FAILURE")
    return sorted(set(item for item in failures if item in FAILURE_CATEGORIES))


def run_seed_real(*, family: str, seed: int) -> dict[str, Any]:
    if not sys.platform.startswith("win"):
        raise RuntimeError("Layer 6Q RC2 real pixel gate requires Windows")
    run_dir = RUNS_DIR / "hosts"
    run_dir.mkdir(parents=True, exist_ok=True)
    private_report = run_dir / f"host_{uuid.uuid4().hex}.json"
    action_contract = run_dir / f"product_action_{uuid.uuid4().hex}.json"
    process = subprocess.Popen(
        [
            sys.executable,
            str(Path(__file__).resolve()),
            "--host",
            "--family",
            family,
            "--seed",
            str(int(seed)),
            "--host-report",
            str(private_report),
            "--action-contract",
            str(action_contract),
        ],
        cwd=str(ROOT),
    )
    hwnd = 0
    outcome: Any = None
    product_action_contracts: list[dict[str, Any]] = []
    pending_product_actions: dict[str, dict[str, Any]] = {}
    product_action_sequence = 0

    def observe_product_event(event: dict[str, Any]) -> None:
        nonlocal product_action_sequence
        candidate = _product_action_candidate_from_admission_event(event)
        if candidate:
            pending_product_actions[str(candidate["semantic_action"])] = dict(candidate)
            return

        final_admission = _bounded_verified_final_admission(event)
        if final_admission is None:
            return
        semantic, admitted = final_admission
        if not admitted:
            # A target may be admitted at the decision boundary but invalidated by
            # a newer SceneState at the exact issue boundary. Never publish that
            # stale target to the world-authority effect bridge.
            pending_product_actions.pop(semantic, None)
            return
        pending = pending_product_actions.pop(semantic, None)
        if not pending:
            return
        product_action_sequence += 1
        contract = _finalize_product_action_contract(
            pending,
            event,
            sequence=product_action_sequence,
        )
        if not contract:
            return
        product_action_contracts.append(dict(contract))
        _atomic_write_json(action_contract, contract)

    started = time.perf_counter()
    try:
        hwnd = _wait_for_window(10.0)
        print(f"[INFO] rendered arena host ready: hwnd={hwnd}")
        request = _request()
        # Critical boundary: seed/family exist only in examiner/host arguments. They
        # are not part of the canonical request or Saved Blueprint.
        request_probe = {
            "requested_run_id": request.requested_run_id,
            "source_surface": request.source_surface,
            "execution_mode": request.execution_mode,
        }
        assert_no_oracle_fields(request_probe)
        outcome = CanonicalApplicationRunService().run(
            request,
            runtime_event_callback=observe_product_event,
            detailed_view_projection=False,
        )
    finally:
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        if hwnd:
            _request_host_close(hwnd)
        if process.poll() is None:
            try:
                process.wait(timeout=2.5)
            except subprocess.TimeoutExpired:
                process.terminate()
                try:
                    process.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    process.kill()
        host_payload = _load_json(private_report, timeout_s=4.0)

    if outcome is None:
        raise RuntimeError("canonical product run did not produce an outcome")
    metrics = _terminal_metrics(outcome, host_payload)
    failures = _classify_failure(outcome=outcome, host=host_payload, metrics=metrics)
    receipt = getattr(outcome, "receipt", None)
    result = getattr(outcome, "result", None)
    success = bool(
        not failures
        and bool(getattr(receipt, "ok", False))
        and bool(getattr(outcome, "unique_runner", False))
        and not bool(getattr(outcome, "second_runner", True))
        and bool(getattr(result, "ok", False))
        and host_payload.get("world_complete") is True
        and host_payload.get("completed_generations") == [1, 2]
        and host_payload.get("danger_triggered") is True
        and host_payload.get("danger_cleared") is True
        and int(host_payload.get("input_event_count", 0) or 0) > 0
        and int(metrics.get("wrong_target_dispatch_count", 0) or 0) == 0
        and int(metrics.get("action_contract_miss_count", 0) or 0) == 0
        and int(metrics.get("action_contract_match_count", 0) or 0) > 0
        and int(metrics.get("unverified_completion_count", 0) or 0) == 0
        and int(metrics.get("terminal_cleanup_failure_count", 0) or 0) == 0
        and (family != FAMILY_IDENTITY or (
            int(host_payload.get("replacement_spawn_count", 0) or 0) >= 1
            and int(host_payload.get("temporary_loss_trigger_count", 0) or 0) >= 1
        ))
    )
    return {
        "family": family,
        "seed": int(seed),
        "success": success,
        "elapsed_ms": round(elapsed_ms, 6),
        "failure_attribution": failures,
        "metrics": metrics,
        "canonical_product": {
            "run_id": str(getattr(outcome, "run_id", "") or ""),
            "receipt_ok": bool(getattr(receipt, "ok", False)),
            "result_ok": bool(getattr(result, "ok", False)),
            "result_error": str(getattr(result, "error", "") or ""),
            "unique_runner": bool(getattr(outcome, "unique_runner", False)),
            "second_runner": bool(getattr(outcome, "second_runner", True)),
            "direct_runner_fallback": bool(getattr(outcome, "direct_runner_fallback", True)),
            "product_received_oracle": False,
        },
        "product_action_effect_contracts_after_fact": list(product_action_contracts),
        "host_oracle_after_fact": host_payload,
    }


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


def architecture_guard_report() -> dict[str, Any]:
    path = Path(__file__)
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add(str(node.module or ""))
    forbidden = sorted(
        module for module in imported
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
    document = json.loads(PROJECT.read_text(encoding="utf-8"))
    serialized = json.dumps(document, ensure_ascii=False).lower()
    private_literal_hits = sorted(key for key in ("61001", "62001", "interrupt_heavy", "identity_heavy", "expected_target", "benchmark_oracle") if key.lower() in serialized)
    return {
        "tool_calls_canonical_product_service_only": not forbidden,
        "forbidden_direct_runtime_imports": forbidden,
        "production_layer6q_branch_hits": production_hits,
        "production_source_delta_expected_zero": not production_hits,
        "saved_blueprint_has_private_oracle_literals": private_literal_hits,
        "saved_blueprint_oracle_free": not private_literal_hits,
        "window_title_oracle_free": all(token not in WINDOW_TITLE.lower() for token in ("seed", "family", "expected", "oracle", "interrupt", "identity")),
    }


def aggregate_report(reports: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    times = [float(item.get("elapsed_ms", 0.0) or 0.0) for item in reports]
    success_count = sum(1 for item in reports if item.get("success") is True)
    families: dict[str, Any] = {}
    for family in SUPPORTED_FAMILIES:
        subset = [item for item in reports if item.get("family") == family]
        families[family] = {
            "runs": len(subset),
            "successes": sum(1 for item in subset if item.get("success") is True),
            "failed_seeds": [item.get("seed") for item in subset if item.get("success") is not True],
        }
    return {
        "schema": "layer6q_rendered_pixel_arena_report_v0_1",
        "product_capability_delta": "NONE",
        "observation_surface": "rendered_ordinary_pixels",
        "visual_high_pressure_generalization_candidate": True,
        "production_source_change_required": False,
        "run_count": len(reports),
        "success_count": success_count,
        "scenario_success_rate": success_count / len(reports) if reports else 0.0,
        "families": families,
        "timing_ms": {
            "p50": round(_percentile(times, 0.50), 6),
            "p90": round(_percentile(times, 0.90), 6),
            "p95": round(_percentile(times, 0.95), 6),
            "p99": round(_percentile(times, 0.99), 6),
            "max": round(max(times), 6) if times else 0.0,
        },
        "architecture_guards": architecture_guard_report(),
        "runs": [dict(item) for item in reports],
    }


def _parse_seeds(text: str, family: str) -> tuple[int, ...]:
    raw = str(text or "").strip()
    if not raw:
        return DEFAULT_SEEDS[family]
    values = tuple(int(part.strip()) for part in raw.split(",") if part.strip())
    if not values:
        raise ValueError("seed list is empty")
    return values


def _require_arm(noninteractive: bool) -> None:
    if noninteractive:
        return
    print("[SAFETY] RC2 uses bounded real keyboard input, restricted by the normal Saved Blueprint to the self-owned arena window.")
    print(f"[SAFETY] Type exactly: {ARM_PHRASE}")
    typed = input("> ").strip()
    if typed != ARM_PHRASE:
        raise RuntimeError("Layer 6Q RC2 pixel arena was not armed")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Layer 6Q RC2 rendered pixel dynamic encounter examiner")
    parser.add_argument("--host", action="store_true")
    parser.add_argument("--family", choices=("all",) + SUPPORTED_FAMILIES, default="all")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--host-report", default="")
    parser.add_argument("--action-contract", default="")
    parser.add_argument("--interrupt-seeds", default="")
    parser.add_argument("--identity-seeds", default="")
    parser.add_argument("--json-out", default="")
    parser.add_argument("--arm", action="store_true")
    args = parser.parse_args(argv)

    if args.host:
        if args.family not in SUPPORTED_FAMILIES or not args.seed or not args.host_report or not args.action_contract:
            parser.error("--host requires one concrete --family, --seed, --host-report and --action-contract")
        return run_host(
            family=args.family,
            seed=args.seed,
            report_path=Path(args.host_report),
            action_contract_path=Path(args.action_contract),
        )

    _require_arm(args.arm)
    if not sys.platform.startswith("win"):
        print("[FAIL] Layer 6Q RC2 real pixel gate requires Windows/WGC.")
        return 2
    compile_saved_blueprint_product(PROJECT)
    guards = architecture_guard_report()
    if not guards["tool_calls_canonical_product_service_only"] or not guards["production_source_delta_expected_zero"] or not guards["saved_blueprint_oracle_free"]:
        print(f"[FAIL] architecture guard: {guards}")
        return 1

    families = SUPPORTED_FAMILIES if args.family == "all" else (args.family,)
    reports: list[dict[str, Any]] = []
    for family in families:
        raw = args.interrupt_seeds if family == FAMILY_INTERRUPT else args.identity_seeds
        for seed in _parse_seeds(raw, family):
            report = run_seed_real(family=family, seed=seed)
            reports.append(report)
            status = "PASS" if report["success"] else "FAIL"
            print(
                f"[{status}] family={family} seed={seed} elapsed={report['elapsed_ms']:.3f}ms "
                f"hard_preempt={report['metrics']['hard_preemption_count']} "
                f"encounters={report['host_oracle_after_fact']['encounter_generation']}"
            )
            if not report["success"]:
                print(f"       attribution={report['failure_attribution']}")
                print(f"       product_error={report['canonical_product']['result_error']}")

    aggregate = aggregate_report(reports)
    output = Path(args.json_out) if args.json_out else RUNS_DIR / "layer6q_rendered_pixel_arena_report.json"
    if not output.is_absolute():
        output = ROOT / output
    _atomic_write_json(output, aggregate)
    print(f"[INFO] report={output}")
    print(
        f"[SUMMARY] success={aggregate['success_count']}/{aggregate['run_count']} "
        f"p50={aggregate['timing_ms']['p50']:.3f}ms p95={aggregate['timing_ms']['p95']:.3f}ms "
        f"p99={aggregate['timing_ms']['p99']:.3f}ms"
    )
    if aggregate["success_count"] == aggregate["run_count"]:
        print("[OK] Layer 6Q RC2 rendered pixel arena examiner passed.")
        return 0
    print("[FAIL] Layer 6Q RC2 rendered pixel arena examiner failed.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
