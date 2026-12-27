from __future__ import annotations

"""HD10E explicit CapabilityCandidate admission + LC1 manifest materialization.

HD10E is the terminal step of the proposal/admission foundation that began at HD10A.
It consumes committed HD10D evidence bindings and may perform exactly one new state
transition: an ``admission_ready`` candidate may receive an explicit source-bound
admission decision and, when approved, be materialized as the existing LC1
``LearnedCapabilityManifest`` contract.

Important boundaries:

* approval is never inferred from readiness;
* only explicit human approval or an explicitly supplied approved-project-policy
  decision may admit a candidate;
* rejected or undecided candidates never materialize a manifest;
* the executable Blueprint is revalidated against the LC1 manifest after
  materialization;
* HD10E does not register the manifest in the LearnedBehaviorLibrary and does not
  synchronize/mutate the LearnedCapabilityRegistry;
* no Blueprint is created, compiled or executed; no RuntimePlan/Runner/Capture/input
  or model authority exists in this module.

The manifest is persisted beneath an explicitly supplied artifact root.  Re-running
against the same artifact root is idempotent only when the existing manifest bytes
represent the exact same LC1 manifest; divergent pre-existing files fail closed.
"""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from typing import Any, Mapping, Sequence

from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.human_demonstration_capability_candidate_evidence_binding import (
    HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_EVIDENCE_BINDING_PROJECTION_SCHEMA,
    validate_human_demonstration_capability_candidate_verified_evidence_binding,
)
from automation_studio.learned_capability_manifest import (
    LEARNED_CAPABILITY_MANIFEST_CONTRACT,
    LEARNED_CAPABILITY_MANIFEST_SCHEMA,
    LEARNED_CAPABILITY_MANIFEST_SUFFIX,
    LearnedCapabilityExecutableReference,
    LearnedCapabilityManifest,
    LearnedCapabilityPortSignature,
    LearnedCapabilityResourceReference,
    compute_learned_capability_content_hash,
    learned_capability_revision_id,
    load_learned_capability_manifest,
    save_learned_capability_manifest,
    validate_manifest_blueprint_integrity,
)
from automation_studio.model_resource_registry import MODEL_RESOURCE_SCHEMA, MODEL_RESOURCE_TYPE


HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_DECISION_SCHEMA = (
    "human_demonstration_capability_candidate_explicit_admission_decision_v0_1"
)
HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_DECISION_CONTRACT = (
    "source_bound_hd10e_explicit_human_or_approved_project_policy_candidate_admission_"
    "decision_no_implicit_readiness_promotion_no_registry_runtime_or_input_authority_v0_1"
)
HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_MATERIALIZATION_PROJECTION_SCHEMA = (
    "human_demonstration_capability_candidate_admission_manifest_materialization_projection_v0_1"
)
HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_RECORD_SCHEMA = (
    "human_demonstration_capability_candidate_admission_record_v0_1"
)
HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_RESIDUAL_SCHEMA = (
    "human_demonstration_capability_candidate_admission_manifest_residual_v0_1"
)
HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_MATERIALIZATION_CONTRACT = (
    "deterministic_fail_closed_hd10e_explicit_candidate_admission_over_validated_hd10d_"
    "readiness_source_bound_manual_or_approved_project_policy_decision_existing_lc1_manifest_"
    "content_identity_and_revision_exact_verified_executable_revalidation_idempotent_artifact_"
    "materialization_no_library_membership_no_registry_mutation_no_blueprint_materialization_"
    "no_runtimeplan_runner_capture_input_or_model_authority_v0_1"
)

MAX_SOURCES = 128
MAX_DECISIONS = 8192
MAX_RECORDS = 8192
MAX_RESIDUALS = 32768
MAX_TEXT = 4096

ADMISSION_DECISIONS = frozenset({"approve", "reject"})
ADMISSION_AUTHORITIES = frozenset({"explicit_human_approval", "approved_project_policy"})


class HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(RuntimeError):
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
        raise HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(code)
    text = value.strip()
    if not text or len(text) > MAX_TEXT or any(ord(ch) < 32 for ch in text):
        raise HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(code)
    return text


def _strict_keys(payload: Mapping[str, Any], allowed: set[str], code: str) -> None:
    extra = sorted(str(key) for key in set(payload) - allowed)
    if extra:
        raise HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(
            f"{code}:{','.join(extra)}"
        )


def _string_list(value: Any, *, code: str, allow_empty: bool = False) -> list[str]:
    if not isinstance(value, list):
        raise HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(code)
    result = [_stable_text(item, code=code) for item in value]
    if not allow_empty and not result:
        raise HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(code)
    if len(result) != len(set(result)):
        raise HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(code)
    return sorted(result)


