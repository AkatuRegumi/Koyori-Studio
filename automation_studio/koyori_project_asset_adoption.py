from __future__ import annotations

"""PJF9 explicit Project asset adoption bridge.

The domain stores remain authoritative.  This module performs only the Project
bookkeeping that a normal user expects after explicitly choosing/creating a
domain asset: index the already-existing asset in PJF2, then select it for one
PJF5 Project Context role.

It does not create or edit AnnotationProject/Blueprint/WindowTarget payloads,
does not approve models, does not repair moved assets, and owns no runtime
execution authority.
"""

from dataclasses import dataclass, replace
from hashlib import sha256
import json
from pathlib import Path
from typing import Any, Mapping

from automation_studio.blueprint_v2.serializer import load_blueprint_v2
from automation_studio.koyori_project_asset_index import (
    KoyoriProjectAssetEntry,
    KoyoriProjectAssetIndexStore,
    KoyoriProjectAssetLocator,
    KoyoriProjectStableIdentity,
    OWNERSHIP_EXTERNAL,
    OWNERSHIP_INTERNAL,
)
from automation_studio.koyori_project_context import (
    KoyoriProjectContextStore,
    ROLE_GAMEPLAY_BLUEPRINT,
    ROLE_MODEL_RESOURCE,
    ROLE_OBSERVATION_BLUEPRINT,
    ROLE_TRAINING_DATASET,
    ROLE_WINDOW_TARGET,
)
from automation_studio.koyori_project_manifest import load_koyori_project_manifest
from automation_studio.model_resource_review_product import (
    inspect_model_resource_review_context,
)
from automation_studio.project_editing_identity import project_uid
from automation_studio.product_window_target_binding import (
    WindowTargetProfile,
    load_window_target_profile_descriptor,
)
from automation_studio.training_dataset_project import AnnotationProjectStore
from automation_studio.window_target_profile_repository import (
    default_window_target_profile_path,
    WindowTargetProfileRepository,
)


PROJECT_ASSET_ADOPTION_SCHEMA = "koyori_project_asset_adoption_v0_1"
PROJECT_ASSET_ADOPTION_CONTRACT = (
    "explicit_existing_domain_asset_to_pjf2_index_and_pjf5_role_selection_only_"
    "domain_store_remains_truth_no_payload_edit_no_relink_no_runtimeplan_no_runner_"
    "no_capture_no_input_no_model_approval_no_learning_promotion_v0_1"
)


class KoyoriProjectAssetAdoptionError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class KoyoriProjectAssetAdoptionResult:
    project_id: str
    role: str
    asset_id: str
    asset_kind: str
    ownership: str
    locator: Mapping[str, Any]
    asset_added: bool
    selection_changed: bool
    index_revision: int
    context_revision: int
    schema: str = PROJECT_ASSET_ADOPTION_SCHEMA
    contract: str = PROJECT_ASSET_ADOPTION_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "project_id": self.project_id,
            "role": self.role,
            "asset_id": self.asset_id,
            "asset_kind": self.asset_kind,
            "ownership": self.ownership,
            "locator": dict(self.locator),
            "asset_added": bool(self.asset_added),
            "selection_changed": bool(self.selection_changed),
            "index_revision": int(self.index_revision),
            "context_revision": int(self.context_revision),
            "domain_payload_mutated": False,
            "runtime_mutated": False,
        }


