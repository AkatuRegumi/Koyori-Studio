from __future__ import annotations

"""Derived, non-executable dependency graph for learned capabilities.

The graph projects dependency/resource references already declared by sealed LC1
LearnedCapabilityManifest objects.  It may answer knowledge questions such as
"what does this capability require?" or "what depends on this revision?" but it
never schedules, composes, validates RuntimePlans, or invokes a Runner.
"""

from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile
import threading
from typing import Any, Iterator, Mapping

from automation_studio.learned_capability_manifest import decode_learned_capability_manifest
from automation_studio.learned_capability_registry import (
    LearnedCapabilityRegistryEntry,
    LearnedCapabilityRegistryRepository,
)


LEARNED_CAPABILITY_DEPENDENCY_GRAPH_SCHEMA = "learned_capability_dependency_graph_repository_v0_1"
LEARNED_CAPABILITY_DEPENDENCY_GRAPH_STATE_SCHEMA = "learned_capability_dependency_graph_state_v0_1"
LEARNED_CAPABILITY_DEPENDENCY_GRAPH_NODE_SCHEMA = "learned_capability_dependency_graph_node_v0_1"
LEARNED_CAPABILITY_DEPENDENCY_GRAPH_EDGE_SCHEMA = "learned_capability_dependency_graph_edge_v0_1"
LEARNED_CAPABILITY_DEPENDENCY_GRAPH_CONTRACT = (
    "derived_manifest_reference_graph_exact_revision_or_hash_resolution_missing_ambiguous_cycle_"
    "diagnostics_candidate_knowledge_only_no_scheduling_no_runtime_no_input_v0_1"
)
LEARNED_CAPABILITY_DEPENDENCY_GRAPH_FILENAME = "learned_capability_dependency_graph_v1.json"
CAPABILITY_RELATION = "requires_capability"
MODEL_RELATION = "uses_model_resource"
OBSERVER_RELATION = "uses_observer_profile"


class LearnedCapabilityDependencyGraphError(ValueError):
    pass


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _sha256_payload(value: Any) -> str:
    return "sha256:" + sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _state_hash(payload: Mapping[str, Any]) -> str:
    canonical = {str(key): value for key, value in payload.items() if key != "state_hash"}
    return _sha256_payload(canonical)


@dataclass(frozen=True, slots=True)
class LearnedCapabilityDependencyNode:
    entry_key: str
    capability_id: str
    revision: str
    content_hash: str
    admission_state: str
    schema: str = LEARNED_CAPABILITY_DEPENDENCY_GRAPH_NODE_SCHEMA

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "entry_key": self.entry_key,
            "capability_id": self.capability_id,
            "revision": self.revision,
            "content_hash": self.content_hash,
            "admission_state": self.admission_state,
        }


@dataclass(frozen=True, slots=True)
class LearnedCapabilityDependencyEdge:
    source_entry_key: str
    relation: str
    ref_id: str
    revision_or_hash: str
    required: bool
    resolution_state: str
    target_entry_key: str = ""
    candidate_target_keys: tuple[str, ...] = ()
    schema: str = LEARNED_CAPABILITY_DEPENDENCY_GRAPH_EDGE_SCHEMA

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "source_entry_key": self.source_entry_key,
            "relation": self.relation,
            "ref_id": self.ref_id,
            "revision_or_hash": self.revision_or_hash,
            "required": bool(self.required),
            "resolution_state": self.resolution_state,
            "target_entry_key": self.target_entry_key,
            "candidate_target_keys": list(self.candidate_target_keys),
        }


def _resolve_capability_ref(
    source_entry_key: str,
    ref_id: str,
    revision_or_hash: str,
    required: bool,
    by_capability: Mapping[str, tuple[LearnedCapabilityRegistryEntry, ...]],
) -> LearnedCapabilityDependencyEdge:
    candidates = list(by_capability.get(ref_id, ()))
    pin = _stable_text(revision_or_hash)
    if pin:
        candidates = [item for item in candidates if item.revision == pin or item.content_hash == pin]
    candidates.sort(key=lambda item: (item.capability_id, item.revision, item.content_hash))
    keys = tuple(item.entry_key for item in candidates)
    if len(candidates) == 1:
        return LearnedCapabilityDependencyEdge(
            source_entry_key, CAPABILITY_RELATION, ref_id, pin, required, "resolved", candidates[0].entry_key, keys
        )
    if not candidates:
        state = "missing_required" if required else "optional_missing"
        return LearnedCapabilityDependencyEdge(source_entry_key, CAPABILITY_RELATION, ref_id, pin, required, state, "", ())
    return LearnedCapabilityDependencyEdge(
        source_entry_key, CAPABILITY_RELATION, ref_id, pin, required, "ambiguous", "", keys
    )


