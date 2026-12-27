from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
import re
from typing import Any, Iterable


GAME_CONTROL_PROFILE_SCHEMA = "game_control_profile_v0_1"
GAME_CONTROL_PROFILE_RESOURCE_TYPE = "game_control_profile"
MOUSE_BUTTON_BINDINGS = ("left", "right", "middle", "x1", "x2")
MOUSE_WHEEL_BINDINGS = ("wheel_up", "wheel_down")


class NamedSemanticControlAction(str):
    """A profile-declared behavior ID, not an input permission or new movement axis."""

    def __new__(cls, value: str) -> "NamedSemanticControlAction":
        if not re.fullmatch(r"[a-z][a-z0-9_.-]{0,63}", value) or value.startswith("move_"):
            raise ValueError(f"unsupported semantic action id: {value!r}")
        return str.__new__(cls, value)

    @property
    def value(self) -> str:
        # Existing input drivers and receipts consume .value for built-in actions.
        return str(self)


class SemanticControlAction(str, Enum):
    """Stable semantic actions emitted by controllers.

    Controllers depend on these names, never on physical keyboard bindings.
    """

    MOVE_UP = "move_up"
    MOVE_DOWN = "move_down"
    MOVE_LEFT = "move_left"
    MOVE_RIGHT = "move_right"
    ATTACK = "attack"
    INTERACT = "interact"
    DODGE = "dodge"
    OPEN_INVENTORY = "open_inventory"
    OPEN_MENU = "open_menu"
    USE_POTION = "use_potion"

    @classmethod
    def parse(cls, value: str | "SemanticControlAction" | NamedSemanticControlAction) -> "SemanticControlAction | NamedSemanticControlAction":
        if isinstance(value, cls):
            return value
        normalized = str(value or "").strip().lower()
        try:
            return cls(normalized)
        except ValueError:
            return NamedSemanticControlAction(normalized)


@dataclass(frozen=True)
class ControlBinding:
    semantic_action: SemanticControlAction | NamedSemanticControlAction
    device_type: str
    binding: str
    action_mode: str = "hold"
    modifiers: tuple[str, ...] = field(default_factory=tuple)
    exclusive_group: str = ""
    simultaneous_allowed: bool = True
    release_policy: str = "explicit"
    displacement_mode: str = "none"

    def __post_init__(self) -> None:
        object.__setattr__(self, "semantic_action", SemanticControlAction.parse(self.semantic_action))
        object.__setattr__(self, "device_type", str(self.device_type or "").strip().lower())
        object.__setattr__(self, "binding", str(self.binding or "").strip().lower())
        object.__setattr__(self, "action_mode", str(self.action_mode or "hold").strip().lower())
        object.__setattr__(self, "modifiers", tuple(str(item).strip().lower() for item in self.modifiers if str(item).strip()))
        object.__setattr__(self, "exclusive_group", str(self.exclusive_group or "").strip())
        object.__setattr__(self, "release_policy", str(self.release_policy or "explicit").strip().lower())
        if self.device_type not in {"keyboard", "mouse"}:
            raise ValueError(f"unsupported device_type: {self.device_type}")
        if not self.binding:
            raise ValueError(f"binding is required for {self.semantic_action.value}")
        if self.action_mode not in {"hold", "press", "toggle"}:
            raise ValueError(f"unsupported action_mode: {self.action_mode}")
        if self.release_policy not in {"explicit", "after_press", "controller_terminal"}:
            raise ValueError(f"unsupported release_policy: {self.release_policy}")
        if self.displacement_mode not in {'none', 'relocation'}:
            raise ValueError('unsupported displacement_mode')
        if self.device_type == "mouse":
            if self.semantic_action.value.startswith("move_"):
                raise ValueError("movement axes require keyboard bindings")
            if self.binding not in (*MOUSE_BUTTON_BINDINGS, *MOUSE_WHEEL_BINDINGS):
                raise ValueError(f"unsupported mouse binding: {self.binding}")
            if self.action_mode == "toggle" or (self.binding in MOUSE_WHEEL_BINDINGS and self.action_mode != "press"):
                raise ValueError(f"unsupported mouse action_mode: {self.binding}/{self.action_mode}")

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["semantic_action"] = self.semantic_action.value
        data["modifiers"] = list(self.modifiers)
        if self.displacement_mode == 'none':
            data.pop('displacement_mode')
        return data


