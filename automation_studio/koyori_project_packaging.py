from __future__ import annotations

"""PJF11 Project Packaging / Runtime Export.

Packaging is a read-only projection over the sealed PJF1/PJF2/PJF3/PJF5 Project
facts.  It can materialize an export bundle, but it never rewrites the source
Project, becomes a second Project/resource store, compiles or executes a second
runtime, changes model approval/admission, promotes LearnedCapability, or owns a
live WindowTarget lease.

Three explicit modes are supported:

- complete: copy all resolved Project-owned/internal material and declare
  external/shared dependencies.  An external file may be snapshotted only when
  the caller explicitly requests that exact asset and PJF3 proves its declared
  SHA-256.
- lightweight: copy only the Project manifest/index/context facts and declare
  every asset/dependency; no asset payload is copied.
- runtime: derive the minimum runtime-facing asset closure from existing PJF5
  selections and operational PJF2 relationships, copy only resolved internal
  members of that closure, and keep external/shared resources as declared
  dependencies unless an exact explicit snapshot was requested.

The package manifest is diagnostic/projection metadata only.  Existing PJF1
identity, PJF2 locators/relationships and PJF5 selections remain authoritative.
"""

from dataclasses import dataclass, field
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
from types import MappingProxyType
from typing import Any, Mapping, Sequence

from automation_studio.koyori_project_asset_index import (
    KoyoriProjectAssetEntry,
    KoyoriProjectAssetIndexStore,
    OWNERSHIP_EXTERNAL,
    OWNERSHIP_INTERNAL,
    RELATION_LINKED_SHARED_RESOURCE,
    RELATION_OBSERVES_WITH,
    RELATION_USES,
)
from automation_studio.koyori_project_asset_resolution import (
    KoyoriProjectAssetResolver,
    RESOLUTION_RESOLVED,
)
from automation_studio.koyori_project_context import (
    KOYORI_PROJECT_CONTEXT_FILENAME,
    KoyoriProjectContextStore,
    ROLE_GAMEPLAY_BLUEPRINT,
    ROLE_MODEL_RESOURCE,
    ROLE_OBSERVATION_BLUEPRINT,
    ROLE_WINDOW_TARGET,
)
from automation_studio.koyori_project_manifest import (
    KoyoriProjectManifestDocument,
    load_koyori_project_manifest,
)


KOYORI_PROJECT_PACKAGE_SCHEMA = "koyori_project_package_v0_1"
KOYORI_PROJECT_PACKAGE_CONTRACT = (
    "read_only_package_projection_over_pjf1_pjf2_pjf3_pjf5_truth_complete_lightweight_"
    "runtime_modes_preserve_project_identity_and_internal_locators_external_shared_"
    "dependencies_declared_explicit_sha_verified_snapshot_only_no_second_project_store_"
    "no_second_resource_truth_no_runtime_compile_no_runner_no_capture_no_input_no_model_"
    "approval_no_learning_promotion_no_window_lease_no_backend_select_v0_1"
)
KOYORI_PROJECT_PACKAGE_FORMAT_VERSION = 1
KOYORI_PROJECT_PACKAGE_MANIFEST_FILENAME = "package_manifest.json"

PACKAGE_MODE_COMPLETE = "complete"
PACKAGE_MODE_LIGHTWEIGHT = "lightweight"
PACKAGE_MODE_RUNTIME = "runtime"
SUPPORTED_PACKAGE_MODES = frozenset(
    {PACKAGE_MODE_COMPLETE, PACKAGE_MODE_LIGHTWEIGHT, PACKAGE_MODE_RUNTIME}
)

DISPOSITION_COPY_INTERNAL = "COPY_INTERNAL"
DISPOSITION_DECLARE_INTERNAL = "DECLARE_INTERNAL"
DISPOSITION_REFERENCE_EXTERNAL = "REFERENCE_EXTERNAL"
DISPOSITION_SNAPSHOT_EXTERNAL = "SNAPSHOT_EXTERNAL"
DISPOSITION_OMIT_NOT_RUNTIME = "OMIT_NOT_RUNTIME_REQUIRED"

_RUNTIME_CONTEXT_ROLES = frozenset(
    {
        ROLE_OBSERVATION_BLUEPRINT,
        ROLE_GAMEPLAY_BLUEPRINT,
        ROLE_MODEL_RESOURCE,
        ROLE_WINDOW_TARGET,
    }
)
_RUNTIME_DEPENDENCY_RELATIONS = frozenset(
    {RELATION_USES, RELATION_OBSERVES_WITH, RELATION_LINKED_SHARED_RESOURCE}
)
_SAFE_COMPONENT_RE = re.compile(r"[^A-Za-z0-9._-]+")


