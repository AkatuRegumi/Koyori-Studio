from __future__ import annotations

"""PJF1 durable Koyori Project identity and manifest.

This module introduces the top-level user-owned Koyori Project identity without
reinterpreting BlueprintV2Project / ProjectEditingIdentity.project_uid.

PJF1 is intentionally data-only.  It does not create an Asset Index, move/copy
assets, resolve external resources, compile RuntimePlan, invoke Runner, capture,
dispatch input, approve models, promote learned capabilities, or own live window
leases.
"""

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import tempfile
from typing import Any, Callable, Mapping
from uuid import uuid4


KOYORI_PROJECT_MANIFEST_SCHEMA = "koyori_project_manifest_v0_1"
KOYORI_PROJECT_MANIFEST_CONTRACT = (
    "portable_user_owned_koyori_project_identity_manifest_root_from_manifest_directory_"
    "asset_index_locator_only_no_asset_mutation_no_runtimeplan_no_runner_no_capture_no_input_"
    "no_model_approval_no_learning_promotion_no_live_window_lease_v0_1"
)
KOYORI_PROJECT_FORMAT_VERSION = 1
KOYORI_PROJECT_ROOT_POLICY = "manifest_directory"
KOYORI_PROJECT_MANIFEST_FILENAME = "koyori.project.json"
DEFAULT_ASSET_INDEX_RELATIVE_PATH = "project_asset_index.json"

_PROJECT_ID_RE = re.compile(r"^kproj_[0-9a-f]{32}$")


class KoyoriProjectManifestError(ValueError):
    pass


def new_koyori_project_id() -> str:
    return f"kproj_{uuid4().hex}"


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _validate_project_id(value: Any) -> str:
    project_id = _stable_text(value).lower()
    if not _PROJECT_ID_RE.fullmatch(project_id):
        raise KoyoriProjectManifestError(
            "KOYORI_PROJECT_ID_INVALID: expected 'kproj_' followed by 32 lowercase hexadecimal characters"
        )
    return project_id


def _validate_display_name(value: Any) -> str:
    display_name = _stable_text(value)
    if not display_name:
        raise KoyoriProjectManifestError("KOYORI_PROJECT_DISPLAY_NAME_REQUIRED")
    if len(display_name) > 240 or any(ord(ch) < 32 for ch in display_name):
        raise KoyoriProjectManifestError("KOYORI_PROJECT_DISPLAY_NAME_INVALID")
    return display_name


def _validate_asset_index_relative_path(value: Any) -> str:
    text = _stable_text(value)
    if not text:
        raise KoyoriProjectManifestError("KOYORI_PROJECT_ASSET_INDEX_PATH_REQUIRED")
    path = Path(text)
    if path.is_absolute() or ".." in path.parts:
        raise KoyoriProjectManifestError("KOYORI_PROJECT_ASSET_INDEX_PATH_NOT_RELATIVE")
    normalized = path.as_posix()
    if normalized in {".", ""}:
        raise KoyoriProjectManifestError("KOYORI_PROJECT_ASSET_INDEX_PATH_INVALID")
    return normalized


