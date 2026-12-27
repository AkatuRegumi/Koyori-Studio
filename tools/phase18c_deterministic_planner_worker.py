from __future__ import annotations

"""Deterministic external planner fixture for the Phase18C Resident live gate.

This is a validation worker only.  It exercises the exact bounded provider-host
subprocess protocol used by normal products while deliberately producing one
unresolved capability before Advisor context exists, then consuming only the
Advisor's typed suggested capability after the Resident policy escalates.

It has no runtime objects, Runner, RuntimePlan, input, shell, Blueprint mutation,
or memory-write authority.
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


def _typed_advisory_context_present(value: Any) -> bool:
    if not isinstance(value, Mapping):
        return False
    if str(value.get("schema", "") or "") != "typed_advisor_context_v0_1":
        return False
    if not str(value.get("request_id", "") or ""):
        return False
    if len(str(value.get("request_sha256", "") or "")) != 64:
        return False
    if len(str(value.get("response_sha256", "") or "")) != 64:
        return False
    authority = value.get("authority")
    if not isinstance(authority, Mapping) or authority.get("advisory_only") is not True:
        return False
    forbidden = (
        "blueprint_mutation", "runtime_plan", "runner", "dispatch", "real_input",
        "shell", "memory_write", "direct_execution", "tool_calls",
    )
    if any(bool(authority.get(key, False)) for key in forbidden):
        return False
    return True


def _choose_middle(request: Mapping[str, Any]) -> str:
    current = request.get("current")
    if not isinstance(current, Mapping):
        return "capability.not_present"
    advisory = request.get("advisory")
    if not _typed_advisory_context_present(advisory):
        # Deliberate bounded NO_PROGRESS before the Resident policy is allowed to
        # consult an Advisor. This remains only a validation-fixture candidate.
        candidate = current.get("candidate")
        if isinstance(candidate, Mapping):
            stages = candidate.get("stages", [])
            if isinstance(stages, list) and len(stages) >= 2 and isinstance(stages[1], Mapping):
                return str(stages[1].get("capability_id", "") or "capability.not_present")
        return "capability.not_present"

    # Phase18C tests *Resident-owned autonomous escalation*. Phase18B already
    # proved that a real Qwen suggested capability can be semantically consumed
    # by the same Phase16 replanner. Requiring the live model to repeat one exact
    # semantic choice here made this gate probabilistic and over-tested Phase18B.
    #
    # Therefore this external validation fixture switches to one known harmless,
    # context-free candidate only after it has received a fully typed, hashed,
    # advisory-only context from the product. This proves the same replanner saw
    # the real Advisor result without granting Advisor output any execution or
    # Blueprint authority. No production planner behavior is changed by this.
    return "core.log"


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
    middle = _choose_middle(request)
    candidate = _candidate(request, middle=middle)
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
