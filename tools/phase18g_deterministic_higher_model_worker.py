from __future__ import annotations

"""Validation-only higher-model worker for Phase18G.

It returns one typed advisory resolution. Goals containing ``FORCE_HUMAN``
exercise the terminal human fallback. No tools or execution authority exist.
"""

import json
import sys
from typing import Any, Mapping

WORKER_REQUEST_SCHEMA = "goal_model_provider_worker_request_v0_1"
PROVIDER_RESULT_SCHEMA = "constrained_goal_model_provider_result_v0_1"
RESPONSE_SCHEMA = "resident_higher_model_resolution_response_v0_1"


def _emit(payload: Mapping[str, Any]) -> None:
    sys.stdout.write(json.dumps(dict(payload), ensure_ascii=False, separators=(",", ":")))
    sys.stdout.flush()


def _goal_text(request: Mapping[str, Any]) -> str:
    raw = request.get("root_goal", {})
    return str(raw.get("text", "") or "") if isinstance(raw, Mapping) else ""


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
    contract = request.get("response_schema", {})
    if not isinstance(contract, Mapping) or str(contract.get("schema_id", "") or "") != RESPONSE_SCHEMA:
        return 2
    human = "FORCE_HUMAN" in _goal_text(request)
    candidate = {
        "schema": RESPONSE_SCHEMA,
        "summary": (
            "现有信息仍不足以安全给出最终方案，应由用户人工介入。"
            if human
            else "更高层建议使用现有无害 core.log 能力闭合中间诊断阶段，并交回正常规划链重新验证。"
        ),
        "recommendations": ([] if human else ["在新的正常 Resident Goal 中将中间诊断能力限定为 core.log，并继续走标准验证与编译链。"]),
        "suggested_capability_ids": ([] if human else ["core.log"]),
        "confidence": 0.99,
        "resolution_possible": not human,
        "requires_human": human,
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
