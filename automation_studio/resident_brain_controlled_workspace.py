from __future__ import annotations

"""V4.447.1 controlled edit + registered build/test closure for Resident Brain.

This module adds a deliberately small *side-effecting* workspace surface without
creating a second Runtime, Runner, EditRunner, BuildRunner, shell, or generic
subprocess authority for the Brain.

Brain-facing flow:
    EC2 typed capability request with bounded typed arguments
      -> product-owned admission/config resolution
      -> saved Blueprint v2 artifact
      -> standard compiler -> RuntimePlan -> unique Runner
      -> host-owned controlled workspace executor
      -> Result/Receipt -> EC2 -> same BE4 task

Only product configuration owns filesystem roots, argv, cwd and allowed task
side-effect declarations.  The Brain sees/uses opaque ``res.src.*`` and
``res.log.*`` references plus task/workspace identifiers.
"""

from dataclasses import dataclass, field
from fnmatch import fnmatch
from hashlib import sha256
import difflib
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import threading
import time
import uuid
from typing import Any, Mapping, Sequence

from automation_studio.blueprint_runtime_product import (
    RuntimeServiceBundle,
    compile_saved_blueprint_product,
    run_compiled_blueprint_product,
)
from automation_studio.brain_operation_lifecycle import BrainOperationContext
from automation_studio.brain_tool_workspace_capability import (
    BrainCapabilityFactProduction,
    BrainCapabilityFactRequirement,
    BrainToolCapabilityBinding,
    BrainToolCapabilityPlan,
    FACT_REGISTERED_TASK_RUN_RESULT,
    FACT_RELATION_CORRELATED,
    FACT_RELATION_CORRELATED_SET,
    FACT_RELATION_SCALAR,
    FACT_RUN_BOUND_LOG_REF,
    FACT_SESSION_ISSUED_REGISTERED_TASK_REF,
    FACT_SOURCE_CONTENT_VERSION,
    FACT_TESTED_RESOURCE_VERSION_SET,
    LocalToolCapabilityResult,
)
from automation_studio.process_containment import attach_process_to_parent_lifetime
from automation_studio.resident_brain_minimal_body import ResidentBrainMinimalBodyService


CONTROLLED_WORKSPACE_CONFIG_SCHEMA = "resident_brain_controlled_workspace_config_v0_1"
CONTROLLED_WORKSPACE_RUNTIME_RECEIPT_SCHEMA = "controlled_workspace_runtime_receipt_v0_1"
CONTROLLED_WORKSPACE_CONTRACT = (
    "resident_product_owned_authorized_workspace_guarded_hash_edit_and_registered_build_test_"
    "saved_blueprint_v2_standard_compiler_runtimeplan_unique_runner_host_executor_process_"
    "containment_bounded_timeout_cancel_opaque_log_ref_version_bound_verification_no_shell_"
    "raw_path_argv_cwd_second_runtime_or_second_runner_authority_v0_1"
)

TASK_CATALOG_SEARCH_CAPABILITY_REF = "resident.body.workspace.registered_task_catalog.search"
TASK_CATALOG_EXPAND_CAPABILITY_REF = "resident.body.workspace.registered_task_catalog.expand"
EDIT_CAPABILITY_REF = "resident.body.workspace.guarded_replace"
TASK_CAPABILITY_REF = "resident.body.workspace.run_registered_task"
LOG_READ_CAPABILITY_REF = "resident.body.workspace.log.read"

TASK_CATALOG_SEARCH_BINDING_ID = "resident.body.binding.workspace.registered_task_catalog.search"
TASK_CATALOG_EXPAND_BINDING_ID = "resident.body.binding.workspace.registered_task_catalog.expand"
EDIT_BINDING_ID = "resident.body.binding.workspace.guarded_replace"
TASK_BINDING_ID = "resident.body.binding.workspace.run_registered_task"
LOG_READ_BINDING_ID = "resident.body.binding.workspace.log.read"

TASK_CATALOG_SEARCH_OWNER_ID = "resident.body.owner.workspace.registered_task_catalog.search"
TASK_CATALOG_EXPAND_OWNER_ID = "resident.body.owner.workspace.registered_task_catalog.expand"
EDIT_OWNER_ID = "resident.body.owner.workspace.guarded_replace"
TASK_OWNER_ID = "resident.body.owner.workspace.run_registered_task"
LOG_READ_OWNER_ID = "resident.body.owner.workspace.log.read"

EDIT_RUNTIME_OP = "workspace_guarded_replace"
TASK_RUNTIME_OP = "workspace_run_registered_task"

_SHA256_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_REF_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,256}$")
_LOG_REF_RE = re.compile(r"^res\.log\.[0-9a-f]{24}$")
_ARG_PLACEHOLDER_RE = re.compile(r"\{arg:([A-Za-z][A-Za-z0-9_]*)\}")

MAX_PATCH_OPERATIONS = 8
MAX_PATCH_TEXT_CHARS = 32 * 1024
MAX_TASK_ARGUMENTS = 16
MAX_TASK_OUTPUT_CAPTURE_BYTES = 2 * 1024 * 1024
MAX_LOG_READ_CHARS = 12_000
MAX_LOG_INLINE_CHARS = 5_000
MAX_TASK_CATALOG_RESULTS = 5
MAX_INLINE_TOOL_OUTPUT_BYTES = 8 * 1024
MAX_WORKSPACE_SNAPSHOT_FILES = 5000


class ResidentBrainControlledWorkspaceError(ValueError):
    pass


def _now_ms() -> int:
    return max(1, int(time.time() * 1000))


def _canonical_json(value: Any) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ResidentBrainControlledWorkspaceError("V4471_JSON_INVALID") from exc


def _digest(value: Any) -> str:
    return "sha256:" + sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _file_digest(path: Path) -> str:
    return "sha256:" + sha256(path.read_bytes()).hexdigest()


def _require_ref(value: Any, code: str) -> str:
    text = str(value or "").strip()
    if not text or not _REF_RE.fullmatch(text):
        raise ResidentBrainControlledWorkspaceError(code)
    return text


def _require_sha(value: Any, code: str) -> str:
    text = str(value or "").strip().lower()
    if not _SHA256_RE.fullmatch(text):
        raise ResidentBrainControlledWorkspaceError(code)
    return text


def _bool(value: Any, code: str) -> bool:
    if not isinstance(value, bool):
        raise ResidentBrainControlledWorkspaceError(code)
    return value


def _int(value: Any, code: str, *, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= int(value) <= maximum:
        raise ResidentBrainControlledWorkspaceError(code)
    return int(value)


def _safe_relative(value: Any, code: str, *, allow_empty: bool = False) -> str:
    raw = str(value or "").strip().replace("\\", "/")
    if not raw and allow_empty:
        return ""
    if not raw or raw.startswith("/") or re.match(r"^[A-Za-z]:/", raw):
        raise ResidentBrainControlledWorkspaceError(code)
    pure = PurePosixPath(raw)
    if any(part in {"", ".", ".."} for part in pure.parts):
        raise ResidentBrainControlledWorkspaceError(code)
    return pure.as_posix()


def _inside(root: Path, relative_name: str) -> Path:
    candidate = (root / relative_name).resolve(strict=False)
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise ResidentBrainControlledWorkspaceError("V4471_WORKSPACE_ESCAPE_REJECTED") from exc
    return candidate


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    half = max(1, (limit - 64) // 2)
    return text[:half] + "\n...[truncated]...\n" + text[-half:]


def _object_argument_schema(properties: Mapping[str, Any] | None = None, *, required: Sequence[str] = ()) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": dict(properties or {}),
        "required": list(required),
        "additionalProperties": False,
    }


@dataclass(frozen=True, slots=True)
class ControlledWorkspaceSpec:
    workspace_ref: str
    root: str
    allowed_suffixes: tuple[str, ...] = (".py", ".pyi", ".toml", ".json", ".md", ".txt", ".yaml", ".yml", ".ini", ".cfg")
    max_file_bytes: int = 1024 * 1024

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any]) -> "ControlledWorkspaceSpec":
        workspace_ref = _require_ref(raw.get("workspace_ref"), "V4471_WORKSPACE_REF_INVALID")
        root = str(raw.get("root", "") or "").strip()
        if not root:
            raise ResidentBrainControlledWorkspaceError("V4471_WORKSPACE_ROOT_REQUIRED")
        suffixes_raw = raw.get("allowed_suffixes", cls.allowed_suffixes)
        if not isinstance(suffixes_raw, (list, tuple)) or not suffixes_raw:
            raise ResidentBrainControlledWorkspaceError("V4471_WORKSPACE_SUFFIXES_INVALID")
        suffixes: list[str] = []
        for item in suffixes_raw:
            value = str(item or "").strip().lower()
            if not value.startswith(".") or len(value) > 16 or any(ch not in ".abcdefghijklmnopqrstuvwxyz0123456789" for ch in value):
                raise ResidentBrainControlledWorkspaceError("V4471_WORKSPACE_SUFFIX_INVALID")
            if value not in suffixes:
                suffixes.append(value)
        return cls(
            workspace_ref=workspace_ref,
            root=root,
            allowed_suffixes=tuple(suffixes),
            max_file_bytes=_int(int(raw.get("max_file_bytes", 1024 * 1024)), "V4471_WORKSPACE_MAX_BYTES_INVALID", minimum=1024, maximum=16 * 1024 * 1024),
        )


