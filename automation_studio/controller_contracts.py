from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any


CONTROLLER_RESULT_SCHEMA = "controller_result_v0_1"


class ControllerStatus(str, Enum):
    CREATED = "CREATED"
    STARTING = "STARTING"
    RUNNING = "RUNNING"
    PAUSED = "PAUSED"
    STOPPING = "STOPPING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"

    @property
    def terminal(self) -> bool:
        return self in {self.COMPLETED, self.FAILED, self.CANCELLED}


@dataclass(frozen=True)
class ControllerEvent:
    sequence: int
    event_type: str
    status: ControllerStatus
    reason: str
    frame_id: int | None = None
    data: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["status"] = self.status.value
        return payload


@dataclass
class ControllerResult:
    controller_id: str
    status: ControllerStatus
    ok: bool
    outcome: str
    reason: str
    ticks: int = 0
    start_distance: float | None = None
    final_distance: float | None = None
    input_clean: bool = True
    real_input: bool = False
    receipts: list[dict[str, Any]] = field(default_factory=list)
    events: list[ControllerEvent] = field(default_factory=list)
    diagnostics: dict[str, Any] = field(default_factory=dict)
    schema_version: str = CONTROLLER_RESULT_SCHEMA

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "controller_id": self.controller_id,
            "status": self.status.value,
            "ok": bool(self.ok),
            "outcome": self.outcome,
            "reason": self.reason,
            "ticks": int(self.ticks),
            "start_distance": self.start_distance,
            "final_distance": self.final_distance,
            "input_clean": bool(self.input_clean),
            "real_input": bool(self.real_input),
            "receipts": list(self.receipts),
            "events": [item.to_dict() for item in self.events],
            "diagnostics": dict(self.diagnostics),
        }


__all__ = [
    "CONTROLLER_RESULT_SCHEMA",
    "ControllerEvent",
    "ControllerResult",
    "ControllerStatus",
]
