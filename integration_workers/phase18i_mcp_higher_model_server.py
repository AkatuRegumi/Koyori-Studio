from __future__ import annotations

"""Local stdio MCP fixture for the Phase18I product gate.

This server is intentionally outside Koyori core.  It exposes one read-only tool
whose declared TypedDict return type becomes the MCP output schema and whose
result is delivered through MCP structured_content.
"""

from typing import Any, TypedDict

from mcp.server import MCPServer


class HigherModelResponse(TypedDict):
    schema: str
    summary: str
    recommendations: list[str]
    suggested_capability_ids: list[str]
    confidence: float
    resolution_possible: bool
    requires_human: bool


mcp = MCPServer("Koyori Phase18I Higher Model Fixture")


@mcp.tool()
def koyori_resolve_higher_model(model_id: str, request: dict[str, Any]) -> HigherModelResponse:
    """Return one deterministic typed advisory result for a bounded Koyori escalation."""
    root_goal = request.get("root_goal", {}) if isinstance(request, dict) else {}
    goal_text = str(root_goal.get("text", "") or "") if isinstance(root_goal, dict) else ""
    if "FORCE_HUMAN" in goal_text:
        return HigherModelResponse(
            schema="resident_higher_model_resolution_response_v0_1",
            summary="The MCP higher-model fixture requires human intervention for this request.",
            recommendations=["Escalate to a human operator."],
            suggested_capability_ids=[],
            confidence=0.99,
            resolution_possible=False,
            requires_human=True,
        )
    return HigherModelResponse(
        schema="resident_higher_model_resolution_response_v0_1",
        summary="The MCP higher-model fixture resolved the advisory gap without execution authority.",
        recommendations=["Return the advice through a distinct normal Resident Goal."],
        suggested_capability_ids=["core.log"],
        confidence=0.97,
        resolution_possible=True,
        requires_human=False,
    )


if __name__ == "__main__":
    mcp.run()
