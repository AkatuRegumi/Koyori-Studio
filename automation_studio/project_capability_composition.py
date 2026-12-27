from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from automation_studio.blueprint_v2.models import (
    PROJECT_CAPABILITY_EXPORT_CONTRACT,
    PROJECT_CAPABILITY_IMPORT_CONTRACT,
    PROJECT_CAPABILITY_CONTRACT_VERSION,
    PROJECT_CAPABILITY_STATIC_INLINE_LIFECYCLE,
    PROJECT_CAPABILITY_INVOCATION_LOCAL_STATE,
    PROJECT_CAPABILITY_TYPED_TERMINAL_RESULT,
    PROJECT_CAPABILITY_TERMINAL_ONCE_CLEANUP,
    BlueprintInterfaceDefinition,
    BlueprintInterfacePort,
    BlueprintV2Project,
    ProjectCapabilityExport,
    ProjectCapabilityImport,
)
from automation_studio.canonical_subblueprint_instance import (
    ResolvedCanonicalSubBlueprintInstance,
    validate_canonical_subblueprint_instances,
)
from automation_studio.capability_recovery import RECOVERY_CLOSURE
from automation_studio.nodes.registry import NodeRegistry

PROJECT_CAPABILITY_COMPOSITION_VALIDATION_SCHEMA = (
    "project_capability_composition_validation_v0_1"
)
PROJECT_CAPABILITY_COMPOSITION_CONTRACT = (
    "saved_blueprint_typed_project_capability_export_import_bound_to_exact_"
    "canonical_interface_and_subblueprint_instance_standard_compiler_v0_1"
)
PROJECT_CAPABILITY_DATA_CONTRACT_SCHEMA = "project_capability_data_contract_v0_1"
PROJECT_CAPABILITY_RUNTIME_DEFINITION_SCHEMA = "runtime_capability_definition_v0_1"
PROJECT_CAPABILITY_INVOCATION_INPUTS_SCHEMA = "blueprint_invocation_inputs_v0_1"

_STABLE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")
_CONTRACT_TOKEN_RE = re.compile(r"[^A-Za-z0-9._:-]+")
_SUPPORTED_EDGE_KINDS = frozenset({"exec", "data", "resource"})


@dataclass(frozen=True)
class DataContractDefinition:
    contract_id: str
    edge_kind: str
    port_type: str
    schema: str = PROJECT_CAPABILITY_DATA_CONTRACT_SCHEMA
    version: int = 1

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "version": self.version,
            "contract_id": self.contract_id,
            "edge_kind": self.edge_kind,
            "port_type": self.port_type,
        }


class DataContractRegistry:
    """Host-owned immutable type registry for project capability boundaries.

    V4.322 only publishes canonical contracts derived from an exact
    BlueprintInterfacePort edge kind and port type. It does not infer contracts
    from labels, geometry, module kind, or runtime values.
    """

    def __init__(self) -> None:
        self._definitions: dict[str, DataContractDefinition] = {}

    @staticmethod
    def canonical_contract_id(edge_kind: str, port_type: str) -> str:
        edge = _CONTRACT_TOKEN_RE.sub("_", str(edge_kind or "").strip()).strip("_")
        port = _CONTRACT_TOKEN_RE.sub("_", str(port_type or "").strip()).strip("_")
        if not edge or not port:
            return ""
        return f"as.contract.{edge}.{port}.v1"

    def contract_for(self, edge_kind: str, port_type: str) -> DataContractDefinition:
        edge = str(edge_kind or "").strip()
        port = str(port_type or "").strip()
        if edge not in _SUPPORTED_EDGE_KINDS:
            raise ValueError(f"unsupported project capability edge kind: {edge or '<empty>'}")
        if not port:
            raise ValueError("project capability port_type is empty")
        contract_id = self.canonical_contract_id(edge, port)
        existing = self._definitions.get(contract_id)
        if existing is None:
            existing = DataContractDefinition(
                contract_id=contract_id,
                edge_kind=edge,
                port_type=port,
            )
            self._definitions[contract_id] = existing
        return existing

    def for_port(self, port: BlueprintInterfacePort) -> DataContractDefinition:
        return self.contract_for(str(port.edge_kind), str(port.port_type))

    def resolve(self, contract_id: str) -> DataContractDefinition | None:
        return self._definitions.get(str(contract_id or ""))

    def snapshot(self) -> dict[str, dict[str, Any]]:
        return {
            key: self._definitions[key].to_dict()
            for key in sorted(self._definitions)
        }

    @classmethod
    def default(cls) -> "DataContractRegistry":
        return cls()