class KoyoriProjectPackagingError(ValueError):
    pass


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _canonical_json_bytes(payload: Mapping[str, Any]) -> bytes:
    return json.dumps(
        dict(payload),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def _digest_bytes(data: bytes) -> str:
    return "sha256:" + sha256(data).hexdigest()


def _file_digest(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return "sha256:" + digest.hexdigest()


def _safe_relative_path(value: str) -> Path:
    path = Path(_stable_text(value).replace("\\", "/"))
    if path.is_absolute() or ".." in path.parts or path.as_posix() in {"", "."}:
        raise KoyoriProjectPackagingError(
            f"KOYORI_PROJECT_PACKAGE_RELATIVE_PATH_INVALID:{value}"
        )
    return path


def _safe_component(value: str) -> str:
    text = _SAFE_COMPONENT_RE.sub("_", _stable_text(value)).strip("._") or "asset"
    suffix = sha256(_stable_text(value).encode("utf-8")).hexdigest()[:10]
    return f"{text[:80]}_{suffix}"


def _iter_regular_files(source: Path) -> tuple[tuple[Path, Path], ...]:
    source = source.resolve(strict=False)
    if source.is_symlink():
        raise KoyoriProjectPackagingError(
            f"KOYORI_PROJECT_PACKAGE_SYMLINK_FORBIDDEN:{source}"
        )
    if source.is_file():
        return ((Path(source.name), source),)
    if not source.is_dir():
        raise KoyoriProjectPackagingError(
            f"KOYORI_PROJECT_PACKAGE_SOURCE_NOT_FILE_OR_DIRECTORY:{source}"
        )

    files: list[tuple[Path, Path]] = []
    for root_text, dir_names, file_names in os.walk(source, followlinks=False):
        root = Path(root_text)
        for name in sorted(dir_names):
            candidate = root / name
            if candidate.is_symlink():
                raise KoyoriProjectPackagingError(
                    f"KOYORI_PROJECT_PACKAGE_SYMLINK_FORBIDDEN:{candidate}"
                )
        for name in sorted(file_names):
            candidate = root / name
            if candidate.is_symlink():
                raise KoyoriProjectPackagingError(
                    f"KOYORI_PROJECT_PACKAGE_SYMLINK_FORBIDDEN:{candidate}"
                )
            if not candidate.is_file():
                raise KoyoriProjectPackagingError(
                    f"KOYORI_PROJECT_PACKAGE_SPECIAL_FILE_FORBIDDEN:{candidate}"
                )
            files.append((candidate.relative_to(source), candidate))
    files.sort(key=lambda item: item[0].as_posix())
    return tuple(files)


def _content_digest(path: Path) -> tuple[str, int, int]:
    path = path.resolve(strict=False)
    if path.is_file():
        size = path.stat().st_size
        return _file_digest(path), int(size), 1
    if not path.is_dir():
        raise KoyoriProjectPackagingError(
            f"KOYORI_PROJECT_PACKAGE_CONTENT_MISSING:{path}"
        )
    digest = sha256()
    digest.update(b"koyori-project-package-directory-v0_1\0")
    total = 0
    count = 0
    for relative, file_path in _iter_regular_files(path):
        relative_bytes = relative.as_posix().encode("utf-8")
        file_sha = _file_digest(file_path).encode("ascii")
        size = int(file_path.stat().st_size)
        digest.update(len(relative_bytes).to_bytes(8, "big"))
        digest.update(relative_bytes)
        digest.update(size.to_bytes(8, "big"))
        digest.update(file_sha)
        total += size
        count += 1
    return "sha256:" + digest.hexdigest(), total, count


def _core_source_hashes(
    manifest_document: KoyoriProjectManifestDocument,
    index_store: KoyoriProjectAssetIndexStore,
    context_store: KoyoriProjectContextStore,
) -> dict[str, str]:
    return {
        "manifest_sha256": _file_digest(manifest_document.manifest_path),
        "asset_index_sha256": _file_digest(index_store.path),
        "context_sha256": _file_digest(context_store.path),
    }


def _normalize_asset_ids(values: Sequence[str] | None) -> tuple[str, ...]:
    if values is None:
        return ()
    if isinstance(values, (str, bytes)):
        raise KoyoriProjectPackagingError(
            "KOYORI_PROJECT_PACKAGE_EXTERNAL_SNAPSHOT_IDS_ARRAY_REQUIRED"
        )
    normalized = sorted({_stable_text(value) for value in values if _stable_text(value)})
    return tuple(normalized)


@dataclass(frozen=True, slots=True)
class KoyoriProjectPackageAssetPlan:
    asset_id: str
    asset_kind: str
    ownership: str
    authority: str
    stable_identity: Mapping[str, Any]
    source_locator: str
    resolution_status: str
    resolution_reason: str
    exact_identity_verified: bool
    selected_roles: tuple[str, ...]
    runtime_reasons: tuple[str, ...]
    disposition: str
    package_relative_path: str
    content_digest: str = ""
    content_size: int = 0
    content_file_count: int = 0

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "stable_identity",
            MappingProxyType(
                json.loads(json.dumps(dict(self.stable_identity), allow_nan=False))
            ),
        )
        object.__setattr__(self, "selected_roles", tuple(sorted(self.selected_roles)))
        object.__setattr__(self, "runtime_reasons", tuple(sorted(self.runtime_reasons)))

    def to_dict(self) -> dict[str, Any]:
        return {
            "asset_id": self.asset_id,
            "asset_kind": self.asset_kind,
            "ownership": self.ownership,
            "authority": self.authority,
            "stable_identity": dict(self.stable_identity),
            "source_locator": self.source_locator,
            "resolution_status": self.resolution_status,
            "resolution_reason": self.resolution_reason,
            "exact_identity_verified": bool(self.exact_identity_verified),
            "selected_roles": list(self.selected_roles),
            "runtime_reasons": list(self.runtime_reasons),
            "disposition": self.disposition,
            "package_relative_path": self.package_relative_path,
            "content_digest": self.content_digest,
            "content_size": int(self.content_size),
            "content_file_count": int(self.content_file_count),
        }


@dataclass(frozen=True, slots=True)
class KoyoriProjectPackagePlan:
    source_manifest_path: str = field(repr=False)
    mode: str = PACKAGE_MODE_COMPLETE
    project_id: str = ""
    display_name: str = ""
    manifest_revision: int = 0
    index_revision: int = 0
    context_revision: int = 0
    source_hashes: Mapping[str, str] = field(default_factory=dict)
    snapshot_external_asset_ids: tuple[str, ...] = ()
    runtime_root_asset_ids: tuple[str, ...] = ()
    runtime_required_asset_ids: tuple[str, ...] = ()
    assets: tuple[KoyoriProjectPackageAssetPlan, ...] = ()
    relationships: tuple[Mapping[str, Any], ...] = ()
    blocking_reasons: tuple[str, ...] = ()
    plan_fingerprint: str = ""

    def __post_init__(self) -> None:
        if self.mode not in SUPPORTED_PACKAGE_MODES:
            raise KoyoriProjectPackagingError(
                f"KOYORI_PROJECT_PACKAGE_MODE_UNSUPPORTED:{self.mode}"
            )
        object.__setattr__(
            self, "source_hashes", MappingProxyType(dict(self.source_hashes))
        )
        object.__setattr__(
            self,
            "snapshot_external_asset_ids",
            tuple(sorted(self.snapshot_external_asset_ids)),
        )
        object.__setattr__(
            self, "runtime_root_asset_ids", tuple(sorted(self.runtime_root_asset_ids))
        )
        object.__setattr__(
            self,
            "runtime_required_asset_ids",
            tuple(sorted(self.runtime_required_asset_ids)),
        )
        object.__setattr__(
            self, "assets", tuple(sorted(self.assets, key=lambda item: item.asset_id))
        )
        normalized_relations = tuple(
            MappingProxyType(json.loads(json.dumps(dict(item), allow_nan=False)))
            for item in sorted(
                self.relationships,
                key=lambda item: _stable_text(dict(item).get("relationship_id")),
            )
        )
        object.__setattr__(self, "relationships", normalized_relations)
        object.__setattr__(
            self, "blocking_reasons", tuple(sorted(set(self.blocking_reasons)))
        )

    @property
    def ready(self) -> bool:
        return not self.blocking_reasons

    def _fingerprint_payload(self) -> dict[str, Any]:
        return {
            "schema": KOYORI_PROJECT_PACKAGE_SCHEMA,
            "contract": KOYORI_PROJECT_PACKAGE_CONTRACT,
            "format_version": KOYORI_PROJECT_PACKAGE_FORMAT_VERSION,
            "mode": self.mode,
            "project_id": self.project_id,
            "display_name": self.display_name,
            "manifest_revision": int(self.manifest_revision),
            "index_revision": int(self.index_revision),
            "context_revision": int(self.context_revision),
            "source_hashes": dict(self.source_hashes),
            "snapshot_external_asset_ids": list(self.snapshot_external_asset_ids),
            "runtime_root_asset_ids": list(self.runtime_root_asset_ids),
            "runtime_required_asset_ids": list(self.runtime_required_asset_ids),
            "assets": [item.to_dict() for item in self.assets],
            "relationships": [dict(item) for item in self.relationships],
            "blocking_reasons": list(self.blocking_reasons),
        }

    def computed_fingerprint(self) -> str:
        return _digest_bytes(_canonical_json_bytes(self._fingerprint_payload()))

    def to_dict(self) -> dict[str, Any]:
        payload = self._fingerprint_payload()
        payload["ready"] = self.ready
        payload["plan_fingerprint"] = self.plan_fingerprint or self.computed_fingerprint()
        return payload


@dataclass(frozen=True, slots=True)
class KoyoriProjectPackageReceipt:
    output_root: str
    package_manifest_path: str
    project_id: str
    mode: str
    plan_fingerprint: str
    package_fingerprint: str
    materialized_file_count: int
    source_truth_unchanged: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "output_root": self.output_root,
            "package_manifest_path": self.package_manifest_path,
            "project_id": self.project_id,
            "mode": self.mode,
            "plan_fingerprint": self.plan_fingerprint,
            "package_fingerprint": self.package_fingerprint,
            "materialized_file_count": int(self.materialized_file_count),
            "source_truth_unchanged": bool(self.source_truth_unchanged),
        }


