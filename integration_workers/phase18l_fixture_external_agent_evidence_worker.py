from __future__ import annotations

from pathlib import Path
import sys

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

"""Protocol-neutral Phase18L fixture for approved read-only evidence mediation."""

import json
from typing import Any, Mapping

from automation_studio.external_agent_bounded_dialogue import (
    EXTERNAL_AGENT_DIALOGUE_ADVICE,
    EXTERNAL_AGENT_DIALOGUE_FOLLOWUP,
    EXTERNAL_AGENT_DIALOGUE_HUMAN,
    EXTERNAL_AGENT_DIALOGUE_RESPONSE_SCHEMA,
)
from automation_studio.external_agent_readonly_evidence_mediation import (
    EVIDENCE_CONTEXT_CURRENT,
    EVIDENCE_CONTEXT_RECENT,
    EVIDENCE_OBSERVATION_CURRENT,
    EXTERNAL_AGENT_EVIDENCE_BUNDLE_SCHEMA,
)
from automation_studio.external_integration import (
    EXTERNAL_INTEGRATION_WORKER_REQUEST_SCHEMA,
    EXTERNAL_INTEGRATION_WORKER_RESULT_SCHEMA,
    EXTERNAL_OPERATION_DISCOVER,
    EXTERNAL_OPERATION_INVOKE,
    EXTERNAL_RESULT_SUCCEEDED,
)

UNSUPPORTED_EVIDENCE_ID = "external.evidence.shell_dump"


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
        "protocol_metadata": {"protocol": "fixture", "phase": "18L"},
        "error_code": error_code,
        "detail": detail,
    }
    sys.stdout.write(json.dumps(payload, ensure_ascii=False, allow_nan=False))


def _response(status: str, *, summary: str, proposals: list[str] | None = None, human: bool = False, prompt: str = "") -> dict[str, Any]:
    return {
        "schema": EXTERNAL_AGENT_DIALOGUE_RESPONSE_SCHEMA,
        "status": status,
        "summary": summary,
        "recommendations": ([] if status == EXTERNAL_AGENT_DIALOGUE_FOLLOWUP else ["Keep the result advisory-only."]),
        "suggested_capability_ids": list(proposals or []),
        "evidence_requests": (["Provide approved Resident read-only context evidence."] if status == EXTERNAL_AGENT_DIALOGUE_FOLLOWUP else []),
        "followup_prompt": prompt,
        "confidence": 0.97,
        "requires_human": human,
    }


def _evidence_bundle_from_followup(request: Mapping[str, Any]) -> dict[str, Any]:
    followup_context = request.get("followup_context", {})
    followup_context = dict(followup_context) if isinstance(followup_context, Mapping) else {}
    bundle = followup_context.get("evidence_bundle", {})
    return dict(bundle) if isinstance(bundle, Mapping) else {}


def main() -> int:
    envelope = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    if not isinstance(envelope, Mapping) or envelope.get("schema") != EXTERNAL_INTEGRATION_WORKER_REQUEST_SCHEMA:
        return 2
    operation = str(envelope.get("operation", "") or "")
    if operation == EXTERNAL_OPERATION_DISCOVER:
        _emit(envelope, ok=True, capabilities=[{
            "external_name": "agent.dialogue.evidence",
            "display_name": "Fixture External Agent Read-only Evidence Dialogue",
            "description": "Requests only host-admitted read-only Resident evidence; no execution authority.",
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
    request = dict(request) if isinstance(request, Mapping) else {}
    turn_index = int(request.get("turn_index", 0) or 0)
    goal_text = str(request.get("goal_text", "") or "")

    if turn_index == 1:
        if "UNSUPPORTED_ONLY" in goal_text:
            structured = _response(
                EXTERNAL_AGENT_DIALOGUE_FOLLOWUP,
                summary="The fixture proposes only unsupported evidence.",
                proposals=[UNSUPPORTED_EVIDENCE_ID],
                prompt="Provide an unsupported evidence type.",
            )
        else:
            structured = _response(
                EXTERNAL_AGENT_DIALOGUE_FOLLOWUP,
                summary="The fixture requests approved Resident read-only evidence.",
                proposals=[
                    EVIDENCE_CONTEXT_CURRENT,
                    EVIDENCE_CONTEXT_RECENT,
                    EVIDENCE_OBSERVATION_CURRENT,
                    UNSUPPORTED_EVIDENCE_ID,
                ],
                prompt="Provide the host-approved subset of the proposed read-only evidence.",
            )
    elif turn_index == 2:
        bundle = _evidence_bundle_from_followup(request)
        items = list(bundle.get("items", []) or []) if isinstance(bundle, Mapping) else []
        ids = [str(item.get("capability_id", "") or "") for item in items if isinstance(item, Mapping)]
        bundle_ok = (
            bundle.get("schema") == EXTERNAL_AGENT_EVIDENCE_BUNDLE_SCHEMA
            and bool(items)
            and EVIDENCE_CONTEXT_CURRENT in ids
            and EVIDENCE_CONTEXT_RECENT in ids
            and EVIDENCE_OBSERVATION_CURRENT in ids
            and UNSUPPORTED_EVIDENCE_ID not in ids
            and bundle.get("raw_pixels") is False
            and bundle.get("execution_authority") is False
        )
        if bundle_ok:
            structured = _response(
                EXTERNAL_AGENT_DIALOGUE_ADVICE,
                summary="Host-admitted Resident evidence was sufficient for final advisory output.",
                proposals=[],
            )
        else:
            structured = _response(
                EXTERNAL_AGENT_DIALOGUE_HUMAN,
                summary="The mediated evidence bundle was missing or violated the read-only contract.",
                proposals=[],
                human=True,
            )
    else:
        structured = _response(
            EXTERNAL_AGENT_DIALOGUE_HUMAN,
            summary="Invalid dialogue turn index.",
            proposals=[],
            human=True,
        )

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
