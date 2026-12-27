from __future__ import annotations

"""Deterministic Phase18F planner fixture that never resolves the middle gap.

Every NEW clarification-reply request is intentionally left unresolved.  This
forces the real Resident clarification-chain guard to prove that root lineage
cannot reset the budget across new request identities.  Validation-only: no
Blueprint mutation, RuntimePlan, Runner, input, shell, or memory authority.
"""

from copy import deepcopy
import json
import sys
from typing import Any, Mapping

WORKER_REQUEST_SCHEMA = "goal_model_provider_worker_request_v0_1"
PROVIDER_RESULT_SCHEMA = "constrained_goal_model_provider_result_v0_1"
CANDIDATE_SCHEMA = "constrained_multi_stage_decomposition_candidate_v0_1"


def _emit(payload: Mapping[str, Any]) -> None:
    sys.stdout.write(json.dumps(dict(payload), ensure_ascii=False, separators=(",", ":")))
    sys.stdout.flush()


def _candidate(request: Mapping[str, Any]) -> dict[str, Any]:
    catalog = request.get("catalog", {})
    revision = str(catalog.get("catalog_revision", "") or "") if isinstance(catalog, Mapping) else ""
    return {
        "schema": CANDIDATE_SCHEMA,
        "catalog_revision": revision,
        "entry_stage_id": "first",
        "stages": [
            {"stage_id": "first", "object_id": "first_node", "capability_id": "core.log"},
            {"stage_id": "middle", "object_id": "middle_node", "capability_id": "capability.not_present"},
            {"stage_id": "finish", "object_id": "finish_node", "capability_id": "core.log"},
        ],
        "connections": [
            {"connection_id": "edge_first_middle", "kind": "exec", "src_stage_id": "first", "src_port": "success", "dst_stage_id": "middle", "dst_port": "exec_in"},
            {"connection_id": "edge_middle_finish", "kind": "exec", "src_stage_id": "middle", "src_port": "success", "dst_stage_id": "finish", "dst_port": "exec_in"},
        ],
    }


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
    _emit({
        "schema": PROVIDER_RESULT_SCHEMA,
        "ok": True,
        "provider_id": str(envelope.get("provider_id", "") or ""),
        "model_id": str(envelope.get("model_id", "") or ""),
        "request_id": str(request.get("request_id", "") or ""),
        "candidate": deepcopy(_candidate(request)),
        "candidate_count": 1,
        "finish_reason": "schema_complete",
        "schema_constrained": True,
        "tool_call_count": 0,
        "direct_execution": False,
        "side_effect_performed": False,
        "error_code": "",
        "detail": "",
    })
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
