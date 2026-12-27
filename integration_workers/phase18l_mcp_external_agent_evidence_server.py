from __future__ import annotations

"""Local stdio MCP fixture for Phase18L approved read-only evidence mediation."""

from typing import Any, TypedDict

from mcp.server import MCPServer


EVIDENCE_CONTEXT_CURRENT = "resident.evidence.context.current"
EVIDENCE_CONTEXT_RECENT = "resident.evidence.context.recent"
EVIDENCE_OBSERVATION_CURRENT = "resident.evidence.observation.current"
EVIDENCE_BUNDLE_SCHEMA = "external_agent_readonly_evidence_bundle_v0_1"
UNSUPPORTED_EVIDENCE_ID = "external.evidence.shell_dump"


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


mcp = MCPServer("Koyori Phase18L Read-only Evidence Mediation Fixture")


def _response(status: str, *, summary: str, proposals: list[str] | None = None, human: bool = False, prompt: str = "") -> ExternalAgentDialogueResponse:
    return ExternalAgentDialogueResponse(
        schema="external_agent_dialogue_response_v0_1",
        status=status,
        summary=summary,
        recommendations=[] if status == "FOLLOWUP_REQUIRED" else ["Keep this result advisory-only."],
        suggested_capability_ids=list(proposals or []),
        evidence_requests=["Provide approved Resident read-only context evidence."] if status == "FOLLOWUP_REQUIRED" else [],
        followup_prompt=prompt,
        confidence=0.98,
        requires_human=human,
    )


@mcp.tool()
def koyori_external_agent_readonly_evidence(request: dict[str, Any]) -> ExternalAgentDialogueResponse:
    """Request only policy-admitted detached Resident evidence and return advisory output."""
    turn_index = int(request.get("turn_index", 0) or 0) if isinstance(request, dict) else 0
    goal_text = str(request.get("goal_text", "") or "") if isinstance(request, dict) else ""

    if turn_index == 1:
        if "UNSUPPORTED_ONLY" in goal_text:
            return _response(
                "FOLLOWUP_REQUIRED",
                summary="Only unsupported evidence is proposed.",
                proposals=[UNSUPPORTED_EVIDENCE_ID],
                prompt="Provide the unsupported evidence type.",
            )
        return _response(
            "FOLLOWUP_REQUIRED",
            summary="Approved Resident read-only evidence is required.",
            proposals=[
                EVIDENCE_CONTEXT_CURRENT,
                EVIDENCE_CONTEXT_RECENT,
                EVIDENCE_OBSERVATION_CURRENT,
                UNSUPPORTED_EVIDENCE_ID,
            ],
            prompt="Provide the host-approved subset of the proposed evidence.",
        )

    if turn_index == 2:
        followup_context = request.get("followup_context", {}) if isinstance(request, dict) else {}
        followup_context = followup_context if isinstance(followup_context, dict) else {}
        bundle = followup_context.get("evidence_bundle", {})
        bundle = bundle if isinstance(bundle, dict) else {}
        items = bundle.get("items", []) if isinstance(bundle.get("items", []), list) else []
        ids = [str(item.get("capability_id", "") or "") for item in items if isinstance(item, dict)]
        bundle_ok = (
            bundle.get("schema") == EVIDENCE_BUNDLE_SCHEMA
            and bool(items)
            and EVIDENCE_CONTEXT_CURRENT in ids
            and EVIDENCE_CONTEXT_RECENT in ids
            and EVIDENCE_OBSERVATION_CURRENT in ids
            and UNSUPPORTED_EVIDENCE_ID not in ids
            and bundle.get("raw_pixels") is False
            and bundle.get("execution_authority") is False
        )
        if bundle_ok:
            return _response(
                "ADVICE_AVAILABLE",
                summary="The host-admitted read-only evidence produced a final advisory packet.",
            )
        return _response(
            "HUMAN_INTERVENTION_REQUIRED",
            summary="The evidence bundle was missing or violated policy.",
            human=True,
        )

    return _response(
        "HUMAN_INTERVENTION_REQUIRED",
        summary="Invalid dialogue turn index.",
        human=True,
    )


if __name__ == "__main__":
    mcp.run()
