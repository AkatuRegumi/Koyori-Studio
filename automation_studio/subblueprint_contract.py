from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath
from typing import Any

from automation_studio.blueprint_v2.models import (
    SUBBLUEPRINT_CONTRACT,
    SUBBLUEPRINT_INTERFACE_VERSION,
    BlueprintV2Interface,
    BlueprintV2InterfacePort,
    BlueprintV2Node,
    BlueprintV2Project,
    BlueprintV2SubBlueprintRef,
)
from automation_studio.blueprint_v2.serializer import load_blueprint_v2, save_blueprint_v2
from automation_studio.nodes.registry import NodeRegistry

SUBBLUEPRINT_AUDIT_SCHEMA = "subblueprint_dependency_audit_v0_2"
SUBBLUEPRINT_RUNTIME_ENABLED = False
SUBBLUEPRINT_CALL_BINDING_CONTRACT = "subblueprint_call_binding_v0_1"
SUBBLUEPRINT_CALL_SPEC = "subblueprint.call"
SUBBLUEPRINT_CALL_RUNTIME_ENABLED = False
SUBBLUEPRINT_MANAGER_CONTRACT = "subblueprint_interface_reference_manager_v0_1"
SUBBLUEPRINT_BINDING_UX_CONTRACT = "subblueprint_binding_ux_v0_1"
SUBBLUEPRINT_JSON_EXTENSION_POLICY = "subblueprint_json_extension_policy_v0_1"
RECOMMENDED_BLUEPRINT_SUFFIX = ".blueprint_v2.json"
ALLOWED_INTERFACE_LAYERS = {"data", "resource"}
_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def is_supported_subblueprint_json_path(path_text: str | Path) -> bool:
    """Return whether a declared child path uses a supported JSON filename.

    ``.blueprint_v2.json`` remains the recommended/default naming convention,
    while ordinary ``.json`` files are accepted when their contents validate
    as Blueprint v2. File content, not the double suffix, is authoritative.
    """

    candidate = Path(str(path_text or "").replace("\\", "/"))
    return bool(candidate.name) and candidate.suffix.lower() == ".json"


def strip_blueprint_json_suffix(filename: str) -> str:
    """Strip the recommended double suffix or a plain JSON suffix."""

    name = str(filename or "")
    lowered = name.lower()
    if lowered.endswith(RECOMMENDED_BLUEPRINT_SUFFIX):
        return name[: -len(RECOMMENDED_BLUEPRINT_SUFFIX)]
    if lowered.endswith(".json"):
        return name[:-5]
    return name


def coerce_subblueprint_binding_map(value: Any) -> dict[str, str]:
    """Return one strict child-port -> parent-field mapping.

    The editor uses the same coercion boundary as the recursive audit so visual
    binding helpers cannot quietly accept a shape that the contract later
    rejects. Empty values become an empty map; malformed JSON, non-object
    values and invalid stable identifiers raise ``ValueError``.
    """

    if value is None or value == "":
        return {}
    payload = value
    if isinstance(value, str):
        try:
            payload = json.loads(value)
        except json.JSONDecodeError as exc:
            raise ValueError(f"SUBBLUEPRINT_CALL_BINDING_JSON_INVALID: {exc.msg}") from exc
    if not isinstance(payload, dict):
        raise ValueError("SUBBLUEPRINT_CALL_BINDING_NOT_OBJECT")
    result: dict[str, str] = {}
    for child_port, local_name in payload.items():
        child_key = str(child_port or "").strip()
        local_key = str(local_name or "").strip()
        if not _IDENTIFIER_RE.fullmatch(child_key):
            raise ValueError(f"SUBBLUEPRINT_CALL_CHILD_PORT_INVALID: {child_key!r}")
        if not _IDENTIFIER_RE.fullmatch(local_key):
            raise ValueError(f"SUBBLUEPRINT_CALL_LOCAL_BINDING_INVALID: {local_key!r}")
        result[child_key] = local_key
    return result


