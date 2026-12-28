from __future__ import annotations

import ast
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from automation_studio.blueprint_v2 import load_blueprint_v2, validate_blueprint_v2
from automation_studio.blueprint_v2.serializer import parse_blueprint_v2
from automation_studio.nodes import default_registry
from automation_studio.nodes.registry import NodeRegistry
from automation_studio.nodes.port_compatibility import (
    port_allows_new_authoring_edge,
)
from automation_studio.runtime_plan.serializer import save_runtime_plan
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.diagnostics import (
    CANONICAL_SUBBLUEPRINT_INSTANCE_COMPILATION_NOT_AVAILABLE,
    RuntimePlanCompileError,
)
from automation_studio.runtime_plan.contract import ALLOWED_TASK_TYPES, validate_runtime_plan_contract
from automation_studio.debug_coverage import DEMO_KINDS
from automation_studio.execution_authority_guard import build_execution_authority_inventory


# V4.13.5.4 Architecture Guardrails
# ------------------------------------------------------------
# This module is intentionally a checker only. It does not translate Maa-style
# pipeline semantics, legacy PipelineProject fields, or UI-specific shortcuts
# into the new modular branch. Its job is to fail early when old schema shapes
# leak back into Blueprint v2 / RuntimePlan / Runner boundaries.

FORBIDDEN_BLUEPRINT_NODE_KEYS = {
    "recognition",
    "recognition_params",
    "action",
    "action_params",
    "next",
    "on_error",
    "timeout",
    "interval",
    "transition_mode",
    "kind",
}

FORBIDDEN_RUNTIME_NODE_KEYS = {
    "recognition",
    "recognition_params",
    "action",
    "action_params",
    "next",
    "on_error",
    "timeout",
    "interval",
    "transition_mode",
    "kind",
    "title",
    "position",
    "ui",
    "note",
    "x",
    "y",
}

FORBIDDEN_PARAM_KEYS = {
    "recognition_params",
    "action_params",
    "next",
    "on_error",
    "transition_mode",
}

BLUEPRINT_TOP_LEVEL_KEYS = {
    "schema",
    "schema_version",
    "name",
    "entry_node",
    "settings",
    "nodes",
    "edges",
    "project_capability_exports",
    "project_capability_imports",
    "resources",
    "groups",
    "watchers",
    "interface",
    "subblueprints",
    "blueprint_interface",
    "subblueprint_instances",
    "meta",
    # Optional editing-domain metadata. These fields are validated by their
    # dedicated contracts and are excluded from normalized product identity.
    "project_editing_identity_schema",
    "project_editing_identity_schema_version",
    "project_editing_identity",
    "project_module_schema",
    "project_module_schema_version",
    "project_modules",
    "project_spatial_layout_schema",
    "project_spatial_layout_schema_version",
    "project_spatial_layout",
}

BLUEPRINT_NODE_KEYS = {
    "id",
    "spec",
    "title",
    "position",
    "params",
    "enabled",
    "note",
    "ui",
}

BLUEPRINT_EDGE_KEYS = {
    "id",
    "kind",
    "src_node",
    "src_port",
    "dst_node",
    "dst_port",
    "enabled",
    "label",
    "note",
}

BLUEPRINT_RESOURCE_KEYS = {
    "id",
    "resource_type",
    "name",
    "value",
    "note",
}

BLUEPRINT_GROUP_KEYS = {
    "id",
    "title",
    "position",
    "width",
    "height",
    "color",
    "collapsed",
    "node_ids",
    "ui",
}

BLUEPRINT_WATCHER_KEYS = {
    "id",
    "name",
    "enabled",
    "watch_node",
    "action",
    "target_node",
    "priority",
    "scope",
    "interval_ms",
    "stable_hits",
    "cooldown_ms",
    "rearm_on_disappear",
    "max_event_age_ms",
    "startup_policy",
    "note",
}

BLUEPRINT_SUBBLUEPRINT_REFERENCE_KEYS = {
    "id",
    "path",
    "alias",
    "enabled",
    "note",
}

BLUEPRINT_CANONICAL_INTERFACE_KEYS = {
    "contract",
    "version",
    "interface_id",
    "definition_document_id",
    "revision_or_hash",
    "description",
    "ports",
    "bindings",
}

BLUEPRINT_CANONICAL_INTERFACE_PORT_KEYS = {
    "interface_port_id",
    "display_name",
    "direction",
    "edge_kind",
    "port_type",
    "required",
    "multiple",
    "default",
    "binding_policy",
    "description",
}

BLUEPRINT_CANONICAL_INTERFACE_BINDING_KEYS = {
    "interface_port_id",
    "internal_node_id",
    "internal_port_id",
    "binding_mode",
}

BLUEPRINT_SUBBLUEPRINT_INSTANCE_KEYS = {
    "contract",
    "version",
    "instance_id",
    "definition_ref",
    "resolved_definition_document_id",
    "pinned_interface_revision_or_hash",
    "pinned_interface_snapshot",
    "parameter_overrides",
    "resource_overrides",
    "enabled",
    "position",
    "inline_detail_offset",
    "semantic_role_metadata",
}

RUNTIME_TOP_LEVEL_KEYS = {
    "schema",
    "schema_version",
    "project_name",
    "entry_node",
    "settings",
    "nodes",
    "edges",
    "resources",
    "watchers",
    "meta",
}

RUNTIME_NODE_KEYS = {
    "id",
    "op",
    "task_type",
    "params",
    "source_node",
    "spec",
    "enabled",
    "input_bindings",
    "provenance",
}

RUNTIME_EDGE_KEYS = {
    "id",
    "kind",
    "src_node",
    "src_port",
    "dst_node",
    "dst_port",
    "enabled",
    "label",
    "provenance",
}

RUNTIME_RESOURCE_KEYS = {
    "id",
    "resource_type",
    "value",
    "source",
    "source_node",
    "source_port",
    "provenance",
}

RUNTIME_WATCHER_KEYS = {
    "id",
    "name",
    "watch_node",
    "action",
    "target_node",
    "enabled",
    "priority",
    "scope",
    "interval_ms",
    "stable_hits",
    "cooldown_ms",
    "rearm_on_disappear",
    "max_event_age_ms",
    "startup_policy",
    "contract",
    "scheduler_enabled",
    "provenance",
}

PYTHON_IMPORT_FORBIDDEN = {
    "automation_studio.core": "new modular branch must not import old core package",
    "automation_studio.ui": "Qt branch must not import old Tk UI package",
    "pipeline_runner": "new modular branch must not import old PipelineRunner",
    "pipeline_models": "new modular branch must not import old Pipeline models",
    "pipeline_app": "new modular branch must not import old pipeline_app",
}

SOURCE_ALLOWED_LEGACY_SEAMS = {
    Path("automation_studio/runtime_adapters/legacy_pipeline_adapter.py"),
}


@dataclass
class GuardIssue:
    severity: str
    code: str
    message: str
    path: str = ""

    def format(self) -> str:
        location = f" {self.path}" if self.path else ""
        return f"[{self.severity}] {self.code}{location}: {self.message}"


@dataclass
class GuardReport:
    issues: list[GuardIssue] = field(default_factory=list)

    @property
    def errors(self) -> list[GuardIssue]:
        return [i for i in self.issues if i.severity == "ERROR"]

    @property
    def warnings(self) -> list[GuardIssue]:
        return [i for i in self.issues if i.severity == "WARN"]

    @property
    def ok(self) -> bool:
        return not self.errors

    def error(self, code: str, message: str, path: str | Path = "") -> None:
        self.issues.append(GuardIssue("ERROR", code, message, str(path)))

    def warn(self, code: str, message: str, path: str | Path = "") -> None:
        self.issues.append(GuardIssue("WARN", code, message, str(path)))

    def extend(self, other: "GuardReport") -> None:
        self.issues.extend(other.issues)

    def summary_line(self) -> str:
        return f"errors={len(self.errors)} warnings={len(self.warnings)}"


