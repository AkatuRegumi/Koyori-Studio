from __future__ import annotations

from dataclasses import asdict, dataclass, field
from math import hypot
from typing import Any

from automation_studio.intent_arbiter import BehaviorIntentCandidate

SCENE_CONDITION_EVALUATOR_OP = "scene_condition_evaluator"
SCENE_STATE_SCHEMA = "reactive_scene_state_v0_1"
SCENE_CONDITION_EVALUATION_SCHEMA = "scene_condition_evaluation_result_v0_1"
SCENE_CONDITION_EVALUATION_CONTRACT = "reactive_scene_state_condition_evaluator_v0_1"


@dataclass(frozen=True)
class ConditionDecision:
    condition_id: str
    matched: bool
    candidate_id: str = ""
    reason: str = ""
    evidence_ids: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["evidence_ids"] = list(self.evidence_ids)
        return payload


@dataclass
class SceneConditionEvaluationResult:
    ok: bool
    scene_fresh: bool
    outcome: str
    candidates: list[BehaviorIntentCandidate] = field(default_factory=list)
    decisions: list[ConditionDecision] = field(default_factory=list)
    detail: str = ""
    diagnostics: dict[str, Any] = field(default_factory=dict)
    schema_version: str = SCENE_CONDITION_EVALUATION_SCHEMA
    contract: str = SCENE_CONDITION_EVALUATION_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": bool(self.ok),
            "scene_fresh": bool(self.scene_fresh),
            "outcome": str(self.outcome),
            "candidates": [item.to_dict() for item in self.candidates],
            "decisions": [item.to_dict() for item in self.decisions],
            "detail": str(self.detail),
            "diagnostics": dict(self.diagnostics),
            "schema_version": self.schema_version,
            "contract": self.contract,
            "real_input": False,
        }


def _dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, dict) else {}


def _evidence_ids(*values: Any) -> tuple[str, ...]:
    result: list[str] = []
    for value in values:
        if isinstance(value, str):
            values_iter = [value]
        elif isinstance(value, (list, tuple, set)):
            values_iter = value
        else:
            continue
        for item in values_iter:
            text = str(item or "").strip()
            if text and text not in result:
                result.append(text)
    return tuple(result)


def _position(value: Any) -> tuple[float, float] | None:
    if isinstance(value, dict):
        if "x" in value and "y" in value:
            try:
                return float(value["x"]), float(value["y"])
            except (TypeError, ValueError):
                return None
    if isinstance(value, (list, tuple)) and len(value) >= 2:
        try:
            return float(value[0]), float(value[1])
        except (TypeError, ValueError):
            return None
    return None


def _scene_is_fresh(scene_state: dict[str, Any], *, now_ms: int) -> tuple[bool, str]:
    if "fresh" not in scene_state:
        return False, "scene_state_freshness_unknown"
    if scene_state.get("fresh") is not True:
        return False, "scene_state_explicitly_stale"
    expires_at_ms = int(scene_state.get("expires_at_ms", 0) or 0)
    if expires_at_ms > 0 and int(now_ms) > expires_at_ms:
        return False, "scene_state_expired"
    observed_at_ms = int(scene_state.get("observed_at_ms", 0) or 0)
    max_age_ms = int(scene_state.get("max_age_ms", 0) or 0)
    if observed_at_ms > 0 and max_age_ms > 0 and int(now_ms) - observed_at_ms > max_age_ms:
        return False, "scene_state_age_exceeded"
    return True, "scene_state_fresh"


def project_scene_entity_count(scene_state: Any, *, role: str, entity_id: str, now_ms: int) -> int | None:
    if not isinstance(scene_state, dict) or not _scene_is_fresh(scene_state, now_ms=now_ms)[0]:
        return None
    counts = _dict(scene_state.get("entity_counts_by_id" if entity_id else "entity_counts"))
    value = counts.get(entity_id or role)
    return value if type(value) is int and value >= 0 else None