def collect_subblueprint_call_usage(project: BlueprintV2Project) -> dict[str, int]:
    usage: dict[str, int] = {}
    for node in project.nodes:
        if node.spec != SUBBLUEPRINT_CALL_SPEC:
            continue
        reference_id = str(node.params.get("reference_id", "") or "").strip()
        if reference_id:
            usage[reference_id] = usage.get(reference_id, 0) + 1
    return usage


def migrate_subblueprint_reference_ids(
    project: BlueprintV2Project,
    rename_map: dict[str, str],
) -> int:
    """Migrate editor call sites after a stable reference ID rename.

    Only ``subblueprint.call.params.reference_id`` is touched. Blueprint paths,
    interface declarations and RuntimePlan data remain unchanged.
    """

    normalized = {
        str(old or "").strip(): str(new or "").strip()
        for old, new in dict(rename_map or {}).items()
        if str(old or "").strip() and str(new or "").strip()
    }
    changed = 0
    for node in project.nodes:
        if node.spec != SUBBLUEPRINT_CALL_SPEC:
            continue
        reference_id = str(node.params.get("reference_id", "") or "").strip()
        replacement = normalized.get(reference_id)
        if replacement and replacement != reference_id:
            node.params["reference_id"] = replacement
            changed += 1
    return changed


@dataclass(frozen=True)
class SubBlueprintIssue:
    severity: str
    code: str
    message: str
    project: str = ""
    reference_id: str = ""

    def format(self) -> str:
        subject = ""
        if self.project:
            subject += f" project={self.project}"
        if self.reference_id:
            subject += f" ref={self.reference_id}"
        return f"[{self.severity}] {self.code}{subject}: {self.message}"


@dataclass(frozen=True)
class SubBlueprintProjectRecord:
    path: str
    name: str
    input_count: int
    output_count: int
    reference_count: int
    valid: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "name": self.name,
            "input_count": self.input_count,
            "output_count": self.output_count,
            "reference_count": self.reference_count,
            "valid": self.valid,
        }


@dataclass(frozen=True)
class SubBlueprintCallRecord:
    project: str
    node_id: str
    reference_id: str
    resolved_path: str
    input_binding_count: int
    output_binding_count: int
    status: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "project": self.project,
            "node_id": self.node_id,
            "reference_id": self.reference_id,
            "resolved_path": self.resolved_path,
            "input_binding_count": self.input_binding_count,
            "output_binding_count": self.output_binding_count,
            "status": self.status,
        }


@dataclass(frozen=True)
class SubBlueprintNavigationTarget:
    parent_project: str
    parent_node_id: str
    reference_id: str
    alias: str
    child_path: Path
    child_project_name: str
    child_entry_node: str


@dataclass(frozen=True)
class SubBlueprintDependencyEdge:
    parent: str
    reference_id: str
    alias: str
    declared_path: str
    resolved_path: str
    enabled: bool
    status: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "parent": self.parent,
            "reference_id": self.reference_id,
            "alias": self.alias,
            "declared_path": self.declared_path,
            "resolved_path": self.resolved_path,
            "enabled": self.enabled,
            "status": self.status,
        }


@dataclass
class SubBlueprintContractReport:
    root_project: str = ""
    issues: list[SubBlueprintIssue] = field(default_factory=list)
    projects: list[SubBlueprintProjectRecord] = field(default_factory=list)
    dependencies: list[SubBlueprintDependencyEdge] = field(default_factory=list)
    calls: list[SubBlueprintCallRecord] = field(default_factory=list)
    contract: str = SUBBLUEPRINT_CONTRACT
    call_binding_contract: str = SUBBLUEPRINT_CALL_BINDING_CONTRACT
    audit_schema: str = SUBBLUEPRINT_AUDIT_SCHEMA
    runtime_enabled: bool = SUBBLUEPRINT_RUNTIME_ENABLED
    call_runtime_enabled: bool = SUBBLUEPRINT_CALL_RUNTIME_ENABLED

    @property
    def errors(self) -> list[SubBlueprintIssue]:
        return [item for item in self.issues if item.severity == "ERROR"]

    @property
    def warnings(self) -> list[SubBlueprintIssue]:
        return [item for item in self.issues if item.severity == "WARN"]

    @property
    def ok(self) -> bool:
        return not self.errors

    def error(self, code: str, message: str, project: str = "", reference_id: str = "") -> None:
        self.issues.append(SubBlueprintIssue("ERROR", code, message, project, reference_id))

    def warn(self, code: str, message: str, project: str = "", reference_id: str = "") -> None:
        self.issues.append(SubBlueprintIssue("WARN", code, message, project, reference_id))

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.audit_schema,
            "contract": self.contract,
            "call_binding_contract": self.call_binding_contract,
            "runtime_enabled": self.runtime_enabled,
            "call_runtime_enabled": self.call_runtime_enabled,
            "root_project": self.root_project,
            "ok": self.ok,
            "project_count": len(self.projects),
            "dependency_count": len(self.dependencies),
            "call_count": len(self.calls),
            "error_count": len(self.errors),
            "warning_count": len(self.warnings),
            "projects": [item.to_dict() for item in self.projects],
            "dependencies": [item.to_dict() for item in self.dependencies],
            "calls": [item.to_dict() for item in self.calls],
            "issues": [
                {
                    "severity": item.severity,
                    "code": item.code,
                    "message": item.message,
                    "project": item.project,
                    "reference_id": item.reference_id,
                }
                for item in self.issues
            ],
        }


