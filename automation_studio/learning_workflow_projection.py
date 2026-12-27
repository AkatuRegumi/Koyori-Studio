from __future__ import annotations

"""Read-only Learned Capability human-workflow projection.

LWX1 deliberately derives one human-facing workflow view from already-authoritative
Resident facts.  It persists nothing, performs no mutation, and owns no Blueprint,
RuntimePlan, Runner, Capture, input, Registry, or admission authority.
"""

from copy import deepcopy
import hashlib
import json
from typing import Any, Callable, Mapping, Sequence


LEARNING_WORKFLOW_PROJECTION_SCHEMA = "koyori_learning_workflow_projection_v0_1"
LEARNING_WORKFLOW_PROJECTION_CONTRACT = (
    "read_only_source_neutral_learning_workflow_projection_over_existing_durable_facts_"
    "exact_identity_and_lineage_no_count_delta_completion_no_second_truth_store_no_mutation_"
    "no_blueprint_runtimeplan_runner_capture_input_registry_or_admission_authority_v0_1"
)

STAGE_EVIDENCE = "evidence"
STAGE_SEMANTIC_GROUNDING = "semantic_grounding"
STAGE_REALIZATION = "realization"
STAGE_BLUEPRINT_REVIEW = "blueprint_review"
STAGE_VERIFICATION = "verification"
STAGE_ADMISSION = "admission"
STAGE_ORDER = (
    STAGE_EVIDENCE,
    STAGE_SEMANTIC_GROUNDING,
    STAGE_REALIZATION,
    STAGE_BLUEPRINT_REVIEW,
    STAGE_VERIFICATION,
    STAGE_ADMISSION,
)

STATUS_COMPLETE = "COMPLETE"
STATUS_PENDING_HUMAN = "PENDING_HUMAN"
STATUS_READY_MECHANICAL = "READY_MECHANICAL"
STATUS_BLOCKED = "BLOCKED"
STATUS_REJECTED = "REJECTED"

SOURCE_HUMAN = "human_demonstration"
SOURCE_AMBIENT = "ambient_learning"
SOURCE_UNKNOWN = "unknown"

LEARNING_WORKFLOW_FACET_NAMES = (
    "learning_projection",
    "grounding_reviews",
    "candidate_status",
    "candidate_pending",
    "realization_reviews",
    "admission_status",
    "admission_pending",
    "ambient_realization",
)


def collect_learning_workflow_facets(
    *,
    learning_projection_reader: Callable[[], Any] | None,
    grounding_reviews_reader: Callable[[], Any] | None,
    candidate_status_reader: Callable[[], Any] | None,
    candidate_pending_reader: Callable[[], Any] | None,
    realization_reviews_reader: Callable[[], Any] | None,
    admission_status_reader: Callable[[], Any] | None,
    admission_pending_reader: Callable[[], Any] | None,
    ambient_realization_reader: Callable[[], Any] | None,
) -> dict[str, Any]:
    """Read the canonical LWX1 facet family with one fail-closed policy.

    This helper owns no durable state and performs no mutation.  It only invokes
    the supplied read-only owner callbacks, requires mapping-shaped results, and
    preserves missing/read failures as explicit facet facts for the existing
    pure workflow projector.
    """

    readers_by_name = {
        "learning_projection": learning_projection_reader,
        "grounding_reviews": grounding_reviews_reader,
        "candidate_status": candidate_status_reader,
        "candidate_pending": candidate_pending_reader,
        "realization_reviews": realization_reviews_reader,
        "admission_status": admission_status_reader,
        "admission_pending": admission_pending_reader,
        "ambient_realization": ambient_realization_reader,
    }
    facets: dict[str, Any] = {}
    for name in LEARNING_WORKFLOW_FACET_NAMES:
        reader = readers_by_name[name]
        if not callable(reader):
            facets[name] = {
                "ok": False,
                "error": f"LWX1_FACET_READER_UNAVAILABLE:{name}",
            }
            continue
        try:
            value = reader()
        except Exception as exc:
            facets[name] = {
                "ok": False,
                "error": f"{type(exc).__name__}: {exc}",
            }
            continue
        if not isinstance(value, Mapping):
            facets[name] = {
                "ok": False,
                "error": (
                    f"LWX1_FACET_READ_RESULT_MAPPING_REQUIRED:{name}:"
                    f"{type(value).__name__}"
                ),
            }
            continue
        facets[name] = {
            "ok": True,
            "result": deepcopy(dict(value)),
        }
    return facets


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _stable_id(prefix: str, *parts: str) -> str:
    payload = _canonical_json([str(item or "") for item in parts]).encode("utf-8")
    return f"{prefix}." + hashlib.sha256(payload).hexdigest()[:24]