def evaluate_scene_state_conditions(
    scene_state: Any,
    *,
    now_ms: int = 0,
    hp_low_threshold: float = 0.30,
    move_priority: int = 30,
    potion_priority: int = 80,
    open_menu_priority: int = 20,
    candidate_ttl_ms: int = 800,
) -> SceneConditionEvaluationResult:
    """Produce semantic candidates from one SceneState without dispatching input.

    This evaluator only answers *what may be worth doing*. It never chooses the
    winner, never executes an action, and never imports Controller/Input/Qt code.
    V4.212's IntentArbiter remains the only selector of one ActiveIntent.
    """

    if not isinstance(scene_state, dict):
        return SceneConditionEvaluationResult(
            ok=False,
            scene_fresh=False,
            outcome="failure",
            detail="scene_state_must_be_dict",
            diagnostics={"real_input": False, "malformed_scene_state": True},
        )

    scene = dict(scene_state)
    schema_version = str(scene.get("schema_version", SCENE_STATE_SCHEMA) or SCENE_STATE_SCHEMA)
    frame_id = str(scene.get("frame_id", "frame:unknown") or "frame:unknown")
    base_evidence = _evidence_ids(scene.get("evidence_ids", ()), f"scene:{frame_id}")
    fresh, fresh_reason = _scene_is_fresh(scene, now_ms=int(now_ms))
    if not fresh:
        return SceneConditionEvaluationResult(
            ok=True,
            scene_fresh=False,
            outcome="no_candidate",
            candidates=[],
            decisions=[
                ConditionDecision(
                    condition_id="scene_freshness",
                    matched=False,
                    reason=fresh_reason,
                    evidence_ids=base_evidence,
                )
            ],
            detail=fresh_reason,
            diagnostics={
                "real_input": False,
                "scene_state_schema": schema_version,
                "frame_id": frame_id,
                "candidate_count": 0,
            },
        )

    player = _dict(scene.get("player"))
    navigation = _dict(scene.get("navigation"))
    inventory = _dict(scene.get("inventory"))
    ui = _dict(scene.get("ui"))
    requests = _dict(scene.get("requests"))

    created_at_ms = int(scene.get("observed_at_ms", now_ms) or now_ms)
    expires_at_ms = int(now_ms) + max(1, int(candidate_ttl_ms))
    candidates: list[BehaviorIntentCandidate] = []
    decisions: list[ConditionDecision] = []

    # UsePotion candidate -------------------------------------------------
    try:
        hp_ratio = float(player.get("hp_ratio", 1.0))
    except (TypeError, ValueError):
        hp_ratio = 1.0
    potion_available = inventory.get("potion_available") is True
    potion_cooldown_known = "potion_cooldown_ready" in inventory
    potion_cooldown_ready = inventory.get("potion_cooldown_ready") is True
    potion_requested = bool(requests.get("use_potion", False)) or hp_ratio <= float(hp_low_threshold)
    potion_match = bool(
        potion_requested
        and potion_available
        and potion_cooldown_known
        and potion_cooldown_ready
    )
    potion_evidence = _evidence_ids(base_evidence, player.get("evidence_ids"), inventory.get("evidence_ids"))
    if potion_match:
        candidate_id = f"candidate:use_potion:{frame_id}"
        candidates.append(
            BehaviorIntentCandidate(
                candidate_id=candidate_id,
                intent_kind="use_potion",
                priority=int(potion_priority),
                utility=max(0, int(round((1.0 - max(0.0, min(1.0, hp_ratio))) * 100))),
                payload={
                    "goal": "use_potion",
                    "hp_ratio": hp_ratio,
                    "trigger": "explicit_request" if bool(requests.get("use_potion", False)) else "hp_low",
                },
                source_evidence_ids=potion_evidence,
                dedupe_key="use_potion:player",
                created_at_ms=created_at_ms,
                expires_at_ms=expires_at_ms,
                interruptible=True,
            )
        )
        decisions.append(ConditionDecision("use_potion", True, candidate_id, "hp_low_and_potion_ready", potion_evidence))
    else:
        if not potion_requested:
            potion_reason = "potion_not_requested_and_hp_not_low"
        elif not potion_available:
            potion_reason = "potion_unavailable"
        elif not potion_cooldown_known:
            potion_reason = "potion_cooldown_unknown"
        else:
            potion_reason = "potion_cooldown_not_ready"
        decisions.append(ConditionDecision("use_potion", False, reason=potion_reason, evidence_ids=potion_evidence))

    # MoveTo candidate ----------------------------------------------------
    move_requested = bool(navigation.get("move_requested", requests.get("move_to", False)))
    target_visibility_known = "target_visible" in navigation
    target_visible = navigation.get("target_visible") is True
    target_id = str(navigation.get("target_id", "") or "")
    target_position = _position(navigation.get("target_position"))
    player_position = _position(player.get("position"))
    raw_stop_radius = navigation.get("stop_radius")
    if raw_stop_radius is None or isinstance(raw_stop_radius, bool) or (isinstance(raw_stop_radius, str) and not raw_stop_radius.strip()):
        stop_radius = 8.0
    else:
        try:
            stop_radius = float(raw_stop_radius)
        except (TypeError, ValueError):
            stop_radius = 8.0
    distance = navigation.get("distance_to_target")
    if distance is None and player_position is not None and target_position is not None:
        distance = hypot(target_position[0] - player_position[0], target_position[1] - player_position[1])
    try:
        distance_value = float(distance) if distance is not None else None
    except (TypeError, ValueError):
        distance_value = None
    already_reached = bool(distance_value is not None and distance_value <= stop_radius)
    move_match = bool(
        move_requested
        and target_visibility_known
        and target_visible
        and target_id
        and target_position is not None
        and not already_reached
    )
    move_evidence = _evidence_ids(base_evidence, navigation.get("evidence_ids"), player.get("evidence_ids"))
    if move_match:
        candidate_id = f"candidate:move_to:{frame_id}:{target_id}"
        candidates.append(
            BehaviorIntentCandidate(
                candidate_id=candidate_id,
                intent_kind="move_to",
                priority=int(move_priority),
                utility=max(0, min(100, int(round(distance_value or 0.0)))),
                payload={
                    "goal": "move_to",
                    "target_id": target_id,
                    "target_position": {"x": target_position[0], "y": target_position[1]},
                    "stop_radius": stop_radius,
                    "distance_to_target": distance_value,
                },
                source_evidence_ids=move_evidence,
                dedupe_key=f"move_to:{target_id}",
                created_at_ms=created_at_ms,
                expires_at_ms=expires_at_ms,
                interruptible=True,
            )
        )
        decisions.append(ConditionDecision("move_to", True, candidate_id, "move_requested_target_available", move_evidence))
    else:
        if not move_requested:
            move_reason = "move_not_requested"
        elif not target_visibility_known:
            move_reason = "move_target_visibility_unknown"
        elif not target_visible:
            move_reason = "move_target_not_visible"
        elif not target_id or target_position is None:
            move_reason = "move_target_missing"
        else:
            move_reason = "move_target_already_reached"
        decisions.append(ConditionDecision("move_to", False, reason=move_reason, evidence_ids=move_evidence))

    # OpenMenu candidate --------------------------------------------------
    open_menu_requested = bool(ui.get("open_menu_requested", requests.get("open_menu", False)))
    menu_state_known = "menu_open" in ui
    menu_already_open = ui.get("menu_open") is True
    menu_id = str(ui.get("menu_id", "main_menu") or "main_menu")
    menu_match = bool(open_menu_requested and menu_state_known and not menu_already_open)
    menu_evidence = _evidence_ids(base_evidence, ui.get("evidence_ids"))
    if menu_match:
        candidate_id = f"candidate:open_menu:{frame_id}:{menu_id}"
        candidates.append(
            BehaviorIntentCandidate(
                candidate_id=candidate_id,
                intent_kind="open_menu",
                priority=int(open_menu_priority),
                utility=0,
                payload={"goal": "open_menu", "menu_id": menu_id},
                source_evidence_ids=menu_evidence,
                dedupe_key=f"open_menu:{menu_id}",
                created_at_ms=created_at_ms,
                expires_at_ms=expires_at_ms,
                interruptible=True,
            )
        )
        decisions.append(ConditionDecision("open_menu", True, candidate_id, "menu_open_requested", menu_evidence))
    else:
        menu_reason = (
            "menu_not_requested"
            if not open_menu_requested
            else "menu_state_unknown"
            if not menu_state_known
            else "menu_already_open"
        )
        decisions.append(ConditionDecision("open_menu", False, reason=menu_reason, evidence_ids=menu_evidence))

    outcome = "candidates_produced" if candidates else "no_candidate"
    return SceneConditionEvaluationResult(
        ok=True,
        scene_fresh=True,
        outcome=outcome,
        candidates=candidates,
        decisions=decisions,
        detail=f"{len(candidates)} semantic candidate(s) produced",
        diagnostics={
            "real_input": False,
            "scene_state_schema": schema_version,
            "frame_id": frame_id,
            "candidate_count": len(candidates),
            "candidate_kinds": [item.intent_kind for item in candidates],
            "hp_low_threshold": float(hp_low_threshold),
        },
    )


__all__ = [
    "SCENE_CONDITION_EVALUATION_CONTRACT",
    "SCENE_CONDITION_EVALUATION_SCHEMA",
    "SCENE_CONDITION_EVALUATOR_OP",
    "SCENE_STATE_SCHEMA",
    "ConditionDecision",
    "SceneConditionEvaluationResult",
    "evaluate_scene_state_conditions",
]
