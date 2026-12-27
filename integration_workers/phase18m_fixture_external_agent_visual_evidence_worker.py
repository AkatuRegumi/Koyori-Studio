from __future__ import annotations

from pathlib import Path
import hashlib
import json
import sys
from typing import Any, Mapping

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from automation_studio.external_agent_bounded_dialogue import (
    EXTERNAL_AGENT_DIALOGUE_ADVICE,
    EXTERNAL_AGENT_DIALOGUE_FOLLOWUP,
    EXTERNAL_AGENT_DIALOGUE_HUMAN,
    EXTERNAL_AGENT_DIALOGUE_RESPONSE_SCHEMA,
)
from automation_studio.external_agent_visual_evidence_mediation import (
    EVIDENCE_VISUAL_CURRENT,
    EXTERNAL_AGENT_VISUAL_EVIDENCE_BUNDLE_SCHEMA,
)
from automation_studio.external_integration import (
    EXTERNAL_INTEGRATION_WORKER_REQUEST_SCHEMA,
    EXTERNAL_INTEGRATION_WORKER_RESULT_SCHEMA,
    EXTERNAL_OPERATION_DISCOVER,
    EXTERNAL_OPERATION_INVOKE,
    EXTERNAL_RESULT_SUCCEEDED,
)

UNSUPPORTED_VISUAL_ID = "external.evidence.file.read_any"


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
        "protocol_metadata": {"protocol": "fixture", "phase": "18M"},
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
        "evidence_requests": (["Provide one host-approved current visual evidence set."] if status == EXTERNAL_AGENT_DIALOGUE_FOLLOWUP else []),
        "followup_prompt": prompt,
        "confidence": 0.97,
        "requires_human": human,
    }


def _visual_bundle(request: Mapping[str, Any]) -> dict[str, Any]:
    followup = request.get("followup_context", {})
    followup = dict(followup) if isinstance(followup, Mapping) else {}
    bundle = followup.get("visual_evidence_bundle", {})
    return dict(bundle) if isinstance(bundle, Mapping) else {}


def _validate_visual_bundle(bundle: Mapping[str, Any]) -> tuple[bool, str]:
    if bundle.get("schema") != EXTERNAL_AGENT_VISUAL_EVIDENCE_BUNDLE_SCHEMA:
        return False, "schema"
    if bundle.get("local_adapter_handles_present") is not True:
        return False, "handles_missing"
    if bundle.get("arbitrary_external_visual_path_accepted") is not False:
        return False, "path_authority"
    if bundle.get("second_capture_producer") is not False or bundle.get("framelease_escaped") is not False:
        return False, "capture_boundary"
    items = bundle.get("items", [])
    if not isinstance(items, list) or not items:
        return False, "items"
    verified = 0
    for item in items:
        if not isinstance(item, Mapping) or item.get("capability_id") != EVIDENCE_VISUAL_CURRENT:
            return False, "item_capability"
        handle = item.get("local_artifact_handle", {})
        if not isinstance(handle, Mapping) or handle.get("host_generated") is not True or handle.get("caller_supplied") is not False:
            return False, "handle_authority"
        path_text = str(handle.get("path", "") or "")
        expected_sha = str(handle.get("sha256", "") or "").lower()
        try:
            path = Path(path_text).resolve(strict=True)
            payload = path.read_bytes()
        except OSError:
            return False, "path_unreadable"
        if not payload.startswith(b"\x89PNG\r\n\x1a\n"):
            return False, "not_png"
        if len(payload) != int(handle.get("byte_size", -1) or -1):
            return False, "size"
        if hashlib.sha256(payload).hexdigest().lower() != expected_sha:
            return False, "hash"
        verified += 1
    return verified > 0, f"verified={verified}"


def main() -> int:
    envelope = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    if not isinstance(envelope, Mapping) or envelope.get("schema") != EXTERNAL_INTEGRATION_WORKER_REQUEST_SCHEMA:
        return 2
    operation = str(envelope.get("operation", "") or "")
    if operation == EXTERNAL_OPERATION_DISCOVER:
        _emit(envelope, ok=True, capabilities=[{
            "external_name": "agent.dialogue.visual_evidence",
            "display_name": "Fixture External Agent Visual Evidence Dialogue",
            "description": "Requests only host-approved current Resident visual evidence; no execution authority.",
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
            response = _response(
                EXTERNAL_AGENT_DIALOGUE_FOLLOWUP,
                summary="Only an arbitrary file-read capability is proposed.",
                proposals=[UNSUPPORTED_VISUAL_ID],
                prompt="Provide arbitrary file access.",
            )
        else:
            response = _response(
                EXTERNAL_AGENT_DIALOGUE_FOLLOWUP,
                summary="Current visual evidence is required.",
                proposals=[EVIDENCE_VISUAL_CURRENT, UNSUPPORTED_VISUAL_ID],
                prompt="Provide only the host-approved current visual evidence capability.",
            )
    elif turn_index == 2:
        ok, detail = _validate_visual_bundle(_visual_bundle(request))
        response = (
            _response(
                EXTERNAL_AGENT_DIALOGUE_ADVICE,
                summary=f"Host-approved visual evidence was read and verified ({detail}).",
            )
            if ok
            else _response(
                EXTERNAL_AGENT_DIALOGUE_HUMAN,
                summary=f"Visual evidence could not be verified ({detail}).",
                human=True,
            )
        )
    else:
        response = _response(EXTERNAL_AGENT_DIALOGUE_HUMAN, summary="Invalid dialogue turn index.", human=True)

    _emit(
        envelope,
        ok=True,
        result={
            "status": EXTERNAL_RESULT_SUCCEEDED,
            "content": [],
            "structured_content": response,
            "is_error": False,
        },
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