def _load_json(path: Path, report: GuardReport) -> Any | None:
    try:
        with path.open("r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as exc:  # pragma: no cover - displayed by CLI
        report.error("JSON_LOAD_FAILED", f"failed to load JSON: {exc}", path)
        return None


def _extra_keys(data: dict[str, Any], allowed: set[str]) -> set[str]:
    return set(data.keys()) - allowed


def _check_no_extra_keys(report: GuardReport, data: Any, allowed: set[str], code: str, label: str, path: Path) -> None:
    if not isinstance(data, dict):
        report.error(code, f"{label} must be an object", path)
        return
    extra = _extra_keys(data, allowed)
    if extra:
        report.error(code, f"{label} contains unsupported keys: {sorted(extra)}", path)


def _check_forbidden_keys(report: GuardReport, data: dict[str, Any], forbidden: set[str], code: str, label: str, path: Path) -> None:
    found = sorted(set(data.keys()) & forbidden)
    if found:
        report.error(code, f"{label} contains legacy/polluting keys: {found}", path)


def guard_blueprint_file(path: str | Path, registry: NodeRegistry | None = None) -> GuardReport:
    path = Path(path)
    report = GuardReport()
    data = _load_json(path, report)
    if data is None:
        return report
    return guard_blueprint_payload(data, source_path=path, registry=registry)


def guard_blueprint_payload(
    data: Any, *, source_path: str | Path | None = None, registry: NodeRegistry | None = None,
) -> GuardReport:
    path = Path(source_path) if source_path is not None else Path("<memory>")
    report = GuardReport()
    if not isinstance(data, dict):
        report.error("BLUEPRINT_SHAPE", "blueprint root must be an object", path)
        return report
    if data.get("schema") != "blueprint_v2":
        report.error("BLUEPRINT_SCHEMA", f"expected schema='blueprint_v2', got {data.get('schema')!r}", path)
        return report

    _check_no_extra_keys(report, data, BLUEPRINT_TOP_LEVEL_KEYS, "BLUEPRINT_TOP_LEVEL", "blueprint root", path)

    nodes = data.get("nodes", [])
    if not isinstance(nodes, list):
        report.error("BLUEPRINT_NODES", "nodes must be a list", path)
    else:
        for index, node in enumerate(nodes):
            label = f"nodes[{index}]"
            if not isinstance(node, dict):
                report.error("BLUEPRINT_NODE_SHAPE", f"{label} must be an object", path)
                continue
            _check_no_extra_keys(report, node, BLUEPRINT_NODE_KEYS, "BLUEPRINT_NODE_KEYS", label, path)
            _check_forbidden_keys(report, node, FORBIDDEN_BLUEPRINT_NODE_KEYS, "BLUEPRINT_LEGACY_NODE_KEY", label, path)
            params = node.get("params", {})
            if isinstance(params, dict):
                bad_params = sorted(set(params.keys()) & FORBIDDEN_PARAM_KEYS)
                if bad_params:
                    report.error("BLUEPRINT_LEGACY_PARAM_KEY", f"{label}.params contains forbidden hidden protocol keys: {bad_params}", path)
            else:
                report.error("BLUEPRINT_PARAMS_SHAPE", f"{label}.params must be an object", path)

    for section, allowed, code in [
        ("edges", BLUEPRINT_EDGE_KEYS, "BLUEPRINT_EDGE_KEYS"),
        ("resources", BLUEPRINT_RESOURCE_KEYS, "BLUEPRINT_RESOURCE_KEYS"),
        ("groups", BLUEPRINT_GROUP_KEYS, "BLUEPRINT_GROUP_KEYS"),
        ("watchers", BLUEPRINT_WATCHER_KEYS, "BLUEPRINT_WATCHER_KEYS"),
    ]:
        values = data.get(section, [])
        if not isinstance(values, list):
            report.error(code, f"{section} must be a list", path)
            continue
        for index, item in enumerate(values):
            label = f"{section}[{index}]"
            if not isinstance(item, dict):
                report.error(code, f"{label} must be an object", path)
                continue
            _check_no_extra_keys(report, item, allowed, code, label, path)

    subblueprint_refs = data.get("subblueprints", [])
    if not isinstance(subblueprint_refs, list):
        report.error("BLUEPRINT_SUBBLUEPRINT_REFS", "subblueprints must be a list", path)
    else:
        for index, item in enumerate(subblueprint_refs):
            _check_no_extra_keys(
                report,
                item,
                BLUEPRINT_SUBBLUEPRINT_REFERENCE_KEYS,
                "BLUEPRINT_SUBBLUEPRINT_REFERENCE_KEYS",
                f"subblueprints[{index}]",
                path,
            )

    canonical_interface = data.get("blueprint_interface")
    if canonical_interface is not None:
        _check_no_extra_keys(
            report,
            canonical_interface,
            BLUEPRINT_CANONICAL_INTERFACE_KEYS,
            "BLUEPRINT_CANONICAL_INTERFACE_KEYS",
            "blueprint_interface",
            path,
        )
        if isinstance(canonical_interface, dict):
            for section, allowed, code in (
                ("ports", BLUEPRINT_CANONICAL_INTERFACE_PORT_KEYS, "BLUEPRINT_CANONICAL_INTERFACE_PORT_KEYS"),
                ("bindings", BLUEPRINT_CANONICAL_INTERFACE_BINDING_KEYS, "BLUEPRINT_CANONICAL_INTERFACE_BINDING_KEYS"),
            ):
                values = canonical_interface.get(section, [])
                if not isinstance(values, list):
                    report.error(code, f"blueprint_interface.{section} must be a list", path)
                    continue
                for index, item in enumerate(values):
                    _check_no_extra_keys(
                        report, item, allowed, code,
                        f"blueprint_interface.{section}[{index}]", path
                    )

    instances = data.get("subblueprint_instances", [])
    if not isinstance(instances, list):
        report.error(
            "BLUEPRINT_SUBBLUEPRINT_INSTANCES",
            "subblueprint_instances must be a list",
            path,
        )
    else:
        for index, item in enumerate(instances):
            _check_no_extra_keys(
                report,
                item,
                BLUEPRINT_SUBBLUEPRINT_INSTANCE_KEYS,
                "BLUEPRINT_SUBBLUEPRINT_INSTANCE_KEYS",
                f"subblueprint_instances[{index}]",
                path,
            )

    try:
        project = parse_blueprint_v2(data)
        validation = validate_blueprint_v2(project, registry or default_registry(), source_path=source_path)
        for warning in validation.warnings:
            report.warn("BLUEPRINT_VALIDATOR_WARN", warning, path)
        for error in validation.errors:
            report.error("BLUEPRINT_VALIDATOR_ERROR", error, path)
    except Exception as exc:
        report.error("BLUEPRINT_LOAD_OR_VALIDATE_FAILED", str(exc), path)

    return report


def guard_runtime_plan_file(path: str | Path) -> GuardReport:
    path = Path(path)
    report = GuardReport()
    data = _load_json(path, report)
    if data is None:
        return report
    if not isinstance(data, dict):
        report.error("RUNTIME_SHAPE", "runtime plan root must be an object", path)
        return report
    if data.get("schema") != "runtime_plan_v1":
        report.error("RUNTIME_SCHEMA", f"expected schema='runtime_plan_v1', got {data.get('schema')!r}", path)
        return report

    _check_no_extra_keys(report, data, RUNTIME_TOP_LEVEL_KEYS, "RUNTIME_TOP_LEVEL", "runtime root", path)
    nodes = data.get("nodes", [])
    if not isinstance(nodes, list):
        report.error("RUNTIME_NODES", "nodes must be a list", path)
    else:
        for index, node in enumerate(nodes):
            label = f"nodes[{index}]"
            if not isinstance(node, dict):
                report.error("RUNTIME_NODE_SHAPE", f"{label} must be an object", path)
                continue
            _check_no_extra_keys(report, node, RUNTIME_NODE_KEYS, "RUNTIME_NODE_KEYS", label, path)
            _check_forbidden_keys(report, node, FORBIDDEN_RUNTIME_NODE_KEYS, "RUNTIME_LEGACY_OR_UI_NODE_KEY", label, path)
            params = node.get("params", {})
            if isinstance(params, dict):
                bad_params = sorted(set(params.keys()) & FORBIDDEN_PARAM_KEYS)
                if bad_params:
                    report.error("RUNTIME_LEGACY_PARAM_KEY", f"{label}.params contains forbidden hidden protocol keys: {bad_params}", path)
            else:
                report.error("RUNTIME_PARAMS_SHAPE", f"{label}.params must be an object", path)
            task_type = node.get("task_type", "")
            if not task_type:
                report.error("RUNTIME_TASK_TYPE_MISSING", f"{label} is missing task_type", path)
            elif task_type not in ALLOWED_TASK_TYPES:
                report.error("RUNTIME_TASK_TYPE_INVALID", f"{label}.task_type={task_type!r} is not allowed", path)

    for section, allowed, code in [
        ("edges", RUNTIME_EDGE_KEYS, "RUNTIME_EDGE_KEYS"),
        ("resources", RUNTIME_RESOURCE_KEYS, "RUNTIME_RESOURCE_KEYS"),
        ("watchers", RUNTIME_WATCHER_KEYS, "RUNTIME_WATCHER_KEYS"),
    ]:
        values = data.get(section, [])
        if not isinstance(values, list):
            report.error(code, f"{section} must be a list", path)
            continue
        for index, item in enumerate(values):
            label = f"{section}[{index}]"
            if not isinstance(item, dict):
                report.error(code, f"{label} must be an object", path)
                continue
            _check_no_extra_keys(report, item, allowed, code, label, path)

    return report


def guard_node_specs(registry: NodeRegistry | None = None) -> GuardReport:
    registry = registry or default_registry()
    report = GuardReport()
    for spec in registry.all():
        spec_path = f"NodeSpec:{spec.spec_id}"
        if not spec.spec_id or "." not in spec.spec_id:
            report.error("NODESPEC_ID", "spec_id should be namespace-qualified, e.g. category.name", spec_path)
        if not spec.label:
            report.error("NODESPEC_LABEL", "label is empty", spec_path)
        if not spec.category:
            report.error("NODESPEC_CATEGORY", "category is empty", spec_path)

        input_names = [p.name for p in spec.inputs]
        output_names = [p.name for p in spec.outputs]
        param_names = [p.name for p in spec.params]
        for names, code, label in [
            (input_names, "NODESPEC_DUP_INPUT", "input port"),
            (output_names, "NODESPEC_DUP_OUTPUT", "output port"),
            (param_names, "NODESPEC_DUP_PARAM", "param"),
        ]:
            duplicates = sorted({name for name in names if names.count(name) > 1})
            if duplicates:
                report.error(code, f"duplicate {label} names: {duplicates}", spec_path)

        bad_params = sorted(set(param_names) & FORBIDDEN_PARAM_KEYS)
        if bad_params:
            report.error("NODESPEC_LEGACY_PARAM", f"forbidden hidden protocol params: {bad_params}", spec_path)

        for port in [*spec.inputs, *spec.outputs]:
            if not port.name:
                report.error("NODESPEC_PORT_NAME", "port name is empty", spec_path)
            if port.direction not in ("input", "output"):
                report.error("NODESPEC_PORT_DIRECTION", f"invalid port direction {port.direction!r} on {port.name}", spec_path)
            if port.layer not in ("exec", "data", "resource", "event"):
                report.error("NODESPEC_PORT_LAYER", f"invalid port layer {port.layer!r} on {port.name}", spec_path)
            if port.direction == "input" and port.name not in input_names:
                report.error("NODESPEC_PORT_LOCATION", f"input port {port.name} not listed in inputs", spec_path)
            if port.direction == "output" and port.name not in output_names:
                report.error("NODESPEC_PORT_LOCATION", f"output port {port.name} not listed in outputs", spec_path)
            if port.authoring_role not in {
                "connectable",
                "connectable_optional",
                "terminal_observable",
                "diagnostic_only",
                "receipt_or_result_terminal",
                "deprecated",
                "internal_hidden",
            }:
                report.error(
                    "NODESPEC_PORT_AUTHORING_ROLE",
                    f"invalid authoring_role {port.authoring_role!r} on {port.name}",
                    spec_path,
                )
            if port.type_policy not in {"strict", "dynamic_source"}:
                report.error(
                    "NODESPEC_PORT_TYPE_POLICY",
                    f"invalid type_policy {port.type_policy!r} on {port.name}",
                    spec_path,
                )
            if port.type_policy == "dynamic_source" and not (
                port.direction == "output" and port.port_type == "any"
            ):
                report.error(
                    "NODESPEC_DYNAMIC_SOURCE_POLICY_INVALID",
                    "dynamic_source is only valid on an output typed any",
                    spec_path,
                )


        # V4.15.8.1 Strict Port Contract: input action target ports must be
        # explicit ActionTarget ports.  RecognitionResult -> ActionTarget must
        # go through target.from_recognition; Watcher/Monitor -> ActionTarget
        # must go through target.from_watcher_event.
        if spec.spec_id in {"input.mouse_click", "input.mouse_move", "input.click_target", "input.move_to_target", "input.click_target_adv", "input.double_click_target", "input.press_target", "input.scroll_target"}:
            target_ports = [p for p in spec.inputs if p.name == "target"]
            if target_ports:
                port = target_ports[0]
                if port.layer != "data" or port.port_type != "action_target":
                    report.error(
                        "NODESPEC_STRICT_TARGET_PORT",
                        f"{spec.spec_id}.target must be data/action_target, got {port.layer}/{port.port_type}",
                        spec_path,
                    )
        if spec.spec_id == "input.drag_target":
            expected = {"from_target", "to_target"}
            for port_name in expected:
                target_ports = [p for p in spec.inputs if p.name == port_name]
                if not target_ports:
                    report.error("NODESPEC_STRICT_TARGET_PORT", f"{spec.spec_id}.{port_name} is missing", spec_path)
                    continue
                port = target_ports[0]
                if port.layer != "data" or port.port_type != "action_target":
                    report.error(
                        "NODESPEC_STRICT_TARGET_PORT",
                        f"{spec.spec_id}.{port_name} must be data/action_target, got {port.layer}/{port.port_type}",
                        spec_path,
                    )
        for port in [*spec.inputs, *spec.outputs]:
            label_text = f"{port.label} {port.description}"
            if port.name == "target" and port.layer == "data" and port.port_type != "action_target" and "目标" in label_text:
                report.error(
                    "NODESPEC_MIXED_TARGET_SEMANTIC",
                    f"data target-like port must not mix target semantics with {port.port_type}; use explicit conversion nodes",
                    spec_path,
                )
            if "目标/识别结果" in label_text or "模板/坐标" in label_text:
                report.error(
                    "NODESPEC_MIXED_PORT_LABEL",
                    f"port {port.name} appears to mix multiple data semantics in label/description",
                    spec_path,
                )

        if spec.runtime is not None:
            if not spec.runtime.op:
                report.error("NODESPEC_RUNTIME_OP", "runtime op is empty", spec_path)
            task_type = spec.runtime.resolved_task_type(spec.capabilities, spec.role_tags)
            if task_type not in ALLOWED_TASK_TYPES:
                report.error("NODESPEC_RUNTIME_TASK_TYPE", f"runtime task_type={task_type!r} is not allowed", spec_path)
            input_execs = {p.name for p in spec.inputs if p.layer == "exec"}
            output_execs = {p.name for p in spec.outputs if p.layer == "exec"}
            if input_execs and spec.runtime.input_exec not in input_execs:
                report.error(
                    "NODESPEC_RUNTIME_INPUT_PORT",
                    f"runtime.input_exec={spec.runtime.input_exec!r} is not a declared exec input {sorted(input_execs)}",
                    spec_path,
                )
            if "success" in output_execs and spec.runtime.output_success not in output_execs:
                report.error(
                    "NODESPEC_RUNTIME_SUCCESS_PORT",
                    f"runtime.output_success={spec.runtime.output_success!r} is not a declared success output",
                    spec_path,
                )
            if "failure" in output_execs and spec.runtime.output_failure not in output_execs:
                report.error(
                    "NODESPEC_RUNTIME_FAILURE_PORT",
                    f"runtime.output_failure={spec.runtime.output_failure!r} is not a declared failure output",
                    spec_path,
                )
        elif "not_runtime_node" not in spec.capabilities and "resource_node" not in spec.capabilities:
            report.warn("NODESPEC_NO_RUNTIME", "non-resource NodeSpec has no runtime mapping", spec_path)

    active_specs = registry.authoring_all()
    exact_consumers: dict[tuple[str, str], list[tuple[str, str]]] = {}
    for target_spec in active_specs:
        for target_port in target_spec.inputs:
            if not port_allows_new_authoring_edge(target_port):
                continue
            exact_consumers.setdefault(
                (target_port.layer, target_port.port_type), []
            ).append((target_spec.spec_id, target_port.name))

    for source_spec in active_specs:
        for source_port in source_spec.outputs:
            if source_port.layer == "exec" or not port_allows_new_authoring_edge(source_port):
                continue
            consumers = exact_consumers.get((source_port.layer, source_port.port_type), [])
            if not consumers:
                report.error(
                    "NODESPEC_OUTPUT_UNCONSUMABLE",
                    (
                        f"active connectable output {source_spec.spec_id}.{source_port.name} "
                        f"({source_port.layer}/{source_port.port_type}) has no exact active input consumer; "
                        "mark it terminal/diagnostic/deprecated or add a real typed consumer"
                    ),
                    f"NodeSpec:{source_spec.spec_id}",
                )


    return report


def _import_names_from_ast(tree: ast.AST) -> Iterable[str]:
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                yield node.module


def _relative_path(path: Path, root: Path) -> Path:
    try:
        return path.relative_to(root)
    except ValueError:
        return path


def _ast_call_name(node: ast.Call) -> str:
    func = node.func
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return ""


def _function_calls(tree: ast.AST, function_name: str) -> list[str]:
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == function_name:
            return [
                _ast_call_name(call)
                for call in ast.walk(node)
                if isinstance(call, ast.Call) and _ast_call_name(call)
            ]
    return []


def _function_call_nodes(tree: ast.AST, function_name: str) -> list[ast.Call]:
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == function_name:
            return [call for call in ast.walk(node) if isinstance(call, ast.Call)]
    return []


def _call_has_keyword(call: ast.Call, keyword: str) -> bool:
    return any(item.arg == keyword for item in call.keywords)


def _class_names(tree: ast.AST) -> set[str]:
    return {
        node.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ClassDef)
    }


