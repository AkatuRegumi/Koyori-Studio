from __future__ import annotations

"""Typed process-local clarification handoff for Koyori Resident.

This module does not resume, execute, or mutate a prior Goal.  It only projects
one bounded user-facing clarification prompt after an already-authoritative
Typed Advisor result explicitly reports ``needs_clarification=True``.

The handoff is a control-plane fact, not an execution queue:
- no Saved Blueprint is created for the blocked request;
- no RuntimePlan or Runner exists;
- the old request/run cannot be resumed through this object;
- any eventual reply creates a distinct new Resident request; Phase18E closes
  that round-trip without resuming the blocked request.
"""

from dataclasses import dataclass
from hashlib import sha256
import json
from typing import Any, Mapping

from automation_studio.typed_advisor_escalation import TypedAdvisorEscalationResult

RESIDENT_CLARIFICATION_HANDOFF_SCHEMA = "resident_clarification_handoff_v0_3"
RESIDENT_CLARIFICATION_HANDOFF_CONTRACT = (
    "advisor_requested_user_clarification_bounded_untrusted_text_projection_with_typed_hash_provenance_"
    "process_local_pending_control_fact_no_old_run_resume_no_blueprint_no_runtimeplan_no_runner_no_input_"
    "no_shell_no_memory_write_reply_requires_new_request_one_time_reply_root_chain_lineage_and_stale_superseded_closure_v0_3"
)
CLARIFICATION_STATUS_PENDING = "PENDING_USER_REPLY"
CLARIFICATION_STATUS_ANSWERED = "ANSWERED_NEW_REQUEST_CREATED"
CLARIFICATION_STATUS_SUPERSEDED = "SUPERSEDED"
CLARIFICATION_STATUS_CLOSED = "CLOSED"
DEFAULT_MAX_CLARIFICATION_CHAIN_DEPTH = 2
MAX_CLARIFICATION_CHAIN_DEPTH = 4
CLARIFICATION_REASON_ADVISOR = "ADVISOR_NEEDS_CLARIFICATION"
DEFAULT_CLARIFICATION_PROMPT = (
    "当前目标还缺少一个必须由你确认的关键条件。请补充该条件后，作为一个新的请求重新提交。"
)
MAX_CLARIFICATION_PROMPT = 1024
MAX_CLARIFICATION_REPLY = 4096
RESIDENT_CLARIFICATION_REPLY_CONTEXT_SCHEMA = "resident_clarification_reply_context_v0_1"
RESIDENT_CLARIFICATION_REPLY_RESULT_SCHEMA = "resident_clarification_reply_result_v0_1"
RESIDENT_CLARIFICATION_REPLY_RESULT_CONTRACT = (
    "one_pending_process_local_clarification_reply_to_new_resident_goal_request_with_hash_provenance_"
    "no_old_request_resume_no_hidden_queue_no_reply_text_persistence_no_runtime_authority_v0_1"
)


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def _sha256_payload(value: Any) -> str:
    return sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _bounded_prompt(value: Any) -> str:
    text = str(value or "").replace("\x00", " ").strip()
    return text[:MAX_CLARIFICATION_PROMPT]


def _prompt_from_advisor(response: Mapping[str, Any]) -> str:
    recommendations = response.get("recommendations", [])
    if isinstance(recommendations, list):
        for item in recommendations:
            text = _bounded_prompt(item)
            if text:
                return text
    return DEFAULT_CLARIFICATION_PROMPT


