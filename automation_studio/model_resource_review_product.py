from __future__ import annotations

"""TW3 explicit human ModelResource review product seam.

This module owns only the durable review transition of one saved ModelResource
metadata record from ``draft`` to either ``approved`` or ``rejected``.  It does
not bind ObserverProfiles, load a model for runtime inference, mutate a runtime
registry, compile RuntimePlans, invoke the product Runner, Capture, or Input.

The review is exact-identity/CAS guarded by the saved ModelResource id,
resource revision, artifact sha256 and Blueprint file sha256.  A separate
atomic review packet preserves human provenance; the saved Blueprint metadata
remains the existing authority consumed by ModelResourceRegistry.
"""

from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import time
from typing import Any, Mapping
import uuid

from automation_studio.blueprint_v2.serializer import load_blueprint_v2
from automation_studio.model_resource_registry import (
    MODEL_RESOURCE_TYPE,
    ModelResourceMetadata,
    ModelResourceRegistry,
)

MODEL_RESOURCE_REVIEW_SCHEMA = "model_resource_human_review_v0_1"
MODEL_RESOURCE_REVIEW_CONTRACT = (
    "explicit_human_exact_identity_model_resource_review_draft_to_approved_or_rejected_"
    "saved_blueprint_metadata_plus_durable_review_packet_no_observer_binding_no_runtime_model_replace_"
    "no_registry_promotion_no_runtimeplan_no_product_runner_no_capture_no_input_v0_1"
)
MODEL_RESOURCE_REVIEW_FILENAME = "model_resource_review.json"