def _asset_locator_text(asset: KoyoriProjectAssetEntry) -> str:
    if asset.ownership == OWNERSHIP_INTERNAL:
        return asset.locator.relative_path
    return asset.locator.location_hint


def _runtime_asset_closure(
    index: Any,
    context: Any,
) -> tuple[tuple[str, ...], tuple[str, ...], dict[str, tuple[str, ...]]]:
    known = {asset.asset_id for asset in index.assets}
    reasons: dict[str, set[str]] = {}
    roots: set[str] = set()
    for role, asset_id in sorted(dict(context.selections).items()):
        if role not in _RUNTIME_CONTEXT_ROLES:
            continue
        if asset_id not in known:
            continue
        roots.add(asset_id)
        reasons.setdefault(asset_id, set()).add(f"context:{role}")

    required = set(roots)
    changed = True
    ordered_relationships = sorted(
        index.relationships, key=lambda item: item.relationship_id
    )
    while changed:
        changed = False
        for relation in ordered_relationships:
            if relation.relation_type not in _RUNTIME_DEPENDENCY_RELATIONS:
                continue
            if relation.source_asset_id not in required:
                continue
            if relation.target_asset_id not in required:
                required.add(relation.target_asset_id)
                changed = True
            reasons.setdefault(relation.target_asset_id, set()).add(
                f"relationship:{relation.relation_type}:{relation.relationship_id}"
            )
    frozen_reasons = {
        asset_id: tuple(sorted(values)) for asset_id, values in reasons.items()
    }
    return tuple(sorted(roots)), tuple(sorted(required)), frozen_reasons


