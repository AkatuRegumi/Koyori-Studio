from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from automation_studio.runtime_interaction_diagnostics import interaction_diagnostics


INPUT_OWNERSHIP_SCHEMA = "input_ownership_v0_1"
INPUT_OWNERSHIP_CONTRACT = "single_owner_exclusive_keyboard_mouse_release_all_v0_2"
INPUT_OWNERSHIP_TRACE_RETENTION_CAPACITY = 2048


@dataclass(frozen=True)
class InputOwnershipEvent:
    event: str
    owner: str
    key: str = ""
    exclusive_group: str = ""
    reason: str = ""
    held_keys: tuple[str, ...] = field(default_factory=tuple)
    held_mouse_buttons: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        return {
            "event": self.event,
            "owner": self.owner,
            "key": self.key,
            "exclusive_group": self.exclusive_group,
            "reason": self.reason,
            "held_keys": list(self.held_keys),
            "held_mouse_buttons": list(self.held_mouse_buttons),
        }


@dataclass
class InputOwnership:
    """Backend-neutral input lease and held-key bookkeeping.

    The object never sends input.  It only enforces one owner, rejects two
    concurrently held keys from the same non-empty exclusive group, and makes
    terminal cleanup observable.
    """

    current_owner: str | None = None
    held_keys: set[str] = field(default_factory=set)
    key_groups: dict[str, str] = field(default_factory=dict)
    held_mouse_buttons: set[str] = field(default_factory=set)
    trace: list[InputOwnershipEvent] = field(default_factory=list)
    trace_capacity: int = INPUT_OWNERSHIP_TRACE_RETENTION_CAPACITY
    trace_event_count: int = 0
    trace_dropped_count: int = 0

    def _record(
        self,
        event: str,
        owner: str,
        *,
        key: str = "",
        exclusive_group: str = "",
        reason: str = "",
    ) -> None:
        interaction_diagnostics.ownership(event, owner, key, self.held_keys, self.held_mouse_buttons, reason)
        self.trace_event_count += 1
        self.trace.append(
            InputOwnershipEvent(
                event=str(event),
                owner=str(owner),
                key=str(key),
                exclusive_group=str(exclusive_group),
                reason=str(reason),
                held_keys=tuple(sorted(self.held_keys)),
                held_mouse_buttons=tuple(sorted(self.held_mouse_buttons)),
            )
        )
        capacity = max(32, int(self.trace_capacity or INPUT_OWNERSHIP_TRACE_RETENTION_CAPACITY))
        overflow = len(self.trace) - capacity
        if overflow > 0:
            del self.trace[:overflow]
            self.trace_dropped_count += overflow

    def acquire(self, owner: str) -> bool:
        owner = str(owner or "").strip()
        if not owner:
            self._record("reject", "", reason="input_owner_required")
            return False
        if self.current_owner is None:
            self.current_owner = owner
            self._record("acquire", owner, reason="input_lease_acquired")
            return True
        if self.current_owner == owner:
            self._record("acquire", owner, reason="input_lease_already_owned")
            return True
        self._record("reject", owner, reason=f"input_owner_conflict:{self.current_owner}")
        return False

    def key_down(self, owner: str, key: str, *, exclusive_group: str = "") -> bool:
        owner = str(owner or "").strip()
        key = str(key or "").strip().lower()
        exclusive_group = str(exclusive_group or "").strip()
        if not key:
            self._record("reject", owner, reason="input_key_required")
            return False
        if not self.acquire(owner):
            return False
        if key in self.held_keys:
            self._record(
                "key_down",
                owner,
                key=key,
                exclusive_group=exclusive_group,
                reason="key_already_held",
            )
            return True
        if exclusive_group:
            conflicting = sorted(
                held
                for held in self.held_keys
                if self.key_groups.get(held, "") == exclusive_group and held != key
            )
            if conflicting:
                self._record(
                    "reject",
                    owner,
                    key=key,
                    exclusive_group=exclusive_group,
                    reason=f"exclusive_group_conflict:{','.join(conflicting)}",
                )
                return False
        self.held_keys.add(key)
        self.key_groups[key] = exclusive_group
        self._record(
            "key_down",
            owner,
            key=key,
            exclusive_group=exclusive_group,
            reason="key_state_applied",
        )
        return True

    def key_up(self, owner: str, key: str, *, reason: str = "key_state_released") -> bool:
        owner = str(owner or "").strip()
        key = str(key or "").strip().lower()
        if self.current_owner is not None and self.current_owner != owner:
            self._record("reject", owner, key=key, reason=f"input_owner_conflict:{self.current_owner}")
            return False
        group = self.key_groups.pop(key, "")
        self.held_keys.discard(key)
        self._record("key_up", owner, key=key, exclusive_group=group, reason=reason)
        if not self.held_keys and not self.held_mouse_buttons and self.current_owner == owner:
            self.current_owner = None
            self._record("release_owner", owner, reason="all_inputs_released")
        return True


    def mouse_down(self, owner: str, button: str) -> bool:
        owner = str(owner or "").strip()
        button = str(button or "left").strip().lower()
        if button not in {"left", "right", "middle", "x1", "x2"}:
            self._record("reject", owner, key=button, reason="unsupported_mouse_button")
            return False
        if not self.acquire(owner):
            return False
        if button in self.held_mouse_buttons:
            self._record("mouse_down", owner, key=button, reason="mouse_button_already_held")
            return True
        self.held_mouse_buttons.add(button)
        self._record("mouse_down", owner, key=button, reason="mouse_button_state_applied")
        return True

    def mouse_up(self, owner: str, button: str, *, reason: str = "mouse_button_released") -> bool:
        owner = str(owner or "").strip()
        button = str(button or "left").strip().lower()
        if self.current_owner is not None and self.current_owner != owner:
            self._record("reject", owner, key=button, reason=f"input_owner_conflict:{self.current_owner}")
            return False
        self.held_mouse_buttons.discard(button)
        self._record("mouse_up", owner, key=button, reason=reason)
        if not self.held_keys and not self.held_mouse_buttons and self.current_owner == owner:
            self.current_owner = None
            self._record("release_owner", owner, reason="all_inputs_released")
        return True

    def release_owner(self, owner: str, reason: str) -> bool:
        owner = str(owner or "").strip()
        if self.current_owner is not None and self.current_owner != owner:
            self._record("reject", owner, reason=f"input_owner_conflict:{self.current_owner}")
            return False
        for key in sorted(self.held_keys):
            group = self.key_groups.get(key, "")
            self._record("key_up", owner, key=key, exclusive_group=group, reason=reason)
        self.held_keys.clear()
        self.key_groups.clear()
        for button in sorted(self.held_mouse_buttons):
            self._record("mouse_up", owner, key=button, reason=reason)
        self.held_mouse_buttons.clear()
        if self.current_owner == owner:
            self.current_owner = None
        self._record("release_owner", owner, reason=reason)
        return True

    def release_all(self, reason: str = "emergency_release_all") -> None:
        owner = self.current_owner or "system"
        for key in sorted(self.held_keys):
            self._record(
                "key_up",
                owner,
                key=key,
                exclusive_group=self.key_groups.get(key, ""),
                reason=reason,
            )
        self.held_keys.clear()
        self.key_groups.clear()
        for button in sorted(self.held_mouse_buttons):
            self._record("mouse_up", owner, key=button, reason=reason)
        self.held_mouse_buttons.clear()
        self.current_owner = None
        self._record("release_all", owner, reason=reason)

    @property
    def clean(self) -> bool:
        return self.current_owner is None and not self.held_keys and not self.key_groups and not self.held_mouse_buttons

    def trace_dicts(self) -> list[dict[str, Any]]:
        return [item.to_dict() for item in self.trace]

    def trace_retention(self) -> dict[str, Any]:
        return {
            "contract": "input_ownership_bounded_recent_trace_terminal_state_retained_v0_1",
            "lifetime_event_count": int(self.trace_event_count),
            "retained_event_count": len(self.trace),
            "dropped_event_count": int(self.trace_dropped_count),
            "retention_capacity": max(32, int(self.trace_capacity or INPUT_OWNERSHIP_TRACE_RETENTION_CAPACITY)),
            "bounded": True,
            "terminal_state_clean": self.clean,
        }


__all__ = [
    "INPUT_OWNERSHIP_SCHEMA",
    "INPUT_OWNERSHIP_CONTRACT",
    "INPUT_OWNERSHIP_TRACE_RETENTION_CAPACITY",
    "InputOwnership",
    "InputOwnershipEvent",
]