def _positive_int(value: Any, *, code: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(code)
    return int(value)


def _decision_hash(payload: Mapping[str, Any]) -> str:
    return _sha256(payload)


def _decision_id(packet_hash: str) -> str:
    return "hd10e.admission.decision." + packet_hash[7:31]


def _record_id(source_hash: str, binding_id: str, decision_id: str) -> str:
    return "hd10e.admission." + _sha256(
        {
            "source_hd10d_projection_hash": source_hash,
            "source_binding_id": binding_id,
            "decision_id": decision_id,
            "contract": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_MATERIALIZATION_CONTRACT,
        }
    )[7:31]


def _pending_record_id(source_hash: str, binding_id: str) -> str:
    return "hd10e.admission.pending." + _sha256(
        {
            "source_hd10d_projection_hash": source_hash,
            "source_binding_id": binding_id,
            "contract": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_MATERIALIZATION_CONTRACT,
        }
    )[7:31]


def _residual_id(source_hash: str, upstream_id: str) -> str:
    return "hd10e.residual." + _sha256(
        {
            "source_hd10d_projection_hash": source_hash,
            "source_hd10d_residual_id": upstream_id,
            "contract": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_MATERIALIZATION_CONTRACT,
        }
    )[7:31]


def validate_human_demonstration_capability_candidate_admission_decision(
    payload: Any,
) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(
            "HD10E_ADMISSION_DECISION_OBJECT_REQUIRED"
        )
    data = dict(payload)
    _strict_keys(
        data,
        {
            "schema",
            "contract",
            "source_hd10d_projection_hash",
            "source_capability_candidate_verified_evidence_binding_id",
            "decision",
            "authority_kind",
            "authority_reference",
            "decided_at_ms",
            "evidence_refs",
            "policy_id",
            "policy_revision_or_hash",
            "note",
        },
        "HD10E_ADMISSION_DECISION_ADDITIONAL_FIELD",
    )
    if data.get("schema") != HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_DECISION_SCHEMA:
        raise HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(
            "HD10E_ADMISSION_DECISION_SCHEMA_UNSUPPORTED"
        )
    if data.get("contract") != HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_DECISION_CONTRACT:
        raise HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(
            "HD10E_ADMISSION_DECISION_CONTRACT_UNSUPPORTED"
        )
    source_hash = _stable_text(
        data.get("source_hd10d_projection_hash"), code="HD10E_ADMISSION_SOURCE_HASH_INVALID"
    )
    if not source_hash.startswith("sha256:"):
        raise HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(
            "HD10E_ADMISSION_SOURCE_HASH_INVALID"
        )
    binding_id = _stable_text(
        data.get("source_capability_candidate_verified_evidence_binding_id"),
        code="HD10E_ADMISSION_BINDING_ID_INVALID",
    )
    decision = _stable_text(data.get("decision"), code="HD10E_ADMISSION_DECISION_INVALID")
    if decision not in ADMISSION_DECISIONS:
        raise HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(
            "HD10E_ADMISSION_DECISION_INVALID"
        )
    authority_kind = _stable_text(
        data.get("authority_kind"), code="HD10E_ADMISSION_AUTHORITY_KIND_INVALID"
    )
    if authority_kind not in ADMISSION_AUTHORITIES:
        raise HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(
            "HD10E_ADMISSION_AUTHORITY_KIND_UNSUPPORTED"
        )
    authority_reference = _stable_text(
        data.get("authority_reference"), code="HD10E_ADMISSION_AUTHORITY_REFERENCE_INVALID"
    )
    decided_at_ms = _positive_int(
        data.get("decided_at_ms"), code="HD10E_ADMISSION_DECIDED_AT_INVALID"
    )
    evidence_refs = _string_list(
        data.get("evidence_refs"), code="HD10E_ADMISSION_EVIDENCE_REFS_INVALID"
    )
    policy_id = str(data.get("policy_id") or "").strip()
    policy_revision_or_hash = str(data.get("policy_revision_or_hash") or "").strip()
    if authority_kind == "approved_project_policy":
        if not policy_id or not policy_revision_or_hash:
            raise HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(
                "HD10E_APPROVED_PROJECT_POLICY_IDENTITY_REQUIRED"
            )
        policy_id = _stable_text(policy_id, code="HD10E_POLICY_ID_INVALID")
        policy_revision_or_hash = _stable_text(
            policy_revision_or_hash, code="HD10E_POLICY_REVISION_INVALID"
        )
    elif policy_id or policy_revision_or_hash:
        raise HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(
            "HD10E_HUMAN_APPROVAL_CANNOT_CARRY_POLICY_IDENTITY"
        )
    note = str(data.get("note") or "").strip()
    if note:
        note = _stable_text(note, code="HD10E_ADMISSION_NOTE_INVALID")

    normalized_without_hash = {
        "schema": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_DECISION_SCHEMA,
        "contract": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_DECISION_CONTRACT,
        "source_hd10d_projection_hash": source_hash,
        "source_capability_candidate_verified_evidence_binding_id": binding_id,
        "decision": decision,
        "authority_kind": authority_kind,
        "authority_reference": authority_reference,
        "decided_at_ms": decided_at_ms,
        "evidence_refs": evidence_refs,
        "policy_id": policy_id,
        "policy_revision_or_hash": policy_revision_or_hash,
        "note": note,
    }
    packet_hash = _decision_hash(normalized_without_hash)
    return {
        **normalized_without_hash,
        "admission_decision_packet_id": _decision_id(packet_hash),
        "admission_decision_packet_hash": packet_hash,
    }


def _normalize_sources(projections: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    if not isinstance(projections, Sequence) or isinstance(projections, (str, bytes)):
        raise HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(
            "HD10E_HD10D_SOURCE_SEQUENCE_REQUIRED"
        )
    if not projections:
        raise HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(
            "HD10E_AT_LEAST_ONE_HD10D_SOURCE_REQUIRED"
        )
    if len(projections) > MAX_SOURCES:
        raise HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(
            "HD10E_SOURCE_LIMIT_EXCEEDED"
        )
    normalized = [
        validate_human_demonstration_capability_candidate_verified_evidence_binding(item)
        for item in projections
    ]
    hashes = [str(item["projection_hash"]) for item in normalized]
    if len(hashes) != len(set(hashes)):
        raise HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(
            "HD10E_DUPLICATE_HD10D_SOURCE"
        )
    return sorted(normalized, key=lambda item: str(item["projection_hash"]))


def _normalize_decisions(packets: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    if not isinstance(packets, Sequence) or isinstance(packets, (str, bytes)):
        raise HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(
            "HD10E_DECISION_SEQUENCE_REQUIRED"
        )
    if len(packets) > MAX_DECISIONS:
        raise HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(
            "HD10E_DECISION_LIMIT_EXCEEDED"
        )
    normalized = [
        validate_human_demonstration_capability_candidate_admission_decision(item)
        for item in packets
    ]
    ids = [str(item["admission_decision_packet_id"]) for item in normalized]
    if len(ids) != len(set(ids)):
        raise HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(
            "HD10E_DUPLICATE_ADMISSION_DECISION_PACKET"
        )
    return sorted(normalized, key=lambda item: str(item["admission_decision_packet_hash"]))


def _grounding_resolution(source: Mapping[str, Any], binding: Mapping[str, Any]) -> dict[str, Any]:
    target_source_hash = str(binding["source_hd10c_projection_hash"])
    target_resolution_id = str(binding["source_capability_candidate_grounding_resolution_id"])
    matches: list[dict[str, Any]] = []
    for hd10c_source in source["source_hd10c_projections"]:
        if str(hd10c_source["projection_hash"]) != target_source_hash:
            continue
        for resolution in hd10c_source["capability_candidate_grounding_resolutions"]:
            if str(resolution["capability_candidate_grounding_resolution_id"]) == target_resolution_id:
                matches.append(resolution)
    if len(matches) != 1:
        raise HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(
            "HD10E_SOURCE_GROUNDING_RESOLUTION_REQUIRED_OR_AMBIGUOUS"
        )
    return matches[0]


def _verified_blueprint_path(project_root: Path, binding: Mapping[str, Any]) -> Path:
    ref = binding.get("verified_executable_blueprint_ref")
    if not isinstance(ref, Mapping):
        raise HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(
            "HD10E_VERIFIED_EXECUTABLE_REFERENCE_REQUIRED"
        )
    parsed = LearnedCapabilityExecutableReference.from_dict(ref)
    path = (project_root / parsed.relative_locator).resolve(strict=False)
    if not path.is_file():
        raise HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(
            "HD10E_VERIFIED_EXECUTABLE_BLUEPRINT_MISSING"
        )
    if _file_sha256(path) != parsed.blueprint_sha256:
        raise HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(
            "HD10E_VERIFIED_EXECUTABLE_BLUEPRINT_HASH_DRIFT"
        )
    return path


def _resource_refs_from_project(project: Any) -> tuple[tuple[LearnedCapabilityResourceReference, ...], tuple[LearnedCapabilityResourceReference, ...]]:
    models: list[LearnedCapabilityResourceReference] = []
    observers: list[LearnedCapabilityResourceReference] = []
    for resource in project.resources:
        value = dict(resource.value or {}) if isinstance(resource.value, dict) else {}
        if resource.resource_type == MODEL_RESOURCE_TYPE and str(value.get("schema") or "").strip() == MODEL_RESOURCE_SCHEMA:
            ref_id = str(value.get("model_resource_id") or "").strip()
            if ref_id:
                models.append(
                    LearnedCapabilityResourceReference(
                        ref_id=ref_id,
                        revision_or_hash=str(value.get("resource_revision") or "").strip(),
                    )
                )
        elif resource.resource_type == "observer_profile":
            ref_id = str(value.get("profile_id") or resource.id or "").strip()
            if ref_id:
                observers.append(
                    LearnedCapabilityResourceReference(
                        ref_id=ref_id,
                        revision_or_hash=str(
                            value.get("resource_revision") or value.get("revision_or_hash") or ""
                        ).strip(),
                    )
                )
    models.sort(key=lambda item: (item.ref_id, item.revision_or_hash))
    observers.sort(key=lambda item: (item.ref_id, item.revision_or_hash))
    return tuple(models), tuple(observers)


def _dependency_refs_from_project(project: Any) -> tuple[LearnedCapabilityResourceReference, ...]:
    refs: list[LearnedCapabilityResourceReference] = []
    for item in project.project_capability_imports:
        if not bool(item.enabled):
            continue
        ref_id = str(item.capability_id or "").strip()
        if ref_id:
            refs.append(
                LearnedCapabilityResourceReference(
                    ref_id=ref_id,
                    revision_or_hash=str(item.pinned_capability_revision_or_hash or "").strip(),
                )
            )
    refs.sort(key=lambda item: (item.ref_id, item.revision_or_hash))
    return tuple(refs)


def _build_manifest(
    *,
    source: Mapping[str, Any],
    binding: Mapping[str, Any],
    resolution: Mapping[str, Any],
    decision: Mapping[str, Any],
    project_root: Path,
) -> tuple[LearnedCapabilityManifest, Path]:
    grounded = resolution.get("grounded_manifest_facing_facts")
    if not isinstance(grounded, Mapping):
        raise HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(
            "HD10E_GROUNDED_MANIFEST_FACTS_REQUIRED"
        )
    required = {
        "stable_capability_identity_assignment",
        "intent_family_and_signature_grounding",
        "typed_input_contract_grounding",
        "typed_output_contract_grounding",
        "canonical_precondition_semantic_mapping",
        "canonical_effect_semantic_mapping",
        "applicability_contract_grounding",
        "verification_contract_grounding",
        "side_effect_policy_grounding",
    }
    missing = sorted(required - set(grounded))
    if missing:
        raise HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(
            "HD10E_REQUIRED_GROUNDING_MISSING:" + ",".join(missing)
        )

    executable_payload = binding.get("verified_executable_blueprint_ref")
    executable = LearnedCapabilityExecutableReference.from_dict(executable_payload)
    blueprint_path = _verified_blueprint_path(project_root, binding)
    project = load_blueprint_v2(blueprint_path)

    identity = dict(grounded["stable_capability_identity_assignment"])
    intent = dict(grounded["intent_family_and_signature_grounding"])
    input_grounding = dict(grounded["typed_input_contract_grounding"])
    output_grounding = dict(grounded["typed_output_contract_grounding"])
    precondition = dict(grounded["canonical_precondition_semantic_mapping"])
    effect = dict(grounded["canonical_effect_semantic_mapping"])
    applicability = dict(grounded["applicability_contract_grounding"])
    verification = dict(grounded["verification_contract_grounding"])
    side_effect = dict(grounded["side_effect_policy_grounding"])

    typed_inputs = tuple(
        LearnedCapabilityPortSignature.from_dict(item)
        for item in list(input_grounding.get("ports", []) or [])
    )
    typed_outputs = tuple(
        LearnedCapabilityPortSignature.from_dict(item)
        for item in list(output_grounding.get("ports", []) or [])
    )

    export_matches = [
        item
        for item in project.project_capability_exports
        if bool(item.enabled) and str(item.capability_id or "").strip() == executable.capability_export_id
    ]
    if len(export_matches) != 1:
        raise HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(
            "HD10E_EXECUTABLE_EXPORT_REQUIRED_OR_AMBIGUOUS"
        )
    export = export_matches[0]
    metadata = dict(export.metadata or {})
    semantic_tags = tuple(
        sorted({str(item).strip() for item in list(metadata.get("capability_tags", []) or []) if str(item).strip()})
    )
    role_tags = tuple(
        sorted({str(item).strip() for item in list(metadata.get("role_tags", []) or []) if str(item).strip()})
    )
    model_refs, observer_refs = _resource_refs_from_project(project)
    dependency_refs = _dependency_refs_from_project(project)

    capability_id = _stable_text(identity.get("capability_id"), code="HD10E_CAPABILITY_ID_INVALID")
    base: dict[str, Any] = {
        "schema": LEARNED_CAPABILITY_MANIFEST_SCHEMA,
        "contract": LEARNED_CAPABILITY_MANIFEST_CONTRACT,
        "capability_id": capability_id,
        "revision": "pending",
        "content_hash": "pending",
        "intent_family": _stable_text(intent.get("intent_family"), code="HD10E_INTENT_FAMILY_INVALID"),
        "intent_signature": deepcopy(dict(intent.get("intent_signature", {}) or {})),
        "typed_inputs": [item.to_dict() for item in typed_inputs],
        "typed_outputs": [item.to_dict() for item in typed_outputs],
        "preconditions": [deepcopy(dict(precondition["canonical_manifest_precondition"]))],
        "effect_signature": deepcopy(dict(effect["canonical_manifest_effect"])),
        "verification": deepcopy(dict(verification["verification"])),
        "applicability": deepcopy(dict(applicability["applicability"])),
        "executable_blueprint_ref": executable.to_dict(),
        "model_resource_refs": [item.to_dict() for item in model_refs],
        "observer_profile_refs": [item.to_dict() for item in observer_refs],
        "dependency_refs": [item.to_dict() for item in dependency_refs],
        "provenance": {
            "source_kind": "human_demonstration_capability_candidate",
            "source_hd10d_projection_hash": str(source["projection_hash"]),
            "source_hd10d_binding_id": str(
                binding["capability_candidate_verified_evidence_binding_id"]
            ),
            "source_hd10c_projection_hash": str(binding["source_hd10c_projection_hash"]),
            "source_hd10c_grounding_resolution_id": str(
                binding["source_capability_candidate_grounding_resolution_id"]
            ),
            "source_capability_candidate_proposal_id": str(
                binding["source_capability_candidate_proposal_id"]
            ),
            "source_semantic_capability_boundary_hypothesis_id": str(
                binding["source_semantic_capability_boundary_hypothesis_id"]
            ),
            "semantic_precondition_effect_signature_hash": str(
                binding["semantic_precondition_effect_signature_hash"]
            ),
            "verified_evidence_packet_ids": list(binding["verified_evidence_packet_ids"]),
            "verified_transition_run_ids": [
                str(item["run_id"]) for item in binding["verified_transition_runs"]
            ],
            "admission": {
                "decision_packet_id": str(decision["admission_decision_packet_id"]),
                "decision_packet_hash": str(decision["admission_decision_packet_hash"]),
                "decision": str(decision["decision"]),
                "authority_kind": str(decision["authority_kind"]),
                "authority_reference": str(decision["authority_reference"]),
                "decided_at_ms": int(decision["decided_at_ms"]),
                "evidence_refs": list(decision["evidence_refs"]),
                "policy_id": str(decision["policy_id"]),
                "policy_revision_or_hash": str(decision["policy_revision_or_hash"]),
                "note": str(decision["note"]),
            },
        },
        "admission_state": "approved",
        "display_name": str(export.display_name or "").strip(),
        "description": str(export.description or "").strip(),
        "semantic_tags": list(semantic_tags),
        "role_tags": list(role_tags),
        "side_effect_policy": _stable_text(
            side_effect.get("side_effect_policy"), code="HD10E_SIDE_EFFECT_POLICY_INVALID"
        ),
    }
    content_hash = compute_learned_capability_content_hash(base)
    base["content_hash"] = content_hash
    base["revision"] = learned_capability_revision_id(
        capability_id=capability_id,
        behavior_revision_id=str(binding["capability_candidate_verified_evidence_binding_id"]),
        content_hash=content_hash,
    )
    manifest = LearnedCapabilityManifest.from_dict(base)
    validate_manifest_blueprint_integrity(manifest, blueprint_path, load_project=True)
    return manifest, blueprint_path


def _persist_manifest(
    manifest: LearnedCapabilityManifest,
    *,
    artifact_root: Path,
) -> tuple[str, str, bool]:
    manifest_dir = artifact_root / "manifests"
    locator = f"manifests/{manifest.revision}{LEARNED_CAPABILITY_MANIFEST_SUFFIX}"
    target = artifact_root / locator
    target.parent.mkdir(parents=True, exist_ok=True)
    reused = False
    if target.exists():
        existing = load_learned_capability_manifest(target)
        if existing.to_dict() != manifest.to_dict():
            raise HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(
                "HD10E_EXISTING_MANIFEST_CONTENT_CONFLICT"
            )
        reused = True
    else:
        save_learned_capability_manifest(manifest, target)
    return locator, _file_sha256(target), reused


def admit_and_materialize_human_demonstration_capability_candidates(
    hd10d_projections: Sequence[Mapping[str, Any]],
    admission_decisions: Sequence[Mapping[str, Any]] = (),
    *,
    project_root: str | Path = ".",
    artifact_root: str | Path,
) -> dict[str, Any]:
    sources = _normalize_sources(hd10d_projections)
    decisions = _normalize_decisions(admission_decisions)
    root = Path(project_root).expanduser().resolve(strict=False)
    artifacts = Path(artifact_root).expanduser().resolve(strict=False)
    artifacts.mkdir(parents=True, exist_ok=True)

    binding_index: dict[tuple[str, str], tuple[dict[str, Any], dict[str, Any]]] = {}
    for source in sources:
        source_hash = str(source["projection_hash"])
        for binding in source["capability_candidate_verified_evidence_bindings"]:
            key = (
                source_hash,
                str(binding["capability_candidate_verified_evidence_binding_id"]),
            )
            if key in binding_index:
                raise HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(
                    "HD10E_DUPLICATE_BINDING_IDENTITY"
                )
            binding_index[key] = (source, binding)

    decisions_by_binding: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for decision in decisions:
        key = (
            str(decision["source_hd10d_projection_hash"]),
            str(decision["source_capability_candidate_verified_evidence_binding_id"]),
        )
        if key not in binding_index:
            raise HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(
                "HD10E_ADMISSION_DECISION_SOURCE_BINDING_NOT_FOUND"
            )
        decisions_by_binding.setdefault(key, []).append(decision)

    records: list[dict[str, Any]] = []
    residuals: list[dict[str, Any]] = []

    for source in sources:
        source_hash = str(source["projection_hash"])
        for upstream in source["capability_candidate_verified_evidence_binding_residuals"]:
            upstream_id = str(
                upstream["capability_candidate_verified_evidence_binding_residual_id"]
            )
            residuals.append(
                {
                    "schema": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_RESIDUAL_SCHEMA,
                    "contract": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_MATERIALIZATION_CONTRACT,
                    "capability_candidate_admission_manifest_residual_id": _residual_id(
                        source_hash, upstream_id
                    ),
                    "residual_kind": "propagated_hd10d_non_binding_residual",
                    "source_hd10d_projection_hash": source_hash,
                    "source_hd10d_residual_id": upstream_id,
                    "capability_candidate_admitted": False,
                    "learned_capability_manifest_materialized": False,
                    "library_membership_mutated": False,
                    "registry_mutated": False,
                }
            )

        for binding in source["capability_candidate_verified_evidence_bindings"]:
            binding_id = str(binding["capability_candidate_verified_evidence_binding_id"])
            key = (source_hash, binding_id)
            matching = decisions_by_binding.get(key, [])
            if len(matching) > 1:
                raise HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(
                    "HD10E_MULTIPLE_ADMISSION_DECISIONS_FOR_BINDING"
                )
            resolution = _grounding_resolution(source, binding)
            common = {
                "schema": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_RECORD_SCHEMA,
                "contract": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_MATERIALIZATION_CONTRACT,
                "source_hd10d_projection_hash": source_hash,
                "source_capability_candidate_verified_evidence_binding_id": binding_id,
                "source_capability_candidate_grounding_resolution_id": str(
                    binding["source_capability_candidate_grounding_resolution_id"]
                ),
                "source_capability_candidate_proposal_id": str(
                    binding["source_capability_candidate_proposal_id"]
                ),
                "source_semantic_capability_boundary_hypothesis_id": str(
                    binding["source_semantic_capability_boundary_hypothesis_id"]
                ),
                "semantic_precondition_effect_signature_hash": str(
                    binding["semantic_precondition_effect_signature_hash"]
                ),
                "source_admission_ready": bool(binding["admission_ready"]),
                "source_evidence_scope_complete": bool(binding["evidence_scope_complete"]),
                "behavior_variant_selection_performed": False,
                "canonical_behavior_variant_selected": False,
                "library_membership_mutated": False,
                "registry_mutated": False,
                "blueprint_materialized": False,
                "runtime_plan_constructed": False,
                "runner_invoked": False,
                "capture_owned": False,
                "input_observed": False,
                "input_dispatched": False,
                "model_inference_performed": False,
            }
            if not matching:
                records.append(
                    {
                        **common,
                        "capability_candidate_admission_record_id": _pending_record_id(
                            source_hash, binding_id
                        ),
                        "admission_decision_packet_id": "",
                        "admission_decision": "pending",
                        "admission_authority_kind": "",
                        "admission_authority_reference": "",
                        "manual_or_policy_admission_decision_performed": False,
                        "capability_candidate_admitted": False,
                        "learned_capability_manifest_materialized": False,
                        "learned_capability_manifest_locator": "",
                        "learned_capability_manifest_sha256": "",
                        "learned_capability_manifest_content_hash": "",
                        "learned_capability_revision": "",
                        "manifest_existing_exact_artifact_reused": False,
                        "admission_status": "pending_explicit_admission_decision",
                    }
                )
                continue

            decision = matching[0]
            decision_id = str(decision["admission_decision_packet_id"])
            record_id = _record_id(source_hash, binding_id, decision_id)
            if decision["decision"] == "reject":
                records.append(
                    {
                        **common,
                        "capability_candidate_admission_record_id": record_id,
                        "admission_decision_packet_id": decision_id,
                        "admission_decision": "reject",
                        "admission_authority_kind": str(decision["authority_kind"]),
                        "admission_authority_reference": str(decision["authority_reference"]),
                        "manual_or_policy_admission_decision_performed": True,
                        "capability_candidate_admitted": False,
                        "learned_capability_manifest_materialized": False,
                        "learned_capability_manifest_locator": "",
                        "learned_capability_manifest_sha256": "",
                        "learned_capability_manifest_content_hash": "",
                        "learned_capability_revision": "",
                        "manifest_existing_exact_artifact_reused": False,
                        "admission_status": "explicitly_rejected",
                    }
                )
                continue

            if not bool(binding["admission_ready"]) or not bool(binding["evidence_scope_complete"]):
                raise HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(
                    "HD10E_APPROVAL_REQUIRES_ADMISSION_READY_VERIFIED_BINDING"
                )
            if list(binding.get("blocking_requirement_ids", []) or []):
                raise HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(
                    "HD10E_APPROVAL_FORBIDS_BLOCKING_REQUIREMENTS"
                )
            if bool(binding.get("review_blocked_candidate", False)):
                raise HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(
                    "HD10E_APPROVAL_FORBIDS_REVIEW_BLOCKED_CANDIDATE"
                )
            if bool(binding.get("canonical_behavior_variant_selected", False)) or bool(
                binding.get("behavior_variant_selection_performed", False)
            ):
                raise HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(
                    "HD10E_BEHAVIOR_VARIANT_ACTION_IDENTITY_FORBIDDEN"
                )

            manifest, blueprint_path = _build_manifest(
                source=source,
                binding=binding,
                resolution=resolution,
                decision=decision,
                project_root=root,
            )
            locator, manifest_sha, reused = _persist_manifest(manifest, artifact_root=artifacts)
            validate_manifest_blueprint_integrity(manifest, blueprint_path, load_project=True)
            records.append(
                {
                    **common,
                    "capability_candidate_admission_record_id": record_id,
                    "admission_decision_packet_id": decision_id,
                    "admission_decision": "approve",
                    "admission_authority_kind": str(decision["authority_kind"]),
                    "admission_authority_reference": str(decision["authority_reference"]),
                    "manual_or_policy_admission_decision_performed": True,
                    "capability_candidate_admitted": True,
                    "learned_capability_manifest_materialized": True,
                    "learned_capability_manifest_locator": locator,
                    "learned_capability_manifest_sha256": manifest_sha,
                    "learned_capability_manifest_content_hash": manifest.content_hash,
                    "learned_capability_revision": manifest.revision,
                    "manifest_existing_exact_artifact_reused": reused,
                    "admission_status": "approved_manifest_materialized",
                    "learned_capability_manifest": manifest.to_dict(),
                }
            )

    if len(records) > MAX_RECORDS:
        raise HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(
            "HD10E_RECORD_LIMIT_EXCEEDED"
        )
    if len(residuals) > MAX_RESIDUALS:
        raise HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(
            "HD10E_RESIDUAL_LIMIT_EXCEEDED"
        )
    records.sort(key=lambda item: str(item["capability_candidate_admission_record_id"]))
    residuals.sort(
        key=lambda item: str(item["capability_candidate_admission_manifest_residual_id"])
    )

    payload_without_hash = {
        "schema": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_MATERIALIZATION_PROJECTION_SCHEMA,
        "contract": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_MATERIALIZATION_CONTRACT,
        "source_hd10d_schema": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_EVIDENCE_BINDING_PROJECTION_SCHEMA,
        "source_hd10d_projections": [deepcopy(item) for item in sources],
        "source_hd10d_projection_count": len(sources),
        "admission_decision_packets": [deepcopy(item) for item in decisions],
        "admission_decision_packet_count": len(decisions),
        "capability_candidate_admission_records": records,
        "capability_candidate_admission_record_count": len(records),
        "admitted_candidate_count": sum(
            1 for item in records if bool(item["capability_candidate_admitted"])
        ),
        "materialized_manifest_count": sum(
            1 for item in records if bool(item["learned_capability_manifest_materialized"])
        ),
        "rejected_candidate_count": sum(
            1 for item in records if item["admission_status"] == "explicitly_rejected"
        ),
        "pending_decision_count": sum(
            1
            for item in records
            if item["admission_status"] == "pending_explicit_admission_decision"
        ),
        "capability_candidate_admission_manifest_residuals": residuals,
        "capability_candidate_admission_manifest_residual_count": len(residuals),
        "explicit_admission_performed": any(
            bool(item["manual_or_policy_admission_decision_performed"]) for item in records
        ),
        "learned_capability_manifest_materialized": any(
            bool(item["learned_capability_manifest_materialized"]) for item in records
        ),
        "library_membership_mutated": False,
        "registry_mutated": False,
        "blueprint_materialized": False,
        "runtime_plan_constructed": False,
        "runner_invoked": False,
        "capture_owned": False,
        "input_observed": False,
        "input_dispatched": False,
        "model_inference_performed": False,
        "section_terminal_manifest_materialization_only": True,
    }
    return {**payload_without_hash, "projection_hash": _sha256(payload_without_hash)}


def validate_human_demonstration_capability_candidate_admission_materialization(
    payload: Any,
) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(
            "HD10E_PROJECTION_OBJECT_REQUIRED"
        )
    data = deepcopy(dict(payload))
    if data.get("schema") != HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_MATERIALIZATION_PROJECTION_SCHEMA:
        raise HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(
            "HD10E_PROJECTION_SCHEMA_UNSUPPORTED"
        )
    if data.get("contract") != HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_MATERIALIZATION_CONTRACT:
        raise HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(
            "HD10E_PROJECTION_CONTRACT_UNSUPPORTED"
        )
    source_count = len(list(data.get("source_hd10d_projections", []) or []))
    if source_count != int(data.get("source_hd10d_projection_count", -1)):
        raise HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(
            "HD10E_SOURCE_COUNT_MISMATCH"
        )
    decision_count = len(list(data.get("admission_decision_packets", []) or []))
    if decision_count != int(data.get("admission_decision_packet_count", -1)):
        raise HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(
            "HD10E_DECISION_COUNT_MISMATCH"
        )
    records = list(data.get("capability_candidate_admission_records", []) or [])
    residuals = list(data.get("capability_candidate_admission_manifest_residuals", []) or [])
    if len(records) != int(data.get("capability_candidate_admission_record_count", -1)):
        raise HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(
            "HD10E_RECORD_COUNT_MISMATCH"
        )
    if len(residuals) != int(data.get("capability_candidate_admission_manifest_residual_count", -1)):
        raise HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(
            "HD10E_RESIDUAL_COUNT_MISMATCH"
        )
    admitted = sum(1 for item in records if bool(item.get("capability_candidate_admitted")))
    materialized = sum(
        1 for item in records if bool(item.get("learned_capability_manifest_materialized"))
    )
    rejected = sum(1 for item in records if item.get("admission_status") == "explicitly_rejected")
    pending = sum(
        1
        for item in records
        if item.get("admission_status") == "pending_explicit_admission_decision"
    )
    if admitted != int(data.get("admitted_candidate_count", -1)):
        raise HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(
            "HD10E_ADMITTED_COUNT_MISMATCH"
        )
    if materialized != int(data.get("materialized_manifest_count", -1)):
        raise HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(
            "HD10E_MATERIALIZED_COUNT_MISMATCH"
        )
    if rejected != int(data.get("rejected_candidate_count", -1)):
        raise HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(
            "HD10E_REJECTED_COUNT_MISMATCH"
        )
    if pending != int(data.get("pending_decision_count", -1)):
        raise HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(
            "HD10E_PENDING_COUNT_MISMATCH"
        )
    if admitted != materialized:
        raise HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(
            "HD10E_ADMISSION_MANIFEST_MATERIALIZATION_MISMATCH"
        )
    for record in records:
        if bool(record.get("registry_mutated")) or bool(record.get("library_membership_mutated")):
            raise HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(
                "HD10E_LIBRARY_OR_REGISTRY_MUTATION_FORBIDDEN"
            )
        if any(
            bool(record.get(key))
            for key in (
                "blueprint_materialized",
                "runtime_plan_constructed",
                "runner_invoked",
                "capture_owned",
                "input_observed",
                "input_dispatched",
                "model_inference_performed",
            )
        ):
            raise HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(
                "HD10E_FORBIDDEN_AUTHORITY_TRUE"
            )
        if bool(record.get("capability_candidate_admitted")):
            if record.get("admission_decision") != "approve":
                raise HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(
                    "HD10E_ADMITTED_RECORD_DECISION_INVALID"
                )
            if not bool(record.get("source_admission_ready")):
                raise HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(
                    "HD10E_ADMITTED_RECORD_SOURCE_NOT_READY"
                )
            manifest_payload = record.get("learned_capability_manifest")
            LearnedCapabilityManifest.from_dict(manifest_payload)
    if any(
        bool(data.get(key))
        for key in (
            "library_membership_mutated",
            "registry_mutated",
            "blueprint_materialized",
            "runtime_plan_constructed",
            "runner_invoked",
            "capture_owned",
            "input_observed",
            "input_dispatched",
            "model_inference_performed",
        )
    ):
        raise HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(
            "HD10E_PROJECTION_FORBIDDEN_AUTHORITY_TRUE"
        )
    if data.get("section_terminal_manifest_materialization_only") is not True:
        raise HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(
            "HD10E_SECTION_TERMINAL_BOUNDARY_MISSING"
        )
    expected_without_hash = deepcopy(data)
    actual_hash = str(expected_without_hash.pop("projection_hash", ""))
    expected_hash = _sha256(expected_without_hash)
    if actual_hash != expected_hash:
        raise HumanDemonstrationCapabilityCandidateAdmissionMaterializationError(
            "HD10E_PROJECTION_HASH_MISMATCH"
        )
    return data


__all__ = [
    "HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_DECISION_SCHEMA",
    "HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_DECISION_CONTRACT",
    "HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_MATERIALIZATION_PROJECTION_SCHEMA",
    "HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_RECORD_SCHEMA",
    "HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_RESIDUAL_SCHEMA",
    "HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_MATERIALIZATION_CONTRACT",
    "ADMISSION_DECISIONS",
    "ADMISSION_AUTHORITIES",
    "HumanDemonstrationCapabilityCandidateAdmissionMaterializationError",
    "validate_human_demonstration_capability_candidate_admission_decision",
    "admit_and_materialize_human_demonstration_capability_candidates",
    "validate_human_demonstration_capability_candidate_admission_materialization",
]
