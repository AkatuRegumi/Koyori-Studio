"""Authoring and selection rules for one run-scoped keyboard action pool."""

from math import ceil, isfinite
from random import choices
from sys import float_info
from typing import Any, Mapping

from automation_studio.game_control_profile import ControlBinding, SemanticControlAction
from automation_studio.navigation_scene_evidence import inspect_navigation_scene
from automation_studio.scene_entity_resources import SCENE_ENTITY_ROLES
from automation_studio.services.input_service import InputRequest, validate_keyboard_request


POOL_TYPE = "weighted_action_pool"
POOL_SCHEMA = "weighted_action_pool_v1"
SELECT_SPEC = "input.weighted_action_pool"
RESET_SPEC = "logic.reset_weighted_action_pool"
TIME_FIELDS = ("cooldown_ms", "hold_ms", "wait_ms")
MAX_TIME_MS = 2_147_483_647
WEIGHTED_ACTION_POOL_ALLOWED_STRATEGY_PARAMS = ("weight_overrides", "enabled_action_ids")
SPATIAL_DISTANCE_FIELDS = ("min_dx", "max_dx", "max_abs_dy")
FACING_TAP_MS = 24
ENGAGEMENT_RADIUS_FIELDS = ("stop_radius_x", "stop_radius_y")


def normalize_engagement_overrides(value):
    if not isinstance(value, Mapping) or set(value) - set(ENGAGEMENT_RADIUS_FIELDS):
        raise ValueError("ENGAGEMENT_MOVEMENT_OVERRIDES_INVALID")
    if any(type(number) not in (int, float) or not 0 <= number <= 10000 for number in value.values()):
        raise ValueError("ENGAGEMENT_STOP_RADIUS_OUT_OF_RANGE")
    return dict(value)


def limit_pool_engagement(actions, limits):
    """Apply a frozen tactical range within each authored skill envelope."""
    adjusted = []
    for action in actions:
        condition = action.get("spatial_condition")
        if not condition:
            adjusted.append(action)
            continue
        condition = dict(condition)
        if "stop_radius_x" in limits:
            maximum = min(condition.get("max_dx", 10000), limits["stop_radius_x"])
            if maximum < condition.get("min_dx", 0):
                continue
            condition["max_dx"] = maximum
        if "stop_radius_y" in limits:
            condition["max_abs_dy"] = min(condition.get("max_abs_dy", 10000), limits["stop_radius_y"])
        adjusted.append(dict(action, spatial_condition=condition))
    return adjusted


def parse_spatial_condition(value: Any) -> dict[str, Any]:
    if value is None or value == {}:
        return {}
    if not isinstance(value, dict) or set(value) - {*SPATIAL_DISTANCE_FIELDS, "requires_facing", "target_roles", "min_target_count"}:
        raise ValueError("空间条件需要有效的范围、朝向、目标角色或数量字段。")
    for field in SPATIAL_DISTANCE_FIELDS:
        if field in value and (type(value[field]) not in (int, float) or not 0 <= value[field] <= 10000):
            raise ValueError(f"{field} 必须是 0 到 10000 之间的有限距离。")
    if value.get("min_dx", 0.0) > value.get("max_dx", 10000.0):
        raise ValueError("最小横向距离不能大于最大横向距离。")
    if value.get("requires_facing", "any") not in ("any", "toward_target"):
        raise ValueError("朝向只能选择不限或面向目标。")
    roles = value.get("target_roles", [])
    if not isinstance(roles, list) or any(role not in (*SCENE_ENTITY_ROLES[1:], "target") for role in roles):
        raise ValueError("空间条件需要合法的目标角色。")
    if type(value.get("min_target_count", 1)) is not int or value.get("min_target_count", 1) < 1:
        raise ValueError("最小可见目标数必须是正整数。")
    return dict(value)


def pool_requires_control(actions):
    return any(action["enabled"] and (
        (action["weight"] > 0 and action["semantic_action"])
        or action.get("spatial_condition", {}).get("requires_facing") == "toward_target"
    ) for action in actions)