def _function_node(tree: ast.AST, function_name: str) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
    return next(
        (
            node
            for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name == function_name
        ),
        None,
    )


def _guard_application_cmd_run(tree: ast.AST, rel: Path, report: GuardReport) -> None:
    calls = _function_calls(tree, "cmd_run")
    if not calls:
        report.error("APPLICATION_CMD_RUN_MISSING", "active product CLI cmd_run is missing", rel)
        return
    if calls.count("run_canonical_application") != 1:
        report.error(
            "APPLICATION_ENTRY_CANONICAL_ONLY",
            f"cmd_run must call run_canonical_application exactly once, got {calls.count('run_canonical_application')}",
            rel,
        )
    forbidden = {
        "run_minimal_runtime_plan",
        "run_compiled_blueprint_product",
        "run_saved_blueprint_product",
        "compile_saved_blueprint_product",
        "compile_blueprint_v2_to_runtime_plan",
        "create_run_control",
    }
    bad = sorted(set(calls) & forbidden)
    if bad:
        report.error(
            "APPLICATION_ENTRY_DIRECT_RUNTIME",
            f"cmd_run contains direct compiler/product-host/Runner calls: {bad}",
            rel,
        )


def _guard_root_registry_product_command(
    *,
    root: Path,
    root_tree: ast.AST,
    report: GuardReport,
) -> None:
    # Root main.py is now a composition entrypoint. Product command authority
    # lives in the semantic registry-owned responsibility module. Keep the
    # canonical call invariant while forbidding cmd_run from growing back into
    # the root monolith.
    if _function_node(root_tree, "cmd_run") is not None:
        report.error(
            "ROOT_APPLICATION_CMD_RUN_RETURNED",
            "root main.py must not re-own cmd_run after registry decomposition",
            Path("main.py"),
        )
    build_parser_calls = _function_calls(root_tree, "build_parser")
    if build_parser_calls.count("register_bootstrap_commands") != 1:
        report.error(
            "ROOT_COMMAND_REGISTRY_INSTALL",
            "root build_parser must install the semantic command registry exactly once",
            Path("main.py"),
        )

    product_path = root / "automation_studio" / "cli" / "product_commands.py"
    if not product_path.is_file():
        report.error(
            "ROOT_PRODUCT_COMMAND_MODULE_MISSING",
            "registry-owned product command module is missing",
            Path("automation_studio/cli/product_commands.py"),
        )
        return
    try:
        product_tree = ast.parse(
            product_path.read_text(encoding="utf-8"),
            filename="automation_studio/cli/product_commands.py",
        )
    except SyntaxError as exc:
        report.error(
            "SOURCE_SYNTAX",
            f"syntax error: {exc}",
            Path("automation_studio/cli/product_commands.py"),
        )
        return
    _guard_application_cmd_run(
        product_tree,
        Path("automation_studio/cli/product_commands.py"),
        report,
    )


