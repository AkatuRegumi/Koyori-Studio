from __future__ import annotations

"""HD11B derived LearnedCapabilityRegistry synchronization/rebuild evidence.

This module does not define a second registry and does not introduce execution
semantics.  It invokes the existing ``LearnedCapabilityRegistryRepository`` over
explicit ``LearnedBehaviorLibrary`` membership truth, then emits a bounded,
hash-bound projection proving that HD11A-admitted Manifest assets are represented
by the existing derived registry.

Authority boundary:
- LearnedBehaviorLibrary remains explicit membership truth.
- LearnedCapabilityManifest remains semantic/identity truth.
- LearnedCapabilityRegistry remains rebuildable derived metadata only.
- Registry synchronization never authorizes execution, Blueprint authoring,
  RuntimePlan construction, Runner invocation, Capture, input, or model use.
"""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from typing import Any, Iterable, Mapping

from automation_studio.human_demonstration_learned_capability_library_ingestion import (
    HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_LIBRARY_INGESTION_SCHEMA,
    validate_human_demonstration_learned_capability_library_ingestion,
)
from automation_studio.learned_behavior_library import LearnedBehaviorLibraryRepository
from automation_studio.learned_capability_registry import (
    LEARNED_CAPABILITY_REGISTRY_ENTRY_SCHEMA,
    LEARNED_CAPABILITY_REGISTRY_STATE_SCHEMA,
    LearnedCapabilityRegistryError,
    LearnedCapabilityRegistryRepository,
    validate_learned_capability_registry_state,
)


HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_REGISTRY_SYNCHRONIZATION_SCHEMA = (
    "human_demonstration_learned_capability_registry_synchronization_projection_v0_1"
)
HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_REGISTRY_SYNCHRONIZATION_CONTRACT = (
    "existing_library_truth_to_existing_registry_derived_exact_manifest_index_restart_safe_rebuild_"
    "idempotent_no_second_registry_no_execution_authority_v0_1"
)
HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_REGISTRY_SYNCHRONIZATION_RECORD_SCHEMA = (
    "human_demonstration_learned_capability_registry_synchronization_record_v0_1"
)
HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_REGISTRY_SYNCHRONIZATION_RESIDUAL_SCHEMA = (
    "human_demonstration_learned_capability_registry_synchronization_residual_v0_1"
)
MAX_SOURCES = 64
MAX_RECORDS = 4096
MAX_RESIDUALS = 4096


class HumanDemonstrationLearnedCapabilityRegistrySynchronizationError(ValueError):
    pass


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _sha_payload(value: Any) -> str:
    return "sha256:" + sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _file_sha(path: Path) -> str:
    return "sha256:" + sha256(path.read_bytes()).hexdigest()


def _stable_text(value: Any, *, code: str = "HD11B_TEXT_REQUIRED") -> str:
    result = str(value or "").strip()
    if not result:
        raise HumanDemonstrationLearnedCapabilityRegistrySynchronizationError(code)
    return result


def _registry_file_fingerprint(path: Path) -> tuple[bool, str]:
    if not path.is_file():
        return False, ""
    return True, _file_sha(path)


def _library_enabled_manifest_entries(state: Mapping[str, Any]) -> dict[tuple[str, str], dict[str, Any]]:
    result: dict[tuple[str, str], dict[str, Any]] = {}
    for raw in list(state.get("entries", []) or []):
        if not isinstance(raw, Mapping) or not bool(raw.get("enabled", True)):
            continue
        manifest_relative = str(raw.get("manifest_relative_path") or "").strip()
        if not manifest_relative or bool(raw.get("legacy_asset", False)):
            continue
        capability_id = _stable_text(raw.get("capability_id"), code="HD11B_LIBRARY_CAPABILITY_ID_INVALID")
        revision = _stable_text(raw.get("learned_capability_revision"), code="HD11B_LIBRARY_REVISION_INVALID")
        key = (capability_id, revision)
        if key in result:
            raise HumanDemonstrationLearnedCapabilityRegistrySynchronizationError(
                "HD11B_LIBRARY_DUPLICATE_CAPABILITY_REVISION"
            )
        result[key] = dict(raw)
    return result


