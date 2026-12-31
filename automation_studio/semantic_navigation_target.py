from __future__ import annotations

"""Read-only semantic 2D navigation target grounding and selection.

Resolves "which visible entity satisfies my purpose and can I reach it?" over
an already-observed, fresh SceneState. This module owns no capture producer,
RuntimePlan, Runner, Controller, or input authority (execution_authority=False).
"""

from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
import json
import math
from typing import Any, Mapping

from automation_studio.learned_capability_semantic_contract import (
    LearnedCapabilitySemanticContractError,
    normalize_scene_state_predicate,
)
from automation_studio.scene_state_postcondition_verification import (
    read_scene_path,
    scene_state_predicate_satisfied,
)
from automation_studio.temporal_scene_state import (
    CARDINAL_TARGET_DIRECTIONS,
    NEAREST_TO_PLAYER,
    directional_target_candidates,
    nearest_target_key,
    visual_identity_similarity,
)


SEMANTIC_NAVIGATION_TARGET_QUERY_SCHEMA = "semantic_navigation_target_query_v0_1"
SEMANTIC_NAVIGATION_TARGET_RESOLUTION_SCHEMA = "semantic_navigation_target_resolution_v0_1"
BOSS_MECHANIC_EVASION_SCHEMA = "boss_mechanic_evasion_plan_v1"
SEMANTIC_NAVIGATION_TARGET_CONTRACT = (
    "read_only_semantic_2d_navigation_target_grounding_reachability_occlusion_reconfirm_"
    "independent_arrival_effect_no_capture_no_runner_no_input_v0_1"
)
SELECTION_RULES = frozenset({
    NEAREST_TO_PLAYER,
    "cardinal_direction",
    "unique",
    "highest_confidence",
    "safest_reachable",
    "near_anchor",
    "highest_threat",
    "threat_priority_focus",
    "lowest_hp",
})
_PLAYER_OPTIONAL_RULES = frozenset({
    "highest_threat",
    "threat_priority_focus",
    "lowest_hp",
    "highest_confidence",
    "unique",
    "near_anchor",
})
ENTITY_GROUP_SELECTION_SCHEMA = "semantic_entity_group_selection_v0_1"
TACTICAL_ENGAGEMENT_PLAN_SCHEMA = "semantic_tactical_engagement_plan_v0_1"
SINGLE_SCOUT_SELECTION_SCHEMA = "semantic_single_scout_selection_v0_1"
DIRECTIONAL_ANCHOR_OFFSET_SCHEMA = "semantic_directional_anchor_offset_v0_1"
TARGET_STATE_VISIBLE_REACHABLE = "VISIBLE_REACHABLE"
TARGET_STATE_COMPLETED = "COMPLETED"
TARGET_STATE_AT_TARGET_EFFECT_PENDING = "AT_TARGET_EFFECT_PENDING"
TARGET_STATE_UNREACHABLE = "UNREACHABLE"
TARGET_STATE_OCCLUDED = "OCCLUDED"
TARGET_STATE_INVISIBLE_UNCONFIRMED = "INVISIBLE_UNCONFIRMED"
TARGET_STATE_DISAPPEARED_CONFIRMED = "DISAPPEARED_CONFIRMED"
TARGET_STATE_AMBIGUOUS = "AMBIGUOUS"
TARGET_STATE_OBSERVATION_UNAVAILABLE = "OBSERVATION_UNAVAILABLE"
_DEFAULT_AVOID_ROLES = ("obstacle", "hazard")
_CARDINAL_ORDER = ("right", "left", "down", "up")
_MAX_OCCLUSION_FRAMES = 30
_SECTOR_8 = ("right", "down_right", "down", "down_left", "left", "up_left", "up", "up_right")


class SemanticNavigationTargetError(ValueError):
    pass


def _text(value: Any) -> str:
    return str(value or "").strip()


