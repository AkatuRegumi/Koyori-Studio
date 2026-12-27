from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterable

TOY_SCENE_STATE_SCHEMA = "toy_scene_state_report_v0_1"
TOY_SCENE_STATE_CONTRACT = "toy_scene_state_foundation_v0_1"
TOY_SCENE_STATE_JSON = "toy_scene_state.json"
TOY_SCENE_STATE_TXT = "toy_scene_state.txt"


@dataclass(frozen=True)
class ToyObservationEvent:
    event_id: str
    frame_id: int
    observed_ms: int
    expires_ms: int
    label: str
    entity_id: str
    x: float
    confidence: float

    def is_fresh(self, now_ms: int) -> bool:
        return now_ms <= self.expires_ms


@dataclass(frozen=True)
class ToySceneEntity:
    entity_id: str
    label: str
    x: float
    confidence: float
    last_seen_ms: int
    consecutive_hits: int = 1
    missing_frames: int = 0
    source_evidence_ids: tuple[str, ...] = ()

    def with_hit(self, event: ToyObservationEvent) -> "ToySceneEntity":
        return ToySceneEntity(
            entity_id=event.entity_id,
            label=event.label,
            x=float(event.x),
            confidence=float(event.confidence),
            last_seen_ms=int(event.observed_ms),
            consecutive_hits=self.consecutive_hits + 1,
            missing_frames=0,
            source_evidence_ids=(*self.source_evidence_ids, event.event_id)[-8:],
        )

    def with_missing(self) -> "ToySceneEntity":
        return ToySceneEntity(
            entity_id=self.entity_id,
            label=self.label,
            x=self.x,
            confidence=max(0.0, self.confidence - 0.05),
            last_seen_ms=self.last_seen_ms,
            consecutive_hits=self.consecutive_hits,
            missing_frames=self.missing_frames + 1,
            source_evidence_ids=self.source_evidence_ids,
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ToySceneStateSnapshot:
    frame_id: int
    updated_ms: int
    expires_ms: int
    player: ToySceneEntity | None
    targets: tuple[ToySceneEntity, ...]
    current_target: ToySceneEntity | None
    confidence: float
    source_evidence_ids: tuple[str, ...]

    def is_fresh(self, now_ms: int) -> bool:
        return now_ms <= self.expires_ms

    def can_drive_input(self, now_ms: int) -> bool:
        return self.is_fresh(now_ms) and self.player is not None and self.current_target is not None

    def to_dict(self, *, now_ms: int | None = None) -> dict[str, Any]:
        check_ms = self.updated_ms if now_ms is None else int(now_ms)
        return {
            "frame_id": self.frame_id,
            "updated_ms": self.updated_ms,
            "expires_ms": self.expires_ms,
            "fresh_at_now": self.is_fresh(check_ms),
            "can_drive_input": self.can_drive_input(check_ms),
            "player": self.player.to_dict() if self.player else None,
            "targets": [item.to_dict() for item in self.targets],
            "current_target": self.current_target.to_dict() if self.current_target else None,
            "confidence": self.confidence,
            "source_evidence_ids": list(self.source_evidence_ids),
        }


@dataclass(frozen=True)
class ToySceneStateConfig:
    state_ttl_ms: int = 150
    event_ttl_ms: int = 120
    target_loss_tolerance_frames: int = 2
    min_confidence: float = 0.50


@dataclass
class ToySceneStateBuilder:
    config: ToySceneStateConfig = field(default_factory=ToySceneStateConfig)
    player: ToySceneEntity | None = None
    targets: dict[str, ToySceneEntity] = field(default_factory=dict)
    current_target_id: str | None = None
    stale_event_rejections: int = 0
    low_confidence_rejections: int = 0

    def update(self, events: Iterable[ToyObservationEvent], *, frame_id: int, now_ms: int) -> ToySceneStateSnapshot:
        fresh_events: list[ToyObservationEvent] = []
        for event in events:
            if not event.is_fresh(now_ms):
                self.stale_event_rejections += 1
                continue
            if event.confidence < self.config.min_confidence:
                self.low_confidence_rejections += 1
                continue
            fresh_events.append(event)

        seen_target_ids: set[str] = set()
        evidence_ids: list[str] = []
        for event in fresh_events:
            evidence_ids.append(event.event_id)
            if event.label == "player":
                if self.player and self.player.entity_id == event.entity_id:
                    self.player = self.player.with_hit(event)
                else:
                    self.player = ToySceneEntity(
                        entity_id=event.entity_id,
                        label=event.label,
                        x=float(event.x),
                        confidence=float(event.confidence),
                        last_seen_ms=int(event.observed_ms),
                        source_evidence_ids=(event.event_id,),
                    )
            elif event.label == "target":
                seen_target_ids.add(event.entity_id)
                previous = self.targets.get(event.entity_id)
                if previous:
                    self.targets[event.entity_id] = previous.with_hit(event)
                else:
                    self.targets[event.entity_id] = ToySceneEntity(
                        entity_id=event.entity_id,
                        label=event.label,
                        x=float(event.x),
                        confidence=float(event.confidence),
                        last_seen_ms=int(event.observed_ms),
                        source_evidence_ids=(event.event_id,),
                    )

        retained: dict[str, ToySceneEntity] = {}
        for target_id, target in self.targets.items():
            if target_id in seen_target_ids:
                retained[target_id] = target
                continue
            missing = target.with_missing()
            if missing.missing_frames <= self.config.target_loss_tolerance_frames:
                retained[target_id] = missing
        self.targets = retained

        if self.current_target_id not in self.targets:
            self.current_target_id = None
        if self.current_target_id is None and self.targets:
            # Deterministic selection: prefer confidence, then hit continuity, then stable id.
            chosen = sorted(
                self.targets.values(),
                key=lambda item: (-item.confidence, -item.consecutive_hits, item.entity_id),
            )[0]
            self.current_target_id = chosen.entity_id

        current_target = self.targets.get(self.current_target_id) if self.current_target_id else None
        target_values = tuple(sorted(self.targets.values(), key=lambda item: item.entity_id))
        confidence_parts = [entity.confidence for entity in ([self.player] if self.player else []) + list(target_values)]
        confidence = round(sum(confidence_parts) / len(confidence_parts), 4) if confidence_parts else 0.0
        if not evidence_ids and current_target:
            evidence_ids.extend(current_target.source_evidence_ids[-2:])
        if self.player and not evidence_ids:
            evidence_ids.extend(self.player.source_evidence_ids[-2:])

        return ToySceneStateSnapshot(
            frame_id=int(frame_id),
            updated_ms=int(now_ms),
            expires_ms=int(now_ms) + self.config.state_ttl_ms,
            player=self.player,
            targets=target_values,
            current_target=current_target,
            confidence=confidence,
            source_evidence_ids=tuple(dict.fromkeys(evidence_ids)),
        )


def _event(event_id: str, frame_id: int, now_ms: int, label: str, entity_id: str, x: float, confidence: float = 0.96, *, ttl_ms: int = 120) -> ToyObservationEvent:
    return ToyObservationEvent(
        event_id=event_id,
        frame_id=frame_id,
        observed_ms=now_ms,
        expires_ms=now_ms + ttl_ms,
        label=label,
        entity_id=entity_id,
        x=x,
        confidence=confidence,
    )


def _state_summary(name: str, ok: bool, reason: str, snapshot: ToySceneStateSnapshot, *, now_ms: int | None = None) -> dict[str, Any]:
    return {
        "name": name,
        "ok": ok,
        "reason": reason,
        "snapshot": snapshot.to_dict(now_ms=now_ms),
    }


def run_toy_scene_state_matrix() -> dict[str, Any]:
    cfg = ToySceneStateConfig()
    scenarios: list[dict[str, Any]] = []

    # Scenario 1: a target keeps the same identity across several frames.
    builder = ToySceneStateBuilder(cfg)
    stable_ids: list[str | None] = []
    stable_snapshots: list[ToySceneStateSnapshot] = []
    for frame in range(1, 5):
        now = frame * 50
        snap = builder.update(
            [
                _event(f"e_player_{frame}", frame, now, "player", "player", frame * 1.0),
                _event(f"e_target_alpha_{frame}", frame, now, "target", "target_alpha", 100.0 + frame),
            ],
            frame_id=frame,
            now_ms=now,
        )
        stable_snapshots.append(snap)
        stable_ids.append(snap.current_target.entity_id if snap.current_target else None)
    stable_ok = len(set(stable_ids)) == 1 and stable_ids[-1] == "target_alpha" and (stable_snapshots[-1].current_target.consecutive_hits if stable_snapshots[-1].current_target else 0) >= 4
    scenarios.append(_state_summary("target_stable_across_frames", stable_ok, "same_track_id_retained" if stable_ok else "target_identity_changed", stable_snapshots[-1]))

    # Scenario 2: a short target loss is tolerated and retains the current target.
    builder = ToySceneStateBuilder(cfg)
    builder.update([
        _event("e_player_short_1", 1, 50, "player", "player", 0.0),
        _event("e_target_short_1", 1, 50, "target", "target_short", 80.0),
    ], frame_id=1, now_ms=50)
    short_loss = builder.update([
        _event("e_player_short_2", 2, 100, "player", "player", 2.0),
    ], frame_id=2, now_ms=100)
    short_ok = short_loss.current_target is not None and short_loss.current_target.entity_id == "target_short" and short_loss.current_target.missing_frames == 1 and short_loss.can_drive_input(100)
    scenarios.append(_state_summary("short_target_loss_tolerated", short_ok, "target_retained_within_missing_frame_tolerance" if short_ok else "short_loss_not_tolerated", short_loss))

    # Scenario 3: a long target loss clears the current target and stops active behavior.
    long_loss = short_loss
    for frame in (3, 4, 5):
        long_loss = builder.update([
            _event(f"e_player_long_{frame}", frame, frame * 50, "player", "player", frame * 1.0),
        ], frame_id=frame, now_ms=frame * 50)
    long_ok = long_loss.current_target is None and not long_loss.can_drive_input(250)
    scenarios.append(_state_summary("long_target_loss_stops_behavior", long_ok, "target_missing_beyond_tolerance" if long_ok else "long_loss_did_not_stop", long_loss))

    # Scenario 4: an expired SceneState cannot drive input.
    builder = ToySceneStateBuilder(cfg)
    fresh = builder.update([
        _event("e_player_expired", 1, 10, "player", "player", 0.0),
        _event("e_target_expired", 1, 10, "target", "target_expired", 50.0),
    ], frame_id=1, now_ms=10)
    expired_check_ms = fresh.expires_ms + 1
    expired_ok = not fresh.can_drive_input(expired_check_ms)
    scenarios.append(_state_summary("expired_scene_state_rejected", expired_ok, "expired_state_cannot_drive_input" if expired_ok else "expired_state_allowed_input", fresh, now_ms=expired_check_ms))

    # Scenario 5: stale events are rejected before entering the state snapshot.
    builder = ToySceneStateBuilder(cfg)
    stale = ToyObservationEvent("e_stale_target", 1, 0, 20, "target", "stale_target", 70.0, 0.99)
    stale_snapshot = builder.update([stale], frame_id=2, now_ms=100)
    stale_event_ok = builder.stale_event_rejections == 1 and not stale_snapshot.targets and stale_snapshot.current_target is None
    scenarios.append(_state_summary("stale_detection_event_rejected", stale_event_ok, "stale_event_not_promoted_to_state" if stale_event_ok else "stale_event_promoted", stale_snapshot))

    # Scenario 6: no player means the behavior layer cannot drive input even if a target exists.
    builder = ToySceneStateBuilder(cfg)
    no_player = builder.update([
        _event("e_target_no_player", 1, 25, "target", "target_no_player", 90.0),
    ], frame_id=1, now_ms=25)
    no_player_ok = no_player.current_target is not None and not no_player.can_drive_input(25)
    scenarios.append(_state_summary("player_missing_rejects_drive", no_player_ok, "player_required_for_motion_intent" if no_player_ok else "target_drove_without_player", no_player))

    target_stable = next(item["ok"] for item in scenarios if item["name"] == "target_stable_across_frames")
    short_loss_ok = next(item["ok"] for item in scenarios if item["name"] == "short_target_loss_tolerated")
    long_loss_ok = next(item["ok"] for item in scenarios if item["name"] == "long_target_loss_stops_behavior")
    expired_ok_flag = next(item["ok"] for item in scenarios if item["name"] == "expired_scene_state_rejected")
    stale_event_ok_flag = next(item["ok"] for item in scenarios if item["name"] == "stale_detection_event_rejected")
    player_required = next(item["ok"] for item in scenarios if item["name"] == "player_missing_rejects_drive")
    ok = all(item["ok"] for item in scenarios)
    return {
        "schema_version": TOY_SCENE_STATE_SCHEMA,
        "contract": TOY_SCENE_STATE_CONTRACT,
        "ok": ok,
        "real_input": False,
        "continuous_real_input": False,
        "ordinary_runner_integration": False,
        "game_window_required": False,
        "source": "toy_detection_bus_events",
        "scene_state_fields": ["player", "targets", "current_target", "updated_ms", "expires_ms", "confidence", "source_evidence_ids"],
        "target_stable_across_frames": target_stable,
        "short_target_loss_tolerated": short_loss_ok,
        "long_target_loss_stops_behavior": long_loss_ok,
        "expired_scene_state_rejected": expired_ok_flag,
        "stale_detection_event_rejected": stale_event_ok_flag,
        "player_missing_rejects_drive": player_required,
        "scenario_count": len(scenarios),
        "passed_scenario_count": sum(1 for item in scenarios if item["ok"]),
        "scenarios": scenarios,
        "terminal_reason": "toy_scene_state_verified" if ok else "toy_scene_state_failed",
    }


def validate_toy_scene_state(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema_version") != TOY_SCENE_STATE_SCHEMA:
        errors.append("schema_version_mismatch")
    if payload.get("contract") != TOY_SCENE_STATE_CONTRACT:
        errors.append("contract_mismatch")
    for key in ("real_input", "continuous_real_input", "ordinary_runner_integration", "game_window_required"):
        if bool(payload.get(key)):
            errors.append(f"{key}_must_be_false")
    for key in (
        "target_stable_across_frames",
        "short_target_loss_tolerated",
        "long_target_loss_stops_behavior",
        "expired_scene_state_rejected",
        "stale_detection_event_rejected",
        "player_missing_rejects_drive",
    ):
        if not bool(payload.get(key, False)):
            errors.append(f"{key}_failed")
    if int(payload.get("passed_scenario_count", 0)) != int(payload.get("scenario_count", -1)):
        errors.append("scenario_pass_count_mismatch")
    required_fields = {"player", "targets", "current_target", "updated_ms", "expires_ms", "confidence", "source_evidence_ids"}
    if not required_fields.issubset(set(payload.get("scene_state_fields", []))):
        errors.append("scene_state_fields_incomplete")
    if errors and bool(payload.get("ok", False)):
        errors.append("ok_true_with_validation_errors")
    return not errors and bool(payload.get("ok", False)), errors


def render_toy_scene_state(payload: dict[str, Any]) -> str:
    lines = [
        "Toy SceneState Foundation",
        "=========================",
        f"Schema: {payload.get('schema_version', '')}",
        f"Contract: {payload.get('contract', '')}",
        f"OK: {payload.get('ok', False)}",
        f"Source: {payload.get('source', '')}",
        f"Scenarios: {payload.get('passed_scenario_count', 0)}/{payload.get('scenario_count', 0)}",
        f"Real input: {payload.get('real_input', False)}",
        f"Continuous real input: {payload.get('continuous_real_input', False)}",
        f"Ordinary Runner integration: {payload.get('ordinary_runner_integration', False)}",
        "",
        "SceneState fields:",
    ]
    for field_name in payload.get("scene_state_fields", []):
        lines.append(f"  - {field_name}")
    lines.extend([
        "",
        "Safety gates:",
        f"  target stable across frames: {payload.get('target_stable_across_frames', False)}",
        f"  short target loss tolerated: {payload.get('short_target_loss_tolerated', False)}",
        f"  long target loss stops behavior: {payload.get('long_target_loss_stops_behavior', False)}",
        f"  expired SceneState rejected: {payload.get('expired_scene_state_rejected', False)}",
        f"  stale detection event rejected: {payload.get('stale_detection_event_rejected', False)}",
        f"  player missing rejects drive: {payload.get('player_missing_rejects_drive', False)}",
        "",
        "Scenarios:",
    ])
    for scenario in payload.get("scenarios", []):
        snap = scenario.get("snapshot") if isinstance(scenario.get("snapshot"), dict) else {}
        current = snap.get("current_target") if isinstance(snap.get("current_target"), dict) else None
        current_id = current.get("entity_id") if isinstance(current, dict) else None
        player = snap.get("player") if isinstance(snap.get("player"), dict) else None
        player_id = player.get("entity_id") if isinstance(player, dict) else None
        lines.append(
            f"  [{'OK' if scenario.get('ok') else 'FAILED'}] {scenario.get('name')}: "
            f"reason={scenario.get('reason')} current_target={current_id} player={player_id} "
            f"can_drive={snap.get('can_drive_input')} fresh={snap.get('fresh_at_now')}"
        )
    return "\n".join(lines) + "\n"


def write_toy_scene_state(payload: dict[str, Any], output_dir: str | Path = "runs/latest/toy_scene_state") -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / TOY_SCENE_STATE_JSON
    text_path = out / TOY_SCENE_STATE_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    text_path.write_text(render_toy_scene_state(payload), encoding="utf-8")
    return json_path, text_path


__all__ = [
    "TOY_SCENE_STATE_CONTRACT",
    "TOY_SCENE_STATE_SCHEMA",
    "ToyObservationEvent",
    "ToySceneEntity",
    "ToySceneStateBuilder",
    "ToySceneStateConfig",
    "ToySceneStateSnapshot",
    "run_toy_scene_state_matrix",
    "validate_toy_scene_state",
    "render_toy_scene_state",
    "write_toy_scene_state",
]