def _validate_port(
    report: SubBlueprintContractReport,
    port: BlueprintV2InterfacePort,
    *,
    direction: str,
    project_label: str,
    seen: set[str],
) -> None:
    name = str(port.name or "").strip()
    if not name:
        report.error("SUBBLUEPRINT_INTERFACE_PORT_NAME_MISSING", f"{direction} interface port name is empty", project_label)
        return
    if not _IDENTIFIER_RE.fullmatch(name):
        report.error(
            "SUBBLUEPRINT_INTERFACE_PORT_NAME_INVALID",
            f"{direction} port {name!r} must use a stable ASCII identifier",
            project_label,
        )
    folded = name.casefold()
    if folded in seen:
        report.error("SUBBLUEPRINT_INTERFACE_PORT_DUPLICATE", f"duplicate {direction} port: {name}", project_label)
    seen.add(folded)
    if not str(port.port_type or "").strip():
        report.error("SUBBLUEPRINT_INTERFACE_PORT_TYPE_MISSING", f"port {name!r} has no port_type", project_label)
    if str(port.layer or "") not in ALLOWED_INTERFACE_LAYERS:
        report.error(
            "SUBBLUEPRINT_INTERFACE_PORT_LAYER_INVALID",
            f"port {name!r} layer must be data/resource, got {port.layer!r}",
            project_label,
        )
    if direction == "output" and port.required:
        report.warn("SUBBLUEPRINT_OUTPUT_REQUIRED_IGNORED", f"output port {name!r} ignores required=True", project_label)
    if direction == "output" and port.default is not None:
        report.warn("SUBBLUEPRINT_OUTPUT_DEFAULT_IGNORED", f"output port {name!r} ignores default", project_label)



def _coerce_binding_map(
    value: Any,
    *,
    report: SubBlueprintContractReport,
    project_label: str,
    node_id: str,
    direction: str,
) -> dict[str, str]:
    if value is None or value == "":
        return {}
    payload = value
    if isinstance(value, str):
        try:
            payload = json.loads(value)
        except json.JSONDecodeError as exc:
            report.error(
                "SUBBLUEPRINT_CALL_BINDING_JSON_INVALID",
                f"node {node_id} {direction}_bindings is not valid JSON: {exc.msg}",
                project_label,
                node_id,
            )
            return {}
    if not isinstance(payload, dict):
        report.error(
            "SUBBLUEPRINT_CALL_BINDING_NOT_OBJECT",
            f"node {node_id} {direction}_bindings must be a JSON object",
            project_label,
            node_id,
        )
        return {}
    result: dict[str, str] = {}
    for child_port, local_name in payload.items():
        child_key = str(child_port or "").strip()
        local_key = str(local_name or "").strip()
        if not child_key or not _IDENTIFIER_RE.fullmatch(child_key):
            report.error(
                "SUBBLUEPRINT_CALL_CHILD_PORT_INVALID",
                f"node {node_id} has invalid child {direction} port name {child_key!r}",
                project_label,
                node_id,
            )
            continue
        if not local_key or not _IDENTIFIER_RE.fullmatch(local_key):
            report.error(
                "SUBBLUEPRINT_CALL_LOCAL_BINDING_INVALID",
                f"node {node_id} maps {child_key!r} to invalid local field {local_key!r}",
                project_label,
                node_id,
            )
            continue
        result[child_key] = local_key
    return result