def guard_source_tree(root: str | Path) -> GuardReport:
    root = Path(root).resolve()
    report = GuardReport()
    package_root = root / "automation_studio"
    if not package_root.exists():
        report.error("SOURCE_ROOT", f"automation_studio package not found under {root}", root)
        return report

    _guarded_top_level_names = {
        "action_effect_verification.py",
        "scene_state_postcondition_verification.py",
        "semantic_action_executor.py",
        "brain_action_closed_loop.py",
        "guided_teaching_product_postcondition_verification.py",
        "human_demonstration_capability_candidate_evidence_binding.py",
        "behavior_learning.py",
        "practice_learning_feedback.py",
        "guided_teaching_verified_learning_feedback.py",
        "guided_teaching_verified_feedback_candidate_review.py",
        "reviewed_strategy_episode_admission.py",
        "reviewed_learned_capability_admission.py",
        "verified_gameplay_skill_binding.py",
        "autonomous_practice_episode.py",
        "resident_learned_capability_grounding_verification.py",
        "installed_skill_product.py",
        "resident_conversation_window.py",
        "cognition_semantic_composition_activation.py",
        "cognition_semantic_composition_final_admission.py",
        "resident_learned_skill_dispatch.py",
        "resident_reuse_first_turn.py",
        "brain_provider_host.py",
        "brain_operation_lifecycle.py",
        "brain_task_session.py",
        "resident_brain_lifecycle.py",
        "resident_request_inbox.py",
        "brain_active_perception.py",
        "brain_tool_workspace_capability.py",
        "resident_brain_minimal_body.py",
        "resident_brain_controlled_workspace.py",
        "main.py",
        "workspace_project.py",
        "project_editing_identity.py",
        "product_runtime_topology.py",
        "product_run_trace.py",
        "product_run_viewmodel.py",
        "canonical_product_run_service.py",
        "canonical_application_run_service.py",
    }
    _global_ast_tokens = (
        "_pin_verification_baseline",
        "_retain_postcondition_evidence",
        "execution_admission_check",
        "v3_compat",
        "legacy_flow",
        "graph_v1",
        "old_runner",
        "mcp",
        "integration_workers",
        "WorkspaceDocumentManager",
        "WorkspaceUndoManager",
        "WorkspaceSaveController",
    )

    for path in sorted(package_root.rglob("*.py")):
        rel = _relative_path(path, root)
        if "__pycache__" in rel.parts:
            continue
        text = path.read_text(encoding="utf-8")
        if (
            len(rel.parts) == 2
            and rel.name not in _guarded_top_level_names
            and not rel.name.startswith(("player2_", "resident_player2_"))
            and not any(token in text for token in _global_ast_tokens)
        ):
            try:
                compile(text, str(rel), "exec")
            except SyntaxError as exc:
                report.error("SOURCE_SYNTAX", f"syntax error: {exc}", rel)
            continue
        try:
            tree = ast.parse(text, filename=str(rel))
        except SyntaxError as exc:
            report.error("SOURCE_SYNTAX", f"syntax error: {exc}", rel)
            continue

        # IC6: evidence may be retained only by its existing producer/host/run
        # record. No consumer may authenticate a dictionary by registering it.
        if any(
            token in text
            for token in (
                "_pin_verification_baseline",
                "_retain_postcondition_evidence",
                "execution_admission_check",
            )
        ):
            evidence_writers = {
                "_pin_verification_baseline": {"resident_application_host.py", "canonical_application_run_service.py"},
                "_retain_postcondition_evidence": {"scene_state_postcondition_verification.py",
                    "resident_application_host.py", "canonical_application_run_service.py"},
            }
            functions = {node.name: node for node in ast.walk(tree)
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
            aliases = {alias.asname or alias.name: alias.name for node in ast.walk(tree)
                if isinstance(node, ast.ImportFrom) for alias in node.names}
            for node in ast.walk(tree):
                if isinstance(node, ast.Assign) and isinstance(node.value, (ast.Name, ast.Attribute)):
                    name = node.value.id if isinstance(node.value, ast.Name) else node.value.attr
                    for target in node.targets:
                        if isinstance(target, ast.Name): aliases[target.id] = aliases.get(name, name)
                if (isinstance(node, ast.Assign) and isinstance(node.value, ast.Call)
                    and _ast_call_name(node.value) == "getattr" and len(node.value.args) >= 2
                    and isinstance(node.value.args[1], ast.Constant)):
                    for target in node.targets:
                        if isinstance(target, ast.Name): aliases[target.id] = str(node.value.args[1].value)
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call): continue
                def callable_name(value):
                    if isinstance(value, ast.Name): name = value.id
                    elif isinstance(value, ast.Attribute): name = value.attr
                    elif (isinstance(value, ast.Call) and _ast_call_name(value) == "getattr"
                        and len(value.args) >= 2 and isinstance(value.args[1], ast.Constant)):
                        name = str(value.args[1].value)
                    else: return ""
                    seen = set()
                    while name in aliases and name not in seen:
                        seen.add(name); name = aliases[name]
                    return name

                name = callable_name(node.func)
                if name in evidence_writers and rel.name not in evidence_writers[name]:
                    report.error("CAUSAL_VERIFICATION_PRODUCER_WRITE_FORBIDDEN", f"{name} at line {node.lineno}", rel)
                for kw in node.keywords:
                    if kw.arg != "execution_admission_check": continue
                    forbidden = {"run", "execute", "submit", "command", "dispatch", "capture", "observe",
                        "run_canonical_product", "run_minimal_runtime_plan", "Runner", "InputService",
                        "get_canonical_application_run_service", "observe_environment_fresh_once",
                        "observe_environment_once", "request_cancel", "request_stop"}
                    pending = [kw.value]
                    visited = set()
                    while pending:
                        body = pending.pop()
                        target = callable_name(body)
                        if target in forbidden or target.startswith(("execute_", "dispatch_", "capture_", "observe_")):
                            report.error("EXECUTION_ADMISSION_CHECK_AUTHORITY_FORBIDDEN",
                                f"{target} at line {body.lineno}; admission revalidation must be read-only", rel)
                        if target in functions and target not in visited:
                            visited.add(target); pending.append(functions[target])
                        for call in ast.walk(body):
                            if not isinstance(call, ast.Call): continue
                            target = callable_name(call.func)
                            if target in forbidden or target.startswith(("execute_", "dispatch_", "capture_", "observe_")):
                                report.error("EXECUTION_ADMISSION_CHECK_AUTHORITY_FORBIDDEN",
                                    f"{target} at line {call.lineno}; admission revalidation must be read-only", rel)
                            if target in functions and target not in visited:
                                visited.add(target); pending.append(functions[target])

        # IC4: verification reads existing run/action/SceneState evidence; it
        # cannot acquire execution, input, capture, or replacement effect truth.
        if rel.name in {"action_effect_verification.py", "scene_state_postcondition_verification.py",
            "semantic_action_executor.py", "brain_action_closed_loop.py",
            "guided_teaching_product_postcondition_verification.py",
              "human_demonstration_capability_candidate_evidence_binding.py",
              # IC5: durable consumers may read formal terminal/verification
              # facts, but cannot obtain replacement execution/Input authorities.
              "behavior_learning.py", "practice_learning_feedback.py",
              "guided_teaching_verified_learning_feedback.py",
              "guided_teaching_verified_feedback_candidate_review.py",
              "reviewed_strategy_episode_admission.py", "reviewed_learned_capability_admission.py",
              "verified_gameplay_skill_binding.py",
              "autonomous_practice_episode.py", "resident_learned_capability_grounding_verification.py"}:
            aliases = {alias.asname or alias.name: alias.name
                for item in ast.walk(tree) if isinstance(item, ast.ImportFrom) for alias in item.names}
            for item in ast.walk(tree):
                if isinstance(item, ast.Assign) and isinstance(item.value, (ast.Name, ast.Attribute)):
                    original = item.value.id if isinstance(item.value, ast.Name) else item.value.attr
                    for target in item.targets:
                        if isinstance(target, ast.Name): aliases[target.id] = aliases.get(original, original)
            forbidden = {"RuntimePlan", "Runner", "RunControl", "InputOwnership", "InputService",
                "UnifiedPerceptionSceneSource", "TemporalSceneStateTracker", "run_minimal_runtime_plan",
                  "run_canonical_product", "get_canonical_application_run_service", "CanonicalApplicationRunService"}
            suffixes = ("EffectManager", "EffectRegistry", "CausalStore", "VerifierRuntime", "FreshnessScheduler", "SceneStateRegistry")
            for item in ast.walk(tree):
                if isinstance(item, ast.ClassDef) and item.name.endswith(suffixes):
                    report.error("CAUSAL_VERIFICATION_PARALLEL_AUTHORITY", item.name, rel)
                if isinstance(item, ast.Call):
                    name = _ast_call_name(item)
                    resolved = aliases.get(name, name)
                    if resolved in forbidden or resolved.endswith(suffixes):
                        report.error("CAUSAL_VERIFICATION_AUTHORITY_FORBIDDEN",
                            f"{name} at line {item.lineno}; read existing verification evidence only", rel)

        # IC1: cognition/Player 2 consumes the existing application run owner.
        # IC3: presentation/cognition bridges may consume exact identity ports,
        # but cannot allocate replacement skill truth or runtime authorities.
        if rel.name in {
            "installed_skill_product.py", "resident_conversation_window.py",
            "cognition_semantic_composition_activation.py",
            "cognition_semantic_composition_final_admission.py",
        }:
            aliases = {
                alias.asname or alias.name: alias.name
                for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
                for alias in node.names
            }
            forbidden = {
                "LearnedBehaviorLibraryRepository", "LearnedCapabilityRegistryRepository",
                "LearnedCapabilitySemanticIndexRepository", "RuntimePlan", "Runner",
                "InputOwnership", "InputService", "run_canonical_product",
            }
            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    name = _ast_call_name(node)
                    if aliases.get(name, name) in forbidden:
                        report.error(
                            "INSTALLED_SKILL_AUTHORITY_FORBIDDEN",
                            f"{name} at line {node.lineno}; consume existing identity/runtime owners", rel,
                        )
        # It cannot allocate another body owner/control/service or bypass admission.
        if (
            rel.name in {"brain_action_closed_loop.py", "resident_learned_skill_dispatch.py", "resident_reuse_first_turn.py"}
            or rel.name.startswith(("player2_", "resident_player2_"))
        ):
            forbidden_calls = {
                "run_canonical_product", "Runner", "RunControl", "InputOwnership",
                "CanonicalApplicationRunService",
            }
            aliases = {
                alias.asname or alias.name: alias.name
                for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
                for alias in node.names
            }
            global_getter = "get_canonical_application_run_service"
            for node in ast.walk(tree):
                # Reject obtaining the getter itself, including imports/aliases,
                # module attributes and getattr; checking calls alone misses a
                # saved alias or a getter passed to a helper.
                obtains_global_owner = (
                    isinstance(node, ast.ImportFrom)
                    and any(
                        alias.name == global_getter
                        or (alias.name == "*" and node.module == "automation_studio.canonical_application_run_service")
                        for alias in node.names
                    )
                ) or (
                    isinstance(node, ast.Attribute) and node.attr == global_getter
                ) or (
                    isinstance(node, ast.Name) and node.id == global_getter
                    and node.id not in aliases
                ) or (
                    isinstance(node, ast.Call) and _ast_call_name(node) == "getattr"
                    and len(node.args) >= 2 and isinstance(node.args[1], ast.Constant)
                    and node.args[1].value == global_getter
                )
                if obtains_global_owner:
                    report.error(
                        "PLAYER2_GLOBAL_APPLICATION_OWNER_FORBIDDEN",
                        f"global application service at line {node.lineno}; inject the application owner explicitly",
                        rel,
                    )
                if isinstance(node, ast.Call):
                    call_name = _ast_call_name(node)
                    if aliases.get(call_name, call_name) in forbidden_calls:
                        report.error(
                            "PLAYER2_APPLICATION_OWNER_BYPASS",
                            f"{call_name} at line {node.lineno} must be owned by the application lifecycle",
                            rel,
                        )

        # IC2 keeps request/session cancellation on the existing owners. It may
        # pass signals across layers, but may not allocate parallel execution or
        # cancellation authorities in these boundaries (including local aliases).
        ic2_boundaries = {
            "brain_provider_host.py", "brain_operation_lifecycle.py", "brain_task_session.py",
            "resident_brain_lifecycle.py", "resident_request_inbox.py", "brain_active_perception.py",
            "brain_tool_workspace_capability.py", "resident_brain_minimal_body.py",
            "resident_brain_controlled_workspace.py",
        }
        if rel.name in ic2_boundaries:
            aliases = {
                alias.asname or alias.name: alias.name
                for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
                for alias in node.names
            }
            for _ in range(3):
                for node in ast.walk(tree):
                    if isinstance(node, ast.Assign) and isinstance(node.value, (ast.Name, ast.Attribute)):
                        original = node.value.id if isinstance(node.value, ast.Name) else node.value.attr
                        for target in node.targets:
                            if isinstance(target, ast.Name):
                                aliases[target.id] = aliases.get(original, original)
            forbidden = {"Runner", "RunControl", "InputOwnership", "CanonicalApplicationRunService",
                         "run_canonical_product", "get_canonical_application_run_service"}
            supervisor_calls = 0
            resident_authority_calls = {"BrainProviderHost": 0, "BrainTaskKernel": 0}
            for node in ast.walk(tree):
                if isinstance(node, ast.ClassDef) and node.name.endswith(("CancellationManager", "CancellationRegistry", "RequestRegistry", "Scheduler")):
                    report.error("IC2_SECOND_LIFECYCLE_AUTHORITY", f"parallel authority {node.name}", rel)
                if isinstance(node, ast.Call):
                    call_name = _ast_call_name(node)
                    resolved = aliases.get(call_name, call_name)
                    if isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name):
                        factory_owner = aliases.get(node.func.value.id, node.func.value.id)
                        if factory_owner == "BrainProviderHost" and node.func.attr == "from_registry_file":
                            resolved = factory_owner
                    if resolved in resident_authority_calls:
                        resident_authority_calls[resolved] += 1
                    parallel = resolved.endswith(("CancellationManager", "CancellationRegistry", "RequestRegistry", "Scheduler"))
                    if resolved == "BrainOperationSupervisor":
                        supervisor_calls += 1
                        parallel = rel.name not in {"brain_active_perception.py", "brain_tool_workspace_capability.py"}
                    if resolved in {"BrainProviderHost", "BrainTaskKernel"}:
                        parallel = rel.name != "resident_brain_lifecycle.py"
                    if resolved in forbidden or parallel:
                        report.error("IC2_SECOND_LIFECYCLE_AUTHORITY", f"{resolved} at line {node.lineno} bypasses existing lifecycle owners", rel)
                    if call_name == "getattr" and len(node.args) > 1 and isinstance(node.args[1], ast.Constant) and node.args[1].value in forbidden:
                        report.error("IC2_SECOND_LIFECYCLE_AUTHORITY", f"dynamic execution authority at line {node.lineno}", rel)
                if isinstance(node, ast.ImportFrom) and any(
                    alias.name == "get_canonical_application_run_service"
                    or (alias.name == "*" and node.module == "automation_studio.canonical_application_run_service")
                    for alias in node.names
                ):
                    report.error("IC2_SECOND_LIFECYCLE_AUTHORITY", "global application getter cannot own request cancellation", rel)
                if isinstance(node, ast.Attribute) and node.attr == "get_canonical_application_run_service":
                    report.error("IC2_SECOND_LIFECYCLE_AUTHORITY", "global application getter cannot own request cancellation", rel)
            if supervisor_calls > 1:
                report.error("IC2_SECOND_LIFECYCLE_AUTHORITY", "multiple operation supervisors in one boundary", rel)
            if any(count > 1 for count in resident_authority_calls.values()):
                report.error("IC2_SECOND_LIFECYCLE_AUTHORITY", "multiple provider/session owners in one boundary", rel)

        imports = list(_import_names_from_ast(tree))
        for imported in imports:
            for forbidden, reason in PYTHON_IMPORT_FORBIDDEN.items():
                if imported == forbidden or imported.startswith(forbidden + "."):
                    report.error("SOURCE_FORBIDDEN_IMPORT", f"forbidden import {imported!r}: {reason}", rel)

        # Phase18H: protocol adapters are detachable armor.  The MCP SDK and
        # protocol-specific adapter package may only be imported from the
        # optional adapter subtree itself.  Core Blueprint/Runtime/Runner/
        # Controller/Resident code must remain importable when that subtree and
        # SDK are physically absent.
        mcp_adapter_root = Path("automation_studio/integrations/mcp")
        inside_mcp_adapter = rel == mcp_adapter_root or mcp_adapter_root in rel.parents
        if not inside_mcp_adapter:
            for imported in imports:
                if (
                    imported == "mcp"
                    or imported.startswith("mcp.")
                    or imported == "mcp_types"
                    or imported.startswith("mcp_types.")
                    or imported == "automation_studio.integrations.mcp"
                    or imported.startswith("automation_studio.integrations.mcp.")
                    or imported == "integration_workers"
                    or imported.startswith("integration_workers.")
                ):
                    report.error(
                        "MCP_CORE_DEPENDENCY_FORBIDDEN",
                        f"core/product source imports detachable MCP/bridge dependency {imported!r}",
                        rel,
                    )

        runner_source = rel.parent == Path("automation_studio/runtime_plan") and (
            rel.name == "runner.py" or rel.name.startswith("_runner_")
        )
        if runner_source or rel in {
            Path("automation_studio/blueprint_v2/models.py"),
            Path("automation_studio/blueprint_v2/serializer.py"),
            Path("automation_studio/runtime_plan/models.py"),
            Path("automation_studio/canonical_application_run_service.py"),
        }:
            leaked_mcp_fields = sorted(
                token for token in (
                    "mcp_server_id",
                    "mcp_tool_name",
                    "mcp_resource_uri",
                    "mcp_session",
                    "mcp_task",
                )
                if token in text.lower()
            )
            if leaked_mcp_fields:
                report.error(
                    "MCP_PROTOCOL_FIELD_LEAK",
                    "core execution/schema surface contains MCP-specific protocol fields: "
                    + ", ".join(leaked_mcp_fields),
                    rel,
                )

        if rel == Path("automation_studio/cli/authoring_commands.py"):
            for function_name, expected_call in (
                ("cmd_validate", "validate_blueprint_authoring_document"),
                ("cmd_compile", "compile_blueprint_authoring_preview"),
            ):
                calls = _function_call_nodes(tree, function_name)
                matching = [call for call in calls if _ast_call_name(call) == expected_call]
                if not matching or not all(_call_has_keyword(call, "source_path") for call in matching):
                    report.error(
                        "CANONICAL_AUTHORING_SOURCE_PATH_MISSING",
                        f"{function_name} must call {expected_call} with source_path",
                        rel,
                    )

        if rel in {
            Path("automation_studio/ui_qt/main_window.py"),
            Path("automation_studio/ui_qt/dialogs/subblueprint_manager_dialogs.py"),
        }:
            direct_forbidden = {
                "validate_blueprint_v2",
                "compile_blueprint_v2_to_runtime_plan",
            }
            for call in (node for node in ast.walk(tree) if isinstance(node, ast.Call)):
                call_name = _ast_call_name(call)
                if call_name in direct_forbidden:
                    report.error(
                        "CANONICAL_AUTHORING_DIRECT_VALIDATE_COMPILE",
                        f"normal Qt authoring must use the canonical authoring helper, found {call_name}",
                        rel,
                    )
                if call_name in {
                    "validate_blueprint_authoring_document",
                    "compile_blueprint_authoring_preview",
                } and not _call_has_keyword(call, "source_path"):
                    report.error(
                        "CANONICAL_AUTHORING_SOURCE_PATH_MISSING",
                        f"{call_name} call must pass source_path",
                        rel,
                    )

        if rel == Path("automation_studio/ui_qt/main_window.py"):
            for call in (node for node in ast.walk(tree) if isinstance(node, ast.Call)):
                if _ast_call_name(call) != "addAction" or len(call.args) < 2:
                    continue
                callback = call.args[1]
                if isinstance(callback, ast.Attribute) and callback.attr == "set_selected_nodes_project_module_association":
                    report.error(
                        "LEGACY_NODE_MODULE_AUTHORING_REACHABLE",
                        "normal product menus must not expose legacy node-to-module membership writes",
                        rel,
                    )

        if rel == Path("automation_studio/ui_qt/canvas/graph_canvas.py"):
            scene_constructors = [
                call
                for call in (node for node in ast.walk(tree) if isinstance(node, ast.Call))
                if _ast_call_name(call) == "QGraphicsScene"
            ]
            if len(scene_constructors) != 1:
                report.error(
                    "GRAPH_CANVAS_SINGLE_SCENE",
                    f"GraphCanvas must construct exactly one QGraphicsScene, found {len(scene_constructors)}",
                    rel,
                )
            if "class SubBlueprintInstanceItem(QGraphicsItem):" not in text:
                report.error(
                    "CANONICAL_INSTANCE_GRAPH_OBJECT_MISSING",
                    "canonical SubBlueprintInstance must render as an item on the existing GraphCanvas",
                    rel,
                )
            for imported in imports:
                if imported.startswith("automation_studio.runtime_plan.runner"):
                    report.error(
                        "GRAPH_CANVAS_IMPORTS_RUNNER",
                        "GraphCanvas must project product state and never own the Runner",
                        rel,
                    )
            for forbidden_token in (
                "UnifiedHierarchicalSceneCanvas(",
                "PresentationFocusState(",
                "RuntimeSession(",
            ):
                if forbidden_token in text:
                    report.error(
                        "GRAPH_CANVAS_LEGACY_OR_RUNTIME_REENTRY",
                        f"existing GraphCanvas must not construct {forbidden_token[:-1]}",
                        rel,
                    )

        if rel.parts[:2] == ("automation_studio", "runtime_plan"):
            if rel.name != "compiler.py":
                for imported in imports:
                    if imported.startswith("automation_studio.blueprint_v2"):
                        report.error(
                            "RUNTIME_IMPORTS_BLUEPRINT",
                            f"runtime execution/model module imports editor blueprint layer: {imported!r}",
                            rel,
                        )
            for imported in imports:
                if imported.startswith("automation_studio.ui_qt"):
                    report.error("RUNTIME_IMPORTS_UI", f"runtime_plan imports UI layer: {imported!r}", rel)

        if rel == Path("automation_studio/blueprint_v2/models.py"):
            if "subblueprint_instances" not in text or "class SubBlueprintInstance" not in text:
                report.error(
                    "CANONICAL_SUBBLUEPRINT_INSTANCE_SCHEMA",
                    "canonical SubBlueprint instance schema is missing from Blueprint v2",
                    rel,
                )
            if "cross_module_relations" in text:
                report.error(
                    "CANONICAL_SUBBLUEPRINT_DUPLICATE_RELATION_STORE",
                    "Blueprint v2 must not persist a separate cross_module_relations graph",
                    rel,
                )

        if runner_source:
            for imported in imports:
                if imported.startswith("automation_studio.canonical_subblueprint_instance"):
                    report.error(
                        "CANONICAL_SUBBLUEPRINT_SECOND_RUNTIME_PATH",
                        "the unique Runner must not import the C2 authoring/definition resolver",
                        rel,
                    )

        if rel == Path("automation_studio/runtime_plan/compiler.py"):
            if "flatten_canonical_subblueprint_composition" not in text:
                report.error(
                    "CANONICAL_HIERARCHICAL_STANDARD_COMPILER_MISSING",
                    "C3 canonical instances must be flattened by the standard compiler",
                    rel,
                )
            if "canonical_hierarchical_unique_runner" not in text:
                report.error(
                    "CANONICAL_HIERARCHICAL_UNIQUE_RUNNER_MARKER_MISSING",
                    "hierarchical compilation must emit one RuntimePlan for the unique Runner",
                    rel,
                )

        if rel.parts[:2] in (("automation_studio", "blueprint_v2"), ("automation_studio", "nodes")):
            for imported in imports:
                if imported.startswith("automation_studio.ui_qt"):
                    report.error("EDITOR_CORE_IMPORTS_UI", f"core schema/spec layer imports UI layer: {imported!r}", rel)
                if imported.startswith("automation_studio.runtime_adapters"):
                    report.error("EDITOR_CORE_IMPORTS_LEGACY_ADAPTER", f"core schema/spec layer imports legacy adapter: {imported!r}", rel)

        if rel in {
            Path("automation_studio/workspace_project.py"),
            Path("automation_studio/project_editing_identity.py"),
            Path("automation_studio/ui_qt/documents/models.py"),
            Path("automation_studio/ui_qt/documents/manager.py"),
        }:
            forbidden_workspace_imports = (
                "automation_studio.runtime_plan",
                "automation_studio.blueprint_runtime_product",
                "automation_studio.canonical_application_run_service",
                "automation_studio.capture_backend",
                "automation_studio.capture_backend_product",
                "automation_studio.controller_product",
                "automation_studio.generic_input_product",
                "automation_studio.input_ownership",
                "automation_studio.services.input_service",
            )
            for imported in imports:
                if any(
                    imported == forbidden or imported.startswith(forbidden + ".")
                    for forbidden in forbidden_workspace_imports
                ):
                    report.error(
                        "WORKSPACE_RUNTIME_IMPORT",
                        f"workspace/project identity document core imports runtime capability {imported!r}",
                        rel,
                    )
            if "QSettings" in text or "PySide6.QtCore" in imports:
                report.error(
                    "WORKSPACE_QSETTINGS_TRUTH",
                    "workspace membership and world-position truth must not be stored through QSettings",
                    rel,
                )

        if rel == Path("automation_studio/project_editing_identity.py"):
            identity_functions = {
                "new_project_uid",
                "materialize_project_editing_identity",
                "assign_new_project_editing_identity",
            }
            forbidden_identity_calls = {
                "hash",
                "sha1",
                "sha256",
                "resolve",
                "absolute",
                "normalize_document_path",
            }
            for function_name in identity_functions:
                node = _function_node(tree, function_name)
                if node is None:
                    report.error(
                        "PROJECT_UID_STABLE_SOURCE",
                        f"missing project identity function {function_name}",
                        rel,
                    )
                    continue
                calls = {
                    _ast_call_name(call)
                    for call in ast.walk(node)
                    if isinstance(call, ast.Call)
                }
                bad = sorted(calls & forbidden_identity_calls)
                if bad:
                    report.error(
                        "PROJECT_UID_STABLE_SOURCE",
                        f"{function_name} derives project_uid from mutable path/name/hash facts: {bad}",
                        rel,
                    )
            new_uid_calls = _function_calls(tree, "new_project_uid")
            if new_uid_calls.count("uuid4") != 1:
                report.error(
                    "PROJECT_UID_STABLE_SOURCE",
                    "new_project_uid must create exactly one opaque uuid4 identity",
                    rel,
                )

        if rel == Path("automation_studio/workspace_project.py"):
            required_tokens = (
                "workspace_project_ref_id",
                "project_uid",
                "relink_missing_workspace_project",
                "replace_missing_workspace_project_reference",
                "WORKSPACE_RELINK_PROJECT_UID_MISMATCH",
            )
            missing = [token for token in required_tokens if token not in text]
            if missing:
                report.error(
                    "WORKSPACE_REF_IDENTITY",
                    f"workspace membership identity contract is incomplete: {missing}",
                    rel,
                )
            relink_node = _function_node(tree, "relink_missing_workspace_project")
            if relink_node is None:
                report.error(
                    "WORKSPACE_NO_AUTO_REBIND",
                    "explicit relink function is missing",
                    rel,
                )
            else:
                relink_calls = {
                    _ast_call_name(call)
                    for call in ast.walk(relink_node)
                    if isinstance(call, ast.Call)
                }
                required = {"load_blueprint_v2", "require_project_uid"}
                if not required.issubset(relink_calls):
                    report.error(
                        "WORKSPACE_NO_AUTO_REBIND",
                        "Relink must load the selected project and validate its persisted project_uid",
                        rel,
                    )
                forbidden = {"glob", "rglob", "iterdir", "find_by_name"}
                bad = sorted(relink_calls & forbidden)
                if bad:
                    report.error(
                        "WORKSPACE_NO_AUTO_REBIND",
                        f"Relink performs automatic similarity/directory search: {bad}",
                        rel,
                    )

        forbidden_workspace_manager_names = {
            "WorkspaceDocumentManager",
            "WorkspaceUndoManager",
            "WorkspaceSaveController",
        }
        bad_manager_classes = sorted(_class_names(tree) & forbidden_workspace_manager_names)
        if bad_manager_classes:
            report.error(
                "WORKSPACE_DOCUMENT_FRAMEWORK",
                f"parallel workspace document infrastructure is forbidden: {bad_manager_classes}",
                rel,
            )
        if rel == Path("automation_studio/ui_qt/documents/models.py"):
            if "WorkspaceDocument" not in _class_names(tree):
                report.error(
                    "WORKSPACE_DOCUMENT_FRAMEWORK",
                    "WorkspaceDocument must live in the existing document model module",
                    rel,
                )
        if rel == Path("automation_studio/ui_qt/documents/manager.py"):
            manager_classes = [
                node
                for node in tree.body
                if isinstance(node, ast.ClassDef) and node.name == "DocumentManager"
            ]
            if len(manager_classes) != 1 or "add_workspace_document" not in text:
                report.error(
                    "WORKSPACE_DOCUMENT_FRAMEWORK",
                    "the existing DocumentManager must own WorkspaceDocument lifecycle",
                    rel,
                )

        if rel == Path("automation_studio/product_runtime_topology.py"):
            forbidden_topology_imports = (
                "automation_studio.runtime_plan.runner",
                "automation_studio.runtime_plan.run_control",
                "automation_studio.generic_input_product",
                "automation_studio.controller_product",
                "automation_studio.capture_backend_product",
                "automation_studio.capture_backend_v2_runtime",
                "automation_studio.framebus_latest_only",
                "automation_studio.input_ownership",
                "automation_studio.approved_model_runtime_product",
                "automation_studio.services.input_service",
                "automation_studio.ui_qt",
            )
            for imported in imports:
                if any(
                    imported == forbidden or imported.startswith(forbidden + ".")
                    for forbidden in forbidden_topology_imports
                ):
                    report.error(
                        "RUNTIME_TOPOLOGY_EXECUTION_IMPORT",
                        f"read-only ProductRuntimeTopology imports execution/resource capability {imported!r}",
                        rel,
                    )

        if rel == Path("automation_studio/product_run_trace.py"):
            forbidden_trace_imports = (
                "automation_studio.runtime_plan.runner",
                "automation_studio.runtime_plan.run_control",
                "automation_studio.generic_input_product",
                "automation_studio.controller_product",
                "automation_studio.capture_backend_product",
                "automation_studio.services.input_service",
                "automation_studio.ui_qt",
            )
            for imported in imports:
                if any(
                    imported == forbidden or imported.startswith(forbidden + ".")
                    for forbidden in forbidden_trace_imports
                ):
                    report.error(
                        "RUN_TRACE_EXECUTION_IMPORT",
                        f"read-only ProductRunTrace imports execution/topology capability {imported!r}",
                        rel,
                    )

        if rel == Path("automation_studio/product_run_viewmodel.py"):
            forbidden_viewmodel_imports = (
                "automation_studio.runtime_plan.runner",
                "automation_studio.runtime_plan.run_control",
                "automation_studio.generic_input_product",
                "automation_studio.controller_product",
                "automation_studio.capture_backend_product",
                "automation_studio.ui_qt",
            )
            for imported in imports:
                if any(
                    imported == forbidden or imported.startswith(forbidden + ".")
                    for forbidden in forbidden_viewmodel_imports
                ):
                    report.error(
                        "VIEWMODEL_EXECUTION_IMPORT",
                        f"read-only ProductRunViewModel imports execution capability {imported!r}",
                        rel,
                    )

        if rel == Path("automation_studio/canonical_product_run_service.py"):
            for imported in imports:
                if imported == "automation_studio.runtime_plan.runner" or imported.startswith(
                    "automation_studio.runtime_plan.runner."
                ):
                    report.error(
                        "CANONICAL_SERVICE_IMPORTS_RUNNER",
                        f"canonical service must delegate through product host, not import Runner: {imported!r}",
                        rel,
                    )
            direct_runner_calls = 0
            product_host_calls = 0
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                call_name = _ast_call_name(node)
                if call_name == "run_minimal_runtime_plan":
                    direct_runner_calls += 1
                elif call_name == "run_compiled_blueprint_product":
                    product_host_calls += 1
            if direct_runner_calls:
                report.error(
                    "CANONICAL_SERVICE_CALLS_RUNNER",
                    "canonical service must not call run_minimal_runtime_plan directly",
                    rel,
                )
            if product_host_calls != 1:
                report.error(
                    "CANONICAL_SERVICE_PRODUCT_HOST_DELEGATION",
                    f"expected exactly one product-host delegation call, got {product_host_calls}",
                    rel,
                )

        if rel == Path("automation_studio/canonical_application_run_service.py"):
            forbidden_application_imports = (
                "automation_studio.runtime_plan.runner",
                "automation_studio.ui_qt",
            )
            for imported in imports:
                if any(
                    imported == forbidden or imported.startswith(forbidden + ".")
                    for forbidden in forbidden_application_imports
                ):
                    report.error(
                        "CANONICAL_APPLICATION_BOUNDARY_IMPORT",
                        f"canonical application facade imports forbidden execution/UI layer {imported!r}",
                        rel,
                    )
            application_calls = [
                _ast_call_name(node)
                for node in ast.walk(tree)
                if isinstance(node, ast.Call) and _ast_call_name(node)
            ]
            if application_calls.count("run_canonical_product") != 1:
                report.error(
                    "CANONICAL_APPLICATION_DELEGATION",
                    "canonical application facade must delegate to run_canonical_product exactly once",
                    rel,
                )
            bad = sorted(
                set(application_calls)
                & {
                    "run_minimal_runtime_plan",
                    "run_compiled_blueprint_product",
                    "run_saved_blueprint_product",
                    "compile_saved_blueprint_product",
                }
            )
            if bad:
                report.error(
                    "CANONICAL_APPLICATION_DIRECT_RUNTIME",
                    f"canonical application facade bypasses canonical product service: {bad}",
                    rel,
                )
            required_live_resolution_tokens = {
                "APPLICATION_MODE_LIVE_AUTO",
                "resolve_saved_blueprint_live_execution_request",
                "_effective_saved_blueprint_resources",
                "flatten_canonical_subblueprint_composition",
                "LIVE_EXECUTION_POLICY_REQUIRED",
                "LIVE_EXECUTION_POLICY_AMBIGUOUS",
            }
            missing_live_resolution_tokens = sorted(
                token for token in required_live_resolution_tokens if token not in text
            )
            if missing_live_resolution_tokens:
                report.error(
                    "CANONICAL_APPLICATION_LIVE_MODE_RESOLUTION_MISSING",
                    "canonical application facade must resolve the session 实测 permission from Saved Blueprint policy resources: "
                    + ", ".join(missing_live_resolution_tokens),
                    rel,
                )
            required_saved_bound_tokens = {
                "resolve_saved_blueprint_execution_bounds",
                "SAVED_BLUEPRINT_MAX_STEPS_INVALID",
                "APPLICATION_MAX_STEPS_UNRESOLVED",
            }
            missing_saved_bound_tokens = sorted(
                token for token in required_saved_bound_tokens if token not in text
            )
            if missing_saved_bound_tokens:
                report.error(
                    "CANONICAL_APPLICATION_SAVED_EXECUTION_BOUND_MISSING",
                    "canonical application facade must snapshot Saved Blueprint execution bounds before product execution: "
                    + ", ".join(missing_saved_bound_tokens),
                    rel,
                )

        if rel.parts[:2] == ("automation_studio", "ui_qt"):
            forbidden_qt_imports = (
                "automation_studio.runtime_plan.runner",
                "automation_studio.runtime_plan.run_control",
                "automation_studio.blueprint_runtime_product",
            )
            for imported in imports:
                if any(
                    imported == forbidden or imported.startswith(forbidden + ".")
                    for forbidden in forbidden_qt_imports
                ):
                    report.error(
                        "QT_DIRECT_RUNTIME_IMPORT",
                        f"Qt product surface imports Runner/RunControl/product host directly: {imported!r}",
                        rel,
                    )
            qt_calls = {
                _ast_call_name(node)
                for node in ast.walk(tree)
                if isinstance(node, ast.Call) and _ast_call_name(node)
            }
            forbidden_qt_calls = {
                "run_minimal_runtime_plan",
                "create_run_control",
                "run_compiled_blueprint_product",
                "run_saved_blueprint_product",
                "RuntimeServiceBundle",
                "materialize_capture_perception_runtime",
                "materialize_approved_model_runtime",
                "materialize_generic_input_runtime",
                "materialize_controller_runtime",
            }
            bad_qt_calls = sorted(qt_calls & forbidden_qt_calls)
            if bad_qt_calls:
                report.error(
                    "QT_SERVICE_OR_RUNTIME_OWNERSHIP",
                    f"Qt product surface owns execution/materialization calls: {bad_qt_calls}",
                    rel,
                )

        if rel in {
            Path("automation_studio/ui_qt/project_spatial_scene.py"),
            Path("automation_studio/ui_qt/spatial_runtime_overlay.py"),
            Path("automation_studio/ui_qt/widgets/project_semantic_canvas.py"),
        }:
            forbidden_spatial_imports = (
                "automation_studio.runtime_plan",
                "automation_studio.blueprint_runtime_product",
                "automation_studio.canonical_application_run_service",
                "automation_studio.services",
                "automation_studio.ui_qt.canvas.graph_canvas",
                "automation_studio.nodes",
                "automation_studio.blueprint_v2.serializer",
            )
            for imported in imports:
                if any(
                    imported == forbidden or imported.startswith(forbidden + ".")
                    for forbidden in forbidden_spatial_imports
                ):
                    report.error(
                        "SPATIAL_CANVAS_PROTOCOL_OR_RUNTIME_IMPORT",
                        f"editing-only spatial project surface imports forbidden graph/runtime capability {imported!r}",
                        rel,
                    )
            spatial_calls = {
                _ast_call_name(node)
                for node in ast.walk(tree)
                if isinstance(node, ast.Call) and _ast_call_name(node)
            }
            bad_spatial_calls = sorted(
                spatial_calls
                & {
                    "run_minimal_runtime_plan",
                    "reserve_canonical_application_run",
                    "request_canonical_application_command",
                    "compile_blueprint_v2_to_runtime_plan",
                    "RuntimeServiceBundle",
                    "create_run_control",
                }
            )
            if bad_spatial_calls:
                report.error(
                    "SPATIAL_CANVAS_EXECUTION_OWNERSHIP",
                    f"editing-only spatial project surface owns execution/compiler calls: {bad_spatial_calls}",
                    rel,
                )

        if rel == Path("automation_studio/ui_qt/spatial_runtime_overlay.py"):
            if any(token in text for token in ("TaskFlowBus", "RuntimeSignalBus", "new_runtime_bus")):
                report.error(
                    "SPATIAL_RUNTIME_OVERLAY_NEW_BUS",
                    "read-only spatial runtime overlay must not create a new runtime signal bus",
                    rel,
                )

        if rel == Path("automation_studio/ui_qt/widgets/project_semantic_canvas.py"):
            canvas_text = text
            if "_relation_items" not in canvas_text or "_runtime_path_items" not in canvas_text:
                report.error(
                    "SPATIAL_EDITING_RUNTIME_LAYER_SEPARATION",
                    "spatial canvas must keep editing relations and runtime paths in separate item stores",
                    rel,
                )
            semantic_classes = [
                node for node in tree.body
                if isinstance(node, ast.ClassDef) and node.name == "ProjectSemanticCanvas"
            ]
            if len(semantic_classes) != 1:
                report.error(
                    "SPATIAL_CANVAS_CLASS_IDENTITY",
                    "expected exactly one ProjectSemanticCanvas class",
                    rel,
                )
            else:
                bases = {
                    base.id if isinstance(base, ast.Name)
                    else base.attr if isinstance(base, ast.Attribute)
                    else ""
                    for base in semantic_classes[0].bases
                }
                if "QGraphicsView" not in bases or "GraphCanvas" in bases:
                    report.error(
                        "SPATIAL_CANVAS_GRAPH_INHERITANCE",
                        f"ProjectSemanticCanvas must inherit QGraphicsView only, got {sorted(bases)}",
                        rel,
                    )

        if rel == Path("automation_studio/ui_qt/project_spatial_scene.py"):
            forbidden_relation_members = {"ORCHESTRATION", "OBSERVATION"}
            for node in tree.body:
                if not isinstance(node, ast.ClassDef) or node.name != "SpatialRelationKind":
                    continue
                members = {
                    child.targets[0].id
                    for child in node.body
                    if isinstance(child, ast.Assign)
                    and len(child.targets) == 1
                    and isinstance(child.targets[0], ast.Name)
                }
                bad_members = sorted(members & forbidden_relation_members)
                if bad_members:
                    report.error(
                        "SPATIAL_RELATION_RUNTIME_SEMANTICS",
                        f"editing relation enum contains runtime-like members: {bad_members}",
                        rel,
                    )

        if rel == Path("automation_studio/ui_qt/runtime_worker.py"):
            worker_calls = [
                _ast_call_name(node)
                for node in ast.walk(tree)
                if isinstance(node, ast.Call) and _ast_call_name(node)
            ]
            if worker_calls.count("execute_canonical_application_run") != 1:
                report.error(
                    "QT_WORKER_CANONICAL_ONLY",
                    "Qt worker must call execute_canonical_application_run exactly once",
                    rel,
                )

        if rel == Path("automation_studio/ui_qt/main_window.py"):
            navigation_store_inits = [
                node
                for node in ast.walk(tree)
                if isinstance(node, ast.Call)
                and _ast_call_name(node) == "ProjectNavigationStore"
            ]
            if navigation_store_inits:
                report.error(
                    "QT_RETIRED_PROJECT_NAVIGATION_STORE",
                    "GraphCanvas-only product path must not construct ProjectNavigationStore",
                    rel,
                )
            retired_surface_calls = {
                "ProjectModuleNavigationOverlay",
                "UnifiedHierarchicalSceneCanvas",
            }
            constructed_retired_surfaces = [
                _ast_call_name(node)
                for node in ast.walk(tree)
                if isinstance(node, ast.Call)
                and _ast_call_name(node) in retired_surface_calls
            ]
            if constructed_retired_surfaces:
                report.error(
                    "QT_RETIRED_SPATIAL_PRODUCT_SURFACE",
                    "GraphCanvas-only product path constructed retired spatial surfaces: "
                    + ", ".join(sorted(constructed_retired_surfaces)),
                    rel,
                )
            start_calls = _function_calls(tree, "_start_runtime_worker")
            if start_calls.count("reserve_canonical_application_run") != 1:
                report.error(
                    "QT_START_CANONICAL_RESERVATION",
                    "Qt _start_runtime_worker must reserve exactly one canonical application run",
                    rel,
                )
            for function_name in (
                "_start_runtime_worker",
                "run_runtime_plan",
                "run_vision_runtime_plan",
                "_self_check_run_sync",
            ):
                calls = set(_function_calls(tree, function_name))
                bad = sorted(
                    calls
                    & {
                        "run_minimal_runtime_plan",
                        "run_compiled_blueprint_product",
                        "compile_saved_blueprint_product",
                        "create_run_control",
                    }
                )
                if bad:
                    report.error(
                        "QT_APPLICATION_ENTRY_DIRECT_RUNTIME",
                        f"Qt product method {function_name} contains direct runtime calls: {bad}",
                        rel,
                    )
            forbidden_legacy_input_tokens = {
                "_input_backend_override",
                "_input_checkbox_confirmed",
                "_input_second_confirmation_confirmed",
                "_controlled_real_input_session_opt_in",
                "run_input_runtime_plan",
                "_execute_runtime_input_action",
            }
            leaked_legacy_input_tokens = sorted(
                token for token in forbidden_legacy_input_tokens if token in text
            )
            if leaked_legacy_input_tokens:
                report.error(
                    "QT_LEGACY_REAL_INPUT_ADMISSION",
                    "Qt main product path retains legacy backend/confirmation/input-executor state: "
                    + ", ".join(leaked_legacy_input_tokens),
                    rel,
                )
            if "APPLICATION_MODE_LIVE_AUTO" not in text:
                report.error(
                    "QT_SAVED_BLUEPRINT_LIVE_RESOLUTION_MISSING",
                    "Qt main product run must submit live_auto and let the canonical application layer resolve the Saved Blueprint policy family",
                    rel,
                )
            direct_real_mode_tokens = {
                "APPLICATION_MODE_APPROVED_REAL_INPUT",
                "APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP",
            }
            leaked_direct_real_modes = sorted(
                token for token in direct_real_mode_tokens if token in text
            )
            if leaked_direct_real_modes:
                report.error(
                    "QT_DIRECT_REAL_EXECUTION_MODE_AUTHORITY",
                    "Qt must not choose a concrete real-input mode; Saved Blueprint policy resolution belongs to the canonical application layer: "
                    + ", ".join(leaked_direct_real_modes),
                    rel,
                )
            if "max_steps=None" not in text or "max_steps=100" in text:
                report.error(
                    "QT_HIDDEN_FIXED_STEP_BUDGET",
                    "Qt must delegate the run step budget to Saved Blueprint resolution instead of owning a hidden fixed max_steps value",
                    rel,
                )

        if rel == Path("automation_studio/ui_qt/panels/runtime_debug_panel.py"):
            forbidden_debug_admission_tokens = {
                "input_backend_combo",
                "real_input_confirm_check",
                "run_timeout_spin",
                "def selected_input_backend",
                "def real_input_confirmed",
            }
            leaked_debug_admission_tokens = sorted(
                token for token in forbidden_debug_admission_tokens if token in text
            )
            if leaked_debug_admission_tokens:
                report.error(
                    "QT_DEBUG_CENTER_REAL_INPUT_AUTHORITY",
                    "RuntimeDebugPanel must remain informational and cannot own real-input admission: "
                    + ", ".join(leaked_debug_admission_tokens),
                    rel,
                )

        if rel == Path("automation_studio/ui_qt/widgets/runtime_command_island.py"):
            if "RuntimeHudLiveTestToggle" not in text or "live_test_enabled" not in text:
                report.error(
                    "QT_LIVE_TEST_TOGGLE_MISSING",
                    "Runtime Command Island must expose the session-only 实测 toggle",
                    rel,
                )
            if "input_run_requested" in text:
                report.error(
                    "QT_DUPLICATE_INPUT_RUN_ENTRY",
                    "Runtime Command Island must not expose a second input-run product entry",
                    rel,
                )

    root_main = root / "main.py"
    if not root_main.is_file():
        report.error("ROOT_APPLICATION_ENTRY_MISSING", "root main.py is missing", _relative_path(root_main, root))
    else:
        try:
            root_tree = ast.parse(root_main.read_text(encoding="utf-8"), filename="main.py")
        except SyntaxError as exc:
            report.error("SOURCE_SYNTAX", f"syntax error: {exc}", Path("main.py"))
        else:
            _guard_root_registry_product_command(root=root, root_tree=root_tree, report=report)

    return report


