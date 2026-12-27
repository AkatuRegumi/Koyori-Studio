from __future__ import annotations

"""Local stdio MCP external-agent fixture for the Phase18J product gate."""

from typing import Any, TypedDict

from mcp.server import MCPServer


class ExternalAgentResponse(TypedDict):
    schema: str
    status: str
    summary: str
    recommendations: list[str]
    suggested_capability_ids: list[str]
    evidence_requests: list[str]
    confidence: float
    requires_human: bool


mcp = MCPServer("Koyori Phase18J External Agent Fixture")


@mcp.tool()
def koyori_external_agent_collaborate(request: dict[str, Any]) -> ExternalAgentResponse:
    """Return exactly one structured advisory collaboration result."""
    goal_text = str(request.get("goal_text", "") or "") if isinstance(request, dict) else ""
    if "FORCE_HUMAN" in goal_text:
        return ExternalAgentResponse(
            schema="external_agent_collaboration_response_v0_1",
            status="HUMAN_INTERVENTION_REQUIRED",
            summary="The external agent cannot safely resolve this collaboration packet without a human.",
            recommendations=["Escalate the work to a human without retrying the external agent."],
            suggested_capability_ids=[],
            evidence_requests=[],
            confidence=0.99,
            requires_human=True,
        )
    return ExternalAgentResponse(
        schema="external_agent_collaboration_response_v0_1",
        status="ADVICE_AVAILABLE",
        summary="The external agent returned a bounded structured advisory packet over MCP.",
        recommendations=[
            "Keep this packet advisory-only.",
            "If Koyori chooses to act later, create a separate normal product request.",
        ],
        suggested_capability_ids=["core.log"],
        evidence_requests=["Use fresh evidence before any later execution decision."],
        confidence=0.97,
        requires_human=False,
    )


if __name__ == "__main__":
    mcp.run()
