from __future__ import annotations

"""EBA6 opaque parent-topology edits across existing hierarchy endpoints only.

This slice exposes an already-saved parent graph to the Brain as request-local
opaque endpoints. Ordinary parent nodes and already-existing SubBlueprint
instances are both endpoints, but their real node/instance ids, child paths,
definition refs, interface pins and internal edge ids never enter the Brain
payload.

EBA6 is intentionally topology-only and exec-only. The Brain may remove an
existing parent exec connection or add one explicitly compatible parent exec
connection among already-existing endpoints. It may not create/delete nodes,
create/delete child instances, mutate child definitions, edit params/resources,
change the parent entry, repin an interface or ask a backend planner to infer
missing graph changes.
"""

from copy import deepcopy
from dataclasses import dataclass, field
from hashlib import sha256
import json
from pathlib import Path
from queue import Empty, Queue
from threading import Thread
from time import monotonic
from typing import Any, Iterable, Mapping

from automation_studio.blueprint_v2 import BlueprintV2Edge, BlueprintV2Project, load_blueprint_v2, save_blueprint_v2
from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_DRY_RUN,
    CanonicalApplicationRunRequest,
    CanonicalApplicationRunService,
)
from automation_studio.canonical_authoring_contract import (
    BlueprintAuthoringCompileError,
    compile_blueprint_authoring_preview,
    validate_blueprint_authoring_document,
)
from automation_studio.canonical_subblueprint_instance import validate_canonical_subblueprint_instances
from automation_studio.natural_language_goal_adapter import (
    ConstrainedGoalModelProvider,
    ConstrainedGoalModelProviderResult,
)
from automation_studio.nodes import NodeRegistry
from automation_studio.nodes.port_compatibility import input_port_accepts_multiple_edges
from automation_studio.project_editing_identity import require_project_uid
from automation_studio.saved_blueprint_executable_identity import (
    capture_saved_blueprint_executable_identity,
    verify_current_saved_blueprint_executable_identity,
)


HIERARCHICAL_PARENT_TOPOLOGY_PROJECTION_SCHEMA = "hierarchical_parent_topology_projection_v0_1"
HIERARCHICAL_PARENT_TOPOLOGY_PATCH_SCHEMA = "hierarchical_parent_topology_patch_v0_1"
HIERARCHICAL_PARENT_TOPOLOGY_RESULT_SCHEMA = "hierarchical_parent_topology_result_v0_1"
HIERARCHICAL_PARENT_TOPOLOGY_REUSE_SCHEMA = "hierarchical_parent_topology_reuse_v0_1"
HIERARCHICAL_PARENT_TOPOLOGY_CONTRACT = (
    "existing_parent_saved_blueprint_request_local_opaque_existing_node_and_instance_endpoints_"
    "exec_only_explicit_remove_add_connection_delta_product_owned_real_identity_resolution_and_"
    "edge_allocation_normal_serializer_canonical_instance_validation_standard_hierarchical_compile_"
    "canonical_application_unique_runner_no_node_instance_child_mutation_no_backend_topology_planner_v0_1"
)


class HierarchicalParentTopologyEditError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        self.code = str(code or "EBA6_PARENT_TOPOLOGY_ERROR")
        self.detail = str(detail or "")
        super().__init__(f"{self.code}: {self.detail}" if self.detail else self.code)


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def _document_revision(identity: Mapping[str, Any]) -> str:
    digest = str(identity.get("blueprint_sha256", "") or "").strip().lower()
    if not digest:
        raise HierarchicalParentTopologyEditError("EBA6_PARENT_BLUEPRINT_SHA_MISSING")
    return "saved_parent_" + digest


def _safe_label(value: Any, fallback: str) -> str:
    text = str(value or "").strip()
    if not text or any(ord(ch) < 32 for ch in text):
        return fallback
    return text[:80]


def _invoke_provider_bounded(
    provider: ConstrainedGoalModelProvider,
    request_payload: dict[str, Any],
    timeout_ms: int,
) -> tuple[ConstrainedGoalModelProviderResult | None, int, bool, Exception | None]:
    bounded = getattr(provider, "invoke_bounded", None)
    if callable(bounded):
        try:
            value = bounded(deepcopy(request_payload), int(timeout_ms))
        except Exception as exc:
            return None, 0, False, exc
        if not isinstance(value, tuple) or len(value) != 4:
            return None, 0, False, TypeError(
                "bounded provider host must return a 4-tuple invocation outcome"
            )
        result, elapsed_ms, timed_out, exception = value
        return result, int(elapsed_ms or 0), bool(timed_out), exception

    queue: Queue[tuple[str, Any]] = Queue(maxsize=1)

    def worker() -> None:
        try:
            queue.put(("result", provider(deepcopy(request_payload))))
        except Exception as exc:  # pragma: no cover
            queue.put(("error", exc))

    started = monotonic()
    thread = Thread(target=worker, name="eba6-parent-topology-provider", daemon=True)
    thread.start()
    thread.join(max(0.001, int(timeout_ms) / 1000.0))
    elapsed_ms = max(0, int((monotonic() - started) * 1000))
    if thread.is_alive():
        return None, elapsed_ms, True, None
    try:
        kind, payload = queue.get_nowait()
    except Empty:
        return None, elapsed_ms, False, RuntimeError("provider returned no result")
    if kind == "error":
        return None, elapsed_ms, False, payload
    return payload, elapsed_ms, False, None


@dataclass(frozen=True, slots=True)
class ParentExecPortProjection:
    port_id: str
    display_name: str
    accepts_multiple: bool

    def safe_dict(self) -> dict[str, Any]:
        return {
            "port_id": self.port_id,
            "display_name": self.display_name,
            "accepts_multiple": bool(self.accepts_multiple),
        }


@dataclass(frozen=True, slots=True)
class ParentEndpointProjection:
    ref_id: str
    endpoint_kind: str
    safe_label: str
    authoring_id: str
    exec_inputs: tuple[ParentExecPortProjection, ...]
    exec_outputs: tuple[ParentExecPortProjection, ...]

    def safe_dict(self) -> dict[str, Any]:
        payload = {
            "ref_id": self.ref_id,
            "endpoint_kind": self.endpoint_kind,
            "safe_label": self.safe_label,
            "exec_inputs": [item.safe_dict() for item in self.exec_inputs],
            "exec_outputs": [item.safe_dict() for item in self.exec_outputs],
        }
        if self.endpoint_kind == "ordinary_node":
            payload["authoring_id"] = self.authoring_id
        return payload