@dataclass(frozen=True)
class GameControlProfile:
    profile_id: str
    bindings: tuple[ControlBinding, ...]
    display_name: str = ""
    schema_version: str = GAME_CONTROL_PROFILE_SCHEMA
    world_movement: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "profile_id", str(self.profile_id or "").strip())
        object.__setattr__(self, "display_name", str(self.display_name or self.profile_id).strip())
        object.__setattr__(self, "bindings", tuple(self.bindings))
        if not self.profile_id:
            raise ValueError("profile_id is required")
        actions = [item.semantic_action for item in self.bindings]
        if len(actions) != len(set(actions)):
            raise ValueError("duplicate semantic_action bindings are not allowed")
        if self.world_movement:
            from automation_studio.position_reference import coordinate_reference
            keys = {"positive_x", "negative_x", "positive_y", "negative_y"}
            if set(self.world_movement) != keys | {"coordinate_reference"}:
                raise ValueError("WORLD_MOVEMENT_MAPPING_FIELDS_REQUIRED")
            coordinate_reference("world", self.world_movement["coordinate_reference"])
            directions = {k: SemanticControlAction.parse(self.world_movement[k]) for k in keys}
            pairs = [{SemanticControlAction.MOVE_LEFT, SemanticControlAction.MOVE_RIGHT},
                     {SemanticControlAction.MOVE_UP, SemanticControlAction.MOVE_DOWN}]
            x = {directions["positive_x"], directions["negative_x"]}
            y = {directions["positive_y"], directions["negative_y"]}
            if x not in pairs or y not in pairs or x == y:
                raise ValueError("WORLD_MOVEMENT_MAPPING_MUST_BE_ORTHOGONAL_OPPOSITE_PAIRS")

    def movement_axes(self, coordinate_space: str, reference=None) -> tuple[SemanticControlAction, ...]:
        if coordinate_space == "world":
            from automation_studio.position_reference import coordinate_reference
            if not self.world_movement:
                raise ValueError("WORLD_MOVEMENT_MAPPING_REQUIRED")
            if coordinate_reference("world", reference) != self.world_movement["coordinate_reference"]:
                raise ValueError("WORLD_MOVEMENT_REFERENCE_MISMATCH")
            return tuple(SemanticControlAction.parse(self.world_movement[k])
                         for k in ("positive_x", "negative_x", "positive_y", "negative_y"))
        return (SemanticControlAction.MOVE_RIGHT, SemanticControlAction.MOVE_LEFT,
                SemanticControlAction.MOVE_DOWN, SemanticControlAction.MOVE_UP)

    def resolve(self, action: str | SemanticControlAction) -> ControlBinding:
        semantic = SemanticControlAction.parse(action)
        for binding in self.bindings:
            if binding.semantic_action == semantic:
                return binding
        raise KeyError(f"semantic action is not bound: {semantic.value}")

    def has_action(self, action: str | SemanticControlAction) -> bool:
        try:
            self.resolve(action)
        except (KeyError, ValueError):
            return False
        return True

    def resolve_movement_group(self, actions: Iterable[str | SemanticControlAction]) -> tuple[ControlBinding, ...]:
        """Resolve one axis or an orthogonal pair; never infer physical keys."""
        values = tuple(SemanticControlAction.parse(a) for a in actions)
        directions = {SemanticControlAction.MOVE_LEFT, SemanticControlAction.MOVE_RIGHT,
                      SemanticControlAction.MOVE_UP, SemanticControlAction.MOVE_DOWN}
        if any(value not in directions for value in values):
            raise ValueError("MOVEMENT_GROUP_ONLY_STRUCTURAL_DIRECTIONS")
        if not 1 <= len(values) <= 2 or len(set(values)) != len(values):
            raise ValueError("MOVEMENT_GROUP_REQUIRES_ONE_AXIS_OR_ORTHOGONAL_PAIR")
        bindings = tuple(self.resolve(a) for a in values)
        if len(values) == 2:
            horizontal = {SemanticControlAction.MOVE_LEFT, SemanticControlAction.MOVE_RIGHT}
            vertical = {SemanticControlAction.MOVE_UP, SemanticControlAction.MOVE_DOWN}
            if len(set(values) & horizontal) != 1 or len(set(values) & vertical) != 1:
                raise ValueError("MOVEMENT_GROUP_AXES_MUST_BE_ORTHOGONAL")
            if (any(b.action_mode != "hold" or b.modifiers or not b.simultaneous_allowed for b in bindings)
                    or bindings[0].binding == bindings[1].binding
                    or (bindings[0].exclusive_group and bindings[0].exclusive_group == bindings[1].exclusive_group)):
                raise ValueError("MOVEMENT_GROUP_BINDINGS_NOT_SIMULTANEOUS")
        return bindings

    def validate_required(self, actions: Iterable[str | SemanticControlAction]) -> tuple[bool, list[str]]:
        missing: list[str] = []
        for action in actions:
            semantic = SemanticControlAction.parse(action)
            if not self.has_action(semantic):
                missing.append(semantic.value)
        return not missing, missing

    def resolve_move_action_composition(self, movement, action) -> tuple[ControlBinding, ...]:
        """One bounded press alongside one/two movement holds, with distinct keys."""
        moves = self.resolve_movement_group(movement)
        extra = self.resolve(action)
        if any(not b.semantic_action.value.startswith('move_') or b.action_mode != 'hold' for b in moves):
            raise ValueError('COMPOSITION_REQUIRES_MOVEMENT_HOLDS')
        if (extra.device_type != "keyboard" or extra.semantic_action.value.startswith('move_') or extra.action_mode != 'press'
                or extra.release_policy not in {'explicit', 'after_press'}):
            raise ValueError('COMPOSITION_REQUIRES_INDEPENDENT_PRESS')
        bindings = (*moves, extra)
        groups = [b.exclusive_group for b in bindings if b.exclusive_group]
        if (any(not b.simultaneous_allowed or b.modifiers for b in bindings)
                or len({b.binding for b in bindings}) != len(bindings)
                or len(set(groups)) != len(groups)):
            raise ValueError('COMPOSITION_BINDINGS_CONFLICT')
        return bindings

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "profile_id": self.profile_id,
            "display_name": self.display_name,
            "bindings": [item.to_dict() for item in self.bindings],
            **({"world_movement": dict(self.world_movement)} if self.world_movement else {}),
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "GameControlProfile":
        bindings_raw = payload.get("bindings") if isinstance(payload.get("bindings"), list) else []
        bindings = tuple(
            ControlBinding(
                semantic_action=SemanticControlAction.parse(item.get("semantic_action", "")),
                device_type=str(item.get("device_type", "keyboard")),
                binding=str(item.get("binding", "")),
                action_mode=str(item.get("action_mode", "hold")),
                modifiers=tuple(item.get("modifiers") or ()),
                exclusive_group=str(item.get("exclusive_group", "")),
                simultaneous_allowed=bool(item.get("simultaneous_allowed", True)),
                release_policy=str(item.get("release_policy", "explicit")),
                displacement_mode=str(item.get('displacement_mode', 'none')),
            )
            for item in bindings_raw
            if isinstance(item, dict)
        )
        return cls(
            profile_id=str(payload.get("profile_id", "")),
            display_name=str(payload.get("display_name", "")),
            schema_version=str(payload.get("schema_version", GAME_CONTROL_PROFILE_SCHEMA)),
            bindings=bindings,
            world_movement=dict(payload.get("world_movement", {}) or {}),
        )


