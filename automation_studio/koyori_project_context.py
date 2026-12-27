from __future__ import annotations

"""PJF5 durable Project Context and typed project-default selections.

Project Context remembers which already-indexed PJF2 asset a user selected for a
small product role.  It does not duplicate the asset payload, relationship graph,
or domain authority.  Consumers resolve the selected asset through the sealed
PJF3 resolver.

PJF5 is context only: no RuntimePlan, Runner, Capture, Input, model approval,
LearnedCapability promotion, live-window lease, backend autoselection, or silent
fallback authority is introduced here.
"""

from contextlib import contextmanager
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import tempfile
import threading
from types import MappingProxyType
from typing import Any, Iterator, Mapping

from automation_studio.koyori_project_asset_index import (
    KoyoriProjectAssetIndexStore,
)
from automation_studio.koyori_project_asset_resolution import (
    KoyoriProjectAssetResolver,
    RESOLUTION_RESOLVED,
)
from automation_studio.koyori_project_manifest import (
    KoyoriProjectManifestDocument,
    load_koyori_project_manifest,
)


KOYORI_PROJECT_CONTEXT_SCHEMA = "koyori_project_context_v0_1"
KOYORI_PROJECT_CONTEXT_CONTRACT = (
    "project_default_current_selection_asset_id_refs_only_resolved_through_pjf3_"
    "no_asset_payload_duplication_no_domain_authority_no_runtimeplan_no_runner_"
    "no_capture_no_input_no_model_approval_no_learning_promotion_no_live_window_"
    "lease_no_backend_autoselect_no_silent_fallback_v0_1"
)
KOYORI_PROJECT_CONTEXT_FORMAT_VERSION = 1
KOYORI_PROJECT_CONTEXT_FILENAME = "project_context.json"

ROLE_TRAINING_DATASET = "training_dataset"
ROLE_OBSERVATION_BLUEPRINT = "observation_blueprint"
ROLE_GAMEPLAY_BLUEPRINT = "gameplay_blueprint"
ROLE_WINDOW_TARGET = "window_target"
ROLE_TASK_PLAN = "task_plan"
ROLE_MODEL_RESOURCE = "model_resource"
ROLE_REPLAY_DATASET = "replay_dataset"
ROLE_REVIEWED_ASSET_LIBRARY = "reviewed_asset_library"
ROLE_VIDEO_MASK_ENVIRONMENT = "video_mask_environment"
ROLE_VIDEO_CANDIDATE_ROOT = "video_candidate_root"

SUPPORTED_CONTEXT_ROLES = frozenset(
    {
        ROLE_TRAINING_DATASET,
        ROLE_OBSERVATION_BLUEPRINT,
        ROLE_GAMEPLAY_BLUEPRINT,
        ROLE_WINDOW_TARGET,
        ROLE_TASK_PLAN,
        ROLE_MODEL_RESOURCE,
        ROLE_REPLAY_DATASET,
        ROLE_REVIEWED_ASSET_LIBRARY,
        ROLE_VIDEO_MASK_ENVIRONMENT,
        ROLE_VIDEO_CANDIDATE_ROOT,
    }
)

_ROLE_ASSET_KINDS: dict[str, frozenset[str]] = {
    ROLE_TRAINING_DATASET: frozenset({"annotation_project"}),
    ROLE_OBSERVATION_BLUEPRINT: frozenset({"saved_blueprint"}),
    ROLE_GAMEPLAY_BLUEPRINT: frozenset({"saved_blueprint"}),
    ROLE_WINDOW_TARGET: frozenset({"product_window_target"}),
    ROLE_TASK_PLAN: frozenset({"task.plan"}),
    ROLE_MODEL_RESOURCE: frozenset({"model_bundle", "saved_blueprint"}),
    ROLE_REPLAY_DATASET: frozenset({"annotation_project"}),
    ROLE_REVIEWED_ASSET_LIBRARY: frozenset({"annotation_project"}),
    ROLE_VIDEO_MASK_ENVIRONMENT: frozenset({"offline_model_environment"}),
    ROLE_VIDEO_CANDIDATE_ROOT: frozenset({"video_candidate_root"}),
}

_PROJECT_ID_RE = re.compile(r"^kproj_[0-9a-f]{32}$")
_ASSET_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._:-]{0,255}$")


class KoyoriProjectContextError(ValueError):
    pass


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _validate_project_id(value: Any) -> str:
    project_id = _stable_text(value).lower()
    if not _PROJECT_ID_RE.fullmatch(project_id):
        raise KoyoriProjectContextError("KOYORI_PROJECT_CONTEXT_PROJECT_ID_INVALID")
    return project_id