def _validate_local_call_nodes(
    project: BlueprintV2Project,
    report: SubBlueprintContractReport,
    *,
    project_label: str,
) -> None:
    refs = {str(ref.id or "").strip(): ref for ref in project.subblueprints}
    for node in project.nodes:
        if node.spec != SUBBLUEPRINT_CALL_SPEC:
            continue
        reference_id = str(node.params.get("reference_id", "") or "").strip()
        if not reference_id:
            report.error(
                "SUBBLUEPRINT_CALL_REFERENCE_MISSING",
                f"node {node.id} has no reference_id",
                project_label,
                node.id,
            )
        elif reference_id not in refs:
            report.error(
                "SUBBLUEPRINT_CALL_REFERENCE_UNKNOWN",
                f"node {node.id} references undeclared subblueprint id {reference_id!r}",
                project_label,
                node.id,
            )
        elif not refs[reference_id].enabled:
            report.error(
                "SUBBLUEPRINT_CALL_REFERENCE_DISABLED",
                f"node {node.id} references disabled subblueprint id {reference_id!r}",
                project_label,
                node.id,
            )
        _coerce_binding_map(
            node.params.get("input_bindings", {}),
            report=report,
            project_label=project_label,
            node_id=node.id,
            direction="input",
        )
        _coerce_binding_map(
            node.params.get("output_bindings", {}),
            report=report,
            project_label=project_label,
            node_id=node.id,
            direction="output",
        )

def validate_subblueprint_contract(
    project: BlueprintV2Project,
    *,
    project_label: str = "",
) -> SubBlueprintContractReport:
    """Validate only the local composition declaration.

    This intentionally does not load child files and never compiles or executes a
    sub-blueprint. Recursive dependency validation belongs to
    :func:`audit_subblueprint_graph` so normal Blueprint validation remains
    deterministic and independent from filesystem state.
    """

    label = project_label or project.name
    report = SubBlueprintContractReport(root_project=label)
    interface = project.interface
    if interface.contract != SUBBLUEPRINT_CONTRACT:
        report.error(
            "SUBBLUEPRINT_INTERFACE_CONTRACT_UNSUPPORTED",
            f"interface contract must be {SUBBLUEPRINT_CONTRACT}, got {interface.contract!r}",
            label,
        )
    if interface.version != SUBBLUEPRINT_INTERFACE_VERSION:
        report.error(
            "SUBBLUEPRINT_INTERFACE_VERSION_UNSUPPORTED",
            f"interface version must be {SUBBLUEPRINT_INTERFACE_VERSION}, got {interface.version}",
            label,
        )

    input_names: set[str] = set()
    output_names: set[str] = set()
    for port in interface.inputs:
        _validate_port(report, port, direction="input", project_label=label, seen=input_names)
    for port in interface.outputs:
        _validate_port(report, port, direction="output", project_label=label, seen=output_names)

    ref_ids: set[str] = set()
    normalized_paths: set[str] = set()
    for ref in project.subblueprints:
        ref_id = str(ref.id or "").strip()
        path_text = str(ref.path or "").strip()
        if not ref_id:
            report.error("SUBBLUEPRINT_REFERENCE_ID_MISSING", "subblueprint reference id is empty", label)
        elif not _IDENTIFIER_RE.fullmatch(ref_id):
            report.error(
                "SUBBLUEPRINT_REFERENCE_ID_INVALID",
                f"reference id {ref_id!r} must use a stable ASCII identifier",
                label,
                ref_id,
            )
        folded = ref_id.casefold()
        if folded in ref_ids:
            report.error("SUBBLUEPRINT_REFERENCE_ID_DUPLICATE", f"duplicate reference id: {ref_id}", label, ref_id)
        ref_ids.add(folded)

        if not path_text:
            report.error("SUBBLUEPRINT_REFERENCE_PATH_MISSING", "reference path is empty", label, ref_id)
            continue
        candidate = Path(path_text.replace("\\", "/"))
        if candidate.is_absolute() or PureWindowsPath(path_text).is_absolute():
            report.error(
                "SUBBLUEPRINT_REFERENCE_PATH_ABSOLUTE",
                "subblueprint references must be project-relative for portable bundles",
                label,
                ref_id,
            )
        if not is_supported_subblueprint_json_path(path_text):
            report.error(
                "SUBBLUEPRINT_REFERENCE_EXTENSION_INVALID",
                f"reference path must end with .json (.blueprint_v2.json recommended): {path_text}",
                label,
                ref_id,
            )
        normalized = candidate.as_posix().casefold()
        if normalized in normalized_paths:
            report.warn(
                "SUBBLUEPRINT_REFERENCE_PATH_DUPLICATE",
                f"multiple references target the same declared path: {path_text}",
                label,
                ref_id,
            )
        normalized_paths.add(normalized)

    _validate_local_call_nodes(project, report, project_label=label)
    return report