@dataclass(frozen=True, slots=True)
class ParentConnectionSelector:
    src_ref: str
    src_port: str
    dst_ref: str
    dst_port: str
    kind: str = "exec"

    def key(self) -> tuple[str, str, str, str, str]:
        return (self.kind, self.src_ref, self.src_port, self.dst_ref, self.dst_port)

    def safe_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "src_ref": self.src_ref,
            "src_port": self.src_port,
            "dst_ref": self.dst_ref,
            "dst_port": self.dst_port,
        }


@dataclass(frozen=True, slots=True)
class HierarchicalParentTopologySnapshot:
    parent_path: str
    parent_identity: Mapping[str, Any]
    parent_project_uid: str
    parent_project: BlueprintV2Project = field(repr=False, compare=False)
    child_identities: tuple[tuple[str, Mapping[str, Any]], ...] = field(repr=False, compare=False)
    endpoint_ref_to_real_id: Mapping[str, str] = field(repr=False, compare=False)
    real_id_to_endpoint_ref: Mapping[str, str] = field(repr=False, compare=False)
    endpoint_kinds: Mapping[str, str] = field(repr=False, compare=False)
    endpoints: tuple[ParentEndpointProjection, ...]
    connections: tuple[ParentConnectionSelector, ...]
    addable_connections: tuple[ParentConnectionSelector, ...]
    entry_ref: str
    projection_revision: str
    document_revision: str
    max_edits: int
    schema: str = HIERARCHICAL_PARENT_TOPOLOGY_PROJECTION_SCHEMA
    contract: str = HIERARCHICAL_PARENT_TOPOLOGY_CONTRACT

    def brain_projection(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "projection_revision": self.projection_revision,
            "document_revision": self.document_revision,
            "entry_ref": self.entry_ref,
            "endpoints": [item.safe_dict() for item in self.endpoints],
            "connections": [item.safe_dict() for item in self.connections],
            "limits": {
                "max_edits": int(self.max_edits),
                "topology_kind": "exec_only",
                "existing_endpoints_only": True,
            },
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "parent_identity": deepcopy(dict(self.parent_identity)),
            "parent_project_uid": self.parent_project_uid,
            "projection_revision": self.projection_revision,
            "document_revision": self.document_revision,
            "entry_ref": self.entry_ref,
            "endpoints": [item.safe_dict() for item in self.endpoints],
            "connections": [item.safe_dict() for item in self.connections],
            "addable_connections": [item.safe_dict() for item in self.addable_connections],
            "max_edits": int(self.max_edits),
            "parent_path_exposed_to_brain": False,
            "child_path_exposed_to_brain": False,
            "real_node_id_exposed_to_brain": False,
            "real_instance_id_exposed_to_brain": False,
            "internal_edge_id_exposed_to_brain": False,
            "definition_ref_exposed_to_brain": False,
            "interface_pin_exposed_to_brain": False,
        }


@dataclass(frozen=True, slots=True)
class HierarchicalParentTopologyResult:
    ok: bool
    patch: Mapping[str, Any]
    provider_calls: int
    elapsed_ms: int
    applied_edit_count: int
    terminal_reason: str
    schema: str = HIERARCHICAL_PARENT_TOPOLOGY_RESULT_SCHEMA
    contract: str = HIERARCHICAL_PARENT_TOPOLOGY_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "ok": bool(self.ok),
            "patch": deepcopy(dict(self.patch)),
            "provider_calls": int(self.provider_calls),
            "elapsed_ms": int(self.elapsed_ms),
            "applied_edit_count": int(self.applied_edit_count),
            "terminal_reason": self.terminal_reason,
            "brain_execution_authority": False,
            "brain_input_authority": False,
            "brain_shell_authority": False,
            "backend_topology_planner": False,
        }


@dataclass(frozen=True, slots=True)
class HierarchicalParentTopologyArtifact:
    snapshot: HierarchicalParentTopologySnapshot
    identity_after_edit: Mapping[str, Any]
    result: HierarchicalParentTopologyResult
    children_unchanged: bool
    endpoints_unchanged: bool
    non_topology_parent_payload_unchanged: bool
    standard_validation_ok: bool
    canonical_instance_validation_ok: bool
    standard_hierarchical_compile_preview_ok: bool

    @property
    def ok(self) -> bool:
        return bool(
            self.result.ok
            and self.children_unchanged
            and self.endpoints_unchanged
            and self.non_topology_parent_payload_unchanged
            and self.standard_validation_ok
            and self.canonical_instance_validation_ok
            and self.standard_hierarchical_compile_preview_ok
            and dict(self.snapshot.parent_identity) != dict(self.identity_after_edit)
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": HIERARCHICAL_PARENT_TOPOLOGY_RESULT_SCHEMA,
            "contract": HIERARCHICAL_PARENT_TOPOLOGY_CONTRACT,
            "ok": self.ok,
            "parent_identity_before": deepcopy(dict(self.snapshot.parent_identity)),
            "parent_identity_after": deepcopy(dict(self.identity_after_edit)),
            "parent_project_uid": self.snapshot.parent_project_uid,
            "result": self.result.to_dict(),
            "children_unchanged": bool(self.children_unchanged),
            "endpoints_unchanged": bool(self.endpoints_unchanged),
            "non_topology_parent_payload_unchanged": bool(
                self.non_topology_parent_payload_unchanged
            ),
            "standard_validation_ok": bool(self.standard_validation_ok),
            "canonical_instance_validation_ok": bool(self.canonical_instance_validation_ok),
            "standard_hierarchical_compile_preview_ok": bool(
                self.standard_hierarchical_compile_preview_ok
            ),
        }