def canonical_port_contracts(
    interface: BlueprintInterfaceDefinition,
    *,
    registry: DataContractRegistry | None = None,
) -> dict[str, str]:
    registry = registry or DataContractRegistry.default()
    return {
        str(port.interface_port_id): registry.for_port(port).contract_id
        for port in interface.ports
        if str(port.interface_port_id)
    }


@dataclass(frozen=True)
class ProjectCapabilityCompositionIssue:
    code: str
    message: str
    capability_id: str = ""
    import_id: str = ""
    instance_id: str = ""
    interface_port_id: str = ""

    def format(self) -> str:
        context: list[str] = []
        if self.capability_id:
            context.append(f"capability={self.capability_id}")
        if self.import_id:
            context.append(f"import={self.import_id}")
        if self.instance_id:
            context.append(f"instance={self.instance_id}")
        if self.interface_port_id:
            context.append(f"port={self.interface_port_id}")
        suffix = f" ({', '.join(context)})" if context else ""
        return f"{self.code}{suffix}: {self.message}"


@dataclass(frozen=True)
class ResolvedProjectCapabilityImport:
    import_record: ProjectCapabilityImport
    export_record: ProjectCapabilityExport
    resolved_instance: ResolvedCanonicalSubBlueprintInstance

    @property
    def instance_path(self) -> str:
        return str(self.import_record.instance_id or "")


@dataclass
class ProjectCapabilityCompositionValidationReport:
    schema: str = PROJECT_CAPABILITY_COMPOSITION_VALIDATION_SCHEMA
    issues: list[ProjectCapabilityCompositionIssue] = field(default_factory=list)
    exports: dict[str, ProjectCapabilityExport] = field(default_factory=dict)
    resolved_imports: dict[str, ResolvedProjectCapabilityImport] = field(default_factory=dict)
    data_contracts: dict[str, dict[str, Any]] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.issues

    def error(
        self,
        code: str,
        message: str,
        *,
        capability_id: str = "",
        import_id: str = "",
        instance_id: str = "",
        interface_port_id: str = "",
    ) -> None:
        self.issues.append(
            ProjectCapabilityCompositionIssue(
                code=code,
                message=message,
                capability_id=capability_id,
                import_id=import_id,
                instance_id=instance_id,
                interface_port_id=interface_port_id,
            )
        )


def _validate_identifier(
    value: str,
    *,
    code: str,
    label: str,
    report: ProjectCapabilityCompositionValidationReport,
    capability_id: str = "",
    import_id: str = "",
    instance_id: str = "",
) -> bool:
    text = str(value or "").strip()
    if text and _STABLE_ID_RE.fullmatch(text):
        return True
    report.error(
        code,
        f"{label} must be a non-empty stable identifier",
        capability_id=capability_id,
        import_id=import_id,
        instance_id=instance_id,
    )
    return False


