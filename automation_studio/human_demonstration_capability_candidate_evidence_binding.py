from __future__ import annotations

"""HD10D verified executable/transition evidence binding and explicit review handling.

HD10D consumes committed HD10C grounding resolutions and may satisfy only the
remaining pre-admission evidence requirements.  It binds existing product-owned
facts and explicit review records; it does not execute a Blueprint, invoke a Runner,
observe Capture/input, materialize a LearnedCapabilityManifest, or mutate the
LearnedCapabilityRegistry.

Two authority families are deliberately separate:

* ``canonical_product_evidence`` may prove exact Saved Blueprint integrity and bind
  successful canonical product transitions to the already-grounded SC1
  precondition/effect/verification facts.  A bounded causal binding requires at
  least two distinct successful canonical runs.
* ``explicit_human_review`` / ``approved_project_review`` may resolve semantic
  boundary/granularity review and explicit counterevidence/source-ambiguity
  handling.  Review may never select a behavior variant as canonical action identity.

Even when every evidence requirement is satisfied, HD10D stops at
``admission_ready=True``.  Admission and manifest/registry mutation are later facts.
"""

from copy import deepcopy
from hashlib import sha256
import json
import math
from pathlib import Path
from typing import Any, Mapping, Sequence
from automation_studio.action_effect_verification import causal_scene_boundary

from automation_studio.blueprint_v2 import load_blueprint_v2, project_uid
from automation_studio.canonical_product_run_service import (
    CANONICAL_PRODUCT_RUN_SERVICE_CONTRACT,
    CANONICAL_PRODUCT_RUN_SERVICE_SCHEMA,
    PRODUCT_RUN_COMPLETED,
)
from automation_studio.human_demonstration_capability_candidate_grounding_resolution import (
    HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_GROUNDING_PROJECTION_SCHEMA,
    validate_human_demonstration_capability_candidate_grounding_resolution,
)
from automation_studio.learned_capability_manifest import (
    LearnedCapabilityExecutableReference,
    LearnedCapabilityPortSignature,
)
from automation_studio.learned_capability_semantic_contract import (
    CanonicalSceneStatePredicate,
    normalize_scene_state_predicate,
    normalize_scene_state_verification,
    normalize_verified_scene_state_effect,
)


HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_EVIDENCE_PACKET_SCHEMA = (
    "human_demonstration_capability_candidate_verified_evidence_packet_v0_1"
)
HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_EVIDENCE_PACKET_CONTRACT = (
    "source_bound_hd10d_canonical_product_or_explicit_review_evidence_packet_no_execution_"
    "authority_no_admission_v0_1"
)
HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_EVIDENCE_BINDING_PROJECTION_SCHEMA = (
    "human_demonstration_capability_candidate_verified_evidence_binding_projection_v0_1"
)
HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_EVIDENCE_BINDING_SCHEMA = (
    "human_demonstration_capability_candidate_verified_evidence_binding_v0_1"
)
HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_EVIDENCE_BINDING_RESIDUAL_SCHEMA = (
    "human_demonstration_capability_candidate_verified_evidence_binding_residual_v0_1"
)
HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_EVIDENCE_BINDING_CONTRACT = (
    "deterministic_fail_closed_hd10d_verified_executable_transition_causal_boundary_granularity_"
    "evidence_binding_over_validated_hd10c_resolutions_exact_saved_blueprint_hash_export_interface_"
    "and_port_integrity_two_distinct_canonical_success_runs_for_bounded_causal_binding_explicit_"
    "human_or_project_review_for_semantic_boundary_granularity_counterevidence_and_source_ambiguity_"
    "preserve_all_hd9_evidence_no_behavior_variant_action_identity_no_admission_no_manifest_no_"
    "registry_no_blueprint_materialization_no_runtimeplan_runner_capture_input_or_model_authority_v0_1"
)

MAX_SOURCES = 128
MAX_PACKETS = 8192
MAX_BINDINGS = 8192
MAX_RESIDUALS = 32768
MAX_RUNS_PER_PACKET = 64
MAX_TEXT = 4096
MIN_CAUSAL_RUNS = 2

PRODUCT_EVIDENCE_AUTHORITY = "canonical_product_evidence"
REVIEW_AUTHORITIES = frozenset({"explicit_human_review", "approved_project_review"})
EVIDENCE_AUTHORITY_KINDS = frozenset({PRODUCT_EVIDENCE_AUTHORITY, *REVIEW_AUTHORITIES})

HD10D_PRODUCT_REQUIREMENTS = frozenset(
    {
        "executable_blueprint_reference_grounding",
        "semantic_precondition_verification",
        "semantic_effect_verification",
        "causal_binding_verification",
    }
)
HD10D_REVIEW_REQUIREMENTS = frozenset(
    {
        "capability_boundary_verification",
        "capability_granularity_verification",
        "source_identity_ambiguity_resolution_or_admission_policy_handling",
        "counterevidence_review_or_admission_policy_handling",
    }
)
HD10D_SUPPORTED_REQUIREMENTS = frozenset(
    set(HD10D_PRODUCT_REQUIREMENTS) | set(HD10D_REVIEW_REQUIREMENTS)
)


class HumanDemonstrationCapabilityCandidateEvidenceBindingError(RuntimeError):
    pass


def _canonical_json(payload: Any) -> bytes:
    return json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def _sha256(payload: Any) -> str:
    return "sha256:" + sha256(_canonical_json(payload)).hexdigest()


def _file_sha256(path: Path) -> str:
    return "sha256:" + sha256(path.read_bytes()).hexdigest()


def _stable_text(value: Any, *, code: str) -> str:
    if not isinstance(value, str):
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(code)
    text = value.strip()
    if not text or len(text) > MAX_TEXT or any(ord(ch) < 32 for ch in text):
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(code)
    return text


def _strict_keys(payload: Mapping[str, Any], allowed: set[str], code: str) -> None:
    extra = sorted(str(key) for key in set(payload) - allowed)
    if extra:
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            f"{code}:{','.join(extra)}"
        )


def _string_list(value: Any, *, code: str, allow_empty: bool = False) -> list[str]:
    if not isinstance(value, list):
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(code)
    result = [_stable_text(item, code=code) for item in value]
    if not allow_empty and not result:
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(code)
    if len(result) != len(set(result)):
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(code)
    return sorted(result)


def _packet_id(packet_hash: str) -> str:
    return "hd10d.evidence." + packet_hash[7:31]


def _binding_id(source_hash: str, resolution_id: str, evidence_ids: Sequence[str]) -> str:
    return "hd10d.binding." + _sha256(
        {
            "source_hd10c_projection_hash": source_hash,
            "source_capability_candidate_grounding_resolution_id": resolution_id,
            "verified_evidence_ids": sorted(evidence_ids),
            "contract": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_EVIDENCE_BINDING_CONTRACT,
        }
    )[7:31]


def _residual_id(source_hash: str, upstream_id: str) -> str:
    return "hd10d.residual." + _sha256(
        {
            "source_hd10c_projection_hash": source_hash,
            "source_hd10c_residual_id": upstream_id,
            "contract": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_EVIDENCE_BINDING_CONTRACT,
        }
    )[7:31]


def _run_evidence_id(run_id: str, receipt: Mapping[str, Any], pre_id: str, post_id: str) -> str:
    return "hd10d.run." + _sha256(
        {
            "run_id": run_id,
            "receipt": receipt,
            "pre_scene_state_id": pre_id,
            "post_scene_state_id": post_id,
        }
    )[7:31]