def _finite_number(value: Any, *, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise SemanticNavigationTargetError(f"NAV_TARGET_{field.upper()}_INVALID")
    result = float(value)
    if not math.isfinite(result):
        raise SemanticNavigationTargetError(f"NAV_TARGET_{field.upper()}_NOT_FINITE")
    return result


def _position(raw: Any) -> dict[str, float] | None:
    if not isinstance(raw, Mapping):
        return None
    x, y = raw.get("x"), raw.get("y")
    if isinstance(x, bool) or isinstance(y, bool) or not isinstance(x, (int, float)) or not isinstance(y, (int, float)):
        return None
    fx, fy = float(x), float(y)
    if not (math.isfinite(fx) and math.isfinite(fy)):
        return None
    return {"x": fx, "y": fy}


def _rect(raw: Any) -> dict[str, float] | None:
    if not isinstance(raw, Mapping):
        return None
    vals = []
    for key in ("x", "y", "width", "height"):
        value = raw.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        fval = float(value)
        if not math.isfinite(fval):
            return None
        vals.append(fval)
    if vals[2] <= 0.0 or vals[3] <= 0.0:
        return None
    return {"x": vals[0], "y": vals[1], "width": vals[2], "height": vals[3]}


def _scene_ref(scene_state: Mapping[str, Any]) -> str:
    payload = {
        "frame_id": str(scene_state.get("frame_id", "")),
        "observed_at_ms": scene_state.get("observed_at_ms"),
        "coordinate_space": str(scene_state.get("coordinate_space", "")),
    }
    digest = sha256(json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")).hexdigest()
    return f"scene:sha256:{digest}"


def _segment_intersects_aabb(
    p0: Mapping[str, float],
    p1: Mapping[str, float],
    rect: Mapping[str, float],
    pad: float = 0.0,
) -> bool:
    """Slab/Liang-Barsky intersection test between 2D segment p0->p1 and padded AABB."""
    min_x = rect["x"] - pad
    max_x = rect["x"] + rect["width"] + pad
    min_y = rect["y"] - pad
    max_y = rect["y"] + rect["height"] + pad
    x0, y0 = float(p0["x"]), float(p0["y"])
    dx = float(p1["x"]) - x0
    dy = float(p1["y"]) - y0
    t_min, t_max = 0.0, 1.0
    for origin, delta, lo, hi in ((x0, dx, min_x, max_x), (y0, dy, min_y, max_y)):
        if abs(delta) <= 1e-12:
            if origin < lo or origin > hi:
                return False
            continue
        t1 = (lo - origin) / delta
        t2 = (hi - origin) / delta
        if t1 > t2:
            t1, t2 = t2, t1
        t_min = max(t_min, t1)
        t_max = min(t_max, t2)
        if t_min > t_max:
            return False
    return True


def _is_entity_current(entity: Mapping[str, Any], frame_id: str, require_fresh: bool) -> bool:
    if not require_fresh:
        return entity.get("visible", True) is not False
    if entity.get("visible") is not True or int(entity.get("missing_frames", 0) or 0) != 0:
        return False
    if frame_id and "last_seen_frame_id" in entity and entity.get("last_seen_frame_id") not in (None, ""):
        return str(entity.get("last_seen_frame_id")) == frame_id
    return True


def _matches_selector(entity: Mapping[str, Any], selector: str) -> bool:
    if not selector:
        return True
    class_name = _text(entity.get("class_name"))
    class_label = _text(entity.get("class_label"))
    entity_prefix = _text(entity.get("entity_id")).split(":", 1)[0]
    attrs = entity.get("attributes") if isinstance(entity.get("attributes"), Mapping) else {}
    attr_type = _text(attrs.get("unit_type") or attrs.get("class_label") or attrs.get("type"))
    prov_labels = {
        _text(p.get("class_label"))
        for p in (entity.get("source_provenance") or ())
        if isinstance(p, Mapping) and _text(p.get("class_label"))
    }
    return selector in ({class_name, class_label, entity_prefix, attr_type} | prov_labels)


def _entity_numeric_attr(entity: Mapping[str, Any], *names: str) -> float | None:
    attrs = entity.get("attributes") if isinstance(entity.get("attributes"), Mapping) else {}
    for src in (attrs, entity):
        for name in names:
            val = src.get(name)
            if type(val) in (int, float) and math.isfinite(float(val)):
                return float(val)
    return None


def _entity_threat(entity: Mapping[str, Any]) -> float | None:
    return _entity_numeric_attr(entity, "threat", "threat_score", "priority")


def _entity_hp_ratio(entity: Mapping[str, Any]) -> float | None:
    ratio = _entity_numeric_attr(entity, "hp_ratio", "health_ratio")
    if ratio is not None:
        return max(0.0, min(1.0, ratio))
    hp = _entity_numeric_attr(entity, "hp", "health")
    max_hp = _entity_numeric_attr(entity, "max_hp", "max_health")
    if hp is not None and max_hp is not None and max_hp > 0.0:
        return max(0.0, min(1.0, hp / max_hp))
    return None


def _obstacle_rect(entity: Mapping[str, Any], clearance_px: float) -> dict[str, float] | None:
    rect = _rect(entity.get("bbox"))
    if rect is not None:
        return rect
    radius = entity.get("radius")
    if isinstance(radius, bool) or not isinstance(radius, (int, float)) or not math.isfinite(float(radius)):
        radius = None
    if clearance_px <= 0.0 and radius is None:
        return None
    pos = _position(entity.get("position"))
    if pos is None:
        return None
    half = float(radius) if radius is not None and float(radius) > 0.0 else max(clearance_px, 12.0)
    return {"x": pos["x"] - half, "y": pos["y"] - half, "width": 2.0 * half, "height": 2.0 * half}


def _point_in_rect(pos: Mapping[str, float], rect: Mapping[str, float]) -> bool:
    return (
        rect["x"] <= pos["x"] <= rect["x"] + rect["width"]
        and rect["y"] <= pos["y"] <= rect["y"] + rect["height"]
    )


def _point_to_rect_distance(pos: Mapping[str, float], rect: Mapping[str, float]) -> float:
    dx = max(rect["x"] - pos["x"], 0.0, pos["x"] - (rect["x"] + rect["width"]))
    dy = max(rect["y"] - pos["y"], 0.0, pos["y"] - (rect["y"] + rect["height"]))
    return math.hypot(dx, dy)


def _bearing_and_sector(origin: Mapping[str, float], dest: Mapping[str, float]) -> tuple[float, str, str]:
    dx = float(dest["x"]) - float(origin["x"])
    dy = float(dest["y"]) - float(origin["y"])
    if abs(dx) <= 1e-9 and abs(dy) <= 1e-9:
        return 0.0, "co_located", ""
    deg = math.degrees(math.atan2(dy, dx)) % 360.0
    sector_idx = int(((deg + 22.5) % 360.0) // 45.0) % 8
    cardinal = ("right" if dx >= 0.0 else "left") if abs(dx) >= abs(dy) else ("down" if dy >= 0.0 else "up")
    return round(deg, 2), _SECTOR_8[sector_idx], cardinal


def _velocity_tuple(raw: Any) -> tuple[float, float] | None:
    if isinstance(raw, Mapping):
        vx, vy = raw.get("vx"), raw.get("vy")
    elif isinstance(raw, (list, tuple)) and len(raw) == 2:
        vx, vy = raw[0], raw[1]
    else:
        return None
    if isinstance(vx, bool) or isinstance(vy, bool) or not isinstance(vx, (int, float)) or not isinstance(vy, (int, float)):
        return None
    fvx, fvy = float(vx), float(vy)
    if not (math.isfinite(fvx) and math.isfinite(fvy)):
        return None
    return (fvx, fvy)


def _predict_position(
    pos: Mapping[str, float] | None,
    vel: tuple[float, float] | None,
    dt_ms: float | int | None,
    *,
    max_displacement_px: float,
) -> dict[str, float] | None:
    if pos is None or vel is None or dt_ms is None:
        return None
    if isinstance(dt_ms, bool) or not isinstance(dt_ms, (int, float)):
        return None
    dt_s = float(dt_ms) / 1000.0
    if not (0.0 < dt_s <= 2.0):
        return None
    dx, dy = vel[0] * dt_s, vel[1] * dt_s
    dist = math.hypot(dx, dy)
    if dist <= 1e-6 or not math.isfinite(dist):
        return None
    if max_displacement_px > 0.0 and dist > max_displacement_px:
        scale = max_displacement_px / dist
        dx, dy = dx * scale, dy * scale
    return {"x": float(pos["x"]) + dx, "y": float(pos["y"]) + dy}


def _inspect_authoritative_absence(
    scene: Mapping[str, Any],
    *,
    target_role: str,
    entity_selector: str = "",
) -> dict[str, Any]:
    perception = scene.get("perception")
    coverage = perception.get("entity_observation_coverage") if isinstance(perception, Mapping) else None
    raw_records = coverage.get("records") if isinstance(coverage, Mapping) else None
    if not isinstance(raw_records, (list, tuple)):
        return {
            "proven": False,
            "not_seen_proves_absence": False,
            "reason": "NO_ROLE_COVERAGE_RECORDS",
            "observer_ids": [],
        }
    matching = [
        item for item in raw_records
        if isinstance(item, Mapping)
        and _text(item.get("entity_role")) == target_role
        and (not entity_selector or _text(item.get("entity_id")).split(":", 1)[0] == entity_selector)
    ]
    if not matching:
        return {
            "proven": False,
            "not_seen_proves_absence": False,
            "reason": "NO_ROLE_COVERAGE_RECORDS",
            "observer_ids": [],
        }
    observer_ids = [_text(item.get("observer_id")) for item in matching if _text(item.get("observer_id"))]
    proven = all(
        item.get("component_extraction_complete") is True
        and item.get("matched") is False
        and item.get("authoritative_absence") is True
        for item in matching
    )
    return {
        "proven": proven,
        "not_seen_proves_absence": False,
        "reason": "AUTHORITATIVE_OBSERVER_ABSENCE" if proven else "COVERAGE_INCOMPLETE_OR_NON_AUTHORITATIVE",
        "observer_ids": observer_ids,
    }


def _nearest_obstacle_clearance(
    pos: Mapping[str, float],
    obstacle_rects: list[tuple[str, dict[str, float]]],
    *,
    exclude_entity_id: str = "",
) -> float | None:
    nearest: float | None = None
    for oid, rect in obstacle_rects:
        if exclude_entity_id and oid == exclude_entity_id:
            continue
        dist = _point_to_rect_distance(pos, rect)
        if nearest is None or dist < nearest:
            nearest = dist
    return nearest


def build_spatial_relations(
    scene_state: Mapping[str, Any],
    *,
    avoid_roles: tuple[str, ...] = _DEFAULT_AVOID_ROLES,
    walkable_bounds: Mapping[str, float] | None = None,
    obstacle_clearance_px: float = 0.0,
    anchor_entity: Mapping[str, Any] | None = None,
    require_fresh_entity: bool = True,
    max_entities: int = 32,
) -> dict[str, Any]:
    """Derive bounded, read-only 2D spatial relations from an already-observed SceneState."""
    scene = scene_state if isinstance(scene_state, Mapping) else {}
    player_pos = _position((scene.get("player") or {}).get("position") if isinstance(scene.get("player"), Mapping) else None)
    if player_pos is None:
        return {
            "player_position": None,
            "player_in_walkable_bounds": None,
            "player_nearest_hazard_distance_px": None,
            "obstacle_count": 0,
            "entity_relations": [],
            "execution_authority": False,
        }
    frame_id = _text(scene.get("frame_id"))
    bounds = _rect(walkable_bounds) if walkable_bounds is not None else None
    raw_entities = scene.get("entities") or ()
    visible_entities: list[dict[str, Any]] = []
    obstacle_rects: list[tuple[str, dict[str, float]]] = []
    avoid_set = set(avoid_roles)
    if isinstance(raw_entities, (list, tuple)):
        for raw in raw_entities:
            if not isinstance(raw, Mapping):
                continue
            if not _is_entity_current(raw, frame_id, require_fresh_entity):
                continue
            pos = _position(raw.get("position"))
            if pos is None:
                continue
            role = _text(raw.get("role"))
            eid = _text(raw.get("entity_id"))
            if role in avoid_set:
                rect = _obstacle_rect(raw, obstacle_clearance_px)
                if rect is not None:
                    obstacle_rects.append((eid or role, rect))
            if role == "player":
                continue
            visible_entities.append({
                "entity_id": eid,
                "track_id": _text(raw.get("track_id")),
                "role": role,
                "class_name": _text(raw.get("class_name")),
                "position": pos,
            })

    anchor_pos = _position(anchor_entity.get("position")) if isinstance(anchor_entity, Mapping) else None
    anchor_id = _text(anchor_entity.get("entity_id")) if isinstance(anchor_entity, Mapping) else ""

    relations: list[dict[str, Any]] = []
    for item in visible_entities:
        pos = item["position"]
        dx = pos["x"] - player_pos["x"]
        dy = pos["y"] - player_pos["y"]
        dist = math.hypot(dx, dy)
        bearing_deg, sector, cardinal = _bearing_and_sector(player_pos, pos)
        in_bounds = _point_in_rect(pos, bounds) if bounds is not None else True
        blocked_by = ""
        for oid, rect in obstacle_rects:
            if item["entity_id"] and oid == item["entity_id"]:
                continue
            if _segment_intersects_aabb(player_pos, pos, rect, pad=obstacle_clearance_px):
                blocked_by = oid
                break
        clearance = _nearest_obstacle_clearance(pos, obstacle_rects, exclude_entity_id=item["entity_id"])
        rel: dict[str, Any] = {
            "entity_id": item["entity_id"],
            "track_id": item["track_id"],
            "role": item["role"],
            "class_name": item["class_name"],
            "distance_px": round(dist, 3),
            "dx": round(dx, 3),
            "dy": round(dy, 3),
            "bearing_deg": bearing_deg,
            "sector": sector,
            "cardinal_direction": cardinal,
            "in_walkable_bounds": in_bounds,
            "line_of_sight_clear": not bool(blocked_by),
            "blocked_by": blocked_by,
            "nearest_hazard_clearance_px": round(clearance, 3) if clearance is not None else None,
        }
        if anchor_pos is not None:
            adist = math.hypot(pos["x"] - anchor_pos["x"], pos["y"] - anchor_pos["y"])
            _, _, acard = _bearing_and_sector(anchor_pos, pos)
            rel["anchor_relation"] = {
                "anchor_entity_id": anchor_id,
                "distance_to_anchor_px": round(adist, 3),
                "direction_from_anchor": acard,
            }
        relations.append(rel)

    relations.sort(key=lambda r: (r["distance_px"], r["entity_id"], r["track_id"]))
    player_hazard = _nearest_obstacle_clearance(player_pos, obstacle_rects)
    return {
        "player_position": dict(player_pos),
        "player_in_walkable_bounds": _point_in_rect(player_pos, bounds) if bounds is not None else None,
        "player_nearest_hazard_distance_px": round(player_hazard, 3) if player_hazard is not None else None,
        "obstacle_count": len(obstacle_rects),
        "entity_relations": relations[:max(1, int(max_entities))],
        "execution_authority": False,
    }


def _build_search_plan(
    *,
    strategy: str,
    target_role: str,
    player_pos: Mapping[str, float],
    walkable_bounds: Mapping[str, float] | None,
    stop_radius_px: float,
    observed_sectors: tuple[str, ...],
    preferred_direction: str = "",
    last_known_position: Mapping[str, float] | None = None,
    predicted_position: Mapping[str, float] | None = None,
    target_track_id: str = "",
    missing_frames: int = 0,
    max_occlusion_frames: int = 4,
) -> dict[str, Any]:
    observed_set = set(observed_sectors)
    if strategy == "REOBSERVE_IN_PLACE":
        anchor = predicted_position or last_known_position
        rec_dir = _bearing_and_sector(player_pos, anchor)[2] if anchor is not None else preferred_direction
        return {
            "strategy": strategy,
            "target_role": target_role,
            "target_track_id": target_track_id,
            "missing_frames": int(missing_frames),
            "remaining_occlusion_budget_frames": max(0, int(max_occlusion_frames) - int(missing_frames)),
            "last_known_position": dict(last_known_position) if last_known_position is not None else None,
            "predicted_position": dict(predicted_position) if predicted_position is not None else None,
            "recommended_direction": rec_dir,
            "requires_fresh_observation": True,
            "execution_authority": False,
            "real_input": False,
        }

    candidate_sectors = [d for d in _CARDINAL_ORDER if d not in observed_set]
    if walkable_bounds is not None:
        margins = {
            "right": walkable_bounds["x"] + walkable_bounds["width"] - player_pos["x"],
            "left": player_pos["x"] - walkable_bounds["x"],
            "down": walkable_bounds["y"] + walkable_bounds["height"] - player_pos["y"],
            "up": player_pos["y"] - walkable_bounds["y"],
        }
        viable = [d for d in candidate_sectors if margins[d] > stop_radius_px]
        candidate_sectors = sorted(viable, key=lambda d: (-margins[d], _CARDINAL_ORDER.index(d)))
    if preferred_direction and preferred_direction in candidate_sectors:
        candidate_sectors.remove(preferred_direction)
        candidate_sectors.insert(0, preferred_direction)

    if strategy == "SEARCH_LAST_KNOWN_SECTOR" and last_known_position is not None and candidate_sectors:
        anchor = predicted_position or last_known_position
        dx = anchor["x"] - player_pos["x"]
        dy = anchor["y"] - player_pos["y"]
        _, _, rec_dir = _bearing_and_sector(player_pos, anchor)
        return {
            "strategy": strategy,
            "target_role": target_role,
            "target_track_id": target_track_id,
            "last_known_position": dict(last_known_position),
            "predicted_position": dict(predicted_position) if predicted_position is not None else None,
            "recommended_direction": rec_dir if rec_dir in candidate_sectors else candidate_sectors[0],
            "distance_to_last_known_px": round(math.hypot(dx, dy), 3),
            "unexplored_sectors": candidate_sectors,
            "observed_sectors": list(observed_sectors),
            "max_search_steps": 1,
            "requires_fresh_observation": True,
            "execution_authority": False,
            "real_input": False,
        }

    exhausted = not candidate_sectors
    return {
        "strategy": "EXHAUSTED_LOCAL_SECTORS_REOBSERVE" if exhausted else "SEARCH_UNEXPLORED_SECTOR",
        "target_role": target_role,
        "recommended_direction": "" if exhausted else candidate_sectors[0],
        "unexplored_sectors": candidate_sectors,
        "observed_sectors": list(observed_sectors),
        "search_exhausted": exhausted,
        "max_search_steps": 0 if exhausted else 1,
        "requires_fresh_observation": True,
        "execution_authority": False,
        "real_input": False,
    }


def search_plan_candidate_directions(search_plan: Mapping[str, Any] | None) -> tuple[str, ...]:
    """Return ordered, deduplicated cardinal search directions from a read-only search_plan."""
    if not isinstance(search_plan, Mapping):
        return ()
    strategy = _text(search_plan.get("strategy"))
    if strategy in {"REOBSERVE_IN_PLACE", "EXHAUSTED_LOCAL_SECTORS_REOBSERVE"} or bool(
        search_plan.get("search_exhausted", False)
    ):
        return ()
    ordered: list[str] = []
    rec = _text(search_plan.get("recommended_direction")).lower()
    if rec in CARDINAL_TARGET_DIRECTIONS:
        ordered.append(rec)
    for item in search_plan.get("unexplored_sectors") or ():
        d = _text(item).lower()
        if d in CARDINAL_TARGET_DIRECTIONS and d not in ordered:
            ordered.append(d)
    return tuple(ordered)


def search_sector_predicates_for_direction(direction: str) -> tuple[dict[str, Any], ...]:
    """Canonical SceneState predicates a learned directional search/explore skill may establish."""
    d = _text(direction).lower()
    if d not in CARDINAL_TARGET_DIRECTIONS:
        return ()
    return (
        {
            "kind": "scene_state_predicate",
            "scene_path": f"navigation.explored_sectors.{d}",
            "operator": "eq",
            "expected": True,
            "require_fresh": True,
        },
        {
            "kind": "scene_state_predicate",
            "scene_path": f"search.sectors.{d}",
            "operator": "eq",
            "expected": True,
            "require_fresh": True,
        },
        {
            "kind": "scene_state_predicate",
            "scene_path": f"facts.explored_{d}",
            "operator": "eq",
            "expected": True,
            "require_fresh": True,
        },
        {
            "kind": "scene_state_predicate",
            "scene_path": "navigation.search_sector",
            "operator": "eq",
            "expected": d,
            "require_fresh": True,
        },
        {
            "kind": "scene_state_predicate",
            "scene_path": "facts.search_direction",
            "operator": "eq",
            "expected": d,
            "require_fresh": True,
        },
    )


@dataclass(frozen=True, slots=True)
class SemanticNavigationTargetQuery:
    target_role: str
    entity_selector: str = ""
    selection_rule: str = NEAREST_TO_PLAYER
    direction: str = ""
    stop_radius_px: float = 24.0
    avoid_roles: tuple[str, ...] = _DEFAULT_AVOID_ROLES
    obstacle_clearance_px: float = 0.0
    walkable_bounds: dict[str, float] | None = None
    min_confidence: float = 0.0
    require_fresh_entity: bool = True
    reconfirm_similarity_min: float = 0.85
    reconfirm_max_displacement_px: float = 160.0
    max_occlusion_frames: int = 4
    arrival_effect_predicate: dict[str, Any] | None = None
    preferred_roles: tuple[str, ...] = ()
    anchor_role: str = ""
    anchor_selector: str = ""
    hazard_safe_distance_px: float = 0.0
    observed_sectors: tuple[str, ...] = ()
    reference_position: dict[str, float] | None = None
    schema: str = SEMANTIC_NAVIGATION_TARGET_QUERY_SCHEMA

    def __post_init__(self) -> None:
        role = _text(self.target_role)
        if not role:
            raise SemanticNavigationTargetError("NAV_TARGET_ROLE_REQUIRED")
        rule = _text(self.selection_rule) or NEAREST_TO_PLAYER
        if rule not in SELECTION_RULES:
            raise SemanticNavigationTargetError(f"NAV_TARGET_SELECTION_RULE_UNSUPPORTED:{rule}")
        direction = _text(self.direction).lower()
        if rule == "cardinal_direction":
            if direction not in CARDINAL_TARGET_DIRECTIONS:
                raise SemanticNavigationTargetError("NAV_TARGET_DIRECTION_REQUIRED")
        elif direction:
            raise SemanticNavigationTargetError("NAV_TARGET_DIRECTION_FORBIDDEN")
        anchor_role = _text(self.anchor_role)
        if rule == "near_anchor" and not anchor_role:
            raise SemanticNavigationTargetError("NAV_TARGET_ANCHOR_ROLE_REQUIRED")
        stop_radius = _finite_number(self.stop_radius_px, field="stop_radius_px")
        if stop_radius <= 0.0:
            raise SemanticNavigationTargetError("NAV_TARGET_STOP_RADIUS_MUST_BE_POSITIVE")
        clearance = _finite_number(self.obstacle_clearance_px, field="obstacle_clearance_px")
        if clearance < 0.0:
            raise SemanticNavigationTargetError("NAV_TARGET_CLEARANCE_NEGATIVE")
        hazard_safe = _finite_number(self.hazard_safe_distance_px, field="hazard_safe_distance_px")
        if hazard_safe < 0.0:
            raise SemanticNavigationTargetError("NAV_TARGET_HAZARD_SAFE_DISTANCE_NEGATIVE")
        min_conf = _finite_number(self.min_confidence, field="min_confidence")
        if not 0.0 <= min_conf <= 1.0:
            raise SemanticNavigationTargetError("NAV_TARGET_MIN_CONFIDENCE_INVALID")
        reconfirm_sim = _finite_number(self.reconfirm_similarity_min, field="reconfirm_similarity_min")
        if not 0.0 < reconfirm_sim <= 1.0:
            raise SemanticNavigationTargetError("NAV_TARGET_RECONFIRM_SIMILARITY_INVALID")
        reconfirm_disp = _finite_number(self.reconfirm_max_displacement_px, field="reconfirm_max_displacement_px")
        if reconfirm_disp < 0.0:
            raise SemanticNavigationTargetError("NAV_TARGET_RECONFIRM_DISPLACEMENT_INVALID")
        if (isinstance(self.max_occlusion_frames, bool) or not isinstance(self.max_occlusion_frames, int)
                or not 0 <= self.max_occlusion_frames <= _MAX_OCCLUSION_FRAMES):
            raise SemanticNavigationTargetError("NAV_TARGET_MAX_OCCLUSION_FRAMES_INVALID")
        bounds = None
        if self.walkable_bounds is not None:
            bounds = _rect(self.walkable_bounds)
            if bounds is None:
                raise SemanticNavigationTargetError("NAV_TARGET_WALKABLE_BOUNDS_INVALID")
        if not isinstance(self.require_fresh_entity, bool):
            raise SemanticNavigationTargetError("NAV_TARGET_REQUIRE_FRESH_INVALID")
        avoid = tuple(dict.fromkeys(_text(item) for item in (self.avoid_roles or ()) if _text(item)))
        preferred = tuple(dict.fromkeys(_text(item) for item in (self.preferred_roles or ()) if _text(item)))
        sectors = tuple(dict.fromkeys(_text(item).lower() for item in (self.observed_sectors or ()) if _text(item)))
        if any(s not in CARDINAL_TARGET_DIRECTIONS for s in sectors):
            raise SemanticNavigationTargetError("NAV_TARGET_OBSERVED_SECTOR_INVALID")
        effect = None
        if self.arrival_effect_predicate is not None:
            if not isinstance(self.arrival_effect_predicate, Mapping):
                raise SemanticNavigationTargetError("NAV_TARGET_ARRIVAL_EFFECT_INVALID")
            raw_effect = dict(self.arrival_effect_predicate)
            if _text(raw_effect.get("schema")):
                raw_effect = {
                    "scene_path": raw_effect.get("scene_path"),
                    "operator": raw_effect.get("operator"),
                    "expected": deepcopy(raw_effect.get("expected")),
                    "require_fresh": raw_effect.get("require_fresh", True),
                    "scope": raw_effect.get("scope", "scene"),
                }
            try:
                effect = normalize_scene_state_predicate(
                    raw_effect,
                    kind_required=bool(_text(raw_effect.get("kind"))),
                ).to_dict()
            except LearnedCapabilitySemanticContractError as exc:
                raise SemanticNavigationTargetError(str(exc)) from exc
        object.__setattr__(self, "target_role", role)
        object.__setattr__(self, "entity_selector", _text(self.entity_selector))
        object.__setattr__(self, "selection_rule", rule)
        object.__setattr__(self, "direction", direction)
        object.__setattr__(self, "stop_radius_px", stop_radius)
        object.__setattr__(self, "avoid_roles", avoid)
        object.__setattr__(self, "obstacle_clearance_px", clearance)
        object.__setattr__(self, "walkable_bounds", bounds)
        object.__setattr__(self, "min_confidence", min_conf)
        object.__setattr__(self, "reconfirm_similarity_min", reconfirm_sim)
        object.__setattr__(self, "reconfirm_max_displacement_px", reconfirm_disp)
        object.__setattr__(self, "arrival_effect_predicate", effect)
        object.__setattr__(self, "preferred_roles", preferred)
        object.__setattr__(self, "anchor_role", anchor_role)
        object.__setattr__(self, "anchor_selector", _text(self.anchor_selector))
        object.__setattr__(self, "hazard_safe_distance_px", hazard_safe)
        object.__setattr__(self, "observed_sectors", sectors)
        ref_pos = None
        if self.reference_position is not None:
            ref_pos = _position(self.reference_position)
            if ref_pos is None:
                raise SemanticNavigationTargetError("NAV_TARGET_REFERENCE_POSITION_INVALID")
        object.__setattr__(self, "reference_position", ref_pos)

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "SemanticNavigationTargetQuery":
        if not isinstance(raw, Mapping):
            raise SemanticNavigationTargetError("NAV_TARGET_QUERY_MUST_BE_OBJECT")
        return cls(
            target_role=raw.get("target_role", ""),
            entity_selector=raw.get("entity_selector", ""),
            selection_rule=raw.get("selection_rule", NEAREST_TO_PLAYER),
            direction=raw.get("direction", ""),
            stop_radius_px=raw.get("stop_radius_px", 24.0),
            avoid_roles=tuple(raw["avoid_roles"]) if "avoid_roles" in raw and isinstance(raw["avoid_roles"], (list, tuple)) else _DEFAULT_AVOID_ROLES,
            obstacle_clearance_px=raw.get("obstacle_clearance_px", 0.0),
            walkable_bounds=raw.get("walkable_bounds"),
            min_confidence=raw.get("min_confidence", 0.0),
            require_fresh_entity=raw.get("require_fresh_entity", True),
            reconfirm_similarity_min=raw.get("reconfirm_similarity_min", 0.85),
            reconfirm_max_displacement_px=raw.get("reconfirm_max_displacement_px", 160.0),
            max_occlusion_frames=raw.get("max_occlusion_frames", 4),
            arrival_effect_predicate=raw.get("arrival_effect_predicate"),
            preferred_roles=tuple(raw["preferred_roles"]) if isinstance(raw.get("preferred_roles"), (list, tuple)) else (),
            anchor_role=raw.get("anchor_role", ""),
            anchor_selector=raw.get("anchor_selector", ""),
            hazard_safe_distance_px=raw.get("hazard_safe_distance_px", 0.0),
            observed_sectors=tuple(raw["observed_sectors"]) if isinstance(raw.get("observed_sectors"), (list, tuple)) else (),
            reference_position=raw.get("reference_position"),
        )

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "schema": self.schema,
            "target_role": self.target_role,
            "entity_selector": self.entity_selector,
            "selection_rule": self.selection_rule,
            "stop_radius_px": self.stop_radius_px,
            "avoid_roles": list(self.avoid_roles),
            "obstacle_clearance_px": self.obstacle_clearance_px,
            "min_confidence": self.min_confidence,
            "require_fresh_entity": self.require_fresh_entity,
            "reconfirm_similarity_min": self.reconfirm_similarity_min,
            "reconfirm_max_displacement_px": self.reconfirm_max_displacement_px,
            "max_occlusion_frames": self.max_occlusion_frames,
        }
        if self.direction:
            payload["direction"] = self.direction
        if self.walkable_bounds is not None:
            payload["walkable_bounds"] = deepcopy(self.walkable_bounds)
        if self.arrival_effect_predicate is not None:
            payload["arrival_effect_predicate"] = deepcopy(self.arrival_effect_predicate)
        if self.preferred_roles:
            payload["preferred_roles"] = list(self.preferred_roles)
        if self.anchor_role:
            payload["anchor_role"] = self.anchor_role
        if self.anchor_selector:
            payload["anchor_selector"] = self.anchor_selector
        if self.hazard_safe_distance_px > 0.0:
            payload["hazard_safe_distance_px"] = self.hazard_safe_distance_px
        if self.reference_position is not None:
            payload["reference_position"] = dict(self.reference_position)
        if self.observed_sectors:
            payload["observed_sectors"] = list(self.observed_sectors)
        return payload


@dataclass(frozen=True, slots=True)
class SemanticTargetResolution:
    ok: bool
    status: str
    reason: str
    selected: dict[str, Any] | None
    candidates_considered: int
    rejected_candidates: tuple[dict[str, Any], ...]
    missing_scene_paths: tuple[str, ...]
    requires_fresh_observation: bool
    reconfirm_track_id: str
    player_position: dict[str, float] | None
    coordinate_space: str
    source_scene_ref: str
    target_state: str = TARGET_STATE_OBSERVATION_UNAVAILABLE
    spatial_relations: dict[str, Any] | None = None
    selection_trace: dict[str, Any] | None = None
    search_plan: dict[str, Any] | None = None
    absence_evidence: dict[str, Any] | None = None
    schema: str = SEMANTIC_NAVIGATION_TARGET_RESOLUTION_SCHEMA
    contract: str = SEMANTIC_NAVIGATION_TARGET_CONTRACT
    execution_authority: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "ok": self.ok,
            "status": self.status,
            "target_state": self.target_state,
            "reason": self.reason,
            "selected": deepcopy(self.selected) if self.selected is not None else None,
            "candidates_considered": self.candidates_considered,
            "rejected_candidates": [deepcopy(item) for item in self.rejected_candidates],
            "missing_scene_paths": list(self.missing_scene_paths),
            "requires_fresh_observation": self.requires_fresh_observation,
            "reconfirm_track_id": self.reconfirm_track_id,
            "player_position": deepcopy(self.player_position) if self.player_position is not None else None,
            "coordinate_space": self.coordinate_space,
            "source_scene_ref": self.source_scene_ref,
            "spatial_relations": deepcopy(self.spatial_relations) if self.spatial_relations is not None else None,
            "selection_trace": deepcopy(self.selection_trace) if self.selection_trace is not None else None,
            "search_plan": deepcopy(self.search_plan) if self.search_plan is not None else None,
            "absence_evidence": deepcopy(self.absence_evidence) if self.absence_evidence is not None else None,
            "execution_authority": False,
        }


def resolve_semantic_navigation_target(
    scene_state: Mapping[str, Any],
    query: SemanticNavigationTargetQuery,
    *,
    previous_selection: Mapping[str, Any] | None = None,
) -> SemanticTargetResolution:
    """Resolve one semantic 2D target deterministically from a fresh SceneState."""
    if not isinstance(query, SemanticNavigationTargetQuery):
        raise SemanticNavigationTargetError("NAV_TARGET_QUERY_REQUIRED")
    scene = scene_state if isinstance(scene_state, Mapping) else {}
    coord_space = _text(scene.get("coordinate_space"))
    scene_ref = _scene_ref(scene)

    def fail(
        status: str,
        reason: str = "",
        *,
        target_state: str = TARGET_STATE_OBSERVATION_UNAVAILABLE,
        considered: int = 0,
        rejected: list[dict[str, Any]] | None = None,
        missing: tuple[str, ...] = (),
        refresh: bool = False,
        reconfirm: str = "",
        player_pos: dict[str, float] | None = None,
        selected: dict[str, Any] | None = None,
        spatial_relations: dict[str, Any] | None = None,
        selection_trace: dict[str, Any] | None = None,
        search_plan: dict[str, Any] | None = None,
        absence_evidence: dict[str, Any] | None = None,
    ) -> SemanticTargetResolution:
        return SemanticTargetResolution(
            ok=False,
            status=status,
            reason=reason or status,
            selected=selected,
            candidates_considered=considered,
            rejected_candidates=tuple(rejected or ()),
            missing_scene_paths=missing,
            requires_fresh_observation=refresh,
            reconfirm_track_id=reconfirm,
            player_position=player_pos,
            coordinate_space=coord_space,
            source_scene_ref=scene_ref,
            target_state=target_state,
            spatial_relations=spatial_relations,
            selection_trace=selection_trace,
            search_plan=search_plan,
            absence_evidence=absence_evidence,
        )

    if scene.get("fresh") is not True:
        return fail("SCENE_NOT_FRESH", target_state=TARGET_STATE_OBSERVATION_UNAVAILABLE, refresh=True)

    player_pos = (
        _position((scene.get("player") or {}).get("position") if isinstance(scene.get("player"), Mapping) else None)
        or (dict(query.reference_position) if query.reference_position is not None else None)
    )
    inferred_reference = False
    if player_pos is None:
        if query.selection_rule in _PLAYER_OPTIONAL_RULES:
            player_pos = {"x": 0.0, "y": 0.0}
            inferred_reference = True
        else:
            return fail(
                "MISSING_PLAYER_OBSERVATION",
                target_state=TARGET_STATE_OBSERVATION_UNAVAILABLE,
                missing=("player.position",),
                refresh=True,
            )

    frame_id = _text(scene.get("frame_id"))
    entities = scene.get("entities") or []
    if not isinstance(entities, (list, tuple)):
        return fail(
            "NO_TARGET_OBSERVED",
            target_state=TARGET_STATE_INVISIBLE_UNCONFIRMED,
            missing=("entities",),
            refresh=True,
            player_pos=player_pos,
            search_plan=_build_search_plan(
                strategy="SEARCH_UNEXPLORED_SECTOR",
                target_role=query.target_role,
                player_pos=player_pos,
                walkable_bounds=query.walkable_bounds,
                stop_radius_px=query.stop_radius_px,
                observed_sectors=query.observed_sectors,
                preferred_direction=query.direction,
            ),
        )

    # Precompute obstacle AABBs and optional anchor entity once per frame.
    obstacle_rects: list[tuple[str, dict[str, float]]] = []
    avoid_set = set(query.avoid_roles)
    anchor_candidates: list[dict[str, Any]] = []
    for raw in entities:
        if not isinstance(raw, Mapping):
            continue
        if not _is_entity_current(raw, frame_id, query.require_fresh_entity):
            continue
        role = _text(raw.get("role"))
        if role in avoid_set:
            rect = _obstacle_rect(raw, query.obstacle_clearance_px)
            if rect is not None:
                obstacle_rects.append((_text(raw.get("entity_id")) or role, rect))
        if query.anchor_role and role == query.anchor_role and _matches_selector(raw, query.anchor_selector):
            apos = _position(raw.get("position"))
            if apos is not None:
                aconf = float(raw.get("confidence", 1.0) if not isinstance(raw.get("confidence", 1.0), bool) else 0.0)
                if math.isfinite(aconf) and aconf >= query.min_confidence:
                    aitem = dict(raw)
                    aitem["position"] = apos
                    aitem["confidence"] = aconf
                    anchor_candidates.append(aitem)

    anchor_entity: dict[str, Any] | None = None
    anchor_ambiguous = False
    if anchor_candidates:
        ranked_anchors = sorted(
            anchor_candidates,
            key=lambda e: nearest_target_key(e["position"], player_pos, e["confidence"], _text(e.get("track_id")) or _text(e.get("entity_id"))),
        )
        if len(ranked_anchors) >= 2:
            ad0 = math.hypot(ranked_anchors[0]["position"]["x"] - player_pos["x"], ranked_anchors[0]["position"]["y"] - player_pos["y"])
            ad1 = math.hypot(ranked_anchors[1]["position"]["x"] - player_pos["x"], ranked_anchors[1]["position"]["y"] - player_pos["y"])
            if abs(ad0 - ad1) <= 1.0 and abs(ranked_anchors[0]["confidence"] - ranked_anchors[1]["confidence"]) <= 1e-6:
                anchor_ambiguous = True
        if not anchor_ambiguous:
            anchor_entity = ranked_anchors[0]

    spatial_relations = build_spatial_relations(
        scene,
        avoid_roles=query.avoid_roles,
        walkable_bounds=query.walkable_bounds,
        obstacle_clearance_px=query.obstacle_clearance_px,
        anchor_entity=anchor_entity,
        require_fresh_entity=query.require_fresh_entity,
    )

    temporal = (scene.get("perception") or {}).get("temporal_scene_state") or {}
    temp_lost_tracks = [
        track for track in (temporal.get("temporarily_lost_tracks") or ())
        if isinstance(track, Mapping)
    ]
    expired_lost_tracks = [
        track for track in (temporal.get("lost_tracks") or ())
        if isinstance(track, Mapping)
    ]

    prev = previous_selection if isinstance(previous_selection, Mapping) else None
    prev_track = _text(prev.get("track_id")) if prev else ""
    prev_pos = _position(prev.get("position")) if prev else None
    prev_vis = prev.get("visual_identity") if prev and isinstance(prev.get("visual_identity"), Mapping) else None
    prev_vel = _velocity_tuple(prev.get("velocity_px_per_s")) if prev else None

    role_priority = (query.target_role, *(r for r in query.preferred_roles if r != query.target_role))
    rejected: list[dict[str, Any]] = []
    primary_failure: SemanticTargetResolution | None = None
    active_role = query.target_role
    reachable: list[dict[str, Any]] = []
    considered = 0

    for role_idx, candidate_role in enumerate(role_priority):
        selector = query.entity_selector if role_idx == 0 else ""
        role_entities: list[dict[str, Any]] = []
        for raw in entities:
            if not isinstance(raw, Mapping):
                continue
            if _text(raw.get("role")) != candidate_role:
                continue
            if not _matches_selector(raw, selector):
                continue
            pos = _position(raw.get("position"))
            if pos is None:
                continue
            conf = float(raw.get("confidence", 1.0) if not isinstance(raw.get("confidence", 1.0), bool) else 0.0)
            if not math.isfinite(conf) or conf < query.min_confidence:
                continue
            item = dict(raw)
            item["position"] = pos
            item["confidence"] = conf
            role_entities.append(item)

        visible_candidates = [e for e in role_entities if _is_entity_current(e, frame_id, query.require_fresh_entity)]
        use_prev = prev is not None and (role_idx == 0 or _text(prev.get("role")) == candidate_role)

        if use_prev:
            track_match = [e for e in visible_candidates if prev_track and _text(e.get("track_id")) == prev_track]
            if track_match:
                visible_candidates = track_match
            else:
                lost_match = next(
                    (t for t in temp_lost_tracks
                     if _text(t.get("track_id")) == prev_track
                     and int(t.get("missing_frames", 0) or 0) <= query.max_occlusion_frames),
                    None,
                )
                track_pos = _position(lost_match.get("position")) if lost_match else prev_pos
                track_vel = (_velocity_tuple(lost_match.get("velocity_px_per_s")) if lost_match else None) or prev_vel
                dt_ms = (lost_match.get("time_since_seen_ms") if lost_match else None)
                if dt_ms is None and prev is not None and scene.get("observed_at_ms") is not None and prev.get("observed_at_ms") is not None:
                    dt_ms = int(scene["observed_at_ms"]) - int(prev["observed_at_ms"])
                predicted_pos = _predict_position(track_pos, track_vel, dt_ms, max_displacement_px=query.reconfirm_max_displacement_px)

                if lost_match is not None and not visible_candidates:
                    return fail(
                        "OCCLUDED_RECONFIRM_REQUIRED",
                        "tracked target temporarily occluded; fresh observation required",
                        target_state=TARGET_STATE_OCCLUDED,
                        missing=("entities",),
                        refresh=True,
                        reconfirm=prev_track,
                        player_pos=player_pos,
                        spatial_relations=spatial_relations,
                        search_plan=_build_search_plan(
                            strategy="REOBSERVE_IN_PLACE",
                            target_role=candidate_role,
                            player_pos=player_pos,
                            walkable_bounds=query.walkable_bounds,
                            stop_radius_px=query.stop_radius_px,
                            observed_sectors=query.observed_sectors,
                            last_known_position=track_pos,
                            predicted_position=predicted_pos,
                            target_track_id=prev_track,
                            missing_frames=int(lost_match.get("missing_frames", 0) or 0),
                            max_occlusion_frames=query.max_occlusion_frames,
                        ),
                    )
                if visible_candidates and prev_vis is not None:
                    reconfirmed = []
                    for cand in visible_candidates:
                        cand_pos = cand["position"]
                        raw_disp = math.hypot(cand_pos["x"] - prev_pos["x"], cand_pos["y"] - prev_pos["y"]) if prev_pos else 0.0
                        pred_disp = (
                            math.hypot(cand_pos["x"] - predicted_pos["x"], cand_pos["y"] - predicted_pos["y"])
                            if predicted_pos is not None
                            else raw_disp
                        )
                        disp = min(raw_disp, pred_disp)
                        cand_vis = cand.get("visual_identity") if isinstance(cand.get("visual_identity"), Mapping) else None
                        sim = visual_identity_similarity(prev_vis, cand_vis) if cand_vis is not None else None
                        if disp > query.reconfirm_max_displacement_px:
                            rejected.append({"entity_id": _text(cand.get("entity_id")), "track_id": _text(cand.get("track_id")), "reason": "RECONFIRM_DISPLACEMENT_EXCEEDED"})
                        elif sim is None or sim < query.reconfirm_similarity_min:
                            rejected.append({"entity_id": _text(cand.get("entity_id")), "track_id": _text(cand.get("track_id")), "reason": "RECONFIRM_IDENTITY_MISMATCH"})
                        else:
                            reconfirmed.append(cand)
                    if not reconfirmed:
                        return fail(
                            "RECONFIRM_IDENTITY_MISMATCH",
                            "no visible candidate matched previous visual identity after occlusion",
                            target_state=TARGET_STATE_INVISIBLE_UNCONFIRMED,
                            considered=len(role_entities),
                            rejected=rejected,
                            refresh=True,
                            reconfirm=prev_track,
                            player_pos=player_pos,
                            spatial_relations=spatial_relations,
                            search_plan=_build_search_plan(
                                strategy="SEARCH_LAST_KNOWN_SECTOR",
                                target_role=candidate_role,
                                player_pos=player_pos,
                                walkable_bounds=query.walkable_bounds,
                                stop_radius_px=query.stop_radius_px,
                                observed_sectors=query.observed_sectors,
                                last_known_position=track_pos,
                                predicted_position=predicted_pos,
                                target_track_id=prev_track,
                            ),
                        )
                    visible_candidates = reconfirmed
                elif lost_match is not None:
                    return fail(
                        "OCCLUDED_RECONFIRM_REQUIRED",
                        "tracked target temporarily occluded; fresh observation required",
                        target_state=TARGET_STATE_OCCLUDED,
                        missing=("entities",),
                        refresh=True,
                        reconfirm=prev_track,
                        player_pos=player_pos,
                        spatial_relations=spatial_relations,
                        search_plan=_build_search_plan(
                            strategy="REOBSERVE_IN_PLACE",
                            target_role=candidate_role,
                            player_pos=player_pos,
                            walkable_bounds=query.walkable_bounds,
                            stop_radius_px=query.stop_radius_px,
                            observed_sectors=query.observed_sectors,
                            last_known_position=track_pos,
                            predicted_position=predicted_pos,
                            target_track_id=prev_track,
                            missing_frames=int(lost_match.get("missing_frames", 0) or 0),
                            max_occlusion_frames=query.max_occlusion_frames,
                        ),
                    )

        if not visible_candidates:
            occluded = next(
                (t for t in temp_lost_tracks
                 if _text(t.get("role")) == candidate_role
                 and int(t.get("missing_frames", 0) or 0) <= query.max_occlusion_frames),
                None,
            )
            if occluded is not None:
                occ_pos = _position(occluded.get("position"))
                occ_vel = _velocity_tuple(occluded.get("velocity_px_per_s"))
                occ_pred = _predict_position(occ_pos, occ_vel, occluded.get("time_since_seen_ms"), max_displacement_px=query.reconfirm_max_displacement_px)
                res = fail(
                    "OCCLUDED_RECONFIRM_REQUIRED",
                    "target temporarily occluded; fresh observation required",
                    target_state=TARGET_STATE_OCCLUDED,
                    considered=len(role_entities),
                    rejected=rejected,
                    missing=("entities",),
                    refresh=True,
                    reconfirm=_text(occluded.get("track_id")),
                    player_pos=player_pos,
                    spatial_relations=spatial_relations,
                    search_plan=_build_search_plan(
                        strategy="REOBSERVE_IN_PLACE",
                        target_role=candidate_role,
                        player_pos=player_pos,
                        walkable_bounds=query.walkable_bounds,
                        stop_radius_px=query.stop_radius_px,
                        observed_sectors=query.observed_sectors,
                        last_known_position=occ_pos,
                        predicted_position=occ_pred,
                        target_track_id=_text(occluded.get("track_id")),
                        missing_frames=int(occluded.get("missing_frames", 0) or 0),
                        max_occlusion_frames=query.max_occlusion_frames,
                    ),
                )
                if primary_failure is None:
                    primary_failure = res
                continue

            expired_match = next(
                (t for t in expired_lost_tracks
                 if _text(t.get("role")) == candidate_role
                 and (not prev_track or _text(t.get("track_id")) == prev_track)),
                None,
            )
            absence = _inspect_authoritative_absence(scene, target_role=candidate_role, entity_selector=selector)
            previously_tracked = bool(use_prev or expired_match is not None)
            prior_track_id = prev_track or (_text(expired_match.get("track_id")) if expired_match else "")
            prior_pos = prev_pos or (_position(expired_match.get("position")) if expired_match else None)
            prior_vel = prev_vel or (_velocity_tuple(expired_match.get("velocity_px_per_s")) if expired_match else None)
            prior_dt = expired_match.get("time_since_seen_ms") if expired_match else None
            prior_pred = _predict_position(prior_pos, prior_vel, prior_dt, max_displacement_px=query.reconfirm_max_displacement_px)

            # Q6: Distinguish "disappeared because goal completed" vs "disappeared without completion".
            if query.arrival_effect_predicate is not None and (previously_tracked or absence["proven"]):
                eff = query.arrival_effect_predicate
                eff_found, eff_actual = read_scene_path(scene, eff["scene_path"])
                if eff_found and scene_state_predicate_satisfied(eff["operator"], eff_actual, eff.get("expected")):
                    return SemanticTargetResolution(
                        ok=True,
                        status="GOAL_SATISFIED",
                        reason="arrival effect predicate satisfied",
                        selected=None,
                        candidates_considered=len(role_entities),
                        rejected_candidates=tuple(rejected),
                        missing_scene_paths=(),
                        requires_fresh_observation=False,
                        reconfirm_track_id="",
                        player_position=player_pos,
                        coordinate_space=coord_space,
                        source_scene_ref=scene_ref,
                        target_state=TARGET_STATE_COMPLETED,
                        spatial_relations=spatial_relations,
                        absence_evidence={**absence, "previously_tracked_id": prior_track_id},
                    )

            if previously_tracked and absence["proven"]:
                res = fail(
                    "TARGET_DISAPPEARED_CONFIRMED",
                    "previously tracked target confirmed absent by authoritative observer coverage",
                    target_state=TARGET_STATE_DISAPPEARED_CONFIRMED,
                    considered=len(role_entities),
                    rejected=rejected,
                    missing=(),
                    refresh=False,
                    reconfirm="",
                    player_pos=player_pos,
                    spatial_relations=spatial_relations,
                    search_plan=None,
                    absence_evidence={**absence, "previously_tracked_id": prior_track_id},
                )
            else:
                search_strategy = "SEARCH_LAST_KNOWN_SECTOR" if prior_pos is not None else "SEARCH_UNEXPLORED_SECTOR"
                res = fail(
                    "NO_TARGET_OBSERVED",
                    "no current visible target matches query",
                    target_state=TARGET_STATE_INVISIBLE_UNCONFIRMED,
                    considered=len(role_entities),
                    rejected=rejected,
                    missing=("entities",),
                    refresh=True,
                    player_pos=player_pos,
                    spatial_relations=spatial_relations,
                    search_plan=_build_search_plan(
                        strategy=search_strategy,
                        target_role=candidate_role,
                        player_pos=player_pos,
                        walkable_bounds=query.walkable_bounds,
                        stop_radius_px=query.stop_radius_px,
                        observed_sectors=query.observed_sectors,
                        preferred_direction=query.direction,
                        last_known_position=prior_pos,
                        predicted_position=prior_pred,
                        target_track_id=prior_track_id,
                    ),
                    absence_evidence={**absence, "previously_tracked_id": prior_track_id},
                )
            if primary_failure is None:
                primary_failure = res
            continue

        considered += len(visible_candidates)
        role_reachable: list[dict[str, Any]] = []
        bounds = query.walkable_bounds
        for cand in visible_candidates:
            pos = cand["position"]
            cid = _text(cand.get("entity_id"))
            tid = _text(cand.get("track_id"))
            if bounds is not None and not _point_in_rect(pos, bounds):
                rejected.append({"entity_id": cid, "track_id": tid, "role": candidate_role, "reason": "OUT_OF_WALKABLE_BOUNDS"})
                continue
            blocked_by = ""
            for oid, rect in obstacle_rects:
                if cid and oid == cid:
                    continue
                if _segment_intersects_aabb(player_pos, pos, rect, pad=query.obstacle_clearance_px):
                    blocked_by = oid
                    break
            if blocked_by:
                rejected.append({"entity_id": cid, "track_id": tid, "role": candidate_role, "reason": "LINE_OF_SIGHT_OBSTRUCTED", "obstacle": blocked_by})
                continue
            role_reachable.append(cand)

        if not role_reachable:
            res = fail(
                "ALL_TARGETS_UNREACHABLE",
                "every visible candidate failed 2D spatial reachability",
                target_state=TARGET_STATE_UNREACHABLE,
                considered=considered,
                rejected=rejected,
                refresh=False,
                player_pos=player_pos,
                spatial_relations=spatial_relations,
            )
            if primary_failure is None:
                primary_failure = res
            continue

        active_role = candidate_role
        reachable = role_reachable
        break

    if not reachable:
        assert primary_failure is not None
        return primary_failure

    # Precompute per-candidate spatial metrics for Q4 ranking and trace.
    metrics_by_id: dict[int, dict[str, Any]] = {}
    for cand in reachable:
        pos = cand["position"]
        cid = _text(cand.get("entity_id"))
        dist = math.hypot(pos["x"] - player_pos["x"], pos["y"] - player_pos["y"])
        clearance = _nearest_obstacle_clearance(pos, obstacle_rects, exclude_entity_id=cid)
        anchor_dist = (
            math.hypot(pos["x"] - anchor_entity["position"]["x"], pos["y"] - anchor_entity["position"]["y"])
            if anchor_entity is not None
            else None
        )
        metrics_by_id[id(cand)] = {
            "distance_px": dist,
            "hazard_clearance_px": clearance,
            "anchor_distance_px": anchor_dist,
        }

    why_selected = query.selection_rule
    ranked: list[dict[str, Any]] = list(reachable)

    if query.selection_rule == "unique":
        if len(reachable) != 1:
            return fail(
                "TARGET_AMBIGUOUS",
                "unique rule matched multiple reachable targets",
                target_state=TARGET_STATE_AMBIGUOUS,
                considered=considered,
                rejected=rejected,
                refresh=True,
                player_pos=player_pos,
                spatial_relations=spatial_relations,
            )
        chosen = reachable[0]
        why_selected = "unique_reachable_target"
    elif query.selection_rule == "cardinal_direction":
        directional = directional_target_candidates(reachable, player_pos, query.direction, position_of=lambda e: e["position"])
        if not directional:
            return fail(
                "NO_TARGET_IN_DIRECTION",
                f"no reachable target in direction {query.direction}",
                target_state=TARGET_STATE_INVISIBLE_UNCONFIRMED,
                considered=considered,
                rejected=rejected,
                refresh=True,
                player_pos=player_pos,
                spatial_relations=spatial_relations,
                search_plan=_build_search_plan(
                    strategy="SEARCH_UNEXPLORED_SECTOR",
                    target_role=active_role,
                    player_pos=player_pos,
                    walkable_bounds=query.walkable_bounds,
                    stop_radius_px=query.stop_radius_px,
                    observed_sectors=query.observed_sectors,
                    preferred_direction=query.direction,
                ),
            )
        ranked = sorted(
            directional,
            key=lambda e: nearest_target_key(e["position"], player_pos, e["confidence"], _text(e.get("track_id")) or _text(e.get("entity_id"))),
        )
        chosen = ranked[0]
        why_selected = f"nearest_in_direction:{query.direction}"
    elif query.selection_rule == "highest_confidence":
        ranked = sorted(
            reachable,
            key=lambda e: (-e["confidence"], metrics_by_id[id(e)]["distance_px"], _text(e.get("track_id")) or _text(e.get("entity_id"))),
        )
        if len(ranked) >= 2:
            d0 = metrics_by_id[id(ranked[0])]["distance_px"]
            d1 = metrics_by_id[id(ranked[1])]["distance_px"]
            if abs(ranked[0]["confidence"] - ranked[1]["confidence"]) <= 1e-6 and abs(d0 - d1) <= 1.0:
                return fail(
                    "TARGET_AMBIGUOUS",
                    "highest-confidence targets tied",
                    target_state=TARGET_STATE_AMBIGUOUS,
                    considered=considered,
                    rejected=rejected,
                    refresh=True,
                    player_pos=player_pos,
                    spatial_relations=spatial_relations,
                )
        chosen = ranked[0]
        why_selected = "highest_confidence"
    elif query.selection_rule == "safest_reachable":
        safe_floor = query.hazard_safe_distance_px
        has_hazards = bool(obstacle_rects)

        def _safety_key(e: Mapping[str, Any]) -> tuple[Any, ...]:
            m = metrics_by_id[id(e)]
            cl = m["hazard_clearance_px"]
            dist = m["distance_px"]
            ident = _text(e.get("track_id")) or _text(e.get("entity_id"))
            if not has_hazards or cl is None:
                return (0, 0.0, dist, -e["confidence"], ident)
            if safe_floor > 0.0:
                if cl >= safe_floor:
                    return (0, 0.0, dist, -e["confidence"], ident)
                return (1, -cl, dist, -e["confidence"], ident)
            return (0, -cl, dist, -e["confidence"], ident)

        ranked = sorted(reachable, key=_safety_key)
        if len(ranked) >= 2:
            m0, m1 = metrics_by_id[id(ranked[0])], metrics_by_id[id(ranked[1])]
            c0, c1 = m0["hazard_clearance_px"], m1["hazard_clearance_px"]
            same_clearance = (c0 is None and c1 is None) or (c0 is not None and c1 is not None and abs(c0 - c1) <= 1.0)
            same_tier = _safety_key(ranked[0])[0] == _safety_key(ranked[1])[0]
            if same_tier and same_clearance and abs(m0["distance_px"] - m1["distance_px"]) <= 1.0 and abs(ranked[0]["confidence"] - ranked[1]["confidence"]) <= 1e-6:
                return fail(
                    "TARGET_AMBIGUOUS",
                    "safest reachable targets tied in hazard clearance, distance, and confidence",
                    target_state=TARGET_STATE_AMBIGUOUS,
                    considered=considered,
                    rejected=rejected,
                    refresh=True,
                    player_pos=player_pos,
                    spatial_relations=spatial_relations,
                )
        chosen = ranked[0]
        cl_win = metrics_by_id[id(chosen)]["hazard_clearance_px"]
        if not has_hazards:
            why_selected = "no_hazards_nearest_reachable"
        elif safe_floor > 0.0 and cl_win is not None and cl_win >= safe_floor:
            why_selected = f"nearest_meeting_hazard_safe_distance:{safe_floor:g}"
        else:
            why_selected = "maximum_hazard_clearance"
    elif query.selection_rule == "near_anchor":
        if anchor_ambiguous:
            return fail(
                "ANCHOR_AMBIGUOUS",
                f"anchor role {query.anchor_role} matched tied candidates",
                target_state=TARGET_STATE_AMBIGUOUS,
                considered=considered,
                rejected=rejected,
                refresh=True,
                player_pos=player_pos,
                spatial_relations=spatial_relations,
            )
        if anchor_entity is None:
            return fail(
                "ANCHOR_NOT_OBSERVED",
                f"required anchor role {query.anchor_role} is not currently visible",
                target_state=TARGET_STATE_INVISIBLE_UNCONFIRMED,
                considered=considered,
                rejected=rejected,
                missing=("entities",),
                refresh=True,
                player_pos=player_pos,
                spatial_relations=spatial_relations,
                search_plan=_build_search_plan(
                    strategy="SEARCH_UNEXPLORED_SECTOR",
                    target_role=query.anchor_role,
                    player_pos=player_pos,
                    walkable_bounds=query.walkable_bounds,
                    stop_radius_px=query.stop_radius_px,
                    observed_sectors=query.observed_sectors,
                ),
            )
        ranked = sorted(
            reachable,
            key=lambda e: (
                metrics_by_id[id(e)]["anchor_distance_px"],
                metrics_by_id[id(e)]["distance_px"],
                -e["confidence"],
                _text(e.get("track_id")) or _text(e.get("entity_id")),
            ),
        )
        if len(ranked) >= 2:
            m0, m1 = metrics_by_id[id(ranked[0])], metrics_by_id[id(ranked[1])]
            if (
                abs(m0["anchor_distance_px"] - m1["anchor_distance_px"]) <= 1.0
                and abs(m0["distance_px"] - m1["distance_px"]) <= 1.0
                and abs(ranked[0]["confidence"] - ranked[1]["confidence"]) <= 1e-6
            ):
                return fail(
                    "TARGET_AMBIGUOUS",
                    "targets tied in distance to anchor, player distance, and confidence",
                    target_state=TARGET_STATE_AMBIGUOUS,
                    considered=considered,
                    rejected=rejected,
                    refresh=True,
                    player_pos=player_pos,
                    spatial_relations=spatial_relations,
                )
        chosen = ranked[0]
        why_selected = f"nearest_to_anchor:{_text(anchor_entity.get('entity_id')) or query.anchor_role}"
    elif query.selection_rule == "highest_threat":
        scored = [(cand, _entity_threat(cand), _entity_hp_ratio(cand)) for cand in reachable]
        with_threat = [item for item in scored if item[1] is not None]
        if not with_threat:
            return fail(
                "TARGET_ATTRIBUTE_MISSING",
                "highest_threat rule requires numeric threat attribute on visible candidates",
                target_state=TARGET_STATE_INVISIBLE_UNCONFIRMED,
                considered=considered,
                rejected=rejected,
                missing=("entities[].attributes.threat",),
                refresh=True,
                player_pos=None if inferred_reference else player_pos,
                spatial_relations=spatial_relations,
            )
        ranked_tuples = sorted(
            with_threat,
            key=lambda item: (
                -float(item[1]),
                float(item[2]) if item[2] is not None else 1.0,
                metrics_by_id[id(item[0])]["distance_px"],
                -item[0]["confidence"],
                _text(item[0].get("track_id")) or _text(item[0].get("entity_id")),
            ),
        )
        ranked = [item[0] for item in ranked_tuples]
        chosen = ranked[0]
        why_selected = f"highest_threat:{float(ranked_tuples[0][1]):g}"
    elif query.selection_rule == "threat_priority_focus":
        # Game-agnostic priority focus score: high threat, low remaining HP (finishable),
        # and closer engagement range win deterministically without hardcoding unit names.
        def _focus_score(cand: Mapping[str, Any]) -> tuple[float, float, float]:
            threat = _entity_threat(cand)
            eff_threat = max(0.05, float(threat)) if threat is not None else 1.0
            hp = _entity_hp_ratio(cand)
            eff_hp = max(0.15, float(hp)) if hp is not None else 1.0
            dist = float(metrics_by_id[id(cand)]["distance_px"])
            score = (eff_threat / eff_hp) / (1.0 + dist / 400.0)
            return score, eff_threat, eff_hp

        scored_focus = [(cand, *_focus_score(cand)) for cand in reachable]
        ranked_tuples = sorted(
            scored_focus,
            key=lambda item: (
                -float(item[1]),
                -float(item[2]),
                float(item[3]),
                metrics_by_id[id(item[0])]["distance_px"],
                -item[0]["confidence"],
                _text(item[0].get("track_id")) or _text(item[0].get("entity_id")),
            ),
        )
        ranked = [item[0] for item in ranked_tuples]
        chosen = ranked[0]
        why_selected = f"threat_priority_focus:{float(ranked_tuples[0][1]):.3f}"
    elif query.selection_rule == "lowest_hp":
        scored = [(cand, _entity_hp_ratio(cand), _entity_threat(cand)) for cand in reachable]
        with_hp = [item for item in scored if item[1] is not None]
        if not with_hp:
            return fail(
                "TARGET_ATTRIBUTE_MISSING",
                "lowest_hp rule requires numeric hp_ratio/hp attribute on visible candidates",
                target_state=TARGET_STATE_INVISIBLE_UNCONFIRMED,
                considered=considered,
                rejected=rejected,
                missing=("entities[].attributes.hp_ratio",),
                refresh=True,
                player_pos=None if inferred_reference else player_pos,
                spatial_relations=spatial_relations,
            )
        ranked_tuples = sorted(
            with_hp,
            key=lambda item: (
                float(item[1]),
                -(float(item[2]) if item[2] is not None else 0.0),
                metrics_by_id[id(item[0])]["distance_px"],
                -item[0]["confidence"],
                _text(item[0].get("track_id")) or _text(item[0].get("entity_id")),
            ),
        )
        ranked = [item[0] for item in ranked_tuples]
        chosen = ranked[0]
        why_selected = f"lowest_hp:{float(ranked_tuples[0][1]):.3f}"
    else:
        ranked = sorted(
            reachable,
            key=lambda e: nearest_target_key(e["position"], player_pos, e["confidence"], _text(e.get("track_id")) or _text(e.get("entity_id"))),
        )
        if len(ranked) >= 2:
            d0 = metrics_by_id[id(ranked[0])]["distance_px"]
            d1 = metrics_by_id[id(ranked[1])]["distance_px"]
            if abs(d0 - d1) <= 1.0 and abs(ranked[0]["confidence"] - ranked[1]["confidence"]) <= 1e-6:
                return fail(
                    "TARGET_AMBIGUOUS",
                    "nearest targets tied in distance and confidence",
                    target_state=TARGET_STATE_AMBIGUOUS,
                    considered=considered,
                    rejected=rejected,
                    refresh=True,
                    player_pos=player_pos,
                    spatial_relations=spatial_relations,
                )
        chosen = ranked[0]
        why_selected = "nearest_to_player"

    selection_trace: dict[str, Any] = {
        "selection_rule": query.selection_rule,
        "requested_role": query.target_role,
        "matched_role": active_role,
        "fallback_role_used": active_role != query.target_role,
        "winner_entity_id": _text(chosen.get("entity_id")),
        "winner_track_id": _text(chosen.get("track_id")),
        "reachable_count": len(reachable),
        "why_selected": why_selected,
        "candidates": [
            {
                "entity_id": _text(c.get("entity_id")),
                "track_id": _text(c.get("track_id")),
                "role": _text(c.get("role")),
                "distance_px": round(metrics_by_id[id(c)]["distance_px"], 3),
                "hazard_clearance_px": (
                    round(metrics_by_id[id(c)]["hazard_clearance_px"], 3)
                    if metrics_by_id[id(c)]["hazard_clearance_px"] is not None
                    else None
                ),
                **(
                    {"anchor_distance_px": round(metrics_by_id[id(c)]["anchor_distance_px"], 3)}
                    if metrics_by_id[id(c)]["anchor_distance_px"] is not None
                    else {}
                ),
                "confidence": float(c["confidence"]),
                **({"threat": _entity_threat(c)} if _entity_threat(c) is not None else {}),
                **({"hp_ratio": _entity_hp_ratio(c)} if _entity_hp_ratio(c) is not None else {}),
            }
            for c in ranked[:8]
        ],
    }

    dx = chosen["position"]["x"] - player_pos["x"]
    dy = chosen["position"]["y"] - player_pos["y"]
    distance = math.hypot(dx, dy)
    bearing_deg, sector, cardinal = _bearing_and_sector(player_pos, chosen["position"])
    chosen_metrics = metrics_by_id[id(chosen)]
    chosen_threat = _entity_threat(chosen)
    chosen_hp_ratio = _entity_hp_ratio(chosen)
    selected_payload: dict[str, Any] = {
        "entity_id": _text(chosen.get("entity_id")),
        "track_id": _text(chosen.get("track_id")),
        "role": _text(chosen.get("role")),
        "class_name": _text(chosen.get("class_name")),
        **({"class_label": _text(chosen.get("class_label"))} if _text(chosen.get("class_label")) else {}),
        "position": dict(chosen["position"]),
        "distance_px": distance,
        "vector": {"dx": dx, "dy": dy},
        "bearing_deg": bearing_deg,
        "sector": sector,
        "cardinal_direction": cardinal,
        "hazard_clearance_px": (
            round(chosen_metrics["hazard_clearance_px"], 3)
            if chosen_metrics["hazard_clearance_px"] is not None
            else None
        ),
        "confidence": float(chosen["confidence"]),
        **({"threat": chosen_threat} if chosen_threat is not None else {}),
        **({"hp_ratio": chosen_hp_ratio} if chosen_hp_ratio is not None else {}),
        "selection_rule": query.selection_rule,
        "visual_identity": deepcopy(dict(chosen["visual_identity"])) if isinstance(chosen.get("visual_identity"), Mapping) else None,
        "arrival_effect_predicate": deepcopy(query.arrival_effect_predicate) if query.arrival_effect_predicate is not None else None,
    }
    if query.direction:
        selected_payload["direction"] = query.direction
    if anchor_entity is not None:
        selected_payload["anchor_entity_id"] = _text(anchor_entity.get("entity_id"))
        selected_payload["anchor_distance_px"] = round(chosen_metrics["anchor_distance_px"], 3)

    if not inferred_reference and distance <= query.stop_radius_px:
        effect = query.arrival_effect_predicate
        if effect is None:
            return SemanticTargetResolution(
                ok=True,
                status="ALREADY_AT_TARGET",
                reason="already within stop_radius_px of target",
                selected=selected_payload,
                candidates_considered=considered,
                rejected_candidates=tuple(rejected),
                missing_scene_paths=(),
                requires_fresh_observation=False,
                reconfirm_track_id="",
                player_position=player_pos,
                coordinate_space=coord_space,
                source_scene_ref=scene_ref,
                target_state=TARGET_STATE_COMPLETED,
                spatial_relations=spatial_relations,
                selection_trace=selection_trace,
            )
        found, actual = read_scene_path(scene, effect["scene_path"])
        if not found:
            return fail(
                "ARRIVAL_EFFECT_FACT_MISSING",
                "within stop radius but arrival effect scene fact is missing",
                target_state=TARGET_STATE_AT_TARGET_EFFECT_PENDING,
                considered=considered,
                rejected=rejected,
                missing=(effect["scene_path"],),
                refresh=True,
                player_pos=player_pos,
                selected=selected_payload,
                spatial_relations=spatial_relations,
                selection_trace=selection_trace,
            )
        if scene_state_predicate_satisfied(effect["operator"], actual, effect.get("expected")):
            return SemanticTargetResolution(
                ok=True,
                status="GOAL_SATISFIED",
                reason="arrival effect predicate satisfied",
                selected=selected_payload,
                candidates_considered=considered,
                rejected_candidates=tuple(rejected),
                missing_scene_paths=(),
                requires_fresh_observation=False,
                reconfirm_track_id="",
                player_position=player_pos,
                coordinate_space=coord_space,
                source_scene_ref=scene_ref,
                target_state=TARGET_STATE_COMPLETED,
                spatial_relations=spatial_relations,
                selection_trace=selection_trace,
            )
        return fail(
            "AT_TARGET_EFFECT_NOT_SATISFIED",
            "within stop radius but independent arrival effect predicate is not satisfied",
            target_state=TARGET_STATE_AT_TARGET_EFFECT_PENDING,
            considered=considered,
            rejected=rejected,
            refresh=False,
            player_pos=player_pos,
            selected=selected_payload,
            spatial_relations=spatial_relations,
            selection_trace=selection_trace,
        )

    return SemanticTargetResolution(
        ok=True,
        status="RESOLVED",
        reason="semantic target resolved",
        selected=selected_payload,
        candidates_considered=considered,
        rejected_candidates=tuple(rejected),
        missing_scene_paths=(),
        requires_fresh_observation=False,
        reconfirm_track_id="",
        player_position=None if inferred_reference else player_pos,
        coordinate_space=coord_space,
        source_scene_ref=scene_ref,
        target_state=TARGET_STATE_VISIBLE_REACHABLE,
        spatial_relations=spatial_relations,
        selection_trace=selection_trace,
    )


def _clamp_point(point: Mapping[str, float], bounds: Mapping[str, float] | None) -> dict[str, float]:
    x, y = float(point["x"]), float(point["y"])
    if bounds is not None:
        x = max(float(bounds["x"]), min(float(bounds["x"]) + float(bounds["width"]), x))
        y = max(float(bounds["y"]), min(float(bounds["y"]) + float(bounds["height"]), y))
    return {"x": round(x, 2), "y": round(y, 2)}


def _build_scene_action_target(
    point: Mapping[str, float],
    *,
    coordinate_space: str,
    source_scene_ref: str,
    observed_at_ms: int | None,
    target_kind: str,
    target_identity: str = "",
    metadata: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a read-only ActionTarget v1 payload grounded in a fresh SceneState."""
    meta = {
        "source_scene_ref": source_scene_ref,
        "target_kind": target_kind,
        "input_authority": False,
        **({"observed_at_ms": int(observed_at_ms)} if observed_at_ms is not None else {}),
        **({"target_identity": target_identity} if target_identity else {}),
        **dict(metadata or {}),
    }
    return {
        "schema": "action_target_v1",
        "x": int(round(float(point["x"]))),
        "y": int(round(float(point["y"]))),
        "coordinate_space": coordinate_space or "window_client",
        "metadata": meta,
    }


def resolve_entity_group_selection(
    scene_state: Mapping[str, Any],
    *,
    target_role: str,
    entity_selector: str = "",
    min_confidence: float = 0.0,
    min_hp_ratio: float | None = None,
    max_hp_ratio: float | None = None,
    max_cluster_radius_px: float | None = None,
    reference_position: Mapping[str, float] | None = None,
    bounds: Mapping[str, float] | None = None,
    box_padding_px: float = 12.0,
    min_members: int = 1,
    require_fresh_entity: bool = True,
) -> dict[str, Any]:
    """Resolve a visible multi-unit group and viewport-clamped drag-box geometry (read-only)."""
    role = _text(target_role)
    if not role:
        raise SemanticNavigationTargetError("GROUP_TARGET_ROLE_REQUIRED")
    pad = _finite_number(box_padding_px, field="box_padding_px")
    if pad < 0.0:
        raise SemanticNavigationTargetError("GROUP_BOX_PADDING_NEGATIVE")
    if isinstance(min_members, bool) or not isinstance(min_members, int) or min_members < 1:
        raise SemanticNavigationTargetError("GROUP_MIN_MEMBERS_INVALID")
    rect_bounds = None
    if bounds is not None:
        rect_bounds = _rect(bounds)
        if rect_bounds is None:
            raise SemanticNavigationTargetError("GROUP_BOUNDS_INVALID")
    ref_pos = _position(reference_position) if reference_position is not None else None

    scene = scene_state if isinstance(scene_state, Mapping) else {}
    coord_space = _text(scene.get("coordinate_space"))
    scene_ref = _scene_ref(scene)
    obs_ms = int(scene["observed_at_ms"]) if isinstance(scene.get("observed_at_ms"), (int, float)) else None

    def fail(status: str, reason: str, *, considered: int = 0) -> dict[str, Any]:
        return {
            "schema": ENTITY_GROUP_SELECTION_SCHEMA,
            "ok": False,
            "status": status,
            "reason": reason,
            "target_role": role,
            "entity_selector": _text(entity_selector),
            "coordinate_space": coord_space,
            "source_scene_ref": scene_ref,
            "candidates_considered": considered,
            "member_count": 0,
            "members": [],
            "centroid": None,
            "drag_box": None,
            "from_target": None,
            "to_target": None,
            "execution_authority": False,
            "input_authority": False,
        }

    if scene.get("fresh") is not True:
        return fail("SCENE_NOT_FRESH", "group selection requires fresh SceneState")

    frame_id = _text(scene.get("frame_id"))
    entities = scene.get("entities") or []
    if not isinstance(entities, (list, tuple)):
        return fail("NO_GROUP_MEMBERS", "SceneState contains no entity list")

    matched: list[dict[str, Any]] = []
    for raw in entities:
        if not isinstance(raw, Mapping):
            continue
        if _text(raw.get("role")) != role or not _matches_selector(raw, _text(entity_selector)):
            continue
        if not _is_entity_current(raw, frame_id, require_fresh_entity):
            continue
        pos = _position(raw.get("position"))
        if pos is None:
            continue
        if rect_bounds is not None and not _point_in_rect(pos, rect_bounds):
            continue
        conf = float(raw.get("confidence", 1.0) if not isinstance(raw.get("confidence", 1.0), bool) else 0.0)
        if not math.isfinite(conf) or conf < min_confidence:
            continue
        hp = _entity_hp_ratio(raw)
        if min_hp_ratio is not None and (hp is None or hp < float(min_hp_ratio)):
            continue
        if max_hp_ratio is not None and (hp is None or hp > float(max_hp_ratio)):
            continue
        item = dict(raw)
        item["position"] = pos
        item["confidence"] = conf
        item["_hp_ratio"] = hp
        item["_threat"] = _entity_threat(raw)
        matched.append(item)

    if len(matched) < min_members:
        return fail("INSUFFICIENT_GROUP_MEMBERS", f"matched {len(matched)} < required {min_members}", considered=len(matched))

    selected = matched
    if max_cluster_radius_px is not None:
        radius = _finite_number(max_cluster_radius_px, field="max_cluster_radius_px")
        if radius <= 0.0:
            raise SemanticNavigationTargetError("GROUP_CLUSTER_RADIUS_MUST_BE_POSITIVE")
        best_cluster: list[dict[str, Any]] = []
        best_key: tuple[Any, ...] | None = None
        for seed in matched:
            sp = seed["position"]
            cluster = [
                m for m in matched
                if math.hypot(m["position"]["x"] - sp["x"], m["position"]["y"] - sp["y"]) <= radius
            ]
            cx = sum(m["position"]["x"] for m in cluster) / len(cluster)
            cy = sum(m["position"]["y"] for m in cluster) / len(cluster)
            threat_sum = sum(float(m["_threat"] or 0.0) for m in cluster)
            ref_dist = math.hypot(cx - ref_pos["x"], cy - ref_pos["y"]) if ref_pos is not None else 0.0
            first_id = min(_text(m.get("track_id")) or _text(m.get("entity_id")) for m in cluster)
            key = (-len(cluster), -threat_sum, ref_dist, first_id)
            if best_key is None or key < best_key:
                best_key = key
                best_cluster = cluster
        selected = best_cluster
        if len(selected) < min_members:
            return fail("INSUFFICIENT_CLUSTER_MEMBERS", f"largest cluster {len(selected)} < required {min_members}", considered=len(matched))

    selected.sort(key=lambda m: (_text(m.get("track_id")) or _text(m.get("entity_id")), m["position"]["x"], m["position"]["y"]))

    min_x = min_y = float("inf")
    max_x = max_y = float("-inf")
    for m in selected:
        bbox = _rect(m.get("bbox"))
        if bbox is not None:
            min_x = min(min_x, bbox["x"])
            min_y = min(min_y, bbox["y"])
            max_x = max(max_x, bbox["x"] + bbox["width"])
            max_y = max(max_y, bbox["y"] + bbox["height"])
        else:
            p = m["position"]
            min_x, min_y = min(min_x, p["x"]), min(min_y, p["y"])
            max_x, max_y = max(max_x, p["x"]), max(max_y, p["y"])

    from_pt = _clamp_point({"x": min_x - pad, "y": min_y - pad}, rect_bounds)
    to_pt = _clamp_point({"x": max_x + pad, "y": max_y + pad}, rect_bounds)
    centroid = {
        "x": round(sum(m["position"]["x"] for m in selected) / len(selected), 2),
        "y": round(sum(m["position"]["y"] for m in selected) / len(selected), 2),
    }
    hps = [float(m["_hp_ratio"]) for m in selected if m["_hp_ratio"] is not None]
    threats = [float(m["_threat"]) for m in selected if m["_threat"] is not None]
    member_rows = [
        {
            "entity_id": _text(m.get("entity_id")),
            "track_id": _text(m.get("track_id")),
            "role": _text(m.get("role")),
            **({"class_label": _text(m.get("class_label"))} if _text(m.get("class_label")) else {}),
            "position": dict(m["position"]),
            "confidence": float(m["confidence"]),
            **({"hp_ratio": float(m["_hp_ratio"])} if m["_hp_ratio"] is not None else {}),
            **({"threat": float(m["_threat"])} if m["_threat"] is not None else {}),
        }
        for m in selected
    ]
    group_id = f"group:{role}:{len(member_rows)}"
    drag_box = {
        "from_point": from_pt,
        "to_point": to_pt,
        "bbox": {
            "x": from_pt["x"],
            "y": from_pt["y"],
            "width": round(max(0.0, to_pt["x"] - from_pt["x"]), 2),
            "height": round(max(0.0, to_pt["y"] - from_pt["y"]), 2),
        },
        "padding_px": pad,
    }
    return {
        "schema": ENTITY_GROUP_SELECTION_SCHEMA,
        "ok": True,
        "status": "RESOLVED",
        "reason": "entity_group_resolved",
        "target_role": role,
        "entity_selector": _text(entity_selector),
        "coordinate_space": coord_space,
        "source_scene_ref": scene_ref,
        "candidates_considered": len(matched),
        "member_count": len(member_rows),
        "members": member_rows,
        "centroid": centroid,
        "avg_hp_ratio": round(sum(hps) / len(hps), 4) if hps else None,
        "total_threat": round(sum(threats), 4) if threats else None,
        "drag_box": drag_box,
        "from_target": _build_scene_action_target(
            from_pt, coordinate_space=coord_space, source_scene_ref=scene_ref,
            observed_at_ms=obs_ms, target_kind="group_drag_start", target_identity=group_id,
        ),
        "to_target": _build_scene_action_target(
            to_pt, coordinate_space=coord_space, source_scene_ref=scene_ref,
            observed_at_ms=obs_ms, target_kind="group_drag_end", target_identity=group_id,
        ),
        "execution_authority": False,
        "input_authority": False,
    }


def evaluate_tactical_engagement(
    scene_state: Mapping[str, Any],
    *,
    friendly_role: str = "ally",
    enemy_role: str = "enemy",
    friendly_selector: str = "",
    enemy_selector: str = "",
    focus_rule: str = "highest_threat",
    retreat_anchor: Mapping[str, float] | None = None,
    retreat_hp_ratio: float = 0.35,
    retreat_power_ratio: float = 0.65,
    retreat_distance_px: float = 160.0,
    max_cluster_radius_px: float | None = None,
    bounds: Mapping[str, float] | None = None,
    box_padding_px: float = 12.0,
    require_fresh_entity: bool = True,
) -> dict[str, Any]:
    """Read-only multi-unit tactical plan: select squad/wounded drag-box + focus-fire or retreat target."""
    scene = scene_state if isinstance(scene_state, Mapping) else {}
    coord_space = _text(scene.get("coordinate_space"))
    scene_ref = _scene_ref(scene)
    obs_ms = int(scene["observed_at_ms"]) if isinstance(scene.get("observed_at_ms"), (int, float)) else None
    rect_bounds = _rect(bounds) if bounds is not None else None
    anchor_pt = _position(retreat_anchor) if retreat_anchor is not None else None

    def fail(status: str, reason: str, **extra: Any) -> dict[str, Any]:
        return {
            "schema": TACTICAL_ENGAGEMENT_PLAN_SCHEMA,
            "ok": False,
            "decision": status,
            "reason": reason,
            "coordinate_space": coord_space,
            "source_scene_ref": scene_ref,
            "execution_authority": False,
            "input_authority": False,
            **extra,
        }

    if scene.get("fresh") is not True:
        return fail("SCENE_NOT_FRESH", "tactical engagement requires fresh SceneState")

    friendly = resolve_entity_group_selection(
        scene,
        target_role=friendly_role,
        entity_selector=friendly_selector,
        max_cluster_radius_px=max_cluster_radius_px,
        bounds=rect_bounds,
        box_padding_px=box_padding_px,
        require_fresh_entity=require_fresh_entity,
    )
    if not friendly["ok"]:
        return fail("NO_FRIENDLY_UNITS", friendly["reason"], friendly_group=friendly)

    enemy_group = resolve_entity_group_selection(
        scene,
        target_role=enemy_role,
        entity_selector=enemy_selector,
        bounds=rect_bounds,
        box_padding_px=box_padding_px,
        require_fresh_entity=require_fresh_entity,
    )
    if not enemy_group["ok"]:
        return fail("NO_ENEMY_TARGETS", enemy_group["reason"], friendly_group=friendly, enemy_group=enemy_group)

    def _effective_power(group: Mapping[str, Any]) -> float:
        total = 0.0
        for m in group["members"]:
            threat = float(m.get("threat", 1.0) or 1.0)
            hp = float(m.get("hp_ratio", 1.0) if m.get("hp_ratio") is not None else 1.0)
            total += max(0.05, threat) * max(0.1, hp)
        return total

    friendly_power = _effective_power(friendly)
    enemy_power = _effective_power(enemy_group)
    power_ratio = friendly_power / max(1e-6, enemy_power)

    def _retreat_point(from_centroid: Mapping[str, float]) -> dict[str, float]:
        if anchor_pt is not None:
            return _clamp_point(anchor_pt, rect_bounds)
        ec = enemy_group["centroid"]
        dx = float(from_centroid["x"]) - float(ec["x"])
        dy = float(from_centroid["y"]) - float(ec["y"])
        norm = math.hypot(dx, dy)
        if norm < 1e-3:
            dx, dy, norm = -1.0, 0.0, 1.0
        step = float(retreat_distance_px)
        return _clamp_point({"x": from_centroid["x"] + dx / norm * step, "y": from_centroid["y"] + dy / norm * step}, rect_bounds)

    # 1. Full-squad retreat when clearly outnumbered.
    if power_ratio < float(retreat_power_ratio):
        dest = _retreat_point(friendly["centroid"])
        return {
            "schema": TACTICAL_ENGAGEMENT_PLAN_SCHEMA,
            "ok": True,
            "decision": "RETREAT_SQUAD",
            "reason": f"outnumbered_power_ratio:{power_ratio:.3f}<{float(retreat_power_ratio):.3f}",
            "coordinate_space": coord_space,
            "source_scene_ref": scene_ref,
            "power_ratio": round(power_ratio, 4),
            "selection_group": friendly,
            "from_target": friendly["from_target"],
            "to_target": friendly["to_target"],
            "order_button": "right",
            "order_point": dest,
            "order_target": _build_scene_action_target(
                dest, coordinate_space=coord_space, source_scene_ref=scene_ref,
                observed_at_ms=obs_ms, target_kind="retreat_destination",
            ),
            "execution_authority": False,
            "input_authority": False,
        }

    # 2. Pull back critically wounded units while keeping healthy force intact.
    wounded = resolve_entity_group_selection(
        scene,
        target_role=friendly_role,
        entity_selector=friendly_selector,
        max_hp_ratio=float(retreat_hp_ratio),
        bounds=rect_bounds,
        box_padding_px=box_padding_px,
        require_fresh_entity=require_fresh_entity,
    )
    if wounded["ok"] and 0 < wounded["member_count"] < friendly["member_count"]:
        dest = _retreat_point(wounded["centroid"])
        return {
            "schema": TACTICAL_ENGAGEMENT_PLAN_SCHEMA,
            "ok": True,
            "decision": "RETREAT_WOUNDED",
            "reason": f"wounded_units_below_hp_ratio:{wounded['member_count']}/{friendly['member_count']}",
            "coordinate_space": coord_space,
            "source_scene_ref": scene_ref,
            "power_ratio": round(power_ratio, 4),
            "selection_group": wounded,
            "from_target": wounded["from_target"],
            "to_target": wounded["to_target"],
            "order_button": "right",
            "order_point": dest,
            "order_target": _build_scene_action_target(
                dest, coordinate_space=coord_space, source_scene_ref=scene_ref,
                observed_at_ms=obs_ms, target_kind="retreat_wounded_destination",
            ),
            "execution_authority": False,
            "input_authority": False,
        }

    # 3. Engage priority enemy target with full friendly squad drag-box + right-click focus fire.
    focus_query = SemanticNavigationTargetQuery(
        target_role=enemy_role,
        entity_selector=enemy_selector,
        selection_rule=focus_rule,
        stop_radius_px=1.0,
        walkable_bounds=rect_bounds,
        require_fresh_entity=require_fresh_entity,
        reference_position=friendly["centroid"],
    )
    target_res = resolve_semantic_navigation_target(scene, focus_query)
    if not target_res.ok or target_res.selected is None:
        return fail("NO_ENGAGEMENT_TARGET", target_res.reason, friendly_group=friendly, enemy_group=enemy_group)

    enemy_pos = target_res.selected["position"]
    enemy_ident = _text(target_res.selected.get("track_id")) or _text(target_res.selected.get("entity_id"))
    return {
        "schema": TACTICAL_ENGAGEMENT_PLAN_SCHEMA,
        "ok": True,
        "decision": "FOCUS_FIRE",
        "reason": f"focus_fire:{focus_rule}:{enemy_ident}",
        "coordinate_space": coord_space,
        "source_scene_ref": scene_ref,
        "power_ratio": round(power_ratio, 4),
        "selection_group": friendly,
        "focus_target": target_res.selected,
        "selection_trace": target_res.selection_trace,
        "from_target": friendly["from_target"],
        "to_target": friendly["to_target"],
        "order_button": "right",
        "order_point": dict(enemy_pos),
        "order_target": _build_scene_action_target(
            enemy_pos, coordinate_space=coord_space, source_scene_ref=scene_ref,
            observed_at_ms=obs_ms, target_kind="focus_fire_target", target_identity=enemy_ident,
            metadata={"target_entity_id": _text(target_res.selected.get("entity_id"))},
        ),
        "execution_authority": False,
        "input_authority": False,
    }


def resolve_single_scout_unit(
    scene_state: Mapping[str, Any],
    *,
    target_role: str = "ally",
    entity_selector: str = "",
    scout_rule: str = "closest_to_destination",
    scout_destination: Mapping[str, float] | None = None,
    bounds: Mapping[str, float] | None = None,
    box_padding_px: float = 10.0,
    default_scout_distance_px: float = 220.0,
    require_fresh_entity: bool = True,
) -> dict[str, Any]:
    """Detach exactly one unit from a friendly squad without dragging the whole formation (read-only)."""
    role = _text(target_role) or "ally"
    rule = _text(scout_rule) or "closest_to_destination"
    if rule not in {"closest_to_destination", "fringe_farthest_from_centroid", "lowest_threat", "highest_hp"}:
        raise SemanticNavigationTargetError(f"SINGLE_SCOUT_RULE_INVALID:{rule}")
    pad = _finite_number(box_padding_px, field="box_padding_px")
    if pad < 0.0:
        raise SemanticNavigationTargetError("SINGLE_SCOUT_BOX_PADDING_NEGATIVE")
    rect_bounds = _rect(bounds) if bounds is not None else None
    dest_pt = _position(scout_destination) if scout_destination is not None else None

    scene = scene_state if isinstance(scene_state, Mapping) else {}
    coord_space = _text(scene.get("coordinate_space"))
    scene_ref = _scene_ref(scene)
    obs_ms = int(scene["observed_at_ms"]) if isinstance(scene.get("observed_at_ms"), (int, float)) else None

    def fail(status: str, reason: str) -> dict[str, Any]:
        return {
            "schema": SINGLE_SCOUT_SELECTION_SCHEMA,
            "ok": False,
            "decision": status,
            "reason": reason,
            "coordinate_space": coord_space,
            "source_scene_ref": scene_ref,
            "member_count": 0,
            "remaining_squad_count": 0,
            "selected_unit": None,
            "from_target": None,
            "to_target": None,
            "select_target": None,
            "order_target": None,
            "execution_authority": False,
            "input_authority": False,
        }

    if scene.get("fresh") is not True:
        return fail("SCENE_NOT_FRESH", "single scout selection requires fresh SceneState")

    group = resolve_entity_group_selection(
        scene,
        target_role=role,
        entity_selector=entity_selector,
        bounds=rect_bounds,
        box_padding_px=pad,
        min_members=1,
        require_fresh_entity=require_fresh_entity,
    )
    if not group["ok"]:
        return fail("NO_FRIENDLY_UNITS", str(group.get("reason", "no friendly units")))

    members = list(group["members"])
    centroid = group["centroid"]

    def _unit_key(m: Mapping[str, Any]) -> tuple[Any, ...]:
        pos = m["position"]
        ident = _text(m.get("track_id")) or _text(m.get("entity_id"))
        dist_centroid = math.hypot(pos["x"] - centroid["x"], pos["y"] - centroid["y"])
        if rule == "closest_to_destination" and dest_pt is not None:
            dist_dest = math.hypot(pos["x"] - dest_pt["x"], pos["y"] - dest_pt["y"])
            return (dist_dest, -dist_centroid, ident)
        if rule == "lowest_threat":
            threat = float(m.get("threat", 1.0) if m.get("threat") is not None else 1.0)
            return (threat, -dist_centroid, ident)
        if rule == "highest_hp":
            hp = float(m.get("hp_ratio", 1.0) if m.get("hp_ratio") is not None else 1.0)
            return (-hp, -dist_centroid, ident)
        # Default / fringe_farthest_from_centroid: peel an outer-edge unit so the core squad stays undisturbed
        return (-dist_centroid, ident)

    chosen = min(members, key=_unit_key)
    pos = chosen["position"]
    unit_ident = _text(chosen.get("track_id")) or _text(chosen.get("entity_id")) or f"{role}:scout"
    from_pt = _clamp_point({"x": pos["x"] - pad, "y": pos["y"] - pad}, rect_bounds)
    to_pt = _clamp_point({"x": pos["x"] + pad, "y": pos["y"] + pad}, rect_bounds)
    if dest_pt is not None:
        order_pt = _clamp_point(dest_pt, rect_bounds)
    else:
        dx = float(pos["x"]) - float(centroid["x"])
        dy = float(pos["y"]) - float(centroid["y"])
        norm = math.hypot(dx, dy)
        if norm < 1e-3:
            dx, dy, norm = 1.0, 0.0, 1.0
        step = float(default_scout_distance_px)
        order_pt = _clamp_point({"x": pos["x"] + dx / norm * step, "y": pos["y"] + dy / norm * step}, rect_bounds)

    return {
        "schema": SINGLE_SCOUT_SELECTION_SCHEMA,
        "ok": True,
        "decision": "DISPATCH_SINGLE_SCOUT",
        "reason": f"single_scout:{rule}:{unit_ident}",
        "coordinate_space": coord_space,
        "source_scene_ref": scene_ref,
        "scout_rule": rule,
        "member_count": 1,
        "remaining_squad_count": max(0, len(members) - 1),
        "selected_unit": dict(chosen),
        "squad_centroid": dict(centroid),
        "from_target": _build_scene_action_target(
            from_pt, coordinate_space=coord_space, source_scene_ref=scene_ref,
            observed_at_ms=obs_ms, target_kind="single_scout_drag_start", target_identity=unit_ident,
        ),
        "to_target": _build_scene_action_target(
            to_pt, coordinate_space=coord_space, source_scene_ref=scene_ref,
            observed_at_ms=obs_ms, target_kind="single_scout_drag_end", target_identity=unit_ident,
        ),
        "select_target": _build_scene_action_target(
            pos, coordinate_space=coord_space, source_scene_ref=scene_ref,
            observed_at_ms=obs_ms, target_kind="single_scout_click", target_identity=unit_ident,
        ),
        "order_button": "right",
        "order_point": order_pt,
        "order_target": _build_scene_action_target(
            order_pt, coordinate_space=coord_space, source_scene_ref=scene_ref,
            observed_at_ms=obs_ms, target_kind="single_scout_destination", target_identity=unit_ident,
        ),
        "execution_authority": False,
        "input_authority": False,
    }


def resolve_directional_anchor_offset(
    scene_state: Mapping[str, Any],
    *,
    anchor_role: str = "building",
    anchor_selector: str = "",
    anchor_position: Mapping[str, float] | None = None,
    threat_role: str = "enemy",
    threat_selector: str = "",
    threat_position: Mapping[str, float] | None = None,
    offset_distance_px: float = 140.0,
    offset_mode: str = "toward_threat",
    avoid_roles: tuple[str, ...] = ("obstacle", "hazard", "building"),
    clearance_px: float = 24.0,
    bounds: Mapping[str, float] | None = None,
    require_fresh_entity: bool = True,
) -> dict[str, Any]:
    """Project an obstacle-clear tactical placement/rally point along the anchor->threat vector (read-only)."""
    mode = _text(offset_mode) or "toward_threat"
    if mode not in {"toward_threat", "away_from_threat", "flank_left", "flank_right"}:
        raise SemanticNavigationTargetError(f"DIRECTIONAL_OFFSET_MODE_INVALID:{mode}")
    dist_px = _finite_number(offset_distance_px, field="offset_distance_px")
    if dist_px <= 0.0:
        raise SemanticNavigationTargetError("DIRECTIONAL_OFFSET_DISTANCE_MUST_BE_POSITIVE")
    clr = _finite_number(clearance_px, field="clearance_px")
    if clr < 0.0:
        raise SemanticNavigationTargetError("DIRECTIONAL_OFFSET_CLEARANCE_NEGATIVE")
    rect_bounds = _rect(bounds) if bounds is not None else None

    scene = scene_state if isinstance(scene_state, Mapping) else {}
    coord_space = _text(scene.get("coordinate_space"))
    scene_ref = _scene_ref(scene)
    obs_ms = int(scene["observed_at_ms"]) if isinstance(scene.get("observed_at_ms"), (int, float)) else None

    def fail(status: str, reason: str, **extra: Any) -> dict[str, Any]:
        return {
            "schema": DIRECTIONAL_ANCHOR_OFFSET_SCHEMA,
            "ok": False,
            "decision": status,
            "reason": reason,
            "coordinate_space": coord_space,
            "source_scene_ref": scene_ref,
            "from_target": None,
            "to_target": None,
            "order_target": None,
            "execution_authority": False,
            "input_authority": False,
            **extra,
        }

    if scene.get("fresh") is not True:
        return fail("SCENE_NOT_FRESH", "directional anchor offset requires fresh SceneState")

    anchor_pt = _position(anchor_position) if anchor_position is not None else None
    if anchor_pt is None:
        ag = resolve_entity_group_selection(
            scene, target_role=anchor_role, entity_selector=anchor_selector,
            bounds=rect_bounds, require_fresh_entity=require_fresh_entity,
        )
        if not ag["ok"]:
            return fail("ANCHOR_NOT_OBSERVED", str(ag.get("reason", "no anchor entity")))
        anchor_pt = dict(ag["centroid"])

    threat_pt = _position(threat_position) if threat_position is not None else None
    if threat_pt is None:
        tg = resolve_entity_group_selection(
            scene, target_role=threat_role, entity_selector=threat_selector,
            bounds=rect_bounds, require_fresh_entity=require_fresh_entity,
        )
        if not tg["ok"]:
            return fail("THREAT_NOT_OBSERVED", str(tg.get("reason", "no threat entity")), anchor_position=anchor_pt)
        threat_pt = dict(tg["centroid"])

    vx = float(threat_pt["x"]) - float(anchor_pt["x"])
    vy = float(threat_pt["y"]) - float(anchor_pt["y"])
    norm = math.hypot(vx, vy)
    if norm < 1e-3:
        vx, vy, norm = 1.0, 0.0, 1.0
    ux, uy = vx / norm, vy / norm
    if mode == "away_from_threat":
        ux, uy = -ux, -uy
    elif mode == "flank_left":
        ux, uy = -uy, ux
    elif mode == "flank_right":
        ux, uy = uy, -ux

    frame_id = _text(scene.get("frame_id"))
    avoid_set = set(avoid_roles)
    avoid_rects: list[tuple[str, dict[str, float]]] = []
    for raw in list(scene.get("entities") or []):
        if not isinstance(raw, Mapping):
            continue
        if not _is_entity_current(raw, frame_id, require_fresh_entity):
            continue
        if _text(raw.get("role")) in avoid_set:
            rect = _obstacle_rect(raw, clr)
            if rect is not None:
                avoid_rects.append((_text(raw.get("entity_id")) or _text(raw.get("role")), rect))

    chosen_pt: dict[str, float] | None = None
    chosen_angle = 0.0
    chosen_clearance: float | None = None
    for deg in (0.0, 15.0, -15.0, 30.0, -30.0, 45.0, -45.0, 60.0, -60.0):
        rad = math.radians(deg)
        ca, sa = math.cos(rad), math.sin(rad)
        rx = ux * ca - uy * sa
        ry = ux * sa + uy * ca
        cand = {
            "x": round(anchor_pt["x"] + rx * dist_px, 2),
            "y": round(anchor_pt["y"] + ry * dist_px, 2),
        }
        if rect_bounds is not None and not _point_in_rect(cand, rect_bounds):
            cand = _clamp_point(cand, rect_bounds)
        nearest = _nearest_obstacle_clearance(cand, avoid_rects)
        if nearest is None or nearest >= clr:
            chosen_pt = cand
            chosen_angle = deg
            chosen_clearance = round(nearest, 2) if nearest is not None else None
            break

    if chosen_pt is None:
        return fail(
            "NO_CLEAR_PLACEMENT_POINT",
            f"all directional offset angles obstructed within clearance {clr:g}px",
            anchor_position=anchor_pt,
            threat_position=threat_pt,
        )

    return {
        "schema": DIRECTIONAL_ANCHOR_OFFSET_SCHEMA,
        "ok": True,
        "decision": "DIRECTIONAL_OFFSET_RESOLVED",
        "reason": f"directional_offset:{mode}:angle={chosen_angle:g}",
        "coordinate_space": coord_space,
        "source_scene_ref": scene_ref,
        "offset_mode": mode,
        "anchor_position": anchor_pt,
        "threat_position": threat_pt,
        "placement_point": chosen_pt,
        "angle_adjusted_deg": chosen_angle,
        "clearance_px": chosen_clearance,
        "from_target": _build_scene_action_target(
            anchor_pt, coordinate_space=coord_space, source_scene_ref=scene_ref,
            observed_at_ms=obs_ms, target_kind="directional_anchor_origin",
        ),
        "to_target": _build_scene_action_target(
            chosen_pt, coordinate_space=coord_space, source_scene_ref=scene_ref,
            observed_at_ms=obs_ms, target_kind="directional_offset_destination",
        ),
        "order_point": chosen_pt,
        "order_target": _build_scene_action_target(
            chosen_pt, coordinate_space=coord_space, source_scene_ref=scene_ref,
            observed_at_ms=obs_ms, target_kind="directional_offset_placement",
        ),
        "execution_authority": False,
        "input_authority": False,
    }


def _scene_path_value(scene: Mapping[str, Any], path: str) -> Any:
    current: Any = scene
    for part in str(path or "").strip().split("."):
        if not part:
            continue
        if isinstance(current, Mapping) and part in current:
            current = current[part]
        else:
            return None
    return current


def _hazard_circle(entity: Mapping[str, Any]) -> tuple[float, float, float] | None:
    pos = _position(entity.get("position"))
    bbox = _rect(entity.get("bbox"))
    raw_radius = entity.get("radius")
    if pos is None and bbox is not None:
        pos = {"x": bbox["x"] + bbox["width"] * 0.5, "y": bbox["y"] + bbox["height"] * 0.5}
    if pos is None:
        return None
    if isinstance(raw_radius, (int, float)) and not isinstance(raw_radius, bool) and math.isfinite(float(raw_radius)) and float(raw_radius) > 0:
        radius = float(raw_radius)
    elif bbox is not None:
        radius = max(bbox["width"], bbox["height"]) * 0.5
    else:
        radius = 48.0
    return float(pos["x"]), float(pos["y"]), float(radius)


def _current_scene_player(scene, entities, frame_id, player_role):
    player = scene.get("player")
    if isinstance(player, Mapping) and player.get("position") is not None:
        if (player.get("visible") is False or player.get("fresh") is False
                or player.get("missing_frames") or str(player.get("frame_id", frame_id)) != frame_id
                or str(player.get("last_seen_frame_id", frame_id)) != frame_id):
            return None
        return _position(player["position"])
    for entity in entities:
        if (isinstance(entity, Mapping) and entity.get("role") == player_role
                and entity.get("fresh") is not False and str(entity.get("frame_id", frame_id)) == frame_id
                and _is_entity_current(entity, frame_id, True)):
            if position := _position(entity.get("position")):
                return position
    return None


def evaluate_camera_navigation_step(
    scene_state: Mapping[str, Any], *, now_ms: float, target_role="boss", telegraph_fact_path="facts.boss.jump_telegraph",
    far_area=.003, near_area=.008, anchor_x=.5, anchor_y=.5, deadzone_px=12,
    gain_x=.5, gain_y=.5, max_step_px=120, invert_x=False, invert_y=False,
    search_on_loss=False, prediction_ms=0, previous_camera_step=None, stationary_view=True,
) -> dict[str, Any]:
    """Project one decision from screen evidence, never a world transform or an input grant.

    viewport is a pixel rectangle. Positions and boxes are in the scene's coordinate
    space. A visible target_bearing may guide a turn but cannot open an attack window.
    """
    from automation_studio.scene_state_source import project_scene_state_age_validity
    from automation_studio.visual_aim import bounded_aim_delta

    scene = scene_state if isinstance(scene_state, Mapping) else {}
    frame = _text(scene.get("frame_id"))
    base = dict(source_scene_ref=_scene_ref(scene), source_frame_id=frame, execution_authority=False,
                input_authority=False, aligned=False, dx=0, dy=0, error_x=0., error_y=0.)

    def decision(route, reason, **values):
        key = {"advance": "w", "retreat": "s", "strafe_left": "a", "strafe_right": "d", "jump": "space"}
        return {**base, "ok": route != "failure", "decision": route, "reason": reason,
                "move_key": key.get(route, ""), "safe_to_attack": route == "engage", **values}

    if not frame or not project_scene_state_age_validity(scene, now_ms=now_ms).is_current:
        return decision("failure", "SCENE_NOT_FRESH")
    space = scene.get("coordinate_space")
    view = _rect(scene.get("viewport"))
    perception = scene.get("perception", {})
    if "viewport" not in scene and space in {"window_client", "screen"}:
        manifest = perception.get("frame_manifest", {})
        region = manifest.get("capture_region")
        if (str(manifest.get("frame_id")) == frame and manifest.get("coordinate_space") == space
                and isinstance(region, (list, tuple)) and len(region) == 4):
            view = _rect(dict(zip(("x", "y", "width", "height"), region)))
    if not view or space not in {"window_client", "screen", "normalized"}:
        return decision("failure", "VIEWPORT_INVALID")
    if not 0 <= far_area <= near_area <= 1:
        return decision("failure", "CAMERA_DISTANCE_BAND_INVALID")
    entities = [e for e in scene.get("entities", ()) if isinstance(e, Mapping)
                and e.get("fresh") is not False and str(e.get("frame_id", frame)) == frame
                and _is_entity_current(e, frame, True)]
    player = _current_scene_player(scene, entities, frame, "player")
    w, h = view["width"], view["height"]

    def point(pos):
        if pos is None:
            return None
        if space == "normalized":
            x, y = pos["x"] * w, pos["y"] * h
        else:
            x, y = pos["x"] - view["x"], pos["y"] - view["y"]
        return (x, y) if 0 <= x < w and 0 <= y < h else None

    def box(entity):
        rect = _rect(entity.get("bbox"))
        if not rect:
            return None
        origin = point(rect)
        bw, bh = rect["width"], rect["height"]
        if space == "normalized":
            bw, bh = bw * w, bh * h
        if not origin or origin[0] + bw > w or origin[1] + bh > h:
            return None
        return (*origin, bw, bh)

    feet = point(player)
    if feet is None:
        return decision("failure", "PLAYER_POSITION_MISSING")
    if (_scene_path_value(scene, telegraph_fact_path) is True
            or any(e.get("role") == "telegraph" for e in entities)):
        return decision("jump", "JUMP_TELEGRAPH")

    # Compare exits in the camera plane. Use the outside edge of all overlapping
    # danger zones, rather than stepping out of one directly into its neighbour.
    px, py = feet
    exits = []
    forward_blocked = back_blocked = False
    for hazard in entities:
        if hazard.get("role") != "hazard":
            continue
        bounds = box(hazard)
        if bounds:
            x, y, bw, bh = bounds
            if x <= px <= x + bw and y <= py <= y + bh:
                exits.append((px - x, x + bw - px, y + bh - py))
            elif x <= px <= x + bw:
                forward_blocked |= y + bh < py
                back_blocked |= y > py
        else:
            center = point(_position(hazard.get("position")))
            radius = hazard.get("radius_px")
            if not center or type(radius) not in (int, float) or not math.isfinite(radius) or radius <= 0:
                return decision("failure", "HAZARD_GEOMETRY_INVALID")
            x, y = center
            if math.hypot(px - x, py - y) <= radius:
                exits.append((radius + px - x, radius + x - px, radius + y - py))
            elif abs(x - px) <= radius:
                forward_blocked |= y < py
                back_blocked |= y > py
    if exits:
        left, right, back = map(max, zip(*exits))
        if not back_blocked and back < min(left, right) and py + back < h - 1:
            return decision("retreat", "HAZARD_AHEAD")
        return decision("strafe_left" if left <= right else "strafe_right", "HAZARD_OVERLAP")

    targets = [e for e in entities if e.get("role") == target_role]
    if previous_camera_step is not None:
        history = previous_camera_step.get("visibility", ())
        base["visibility"] = (*history[-31:], (perception["frame_manifest"]["captured_at_monotonic"],
                                              len(targets) == 1))
    evidence = targets or [e for e in entities if e.get("role") == "target_bearing"]
    discovery = [o for o in scene.get("observations", {}).values()
                 if o.get("observer_type") == "rgb_discovery" and o.get("entity_role") == target_role]
    if any(o["reason"] == "TARGET_AMBIGUOUS" for o in discovery):
        return decision("failure", "TARGET_AMBIGUOUS")
    if not evidence and discovery:
        return decision("hold", "MOTION_PAIR_REQUIRED")
    if not evidence and search_on_loss:
        tracker = perception.get("temporal_scene_state", {}).get("diagnostics", {}).get("profile", {})
        occlusion_frames = min(tracker.get("loss_tolerance_frames", 0), _MAX_OCCLUSION_FRAMES)
        resolution = resolve_semantic_navigation_target(
            scene, SemanticNavigationTargetQuery(target_role=target_role, reference_position=player,
                                                 max_occlusion_frames=occlusion_frames))
        plan = resolution.search_plan
        if plan and plan["strategy"] == "REOBSERVE_IN_PLACE":
            return decision("hold", "REOBSERVE_IN_PLACE", search_plan=plan)
        directions = search_plan_candidate_directions(plan)
        if directions and (resolution.absence_evidence or {}).get("proven"):
            # A sector suggests a bounded sweep, never a target or an attack point.
            yaw = next((d for d in directions if d in ("left", "right")), None)
            if yaw:
                # Overlap views through the tracker's occlusion budget. Sweeping
                # at full slew can skip a moving target on every pass.
                stride = w / (2 + occlusion_frames)
                sign = -1 if (yaw == "left") != invert_x else 1
                return decision("turn", "SEARCH_SECTOR", search_plan=plan,
                                dx=sign * min(max_step_px, max(1, round(stride * gain_x))))
    if len(evidence) != 1:
        return decision("failure", "TARGET_AMBIGUOUS" if evidence else "TARGET_NOT_OBSERVED")
    entity = evidence[0]
    bounds = box(entity)
    if "bbox" in entity and not bounds:
        return decision("failure", "TARGET_BOX_INVALID")
    if bounds:
        x, y, bw, bh = bounds
        target = (x + bw / 2, y + bh / 2)
    else:
        target = point(_position(entity.get("position")))
    if not target:
        return decision("failure", "TARGET_POSITION_INVALID")
    lead = None
    intercept = False
    if prediction_ms and targets and entity.get("track_id") and space != "normalized":
        temporal = perception.get("temporal_scene_state", {})
        track = next((t for t in temporal.get("visible_tracks", ())
                      if t["track_id"] == entity["track_id"] and str(t["last_seen_frame_id"]) == frame), None)
        if track:
            velocity = _velocity_tuple(track.get("velocity_px_per_s"))
            reliable = stationary_view and track.get("consecutive_hits", 0) >= 2
            if previous_camera_step is not None:
                # A turn contaminates screen velocity. Measure only between
                # consecutive frames taken with a stationary camera.
                prev = previous_camera_step
                stamp = perception["frame_manifest"]["captured_at_monotonic"]
                base.update(tracked_point=target, tracked_at=stamp, track=entity["track_id"])
                dt = stamp - prev.get("tracked_at", stamp)
                reliable = (reliable and prev.get("track") == entity["track_id"]
                            and prev.get("decision") == "hold" and 0 < dt <= .5)
                if reliable:
                    velocity = tuple((v - p) / dt for v, p in zip(target, prev["tracked_point"]))
                elif bounds and far_area <= bounds[2]*bounds[3]/(w*h) <= near_area:
                    return decision("hold", "MEASURE_TARGET_MOTION")
                else:
                    velocity = None
            limit = min(max_step_px, min(w, h) / 2)
            intercept = bool(reliable and velocity and 0 < math.hypot(*velocity) * prediction_ms / 1000 <= limit)
            lead = _predict_position({"x": target[0], "y": target[1]}, velocity,
                                     prediction_ms, max_displacement_px=limit if intercept else deadzone_px)
    aim = bounded_aim_delta(
        target[0] - w * anchor_x, target[1] - h * anchor_y, deadzone_px=deadzone_px,
        gain_x=gain_x, gain_y=gain_y, max_step_px=max_step_px, invert_x=invert_x, invert_y=invert_y,
        lead_x=lead["x"] - target[0] if lead else 0., lead_y=lead["y"] - target[1] if lead else 0.,
        tracked_intercept=intercept,
    )
    if previous_camera_step is not None and intercept:
        from automation_studio.visual_aim import intercept_window
        available, next_pair = intercept_window(base["visibility"], dt, prediction_ms)
    if previous_camera_step is not None and intercept and (not aim["aligned"] or not available):
        # A correction is followed by a stationary pair. Steer to where
        # that pair will end, but never fire based on this longer forecast.
        future = _predict_position({"x": target[0], "y": target[1]}, velocity,
                                   min(2000, prediction_ms + next_pair * 1000 * dt), max_displacement_px=limit)
        turn = bounded_aim_delta(future["x"] - w * anchor_x, future["y"] - h * anchor_y,
                                 deadzone_px=0, gain_x=gain_x, gain_y=gain_y, max_step_px=max_step_px,
                                 invert_x=invert_x, invert_y=invert_y)
        if not turn["aligned"]:
            aim.update(dx=turn["dx"], dy=turn["dy"], aligned=False)
        elif not available:
            return decision("hold", "WAIT_FOR_VISIBLE_INTERCEPT")
    base.update({k: aim[k] for k in ("dx", "dy", "error_x", "error_y")})
    if not aim["aligned"]:
        return decision("turn", "TRACK_TARGET" if targets else "FOLLOW_BEARING")
    if not targets:
        return decision("hold", "BEARING_ONLY")
    base["aligned"] = True
    if not bounds:
        return decision("hold", "DISTANCE_UNOBSERVED")
    area = bw * bh / (w * h)
    # Do not walk back into a still visible warning after escaping it.
    if (area < far_area and forward_blocked) or (area > near_area and back_blocked):
        return decision("hold", "MOVEMENT_PATH_HAZARDOUS", area_ratio=area)
    if area < far_area:
        return decision("advance", "TARGET_FAR", area_ratio=area)
    if area > near_area:
        return decision("retreat", "TARGET_NEAR", area_ratio=area)
    return decision("engage", "ALIGNED_IN_RANGE", area_ratio=area)


def evaluate_boss_mechanic_evasion(
    scene_state: Mapping[str, Any],
    *,
    player_role: str = "player",
    hazard_role: str = "hazard",
    telegraph_role: str = "telegraph",
    telegraph_fact_path: str = "facts.boss.jump_telegraph",
    boss_role: str = "boss",
    obstacle_role: str = "obstacle",
    safety_margin_px: float = 28.0,
    escape_step_px: float = 135.0,
    up_key: str = "w",
    down_key: str = "s",
    left_key: str = "a",
    right_key: str = "d",
    bounds: Mapping[str, float] | None = None,
    wall_padding_px: float = 28.0,
    require_fresh: bool = True,
) -> dict[str, Any]:
    """Compute Boss-mechanic evasion (jump telegraph vs red-circle safe exit vs attack window).

    Strictly read-only spatial projection over a fresh SceneState: holds zero
    execution or input authority and fails closed when observation is stale or
    player position is unavailable.
    """
    margin = _finite_number(safety_margin_px, field="safety_margin_px")
    step_px = _finite_number(escape_step_px, field="escape_step_px")
    if margin < 0.0:
        raise SemanticNavigationTargetError("BOSS_EVASION_SAFETY_MARGIN_NEGATIVE")
    if step_px <= 0.0:
        raise SemanticNavigationTargetError("BOSS_EVASION_STEP_MUST_BE_POSITIVE")
    rect_bounds = _rect(bounds) if bounds is not None else None
    scene = scene_state if isinstance(scene_state, Mapping) else {}
    coord_space = _text(scene.get("coordinate_space")) or "window_client"
    scene_ref = _scene_ref(scene)
    obs_ms = int(scene["observed_at_ms"]) if isinstance(scene.get("observed_at_ms"), (int, float)) else None

    def fail(status: str, reason: str) -> dict[str, Any]:
        return {
            "schema": BOSS_MECHANIC_EVASION_SCHEMA,
            "ok": False,
            "decision": status,
            "reason": reason,
            "coordinate_space": coord_space,
            "source_scene_ref": scene_ref,
            "in_hazard": False,
            "jump_required": False,
            "safe_to_attack": False,
            "hazard_count": 0,
            "nearest_hazard_clearance_px": None,
            "escape_direction": "",
            "escape_key": "",
            "move_keys": [],
            "player_position": None,
            "evasion_point": None,
            "evasion_target": None,
            "boss_target": None,
            "execution_authority": False,
            "input_authority": False,
        }

    if scene.get("fresh") is not True or not _text(scene.get("frame_id")):
        return fail("SCENE_NOT_FRESH", "boss mechanic evasion requires fresh SceneState")

    frame_id = _text(scene.get("frame_id"))
    entities = list(scene.get("entities") or []) if isinstance(scene.get("entities"), (list, tuple)) else []

    player_pos = _current_scene_player(scene, entities, frame_id, player_role)
    if player_pos is None:
        return fail("PLAYER_POSITION_MISSING", "player position not observed in fresh SceneState")

    hazards: list[tuple[float, float, float]] = []
    obstacles: list[tuple[str, dict[str, float]]] = []
    telegraph_active = bool(_scene_path_value(scene, telegraph_fact_path)) if telegraph_fact_path else False
    boss_pos: dict[str, float] | None = None
    boss_id = ""
    for raw in entities:
        if not isinstance(raw, Mapping) or not _is_entity_current(raw, frame_id, require_fresh):
            continue
        role = _text(raw.get("role"))
        if role == hazard_role:
            circle = _hazard_circle(raw)
            if circle is not None:
                hazards.append(circle)
        elif role == telegraph_role:
            telegraph_active = True
        elif role == boss_role and boss_pos is None:
            boss_pos = _position(raw.get("position"))
            boss_id = _text(raw.get("entity_id")) or _text(raw.get("track_id")) or boss_role
        elif role == obstacle_role:
            rect = _obstacle_rect(raw, 8.0)
            if rect is not None:
                obstacles.append((_text(raw.get("entity_id")) or obstacle_role, rect))

    boss_target = (
        _build_scene_action_target(
            boss_pos, coordinate_space=coord_space, source_scene_ref=scene_ref,
            observed_at_ms=obs_ms, target_kind="boss_engage_target", target_identity=boss_id,
        )
        if boss_pos is not None else None
    )

    def _min_clearance(px: float, py: float) -> float | None:
        if not hazards:
            return None
        return min(math.hypot(px - hx, py - hy) - hr for hx, hy, hr in hazards)

    px, py = float(player_pos["x"]), float(player_pos["y"])
    player_clearance = _min_clearance(px, py)
    in_hazard = player_clearance is not None and player_clearance < margin

    if telegraph_active:
        return {
            "schema": BOSS_MECHANIC_EVASION_SCHEMA,
            "ok": True,
            "decision": "JUMP_TELEGRAPH",
            "reason": "boss jump/iframe telegraph observed",
            "coordinate_space": coord_space,
            "source_scene_ref": scene_ref,
            "in_hazard": in_hazard,
            "jump_required": True,
            "safe_to_attack": False,
            "hazard_count": len(hazards),
            "nearest_hazard_clearance_px": round(player_clearance, 2) if player_clearance is not None else None,
            "escape_direction": "jump",
            "escape_key": "",
            "move_keys": [],
            "player_position": dict(player_pos),
            "evasion_point": dict(player_pos),
            "evasion_target": _build_scene_action_target(
                player_pos, coordinate_space=coord_space, source_scene_ref=scene_ref,
                observed_at_ms=obs_ms, target_kind="boss_jump_telegraph_origin",
            ),
            "boss_target": boss_target,
            "execution_authority": False,
            "input_authority": False,
        }

    if in_hazard:
        inner_bounds = None
        if rect_bounds is not None:
            pad = min(float(wall_padding_px), rect_bounds["width"] * 0.25, rect_bounds["height"] * 0.25)
            inner_bounds = {
                "x": rect_bounds["x"] + pad,
                "y": rect_bounds["y"] + pad,
                "width": max(1.0, rect_bounds["width"] - 2.0 * pad),
                "height": max(1.0, rect_bounds["height"] - 2.0 * pad),
            }
        best_pt: dict[str, float] | None = None
        best_key: tuple[Any, ...] | None = None
        for radius_scale in (0.75, 1.0, 1.45):
            dist = step_px * radius_scale
            for idx in range(16):
                angle = idx * (math.pi / 8.0)
                cand = {"x": round(px + math.cos(angle) * dist, 2), "y": round(py + math.sin(angle) * dist, 2)}
                if inner_bounds is not None:
                    cand = _clamp_point(cand, inner_bounds)
                if obstacles:
                    obs_clr = _nearest_obstacle_clearance(cand, obstacles)
                    if obs_clr is not None and obs_clr < 0.0:
                        continue
                clr = _min_clearance(cand["x"], cand["y"])
                safe = clr is not None and clr >= margin
                travel = math.hypot(cand["x"] - px, cand["y"] - py)
                if travel < 4.0:
                    continue
                key = (0 if safe else 1, travel if safe else -(clr or -1e9), -(clr or 0.0), idx)
                if best_key is None or key < best_key:
                    best_key = key
                    best_pt = cand
        if best_pt is None:
            best_pt = {"x": round(px + step_px, 2), "y": round(py, 2)}
        dx = best_pt["x"] - px
        dy = best_pt["y"] - py
        move_keys: list[str] = []
        if abs(dx) >= abs(dy):
            primary_key = right_key if dx >= 0 else left_key
            move_keys.append(primary_key)
            if abs(dy) >= abs(dx) * 0.45:
                move_keys.append(down_key if dy >= 0 else up_key)
        else:
            primary_key = down_key if dy >= 0 else up_key
            move_keys.append(primary_key)
            if abs(dx) >= abs(dy) * 0.45:
                move_keys.append(right_key if dx >= 0 else left_key)
        vert = "down" if dy > 10.0 else ("up" if dy < -10.0 else "")
        horiz = "right" if dx > 10.0 else ("left" if dx < -10.0 else "")
        escape_dir = f"{vert}_{horiz}" if (vert and horiz) else (vert or horiz or "right")
        return {
            "schema": BOSS_MECHANIC_EVASION_SCHEMA,
            "ok": True,
            "decision": "EVADE_HAZARD",
            "reason": f"evade_red_zone:{escape_dir}:clearance={player_clearance:.1f}px",
            "coordinate_space": coord_space,
            "source_scene_ref": scene_ref,
            "in_hazard": True,
            "jump_required": False,
            "safe_to_attack": False,
            "hazard_count": len(hazards),
            "nearest_hazard_clearance_px": round(player_clearance, 2),
            "escape_direction": escape_dir,
            "escape_key": primary_key,
            "move_keys": move_keys,
            "player_position": dict(player_pos),
            "evasion_point": dict(best_pt),
            "evasion_target": _build_scene_action_target(
                best_pt, coordinate_space=coord_space, source_scene_ref=scene_ref,
                observed_at_ms=obs_ms, target_kind="boss_hazard_safe_exit",
                metadata={"escape_direction": escape_dir, "escape_key": primary_key},
            ),
            "boss_target": boss_target,
            "execution_authority": False,
            "input_authority": False,
        }

    return {
        "schema": BOSS_MECHANIC_EVASION_SCHEMA,
        "ok": True,
        "decision": "SAFE_WINDOW",
        "reason": "player outside hazards and no jump telegraph active",
        "coordinate_space": coord_space,
        "source_scene_ref": scene_ref,
        "in_hazard": False,
        "jump_required": False,
        "safe_to_attack": True,
        "hazard_count": len(hazards),
        "nearest_hazard_clearance_px": round(player_clearance, 2) if player_clearance is not None else None,
        "escape_direction": "",
        "escape_key": "",
        "move_keys": [],
        "player_position": dict(player_pos),
        "evasion_point": dict(player_pos),
        "evasion_target": _build_scene_action_target(
            player_pos, coordinate_space=coord_space, source_scene_ref=scene_ref,
            observed_at_ms=obs_ms, target_kind="boss_safe_hold_position",
        ),
        "boss_target": boss_target,
        "execution_authority": False,
        "input_authority": False,
    }


def build_boss_mechanic_avoidance_blueprint(
    *,
    name: str = "Boss 机制躲避（红圈走位 + 震波跳跃 + 安全输出）",
    jump_key: str = "space",
    attack_key: str = "j",
    up_key: str = "w",
    down_key: str = "s",
    left_key: str = "a",
    right_key: str = "d",
    move_hold_s: float = 0.16,
    safety_margin_px: float = 28.0,
    escape_step_px: float = 135.0,
    bounds: Mapping[str, int] | None = None,
    max_cycles: int = 320,
    max_elapsed_ms: int = 20_000,
    cycle_wait_s: float = 0.03,
) -> Any:
    """Compose a standard, editable Blueprint v2 for Boss red-circle evasion & shockwave jumping."""
    from automation_studio.blueprint_v2 import BlueprintV2Edge, BlueprintV2Node, BlueprintV2Project
    from automation_studio.blueprint_v2.models import Position
    from automation_studio.project_editing_identity import materialize_project_editing_identity

    b = dict(bounds or {})
    evade_params: dict[str, Any] = {
        "safety_margin_px": float(safety_margin_px),
        "escape_step_px": float(escape_step_px),
        "up_key": up_key,
        "down_key": down_key,
        "left_key": left_key,
        "right_key": right_key,
        "bounds_x": int(b.get("x", 0)),
        "bounds_y": int(b.get("y", 0)),
        "bounds_width": int(b.get("width", 0)),
        "bounds_height": int(b.get("height", 0)),
        "require_fresh": True,
    }

    def n(node_id: str, spec: str, title: str, x: float, y: float, **params: Any) -> BlueprintV2Node:
        return BlueprintV2Node(node_id, spec, title=title, params=params, position=Position(x, y))

    nodes = [
        n("start", "core.start", "开始", 0, 260),
        n("gate", "orchestrator.bounded_cycle_gate", "有界循环预算", 220, 260,
          max_cycles=max_cycles, max_elapsed_ms=max_elapsed_ms, max_dispatches=max_cycles),
        n("observe", "orchestrator.scene_state_source", "实时读取场景状态", 480, 260),
        n("evade", "target.hazard_evasion_from_scene_state", "Boss机制躲避判定", 760, 260, **evade_params),
        n("do_jump", "input.key_press", f"跳跃躲震波 ({jump_key})", 1080, 40, key=jump_key, duration=0.05),
        n("cmp_up", "logic.compare", "向上躲避?", 1060, 220, operator="==", right=up_key, value_type="string"),
        n("br_up", "logic.branch", "分支·上", 1280, 220),
        n("mv_up", "input.key_press", f"向上走出红圈 ({up_key})", 1520, 140, key=up_key, duration=move_hold_s),
        n("cmp_down", "logic.compare", "向下躲避?", 1520, 280, operator="==", right=down_key, value_type="string"),
        n("br_down", "logic.branch", "分支·下", 1740, 280),
        n("mv_down", "input.key_press", f"向下走出红圈 ({down_key})", 1980, 200, key=down_key, duration=move_hold_s),
        n("cmp_left", "logic.compare", "向左躲避?", 1980, 340, operator="==", right=left_key, value_type="string"),
        n("br_left", "logic.branch", "分支·左", 2200, 340),
        n("mv_left", "input.key_press", f"向左走出红圈 ({left_key})", 2440, 280, key=left_key, duration=move_hold_s),
        n("mv_right", "input.key_press", f"向右走出红圈 ({right_key})", 2440, 420, key=right_key, duration=move_hold_s),
        n("do_attack", "input.key_press", f"安全窗口输出 ({attack_key})", 1080, 500, key=attack_key, duration=0.04),
        n("tick_wait", "core.wait", "帧间节拍", 2720, 260, seconds=cycle_wait_s),
        n("done", "core.log", "机制演练结束", 480, 480, message="BOSS_MECHANIC_AVOIDANCE_COMPLETED"),
    ]
    exec_links = [
        ("start", "success", "gate"),
        ("gate", "continue", "observe"),
        ("gate", "completed", "done"),
        ("observe", "success", "evade"),
        ("observe", "failure", "tick_wait"),
        ("evade", "jump_telegraph", "do_jump"),
        ("evade", "evade_hazard", "cmp_up"),
        ("evade", "safe_window", "do_attack"),
        ("evade", "failure", "tick_wait"),
        ("do_jump", "success", "tick_wait"),
        ("do_jump", "failure", "tick_wait"),
        ("cmp_up", "success", "br_up"),
        ("br_up", "true", "mv_up"),
        ("br_up", "false", "cmp_down"),
        ("cmp_down", "success", "br_down"),
        ("br_down", "true", "mv_down"),
        ("br_down", "false", "cmp_left"),
        ("cmp_left", "success", "br_left"),
        ("br_left", "true", "mv_left"),
        ("br_left", "false", "mv_right"),
        ("mv_up", "success", "tick_wait"),
        ("mv_up", "failure", "tick_wait"),
        ("mv_down", "success", "tick_wait"),
        ("mv_down", "failure", "tick_wait"),
        ("mv_left", "success", "tick_wait"),
        ("mv_left", "failure", "tick_wait"),
        ("mv_right", "success", "tick_wait"),
        ("mv_right", "failure", "tick_wait"),
        ("do_attack", "success", "tick_wait"),
        ("do_attack", "failure", "tick_wait"),
        ("tick_wait", "success", "gate"),
    ]
    edges = [
        BlueprintV2Edge(f"e_{i}", "exec", src, port, dst, "exec_in")
        for i, (src, port, dst) in enumerate(exec_links, 1)
    ]
    edges.extend([
        BlueprintV2Edge("d_scene", "data", "observe", "scene_state", "evade", "scene_state"),
        BlueprintV2Edge("d_up", "data", "evade", "escape_key", "cmp_up", "left_value"),
        BlueprintV2Edge("d_up_b", "data", "cmp_up", "result", "br_up", "condition"),
        BlueprintV2Edge("d_down", "data", "evade", "escape_key", "cmp_down", "left_value"),
        BlueprintV2Edge("d_down_b", "data", "cmp_down", "result", "br_down", "condition"),
        BlueprintV2Edge("d_left", "data", "evade", "escape_key", "cmp_left", "left_value"),
        BlueprintV2Edge("d_left_b", "data", "cmp_left", "result", "br_left", "condition"),
        BlueprintV2Edge("d_tgt_u", "data", "evade", "evasion_target", "mv_up", "target"),
        BlueprintV2Edge("d_tgt_d", "data", "evade", "evasion_target", "mv_down", "target"),
        BlueprintV2Edge("d_tgt_l", "data", "evade", "evasion_target", "mv_left", "target"),
        BlueprintV2Edge("d_tgt_r", "data", "evade", "evasion_target", "mv_right", "target"),
    ])
    project = BlueprintV2Project(
        name=name,
        entry_node="start",
        nodes=nodes,
        edges=edges,
        settings={
            "real_input": False,
            "dry_run": True,
            "max_steps": max(2000, max_cycles * 12),
        },
        meta={
            "companion_draft": {
                "instruction": "红圈出现走出安全区，震波警告按空格跳，安全窗口攻击",
                "file_slug": "boss_mechanic_avoidance",
                "triggers": ["躲红圈", "boss机制躲避", "红圈走位震波跳跃"],
                "side_effect_policy": "SEND_INPUT",
            },
        },
    )
    materialize_project_editing_identity(project)
    return project


__all__ = [
    "SEMANTIC_NAVIGATION_TARGET_QUERY_SCHEMA",
    "SEMANTIC_NAVIGATION_TARGET_RESOLUTION_SCHEMA",
    "SEMANTIC_NAVIGATION_TARGET_CONTRACT",
    "ENTITY_GROUP_SELECTION_SCHEMA",
    "TACTICAL_ENGAGEMENT_PLAN_SCHEMA",
    "SINGLE_SCOUT_SELECTION_SCHEMA",
    "DIRECTIONAL_ANCHOR_OFFSET_SCHEMA",
    "BOSS_MECHANIC_EVASION_SCHEMA",
    "SELECTION_RULES",
    "TARGET_STATE_VISIBLE_REACHABLE",
    "TARGET_STATE_COMPLETED",
    "TARGET_STATE_AT_TARGET_EFFECT_PENDING",
    "TARGET_STATE_UNREACHABLE",
    "TARGET_STATE_OCCLUDED",
    "TARGET_STATE_INVISIBLE_UNCONFIRMED",
    "TARGET_STATE_DISAPPEARED_CONFIRMED",
    "TARGET_STATE_AMBIGUOUS",
    "TARGET_STATE_OBSERVATION_UNAVAILABLE",
    "SemanticNavigationTargetError",
    "SemanticNavigationTargetQuery",
    "SemanticTargetResolution",
    "build_spatial_relations",
    "resolve_semantic_navigation_target",
    "resolve_entity_group_selection",
    "evaluate_tactical_engagement",
    "resolve_single_scout_unit",
    "resolve_directional_anchor_offset",
    "evaluate_boss_mechanic_evasion",
    "evaluate_camera_navigation_step",
    "build_boss_mechanic_avoidance_blueprint",
    "search_plan_candidate_directions",
    "search_sector_predicates_for_direction",
]