def _mapping(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _list_of_mappings(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    return [dict(item) for item in value if isinstance(item, Mapping)]


def _facet_result(facets: Mapping[str, Any], name: str) -> dict[str, Any]:
    raw = facets.get(name, {})
    if not isinstance(raw, Mapping):
        return {}
    if "ok" in raw and ("result" in raw or "error" in raw):
        if not bool(raw.get("ok", False)):
            return {}
        return _mapping(raw.get("result"))
    return dict(raw)


def _facet_health(facets: Mapping[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for name in sorted(str(key) for key in facets.keys()):
        raw = facets.get(name, {})
        if isinstance(raw, Mapping) and "ok" in raw and ("result" in raw or "error" in raw):
            result[name] = {
                "ok": bool(raw.get("ok", False)),
                "error": str(raw.get("error", "") or ""),
            }
        else:
            result[name] = {"ok": isinstance(raw, Mapping), "error": ""}
    return result


def _normalized_pending_reviews(pending: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Normalize manual GR1 and Ambient GR2 pending review subjects without Qt."""

    candidates: list[dict[str, Any]] = []
    for raw_request in _list_of_mappings(pending.get("pending_requests", [])):
        request_id = str(raw_request.get("request_id", "") or "").strip()
        if not request_id:
            continue
        source_kind = str(raw_request.get("review_source_kind", "") or "").strip()
        created_at_ms = int(raw_request.get("created_at_ms", 0) or 0)
        if source_kind == "ambient_stable_recurrence_pattern" or request_id.startswith("gr2.ambient.request."):
            disposition = str(raw_request.get("review_disposition", "") or "").lower()
            if disposition not in {"", "pending", "item_pending"}:
                continue
            subject_id = str(
                raw_request.get("review_subject_id", "")
                or raw_request.get("source_pattern_candidate_id", "")
                or ""
            ).strip()
            if not subject_id:
                continue
            context = _mapping(raw_request.get("review_context"))
            candidates.append(
                {
                    "request_id": request_id,
                    "subject_id": subject_id,
                    "source_kind": SOURCE_AMBIENT,
                    "created_at_ms": created_at_ms,
                    "transition_support_signature_hash": str(
                        context.get("transition_support_signature_hash", "") or ""
                    ),
                }
            )
            continue

        for item in _list_of_mappings(raw_request.get("review_items", [])):
            disposition = str(item.get("review_disposition", "") or "").lower()
            if disposition not in {"", "pending", "item_pending"}:
                continue
            subject_id = str(item.get("stable_recurrence_core_candidate_id", "") or "").strip()
            if not subject_id:
                continue
            candidates.append(
                {
                    "request_id": request_id,
                    "subject_id": subject_id,
                    "source_kind": SOURCE_HUMAN,
                    "created_at_ms": created_at_ms,
                    "transition_support_signature_hash": str(
                        item.get("transition_support_signature_hash", "") or ""
                    ),
                }
            )
    candidates.sort(
        key=lambda item: (
            int(item.get("created_at_ms", 0) or 0),
            str(item.get("request_id", "") or ""),
            str(item.get("subject_id", "") or ""),
        ),
        reverse=True,
    )
    return candidates


def _ambient_identity_maps(ambient: Mapping[str, Any]) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
    by_proposal: dict[str, dict[str, Any]] = {}
    residual_by_resolution: dict[str, str] = {}
    for candidate in _list_of_mappings(ambient.get("candidates", [])):
        provenance = _mapping(candidate.get("provenance"))
        proposal_id = str(provenance.get("source_capability_candidate_proposal_id", "") or "").strip()
        resolution_id = str(
            provenance.get("source_capability_candidate_grounding_resolution_id", "") or ""
        ).strip()
        if proposal_id:
            by_proposal[proposal_id] = candidate
        if resolution_id and proposal_id:
            by_proposal.setdefault(resolution_id, candidate)
    for residual in _list_of_mappings(ambient.get("residuals", [])):
        resolution_id = str(residual.get("resolution_id", "") or "").strip()
        if resolution_id:
            residual_by_resolution[resolution_id] = str(residual.get("reason", "") or "")
    return by_proposal, residual_by_resolution


def _source_kind_for_candidate(
    candidate: Mapping[str, Any],
    *,
    ambient_by_identity: Mapping[str, Mapping[str, Any]],
    ambient_residual_by_resolution: Mapping[str, str],
) -> tuple[str, dict[str, Any]]:
    proposal_id = str(candidate.get("source_capability_candidate_proposal_id", "") or "")
    resolution_id = str(candidate.get("hd10c_resolution_id", "") or "")
    ambient_candidate = _mapping(ambient_by_identity.get(proposal_id) or ambient_by_identity.get(resolution_id))

    # Hotfix9: source kind is already present in the upstream grounded-subject
    # provenance carried by HD9I/HD10A.  Use that read-only fact before HD10C
    # exists instead of waiting for the downstream Ambient realization bridge.
    # Mixed-source candidates stay explicitly unknown rather than guessing.
    raw_source_kinds = sorted({
        str(value or "").strip()
        for value in list(candidate.get("supporting_grounded_source_kinds", []) or [])
        if str(value or "").strip()
    })
    if raw_source_kinds == ["manual_hd9b_supervised_semantic_grounding"]:
        if ambient_candidate:
            return SOURCE_UNKNOWN, {}
        return SOURCE_HUMAN, {}
    if raw_source_kinds == ["ambient_gr2_supervised_semantic_grounding"]:
        return SOURCE_AMBIENT, ambient_candidate
    if raw_source_kinds:
        return SOURCE_UNKNOWN, {}

    # Backward-compatible fallback for older projections that did not expose
    # upstream supporting source kinds.
    if ambient_candidate:
        return SOURCE_AMBIENT, ambient_candidate
    residual_reason = str(ambient_residual_by_resolution.get(resolution_id, "") or "")
    if residual_reason == "AL2_AMBIENT_REALIZATION_SOURCE_KIND_NOT_PURE_AMBIENT":
        return SOURCE_HUMAN, {}
    return SOURCE_UNKNOWN, {}


def _best_review(
    records: Sequence[Mapping[str, Any]],
    *,
    source_set_hash: str,
    resolution_id: str,
) -> dict[str, Any]:
    matches = [
        dict(item)
        for item in records
        if str(item.get("source_set_hash", "") or "") == source_set_hash
        and str(item.get("source_capability_candidate_grounding_resolution_id", "") or "") == resolution_id
    ]
    if not matches:
        return {}
    matches.sort(
        key=lambda item: (
            int(item.get("reviewed_at_ms", 0) or item.get("registered_at_ms", 0) or 0),
            str(item.get("review_id", "") or ""),
        ),
        reverse=True,
    )
    return matches[0]


def _binding_for_resolution(admission: Mapping[str, Any], resolution_id: str) -> dict[str, Any]:
    for item in _list_of_mappings(admission.get("candidates", [])):
        if str(item.get("source_capability_candidate_grounding_resolution_id", "") or "") == resolution_id:
            return item
    return {}


def _arm_for_resolution(candidate_status: Mapping[str, Any], resolution_id: str) -> dict[str, Any]:
    # ``armed_verifications`` intentionally contains active ARMED rows only.  Once
    # verification reaches EVIDENCE_COMPLETE, terminal workflow projection still
    # needs the exact arm lineage.  Newer Residents expose ``verification_arms``
    # with all durable states; keep the active-only surface as a compatibility
    # fallback for older live Residents.
    raw = candidate_status.get("verification_arms", None)
    candidates = _list_of_mappings(raw) if isinstance(raw, list) else []
    if not candidates:
        candidates = _list_of_mappings(candidate_status.get("armed_verifications", []))
    matches = [
        item
        for item in candidates
        if str(item.get("source_capability_candidate_grounding_resolution_id", "") or "") == resolution_id
    ]
    if not matches:
        return {}
    state_rank = {"EVIDENCE_COMPLETE": 0, "ARMED": 1, "DISARMED": 2}
    matches.sort(
        key=lambda item: (
            state_rank.get(str(item.get("state", "") or ""), 9),
            str(item.get("arm_id", "") or ""),
        )
    )
    return matches[0]


def _stage(stage_id: str, status: str, *, summary: str, human_authority_required: bool = False, details: Mapping[str, Any] | None = None) -> dict[str, Any]:
    return {
        "stage_id": stage_id,
        "status": status,
        "summary": str(summary),
        "human_authority_required": bool(human_authority_required),
        "details": deepcopy(dict(details or {})),
    }


def _candidate_subject(
    *,
    source_set_hash: str,
    candidate: Mapping[str, Any],
    ambient_by_identity: Mapping[str, Mapping[str, Any]],
    ambient_residual_by_resolution: Mapping[str, str],
    review_records: Sequence[Mapping[str, Any]],
    candidate_status: Mapping[str, Any],
    admission_pending: Mapping[str, Any],
) -> dict[str, Any]:
    proposal_id = str(candidate.get("source_capability_candidate_proposal_id", "") or "").strip()
    assessment_id = str(candidate.get("source_capability_candidate_admission_assessment_id", "") or "").strip()
    resolution_id = str(candidate.get("hd10c_resolution_id", "") or "").strip()
    subject_identity_key = proposal_id or assessment_id or resolution_id
    workflow_subject_id = _stable_id("lwx.subject", source_set_hash, subject_identity_key)

    source_kind, ambient_candidate = _source_kind_for_candidate(
        candidate,
        ambient_by_identity=ambient_by_identity,
        ambient_residual_by_resolution=ambient_residual_by_resolution,
    )
    labels = [str(item) for item in list(candidate.get("human_semantic_labels", []) or []) if str(item).strip()]
    semantic_role = str(ambient_candidate.get("semantic_action_role", "") or "").strip()
    environment_contract_id = str(ambient_candidate.get("environment_contract_id", "") or "").strip()
    intent_family = semantic_role or (labels[0] if labels else "")

    grounded = bool(candidate.get("hd10c_grounded", False)) and bool(resolution_id)
    review = _best_review(
        review_records,
        source_set_hash=source_set_hash,
        resolution_id=resolution_id,
    ) if resolution_id else {}
    review_status = str(review.get("status", "") or "")
    review_approved = review_status == "APPROVED"
    review_rejected = review_status == "REJECTED"

    binding = _binding_for_resolution(admission_pending, resolution_id) if resolution_id else {}
    arm = _arm_for_resolution(candidate_status, resolution_id) if resolution_id else {}
    verified_runs = int(
        binding.get("verified_transition_run_count", arm.get("captured_successful_run_count", 0)) or 0
    )
    minimum_runs = int(binding.get("minimum_causal_run_count", 2) or 2)
    verification_complete = bool(binding.get("admission_ready", False)) or verified_runs >= minimum_runs
    admission_decided = bool(binding.get("explicit_admission_decided", False))
    admission_decision = str(binding.get("admission_decision", "") or "")
    installed = bool(binding.get("library_membership_installed", False))

    stages: list[dict[str, Any]] = [
        _stage(
            STAGE_EVIDENCE,
            STATUS_COMPLETE,
            summary="已有可复用的示教记录，可以继续确认动作。",
            details={"source_set_hash": source_set_hash, "proposal_id": proposal_id},
        ),
        _stage(
            STAGE_SEMANTIC_GROUNDING,
            STATUS_COMPLETE if grounded else STATUS_PENDING_HUMAN,
            summary=(
                "已确认这个动作的含义。"
                if grounded
                else "请确认要学习的动作和成功条件。"
            ),
            human_authority_required=not grounded,
            details={
                "resolution_id": resolution_id,
                "blocking_requirement_ids": list(
                    candidate.get("hd10c_blocking_requirement_ids", []) or []
                ),
            },
        ),
    ]

    if review:
        realization_status = STATUS_COMPLETE
        realization_summary = "已生成蓝图草稿，已提交审核。"
    elif not grounded:
        realization_status = STATUS_BLOCKED
        realization_summary = "先确认动作含义，再生成草稿。"
    elif source_kind == SOURCE_AMBIENT:
        realization_status = STATUS_PENDING_HUMAN
        realization_summary = "旁观学习需要你补充产生变化的具体操作。"
    else:
        realization_status = STATUS_READY_MECHANICAL
        realization_summary = "可以生成待审蓝图草稿。"
    stages.append(
        _stage(
            STAGE_REALIZATION,
            realization_status,
            summary=realization_summary,
            human_authority_required=(source_kind == SOURCE_AMBIENT and grounded and not review),
            details={
                "target_path": str(review.get("target_path", "") or ""),
                "source_kind": source_kind,
            },
        )
    )

    if not review:
        blueprint_review_status = STATUS_BLOCKED
        blueprint_review_summary = "生成草稿后才能审核。"
    elif review_status == "PENDING_REVIEW":
        blueprint_review_status = STATUS_PENDING_HUMAN
        blueprint_review_summary = "生成的草稿正等待你审核。"
    elif review_approved:
        blueprint_review_status = STATUS_COMPLETE
        blueprint_review_summary = "蓝图已通过人工审核。"
    elif review_rejected:
        blueprint_review_status = STATUS_REJECTED
        blueprint_review_summary = "草稿已被拒绝，请修改或重新生成。"
    else:
        blueprint_review_status = STATUS_BLOCKED
        blueprint_review_summary = "暂时无法确认蓝图审核状态。"
    stages.append(
        _stage(
            STAGE_BLUEPRINT_REVIEW,
            blueprint_review_status,
            summary=blueprint_review_summary,
            human_authority_required=bool(review and review_status == "PENDING_REVIEW"),
            details={
                "review_id": str(review.get("review_id", "") or ""),
                "review_status": review_status,
                "target_path": str(review.get("target_path", "") or ""),
                "final_blueprint_sha256": str(review.get("final_blueprint_sha256", "") or ""),
            },
        )
    )

    if not review_approved:
        verification_status = STATUS_BLOCKED
        verification_summary = "蓝图通过审核后才能试跑验证。"
    elif verification_complete:
        verification_status = STATUS_COMPLETE
        verification_summary = f"已完成验证（{verified_runs}/{minimum_runs} 次）。"
    else:
        verification_status = STATUS_PENDING_HUMAN
        verification_summary = f"请确认是否允许真实输入验证（已验证 {verified_runs}/{minimum_runs} 次）。"
    stages.append(
        _stage(
            STAGE_VERIFICATION,
            verification_status,
            summary=verification_summary,
            human_authority_required=review_approved and not verification_complete,
            details={
                "arm_id": str(arm.get("arm_id", "") or ""),
                "blueprint_path": str(
                    arm.get("blueprint_path", "") or review.get("target_path", "") or ""
                ),
                "verified_transition_run_count": verified_runs,
                "minimum_causal_run_count": minimum_runs,
                "admission_ready": bool(binding.get("admission_ready", False)),
            },
        )
    )

    if installed:
        admission_stage_status = STATUS_COMPLETE
        admission_summary = "能力已加入能力库。"
    elif admission_decided and admission_decision == "reject":
        admission_stage_status = STATUS_REJECTED
        admission_summary = "入库申请已被拒绝。"
    elif bool(binding.get("admission_ready", False)) and not admission_decided:
        admission_stage_status = STATUS_PENDING_HUMAN
        admission_summary = "已完成验证，等待你决定是否批准入库。"
    else:
        admission_stage_status = STATUS_BLOCKED
        admission_summary = "完成审核与验证后才能申请入库。"
    stages.append(
        _stage(
            STAGE_ADMISSION,
            admission_stage_status,
            summary=admission_summary,
            human_authority_required=(
                bool(binding.get("admission_ready", False)) and not admission_decided and not installed
            ),
            details={
                "binding_id": str(
                    binding.get("source_capability_candidate_verified_evidence_binding_id", "") or ""
                ),
                "blocking_requirement_ids": list(binding.get("blocking_requirement_ids", []) or []),
                "admission_ready": bool(binding.get("admission_ready", False)),
                "explicit_admission_decided": admission_decided,
                "admission_decision": admission_decision,
                "admission_id": str(binding.get("admission_id", "") or ""),
                "library_membership_installed": installed,
            },
        )
    )

    completed_stages = [stage["stage_id"] for stage in stages if stage["status"] == STATUS_COMPLETE]
    current_stage = STAGE_ADMISSION
    for stage in stages:
        if stage["status"] != STATUS_COMPLETE:
            current_stage = str(stage["stage_id"])
            break

    mechanical_steps: list[str] = []
    if not grounded:
        next_action = {
            "action_id": "ground_candidate_semantics",
            "authority_kind": "human_judgment",
            "summary": "请确认或更正这个动作的含义。",
        }
    elif not review and source_kind == SOURCE_AMBIENT:
        next_action = {
            "action_id": "confirm_causal_primitive",
            "authority_kind": "human_judgment",
            "summary": "请指定产生变化的键鼠操作，系统不会根据画面猜测。",
        }
    elif not review:
        mechanical_steps.append("materialize_normal_blueprint_draft")
        next_action = {
            "action_id": "review_blueprint_draft",
            "authority_kind": "human_judgment",
            "summary": "准备好蓝图草稿后，请逐项核对。",
        }
    elif review_status == "PENDING_REVIEW":
        next_action = {
            "action_id": "review_blueprint_draft",
            "authority_kind": "human_judgment",
            "summary": "请审核当前蓝图草稿，选择批准或拒绝。",
        }
    elif review_rejected:
        next_action = {
            "action_id": "revise_or_regenerate_blueprint_draft",
            "authority_kind": "human_judgment",
            "summary": "请修改或重新生成草稿，再次提交审核。",
        }
    elif review_approved and not verification_complete:
        if not arm:
            mechanical_steps.append("arm_existing_hd12b_verification")
        next_action = {
            "action_id": "authorize_canonical_verification_run",
            "authority_kind": "human_real_input_authorization",
            "summary": f"请确认是否允许下一次真实输入验证（已验证 {verified_runs}/{minimum_runs} 次）。",
        }
    elif bool(binding.get("admission_ready", False)) and not admission_decided:
        next_action = {
            "action_id": "approve_or_reject_capability_admission",
            "authority_kind": "human_admission_authority",
            "summary": "请决定是否将已验证的能力加入能力库。",
        }
    elif installed:
        next_action = {
            "action_id": "none",
            "authority_kind": "none",
            "summary": "已完成，能力已入库。",
        }
    elif admission_decided and admission_decision == "reject":
        next_action = {
            "action_id": "none",
            "authority_kind": "none",
            "summary": "入库申请已被拒绝，本次学习结束。",
        }
    else:
        next_action = {
            "action_id": "inspect_blockers",
            "authority_kind": "none",
            "summary": "请先检查尚未满足的条件。",
        }

    # ``blocking_reasons`` is a projection of blockers that still prevent the
    # *current* next action.  HD10C/HD10D retain historical requirement ids for
    # provenance even after those requirements have been satisfied.  Carrying
    # those historical ids into a terminal INSTALLED subject makes the workflow
    # self-contradictory (all six stages COMPLETE while blockers still remain)
    # and breaks exact-subject acceptance/salvage.  Terminal outcomes therefore
    # have no active blockers; the original requirement ids remain preserved in
    # the per-stage details above.
    blocking_reasons: list[str] = []
    if not installed and not (admission_decided and admission_decision == "reject"):
        for raw in list(candidate.get("hd10c_blocking_requirement_ids", []) or []):
            code = str(raw or "").strip()
            if code and code not in blocking_reasons:
                blocking_reasons.append(code)
        for raw in list(binding.get("blocking_requirement_ids", []) or []):
            code = str(raw or "").strip()
            if code and code not in blocking_reasons:
                blocking_reasons.append(code)
        if review_rejected and "BLUEPRINT_REVIEW_REJECTED" not in blocking_reasons:
            blocking_reasons.append("BLUEPRINT_REVIEW_REJECTED")

    workflow_state = "ACTIVE"
    if installed:
        workflow_state = "INSTALLED"
    elif admission_decided and admission_decision == "reject":
        workflow_state = "ADMISSION_REJECTED"
    elif review_rejected:
        workflow_state = "NEEDS_REWORK"

    return {
        "workflow_subject_id": workflow_subject_id,
        "identity_scope": "candidate_workflow",
        "workflow_state": workflow_state,
        "source_kind": source_kind,
        "semantic_identity": {
            "intent_family": intent_family,
            "human_semantic_labels": labels,
            "environment_contract_id": environment_contract_id,
            "before_human_literal": str(
                candidate.get("candidate_precondition_normalized_human_literal", "") or ""
            ),
            "after_human_literal": str(
                candidate.get("candidate_post_effect_normalized_human_literal", "") or ""
            ),
        },
        "current_stage": current_stage,
        "completed_stages": completed_stages,
        "stages": stages,
        "next_human_action": next_action,
        "mechanical_steps_before_human_action": mechanical_steps,
        "blocking_reasons": blocking_reasons,
        "linked_durable_facts": {
            "source_set_hash": source_set_hash,
            "assessment_id": assessment_id,
            "proposal_id": proposal_id,
            "resolution_id": resolution_id,
            "review_id": str(review.get("review_id", "") or ""),
            "reviewed_blueprint_sha256": str(review.get("final_blueprint_sha256", "") or ""),
            "verification_arm_id": str(arm.get("arm_id", "") or ""),
            "verified_evidence_binding_id": str(
                binding.get("source_capability_candidate_verified_evidence_binding_id", "") or ""
            ),
            "admission_id": str(binding.get("admission_id", "") or ""),
        },
    }


def _pending_review_subject(review: Mapping[str, Any]) -> dict[str, Any]:
    request_id = str(review.get("request_id", "") or "")
    subject_id = str(review.get("subject_id", "") or "")
    source_kind = str(review.get("source_kind", SOURCE_UNKNOWN) or SOURCE_UNKNOWN)
    return {
        "workflow_subject_id": _stable_id("lwx.review", request_id, subject_id),
        "identity_scope": "pre_candidate_review",
        "workflow_state": "ACTIVE",
        "created_at_ms": int(review.get("created_at_ms", 0) or 0),
        "source_kind": source_kind,
        "semantic_identity": {
            "intent_family": "",
            "human_semantic_labels": [],
            "environment_contract_id": "",
            "before_human_literal": "",
            "after_human_literal": "",
        },
        "current_stage": STAGE_SEMANTIC_GROUNDING,
        "completed_stages": [STAGE_EVIDENCE],
        "stages": [
            _stage(
                STAGE_EVIDENCE,
                STATUS_COMPLETE,
                summary="已有稳定的学习记录，可以核对动作含义。",
                details={
                    "request_id": request_id,
                    "subject_id": subject_id,
                    "transition_support_signature_hash": str(
                        review.get("transition_support_signature_hash", "") or ""
                    ),
                },
            ),
            _stage(
                STAGE_SEMANTIC_GROUNDING,
                STATUS_PENDING_HUMAN,
                summary="请先审核动作含义。",
                human_authority_required=True,
            ),
            _stage(STAGE_REALIZATION, STATUS_BLOCKED, summary="确认动作含义后才能生成草稿。"),
            _stage(STAGE_BLUEPRINT_REVIEW, STATUS_BLOCKED, summary="生成草稿后才能审核。"),
            _stage(STAGE_VERIFICATION, STATUS_BLOCKED, summary="蓝图通过审核后才能验证。"),
            _stage(STAGE_ADMISSION, STATUS_BLOCKED, summary="验证通过后才能申请入库。"),
        ],
        "next_human_action": {
            "action_id": "review_semantic_grounding",
            "authority_kind": "human_judgment",
            "summary": "请核对这条动作记录，选择接受、稍后处理或拒绝。",
        },
        "mechanical_steps_before_human_action": [],
        "blocking_reasons": [],
        "linked_durable_facts": {
            "grounding_request_id": request_id,
            "grounding_subject_id": subject_id,
        },
    }


def build_learning_workflow_projection(facets: Mapping[str, Any]) -> dict[str, Any]:
    """Derive a source-neutral, restart-safe workflow projection from read-only facts.

    ``facets`` may contain either direct typed-control result mappings or the
    ``{"ok": bool, "result": ...}`` wrappers used by the Desktop Shell.  Failed
    reads remain visible in ``facet_health`` and never become invented completion.
    """

    facet_map = dict(facets or {})
    grounding_reviews = _facet_result(facet_map, "grounding_reviews")
    candidate_pending = _facet_result(facet_map, "candidate_pending")
    candidate_status = _facet_result(facet_map, "candidate_status")
    realization_reviews = _facet_result(facet_map, "realization_reviews")
    admission_pending = _facet_result(facet_map, "admission_pending")
    admission_status = _facet_result(facet_map, "admission_status")
    learning_projection = _facet_result(facet_map, "learning_projection")
    ambient_realization = _facet_result(facet_map, "ambient_realization")

    source_set_hash = str(candidate_pending.get("source_set_hash", "") or "")
    review_records = _list_of_mappings(realization_reviews.get("records", []))
    ambient_by_identity, ambient_residuals = _ambient_identity_maps(ambient_realization)

    subjects: list[dict[str, Any]] = []
    for candidate in _list_of_mappings(candidate_pending.get("candidates", [])):
        subjects.append(
            _candidate_subject(
                source_set_hash=source_set_hash,
                candidate=candidate,
                ambient_by_identity=ambient_by_identity,
                ambient_residual_by_resolution=ambient_residuals,
                review_records=review_records,
                candidate_status=candidate_status,
                admission_pending=admission_pending,
            )
        )

    # A new Grounding Review is a first-class workflow subject even when older
    # HD10A/B candidates already exist.  Hiding pending review subjects behind
    # any existing candidate makes a fresh demonstration impossible to reach
    # from the normal-user Learning Workflow surface and can route the operator
    # into an older, already-frozen source set.
    pending_reviews = _normalized_pending_reviews(grounding_reviews)
    subjects.extend(_pending_review_subject(review) for review in pending_reviews)

    subjects.sort(
        key=lambda item: (
            item.get("workflow_state") in {"INSTALLED", "ADMISSION_REJECTED"},
            str(item.get("workflow_subject_id", "") or ""),
        )
    )
    current_subject = deepcopy(subjects[0]) if subjects else None

    evidence_summary = {
        "source_count": int(learning_projection.get("source_count", 0) or 0),
        "largest_ready_cohort_size": int(
            learning_projection.get("largest_ready_cohort_size", 0) or 0
        ),
        "automatic_batch_size": int(learning_projection.get("automatic_batch_size", 0) or 0),
        "pending_grounding_review_count": int(
            grounding_reviews.get("pending_request_count", 0) or 0
        ),
        "candidate_count": int(candidate_pending.get("candidate_count", len(subjects)) or 0),
        "library_membership_install_count": int(
            admission_status.get("library_membership_install_count", 0) or 0
        ),
    }

    return {
        "schema": LEARNING_WORKFLOW_PROJECTION_SCHEMA,
        "contract": LEARNING_WORKFLOW_PROJECTION_CONTRACT,
        "ok": True,
        "projection_kind": "derived_read_only_view",
        "subject_count": len(subjects),
        "current_subject": current_subject,
        "subjects": deepcopy(subjects),
        "evidence_summary": evidence_summary,
        "facet_health": _facet_health(facet_map),
        "completion_identity_uses_count_deltas": False,
        "durable_fact_identity_reused": True,
        "persistent_state_created": False,
        "mutation_authority": False,
        "blueprint_authority": False,
        "runtime_plan_authority": False,
        "runner_authority": False,
        "capture_authority": False,
        "input_authority": False,
        "registry_mutation_authority": False,
        "admission_authority": False,
    }


__all__ = [
    "LEARNING_WORKFLOW_PROJECTION_SCHEMA",
    "LEARNING_WORKFLOW_PROJECTION_CONTRACT",
    "LEARNING_WORKFLOW_FACET_NAMES",
    "STAGE_ORDER",
    "collect_learning_workflow_facets",
    "build_learning_workflow_projection",
]
