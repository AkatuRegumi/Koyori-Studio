from __future__ import annotations

from dataclasses import asdict, dataclass
import re
from typing import Iterable

RUNTIME_PLAN_COMPILE_ERROR_SCHEMA = "runtime_plan_compile_error_v1"
GENERIC_EVENT_EDGE_RUNTIME_SEMANTICS_NOT_AVAILABLE = (
    "GENERIC_EVENT_EDGE_RUNTIME_SEMANTICS_NOT_AVAILABLE"
)
CANONICAL_SUBBLUEPRINT_INSTANCE_COMPILATION_NOT_AVAILABLE = (
    "CANONICAL_SUBBLUEPRINT_INSTANCE_COMPILATION_NOT_AVAILABLE"
)

_DIAGNOSTIC_HOST_PATH = re.compile(r"(?i)(?:\\|//|[a-z]:/|(?<![\w/])/(?!\s)|(?<!\w)\.{1,2}/|\bfile:)")


def bounded_failure_summary_text(value: object) -> str:
    """Keep diagnostic text without publishing a local path from the original exception."""
    if not isinstance(value, str):
        return ""
    if _DIAGNOSTIC_HOST_PATH.search(value):
        return "[path redacted]"
    return " ".join(value[:400].split())


@dataclass(frozen=True)
class RuntimePlanCompileDiagnostic:
    """Structured fail-closed compiler diagnostic with Blueprint provenance."""

    code: str
    message: str
    phase: str = "compile"
    severity: str = "error"
    edge_id: str = ""
    edge_kind: str = ""
    src_node: str = ""
    src_port: str = ""
    dst_node: str = ""
    dst_port: str = ""
    root_document_id: str = ""
    instance_path: str = ""
    definition_document_id: str = ""
    source_node_id: str = ""
    source_port_id: str = ""
    source_edge_id: str = ""
    execution_context: str = ""
    host_capability: str = ""

    def to_dict(self) -> dict[str, str]:
        data = asdict(self)
        for key in (
            "root_document_id",
            "instance_path",
            "definition_document_id",
            "source_node_id",
            "source_port_id",
            "source_edge_id",
            "execution_context",
            "host_capability",
        ):
            if not data.get(key):
                data.pop(key, None)
        return data

    def format(self) -> str:
        provenance: list[str] = []
        if self.edge_id:
            provenance.append(f"edge={self.edge_id}")
        if self.src_node or self.src_port:
            provenance.append(f"source={self.src_node}.{self.src_port}")
        if self.dst_node or self.dst_port:
            provenance.append(f"target={self.dst_node}.{self.dst_port}")
        if self.root_document_id:
            provenance.append(f"root_document={self.root_document_id}")
        if self.instance_path:
            provenance.append(f"instance_path={self.instance_path}")
        if self.definition_document_id:
            provenance.append(f"definition={self.definition_document_id}")
        if self.source_node_id or self.source_port_id:
            provenance.append(f"source_endpoint={self.source_node_id}.{self.source_port_id}")
        if self.source_edge_id:
            provenance.append(f"source_edge={self.source_edge_id}")
        if self.execution_context:
            provenance.append(f"execution_context={self.execution_context}")
        if self.host_capability:
            provenance.append(f"host_capability={self.host_capability}")
        suffix = f" ({', '.join(provenance)})" if provenance else ""
        return f"{self.code}: {self.message}{suffix}"


class RuntimePlanCompileError(ValueError):
    """ValueError-compatible aggregate for structured compiler diagnostics."""

    def __init__(self, diagnostics: Iterable[RuntimePlanCompileDiagnostic]) -> None:
        normalized = tuple(diagnostics)
        if not normalized:
            raise ValueError("RuntimePlanCompileError requires at least one diagnostic")
        self.diagnostics = normalized
        super().__init__("RuntimePlan compilation failed:\n" + "\n".join(item.format() for item in normalized))

    @property
    def code(self) -> str:
        return self.diagnostics[0].code

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": RUNTIME_PLAN_COMPILE_ERROR_SCHEMA,
            "ok": False,
            "diagnostics": [item.to_dict() for item in self.diagnostics],
        }
