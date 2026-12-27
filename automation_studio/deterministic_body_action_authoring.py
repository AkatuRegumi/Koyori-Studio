from __future__ import annotations

"""V4.495 deterministic body-action authoring.

This product service turns an explicit human-authored physical input fact into one
normal Saved Blueprint v2.  It is intentionally *not* Human Demonstration,
LearnedCapability induction, semantic planning, or runtime execution.

The first bounded surface is a single keyboard press because that is the exact
"body vocabulary" case exposed by the real-game trial: a user may state that a
physical control is a known body action without repeating a demonstration merely
to rediscover the key.

The resulting document still goes through the canonical NodeSpec registry,
standard authoring validator, standard compiler preview, and normal Blueprint v2
serializer.  This module owns no RuntimePlan execution, Runner, InputService,
capture, registry mutation, admission, or automatic promotion authority.
"""

from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from typing import Any

from automation_studio.blueprint_v2 import BlueprintV2Project, load_blueprint_v2, save_blueprint_v2
from automation_studio.canonical_authoring_contract import (
    BlueprintAuthoringCompileError,
    compile_blueprint_authoring_preview,
    validate_blueprint_authoring_document,
)
from automation_studio.learning_workflow_orchestration import GENERATED_BLUEPRINT_ROOT_ENV
from automation_studio.nodes import NodeRegistry


DETERMINISTIC_BODY_ACTION_AUTHORING_SCHEMA = "deterministic_body_action_authoring_v0_1"
DETERMINISTIC_BODY_ACTION_AUTHORING_CONTRACT = (
    "explicit_human_physical_body_action_to_normal_saved_blueprint_v2_existing_nodespec_"
    "standard_validator_standard_compiler_preview_normal_serializer_no_demonstration_recurrence_"
    "no_learned_capability_no_semantic_effect_fabrication_no_registry_admission_runtimeplan_runner_"
    "capture_input_or_automatic_promotion_authority_v0_1"
)
BODY_ACTION_KIND_KEY_PRESS = "key_press"
_MAX_DISPLAY_NAME = 160
_MAX_KEY_NAME = 64
_MAX_NOTE = 1200
_MAX_DURATION_S = 10.0


class DeterministicBodyActionAuthoringError(ValueError):
    pass


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _stable_text(value: Any, *, field: str, maximum: int, allow_empty: bool = False) -> str:
    text = str(value or "").strip()
    if not text and not allow_empty:
        raise DeterministicBodyActionAuthoringError(f"BODY_ACTION_{field.upper()}_REQUIRED")
    if len(text) > maximum:
        raise DeterministicBodyActionAuthoringError(f"BODY_ACTION_{field.upper()}_TOO_LONG")
    if any(ord(ch) < 32 for ch in text):
        raise DeterministicBodyActionAuthoringError(f"BODY_ACTION_{field.upper()}_CONTROL_CHARACTER")
    return text


def _slug(value: str) -> str:
    asciiish = re.sub(r"[^0-9A-Za-z._-]+", "_", value).strip("._-")
    return asciiish[:64] or "body_action"


def _request_identity(*, display_name: str, key: str, duration_s: float, note: str) -> dict[str, Any]:
    return {
        "action_kind": BODY_ACTION_KIND_KEY_PRESS,
        "display_name": display_name,
        "key": key,
        "duration_s": round(float(duration_s), 6),
        "note": note,
    }


def default_body_action_root(project_root: str | Path) -> Path:
    configured = str(os.environ.get(GENERATED_BLUEPRINT_ROOT_ENV, "") or "").strip()
    base = (
        Path(configured).expanduser().resolve(strict=False)
        if configured
        else Path(project_root).expanduser().resolve(strict=False) / "generated_blueprints"
    )
    return base / "body_actions"


def deterministic_body_action_path(
    *,
    project_root: str | Path,
    display_name: str,
    key: str,
    duration_s: float,
    note: str = "",
) -> Path:
    identity = _request_identity(
        display_name=display_name,
        key=key,
        duration_s=duration_s,
        note=note,
    )
    suffix = sha256(_canonical_json(identity).encode("utf-8")).hexdigest()[:12]
    return default_body_action_root(project_root) / f"{_slug(display_name)}.{suffix}.blueprint_v2.json"