@dataclass(frozen=True, slots=True)
class HierarchicalParentTopologyReuse:
    artifact: HierarchicalParentTopologyArtifact
    run_id: str
    receipt: Mapping[str, Any]
    result_summary: Mapping[str, Any]
    parent_identity_before_run: Mapping[str, Any]
    parent_identity_after_run: Mapping[str, Any]
    child_identities_before_run: tuple[tuple[str, Mapping[str, Any]], ...]
    child_identities_after_run: tuple[tuple[str, Mapping[str, Any]], ...]
    canonical_product_service: bool
    standard_compiler: bool
    unique_runner: bool
    second_runner: bool
    direct_runner_fallback: bool
    runner_started: bool
    schema: str = HIERARCHICAL_PARENT_TOPOLOGY_REUSE_SCHEMA
    contract: str = HIERARCHICAL_PARENT_TOPOLOGY_CONTRACT

    @property
    def ok(self) -> bool:
        return bool(
            self.artifact.ok
            and bool(self.receipt.get("ok", False))
            and bool(self.result_summary.get("ok", False))
            and self.canonical_product_service
            and self.standard_compiler
            and self.unique_runner
            and not self.second_runner
            and not self.direct_runner_fallback
            and self.runner_started
            and dict(self.parent_identity_before_run) == dict(self.parent_identity_after_run)
            and self.child_identities_before_run == self.child_identities_after_run
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "ok": self.ok,
            "run_id": self.run_id,
            "receipt": deepcopy(dict(self.receipt)),
            "result_summary": deepcopy(dict(self.result_summary)),
            "parent_identity_before_run": deepcopy(dict(self.parent_identity_before_run)),
            "parent_identity_after_run": deepcopy(dict(self.parent_identity_after_run)),
            "child_identities_before_run": [
                {"slot": slot, "identity": deepcopy(dict(identity))}
                for slot, identity in self.child_identities_before_run
            ],
            "child_identities_after_run": [
                {"slot": slot, "identity": deepcopy(dict(identity))}
                for slot, identity in self.child_identities_after_run
            ],
            "canonical_product_service": bool(self.canonical_product_service),
            "standard_compiler": bool(self.standard_compiler),
            "unique_runner": bool(self.unique_runner),
            "second_runner": bool(self.second_runner),
            "direct_runner_fallback": bool(self.direct_runner_fallback),
            "runner_started": bool(self.runner_started),
            "brain_provider_invoked_for_reuse": False,
        }


def _port_projection_from_node(spec: Any) -> tuple[tuple[ParentExecPortProjection, ...], tuple[ParentExecPortProjection, ...]]:
    inputs = tuple(
        ParentExecPortProjection(
            port_id=str(port.name),
            display_name=_safe_label(port.label, str(port.name)),
            accepts_multiple=input_port_accepts_multiple_edges(port),
        )
        for port in spec.inputs
        if str(port.layer) == "exec"
        and str(port.direction) == "input"
        and bool(port.authoring_visible)
        and bool(port.authoring_connectable)
    )
    outputs = tuple(
        ParentExecPortProjection(
            port_id=str(port.name),
            display_name=_safe_label(port.label, str(port.name)),
            accepts_multiple=True,
        )
        for port in spec.outputs
        if str(port.layer) == "exec"
        and str(port.direction) == "output"
        and bool(port.authoring_visible)
        and bool(port.authoring_connectable)
    )
    return inputs, outputs


def _capture_child_identities(instance_report: Any) -> tuple[tuple[str, Mapping[str, Any]], ...]:
    by_path: dict[str, Mapping[str, Any]] = {}
    for resolved in instance_report.resolved.values():
        path = str(resolved.definition_path.resolve(strict=True))
        if path not in by_path:
            by_path[path] = capture_saved_blueprint_executable_identity(path)
    return tuple(
        (f"child_{index}", deepcopy(identity))
        for index, (_path, identity) in enumerate(sorted(by_path.items()), start=1)
    )


def _verify_child_identities(
    instance_report: Any,
    expected: tuple[tuple[str, Mapping[str, Any]], ...],
) -> tuple[tuple[str, Mapping[str, Any]], ...]:
    paths = sorted({str(item.definition_path.resolve(strict=True)) for item in instance_report.resolved.values()})
    if len(paths) != len(expected):
        raise HierarchicalParentTopologyEditError("EBA6_CHILD_DEFINITION_SET_CHANGED")
    verified: list[tuple[str, Mapping[str, Any]]] = []
    for (slot, identity), path in zip(expected, paths):
        verified.append((slot, verify_current_saved_blueprint_executable_identity(path, identity)))
    return tuple(verified)


def _normalized_parent_without_edges(
    project: BlueprintV2Project,
    baseline_edges: Iterable[Mapping[str, Any]],
) -> dict[str, Any]:
    payload = deepcopy(project.to_dict())
    payload["edges"] = [deepcopy(dict(item)) for item in baseline_edges]
    return payload


