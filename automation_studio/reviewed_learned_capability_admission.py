from __future__ import annotations

"""Source-neutral reviewed Learned Capability admission.

This module is deliberately independent from Human Demonstration / HD12C.  It
accepts one already human-approved, already product-verified normal Saved
Blueprint v2 artifact, materializes only its LC1 manifest plus an exact-byte
Library copy, and registers explicit LearnedBehaviorLibrary membership through
that repository's existing generic manifest-asset path.

It never authors or rewrites the source Blueprint, never creates a RuntimePlan,
never calls a Runner, never grants Input/Shell/MCP authority, and never performs
automatic promotion.  LearnedCapabilityRegistry / SemanticIndex remain derived
caches and are not mutated directly.
"""

from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile
import time
from typing import Any, Mapping

from automation_studio.blueprint_v2 import BlueprintV2Project, load_blueprint_v2, project_uid
from automation_studio.learned_capability_dependency_closure import (
    LearnedCapabilityDependencyClosureError,
    build_learned_capability_dependency_closure,
    dependency_closure_path_for_blueprint,
    materialize_dependency_closure,
    verify_materialized_dependency_closure,
    write_dependency_closure_manifest,
)
from automation_studio.learned_behavior_library import (
    LearnedBehaviorLibraryManifestAsset,
    LearnedBehaviorLibraryRepository,
)
from automation_studio.learned_capability_manifest import (
    LEARNED_CAPABILITY_MANIFEST_CONTRACT,
    LEARNED_CAPABILITY_MANIFEST_SCHEMA,
    LearnedCapabilityExecutableReference,
    LearnedCapabilityManifest,
    LearnedCapabilityManifestError,
    LearnedCapabilityPortSignature,
    LearnedCapabilityResourceReference,
    compute_learned_capability_content_hash,
    learned_capability_revision_id,
    load_learned_capability_manifest,
    manifest_path_for_blueprint,
    save_learned_capability_manifest,
    validate_manifest_blueprint_integrity,
)
from automation_studio.learned_capability_semantic_contract import (
    LearnedCapabilitySemanticContractError,
    project_learned_capability_semantics,
)
from automation_studio.model_resource_registry import MODEL_RESOURCE_SCHEMA, MODEL_RESOURCE_TYPE


REVIEWED_LEARNED_CAPABILITY_ADMISSION_SCHEMA = "reviewed_learned_capability_admission_v0_1"
REVIEWED_LEARNED_CAPABILITY_ADMISSION_CONTRACT = (
    "source_neutral_exact_reviewed_saved_blueprint_v2_to_existing_lc1_manifest_and_generic_"
    "learnedbehaviorlibrary_manifest_membership_exact_byte_copy_explicit_human_approval_"
    "no_hd12c_relabel_no_source_blueprint_mutation_no_registry_direct_mutation_no_runtimeplan_"
    "runner_input_shell_mcp_or_automatic_promotion_v0_1"
)
REVIEWED_LEARNED_CAPABILITY_RESULT_SCHEMA = "reviewed_learned_capability_admission_result_v0_1"
REVIEWED_LEARNED_CAPABILITY_MEMBERSHIP_POLICY_ID = "explicit_reviewed_source_neutral_admission_v0_1"


class ReviewedLearnedCapabilityAdmissionError(ValueError):
    pass


def _text(value: Any, *, code: str, max_chars: int = 4096) -> str:
    result = str(value or "").strip()
    if not result or len(result) > max_chars or any(ord(ch) < 32 for ch in result):
        raise ReviewedLearnedCapabilityAdmissionError(code)
    return result


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _semantic_hash(value: Any) -> str:
    return "sha256:" + sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _file_sha256(path: Path) -> str:
    return "sha256:" + sha256(path.read_bytes()).hexdigest()


def _json_mapping(value: Any, *, code: str, allow_empty: bool = False) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise ReviewedLearnedCapabilityAdmissionError(code)
    payload = deepcopy(dict(value))
    if not allow_empty and not payload:
        raise ReviewedLearnedCapabilityAdmissionError(code)
    try:
        _canonical_json(payload)
    except Exception as exc:
        raise ReviewedLearnedCapabilityAdmissionError(code) from exc
    return payload


def _string_list(value: Any, *, code: str, allow_empty: bool = True) -> list[str]:
    if value in (None, "") and allow_empty:
        return []
    if not isinstance(value, (list, tuple)):
        raise ReviewedLearnedCapabilityAdmissionError(code)
    result = [str(item or "").strip() for item in value]
    if any(not item for item in result):
        raise ReviewedLearnedCapabilityAdmissionError(code)
    return list(dict.fromkeys(result))


def _interface_ports(project: BlueprintV2Project) -> tuple[tuple[LearnedCapabilityPortSignature, ...], tuple[LearnedCapabilityPortSignature, ...]]:
    interface = project.blueprint_interface
    if interface is None:
        raise ReviewedLearnedCapabilityAdmissionError("REVIEWED_CAPABILITY_BLUEPRINT_INTERFACE_REQUIRED")
    ports = tuple(
        LearnedCapabilityPortSignature(
            port_id=str(port.interface_port_id or "").strip(),
            direction=str(port.direction or "").strip(),
            edge_kind=str(port.edge_kind or "").strip(),
            port_type=str(port.port_type or "").strip(),
            required=bool(port.required),
            multiple=bool(port.multiple),
        )
        for port in interface.ports
    )
    return (
        tuple(item for item in ports if item.direction == "input"),
        tuple(item for item in ports if item.direction == "output"),
    )


def _resource_refs(project: BlueprintV2Project) -> tuple[tuple[LearnedCapabilityResourceReference, ...], tuple[LearnedCapabilityResourceReference, ...]]:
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
                        revision_or_hash=str(value.get("resource_revision") or value.get("revision_or_hash") or "").strip(),
                    )
                )
    models.sort(key=lambda item: (item.ref_id, item.revision_or_hash))
    observers.sort(key=lambda item: (item.ref_id, item.revision_or_hash))
    return tuple(models), tuple(observers)


def _dependency_refs(project: BlueprintV2Project) -> tuple[LearnedCapabilityResourceReference, ...]:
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