def _external_snapshot_path(
    asset: KoyoriProjectAssetEntry,
    resolved_path: Path,
) -> str:
    filename = _safe_component(resolved_path.name)
    return (
        Path("external_snapshots") / _safe_component(asset.asset_id) / filename
    ).as_posix()


def build_project_package_plan(
    project_manifest_path: str | Path,
    *,
    mode: str,
    snapshot_external_asset_ids: Sequence[str] | None = None,
) -> KoyoriProjectPackagePlan:
    normalized_mode = _stable_text(mode).lower()
    if normalized_mode not in SUPPORTED_PACKAGE_MODES:
        raise KoyoriProjectPackagingError(
            f"KOYORI_PROJECT_PACKAGE_MODE_UNSUPPORTED:{normalized_mode}"
        )
    snapshot_ids = _normalize_asset_ids(snapshot_external_asset_ids)
    if normalized_mode == PACKAGE_MODE_LIGHTWEIGHT and snapshot_ids:
        raise KoyoriProjectPackagingError(
            "KOYORI_PROJECT_PACKAGE_LIGHTWEIGHT_EXTERNAL_SNAPSHOT_FORBIDDEN"
        )

    manifest_document = load_koyori_project_manifest(project_manifest_path)
    index_store = KoyoriProjectAssetIndexStore(manifest_document)
    index_document = index_store.load()
    context_store = KoyoriProjectContextStore(manifest_document)
    context = context_store.load()
    index = index_document.index
    resolver = KoyoriProjectAssetResolver(index_store)

    asset_by_id = {asset.asset_id: asset for asset in index.assets}
    unknown_snapshots = sorted(set(snapshot_ids) - set(asset_by_id))
    if unknown_snapshots:
        raise KoyoriProjectPackagingError(
            "KOYORI_PROJECT_PACKAGE_EXTERNAL_SNAPSHOT_ASSET_NOT_INDEXED:"
            + ",".join(unknown_snapshots)
        )
    internal_snapshot_requests = sorted(
        asset_id
        for asset_id in snapshot_ids
        if asset_by_id[asset_id].ownership != OWNERSHIP_EXTERNAL
    )
    if internal_snapshot_requests:
        raise KoyoriProjectPackagingError(
            "KOYORI_PROJECT_PACKAGE_EXTERNAL_SNAPSHOT_REQUIRES_EXTERNAL_ASSET:"
            + ",".join(internal_snapshot_requests)
        )

    role_by_asset: dict[str, list[str]] = {}
    for role, asset_id in sorted(dict(context.selections).items()):
        role_by_asset.setdefault(asset_id, []).append(role)

    runtime_roots: tuple[str, ...] = ()
    runtime_required: tuple[str, ...] = ()
    runtime_reasons: dict[str, tuple[str, ...]] = {}
    if normalized_mode == PACKAGE_MODE_RUNTIME:
        runtime_roots, runtime_required, runtime_reasons = _runtime_asset_closure(
            index, context
        )

    required_runtime_set = set(runtime_required)
    if normalized_mode == PACKAGE_MODE_RUNTIME:
        unused_snapshots = sorted(set(snapshot_ids) - required_runtime_set)
        if unused_snapshots:
            raise KoyoriProjectPackagingError(
                "KOYORI_PROJECT_PACKAGE_RUNTIME_SNAPSHOT_NOT_REQUIRED:"
                + ",".join(unused_snapshots)
            )

    blockers: list[str] = []
    if normalized_mode == PACKAGE_MODE_RUNTIME and not runtime_roots:
        blockers.append("RUNTIME_EXPORT_HAS_NO_PROJECT_RUNTIME_SELECTIONS")

    reserved_internal = {
        manifest_document.manifest_path.name,
        manifest_document.manifest.asset_index_relative_path,
        KOYORI_PROJECT_CONTEXT_FILENAME,
    }
    asset_plans: list[KoyoriProjectPackageAssetPlan] = []
    for asset in sorted(index.assets, key=lambda item: item.asset_id):
        resolution = resolver.resolve_asset(asset.asset_id)
        selected_roles = tuple(sorted(role_by_asset.get(asset.asset_id, ())))
        reasons = runtime_reasons.get(asset.asset_id, ())
        include_runtime = asset.asset_id in required_runtime_set
        content_digest = ""
        content_size = 0
        content_file_count = 0
        package_relative_path = ""

        if normalized_mode == PACKAGE_MODE_LIGHTWEIGHT:
            disposition = (
                DISPOSITION_DECLARE_INTERNAL
                if asset.ownership == OWNERSHIP_INTERNAL
                else DISPOSITION_REFERENCE_EXTERNAL
            )
        elif normalized_mode == PACKAGE_MODE_RUNTIME and not include_runtime:
            disposition = DISPOSITION_OMIT_NOT_RUNTIME
        elif asset.ownership == OWNERSHIP_INTERNAL:
            disposition = DISPOSITION_COPY_INTERNAL
            package_relative_path = (
                Path("project") / _safe_relative_path(asset.locator.relative_path)
            ).as_posix()
            if asset.locator.relative_path in reserved_internal:
                blockers.append(
                    f"INTERNAL_ASSET_LOCATOR_RESERVED:{asset.asset_id}:"
                    f"{asset.locator.relative_path}"
                )
            if resolution.status != RESOLUTION_RESOLVED or not resolution.resolved_path:
                prefix = (
                    "RUNTIME"
                    if normalized_mode == PACKAGE_MODE_RUNTIME
                    else "COMPLETE"
                )
                blockers.append(
                    f"{prefix}_INTERNAL_ASSET_UNRESOLVED:"
                    f"{asset.asset_id}:{resolution.status}"
                )
            else:
                digest, size, file_count = _content_digest(
                    Path(resolution.resolved_path)
                )
                content_digest = digest
                content_size = size
                content_file_count = file_count
        else:
            if asset.asset_id in snapshot_ids:
                disposition = DISPOSITION_SNAPSHOT_EXTERNAL
                expected_sha = _stable_text(dict(asset.fingerprint).get("sha256"))
                resolved_path = (
                    Path(resolution.resolved_path)
                    if resolution.resolved_path
                    else None
                )
                if (
                    resolution.status != RESOLUTION_RESOLVED
                    or not resolution.exact_identity_verified
                    or not expected_sha
                    or resolved_path is None
                    or not resolved_path.is_file()
                ):
                    blockers.append(
                        f"EXTERNAL_SNAPSHOT_NOT_EXACT_SHA256_FILE:"
                        f"{asset.asset_id}:{resolution.status}"
                    )
                else:
                    package_relative_path = _external_snapshot_path(
                        asset, resolved_path
                    )
                    digest, size, file_count = _content_digest(resolved_path)
                    content_digest = digest
                    content_size = size
                    content_file_count = file_count
            else:
                disposition = DISPOSITION_REFERENCE_EXTERNAL
                if normalized_mode == PACKAGE_MODE_RUNTIME and include_runtime:
                    if resolution.status != RESOLUTION_RESOLVED:
                        blockers.append(
                            f"RUNTIME_EXTERNAL_DEPENDENCY_UNRESOLVED:"
                            f"{asset.asset_id}:{resolution.status}"
                        )

        asset_plans.append(
            KoyoriProjectPackageAssetPlan(
                asset_id=asset.asset_id,
                asset_kind=asset.asset_kind,
                ownership=asset.ownership,
                authority=asset.authority,
                stable_identity=asset.stable_identity.to_dict(),
                source_locator=_asset_locator_text(asset),
                resolution_status=resolution.status,
                resolution_reason=resolution.reason,
                exact_identity_verified=resolution.exact_identity_verified,
                selected_roles=selected_roles,
                runtime_reasons=reasons,
                disposition=disposition,
                package_relative_path=package_relative_path,
                content_digest=content_digest,
                content_size=content_size,
                content_file_count=content_file_count,
            )
        )

    if normalized_mode == PACKAGE_MODE_RUNTIME:
        relationship_payloads = tuple(
            relation.to_dict()
            for relation in index.relationships
            if relation.source_asset_id in required_runtime_set
            and relation.target_asset_id in required_runtime_set
            and relation.relation_type in _RUNTIME_DEPENDENCY_RELATIONS
        )
    else:
        relationship_payloads = tuple(
            relation.to_dict() for relation in index.relationships
        )

    plan = KoyoriProjectPackagePlan(
        source_manifest_path=manifest_document.manifest_path.as_posix(),
        mode=normalized_mode,
        project_id=manifest_document.manifest.project_id,
        display_name=manifest_document.manifest.display_name,
        manifest_revision=manifest_document.manifest.manifest_revision,
        index_revision=index.index_revision,
        context_revision=context.context_revision,
        source_hashes=_core_source_hashes(
            manifest_document, index_store, context_store
        ),
        snapshot_external_asset_ids=snapshot_ids,
        runtime_root_asset_ids=runtime_roots,
        runtime_required_asset_ids=runtime_required,
        assets=tuple(asset_plans),
        relationships=relationship_payloads,
        blocking_reasons=tuple(blockers),
    )
    return KoyoriProjectPackagePlan(
        source_manifest_path=plan.source_manifest_path,
        mode=plan.mode,
        project_id=plan.project_id,
        display_name=plan.display_name,
        manifest_revision=plan.manifest_revision,
        index_revision=plan.index_revision,
        context_revision=plan.context_revision,
        source_hashes=plan.source_hashes,
        snapshot_external_asset_ids=plan.snapshot_external_asset_ids,
        runtime_root_asset_ids=plan.runtime_root_asset_ids,
        runtime_required_asset_ids=plan.runtime_required_asset_ids,
        assets=plan.assets,
        relationships=plan.relationships,
        blocking_reasons=plan.blocking_reasons,
        plan_fingerprint=plan.computed_fingerprint(),
    )