def load_hierarchical_parent_topology_snapshot(
    parent_path_value: str | Path,
    registry: NodeRegistry,
    *,
    allowed_authoring_ids: tuple[str, ...],
    max_endpoints: int = 16,
    max_connections: int = 32,
    max_edits: int = 6,
) -> HierarchicalParentTopologySnapshot:
    parent_path = Path(parent_path_value).expanduser().resolve(strict=True)
    max_endpoints = int(max_endpoints)
    max_connections = int(max_connections)
    max_edits = int(max_edits)
    if not (1 <= max_endpoints <= 32):
        raise HierarchicalParentTopologyEditError("EBA6_MAX_ENDPOINTS_INVALID", str(max_endpoints))
    if not (0 <= max_connections <= 64):
        raise HierarchicalParentTopologyEditError("EBA6_MAX_CONNECTIONS_INVALID", str(max_connections))
    if not (1 <= max_edits <= 12):
        raise HierarchicalParentTopologyEditError("EBA6_MAX_EDITS_INVALID", str(max_edits))

    parent_identity = capture_saved_blueprint_executable_identity(parent_path)
    parent = load_blueprint_v2(parent_path)
    uid = require_project_uid(parent)
    if parent.watchers:
        raise HierarchicalParentTopologyEditError("EBA6_WATCHERS_UNSUPPORTED")
    if parent.project_modules:
        raise HierarchicalParentTopologyEditError("EBA6_PROJECT_MODULES_UNSUPPORTED")
    if any(not bool(node.enabled) for node in parent.nodes):
        raise HierarchicalParentTopologyEditError("EBA6_DISABLED_NODE_UNSUPPORTED")
    if any(not bool(edge.enabled) for edge in parent.edges):
        raise HierarchicalParentTopologyEditError("EBA6_DISABLED_EDGE_UNSUPPORTED")
    if any(not bool(instance.enabled) for instance in parent.subblueprint_instances):
        raise HierarchicalParentTopologyEditError("EBA6_DISABLED_INSTANCE_UNSUPPORTED")
    if any(str(edge.kind or "") != "exec" for edge in parent.edges):
        raise HierarchicalParentTopologyEditError("EBA6_NON_EXEC_PARENT_EDGE_UNSUPPORTED")

    allowed = set(allowed_authoring_ids)
    outside = sorted({node.spec for node in parent.nodes if node.spec not in allowed})
    if outside:
        raise HierarchicalParentTopologyEditError(
            "EBA6_PARENT_NODE_OUTSIDE_ALLOWED_SCOPE",
            ",".join(outside),
        )

    instance_report = validate_canonical_subblueprint_instances(
        parent,
        registry,
        source_path=parent_path,
    )
    if not instance_report.ok:
        raise HierarchicalParentTopologyEditError(
            "EBA6_PARENT_INSTANCE_VALIDATION_FAILED",
            "; ".join(item.format() for item in instance_report.issues[:30]),
        )
    validation = validate_blueprint_authoring_document(parent, registry, source_path=parent_path)
    if not validation.ok:
        raise HierarchicalParentTopologyEditError(
            "EBA6_PARENT_STANDARD_VALIDATION_FAILED",
            "; ".join(validation.errors[:30]),
        )
    try:
        compile_blueprint_authoring_preview(parent, registry, source_path=parent_path)
    except BlueprintAuthoringCompileError as exc:
        raise HierarchicalParentTopologyEditError(
            "EBA6_PARENT_STANDARD_HIERARCHICAL_COMPILE_FAILED",
            str(exc),
        ) from exc

    endpoint_ref_to_real: dict[str, str] = {}
    real_to_ref: dict[str, str] = {}
    endpoint_kinds: dict[str, str] = {}
    endpoints: list[ParentEndpointProjection] = []

    node_index = 0
    for node in parent.nodes:
        node_index += 1
        ref_id = f"existing_node_{node_index}"
        spec = registry.get(node.spec)
        inputs, outputs = _port_projection_from_node(spec)
        endpoint_ref_to_real[ref_id] = node.id
        real_to_ref[node.id] = ref_id
        endpoint_kinds[ref_id] = "ordinary_node"
        endpoints.append(
            ParentEndpointProjection(
                ref_id=ref_id,
                endpoint_kind="ordinary_node",
                safe_label=_safe_label(node.title, spec.label),
                authoring_id=node.spec,
                exec_inputs=inputs,
                exec_outputs=outputs,
            )
        )

    instance_index = 0
    for instance in parent.subblueprint_instances:
        instance_index += 1
        ref_id = f"existing_instance_{instance_index}"
        resolved = instance_report.resolved.get(instance.instance_id)
        if resolved is None:
            raise HierarchicalParentTopologyEditError(
                "EBA6_INSTANCE_RESOLUTION_MISSING",
                instance.instance_id,
            )
        inputs = tuple(
            ParentExecPortProjection(
                port_id=str(port.interface_port_id),
                display_name=_safe_label(port.display_name, str(port.interface_port_id)),
                accepts_multiple=bool(port.multiple),
            )
            for port in resolved.interface.ports
            if str(port.direction) == "input" and str(port.edge_kind) == "exec"
        )
        outputs = tuple(
            ParentExecPortProjection(
                port_id=str(port.interface_port_id),
                display_name=_safe_label(port.display_name, str(port.interface_port_id)),
                accepts_multiple=True,
            )
            for port in resolved.interface.ports
            if str(port.direction) == "output" and str(port.edge_kind) == "exec"
        )
        role_label = instance.semantic_role_metadata.get("display_name", "")
        endpoint_ref_to_real[ref_id] = instance.instance_id
        real_to_ref[instance.instance_id] = ref_id
        endpoint_kinds[ref_id] = "subblueprint_instance"
        endpoints.append(
            ParentEndpointProjection(
                ref_id=ref_id,
                endpoint_kind="subblueprint_instance",
                safe_label=_safe_label(role_label, f"Child Instance {instance_index}"),
                authoring_id="",
                exec_inputs=inputs,
                exec_outputs=outputs,
            )
        )

    if len(endpoints) > max_endpoints:
        raise HierarchicalParentTopologyEditError(
            "EBA6_ENDPOINT_BUDGET_EXCEEDED",
            f"{len(endpoints)}>{max_endpoints}",
        )
    if len(parent.edges) > max_connections:
        raise HierarchicalParentTopologyEditError(
            "EBA6_CONNECTION_BUDGET_EXCEEDED",
            f"{len(parent.edges)}>{max_connections}",
        )
    if parent.entry_node not in real_to_ref:
        raise HierarchicalParentTopologyEditError("EBA6_PARENT_ENTRY_NOT_PROJECTABLE")

    connections: list[ParentConnectionSelector] = []
    for edge in parent.edges:
        src_ref = real_to_ref.get(edge.src_node, "")
        dst_ref = real_to_ref.get(edge.dst_node, "")
        if not src_ref or not dst_ref:
            raise HierarchicalParentTopologyEditError("EBA6_EDGE_ENDPOINT_NOT_PROJECTABLE", edge.id)
        connections.append(
            ParentConnectionSelector(
                src_ref=src_ref,
                src_port=str(edge.src_port),
                dst_ref=dst_ref,
                dst_port=str(edge.dst_port),
            )
        )

    endpoint_by_ref = {item.ref_id: item for item in endpoints}
    existing_keys = {item.key() for item in connections}
    addable: list[ParentConnectionSelector] = []
    for src in endpoints:
        for src_port in src.exec_outputs:
            for dst in endpoints:
                if src.ref_id == dst.ref_id:
                    continue
                for dst_port in dst.exec_inputs:
                    selector = ParentConnectionSelector(
                        src_ref=src.ref_id,
                        src_port=src_port.port_id,
                        dst_ref=dst.ref_id,
                        dst_port=dst_port.port_id,
                    )
                    if selector.key() not in existing_keys:
                        addable.append(selector)

    document_revision = _document_revision(parent_identity)
    safe_hash_payload = {
        "schema": HIERARCHICAL_PARENT_TOPOLOGY_PROJECTION_SCHEMA,
        "document_revision": document_revision,
        "entry_ref": real_to_ref[parent.entry_node],
        "endpoints": [item.safe_dict() for item in endpoints],
        "connections": [item.safe_dict() for item in connections],
        "limits": {
            "max_edits": max_edits,
            "max_endpoints": max_endpoints,
            "max_connections": max_connections,
        },
    }
    projection_revision = "sha256:" + sha256(
        _canonical_json(safe_hash_payload).encode("utf-8")
    ).hexdigest()

    return HierarchicalParentTopologySnapshot(
        parent_path=str(parent_path),
        parent_identity=parent_identity,
        parent_project_uid=uid,
        parent_project=deepcopy(parent),
        child_identities=_capture_child_identities(instance_report),
        endpoint_ref_to_real_id=endpoint_ref_to_real,
        real_id_to_endpoint_ref=real_to_ref,
        endpoint_kinds=endpoint_kinds,
        endpoints=tuple(endpoints),
        connections=tuple(connections),
        addable_connections=tuple(addable),
        entry_ref=real_to_ref[parent.entry_node],
        projection_revision=projection_revision,
        document_revision=document_revision,
        max_edits=max_edits,
    )


