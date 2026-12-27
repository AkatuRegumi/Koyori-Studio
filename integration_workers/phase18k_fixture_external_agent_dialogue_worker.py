from __future__ import annotations

from pathlib import Path
import sys

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

"""Protocol-neutral two-turn external-agent fixture for Phase18K tests."""

import json
from typing import Any, Mapping

from automation_studio.external_agent_bounded_dialogue import (
    EXTERNAL_AGENT_DIALOGUE_ADVICE,
    EXTERNAL_AGENT_DIALOGUE_FOLLOWUP,
    EXTERNAL_AGENT_DIALOGUE_HUMAN,
    EXTERNAL_AGENT_DIALOGUE_RESPONSE_SCHEMA,
)
from automation_studio.external_integration import (
    EXTERNAL_INTEGRATION_WORKER_REQUEST_SCHEMA,
    EXTERNAL_INTEGRATION_WORKER_RESULT_SCHEMA,
    EXTERNAL_OPERATION_DISCOVER,
    EXTERNAL_OPERATION_INVOKE,
    EXTERNAL_RESULT_SUCCEEDED,
)


def _emit(envelope: Mapping[str, Any], *, ok: bool, capabilities=None, result=None, error_code: str = "", detail: str = "") -> None:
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
        "protocol_metadata": {"protocol": "fixture", "phase": "18K"},
        "error_code": error_code,
        "detail": detail,
    }
    sys.stdout.write(json.dumps(payload, ensure_ascii=False, allow_nan=False))


def _response(status: str, *, summary: str, followup_prompt: str = "", human: bool = False) -> dict[str, Any]:
    return {
        "schema": EXTERNAL_AGENT_DIALOGUE_RESPONSE_SCHEMA,
        "status": status,
        "summary": summary,
        "recommendations": ([] if status == EXTERNAL_AGENT_DIALOGUE_FOLLOWUP else ["Keep the result advisory-only."]),
        "suggested_capability_ids": ([] if human else ["core.log"]),
        "evidence_requests": (["Provide one fresh bounded evidence object."] if status == EXTERNAL_AGENT_DIALOGUE_FOLLOWUP else []),
        "followup_prompt": followup_prompt,
        "confidence": 0.96,
        "requires_human": human,
    }


def main() -> int:
    envelope = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    if not isinstance(envelope, Mapping) or envelope.get("schema") != EXTERNAL_INTEGRATION_WORKER_REQUEST_SCHEMA:
        return 2
    operation = str(envelope.get("operation", "") or "")
    if operation == EXTERNAL_OPERATION_DISCOVER:
        _emit(envelope, ok=True, capabilities=[{
            "external_name": "agent.dialogue",
            "display_name": "Fixture Bounded External Agent Dialogue",
            "description": "At most two explicit advisory turns; no execution authority.",
            "input_schema": {"type": "object"},
            "output_schema": {"type": "object"},
            "annotations": {"readOnlyHint": True},
        }])
        return 0
    if operation != EXTERNAL_OPERATION_INVOKE:
        _emit(envelope, ok=False, error_code="FIXTURE_OPERATION_UNSUPPORTED")
        return 0

    payload = envelope.get("payload", {})
    args = payload.get("arguments", {}) if isinstance(payload, Mapping) else {}
    request = args.get("request", {}) if isinstance(args, Mapping) else {}
    turn_index = int(request.get("turn_index", 0) or 0) if isinstance(request, Mapping) else 0
    goal_text = str(request.get("goal_text", "") or "") if isinstance(request, Mapping) else ""
    followup_context = request.get("followup_context", {}) if isinstance(request, Mapping) else {}
    followup_context = dict(followup_context) if isinstance(followup_context, Mapping) else {}

    if turn_index == 1:
        if "DIRECT_ADVICE" in goal_text:
            structured = _response(EXTERNAL_AGENT_DIALOGUE_ADVICE, summary="Direct bounded advice is available.")
        elif "FORCE_HUMAN" in goal_text:
            structured = _response(
                EXTERNAL_AGENT_DIALOGUE_HUMAN,
                summary="A human is required.",
                human=True,
            )
        else:
            structured = _response(
                EXTERNAL_AGENT_DIALOGUE_FOLLOWUP,
                summary="One bounded evidence reply is required before advice can be finalized.",
                followup_prompt="Provide the requested fresh evidence in one explicit reply.",
            )
    elif turn_index == 2:
        if followup_context.get("force_third_turn") is True:
            structured = _response(
                EXTERNAL_AGENT_DIALOGUE_FOLLOWUP,
                summary="The fixture asks for a forbidden third turn.",
                followup_prompt="Ask again, which Phase18K must reject.",
            )
        elif followup_context.get("force_human") is True:
            structured = _response(
                EXTERNAL_AGENT_DIALOGUE_HUMAN,
                summary="The follow-up evidence still requires a human.",
                human=True,
            )
        else:
            structured = _response(
                EXTERNAL_AGENT_DIALOGUE_ADVICE,
                summary="The explicit second turn supplied enough bounded evidence for advice.",
            )
    else:
        _emit(envelope, ok=False, error_code="FIXTURE_TURN_INDEX_INVALID")
        return 0

    _emit(envelope, ok=True, result={
        "status": EXTERNAL_RESULT_SUCCEEDED,
        "content": [],
        "structured_content": structured,
        "is_error": False,
        "error_code": "",
        "detail": "",
    })
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
