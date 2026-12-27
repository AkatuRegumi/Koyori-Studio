from __future__ import annotations

"""Deterministic external planner fixture for Phase18E clarification reply validation.

Before a user reply exists this worker deliberately preserves one missing middle
capability so the existing Phase16 replanner reaches NO_PROGRESS and the
Resident Advisor asks for clarification.  A NEW request created from the typed
clarification reply carries ``resident_clarification_reply_context_v0_1`` in its
natural-language goal.  Only then does this validation worker choose the known
harmless context-free ``core.log`` capability.

Validation-only: no Blueprint mutation, RuntimePlan, Runner, input, shell,
memory-write, or execution authority.
"""

from copy import deepcopy
import json
import sys
from typing import Any, Mapping

WORKER_REQUEST_SCHEMA = "goal_model_provider_worker_request_v0_1"
PROVIDER_RESULT_SCHEMA = "constrained_goal_model_provider_result_v0_1"
CANDIDATE_SCHEMA = "constrained_multi_stage_decomposition_candidate_v0_1"
REPLY_CONTEXT_SCHEMA = "resident_clarification_reply_context_v0_1"


def _emit(payload: Mapping[str, Any]) -> None:
    sys.stdout.write(json.dumps(dict(payload), ensure_ascii=False, separators=(",", ":")))
    sys.stdout.flush()


def _candidate(request: Mapping[str, Any], *, middle: str) -> dict[str, Any]:
    catalog = request.get("catalog", {})
    revision = str(catalog.get("catalog_revision", "") or "") if isinstance(catalog, Mapping) else ""
    return {
        "schema": CANDIDATE_SCHEMA,
        "catalog_revision": revision,
        "entry_stage_id": "first",
        "stages": [
            {"stage_id": "first", "object_id": "first_node", "capability_id": "core.log"},
            {"stage_id": "middle", "object_id": "middle_node", "capability_id": middle},
            {"stage_id": "finish", "object_id": "finish_node", "capability_id": "core.log"},
        ],
        "connections": [
            {
                "connection_id": "edge_first_middle",
                "kind": "exec",
                "src_stage_id": "first",
                "src_port": "success",
                "dst_stage_id": "middle",
                "dst_port": "exec_in",
            },
            {
                "connection_id": "edge_middle_finish",
                "kind": "exec",
                "src_stage_id": "middle",
                "src_port": "success",
                "dst_stage_id": "finish",
                "dst_port": "exec_in",
            },
        ],
    }


def _goal_has_reply_context(request: Mapping[str, Any]) -> bool:
    goal = request.get("goal")
    if not isinstance(goal, Mapping):
        return False
    text = str(goal.get("text", "") or "")
    return REPLY_CONTEXT_SCHEMA in text and "core.log" in text


def _choose_middle(request: Mapping[str, Any]) -> str:
    # A distinct NEW request generated from the reply carries the context in the
    # initial decomposition request, so it may resolve immediately.
    if _goal_has_reply_context(request):
        return "core.log"

    current = request.get("current")
    if isinstance(current, Mapping):
        candidate = current.get("candidate")
        if isinstance(candidate, Mapping):
            stages = candidate.get("stages", [])
            if isinstance(stages, list) and len(stages) >= 2 and isinstance(stages[1], Mapping):
                return str(stages[1].get("capability_id", "") or "capability.not_present")
    return "capability.not_present"


def main() -> int:
    try:
        envelope = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    except Exception:
        return 2
    if not isinstance(envelope, Mapping) or envelope.get("schema") != WORKER_REQUEST_SCHEMA:
        return 2
    request = envelope.get("request", {})
    if not isinstance(request, Mapping):
        return 2
    provider_id = str(envelope.get("provider_id", "") or "")
    model_id = str(envelope.get("model_id", "") or "")
    candidate = _candidate(request, middle=_choose_middle(request))
    _emit(
        {
            "schema": PROVIDER_RESULT_SCHEMA,
            "ok": True,
            "provider_id": provider_id,
            "model_id": model_id,
            "request_id": str(request.get("request_id", "") or ""),
            "candidate": deepcopy(candidate),
            "candidate_count": 1,
            "finish_reason": "schema_complete",
            "schema_constrained": True,
            "tool_call_count": 0,
            "direct_execution": False,
            "side_effect_performed": False,
            "error_code": "",
            "detail": "",
        }
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