def _response_schema(snapshot: HierarchicalParentTopologySnapshot) -> dict[str, Any]:
    return {
        "schema_id": HIERARCHICAL_PARENT_TOPOLOGY_PATCH_SCHEMA,
        "projection_revision_exact": snapshot.projection_revision,
        "edit_count": {"min": 1, "max": int(snapshot.max_edits)},
        "edit_op_enum": ["REMOVE_PARENT_CONNECTION", "ADD_PARENT_CONNECTION"],
        "removable_connections": [item.safe_dict() for item in snapshot.connections],
        "addable_connections": [item.safe_dict() for item in snapshot.addable_connections],
    }


def _selector_from_edit(edit: Mapping[str, Any]) -> ParentConnectionSelector:
    return ParentConnectionSelector(
        kind=str(edit.get("kind") or ""),
        src_ref=str(edit.get("src_ref") or ""),
        src_port=str(edit.get("src_port") or ""),
        dst_ref=str(edit.get("dst_ref") or ""),
        dst_port=str(edit.get("dst_port") or ""),
    )


def _validate_patch(
    raw: Any,
    snapshot: HierarchicalParentTopologySnapshot,
) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise HierarchicalParentTopologyEditError("EBA6_PATCH_NOT_OBJECT")
    if set(raw) != {"schema", "projection_revision", "edits"}:
        raise HierarchicalParentTopologyEditError("EBA6_PATCH_FIELDS_INVALID")
    if str(raw.get("schema") or "") != HIERARCHICAL_PARENT_TOPOLOGY_PATCH_SCHEMA:
        raise HierarchicalParentTopologyEditError("EBA6_PATCH_SCHEMA_INVALID")
    if str(raw.get("projection_revision") or "") != snapshot.projection_revision:
        raise HierarchicalParentTopologyEditError("EBA6_PATCH_PROJECTION_REVISION_MISMATCH")
    edits = raw.get("edits")
    if not isinstance(edits, list) or not (1 <= len(edits) <= snapshot.max_edits):
        raise HierarchicalParentTopologyEditError("EBA6_PATCH_EDIT_COUNT_INVALID")

    current = {item.key() for item in snapshot.connections}
    removable_initial = set(current)
    addable = {item.key() for item in snapshot.addable_connections}
    endpoint_by_ref = {item.ref_id: item for item in snapshot.endpoints}

    for item in edits:
        if not isinstance(item, dict):
            raise HierarchicalParentTopologyEditError("EBA6_PATCH_EDIT_NOT_OBJECT")
        if set(item) != {"op", "kind", "src_ref", "src_port", "dst_ref", "dst_port"}:
            raise HierarchicalParentTopologyEditError("EBA6_PATCH_EDIT_FIELDS_INVALID")
        op = str(item.get("op") or "")
        selector = _selector_from_edit(item)
        if selector.kind != "exec":
            raise HierarchicalParentTopologyEditError("EBA6_PATCH_NON_EXEC_EDIT_INVALID")
        if selector.src_ref not in endpoint_by_ref or selector.dst_ref not in endpoint_by_ref:
            raise HierarchicalParentTopologyEditError("EBA6_PATCH_ENDPOINT_REF_INVALID")
        if op == "REMOVE_PARENT_CONNECTION":
            if selector.key() not in removable_initial or selector.key() not in current:
                raise HierarchicalParentTopologyEditError("EBA6_REMOVE_CONNECTION_NOT_CURRENT")
            current.remove(selector.key())
        elif op == "ADD_PARENT_CONNECTION":
            if selector.key() not in addable:
                raise HierarchicalParentTopologyEditError("EBA6_ADD_CONNECTION_NOT_PUBLISHED")
            if selector.key() in current:
                raise HierarchicalParentTopologyEditError("EBA6_ADD_CONNECTION_ALREADY_PRESENT")
            current.add(selector.key())
        else:
            raise HierarchicalParentTopologyEditError("EBA6_PATCH_OPERATION_INVALID", op)

    # Final-state cardinality check. No planner removes conflicting edges.
    for endpoint in snapshot.endpoints:
        for port in endpoint.exec_inputs:
            if port.accepts_multiple:
                continue
            incoming = [
                key
                for key in current
                if key[3] == endpoint.ref_id and key[4] == port.port_id
            ]
            if len(incoming) > 1:
                raise HierarchicalParentTopologyEditError(
                    "EBA6_FINAL_INPUT_CARDINALITY_CONFLICT",
                    f"{endpoint.ref_id}.{port.port_id}:{len(incoming)}",
                )
    if current == {item.key() for item in snapshot.connections}:
        raise HierarchicalParentTopologyEditError("EBA6_PATCH_NO_PROGRESS")
    return deepcopy(raw)