class ModelResourceReviewError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        self.code = str(code)
        self.detail = str(detail)
        super().__init__(self.code if not self.detail else f"{self.code}: {self.detail}")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _atomic_write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
    try:
        with temporary.open("w", encoding="utf-8", newline="\n") as handle:
            json.dump(dict(payload), handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass


def _atomic_write_project(path: Path, project: Any) -> None:
    _atomic_write_json(path, project.to_dict())


def _read_json_object(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ModelResourceReviewError("MODEL_REVIEW_JSON_INVALID", f"{path}: {exc}") from exc
    if not isinstance(payload, Mapping):
        raise ModelResourceReviewError("MODEL_REVIEW_JSON_INVALID", f"{path}: expected object")
    return deepcopy(dict(payload))


def _single_model_resource(project: Any, model_resource_id: str = "") -> tuple[Any, ModelResourceMetadata]:
    candidates = [item for item in project.resources if item.resource_type == MODEL_RESOURCE_TYPE]
    if model_resource_id:
        candidates = [
            item
            for item in candidates
            if str(item.value.get("model_resource_id", "") or "") == str(model_resource_id)
        ]
    if len(candidates) != 1:
        raise ModelResourceReviewError(
            "MODEL_REVIEW_EXACT_RESOURCE_REQUIRED",
            f"matched_model_resources={len(candidates)}; requested={model_resource_id!r}",
        )
    resource = candidates[0]
    metadata = ModelResourceMetadata.from_blueprint_resource(resource)
    return resource, metadata


def _artifact_context(blueprint_path: Path, metadata: ModelResourceMetadata) -> dict[str, Any]:
    descriptor = metadata.artifact_descriptor
    if not isinstance(descriptor, Mapping):
        raise ModelResourceReviewError("MODEL_REVIEW_ARTIFACT_DESCRIPTOR_REQUIRED")
    descriptor = deepcopy(dict(descriptor))
    raw_path = str(descriptor.get("path", "") or "").strip()
    expected_sha = str(descriptor.get("sha256", "") or "").strip().lower()
    if not raw_path or len(expected_sha) != 64:
        raise ModelResourceReviewError(
            "MODEL_REVIEW_ARTIFACT_IDENTITY_INVALID",
            f"path={raw_path!r}; sha256={expected_sha!r}",
        )
    artifact_path = Path(raw_path).expanduser()
    if not artifact_path.is_absolute():
        artifact_path = blueprint_path.parent / artifact_path
    artifact_path = artifact_path.resolve(strict=False)
    if not artifact_path.is_file():
        raise ModelResourceReviewError("MODEL_REVIEW_ARTIFACT_NOT_FOUND", str(artifact_path))
    actual_sha = _sha256_file(artifact_path)
    if actual_sha.lower() != expected_sha:
        raise ModelResourceReviewError(
            "MODEL_REVIEW_ARTIFACT_HASH_MISMATCH",
            f"expected={expected_sha}; actual={actual_sha}; path={artifact_path}",
        )
    return {
        "artifact_path": str(artifact_path),
        "artifact_sha256": actual_sha,
        "artifact_descriptor": descriptor,
    }


def _training_job_projection(blueprint_path: Path, metadata: ModelResourceMetadata) -> dict[str, Any]:
    descriptor = metadata.artifact_descriptor if isinstance(metadata.artifact_descriptor, Mapping) else {}
    training_job_id = str(descriptor.get("training_job_id", "") or "")
    candidate = blueprint_path.parent.parent / "training_job.json"
    if not candidate.is_file():
        return {
            "training_job_record": "",
            "training_job_id": training_job_id,
            "metrics": {},
            "spec": {},
            "class_names": [],
            "snapshot_id": str(descriptor.get("dataset_snapshot_id", "") or ""),
            "snapshot_hash": str(descriptor.get("dataset_snapshot_hash", "") or ""),
        }
    record = _read_json_object(candidate)
    record_job_id = str(record.get("job_id", "") or "")
    if training_job_id and record_job_id and training_job_id != record_job_id:
        raise ModelResourceReviewError(
            "MODEL_REVIEW_TRAINING_JOB_IDENTITY_MISMATCH",
            f"artifact={training_job_id!r}; record={record_job_id!r}",
        )
    metrics = record.get("metrics", {})
    spec = record.get("spec", {})
    return {
        "training_job_record": str(candidate.resolve(strict=False)),
        "training_job_id": record_job_id or training_job_id,
        "training_status": str(record.get("status", "") or ""),
        "metrics": deepcopy(dict(metrics)) if isinstance(metrics, Mapping) else {},
        "spec": deepcopy(dict(spec)) if isinstance(spec, Mapping) else {},
        "class_names": list(record.get("class_names", []) or []),
        "snapshot_id": str(record.get("snapshot_id", descriptor.get("dataset_snapshot_id", "")) or ""),
        "snapshot_hash": str(record.get("snapshot_hash", descriptor.get("dataset_snapshot_hash", "")) or ""),
    }


def inspect_model_resource_review_context(
    blueprint_path: str | Path,
    *,
    model_resource_id: str = "",
) -> dict[str, Any]:
    source = Path(blueprint_path).expanduser().resolve(strict=False)
    if not source.is_file():
        raise ModelResourceReviewError("MODEL_REVIEW_BLUEPRINT_NOT_FOUND", str(source))
    project = load_blueprint_v2(source)
    resource, metadata = _single_model_resource(project, model_resource_id)
    artifact = _artifact_context(source, metadata)
    training = _training_job_projection(source, metadata)
    review_path = source.parent / MODEL_RESOURCE_REVIEW_FILENAME
    review: dict[str, Any] = {}
    if review_path.is_file():
        review = _read_json_object(review_path)
    return {
        "schema": "model_resource_human_review_context_v0_1",
        "contract": MODEL_RESOURCE_REVIEW_CONTRACT,
        "blueprint_path": str(source),
        "blueprint_sha256": _sha256_file(source),
        "resource_id": str(resource.id),
        "model_resource_id": metadata.model_resource_id,
        "model_role": metadata.model_role,
        "scope": deepcopy(metadata.scope),
        "resource_revision": metadata.resource_revision,
        "compatible_observer_types": list(metadata.compatible_observer_types),
        "approval_status": metadata.approval_status,
        "approval_source": metadata.approval_source,
        **artifact,
        **training,
        "review_path": str(review_path.resolve(strict=False)),
        "review": review,
    }


def _review_id(*, model_resource_id: str, revision: str, artifact_sha256: str, decision: str) -> str:
    basis = json.dumps(
        {
            "model_resource_id": model_resource_id,
            "resource_revision": revision,
            "artifact_sha256": artifact_sha256,
            "decision": decision,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return "model_review." + hashlib.sha256(basis).hexdigest()[:32]


def _validate_expected(context: Mapping[str, Any], *, expected: Mapping[str, str]) -> None:
    checks = {
        "model_resource_id": str(context.get("model_resource_id", "") or ""),
        "resource_revision": str(context.get("resource_revision", "") or ""),
        "artifact_sha256": str(context.get("artifact_sha256", "") or ""),
        "blueprint_sha256": str(context.get("blueprint_sha256", "") or ""),
    }
    for key, actual in checks.items():
        wanted = str(expected.get(key, "") or "")
        if wanted and wanted != actual:
            raise ModelResourceReviewError(
                "MODEL_REVIEW_STALE_IDENTITY",
                f"{key}: expected={wanted!r}; actual={actual!r}",
            )


def submit_model_resource_review(
    blueprint_path: str | Path,
    *,
    decision: str,
    expected_model_resource_id: str,
    expected_resource_revision: str,
    expected_artifact_sha256: str,
    expected_blueprint_sha256: str,
    reason: str = "",
) -> dict[str, Any]:
    normalized = str(decision or "").strip().lower()
    if normalized not in {"approved", "rejected"}:
        raise ModelResourceReviewError("MODEL_REVIEW_DECISION_INVALID", normalized)

    source = Path(blueprint_path).expanduser().resolve(strict=False)
    context = inspect_model_resource_review_context(source, model_resource_id=expected_model_resource_id)
    expected = {
        "model_resource_id": expected_model_resource_id,
        "resource_revision": expected_resource_revision,
        "artifact_sha256": expected_artifact_sha256,
        "blueprint_sha256": expected_blueprint_sha256,
    }
    _validate_expected(context, expected=expected)

    review_path = Path(str(context["review_path"]))
    existing = context.get("review", {})
    if isinstance(existing, Mapping) and existing:
        old_decision = str(existing.get("decision", "") or "")
        old_model_id = str(existing.get("model_resource_id", "") or "")
        old_revision = str(existing.get("resource_revision", "") or "")
        old_artifact = str(existing.get("artifact_sha256", "") or "")
        if (old_model_id, old_revision, old_artifact) != (
            str(context["model_resource_id"]),
            str(context["resource_revision"]),
            str(context["artifact_sha256"]),
        ):
            raise ModelResourceReviewError("MODEL_REVIEW_EXISTING_PACKET_IDENTITY_MISMATCH")
        if old_decision and old_decision != normalized:
            raise ModelResourceReviewError(
                "MODEL_REVIEW_DECISION_CONFLICT",
                f"existing={old_decision!r}; requested={normalized!r}",
            )

    current_status = str(context.get("approval_status", "") or "")
    if current_status in {"approved", "rejected"}:
        if current_status != normalized:
            raise ModelResourceReviewError(
                "MODEL_REVIEW_DECISION_CONFLICT",
                f"current={current_status!r}; requested={normalized!r}",
            )
        if not existing:
            raise ModelResourceReviewError(
                "MODEL_REVIEW_TERMINAL_METADATA_WITHOUT_REVIEW_PACKET",
                str(source),
            )
        committed = deepcopy(dict(existing))
        if str(committed.get("state", "") or "") != "committed":
            committed.update(
                {
                    "state": "committed",
                    "blueprint_sha256_after": str(context["blueprint_sha256"]),
                    "committed_at_unix": time.time(),
                }
            )
            _atomic_write_json(review_path, committed)
        return committed
    if current_status != "draft":
        raise ModelResourceReviewError("MODEL_REVIEW_STATUS_NOT_REVIEWABLE", current_status)

    review_id = _review_id(
        model_resource_id=str(context["model_resource_id"]),
        revision=str(context["resource_revision"]),
        artifact_sha256=str(context["artifact_sha256"]),
        decision=normalized,
    )
    prepared_packet = {
        "schema": MODEL_RESOURCE_REVIEW_SCHEMA,
        "contract": MODEL_RESOURCE_REVIEW_CONTRACT,
        "review_id": review_id,
        "state": "prepared",
        "decision": normalized,
        "reviewer_kind": "human",
        "reason": str(reason or "").strip(),
        "prepared_at_unix": time.time(),
        "model_resource_blueprint": str(source),
        "blueprint_sha256_before": str(context["blueprint_sha256"]),
        "model_resource_id": str(context["model_resource_id"]),
        "resource_revision": str(context["resource_revision"]),
        "artifact_path": str(context["artifact_path"]),
        "artifact_sha256": str(context["artifact_sha256"]),
        "training_job_id": str(context.get("training_job_id", "") or ""),
        "snapshot_id": str(context.get("snapshot_id", "") or ""),
        "snapshot_hash": str(context.get("snapshot_hash", "") or ""),
        "metrics": deepcopy(dict(context.get("metrics", {}))) if isinstance(context.get("metrics", {}), Mapping) else {},
        "spec": deepcopy(dict(context.get("spec", {}))) if isinstance(context.get("spec", {}), Mapping) else {},
        "class_names": list(context.get("class_names", []) or []),
    }
    _atomic_write_json(review_path, prepared_packet)

    project = load_blueprint_v2(source)
    resource, metadata = _single_model_resource(project, str(context["model_resource_id"]))
    if metadata.resource_revision != str(context["resource_revision"]):
        raise ModelResourceReviewError("MODEL_REVIEW_STALE_IDENTITY", "resource_revision changed before commit")
    descriptor = metadata.artifact_descriptor if isinstance(metadata.artifact_descriptor, Mapping) else {}
    if str(descriptor.get("sha256", "") or "").lower() != str(context["artifact_sha256"]).lower():
        raise ModelResourceReviewError("MODEL_REVIEW_STALE_IDENTITY", "artifact sha changed before commit")
    resource.value["approval_status"] = normalized
    resource.value["approval_source"] = "manual" if normalized == "approved" else ""
    _atomic_write_project(source, project)

    # Existing metadata registry is the consumer-side contract.  Re-parse after
    # the atomic commit so a malformed approval transition cannot be reported as
    # committed review evidence.
    verified_project = load_blueprint_v2(source)
    verified_registry = ModelResourceRegistry.from_project(verified_project)
    verified = verified_registry.resolve(str(context["model_resource_id"]))
    if verified.approval_status != normalized:
        raise ModelResourceReviewError("MODEL_REVIEW_POST_COMMIT_STATUS_MISMATCH")
    if normalized == "approved" and verified.approval_source != "manual":
        raise ModelResourceReviewError("MODEL_REVIEW_POST_COMMIT_SOURCE_MISMATCH")

    committed = deepcopy(prepared_packet)
    committed.update(
        {
            "state": "committed",
            "blueprint_sha256_after": _sha256_file(source),
            "committed_at_unix": time.time(),
        }
    )
    _atomic_write_json(review_path, committed)
    return committed


def model_resource_review_authority_facts() -> dict[str, bool]:
    return {
        "explicit_human_review_authority": True,
        "saved_model_metadata_approval_authority": True,
        "artifact_identity_verification": True,
        "exact_revision_and_hash_cas": True,
        "durable_review_packet": True,
        "observer_profile_binding_authority": False,
        "runtime_model_replacement_authority": False,
        "registry_promotion_authority": False,
        "runtime_plan_authority": False,
        "product_runner_authority": False,
        "capture_session_authority": False,
        "input_authority": False,
        "automatic_model_promotion": False,
    }


__all__ = [
    "MODEL_RESOURCE_REVIEW_SCHEMA",
    "MODEL_RESOURCE_REVIEW_CONTRACT",
    "MODEL_RESOURCE_REVIEW_FILENAME",
    "ModelResourceReviewError",
    "inspect_model_resource_review_context",
    "submit_model_resource_review",
    "model_resource_review_authority_facts",
]