def _cross_validate_library_and_registry(
    *, library_root: Path, library_state: Mapping[str, Any], registry_state: Mapping[str, Any]
) -> None:
    if int(registry_state.get("source_library_revision", -1)) != int(library_state.get("revision", -2)):
        raise HumanDemonstrationLearnedCapabilityRegistrySynchronizationError("HD11B_REGISTRY_LIBRARY_REVISION_MISMATCH")
    if str(registry_state.get("source_library_state_hash") or "") != str(library_state.get("state_hash") or ""):
        raise HumanDemonstrationLearnedCapabilityRegistrySynchronizationError("HD11B_REGISTRY_LIBRARY_HASH_MISMATCH")

    library_entries = _library_enabled_manifest_entries(library_state)
    registry_entries: dict[tuple[str, str], dict[str, Any]] = {}
    for raw in list(registry_state.get("entries", []) or []):
        if not isinstance(raw, Mapping):
            raise HumanDemonstrationLearnedCapabilityRegistrySynchronizationError("HD11B_REGISTRY_ENTRY_OBJECT_REQUIRED")
        if str(raw.get("schema") or "") != LEARNED_CAPABILITY_REGISTRY_ENTRY_SCHEMA:
            raise HumanDemonstrationLearnedCapabilityRegistrySynchronizationError("HD11B_REGISTRY_ENTRY_SCHEMA_MISMATCH")
        key = (
            _stable_text(raw.get("capability_id"), code="HD11B_REGISTRY_CAPABILITY_ID_INVALID"),
            _stable_text(raw.get("revision"), code="HD11B_REGISTRY_REVISION_INVALID"),
        )
        if key in registry_entries:
            raise HumanDemonstrationLearnedCapabilityRegistrySynchronizationError(
                "HD11B_REGISTRY_DUPLICATE_CAPABILITY_REVISION"
            )
        registry_entries[key] = dict(raw)

    if set(registry_entries) != set(library_entries):
        raise HumanDemonstrationLearnedCapabilityRegistrySynchronizationError("HD11B_REGISTRY_LIBRARY_MEMBERSHIP_SET_MISMATCH")

    for key, library_entry in library_entries.items():
        registry_entry = registry_entries[key]
        expected = {
            "content_hash": str(library_entry.get("learned_capability_content_hash") or ""),
            "manifest_relative_path": str(library_entry.get("manifest_relative_path") or ""),
            "manifest_sha256": str(library_entry.get("manifest_sha256") or ""),
            "blueprint_relative_path": str(library_entry.get("relative_path") or ""),
            "blueprint_sha256": str(library_entry.get("promoted_asset_sha256") or ""),
        }
        for field, value in expected.items():
            if str(registry_entry.get(field) or "") != value:
                raise HumanDemonstrationLearnedCapabilityRegistrySynchronizationError(
                    f"HD11B_REGISTRY_LIBRARY_{field.upper()}_MISMATCH"
                )
        # The derived registry must not merely copy stale path/hash text.  Exact
        # artifacts still need to exist under the Library root at synchronization.
        manifest_path = (library_root / expected["manifest_relative_path"]).resolve(strict=False)
        blueprint_path = (library_root / expected["blueprint_relative_path"]).resolve(strict=False)
        if not manifest_path.is_file() or _file_sha(manifest_path) != expected["manifest_sha256"]:
            raise HumanDemonstrationLearnedCapabilityRegistrySynchronizationError("HD11B_MANIFEST_ARTIFACT_NOT_EXACT")
        if not blueprint_path.is_file() or _file_sha(blueprint_path) != expected["blueprint_sha256"]:
            raise HumanDemonstrationLearnedCapabilityRegistrySynchronizationError("HD11B_BLUEPRINT_ARTIFACT_NOT_EXACT")


