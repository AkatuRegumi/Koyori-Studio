from __future__ import annotations

"""Disposable, relocatable product workspace for acceptance and bounded test sessions.

This module owns only filesystem/environment isolation mechanics.  It does not
change product semantics, create alternate learning/runtime paths, or own any
Blueprint/RuntimePlan/Runner/Capture/Input/Registry/Admission authority.

A disposable workspace is durable for the lifetime of the session so normal
restart/resume behaviour can be exercised.  Cleanup is marker-gated and deletes
only a root that was explicitly created by this module.
"""

from dataclasses import dataclass
import json
import os
from pathlib import Path
import shutil
import time
import uuid
from typing import Mapping


DISPOSABLE_PRODUCT_WORKSPACE_SCHEMA = "automation_studio_disposable_product_workspace_v0_1"
DISPOSABLE_PRODUCT_WORKSPACE_CONTRACT = (
    "ephemeral_session_owned_relocatable_product_data_root_and_resident_state_root_"
    "durable_during_session_marker_gated_whole_root_cleanup_same_product_services_no_fake_store_"
    "no_runtimeplan_runner_capture_input_registry_review_or_admission_authority_v0_1"
)
DISPOSABLE_PRODUCT_WORKSPACE_MARKER = ".automation_studio_disposable_workspace.json"

RESIDENT_STATE_DIR_ENV = "AUTOMATION_STUDIO_RESIDENT_STATE_DIR"
APPLICATION_DATA_ROOT_ENV = "AUTOMATION_STUDIO_DATA_ROOT"
GENERATED_BLUEPRINT_ROOT_ENV = "AUTOMATION_STUDIO_GENERATED_BLUEPRINT_ROOT"
ACCEPTANCE_WORKSPACE_ROOT_ENV = "AUTOMATION_STUDIO_ACCEPTANCE_WORKSPACE_ROOT"
SPECIALIZED_STORAGE_ROOT_ENVS = (
    "AUTOMATION_STUDIO_COGNITIVE_CONTINUITY_ROOT",
    "AUTOMATION_STUDIO_LEARNED_BEHAVIOR_LIBRARY_ROOT",
    "AUTOMATION_STUDIO_IDENTITY_MEMORY_ROOT",
    "AUTOMATION_STUDIO_HUMAN_DEMONSTRATION_ROOT",
    "AUTOMATION_STUDIO_WINDOW_TARGET_ROOT",
    "AUTOMATION_STUDIO_STRATEGY_MEMORY_ROOT",
    "AUTOMATION_STUDIO_BEHAVIOR_LEARNING_ROOT",
    # Exact repository-path overrides outrank DATA_ROOT just like dedicated roots.
    # Strip them too or an acceptance child could still write directly into the
    # user's normal durable store despite the disposable workspace.
    "AUTOMATION_STUDIO_STRATEGY_MEMORY_PATH",
    "AUTOMATION_STUDIO_BEHAVIOR_LEARNING_PATH",
)


class DisposableProductWorkspaceError(RuntimeError):
    pass


def _resolved(path: str | Path) -> Path:
    return Path(path).expanduser().resolve(strict=False)


def _is_within(child: Path, parent: Path) -> bool:
    try:
        child.resolve(strict=False).relative_to(parent.resolve(strict=False))
        return True
    except ValueError:
        return False