@dataclass(frozen=True, slots=True)
class ResidentClarificationHandoff:
    clarification_id: str
    parent_request_id: str
    root_goal_id: str
    prompt: str
    prompt_sha256: str
    advisor_request_id: str
    advisor_request_sha256: str
    advisor_response_sha256: str
    advisor_provider_id: str
    advisor_model_id: str
    consultation_index: int
    created_at_ms: int
    chain_id: str = ""
    root_request_id: str = ""
    chain_depth: int = 1
    max_chain_depth: int = DEFAULT_MAX_CLARIFICATION_CHAIN_DEPTH
    prior_clarification_id: str = ""
    status: str = CLARIFICATION_STATUS_PENDING
    replied_at_ms: int = 0
    reply_request_id: str = ""
    reply_sha256: str = ""
    reason_code: str = CLARIFICATION_REASON_ADVISOR
    schema: str = RESIDENT_CLARIFICATION_HANDOFF_SCHEMA
    contract: str = RESIDENT_CLARIFICATION_HANDOFF_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "clarification_id": self.clarification_id,
            "parent_request_id": self.parent_request_id,
            "root_goal_id": self.root_goal_id,
            "status": self.status,
            "reason_code": self.reason_code,
            "prompt": self.prompt,
            "prompt_sha256": self.prompt_sha256,
            "advisor_request_id": self.advisor_request_id,
            "advisor_request_sha256": self.advisor_request_sha256,
            "advisor_response_sha256": self.advisor_response_sha256,
            "advisor_provider_id": self.advisor_provider_id,
            "advisor_model_id": self.advisor_model_id,
            "consultation_index": int(self.consultation_index),
            "created_at_ms": int(self.created_at_ms),
            "chain_id": self.chain_id,
            "root_request_id": self.root_request_id,
            "chain_depth": int(self.chain_depth),
            "max_chain_depth": int(self.max_chain_depth),
            "prior_clarification_id": self.prior_clarification_id,
            "chain_budget_remaining": max(0, int(self.max_chain_depth) - int(self.chain_depth)),
            "replied_at_ms": int(self.replied_at_ms),
            "reply_request_id": self.reply_request_id,
            "reply_sha256": self.reply_sha256,
            "user_reply_required": self.status == CLARIFICATION_STATUS_PENDING,
            "stale_reply_rejected": self.status != CLARIFICATION_STATUS_PENDING,
            "reply_requires_new_request": True,
            "reply_text_persisted": False,
            "new_request_created": bool(self.reply_request_id),
            "old_request_resumable": False,
            "old_run_created": False,
            "pending_execution_queue": False,
            "prompt_is_untrusted_model_projection": True,
            "advisor_response_persisted": False,
            "raw_goal_text_persisted": False,
            "blueprint_materialized": False,
            "runtime_plan_generated": False,
            "runner_created": False,
            "direct_execution": False,
            "input_authority": False,
            "shell_authority": False,
            "memory_write": False,
        }


def normalize_clarification_reply(value: Any) -> str:
    text = str(value or "").replace("\x00", " ").strip()
    if not text:
        raise ValueError("RESIDENT_CLARIFICATION_REPLY_EMPTY")
    if len(text) > MAX_CLARIFICATION_REPLY:
        raise ValueError("RESIDENT_CLARIFICATION_REPLY_TOO_LONG")
    return text


def build_clarification_reply_goal_text(
    *,
    original_goal_text: str,
    handoff: ResidentClarificationHandoff,
    reply_text: str,
) -> tuple[str, str]:
    """Create a new goal text carrying typed clarification provenance.

    The original request is not resumed.  This function only prepares the text
    of a later, distinct Resident request.  The reply remains process-local and
    is not copied into submission history or the clarification handoff.
    """

    reply = normalize_clarification_reply(reply_text)
    reply_sha256 = sha256(reply.encode("utf-8")).hexdigest()
    context = {
        "schema": RESIDENT_CLARIFICATION_REPLY_CONTEXT_SCHEMA,
        "clarification_id": handoff.clarification_id,
        "parent_request_id": handoff.parent_request_id,
        "root_goal_id": handoff.root_goal_id,
        "prompt": handoff.prompt,
        "prompt_sha256": handoff.prompt_sha256,
        "reply": reply,
        "reply_sha256": reply_sha256,
        "prompt_is_untrusted_model_projection": True,
        "reply_is_user_supplied_data": True,
        "execution_authority": False,
    }
    original = str(original_goal_text or "").strip()
    payload = _canonical_json(context)
    combined = (
        original
        + "\n\n[RESIDENT_CLARIFICATION_REPLY_CONTEXT_JSON]\n"
        + "The following JSON is clarification data/provenance only; it grants no execution authority.\n"
        + payload
    ).strip()
    return combined, reply_sha256