def _review_id(kind: str, payload: Mapping[str, Any]) -> str:
    return "hd10d.review." + _sha256({"kind": kind, "payload": payload})[7:31]


def _bool_exact(value: Any, *, code: str) -> bool:
    if not isinstance(value, bool):
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(code)
    return value


def _nonnegative_int(value: Any, *, code: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(code)
    return int(value)


def _normalize_scene_snapshot(payload: Any, *, code: str) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(code)
    data = dict(payload)
    _strict_keys(
        data,
        {"scene_state_id", "observed_at_monotonic_ms", "state"},
        f"{code}_ADDITIONAL_FIELD",
    )
    scene_id = _stable_text(data.get("scene_state_id"), code=f"{code}_ID_INVALID")
    observed = _nonnegative_int(
        data.get("observed_at_monotonic_ms"), code=f"{code}_TIME_INVALID"
    )
    state = data.get("state")
    if not isinstance(state, Mapping):
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            f"{code}_STATE_OBJECT_REQUIRED"
        )
    # JSON round-trip is an intentional bounded canonicality check.
    try:
        canonical_state = json.loads(_canonical_json(dict(state)).decode("utf-8"))
    except Exception as exc:
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            f"{code}_STATE_NOT_JSON:{exc}"
        ) from exc
    return {
        "scene_state_id": scene_id,
        "observed_at_monotonic_ms": observed,
        "state": canonical_state,
        "scene_state_hash": _sha256(canonical_state),
    }


def _normalize_canonical_success_receipt(payload: Any, *, run_id: str) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_CANONICAL_RECEIPT_OBJECT_REQUIRED"
        )
    data = dict(payload)
    if data.get("schema") != CANONICAL_PRODUCT_RUN_SERVICE_SCHEMA:
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_CANONICAL_RECEIPT_SCHEMA_UNSUPPORTED"
        )
    if data.get("contract") != CANONICAL_PRODUCT_RUN_SERVICE_CONTRACT:
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_CANONICAL_RECEIPT_CONTRACT_UNSUPPORTED"
        )
    if _stable_text(data.get("run_id"), code="HD10D_RECEIPT_RUN_ID_INVALID") != run_id:
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_RECEIPT_RUN_ID_MISMATCH"
        )
    if data.get("ok") is not True:
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_SUCCESSFUL_CANONICAL_RECEIPT_REQUIRED"
        )
    if data.get("runner_started") is not True:
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_RUNNER_STARTED_RECEIPT_REQUIRED"
        )
    if data.get("standard_compiler") is not True or data.get("unique_runner") is not True:
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_CANONICAL_PRODUCT_PATH_REQUIRED"
        )
    if data.get("second_runner") is not False:
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_SECOND_RUNNER_FORBIDDEN"
        )
    if data.get("identity_match") is not True:
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_RUN_IDENTITY_MATCH_REQUIRED"
        )
    if data.get("terminal_reason") != PRODUCT_RUN_COMPLETED:
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_CANONICAL_SUCCESS_TERMINAL_REQUIRED"
        )
    source_path = _stable_text(
        data.get("source_blueprint_path"), code="HD10D_RECEIPT_BLUEPRINT_PATH_INVALID"
    )
    from automation_studio.action_effect_verification import terminal_receipt_truth
    truth = terminal_receipt_truth(data)
    if not truth["execution_succeeded"] or not truth["body_clean"]:
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError("HD10D_CANONICAL_TERMINAL_RELEASE_REQUIRED")
    return {
        **deepcopy(data),
        "schema": CANONICAL_PRODUCT_RUN_SERVICE_SCHEMA,
        "contract": CANONICAL_PRODUCT_RUN_SERVICE_CONTRACT,
        "run_id": run_id,
        "source_blueprint_path": source_path,
        "ok": True,
        "terminal_reason": PRODUCT_RUN_COMPLETED,
        "runner_started": True,
        "identity_match": True,
        "standard_compiler": True,
        "unique_runner": True,
        "second_runner": False,
        "run_started_monotonic": float(data.get("run_started_monotonic", 0.0) or 0.0),
    }


def _normalize_verified_transition_run(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_TRANSITION_RUN_OBJECT_REQUIRED"
        )
    data = dict(payload)
    _strict_keys(
        data,
        {"run_id", "canonical_receipt", "pre_scene_state", "post_scene_state", "before_observation_context", "after_observation_context"},
        "HD10D_TRANSITION_RUN_ADDITIONAL_FIELD",
    )
    run_id = _stable_text(data.get("run_id"), code="HD10D_TRANSITION_RUN_ID_INVALID")
    receipt = _normalize_canonical_success_receipt(data.get("canonical_receipt"), run_id=run_id)
    pre = _normalize_scene_snapshot(data.get("pre_scene_state"), code="HD10D_PRE_SCENE")
    post = _normalize_scene_snapshot(data.get("post_scene_state"), code="HD10D_POST_SCENE")
    if pre["scene_state_id"] == post["scene_state_id"]:
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_PRE_POST_SCENE_ID_MUST_DIFFER"
        )
    if int(post["observed_at_monotonic_ms"]) <= int(pre["observed_at_monotonic_ms"]):
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_POST_SCENE_MUST_BE_STRICTLY_NEWER"
        )
    return {
        "run_id": run_id,
        "canonical_receipt": receipt,
        "pre_scene_state": pre,
        "post_scene_state": post,
        "before_observation_context": deepcopy(dict(data.get("before_observation_context") or {})),
        "after_observation_context": deepcopy(dict(data.get("after_observation_context") or {})),
        "verified_transition_run_evidence_id": _run_evidence_id(
            run_id, receipt, str(pre["scene_state_id"]), str(post["scene_state_id"])
        ),
    }


def _normalize_boundary_review(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_BOUNDARY_REVIEW_OBJECT_REQUIRED"
        )
    data = dict(payload)
    _strict_keys(
        data,
        {
            "semantic_precondition_effect_signature_hash",
            "decision",
            "reviewed_behavior_variant_count",
            "action_count_used_for_boundary",
            "canonical_behavior_variant_selected",
            "counterevidence_preserved",
            "source_identity_ambiguity_preserved",
        },
        "HD10D_BOUNDARY_REVIEW_ADDITIONAL_FIELD",
    )
    decision = _stable_text(data.get("decision"), code="HD10D_BOUNDARY_DECISION_INVALID")
    if decision != "verified_semantic_boundary":
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_BOUNDARY_DECISION_UNSUPPORTED"
        )
    result = {
        "semantic_precondition_effect_signature_hash": _stable_text(
            data.get("semantic_precondition_effect_signature_hash"),
            code="HD10D_BOUNDARY_SIGNATURE_INVALID",
        ),
        "decision": decision,
        "reviewed_behavior_variant_count": _nonnegative_int(
            data.get("reviewed_behavior_variant_count"),
            code="HD10D_BOUNDARY_VARIANT_COUNT_INVALID",
        ),
        "action_count_used_for_boundary": _bool_exact(
            data.get("action_count_used_for_boundary"),
            code="HD10D_BOUNDARY_ACTION_COUNT_FLAG_INVALID",
        ),
        "canonical_behavior_variant_selected": _bool_exact(
            data.get("canonical_behavior_variant_selected"),
            code="HD10D_BOUNDARY_VARIANT_SELECTION_FLAG_INVALID",
        ),
        "counterevidence_preserved": _bool_exact(
            data.get("counterevidence_preserved"),
            code="HD10D_BOUNDARY_COUNTEREVIDENCE_FLAG_INVALID",
        ),
        "source_identity_ambiguity_preserved": _bool_exact(
            data.get("source_identity_ambiguity_preserved"),
            code="HD10D_BOUNDARY_SOURCE_AMBIGUITY_FLAG_INVALID",
        ),
    }
    if result["action_count_used_for_boundary"] is not False:
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_BOUNDARY_ACTION_COUNT_FORBIDDEN"
        )
    if result["canonical_behavior_variant_selected"] is not False:
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_CANONICAL_BEHAVIOR_VARIANT_SELECTION_FORBIDDEN"
        )
    if result["counterevidence_preserved"] is not True or result[
        "source_identity_ambiguity_preserved"
    ] is not True:
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_BOUNDARY_REVIEW_MUST_PRESERVE_EVIDENCE"
        )
    return result