def _normalize_cycle(nodes: list[str]) -> tuple[str, ...]:
    # DFS supplies a closed path [a,b,c,a].  Store a deterministic open rotation.
    if len(nodes) > 1 and nodes[0] == nodes[-1]:
        nodes = nodes[:-1]
    if not nodes:
        return ()
    rotations = [tuple(nodes[index:] + nodes[:index]) for index in range(len(nodes))]
    reversed_nodes = list(reversed(nodes))
    rotations.extend(tuple(reversed_nodes[index:] + reversed_nodes[:index]) for index in range(len(nodes)))
    return min(rotations)


def _find_cycles(nodes: tuple[LearnedCapabilityDependencyNode, ...], edges: tuple[LearnedCapabilityDependencyEdge, ...]) -> tuple[tuple[str, ...], ...]:
    adjacency: dict[str, list[str]] = {node.entry_key: [] for node in nodes}
    for edge in edges:
        if edge.relation == CAPABILITY_RELATION and edge.resolution_state == "resolved" and edge.target_entry_key:
            adjacency.setdefault(edge.source_entry_key, []).append(edge.target_entry_key)
    for values in adjacency.values():
        values.sort()
    visiting: set[str] = set()
    visited: set[str] = set()
    stack: list[str] = []
    cycles: set[tuple[str, ...]] = set()

    def visit(node: str) -> None:
        if node in visited:
            return
        if node in visiting:
            if node in stack:
                index = stack.index(node)
                cycle = _normalize_cycle(stack[index:] + [node])
                if cycle:
                    cycles.add(cycle)
            return
        visiting.add(node)
        stack.append(node)
        for target in adjacency.get(node, []):
            visit(target)
        stack.pop()
        visiting.remove(node)
        visited.add(node)

    for key in sorted(adjacency):
        visit(key)
    return tuple(sorted(cycles))


