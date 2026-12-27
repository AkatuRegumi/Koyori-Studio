from __future__ import annotations

"""HD11A explicit Library membership ingestion for approved HD10E LC1 manifests.

HD11A is the first post-admission product-storage step.  It consumes committed
HD10E projections and may copy *exact already-verified bytes* into the existing
LearnedBehaviorLibrary root, then records explicit membership through that same
Library repository.  It does not synchronize or mutate LearnedCapabilityRegistry,
does not author a Blueprint, and has no RuntimePlan/Runner/Capture/input/model
authority.
"""

from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile
from typing import Any, Mapping, Sequence

from automation_studio.human_demonstration_capability_candidate_admission_materialization import (
    HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_MATERIALIZATION_PROJECTION_SCHEMA,
    validate_human_demonstration_capability_candidate_admission_materialization,
)
from automation_studio.learned_capability_dependency_closure import (
    LearnedCapabilityDependencyClosureError,
    build_learned_capability_dependency_closure,
    dependency_closure_path_for_blueprint,
    materialize_dependency_closure,
    verify_materialized_dependency_closure,
    write_dependency_closure_manifest,
)
from automation_studio.learned_behavior_library import (
    LearnedBehaviorLibraryError,
    LearnedBehaviorLibraryManifestAsset,
    LearnedBehaviorLibraryRepository,
)
from automation_studio.learned_capability_manifest import (
    LearnedCapabilityManifest,
    load_learned_capability_manifest,
    manifest_path_for_blueprint,
    validate_manifest_blueprint_integrity,
)


HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_LIBRARY_INGESTION_SCHEMA = (
    "human_demonstration_learned_capability_library_ingestion_projection_v0_1"
)
HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_LIBRARY_INGESTION_RECORD_SCHEMA = (
    "human_demonstration_learned_capability_library_ingestion_record_v0_1"
)
HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_LIBRARY_INGESTION_RESIDUAL_SCHEMA = (
    "human_demonstration_learned_capability_library_ingestion_residual_v0_1"
)
HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_LIBRARY_INGESTION_CONTRACT = (
    "committed_hd10e_approved_lc1_manifest_exact_blueprint_and_manifest_byte_staging_existing_"
    "learned_behavior_library_explicit_membership_no_registry_sync_no_blueprint_authoring_no_"
    "runtime_input_model_authority_v0_1"
)
MAX_SOURCES = 64
MAX_RECORDS = 512
MAX_RESIDUALS = 2048


class HumanDemonstrationLearnedCapabilityLibraryIngestionError(ValueError):
    pass


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _sha_payload(value: Any) -> str:
    return "sha256:" + sha256(_canonical(value).encode("utf-8")).hexdigest()


def _file_sha(path: Path) -> str:
    return "sha256:" + sha256(path.read_bytes()).hexdigest()


def _stable_text(value: Any, *, code: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise HumanDemonstrationLearnedCapabilityLibraryIngestionError(code)
    return text


def _membership_revision_id(source_hash: str, record_id: str, manifest: LearnedCapabilityManifest) -> str:
    digest = _sha_payload(
        {
            "source_hd10e_projection_hash": source_hash,
            "source_hd10e_admission_record_id": record_id,
            "capability_id": manifest.capability_id,
            "learned_capability_revision": manifest.revision,
            "learned_capability_content_hash": manifest.content_hash,
        }
    ).split(":", 1)[1]
    return f"library.membership.{digest[:32]}"


def _residual_id(source_hash: str, source_residual_id: str) -> str:
    digest = _sha_payload({"source": source_hash, "residual": source_residual_id}).split(":", 1)[1]
    return f"hd11a.residual.{digest[:32]}"


def _atomic_stage_exact(source: Path, target: Path, *, expected_sha: str) -> tuple[str, bool]:
    if not source.is_file():
        raise HumanDemonstrationLearnedCapabilityLibraryIngestionError(
            f"HD11A_SOURCE_ARTIFACT_MISSING:{source}"
        )
    source_sha = _file_sha(source)
    if source_sha != expected_sha:
        raise HumanDemonstrationLearnedCapabilityLibraryIngestionError(
            f"HD11A_SOURCE_ARTIFACT_HASH_MISMATCH:{source}"
        )
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        if _file_sha(target) != expected_sha:
            raise HumanDemonstrationLearnedCapabilityLibraryIngestionError(
                f"HD11A_LIBRARY_STAGE_PATH_CONFLICT:{target}"
            )
        return expected_sha, True
    temp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", prefix=f".{target.name}.", suffix=".tmp", dir=target.parent, delete=False
        ) as handle:
            temp_path = Path(handle.name)
            handle.write(source.read_bytes())
            handle.flush()
            os.fsync(handle.fileno())
        if _file_sha(temp_path) != expected_sha:
            raise HumanDemonstrationLearnedCapabilityLibraryIngestionError(
                "HD11A_STAGED_ARTIFACT_HASH_MISMATCH"
            )
        os.replace(temp_path, target)
        temp_path = None
        return expected_sha, False
    finally:
        if temp_path is not None:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                pass