def build_key_press_body_action_project(
    *,
    display_name: str,
    key: str,
    duration_s: float = 0.0,
    note: str = "",
) -> BlueprintV2Project:
    name = _stable_text(display_name, field="display_name", maximum=_MAX_DISPLAY_NAME)
    normalized_key = _stable_text(key, field="key", maximum=_MAX_KEY_NAME)
    normalized_note = _stable_text(note, field="note", maximum=_MAX_NOTE, allow_empty=True)
    try:
        duration = float(duration_s)
    except (TypeError, ValueError) as exc:
        raise DeterministicBodyActionAuthoringError("BODY_ACTION_DURATION_INVALID") from exc
    if duration < 0.0 or duration > _MAX_DURATION_S:
        raise DeterministicBodyActionAuthoringError("BODY_ACTION_DURATION_OUT_OF_RANGE")

    payload = {
        "schema": "blueprint_v2",
        "schema_version": 1,
        "name": name,
        "entry_node": "body_action",
        "settings": {
            "real_input": False,
            "dry_run": True,
            "description": (
                "Deterministic body action authored from an explicit human physical-control fact. "
                "Live execution still requires the canonical application run service and explicit run permission."
            ),
        },
        "nodes": [
            {
                "id": "body_action",
                "spec": "input.key_press",
                "title": name,
                "position": {"x": 0.0, "y": 0.0},
                "params": {"key": normalized_key, "duration": duration},
                "enabled": True,
                "note": normalized_note,
                "ui": {},
            }
        ],
        "edges": [],
        "resources": [],
        "groups": [],
        "watchers": [],
        "meta": {
            "purpose": "deterministic_body_action_authoring",
            "body_action_kind": BODY_ACTION_KIND_KEY_PRESS,
            "physical_control": normalized_key,
            "human_authored_body_fact": True,
            "human_demonstration_required": False,
            "learned_capability": False,
            "semantic_effect_claimed": False,
            "semantic_precondition_claimed": False,
            "automatic_promotion": False,
            "second_runner": False,
            "ui_execution_authority": False,
        },
    }
    return BlueprintV2Project.from_dict(payload)


class DeterministicBodyActionAuthoringService:
    """Resident-owned mechanical authoring service with no execution authority."""

    def __init__(self, *, project_root: str | Path, node_registry: NodeRegistry) -> None:
        self.project_root = Path(project_root).expanduser().resolve(strict=False)
        self.node_registry = node_registry

    def author_key_press(
        self,
        *,
        display_name: str,
        key: str,
        duration_s: float = 0.0,
        note: str = "",
    ) -> dict[str, Any]:
        project = build_key_press_body_action_project(
            display_name=display_name,
            key=key,
            duration_s=duration_s,
            note=note,
        )
        action_node = project.nodes[0]
        target = deterministic_body_action_path(
            project_root=self.project_root,
            display_name=project.name,
            key=str(action_node.params.get("key", "")),
            duration_s=float(action_node.params.get("duration", 0.0) or 0.0),
            note=str(action_node.note or ""),
        )

        validation = validate_blueprint_authoring_document(
            project,
            self.node_registry,
            source_path=target,
        )
        if not validation.ok:
            raise DeterministicBodyActionAuthoringError(
                "BODY_ACTION_STANDARD_VALIDATION_FAILED:"
                + "; ".join(str(item) for item in validation.errors[:20])
            )

        try:
            plan = compile_blueprint_authoring_preview(
                project,
                self.node_registry,
                source_path=target,
            )
        except BlueprintAuthoringCompileError as exc:
            raise DeterministicBodyActionAuthoringError(
                f"BODY_ACTION_STANDARD_COMPILE_FAILED:{exc.code}:{exc}"
            ) from exc

        reused_exact = False
        if target.exists():
            existing = load_blueprint_v2(target)
            if existing.to_dict() != project.to_dict():
                raise DeterministicBodyActionAuthoringError(
                    f"BODY_ACTION_TARGET_COLLISION:{target.as_posix()}"
                )
            reused_exact = True
        else:
            save_blueprint_v2(project, target)

        reopened = load_blueprint_v2(target)
        if reopened.to_dict() != project.to_dict():
            raise DeterministicBodyActionAuthoringError("BODY_ACTION_REOPEN_MISMATCH")
        content_sha256 = "sha256:" + sha256(target.read_bytes()).hexdigest()

        return {
            "schema": DETERMINISTIC_BODY_ACTION_AUTHORING_SCHEMA,
            "contract": DETERMINISTIC_BODY_ACTION_AUTHORING_CONTRACT,
            "ok": True,
            "action_kind": BODY_ACTION_KIND_KEY_PRESS,
            "display_name": project.name,
            "key": str(action_node.params.get("key", "")),
            "duration_s": float(action_node.params.get("duration", 0.0) or 0.0),
            "blueprint_path": target.as_posix(),
            "blueprint_sha256": content_sha256,
            "reused_exact": reused_exact,
            "standard_validation_ok": True,
            "standard_compile_preview_ok": True,
            "compile_preview_runtime_node_count": len(list(getattr(plan, "nodes", []) or [])),
            "compile_preview_runtime_edge_count": len(list(getattr(plan, "edges", []) or [])),
            "normal_saved_blueprint_v2": True,
            "human_demonstration_required": False,
            "learned_capability_created": False,
            "semantic_effect_fabricated": False,
            "registry_mutated": False,
            "admission_performed": False,
            "runtime_plan_execution_authority": False,
            "runner_invoked": False,
            "input_dispatched": False,
            "capture_authority": False,
            "automatic_promotion": False,
        }


__all__ = [
    "BODY_ACTION_KIND_KEY_PRESS",
    "DETERMINISTIC_BODY_ACTION_AUTHORING_CONTRACT",
    "DETERMINISTIC_BODY_ACTION_AUTHORING_SCHEMA",
    "DeterministicBodyActionAuthoringError",
    "DeterministicBodyActionAuthoringService",
    "build_key_press_body_action_project",
    "default_body_action_root",
    "deterministic_body_action_path",
]