def normalize_reviewed_learned_capability_admission(value: Any) -> dict[str, Any]:
    item = _json_mapping(value, code="REVIEWED_CAPABILITY_ADMISSION_OBJECT_REQUIRED")
    if item.get("schema") != REVIEWED_LEARNED_CAPABILITY_ADMISSION_SCHEMA:
        raise ReviewedLearnedCapabilityAdmissionError("REVIEWED_CAPABILITY_ADMISSION_SCHEMA_UNSUPPORTED")
    if item.get("contract") != REVIEWED_LEARNED_CAPABILITY_ADMISSION_CONTRACT:
        raise ReviewedLearnedCapabilityAdmissionError("REVIEWED_CAPABILITY_ADMISSION_CONTRACT_UNSUPPORTED")
    for key in (
        "source_kind",
        "source_subject_id",
        "source_subject_hash",
        "review_id",
        "capability_id",
        "blueprint_path",
        "blueprint_sha256",
        "run_ref",
    ):
        item[key] = _text(item.get(key), code=f"REVIEWED_CAPABILITY_{key.upper()}_REQUIRED")
    review_revision = item.get("review_revision")
    if isinstance(review_revision, bool) or not isinstance(review_revision, int) or review_revision < 1:
        raise ReviewedLearnedCapabilityAdmissionError("REVIEWED_CAPABILITY_REVIEW_REVISION_INVALID")
    item["review_revision"] = review_revision
    review_decided_at_ms = item.get("review_decided_at_ms")
    if isinstance(review_decided_at_ms, bool) or not isinstance(review_decided_at_ms, int) or review_decided_at_ms < 0:
        raise ReviewedLearnedCapabilityAdmissionError("REVIEWED_CAPABILITY_REVIEW_DECIDED_AT_MS_INVALID")
    item["review_decided_at_ms"] = review_decided_at_ms
    item["source_refs"] = _string_list(item.get("source_refs"), code="REVIEWED_CAPABILITY_SOURCE_REFS_INVALID", allow_empty=False)
    item["semantic_contract"] = _json_mapping(
        item.get("semantic_contract"), code="REVIEWED_CAPABILITY_SEMANTIC_CONTRACT_REQUIRED"
    )
    required_semantic_keys = {
        "intent_family",
        "intent_signature",
        "preconditions",
        "effect_signature",
        "verification",
        "applicability",
        "side_effect_policy",
    }
    missing = sorted(required_semantic_keys - set(item["semantic_contract"]))
    if missing:
        raise ReviewedLearnedCapabilityAdmissionError(
            "REVIEWED_CAPABILITY_SEMANTIC_CONTRACT_INCOMPLETE:" + ",".join(missing)
        )
    if not isinstance(item["semantic_contract"].get("preconditions"), list):
        raise ReviewedLearnedCapabilityAdmissionError("REVIEWED_CAPABILITY_PRECONDITIONS_INVALID")
    for key in ("intent_signature", "effect_signature", "verification", "applicability"):
        _json_mapping(
            item["semantic_contract"].get(key),
            code=f"REVIEWED_CAPABILITY_{key.upper()}_INVALID",
        )
    _text(item["semantic_contract"].get("intent_family"), code="REVIEWED_CAPABILITY_INTENT_FAMILY_REQUIRED")
    _text(item["semantic_contract"].get("side_effect_policy"), code="REVIEWED_CAPABILITY_SIDE_EFFECT_POLICY_REQUIRED")
    item["semantic_contract"]["semantic_tags"] = _string_list(
        item["semantic_contract"].get("semantic_tags", []),
        code="REVIEWED_CAPABILITY_SEMANTIC_TAGS_INVALID",
    )
    item["semantic_contract"]["role_tags"] = _string_list(
        item["semantic_contract"].get("role_tags", []),
        code="REVIEWED_CAPABILITY_ROLE_TAGS_INVALID",
    )
    for key in (
        "human_review_approved",
        "verified_terminal_success",
        "semantic_effect_verified",
        "source_neutral",
    ):
        if item.get(key) is not True:
            raise ReviewedLearnedCapabilityAdmissionError(f"REVIEWED_CAPABILITY_{key.upper()}_REQUIRED")
    for key in (
        "source_blueprint_mutated",
        "hd12c_human_demonstration_relabelled",
        "source_specific_hd12c_route_reused",
        "automatic_promotion_requested",
    ):
        if item.get(key) is not False:
            raise ReviewedLearnedCapabilityAdmissionError(f"REVIEWED_CAPABILITY_{key.upper()}_MUST_BE_FALSE")
    return item


def _build_manifest(
    project: BlueprintV2Project,
    blueprint_path: Path,
    admission: Mapping[str, Any],
    *,
    relative_locator: str,
    created_at_ms: int,
    reviewed: bool = True,
) -> LearnedCapabilityManifest:
    capability_id = str(admission["capability_id"])
    exports = [
        item
        for item in project.project_capability_exports
        if bool(item.enabled) and str(item.capability_id or "").strip() == capability_id
    ]
    if len(exports) != 1:
        raise ReviewedLearnedCapabilityAdmissionError("REVIEWED_CAPABILITY_EXPORT_REQUIRED_OR_AMBIGUOUS")
    export = exports[0]
    interface = project.blueprint_interface
    if interface is None:
        raise ReviewedLearnedCapabilityAdmissionError("REVIEWED_CAPABILITY_BLUEPRINT_INTERFACE_REQUIRED")
    if str(export.interface_id or "").strip() != str(interface.interface_id or "").strip():
        raise ReviewedLearnedCapabilityAdmissionError("REVIEWED_CAPABILITY_EXPORT_INTERFACE_MISMATCH")
    if str(export.interface_revision_or_hash or "").strip() != str(interface.revision_or_hash or "").strip():
        raise ReviewedLearnedCapabilityAdmissionError("REVIEWED_CAPABILITY_EXPORT_INTERFACE_REVISION_MISMATCH")

    actual_sha = _file_sha256(blueprint_path)
    if actual_sha != str(admission["blueprint_sha256"]):
        raise ReviewedLearnedCapabilityAdmissionError("REVIEWED_CAPABILITY_SOURCE_BLUEPRINT_HASH_MISMATCH")

    typed_inputs, typed_outputs = _interface_ports(project)
    model_refs, observer_refs = _resource_refs(project)
    dependency_refs = _dependency_refs(project)
    semantic = dict(admission["semantic_contract"])
    export_metadata = dict(export.metadata or {})
    semantic_tags = sorted(
        set(semantic.get("semantic_tags", []))
        | {str(item).strip() for item in list(export_metadata.get("capability_tags", []) or []) if str(item).strip()}
    )
    role_tags = sorted(
        set(semantic.get("role_tags", []))
        | {str(item).strip() for item in list(export_metadata.get("role_tags", []) or []) if str(item).strip()}
    )
    executable = LearnedCapabilityExecutableReference(
        blueprint_sha256=actual_sha,
        project_uid=project_uid(project),
        definition_document_id=str(interface.definition_document_id or "").strip(),
        capability_export_id=str(export.capability_id or "").strip(),
        capability_export_revision=str(export.capability_revision_or_hash or "").strip(),
        interface_id=str(interface.interface_id or "").strip(),
        interface_revision=str(interface.revision_or_hash or "").strip(),
        relative_locator=relative_locator,
    )
    base: dict[str, Any] = {
        "schema": LEARNED_CAPABILITY_MANIFEST_SCHEMA,
        "contract": LEARNED_CAPABILITY_MANIFEST_CONTRACT,
        "capability_id": capability_id,
        "revision": "pending",
        "content_hash": "pending",
        "intent_family": str(semantic["intent_family"]).strip(),
        "intent_signature": deepcopy(dict(semantic["intent_signature"])),
        "typed_inputs": [item.to_dict() for item in typed_inputs],
        "typed_outputs": [item.to_dict() for item in typed_outputs],
        "preconditions": [deepcopy(dict(item)) for item in list(semantic["preconditions"])],
        "effect_signature": deepcopy(dict(semantic["effect_signature"])),
        "verification": deepcopy(dict(semantic["verification"])),
        "applicability": deepcopy(dict(semantic["applicability"])),
        "executable_blueprint_ref": executable.to_dict(),
        "model_resource_refs": [item.to_dict() for item in model_refs],
        "observer_profile_refs": [item.to_dict() for item in observer_refs],
        "dependency_refs": [item.to_dict() for item in dependency_refs],
        "provenance": {
            "source_kind": str(admission["source_kind"]),
            "source_subject_id": str(admission["source_subject_id"]),
            "source_subject_hash": str(admission["source_subject_hash"]),
            "source_refs": list(admission["source_refs"]),
            "review": {
                "review_id": str(admission["review_id"]),
                "review_revision": int(admission["review_revision"]),
                "decision": "APPROVE" if reviewed else "PENDING",
                "explicit_human_review": reviewed,
            },
            "run_ref": str(admission["run_ref"]),
            "terminal_learning_evidence": deepcopy(admission.get("terminal_learning_evidence") or {}),
            "source_blueprint_sha256": actual_sha,
            **({"source_blueprint_path": str(blueprint_path)}
               if admission["source_kind"] == "authored_saved_blueprint" else {}),
            "source_neutral": True,
            "hd12c_human_demonstration_relabelled": False,
            "source_specific_hd12c_route_reused": False,
            "created_at_ms": int(created_at_ms),
        },
        "admission_state": "approved" if reviewed else "draft",
        "display_name": str(export.display_name or capability_id).strip(),
        "description": str(export.description or "").strip(),
        "semantic_tags": semantic_tags,
        "role_tags": role_tags,
        "side_effect_policy": str(semantic["side_effect_policy"]).strip(),
    }
    if admission.get("proposer"):
        base["provenance"]["proposer"] = deepcopy(admission["proposer"])
    content_hash = compute_learned_capability_content_hash(base)
    base["content_hash"] = content_hash
    base["revision"] = learned_capability_revision_id(
        capability_id=capability_id,
        behavior_revision_id=str(admission["source_subject_hash"]),
        content_hash=content_hash,
    )
    return LearnedCapabilityManifest.from_dict(base)