def _apply_patch(
    snapshot: HierarchicalParentTopologySnapshot,
    patch: Mapping[str, Any],
) -> BlueprintV2Project:
    parent = deepcopy(snapshot.parent_project)

    def edge_key(edge: BlueprintV2Edge) -> tuple[str, str, str, str, str]:
        return (
            str(edge.kind or ""),
            snapshot.real_id_to_endpoint_ref.get(edge.src_node, ""),
            str(edge.src_port),
            snapshot.real_id_to_endpoint_ref.get(edge.dst_node, ""),
            str(edge.dst_port),
        )

    used_edge_ids = {edge.id for edge in parent.edges}

    def allocate_edge_id() -> str:
        index = 1
        while True:
            edge_id = f"koyori_parent_edge_{index}"
            if edge_id not in used_edge_ids:
                used_edge_ids.add(edge_id)
                return edge_id
            index += 1

    for edit in patch["edits"]:
        selector = _selector_from_edit(edit)
        key = selector.key()
        if edit["op"] == "REMOVE_PARENT_CONNECTION":
            matches = [edge for edge in parent.edges if edge_key(edge) == key]
            if len(matches) != 1:
                raise HierarchicalParentTopologyEditError(
                    "EBA6_REMOVE_CONNECTION_REAL_RESOLUTION_INVALID",
                    repr(key),
                )
            doomed = matches[0]
            parent.edges = [edge for edge in parent.edges if edge.id != doomed.id]
        else:
            src_real = snapshot.endpoint_ref_to_real_id.get(selector.src_ref, "")
            dst_real = snapshot.endpoint_ref_to_real_id.get(selector.dst_ref, "")
            if not src_real or not dst_real:
                raise HierarchicalParentTopologyEditError("EBA6_ADD_ENDPOINT_REAL_RESOLUTION_INVALID")
            parent.edges.append(
                BlueprintV2Edge(
                    id=allocate_edge_id(),
                    kind="exec",
                    src_node=src_real,
                    src_port=selector.src_port,
                    dst_node=dst_real,
                    dst_port=selector.dst_port,
                    note="EBA6 product-owned opaque parent topology edit",
                )
            )
    return parent