def semantic_pulse_binding_actions(binding: ControlBinding) -> set[str]:
    if binding.device_type == "mouse":
        if binding.binding in MOUSE_WHEEL_BINDINGS:
            return {"mouse_scroll"}
        return {"mouse_down", "mouse_up"} if binding.action_mode == "hold" else {"mouse_click"}
    return {"key_down", "key_up"} if binding.action_mode == "hold" else {"key_press"}


def default_wasd_game_control_profile() -> GameControlProfile:
    return GameControlProfile(
        profile_id="default_wasd_keyboard",
        display_name="Default WASD Keyboard",
        bindings=(
            ControlBinding(SemanticControlAction.MOVE_UP, "keyboard", "w", exclusive_group="vertical_move"),
            ControlBinding(SemanticControlAction.MOVE_DOWN, "keyboard", "s", exclusive_group="vertical_move"),
            ControlBinding(SemanticControlAction.MOVE_LEFT, "keyboard", "a", exclusive_group="horizontal_move"),
            ControlBinding(SemanticControlAction.MOVE_RIGHT, "keyboard", "d", exclusive_group="horizontal_move"),
            ControlBinding(SemanticControlAction.ATTACK, "keyboard", "j", action_mode="press", release_policy="after_press"),
            ControlBinding(SemanticControlAction.INTERACT, "keyboard", "e", action_mode="press", release_policy="after_press"),
            ControlBinding(SemanticControlAction.DODGE, "keyboard", "space", action_mode="press", release_policy="after_press"),
            ControlBinding(SemanticControlAction.OPEN_INVENTORY, "keyboard", "i", action_mode="press", release_policy="after_press"),
            ControlBinding(SemanticControlAction.OPEN_MENU, "keyboard", "esc", action_mode="press", release_policy="after_press"),
            ControlBinding(SemanticControlAction.USE_POTION, "keyboard", "h", action_mode="press", release_policy="after_press"),
        ),
    )


__all__ = [
    "GAME_CONTROL_PROFILE_SCHEMA",
    "GAME_CONTROL_PROFILE_RESOURCE_TYPE",
    "ControlBinding",
    "GameControlProfile",
    "SemanticControlAction",
    "NamedSemanticControlAction",
    "default_wasd_game_control_profile",
]
