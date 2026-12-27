from __future__ import annotations

"""Validation-only planner for Phase18G.

Before a typed higher-model resolution context is present it deliberately keeps
the middle capability unresolved, forcing the sealed clarification budget path.
Only a DISTINCT NEW Goal containing the parent-owned Phase18G typed context may
resolve to harmless ``core.log``.  It has no runtime/input authority.
"""

from copy import deepcopy
import json
import sys
from typing import Any, Mapping

WORKER_REQUEST_SCHEMA = "goal_model_provider_worker_request_v0_1"
PROVIDER_RESULT_SCHEMA = "constrained_goal_model_provider_result_v0_1"
CANDIDATE_SCHEMA = "constrained_multi_stage_decomposition_candidate_v0_1"
HIGHER_CONTEXT_SCHEMA = "resident_higher_model_resolution_context_v0_1"


def _emit(payload: Mapping[str, Any]) -> None:
    sys.stdout.write(json.dumps(dict(payload), ensure_ascii=False, separators=(",", ":")))
    sys.stdout.flush()


def _has_higher_context(request: Mapping[str, Any]) -> bool:
    roots = [request.get("root_goal"), request.get("goal"), request.get("user_goal_text")]
    text = ""
    for raw in roots:
        if isinstance(raw, Mapping):
            text = str(raw.get("text", "") or "")
            if text:
                break
    return "[RESIDENT_HIGHER_MODEL_RESOLUTION_CONTEXT_JSON]" in text and HIGHER_CONTEXT_SCHEMA in text


def _candidate(request: Mapping[str, Any]) -> dict[str, Any]:
    catalog = request.get("catalog", {})
    revision = str(catalog.get("catalog_revision", "") or "") if isinstance(catalog, Mapping) else ""
    middle = "core.log" if _has_higher_context(request) else "capability.not_present"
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