@dataclass(frozen=True, slots=True)
class KoyoriProjectManifest:
    project_id: str
    display_name: str
    manifest_revision: int = 0
    asset_index_relative_path: str = DEFAULT_ASSET_INDEX_RELATIVE_PATH
    schema: str = KOYORI_PROJECT_MANIFEST_SCHEMA
    contract: str = KOYORI_PROJECT_MANIFEST_CONTRACT
    format_version: int = KOYORI_PROJECT_FORMAT_VERSION
    project_root_policy: str = KOYORI_PROJECT_ROOT_POLICY

    def __post_init__(self) -> None:
        object.__setattr__(self, "project_id", _validate_project_id(self.project_id))
        object.__setattr__(self, "display_name", _validate_display_name(self.display_name))
        if self.schema != KOYORI_PROJECT_MANIFEST_SCHEMA:
            raise KoyoriProjectManifestError("KOYORI_PROJECT_MANIFEST_SCHEMA_UNSUPPORTED")
        if self.contract != KOYORI_PROJECT_MANIFEST_CONTRACT:
            raise KoyoriProjectManifestError("KOYORI_PROJECT_MANIFEST_CONTRACT_UNSUPPORTED")
        if isinstance(self.format_version, bool) or int(self.format_version) != KOYORI_PROJECT_FORMAT_VERSION:
            raise KoyoriProjectManifestError("KOYORI_PROJECT_FORMAT_VERSION_UNSUPPORTED")
        if isinstance(self.manifest_revision, bool) or not isinstance(self.manifest_revision, int) or self.manifest_revision < 0:
            raise KoyoriProjectManifestError("KOYORI_PROJECT_MANIFEST_REVISION_INVALID")
        if self.project_root_policy != KOYORI_PROJECT_ROOT_POLICY:
            raise KoyoriProjectManifestError("KOYORI_PROJECT_ROOT_POLICY_UNSUPPORTED")
        object.__setattr__(
            self,
            "asset_index_relative_path",
            _validate_asset_index_relative_path(self.asset_index_relative_path),
        )

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "KoyoriProjectManifest":
        if not isinstance(payload, Mapping):
            raise KoyoriProjectManifestError("KOYORI_PROJECT_MANIFEST_OBJECT_REQUIRED")
        data = dict(payload)
        allowed = {
            "schema",
            "contract",
            "project_id",
            "display_name",
            "format_version",
            "manifest_revision",
            "asset_index_relative_path",
            "project_root_policy",
        }
        extra = sorted(str(key) for key in set(data) - allowed)
        if extra:
            raise KoyoriProjectManifestError(
                "KOYORI_PROJECT_MANIFEST_ADDITIONAL_FIELD:" + ",".join(extra)
            )
        required = allowed
        missing = sorted(key for key in required if key not in data)
        if missing:
            raise KoyoriProjectManifestError(
                "KOYORI_PROJECT_MANIFEST_REQUIRED_FIELD_MISSING:" + ",".join(missing)
            )
        return cls(
            project_id=data["project_id"],
            display_name=data["display_name"],
            manifest_revision=data["manifest_revision"],
            asset_index_relative_path=data["asset_index_relative_path"],
            schema=data["schema"],
            contract=data["contract"],
            format_version=data["format_version"],
            project_root_policy=data["project_root_policy"],
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "project_id": self.project_id,
            "display_name": self.display_name,
            "format_version": int(self.format_version),
            "manifest_revision": int(self.manifest_revision),
            "asset_index_relative_path": self.asset_index_relative_path,
            "project_root_policy": self.project_root_policy,
        }