@dataclass(frozen=True, slots=True)
class TaskArgumentSpec:
    name: str
    kind: str
    required: bool = False
    choices: tuple[str, ...] = ()
    pattern: str = ""
    max_length: int = 256
    minimum: int = -1_000_000
    maximum: int = 1_000_000

    @classmethod
    def from_mapping(cls, name: str, raw: Mapping[str, Any]) -> "TaskArgumentSpec":
        arg_name = str(name or "").strip()
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}", arg_name):
            raise ResidentBrainControlledWorkspaceError("V4471_TASK_ARGUMENT_NAME_INVALID")
        kind = str(raw.get("kind", "string") or "string").strip().lower()
        if kind not in {"string", "enum", "int", "bool"}:
            raise ResidentBrainControlledWorkspaceError("V4471_TASK_ARGUMENT_KIND_INVALID")
        required = bool(raw.get("required", False))
        choices_raw = raw.get("choices", [])
        if not isinstance(choices_raw, list):
            raise ResidentBrainControlledWorkspaceError("V4471_TASK_ARGUMENT_CHOICES_INVALID")
        choices = tuple(str(item) for item in choices_raw)
        if kind == "enum" and not choices:
            raise ResidentBrainControlledWorkspaceError("V4471_TASK_ARGUMENT_ENUM_CHOICES_REQUIRED")
        pattern = str(raw.get("pattern", "") or "")
        if pattern:
            try:
                re.compile(pattern)
            except re.error as exc:
                raise ResidentBrainControlledWorkspaceError("V4471_TASK_ARGUMENT_PATTERN_INVALID") from exc
        return cls(
            name=arg_name,
            kind=kind,
            required=required,
            choices=choices,
            pattern=pattern,
            max_length=_int(int(raw.get("max_length", 256)), "V4471_TASK_ARGUMENT_MAX_LENGTH_INVALID", minimum=1, maximum=4096),
            minimum=int(raw.get("minimum", -1_000_000)),
            maximum=int(raw.get("maximum", 1_000_000)),
        )

    def public_schema(self) -> dict[str, Any]:
        if self.kind == "bool":
            return {"type": "boolean"}
        if self.kind == "int":
            return {"type": "integer", "minimum": int(self.minimum), "maximum": int(self.maximum)}
        if self.kind == "enum":
            return {"type": "string", "enum": list(self.choices), "maxLength": int(self.max_length)}
        schema: dict[str, Any] = {"type": "string", "minLength": 1, "maxLength": int(self.max_length)}
        if self.pattern:
            schema["pattern"] = self.pattern
        return schema

    def public_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "kind": self.kind,
            "required": bool(self.required),
            "schema": self.public_schema(),
            "choices": list(self.choices),
            "pattern": self.pattern,
            "minimum": int(self.minimum),
            "maximum": int(self.maximum),
            "max_length": int(self.max_length),
            "has_default": False,
        }

    def validate(self, value: Any) -> str:
        if self.kind == "bool":
            if not isinstance(value, bool):
                raise ResidentBrainControlledWorkspaceError(f"V4471_TASK_ARGUMENT_TYPE_INVALID:{self.name}")
            return "true" if value else "false"
        if self.kind == "int":
            if isinstance(value, bool) or not isinstance(value, int) or not self.minimum <= int(value) <= self.maximum:
                raise ResidentBrainControlledWorkspaceError(f"V4471_TASK_ARGUMENT_RANGE_INVALID:{self.name}")
            return str(int(value))
        text = str(value or "")
        if not text or len(text) > self.max_length or any(ord(ch) < 32 for ch in text):
            raise ResidentBrainControlledWorkspaceError(f"V4471_TASK_ARGUMENT_TEXT_INVALID:{self.name}")
        if self.kind == "enum" and text not in self.choices:
            raise ResidentBrainControlledWorkspaceError(f"V4471_TASK_ARGUMENT_ENUM_INVALID:{self.name}")
        if self.pattern and re.fullmatch(self.pattern, text) is None:
            raise ResidentBrainControlledWorkspaceError(f"V4471_TASK_ARGUMENT_PATTERN_REJECTED:{self.name}")
        return text


@dataclass(frozen=True, slots=True)
class RegisteredTaskSpec:
    task_ref: str
    workspace_ref: str
    argv: tuple[str, ...]
    cwd_relative: str = ""
    timeout_ms: int = 30_000
    output_budget_bytes: int = 512 * 1024
    description: str = ""
    argument_specs: tuple[TaskArgumentSpec, ...] = ()
    allowed_side_effect_globs: tuple[str, ...] = ()

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any]) -> "RegisteredTaskSpec":
        task_ref = _require_ref(raw.get("task_ref"), "V4471_TASK_REF_INVALID")
        workspace_ref = _require_ref(raw.get("workspace_ref"), "V4471_TASK_WORKSPACE_REF_INVALID")
        argv_raw = raw.get("argv", [])
        if not isinstance(argv_raw, list) or not argv_raw or len(argv_raw) > 64:
            raise ResidentBrainControlledWorkspaceError("V4471_TASK_ARGV_INVALID")
        argv: list[str] = []
        referenced_args: set[str] = set()
        for token in argv_raw:
            text = str(token or "")
            if not text or len(text) > 4096 or "\x00" in text:
                raise ResidentBrainControlledWorkspaceError("V4471_TASK_ARGV_TOKEN_INVALID")
            if "{" in text or "}" in text:
                scrubbed = text.replace("{python}", "")
                for match in _ARG_PLACEHOLDER_RE.finditer(scrubbed):
                    referenced_args.add(match.group(1))
                    scrubbed = scrubbed.replace(match.group(0), "")
                if "{" in scrubbed or "}" in scrubbed:
                    raise ResidentBrainControlledWorkspaceError("V4471_TASK_ARGV_PLACEHOLDER_INVALID")
            argv.append(text)
        specs_raw = raw.get("arguments", {})
        if not isinstance(specs_raw, Mapping) or len(specs_raw) > MAX_TASK_ARGUMENTS:
            raise ResidentBrainControlledWorkspaceError("V4471_TASK_ARGUMENT_SCHEMA_INVALID")
        if any(not isinstance(value, Mapping) for value in specs_raw.values()):
            raise ResidentBrainControlledWorkspaceError("V4471_TASK_ARGUMENT_SCHEMA_ENTRY_INVALID")
        specs = tuple(TaskArgumentSpec.from_mapping(str(name), value) for name, value in specs_raw.items())
        spec_names = {item.name for item in specs}
        if referenced_args - spec_names:
            raise ResidentBrainControlledWorkspaceError("V4471_TASK_ARGV_ARGUMENT_SCHEMA_MISSING")
        effects_raw = raw.get("allowed_side_effect_globs", [])
        if not isinstance(effects_raw, list) or len(effects_raw) > 64:
            raise ResidentBrainControlledWorkspaceError("V4471_TASK_SIDE_EFFECT_GLOBS_INVALID")
        effects: list[str] = []
        for item in effects_raw:
            value = _safe_relative(item, "V4471_TASK_SIDE_EFFECT_GLOB_INVALID")
            if value not in effects:
                effects.append(value)
        return cls(
            task_ref=task_ref,
            workspace_ref=workspace_ref,
            argv=tuple(argv),
            cwd_relative=_safe_relative(raw.get("cwd_relative", ""), "V4471_TASK_CWD_INVALID", allow_empty=True),
            timeout_ms=_int(int(raw.get("timeout_ms", 30_000)), "V4471_TASK_TIMEOUT_INVALID", minimum=100, maximum=5 * 60 * 1000),
            output_budget_bytes=_int(int(raw.get("output_budget_bytes", 512 * 1024)), "V4471_TASK_OUTPUT_BUDGET_INVALID", minimum=4096, maximum=MAX_TASK_OUTPUT_CAPTURE_BYTES),
            description=str(raw.get("description", "") or "").strip()[:1000],
            argument_specs=specs,
            allowed_side_effect_globs=tuple(effects),
        )

    def public_argument_schema(self) -> dict[str, Any]:
        properties = {item.name: item.public_schema() for item in self.argument_specs}
        required = [item.name for item in self.argument_specs if item.required]
        return _object_argument_schema(properties, required=required)

    def public_dict(self) -> dict[str, Any]:
        return {
            "task_ref": self.task_ref,
            "workspace_ref": self.workspace_ref,
            "description": self.description,
            "timeout_ms": int(self.timeout_ms),
            "output_capture_budget_bytes": int(self.output_budget_bytes),
            "argument_schema": self.public_argument_schema(),
            "arguments": [item.public_dict() for item in self.argument_specs],
            "tested_resources_required": True,
            "tested_resources_min_items": 1,
            "tested_resources_max_items": 16,
            "allowed_side_effect_globs": list(self.allowed_side_effect_globs),
            "availability": {"state": "AVAILABLE", "block_reasons": []},
            "execution_materialization": "PRODUCT_LOCAL_ONLY",
            "raw_execution_recipe_exposed": False,
        }

    def validate_arguments(self, raw: Mapping[str, Any]) -> dict[str, str]:
        if not isinstance(raw, Mapping) or len(raw) > MAX_TASK_ARGUMENTS:
            raise ResidentBrainControlledWorkspaceError("V4471_TASK_ARGUMENTS_INVALID")
        specs = {item.name: item for item in self.argument_specs}
        extra = sorted(str(key) for key in set(raw) - set(specs))
        if extra:
            raise ResidentBrainControlledWorkspaceError("V4471_TASK_ARGUMENT_NOT_ALLOWED:" + ",".join(extra))
        result: dict[str, str] = {}
        for name, spec in specs.items():
            if name not in raw:
                if spec.required:
                    raise ResidentBrainControlledWorkspaceError(f"V4471_TASK_ARGUMENT_REQUIRED:{name}")
                continue
            result[name] = spec.validate(raw[name])
        return result