def _is_blueprint_v2_json(path: Path) -> bool:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return False
    return isinstance(data, dict) and data.get("schema") == "blueprint_v2"


def discover_managed_demo_blueprint_files(root: str | Path) -> list[Path]:
    """Return official demo blueprints owned by the regression manifest.

    Architecture guard used to scan every examples/*.json file.  That made user
    scratch projects such as examples/123.json break smoke/debug-run after the
    strict port contract started correctly rejecting old connections.  The
    default guard must validate package-owned demo projects only; explicit
    --project or --include-user-examples is still available when users want to
    validate scratch projects.
    """
    root = Path(root)
    result: list[Path] = []
    seen: set[Path] = set()
    for _kind, project_path, _plan_path in DEMO_KINDS:
        path = root / Path(project_path.replace("\\", "/"))
        if path in seen or not path.exists():
            continue
        seen.add(path)
        if _is_blueprint_v2_json(path):
            result.append(path)
    return sorted(result)


def discover_user_example_blueprint_files(root: str | Path) -> list[Path]:
    root = Path(root)
    managed = {p.resolve() for p in discover_managed_demo_blueprint_files(root)}
    candidates: list[Path] = []
    for pattern in ("examples/*.blueprint_v2.json", "examples/*.json"):
        candidates.extend(root.glob(pattern))
    result: list[Path] = []
    seen: set[Path] = set()
    for path in candidates:
        resolved = path.resolve()
        if resolved in seen or resolved in managed:
            continue
        seen.add(resolved)
        if _is_blueprint_v2_json(path):
            result.append(path)
    return sorted(result)