def validate_learned_capability_dependency_graph_state(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        raise LearnedCapabilityDependencyGraphError("LEARNED_CAPABILITY_DEPENDENCY_GRAPH_STATE_OBJECT_REQUIRED")
    data = dict(payload)
    if _stable_text(data.get("schema")) != LEARNED_CAPABILITY_DEPENDENCY_GRAPH_STATE_SCHEMA:
        raise LearnedCapabilityDependencyGraphError("LEARNED_CAPABILITY_DEPENDENCY_GRAPH_STATE_SCHEMA_UNSUPPORTED")
    if _stable_text(data.get("contract")) != LEARNED_CAPABILITY_DEPENDENCY_GRAPH_CONTRACT:
        raise LearnedCapabilityDependencyGraphError("LEARNED_CAPABILITY_DEPENDENCY_GRAPH_STATE_CONTRACT_UNSUPPORTED")
    if not _stable_text(data.get("source_registry_revision")):
        raise LearnedCapabilityDependencyGraphError("LEARNED_CAPABILITY_DEPENDENCY_GRAPH_SOURCE_REVISION_EMPTY")
    if not isinstance(data.get("nodes"), list) or not isinstance(data.get("edges"), list):
        raise LearnedCapabilityDependencyGraphError("LEARNED_CAPABILITY_DEPENDENCY_GRAPH_SHAPE_INVALID")
    node_keys: set[str] = set()
    for raw in data["nodes"]:
        if not isinstance(raw, Mapping) or _stable_text(raw.get("schema")) != LEARNED_CAPABILITY_DEPENDENCY_GRAPH_NODE_SCHEMA:
            raise LearnedCapabilityDependencyGraphError("LEARNED_CAPABILITY_DEPENDENCY_GRAPH_NODE_INVALID")
        key = _stable_text(raw.get("entry_key"))
        if not key or key in node_keys:
            raise LearnedCapabilityDependencyGraphError("LEARNED_CAPABILITY_DEPENDENCY_GRAPH_NODE_ID_INVALID")
        node_keys.add(key)
    allowed_states = {"resolved", "missing_required", "optional_missing", "ambiguous", "external_reference"}
    for raw in data["edges"]:
        if not isinstance(raw, Mapping) or _stable_text(raw.get("schema")) != LEARNED_CAPABILITY_DEPENDENCY_GRAPH_EDGE_SCHEMA:
            raise LearnedCapabilityDependencyGraphError("LEARNED_CAPABILITY_DEPENDENCY_GRAPH_EDGE_INVALID")
        if _stable_text(raw.get("source_entry_key")) not in node_keys:
            raise LearnedCapabilityDependencyGraphError("LEARNED_CAPABILITY_DEPENDENCY_GRAPH_EDGE_SOURCE_INVALID")
        if _stable_text(raw.get("relation")) not in {CAPABILITY_RELATION, MODEL_RELATION, OBSERVER_RELATION}:
            raise LearnedCapabilityDependencyGraphError("LEARNED_CAPABILITY_DEPENDENCY_GRAPH_RELATION_INVALID")
        state = _stable_text(raw.get("resolution_state"))
        if state not in allowed_states:
            raise LearnedCapabilityDependencyGraphError("LEARNED_CAPABILITY_DEPENDENCY_GRAPH_RESOLUTION_INVALID")
        target = _stable_text(raw.get("target_entry_key"))
        if target and target not in node_keys:
            raise LearnedCapabilityDependencyGraphError("LEARNED_CAPABILITY_DEPENDENCY_GRAPH_EDGE_TARGET_INVALID")
    cycles = data.get("cycles", [])
    if not isinstance(cycles, list) or any(not isinstance(item, list) for item in cycles):
        raise LearnedCapabilityDependencyGraphError("LEARNED_CAPABILITY_DEPENDENCY_GRAPH_CYCLES_INVALID")
    if _stable_text(data.get("graph_revision")) != _sha256_payload({"nodes": data["nodes"], "edges": data["edges"], "cycles": cycles}):
        raise LearnedCapabilityDependencyGraphError("LEARNED_CAPABILITY_DEPENDENCY_GRAPH_REVISION_MISMATCH")
    if _stable_text(data.get("state_hash")) != _state_hash(data):
        raise LearnedCapabilityDependencyGraphError("LEARNED_CAPABILITY_DEPENDENCY_GRAPH_STATE_HASH_MISMATCH")
    return deepcopy(data)


class LearnedCapabilityDependencyGraphRepository:
    def __init__(self, root: str | Path, *, registry_repository: LearnedCapabilityRegistryRepository) -> None:
        self.root = Path(root).expanduser().resolve(strict=False)
        self.path = self.root / LEARNED_CAPABILITY_DEPENDENCY_GRAPH_FILENAME
        self.registry_repository = registry_repository
        self._lock_path = self.root / f".{LEARNED_CAPABILITY_DEPENDENCY_GRAPH_FILENAME}.lock"
        self._lock = threading.RLock()
        self._validated_bytes: bytes | None = None
        self._validated_state: dict[str, Any] | None = None

    @contextmanager
    def _exclusive_file_lock(self) -> Iterator[None]:
        self.root.mkdir(parents=True, exist_ok=True)
        with open(self._lock_path, "a+b") as handle:
            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
                try:
                    yield
                finally:
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)

    def _load_cached_unlocked(self) -> dict[str, Any] | None:
        if not self.path.is_file():
            self._validated_bytes = None
            self._validated_state = None
            return None
        try:
            raw = self.path.read_bytes()
            if raw == self._validated_bytes and self._validated_state is not None:
                return self._validated_state
            state = json.loads(raw.decode("utf-8"))
            validate_learned_capability_dependency_graph_state(state)
            self._validated_bytes = raw
            self._validated_state = state
            return state
        except Exception as exc:
            self._validated_bytes = None
            self._validated_state = None
            raise LearnedCapabilityDependencyGraphError(f"LEARNED_CAPABILITY_DEPENDENCY_GRAPH_READ_FAILED: {exc}") from exc

    def _load_unlocked(self) -> dict[str, Any] | None:
        cached = self._load_cached_unlocked()
        return deepcopy(cached) if cached is not None else None

    def _load_readonly(self) -> Mapping[str, Any] | None:
        with self._lock:
            with self._exclusive_file_lock():
                return self._load_cached_unlocked()

    def load(self) -> dict[str, Any] | None:
        with self._lock:
            with self._exclusive_file_lock():
                return self._load_unlocked()

    def _atomic_write(self, state: dict[str, Any]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        temp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", newline="\n", prefix=f".{self.path.name}.", suffix=".tmp", dir=self.root, delete=False
            ) as handle:
                temp_path = Path(handle.name)
                handle.write(json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_path, self.path)
            temp_path = None
        finally:
            if temp_path is not None:
                try:
                    temp_path.unlink(missing_ok=True)
                except OSError:
                    pass

    def synchronize(self) -> dict[str, Any]:
        sync_fn = getattr(self.registry_repository, "_synchronize_state_readonly", self.registry_repository.synchronize)
        return self._synchronize_from_registry(sync_fn(), {})

    def _synchronize_from_registry(self, registry_state, manifests):
        source_revision = _stable_text(registry_state.get("registry_revision"))
        with self._lock:
            with self._exclusive_file_lock():
                try:
                    current = self._load_unlocked()
                except LearnedCapabilityDependencyGraphError:
                    current = None
                if current is not None and _stable_text(current.get("source_registry_revision")) == source_revision:
                    return deepcopy(current)

                entries = tuple(
                    LearnedCapabilityRegistryEntry.from_dict(item)
                    for item in list(registry_state.get("entries", []) or [])
                )
                nodes = tuple(
                    LearnedCapabilityDependencyNode(
                        item.entry_key, item.capability_id, item.revision, item.content_hash, item.admission_state
                    )
                    for item in entries
                )
                by_capability: dict[str, list[LearnedCapabilityRegistryEntry]] = {}
                for entry in entries:
                    by_capability.setdefault(entry.capability_id, []).append(entry)
                by_capability_frozen = {
                    key: tuple(sorted(values, key=lambda item: (item.revision, item.content_hash)))
                    for key, values in by_capability.items()
                }
                edges: list[LearnedCapabilityDependencyEdge] = []
                for entry in entries:
                    manifest_path = (self.root / entry.manifest_relative_path).resolve(strict=False)
                    manifest_bytes = manifest_path.read_bytes() if manifest_path.is_file() else None
                    if manifest_bytes is None or "sha256:" + sha256(manifest_bytes).hexdigest() != entry.manifest_sha256:
                        raise LearnedCapabilityDependencyGraphError("LEARNED_CAPABILITY_DEPENDENCY_GRAPH_MANIFEST_INTEGRITY_FAILED")
                    manifest = manifests.get(entry.manifest_sha256)
                    if manifest is None:
                        manifest = decode_learned_capability_manifest(manifest_bytes)
                        manifests[entry.manifest_sha256] = manifest
                    if manifest.capability_id != entry.capability_id or manifest.revision != entry.revision or manifest.content_hash != entry.content_hash:
                        raise LearnedCapabilityDependencyGraphError("LEARNED_CAPABILITY_DEPENDENCY_GRAPH_MANIFEST_IDENTITY_MISMATCH")
                    for ref in manifest.dependency_refs:
                        edges.append(
                            _resolve_capability_ref(
                                entry.entry_key,
                                ref.ref_id,
                                ref.revision_or_hash,
                                bool(ref.required),
                                by_capability_frozen,
                            )
                        )
                    for ref in manifest.model_resource_refs:
                        edges.append(
                            LearnedCapabilityDependencyEdge(
                                entry.entry_key, MODEL_RELATION, ref.ref_id, ref.revision_or_hash,
                                bool(ref.required), "external_reference"
                            )
                        )
                    for ref in manifest.observer_profile_refs:
                        edges.append(
                            LearnedCapabilityDependencyEdge(
                                entry.entry_key, OBSERVER_RELATION, ref.ref_id, ref.revision_or_hash,
                                bool(ref.required), "external_reference"
                            )
                        )
                edges.sort(key=lambda item: (
                    item.source_entry_key, item.relation, item.ref_id, item.revision_or_hash,
                    item.target_entry_key, item.resolution_state,
                ))
                edge_tuple = tuple(edges)
                cycles = _find_cycles(nodes, edge_tuple)
                node_payload = [item.to_dict() for item in nodes]
                edge_payload = [item.to_dict() for item in edge_tuple]
                cycle_payload = [list(item) for item in cycles]
                state = {
                    "schema": LEARNED_CAPABILITY_DEPENDENCY_GRAPH_STATE_SCHEMA,
                    "contract": LEARNED_CAPABILITY_DEPENDENCY_GRAPH_CONTRACT,
                    "source_registry_revision": source_revision,
                    "nodes": node_payload,
                    "edges": edge_payload,
                    "cycles": cycle_payload,
                    "graph_revision": _sha256_payload({"nodes": node_payload, "edges": edge_payload, "cycles": cycle_payload}),
                }
                state["state_hash"] = _state_hash(state)
                validate_learned_capability_dependency_graph_state(state)
                self._atomic_write(state)
                return deepcopy(state)

    def snapshot(self, *, ensure_current: bool = True) -> dict[str, Any]:
        state = self.synchronize() if ensure_current else (self.load() or {
            "source_registry_revision": "",
            "nodes": [], "edges": [], "cycles": [], "graph_revision": "", "state_hash": "",
        })
        edges = list(state.get("edges", []) or [])
        return {
            "schema": LEARNED_CAPABILITY_DEPENDENCY_GRAPH_SCHEMA,
            "contract": LEARNED_CAPABILITY_DEPENDENCY_GRAPH_CONTRACT,
            "source_registry_revision": _stable_text(state.get("source_registry_revision")),
            "graph_revision": _stable_text(state.get("graph_revision")),
            "node_count": len(list(state.get("nodes", []) or [])),
            "edge_count": len(edges),
            "resolved_capability_edge_count": sum(1 for item in edges if item.get("relation") == CAPABILITY_RELATION and item.get("resolution_state") == "resolved"),
            "missing_required_count": sum(1 for item in edges if item.get("resolution_state") == "missing_required"),
            "ambiguous_count": sum(1 for item in edges if item.get("resolution_state") == "ambiguous"),
            "cycle_count": len(list(state.get("cycles", []) or [])),
            "state_hash": _stable_text(state.get("state_hash")),
            "derived_from_manifest": True,
            "blueprint_body_parsed": False,
            "scheduling_authority": False,
            "runtime_authority": False,
            "input_authority": False,
            "package_admission_authority": False,
        }

    def dependencies_for(self, entry_key: str, *, ensure_current: bool = True) -> tuple[dict[str, Any], ...]:
        state = self.synchronize() if ensure_current else (self.load() or {})
        key = _stable_text(entry_key)
        return tuple(deepcopy(item) for item in list(state.get("edges", []) or []) if _stable_text(item.get("source_entry_key")) == key)

    def dependents_for(self, entry_key: str, *, ensure_current: bool = True) -> tuple[dict[str, Any], ...]:
        state = self.synchronize() if ensure_current else (self.load() or {})
        key = _stable_text(entry_key)
        return tuple(deepcopy(item) for item in list(state.get("edges", []) or []) if _stable_text(item.get("target_entry_key")) == key)


__all__ = [
    "LEARNED_CAPABILITY_DEPENDENCY_GRAPH_SCHEMA",
    "LEARNED_CAPABILITY_DEPENDENCY_GRAPH_STATE_SCHEMA",
    "LEARNED_CAPABILITY_DEPENDENCY_GRAPH_NODE_SCHEMA",
    "LEARNED_CAPABILITY_DEPENDENCY_GRAPH_EDGE_SCHEMA",
    "LEARNED_CAPABILITY_DEPENDENCY_GRAPH_CONTRACT",
    "LEARNED_CAPABILITY_DEPENDENCY_GRAPH_FILENAME",
    "CAPABILITY_RELATION",
    "MODEL_RELATION",
    "OBSERVER_RELATION",
    "LearnedCapabilityDependencyGraphError",
    "LearnedCapabilityDependencyNode",
    "LearnedCapabilityDependencyEdge",
    "LearnedCapabilityDependencyGraphRepository",
    "validate_learned_capability_dependency_graph_state",
]