@dataclass(frozen=True, slots=True)
class ResidentBrainControlledWorkspaceConfig:
    enabled: bool = False
    blueprint_artifact_dir: str = "runs/latest/resident_brain_controlled_workspace/blueprints"
    log_artifact_dir: str = "runs/latest/resident_brain_controlled_workspace/logs"
    workspaces: tuple[ControlledWorkspaceSpec, ...] = ()
    tasks: tuple[RegisteredTaskSpec, ...] = ()
    schema: str = CONTROLLED_WORKSPACE_CONFIG_SCHEMA

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any]) -> "ResidentBrainControlledWorkspaceConfig":
        if str(raw.get("schema", CONTROLLED_WORKSPACE_CONFIG_SCHEMA)) != CONTROLLED_WORKSPACE_CONFIG_SCHEMA:
            raise ResidentBrainControlledWorkspaceError("V4471_CONFIG_SCHEMA_INVALID")
        enabled = raw.get("enabled", False)
        if not isinstance(enabled, bool):
            raise ResidentBrainControlledWorkspaceError("V4471_CONFIG_ENABLED_INVALID")
        workspaces_raw = raw.get("workspaces", [])
        tasks_raw = raw.get("tasks", [])
        if not isinstance(workspaces_raw, list) or not isinstance(tasks_raw, list):
            raise ResidentBrainControlledWorkspaceError("V4471_CONFIG_COLLECTION_INVALID")
        if any(not isinstance(item, Mapping) for item in workspaces_raw) or any(not isinstance(item, Mapping) for item in tasks_raw):
            raise ResidentBrainControlledWorkspaceError("V4471_CONFIG_COLLECTION_ENTRY_INVALID")
        workspaces = tuple(ControlledWorkspaceSpec.from_mapping(item) for item in workspaces_raw)
        tasks = tuple(RegisteredTaskSpec.from_mapping(item) for item in tasks_raw)
        workspace_refs = {item.workspace_ref for item in workspaces}
        if len(workspace_refs) != len(workspaces):
            raise ResidentBrainControlledWorkspaceError("V4471_WORKSPACE_REF_DUPLICATE")
        task_refs = {item.task_ref for item in tasks}
        if len(task_refs) != len(tasks):
            raise ResidentBrainControlledWorkspaceError("V4471_TASK_REF_DUPLICATE")
        if any(item.workspace_ref not in workspace_refs for item in tasks):
            raise ResidentBrainControlledWorkspaceError("V4471_TASK_WORKSPACE_UNKNOWN")
        if enabled and not workspaces:
            raise ResidentBrainControlledWorkspaceError("V4471_ENABLED_REQUIRES_WORKSPACE")
        return cls(
            enabled=enabled,
            blueprint_artifact_dir=str(raw.get("blueprint_artifact_dir", cls.blueprint_artifact_dir) or cls.blueprint_artifact_dir),
            log_artifact_dir=str(raw.get("log_artifact_dir", cls.log_artifact_dir) or cls.log_artifact_dir),
            workspaces=workspaces,
            tasks=tasks,
        )

    @classmethod
    def from_file(cls, path: str | Path | None) -> "ResidentBrainControlledWorkspaceConfig":
        if path is None or not str(path):
            return cls()
        resolved = Path(path).expanduser().resolve(strict=False)
        try:
            raw = json.loads(resolved.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return cls()
        except Exception as exc:
            raise ResidentBrainControlledWorkspaceError(f"V4471_CONFIG_READ_FAILED:{type(exc).__name__}:{exc}") from exc
        if not isinstance(raw, Mapping):
            raise ResidentBrainControlledWorkspaceError("V4471_CONFIG_OBJECT_REQUIRED")
        return cls.from_mapping(raw)


@dataclass(frozen=True, slots=True)
class _ResolvedWorkspace:
    spec: ControlledWorkspaceSpec
    root: Path


@dataclass(frozen=True, slots=True)
class _ResolvedTask:
    spec: RegisteredTaskSpec
    workspace: _ResolvedWorkspace
    cwd: Path


class ResidentBrainControlledWorkspaceService:
    def __init__(
        self,
        *,
        config: ResidentBrainControlledWorkspaceConfig,
        project_root: str | Path,
        source_authority: ResidentBrainMinimalBodyService | None = None,
        now_ms: Any | None = None,
    ) -> None:
        self._config = config
        self._project_root = Path(project_root).expanduser().resolve(strict=False)
        self._source_authority = source_authority
        self._now_ms = now_ms or _now_ms
        self._workspaces: dict[str, _ResolvedWorkspace] = {}
        self._tasks: dict[str, _ResolvedTask] = {}
        for spec in config.workspaces:
            root = Path(spec.root).expanduser()
            if not root.is_absolute():
                root = self._project_root / root
            resolved_root = root.resolve(strict=False)
            if not resolved_root.is_dir():
                raise ResidentBrainControlledWorkspaceError(f"V4471_WORKSPACE_ROOT_NOT_FOUND:{spec.workspace_ref}")
            self._workspaces[spec.workspace_ref] = _ResolvedWorkspace(spec, resolved_root)
        for spec in config.tasks:
            workspace = self._workspaces[spec.workspace_ref]
            cwd = workspace.root if not spec.cwd_relative else _inside(workspace.root, spec.cwd_relative)
            if not cwd.is_dir():
                raise ResidentBrainControlledWorkspaceError(f"V4471_TASK_CWD_NOT_FOUND:{spec.task_ref}")
            self._tasks[spec.task_ref] = _ResolvedTask(spec, workspace, cwd)
        self._blueprint_dir = self._resolve_artifact_dir(config.blueprint_artifact_dir)
        self._log_dir = self._resolve_artifact_dir(config.log_artifact_dir)
        self._issued_logs: dict[str, dict[str, Path]] = {}
        self._issued_log_lineage: dict[str, dict[str, dict[str, Any]]] = {}
        self._issued_task_refs: dict[str, set[str]] = {}
        self._issued_task_ref_lineage: dict[str, dict[str, dict[str, Any]]] = {}
        self._issued_edit_source_versions: dict[str, dict[str, dict[str, Any]]] = {}
        self._latest_task_run_by_session_task: dict[str, dict[str, dict[str, Any]]] = {}
        self._runtime_dispatch_count = 0
        self._runner_receipt_count = 0
        self._task_catalog_search_count = 0
        self._task_catalog_expand_count = 0
        self._edit_count = 0
        self._task_count = 0
        self._log_read_count = 0
        self._state_lock = threading.RLock()
        self._active_task_pids: set[int] = set()
        self._managed_process_terminated_count = 0
        self._released_session_count = 0
        self._released_session_ref_count = 0

    def release_session(self, session_id: str) -> dict[str, int]:
        session = str(session_id or "").strip()
        if not session:
            raise ResidentBrainControlledWorkspaceError("V4471_RELEASE_SESSION_ID_REQUIRED")
        with self._state_lock:
            if self._active_task_pids:
                raise ResidentBrainControlledWorkspaceError("V4471_RELEASE_ACTIVE_TASK_FORBIDDEN")
        released_refs = (
            len(self._issued_logs.get(session, {}))
            + len(self._issued_task_refs.get(session, set()))
            + len(self._issued_edit_source_versions.get(session, {}))
            + len(self._latest_task_run_by_session_task.get(session, {}))
        )
        self._issued_logs.pop(session, None)
        self._issued_log_lineage.pop(session, None)
        self._issued_task_refs.pop(session, None)
        self._issued_task_ref_lineage.pop(session, None)
        self._issued_edit_source_versions.pop(session, None)
        self._latest_task_run_by_session_task.pop(session, None)
        self._released_session_count += 1
        self._released_session_ref_count += released_refs
        return {"released_session_count": 1, "released_session_ref_count": released_refs}

    def _resolve_artifact_dir(self, raw: str) -> Path:
        path = Path(str(raw or "")).expanduser()
        if not path.is_absolute():
            path = self._project_root / path
        path = path.resolve(strict=False)
        path.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def enabled(self) -> bool:
        return bool(self._config.enabled)

    def attach_source_authority(self, source_authority: ResidentBrainMinimalBodyService) -> None:
        if self._source_authority is not None and self._source_authority is not source_authority:
            raise ResidentBrainControlledWorkspaceError("V4471_SOURCE_AUTHORITY_ALREADY_ATTACHED")
        self._source_authority = source_authority

    def readonly_source_roots(self) -> tuple[dict[str, Any], ...]:
        if not self.enabled:
            return ()
        return tuple(
            {
                "workspace_ref": item.spec.workspace_ref,
                "root": str(item.root),
                "allowed_suffixes": list(item.spec.allowed_suffixes),
            }
            for item in self._workspaces.values()
        )

    @staticmethod
    def bindings() -> tuple[BrainToolCapabilityBinding, ...]:
        return (
            BrainToolCapabilityBinding(
                binding_id=TASK_CATALOG_SEARCH_BINDING_ID,
                capability_ref=TASK_CATALOG_SEARCH_CAPABILITY_REF,
                capability_family="WORKSPACE_READ",
                effect_class="READ_ONLY",
                owner_id=TASK_CATALOG_SEARCH_OWNER_ID,
                target_ref="resident.authorized.workspace.registered_tasks",
                operation_ref="search_registered_tasks",
                profile_ref="resident.workspace.task_catalog.v0_1",
                result_schema="resident_body_workspace_registered_task_catalog_search_result_v0_1",
                description=(
                    "Search product-registered build/test tasks when the exact task_ref is not yet known. Use this discovery "
                    "capability before run_registered_task whenever only a framework/tool/purpose name is known. Results disclose "
                    "the exact product-issued task_ref, purpose, workspace, typed argument schema, timeout, side-effect scope and "
                    "availability, never argv/cwd/shell; copy the returned task_ref exactly rather than guessing one."
                ),
                semantic_tags=("workspace", "task", "registered_task", "catalog", "discovery", "search", "build", "test", "read_only"),
                argument_schema=_object_argument_schema(
                    {
                        "query": {"type": "string", "minLength": 1, "maxLength": 320},
                        "limit": {"type": "integer", "minimum": 1, "maximum": MAX_TASK_CATALOG_RESULTS},
                    },
                    required=("query",),
                ),
                produces=(
                    BrainCapabilityFactProduction(
                        fact_kind=FACT_SESSION_ISSUED_REGISTERED_TASK_REF,
                        relation=FACT_RELATION_SCALAR,
                        output_bindings=(("matches[].task_ref", "task_ref"),),
                    ),
                ),
                deadline_ms=2_000,
                max_output_bytes=MAX_INLINE_TOOL_OUTPUT_BYTES,
            ),
            BrainToolCapabilityBinding(
                binding_id=TASK_CATALOG_EXPAND_BINDING_ID,
                capability_ref=TASK_CATALOG_EXPAND_CAPABILITY_REF,
                capability_family="WORKSPACE_READ",
                effect_class="READ_ONLY",
                owner_id=TASK_CATALOG_EXPAND_OWNER_ID,
                target_ref="resident.authorized.workspace.registered_tasks",
                operation_ref="expand_registered_task",
                profile_ref="resident.workspace.task_catalog.v0_1",
                result_schema="resident_body_workspace_registered_task_catalog_expand_result_v0_1",
                description=(
                    "Expand one exact product-issued task_ref returned by registered-task catalog search into its typed public "
                    "task contract without exposing argv/cwd/shell. A framework/tool name or descriptive word is not a task_ref."
                ),
                semantic_tags=("workspace", "task", "catalog", "exact", "read_only"),
                argument_schema=_object_argument_schema(
                    {"task_ref": {"type": "string", "pattern": r"^[A-Za-z0-9_.:-]{1,256}$"}},
                    required=("task_ref",),
                ),
                requires=(
                    BrainCapabilityFactRequirement(
                        fact_kind=FACT_SESSION_ISSUED_REGISTERED_TASK_REF,
                        relation=FACT_RELATION_SCALAR,
                        argument_bindings=(("task_ref", "task_ref"),),
                        discovery_semantics=("registered_task", "task", "catalog", "search"),
                        detail="Requires an exact same-session registered task reference issued by task catalog discovery.",
                    ),
                ),
                deadline_ms=2_000,
                max_output_bytes=MAX_INLINE_TOOL_OUTPUT_BYTES,
            ),
            BrainToolCapabilityBinding(
                binding_id=EDIT_BINDING_ID,
                capability_ref=EDIT_CAPABILITY_REF,
                capability_family="CONTROLLED_TASK",
                effect_class="BOUNDED_WORKSPACE_TASK",
                owner_id=EDIT_OWNER_ID,
                target_ref="resident.authorized.workspace",
                operation_ref="guarded_replace",
                profile_ref="resident.workspace.edit.v0_1",
                result_schema="resident_body_workspace_guarded_replace_result_v0_1",
                description=(
                    "Apply an exact bounded replacement to one same-session opaque source resource in a product-authorized workspace. "
                    "Arguments require resource_ref, expected_sha256 and explicit replace_exact patch operations; raw host locations are rejected."
                ),
                semantic_tags=("workspace", "edit", "hash_guard", "atomic_replace", "side_effect"),
                argument_schema=_object_argument_schema(
                    {
                        "resource_ref": {"type": "string", "pattern": r"^res\.src\.[0-9a-f]{24}$"},
                        "expected_sha256": {"type": "string", "pattern": r"^sha256:[0-9a-f]{64}$"},
                        "patch": {
                            "type": "array", "minItems": 1, "maxItems": MAX_PATCH_OPERATIONS,
                            "items": {
                                "type": "object",
                                "properties": {
                                    "kind": {"type": "string", "enum": ["replace_exact"]},
                                    "old": {"type": "string", "minLength": 1, "maxLength": MAX_PATCH_TEXT_CHARS},
                                    "new": {"type": "string", "maxLength": MAX_PATCH_TEXT_CHARS},
                                    "expected_occurrences": {"type": "integer", "minimum": 1, "maximum": 1000},
                                },
                                "required": ["kind", "old", "new", "expected_occurrences"],
                                "additionalProperties": False,
                            },
                        },
                    },
                    required=("resource_ref", "expected_sha256", "patch"),
                ),
                requires=(
                    BrainCapabilityFactRequirement(
                        fact_kind=FACT_SOURCE_CONTENT_VERSION,
                        relation=FACT_RELATION_CORRELATED,
                        argument_bindings=(("resource_ref", "resource_ref"), ("expected_sha256", "expected_sha256")),
                        discovery_semantics=("workspace", "read", "source", "hash"),
                        detail="Requires one current same-session source version pair issued by workspace.read or a prior guarded edit result.",
                    ),
                ),
                produces=(
                    BrainCapabilityFactProduction(
                        fact_kind=FACT_SOURCE_CONTENT_VERSION,
                        relation=FACT_RELATION_CORRELATED,
                        output_bindings=(("resource_ref", "resource_ref"), ("after_sha256", "expected_sha256")),
                    ),
                ),
                deadline_ms=30_000,
                max_output_bytes=MAX_INLINE_TOOL_OUTPUT_BYTES,
            ),
            BrainToolCapabilityBinding(
                binding_id=TASK_BINDING_ID,
                capability_ref=TASK_CAPABILITY_REF,
                capability_family="BUILD_TEST",
                effect_class="BOUNDED_WORKSPACE_TASK",
                owner_id=TASK_OWNER_ID,
                target_ref="resident.authorized.workspace",
                operation_ref="run_registered_task",
                profile_ref="resident.workspace.task.v0_1",
                result_schema="resident_body_workspace_registered_task_result_v0_1",
                description=(
                    "Run one exact product-registered build/test task. task_ref must be copied from registered-task catalog "
                    "search/expand, and tested_resources must use same-session opaque resource_ref plus expected_sha256 facts obtained "
                    "from workspace source discovery/read. Do not guess task_ref or resource identity. argv/cwd/shell remain "
                    "product-owned and are never exposed."
                ),
                semantic_tags=("workspace", "build", "test", "registered_task", "side_effect"),
                argument_schema=_object_argument_schema(
                    {
                        "task_ref": {"type": "string", "pattern": r"^[A-Za-z0-9_.:-]{1,256}$"},
                        "arguments": {"type": "object", "maxProperties": MAX_TASK_ARGUMENTS},
                        "tested_resources": {
                            "type": "array", "minItems": 1, "maxItems": 16,
                            "items": {
                                "type": "object",
                                "properties": {
                                    "resource_ref": {"type": "string", "pattern": r"^res\.src\.[0-9a-f]{24}$"},
                                    "expected_sha256": {"type": "string", "pattern": r"^sha256:[0-9a-f]{64}$"},
                                },
                                "required": ["resource_ref", "expected_sha256"],
                                "additionalProperties": False,
                            },
                        },
                    },
                    required=("task_ref", "arguments", "tested_resources"),
                ),
                requires=(
                    BrainCapabilityFactRequirement(
                        fact_kind=FACT_SESSION_ISSUED_REGISTERED_TASK_REF,
                        relation=FACT_RELATION_SCALAR,
                        argument_bindings=(("task_ref", "task_ref"),),
                        discovery_semantics=("registered_task", "task", "catalog", "search"),
                        detail="Requires an exact same-session registered task reference issued by task catalog discovery.",
                    ),
                    BrainCapabilityFactRequirement(
                        fact_kind=FACT_SOURCE_CONTENT_VERSION,
                        relation=FACT_RELATION_CORRELATED_SET,
                        argument_bindings=(("tested_resources[].resource_ref", "resource_ref"), ("tested_resources[].expected_sha256", "expected_sha256")),
                        discovery_semantics=("workspace", "search", "read", "source", "hash"),
                        detail="Requires one or more current same-session source version pairs for tested_resources.",
                    ),
                ),
                produces=(
                    BrainCapabilityFactProduction(
                        fact_kind=FACT_RUN_BOUND_LOG_REF,
                        relation=FACT_RELATION_SCALAR,
                        output_bindings=(("log_ref", "log_ref"),),
                    ),
                    BrainCapabilityFactProduction(
                        fact_kind=FACT_TESTED_RESOURCE_VERSION_SET,
                        relation=FACT_RELATION_CORRELATED_SET,
                        output_bindings=(("tested_resources[].resource_ref", "resource_ref"), ("tested_resources[].current_sha256", "expected_sha256")),
                    ),
                    BrainCapabilityFactProduction(
                        fact_kind=FACT_REGISTERED_TASK_RUN_RESULT,
                        relation=FACT_RELATION_CORRELATED,
                        output_bindings=(("task_ref", "task_ref"), ("status", "status"), ("log_ref", "log_ref")),
                    ),
                ),
                deadline_ms=5 * 60 * 1000,
                max_output_bytes=MAX_INLINE_TOOL_OUTPUT_BYTES,
            ),
            BrainToolCapabilityBinding(
                binding_id=LOG_READ_BINDING_ID,
                capability_ref=LOG_READ_CAPABILITY_REF,
                capability_family="FILE_READ",
                effect_class="READ_ONLY",
                owner_id=LOG_READ_OWNER_ID,
                target_ref="resident.workspace.task.log",
                operation_ref="read_log",
                profile_ref="resident.workspace.log.v0_1",
                result_schema="resident_body_workspace_log_read_result_v0_1",
                description=(
                    "Read a bounded continuation window from one opaque res.log.* reference issued to this BE4 session by a registered task result."
                ),
                semantic_tags=("workspace", "task", "log", "read_only", "opaque_resource"),
                argument_schema=_object_argument_schema(
                    {
                        "log_ref": {"type": "string", "pattern": r"^res\.log\.[0-9a-f]{24}$"},
                        "offset": {"type": "integer", "minimum": 0},
                        "max_chars": {"type": "integer", "minimum": 1, "maximum": MAX_LOG_READ_CHARS},
                    },
                    required=("log_ref",),
                ),
                requires=(
                    BrainCapabilityFactRequirement(
                        fact_kind=FACT_RUN_BOUND_LOG_REF,
                        relation=FACT_RELATION_SCALAR,
                        argument_bindings=(("log_ref", "log_ref"),),
                        discovery_semantics=("registered_task", "run", "test", "log"),
                        detail="Requires a same-session run-bound log reference issued by an actual registered task result.",
                    ),
                ),
                deadline_ms=2_000,
                max_output_bytes=MAX_INLINE_TOOL_OUTPUT_BYTES,
            ),
        )

    def owners(self) -> Mapping[str, Any]:
        if not self.enabled:
            return {}
        return {
            TASK_CATALOG_SEARCH_OWNER_ID: self._task_catalog_search_owner,
            TASK_CATALOG_EXPAND_OWNER_ID: self._task_catalog_expand_owner,
            EDIT_OWNER_ID: self._edit_owner,
            TASK_OWNER_ID: self._task_owner,
            LOG_READ_OWNER_ID: self._log_read_owner,
        }

    def _local_result(self, plan: BrainToolCapabilityPlan, *, reason: str, output: Mapping[str, Any]) -> LocalToolCapabilityResult:
        now = int(self._now_ms())
        return LocalToolCapabilityResult(
            ok=True,
            reason=reason,
            owner_id=plan.owner_id,
            target_ref=plan.target_ref,
            output_schema=plan.result_schema,
            output=dict(output),
            observed_at_ms=now,
            expires_at_ms=now + 2 * 60 * 1000,
            provenance_refs=(plan.plan_id, plan.route_ticket_id),
        )

    def _resolve_brain_resource(self, plan: BrainToolCapabilityPlan, resource_ref: str) -> dict[str, Any]:
        if self._source_authority is None:
            raise ResidentBrainControlledWorkspaceError("V4471_SOURCE_AUTHORITY_NOT_ATTACHED")
        record = dict(self._source_authority.resolve_issued_resource(plan.session_id, resource_ref))
        workspace_ref = str(record.get("workspace_ref", ""))
        workspace = self._workspaces.get(workspace_ref)
        if workspace is None:
            raise ResidentBrainControlledWorkspaceError("V4471_RESOURCE_WORKSPACE_NOT_AUTHORIZED")
        absolute = record.get("absolute_file")
        if not isinstance(absolute, Path):
            raise ResidentBrainControlledWorkspaceError("V4471_RESOURCE_INTERNAL_LOCATION_INVALID")
        try:
            absolute.resolve(strict=False).relative_to(workspace.root)
        except ValueError as exc:
            raise ResidentBrainControlledWorkspaceError("V4471_RESOURCE_WORKSPACE_MISMATCH") from exc
        if absolute.suffix.lower() not in set(workspace.spec.allowed_suffixes):
            raise ResidentBrainControlledWorkspaceError("V4471_RESOURCE_SUFFIX_NOT_AUTHORIZED")
        return record

    @staticmethod
    def _validate_patch(raw: Any) -> tuple[dict[str, Any], ...]:
        if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_PATCH_OPERATIONS:
            raise ResidentBrainControlledWorkspaceError("V4471_PATCH_OPERATIONS_INVALID")
        result: list[dict[str, Any]] = []
        for item in raw:
            if not isinstance(item, Mapping):
                raise ResidentBrainControlledWorkspaceError("V4471_PATCH_OPERATION_OBJECT_REQUIRED")
            allowed = {"kind", "old", "new", "expected_occurrences"}
            extra = sorted(str(key) for key in set(item) - allowed)
            if extra:
                raise ResidentBrainControlledWorkspaceError("V4471_PATCH_OPERATION_FIELD_FORBIDDEN:" + ",".join(extra))
            if str(item.get("kind", "")) != "replace_exact":
                raise ResidentBrainControlledWorkspaceError("V4471_PATCH_KIND_UNSUPPORTED")
            old = str(item.get("old", ""))
            new = str(item.get("new", ""))
            if not old or len(old) > MAX_PATCH_TEXT_CHARS or len(new) > MAX_PATCH_TEXT_CHARS:
                raise ResidentBrainControlledWorkspaceError("V4471_PATCH_TEXT_INVALID")
            expected = _int(int(item.get("expected_occurrences", 1)), "V4471_PATCH_EXPECTED_OCCURRENCES_INVALID", minimum=1, maximum=1000)
            result.append({"kind": "replace_exact", "old": old, "new": new, "expected_occurrences": expected})
        return tuple(result)

    def _write_blueprint_and_run(self, *, op: str, request: Mapping[str, Any], operation_context: BrainOperationContext | None) -> dict[str, Any]:
        if op == EDIT_RUNTIME_OP:
            spec = "workspace.guarded_replace"
        elif op == TASK_RUNTIME_OP:
            spec = "workspace.run_registered_task"
        else:
            raise ResidentBrainControlledWorkspaceError("V4471_RUNTIME_OP_UNSUPPORTED")
        artifact_id = uuid.uuid4().hex
        artifact_file = self._blueprint_dir / f"brain_workspace_action_{artifact_id}.blueprint_v2.json"
        payload = {
            "schema": "blueprint_v2",
            "schema_version": 1,
            "name": f"Resident Brain Controlled Workspace {op}",
            "entry_node": "start",
            "settings": {"run_timeout_ms": 5 * 60 * 1000},
            "nodes": [
                {"id": "start", "spec": "core.start", "title": "Start", "position": {"x": 0, "y": 0}, "params": {}, "enabled": True, "note": "", "ui": {}},
                {"id": "workspace_action", "spec": spec, "title": "Controlled Workspace Action", "position": {"x": 260, "y": 0}, "params": {"request": dict(request)}, "enabled": True, "note": "", "ui": {}},
            ],
            "edges": [
                {"id": "start_to_action", "kind": "exec", "src_node": "start", "src_port": "success", "dst_node": "workspace_action", "dst_port": "exec_in", "enabled": True, "label": "", "note": ""}
            ],
            "resources": [], "groups": [], "watchers": [],
            "meta": {
                "resident_brain_controlled_workspace": True,
                "normal_saved_blueprint": True,
                "canonical_unique_runner_required": True,
                "validation_fixture": False,
            },
        }
        artifact_file.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        compiled = compile_saved_blueprint_product(artifact_file)
        self._runtime_dispatch_count += 1
        run = run_compiled_blueprint_product(
            compiled,
            services=RuntimeServiceBundle(
                controlled_workspace_executor=lambda **kwargs: self._runtime_executor(
                    operation_context=operation_context, **kwargs
                )
            ),
            run_timeout_ms=5 * 60 * 1000,
        )
        receipt = dict(run.result.data_outputs.get("workspace_action", {}) or {})
        self._runner_receipt_count += 1
        if not run.result.ok and not receipt:
            raise ResidentBrainControlledWorkspaceError(f"V4471_CANONICAL_RUN_FAILED:{run.result.error}")
        if receipt.get("schema") != CONTROLLED_WORKSPACE_RUNTIME_RECEIPT_SCHEMA:
            raise ResidentBrainControlledWorkspaceError("V4471_CANONICAL_RECEIPT_MISSING")
        public = dict(receipt.get("public", {}) or {})
        public.update(
            {
                "artifact_ref": "bp.action." + sha256(artifact_id.encode("ascii")).hexdigest()[:24],
                "saved_blueprint_v2": True,
                "runtime_plan_compiled": True,
                "unique_runner_used": True,
                "runner_run_id": str(run.result.run_id or "")[:256],
                "runner_ok": bool(run.result.ok),
            }
        )
        return public

    def _issue_task_ref(self, session_id: str, task_ref: str) -> None:
        session = str(session_id or "").strip()
        ref = str(task_ref or "").strip()
        if not session or not ref:
            raise ResidentBrainControlledWorkspaceError("RTU1_TASK_CATALOG_ISSUANCE_INVALID")
        self._issued_task_refs.setdefault(session, set()).add(ref)
        self._issued_task_ref_lineage.setdefault(session, {})[ref] = {
            "issued_at_ms": max(1, int(self._now_ms())),
            "issuer": TASK_CATALOG_SEARCH_OWNER_ID,
        }

    def _require_issued_task_ref(self, session_id: str, task_ref: str) -> None:
        issued = self._issued_task_refs.get(str(session_id or "").strip(), set())
        if task_ref not in issued:
            raise ResidentBrainControlledWorkspaceError("RTU1_TASK_CATALOG_TASK_REF_NOT_ISSUED")

    def _task_catalog_rows(self) -> tuple[dict[str, Any], ...]:
        return tuple(self._tasks[key].spec.public_dict() for key in sorted(self._tasks))

    def _task_catalog_search_owner(self, plan: BrainToolCapabilityPlan) -> LocalToolCapabilityResult:
        args = dict(plan.request_arguments or {})
        query = str(args.get("query") or plan.request_summary or "").strip()
        if not query or len(query) > 320:
            raise ResidentBrainControlledWorkspaceError("RTU1_TASK_CATALOG_QUERY_INVALID")
        limit_raw = args.get("limit", MAX_TASK_CATALOG_RESULTS)
        if isinstance(limit_raw, bool) or not isinstance(limit_raw, int) or not 1 <= limit_raw <= MAX_TASK_CATALOG_RESULTS:
            raise ResidentBrainControlledWorkspaceError("RTU1_TASK_CATALOG_LIMIT_INVALID")
        terms = tuple(dict.fromkeys(re.findall(r"[A-Za-z0-9_.:-]{2,80}", query.lower())))[:12]
        scored: list[tuple[int, dict[str, Any]]] = []
        for row in self._task_catalog_rows():
            haystack = " ".join(
                [
                    str(row.get("task_ref", "")),
                    str(row.get("workspace_ref", "")),
                    str(row.get("description", "")),
                    " ".join(str(item.get("name", "")) for item in row.get("arguments", []) if isinstance(item, Mapping)),
                ]
            ).lower()
            matched = sum(1 for term in terms if term in haystack) if terms else 1
            if matched <= 0:
                continue
            exact_bonus = 100 if query.lower() == str(row.get("task_ref", "")).lower() else 0
            scored.append((exact_bonus + matched * 10, row))
        scored.sort(key=lambda item: (-item[0], str(item[1].get("task_ref", ""))))
        matches = []
        for score, row in scored[: int(limit_raw)]:
            item = dict(row)
            item["score"] = score
            self._issue_task_ref(plan.session_id, str(item.get("task_ref", "") or ""))
            item["task_ref_issued_to_session"] = True
            matches.append(item)
        catalog_digest = _digest(self._task_catalog_rows())
        self._task_catalog_search_count += 1
        return self._local_result(
            plan,
            reason="RTU1_REGISTERED_TASK_CATALOG_SEARCH_READY",
            output={
                "query": query,
                "catalog_digest": catalog_digest,
                "registered_task_count": len(self._tasks),
                "match_count": len(matches),
                "matches": matches,
                "bounded": True,
                "authoritative_product_registry": True,
                "execution_materialization": "PRODUCT_LOCAL_ONLY",
                "raw_execution_recipe_exposed": False,
            },
        )

    def _task_catalog_expand_owner(self, plan: BrainToolCapabilityPlan) -> LocalToolCapabilityResult:
        args = dict(plan.request_arguments or {})
        task_ref = _require_ref(args.get("task_ref") or plan.request_summary, "RTU1_TASK_CATALOG_TASK_REF_INVALID")
        self._require_issued_task_ref(plan.session_id, task_ref)
        task = self._tasks.get(task_ref)
        if task is None:
            raise ResidentBrainControlledWorkspaceError("RTU1_TASK_CATALOG_TASK_NOT_FOUND")
        self._task_catalog_expand_count += 1
        return self._local_result(
            plan,
            reason="RTU1_REGISTERED_TASK_CATALOG_EXPAND_READY",
            output={
                "task": task.spec.public_dict(),
                "catalog_digest": _digest(self._task_catalog_rows()),
                "authoritative_product_registry": True,
                "read_only": True,
                "execution_authority": False,
            },
        )

    def _edit_owner(self, plan: BrainToolCapabilityPlan, *, operation_context: BrainOperationContext | None = None) -> LocalToolCapabilityResult:
        args = dict(plan.request_arguments or {})
        allowed = {"resource_ref", "expected_sha256", "patch"}
        extra = sorted(str(key) for key in set(args) - allowed)
        if extra:
            raise ResidentBrainControlledWorkspaceError("V4471_EDIT_ARGUMENT_FIELD_FORBIDDEN:" + ",".join(extra))
        resource_ref = _require_ref(args.get("resource_ref"), "V4471_EDIT_RESOURCE_REF_INVALID")
        expected_sha = _require_sha(args.get("expected_sha256"), "V4471_EDIT_EXPECTED_SHA_INVALID")
        patch = self._validate_patch(args.get("patch"))
        resource = self._resolve_brain_resource(plan, resource_ref)
        request = {
            "workspace_ref": resource["workspace_ref"],
            "resource_ref": resource_ref,
            "relative_name": resource["relative_name"],
            "expected_sha256": expected_sha,
            "patch": list(patch),
        }
        output = self._write_blueprint_and_run(op=EDIT_RUNTIME_OP, request=request, operation_context=operation_context)
        after_sha = str(output.get("after_sha256", output.get("actual_sha256", "")) or "")
        if after_sha.startswith("sha256:"):
            self._issued_edit_source_versions.setdefault(plan.session_id, {})[resource_ref] = {
                "resource_ref": resource_ref,
                "expected_sha256": after_sha,
                "issued_at_ms": max(1, int(self._now_ms())),
                "issuer": EDIT_OWNER_ID,
                "runner_run_id": str(output.get("runner_run_id", "") or "")[:256],
            }
        self._edit_count += 1
        return self._local_result(plan, reason="V4471_GUARDED_EDIT_RESULT_READY", output=output)

    def _task_owner(self, plan: BrainToolCapabilityPlan, *, operation_context: BrainOperationContext | None = None) -> LocalToolCapabilityResult:
        args = dict(plan.request_arguments or {})
        allowed = {"task_ref", "arguments", "tested_resources"}
        extra = sorted(str(key) for key in set(args) - allowed)
        if extra:
            raise ResidentBrainControlledWorkspaceError("V4471_TASK_ARGUMENT_FIELD_FORBIDDEN:" + ",".join(extra))
        task_ref = _require_ref(args.get("task_ref"), "V4471_TASK_REF_INVALID")
        self._require_issued_task_ref(plan.session_id, task_ref)
        task = self._tasks.get(task_ref)
        if task is None:
            raise ResidentBrainControlledWorkspaceError("V4471_TASK_NOT_REGISTERED")
        typed_args = task.spec.validate_arguments(args.get("arguments", {}) if isinstance(args.get("arguments", {}), Mapping) else {})
        tested_raw = args.get("tested_resources", [])
        if not isinstance(tested_raw, list) or not 1 <= len(tested_raw) <= 16:
            raise ResidentBrainControlledWorkspaceError("V4471_TESTED_RESOURCES_INVALID")
        tested: list[dict[str, Any]] = []
        for item in tested_raw:
            if not isinstance(item, Mapping):
                raise ResidentBrainControlledWorkspaceError("V4471_TESTED_RESOURCE_OBJECT_REQUIRED")
            resource_ref = _require_ref(item.get("resource_ref"), "V4471_TESTED_RESOURCE_REF_INVALID")
            expected_sha = _require_sha(item.get("expected_sha256"), "V4471_TESTED_RESOURCE_SHA_INVALID")
            resource = self._resolve_brain_resource(plan, resource_ref)
            if resource["workspace_ref"] != task.spec.workspace_ref:
                raise ResidentBrainControlledWorkspaceError("V4471_TESTED_RESOURCE_TASK_WORKSPACE_MISMATCH")
            tested.append(
                {
                    "resource_ref": resource_ref,
                    "relative_name": resource["relative_name"],
                    "expected_sha256": expected_sha,
                }
            )
        request = {
            "task_ref": task_ref,
            "workspace_ref": task.spec.workspace_ref,
            "arguments": typed_args,
            "tested_resources": tested,
        }
        output = self._write_blueprint_and_run(op=TASK_RUNTIME_OP, request=request, operation_context=operation_context)
        self._task_count += 1
        log_ref = str(output.get("log_ref", "") or "")
        internal_log_file = str(output.pop("_internal_log_file", "") or "")
        if log_ref and internal_log_file:
            self._issued_logs.setdefault(plan.session_id, {})[log_ref] = Path(internal_log_file)
            self._issued_log_lineage.setdefault(plan.session_id, {})[log_ref] = {
                "issued_at_ms": max(1, int(self._now_ms())),
                "issuer": TASK_OWNER_ID,
                "task_ref": task_ref,
                "runner_run_id": str(output.get("runner_run_id", "") or "")[:256],
                "status": str(output.get("status", "") or "")[:64],
            }
        self._latest_task_run_by_session_task.setdefault(plan.session_id, {})[task_ref] = {
            "issued_at_ms": max(1, int(self._now_ms())),
            "task_ref": task_ref,
            "status": str(output.get("status", "") or "")[:64],
            "log_ref": log_ref,
            "runner_run_id": str(output.get("runner_run_id", "") or "")[:256],
            "tested_resources": [dict(item) for item in list(output.get("tested_resources", []) or [])[:16] if isinstance(item, Mapping)],
        }
        return self._local_result(plan, reason="V4471_REGISTERED_TASK_RESULT_READY", output=output)

    def _log_read_owner(self, plan: BrainToolCapabilityPlan) -> LocalToolCapabilityResult:
        args = dict(plan.request_arguments or {})
        allowed = {"log_ref", "offset", "max_chars"}
        extra = sorted(str(key) for key in set(args) - allowed)
        if extra:
            raise ResidentBrainControlledWorkspaceError("V4471_LOG_ARGUMENT_FIELD_FORBIDDEN:" + ",".join(extra))
        log_ref = str(args.get("log_ref", "") or "").strip()
        if not _LOG_REF_RE.fullmatch(log_ref):
            raise ResidentBrainControlledWorkspaceError("V4471_LOG_REF_INVALID")
        log_file = self._issued_logs.get(plan.session_id, {}).get(log_ref)
        if log_file is None:
            raise ResidentBrainControlledWorkspaceError("V4471_LOG_REF_NOT_ISSUED_TO_SESSION")
        text = log_file.read_text(encoding="utf-8", errors="replace")
        offset = _int(int(args.get("offset", 0)), "V4471_LOG_OFFSET_INVALID", minimum=0, maximum=max(0, len(text)))
        requested_max_chars = _int(int(args.get("max_chars", MAX_LOG_INLINE_CHARS)), "V4471_LOG_MAX_CHARS_INVALID", minimum=1, maximum=MAX_LOG_READ_CHARS)
        max_chars = min(requested_max_chars, MAX_LOG_INLINE_CHARS)
        chunk = text[offset : offset + max_chars]
        next_offset = offset + len(chunk)
        self._log_read_count += 1
        return self._local_result(
            plan,
            reason="V4471_LOG_WINDOW_READY",
            output={
                "log_ref": log_ref,
                "offset": offset,
                "next_offset": next_offset,
                "eof": next_offset >= len(text),
                "requested_max_chars": requested_max_chars,
                "applied_max_chars": max_chars,
                "truncated_for_be1_budget": requested_max_chars > max_chars or next_offset < len(text),
                "content": chunk,
                "bounded_read": True,
                "raw_host_location_exposed": False,
            },
        )

    def session_fact_records(self, session_id: str) -> tuple[dict[str, Any], ...]:
        """Project same-session task/edit/log facts from the owning product ledgers.

        Paths remain internal.  Source-version facts are emitted only when their
        previously issued digest is still the current file digest, so stale edit or
        read facts cannot silently survive later mutation.
        """
        session = str(session_id or "").strip()
        if not session:
            return ()
        rows: list[dict[str, Any]] = []
        task_lineage = self._issued_task_ref_lineage.get(session, {})
        for task_ref in sorted(self._issued_task_refs.get(session, set()))[:32]:
            meta = dict(task_lineage.get(task_ref, {}) or {})
            rows.append({
                "fact_kind": FACT_SESSION_ISSUED_REGISTERED_TASK_REF,
                "scope": "SAME_BE4_SESSION",
                "subject_ref": task_ref,
                "bundle_id": "fact.task.ref." + sha256(f"{session}|{task_ref}".encode("utf-8")).hexdigest()[:24],
                "value": {"task_ref": task_ref},
                "issued_at_ms": int(meta.get("issued_at_ms", 0) or 0),
                "issuer": str(meta.get("issuer", TASK_CATALOG_SEARCH_OWNER_ID) or "")[:160],
                "validity": "CURRENT",
                "lineage": {},
            })

        for resource_ref, version in sorted(self._issued_edit_source_versions.get(session, {}).items())[:32]:
            expected = str(version.get("expected_sha256", "") or "")
            try:
                resource = dict(self._source_authority.resolve_issued_resource(session, resource_ref)) if self._source_authority is not None else {}
                absolute = resource.get("absolute_file")
                current = _file_digest(Path(absolute)) if absolute is not None and Path(absolute).is_file() else ""
            except Exception:
                current = ""
            if not expected.startswith("sha256:") or current != expected:
                continue
            rows.append({
                "fact_kind": FACT_SOURCE_CONTENT_VERSION,
                "scope": "SAME_BE4_SESSION",
                "subject_ref": resource_ref,
                "bundle_id": "fact.source.version." + sha256(f"{session}|{resource_ref}|{expected}".encode("utf-8")).hexdigest()[:24],
                "value": {"resource_ref": resource_ref, "expected_sha256": expected},
                "issued_at_ms": int(version.get("issued_at_ms", 0) or 0),
                "issuer": str(version.get("issuer", EDIT_OWNER_ID) or "")[:160],
                "validity": "CURRENT",
                "lineage": {"runner_run_id": str(version.get("runner_run_id", "") or "")[:256]},
            })

        for log_ref, meta in sorted(self._issued_log_lineage.get(session, {}).items())[:32]:
            if log_ref not in self._issued_logs.get(session, {}):
                continue
            rows.append({
                "fact_kind": FACT_RUN_BOUND_LOG_REF,
                "scope": "SAME_BE4_SESSION",
                "subject_ref": log_ref,
                "bundle_id": "fact.run.log." + sha256(f"{session}|{log_ref}".encode("utf-8")).hexdigest()[:24],
                "value": {
                    "log_ref": log_ref,
                    "task_ref": str(meta.get("task_ref", "") or "")[:256],
                    "runner_run_id": str(meta.get("runner_run_id", "") or "")[:256],
                    "status": str(meta.get("status", "") or "")[:64],
                },
                "issued_at_ms": int(meta.get("issued_at_ms", 0) or 0),
                "issuer": str(meta.get("issuer", TASK_OWNER_ID) or "")[:160],
                "validity": "CURRENT",
                "lineage": {
                    "task_ref": str(meta.get("task_ref", "") or "")[:256],
                    "runner_run_id": str(meta.get("runner_run_id", "") or "")[:256],
                },
            })

        latest = self._latest_task_run_by_session_task.get(session, {})
        for task_ref, run in sorted(latest.items())[:32]:
            tested_pairs = []
            for item in list(run.get("tested_resources", []) or [])[:16]:
                if not isinstance(item, Mapping):
                    continue
                ref = str(item.get("resource_ref", "") or "")
                digest = str(item.get("current_sha256", item.get("tested_sha256", "")) or "")
                if ref and digest.startswith("sha256:"):
                    tested_pairs.append({"resource_ref": ref, "expected_sha256": digest})
            if tested_pairs:
                rows.append({
                    "fact_kind": FACT_TESTED_RESOURCE_VERSION_SET,
                    "scope": "SAME_BE4_SESSION",
                    "subject_ref": task_ref,
                    "bundle_id": "fact.task.tested." + sha256(json.dumps(tested_pairs, sort_keys=True).encode("utf-8")).hexdigest()[:24],
                    "value": {"task_ref": task_ref, "source_versions": tested_pairs},
                    "issued_at_ms": int(run.get("issued_at_ms", 0) or 0),
                    "issuer": TASK_OWNER_ID,
                    "validity": "CURRENT",
                    "lineage": {"runner_run_id": str(run.get("runner_run_id", "") or "")[:256]},
                })
            rows.append({
                "fact_kind": FACT_REGISTERED_TASK_RUN_RESULT,
                "scope": "SAME_BE4_SESSION",
                "subject_ref": task_ref,
                "bundle_id": "fact.task.run." + sha256(f"{session}|{task_ref}|{run.get('issued_at_ms', 0)}".encode("utf-8")).hexdigest()[:24],
                "value": {
                    "task_ref": task_ref,
                    "status": str(run.get("status", "") or "")[:64],
                    "log_ref": str(run.get("log_ref", "") or "")[:128],
                    "runner_run_id": str(run.get("runner_run_id", "") or "")[:256],
                },
                "issued_at_ms": int(run.get("issued_at_ms", 0) or 0),
                "issuer": TASK_OWNER_ID,
                "validity": "CURRENT",
                "lineage": {"supersedes_previous_task_run_for_same_task": True},
            })
        return tuple(rows[:96])

    def _runtime_executor(
        self, *, node: Any, plan: Any, run_control: Any, operation_context: BrainOperationContext | None = None
    ) -> Mapping[str, Any]:
        op = str(getattr(node, "op", "") or "")
        params = dict(getattr(node, "params", {}) or {})
        request = params.get("request", {})
        if not isinstance(request, Mapping):
            return self._runtime_receipt(False, "REQUEST_INVALID", public={"status": "REQUEST_INVALID", "effect_known": True})
        if op == EDIT_RUNTIME_OP:
            return self._execute_guarded_replace(dict(request))
        if op == TASK_RUNTIME_OP:
            return self._execute_registered_task(
                dict(request), run_control=run_control, operation_context=operation_context
            )
        return self._runtime_receipt(False, "OP_UNSUPPORTED", public={"status": "OP_UNSUPPORTED", "effect_known": True})

    @staticmethod
    def _runtime_receipt(ok: bool, status: str, *, public: Mapping[str, Any], error_code: str = "") -> dict[str, Any]:
        return {
            "schema": CONTROLLED_WORKSPACE_RUNTIME_RECEIPT_SCHEMA,
            "contract": CONTROLLED_WORKSPACE_CONTRACT,
            "handled": True,
            "ok": bool(ok),
            "status": str(status),
            "effect_known": bool(dict(public).get("effect_known", True)),
            "error_code": str(error_code or "")[:1000],
            "public": dict(public),
        }

    def _workspace_for_internal_request(self, request: Mapping[str, Any]) -> _ResolvedWorkspace:
        ref = _require_ref(request.get("workspace_ref"), "V4471_INTERNAL_WORKSPACE_REF_INVALID")
        workspace = self._workspaces.get(ref)
        if workspace is None:
            raise ResidentBrainControlledWorkspaceError("V4471_INTERNAL_WORKSPACE_NOT_AUTHORIZED")
        return workspace

    def _execute_guarded_replace(self, request: Mapping[str, Any]) -> Mapping[str, Any]:
        workspace = self._workspace_for_internal_request(request)
        resource_ref = _require_ref(request.get("resource_ref"), "V4471_INTERNAL_RESOURCE_REF_INVALID")
        relative_name = _safe_relative(request.get("relative_name"), "V4471_INTERNAL_RELATIVE_NAME_INVALID")
        expected_sha = _require_sha(request.get("expected_sha256"), "V4471_INTERNAL_EXPECTED_SHA_INVALID")
        patch = self._validate_patch(request.get("patch"))
        target = _inside(workspace.root, relative_name)
        if not target.is_file() or target.suffix.lower() not in set(workspace.spec.allowed_suffixes):
            return self._runtime_receipt(True, "RESOURCE_NOT_EDITABLE", public={
                "status": "RESOURCE_NOT_EDITABLE", "resource_ref": resource_ref, "workspace_ref": workspace.spec.workspace_ref,
                "effect_known": True, "changed": False, "retry_safe_after_reread": True,
            })
        try:
            size = target.stat().st_size
        except OSError:
            size = workspace.spec.max_file_bytes + 1
        if size > workspace.spec.max_file_bytes:
            return self._runtime_receipt(True, "RESOURCE_TOO_LARGE", public={
                "status": "RESOURCE_TOO_LARGE", "resource_ref": resource_ref, "workspace_ref": workspace.spec.workspace_ref,
                "effect_known": True, "changed": False, "retry_safe_after_reread": True,
            })
        before_bytes = target.read_bytes()
        before_sha = "sha256:" + sha256(before_bytes).hexdigest()
        if before_sha != expected_sha:
            return self._runtime_receipt(True, "HASH_CONFLICT", public={
                "status": "HASH_CONFLICT", "resource_ref": resource_ref, "workspace_ref": workspace.spec.workspace_ref,
                "display_name": target.name[:160], "expected_sha256": expected_sha, "actual_sha256": before_sha,
                "effect_known": True, "changed": False, "retry_safe_after_reread": True,
            })
        try:
            before_text = before_bytes.decode("utf-8")
        except UnicodeDecodeError:
            return self._runtime_receipt(True, "TEXT_ENCODING_REJECTED", public={
                "status": "TEXT_ENCODING_REJECTED", "resource_ref": resource_ref, "workspace_ref": workspace.spec.workspace_ref,
                "effect_known": True, "changed": False, "retry_safe_after_reread": False,
            })
        after_text = before_text

        # Brain/provider text arguments use canonical LF newlines, while an authorized
        # Windows workspace may store the exact same source with CRLF bytes.  The
        # hash guard above intentionally remains byte-exact; patch matching must not
        # turn a newline convention difference into a false context mismatch.
        #
        # First try the patch literally.  Only when that exact spelling does not
        # match the requested occurrence count do we adapt the patch strings to the
        # file's dominant newline convention.  The rest of the file is never
        # normalized or reserialized, so unrelated bytes/line endings stay intact.
        crlf_count = before_text.count("\r\n")
        lf_only_count = before_text.count("\n") - crlf_count
        cr_only_count = before_text.count("\r") - crlf_count
        if crlf_count > lf_only_count and crlf_count >= cr_only_count:
            file_newline = "\r\n"
        elif cr_only_count > lf_only_count and cr_only_count > crlf_count:
            file_newline = "\r"
        else:
            file_newline = "\n"

        def _patch_text_for_file(value: str) -> str:
            canonical = value.replace("\r\n", "\n").replace("\r", "\n")
            return canonical if file_newline == "\n" else canonical.replace("\n", file_newline)

        newline_adapted_any = False
        for operation in patch:
            old = str(operation["old"])
            new = str(operation["new"])
            expected = int(operation["expected_occurrences"])
            actual = after_text.count(old)
            effective_old = old
            effective_new = new
            newline_adapted = False
            if actual != expected and ("\n" in old or "\r" in old):
                adapted_old = _patch_text_for_file(old)
                adapted_new = _patch_text_for_file(new)
                adapted_actual = after_text.count(adapted_old)
                if adapted_actual == expected:
                    effective_old = adapted_old
                    effective_new = adapted_new
                    actual = adapted_actual
                    newline_adapted = (adapted_old != old or adapted_new != new)
                    newline_adapted_any = newline_adapted_any or newline_adapted
            if actual != expected:
                return self._runtime_receipt(True, "PATCH_CONTEXT_MISMATCH", public={
                    "status": "PATCH_CONTEXT_MISMATCH", "resource_ref": resource_ref, "workspace_ref": workspace.spec.workspace_ref,
                    "expected_occurrences": expected, "actual_occurrences": actual,
                    "before_sha256": before_sha, "effect_known": True, "changed": False, "retry_safe_after_reread": True,
                    "newline_compatible_matching": True,
                })
            after_text = after_text.replace(effective_old, effective_new, expected)
        after_bytes = after_text.encode("utf-8")
        if len(after_bytes) > workspace.spec.max_file_bytes:
            return self._runtime_receipt(True, "PATCH_RESULT_TOO_LARGE", public={
                "status": "PATCH_RESULT_TOO_LARGE", "resource_ref": resource_ref, "workspace_ref": workspace.spec.workspace_ref,
                "before_sha256": before_sha, "effect_known": True, "changed": False, "retry_safe_after_reread": False,
            })
        if after_bytes == before_bytes:
            return self._runtime_receipt(True, "NO_CHANGE", public={
                "status": "NO_CHANGE", "resource_ref": resource_ref, "workspace_ref": workspace.spec.workspace_ref,
                "before_sha256": before_sha, "after_sha256": before_sha, "effect_known": True, "changed": False,
                "readback_confirmed": True,
            })
        temp = target.with_name(f".{target.name}.{uuid.uuid4().hex}.koyori.tmp")
        try:
            temp.write_bytes(after_bytes)
            os.replace(temp, target)
        finally:
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass
        readback = target.read_bytes()
        after_sha = "sha256:" + sha256(readback).hexdigest()
        expected_after_sha = "sha256:" + sha256(after_bytes).hexdigest()
        readback_ok = readback == after_bytes and after_sha == expected_after_sha
        diff_text = "\n".join(
            difflib.unified_diff(
                before_text.splitlines(), after_text.splitlines(),
                fromfile=f"before/{target.name}", tofile=f"after/{target.name}", lineterm=""
            )
        )
        return self._runtime_receipt(True, "APPLIED" if readback_ok else "READBACK_MISMATCH", public={
            "status": "APPLIED" if readback_ok else "READBACK_MISMATCH",
            "resource_ref": resource_ref,
            "workspace_ref": workspace.spec.workspace_ref,
            "display_name": target.name[:160],
            "before_sha256": before_sha,
            "after_sha256": after_sha,
            "readback_confirmed": readback_ok,
            "changed": True,
            "diff": _truncate(diff_text, 24 * 1024),
            "effect_known": True,
            "retry_safe_after_reread": True,
            "newline_compatible_matching": True,
            "newline_adapted": newline_adapted_any,
        })

    def _render_task_argv(self, task: _ResolvedTask, arguments: Mapping[str, str]) -> list[str]:
        rendered: list[str] = []
        for raw in task.spec.argv:
            token = raw.replace("{python}", sys.executable)
            for name, value in arguments.items():
                token = token.replace(f"{{arg:{name}}}", value)
            if "{arg:" in token or "{python}" in token or "{" in token or "}" in token:
                raise ResidentBrainControlledWorkspaceError("V4471_TASK_ARGV_UNRESOLVED_PLACEHOLDER")
            rendered.append(token)
        return rendered

    @staticmethod
    def _snapshot_workspace(root: Path) -> dict[str, tuple[int, int]]:
        result: dict[str, tuple[int, int]] = {}
        count = 0
        for path in sorted(root.rglob("*")):
            if count >= MAX_WORKSPACE_SNAPSHOT_FILES:
                break
            if not path.is_file():
                continue
            try:
                stat = path.stat()
                rel = path.relative_to(root).as_posix()
            except (OSError, ValueError):
                continue
            result[rel] = (int(stat.st_mtime_ns), int(stat.st_size))
            count += 1
        return result

    @staticmethod
    def _changed_files(before: Mapping[str, tuple[int, int]], after: Mapping[str, tuple[int, int]]) -> tuple[str, ...]:
        names = set(before) | set(after)
        return tuple(sorted(name for name in names if before.get(name) != after.get(name)))

    @staticmethod
    def _change_allowed(name: str, globs: Sequence[str]) -> bool:
        if not globs:
            return False
        return any(fnmatch(name, pattern) or PurePosixPath(name).match(pattern) for pattern in globs)

    @staticmethod
    def _terminate_managed_process(process: subprocess.Popen[str], lease: Any) -> None:
        try:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=0.8)
                except subprocess.TimeoutExpired:
                    try:
                        lease.close()
                    except Exception:
                        pass
                    if process.poll() is None:
                        process.kill()
                        try:
                            process.wait(timeout=0.8)
                        except Exception:
                            pass
        finally:
            try:
                lease.close()
            except Exception:
                pass

    def _execute_registered_task(
        self, request: Mapping[str, Any], *, run_control: Any, operation_context: BrainOperationContext | None = None
    ) -> Mapping[str, Any]:
        task_ref = _require_ref(request.get("task_ref"), "V4471_INTERNAL_TASK_REF_INVALID")
        task = self._tasks.get(task_ref)
        if task is None:
            return self._runtime_receipt(True, "TASK_NOT_REGISTERED", public={"status": "TASK_NOT_REGISTERED", "task_ref": task_ref, "effect_known": True})
        workspace = self._workspace_for_internal_request(request)
        if workspace.spec.workspace_ref != task.spec.workspace_ref:
            return self._runtime_receipt(True, "TASK_WORKSPACE_MISMATCH", public={"status": "TASK_WORKSPACE_MISMATCH", "task_ref": task_ref, "effect_known": True})
        raw_args = request.get("arguments", {})
        typed_args = task.spec.validate_arguments(raw_args if isinstance(raw_args, Mapping) else {})
        tested_raw = request.get("tested_resources", [])
        if not isinstance(tested_raw, list) or not tested_raw:
            return self._runtime_receipt(True, "TESTED_RESOURCE_REQUIRED", public={"status": "TESTED_RESOURCE_REQUIRED", "task_ref": task_ref, "effect_known": True})
        tested_before: list[dict[str, Any]] = []
        for item in tested_raw:
            if not isinstance(item, Mapping):
                return self._runtime_receipt(True, "TESTED_RESOURCE_INVALID", public={"status": "TESTED_RESOURCE_INVALID", "task_ref": task_ref, "effect_known": True})
            resource_ref = _require_ref(item.get("resource_ref"), "V4471_INTERNAL_TESTED_REF_INVALID")
            relative_name = _safe_relative(item.get("relative_name"), "V4471_INTERNAL_TESTED_RELATIVE_INVALID")
            expected = _require_sha(item.get("expected_sha256"), "V4471_INTERNAL_TESTED_SHA_INVALID")
            file = _inside(workspace.root, relative_name)
            if not file.is_file():
                return self._runtime_receipt(True, "TESTED_RESOURCE_MISSING", public={"status": "TESTED_RESOURCE_MISSING", "task_ref": task_ref, "resource_ref": resource_ref, "effect_known": True})
            actual = _file_digest(file)
            if actual != expected:
                return self._runtime_receipt(True, "TESTED_RESOURCE_STALE", public={
                    "status": "TESTED_RESOURCE_STALE", "task_ref": task_ref, "resource_ref": resource_ref,
                    "expected_sha256": expected, "actual_sha256": actual, "effect_known": True,
                    "task_started": False, "retry_safe_after_reread": True,
                })
            tested_before.append({"resource_ref": resource_ref, "relative_name": relative_name, "sha256": actual})

        before_snapshot = self._snapshot_workspace(workspace.root)
        argv = self._render_task_argv(task, typed_args)
        started = time.monotonic()
        process = subprocess.Popen(
            argv,
            cwd=str(task.cwd),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            shell=False,
        )
        lease = attach_process_to_parent_lifetime(process, required_on_windows=True)
        with self._state_lock:
            self._active_task_pids.add(int(process.pid))
        state = "RUNNING"
        stdout = ""
        stderr = ""
        try:
            while True:
                cancel_requested = False
                if run_control is not None:
                    try:
                        snapshot = run_control.snapshot() if callable(getattr(run_control, "snapshot", None)) else {}
                        cancel_requested = bool(snapshot.get("cancel_requested", False) or snapshot.get("stop_requested", False))
                    except Exception:
                        cancel_requested = False
                if operation_context is not None:
                    try:
                        cancel_requested = cancel_requested or bool(operation_context.cancel_requested)
                    except Exception:
                        pass
                elapsed_ms = int((time.monotonic() - started) * 1000)
                effective_timeout_ms = task.spec.timeout_ms
                if operation_context is not None:
                    try:
                        remaining = int(operation_context.remaining_ms())
                        if remaining >= 0:
                            effective_timeout_ms = min(effective_timeout_ms, max(1, elapsed_ms + remaining))
                    except Exception:
                        pass
                if cancel_requested:
                    state = "CANCELLED"
                    self._terminate_managed_process(process, lease)
                    break
                if elapsed_ms >= effective_timeout_ms:
                    state = "TIMED_OUT"
                    self._terminate_managed_process(process, lease)
                    break
                try:
                    stdout, stderr = process.communicate(timeout=0.05)
                    state = "PASSED" if int(process.returncode or 0) == 0 else "FAILED"
                    break
                except subprocess.TimeoutExpired:
                    continue
            if process.poll() is not None and not stdout and not stderr:
                try:
                    stdout, stderr = process.communicate(timeout=0.2)
                except Exception:
                    pass
        finally:
            needed_termination = process.poll() is None
            if needed_termination:
                self._terminate_managed_process(process, lease)
            else:
                try:
                    lease.close()
                except Exception:
                    pass
            with self._state_lock:
                self._active_task_pids.discard(int(process.pid))
                if needed_termination or state in {"CANCELLED", "TIMED_OUT"}:
                    self._managed_process_terminated_count += 1
        elapsed_ms = int((time.monotonic() - started) * 1000)
        stdout = stdout or ""
        stderr = stderr or ""
        if len(stdout.encode("utf-8", errors="replace")) > task.spec.output_budget_bytes:
            stdout = _truncate(stdout, task.spec.output_budget_bytes // 2)
        if len(stderr.encode("utf-8", errors="replace")) > task.spec.output_budget_bytes:
            stderr = _truncate(stderr, task.spec.output_budget_bytes // 2)
        combined = f"[stdout]\n{stdout}\n\n[stderr]\n{stderr}\n"
        encoded = combined.encode("utf-8", errors="replace")[:MAX_TASK_OUTPUT_CAPTURE_BYTES]
        log_digest = sha256(encoded).hexdigest()
        log_ref = f"res.log.{log_digest[:24]}"
        log_file = self._log_dir / f"{log_digest}.log"
        log_file.write_bytes(encoded)

        after_snapshot = self._snapshot_workspace(workspace.root)
        changed = self._changed_files(before_snapshot, after_snapshot)
        violations = tuple(name for name in changed if not self._change_allowed(name, task.spec.allowed_side_effect_globs))
        tested_after: list[dict[str, Any]] = []
        tested_version_matches = True
        for item in tested_before:
            file = _inside(workspace.root, item["relative_name"])
            current_sha = _file_digest(file) if file.is_file() else ""
            matches = current_sha == item["sha256"]
            tested_version_matches = tested_version_matches and matches
            tested_after.append({
                "resource_ref": item["resource_ref"],
                "tested_sha256": item["sha256"],
                "current_sha256": current_sha,
                "matches_current": matches,
            })
        if violations:
            state = "SIDE_EFFECT_SCOPE_VIOLATION"
        elif not tested_version_matches:
            state = "SUBJECT_CHANGED_DURING_TASK"
        exit_code = int(process.returncode) if process.returncode is not None else None
        return self._runtime_receipt(True, state, public={
            "status": state,
            "task_ref": task_ref,
            "workspace_ref": workspace.spec.workspace_ref,
            "exit_code": exit_code,
            "elapsed_ms": elapsed_ms,
            "stdout_summary": _truncate(stdout, 1800),
            "stderr_summary": _truncate(stderr, 1800),
            "log_ref": log_ref,
            "_internal_log_file": str(log_file),
            "tested_resources": tested_after,
            "tested_version_matches": tested_version_matches,
            "declared_side_effect_globs": list(task.spec.allowed_side_effect_globs),
            "changed_files_count": len(changed),
            "side_effect_scope_violation_count": len(violations),
            "effect_known": True,
            "managed_process_terminated": process.poll() is not None,
            "task_started": True,
            "retry_safe_after_reread": state in {"FAILED", "TIMED_OUT", "CANCELLED", "TESTED_RESOURCE_STALE"},
        })

    def diagnostics(self) -> dict[str, Any]:
        return {
            "schema": "resident_brain_controlled_workspace_diagnostics_v0_1",
            "contract": CONTROLLED_WORKSPACE_CONTRACT,
            "enabled": self.enabled,
            "workspace_count": len(self._workspaces),
            "registered_task_count": len(self._tasks),
            "runtime_dispatch_count": self._runtime_dispatch_count,
            "runner_receipt_count": self._runner_receipt_count,
            "task_catalog_search_count": self._task_catalog_search_count,
            "task_catalog_expand_count": self._task_catalog_expand_count,
            "issued_task_session_count": len(self._issued_task_refs),
            "issued_task_ref_count": sum(len(items) for items in self._issued_task_refs.values()),
            "released_session_count": int(self._released_session_count),
            "released_session_ref_count": int(self._released_session_ref_count),
            "task_ref_must_be_catalog_issued_for_brain_use": True,
            "edit_count": self._edit_count,
            "task_count": self._task_count,
            "log_read_count": self._log_read_count,
            "active_task_process_count": len(self._active_task_pids),
            "managed_process_terminated_count": self._managed_process_terminated_count,
            "saved_blueprint_required": True,
            "standard_compiler_required": True,
            "runtime_plan_required": True,
            "unique_runner_required": True,
            "raw_host_location_exposed": False,
            "brain_supplies_shell": False,
            "brain_supplies_subprocess": False,
            "brain_supplies_argv": False,
            "brain_supplies_cwd": False,
            "generic_shell_present": False,
            "generic_subprocess_present": False,
            "edit_runner_present": False,
            "build_runner_present": False,
            "second_runtime_present": False,
            "second_runner_present": False,
        }


def resident_brain_controlled_workspace_authority_facts() -> dict[str, Any]:
    return {
        "schema": "resident_brain_controlled_workspace_authority_facts_v0_1",
        "contract": CONTROLLED_WORKSPACE_CONTRACT,
        "guarded_edit_present": True,
        "registered_build_test_present": True,
        "registered_task_catalog_search_present": True,
        "registered_task_catalog_expand_present": True,
        "opaque_log_read_present": True,
        "original_hash_required": True,
        "actual_diff_returned": True,
        "post_write_hash_readback_required": True,
        "test_version_binding_required": True,
        "managed_process_timeout_present": True,
        "managed_process_cancel_present": True,
        "process_containment_present": True,
        "saved_blueprint_required": True,
        "runtime_plan_required": True,
        "unique_runner_required": True,
        "brain_supplies_shell": False,
        "brain_supplies_subprocess": False,
        "brain_supplies_argv": False,
        "brain_supplies_cwd": False,
        "generic_shell_present": False,
        "edit_runner_present": False,
        "build_runner_present": False,
        "second_runtime_present": False,
        "second_runner_present": False,
    }


__all__ = [
    "CONTROLLED_WORKSPACE_CONFIG_SCHEMA",
    "CONTROLLED_WORKSPACE_CONTRACT",
    "TASK_CATALOG_SEARCH_CAPABILITY_REF",
    "TASK_CATALOG_EXPAND_CAPABILITY_REF",
    "EDIT_CAPABILITY_REF",
    "TASK_CAPABILITY_REF",
    "LOG_READ_CAPABILITY_REF",
    "ResidentBrainControlledWorkspaceConfig",
    "ResidentBrainControlledWorkspaceService",
    "resident_brain_controlled_workspace_authority_facts",
]