def _ensure_plan_current(
    plan: KoyoriProjectPackagePlan,
) -> KoyoriProjectPackagePlan:
    current = build_project_package_plan(
        plan.source_manifest_path,
        mode=plan.mode,
        snapshot_external_asset_ids=plan.snapshot_external_asset_ids,
    )
    if current.plan_fingerprint != plan.plan_fingerprint:
        raise KoyoriProjectPackagingError(
            "KOYORI_PROJECT_PACKAGE_SOURCE_CHANGED_AFTER_PLAN"
        )
    return current


def _copy_one_file(
    source: Path,
    staging_root: Path,
    relative_destination: Path,
    *,
    category: str,
    asset_id: str,
    records: dict[str, dict[str, Any]],
) -> None:
    destination_relative = _safe_relative_path(relative_destination.as_posix())
    destination = staging_root / destination_relative
    destination.parent.mkdir(parents=True, exist_ok=True)
    source_sha = _file_digest(source)
    size = int(source.stat().st_size)
    key = destination_relative.as_posix()
    if destination.exists():
        if not destination.is_file() or _file_digest(destination) != source_sha:
            raise KoyoriProjectPackagingError(
                f"KOYORI_PROJECT_PACKAGE_DESTINATION_CONFLICT:{key}"
            )
    else:
        shutil.copyfile(source, destination)
    record = records.get(key)
    if record is None:
        records[key] = {
            "path": key,
            "sha256": source_sha,
            "size": size,
            "category": category,
            "asset_ids": [asset_id] if asset_id else [],
        }
        return
    if record["sha256"] != source_sha or int(record["size"]) != size:
        raise KoyoriProjectPackagingError(
            f"KOYORI_PROJECT_PACKAGE_DESTINATION_CONFLICT:{key}"
        )
    if asset_id and asset_id not in record["asset_ids"]:
        record["asset_ids"].append(asset_id)
        record["asset_ids"].sort()