def discover_blueprint_files(root: str | Path, *, include_user_examples: bool = False) -> list[Path]:
    result = discover_managed_demo_blueprint_files(root)
    if include_user_examples:
        result.extend(discover_user_example_blueprint_files(root))
    return sorted(result)


def guard_project_and_compiled_plan(path: str | Path, registry: NodeRegistry | None = None) -> GuardReport:
    path = Path(path)
    registry = registry or default_registry()
    report = GuardReport()
    bp_report = guard_blueprint_file(path, registry)
    report.extend(bp_report)
    if bp_report.ok:
        try:
            project = load_blueprint_v2(path)
            plan = compile_blueprint_v2_to_runtime_plan(project, registry, source_path=path)
            temp_path = Path("<compiled-runtime-plan>")
            data = plan.to_dict()
            runtime_report = _guard_runtime_plan_data(data, temp_path)
            report.extend(runtime_report)
        except RuntimePlanCompileError as exc:
            report.error(
                "COMPILED_RUNTIME_GUARD_FAILED",
                f"failed to compile/check runtime plan: {exc}",
                path,
            )
        except Exception as exc:
            report.error("COMPILED_RUNTIME_GUARD_FAILED", f"failed to compile/check runtime plan: {exc}", path)
    return report


def _guard_runtime_plan_data(data: dict[str, Any], path: Path) -> GuardReport:
    report = GuardReport()
    if data.get("schema") != "runtime_plan_v1":
        report.error("RUNTIME_SCHEMA", f"expected schema='runtime_plan_v1', got {data.get('schema')!r}", path)
        return report
    _check_no_extra_keys(report, data, RUNTIME_TOP_LEVEL_KEYS, "RUNTIME_TOP_LEVEL", "runtime root", path)
    for index, node in enumerate(data.get("nodes", [])):
        if not isinstance(node, dict):
            report.error("RUNTIME_NODE_SHAPE", f"nodes[{index}] must be an object", path)
            continue
        _check_no_extra_keys(report, node, RUNTIME_NODE_KEYS, "RUNTIME_NODE_KEYS", f"nodes[{index}]", path)
        _check_forbidden_keys(report, node, FORBIDDEN_RUNTIME_NODE_KEYS, "RUNTIME_LEGACY_OR_UI_NODE_KEY", f"nodes[{index}]", path)
        params = node.get("params", {})
        if isinstance(params, dict):
            bad_params = sorted(set(params.keys()) & FORBIDDEN_PARAM_KEYS)
            if bad_params:
                report.error("RUNTIME_LEGACY_PARAM_KEY", f"nodes[{index}].params contains forbidden hidden protocol keys: {bad_params}", path)
    for section, allowed, code in [
        ("edges", RUNTIME_EDGE_KEYS, "RUNTIME_EDGE_KEYS"),
        ("resources", RUNTIME_RESOURCE_KEYS, "RUNTIME_RESOURCE_KEYS"),
        ("watchers", RUNTIME_WATCHER_KEYS, "RUNTIME_WATCHER_KEYS"),
    ]:
        values = data.get(section, [])
        if not isinstance(values, list):
            report.error(code, f"{section} must be a list", path)
            continue
        for index, item in enumerate(values):
            if not isinstance(item, dict):
                report.error(code, f"{section}[{index}] must be an object", path)
                continue
            _check_no_extra_keys(report, item, allowed, code, f"{section}[{index}]", path)
    return report


