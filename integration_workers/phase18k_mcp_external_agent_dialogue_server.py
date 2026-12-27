from __future__ import annotations

"""Local stdio MCP bounded external-agent dialogue fixture for Phase18K gate."""

from typing import Any, TypedDict

from mcp.server import MCPServer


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


mcp = MCPServer("Koyori Phase18K Bounded External Agent Dialogue Fixture")


def _response(status: str, *, summary: str, followup_prompt: str = "", human: bool = False) -> ExternalAgentDialogueResponse:
    return ExternalAgentDialogueResponse(
        schema="external_agent_dialogue_response_v0_1",
        status=status,
        summary=summary,
        recommendations=[] if status == "FOLLOWUP_REQUIRED" else ["Keep this result advisory-only."],
        suggested_capability_ids=[] if human else ["core.log"],
        evidence_requests=["Provide one fresh bounded evidence object."] if status == "FOLLOWUP_REQUIRED" else [],
        followup_prompt=followup_prompt,
        confidence=0.97,
        requires_human=human,
    )


@mcp.tool()
def koyori_external_agent_dialogue(request: dict[str, Any]) -> ExternalAgentDialogueResponse:
    """Participate in at most two explicit advisory turns."""
    turn_index = int(request.get("turn_index", 0) or 0) if isinstance(request, dict) else 0
    goal_text = str(request.get("goal_text", "") or "") if isinstance(request, dict) else ""
    followup_context = request.get("followup_context", {}) if isinstance(request, dict) else {}
    followup_context = followup_context if isinstance(followup_context, dict) else {}

    if turn_index == 1:
        if "DIRECT_ADVICE" in goal_text:
            return _response("ADVICE_AVAILABLE", summary="Direct MCP advisory is available.")
        if "FORCE_HUMAN" in goal_text:
            return _response("HUMAN_INTERVENTION_REQUIRED", summary="A human is required.", human=True)
        return _response(
            "FOLLOWUP_REQUIRED",
            summary="One explicit evidence reply is required.",
            followup_prompt="Provide the requested fresh evidence in one explicit reply.",
        )

    if turn_index == 2:
        if followup_context.get("force_third_turn") is True:
            return _response(
                "FOLLOWUP_REQUIRED",
                summary="The MCP fixture asks for a forbidden third turn.",
                followup_prompt="Request a third turn, which Koyori must not allow.",
            )
        if followup_context.get("force_human") is True:
            return _response("HUMAN_INTERVENTION_REQUIRED", summary="The evidence still requires a human.", human=True)
        return _response(
            "ADVICE_AVAILABLE",
            summary="The second explicit MCP turn produced a final advisory packet.",
        )

    return _response("HUMAN_INTERVENTION_REQUIRED", summary="Invalid dialogue turn index.", human=True)


if __name__ == "__main__":
    mcp.run()