def _normalize_granularity_review(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_GRANULARITY_REVIEW_OBJECT_REQUIRED"
        )
    data = dict(payload)
    _strict_keys(
        data,
        {
            "semantic_precondition_effect_signature_hash",
            "decision",
            "granularity_basis",
            "action_count_based",
        },
        "HD10D_GRANULARITY_REVIEW_ADDITIONAL_FIELD",
    )
    decision = _stable_text(data.get("decision"), code="HD10D_GRANULARITY_DECISION_INVALID")
    if decision != "verified_semantic_granularity":
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_GRANULARITY_DECISION_UNSUPPORTED"
        )
    basis = _stable_text(data.get("granularity_basis"), code="HD10D_GRANULARITY_BASIS_INVALID")
    if basis != "semantic_precondition_effect_signature":
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_GRANULARITY_BASIS_UNSUPPORTED"
        )
    action_count_based = _bool_exact(
        data.get("action_count_based"), code="HD10D_GRANULARITY_ACTION_COUNT_FLAG_INVALID"
    )
    if action_count_based:
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_GRANULARITY_ACTION_COUNT_FORBIDDEN"
        )
    return {
        "semantic_precondition_effect_signature_hash": _stable_text(
            data.get("semantic_precondition_effect_signature_hash"),
            code="HD10D_GRANULARITY_SIGNATURE_INVALID",
        ),
        "decision": decision,
        "granularity_basis": basis,
        "action_count_based": False,
    }


def _normalize_counterevidence_review(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_COUNTEREVIDENCE_REVIEW_OBJECT_REQUIRED"
        )
    data = dict(payload)
    _strict_keys(
        data,
        {"counterevidence_present", "disposition", "counterevidence_preserved"},
        "HD10D_COUNTEREVIDENCE_REVIEW_ADDITIONAL_FIELD",
    )
    present = _bool_exact(
        data.get("counterevidence_present"), code="HD10D_COUNTEREVIDENCE_PRESENT_FLAG_INVALID"
    )
    preserved = _bool_exact(
        data.get("counterevidence_preserved"), code="HD10D_COUNTEREVIDENCE_PRESERVED_FLAG_INVALID"
    )
    if not present or not preserved:
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_COUNTEREVIDENCE_REVIEW_MUST_PRESERVE_PRESENT_EVIDENCE"
        )
    disposition = _stable_text(
        data.get("disposition"), code="HD10D_COUNTEREVIDENCE_DISPOSITION_INVALID"
    )
    if disposition not in {
        "reviewed_accept_with_known_counterevidence",
        "reviewed_block_candidate",
    }:
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_COUNTEREVIDENCE_DISPOSITION_UNSUPPORTED"
        )
    return {
        "counterevidence_present": True,
        "disposition": disposition,
        "counterevidence_preserved": True,
    }


def _normalize_source_identity_review(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_SOURCE_IDENTITY_REVIEW_OBJECT_REQUIRED"
        )
    data = dict(payload)
    _strict_keys(
        data,
        {
            "source_identity_ambiguity_present",
            "disposition",
            "source_identity_ambiguity_preserved",
            "resolved_source_subjects",
        },
        "HD10D_SOURCE_IDENTITY_REVIEW_ADDITIONAL_FIELD",
    )
    present = _bool_exact(
        data.get("source_identity_ambiguity_present"),
        code="HD10D_SOURCE_IDENTITY_AMBIGUITY_FLAG_INVALID",
    )
    preserved = _bool_exact(
        data.get("source_identity_ambiguity_preserved"),
        code="HD10D_SOURCE_IDENTITY_PRESERVED_FLAG_INVALID",
    )
    if not present or not preserved:
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_SOURCE_IDENTITY_REVIEW_MUST_PRESERVE_PRESENT_AMBIGUITY"
        )
    disposition = _stable_text(
        data.get("disposition"), code="HD10D_SOURCE_IDENTITY_DISPOSITION_INVALID"
    )
    if disposition not in {
        "resolved_exact_source_identity",
        "policy_handled_bounded_ambiguity",
        "reviewed_block_candidate",
    }:
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_SOURCE_IDENTITY_DISPOSITION_UNSUPPORTED"
        )
    subjects = _string_list(
        data.get("resolved_source_subjects", []),
        code="HD10D_RESOLVED_SOURCE_SUBJECTS_INVALID",
        allow_empty=True,
    )
    if disposition == "resolved_exact_source_identity" and not subjects:
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_EXACT_SOURCE_IDENTITY_REQUIRES_SUBJECTS"
        )
    if disposition != "resolved_exact_source_identity" and subjects:
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_NON_EXACT_SOURCE_HANDLING_MUST_NOT_INVENT_SUBJECTS"
        )
    return {
        "source_identity_ambiguity_present": True,
        "disposition": disposition,
        "source_identity_ambiguity_preserved": True,
        "resolved_source_subjects": subjects,
    }


def _normalize_reviews(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, Mapping) or not payload:
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_REVIEWS_OBJECT_REQUIRED"
        )
    data = dict(payload)
    allowed = {
        "capability_boundary_verification",
        "capability_granularity_verification",
        "counterevidence_review_or_admission_policy_handling",
        "source_identity_ambiguity_resolution_or_admission_policy_handling",
    }
    _strict_keys(data, allowed, "HD10D_REVIEWS_ADDITIONAL_FIELD")
    result: dict[str, Any] = {}
    for key, raw in sorted(data.items()):
        if key == "capability_boundary_verification":
            result[key] = _normalize_boundary_review(raw)
        elif key == "capability_granularity_verification":
            result[key] = _normalize_granularity_review(raw)
        elif key == "counterevidence_review_or_admission_policy_handling":
            result[key] = _normalize_counterevidence_review(raw)
        elif key == "source_identity_ambiguity_resolution_or_admission_policy_handling":
            result[key] = _normalize_source_identity_review(raw)
        else:  # pragma: no cover
            raise AssertionError(key)
    return result