def synchronize_human_demonstration_learned_capability_registry(
    sources: Iterable[Mapping[str, Any]], *, library_root: str | Path
) -> dict[str, Any]:
    """Synchronize the existing derived Registry from explicit Library truth.

    ``sources`` are HD11A projections used only for evidence continuity.  The
    authoritative synchronization source is always the current Library state at
    ``library_root``.  This function never creates registry entries directly.
    """

    validated_sources = [validate_human_demonstration_learned_capability_library_ingestion(item) for item in sources]
    if not validated_sources:
        raise HumanDemonstrationLearnedCapabilityRegistrySynchronizationError("HD11B_AT_LEAST_ONE_HD11A_SOURCE_REQUIRED")
    if len(validated_sources) > MAX_SOURCES:
        raise HumanDemonstrationLearnedCapabilityRegistrySynchronizationError("HD11B_SOURCE_LIMIT_EXCEEDED")

    root = Path(library_root).expanduser().resolve(strict=False)
    library = LearnedBehaviorLibraryRepository(root)
    loaded = library.load()
    if not loaded.ok:
        raise HumanDemonstrationLearnedCapabilityRegistrySynchronizationError(
            loaded.error_code or "HD11B_LIBRARY_LOAD_BLOCKED"
        )
    library_state_before = deepcopy(loaded.state or {})
    source_library_revision = int(library_state_before.get("revision", 0) or 0)
    source_library_state_hash = _stable_text(
        library_state_before.get("state_hash"), code="HD11B_LIBRARY_STATE_HASH_INVALID"
    )

    registry = LearnedCapabilityRegistryRepository(root, library_repository=library)
    registry_file_existed_before, registry_file_sha_before = _registry_file_fingerprint(registry.path)
    registry_corrupted_before = False
    registry_state_before: dict[str, Any] | None = None
    if registry_file_existed_before:
        try:
            registry_state_before = registry.load()
        except LearnedCapabilityRegistryError:
            registry_corrupted_before = True

    try:
        registry_state_after = validate_learned_capability_registry_state(registry.synchronize())
    except LearnedCapabilityRegistryError as exc:
        raise HumanDemonstrationLearnedCapabilityRegistrySynchronizationError(str(exc)) from exc

    loaded_after = library.load()
    if not loaded_after.ok:
        raise HumanDemonstrationLearnedCapabilityRegistrySynchronizationError(
            loaded_after.error_code or "HD11B_LIBRARY_RELOAD_BLOCKED"
        )
    library_state_after = deepcopy(loaded_after.state or {})
    if library_state_after != library_state_before:
        raise HumanDemonstrationLearnedCapabilityRegistrySynchronizationError("HD11B_SYNCHRONIZATION_MUTATED_LIBRARY_TRUTH")

    _cross_validate_library_and_registry(
        library_root=root, library_state=library_state_after, registry_state=registry_state_after
    )

    registry_file_existed_after, registry_file_sha_after = _registry_file_fingerprint(registry.path)
    if not registry_file_existed_after:
        raise HumanDemonstrationLearnedCapabilityRegistrySynchronizationError("HD11B_REGISTRY_FILE_NOT_MATERIALIZED")
    registry_mutated = (not registry_file_existed_before) or registry_file_sha_before != registry_file_sha_after
    registry_rebuilt_from_corruption = bool(registry_corrupted_before and registry_mutated)
    registry_idempotent = bool(
        registry_file_existed_before
        and not registry_corrupted_before
        and not registry_mutated
        and registry_state_before is not None
        and registry_state_before == registry_state_after
    )

    registry_by_key = {
        (str(item.get("capability_id") or ""), str(item.get("revision") or "")): dict(item)
        for item in list(registry_state_after.get("entries", []) or [])
    }
    records: list[dict[str, Any]] = []
    residuals: list[dict[str, Any]] = []
    for source in validated_sources:
        source_hash = _stable_text(source.get("projection_hash"), code="HD11B_SOURCE_PROJECTION_HASH_INVALID")
        for item in list(source.get("library_membership_records", []) or []):
            if not bool(item.get("library_membership_registered")):
                continue
            capability_id = _stable_text(item.get("capability_id"), code="HD11B_SOURCE_CAPABILITY_ID_INVALID")
            revision = _stable_text(item.get("learned_capability_revision"), code="HD11B_SOURCE_REVISION_INVALID")
            registry_entry = registry_by_key.get((capability_id, revision))
            if registry_entry is None:
                raise HumanDemonstrationLearnedCapabilityRegistrySynchronizationError("HD11B_SOURCE_MEMBERSHIP_NOT_INDEXED")
            if str(registry_entry.get("content_hash") or "") != str(item.get("learned_capability_content_hash") or ""):
                raise HumanDemonstrationLearnedCapabilityRegistrySynchronizationError("HD11B_SOURCE_REGISTRY_CONTENT_HASH_MISMATCH")
            if str(registry_entry.get("manifest_sha256") or "") != str(item.get("library_manifest_sha256") or ""):
                raise HumanDemonstrationLearnedCapabilityRegistrySynchronizationError("HD11B_SOURCE_REGISTRY_MANIFEST_HASH_MISMATCH")
            if str(registry_entry.get("blueprint_sha256") or "") != str(item.get("library_blueprint_sha256") or ""):
                raise HumanDemonstrationLearnedCapabilityRegistrySynchronizationError("HD11B_SOURCE_REGISTRY_BLUEPRINT_HASH_MISMATCH")
            records.append(
                {
                    "schema": HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_REGISTRY_SYNCHRONIZATION_RECORD_SCHEMA,
                    "source_hd11a_projection_hash": source_hash,
                    "source_hd11a_membership_revision_id": str(item.get("membership_revision_id") or ""),
                    "capability_id": capability_id,
                    "learned_capability_revision": revision,
                    "learned_capability_content_hash": str(item.get("learned_capability_content_hash") or ""),
                    "registry_entry_key": str(registry_entry.get("entry_key") or ""),
                    "registry_entry_present": True,
                    "registry_entry_is_derived": True,
                    "execution_authority_granted": False,
                }
            )
        for item in list(source.get("library_ingestion_residuals", []) or []):
            residual_id = _stable_text(
                item.get("human_demonstration_learned_capability_library_ingestion_residual_id"),
                code="HD11B_SOURCE_RESIDUAL_ID_INVALID",
            )
            residuals.append(
                {
                    "schema": HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_REGISTRY_SYNCHRONIZATION_RESIDUAL_SCHEMA,
                    "human_demonstration_learned_capability_registry_synchronization_residual_id": (
                        "hd11b.residual." + sha256(f"{source_hash}\0{residual_id}".encode("utf-8")).hexdigest()[:24]
                    ),
                    "source_hd11a_projection_hash": source_hash,
                    "source_hd11a_residual_id": residual_id,
                    "registry_entry_fabricated": False,
                    "execution_authority_granted": False,
                }
            )

    if len(records) > MAX_RECORDS:
        raise HumanDemonstrationLearnedCapabilityRegistrySynchronizationError("HD11B_RECORD_LIMIT_EXCEEDED")
    if len(residuals) > MAX_RESIDUALS:
        raise HumanDemonstrationLearnedCapabilityRegistrySynchronizationError("HD11B_RESIDUAL_LIMIT_EXCEEDED")
    records.sort(key=lambda item: (item["capability_id"], item["learned_capability_revision"], item["source_hd11a_projection_hash"]))
    residuals.sort(key=lambda item: item["human_demonstration_learned_capability_registry_synchronization_residual_id"])

    payload_without_hash = {
        "schema": HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_REGISTRY_SYNCHRONIZATION_SCHEMA,
        "contract": HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_REGISTRY_SYNCHRONIZATION_CONTRACT,
        "source_hd11a_schema": HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_LIBRARY_INGESTION_SCHEMA,
        "source_hd11a_projections": [deepcopy(item) for item in validated_sources],
        "source_hd11a_projection_count": len(validated_sources),
        "source_library_revision": source_library_revision,
        "source_library_state_hash": source_library_state_hash,
        "registry_revision": str(registry_state_after.get("registry_revision") or ""),
        "registry_state_hash": str(registry_state_after.get("state_hash") or ""),
        "registry_entry_count": len(list(registry_state_after.get("entries", []) or [])),
        "legacy_unindexed_count": len(list(registry_state_after.get("legacy_unindexed_paths", []) or [])),
        "registry_synchronization_records": records,
        "registry_synchronization_record_count": len(records),
        "source_membership_indexed_count": len(records),
        "registry_synchronization_residuals": residuals,
        "registry_synchronization_residual_count": len(residuals),
        "registry_file_existed_before": registry_file_existed_before,
        "registry_file_sha256_before": registry_file_sha_before,
        "registry_file_sha256_after": registry_file_sha_after,
        "registry_corrupted_before": registry_corrupted_before,
        "registry_rebuilt_from_corruption": registry_rebuilt_from_corruption,
        "registry_mutated": registry_mutated,
        "registry_idempotent": registry_idempotent,
        "library_truth_mutated": False,
        "registry_is_derived_index": True,
        "second_registry_created": False,
        "blueprint_authored": False,
        "runtime_plan_constructed": False,
        "runner_invoked": False,
        "capture_owned": False,
        "input_observed": False,
        "input_dispatched": False,
        "model_inference_performed": False,
        "stop_before_retrieval_product_integration": True,
    }
    return {**payload_without_hash, "projection_hash": _sha_payload(payload_without_hash)}