def _resolve_ref(parent_path: Path, ref: BlueprintV2SubBlueprintRef) -> Path:
    declared = str(ref.path or "").replace("\\", "/")
    return (parent_path.parent / declared).resolve(strict=False)



def _binding_map_for_audit(value: Any) -> dict[str, str] | None:
    payload = value
    if value is None or value == "":
        return {}
    if isinstance(value, str):
        try:
            payload = json.loads(value)
        except json.JSONDecodeError:
            return None
    if not isinstance(payload, dict):
        return None
    return {str(key): str(item) for key, item in payload.items()}


def _audit_call_nodes(
    report: SubBlueprintContractReport,
    project: BlueprintV2Project,
    project_path: Path,
) -> None:
    refs = {str(ref.id or "").strip(): ref for ref in project.subblueprints}
    for node in project.nodes:
        if node.spec != SUBBLUEPRINT_CALL_SPEC:
            continue
        reference_id = str(node.params.get("reference_id", "") or "").strip()
        ref = refs.get(reference_id)
        input_bindings = _binding_map_for_audit(node.params.get("input_bindings", {}))
        output_bindings = _binding_map_for_audit(node.params.get("output_bindings", {}))
        resolved_path = ""
        status = "invalid"
        if not reference_id:
            status = "missing_reference_id"
        elif ref is None:
            status = "unknown_reference"
        elif not ref.enabled:
            status = "disabled_reference"
        else:
            child_path = _resolve_ref(project_path, ref)
            resolved_path = str(child_path)
            if not child_path.exists():
                status = "missing_file"
            elif input_bindings is None or output_bindings is None:
                status = "invalid_binding"
            else:
                try:
                    child = load_blueprint_v2(child_path)
                except Exception as exc:
                    status = "load_failed"
                    report.error(
                        "SUBBLUEPRINT_CALL_TARGET_LOAD_FAILED",
                        f"node {node.id} cannot load {ref.path}: {type(exc).__name__}: {exc}",
                        str(project_path),
                        node.id,
                    )
                else:
                    child_inputs = {port.name: port for port in child.interface.inputs}
                    child_outputs = {port.name: port for port in child.interface.outputs}
                    unknown_inputs = sorted(set(input_bindings) - set(child_inputs))
                    unknown_outputs = sorted(set(output_bindings) - set(child_outputs))
                    missing_required = sorted(
                        name
                        for name, port in child_inputs.items()
                        if port.required and port.default is None and name not in input_bindings
                    )
                    for name in unknown_inputs:
                        report.error(
                            "SUBBLUEPRINT_CALL_INPUT_PORT_UNKNOWN",
                            f"node {node.id} binds unknown child input {name!r}",
                            str(project_path),
                            node.id,
                        )
                    for name in unknown_outputs:
                        report.error(
                            "SUBBLUEPRINT_CALL_OUTPUT_PORT_UNKNOWN",
                            f"node {node.id} binds unknown child output {name!r}",
                            str(project_path),
                            node.id,
                        )
                    for name in missing_required:
                        report.error(
                            "SUBBLUEPRINT_CALL_REQUIRED_INPUT_UNBOUND",
                            f"node {node.id} does not bind required child input {name!r}",
                            str(project_path),
                            node.id,
                        )
                    status = "resolved" if not (unknown_inputs or unknown_outputs or missing_required) else "invalid_binding"
        report.calls.append(
            SubBlueprintCallRecord(
                project=str(project_path),
                node_id=node.id,
                reference_id=reference_id,
                resolved_path=resolved_path,
                input_binding_count=len(input_bindings or {}),
                output_binding_count=len(output_bindings or {}),
                status=status,
            )
        )