def _write_exact_copy(source: Path, destination: Path, expected_sha256: str) -> bool:
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        if _file_sha256(destination) != expected_sha256:
            raise ReviewedLearnedCapabilityAdmissionError("REVIEWED_CAPABILITY_LIBRARY_BLUEPRINT_CONFLICT")
        return False
    payload = source.read_bytes()
    if "sha256:" + sha256(payload).hexdigest() != expected_sha256:
        raise ReviewedLearnedCapabilityAdmissionError("REVIEWED_CAPABILITY_SOURCE_BLUEPRINT_HASH_DRIFT")
    temp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            prefix=f".{destination.name}.",
            suffix=".tmp",
            dir=destination.parent,
            delete=False,
        ) as handle:
            temp_path = Path(handle.name)
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, destination)
        temp_path = None
    finally:
        if temp_path is not None:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                pass
    return True


class ReviewedLearnedCapabilityAdmissionService:
    """Generic reviewed capability admission over existing LC1/Library contracts."""

    def __init__(self, *, library_repository: LearnedBehaviorLibraryRepository, now_ms=None) -> None:
        if not isinstance(library_repository, LearnedBehaviorLibraryRepository):
            raise ReviewedLearnedCapabilityAdmissionError("REVIEWED_CAPABILITY_LIBRARY_REPOSITORY_REQUIRED")
        self._library = library_repository
        self._now_ms = now_ms or (lambda: int(time.time() * 1000))

    def _authored_candidate_path(self, candidate_id: str, *, prefix: str = "authored.") -> Path:
        value = str(candidate_id)
        digest = value.removeprefix(prefix)
        if not value.startswith(prefix) or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
            raise ReviewedLearnedCapabilityAdmissionError("AUTHORED_CANDIDATE_ID_INVALID")
        # Pending review metadata only; the existing Library index remains the
        # sole membership authority. A proposal never adds a Library entry.
        root = (self._library.root / "pending_reviews").resolve()
        if not root.is_relative_to(self._library.root.resolve()):
            raise ReviewedLearnedCapabilityAdmissionError("AUTHORED_CANDIDATE_PATH_INVALID")
        path = root / (value + ".json")
        if path.is_symlink():
            raise ReviewedLearnedCapabilityAdmissionError("AUTHORED_CANDIDATE_PATH_INVALID")
        return path

    def propose_edit_test_review(self, artifact: Any, *, proposal_evidence: Mapping[str, Any] | None = None,
                                lifetime_ms: int = 900_000) -> dict[str, Any]:
        """Pre-execution review of an exact edit; grants dry-run testing only.

        This pending review uses the existing metadata store, independently of
        post-effect Library admission. Neither proposal nor compilation approves it.
        """
        from automation_studio.existing_skill_iterative_edit import ExistingSkillEditArtifact
        from automation_studio.saved_blueprint_executable_identity import verify_current_saved_blueprint_executable_identity
        if not isinstance(artifact, ExistingSkillEditArtifact) or not artifact.ok or not artifact.review_required:
            raise ReviewedLearnedCapabilityAdmissionError("EDIT_TEST_CANDIDATE_REQUIRED")
        verify_current_saved_blueprint_executable_identity(artifact.identity_before_edit["blueprint_path"], artifact.identity_before_edit)
        verify_current_saved_blueprint_executable_identity(artifact.blueprint_path, artifact.identity_after_edit)
        if not 1 <= lifetime_ms <= 900_000:
            raise ReviewedLearnedCapabilityAdmissionError("EDIT_TEST_REVIEW_LIFETIME_INVALID")
        now = int(self._now_ms())
        core = {"schema": "saved_edit_test_review_v0_1", "artifact_hash": _semantic_hash(artifact.to_dict()),
            "source_identity": deepcopy(dict(artifact.identity_before_edit)),
            "candidate_identity": deepcopy(dict(artifact.identity_after_edit)),
            "source_run_id": artifact.source_run_id, "created_at_ms": now, "expires_at_ms": now + lifetime_ms,
            "proposal_evidence": deepcopy(dict(proposal_evidence or {})), "permission": "DRY_RUN_TEST_ONLY"}
        identity = "edit_test." + _semantic_hash(core)[7:]
        record = {**core, "review_id": identity, "decision": "PENDING"}
        path = self._authored_candidate_path(identity, prefix="edit_test.")
        with self._library._exclusive_file_lock():
            if path.exists():
                return self.edit_test_review(identity)
            self._write_authored_candidate(path, record)
        return record

    def edit_test_review(self, review_id: str) -> dict[str, Any]:
        from automation_studio.learned_behavior_library import read_bounded_metadata_file
        record = read_bounded_metadata_file(self._authored_candidate_path(review_id, prefix="edit_test."))
        core = {k: v for k, v in record.items() if k not in {"review_id", "decision", "decided_at_ms"}}
        if record.get("review_id") != review_id or review_id != "edit_test." + _semantic_hash(core)[7:]:
            raise ReviewedLearnedCapabilityAdmissionError("EDIT_TEST_REVIEW_IDENTITY_MISMATCH")
        return record

    def _validate_edit_test_review(self, record: Mapping[str, Any], artifact: Any) -> None:
        from automation_studio.saved_blueprint_executable_identity import verify_current_saved_blueprint_executable_identity
        if record["artifact_hash"] != _semantic_hash(artifact.to_dict()):
            raise ReviewedLearnedCapabilityAdmissionError("EDIT_TEST_REVIEW_ARTIFACT_CHANGED")
        if int(self._now_ms()) >= record["expires_at_ms"]:
            raise ReviewedLearnedCapabilityAdmissionError("EDIT_TEST_REVIEW_EXPIRED")
        verify_current_saved_blueprint_executable_identity(record["source_identity"]["blueprint_path"], record["source_identity"])
        verify_current_saved_blueprint_executable_identity(artifact.blueprint_path, record["candidate_identity"])

    def decide_edit_test_review(self, *, review_id: str, artifact: Any, approve: bool) -> dict[str, Any]:
        if approve is not True and approve is not False:
            raise ReviewedLearnedCapabilityAdmissionError("EDIT_TEST_EXPLICIT_DECISION_REQUIRED")
        with self._library._exclusive_file_lock():
            record = self.edit_test_review(review_id)
            self._validate_edit_test_review(record, artifact)
            if record["decision"] != "PENDING":
                raise ReviewedLearnedCapabilityAdmissionError("EDIT_TEST_REVIEW_ALREADY_DECIDED")
            record.update(decision="APPROVED" if approve else "REJECTED", decided_at_ms=int(self._now_ms()))
            self._write_authored_candidate(self._authored_candidate_path(review_id, prefix="edit_test."), record)
        return record

    def revalidate_edit_test_review(self, review_id: str, artifact: Any) -> dict[str, Any]:
        record = self.edit_test_review(review_id)
        self._validate_edit_test_review(record, artifact)
        if record["decision"] != "APPROVED":
            raise ReviewedLearnedCapabilityAdmissionError("EDIT_TEST_REVIEW_APPROVAL_REQUIRED")
        return record

    @staticmethod
    def _write_authored_candidate(path: Path, value: Mapping[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        name = ""
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                    prefix=".pending-review-", suffix=".tmp", delete=False) as stream:
                name = stream.name
                stream.write(_canonical_json(value))
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(name, path)
        finally:
            if name and Path(name).exists():
                Path(name).unlink()

    def authored_candidate(self, candidate_id: str) -> dict[str, Any]:
        from automation_studio.learned_behavior_library import read_bounded_metadata_file
        value = read_bounded_metadata_file(self._authored_candidate_path(candidate_id))
        if not isinstance(value, dict) or value.get("candidate_id") != candidate_id:
            raise ReviewedLearnedCapabilityAdmissionError("AUTHORED_CANDIDATE_IDENTITY_MISMATCH")
        core = {k: v for k, v in value.items() if k not in {"candidate_id", "candidate_hash", "review", "admission_result"}}
        digest = _semantic_hash(core)
        if value.get("candidate_hash") != digest or candidate_id != "authored." + digest[7:]:
            raise ReviewedLearnedCapabilityAdmissionError("AUTHORED_CANDIDATE_HASH_MISMATCH")
        return value

    @staticmethod
    def _revalidate_authored_evidence(candidate: Mapping[str, Any], owner: Any) -> dict[str, Any]:
        from automation_studio.action_effect_verification import terminal_receipt_truth
        source = Path(candidate["blueprint_path"]).resolve()
        if _file_sha256(source) != candidate["blueprint_sha256"]:
            raise ReviewedLearnedCapabilityAdmissionError("AUTHORED_CANDIDATE_SOURCE_CHANGED")
        receipt = owner.revalidate_terminal_evidence(candidate["run_ref"],
            expected_receipt=candidate["canonical_terminal_receipt"])
        verification = candidate["postcondition_verification"]
        if verification:
            owner.revalidate_postcondition_evidence(candidate["run_ref"], expected_verification=verification)
        if (Path(receipt.get("source_blueprint_path", "")).resolve() != source or
                receipt.get("source_blueprint_sha256") != candidate["blueprint_sha256"]):
            raise ReviewedLearnedCapabilityAdmissionError("AUTHORED_CANDIDATE_RUN_SOURCE_MISMATCH")
        truth = terminal_receipt_truth(receipt, postcondition_verification=verification)
        if not truth["canonical_terminal"]:
            raise ReviewedLearnedCapabilityAdmissionError("AUTHORED_CANDIDATE_CANONICAL_TERMINAL_REQUIRED")
        return {"canonical_terminal_receipt": deepcopy(receipt),
            "postcondition_verification": deepcopy(verification), "truth": truth}

    def propose_authored_candidate(self, *, blueprint_path: str, blueprint_sha256: str,
            run_ref: str, proposer: Mapping[str, Any], capability_id: str,
            semantic_contract: Mapping[str, Any], postcondition_verification: Mapping[str, Any],
            evidence_owner: Any) -> dict[str, Any]:
        """External/local AI source, with actual product receipts, no promotion.

        Even an executed dry-run may be retained as an UNVERIFIED proposal. It
        cannot enter the Library until the existing causal/cleanup and explicit
        human review gates pass. Proposer metadata is attribution, not authority.
        """
        source = Path(blueprint_path).expanduser().resolve()
        actor = _json_mapping(proposer, code="AUTHORED_CANDIDATE_PROPOSER_REQUIRED")
        _text(actor.get("kind"), code="AUTHORED_CANDIDATE_PROPOSER_KIND_REQUIRED")
        _text(actor.get("identity"), code="AUTHORED_CANDIDATE_PROPOSER_IDENTITY_REQUIRED")
        receipt = evidence_owner.revalidate_terminal_evidence(run_ref)
        core = {"schema": "authored_saved_blueprint_candidate_v0_1",
            "source_kind": "authored_saved_blueprint", "proposer": actor,
            "blueprint_path": str(source), "blueprint_sha256": blueprint_sha256,
            "run_ref": run_ref, "capability_id": capability_id,
            "semantic_contract": _json_mapping(semantic_contract, code="AUTHORED_CANDIDATE_SEMANTICS_REQUIRED"),
            "postcondition_verification": _json_mapping(postcondition_verification,
                code="AUTHORED_CANDIDATE_VERIFICATION_INVALID", allow_empty=True),
            "canonical_terminal_receipt": deepcopy(receipt)}
        evidence = self._revalidate_authored_evidence(core, evidence_owner)
        core["execution_qualification"] = deepcopy(evidence["truth"])
        digest = _semantic_hash(core)
        candidate = {**core, "candidate_hash": digest, "candidate_id": "authored." + digest[7:],
            "review": {}, "admission_result": {}}
        # Validate the same LC1 identity/semantic contract in draft qualification.
        preview = self._authored_admission(candidate, review={"review_id": "", "review_revision": 0,
            "review_decided_at_ms": int(self._now_ms())})
        manifest = _build_manifest(load_blueprint_v2(source), source, preview,
            relative_locator=source.name, created_at_ms=int(self._now_ms()), reviewed=False)
        project_learned_capability_semantics(manifest)
        build_learned_capability_dependency_closure(source)
        if len(_canonical_json(candidate).encode("utf-8")) > 1_000_000:
            raise ReviewedLearnedCapabilityAdmissionError("AUTHORED_CANDIDATE_TOO_LARGE")
        path = self._authored_candidate_path(candidate["candidate_id"])
        with self._library._exclusive_file_lock():
            self._revalidate_authored_evidence(candidate, evidence_owner)
            if path.exists():
                return self.authored_candidate(candidate["candidate_id"])
            self._write_authored_candidate(path, candidate)
        return candidate

    def propose_saved_run(self, *, run_ref: str, capability_id: str, evidence_owner: Any) -> dict[str, Any]:
        """Prepare review from the exact in-memory Canonical Run owner."""
        receipt = evidence_owner.revalidate_terminal_evidence(run_ref)
        path = Path(receipt["source_blueprint_path"])
        project = load_blueprint_v2(path)
        export = next((row for row in project.project_capability_exports
                       if row.enabled and row.capability_id == capability_id), None)
        if export is None:
            raise ReviewedLearnedCapabilityAdmissionError("AUTHORED_CANDIDATE_EXPORT_REQUIRED")
        metadata = export.metadata
        if goal := metadata.get("computer_use_review_goal"):
            settings = receipt.get("execution_settings", {})
            if settings.get("real_input") is not True or settings.get("dry_run") is not False:
                raise ReviewedLearnedCapabilityAdmissionError("AUTHORED_CANDIDATE_LIVE_VERIFICATION_REQUIRED")
            verification = receipt.get("semantic_verification", {})
            source = verification.get("source", "")
            verifier = next((node for node in project.nodes
                             if node.spec == "perception.verify_action_effect"
                             and source == f"data_outputs.{node.id}.verification_result.causal_verification"), None)
            if verifier is None or verification.get("state") != "VERIFIED":
                raise ReviewedLearnedCapabilityAdmissionError("AUTHORED_CANDIDATE_VERIFIED_EFFECT_REQUIRED")
            params = verifier.params
            operator = {"scene_path_equals": "eq", "scene_path_not_equals": "ne"}.get(params.get("effect_kind"))
            if operator is None:
                raise ReviewedLearnedCapabilityAdmissionError("AUTHORED_CANDIDATE_EFFECT_CONTRACT_MISMATCH")
            predicate = {"scene_path": params["scene_path"], "operator": operator, "expected": params.get("expected_value")}
            applicability = {"allowed_side_effect_policies": ["SEND_INPUT"]}
            preconditions = []
            if project.settings.get("execution_scope") == "WINDOW" and metadata.get("window_visual_goal"):
                applicability["composition_family"] = "verified_visual_click"
                preconditions = metadata.get("preconditions", [])
            sources = [row.value for row in project.resources if row.resource_type == "capture_source"]
            if len(sources) == 1 and project.settings.get("execution_scope") in {"DISPLAY", "DESKTOP"}:
                applicability.update(execution_scope=project.settings["execution_scope"],
                                     monitor_index=sources[0].get("monitor_index", 0))
            semantic = {
                "intent_family": "desktop_computer_use", "intent_signature": {
                    "goal": goal, "exact_goal_or_trigger": [" ".join(goal.casefold().split())],
                },
                "semantic_tags": [goal], "preconditions": preconditions,
                "applicability": applicability,
                "effect_signature": {"kind": "verified_scene_state_transition", **predicate},
                "verification": {**predicate, "require_fresh": True, "settle_seconds": 0.0},
                "side_effect_policy": "SEND_INPUT",
            }
        else:
            semantic = {key: deepcopy(metadata[key]) for key in (
                "intent_family", "intent_signature", "preconditions", "effect_signature",
                "verification", "applicability", "side_effect_policy",
            )}
            semantic.update(semantic_tags=metadata.get("semantic_tags", []), role_tags=metadata.get("role_tags", []))
        return self.propose_authored_candidate(
            blueprint_path=str(path), blueprint_sha256=receipt["source_blueprint_sha256"],
            run_ref=run_ref, capability_id=capability_id,
            proposer=metadata.get("proposer") or {"kind": "saved_blueprint", "identity": "workbench.user"},
            semantic_contract=semantic, postcondition_verification={}, evidence_owner=evidence_owner,
        )

    @staticmethod
    def _authored_admission(candidate: Mapping[str, Any], *, review: Mapping[str, Any]) -> dict[str, Any]:
        from automation_studio.action_effect_verification import terminal_receipt_truth
        truth = terminal_receipt_truth(candidate["canonical_terminal_receipt"],
            postcondition_verification=candidate["postcondition_verification"])
        return {"schema": REVIEWED_LEARNED_CAPABILITY_ADMISSION_SCHEMA,
            "contract": REVIEWED_LEARNED_CAPABILITY_ADMISSION_CONTRACT,
            "source_kind": candidate["source_kind"], "source_subject_id": candidate["candidate_id"],
            "source_subject_hash": candidate["candidate_hash"],
            "proposer": deepcopy(candidate["proposer"]),
            "source_refs": ["authored-candidate:" + candidate["candidate_hash"], "run:" + candidate["run_ref"]],
            **{k: deepcopy(candidate[k]) for k in ("capability_id", "blueprint_path", "blueprint_sha256", "run_ref", "semantic_contract")},
            **dict(review), "human_review_approved": bool(review.get("human_review_approved")),
            "verified_terminal_success": truth["execution_succeeded"],
            "semantic_effect_verified": truth["effect_state"] == "VERIFIED", "source_neutral": True,
            "source_blueprint_mutated": False, "hd12c_human_demonstration_relabelled": False,
            "source_specific_hd12c_route_reused": False, "automatic_promotion_requested": False}

    def approve_authored_candidate(self, *, candidate_id: str, expected_candidate_hash: str,
            human_review_confirmed: bool, review_ref: str, evidence_owner: Any) -> dict[str, Any]:
        if human_review_confirmed is not True:
            raise ReviewedLearnedCapabilityAdmissionError("AUTHORED_CANDIDATE_EXPLICIT_HUMAN_REVIEW_REQUIRED")
        reference = _text(review_ref, code="AUTHORED_CANDIDATE_REVIEW_REF_REQUIRED")
        candidate = self.authored_candidate(candidate_id)
        if candidate["candidate_hash"] != expected_candidate_hash:
            raise ReviewedLearnedCapabilityAdmissionError("AUTHORED_CANDIDATE_CAS_CONFLICT")
        evidence = self._revalidate_authored_evidence(candidate, evidence_owner)
        if not evidence["truth"]["verified_learning_eligible"]:
            raise ReviewedLearnedCapabilityAdmissionError("AUTHORED_CANDIDATE_VERIFIED_EFFECT_REQUIRED")
        settings = evidence["canonical_terminal_receipt"].get("execution_settings", {})
        if settings.get("self_check") is not False or not (
                (settings.get("real_input") is True and settings.get("dry_run") is False)
                or settings.get("real_perception") is True
                or settings.get("approved_target_preparation") is True):
            raise ReviewedLearnedCapabilityAdmissionError("AUTHORED_CANDIDATE_LIVE_VERIFICATION_REQUIRED")
        from automation_studio.action_effect_verification import causal_verdict_matches
        from automation_studio.scene_state_postcondition_verification import normalize_scene_state_postcondition_contract
        verification = evidence["postcondition_verification"]
        proof = (verification.get("causal_verification") or
            evidence["canonical_terminal_receipt"].get("semantic_verification", {}).get("causal_verification", {}))
        contract = normalize_scene_state_postcondition_contract(candidate["semantic_contract"]["verification"])
        if evidence["canonical_terminal_receipt"].get("semantic_verification", {}).get("source", "").endswith(
                ".semantic_action_result.causal_verification"):
            # The existing SemanticAction producer hashes its typed VerificationSpec,
            # while Review accepts the SC3 predicate vocabulary. Bind the exact same
            # predicate to that producer's schema; never drop temporal requirements.
            if contract.get("settle_seconds", 0) != 0 or contract.get("verification_policy"):
                raise ReviewedLearnedCapabilityAdmissionError("AUTHORED_CANDIDATE_EFFECT_CONTRACT_MISMATCH")
            from dataclasses import asdict
            from automation_studio.semantic_action_executor import VerificationSpec
            contract = asdict(VerificationSpec.from_value({"path": contract["scene_path"],
                "operator": contract["operator"], "expected": contract["expected"],
                "required_fresh": contract["require_fresh"], "scope": contract.get("scope", "scene")}))
        if not causal_verdict_matches(proof, run_id=candidate["run_ref"],
                action_id=str(proof.get("action_id", "")), effect_contract=contract):
            raise ReviewedLearnedCapabilityAdmissionError("AUTHORED_CANDIDATE_EFFECT_CONTRACT_MISMATCH")
        if "recognition_dependency_closure_sha256" in settings:
            from automation_studio.learned_capability_dependency_closure import dependency_closure_sha256

            closure = build_learned_capability_dependency_closure(candidate["blueprint_path"])
            if settings["recognition_dependency_closure_sha256"] != dependency_closure_sha256(closure):
                raise ReviewedLearnedCapabilityAdmissionError("AUTHORED_CANDIDATE_RECOGNITION_DEPENDENCIES_CHANGED")
        review = {"review_id": reference, "review_revision": 1,
            "review_decided_at_ms": int(self._now_ms()), "human_review_approved": True}
        with self._library._exclusive_file_lock():
            current = self.authored_candidate(candidate_id)
            if current["review"]:
                if current["review"].get("review_id") != reference:
                    raise ReviewedLearnedCapabilityAdmissionError("AUTHORED_CANDIDATE_REVIEW_CONFLICT")
                review = current["review"]
            else:
                current["review"] = review
                self._write_authored_candidate(self._authored_candidate_path(candidate_id), current)
        service = self
        class ExactReview:
            def revalidate_reviewed_admission(self, admission):
                current = service.authored_candidate(candidate_id)
                expected = normalize_reviewed_learned_capability_admission(
                    service._authored_admission(current, review=current["review"]))
                if any(admission.get(key) != value for key, value in expected.items()):
                    raise ReviewedLearnedCapabilityAdmissionError("AUTHORED_CANDIDATE_EXACT_REVIEW_REQUIRED")
                evidence = service._revalidate_authored_evidence(current, evidence_owner)
                if admission.get("terminal_learning_evidence", evidence) != evidence:
                    raise ReviewedLearnedCapabilityAdmissionError("AUTHORED_CANDIDATE_EXACT_EVIDENCE_REQUIRED")
                return evidence
        return self.admit(self._authored_admission(candidate, review=review), review_owner=ExactReview())

    def status(self) -> dict[str, Any]:
        try:
            loaded = self._library.load()
            available = bool(loaded.ok)
            reason = "" if loaded.ok else str(loaded.error_code or "REVIEWED_CAPABILITY_LIBRARY_UNAVAILABLE")
            revision = int((loaded.state or {}).get("revision", 0) or 0) if loaded.ok else 0
        except Exception as exc:
            available = False
            reason = f"REVIEWED_CAPABILITY_LIBRARY_UNAVAILABLE:{type(exc).__name__}"
            revision = 0
        return {
            "schema": REVIEWED_LEARNED_CAPABILITY_RESULT_SCHEMA,
            "contract": REVIEWED_LEARNED_CAPABILITY_ADMISSION_CONTRACT,
            "available": available,
            "reason": reason,
            "library_revision": revision,
            "source_neutral_reviewed_admission": True,
            "exact_source_blueprint_bytes_preserved": True,
            "lc1_manifest_materialization": True,
            "generic_library_manifest_membership": True,
            "planning_safe_semantic_preflight_required": True,
            "planning_ineligible_reviewed_manifest_rejected_before_library_mutation": True,
            "local_relative_dependency_closure_preflight": True,
            "isolated_capability_bundle_materialization": True,
            "source_blueprint_rewrite_for_portability": False,
            "hd12c_human_demonstration_relabel_authority": False,
            "source_specific_hd12c_route_reuse_authority": False,
            "source_blueprint_mutation_authority": False,
            "registry_direct_mutation_authority": False,
            "semantic_index_direct_mutation_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "input_authority": False,
            "shell_authority": False,
            "mcp_plugin_execution_authority": False,
            "automatic_promotion_authority": False,
        }

    def require_enabled_membership(
        self, *, capability_id: str, revision: str, content_hash: str,
    ) -> None:
        loaded = self._library.load()
        if not loaded.ok:
            raise ReviewedLearnedCapabilityAdmissionError(loaded.error_code or "REVIEWED_CAPABILITY_LIBRARY_UNAVAILABLE")
        entry = next((item for item in (loaded.state or {}).get("entries", []) if (
            item.get("capability_id") == capability_id
            and item.get("learned_capability_revision") == revision
        )), None)
        if entry is None or entry.get("learned_capability_content_hash") != content_hash:
            raise ReviewedLearnedCapabilityAdmissionError("REVIEWED_CAPABILITY_MEMBERSHIP_CHANGED")
        if not bool(entry.get("enabled", True)):
            raise ReviewedLearnedCapabilityAdmissionError("REVIEWED_CAPABILITY_MEMBERSHIP_REVOKED")

    def admit(self, value: Any, *, review_owner: Any = None) -> dict[str, Any]:
        admission = normalize_reviewed_learned_capability_admission(value)
        source = Path(str(admission["blueprint_path"])).expanduser().resolve(strict=False)
        if not source.is_file():
            raise ReviewedLearnedCapabilityAdmissionError("REVIEWED_CAPABILITY_SOURCE_BLUEPRINT_MISSING")
        actual_sha = _file_sha256(source)
        if actual_sha != str(admission["blueprint_sha256"]):
            raise ReviewedLearnedCapabilityAdmissionError("REVIEWED_CAPABILITY_SOURCE_BLUEPRINT_HASH_MISMATCH")
        try:
            project = load_blueprint_v2(source)
        except Exception as exc:
            raise ReviewedLearnedCapabilityAdmissionError(
                f"REVIEWED_CAPABILITY_SOURCE_BLUEPRINT_INVALID:{type(exc).__name__}"
            ) from exc

        # Build once before the destination is known; relative locator is excluded
        # from LC1 semantic content identity, so the learned revision is stable.
        provisional = _build_manifest(
            project,
            source,
            admission,
            relative_locator=source.name,
            created_at_ms=int(admission["review_decided_at_ms"]),
        )
        try:
            semantic_projection = project_learned_capability_semantics(provisional)
        except LearnedCapabilitySemanticContractError as exc:
            raise ReviewedLearnedCapabilityAdmissionError(
                f"REVIEWED_CAPABILITY_SEMANTIC_CONTRACT_INVALID:{exc}"
            ) from exc
        target_context_required = semantic_projection.ineligibility_reasons == ("bound_target_context_required",)
        if semantic_projection.planning_eligible is not True and not target_context_required:
            reasons = ";".join(semantic_projection.ineligibility_reasons) or "unknown"
            raise ReviewedLearnedCapabilityAdmissionError(
                "REVIEWED_CAPABILITY_SEMANTIC_CONTRACT_NOT_PLANNING_ELIGIBLE:" + reasons
            )
        revalidate = getattr(review_owner, "revalidate_reviewed_admission", None)
        if not callable(revalidate):
            raise ReviewedLearnedCapabilityAdmissionError("REVIEWED_CAPABILITY_REVIEW_OWNER_REQUIRED")
        terminal_learning_evidence = revalidate(admission)
        from automation_studio.action_effect_verification import terminal_receipt_truth
        if not isinstance(terminal_learning_evidence, Mapping) or not terminal_receipt_truth(
            terminal_learning_evidence.get("canonical_terminal_receipt") or {},
            postcondition_verification=terminal_learning_evidence.get("postcondition_verification"))["verified_learning_eligible"]:
            raise ReviewedLearnedCapabilityAdmissionError("REVIEWED_CAPABILITY_FORMAL_TERMINAL_EVIDENCE_REQUIRED")
        if target_context_required:
            from automation_studio.scene_state_postcondition_verification import normalize_scene_state_postcondition_contract
            from automation_studio.target_bound_semantics import rebind_temporal_target
            evidence = terminal_learning_evidence.get("postcondition_verification", {})
            identity = evidence.get("observation_identity", {})
            before = identity.get("bound_target_before", {})
            try:
                if (evidence.get("verification_contract") != normalize_scene_state_postcondition_contract(provisional.verification)
                        or provisional.effect_signature.get("scope") != "bound_target"
                        or provisional.verification.get("scope") != "bound_target"
                        or before.get("entity_role") != provisional.applicability.get("action_affordance", {}).get("target_role")
                        or rebind_temporal_target(evidence.get("scene_state", {}), before) != identity.get("bound_target_after")):
                    raise ValueError("instance proof mismatch")
            except (ValueError, TypeError, AttributeError) as exc:
                raise ReviewedLearnedCapabilityAdmissionError("REVIEWED_CAPABILITY_INSTANCE_EVIDENCE_REQUIRED") from exc
        admission["terminal_learning_evidence"] = deepcopy(dict(terminal_learning_evidence))
        provisional = _build_manifest(project, source, admission, relative_locator=source.name,
            created_at_ms=int(admission["review_decided_at_ms"]))
        semantic_projection = project_learned_capability_semantics(provisional)
        try:
            dependency_closure = build_learned_capability_dependency_closure(source)
        except LearnedCapabilityDependencyClosureError as exc:
            raise ReviewedLearnedCapabilityAdmissionError(
                f"REVIEWED_CAPABILITY_DEPENDENCY_CLOSURE_INVALID:{exc.code}"
            ) from exc
        if admission["source_kind"] == "authored_saved_blueprint" and any(
            export.enabled and export.capability_id == admission["capability_id"]
            and export.metadata.get("computer_use_review_goal") for export in project.project_capability_exports
        ):
            from automation_studio.learned_capability_dependency_closure import dependency_closure_sha256

            settings = terminal_learning_evidence["canonical_terminal_receipt"].get("execution_settings", {})
            if settings.get("recognition_dependency_closure_sha256") != dependency_closure_sha256(dependency_closure):
                raise ReviewedLearnedCapabilityAdmissionError("AUTHORED_CANDIDATE_RECOGNITION_DEPENDENCIES_CHANGED")

        destination = self._library.destination_for_capability_revision(
            provisional.capability_id,
            provisional.revision,
        )
        # Preserve idempotence for already-admitted pre-IC5/self-contained assets.
        # New assets use an isolated bundle directory; an existing exact revision
        # keeps its durable locator instead of being silently moved.
        loaded_library = self._library.load()
        existing_entry: dict[str, Any] | None = None
        if loaded_library.ok:
            existing_entry = next(
                (
                    dict(item)
                    for item in list((loaded_library.state or {}).get("entries", []) or [])
                    if str(item.get("capability_id") or "").strip() == provisional.capability_id
                    and str(item.get("learned_capability_revision") or "").strip() == provisional.revision
                ),
                None,
            )
            if existing_entry is not None:
                if not bool(existing_entry.get("enabled", True)):
                    raise ReviewedLearnedCapabilityAdmissionError("REVIEWED_CAPABILITY_MEMBERSHIP_REVOKED")
                existing_relative = str(existing_entry.get("relative_path") or "").strip()
                if existing_relative:
                    destination = (self._library.root / existing_relative).resolve(strict=False)
        manifest = _build_manifest(
            project,
            source,
            admission,
            relative_locator=destination.name,
            created_at_ms=int(provisional.provenance.get("created_at_ms", admission["review_decided_at_ms"]) or 0),
        )
        if manifest.content_hash != provisional.content_hash or manifest.revision != provisional.revision:
            raise ReviewedLearnedCapabilityAdmissionError("REVIEWED_CAPABILITY_LOCATOR_CHANGED_SEMANTIC_IDENTITY")

        if dependency_closure.get("dependency_count", 0) and destination.parent == self._library.assets_dir:
            raise ReviewedLearnedCapabilityAdmissionError(
                "REVIEWED_CAPABILITY_EXISTING_FLAT_ASSET_NOT_PORTABLE_WITH_DEPENDENCIES"
            )
        try:
            dependency_materialization = materialize_dependency_closure(
                source, destination, dependency_closure
            )
        except LearnedCapabilityDependencyClosureError as exc:
            raise ReviewedLearnedCapabilityAdmissionError(
                f"REVIEWED_CAPABILITY_DEPENDENCY_MATERIALIZATION_FAILED:{exc.code}"
            ) from exc

        blueprint_created = _write_exact_copy(source, destination, actual_sha)
        manifest_path = manifest_path_for_blueprint(destination)
        manifest_created = False
        if manifest_path.exists():
            existing = load_learned_capability_manifest(manifest_path)
            if existing.to_dict() != manifest.to_dict():
                raise ReviewedLearnedCapabilityAdmissionError("REVIEWED_CAPABILITY_LIBRARY_MANIFEST_CONFLICT")
        else:
            save_learned_capability_manifest(manifest, manifest_path)
            manifest_created = True
        validate_manifest_blueprint_integrity(manifest, destination, load_project=True)
        preserve_legacy_closureless_membership = bool(
            existing_entry is not None
            and not str(existing_entry.get("dependency_closure_relative_path") or "").strip()
            and not str(existing_entry.get("dependency_closure_sha256") or "").strip()
            and int(dependency_closure.get("dependency_count", 0) or 0) == 0
        )
        closure_path: Path | None = None
        closure_sha = ""
        if not preserve_legacy_closureless_membership:
            closure_path = dependency_closure_path_for_blueprint(destination)
            try:
                write_dependency_closure_manifest(dependency_closure, closure_path)
                verify_materialized_dependency_closure(destination, dependency_closure)
            except LearnedCapabilityDependencyClosureError as exc:
                raise ReviewedLearnedCapabilityAdmissionError(
                    f"REVIEWED_CAPABILITY_DEPENDENCY_CLOSURE_COMMIT_FAILED:{exc.code}"
                ) from exc
            closure_sha = _file_sha256(closure_path)
        manifest_sha = _file_sha256(manifest_path)

        membership_payload = {
            "source_subject_id": admission["source_subject_id"],
            "source_subject_hash": admission["source_subject_hash"],
            "review_id": admission["review_id"],
            "review_revision": admission["review_revision"],
            "capability_id": manifest.capability_id,
            "learned_capability_revision": manifest.revision,
        }
        membership_revision_id = "reviewed.capability.membership." + _semantic_hash(membership_payload)[7:39]
        evidence_ids = tuple(
            dict.fromkeys(
                [*list(admission["source_refs"]), str(admission["review_id"]), str(admission["run_ref"])]
            )
        )
        revalidate(admission)
        registration = self._library.register_manifest_assets(
            [
                LearnedBehaviorLibraryManifestAsset(
                    membership_revision_id=membership_revision_id,
                    capability_id=manifest.capability_id,
                    learned_capability_revision=manifest.revision,
                    learned_capability_content_hash=manifest.content_hash,
                    asset_path=str(destination),
                    manifest_path=str(manifest_path),
                    blueprint_sha256=actual_sha,
                    manifest_sha256=manifest_sha,
                    source_kind=str(admission["source_kind"]),
                    source_reference=str(admission["source_subject_id"]),
                    evidence_ids=evidence_ids,
                    membership_policy_id=REVIEWED_LEARNED_CAPABILITY_MEMBERSHIP_POLICY_ID,
                    dependency_closure_path=str(closure_path) if closure_path is not None else "",
                    dependency_closure_sha256=closure_sha,
                )
            ]
        )
        if not registration.ok:
            raise ReviewedLearnedCapabilityAdmissionError(
                "REVIEWED_CAPABILITY_LIBRARY_REGISTRATION_FAILED:" + str(registration.error_code or "UNKNOWN")
            )
        changed = bool(registration.changed)
        return {
            "schema": REVIEWED_LEARNED_CAPABILITY_RESULT_SCHEMA,
            "contract": REVIEWED_LEARNED_CAPABILITY_ADMISSION_CONTRACT,
            "ok": True,
            "changed": changed,
            "idempotent": not changed,
            "capability_id": manifest.capability_id,
            "learned_capability_revision": manifest.revision,
            "learned_capability_content_hash": manifest.content_hash,
            "membership_revision_id": membership_revision_id,
            "library_revision": int(registration.revision),
            "library_blueprint_path": str(destination),
            "library_blueprint_sha256": actual_sha,
            "library_manifest_path": str(manifest_path),
            "library_manifest_sha256": manifest_sha,
            "dependency_closure_path": str(closure_path) if closure_path is not None else "",
            "dependency_closure_sha256": closure_sha,
            "dependency_count": int(dependency_closure.get("dependency_count", 0) or 0),
            "dependency_files_created": int(dependency_materialization.get("dependency_files_created", 0) or 0),
            "dependency_files_reused": int(dependency_materialization.get("dependency_files_reused", 0) or 0),
            "dependency_portability_verified": True,
            "blueprint_copy_created": blueprint_created,
            "manifest_created": manifest_created,
            "learned_capability_admitted": True,
            "semantic_projection_planning_eligible": semantic_projection.planning_eligible,
            "semantic_projection_hash": semantic_projection.semantic_projection_hash,
            "learned_capability_library_mutated": changed,
            "source_blueprint_mutated": False,
            "exact_source_blueprint_bytes_preserved": True,
            "hd12c_human_demonstration_relabelled": False,
            "source_specific_hd12c_route_reused": False,
            "registry_direct_mutation_performed": False,
            "semantic_index_direct_mutation_performed": False,
            "runtime_plan_constructed": False,
            "runner_invoked": False,
            "input_authority": False,
            "shell_authority": False,
            "mcp_plugin_execution_authority": False,
            "automatic_promotion_performed": False,
        }


__all__ = [
    "REVIEWED_LEARNED_CAPABILITY_ADMISSION_SCHEMA",
    "REVIEWED_LEARNED_CAPABILITY_ADMISSION_CONTRACT",
    "REVIEWED_LEARNED_CAPABILITY_RESULT_SCHEMA",
    "REVIEWED_LEARNED_CAPABILITY_MEMBERSHIP_POLICY_ID",
    "ReviewedLearnedCapabilityAdmissionError",
    "normalize_reviewed_learned_capability_admission",
    "ReviewedLearnedCapabilityAdmissionService",
]