def _validate_export(
    export: ProjectCapabilityExport,
    interface: BlueprintInterfaceDefinition | None,
    registry: DataContractRegistry,
    report: ProjectCapabilityCompositionValidationReport,
) -> None:
    capability_id = str(export.capability_id or "").strip()
    if export.contract != PROJECT_CAPABILITY_EXPORT_CONTRACT or int(export.version) != PROJECT_CAPABILITY_CONTRACT_VERSION:
        report.error(
            "PROJECT_CAPABILITY_EXPORT_CONTRACT_UNSUPPORTED",
            "unsupported project capability export contract/version",
            capability_id=capability_id,
        )
    _validate_identifier(
        capability_id,
        code="PROJECT_CAPABILITY_EXPORT_ID_INVALID",
        label="capability_id",
        report=report,
        capability_id=capability_id,
    )
    if not str(export.capability_revision_or_hash or "").strip():
        report.error(
            "PROJECT_CAPABILITY_EXPORT_REVISION_EMPTY",
            "capability_revision_or_hash is required",
            capability_id=capability_id,
        )
    if export.lifecycle_model != PROJECT_CAPABILITY_STATIC_INLINE_LIFECYCLE:
        report.error(
            "PROJECT_CAPABILITY_LIFECYCLE_UNSUPPORTED",
            "V4.322 supports only compiler-owned static_inline_v0_1 lifecycle",
            capability_id=capability_id,
        )
    if interface is None:
        report.error(
            "PROJECT_CAPABILITY_EXPORT_INTERFACE_MISSING",
            "a capability export must bind the project's canonical blueprint_interface",
            capability_id=capability_id,
        )
        return
    if str(export.interface_id or "") != str(interface.interface_id or ""):
        report.error(
            "PROJECT_CAPABILITY_EXPORT_INTERFACE_ID_MISMATCH",
            "export.interface_id does not match blueprint_interface.interface_id",
            capability_id=capability_id,
        )
    if str(export.interface_revision_or_hash or "") != str(interface.revision_or_hash or ""):
        report.error(
            "PROJECT_CAPABILITY_EXPORT_INTERFACE_REVISION_MISMATCH",
            "export interface revision/hash does not match the canonical interface",
            capability_id=capability_id,
        )
    exec_inputs = [
        port for port in interface.ports
        if port.direction == "input" and port.edge_kind == "exec"
    ]
    exec_outputs = [
        port for port in interface.ports
        if port.direction == "output" and port.edge_kind == "exec"
    ]
    if len(exec_inputs) != 1:
        report.error(
            "PROJECT_CAPABILITY_EXPORT_EXEC_INPUT_COUNT_INVALID",
            "static_inline capability export requires exactly one exec input",
            capability_id=capability_id,
        )
    if not exec_outputs:
        report.error(
            "PROJECT_CAPABILITY_EXPORT_EXEC_OUTPUT_MISSING",
            "static_inline capability export requires at least one exec output",
            capability_id=capability_id,
        )
    canonical = canonical_port_contracts(interface, registry=registry)
    actual = {str(key): str(value) for key, value in dict(export.port_contracts or {}).items()}
    for port_id, contract_id in canonical.items():
        if actual.get(port_id) != contract_id:
            report.error(
                "PROJECT_CAPABILITY_EXPORT_PORT_CONTRACT_MISMATCH",
                f"expected exact contract {contract_id!r}, got {actual.get(port_id)!r}",
                capability_id=capability_id,
                interface_port_id=port_id,
            )
    for port_id in sorted(set(actual) - set(canonical)):
        report.error(
            "PROJECT_CAPABILITY_EXPORT_PORT_UNKNOWN",
            "port_contracts contains an interface port that does not exist",
            capability_id=capability_id,
            interface_port_id=port_id,
        )