def ingest_human_demonstration_learned_capability_library_membership(
    hd10e_projections: Sequence[Mapping[str, Any]],
    *,
    project_root: str | Path,
    artifact_roots: Sequence[str | Path],
    library_root: str | Path,
) -> dict[str, Any]:
    if not isinstance(hd10e_projections, Sequence) or isinstance(hd10e_projections, (str, bytes)):
        raise HumanDemonstrationLearnedCapabilityLibraryIngestionError("HD11A_HD10E_SOURCE_SEQUENCE_REQUIRED")
    if not hd10e_projections:
        raise HumanDemonstrationLearnedCapabilityLibraryIngestionError("HD11A_AT_LEAST_ONE_HD10E_SOURCE_REQUIRED")
    if len(hd10e_projections) > MAX_SOURCES:
        raise HumanDemonstrationLearnedCapabilityLibraryIngestionError("HD11A_SOURCE_LIMIT_EXCEEDED")
    if len(artifact_roots) != len(hd10e_projections):
        raise HumanDemonstrationLearnedCapabilityLibraryIngestionError("HD11A_ARTIFACT_ROOT_COUNT_MISMATCH")

    sources = [validate_human_demonstration_capability_candidate_admission_materialization(item) for item in hd10e_projections]
    source_hashes = [str(item["projection_hash"]) for item in sources]
    if len(source_hashes) != len(set(source_hashes)):
        raise HumanDemonstrationLearnedCapabilityLibraryIngestionError("HD11A_DUPLICATE_HD10E_SOURCE")

    root = Path(project_root).expanduser().resolve(strict=False)
    artifacts = [Path(item).expanduser().resolve(strict=False) for item in artifact_roots]
    library = LearnedBehaviorLibraryRepository(Path(library_root).expanduser().resolve(strict=False))

    prepared: list[tuple[dict[str, Any], LearnedBehaviorLibraryManifestAsset, bool, bool]] = []
    output_records: list[dict[str, Any]] = []
    residuals: list[dict[str, Any]] = []

    for source, artifact_root in sorted(zip(sources, artifacts), key=lambda pair: str(pair[0]["projection_hash"])):
        source_hash = str(source["projection_hash"])
        for residual in list(source.get("capability_candidate_admission_manifest_residuals", []) or []):
            source_residual_id = _stable_text(
                residual.get("capability_candidate_admission_manifest_residual_id"),
                code="HD11A_SOURCE_RESIDUAL_ID_INVALID",
            )
            residuals.append(
                {
                    "schema": HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_LIBRARY_INGESTION_RESIDUAL_SCHEMA,
                    "contract": HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_LIBRARY_INGESTION_CONTRACT,
                    "human_demonstration_learned_capability_library_ingestion_residual_id": _residual_id(
                        source_hash, source_residual_id
                    ),
                    "residual_kind": "propagated_hd10e_non_manifest_residual",
                    "source_hd10e_projection_hash": source_hash,
                    "source_hd10e_residual_id": source_residual_id,
                    "library_membership_registered": False,
                }
            )

        for record in list(source.get("capability_candidate_admission_records", []) or []):
            record_id = _stable_text(
                record.get("capability_candidate_admission_record_id"),
                code="HD11A_SOURCE_ADMISSION_RECORD_ID_INVALID",
            )
            common = {
                "schema": HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_LIBRARY_INGESTION_RECORD_SCHEMA,
                "contract": HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_LIBRARY_INGESTION_CONTRACT,
                "source_hd10e_projection_hash": source_hash,
                "source_hd10e_admission_record_id": record_id,
                "source_admission_status": str(record.get("admission_status") or ""),
                "source_capability_candidate_admitted": bool(record.get("capability_candidate_admitted")),
                "source_manifest_materialized": bool(record.get("learned_capability_manifest_materialized")),
            }
            if not bool(record.get("capability_candidate_admitted")) or not bool(
                record.get("learned_capability_manifest_materialized")
            ):
                output_records.append(
                    {
                        **common,
                        "membership_revision_id": "",
                        "capability_id": "",
                        "learned_capability_revision": "",
                        "learned_capability_content_hash": "",
                        "library_membership_registered": False,
                        "library_membership_changed": False,
                        "library_membership_idempotent": False,
                        "library_blueprint_relative_path": "",
                        "library_manifest_relative_path": "",
                        "library_blueprint_sha256": "",
                        "library_manifest_sha256": "",
                        "status": "source_not_approved_for_library_membership",
                    }
                )
                continue

            manifest_payload = record.get("learned_capability_manifest")
            manifest = LearnedCapabilityManifest.from_dict(manifest_payload)
            if manifest.admission_state != "approved":
                raise HumanDemonstrationLearnedCapabilityLibraryIngestionError(
                    "HD11A_APPROVED_SOURCE_REQUIRES_APPROVED_MANIFEST"
                )
            if manifest.revision != str(record.get("learned_capability_revision") or ""):
                raise HumanDemonstrationLearnedCapabilityLibraryIngestionError("HD11A_MANIFEST_REVISION_RECORD_MISMATCH")
            if manifest.content_hash != str(record.get("learned_capability_manifest_content_hash") or ""):
                raise HumanDemonstrationLearnedCapabilityLibraryIngestionError("HD11A_MANIFEST_CONTENT_HASH_RECORD_MISMATCH")

            source_manifest = (artifact_root / _stable_text(
                record.get("learned_capability_manifest_locator"), code="HD11A_MANIFEST_LOCATOR_INVALID"
            )).resolve(strict=False)
            try:
                source_manifest.relative_to(artifact_root)
            except ValueError as exc:
                raise HumanDemonstrationLearnedCapabilityLibraryIngestionError("HD11A_MANIFEST_LOCATOR_ESCAPES_ARTIFACT_ROOT") from exc
            expected_manifest_sha = _stable_text(
                record.get("learned_capability_manifest_sha256"), code="HD11A_MANIFEST_SHA_INVALID"
            )
            if _file_sha(source_manifest) != expected_manifest_sha:
                raise HumanDemonstrationLearnedCapabilityLibraryIngestionError("HD11A_SOURCE_MANIFEST_HASH_MISMATCH")
            disk_manifest = load_learned_capability_manifest(source_manifest)
            if disk_manifest.to_dict() != manifest.to_dict():
                raise HumanDemonstrationLearnedCapabilityLibraryIngestionError("HD11A_SOURCE_MANIFEST_PAYLOAD_MISMATCH")

            blueprint_source = (root / manifest.executable_blueprint_ref.relative_locator).resolve(strict=False)
            try:
                blueprint_source.relative_to(root)
            except ValueError as exc:
                raise HumanDemonstrationLearnedCapabilityLibraryIngestionError("HD11A_BLUEPRINT_LOCATOR_ESCAPES_PROJECT_ROOT") from exc
            validate_manifest_blueprint_integrity(manifest, blueprint_source, load_project=True)
            expected_blueprint_sha = manifest.executable_blueprint_ref.blueprint_sha256
            try:
                dependency_closure = build_learned_capability_dependency_closure(blueprint_source)
            except LearnedCapabilityDependencyClosureError as exc:
                raise HumanDemonstrationLearnedCapabilityLibraryIngestionError(
                    f"HD11A_DEPENDENCY_CLOSURE_INVALID:{exc.code}"
                ) from exc

            destination = library.destination_for_capability_revision(manifest.capability_id, manifest.revision)
            loaded_library = library.load()
            existing_entry: dict[str, Any] | None = None
            if loaded_library.ok:
                existing_entry = next(
                    (
                        dict(item)
                        for item in list((loaded_library.state or {}).get("entries", []) or [])
                        if str(item.get("capability_id") or "").strip() == manifest.capability_id
                        and str(item.get("learned_capability_revision") or "").strip() == manifest.revision
                    ),
                    None,
                )
                if existing_entry is not None and str(existing_entry.get("relative_path") or "").strip():
                    destination = (library.root / str(existing_entry["relative_path"])).resolve(strict=False)
            if dependency_closure.get("dependency_count", 0) and destination.parent == library.assets_dir:
                raise HumanDemonstrationLearnedCapabilityLibraryIngestionError(
                    "HD11A_EXISTING_FLAT_ASSET_NOT_PORTABLE_WITH_DEPENDENCIES"
                )
            try:
                dependency_materialization = materialize_dependency_closure(
                    blueprint_source, destination, dependency_closure
                )
            except LearnedCapabilityDependencyClosureError as exc:
                raise HumanDemonstrationLearnedCapabilityLibraryIngestionError(
                    f"HD11A_DEPENDENCY_MATERIALIZATION_FAILED:{exc.code}"
                ) from exc

            manifest_destination = manifest_path_for_blueprint(destination)
            _blueprint_sha, blueprint_reused = _atomic_stage_exact(
                blueprint_source, destination, expected_sha=expected_blueprint_sha
            )
            _manifest_sha, manifest_reused = _atomic_stage_exact(
                source_manifest, manifest_destination, expected_sha=expected_manifest_sha
            )
            validate_manifest_blueprint_integrity(
                load_learned_capability_manifest(manifest_destination), destination, load_project=True
            )
            preserve_legacy_closureless_membership = bool(
                existing_entry is not None
                and not str(existing_entry.get("dependency_closure_relative_path") or "").strip()
                and not str(existing_entry.get("dependency_closure_sha256") or "").strip()
                and int(dependency_closure.get("dependency_count", 0) or 0) == 0
            )
            closure_destination: Path | None = None
            dependency_closure_sha = ""
            if not preserve_legacy_closureless_membership:
                closure_destination = dependency_closure_path_for_blueprint(destination)
                try:
                    write_dependency_closure_manifest(dependency_closure, closure_destination)
                    verify_materialized_dependency_closure(destination, dependency_closure)
                except LearnedCapabilityDependencyClosureError as exc:
                    raise HumanDemonstrationLearnedCapabilityLibraryIngestionError(
                        f"HD11A_DEPENDENCY_CLOSURE_COMMIT_FAILED:{exc.code}"
                    ) from exc
                dependency_closure_sha = _file_sha(closure_destination)

            membership_revision_id = _membership_revision_id(source_hash, record_id, manifest)
            evidence_ids = tuple(
                sorted(
                    {
                        str(item).strip()
                        for item in list(manifest.provenance.get("verified_evidence_packet_ids", []) or [])
                        if str(item).strip()
                    }
                    | {
                        str(manifest.provenance.get("admission", {}).get("decision_packet_id") or "").strip()
                    }
                    - {""}
                )
            )
            admission = dict(manifest.provenance.get("admission", {}) or {})
            policy_id = str(admission.get("policy_id") or "").strip()
            source_reference = f"hd10e:{source_hash}:{record_id}"
            asset = LearnedBehaviorLibraryManifestAsset(
                membership_revision_id=membership_revision_id,
                capability_id=manifest.capability_id,
                learned_capability_revision=manifest.revision,
                learned_capability_content_hash=manifest.content_hash,
                asset_path=destination.as_posix(),
                manifest_path=manifest_destination.as_posix(),
                blueprint_sha256=expected_blueprint_sha,
                manifest_sha256=expected_manifest_sha,
                source_kind="human_demonstration_candidate_admission",
                source_reference=source_reference,
                evidence_ids=evidence_ids,
                membership_policy_id=policy_id,
                dependency_closure_path=closure_destination.as_posix() if closure_destination is not None else "",
                dependency_closure_sha256=dependency_closure_sha,
            )
            prepared.append((common, asset, blueprint_reused, manifest_reused))

    library_revision_before = 0
    library_revision_after = 0
    registration_changed = False
    registration_idempotent = False
    if prepared:
        loaded_before = library.load()
        if not loaded_before.ok:
            raise HumanDemonstrationLearnedCapabilityLibraryIngestionError(
                loaded_before.error_code or "HD11A_LIBRARY_LOAD_BLOCKED"
            )
        library_revision_before = int((loaded_before.state or {}).get("revision", 0) or 0)
        try:
            result = library.register_manifest_assets([item[1] for item in prepared])
        except LearnedBehaviorLibraryError as exc:
            raise HumanDemonstrationLearnedCapabilityLibraryIngestionError(str(exc)) from exc
        if not result.ok:
            raise HumanDemonstrationLearnedCapabilityLibraryIngestionError(
                result.error_code or "HD11A_LIBRARY_REGISTRATION_FAILED"
            )
        library_revision_after = int(result.revision)
        registration_changed = bool(result.changed)
        registration_idempotent = bool(result.idempotent)
        if len(result.entries) != len(prepared):
            raise HumanDemonstrationLearnedCapabilityLibraryIngestionError("HD11A_LIBRARY_REGISTRATION_COUNT_MISMATCH")
        for (common, asset, blueprint_reused, manifest_reused), entry in zip(prepared, result.entries):
            output_records.append(
                {
                    **common,
                    "membership_revision_id": asset.membership_revision_id,
                    "capability_id": asset.capability_id,
                    "learned_capability_revision": asset.learned_capability_revision,
                    "learned_capability_content_hash": asset.learned_capability_content_hash,
                    "library_membership_registered": True,
                    "library_membership_changed": registration_changed,
                    "library_membership_idempotent": registration_idempotent,
                    "library_blueprint_relative_path": str(entry.get("relative_path") or ""),
                    "library_manifest_relative_path": str(entry.get("manifest_relative_path") or ""),
                    "library_blueprint_sha256": str(entry.get("promoted_asset_sha256") or ""),
                    "library_manifest_sha256": str(entry.get("manifest_sha256") or ""),
                    "staged_blueprint_existing_exact_artifact_reused": bool(blueprint_reused),
                    "staged_manifest_existing_exact_artifact_reused": bool(manifest_reused),
                    "status": "library_membership_registered",
                }
            )

    if len(output_records) > MAX_RECORDS:
        raise HumanDemonstrationLearnedCapabilityLibraryIngestionError("HD11A_RECORD_LIMIT_EXCEEDED")
    if len(residuals) > MAX_RESIDUALS:
        raise HumanDemonstrationLearnedCapabilityLibraryIngestionError("HD11A_RESIDUAL_LIMIT_EXCEEDED")
    output_records.sort(key=lambda item: (str(item["source_hd10e_projection_hash"]), str(item["source_hd10e_admission_record_id"])))
    residuals.sort(key=lambda item: str(item["human_demonstration_learned_capability_library_ingestion_residual_id"]))

    payload_without_hash = {
        "schema": HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_LIBRARY_INGESTION_SCHEMA,
        "contract": HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_LIBRARY_INGESTION_CONTRACT,
        "source_hd10e_schema": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_MATERIALIZATION_PROJECTION_SCHEMA,
        "source_hd10e_projections": [deepcopy(item) for item in sources],
        "source_hd10e_projection_count": len(sources),
        "library_membership_records": output_records,
        "library_membership_record_count": len(output_records),
        "registered_membership_count": sum(1 for item in output_records if bool(item["library_membership_registered"])),
        "non_ingested_source_record_count": sum(1 for item in output_records if not bool(item["library_membership_registered"])),
        "library_ingestion_residuals": residuals,
        "library_ingestion_residual_count": len(residuals),
        "library_revision_before": library_revision_before,
        "library_revision_after": library_revision_after,
        "library_membership_mutated": registration_changed,
        "library_membership_idempotent": registration_idempotent if prepared else False,
        "exact_blueprint_bytes_staged": bool(prepared),
        "exact_manifest_bytes_staged": bool(prepared),
        "blueprint_authored": False,
        "registry_synchronized": False,
        "registry_mutated": False,
        "runtime_plan_constructed": False,
        "runner_invoked": False,
        "capture_owned": False,
        "input_observed": False,
        "input_dispatched": False,
        "model_inference_performed": False,
        "stop_before_registry_synchronization": True,
    }
    return {**payload_without_hash, "projection_hash": _sha_payload(payload_without_hash)}