def edit_hierarchical_parent_topology(
    snapshot: HierarchicalParentTopologySnapshot,
    registry: NodeRegistry,
    *,
    provider: ConstrainedGoalModelProvider | None,
    goal_text: str,
    locale: str,
    provider_id: str,
    model_id: str,
    provider_timeout_ms: int = 30_000,
) -> HierarchicalParentTopologyArtifact:
    if provider is None:
        raise HierarchicalParentTopologyEditError("EBA6_PROVIDER_REQUIRED")
    parent_path = Path(snapshot.parent_path).expanduser().resolve(strict=True)
    verify_current_saved_blueprint_executable_identity(parent_path, snapshot.parent_identity)

    before_instance_report = validate_canonical_subblueprint_instances(
        snapshot.parent_project,
        registry,
        source_path=parent_path,
    )
    if not before_instance_report.ok:
        raise HierarchicalParentTopologyEditError("EBA6_BASELINE_INSTANCE_VALIDATION_FAILED")
    _verify_child_identities(before_instance_report, snapshot.child_identities)

    request_id = "eba6_" + sha256(
        (
            snapshot.projection_revision
            + "\x1f"
            + str(provider_id or "")
            + "\x1f"
            + str(model_id or "")
            + "\x1f"
            + str(goal_text or "")
        ).encode("utf-8")
    ).hexdigest()[:24]
    request_payload = {
        "request_id": request_id,
        "provider_id": str(provider_id or ""),
        "model_id": str(model_id or ""),
        "timeout_ms": int(provider_timeout_ms),
        "user_goal_text": {
            "schema": "user_goal_text_v0_1",
            "text": str(goal_text or ""),
            "locale": str(locale or ""),
        },
        "parent_topology_projection": snapshot.brain_projection(),
        "response_schema": _response_schema(snapshot),
        "authority": {
            "runtimeplan": False,
            "runner": False,
            "input": False,
            "shell": False,
            "filesystem_path": False,
            "node_mutation": False,
            "instance_mutation": False,
            "child_blueprint_mutation": False,
            "parent_parameter_mutation": False,
            "parent_resource_mutation": False,
        },
    }

    result, elapsed_ms, timed_out, exception = _invoke_provider_bounded(
        provider,
        request_payload,
        int(provider_timeout_ms),
    )
    if timed_out:
        raise HierarchicalParentTopologyEditError("EBA6_PROVIDER_TIMEOUT")
    if exception is not None:
        raise HierarchicalParentTopologyEditError(
            "EBA6_PROVIDER_EXCEPTION",
            f"{type(exception).__name__}:{exception}",
        )
    if not isinstance(result, ConstrainedGoalModelProviderResult):
        raise HierarchicalParentTopologyEditError(
            "EBA6_PROVIDER_RESULT_TYPE_INVALID",
            type(result).__name__,
        )
    if (
        result.provider_id != str(provider_id or "")
        or result.model_id != str(model_id or "")
        or result.request_id != request_id
    ):
        raise HierarchicalParentTopologyEditError("EBA6_PROVIDER_IDENTITY_MISMATCH")
    if not result.ok:
        raise HierarchicalParentTopologyEditError(
            result.error_code or "EBA6_PROVIDER_REJECTED",
            result.detail,
        )
    if (
        not result.schema_constrained
        or result.candidate_count != 1
        or result.finish_reason != "schema_complete"
    ):
        raise HierarchicalParentTopologyEditError("EBA6_PROVIDER_SCHEMA_ATTESTATION_INVALID")
    if result.tool_call_count != 0 or result.direct_execution or result.side_effect_performed:
        raise HierarchicalParentTopologyEditError("EBA6_PROVIDER_AUTHORITY_VIOLATION")

    patch = _validate_patch(result.candidate, snapshot)
    revised = _apply_patch(snapshot, patch)

    if require_project_uid(revised) != snapshot.parent_project_uid:
        raise HierarchicalParentTopologyEditError("EBA6_PARENT_PROJECT_UID_CHANGED")
    if [node.to_dict() for node in revised.nodes] != [
        node.to_dict() for node in snapshot.parent_project.nodes
    ]:
        raise HierarchicalParentTopologyEditError("EBA6_PARENT_NODE_PAYLOAD_CHANGED")
    if [item.to_dict() for item in revised.subblueprint_instances] != [
        item.to_dict() for item in snapshot.parent_project.subblueprint_instances
    ]:
        raise HierarchicalParentTopologyEditError("EBA6_PARENT_INSTANCE_PAYLOAD_CHANGED")
    if [item.to_dict() for item in revised.subblueprints] != [
        item.to_dict() for item in snapshot.parent_project.subblueprints
    ]:
        raise HierarchicalParentTopologyEditError("EBA6_PARENT_DEFINITION_REFS_CHANGED")

    baseline_edge_dicts = [edge.to_dict() for edge in snapshot.parent_project.edges]
    normalized_before = _normalized_parent_without_edges(
        snapshot.parent_project,
        baseline_edge_dicts,
    )
    normalized_after = _normalized_parent_without_edges(
        revised,
        baseline_edge_dicts,
    )
    if normalized_before != normalized_after:
        raise HierarchicalParentTopologyEditError("EBA6_NON_TOPOLOGY_PARENT_PAYLOAD_CHANGED")

    instance_report = validate_canonical_subblueprint_instances(
        revised,
        registry,
        source_path=parent_path,
    )
    if not instance_report.ok:
        raise HierarchicalParentTopologyEditError(
            "EBA6_PARENT_INSTANCE_VALIDATION_FAILED",
            "; ".join(item.format() for item in instance_report.issues[:30]),
        )
    _verify_child_identities(instance_report, snapshot.child_identities)

    validation = validate_blueprint_authoring_document(revised, registry, source_path=parent_path)
    if not validation.ok:
        raise HierarchicalParentTopologyEditError(
            "EBA6_PARENT_STANDARD_VALIDATION_FAILED",
            "; ".join(validation.errors[:30]),
        )
    try:
        compile_blueprint_authoring_preview(revised, registry, source_path=parent_path)
    except BlueprintAuthoringCompileError as exc:
        raise HierarchicalParentTopologyEditError(
            "EBA6_PARENT_STANDARD_HIERARCHICAL_COMPILE_FAILED",
            str(exc),
        ) from exc

    staging = parent_path.with_name(parent_path.name + ".koyori-eba6.tmp")
    if staging.exists():
        raise HierarchicalParentTopologyEditError("EBA6_STAGING_FILE_ALREADY_EXISTS", staging.name)
    try:
        verify_current_saved_blueprint_executable_identity(parent_path, snapshot.parent_identity)
        _verify_child_identities(instance_report, snapshot.child_identities)
        save_blueprint_v2(revised, staging)
        reopened = load_blueprint_v2(staging)
        if require_project_uid(reopened) != snapshot.parent_project_uid:
            raise HierarchicalParentTopologyEditError("EBA6_REOPEN_PROJECT_UID_CHANGED")
        reopen_report = validate_canonical_subblueprint_instances(
            reopened,
            registry,
            source_path=parent_path,
        )
        if not reopen_report.ok:
            raise HierarchicalParentTopologyEditError(
                "EBA6_REOPEN_INSTANCE_VALIDATION_FAILED",
                "; ".join(item.format() for item in reopen_report.issues[:30]),
            )
        _verify_child_identities(reopen_report, snapshot.child_identities)
        reopen_validation = validate_blueprint_authoring_document(
            reopened,
            registry,
            source_path=parent_path,
        )
        if not reopen_validation.ok:
            raise HierarchicalParentTopologyEditError(
                "EBA6_REOPEN_STANDARD_VALIDATION_FAILED",
                "; ".join(reopen_validation.errors[:30]),
            )
        try:
            compile_blueprint_authoring_preview(reopened, registry, source_path=parent_path)
        except BlueprintAuthoringCompileError as exc:
            raise HierarchicalParentTopologyEditError(
                "EBA6_REOPEN_STANDARD_HIERARCHICAL_COMPILE_FAILED",
                str(exc),
            ) from exc
        verify_current_saved_blueprint_executable_identity(parent_path, snapshot.parent_identity)
        staging.replace(parent_path)
    finally:
        if staging.exists():
            staging.unlink()

    identity_after = capture_saved_blueprint_executable_identity(parent_path)
    if dict(identity_after) == dict(snapshot.parent_identity):
        raise HierarchicalParentTopologyEditError("EBA6_EDIT_PRODUCED_NO_PARENT_IDENTITY_CHANGE")

    final_parent = load_blueprint_v2(parent_path)
    final_report = validate_canonical_subblueprint_instances(
        final_parent,
        registry,
        source_path=parent_path,
    )
    if not final_report.ok:
        raise HierarchicalParentTopologyEditError(
            "EBA6_FINAL_INSTANCE_VALIDATION_FAILED",
            "; ".join(item.format() for item in final_report.issues[:30]),
        )
    child_after = _verify_child_identities(final_report, snapshot.child_identities)
    final_validation = validate_blueprint_authoring_document(
        final_parent,
        registry,
        source_path=parent_path,
    )
    if not final_validation.ok:
        raise HierarchicalParentTopologyEditError(
            "EBA6_FINAL_STANDARD_VALIDATION_FAILED",
            "; ".join(final_validation.errors[:30]),
        )
    try:
        compile_blueprint_authoring_preview(final_parent, registry, source_path=parent_path)
    except BlueprintAuthoringCompileError as exc:
        raise HierarchicalParentTopologyEditError(
            "EBA6_FINAL_STANDARD_HIERARCHICAL_COMPILE_FAILED",
            str(exc),
        ) from exc

    if [node.to_dict() for node in final_parent.nodes] != [
        node.to_dict() for node in snapshot.parent_project.nodes
    ]:
        raise HierarchicalParentTopologyEditError("EBA6_FINAL_PARENT_NODE_PAYLOAD_CHANGED")
    if [item.to_dict() for item in final_parent.subblueprint_instances] != [
        item.to_dict() for item in snapshot.parent_project.subblueprint_instances
    ]:
        raise HierarchicalParentTopologyEditError("EBA6_FINAL_PARENT_INSTANCE_PAYLOAD_CHANGED")
    final_normalized = _normalized_parent_without_edges(final_parent, baseline_edge_dicts)
    if final_normalized != normalized_before:
        raise HierarchicalParentTopologyEditError("EBA6_FINAL_NON_TOPOLOGY_PARENT_PAYLOAD_CHANGED")

    result_summary = HierarchicalParentTopologyResult(
        ok=True,
        patch=patch,
        provider_calls=1,
        elapsed_ms=elapsed_ms,
        applied_edit_count=len(patch["edits"]),
        terminal_reason="PARENT_TOPOLOGY_PATCH_READY",
    )
    return HierarchicalParentTopologyArtifact(
        snapshot=snapshot,
        identity_after_edit=identity_after,
        result=result_summary,
        children_unchanged=child_after == snapshot.child_identities,
        endpoints_unchanged=True,
        non_topology_parent_payload_unchanged=True,
        standard_validation_ok=True,
        canonical_instance_validation_ok=True,
        standard_hierarchical_compile_preview_ok=True,
    )