def validate_human_demonstration_capability_candidate_evidence_packet(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_EVIDENCE_PACKET_OBJECT_REQUIRED"
        )
    data = dict(payload)
    _strict_keys(
        data,
        {
            "schema",
            "contract",
            "source_hd10c_projection_hash",
            "source_capability_candidate_grounding_resolution_id",
            "authority_kind",
            "authority_reference",
            "evidence_refs",
            "executable_blueprint_ref",
            "verified_transition_runs",
            "reviews",
        },
        "HD10D_EVIDENCE_PACKET_ADDITIONAL_FIELD",
    )
    if data.get("schema") != HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_EVIDENCE_PACKET_SCHEMA:
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_EVIDENCE_PACKET_SCHEMA_UNSUPPORTED"
        )
    if data.get("contract") != HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_EVIDENCE_PACKET_CONTRACT:
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_EVIDENCE_PACKET_CONTRACT_UNSUPPORTED"
        )
    source_hash = _stable_text(
        data.get("source_hd10c_projection_hash"), code="HD10D_SOURCE_HD10C_HASH_INVALID"
    )
    if not source_hash.startswith("sha256:"):
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_SOURCE_HD10C_HASH_INVALID"
        )
    resolution_id = _stable_text(
        data.get("source_capability_candidate_grounding_resolution_id"),
        code="HD10D_SOURCE_GROUNDING_RESOLUTION_ID_INVALID",
    )
    authority_kind = _stable_text(data.get("authority_kind"), code="HD10D_AUTHORITY_KIND_INVALID")
    if authority_kind not in EVIDENCE_AUTHORITY_KINDS:
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_AUTHORITY_KIND_UNSUPPORTED"
        )
    authority_reference = _stable_text(
        data.get("authority_reference"), code="HD10D_AUTHORITY_REFERENCE_INVALID"
    )
    evidence_refs = _string_list(
        data.get("evidence_refs"), code="HD10D_EVIDENCE_REFS_INVALID", allow_empty=False
    )

    executable_raw = data.get("executable_blueprint_ref")
    runs_raw = data.get("verified_transition_runs")
    reviews_raw = data.get("reviews")
    executable: dict[str, Any] | None = None
    runs: list[dict[str, Any]] = []
    reviews: dict[str, Any] = {}

    if executable_raw is not None:
        try:
            executable = LearnedCapabilityExecutableReference.from_dict(executable_raw).to_dict()
        except Exception as exc:
            raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
                f"HD10D_EXECUTABLE_REFERENCE_INVALID:{exc}"
            ) from exc
    if runs_raw is not None:
        if not isinstance(runs_raw, list) or not runs_raw or len(runs_raw) > MAX_RUNS_PER_PACKET:
            raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
                "HD10D_TRANSITION_RUN_LIST_INVALID"
            )
        runs = [_normalize_verified_transition_run(item) for item in runs_raw]
        run_ids = [str(item["run_id"]) for item in runs]
        if len(run_ids) != len(set(run_ids)):
            raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
                "HD10D_DUPLICATE_RUN_ID_IN_PACKET"
            )
        runs.sort(key=lambda item: str(item["run_id"]))
    if reviews_raw is not None:
        reviews = _normalize_reviews(reviews_raw)

    if executable is None and not runs and not reviews:
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_EVIDENCE_PACKET_EMPTY"
        )
    if authority_kind == PRODUCT_EVIDENCE_AUTHORITY:
        if reviews:
            raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
                "HD10D_PRODUCT_AUTHORITY_CANNOT_SUPPLY_SEMANTIC_REVIEW"
            )
        if executable is None and not runs:
            raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
                "HD10D_PRODUCT_EVIDENCE_REQUIRED"
            )
    else:
        if executable is not None or runs:
            raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
                "HD10D_REVIEW_AUTHORITY_CANNOT_SUPPLY_PRODUCT_EXECUTION_EVIDENCE"
            )
        if not reviews:
            raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
                "HD10D_REVIEW_EVIDENCE_REQUIRED"
            )

    base = {
        "schema": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_EVIDENCE_PACKET_SCHEMA,
        "contract": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_EVIDENCE_PACKET_CONTRACT,
        "source_hd10c_projection_hash": source_hash,
        "source_capability_candidate_grounding_resolution_id": resolution_id,
        "authority_kind": authority_kind,
        "authority_reference": authority_reference,
        "evidence_refs": evidence_refs,
        "executable_blueprint_ref": executable,
        "verified_transition_runs": runs,
        "reviews": reviews,
    }
    packet_hash = _sha256(base)
    return {
        **base,
        "verified_evidence_packet_id": _packet_id(packet_hash),
        "verified_evidence_packet_hash": packet_hash,
        "execution_performed_by_hd10d": False,
        "review_is_admission_decision": False,
        "model_inference_used_by_hd10d": False,
    }


def _normalize_sources(sources: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    if not isinstance(sources, Sequence) or isinstance(sources, (str, bytes)):
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_SOURCE_SEQUENCE_REQUIRED"
        )
    if len(sources) > MAX_SOURCES:
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_SOURCE_LIMIT_EXCEEDED"
        )
    normalized: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in sources:
        source = validate_human_demonstration_capability_candidate_grounding_resolution(raw)
        source_hash = str(source["projection_hash"])
        if source_hash in seen:
            raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
                "HD10D_DUPLICATE_HD10C_SOURCE_HASH"
            )
        seen.add(source_hash)
        normalized.append(source)
    normalized.sort(key=lambda item: str(item["projection_hash"]))
    return normalized


def _normalize_packets(packets: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    if not isinstance(packets, Sequence) or isinstance(packets, (str, bytes)):
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_EVIDENCE_PACKET_SEQUENCE_REQUIRED"
        )
    if len(packets) > MAX_PACKETS:
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_EVIDENCE_PACKET_LIMIT_EXCEEDED"
        )
    normalized: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in packets:
        packet = validate_human_demonstration_capability_candidate_evidence_packet(raw)
        packet_hash = str(packet["verified_evidence_packet_hash"])
        if packet_hash in seen:
            raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
                "HD10D_DUPLICATE_EVIDENCE_PACKET"
            )
        seen.add(packet_hash)
        normalized.append(packet)
    normalized.sort(key=lambda item: str(item["verified_evidence_packet_hash"]))
    return normalized


def _candidate_from_source(source: Mapping[str, Any], candidate_id: str) -> dict[str, Any]:
    for hd10b in source["source_hd10b_projections"]:
        for hd10a in hd10b["source_hd10a_projections"]:
            for candidate in hd10a["capability_candidate_proposals"]:
                if str(candidate["capability_candidate_proposal_id"]) == candidate_id:
                    return deepcopy(candidate)
    raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
        "HD10D_SOURCE_CANDIDATE_NOT_FOUND_IN_HD10C_CHAIN"
    )


def _resolved_path(root: Path, ref: LearnedCapabilityExecutableReference) -> Path:
    root_resolved = root.expanduser().resolve(strict=False)
    path = (root_resolved / ref.relative_locator).resolve(strict=False)
    try:
        path.relative_to(root_resolved)
    except ValueError as exc:
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_EXECUTABLE_BLUEPRINT_OUTSIDE_ROOT"
        ) from exc
    return path


def _project_port_signatures(project: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    interface = project.blueprint_interface
    if interface is None:
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_BLUEPRINT_INTERFACE_MISSING"
        )
    ports = [
        LearnedCapabilityPortSignature(
            port_id=str(port.interface_port_id),
            direction=str(port.direction),
            edge_kind=str(port.edge_kind),
            port_type=str(port.port_type),
            required=bool(port.required),
            multiple=bool(port.multiple),
        ).to_dict()
        for port in interface.ports
    ]
    inputs = sorted((item for item in ports if item["direction"] == "input"), key=lambda x: x["port_id"])
    outputs = sorted((item for item in ports if item["direction"] == "output"), key=lambda x: x["port_id"])
    return inputs, outputs