def _copy_internal_asset(
    source: Path,
    destination_base: Path,
    staging_root: Path,
    *,
    asset_id: str,
    records: dict[str, dict[str, Any]],
) -> None:
    if source.is_file():
        _copy_one_file(
            source,
            staging_root,
            destination_base,
            category="internal_asset",
            asset_id=asset_id,
            records=records,
        )
        return
    if not source.is_dir():
        raise KoyoriProjectPackagingError(
            f"KOYORI_PROJECT_PACKAGE_INTERNAL_SOURCE_MISSING:"
            f"{asset_id}:{source}"
        )
    (staging_root / destination_base).mkdir(parents=True, exist_ok=True)
    for relative, source_file in _iter_regular_files(source):
        _copy_one_file(
            source_file,
            staging_root,
            destination_base / relative,
            category="internal_asset",
            asset_id=asset_id,
            records=records,
        )


def export_project_package(
    plan: KoyoriProjectPackagePlan,
    output_root: str | Path,
) -> KoyoriProjectPackageReceipt:
    if not isinstance(plan, KoyoriProjectPackagePlan):
        raise KoyoriProjectPackagingError(
            "KOYORI_PROJECT_PACKAGE_PLAN_REQUIRED"
        )
    if not plan.ready:
        raise KoyoriProjectPackagingError(
            "KOYORI_PROJECT_PACKAGE_PLAN_BLOCKED:"
            + "|".join(plan.blocking_reasons)
        )
    output = Path(output_root).expanduser().resolve(strict=False)
    if output.exists():
        raise KoyoriProjectPackagingError(
            f"KOYORI_PROJECT_PACKAGE_OUTPUT_ALREADY_EXISTS:{output}"
        )
    output.parent.mkdir(parents=True, exist_ok=True)

    current = _ensure_plan_current(plan)
    manifest_document = load_koyori_project_manifest(
        current.source_manifest_path
    )
    index_store = KoyoriProjectAssetIndexStore(manifest_document)
    index = index_store.load().index
    context_store = KoyoriProjectContextStore(manifest_document)
    context_store.load()
    resolver = KoyoriProjectAssetResolver(index_store)
    asset_by_id = {asset.asset_id: asset for asset in index.assets}

    staging = Path(
        tempfile.mkdtemp(
            prefix=f".{output.name}.staging.",
            dir=output.parent,
        )
    )
    records: dict[str, dict[str, Any]] = {}
    try:
        _copy_one_file(
            manifest_document.manifest_path,
            staging,
            Path("project") / manifest_document.manifest_path.name,
            category="project_metadata",
            asset_id="",
            records=records,
        )
        _copy_one_file(
            index_store.path,
            staging,
            Path("project")
            / manifest_document.manifest.asset_index_relative_path,
            category="project_metadata",
            asset_id="",
            records=records,
        )
        _copy_one_file(
            context_store.path,
            staging,
            Path("project") / KOYORI_PROJECT_CONTEXT_FILENAME,
            category="project_metadata",
            asset_id="",
            records=records,
        )

        for asset_plan in current.assets:
            if asset_plan.disposition not in {
                DISPOSITION_COPY_INTERNAL,
                DISPOSITION_SNAPSHOT_EXTERNAL,
            }:
                continue
            asset = asset_by_id[asset_plan.asset_id]
            resolution = resolver.resolve_asset(asset.asset_id)
            if (
                resolution.status != RESOLUTION_RESOLVED
                or not resolution.resolved_path
            ):
                raise KoyoriProjectPackagingError(
                    f"KOYORI_PROJECT_PACKAGE_SOURCE_BECAME_UNRESOLVED:"
                    f"{asset.asset_id}:{resolution.status}"
                )
            source = Path(resolution.resolved_path)
            digest, size, file_count = _content_digest(source)
            if (
                digest != asset_plan.content_digest
                or size != asset_plan.content_size
                or file_count != asset_plan.content_file_count
            ):
                raise KoyoriProjectPackagingError(
                    f"KOYORI_PROJECT_PACKAGE_SOURCE_CONTENT_CHANGED:"
                    f"{asset.asset_id}"
                )
            destination = _safe_relative_path(
                asset_plan.package_relative_path
            )
            if asset_plan.disposition == DISPOSITION_COPY_INTERNAL:
                _copy_internal_asset(
                    source,
                    destination,
                    staging,
                    asset_id=asset.asset_id,
                    records=records,
                )
            else:
                if not source.is_file():
                    raise KoyoriProjectPackagingError(
                        f"KOYORI_PROJECT_PACKAGE_EXTERNAL_SNAPSHOT_FILE_REQUIRED:"
                        f"{asset.asset_id}"
                    )
                _copy_one_file(
                    source,
                    staging,
                    destination,
                    category="external_snapshot",
                    asset_id=asset.asset_id,
                    records=records,
                )

        after = _ensure_plan_current(current)
        source_truth_unchanged = (
            after.plan_fingerprint == current.plan_fingerprint
        )
        if not source_truth_unchanged:
            raise KoyoriProjectPackagingError(
                "KOYORI_PROJECT_PACKAGE_SOURCE_CHANGED_DURING_EXPORT"
            )

        materialized_files = [records[key] for key in sorted(records)]
        manifest_payload = {
            "schema": KOYORI_PROJECT_PACKAGE_SCHEMA,
            "contract": KOYORI_PROJECT_PACKAGE_CONTRACT,
            "format_version": KOYORI_PROJECT_PACKAGE_FORMAT_VERSION,
            "project_id": current.project_id,
            "display_name": current.display_name,
            "mode": current.mode,
            "plan_fingerprint": current.plan_fingerprint,
            "source_revisions": {
                "manifest_revision": current.manifest_revision,
                "index_revision": current.index_revision,
                "context_revision": current.context_revision,
            },
            "source_hashes": dict(current.source_hashes),
            "snapshot_external_asset_ids": list(
                current.snapshot_external_asset_ids
            ),
            "runtime_root_asset_ids": list(
                current.runtime_root_asset_ids
            ),
            "runtime_required_asset_ids": list(
                current.runtime_required_asset_ids
            ),
            "assets": [item.to_dict() for item in current.assets],
            "relationships": [
                dict(item) for item in current.relationships
            ],
            "materialized_files": materialized_files,
            "source_truth_unchanged": True,
            "authority": project_packaging_authority_facts(),
        }
        package_fingerprint = _digest_bytes(
            _canonical_json_bytes(manifest_payload)
        )
        manifest_payload["package_fingerprint"] = package_fingerprint
        manifest_text = (
            json.dumps(
                manifest_payload,
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
                allow_nan=False,
            )
            + "\n"
        )
        (staging / KOYORI_PROJECT_PACKAGE_MANIFEST_FILENAME).write_text(
            manifest_text,
            encoding="utf-8",
            newline="\n",
        )
        os.replace(staging, output)
        return KoyoriProjectPackageReceipt(
            output_root=output.as_posix(),
            package_manifest_path=(
                output / KOYORI_PROJECT_PACKAGE_MANIFEST_FILENAME
            ).as_posix(),
            project_id=current.project_id,
            mode=current.mode,
            plan_fingerprint=current.plan_fingerprint,
            package_fingerprint=package_fingerprint,
            materialized_file_count=len(materialized_files),
            source_truth_unchanged=True,
        )
    except Exception:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
        raise


