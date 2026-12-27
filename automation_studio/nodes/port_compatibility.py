from __future__ import annotations

from dataclasses import dataclass

from .specs import PortSpec

CONNECTABLE_AUTHORING_ROLES = frozenset({"connectable", "connectable_optional"})
TERMINAL_AUTHORING_ROLES = frozenset(
    {
        "terminal_observable",
        "diagnostic_only",
        "receipt_or_result_terminal",
        "internal_hidden",
    }
)


@dataclass(frozen=True)
class PortCompatibilityResult:
    ok: bool
    code: str = ""
    message: str = ""


def port_type_compatible(
    source_type: str,
    destination_type: str,
    *,
    source_policy: str = "strict",
) -> bool:
    """Directional Blueprint data compatibility.

    A destination typed as ``any`` explicitly accepts any source value.  A source
    typed as ``any`` does not prove that it satisfies a concrete destination.
    """

    source = str(source_type or "")
    destination = str(destination_type or "")
    return (
        source == destination
        or destination == "any"
        or (source == "any" and source_policy == "dynamic_source")
    )


def ports_type_compatible(source: PortSpec, destination: PortSpec) -> bool:
    return (
        source.direction == "output"
        and destination.direction == "input"
        and source.layer == destination.layer
        and port_type_compatible(
            source.port_type,
            destination.port_type,
            source_policy=str(getattr(source, "type_policy", "strict") or "strict"),
        )
    )


def port_allows_new_authoring_edge(port: PortSpec) -> bool:
    return str(getattr(port, "authoring_role", "connectable") or "connectable") in CONNECTABLE_AUTHORING_ROLES


def input_port_accepts_multiple_edges(port: PortSpec) -> bool:
    """Return whether one input endpoint may have multiple incoming edges.

    ``PortSpec.multiple`` governs value/resource fan-in.  Exec edges do not bind
    a value; they describe independent control predecessors and therefore may
    legitimately converge on the same exec input (for example a parent entry
    edge plus a bounded-loop re-entry edge).
    """

    return bool(getattr(port, "multiple", False)) or (
        str(getattr(port, "direction", "")) == "input"
        and str(getattr(port, "layer", "")) == "exec"
    )


def validate_new_authoring_connection(
    source: PortSpec,
    destination: PortSpec,
) -> PortCompatibilityResult:
    if source.direction != "output" or destination.direction != "input":
        return PortCompatibilityResult(False, "PORT_DIRECTION_MISMATCH", "连接必须从输出端口指向输入端口。")
    if not port_allows_new_authoring_edge(source):
        return PortCompatibilityResult(
            False,
            "SOURCE_PORT_NOT_AUTHORING_CONNECTABLE",
            f"来源端口为 {source.authoring_role}，只读或已弃用，不能新建结构连线。",
        )
    if not port_allows_new_authoring_edge(destination):
        return PortCompatibilityResult(
            False,
            "DESTINATION_PORT_NOT_AUTHORING_CONNECTABLE",
            f"目标端口为 {destination.authoring_role}，不能接收新结构连线。",
        )
    if source.layer != destination.layer:
        return PortCompatibilityResult(
            False,
            "PORT_LAYER_MISMATCH",
            f"端口层级不匹配：{source.layer} -> {destination.layer}。",
        )
    if not ports_type_compatible(source, destination):
        return PortCompatibilityResult(
            False,
            "PORT_TYPE_MISMATCH",
            f"端口类型不匹配：{source.port_type} -> {destination.port_type}。",
        )
    return PortCompatibilityResult(True)


def existing_edge_role_diagnostic(port: PortSpec) -> tuple[str, str] | None:
    role = str(getattr(port, "authoring_role", "connectable") or "connectable")
    if role in TERMINAL_AUTHORING_ROLES:
        return (
            "PORT_ROLE_EDGE_FORBIDDEN",
            f"端口角色 {role} 不允许作为 Blueprint 结构连线端点。",
        )
    if role == "deprecated":
        return (
            "PORT_ROLE_DEPRECATED_EDGE",
            "连线使用已弃用端口；旧文件可读取，但新作者界面不会再创建此连线。",
        )
    return None