def _runtime_result_summary(result: Any | None) -> dict[str, Any]:
    if result is None:
        return {
            "ok": False,
            "run_state": "",
            "error": "EBA6_CANONICAL_RESULT_MISSING",
            "visited": [],
            "trace_count": 0,
            "log_lines": [],
        }
    return {
        "ok": bool(getattr(result, "ok", False)),
        "run_state": str(getattr(result, "run_state", "") or ""),
        "error": str(getattr(result, "error", "") or ""),
        "visited": list(getattr(result, "visited", []) or []),
        "trace_count": len(list(getattr(result, "trace", []) or [])),
        "log_lines": list(getattr(result, "log_lines", []) or []),
    }


def execute_hierarchical_parent_topology_canonically(
    artifact: HierarchicalParentTopologyArtifact,
    *,
    application_service: CanonicalApplicationRunService | None = None,
    requested_run_id: str = "",
    source_surface: str = "hierarchical_parent_topology_reuse",
    self_check: bool = False,
    skip_wait: bool = True,
) -> HierarchicalParentTopologyReuse:
    if not isinstance(artifact, HierarchicalParentTopologyArtifact):
        raise TypeError("EBA6_PARENT_TOPOLOGY_ARTIFACT_REQUIRED")
    if not artifact.ok:
        raise HierarchicalParentTopologyEditError("EBA6_PARENT_TOPOLOGY_ARTIFACT_NOT_ACCEPTED")

    parent_path = Path(artifact.snapshot.parent_path).expanduser().resolve(strict=True)
    parent_before = verify_current_saved_blueprint_executable_identity(
        parent_path,
        artifact.identity_after_edit,
    )
    child_before = tuple(
        (slot, verify_current_saved_blueprint_executable_identity(identity["blueprint_path"], identity))
        for slot, identity in artifact.snapshot.child_identities
    )

    service = application_service or CanonicalApplicationRunService()
    ticket = service.reserve(
        CanonicalApplicationRunRequest(
            project_path=parent_path,
            execution_mode=APPLICATION_MODE_DRY_RUN,
            requested_run_id=str(requested_run_id or ""),
            source_surface=str(source_surface or "hierarchical_parent_topology_reuse"),
            self_check=bool(self_check),
            skip_wait=bool(skip_wait),
        )
    )
    outcome = service.execute(ticket)

    parent_after = verify_current_saved_blueprint_executable_identity(
        parent_path,
        artifact.identity_after_edit,
    )
    child_after = tuple(
        (slot, verify_current_saved_blueprint_executable_identity(identity["blueprint_path"], identity))
        for slot, identity in artifact.snapshot.child_identities
    )
    receipt = outcome.receipt.to_dict()
    if Path(receipt.get("source_blueprint_path", "")).resolve(strict=False) != parent_path:
        raise HierarchicalParentTopologyEditError("EBA6_CANONICAL_RECEIPT_SOURCE_PATH_MISMATCH")

    return HierarchicalParentTopologyReuse(
        artifact=artifact,
        run_id=str(outcome.run_id or ""),
        receipt=receipt,
        result_summary=_runtime_result_summary(outcome.result),
        parent_identity_before_run=parent_before,
        parent_identity_after_run=parent_after,
        child_identities_before_run=child_before,
        child_identities_after_run=child_after,
        canonical_product_service=bool(outcome.canonical_product_service),
        standard_compiler=bool(receipt.get("standard_compiler", False)),
        unique_runner=bool(outcome.unique_runner and receipt.get("unique_runner", False)),
        second_runner=bool(outcome.second_runner or receipt.get("second_runner", False)),
        direct_runner_fallback=bool(outcome.direct_runner_fallback),
        runner_started=bool(receipt.get("runner_started", False)),
    )


__all__ = [
    "HIERARCHICAL_PARENT_TOPOLOGY_PROJECTION_SCHEMA",
    "HIERARCHICAL_PARENT_TOPOLOGY_PATCH_SCHEMA",
    "HIERARCHICAL_PARENT_TOPOLOGY_RESULT_SCHEMA",
    "HIERARCHICAL_PARENT_TOPOLOGY_REUSE_SCHEMA",
    "HIERARCHICAL_PARENT_TOPOLOGY_CONTRACT",
    "HierarchicalParentTopologyEditError",
    "ParentExecPortProjection",
    "ParentEndpointProjection",
    "ParentConnectionSelector",
    "HierarchicalParentTopologySnapshot",
    "HierarchicalParentTopologyResult",
    "HierarchicalParentTopologyArtifact",
    "HierarchicalParentTopologyReuse",
    "load_hierarchical_parent_topology_snapshot",
    "edit_hierarchical_parent_topology",
    "execute_hierarchical_parent_topology_canonically",
]