def validate_project_capability_composition(
    project: BlueprintV2Project,
    registry: NodeRegistry,
    *,
    source_path: str | Path | None = None,
    data_contract_registry: DataContractRegistry | None = None,
) -> ProjectCapabilityCompositionValidationReport:
    report = ProjectCapabilityCompositionValidationReport()
    data_registry = data_contract_registry or DataContractRegistry.default()

    export_ids: set[str] = set()
    for export in project.project_capability_exports:
        capability_id = str(export.capability_id or "").strip()
        if capability_id in export_ids:
            report.error(
                "PROJECT_CAPABILITY_EXPORT_DUPLICATE",
                "duplicate capability export identity",
                capability_id=capability_id,
            )
            continue
        export_ids.add(capability_id)
        _validate_export(export, project.blueprint_interface, data_registry, report)
        if export.enabled and capability_id:
            report.exports[capability_id] = export

    if project.project_capability_imports and source_path is None:
        report.error(
            "PROJECT_CAPABILITY_IMPORT_SOURCE_PATH_REQUIRED",
            "saved source_path is required to resolve imported project capabilities",
        )
        report.data_contracts = data_registry.snapshot()
        return report

    instance_report = validate_canonical_subblueprint_instances(
        project,
        registry,
        source_path=source_path,
    )
    instance_by_id = project.subblueprint_instance_map()
    import_ids: set[str] = set()
    imported_instances: set[str] = set()
    for item in project.project_capability_imports:
        import_id = str(item.import_id or "").strip()
        capability_id = str(item.capability_id or "").strip()
        instance_id = str(item.instance_id or "").strip()
        if item.contract != PROJECT_CAPABILITY_IMPORT_CONTRACT or int(item.version) != PROJECT_CAPABILITY_CONTRACT_VERSION:
            report.error(
                "PROJECT_CAPABILITY_IMPORT_CONTRACT_UNSUPPORTED",
                "unsupported project capability import contract/version",
                capability_id=capability_id,
                import_id=import_id,
                instance_id=instance_id,
            )
        _validate_identifier(
            import_id,
            code="PROJECT_CAPABILITY_IMPORT_ID_INVALID",
            label="import_id",
            report=report,
            capability_id=capability_id,
            import_id=import_id,
            instance_id=instance_id,
        )
        _validate_identifier(
            capability_id,
            code="PROJECT_CAPABILITY_IMPORT_CAPABILITY_ID_INVALID",
            label="capability_id",
            report=report,
            capability_id=capability_id,
            import_id=import_id,
            instance_id=instance_id,
        )
        if import_id in import_ids:
            report.error(
                "PROJECT_CAPABILITY_IMPORT_DUPLICATE",
                "duplicate project capability import identity",
                capability_id=capability_id,
                import_id=import_id,
                instance_id=instance_id,
            )
            continue
        import_ids.add(import_id)
        if instance_id in imported_instances:
            report.error(
                "PROJECT_CAPABILITY_IMPORT_INSTANCE_DUPLICATE_AUTHORITY",
                "one SubBlueprintInstance may have only one capability import authority",
                capability_id=capability_id,
                import_id=import_id,
                instance_id=instance_id,
            )
            continue
        imported_instances.add(instance_id)
        if instance_id not in instance_by_id:
            report.error(
                "PROJECT_CAPABILITY_IMPORT_INSTANCE_NOT_FOUND",
                "instance_id does not name a canonical SubBlueprintInstance",
                capability_id=capability_id,
                import_id=import_id,
                instance_id=instance_id,
            )
            continue
        resolved = instance_report.resolved.get(instance_id)
        if resolved is None:
            # The canonical instance validator owns the detailed file/interface issue.
            continue
        if item.enabled and RECOVERY_CLOSURE in item.metadata:
            from automation_studio.learned_capability_dependency_closure import (
                LearnedCapabilityDependencyClosureError, verify_materialized_dependency_closure,
            )

            try:
                verify_materialized_dependency_closure(resolved.definition_path, item.metadata[RECOVERY_CLOSURE])
            except (OSError, LearnedCapabilityDependencyClosureError) as error:
                report.error(
                    "COMPOSED_RECOVERY_DEPENDENCY_CLOSURE_INVALID",
                    str(error), capability_id=capability_id, import_id=import_id, instance_id=instance_id,
                )
                continue
        child_exports = {
            str(export.capability_id or "").strip(): export
            for export in resolved.definition.project_capability_exports
            if export.enabled and str(export.capability_id or "").strip()
        }
        child_export = child_exports.get(capability_id)
        if child_export is None:
            report.error(
                "PROJECT_CAPABILITY_IMPORT_EXPORT_NOT_FOUND",
                "the resolved child definition does not export the requested capability_id",
                capability_id=capability_id,
                import_id=import_id,
                instance_id=instance_id,
            )
            continue
        child_interface = resolved.definition.blueprint_interface
        child_validation = ProjectCapabilityCompositionValidationReport()
        _validate_export(child_export, child_interface, data_registry, child_validation)
        for issue in child_validation.issues:
            report.error(
                issue.code,
                issue.message,
                capability_id=capability_id,
                import_id=import_id,
                instance_id=instance_id,
                interface_port_id=issue.interface_port_id,
            )
        if str(item.pinned_capability_revision_or_hash or "") != str(
            child_export.capability_revision_or_hash or ""
        ):
            report.error(
                "PROJECT_CAPABILITY_IMPORT_REVISION_MISMATCH",
                "pinned capability revision/hash does not match the child export",
                capability_id=capability_id,
                import_id=import_id,
                instance_id=instance_id,
            )
        expected = {
            str(key): str(value)
            for key, value in dict(item.expected_port_contracts or {}).items()
        }
        actual = {
            str(key): str(value)
            for key, value in dict(child_export.port_contracts or {}).items()
        }
        if expected != actual:
            differing = sorted(set(expected) | set(actual))
            for port_id in differing:
                if expected.get(port_id) == actual.get(port_id):
                    continue
                report.error(
                    "PROJECT_CAPABILITY_IMPORT_PORT_CONTRACT_MISMATCH",
                    f"expected {expected.get(port_id)!r}, child exports {actual.get(port_id)!r}",
                    capability_id=capability_id,
                    import_id=import_id,
                    instance_id=instance_id,
                    interface_port_id=port_id,
                )
        timeout_ms = int(item.invocation_timeout_ms or 0)
        if timeout_ms <= 0 or timeout_ms > 300000:
            report.error(
                "PROJECT_CAPABILITY_INVOCATION_TIMEOUT_INVALID",
                "invocation_timeout_ms must be within 1..300000",
                capability_id=capability_id,
                import_id=import_id,
                instance_id=instance_id,
            )
        if not bool(item.cancel_propagation):
            report.error(
                "PROJECT_CAPABILITY_CANCEL_PROPAGATION_REQUIRED",
                "P4B requires parent run cancellation to propagate into every active invocation",
                capability_id=capability_id,
                import_id=import_id,
                instance_id=instance_id,
            )
        if str(item.local_state_policy or "") != PROJECT_CAPABILITY_INVOCATION_LOCAL_STATE:
            report.error(
                "PROJECT_CAPABILITY_LOCAL_STATE_POLICY_UNSUPPORTED",
                f"supported policy is {PROJECT_CAPABILITY_INVOCATION_LOCAL_STATE}",
                capability_id=capability_id,
                import_id=import_id,
                instance_id=instance_id,
            )
        if str(item.result_policy or "") != PROJECT_CAPABILITY_TYPED_TERMINAL_RESULT:
            report.error(
                "PROJECT_CAPABILITY_RESULT_POLICY_UNSUPPORTED",
                f"supported policy is {PROJECT_CAPABILITY_TYPED_TERMINAL_RESULT}",
                capability_id=capability_id,
                import_id=import_id,
                instance_id=instance_id,
            )
        if str(item.cleanup_policy or "") != PROJECT_CAPABILITY_TERMINAL_ONCE_CLEANUP:
            report.error(
                "PROJECT_CAPABILITY_CLEANUP_POLICY_UNSUPPORTED",
                f"supported policy is {PROJECT_CAPABILITY_TERMINAL_ONCE_CLEANUP}",
                capability_id=capability_id,
                import_id=import_id,
                instance_id=instance_id,
            )
        if item.enabled and not child_validation.issues and not any(
            issue.import_id == import_id for issue in report.issues
        ):
            report.resolved_imports[import_id] = ResolvedProjectCapabilityImport(
                import_record=item,
                export_record=child_export,
                resolved_instance=resolved,
            )

    report.data_contracts = data_registry.snapshot()
    return report


__all__ = [
    "PROJECT_CAPABILITY_COMPOSITION_VALIDATION_SCHEMA",
    "PROJECT_CAPABILITY_COMPOSITION_CONTRACT",
    "PROJECT_CAPABILITY_DATA_CONTRACT_SCHEMA",
    "PROJECT_CAPABILITY_RUNTIME_DEFINITION_SCHEMA",
    "PROJECT_CAPABILITY_INVOCATION_INPUTS_SCHEMA",
    "DataContractDefinition",
    "DataContractRegistry",
    "canonical_port_contracts",
    "ProjectCapabilityCompositionIssue",
    "ResolvedProjectCapabilityImport",
    "ProjectCapabilityCompositionValidationReport",
    "validate_project_capability_composition",
]