def _validate_role(value: Any) -> str:
    role = _stable_text(value)
    if role not in SUPPORTED_CONTEXT_ROLES:
        raise KoyoriProjectContextError(
            f"KOYORI_PROJECT_CONTEXT_ROLE_UNSUPPORTED:{role}"
        )
    return role


def _validate_asset_id(value: Any) -> str:
    asset_id = _stable_text(value)
    if not _ASSET_ID_RE.fullmatch(asset_id):
        raise KoyoriProjectContextError("KOYORI_PROJECT_CONTEXT_ASSET_ID_INVALID")
    return asset_id


@dataclass(frozen=True, slots=True)
class KoyoriProjectContext:
    project_id: str
    context_revision: int = 0
    selections: Mapping[str, str] = field(default_factory=dict)
    schema: str = KOYORI_PROJECT_CONTEXT_SCHEMA
    contract: str = KOYORI_PROJECT_CONTEXT_CONTRACT
    format_version: int = KOYORI_PROJECT_CONTEXT_FORMAT_VERSION

    def __post_init__(self) -> None:
        object.__setattr__(self, "project_id", _validate_project_id(self.project_id))
        if self.schema != KOYORI_PROJECT_CONTEXT_SCHEMA:
            raise KoyoriProjectContextError("KOYORI_PROJECT_CONTEXT_SCHEMA_UNSUPPORTED")
        if self.contract != KOYORI_PROJECT_CONTEXT_CONTRACT:
            raise KoyoriProjectContextError("KOYORI_PROJECT_CONTEXT_CONTRACT_UNSUPPORTED")
        if (
            isinstance(self.format_version, bool)
            or int(self.format_version) != KOYORI_PROJECT_CONTEXT_FORMAT_VERSION
        ):
            raise KoyoriProjectContextError(
                "KOYORI_PROJECT_CONTEXT_FORMAT_VERSION_UNSUPPORTED"
            )
        if (
            isinstance(self.context_revision, bool)
            or not isinstance(self.context_revision, int)
            or self.context_revision < 0
        ):
            raise KoyoriProjectContextError(
                "KOYORI_PROJECT_CONTEXT_REVISION_INVALID"
            )
        if not isinstance(self.selections, Mapping):
            raise KoyoriProjectContextError(
                "KOYORI_PROJECT_CONTEXT_SELECTIONS_OBJECT_REQUIRED"
            )
        normalized: dict[str, str] = {}
        for raw_role, raw_asset_id in self.selections.items():
            role = _validate_role(raw_role)
            if role in normalized:
                raise KoyoriProjectContextError(
                    f"KOYORI_PROJECT_CONTEXT_ROLE_DUPLICATE:{role}"
                )
            normalized[role] = _validate_asset_id(raw_asset_id)
        object.__setattr__(
            self,
            "selections",
            MappingProxyType(dict(sorted(normalized.items()))),
        )

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "KoyoriProjectContext":
        if not isinstance(payload, Mapping):
            raise KoyoriProjectContextError(
                "KOYORI_PROJECT_CONTEXT_OBJECT_REQUIRED"
            )
        data = dict(payload)
        allowed = {
            "schema",
            "contract",
            "format_version",
            "project_id",
            "context_revision",
            "selections",
        }
        extra = sorted(set(data) - allowed)
        missing = sorted(allowed - set(data))
        if extra:
            raise KoyoriProjectContextError(
                "KOYORI_PROJECT_CONTEXT_ADDITIONAL_FIELD:" + ",".join(extra)
            )
        if missing:
            raise KoyoriProjectContextError(
                "KOYORI_PROJECT_CONTEXT_REQUIRED_FIELD_MISSING:" + ",".join(missing)
            )
        return cls(
            project_id=data["project_id"],
            context_revision=data["context_revision"],
            selections=data["selections"],
            schema=data["schema"],
            contract=data["contract"],
            format_version=data["format_version"],
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "format_version": int(self.format_version),
            "project_id": self.project_id,
            "context_revision": int(self.context_revision),
            "selections": dict(self.selections),
        }


@dataclass(frozen=True, slots=True)
class KoyoriProjectContextSelection:
    role: str
    asset_id: str
    asset_kind: str
    status: str
    resolved_path: str
    authority: str
    exact_identity_verified: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "role": self.role,
            "asset_id": self.asset_id,
            "asset_kind": self.asset_kind,
            "status": self.status,
            "resolved_path": self.resolved_path,
            "authority": self.authority,
            "exact_identity_verified": bool(self.exact_identity_verified),
        }