@dataclass(frozen=True, slots=True)
class DisposableProductWorkspace:
    root: Path
    resident_state_dir: Path
    data_root: Path
    generated_blueprint_root: Path
    target_artifact_root: Path
    session_id: str

    @property
    def marker_path(self) -> Path:
        return self.root / DISPOSABLE_PRODUCT_WORKSPACE_MARKER

    @classmethod
    def create(cls, root: str | Path, *, session_id: str = "") -> "DisposableProductWorkspace":
        resolved_root = _resolved(root)
        if resolved_root.exists() and any(resolved_root.iterdir()):
            raise DisposableProductWorkspaceError("DISPOSABLE_WORKSPACE_ROOT_NOT_EMPTY")
        resolved_root.mkdir(parents=True, exist_ok=True)
        session = str(session_id or f"disposable.{uuid.uuid4().hex}").strip()
        if not session:
            raise DisposableProductWorkspaceError("DISPOSABLE_WORKSPACE_SESSION_ID_REQUIRED")
        workspace = cls(
            root=resolved_root,
            resident_state_dir=resolved_root / "resident_state",
            data_root=resolved_root / "data_root",
            generated_blueprint_root=resolved_root / "generated_blueprints",
            target_artifact_root=resolved_root / "target_artifacts",
            session_id=session,
        )
        for path in (
            workspace.resident_state_dir,
            workspace.data_root,
            workspace.generated_blueprint_root,
            workspace.target_artifact_root,
        ):
            path.mkdir(parents=True, exist_ok=True)
        payload = workspace.manifest()
        tmp = workspace.marker_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, workspace.marker_path)
        return workspace

    @classmethod
    def open_existing(cls, root: str | Path) -> "DisposableProductWorkspace":
        resolved_root = _resolved(root)
        marker = resolved_root / DISPOSABLE_PRODUCT_WORKSPACE_MARKER
        if not marker.is_file():
            raise DisposableProductWorkspaceError("DISPOSABLE_WORKSPACE_MARKER_MISSING")
        try:
            payload = json.loads(marker.read_text(encoding="utf-8"))
        except Exception as exc:
            raise DisposableProductWorkspaceError("DISPOSABLE_WORKSPACE_MARKER_UNREADABLE") from exc
        if not isinstance(payload, Mapping):
            raise DisposableProductWorkspaceError("DISPOSABLE_WORKSPACE_MARKER_OBJECT_REQUIRED")
        if str(payload.get("schema", "") or "") != DISPOSABLE_PRODUCT_WORKSPACE_SCHEMA:
            raise DisposableProductWorkspaceError("DISPOSABLE_WORKSPACE_MARKER_SCHEMA_UNSUPPORTED")
        if str(payload.get("contract", "") or "") != DISPOSABLE_PRODUCT_WORKSPACE_CONTRACT:
            raise DisposableProductWorkspaceError("DISPOSABLE_WORKSPACE_MARKER_CONTRACT_UNSUPPORTED")
        if _resolved(str(payload.get("root", "") or "")) != resolved_root:
            raise DisposableProductWorkspaceError("DISPOSABLE_WORKSPACE_MARKER_ROOT_MISMATCH")
        workspace = cls(
            root=resolved_root,
            resident_state_dir=_resolved(str(payload.get("resident_state_dir", "") or "")),
            data_root=_resolved(str(payload.get("data_root", "") or "")),
            generated_blueprint_root=_resolved(str(payload.get("generated_blueprint_root", "") or "")),
            target_artifact_root=_resolved(str(payload.get("target_artifact_root", "") or "")),
            session_id=str(payload.get("session_id", "") or "").strip(),
        )
        workspace.validate_layout()
        return workspace

    def validate_layout(self) -> None:
        if not self.session_id:
            raise DisposableProductWorkspaceError("DISPOSABLE_WORKSPACE_SESSION_ID_REQUIRED")
        for path in (
            self.resident_state_dir,
            self.data_root,
            self.generated_blueprint_root,
            self.target_artifact_root,
        ):
            if not _is_within(path, self.root) or path == self.root:
                raise DisposableProductWorkspaceError("DISPOSABLE_WORKSPACE_CHILD_OUTSIDE_ROOT")

    def environment(self, base: Mapping[str, str] | None = None) -> dict[str, str]:
        self.validate_layout()
        env = dict(os.environ if base is None else base)
        # A caller may normally pin individual durable repositories to custom roots.
        # The disposable session must not inherit those explicit overrides or it
        # could contaminate the user's normal stores despite a fresh DATA_ROOT.
        for key in SPECIALIZED_STORAGE_ROOT_ENVS:
            env.pop(key, None)
        env[RESIDENT_STATE_DIR_ENV] = str(self.resident_state_dir)
        env[APPLICATION_DATA_ROOT_ENV] = str(self.data_root)
        env[GENERATED_BLUEPRINT_ROOT_ENV] = str(self.generated_blueprint_root)
        env[ACCEPTANCE_WORKSPACE_ROOT_ENV] = str(self.root)
        return env

    def manifest(self) -> dict[str, object]:
        self.validate_layout()
        return {
            "schema": DISPOSABLE_PRODUCT_WORKSPACE_SCHEMA,
            "contract": DISPOSABLE_PRODUCT_WORKSPACE_CONTRACT,
            "session_id": self.session_id,
            "created_at_ms": int(time.time() * 1000),
            "root": str(self.root),
            "resident_state_dir": str(self.resident_state_dir),
            "data_root": str(self.data_root),
            "generated_blueprint_root": str(self.generated_blueprint_root),
            "target_artifact_root": str(self.target_artifact_root),
            "durable_during_session": True,
            "deleted_after_session": True,
            "same_product_services": True,
            "fake_learning_store": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "capture_authority": False,
            "input_authority": False,
            "registry_authority": False,
            "review_authority": False,
            "admission_authority": False,
        }

    def cleanup(self) -> None:
        # Re-open the marker immediately before deletion so a caller cannot turn
        # this into an arbitrary recursive-delete primitive by mutating fields on
        # an in-memory object.
        observed = DisposableProductWorkspace.open_existing(self.root)
        if observed.session_id != self.session_id:
            raise DisposableProductWorkspaceError("DISPOSABLE_WORKSPACE_SESSION_ID_MISMATCH")
        shutil.rmtree(self.root)


__all__ = [
    "ACCEPTANCE_WORKSPACE_ROOT_ENV",
    "APPLICATION_DATA_ROOT_ENV",
    "DISPOSABLE_PRODUCT_WORKSPACE_CONTRACT",
    "DISPOSABLE_PRODUCT_WORKSPACE_MARKER",
    "DISPOSABLE_PRODUCT_WORKSPACE_SCHEMA",
    "DisposableProductWorkspace",
    "DisposableProductWorkspaceError",
    "GENERATED_BLUEPRINT_ROOT_ENV",
    "RESIDENT_STATE_DIR_ENV",
    "SPECIALIZED_STORAGE_ROOT_ENVS",
]