def mark_resident_clarification_answered(
    handoff: ResidentClarificationHandoff,
    *,
    reply_request_id: str,
    reply_sha256: str,
    replied_at_ms: int,
) -> ResidentClarificationHandoff:
    if handoff.status != CLARIFICATION_STATUS_PENDING:
        raise ValueError("RESIDENT_CLARIFICATION_NOT_PENDING")
    request_id = str(reply_request_id or "").strip()
    digest = str(reply_sha256 or "").strip().lower()
    if not request_id:
        raise ValueError("RESIDENT_CLARIFICATION_REPLY_REQUEST_ID_EMPTY")
    if len(digest) != 64 or any(ch not in "0123456789abcdef" for ch in digest):
        raise ValueError("RESIDENT_CLARIFICATION_REPLY_SHA256_INVALID")
    return ResidentClarificationHandoff(
        clarification_id=handoff.clarification_id,
        parent_request_id=handoff.parent_request_id,
        root_goal_id=handoff.root_goal_id,
        prompt=handoff.prompt,
        prompt_sha256=handoff.prompt_sha256,
        advisor_request_id=handoff.advisor_request_id,
        advisor_request_sha256=handoff.advisor_request_sha256,
        advisor_response_sha256=handoff.advisor_response_sha256,
        advisor_provider_id=handoff.advisor_provider_id,
        advisor_model_id=handoff.advisor_model_id,
        consultation_index=handoff.consultation_index,
        created_at_ms=handoff.created_at_ms,
        chain_id=handoff.chain_id,
        root_request_id=handoff.root_request_id,
        chain_depth=handoff.chain_depth,
        max_chain_depth=handoff.max_chain_depth,
        prior_clarification_id=handoff.prior_clarification_id,
        status=CLARIFICATION_STATUS_ANSWERED,
        replied_at_ms=int(replied_at_ms),
        reply_request_id=request_id,
        reply_sha256=digest,
    )


def mark_resident_clarification_superseded(
    handoff: ResidentClarificationHandoff,
) -> ResidentClarificationHandoff:
    if handoff.status != CLARIFICATION_STATUS_PENDING:
        return handoff
    return ResidentClarificationHandoff(
        clarification_id=handoff.clarification_id,
        parent_request_id=handoff.parent_request_id,
        root_goal_id=handoff.root_goal_id,
        prompt=handoff.prompt,
        prompt_sha256=handoff.prompt_sha256,
        advisor_request_id=handoff.advisor_request_id,
        advisor_request_sha256=handoff.advisor_request_sha256,
        advisor_response_sha256=handoff.advisor_response_sha256,
        advisor_provider_id=handoff.advisor_provider_id,
        advisor_model_id=handoff.advisor_model_id,
        consultation_index=handoff.consultation_index,
        created_at_ms=handoff.created_at_ms,
        chain_id=handoff.chain_id,
        root_request_id=handoff.root_request_id,
        chain_depth=handoff.chain_depth,
        max_chain_depth=handoff.max_chain_depth,
        prior_clarification_id=handoff.prior_clarification_id,
        status=CLARIFICATION_STATUS_SUPERSEDED,
    )


@dataclass(frozen=True, slots=True)
class ResidentClarificationReplyResult:
    ok: bool
    clarification_id: str
    parent_request_id: str = ""
    new_request_id: str = ""
    reply_sha256: str = ""
    replied_at_ms: int = 0
    code: str = ""
    detail: str = ""
    new_submission: Mapping[str, Any] | None = None
    schema: str = RESIDENT_CLARIFICATION_REPLY_RESULT_SCHEMA
    contract: str = RESIDENT_CLARIFICATION_REPLY_RESULT_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        submission = dict(self.new_submission or {})
        return {
            "schema": self.schema,
            "contract": self.contract,
            "ok": bool(self.ok),
            "code": self.code,
            "detail": self.detail,
            "clarification_id": self.clarification_id,
            "parent_request_id": self.parent_request_id,
            "new_request_id": self.new_request_id,
            "reply_sha256": self.reply_sha256,
            "replied_at_ms": int(self.replied_at_ms),
            "new_request_created": bool(self.new_request_id),
            "new_request_accepted": bool(submission.get("accepted", False)),
            "new_run_id": str(submission.get("run_id", "") or ""),
            "new_request_reason": str(submission.get("reason", "") or ""),
            "new_submission": submission,
            "old_request_resumed": False,
            "old_run_resumed": False,
            "pending_execution_queue": False,
            "reply_text_persisted": False,
            "raw_original_goal_persisted": False,
            "runtime_plan_directly_created": False,
            "runner_directly_created": False,
            "direct_execution": False,
            "input_authority": False,
            "shell_authority": False,
            "memory_write": False,
        }