def run_architecture_guard(
    root: str | Path,
    blueprint_paths: Iterable[str | Path] | None = None,
    runtime_plan_paths: Iterable[str | Path] | None = None,
    include_examples: bool = True,
    include_user_examples: bool = False,
) -> GuardReport:
    root = Path(root)
    registry = default_registry()
    report = GuardReport()
    report.extend(guard_source_tree(root))
    try:
        execution_authority = build_execution_authority_inventory(root)
        for error in execution_authority.get("errors", []):
            report.error(
                "RUNNER_EXECUTION_AUTHORITY_CLOSURE",
                str(error),
                Path("automation_studio/execution_authority_manifest.json"),
            )
    except Exception as exc:
        report.error(
            "RUNNER_EXECUTION_AUTHORITY_GUARD_FAILED",
            f"{type(exc).__name__}: {exc}",
            Path("automation_studio/execution_authority_manifest.json"),
        )
    report.extend(guard_node_specs(registry))

    blueprints: list[Path] = [Path(p) for p in (blueprint_paths or [])]
    if include_examples:
        blueprints.extend(discover_blueprint_files(root, include_user_examples=include_user_examples))
    seen_blueprints: set[Path] = set()
    for path in blueprints:
        path = path if path.is_absolute() else root / path
        resolved = path.resolve()
        if resolved in seen_blueprints:
            continue
        seen_blueprints.add(resolved)
        report.extend(guard_project_and_compiled_plan(path, registry))

    for path in runtime_plan_paths or []:
        path = Path(path)
        path = path if path.is_absolute() else root / path
        report.extend(guard_runtime_plan_file(path))

    return report


def print_guard_report(report: GuardReport, *, show_ok: bool = True) -> None:
    for issue in report.issues:
        print(issue.format())
    if report.ok:
        if show_ok:
            print(f"[OK] architecture guard passed: {report.summary_line()}")
    else:
        print(f"[ERROR] architecture guard failed: {report.summary_line()}")