@dataclass(frozen=True, slots=True)
class KoyoriProjectManifestDocument:
    manifest: KoyoriProjectManifest
    manifest_path: Path

    @property
    def project_root(self) -> Path:
        return self.manifest_path.parent

    @property
    def asset_index_path(self) -> Path:
        return (self.project_root / self.manifest.asset_index_relative_path).resolve(strict=False)

    def diagnostics(self) -> dict[str, Any]:
        return {
            "schema": KOYORI_PROJECT_MANIFEST_SCHEMA,
            "project_id": self.manifest.project_id,
            "manifest_revision": self.manifest.manifest_revision,
            "manifest_path": self.manifest_path.as_posix(),
            "project_root": self.project_root.as_posix(),
            "asset_index_path": self.asset_index_path.as_posix(),
            "project_root_derived_from_manifest": True,
            "asset_index_mutated": False,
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


def _manifest_path(value: str | Path) -> Path:
    path = Path(value).expanduser().resolve(strict=False)
    if path.exists() and path.is_dir():
        return path / KOYORI_PROJECT_MANIFEST_FILENAME
    if path.name == "":
        return path / KOYORI_PROJECT_MANIFEST_FILENAME
    return path


def load_koyori_project_manifest(path: str | Path) -> KoyoriProjectManifestDocument:
    manifest_path = _manifest_path(path)
    try:
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise KoyoriProjectManifestError(
            f"KOYORI_PROJECT_MANIFEST_NOT_FOUND:{manifest_path}"
        ) from exc
    except Exception as exc:
        raise KoyoriProjectManifestError(
            f"KOYORI_PROJECT_MANIFEST_READ_FAILED:{type(exc).__name__}:{exc}"
        ) from exc
    try:
        manifest = KoyoriProjectManifest.from_dict(payload)
    except KoyoriProjectManifestError:
        raise
    except Exception as exc:
        raise KoyoriProjectManifestError(
            f"KOYORI_PROJECT_MANIFEST_INVALID:{type(exc).__name__}:{exc}"
        ) from exc
    return KoyoriProjectManifestDocument(manifest=manifest, manifest_path=manifest_path)


def save_koyori_project_manifest_atomic(
    manifest: KoyoriProjectManifest,
    path: str | Path,
    *,
    expected_revision: int | None = None,
) -> KoyoriProjectManifestDocument:
    manifest_path = _manifest_path(path)
    if expected_revision is not None:
        if isinstance(expected_revision, bool) or not isinstance(expected_revision, int) or expected_revision < 0:
            raise KoyoriProjectManifestError("KOYORI_PROJECT_EXPECTED_REVISION_INVALID")
        if manifest_path.is_file():
            observed = load_koyori_project_manifest(manifest_path).manifest.manifest_revision
            if observed != expected_revision:
                raise KoyoriProjectManifestError(
                    f"KOYORI_PROJECT_MANIFEST_REVISION_CONFLICT:expected={expected_revision}:observed={observed}"
                )
        elif expected_revision != 0:
            raise KoyoriProjectManifestError(
                f"KOYORI_PROJECT_MANIFEST_REVISION_CONFLICT:expected={expected_revision}:observed=missing"
            )
        if manifest.manifest_revision != expected_revision + 1:
            raise KoyoriProjectManifestError(
                "KOYORI_PROJECT_MANIFEST_TARGET_REVISION_INVALID"
            )

    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(manifest.to_dict(), ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n"
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            prefix=f".{manifest_path.name}.",
            suffix=".tmp",
            dir=manifest_path.parent,
            delete=False,
        ) as handle:
            temporary = Path(handle.name)
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, manifest_path)
        temporary = None
        try:
            directory_fd = os.open(manifest_path.parent, os.O_RDONLY)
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
    return KoyoriProjectManifestDocument(manifest=manifest, manifest_path=manifest_path)


def create_koyori_project_manifest(
    project_root: str | Path,
    *,
    display_name: str,
    project_id_factory: Callable[[], str] = new_koyori_project_id,
    asset_index_relative_path: str = DEFAULT_ASSET_INDEX_RELATIVE_PATH,
) -> KoyoriProjectManifestDocument:
    root = Path(project_root).expanduser().resolve(strict=False)
    manifest_path = root / KOYORI_PROJECT_MANIFEST_FILENAME
    if manifest_path.exists():
        raise KoyoriProjectManifestError(
            f"KOYORI_PROJECT_MANIFEST_ALREADY_EXISTS:{manifest_path}"
        )
    manifest = KoyoriProjectManifest(
        project_id=project_id_factory(),
        display_name=display_name,
        manifest_revision=0,
        asset_index_relative_path=asset_index_relative_path,
    )
    return save_koyori_project_manifest_atomic(manifest, manifest_path)


def project_manifest_authority_facts() -> dict[str, bool]:
    return {
        "data_only": True,
        "asset_index_mutation_authority": False,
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
    "DEFAULT_ASSET_INDEX_RELATIVE_PATH",
    "KOYORI_PROJECT_FORMAT_VERSION",
    "KOYORI_PROJECT_MANIFEST_CONTRACT",
    "KOYORI_PROJECT_MANIFEST_FILENAME",
    "KOYORI_PROJECT_MANIFEST_SCHEMA",
    "KOYORI_PROJECT_ROOT_POLICY",
    "KoyoriProjectManifest",
    "KoyoriProjectManifestDocument",
    "KoyoriProjectManifestError",
    "create_koyori_project_manifest",
    "load_koyori_project_manifest",
    "new_koyori_project_id",
    "project_manifest_authority_facts",
    "save_koyori_project_manifest_atomic",
]