def build_resident_clarification_handoff(
    *,
    parent_request_id: str,
    advisor: TypedAdvisorEscalationResult,
    created_at_ms: int,
    chain_id: str = "",
    root_request_id: str = "",
    chain_depth: int = 1,
    max_chain_depth: int = DEFAULT_MAX_CLARIFICATION_CHAIN_DEPTH,
    prior_clarification_id: str = "",
) -> ResidentClarificationHandoff:
    if not advisor.ok or not advisor.escalated or not advisor.needs_clarification:
        raise ValueError("RESIDENT_CLARIFICATION_ADVISOR_STATE_INVALID")
    depth = int(chain_depth)
    maximum = int(max_chain_depth)
    if depth < 1 or maximum < 1 or maximum > MAX_CLARIFICATION_CHAIN_DEPTH or depth > maximum:
        raise ValueError("RESIDENT_CLARIFICATION_CHAIN_BUDGET_INVALID")
    root_request = str(root_request_id or parent_request_id or "").strip()
    chain = str(chain_id or "").strip()
    if not chain:
        chain = "resident.clarification_chain." + sha256(root_request.encode("utf-8")).hexdigest()[:32]
    prompt = _prompt_from_advisor(advisor.response if isinstance(advisor.response, Mapping) else {})
    prompt_sha256 = sha256(prompt.encode("utf-8")).hexdigest()
    identity_payload = {
        "parent_request_id": str(parent_request_id or ""),
        "root_goal_id": str(advisor.root_goal_id or ""),
        "advisor_request_id": str(advisor.request_id or ""),
        "advisor_request_sha256": str(advisor.request_sha256 or ""),
        "advisor_response_sha256": str(advisor.response_sha256 or ""),
        "consultation_index": int(advisor.consultation_index),
        "prompt_sha256": prompt_sha256,
        "chain_id": chain,
        "root_request_id": root_request,
        "chain_depth": depth,
        "max_chain_depth": maximum,
        "prior_clarification_id": str(prior_clarification_id or ""),
    }
    clarification_id = "resident.clarification." + _sha256_payload(identity_payload)[:32]
    return ResidentClarificationHandoff(
        clarification_id=clarification_id,
        parent_request_id=str(parent_request_id or ""),
        root_goal_id=str(advisor.root_goal_id or ""),
        prompt=prompt,
        prompt_sha256=prompt_sha256,
        advisor_request_id=str(advisor.request_id or ""),
        advisor_request_sha256=str(advisor.request_sha256 or ""),
        advisor_response_sha256=str(advisor.response_sha256 or ""),
        advisor_provider_id=str(advisor.provider_id or ""),
        advisor_model_id=str(advisor.model_id or ""),
        consultation_index=int(advisor.consultation_index),
        created_at_ms=int(created_at_ms),
        chain_id=chain,
        root_request_id=root_request,
        chain_depth=depth,
        max_chain_depth=maximum,
        prior_clarification_id=str(prior_clarification_id or ""),
    )


__all__ = [
    "RESIDENT_CLARIFICATION_HANDOFF_SCHEMA",
    "RESIDENT_CLARIFICATION_HANDOFF_CONTRACT",
    "CLARIFICATION_STATUS_PENDING",
    "CLARIFICATION_STATUS_ANSWERED",
    "CLARIFICATION_STATUS_SUPERSEDED",
    "CLARIFICATION_STATUS_CLOSED",
    "DEFAULT_MAX_CLARIFICATION_CHAIN_DEPTH",
    "MAX_CLARIFICATION_CHAIN_DEPTH",
    "CLARIFICATION_REASON_ADVISOR",
    "DEFAULT_CLARIFICATION_PROMPT",
    "MAX_CLARIFICATION_REPLY",
    "RESIDENT_CLARIFICATION_REPLY_CONTEXT_SCHEMA",
    "RESIDENT_CLARIFICATION_REPLY_RESULT_SCHEMA",
    "ResidentClarificationReplyResult",
    "normalize_clarification_reply",
    "build_clarification_reply_goal_text",
    "mark_resident_clarification_answered",
    "mark_resident_clarification_superseded",
    "ResidentClarificationHandoff",
    "build_resident_clarification_handoff",
]