def inspect_project_package(
    package_root: str | Path,
) -> dict[str, Any]:
    root = Path(package_root).expanduser().resolve(strict=False)
    manifest_path = root / KOYORI_PROJECT_PACKAGE_MANIFEST_FILENAME
    try:
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise KoyoriProjectPackagingError(
            f"KOYORI_PROJECT_PACKAGE_MANIFEST_READ_FAILED:"
            f"{type(exc).__name__}:{exc}"
        ) from exc
    if not isinstance(payload, dict):
        raise KoyoriProjectPackagingError(
            "KOYORI_PROJECT_PACKAGE_MANIFEST_OBJECT_REQUIRED"
        )
    if payload.get("schema") != KOYORI_PROJECT_PACKAGE_SCHEMA:
        raise KoyoriProjectPackagingError(
            "KOYORI_PROJECT_PACKAGE_SCHEMA_UNSUPPORTED"
        )
    if payload.get("contract") != KOYORI_PROJECT_PACKAGE_CONTRACT:
        raise KoyoriProjectPackagingError(
            "KOYORI_PROJECT_PACKAGE_CONTRACT_UNSUPPORTED"
        )
    if payload.get("format_version") != KOYORI_PROJECT_PACKAGE_FORMAT_VERSION:
        raise KoyoriProjectPackagingError(
            "KOYORI_PROJECT_PACKAGE_FORMAT_UNSUPPORTED"
        )
    package_fingerprint = _stable_text(
        payload.get("package_fingerprint")
    )
    if not package_fingerprint:
        raise KoyoriProjectPackagingError(
            "KOYORI_PROJECT_PACKAGE_FINGERPRINT_REQUIRED"
        )
    fingerprint_payload = dict(payload)
    fingerprint_payload.pop("package_fingerprint", None)
    if (
        _digest_bytes(_canonical_json_bytes(fingerprint_payload))
        != package_fingerprint
    ):
        raise KoyoriProjectPackagingError(
            "KOYORI_PROJECT_PACKAGE_FINGERPRINT_MISMATCH"
        )

    records = payload.get("materialized_files")
    if not isinstance(records, list):
        raise KoyoriProjectPackagingError(
            "KOYORI_PROJECT_PACKAGE_FILE_LIST_REQUIRED"
        )
    declared: set[str] = set()
    for item in records:
        if not isinstance(item, dict):
            raise KoyoriProjectPackagingError(
                "KOYORI_PROJECT_PACKAGE_FILE_RECORD_INVALID"
            )
        relative = _safe_relative_path(_stable_text(item.get("path")))
        relative_text = relative.as_posix()
        if relative_text in declared:
            raise KoyoriProjectPackagingError(
                f"KOYORI_PROJECT_PACKAGE_FILE_DUPLICATE:{relative_text}"
            )
        declared.add(relative_text)
        path = root / relative
        if not path.is_file():
            raise KoyoriProjectPackagingError(
                f"KOYORI_PROJECT_PACKAGE_FILE_MISSING:{relative_text}"
            )
        if _file_digest(path) != _stable_text(item.get("sha256")):
            raise KoyoriProjectPackagingError(
                f"KOYORI_PROJECT_PACKAGE_FILE_HASH_MISMATCH:{relative_text}"
            )
        if int(path.stat().st_size) != int(item.get("size", -1)):
            raise KoyoriProjectPackagingError(
                f"KOYORI_PROJECT_PACKAGE_FILE_SIZE_MISMATCH:{relative_text}"
            )

    actual = {
        path.relative_to(root).as_posix()
        for path in root.rglob("*")
        if path.is_file()
    }
    expected = declared | {KOYORI_PROJECT_PACKAGE_MANIFEST_FILENAME}
    if actual != expected:
        extra = sorted(actual - expected)
        missing = sorted(expected - actual)
        raise KoyoriProjectPackagingError(
            "KOYORI_PROJECT_PACKAGE_FILE_SET_MISMATCH:"
            f"extra={','.join(extra)}:missing={','.join(missing)}"
        )
    return {
        "ok": True,
        "schema": KOYORI_PROJECT_PACKAGE_SCHEMA,
        "project_id": _stable_text(payload.get("project_id")),
        "mode": _stable_text(payload.get("mode")),
        "plan_fingerprint": _stable_text(
            payload.get("plan_fingerprint")
        ),
        "package_fingerprint": package_fingerprint,
        "materialized_file_count": len(records),
        "source_truth_unchanged": bool(
            payload.get("source_truth_unchanged")
        ),
    }