def validate_human_demonstration_learned_capability_registry_synchronization(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise HumanDemonstrationLearnedCapabilityRegistrySynchronizationError("HD11B_PROJECTION_OBJECT_REQUIRED")
    data = deepcopy(dict(payload))
    if data.get("schema") != HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_REGISTRY_SYNCHRONIZATION_SCHEMA:
        raise HumanDemonstrationLearnedCapabilityRegistrySynchronizationError("HD11B_PROJECTION_SCHEMA_UNSUPPORTED")
    if data.get("contract") != HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_REGISTRY_SYNCHRONIZATION_CONTRACT:
        raise HumanDemonstrationLearnedCapabilityRegistrySynchronizationError("HD11B_PROJECTION_CONTRACT_UNSUPPORTED")
    sources = list(data.get("source_hd11a_projections", []) or [])
    if len(sources) != int(data.get("source_hd11a_projection_count", -1)):
        raise HumanDemonstrationLearnedCapabilityRegistrySynchronizationError("HD11B_SOURCE_COUNT_MISMATCH")
    for source in sources:
        validate_human_demonstration_learned_capability_library_ingestion(source)
    records = list(data.get("registry_synchronization_records", []) or [])
    residuals = list(data.get("registry_synchronization_residuals", []) or [])
    if len(records) != int(data.get("registry_synchronization_record_count", -1)):
        raise HumanDemonstrationLearnedCapabilityRegistrySynchronizationError("HD11B_RECORD_COUNT_MISMATCH")
    if len(records) != int(data.get("source_membership_indexed_count", -1)):
        raise HumanDemonstrationLearnedCapabilityRegistrySynchronizationError("HD11B_INDEXED_COUNT_MISMATCH")
    if len(residuals) != int(data.get("registry_synchronization_residual_count", -1)):
        raise HumanDemonstrationLearnedCapabilityRegistrySynchronizationError("HD11B_RESIDUAL_COUNT_MISMATCH")
    if not str(data.get("source_library_state_hash") or "").startswith("sha256:"):
        raise HumanDemonstrationLearnedCapabilityRegistrySynchronizationError("HD11B_LIBRARY_HASH_INVALID")
    if not str(data.get("registry_revision") or "").startswith("sha256:"):
        raise HumanDemonstrationLearnedCapabilityRegistrySynchronizationError("HD11B_REGISTRY_REVISION_INVALID")
    if not str(data.get("registry_state_hash") or "").startswith("sha256:"):
        raise HumanDemonstrationLearnedCapabilityRegistrySynchronizationError("HD11B_REGISTRY_STATE_HASH_INVALID")
    if not str(data.get("registry_file_sha256_after") or "").startswith("sha256:"):
        raise HumanDemonstrationLearnedCapabilityRegistrySynchronizationError("HD11B_REGISTRY_FILE_HASH_INVALID")
    for item in records:
        if str(item.get("schema") or "") != HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_REGISTRY_SYNCHRONIZATION_RECORD_SCHEMA:
            raise HumanDemonstrationLearnedCapabilityRegistrySynchronizationError("HD11B_RECORD_SCHEMA_INVALID")
        if not bool(item.get("registry_entry_present")) or not bool(item.get("registry_entry_is_derived")):
            raise HumanDemonstrationLearnedCapabilityRegistrySynchronizationError("HD11B_RECORD_DERIVED_ENTRY_REQUIRED")
        if bool(item.get("execution_authority_granted")):
            raise HumanDemonstrationLearnedCapabilityRegistrySynchronizationError("HD11B_RECORD_EXECUTION_AUTHORITY_FORBIDDEN")
    for item in residuals:
        if str(item.get("schema") or "") != HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_REGISTRY_SYNCHRONIZATION_RESIDUAL_SCHEMA:
            raise HumanDemonstrationLearnedCapabilityRegistrySynchronizationError("HD11B_RESIDUAL_SCHEMA_INVALID")
        if bool(item.get("registry_entry_fabricated")) or bool(item.get("execution_authority_granted")):
            raise HumanDemonstrationLearnedCapabilityRegistrySynchronizationError("HD11B_RESIDUAL_AUTHORITY_FORBIDDEN")
    required_false = (
        "library_truth_mutated",
        "second_registry_created",
        "blueprint_authored",
        "runtime_plan_constructed",
        "runner_invoked",
        "capture_owned",
        "input_observed",
        "input_dispatched",
        "model_inference_performed",
    )
    if any(bool(data.get(key)) for key in required_false):
        raise HumanDemonstrationLearnedCapabilityRegistrySynchronizationError("HD11B_FORBIDDEN_AUTHORITY_ASSERTED")
    if not bool(data.get("registry_is_derived_index")):
        raise HumanDemonstrationLearnedCapabilityRegistrySynchronizationError("HD11B_DERIVED_REGISTRY_ASSERTION_REQUIRED")
    if not bool(data.get("stop_before_retrieval_product_integration")):
        raise HumanDemonstrationLearnedCapabilityRegistrySynchronizationError("HD11B_STOP_BOUNDARY_REQUIRED")
    if bool(data.get("registry_rebuilt_from_corruption")) and not bool(data.get("registry_corrupted_before")):
        raise HumanDemonstrationLearnedCapabilityRegistrySynchronizationError("HD11B_CORRUPTION_REBUILD_WITHOUT_CORRUPTION")
    if bool(data.get("registry_idempotent")) and bool(data.get("registry_mutated")):
        raise HumanDemonstrationLearnedCapabilityRegistrySynchronizationError("HD11B_IDEMPOTENT_MUTATION_CONFLICT")
    expected_hash = _sha_payload({key: deepcopy(value) for key, value in data.items() if key != "projection_hash"})
    if str(data.get("projection_hash") or "") != expected_hash:
        raise HumanDemonstrationLearnedCapabilityRegistrySynchronizationError("HD11B_PROJECTION_HASH_MISMATCH")
    return data


__all__ = [
    "HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_REGISTRY_SYNCHRONIZATION_SCHEMA",
    "HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_REGISTRY_SYNCHRONIZATION_CONTRACT",
    "HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_REGISTRY_SYNCHRONIZATION_RECORD_SCHEMA",
    "HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_REGISTRY_SYNCHRONIZATION_RESIDUAL_SCHEMA",
    "HumanDemonstrationLearnedCapabilityRegistrySynchronizationError",
    "synchronize_human_demonstration_learned_capability_registry",
    "validate_human_demonstration_learned_capability_registry_synchronization",
]