def _verify_executable_reference(
    *,
    root: Path,
    ref_payload: Mapping[str, Any],
    grounded: Mapping[str, Any],
) -> tuple[dict[str, Any], Path]:
    ref = LearnedCapabilityExecutableReference.from_dict(ref_payload)
    path = _resolved_path(root, ref)
    if not path.is_file():
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            f"HD10D_EXECUTABLE_BLUEPRINT_MISSING:{path}"
        )
    actual_sha = _file_sha256(path)
    if actual_sha != ref.blueprint_sha256:
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_EXECUTABLE_BLUEPRINT_HASH_MISMATCH"
        )
    project = load_blueprint_v2(path)
    exports = [
        item
        for item in project.project_capability_exports
        if bool(item.enabled) and str(item.capability_id).strip() == ref.capability_export_id
    ]
    if len(exports) != 1:
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_EXECUTABLE_EXPORT_REQUIRED_OR_AMBIGUOUS"
        )
    export = exports[0]
    if str(export.capability_revision_or_hash).strip() != ref.capability_export_revision:
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_EXECUTABLE_EXPORT_REVISION_MISMATCH"
        )
    interface = project.blueprint_interface
    if interface is None:
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_BLUEPRINT_INTERFACE_MISSING"
        )
    if str(interface.interface_id).strip() != ref.interface_id or str(
        interface.revision_or_hash
    ).strip() != ref.interface_revision:
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_EXECUTABLE_INTERFACE_REVISION_MISMATCH"
        )
    if ref.definition_document_id and str(interface.definition_document_id).strip() != ref.definition_document_id:
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_EXECUTABLE_DEFINITION_DOCUMENT_MISMATCH"
        )
    if ref.project_uid and project_uid(project) != ref.project_uid:
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_EXECUTABLE_PROJECT_UID_MISMATCH"
        )

    identity = grounded.get("stable_capability_identity_assignment")
    if not isinstance(identity, Mapping) or str(identity.get("capability_id", "")).strip() != ref.capability_export_id:
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_EXECUTABLE_CAPABILITY_IDENTITY_MISMATCH"
        )
    expected_inputs = list((grounded.get("typed_input_contract_grounding") or {}).get("ports", []))
    expected_outputs = list((grounded.get("typed_output_contract_grounding") or {}).get("ports", []))
    actual_inputs, actual_outputs = _project_port_signatures(project)
    if sorted(expected_inputs, key=lambda x: x["port_id"]) != actual_inputs:
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_EXECUTABLE_TYPED_INPUTS_MISMATCH"
        )
    if sorted(expected_outputs, key=lambda x: x["port_id"]) != actual_outputs:
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_EXECUTABLE_TYPED_OUTPUTS_MISMATCH"
        )
    grounded_side_effect = (grounded.get("side_effect_policy_grounding") or {}).get(
        "side_effect_policy"
    )
    export_side_effect = str((export.metadata or {}).get("side_effect_policy", "")).strip()
    if export_side_effect and grounded_side_effect and export_side_effect != grounded_side_effect:
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_EXECUTABLE_SIDE_EFFECT_POLICY_MISMATCH"
        )
    return ref.to_dict(), path


def _lookup_scene_path(state: Mapping[str, Any], path: str) -> tuple[bool, Any]:
    current: Any = state
    for segment in path.split("."):
        if not isinstance(current, Mapping) or segment not in current:
            return False, None
        current = current[segment]
    return True, current


def _predicate_matches(state: Mapping[str, Any], predicate: CanonicalSceneStatePredicate) -> bool:
    found, value = _lookup_scene_path(state, predicate.scene_path)
    if not found:
        return False
    operator = predicate.operator
    expected = predicate.expected
    if operator == "eq":
        return value == expected
    if operator == "ne":
        return value != expected
    if operator == "truthy":
        return bool(value)
    if operator == "falsy":
        return not bool(value)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    left = float(value)
    right = float(expected)
    if not math.isfinite(left) or not math.isfinite(right):
        return False
    return {
        "gt": left > right,
        "gte": left >= right,
        "lt": left < right,
        "lte": left <= right,
    }.get(operator, False)


def _semantic_predicates(grounded: Mapping[str, Any]) -> tuple[CanonicalSceneStatePredicate, CanonicalSceneStatePredicate, CanonicalSceneStatePredicate]:
    pre_payload = grounded.get("canonical_precondition_semantic_mapping")
    effect_payload = grounded.get("canonical_effect_semantic_mapping")
    verification_payload = grounded.get("verification_contract_grounding")
    if not isinstance(pre_payload, Mapping) or not isinstance(effect_payload, Mapping) or not isinstance(verification_payload, Mapping):
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_SEMANTIC_GROUNDING_REQUIRED_BEFORE_TRANSITION_EVIDENCE"
        )
    pre = normalize_scene_state_predicate(pre_payload["canonical_manifest_precondition"], kind_required=True)
    effect = normalize_verified_scene_state_effect(effect_payload["canonical_manifest_effect"])
    verification = normalize_scene_state_verification(verification_payload["verification"]).predicate
    return pre, effect, verification


def _verify_transition_run(
    *,
    run: Mapping[str, Any],
    executable_path: Path,
    grounded: Mapping[str, Any],
) -> dict[str, Any]:
    receipt = dict(run["canonical_receipt"])
    receipt_path = Path(str(receipt["source_blueprint_path"])).expanduser().resolve(strict=False)
    if receipt_path != executable_path.resolve(strict=False):
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_RECEIPT_EXECUTABLE_BLUEPRINT_PATH_MISMATCH"
        )
    pre_pred, effect_pred, verification_pred = _semantic_predicates(grounded)
    pre_state = run["pre_scene_state"]["state"]
    post_state = run["post_scene_state"]["state"]
    boundary = causal_scene_boundary(pre_state, post_state, run_id=str(run["run_id"]),
        action_id=str(run["run_id"]), action_started_monotonic=float(receipt.get("run_started_monotonic", 0.0)),
        before_context=run.get("before_observation_context"), after_context=run.get("after_observation_context"),
        now_monotonic=float(run["post_scene_state"]["observed_at_monotonic_ms"]) / 1000.0)
    if boundary["admissible"] is not True:
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError("HD10D_CAUSAL_BOUNDARY_UNPROVED:" + boundary["reason"])
    if not _predicate_matches(pre_state, pre_pred):
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_PRECONDITION_NOT_SATISFIED_BY_EVIDENCE"
        )
    if _predicate_matches(pre_state, effect_pred):
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError("HD10D_EFFECT_ALREADY_TRUE_BEFORE_RUN")
    if not _predicate_matches(post_state, effect_pred):
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_EFFECT_NOT_SATISFIED_BY_EVIDENCE"
        )
    if not _predicate_matches(post_state, verification_pred):
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_VERIFICATION_NOT_SATISFIED_BY_EVIDENCE"
        )
    return {
        "verified_transition_run_evidence_id": str(run["verified_transition_run_evidence_id"]),
        "run_id": str(run["run_id"]),
        "pre_scene_state_id": str(run["pre_scene_state"]["scene_state_id"]),
        "post_scene_state_id": str(run["post_scene_state"]["scene_state_id"]),
        "pre_scene_state_hash": str(run["pre_scene_state"]["scene_state_hash"]),
        "post_scene_state_hash": str(run["post_scene_state"]["scene_state_hash"]),
        "precondition_fact_key": pre_pred.fact_key,
        "effect_fact_key": effect_pred.fact_key,
        "verification_fact_key": verification_pred.fact_key,
        "canonical_receipt_hash": _sha256(receipt),
        "canonical_product_path_verified": True,
        "causal_boundary": boundary,
        "precondition_verified": True,
        "effect_verified": True,
        "post_verification_verified": True,
    }