def resolve_subblueprint_call_target(
    project: BlueprintV2Project,
    project_path: str | Path | None,
    node_id: str,
) -> SubBlueprintNavigationTarget:
    """Resolve one editor call node to a saved child project.

    This function is navigation-only. It never compiles a RuntimePlan or mutates
    either project.
    """

    if project_path is None:
        raise ValueError("SUBBLUEPRINT_NAVIGATION_PARENT_UNSAVED")
    parent = Path(project_path).resolve(strict=False)
    node = next((item for item in project.nodes if item.id == str(node_id)), None)
    if node is None:
        raise KeyError(f"SUBBLUEPRINT_CALL_NODE_NOT_FOUND: {node_id}")
    if node.spec != SUBBLUEPRINT_CALL_SPEC:
        raise ValueError(f"SUBBLUEPRINT_NAVIGATION_NODE_SPEC_INVALID: {node.spec}")
    reference_id = str(node.params.get("reference_id", "") or "").strip()
    if not reference_id:
        raise ValueError("SUBBLUEPRINT_CALL_REFERENCE_MISSING")
    ref = next((item for item in project.subblueprints if item.id == reference_id), None)
    if ref is None:
        raise ValueError(f"SUBBLUEPRINT_CALL_REFERENCE_UNKNOWN: {reference_id}")
    if not ref.enabled:
        raise ValueError(f"SUBBLUEPRINT_CALL_REFERENCE_DISABLED: {reference_id}")
    child_path = _resolve_ref(parent, ref)
    if child_path == parent:
        raise ValueError("SUBBLUEPRINT_NAVIGATION_SELF_REFERENCE")
    if not child_path.exists():
        raise FileNotFoundError(f"SUBBLUEPRINT_REFERENCE_FILE_MISSING: {child_path}")
    child = load_blueprint_v2(child_path)
    return SubBlueprintNavigationTarget(
        parent_project=str(parent),
        parent_node_id=node.id,
        reference_id=reference_id,
        alias=ref.alias or reference_id,
        child_path=child_path,
        child_project_name=child.name,
        child_entry_node=child.entry_node,
    )

