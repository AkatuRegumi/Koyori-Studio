from __future__ import annotations

"""Deterministic Advisor fixture for Phase18D clarification-handoff validation.

Validation-only provider worker. It returns one schema-valid advisory response
that explicitly asks for user clarification. It has no runtime, Blueprint,
Runner, input, shell, tool, or memory authority.
"""

import json
import sys
from typing import Any, Mapping

WORKER_REQUEST_SCHEMA = "goal_model_provider_worker_request_v0_1"
PROVIDER_RESULT_SCHEMA = "constrained_goal_model_provider_result_v0_1"
ADVISOR_RESPONSE_SCHEMA = "typed_advisor_response_v0_1"


def _emit(payload: Mapping[str, Any]) -> None:
    sys.stdout.write(json.dumps(dict(payload), ensure_ascii=False, separators=(",", ":")))
    sys.stdout.flush()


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
    response_contract = request.get("response_schema", {})
    if not isinstance(response_contract, Mapping):
        return 2
    if str(response_contract.get("schema_id", "") or "") != ADVISOR_RESPONSE_SCHEMA:
        return 2
    candidate = {
        "schema": ADVISOR_RESPONSE_SCHEMA,
        "summary": "当前计划缺少一个必须由用户确认的关键选择，不能安全替用户猜测。",
        "recommendations": ["请明确中间诊断阶段希望采用哪一种无害能力或你更关注的诊断目标。"],
        "suggested_capability_ids": [],
        "risks": ["如果自行猜测用户偏好，可能生成与真实意图不一致的计划。"],
        "confidence": 0.98,
        "needs_clarification": True,
    }
    _emit({
        "schema": PROVIDER_RESULT_SCHEMA,
        "ok": True,
        "provider_id": str(envelope.get("provider_id", "") or ""),
        "model_id": str(envelope.get("model_id", "") or ""),
        "request_id": str(request.get("request_id", "") or ""),
        "candidate": candidate,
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
