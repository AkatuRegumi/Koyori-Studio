from __future__ import annotations

from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from time import monotonic
from typing import Any

from .run_history import RunHistory

STATE_MACHINE_SCHEMA_VERSION = "state_machine_v0_1"
MONITOR_SCOPE_SCHEMA_VERSION = "monitor_scope_v1"


def utc_timestamp_ms() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _as_dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, dict) else {}


def _normalize_id(value: Any, default: str = "") -> str:
    text = str(value or "").strip()
    return text or default


@dataclass
class StateTransitionRecord:
    sequence: int
    timestamp: str
    from_state: str
    to_state: str
    scope: str
    node_id: str = ""
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class MonitorScopeRecord:
    scope_id: str
    title: str = ""
    enabled: bool = True
    state_ids: list[str] = field(default_factory=list)
    watcher_ids: list[str] = field(default_factory=list)
    source_nodes: list[str] = field(default_factory=list)
    note: str = ""

    def is_active_for_state(self, state_id: str) -> bool:
        if not self.enabled:
            return False
        if not self.state_ids:
            return True
        return str(state_id or "") in {str(item) for item in self.state_ids}

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["schema_version"] = MONITOR_SCOPE_SCHEMA_VERSION
        return data


class StateMachineRuntime:
    """Small runtime-side state/scope tracker.

    V4.17.0 keeps this deliberately lightweight: it does not schedule background
    watchers and does not replace EventBus consumers.  It records current state,
    active scope, transition history, and the scope list that later MonitorScope
    and StateMachine work can consume.
    """

    def __init__(self, *, run_id: str = "", settings: dict[str, Any] | None = None,
                 history_limit: int | None = None) -> None:
        self.run_id = str(run_id or "")
        self.settings = dict(settings or {})
        sm = _as_dict(self.settings.get("state_machine"))
        self.enabled = bool(sm.get("enabled", self.settings.get("state_machine_enabled", True)))
        self.initial_state = _normalize_id(sm.get("initial_state", self.settings.get("initial_state", "default")), "default")
        self.current_state = self.initial_state
        self.default_scope = _normalize_id(sm.get("default_scope", self.settings.get("default_scope", "inline")), "inline")
        self.active_scope = self.default_scope
        self.phase_entered_monotonic = monotonic()
        self.transitions = RunHistory[StateTransitionRecord](history_limit)
        self._sequence = 0
        self.scopes = self._load_scopes(sm)

    def _load_scopes(self, sm_settings: dict[str, Any]) -> list[MonitorScopeRecord]:
        raw_scopes = _as_list(sm_settings.get("scopes", self.settings.get("monitor_scopes", [])))
        scopes: list[MonitorScopeRecord] = []
        for raw in raw_scopes:
            if not isinstance(raw, dict):
                continue
            scope_id = _normalize_id(raw.get("id", raw.get("scope_id", raw.get("name", ""))))
            if not scope_id:
                continue
            scopes.append(
                MonitorScopeRecord(
                    scope_id=scope_id,
                    title=str(raw.get("title", raw.get("name", scope_id)) or scope_id),
                    enabled=bool(raw.get("enabled", True)),
                    state_ids=[str(item) for item in _as_list(raw.get("state_ids", raw.get("states", [])))],
                    watcher_ids=[str(item) for item in _as_list(raw.get("watcher_ids", raw.get("watchers", [])))],
                    source_nodes=[str(item) for item in _as_list(raw.get("source_nodes", []))],
                    note=str(raw.get("note", "") or ""),
                )
            )
        if not scopes:
            scopes.append(MonitorScopeRecord(scope_id=self.default_scope, title=self.default_scope, enabled=True, state_ids=[]))
        return scopes

    def set_state(self, state_id: str, *, scope: str = "", node_id: str = "", reason: str = "") -> StateTransitionRecord:
        target_state = _normalize_id(state_id, self.current_state or self.initial_state or "default")
        target_scope = _normalize_id(scope, self.scope_for_state(target_state) or self.active_scope or self.default_scope)
        record = StateTransitionRecord(
            sequence=self._sequence,
            timestamp=utc_timestamp_ms(),
            from_state=str(self.current_state or ""),
            to_state=target_state,
            scope=target_scope,
            node_id=str(node_id or ""),
            reason=str(reason or ""),
        )
        self._sequence += 1
        self.current_state = target_state
        self.active_scope = target_scope
        self.phase_entered_monotonic = monotonic()
        self.transitions.append(record)
        return record

    def assert_state(self, expected_state: str) -> bool:
        expected = _normalize_id(expected_state)
        if not expected:
            return True
        return str(self.current_state) == expected

    def scope_for_state(self, state_id: str | None = None) -> str:
        state = str(state_id if state_id is not None else self.current_state or "")
        for scope in self.scopes:
            if scope.is_active_for_state(state):
                return scope.scope_id
        return self.default_scope

    def active_scope_record(self) -> dict[str, Any]:
        current = self.active_scope or self.scope_for_state()
        for scope in self.scopes:
            if scope.scope_id == current:
                return scope.to_dict()
        return MonitorScopeRecord(scope_id=current or self.default_scope, title=current or self.default_scope).to_dict()

    def admitted_monitor_scope(self) -> str:
        """Resolve the current named scope using its existing MonitorScope constraints."""
        if not self.enabled:
            return ""
        for scope in self.scopes:
            if scope.scope_id == self.active_scope:
                return self.active_scope if scope.is_active_for_state(self.current_state) else ""
        return self.active_scope

    @property
    def transition_count(self) -> int:
        return self._sequence

    def snapshot(self) -> dict[str, Any]:
        return {
            "schema_version": STATE_MACHINE_SCHEMA_VERSION,
            "run_id": self.run_id,
            "enabled": self.enabled,
            "initial_state": self.initial_state,
            "current_state": self.current_state,
            "default_scope": self.default_scope,
            "active_scope": self.active_scope,
            "active_scope_record": self.active_scope_record(),
            "transition_count": self.transition_count,
            "transitions": [item.to_dict() for item in self.transitions],
            **({"history_retention": self.transitions.retention()} if self.transitions.maxlen is not None else {}),
            "scopes": [scope.to_dict() for scope in self.scopes],
        }

    def monitor_scope_snapshot(self) -> dict[str, Any]:
        return {
            "schema_version": MONITOR_SCOPE_SCHEMA_VERSION,
            "run_id": self.run_id,
            "current_state": self.current_state,
            "active_scope": self.active_scope,
            "scope_count": len(self.scopes),
            "active_scope_record": self.active_scope_record(),
            "scopes": [scope.to_dict() for scope in self.scopes],
        }