def audit_subblueprint_graph(
    root_project: str | Path,
    registry: NodeRegistry,
    *,
    max_depth: int = 32,
) -> SubBlueprintContractReport:
    """Recursively audit child references without compiling or running them."""

    root = Path(root_project).resolve(strict=False)
    report = SubBlueprintContractReport(root_project=str(root))
    visited: set[Path] = set()
    stack: list[Path] = []

    def visit(path: Path, depth: int) -> None:
        normalized = path.resolve(strict=False)
        if depth > max_depth:
            report.error(
                "SUBBLUEPRINT_MAX_DEPTH_EXCEEDED",
                f"dependency depth exceeded max_depth={max_depth}",
                str(normalized),
            )
            return
        if normalized in stack:
            cycle = stack[stack.index(normalized):] + [normalized]
            report.error(
                "SUBBLUEPRINT_CYCLE_DETECTED",
                " -> ".join(item.name for item in cycle),
                str(normalized),
            )
            return
        if normalized in visited:
            return
        if not normalized.exists():
            report.error("SUBBLUEPRINT_PROJECT_MISSING", "blueprint file does not exist", str(normalized))
            return

        stack.append(normalized)
        try:
            try:
                project = load_blueprint_v2(normalized)
            except Exception as exc:  # parsing boundary: report, do not crash audit
                report.error("SUBBLUEPRINT_PROJECT_LOAD_FAILED", f"{type(exc).__name__}: {exc}", str(normalized))
                return

            local = validate_subblueprint_contract(project, project_label=str(normalized))
            report.issues.extend(local.issues)

            # Import lazily to avoid a validator -> contract -> validator cycle.
            from automation_studio.blueprint_v2.validator import validate_blueprint_v2

            base_validation = validate_blueprint_v2(project, registry)
            non_sub_errors = [
                item for item in base_validation.errors
                if not item.startswith("[ERROR] SUBBLUEPRINT_")
            ]
            for message in non_sub_errors:
                report.error("SUBBLUEPRINT_CHILD_BLUEPRINT_INVALID", message, str(normalized))
            for message in base_validation.warnings:
                if not message.startswith("[WARN] SUBBLUEPRINT_"):
                    report.warn("SUBBLUEPRINT_CHILD_BLUEPRINT_WARNING", message, str(normalized))

            report.projects.append(
                SubBlueprintProjectRecord(
                    path=str(normalized),
                    name=project.name,
                    input_count=len(project.interface.inputs),
                    output_count=len(project.interface.outputs),
                    reference_count=len(project.subblueprints),
                    valid=local.ok and not non_sub_errors,
                )
            )
            _audit_call_nodes(report, project, normalized)
            visited.add(normalized)

            for ref in project.subblueprints:
                child = _resolve_ref(normalized, ref)
                if not ref.enabled:
                    status = "disabled"
                elif child in stack:
                    status = "cycle"
                elif not child.exists():
                    status = "missing"
                else:
                    status = "resolved"
                report.dependencies.append(
                    SubBlueprintDependencyEdge(
                        parent=str(normalized),
                        reference_id=ref.id,
                        alias=ref.alias,
                        declared_path=ref.path,
                        resolved_path=str(child),
                        enabled=ref.enabled,
                        status=status,
                    )
                )
                if not ref.enabled:
                    continue
                if child in stack:
                    cycle = stack[stack.index(child):] + [child]
                    report.error(
                        "SUBBLUEPRINT_CYCLE_DETECTED",
                        " -> ".join(item.name for item in cycle),
                        str(normalized),
                        ref.id,
                    )
                    continue
                if not child.exists():
                    report.error(
                        "SUBBLUEPRINT_REFERENCE_FILE_MISSING",
                        f"referenced blueprint does not exist: {ref.path}",
                        str(normalized),
                        ref.id,
                    )
                    continue
                visit(child, depth + 1)
        finally:
            if stack and stack[-1] == normalized:
                stack.pop()

    visit(root, 0)
    return report


def render_subblueprint_audit_text(report: SubBlueprintContractReport) -> str:
    lines = [
        "SubBlueprint Manager & Binding UX v0.1",
        "====================================",
        f"schema={report.audit_schema}",
        f"contract={report.contract}",
        f"call_binding_contract={report.call_binding_contract}",
        f"runtime_enabled={report.runtime_enabled}",
        f"call_runtime_enabled={report.call_runtime_enabled}",
        f"root={report.root_project}",
        f"ok={report.ok}",
        f"projects={len(report.projects)} dependencies={len(report.dependencies)} calls={len(report.calls)}",
        f"errors={len(report.errors)} warnings={len(report.warnings)}",
        "",
        "Boundary:",
        "  - Blueprint v2 owns explicit typed interface and project-relative references.",
        "  - Audit resolves dependency files and rejects missing/cyclic graphs.",
        "  - V4.34.6.3 keeps dependency/binding audit authoritative for RuntimePlan call-plan compilation.",
        "  - RuntimePlan may expose non-executable call records; Runner call-stack execution remains disabled in V4.34.6.3.",
        "  - Global Watcher Scheduler remains disabled.",
    ]
    if report.projects:
        lines.extend(["", "Projects:"])
        for item in report.projects:
            lines.append(
                f"  - {item.path} name={item.name!r} inputs={item.input_count} "
                f"outputs={item.output_count} refs={item.reference_count} valid={item.valid}"
            )
    if report.dependencies:
        lines.extend(["", "Dependencies:"])
        for item in report.dependencies:
            lines.append(
                f"  - {item.reference_id}: {item.declared_path} -> {item.resolved_path} "
                f"enabled={item.enabled} status={item.status}"
            )
    if report.calls:
        lines.extend(["", "Call Bindings:"])
        for item in report.calls:
            lines.append(
                f"  - {item.node_id}: ref={item.reference_id!r} -> {item.resolved_path or '-'} "
                f"inputs={item.input_binding_count} outputs={item.output_binding_count} status={item.status}"
            )
    if report.issues:
        lines.extend(["", "Issues:"])
        lines.extend(f"  - {item.format()}" for item in report.issues)
    return "\n".join(lines) + "\n"