def project_packaging_authority_facts() -> dict[str, bool]:
    return {
        "data_only_projection": True,
        "package_plan_projection_authority": True,
        "package_output_materialization_authority": True,
        "external_snapshot_requires_explicit_policy": True,
        "external_snapshot_requires_exact_sha256_file": True,
        "source_project_mutation_authority": False,
        "project_store_authority": False,
        "resource_store_authority": False,
        "domain_asset_semantic_authority": False,
        "asset_index_mutation_authority": False,
        "project_context_mutation_authority": False,
        "asset_relink_authority": False,
        "runner_authority": False,
        "runtime_plan_compile_authority": False,
        "runtime_execution_authority": False,
        "capture_authority": False,
        "input_authority": False,
        "input_ownership_authority": False,
        "model_approval_authority": False,
        "runtime_model_admission_authority": False,
        "learned_capability_promotion_authority": False,
        "window_runtime_lease_authority": False,
        "automatic_backend_selection": False,
        "silent_external_absorption": False,
        "silent_fallback": False,
    }


__all__ = [
    "DISPOSITION_COPY_INTERNAL",
    "DISPOSITION_DECLARE_INTERNAL",
    "DISPOSITION_OMIT_NOT_RUNTIME",
    "DISPOSITION_REFERENCE_EXTERNAL",
    "DISPOSITION_SNAPSHOT_EXTERNAL",
    "KOYORI_PROJECT_PACKAGE_CONTRACT",
    "KOYORI_PROJECT_PACKAGE_FORMAT_VERSION",
    "KOYORI_PROJECT_PACKAGE_MANIFEST_FILENAME",
    "KOYORI_PROJECT_PACKAGE_SCHEMA",
    "KoyoriProjectPackageAssetPlan",
    "KoyoriProjectPackagePlan",
    "KoyoriProjectPackageReceipt",
    "KoyoriProjectPackagingError",
    "PACKAGE_MODE_COMPLETE",
    "PACKAGE_MODE_LIGHTWEIGHT",
    "PACKAGE_MODE_RUNTIME",
    "SUPPORTED_PACKAGE_MODES",
    "build_project_package_plan",
    "export_project_package",
    "inspect_project_package",
    "project_packaging_authority_facts",
]
