from __future__ import annotations

from pathlib import Path
import sys

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

"""Protocol-neutral external-agent fixture used only by Phase18J unit tests."""

import json
from typing import Any, Mapping

from automation_studio.external_agent_collaboration import (
    EXTERNAL_AGENT_COLLABORATION_RESPONSE_SCHEMA,
    EXTERNAL_AGENT_STATUS_ADVICE_AVAILABLE,
    EXTERNAL_AGENT_STATUS_HUMAN_REQUIRED,
)
from automation_studio.external_integration import (
    EXTERNAL_INTEGRATION_WORKER_REQUEST_SCHEMA,
    EXTERNAL_INTEGRATION_WORKER_RESULT_SCHEMA,
    EXTERNAL_OPERATION_DISCOVER,
    EXTERNAL_OPERATION_INVOKE,
    EXTERNAL_RESULT_INPUT_REQUIRED,
    EXTERNAL_RESULT_SUCCEEDED,
)


def emit(envelope: Mapping[str, Any], *, ok: bool, capabilities=None, result=None, error_code: str = "", detail: str = "") -> None:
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
        "protocol_metadata": {"protocol": "fixture", "phase": "18J"},
        "error_code": error_code,
        "detail": detail,
    }
    sys.stdout.write(json.dumps(payload, ensure_ascii=False, allow_nan=False))


def response(status: str, *, summary: str, human: bool) -> dict[str, Any]:
    return {
        "schema": EXTERNAL_AGENT_COLLABORATION_RESPONSE_SCHEMA,
        "status": status,
        "summary": summary,
        "recommendations": ["Keep the result advisory-only."],
        "suggested_capability_ids": ["core.log"] if not human else [],
        "evidence_requests": ["Provide a fresh SceneState if acting later."],
        "confidence": 0.96,
        "requires_human": human,
    }


def main() -> int:
    envelope = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    if not isinstance(envelope, Mapping) or envelope.get("schema") != EXTERNAL_INTEGRATION_WORKER_REQUEST_SCHEMA:
        return 2
    operation = str(envelope.get("operation", "") or "")
    if operation == EXTERNAL_OPERATION_DISCOVER:
        emit(envelope, ok=True, capabilities=[{
            "external_name": "agent.collaborate",
            "display_name": "Fixture External Agent Collaborator",
            "description": "Returns one bounded structured advisory collaboration packet.",
            "input_schema": {"type": "object"},
            "output_schema": {"type": "object"},
            "annotations": {"readOnlyHint": True},
        }])
        return 0
    if operation != EXTERNAL_OPERATION_INVOKE:
        emit(envelope, ok=False, error_code="FIXTURE_OPERATION_UNSUPPORTED")
        return 0
    payload = envelope.get("payload", {})
    args = payload.get("arguments", {}) if isinstance(payload, Mapping) else {}
    request = args.get("request", {}) if isinstance(args, Mapping) else {}
    goal_text = str(request.get("goal_text", "") or "") if isinstance(request, Mapping) else ""
    if "NEED_INPUT" in goal_text:
        emit(envelope, ok=True, result={
            "status": EXTERNAL_RESULT_INPUT_REQUIRED,
            "content": [],
            "structured_content": {},
            "is_error": False,
            "input_required": {
                "message": "Need one human decision.",
                "input_schema": {"type": "object", "properties": {"choice": {"type": "string"}}},
                "continuation_state": "fixture-state-not-resumed",
            },
        })
        return 0
    human = "FORCE_HUMAN" in goal_text
    emit(envelope, ok=True, result={
        "status": EXTERNAL_RESULT_SUCCEEDED,
        "content": [],
        "structured_content": response(
            EXTERNAL_AGENT_STATUS_HUMAN_REQUIRED if human else EXTERNAL_AGENT_STATUS_ADVICE_AVAILABLE,
            summary="Human intervention is required." if human else "External agent produced one structured advisory packet.",
            human=human,
        ),
        "is_error": False,
        "error_code": "",
        "detail": "",
    })
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
