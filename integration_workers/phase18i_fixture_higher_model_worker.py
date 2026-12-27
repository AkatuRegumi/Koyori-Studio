from __future__ import annotations

from pathlib import Path
import sys

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

import json
from typing import Any, Mapping

from automation_studio.external_integration import (
    EXTERNAL_INTEGRATION_WORKER_REQUEST_SCHEMA,
    EXTERNAL_INTEGRATION_WORKER_RESULT_SCHEMA,
    EXTERNAL_OPERATION_DISCOVER,
    EXTERNAL_OPERATION_INVOKE,
    EXTERNAL_RESULT_INPUT_REQUIRED,
    EXTERNAL_RESULT_SUCCEEDED,
)
from automation_studio.resident_higher_model_resolution import HIGHER_MODEL_RESOLUTION_RESPONSE_SCHEMA


EXTERNAL_NAME = "higher.resolve"


def _goal_text(arguments: Mapping[str, Any]) -> str:
    request = arguments.get("request", {})
    if not isinstance(request, Mapping):
        return ""
    root_goal = request.get("root_goal", {})
    if not isinstance(root_goal, Mapping):
        return ""
    return str(root_goal.get("text", "") or "")


def _emit(envelope: Mapping[str, Any], *, ok: bool = True, result: Mapping[str, Any] | None = None,
          capabilities: list[dict[str, Any]] | None = None, error_code: str = "", detail: str = "") -> None:
    payload = {
        "schema": EXTERNAL_INTEGRATION_WORKER_RESULT_SCHEMA,
        "ok": bool(ok),
        "provider_id": str(envelope.get("provider_id", "") or ""),
        "adapter_id": str(envelope.get("adapter_id", "") or ""),
        "request_id": str(envelope.get("request_id", "") or ""),
        "operation": str(envelope.get("operation", "") or ""),
        "capabilities": list(capabilities or []),
        "resources": [],
        "result": dict(result or {}),
        "protocol_metadata": {"fixture": "phase18i-higher-model", "transport": "fixture-process"},
        "error_code": str(error_code or ""),
        "detail": str(detail or ""),
    }
    sys.stdout.write(json.dumps(payload, ensure_ascii=False, allow_nan=False))


def main() -> int:
    envelope = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    if not isinstance(envelope, Mapping) or envelope.get("schema") != EXTERNAL_INTEGRATION_WORKER_REQUEST_SCHEMA:
        return 2
    authority = envelope.get("authority_scope", {})
    if not isinstance(authority, Mapping) or any(bool(value) for value in authority.values()):
        return 3
    operation = str(envelope.get("operation", "") or "")
    if operation == EXTERNAL_OPERATION_DISCOVER:
        _emit(envelope, capabilities=[{
            "external_name": EXTERNAL_NAME,
            "display_name": "Phase18I deterministic higher model fixture",
            "description": "Read-only structured higher-model advisory fixture.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "model_id": {"type": "string"},
                    "request": {"type": "object"},
                },
                "required": ["model_id", "request"],
                "additionalProperties": False,
            },
            "output_schema": {"type": "object"},
            "annotations": {"fixture": True, "read_only": True},
        }])
        return 0
    if operation != EXTERNAL_OPERATION_INVOKE:
        _emit(envelope, ok=False, error_code="FIXTURE_OPERATION_UNKNOWN", detail=operation)
        return 0
    payload = envelope.get("payload", {})
    if not isinstance(payload, Mapping) or payload.get("external_name") != EXTERNAL_NAME:
        _emit(envelope, ok=False, error_code="FIXTURE_CAPABILITY_UNKNOWN")
        return 0
    arguments = payload.get("arguments", {})
    if not isinstance(arguments, Mapping):
        _emit(envelope, ok=False, error_code="FIXTURE_ARGUMENTS_INVALID")
        return 0
    goal = _goal_text(arguments)
    if "NEED_INPUT" in goal:
        _emit(envelope, result={
            "status": EXTERNAL_RESULT_INPUT_REQUIRED,
            "content": [],
            "structured_content": {},
            "is_error": False,
            "input_required": {
                "message": "Fixture requests additional user input.",
                "input_schema": {"type": "object", "properties": {"answer": {"type": "string"}}},
                "continuation_state": "fixture",
            },
            "error_code": "",
            "detail": "",
        })
        return 0
    if "MALFORMED" in goal:
        structured = {"schema": HIGHER_MODEL_RESOLUTION_RESPONSE_SCHEMA, "summary": "missing required fields"}
    elif "FORCE_HUMAN" in goal:
        structured = {
            "schema": HIGHER_MODEL_RESOLUTION_RESPONSE_SCHEMA,
            "summary": "The external advisor cannot resolve this safely without a human.",
            "recommendations": ["Escalate to a human operator."],
            "suggested_capability_ids": [],
            "confidence": 0.98,
            "resolution_possible": False,
            "requires_human": True,
        }
    else:
        structured = {
            "schema": HIGHER_MODEL_RESOLUTION_RESPONSE_SCHEMA,
            "summary": "Use the already-approved deterministic diagnostic capability.",
            "recommendations": ["Continue through the normal Resident self-authoring path."],
            "suggested_capability_ids": ["core.log"],
            "confidence": 0.95,
            "resolution_possible": True,
            "requires_human": False,
        }
    _emit(envelope, result={
        "status": EXTERNAL_RESULT_SUCCEEDED,
        "content": [{"type": "text", "text": json.dumps(structured, ensure_ascii=False)}],
        "structured_content": structured,
        "is_error": False,
        "error_code": "",
        "detail": "",
    })
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