def compile_pool_controls(actions, profile):
    """Resolve saved control mappings used by both node and stage dispatch."""
    for action in actions:
        if action["enabled"] and action["weight"] > 0 and action["semantic_action"]:
            control = profile.resolve(action["semantic_action"])
            if not is_single_press(control):
                raise ValueError(f"{action['name']} 需要无修饰键的普通单键按下动作。")
            action["key"] = keyboard_key(control.binding)
    if any(action["enabled"] and action.get("spatial_condition", {}).get("requires_facing") == "toward_target"
           for action in actions):
        bindings = [profile.resolve(direction) for direction in ("move_left", "move_right")]
        if any(b.device_type != "keyboard" or b.action_mode != "hold" or b.modifiers for b in bindings):
            raise ValueError("自动转向需要 GameControlProfile 中的普通左右方向键。")
        return {direction: keyboard_key(b.binding) for direction, b in zip(("-1", "1"), bindings)}
    return {}


def apply_weighted_action_pool_strategy_overrides(
    actions: list[dict[str, Any]],
    strategy_params: dict[str, Any] | None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Apply whitelisted G2 strategy overrides to an already-compiled action pool.

    Only relative weights and enabled subset of pre-compiled action_ids may be
    overridden. Adding new keys or mutating key/cooldown/hold/wait/transport is
    strictly rejected fail-closed.
    """
    if not strategy_params:
        return [dict(item) for item in actions], {}
    if not isinstance(strategy_params, dict):
        raise ValueError("WEIGHTED_ACTION_POOL_STRATEGY_PARAM_INVALID: action_pool_params must be an object")
    unsupported = sorted(set(str(k) for k in strategy_params) - set(WEIGHTED_ACTION_POOL_ALLOWED_STRATEGY_PARAMS))
    if unsupported:
        raise ValueError(f"WEIGHTED_ACTION_POOL_STRATEGY_PARAM_UNSUPPORTED: {','.join(unsupported)}")
    known_ids = {str(item["action_id"]) for item in actions}
    applied: dict[str, Any] = {}
    weight_overrides: dict[str, float] = {}
    if "weight_overrides" in strategy_params:
        raw_weights = strategy_params["weight_overrides"]
        if not isinstance(raw_weights, dict):
            raise ValueError("WEIGHTED_ACTION_POOL_STRATEGY_PARAM_INVALID: weight_overrides must be an object")
        for action_id, raw_weight in raw_weights.items():
            aid = str(action_id or "").strip()
            if aid not in known_ids:
                raise ValueError(f"WEIGHTED_ACTION_POOL_STRATEGY_UNKNOWN_ACTION_ID: {aid!r}")
            if isinstance(raw_weight, bool) or not isinstance(raw_weight, (int, float)) or not 0 <= float(raw_weight) <= float_info.max:
                raise ValueError(f"WEIGHTED_ACTION_POOL_STRATEGY_WEIGHT_INVALID: {aid!r}")
            weight_overrides[aid] = float(raw_weight)
        applied["weight_overrides"] = dict(weight_overrides)
    enabled_subset: set[str] | None = None
    if "enabled_action_ids" in strategy_params:
        raw_enabled = strategy_params["enabled_action_ids"]
        if not isinstance(raw_enabled, (list, tuple)):
            raise ValueError("WEIGHTED_ACTION_POOL_STRATEGY_PARAM_INVALID: enabled_action_ids must be a list")
        enabled_subset = set()
        for item in raw_enabled:
            aid = str(item or "").strip()
            if aid not in known_ids:
                raise ValueError(f"WEIGHTED_ACTION_POOL_STRATEGY_UNKNOWN_ACTION_ID: {aid!r}")
            enabled_subset.add(aid)
        applied["enabled_action_ids"] = sorted(enabled_subset)
    updated: list[dict[str, Any]] = []
    for item in actions:
        copy_item = dict(item)
        aid = str(copy_item["action_id"])
        if aid in weight_overrides:
            copy_item["weight"] = weight_overrides[aid]
        if enabled_subset is not None:
            copy_item["enabled"] = bool(copy_item["enabled"] and aid in enabled_subset)
        updated.append(copy_item)
    return updated, applied


def keyboard_key(key: str) -> str:
    ok, error, metadata = validate_keyboard_request(InputRequest(action="key_press", key=key))
    if not ok:
        raise ValueError(error)
    return metadata["normalized_key"]


def is_single_press(binding: ControlBinding) -> bool:
    return (binding.device_type == "keyboard" and binding.action_mode == "press"
            and binding.release_policy in {"after_press", "explicit"}
            and not binding.modifiers and not binding.exclusive_group and binding.simultaneous_allowed)


def parse_actions(value: dict[str, Any]) -> list[dict[str, Any]]:
    if value.get("schema_version") != POOL_SCHEMA or not isinstance(value.get("actions"), list):
        raise ValueError("加权动作池需要有效的动作列表。")
    actions = []
    seen = set()
    for index, row in enumerate(value["actions"], 1):
        if not isinstance(row, dict):
            raise ValueError(f"第 {index} 行不是动作条目。")
        action_id = row.get("action_id")
        if not isinstance(action_id, str) or not action_id.strip() or action_id in seen:
            raise ValueError(f"第 {index} 行的动作 ID 为空或重复。")
        seen.add(action_id)
        name = row.get("name")
        enabled = row.get("enabled")
        if not isinstance(name, str) or not name.strip() or not isinstance(enabled, bool):
            raise ValueError(f"第 {index} 行需要动作名称和启用状态。")
        weight = row.get("weight")
        if isinstance(weight, bool) or not isinstance(weight, (int, float)) or not 0 <= weight <= float_info.max:
            raise ValueError(f"第 {index} 行的权重必须是有限非负数。")
        if any(type(row.get(field)) is not int or not 0 <= row[field] <= MAX_TIME_MS for field in TIME_FIELDS):
            raise ValueError(f"第 {index} 行的冷却、按住和等待时间必须是有效的非负毫秒整数。")
        key, semantic = row.get("key", ""), row.get("semantic_action", "")
        if not isinstance(key, str) or not isinstance(semantic, str) or bool(key.strip()) == bool(semantic.strip()):
            raise ValueError(f"第 {index} 行请选择一个直接按键或一个语义动作。")
        condition = parse_spatial_condition(row.get("spatial_condition"))
        actions.append({
            "action_id": action_id, "name": name.strip(), "enabled": enabled, "weight": float(weight),
            "key": keyboard_key(key) if key.strip() else "",
            "semantic_action": SemanticControlAction.parse(semantic).value if semantic.strip() else "",
            **{field: row[field] for field in TIME_FIELDS},
            **({"spatial_condition": condition} if condition else {}),
        })
    return actions


def spatial_target_candidates(scene, now_ms, *, facing_hint=None):
    """Measure current targets after the existing navigation evidence admits the player."""
    admission = inspect_navigation_scene(scene, now_ms=now_ms, require_target_entity=False)
    if not admission["ok"]:
        return None
    player = scene["player"]["position"]
    facing = scene["player"].get("facing_x")
    if (facing_hint and facing_hint["identity"] == admission["identity"]
            and facing_hint["at_ms"] >= scene["player"].get("facing_observed_at_ms", 0)):
        facing = facing_hint["direction"]
    perception = scene["perception"]
    observation_id = (perception.get("observation_manifest") or {}).get("observation_id")
    records = {row.get("evidence_id"): row for row in perception["resolved_evidence"] if row.get("status") == "accepted"}
    result = []
    for entity in scene["entities"]:
        if entity.get("role") == "player" or entity.get("visible") is not True or entity.get("missing_frames", 0):
            continue
        if (entity.get("last_seen_observation_id") != observation_id if observation_id
                else str(entity.get("last_seen_frame_id")) != str(scene["frame_id"])):
            continue
        ids = entity.get("evidence_ids", [])
        if not entity.get("track_id") or not ids:
            continue
        position = entity.get("position") or {}
        if not all(type(position.get(axis)) in (int, float) and isfinite(position[axis]) for axis in ("x", "y")):
            continue
        if not all(
            evidence in records and records[evidence].get("semantic_role") == entity["role"]
            and records[evidence].get("entity_id") == entity["entity_id"]
            and records[evidence].get("coordinate_space") == scene["coordinate_space"]
            and records[evidence].get("resolved_position") == position
            and now_ms <= records[evidence].get("expires_at_monotonic", 0) * 1000
            and (records[evidence].get("observation_id") == observation_id if observation_id
                 else str(records[evidence].get("frame_id")) == str(scene["frame_id"]))
            for evidence in ids
        ):
            continue
        result.append({
            "track_id": entity["track_id"], "target_role": entity["role"], "frame_id": scene["frame_id"],
            "dx": position["x"] - player["x"], "dy": position["y"] - player["y"],
            "facing_x": facing, "identity": admission["identity"],
        })
    return result


def _spatial_window(action, targets):
    condition = action["spatial_condition"]
    roles = condition.get("target_roles", [])
    candidates = [target for target in targets if not roles or target["target_role"] in roles]
    if len(candidates) < condition.get("min_target_count", 1):
        return None, []
    minimum = condition.get("min_dx", 0.0)
    maximum = condition.get("max_dx")
    vertical = condition.get("max_abs_dy")
    envelopes = []
    for target in candidates:
        x, y = abs(target["dx"]), abs(target["dy"])
        x_error = minimum - x if x < minimum else max(0, x - maximum) if maximum is not None else 0
        y_error = max(0, y - vertical) if vertical is not None else 0
        direction = (1 if target["dx"] > 0 else -1) if x and condition.get("requires_facing") == "toward_target" else 0
        envelopes.append({
            **target, "action_id": action["action_id"], "min_dx": minimum, "max_dx": maximum, "max_abs_dy": vertical,
            "turn_direction": direction if direction != target["facing_x"] else 0,
            "required_facing_x": direction, "adjustment": x_error + y_error,
        })
    envelopes.sort(key=lambda row: (row["adjustment"], abs(row["dx"]) + abs(row["dy"]), row["track_id"]))
    closest = envelopes[0]
    return closest if closest["adjustment"] == 0 else None, envelopes


def select_action(actions, ready_at, now, *, choose=None, scene=None, spatial=None, facing_hint=None):
    """Return the selection and the eligibility facts observed at selection time."""
    eligible = [action for action in actions if action["enabled"] and action["weight"] > 0]
    remaining_ms = {
        action["action_id"]: ceil(max(0, ready_at.get(action["action_id"], now) - now) * 1000)
        for action in eligible
    }
    available = [action for action in eligible if not remaining_ms[action["action_id"]]]
    if spatial is not None:
        conditioned = [action for action in available if action.get("spatial_condition")]
        targets = spatial_target_candidates(scene, int(now * 1000), facing_hint=facing_hint) if conditioned else []
        admitted = {action["action_id"]: _spatial_window(action, targets) for action in conditioned} if targets else {}
        envelopes = [rows[0] for candidate, rows in admitted.values() if candidate is None and rows]
        envelopes.sort(key=lambda row: (row["adjustment"], row["action_id"], row["track_id"]))
        spatial["engagement_envelopes"] = envelopes
        available = [
            dict(action, spatial_target=admitted[action["action_id"]][0])
            if action.get("spatial_condition") else action
            for action in available
            if not action.get("spatial_condition") or admitted.get(action["action_id"], (None, []))[0] is not None
        ]
        spatial["status"] = ("ready" if available else "reposition_required" if envelopes else
                             "scene_unavailable" if targets is None else "no_target" if conditioned else
                             "cooldown" if remaining_ms else "no_available_action")
    weights = {action["action_id"]: action["weight"] for action in available}
    if not available:
        return None, weights, remaining_ms
    # Scaling preserves relative weights even if their unscaled sum exceeds float range.
    maximum = max(weights.values())
    return (choose or choices)(available, weights=[weight / maximum for weight in weights.values()])[0], weights, remaining_ms


def revalidate_spatial_action(action, scene, now_ms, *, after_turn=False):
    targets = spatial_target_candidates(scene, now_ms)
    if not targets:
        return False
    previous = action["spatial_target"]
    _, envelopes = _spatial_window(action, targets)
    return any(
        current["adjustment"] == 0 and current["track_id"] == previous["track_id"]
        and current["identity"] == previous["identity"] and current["required_facing_x"] == previous["required_facing_x"]
        and (not after_turn or current["frame_id"] != previous["frame_id"])
        for current in envelopes
    )