class KoyoriProjectContextStore:
    def __init__(self, manifest_document: KoyoriProjectManifestDocument) -> None:
        if not isinstance(manifest_document, KoyoriProjectManifestDocument):
            raise KoyoriProjectContextError(
                "KOYORI_PROJECT_CONTEXT_MANIFEST_DOCUMENT_REQUIRED"
            )
        self.manifest_document = manifest_document
        self.project_root = manifest_document.project_root
        self.path = self.project_root / KOYORI_PROJECT_CONTEXT_FILENAME
        self.asset_index_store = KoyoriProjectAssetIndexStore(manifest_document)
        self._lock_path = self.path.with_name(f".{self.path.name}.lock")
        self._thread_lock = threading.RLock()

    @contextmanager
    def _exclusive_file_lock(self) -> Iterator[None]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self._lock_path, "a+b") as handle:
            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
                try:
                    yield
                finally:
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)

    def _validate_binding(self, context: KoyoriProjectContext) -> KoyoriProjectContext:
        expected = self.manifest_document.manifest.project_id
        if context.project_id != expected:
            raise KoyoriProjectContextError(
                "KOYORI_PROJECT_CONTEXT_PROJECT_ID_MISMATCH:"
                f"expected={expected}:observed={context.project_id}"
            )
        return context

    def _load_unlocked(self) -> KoyoriProjectContext:
        if not self.path.is_file():
            raise KoyoriProjectContextError(
                f"KOYORI_PROJECT_CONTEXT_NOT_FOUND:{self.path}"
            )
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise KoyoriProjectContextError(
                f"KOYORI_PROJECT_CONTEXT_READ_FAILED:{type(exc).__name__}:{exc}"
            ) from exc
        return self._validate_binding(KoyoriProjectContext.from_dict(payload))

    def load(self) -> KoyoriProjectContext:
        with self._thread_lock:
            with self._exclusive_file_lock():
                return self._load_unlocked()

    def _atomic_write_unlocked(self, context: KoyoriProjectContext) -> None:
        self._validate_binding(context)
        text = json.dumps(
            context.to_dict(),
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
            allow_nan=False,
        ) + "\n"
        temporary: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                newline="\n",
                prefix=f".{self.path.name}.",
                suffix=".tmp",
                dir=self.path.parent,
                delete=False,
            ) as handle:
                temporary = Path(handle.name)
                handle.write(text)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.path)
            temporary = None
            try:
                directory_fd = os.open(self.path.parent, os.O_RDONLY)
            except (AttributeError, OSError):
                directory_fd = None
            if directory_fd is not None:
                try:
                    os.fsync(directory_fd)
                except OSError:
                    pass
                finally:
                    os.close(directory_fd)
        finally:
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass

    def create(self) -> KoyoriProjectContext:
        with self._thread_lock:
            with self._exclusive_file_lock():
                if self.path.exists():
                    raise KoyoriProjectContextError(
                        f"KOYORI_PROJECT_CONTEXT_ALREADY_EXISTS:{self.path}"
                    )
                context = KoyoriProjectContext(
                    project_id=self.manifest_document.manifest.project_id,
                )
                self._atomic_write_unlocked(context)
                return context

    def _validate_selection_against_index(self, role: str, asset_id: str) -> None:
        index = self.asset_index_store.load().index
        asset = next((item for item in index.assets if item.asset_id == asset_id), None)
        if asset is None:
            raise KoyoriProjectContextError(
                f"KOYORI_PROJECT_CONTEXT_ASSET_NOT_INDEXED:{asset_id}"
            )
        allowed = _ROLE_ASSET_KINDS[role]
        if asset.asset_kind not in allowed:
            raise KoyoriProjectContextError(
                "KOYORI_PROJECT_CONTEXT_ROLE_ASSET_KIND_MISMATCH:"
                f"role={role}:asset_kind={asset.asset_kind}"
            )

    def set_selection(
        self,
        role: str,
        asset_id: str,
        *,
        expected_revision: int,
    ) -> KoyoriProjectContext:
        role = _validate_role(role)
        asset_id = _validate_asset_id(asset_id)
        if (
            isinstance(expected_revision, bool)
            or not isinstance(expected_revision, int)
            or expected_revision < 0
        ):
            raise KoyoriProjectContextError(
                "KOYORI_PROJECT_CONTEXT_EXPECTED_REVISION_INVALID"
            )
        self._validate_selection_against_index(role, asset_id)
        with self._thread_lock:
            with self._exclusive_file_lock():
                current = self._load_unlocked()
                if current.context_revision != expected_revision:
                    raise KoyoriProjectContextError(
                        "KOYORI_PROJECT_CONTEXT_REVISION_CONFLICT:"
                        f"expected={expected_revision}:observed={current.context_revision}"
                    )
                selections = dict(current.selections)
                selections[role] = asset_id
                updated = KoyoriProjectContext(
                    project_id=current.project_id,
                    context_revision=current.context_revision + 1,
                    selections=selections,
                )
                self._atomic_write_unlocked(updated)
                return updated

    def set_selections(self, selections: Mapping[str, str], *, expected_revision: int) -> KoyoriProjectContext:
        """One explicit form submission, one existing Context CAS transaction.

        Asset payloads and old selections remain owned by their existing stores.
        No new fields/default selections are added to old serialized contexts.
        """
        if type(expected_revision) is not int or expected_revision < 0:
            raise KoyoriProjectContextError("KOYORI_PROJECT_CONTEXT_EXPECTED_REVISION_INVALID")
        values = {_validate_role(k): _validate_asset_id(v) for k, v in selections.items()}
        for role, asset_id in values.items():
            self._validate_selection_against_index(role, asset_id)
        with self._thread_lock:
            with self._exclusive_file_lock():
                current = self._load_unlocked()
                if current.context_revision != expected_revision:
                    raise KoyoriProjectContextError("KOYORI_PROJECT_CONTEXT_REVISION_CONFLICT")
                merged = {**current.selections, **values}
                if merged == dict(current.selections):
                    return current
                updated = KoyoriProjectContext(project_id=current.project_id,
                    context_revision=current.context_revision + 1, selections=merged)
                self._atomic_write_unlocked(updated)
                return updated

    def resolve_selection(self, role: str) -> KoyoriProjectContextSelection:
        role = _validate_role(role)
        context = self.load()
        asset_id = _stable_text(context.selections.get(role))
        if not asset_id:
            raise KoyoriProjectContextError(
                f"KOYORI_PROJECT_CONTEXT_ROLE_UNSET:{role}"
            )
        index = self.asset_index_store.load().index
        asset = next((item for item in index.assets if item.asset_id == asset_id), None)
        if asset is None:
            raise KoyoriProjectContextError(
                f"KOYORI_PROJECT_CONTEXT_SELECTED_ASSET_NOT_INDEXED:{asset_id}"
            )
        if asset.asset_kind not in _ROLE_ASSET_KINDS[role]:
            raise KoyoriProjectContextError(
                "KOYORI_PROJECT_CONTEXT_ROLE_ASSET_KIND_MISMATCH:"
                f"role={role}:asset_kind={asset.asset_kind}"
            )
        resolution = KoyoriProjectAssetResolver(self.asset_index_store).resolve_asset(asset_id)
        return KoyoriProjectContextSelection(
            role=role,
            asset_id=asset_id,
            asset_kind=asset.asset_kind,
            status=resolution.status,
            resolved_path=resolution.resolved_path,
            authority=asset.authority,
            exact_identity_verified=resolution.exact_identity_verified,
        )

    def require_resolved_path(self, role: str) -> Path:
        selection = self.resolve_selection(role)
        if selection.status != RESOLUTION_RESOLVED or not selection.resolved_path:
            raise KoyoriProjectContextError(
                "KOYORI_PROJECT_CONTEXT_SELECTION_UNRESOLVED:"
                f"role={selection.role}:asset_id={selection.asset_id}:status={selection.status}"
            )
        return Path(selection.resolved_path).resolve(strict=False)


