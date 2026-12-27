from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

CONTROLLER_TASK_OP = "controller_task"
CONTROLLER_TASK_RUNTIME_CONTRACT = "runner_managed_controller_task_v0_1"
CONTROLLER_TASK_RESULT_SCHEMA = "runtime_controller_task_result_v0_1"


@dataclass
class RuntimeControllerTaskResult:
    """Generic result returned by a Runner-managed ControllerTask executor.

    The Runner owns task admission, waiting, result routing and RuntimeEvent
    publication.  The injected executor owns only one controller instance and
    must return after that instance reaches a terminal state.
    """

    ok: bool
    outcome: str
    detail: str = ""
    controller_result: dict[str, Any] = field(default_factory=dict)
    diagnostics: dict[str, Any] = field(default_factory=dict)
    schema_version: str = CONTROLLER_TASK_RESULT_SCHEMA
    contract: str = CONTROLLER_TASK_RUNTIME_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["ok"] = bool(self.ok)
        payload["outcome"] = str(self.outcome or "failure")
        payload["detail"] = str(self.detail or "")
        payload["controller_result"] = dict(self.controller_result or {})
        payload["diagnostics"] = dict(self.diagnostics or {})
        return payload


def normalize_controller_task_result(value: Any) -> RuntimeControllerTaskResult:
    if isinstance(value, RuntimeControllerTaskResult):
        return value
    if isinstance(value, dict):
        return RuntimeControllerTaskResult(
            ok=bool(value.get("ok", False)),
            outcome=str(value.get("outcome", "success" if value.get("ok") else "failure") or "failure"),
            detail=str(value.get("detail", value.get("reason", "")) or ""),
            controller_result=dict(value.get("controller_result", value.get("result", {})) or {}),
            diagnostics=dict(value.get("diagnostics", {}) or {}),
            schema_version=str(value.get("schema_version", CONTROLLER_TASK_RESULT_SCHEMA) or CONTROLLER_TASK_RESULT_SCHEMA),
            contract=str(value.get("contract", CONTROLLER_TASK_RUNTIME_CONTRACT) or CONTROLLER_TASK_RUNTIME_CONTRACT),
        )
    raise TypeError(f"unsupported ControllerTask result type: {type(value).__name__}")


__all__ = [
    "CONTROLLER_TASK_OP",
    "CONTROLLER_TASK_RUNTIME_CONTRACT",
    "CONTROLLER_TASK_RESULT_SCHEMA",
    "RuntimeControllerTaskResult",
    "normalize_controller_task_result",
]