def write_subblueprint_audit(report: SubBlueprintContractReport, output_dir: str | Path) -> tuple[Path, Path]:
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    json_path = output / "subblueprint_audit.json"
    text_path = output / "subblueprint_audit.txt"
    json_path.write_text(json.dumps(report.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    text_path.write_text(render_subblueprint_audit_text(report), encoding="utf-8")
    return json_path, text_path


def create_subblueprint_contract_demo(output_dir: str | Path) -> Path:
    """Create a deterministic two-project composition fixture and return root path."""

    from automation_studio.blueprint_v2.models import BlueprintV2Edge, BlueprintV2Node, Position

    output = Path(output_dir)
    child_dir = output / "flows"
    child_path = child_dir / "combat_flow.blueprint_v2.json"
    root_path = output / "root.blueprint_v2.json"

    child = BlueprintV2Project(
        name="V4.34.6 Combat Child Blueprint",
        entry_node="start",
        nodes=[
            BlueprintV2Node("start", "core.start", "Start", Position(0, 0)),
            BlueprintV2Node("done", "core.log", "Done", Position(320, 0), {"message": "combat child contract demo"}),
        ],
        edges=[],
        interface=BlueprintV2Interface(
            description="Explicit typed child interface used by the V4.34.6 contract audit.",
            inputs=[BlueprintV2InterfacePort("enemy_count", "number", "data", required=True)],
            outputs=[BlueprintV2InterfacePort("completed", "bool", "data")],
        ),
    )
    root = BlueprintV2Project(
        name="V4.34.6.3 SubBlueprint Runtime Call Plan Root",
        entry_node="start",
        nodes=[
            BlueprintV2Node("start", "core.start", "Start", Position(0, 0)),
            BlueprintV2Node(
                "call_combat",
                SUBBLUEPRINT_CALL_SPEC,
                "Call Combat Flow",
                Position(320, 0),
                {
                    "reference_id": "combat_flow",
                    "input_bindings": {"enemy_count": "enemy_count"},
                    "output_bindings": {"completed": "completed"},
                    "navigation_label": "Combat Flow",
                },
            ),
        ],
        edges=[
            BlueprintV2Edge(
                "start_to_combat",
                "exec",
                "start",
                "success",
                "call_combat",
                "exec_in",
            )
        ],
        subblueprints=[
            BlueprintV2SubBlueprintRef(
                id="combat_flow",
                path="flows/combat_flow.blueprint_v2.json",
                alias="Combat Flow",
            )
        ],
        settings={
            "subblueprint_runtime_enabled": False,
            "subblueprint_call_runtime_enabled": False,
        },
    )
    save_blueprint_v2(child, child_path)
    save_blueprint_v2(root, root_path)
    return root_path


__all__ = [
    "SUBBLUEPRINT_AUDIT_SCHEMA",
    "SUBBLUEPRINT_RUNTIME_ENABLED",
    "SUBBLUEPRINT_CALL_BINDING_CONTRACT",
    "SUBBLUEPRINT_CALL_SPEC",
    "SUBBLUEPRINT_CALL_RUNTIME_ENABLED",
    "ALLOWED_INTERFACE_LAYERS",
    "SubBlueprintIssue",
    "SubBlueprintProjectRecord",
    "SubBlueprintCallRecord",
    "SubBlueprintNavigationTarget",
    "SubBlueprintDependencyEdge",
    "SubBlueprintContractReport",
    "validate_subblueprint_contract",
    "resolve_subblueprint_call_target",
    "audit_subblueprint_graph",
    "render_subblueprint_audit_text",
    "write_subblueprint_audit",
    "create_subblueprint_contract_demo",
]