def load_project_context_store(
    project_manifest_path: str | Path,
) -> KoyoriProjectContextStore:
    manifest = load_koyori_project_manifest(project_manifest_path)
    return KoyoriProjectContextStore(manifest)


def require_project_context_role_path(
    project_manifest_path: str | Path,
    role: str,
) -> Path:
    return load_project_context_store(project_manifest_path).require_resolved_path(role)


def project_context_authority_facts() -> dict[str, bool]:
    return {
        "data_only": True,
        "project_default_selection_authority": True,
        "asset_identity_authority": False,
        "asset_relationship_authority": False,
        "asset_payload_mutation_authority": False,
        "asset_resolution_implementation_authority": False,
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
    "KOYORI_PROJECT_CONTEXT_CONTRACT",
    "KOYORI_PROJECT_CONTEXT_FILENAME",
    "KOYORI_PROJECT_CONTEXT_FORMAT_VERSION",
    "KOYORI_PROJECT_CONTEXT_SCHEMA",
    "KoyoriProjectContext",
    "KoyoriProjectContextError",
    "KoyoriProjectContextSelection",
    "KoyoriProjectContextStore",
    "ROLE_GAMEPLAY_BLUEPRINT",
    "ROLE_MODEL_RESOURCE",
    "ROLE_REPLAY_DATASET",
    "ROLE_REVIEWED_ASSET_LIBRARY",
    "ROLE_VIDEO_MASK_ENVIRONMENT",
    "ROLE_VIDEO_CANDIDATE_ROOT",
    "ROLE_OBSERVATION_BLUEPRINT",
    "ROLE_TRAINING_DATASET",
    "ROLE_WINDOW_TARGET",
    "ROLE_TASK_PLAN",
    "SUPPORTED_CONTEXT_ROLES",
    "load_project_context_store",
    "project_context_authority_facts",
    "require_project_context_role_path",
]
