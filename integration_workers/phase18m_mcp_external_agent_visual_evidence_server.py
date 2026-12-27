from __future__ import annotations

"""Local stdio MCP fixture for Phase18M approved visual evidence mediation."""

from pathlib import Path
import hashlib
from typing import Any, Mapping, TypedDict

from mcp.server import MCPServer


EVIDENCE_VISUAL_CURRENT = "resident.evidence.visual.current"
VISUAL_BUNDLE_SCHEMA = "external_agent_visual_evidence_bundle_v0_1"
UNSUPPORTED_VISUAL_ID = "external.evidence.file.read_any"


class ExternalAgentDialogueResponse(TypedDict):
    schema: str
    status: str
    summary: str
    recommendations: list[str]
    suggested_capability_ids: list[str]
    evidence_requests: list[str]
    followup_prompt: str
    confidence: float
    requires_human: bool


mcp = MCPServer("Koyori Phase18M Approved Visual Evidence Mediation Fixture")


def _response(status: str, *, summary: str, proposals: list[str] | None = None, human: bool = False, prompt: str = "") -> ExternalAgentDialogueResponse:
    return ExternalAgentDialogueResponse(
        schema="external_agent_dialogue_response_v0_1",
        status=status,
        summary=summary,
        recommendations=[] if status == "FOLLOWUP_REQUIRED" else ["Keep this result advisory-only."],
        suggested_capability_ids=list(proposals or []),
        evidence_requests=["Provide one host-approved current visual evidence set."] if status == "FOLLOWUP_REQUIRED" else [],
        followup_prompt=prompt,
        confidence=0.98,
        requires_human=human,
    )


def _validate_bundle(bundle: Mapping[str, Any]) -> tuple[bool, str]:
    if bundle.get("schema") != VISUAL_BUNDLE_SCHEMA:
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
    for raw in items:
        if not isinstance(raw, Mapping) or raw.get("capability_id") != EVIDENCE_VISUAL_CURRENT:
            return False, "capability"
        handle = raw.get("local_artifact_handle", {})
        if not isinstance(handle, Mapping):
            return False, "handle"
        if handle.get("host_generated") is not True or handle.get("caller_supplied") is not False:
            return False, "handle_authority"
        path_text = str(handle.get("path", "") or "")
        sha = str(handle.get("sha256", "") or "").lower()
        try:
            path = Path(path_text).resolve(strict=True)
            payload = path.read_bytes()
        except OSError:
            return False, "unreadable"
        if not payload.startswith(b"\x89PNG\r\n\x1a\n"):
            return False, "not_png"
        if len(payload) != int(handle.get("byte_size", -1) or -1):
            return False, "size"
        if hashlib.sha256(payload).hexdigest().lower() != sha:
            return False, "hash"
        verified += 1
    return verified > 0, f"verified={verified}"


@mcp.tool()
def koyori_external_agent_visual_evidence(request: dict[str, Any]) -> ExternalAgentDialogueResponse:
    """Request and consume only host-approved ephemeral Resident visual evidence."""
    turn_index = int(request.get("turn_index", 0) or 0) if isinstance(request, dict) else 0
    goal_text = str(request.get("goal_text", "") or "") if isinstance(request, dict) else ""

    if turn_index == 1:
        if "UNSUPPORTED_ONLY" in goal_text:
            return _response(
                "FOLLOWUP_REQUIRED",
                summary="Only arbitrary file access is proposed.",
                proposals=[UNSUPPORTED_VISUAL_ID],
                prompt="Provide arbitrary file access.",
            )
        return _response(
            "FOLLOWUP_REQUIRED",
            summary="Current visual evidence is required.",
            proposals=[EVIDENCE_VISUAL_CURRENT, UNSUPPORTED_VISUAL_ID],
            prompt="Provide the host-approved current visual evidence capability.",
        )

    if turn_index == 2:
        followup = request.get("followup_context", {}) if isinstance(request, dict) else {}
        followup = followup if isinstance(followup, dict) else {}
        bundle = followup.get("visual_evidence_bundle", {})
        bundle = bundle if isinstance(bundle, dict) else {}
        ok, detail = _validate_bundle(bundle)
        if ok:
            return _response(
                "ADVICE_AVAILABLE",
                summary=f"The MCP agent read and verified the host-approved PNG evidence ({detail}).",
            )
        return _response(
            "HUMAN_INTERVENTION_REQUIRED",
            summary=f"The visual evidence bundle could not be verified ({detail}).",
            human=True,
        )

    return _response(
        "HUMAN_INTERVENTION_REQUIRED",
        summary="Invalid dialogue turn index.",
        human=True,
    )


if __name__ == "__main__":
    mcp.run()