def validate_human_demonstration_learned_capability_library_ingestion(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise HumanDemonstrationLearnedCapabilityLibraryIngestionError("HD11A_PROJECTION_OBJECT_REQUIRED")
    data = deepcopy(dict(payload))
    if data.get("schema") != HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_LIBRARY_INGESTION_SCHEMA:
        raise HumanDemonstrationLearnedCapabilityLibraryIngestionError("HD11A_PROJECTION_SCHEMA_UNSUPPORTED")
    if data.get("contract") != HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_LIBRARY_INGESTION_CONTRACT:
        raise HumanDemonstrationLearnedCapabilityLibraryIngestionError("HD11A_PROJECTION_CONTRACT_UNSUPPORTED")
    sources = list(data.get("source_hd10e_projections", []) or [])
    if len(sources) != int(data.get("source_hd10e_projection_count", -1)):
        raise HumanDemonstrationLearnedCapabilityLibraryIngestionError("HD11A_SOURCE_COUNT_MISMATCH")
    for source in sources:
        validate_human_demonstration_capability_candidate_admission_materialization(source)
    records = list(data.get("library_membership_records", []) or [])
    residuals = list(data.get("library_ingestion_residuals", []) or [])
    if len(records) != int(data.get("library_membership_record_count", -1)):
        raise HumanDemonstrationLearnedCapabilityLibraryIngestionError("HD11A_RECORD_COUNT_MISMATCH")
    if len(residuals) != int(data.get("library_ingestion_residual_count", -1)):
        raise HumanDemonstrationLearnedCapabilityLibraryIngestionError("HD11A_RESIDUAL_COUNT_MISMATCH")
    registered = sum(1 for item in records if bool(item.get("library_membership_registered")))
    if registered != int(data.get("registered_membership_count", -1)):
        raise HumanDemonstrationLearnedCapabilityLibraryIngestionError("HD11A_REGISTERED_COUNT_MISMATCH")
    non_ingested = sum(1 for item in records if not bool(item.get("library_membership_registered")))
    if non_ingested != int(data.get("non_ingested_source_record_count", -1)):
        raise HumanDemonstrationLearnedCapabilityLibraryIngestionError("HD11A_NON_INGESTED_COUNT_MISMATCH")
    if int(data.get("library_revision_after", 0)) < int(data.get("library_revision_before", 0)):
        raise HumanDemonstrationLearnedCapabilityLibraryIngestionError("HD11A_LIBRARY_REVISION_REGRESSED")
    if bool(data.get("library_membership_mutated")) and int(data.get("library_revision_after", 0)) <= int(data.get("library_revision_before", 0)):
        raise HumanDemonstrationLearnedCapabilityLibraryIngestionError("HD11A_MUTATION_REQUIRES_REVISION_ADVANCE")
    for item in records:
        if bool(item.get("library_membership_registered")):
            for key in (
                "membership_revision_id",
                "capability_id",
                "learned_capability_revision",
                "learned_capability_content_hash",
                "library_blueprint_relative_path",
                "library_manifest_relative_path",
                "library_blueprint_sha256",
                "library_manifest_sha256",
            ):
                _stable_text(item.get(key), code=f"HD11A_REGISTERED_RECORD_{key.upper()}_INVALID")
    for key in (
        "blueprint_authored",
        "registry_synchronized",
        "registry_mutated",
        "runtime_plan_constructed",
        "runner_invoked",
        "capture_owned",
        "input_observed",
        "input_dispatched",
        "model_inference_performed",
    ):
        if bool(data.get(key)):
            raise HumanDemonstrationLearnedCapabilityLibraryIngestionError(f"HD11A_FORBIDDEN_AUTHORITY:{key}")
    if data.get("stop_before_registry_synchronization") is not True:
        raise HumanDemonstrationLearnedCapabilityLibraryIngestionError("HD11A_REGISTRY_STOP_REQUIRED")
    expected_hash = _sha_payload({key: deepcopy(value) for key, value in data.items() if key != "projection_hash"})
    if data.get("projection_hash") != expected_hash:
        raise HumanDemonstrationLearnedCapabilityLibraryIngestionError("HD11A_PROJECTION_HASH_MISMATCH")
    return data


__all__ = [
    "HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_LIBRARY_INGESTION_SCHEMA",
    "HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_LIBRARY_INGESTION_RECORD_SCHEMA",
    "HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_LIBRARY_INGESTION_RESIDUAL_SCHEMA",
    "HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_LIBRARY_INGESTION_CONTRACT",
    "HumanDemonstrationLearnedCapabilityLibraryIngestionError",
    "ingest_human_demonstration_learned_capability_library_membership",
    "validate_human_demonstration_learned_capability_library_ingestion",
]