def _canonical_json(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def _file_sha256(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return "sha256:" + digest.hexdigest()


def _asset_id(asset_kind: str, identity: KoyoriProjectStableIdentity) -> str:
    basis = {
        "asset_kind": asset_kind,
        "stable_identity": identity.to_dict(),
    }
    digest = sha256(_canonical_json(basis)).hexdigest()[:24]
    return f"asset.{asset_kind}.{digest}"


def _locator_for_path(
    *,
    project_root: Path,
    path: Path,
    repository_hint: str,
) -> tuple[str, KoyoriProjectAssetLocator]:
    resolved = path.expanduser().resolve(strict=False)
    root = project_root.resolve(strict=False)
    try:
        relative = resolved.relative_to(root)
    except ValueError:
        return (
            OWNERSHIP_EXTERNAL,
            KoyoriProjectAssetLocator(
                ownership=OWNERSHIP_EXTERNAL,
                location_hint=resolved.as_posix(),
                repository_hint=repository_hint,
            ),
        )
    return (
        OWNERSHIP_INTERNAL,
        KoyoriProjectAssetLocator(
            ownership=OWNERSHIP_INTERNAL,
            relative_path=relative.as_posix(),
        ),
    )


def _same_identity(
    left: KoyoriProjectStableIdentity,
    right: KoyoriProjectStableIdentity,
) -> bool:
    return left.to_dict() == right.to_dict()


def _same_locator_position(left: KoyoriProjectAssetEntry, right: KoyoriProjectAssetEntry) -> bool:
    """repository_hint is discovery metadata, never a new location/authority.

    Preserve every other locator field and the internal/external ownership fence.
    Do not infer aliases, relocated files, matching names, or remote identities.
    """
    if left.ownership != right.ownership:
        return False
    original = left.locator.to_dict()
    proposed = right.locator.to_dict()
    original.pop("repository_hint", None)
    proposed.pop("repository_hint", None)
    return original == proposed


def _adopt_entry(
    project_manifest_path: str | Path,
    *,
    role: str,
    entry: KoyoriProjectAssetEntry,
    replace_selection: bool = False,
    expected_index_revision: int | None = None,
    expected_context_revision: int | None = None,
    register_only: bool = False,
) -> KoyoriProjectAssetAdoptionResult:
    manifest = load_koyori_project_manifest(project_manifest_path)
    index_store = KoyoriProjectAssetIndexStore(manifest)
    context_store = KoyoriProjectContextStore(manifest)

    index_document = index_store.load()
    if expected_index_revision is not None and index_document.index.index_revision != expected_index_revision:
        raise KoyoriProjectAssetAdoptionError("KOYORI_PROJECT_BLUEPRINT_PREVIEW_CHANGED")
    if expected_context_revision is not None and context_store.load().context_revision != expected_context_revision:
        raise KoyoriProjectAssetAdoptionError("KOYORI_PROJECT_BLUEPRINT_PREVIEW_CHANGED")
    matches = [
        item
        for item in index_document.index.assets
        if item.asset_kind == entry.asset_kind
        and _same_identity(item.stable_identity, entry.stable_identity)
    ]
    if len(matches) > 1:
        raise KoyoriProjectAssetAdoptionError(
            "KOYORI_PROJECT_ADOPTION_IDENTITY_AMBIGUOUS"
        )

    asset_added = False
    if matches:
        selected_entry = matches[0]
        if selected_entry.authority != entry.authority:
            raise KoyoriProjectAssetAdoptionError("KOYORI_PROJECT_ADOPTION_SOURCE_AUTHORITY_CONFLICT")
        if not _same_locator_position(selected_entry, entry):
            raise KoyoriProjectAssetAdoptionError(
                "KOYORI_PROJECT_ADOPTION_EXISTING_IDENTITY_LOCATOR_CHANGED_USE_RELINK"
            )
        if (selected_entry.locator.to_dict() != entry.locator.to_dict()
                and dict(selected_entry.fingerprint) != dict(entry.fingerprint)):
            raise KoyoriProjectAssetAdoptionError("KOYORI_PROJECT_ADOPTION_CONTENT_CHANGED_USE_CONFIRMATION")
        if entry.asset_kind == "saved_blueprint" and dict(selected_entry.fingerprint) != dict(entry.fingerprint):
            raise KoyoriProjectAssetAdoptionError(
                "KOYORI_PROJECT_ADOPTION_CONTENT_CHANGED_USE_CONFIRMATION"
            )
        asset_id = selected_entry.asset_id
    else:
        selected_entry = entry
        if any(item.asset_id == entry.asset_id for item in index_document.index.assets):
            raise KoyoriProjectAssetAdoptionError(
                "KOYORI_PROJECT_ADOPTION_ASSET_ID_COLLISION"
            )
        index_document = index_store.add_asset(
            entry,
            expected_revision=index_document.index.index_revision,
        )
        asset_added = True
        asset_id = entry.asset_id

    context = context_store.load()
    if expected_context_revision is not None and context.context_revision != expected_context_revision:
        raise KoyoriProjectAssetAdoptionError("KOYORI_PROJECT_BLUEPRINT_PREVIEW_CHANGED")
    current_asset_id = str(context.selections.get(role, "") or "")
    selection_changed = False
    if register_only or current_asset_id == asset_id:
        pass
    elif current_asset_id and not replace_selection:
        raise KoyoriProjectAssetAdoptionError(
            "KOYORI_PROJECT_ADOPTION_ROLE_ALREADY_SELECTED:"
            f"role={role}:current={current_asset_id}:candidate={asset_id}"
        )
    else:
        context = context_store.set_selection(
            role,
            asset_id,
            expected_revision=context.context_revision,
        )
        selection_changed = True

    final_index = index_store.load().index
    return KoyoriProjectAssetAdoptionResult(
        project_id=manifest.manifest.project_id,
        role=role,
        asset_id=asset_id,
        asset_kind=entry.asset_kind,
        ownership=selected_entry.ownership,
        locator=selected_entry.locator.to_dict(),
        asset_added=asset_added,
        selection_changed=selection_changed,
        index_revision=final_index.index_revision,
        context_revision=context.context_revision,
    )


def adopt_annotation_project(
    project_manifest_path: str | Path,
    annotation_project_root: str | Path,
    *,
    replace_selection: bool = False,
) -> KoyoriProjectAssetAdoptionResult:
    manifest = load_koyori_project_manifest(project_manifest_path)
    root = Path(annotation_project_root).expanduser().resolve(strict=False)
    project = AnnotationProjectStore(root).load(verify_frame_files=True)
    identity = KoyoriProjectStableIdentity(
        identity_type="annotation_project",
        identity={"project_id": project.project_id},
    )
    ownership, locator = _locator_for_path(
        project_root=manifest.project_root,
        path=root,
        repository_hint="annotation_project_store",
    )
    entry = KoyoriProjectAssetEntry(
        asset_id=_asset_id("annotation_project", identity),
        asset_kind="annotation_project",
        ownership=ownership,
        stable_identity=identity,
        locator=locator,
        fingerprint={},
        authority="annotation_project_manifest",
        display_name=project.display_name,
        tags=("training", "dataset"),
    )
    return _adopt_entry(
        manifest.manifest_path,
        role=ROLE_TRAINING_DATASET,
        entry=entry,
        replace_selection=replace_selection,
    )


def adopt_approved_model_resource_blueprint(
    project_manifest_path: str | Path,
    blueprint_path: str | Path,
    *,
    model_resource_id: str = "",
    replace_selection: bool = False,
) -> KoyoriProjectAssetAdoptionResult:
    manifest = load_koyori_project_manifest(project_manifest_path)
    source = Path(blueprint_path).expanduser().resolve(strict=False)
    review = inspect_model_resource_review_context(
        source,
        model_resource_id=model_resource_id,
    )
    if str(review.get("approval_status", "") or "") != "approved":
        raise KoyoriProjectAssetAdoptionError(
            "KOYORI_PROJECT_ADOPTION_MODEL_NOT_APPROVED"
        )
    identity = KoyoriProjectStableIdentity(
        identity_type="model_resource",
        identity={
            "model_resource_id": str(review.get("model_resource_id", "") or ""),
            "resource_revision": str(review.get("resource_revision", "") or ""),
            "artifact_sha256": str(review.get("artifact_sha256", "") or ""),
        },
    )
    ownership, locator = _locator_for_path(
        project_root=manifest.project_root,
        path=source,
        repository_hint="model_resource_review_product",
    )
    entry = KoyoriProjectAssetEntry(
        asset_id=_asset_id("saved_blueprint", identity),
        asset_kind="saved_blueprint",
        ownership=ownership,
        stable_identity=identity,
        locator=locator,
        fingerprint={"sha256": _file_sha256(source)},
        authority="model_resource_review_product",
        display_name=str(review.get("model_resource_id", "") or source.stem),
        tags=("model", "approved"),
    )
    return _adopt_entry(
        manifest.manifest_path,
        role=ROLE_MODEL_RESOURCE,
        entry=entry,
        replace_selection=replace_selection,
    )


def _saved_blueprint_identity(
    path: Path,
    *,
    allow_vision_identity: bool,
) -> KoyoriProjectStableIdentity:
    project = load_blueprint_v2(path)
    uid = project_uid(project)
    if uid:
        return KoyoriProjectStableIdentity(
            identity_type="blueprint_project_uid",
            identity={"project_uid": uid},
        )
    if allow_vision_identity:
        meta = dict(getattr(project, "meta", {}) or {})
        vision = meta.get("vision_model_deployment", {})
        vision = dict(vision) if isinstance(vision, Mapping) else {}
        identity_hash = str(vision.get("identity_hash", "") or "").strip()
        if identity_hash:
            return KoyoriProjectStableIdentity(
                identity_type="vision_observation_blueprint",
                identity={"identity_hash": identity_hash},
            )
    raise KoyoriProjectAssetAdoptionError(
        "KOYORI_PROJECT_ADOPTION_SAVED_BLUEPRINT_STABLE_IDENTITY_MISSING"
    )


def _saved_blueprint_entry(manifest, source: Path, *, role: str, allow_vision_identity: bool) -> KoyoriProjectAssetEntry:
    if not source.is_file():
        raise KoyoriProjectAssetAdoptionError(
            f"KOYORI_PROJECT_ADOPTION_BLUEPRINT_NOT_FOUND:{source}"
        )
    identity = _saved_blueprint_identity(
        source,
        allow_vision_identity=allow_vision_identity,
    )
    ownership, locator = _locator_for_path(
        project_root=manifest.project_root,
        path=source,
        repository_hint="saved_blueprint_v2",
    )
    return KoyoriProjectAssetEntry(
        asset_id=_asset_id("saved_blueprint", identity),
        asset_kind="saved_blueprint",
        ownership=ownership,
        stable_identity=identity,
        locator=locator,
        fingerprint={"sha256": _file_sha256(source)},
        authority="saved_blueprint_v2",
        display_name=str(getattr(load_blueprint_v2(source), "name", "") or source.stem),
        tags=(("observation",) if role == ROLE_OBSERVATION_BLUEPRINT else ("gameplay",)),
    )


def _adopt_saved_blueprint(
    project_manifest_path: str | Path,
    blueprint_path: str | Path,
    *,
    role: str,
    allow_vision_identity: bool,
    replace_selection: bool,
) -> KoyoriProjectAssetAdoptionResult:
    manifest = load_koyori_project_manifest(project_manifest_path)
    source = Path(blueprint_path).expanduser().resolve(strict=False)
    entry = _saved_blueprint_entry(manifest, source, role=role, allow_vision_identity=allow_vision_identity)
    return _adopt_entry(
        manifest.manifest_path,
        role=role,
        entry=entry,
        replace_selection=replace_selection,
    )


@dataclass(frozen=True, slots=True)
class ProjectBlueprintAuthoringPreview:
    """A bounded confirmation value, never a persisted asset authority."""

    manifest_path: str
    project_id: str
    role: str
    context_revision: int
    index_revision: int
    selected_asset_id: str
    candidate_path: str
    candidate: KoyoriProjectAssetEntry
    previous_asset: KoyoriProjectAssetEntry | None
    action: str


def _blueprint_authoring_state(project_manifest_path: str | Path, role: str):
    if role not in (ROLE_GAMEPLAY_BLUEPRINT, ROLE_OBSERVATION_BLUEPRINT):
        raise KoyoriProjectAssetAdoptionError("KOYORI_PROJECT_BLUEPRINT_ROLE_REQUIRED")
    manifest = load_koyori_project_manifest(project_manifest_path)
    store = KoyoriProjectContextStore(manifest)
    context = store.load()
    index = store.asset_index_store.load().index
    selected = str(context.selections.get(role, "") or "")
    return manifest, store, context, index, selected


def _selected_blueprint_editor_path(store, index, selected: str) -> tuple[Path, KoyoriProjectAssetEntry]:
    from automation_studio.koyori_project_asset_resolution import KoyoriProjectAssetResolver

    asset = next((item for item in index.assets if item.asset_id == selected), None)
    if asset is None or asset.asset_kind != "saved_blueprint" or asset.authority != "saved_blueprint_v2":
        raise KoyoriProjectAssetAdoptionError("KOYORI_PROJECT_BLUEPRINT_SELECTION_REQUIRED")
    resolution = KoyoriProjectAssetResolver(store.asset_index_store).resolve_asset(selected)
    if not resolution.resolved_path or resolution.status not in ("RESOLVED", "DRIFTED"):
        raise KoyoriProjectAssetAdoptionError("KOYORI_PROJECT_BLUEPRINT_LOCATION_UNAVAILABLE")
    return Path(resolution.resolved_path).resolve(strict=False), asset


def resolve_project_blueprint_editor_path(project_manifest_path: str | Path, role: str) -> Path:
    """Admit same-identity authoring even when content needs repair, never execution."""
    _manifest, store, context, index, selected = _blueprint_authoring_state(project_manifest_path, role)
    try:
        path, asset = _selected_blueprint_editor_path(store, index, selected)
        identity = _saved_blueprint_identity(path, allow_vision_identity=role == ROLE_OBSERVATION_BLUEPRINT)
        if not _same_identity(identity, asset.stable_identity):
            raise KoyoriProjectAssetAdoptionError("KOYORI_PROJECT_BLUEPRINT_IDENTITY_CHANGED")
        if store.load() != context or store.asset_index_store.load().index != index:
            raise KoyoriProjectAssetAdoptionError("KOYORI_PROJECT_BLUEPRINT_PREVIEW_CHANGED")
        return path
    except (OSError, ValueError) as exc:
        raise KoyoriProjectAssetAdoptionError(f"KOYORI_PROJECT_BLUEPRINT_EDITOR_UNAVAILABLE:{exc}") from exc


def preview_project_blueprint_authoring(
    project_manifest_path: str | Path,
    role: str,
    candidate_path: str | Path | None = None,
) -> ProjectBlueprintAuthoringPreview:
    manifest, store, context, index, selected = _blueprint_authoring_state(project_manifest_path, role)
    try:
        if candidate_path is None:
            source, _asset = _selected_blueprint_editor_path(store, index, selected)
        else:
            source = Path(candidate_path).expanduser().resolve(strict=False)
        before_sha = _file_sha256(source)
        candidate = _saved_blueprint_entry(
            manifest, source, role=role, allow_vision_identity=role == ROLE_OBSERVATION_BLUEPRINT,
        )
        matches = [item for item in index.assets if item.asset_kind == "saved_blueprint"
                   and _same_identity(item.stable_identity, candidate.stable_identity)]
        if len(matches) > 1:
            raise KoyoriProjectAssetAdoptionError("KOYORI_PROJECT_ADOPTION_IDENTITY_AMBIGUOUS")
        previous = matches[0] if matches else None
        # An update of the selected file is not permission to replace its identity.
        if candidate_path is None and (previous is None or previous.asset_id != selected):
            raise KoyoriProjectAssetAdoptionError("KOYORI_PROJECT_BLUEPRINT_IDENTITY_CHANGED")
        if previous is not None:
            if previous.authority != "saved_blueprint_v2":
                raise KoyoriProjectAssetAdoptionError("KOYORI_PROJECT_BLUEPRINT_AUTHORITY_MISMATCH")
            if previous.locator != candidate.locator:
                raise KoyoriProjectAssetAdoptionError("KOYORI_PROJECT_ADOPTION_EXISTING_IDENTITY_LOCATOR_CHANGED_USE_RELINK")
            if not str(previous.fingerprint.get("sha256", "")):
                raise KoyoriProjectAssetAdoptionError("KOYORI_PROJECT_BLUEPRINT_PRIOR_FINGERPRINT_REQUIRED")
            candidate = replace(previous, fingerprint=candidate.fingerprint, display_name=candidate.display_name)
        from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
        compile_saved_blueprint_product(source)
        if before_sha != candidate.fingerprint["sha256"] or _file_sha256(source) != before_sha:
            raise KoyoriProjectAssetAdoptionError("KOYORI_PROJECT_BLUEPRINT_CANDIDATE_CHANGED")
        if store.load() != context or store.asset_index_store.load().index != index:
            raise KoyoriProjectAssetAdoptionError("KOYORI_PROJECT_BLUEPRINT_PREVIEW_CHANGED")
        action = "ADD" if previous is None else (
            "ACCEPT_CONTENT" if dict(previous.fingerprint) != dict(candidate.fingerprint)
            else "KEEP" if previous.asset_id == selected else "SELECT"
        )
        return ProjectBlueprintAuthoringPreview(
            manifest_path=manifest.manifest_path.resolve().as_posix(),
            project_id=manifest.manifest.project_id, role=role,
            context_revision=context.context_revision, index_revision=index.index_revision,
            selected_asset_id=selected, candidate_path=source.as_posix(),
            candidate=candidate, previous_asset=previous, action=action,
        )
    except Exception as exc:
        raise KoyoriProjectAssetAdoptionError(f"KOYORI_PROJECT_BLUEPRINT_PREVIEW_REJECTED:{exc}") from exc


def commit_project_blueprint_authoring(
    project_manifest_path: str | Path,
    role: str,
    *,
    confirmed_preview: ProjectBlueprintAuthoringPreview,
) -> KoyoriProjectAssetAdoptionResult:
    if not isinstance(confirmed_preview, ProjectBlueprintAuthoringPreview):
        raise KoyoriProjectAssetAdoptionError("KOYORI_PROJECT_BLUEPRINT_CONFIRMED_PREVIEW_REQUIRED")
    if confirmed_preview.manifest_path != Path(project_manifest_path).expanduser().resolve().as_posix() or confirmed_preview.role != role:
        raise KoyoriProjectAssetAdoptionError("KOYORI_PROJECT_BLUEPRINT_CONFIRMED_PREVIEW_OWNER_MISMATCH")
    fresh = preview_project_blueprint_authoring(project_manifest_path, role, confirmed_preview.candidate_path)
    if fresh != confirmed_preview:
        raise KoyoriProjectAssetAdoptionError("KOYORI_PROJECT_BLUEPRINT_CONFIRMED_PREVIEW_CHANGED")
    if fresh.action != "ACCEPT_CONTENT":
        return _adopt_entry(
            project_manifest_path, role=role, entry=fresh.candidate, replace_selection=True,
            expected_index_revision=fresh.index_revision, expected_context_revision=fresh.context_revision,
        )
    manifest, store, context, index, selected = _blueprint_authoring_state(project_manifest_path, role)
    if index.index_revision != fresh.index_revision or context.context_revision != fresh.context_revision:
        raise KoyoriProjectAssetAdoptionError("KOYORI_PROJECT_BLUEPRINT_PREVIEW_CHANGED")
    updated = replace(index, index_revision=index.index_revision + 1, assets=tuple(
        fresh.candidate if item.asset_id == fresh.candidate.asset_id else item for item in index.assets
    ))
    store.asset_index_store.compare_and_swap_write(updated, expected_revision=fresh.index_revision)
    selection_changed = selected != fresh.candidate.asset_id
    if selection_changed:
        context = store.set_selection(role, fresh.candidate.asset_id, expected_revision=fresh.context_revision)
    return KoyoriProjectAssetAdoptionResult(
        project_id=manifest.manifest.project_id, role=role, asset_id=fresh.candidate.asset_id,
        asset_kind=fresh.candidate.asset_kind, ownership=fresh.candidate.ownership,
        locator=fresh.candidate.locator.to_dict(), asset_added=False,
        selection_changed=selection_changed, index_revision=updated.index_revision,
        context_revision=context.context_revision,
    )


def register_observation_blueprint(
    project_manifest_path: str | Path, blueprint_path: str | Path,
) -> KoyoriProjectAssetAdoptionResult:
    """Register an inspected derivative before preparing its layers, without selection.

    Uses the same identity, locator, fingerprint and index CAS checks as adoption.
    A partial authoring attempt cannot replace the active Observation selection.
    """
    preview = preview_project_blueprint_authoring(project_manifest_path,
        ROLE_OBSERVATION_BLUEPRINT, blueprint_path)
    if preview.action == "ACCEPT_CONTENT":
        raise KoyoriProjectAssetAdoptionError("KOYORI_PROJECT_ADOPTION_CONTENT_CHANGED_USE_CONFIRMATION")
    return _adopt_entry(project_manifest_path, role=ROLE_OBSERVATION_BLUEPRINT,
        entry=preview.candidate, register_only=True,
        expected_index_revision=preview.index_revision,
        expected_context_revision=preview.context_revision)


def adopt_observation_blueprint(
    project_manifest_path: str | Path,
    blueprint_path: str | Path,
    *,
    replace_selection: bool = False,
) -> KoyoriProjectAssetAdoptionResult:
    return _adopt_saved_blueprint(
        project_manifest_path,
        blueprint_path,
        role=ROLE_OBSERVATION_BLUEPRINT,
        allow_vision_identity=True,
        replace_selection=replace_selection,
    )


def register_gameplay_blueprint_definition(
    project_manifest_path: str | Path,
    blueprint_path: str | Path,
) -> KoyoriProjectAssetAdoptionResult:
    """Explicitly index one saved canonical child; do not change the selected role.

    A canonical definition is validated by its published interface, not by
    pretending that it is a standalone root execution blueprint.
    """
    from automation_studio.canonical_authoring_contract import validate_blueprint_definition_document
    from automation_studio.nodes.builtin import default_registry

    manifest = load_koyori_project_manifest(project_manifest_path)
    source = Path(blueprint_path).expanduser().resolve(strict=False)
    definition = load_blueprint_v2(source)
    if definition.blueprint_interface is None:
        raise KoyoriProjectAssetAdoptionError("KOYORI_PROJECT_MODULE_CANONICAL_INTERFACE_REQUIRED")
    validate_blueprint_definition_document(
        definition, default_registry(), source_path=source,
    ).require_ok()
    entry = _saved_blueprint_entry(
        manifest, source, role=ROLE_GAMEPLAY_BLUEPRINT, allow_vision_identity=False,
    )
    return _adopt_entry(
        manifest.manifest_path, role=ROLE_GAMEPLAY_BLUEPRINT,
        entry=entry, register_only=True,
    )


def adopt_gameplay_blueprint(
    project_manifest_path: str | Path,
    blueprint_path: str | Path,
    *,
    replace_selection: bool = False,
) -> KoyoriProjectAssetAdoptionResult:
    return _adopt_saved_blueprint(
        project_manifest_path,
        blueprint_path,
        role=ROLE_GAMEPLAY_BLUEPRINT,
        allow_vision_identity=False,
        replace_selection=replace_selection,
    )


def adopt_window_target_profile(
    project_manifest_path: str | Path,
    profile: Mapping[str, Any],
    *,
    repository_path: str | Path | None = None,
    replace_selection: bool = False,
) -> KoyoriProjectAssetAdoptionResult:
    manifest = load_koyori_project_manifest(project_manifest_path)
    try:
        normalized_profile = WindowTargetProfile.from_dict(dict(profile or {}))
    except Exception as exc:
        raise KoyoriProjectAssetAdoptionError(
            "KOYORI_PROJECT_ADOPTION_WINDOW_TARGET_PROFILE_INVALID:"
            f"{type(exc).__name__}:{exc}"
        ) from exc
    normalized = normalized_profile.to_dict()
    profile_id = normalized_profile.profile_id
    display_name = normalized_profile.display_name
    revision = normalized_profile.profile_revision
    content_hash = normalized_profile.content_hash
    repo_path = Path(
        repository_path or default_window_target_profile_path()
    ).expanduser().resolve(strict=False)
    if not repo_path.is_file():
        raise KoyoriProjectAssetAdoptionError(
            f"KOYORI_PROJECT_ADOPTION_WINDOW_TARGET_REPOSITORY_NOT_FOUND:{repo_path}"
        )
    try:
        persisted = load_window_target_profile_descriptor(
            WindowTargetProfileRepository(repo_path), profile_id
        )
        if (
            persisted.profile_revision != revision
            or persisted.content_hash != content_hash
        ):
            raise KoyoriProjectAssetAdoptionError(
                "KOYORI_PROJECT_ADOPTION_WINDOW_TARGET_PROFILE_CHANGED"
            )
    except (ValueError, OSError) as exc:
        raise KoyoriProjectAssetAdoptionError(
            f"KOYORI_PROJECT_ADOPTION_WINDOW_TARGET_REPOSITORY_MISMATCH:{exc}"
        ) from exc
    identity = KoyoriProjectStableIdentity(
        identity_type="window_target_profile",
        identity={
            "profile_id": profile_id,
            "profile_revision": int(revision),
            "content_hash": content_hash,
        },
    )
    entry = KoyoriProjectAssetEntry(
        asset_id=_asset_id("product_window_target", identity),
        asset_kind="product_window_target",
        ownership=OWNERSHIP_EXTERNAL,
        stable_identity=identity,
        locator=KoyoriProjectAssetLocator(
            ownership=OWNERSHIP_EXTERNAL,
            location_hint=repo_path.as_posix(),
            repository_hint="window_target_profile_repository",
        ),
        fingerprint={
            "content_hash": content_hash,
            "revision": int(revision),
        },
        authority="window_target_profile_repository",
        display_name=display_name or profile_id,
        tags=("gameplay", "window_target"),
    )
    return _adopt_entry(
        manifest.manifest_path,
        role=ROLE_WINDOW_TARGET,
        entry=entry,
        replace_selection=replace_selection,
    )


def project_asset_adoption_authority_facts() -> dict[str, bool]:
    return {
        "data_only": True,
        "project_index_bookkeeping_authority": True,
        "project_context_selection_authority": True,
        "domain_asset_payload_mutation_authority": False,
        "asset_relink_authority": False,
        "runner_authority": False,
        "runtime_plan_authority": False,
        "capture_authority": False,
        "input_authority": False,
        "input_ownership_authority": False,
        "model_approval_authority": False,
        "learned_capability_promotion_authority": False,
        "window_runtime_lease_authority": False,
        "automatic_backend_selection": False,
        "silent_fallback": False,
    }


__all__ = [
    "KoyoriProjectAssetAdoptionError",
    "KoyoriProjectAssetAdoptionResult",
    "PROJECT_ASSET_ADOPTION_CONTRACT",
    "PROJECT_ASSET_ADOPTION_SCHEMA",
    "adopt_annotation_project",
    "adopt_approved_model_resource_blueprint",
    "adopt_gameplay_blueprint",
    "register_gameplay_blueprint_definition",
    "adopt_observation_blueprint",
    "register_observation_blueprint",
    "adopt_window_target_profile",
    "project_asset_adoption_authority_facts",
    "ProjectBlueprintAuthoringPreview",
    "preview_project_blueprint_authoring",
    "commit_project_blueprint_authoring",
    "resolve_project_blueprint_editor_path",
]