def _review_requirement_satisfied(requirement_id: str, review: Mapping[str, Any]) -> tuple[bool, bool]:
    """Return (satisfied, blocks_candidate)."""
    if requirement_id == "counterevidence_review_or_admission_policy_handling":
        disposition = str(review["disposition"])
        return disposition == "reviewed_accept_with_known_counterevidence", disposition == "reviewed_block_candidate"
    if requirement_id == "source_identity_ambiguity_resolution_or_admission_policy_handling":
        disposition = str(review["disposition"])
        return disposition in {"resolved_exact_source_identity", "policy_handled_bounded_ambiguity"}, disposition == "reviewed_block_candidate"
    return True, False


def bind_human_demonstration_capability_candidate_verified_evidence(
    hd10c_projections: Sequence[Mapping[str, Any]],
    evidence_packets: Sequence[Mapping[str, Any]] = (),
    *,
    blueprint_root: str | Path = ".",
) -> dict[str, Any]:
    sources = _normalize_sources(hd10c_projections)
    packets = _normalize_packets(evidence_packets)
    root = Path(blueprint_root).expanduser().resolve(strict=False)

    resolution_index: dict[tuple[str, str], dict[str, Any]] = {}
    for source in sources:
        source_hash = str(source["projection_hash"])
        for resolution in source["capability_candidate_grounding_resolutions"]:
            resolution_index[(source_hash, str(resolution["capability_candidate_grounding_resolution_id"]))] = resolution

    packets_by_resolution: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for packet in packets:
        key = (
            str(packet["source_hd10c_projection_hash"]),
            str(packet["source_capability_candidate_grounding_resolution_id"]),
        )
        if key not in resolution_index:
            raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
                "HD10D_EVIDENCE_SOURCE_GROUNDING_RESOLUTION_NOT_FOUND"
            )
        packets_by_resolution.setdefault(key, []).append(packet)

    bindings: list[dict[str, Any]] = []
    residuals: list[dict[str, Any]] = []

    for source in sources:
        source_hash = str(source["projection_hash"])
        for upstream in source["capability_candidate_grounding_residuals"]:
            upstream_id = str(upstream["capability_candidate_grounding_resolution_residual_id"])
            residuals.append(
                {
                    "schema": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_EVIDENCE_BINDING_RESIDUAL_SCHEMA,
                    "contract": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_EVIDENCE_BINDING_CONTRACT,
                    "capability_candidate_verified_evidence_binding_residual_id": _residual_id(
                        source_hash, upstream_id
                    ),
                    "residual_kind": "propagated_hd10c_non_resolution_residual",
                    "source_hd10c_projection_hash": source_hash,
                    "source_hd10c_residual_id": upstream_id,
                    "verified_evidence_binding_formed": False,
                    "capability_candidate_admitted": False,
                    "learned_capability_manifest_materialized": False,
                    "registry_mutated": False,
                }
            )

        for resolution in source["capability_candidate_grounding_resolutions"]:
            resolution_id = str(resolution["capability_candidate_grounding_resolution_id"])
            candidate_id = str(resolution["source_capability_candidate_proposal_id"])
            candidate = _candidate_from_source(source, candidate_id)
            key = (source_hash, resolution_id)
            matching = sorted(
                packets_by_resolution.get(key, []),
                key=lambda item: str(item["verified_evidence_packet_hash"]),
            )
            evidence_ids = [str(item["verified_evidence_packet_id"]) for item in matching]
            grounded = deepcopy(resolution["grounded_manifest_facing_facts"])

            executable_refs: list[tuple[dict[str, Any], Path, dict[str, Any]]] = []
            transition_runs: list[tuple[dict[str, Any], dict[str, Any]]] = []
            reviews_by_requirement: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}
            evidence_refs_by_requirement: dict[str, set[str]] = {}
            authority_refs_by_requirement: dict[str, set[str]] = {}
            review_blocked = False

            for packet in matching:
                authority_ref = f"{packet['authority_kind']}:{packet['authority_reference']}"
                packet_refs = {str(item) for item in packet["evidence_refs"]}
                executable_payload = packet.get("executable_blueprint_ref")
                if executable_payload is not None:
                    verified_ref, executable_path = _verify_executable_reference(
                        root=root,
                        ref_payload=executable_payload,
                        grounded=grounded,
                    )
                    executable_refs.append((verified_ref, executable_path, packet))
                    evidence_refs_by_requirement.setdefault(
                        "executable_blueprint_reference_grounding", set()
                    ).update(packet_refs)
                    authority_refs_by_requirement.setdefault(
                        "executable_blueprint_reference_grounding", set()
                    ).add(authority_ref)
                for run in packet.get("verified_transition_runs", []):
                    transition_runs.append((run, packet))
                for requirement_id, review in packet.get("reviews", {}).items():
                    if requirement_id in reviews_by_requirement and reviews_by_requirement[requirement_id][0] != review:
                        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
                            f"HD10D_CONFLICTING_REVIEW_FOR_REQUIREMENT:{requirement_id}"
                        )
                    reviews_by_requirement[requirement_id] = (review, packet)

            verified_ref: dict[str, Any] | None = None
            executable_path: Path | None = None
            if executable_refs:
                first_ref, first_path, _ = executable_refs[0]
                for other_ref, other_path, _ in executable_refs[1:]:
                    if other_ref != first_ref or other_path != first_path:
                        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
                            "HD10D_CONFLICTING_EXECUTABLE_BLUEPRINT_EVIDENCE"
                        )
                verified_ref = first_ref
                executable_path = first_path

            verified_runs: list[dict[str, Any]] = []
            seen_run_ids: set[str] = set()
            if transition_runs:
                if executable_path is None:
                    raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
                        "HD10D_TRANSITION_EVIDENCE_REQUIRES_VERIFIED_EXECUTABLE"
                    )
                for run, packet in sorted(transition_runs, key=lambda item: str(item[0]["run_id"])):
                    run_id = str(run["run_id"])
                    if run_id in seen_run_ids:
                        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
                            "HD10D_DUPLICATE_TRANSITION_RUN_ID_ACROSS_PACKETS"
                        )
                    seen_run_ids.add(run_id)
                    verified = _verify_transition_run(
                        run=run,
                        executable_path=executable_path,
                        grounded=grounded,
                    )
                    verified_runs.append(verified)
                    packet_refs = {str(item) for item in packet["evidence_refs"]}
                    authority_ref = f"{packet['authority_kind']}:{packet['authority_reference']}"
                    for requirement_id in (
                        "semantic_precondition_verification",
                        "semantic_effect_verification",
                    ):
                        evidence_refs_by_requirement.setdefault(requirement_id, set()).update(packet_refs)
                        evidence_refs_by_requirement[requirement_id].add(
                            str(verified["verified_transition_run_evidence_id"])
                        )
                        authority_refs_by_requirement.setdefault(requirement_id, set()).add(
                            authority_ref
                        )
                if len(verified_runs) >= MIN_CAUSAL_RUNS:
                    for run, packet in transition_runs:
                        evidence_refs_by_requirement.setdefault("causal_binding_verification", set()).update(
                            str(item) for item in packet["evidence_refs"]
                        )
                        authority_refs_by_requirement.setdefault("causal_binding_verification", set()).add(
                            f"{packet['authority_kind']}:{packet['authority_reference']}"
                        )
                    evidence_refs_by_requirement["causal_binding_verification"].update(
                        str(item["verified_transition_run_evidence_id"]) for item in verified_runs
                    )

            signature_hash = str(resolution["semantic_precondition_effect_signature_hash"])
            candidate_variant_count = int(resolution["behavior_correspondence_variant_count"])
            original_requirements = {
                str(item["requirement_id"]): item
                for item in resolution["updated_evidence_requirement_matrix"]
            }
            for requirement_id, (review, packet) in reviews_by_requirement.items():
                if requirement_id not in original_requirements:
                    raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
                        f"HD10D_REVIEW_NOT_REQUIRED_BY_CANDIDATE:{requirement_id}"
                    )
                if requirement_id == "capability_boundary_verification":
                    if str(review["semantic_precondition_effect_signature_hash"]) != signature_hash:
                        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
                            "HD10D_BOUNDARY_SIGNATURE_MISMATCH"
                        )
                    if int(review["reviewed_behavior_variant_count"]) != candidate_variant_count:
                        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
                            "HD10D_BOUNDARY_VARIANT_COUNT_MISMATCH"
                        )
                elif requirement_id == "capability_granularity_verification":
                    if str(review["semantic_precondition_effect_signature_hash"]) != signature_hash:
                        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
                            "HD10D_GRANULARITY_SIGNATURE_MISMATCH"
                        )
                elif requirement_id == "counterevidence_review_or_admission_policy_handling":
                    if not bool(resolution["counterevidence_present"]):
                        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
                            "HD10D_COUNTEREVIDENCE_REVIEW_WITHOUT_COUNTEREVIDENCE"
                        )
                elif requirement_id == "source_identity_ambiguity_resolution_or_admission_policy_handling":
                    if not bool(resolution["source_identity_ambiguity_present"]):
                        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
                            "HD10D_SOURCE_IDENTITY_REVIEW_WITHOUT_AMBIGUITY"
                        )
                satisfied, blocked = _review_requirement_satisfied(requirement_id, review)
                if blocked:
                    review_blocked = True
                if satisfied:
                    evidence_refs_by_requirement.setdefault(requirement_id, set()).update(
                        str(item) for item in packet["evidence_refs"]
                    )
                    evidence_refs_by_requirement[requirement_id].add(_review_id(requirement_id, review))
                    authority_refs_by_requirement.setdefault(requirement_id, set()).add(
                        f"{packet['authority_kind']}:{packet['authority_reference']}"
                    )

            satisfied_hd10d: set[str] = set()
            resolved_values: dict[str, Any] = {}
            if verified_ref is not None:
                satisfied_hd10d.add("executable_blueprint_reference_grounding")
                resolved_values["executable_blueprint_reference_grounding"] = {
                    "executable_blueprint_ref": deepcopy(verified_ref),
                    "blueprint_integrity_verified": True,
                }
            if verified_runs:
                satisfied_hd10d.update(
                    {"semantic_precondition_verification", "semantic_effect_verification"}
                )
                resolved_values["semantic_precondition_verification"] = {
                    "verified_transition_run_ids": [item["run_id"] for item in verified_runs],
                    "verified_run_count": len(verified_runs),
                }
                resolved_values["semantic_effect_verification"] = deepcopy(
                    resolved_values["semantic_precondition_verification"]
                )
            if len(verified_runs) >= MIN_CAUSAL_RUNS:
                satisfied_hd10d.add("causal_binding_verification")
                resolved_values["causal_binding_verification"] = {
                    "bounded_causal_binding_kind": "repeated_canonical_successful_transition",
                    "minimum_distinct_runs_required": MIN_CAUSAL_RUNS,
                    "distinct_verified_run_ids": sorted(item["run_id"] for item in verified_runs),
                    "verified_run_count": len(verified_runs),
                    "scientific_causality_claimed": False,
                }
            for requirement_id, (review, _) in reviews_by_requirement.items():
                satisfied, blocked = _review_requirement_satisfied(requirement_id, review)
                if satisfied and not blocked:
                    satisfied_hd10d.add(requirement_id)
                    resolved_values[requirement_id] = deepcopy(review)

            matrix: list[dict[str, Any]] = []
            satisfied_all: list[str] = []
            for original in resolution["updated_evidence_requirement_matrix"]:
                entry = deepcopy(original)
                requirement_id = str(entry["requirement_id"])
                if not bool(entry["blocking"]):
                    satisfied_all.append(requirement_id)
                    matrix.append(entry)
                    continue
                if requirement_id in satisfied_hd10d:
                    if requirement_id not in HD10D_SUPPORTED_REQUIREMENTS:
                        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
                            f"HD10D_INTERNAL_UNSUPPORTED_REQUIREMENT:{requirement_id}"
                        )
                    entry["status"] = (
                        "satisfied_by_hd10d_verified_product_evidence"
                        if requirement_id in HD10D_PRODUCT_REQUIREMENTS
                        else "satisfied_by_hd10d_explicit_review"
                    )
                    entry["blocking"] = False
                    entry["evidence_refs"] = sorted(
                        evidence_refs_by_requirement.get(requirement_id, set())
                    )
                    entry["evidence_authority_refs"] = sorted(
                        authority_refs_by_requirement.get(requirement_id, set())
                    )
                    entry["resolved_value"] = deepcopy(resolved_values[requirement_id])
                    satisfied_all.append(requirement_id)
                matrix.append(entry)

            blocking = sorted(
                str(entry["requirement_id"]) for entry in matrix if bool(entry["blocking"])
            )
            unsupported_blockers = sorted(
                requirement for requirement in blocking if requirement not in HD10D_SUPPORTED_REQUIREMENTS
            )
            evidence_scope_complete = not any(
                requirement in HD10D_SUPPORTED_REQUIREMENTS for requirement in blocking
            )
            admission_ready = not blocking and not review_blocked

            bindings.append(
                {
                    "schema": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_EVIDENCE_BINDING_SCHEMA,
                    "contract": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_EVIDENCE_BINDING_CONTRACT,
                    "capability_candidate_verified_evidence_binding_id": _binding_id(
                        source_hash, resolution_id, evidence_ids
                    ),
                    "source_hd10c_projection_hash": source_hash,
                    "source_capability_candidate_grounding_resolution_id": resolution_id,
                    "source_capability_candidate_proposal_id": candidate_id,
                    "source_semantic_capability_boundary_hypothesis_id": str(
                        resolution["source_semantic_capability_boundary_hypothesis_id"]
                    ),
                    "semantic_precondition_effect_signature_hash": signature_hash,
                    "verified_evidence_packet_ids": sorted(evidence_ids),
                    "verified_evidence_packet_count": len(evidence_ids),
                    "verified_executable_blueprint_ref": deepcopy(verified_ref),
                    "executable_blueprint_integrity_verified": verified_ref is not None,
                    "verified_transition_runs": verified_runs,
                    "verified_transition_run_count": len(verified_runs),
                    "minimum_causal_run_count": MIN_CAUSAL_RUNS,
                    "semantic_precondition_verified": bool(verified_runs),
                    "semantic_effect_verified": bool(verified_runs),
                    "causal_binding_verified": len(verified_runs) >= MIN_CAUSAL_RUNS,
                    "capability_boundary_verified": "capability_boundary_verification" in satisfied_hd10d,
                    "capability_granularity_verified": "capability_granularity_verification" in satisfied_hd10d,
                    "counterevidence_review_performed": "counterevidence_review_or_admission_policy_handling" in reviews_by_requirement,
                    "source_identity_resolution_or_policy_review_performed": "source_identity_ambiguity_resolution_or_admission_policy_handling" in reviews_by_requirement,
                    "review_blocked_candidate": review_blocked,
                    "behavior_variant_selection_performed": False,
                    "canonical_behavior_variant_selected": False,
                    "counterevidence_present": bool(resolution["counterevidence_present"]),
                    "counterevidence_preserved": True,
                    "source_identity_ambiguity_present": bool(resolution["source_identity_ambiguity_present"]),
                    "source_identity_ambiguity_preserved": True,
                    "updated_evidence_requirement_matrix": matrix,
                    "requirements_satisfied_through_hd10d": sorted(set(satisfied_all)),
                    "requirements_satisfied_by_hd10d": sorted(satisfied_hd10d),
                    "blocking_requirement_ids": blocking,
                    "blocking_requirement_count": len(blocking),
                    "unsupported_blocking_requirement_ids": unsupported_blockers,
                    "evidence_scope_complete": evidence_scope_complete,
                    "admission_ready": admission_ready,
                    "admission_readiness": (
                        "ready_for_explicit_candidate_admission"
                        if admission_ready
                        else "blocked_pending_verified_evidence_or_review"
                    ),
                    "manual_or_policy_admission_decision_performed": False,
                    "capability_candidate_admitted": False,
                    "learned_capability_manifest_materialized": False,
                    "registry_mutated": False,
                    "blueprint_materialized": False,
                    "runtime_plan_constructed": False,
                    "runner_invoked": False,
                    "capture_owned": False,
                    "input_observed": False,
                    "input_dispatched": False,
                    "model_inference_performed": False,
                }
            )

    if len(bindings) > MAX_BINDINGS:
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_BINDING_LIMIT_EXCEEDED"
        )
    if len(residuals) > MAX_RESIDUALS:
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_RESIDUAL_LIMIT_EXCEEDED"
        )
    bindings.sort(key=lambda item: str(item["capability_candidate_verified_evidence_binding_id"]))
    residuals.sort(
        key=lambda item: str(item["capability_candidate_verified_evidence_binding_residual_id"])
    )

    payload_without_hash = {
        "schema": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_EVIDENCE_BINDING_PROJECTION_SCHEMA,
        "contract": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_EVIDENCE_BINDING_CONTRACT,
        "source_hd10c_schema": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_GROUNDING_PROJECTION_SCHEMA,
        "source_hd10c_projections": [deepcopy(item) for item in sources],
        "source_hd10c_projection_count": len(sources),
        "verified_evidence_packets": [deepcopy(item) for item in packets],
        "verified_evidence_packet_count": len(packets),
        "capability_candidate_verified_evidence_bindings": bindings,
        "capability_candidate_verified_evidence_binding_count": len(bindings),
        "evidence_scope_complete_count": sum(
            1 for item in bindings if bool(item["evidence_scope_complete"])
        ),
        "admission_ready_count": sum(1 for item in bindings if bool(item["admission_ready"])),
        "capability_candidate_verified_evidence_binding_residuals": residuals,
        "capability_candidate_verified_evidence_binding_residual_count": len(residuals),
        "source_verified_product_execution_evidence_consumed": any(
            item["authority_kind"] == PRODUCT_EVIDENCE_AUTHORITY for item in packets
        ),
        "explicit_review_evidence_consumed": any(
            item["authority_kind"] in REVIEW_AUTHORITIES for item in packets
        ),
        "execution_performed_by_hd10d": False,
        "behavior_variant_selection_performed": False,
        "admission_performed": False,
        "learned_capability_manifest_materialized": False,
        "registry_mutated": False,
        "blueprint_materialized": False,
        "runtime_plan_constructed": False,
        "runner_invoked": False,
        "capture_owned": False,
        "input_observed": False,
        "input_dispatched": False,
        "model_inference_performed": False,
        "verified_evidence_binding_only": True,
    }
    return {**payload_without_hash, "projection_hash": _sha256(payload_without_hash)}


def validate_human_demonstration_capability_candidate_verified_evidence_binding(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_PROJECTION_OBJECT_REQUIRED"
        )
    data = deepcopy(dict(payload))
    if data.get("schema") != HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_EVIDENCE_BINDING_PROJECTION_SCHEMA:
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_PROJECTION_SCHEMA_UNSUPPORTED"
        )
    if data.get("contract") != HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_EVIDENCE_BINDING_CONTRACT:
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_PROJECTION_CONTRACT_UNSUPPORTED"
        )
    sources = data.get("source_hd10c_projections")
    packets = data.get("verified_evidence_packets")
    if not isinstance(sources, list):
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_SOURCE_HD10C_LIST_REQUIRED"
        )
    if not isinstance(packets, list):
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_EVIDENCE_PACKET_LIST_REQUIRED"
        )
    for source in sources:
        validate_human_demonstration_capability_candidate_grounding_resolution(source)
    for packet in packets:
        if not isinstance(packet, Mapping):
            raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
                "HD10D_EVIDENCE_PACKET_OBJECT_REQUIRED"
            )
        raw = dict(packet)
        for derived in (
            "verified_evidence_packet_id",
            "verified_evidence_packet_hash",
            "execution_performed_by_hd10d",
            "review_is_admission_decision",
            "model_inference_used_by_hd10d",
        ):
            raw.pop(derived, None)
        # Stored transition runs contain derived run/snapshot hashes. Rebuild raw inputs.
        rebuilt_runs: list[dict[str, Any]] = []
        for run in raw.get("verified_transition_runs", []) or []:
            run_data = dict(run)
            rebuilt_runs.append(
                {
                    "run_id": run_data["run_id"],
                    "canonical_receipt": run_data["canonical_receipt"],
                    "before_observation_context": deepcopy(dict(run_data.get("before_observation_context") or {})),
                    "after_observation_context": deepcopy(dict(run_data.get("after_observation_context") or {})),
                    "pre_scene_state": {
                        key: run_data["pre_scene_state"][key]
                        for key in ("scene_state_id", "observed_at_monotonic_ms", "state")
                    },
                    "post_scene_state": {
                        key: run_data["post_scene_state"][key]
                        for key in ("scene_state_id", "observed_at_monotonic_ms", "state")
                    },
                }
            )
        if rebuilt_runs:
            raw["verified_transition_runs"] = rebuilt_runs
        else:
            raw.pop("verified_transition_runs", None)
        if raw.get("executable_blueprint_ref") is None:
            raw.pop("executable_blueprint_ref", None)
        if not raw.get("reviews"):
            raw.pop("reviews", None)
        validate_human_demonstration_capability_candidate_evidence_packet(raw)
    projection_hash = data.pop("projection_hash", None)
    if projection_hash != _sha256(data):
        raise HumanDemonstrationCapabilityCandidateEvidenceBindingError(
            "HD10D_PROJECTION_HASH_MISMATCH"
        )
    return deepcopy(dict(payload))


__all__ = [
    "HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_EVIDENCE_PACKET_SCHEMA",
    "HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_EVIDENCE_PACKET_CONTRACT",
    "HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_EVIDENCE_BINDING_PROJECTION_SCHEMA",
    "HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_EVIDENCE_BINDING_SCHEMA",
    "HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_EVIDENCE_BINDING_RESIDUAL_SCHEMA",
    "HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_EVIDENCE_BINDING_CONTRACT",
    "HD10D_PRODUCT_REQUIREMENTS",
    "HD10D_REVIEW_REQUIREMENTS",
    "HD10D_SUPPORTED_REQUIREMENTS",
    "MIN_CAUSAL_RUNS",
    "HumanDemonstrationCapabilityCandidateEvidenceBindingError",
    "validate_human_demonstration_capability_candidate_evidence_packet",
    "bind_human_demonstration_capability_candidate_verified_evidence",
    "validate_human_demonstration_capability_candidate_verified_evidence_binding",
]
