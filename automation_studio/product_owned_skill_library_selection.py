from __future__ import annotations

"""EBA10 product-owned learned skill selection and canonical parent import.

This is a safe authoring bridge over the existing LearnedBehaviorLibrary and
LearnedCapabilityRegistry. It does not crawl directories and it does not accept
Brain-provided file paths, registry keys, hashes, revisions, reference ids,
instance ids, edge ids, RuntimePlans, Runner handles, shell or input authority.
"""

from copy import deepcopy
from dataclasses import dataclass, field
from hashlib import sha256
import json
from pathlib import Path
from queue import Empty, Queue
from threading import Thread
from time import monotonic
from typing import Any, Mapping

from automation_studio.blueprint_v2 import (
    BlueprintV2Edge,
    BlueprintV2Project,
    load_blueprint_v2,
    save_blueprint_v2,
)
from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_DRY_RUN,
    CanonicalApplicationRunRequest,
    CanonicalApplicationRunService,
)
from automation_studio.canonical_authoring_contract import (
    BlueprintAuthoringCompileError,
    compile_blueprint_authoring_preview,
    validate_blueprint_authoring_document,
    validate_blueprint_definition_document,
)
from automation_studio.canonical_blueprint_interface import (
    validate_canonical_blueprint_interface,
)
from automation_studio.canonical_parent_instance_authoring import (
    apply_canonical_parent_instance_creation,
    plan_canonical_parent_instance_creation,
)
from automation_studio.canonical_subblueprint_instance import (
    validate_canonical_subblueprint_instances,
)
from automation_studio.hierarchical_parent_topology_edit import (
    HierarchicalParentTopologySnapshot,
    ParentConnectionSelector,
    ParentExecPortProjection,
    load_hierarchical_parent_topology_snapshot,
)
from automation_studio.learned_capability_registry import (
    LearnedCapabilityRegistryEntry,
    LearnedCapabilityRegistryQuery,
    LearnedCapabilityRegistryRepository,
)
from automation_studio.natural_language_goal_adapter import (
    ConstrainedGoalModelProvider,
    ConstrainedGoalModelProviderResult,
)
from automation_studio.nodes import NodeRegistry
from automation_studio.project_editing_identity import require_project_uid
from automation_studio.saved_blueprint_executable_identity import (
    capture_saved_blueprint_executable_identity,
    verify_current_saved_blueprint_executable_identity,
)


SKILL_LIBRARY_SELECTION_PROJECTION_SCHEMA = (
    "product_owned_skill_library_selection_projection_v0_1"
)
SKILL_LIBRARY_SELECTION_PATCH_SCHEMA = (
    "product_owned_skill_library_selection_patch_v0_1"
)
SKILL_LIBRARY_SELECTION_RESULT_SCHEMA = (
    "product_owned_skill_library_selection_result_v0_1"
)
SKILL_LIBRARY_SELECTION_REUSE_SCHEMA = (
    "product_owned_skill_library_selection_reuse_v0_1"
)
SKILL_LIBRARY_SELECTION_CONTRACT = (
    "existing_explicit_learned_behavior_library_and_derived_registry_only_"
    "no_directory_crawl_product_owned_query_and_exact_integrity_resolution_"
    "request_local_library_skill_handles_brain_select_one_explicit_parent_rewire_"
    "canonical_parent_instance_authoring_product_owned_ref_instance_pin_edges_"
    "no_raw_locator_hash_or_brain_file_authority_v0_1"
)

_LOCAL_INSTANCE_REF = "new_instance_1"


class ProductOwnedSkillLibrarySelectionError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        self.code = str(code or "EBA10_SKILL_LIBRARY_SELECTION_ERROR")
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


def _safe_text(value: Any, fallback: str = "", limit: int = 240) -> str:
    text = str(value or "").strip()
    if not text:
        return fallback
    if any(ord(ch) < 32 and ch not in "\t\n" for ch in text):
        return fallback
    return text[:limit]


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
        except Exception as exc:
            queue.put(("error", exc))

    started = monotonic()
    thread = Thread(
        target=worker,
        name="eba10-skill-library-provider",
        daemon=True,
    )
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
class LibrarySkillProjection:
    skill_ref: str
    display_name: str
    description: str
    intent_family: str
    semantic_tags: tuple[str, ...]
    role_tags: tuple[str, ...]
    side_effect_policy: str
    input_signatures: tuple[str, ...]
    output_signatures: tuple[str, ...]
    exec_inputs: tuple[ParentExecPortProjection, ...]
    exec_outputs: tuple[ParentExecPortProjection, ...]

    def safe_dict(self) -> dict[str, Any]:
        return {
            "skill_ref": self.skill_ref,
            "display_name": self.display_name,
            "description": self.description,
            "intent_family": self.intent_family,
            "semantic_tags": list(self.semantic_tags),
            "role_tags": list(self.role_tags),
            "side_effect_policy": self.side_effect_policy,
            "input_signatures": list(self.input_signatures),
            "output_signatures": list(self.output_signatures),
            "exec_inputs": [item.safe_dict() for item in self.exec_inputs],
            "exec_outputs": [item.safe_dict() for item in self.exec_outputs],
        }


@dataclass(frozen=True, slots=True)
class ProductOwnedSkillLibrarySelectionSnapshot:
    parent_path: str
    parent_identity: Mapping[str, Any]
    parent_project_uid: str
    parent_project: BlueprintV2Project = field(repr=False, compare=False)
    topology: HierarchicalParentTopologySnapshot = field(repr=False, compare=False)
    query: LearnedCapabilityRegistryQuery = field(repr=False, compare=False)
    registry_revision: str
    library_skills: tuple[LibrarySkillProjection, ...]
    skill_ref_to_entry: Mapping[str, LearnedCapabilityRegistryEntry] = field(
        repr=False,
        compare=False,
    )
    skill_ref_to_path: Mapping[str, str] = field(repr=False, compare=False)
    skill_ref_to_identity: Mapping[str, Mapping[str, Any]] = field(
        repr=False,
        compare=False,
    )
    addable_connections_by_skill: Mapping[
        str, tuple[ParentConnectionSelector, ...]
    ] = field(repr=False, compare=False)
    projection_revision: str
    document_revision: str
    max_edits: int
    schema: str = SKILL_LIBRARY_SELECTION_PROJECTION_SCHEMA
    contract: str = SKILL_LIBRARY_SELECTION_CONTRACT

    def brain_projection(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "projection_revision": self.projection_revision,
            "document_revision": self.document_revision,
            "entry_ref": self.topology.entry_ref,
            "existing_endpoints": [
                item.safe_dict() for item in self.topology.endpoints
            ],
            "current_connections": [
                item.safe_dict() for item in self.topology.connections
            ],
            "library_skills": [item.safe_dict() for item in self.library_skills],
            "new_instance_ref": _LOCAL_INSTANCE_REF,
            "limits": {
                "max_edits": int(self.max_edits),
                "select_skill_count": 1,
                "directory_crawl": False,
                "arbitrary_file_selection": False,
                "topology_kind": "exec_only",
            },
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "parent_identity": deepcopy(dict(self.parent_identity)),
            "parent_project_uid": self.parent_project_uid,
            "registry_revision": self.registry_revision,
            "projection_revision": self.projection_revision,
            "document_revision": self.document_revision,
            "candidate_count": len(self.library_skills),
            "library_skills": [item.safe_dict() for item in self.library_skills],
            "new_instance_ref": _LOCAL_INSTANCE_REF,
            "directory_crawl": False,
            "registry_query_product_owned": True,
            "resolve_blueprint_path_product_owned": True,
            "registry_entry_key_exposed_to_brain": False,
            "learned_revision_hash_exposed_to_brain": False,
            "manifest_locator_hash_exposed_to_brain": False,
            "blueprint_locator_hash_exposed_to_brain": False,
            "filesystem_path_exposed_to_brain": False,
            "library_root_exposed_to_brain": False,
            "real_subblueprint_ref_id_exposed_to_brain": False,
            "definition_document_id_exposed_to_brain": False,
            "interface_pin_exposed_to_brain": False,
            "real_instance_id_exposed_to_brain": False,
            "internal_edge_id_exposed_to_brain": False,
        }


@dataclass(frozen=True, slots=True)
class ProductOwnedSkillLibrarySelectionResult:
    ok: bool
    patch: Mapping[str, Any]
    provider_calls: int
    elapsed_ms: int
    applied_edit_count: int
    terminal_reason: str
    schema: str = SKILL_LIBRARY_SELECTION_RESULT_SCHEMA
    contract: str = SKILL_LIBRARY_SELECTION_CONTRACT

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
            "brain_filesystem_authority": False,
            "backend_topology_planner": False,
        }


@dataclass(frozen=True, slots=True)
class ProductOwnedSkillLibrarySelectionArtifact:
    snapshot: ProductOwnedSkillLibrarySelectionSnapshot
    identity_after_edit: Mapping[str, Any]
    result: ProductOwnedSkillLibrarySelectionResult
    selected_skill_ref: str
    created_reference_id: str
    created_instance_id: str
    selected_skill_identity: Mapping[str, Any]
    selected_skill_unchanged: bool
    other_projected_skills_unchanged: bool
    existing_nodes_unchanged: bool
    existing_instances_unchanged: bool
    existing_definition_refs_unchanged: bool
    new_definition_ref_created: bool
    non_composition_parent_payload_unchanged: bool
    canonical_instance_validation_ok: bool
    standard_validation_ok: bool
    standard_hierarchical_compile_preview_ok: bool

    @property
    def ok(self) -> bool:
        return bool(
            self.result.ok
            and self.selected_skill_unchanged
            and self.other_projected_skills_unchanged
            and self.existing_nodes_unchanged
            and self.existing_instances_unchanged
            and self.existing_definition_refs_unchanged
            and self.new_definition_ref_created
            and self.non_composition_parent_payload_unchanged
            and self.canonical_instance_validation_ok
            and self.standard_validation_ok
            and self.standard_hierarchical_compile_preview_ok
            and dict(self.snapshot.parent_identity)
            != dict(self.identity_after_edit)
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": SKILL_LIBRARY_SELECTION_RESULT_SCHEMA,
            "contract": SKILL_LIBRARY_SELECTION_CONTRACT,
            "ok": self.ok,
            "parent_identity_before": deepcopy(dict(self.snapshot.parent_identity)),
            "parent_identity_after": deepcopy(dict(self.identity_after_edit)),
            "parent_project_uid": self.snapshot.parent_project_uid,
            "result": self.result.to_dict(),
            "selected_skill_ref": self.selected_skill_ref,
            "created_reference_id_product_owned": True,
            "created_instance_id_product_owned": True,
            "selected_skill_unchanged": bool(self.selected_skill_unchanged),
            "other_projected_skills_unchanged": bool(
                self.other_projected_skills_unchanged
            ),
            "existing_nodes_unchanged": bool(self.existing_nodes_unchanged),
            "existing_instances_unchanged": bool(self.existing_instances_unchanged),
            "existing_definition_refs_unchanged": bool(
                self.existing_definition_refs_unchanged
            ),
            "new_definition_ref_created": bool(self.new_definition_ref_created),
            "non_composition_parent_payload_unchanged": bool(
                self.non_composition_parent_payload_unchanged
            ),
            "canonical_instance_validation_ok": bool(
                self.canonical_instance_validation_ok
            ),
            "standard_validation_ok": bool(self.standard_validation_ok),
            "standard_hierarchical_compile_preview_ok": bool(
                self.standard_hierarchical_compile_preview_ok
            ),
        }


@dataclass(frozen=True, slots=True)
class ProductOwnedSkillLibrarySelectionReuse:
    artifact: ProductOwnedSkillLibrarySelectionArtifact
    run_id: str
    receipt: Mapping[str, Any]
    result_summary: Mapping[str, Any]
    parent_identity_before_run: Mapping[str, Any]
    parent_identity_after_run: Mapping[str, Any]
    projected_skill_identities_before_run: tuple[
        tuple[str, Mapping[str, Any]], ...
    ]
    projected_skill_identities_after_run: tuple[
        tuple[str, Mapping[str, Any]], ...
    ]
    canonical_product_service: bool
    standard_compiler: bool
    unique_runner: bool
    second_runner: bool
    direct_runner_fallback: bool
    runner_started: bool
    schema: str = SKILL_LIBRARY_SELECTION_REUSE_SCHEMA
    contract: str = SKILL_LIBRARY_SELECTION_CONTRACT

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
            and dict(self.parent_identity_before_run)
            == dict(self.parent_identity_after_run)
            and self.projected_skill_identities_before_run
            == self.projected_skill_identities_after_run
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "ok": self.ok,
            "run_id": self.run_id,
            "receipt": deepcopy(dict(self.receipt)),
            "result_summary": deepcopy(dict(self.result_summary)),
            "canonical_product_service": bool(self.canonical_product_service),
            "standard_compiler": bool(self.standard_compiler),
            "unique_runner": bool(self.unique_runner),
            "second_runner": bool(self.second_runner),
            "direct_runner_fallback": bool(self.direct_runner_fallback),
            "runner_started": bool(self.runner_started),
            "brain_provider_invoked_for_reuse": False,
        }


def _interface_projection(
    project: BlueprintV2Project,
) -> tuple[
    tuple[ParentExecPortProjection, ...],
    tuple[ParentExecPortProjection, ...],
]:
    interface = project.blueprint_interface
    if interface is None:
        raise ProductOwnedSkillLibrarySelectionError(
            "EBA10_LIBRARY_SKILL_INTERFACE_MISSING"
        )
    if any(str(item.edge_kind) != "exec" for item in interface.ports):
        raise ProductOwnedSkillLibrarySelectionError(
            "EBA10_LIBRARY_SKILL_NON_EXEC_INTERFACE_UNSUPPORTED"
        )
    inputs = tuple(
        ParentExecPortProjection(
            port_id=str(item.interface_port_id),
            display_name=_safe_text(
                item.display_name,
                fallback=str(item.interface_port_id),
                limit=80,
            ),
            accepts_multiple=bool(item.multiple),
        )
        for item in interface.ports
        if str(item.direction) == "input"
    )
    outputs = tuple(
        ParentExecPortProjection(
            port_id=str(item.interface_port_id),
            display_name=_safe_text(
                item.display_name,
                fallback=str(item.interface_port_id),
                limit=80,
            ),
            accepts_multiple=True,
        )
        for item in interface.ports
        if str(item.direction) == "output"
    )
    if not inputs or not outputs:
        raise ProductOwnedSkillLibrarySelectionError(
            "EBA10_LIBRARY_SKILL_EXEC_INTERFACE_INCOMPLETE"
        )
    return inputs, outputs


def _resolved_parent_reference_paths(
    parent: BlueprintV2Project,
    parent_path: Path,
) -> set[Path]:
    result: set[Path] = set()
    for reference in parent.subblueprints:
        if bool(reference.enabled):
            result.add(
                (
                    parent_path.parent / str(reference.path or "")
                ).resolve(strict=False)
            )
    return result


def load_product_owned_skill_library_selection_snapshot(
    parent_path_value: str | Path,
    registry: NodeRegistry,
    *,
    capability_registry: LearnedCapabilityRegistryRepository,
    query: LearnedCapabilityRegistryQuery,
    allowed_existing_authoring_ids: tuple[str, ...],
    max_candidates: int = 8,
    max_endpoints: int = 16,
    max_connections: int = 32,
    max_edits: int = 4,
) -> ProductOwnedSkillLibrarySelectionSnapshot:
    if not isinstance(capability_registry, LearnedCapabilityRegistryRepository):
        raise TypeError("EBA10_LEARNED_CAPABILITY_REGISTRY_REPOSITORY_REQUIRED")
    if not isinstance(query, LearnedCapabilityRegistryQuery):
        raise TypeError("EBA10_LEARNED_CAPABILITY_REGISTRY_QUERY_REQUIRED")
    if not (2 <= int(max_candidates) <= 16):
        raise ProductOwnedSkillLibrarySelectionError(
            "EBA10_MAX_CANDIDATES_INVALID"
        )
    if int(max_edits) != 4:
        raise ProductOwnedSkillLibrarySelectionError(
            "EBA10_MAX_EDITS_MUST_EQUAL_FOUR"
        )

    parent_path = Path(parent_path_value).expanduser().resolve(strict=True)
    topology = load_hierarchical_parent_topology_snapshot(
        parent_path,
        registry,
        allowed_authoring_ids=tuple(allowed_existing_authoring_ids),
        max_endpoints=int(max_endpoints),
        max_connections=int(max_connections),
        max_edits=int(max_edits),
    )
    parent = deepcopy(topology.parent_project)
    referenced_paths = _resolved_parent_reference_paths(parent, parent_path)

    result = capability_registry.query(query, ensure_current=True)
    projected: list[LibrarySkillProjection] = []
    skill_ref_to_entry: dict[str, LearnedCapabilityRegistryEntry] = {}
    skill_ref_to_path: dict[str, str] = {}
    skill_ref_to_identity: dict[str, Mapping[str, Any]] = {}

    for match in result.matches:
        if len(projected) >= int(max_candidates):
            break
        entry = match.entry
        try:
            child_path = capability_registry.resolve_blueprint_path(entry).resolve(
                strict=True
            )
        except Exception:
            continue
        if child_path in referenced_paths:
            continue
        try:
            child = load_blueprint_v2(child_path)
            validate_blueprint_definition_document(
                child,
                registry,
                source_path=child_path,
            ).require_ok()
            interface_report = validate_canonical_blueprint_interface(
                child,
                registry,
            )
            if not interface_report.ok:
                continue
            inputs, outputs = _interface_projection(child)
        except Exception:
            continue

        opaque = f"library_skill_{len(projected) + 1}"
        projected.append(
            LibrarySkillProjection(
                skill_ref=opaque,
                display_name=_safe_text(
                    entry.display_name,
                    fallback=f"Library Skill {len(projected) + 1}",
                    limit=120,
                ),
                description=_safe_text(entry.description, limit=240),
                intent_family=_safe_text(entry.intent_family, limit=80),
                semantic_tags=tuple(
                    _safe_text(item, limit=80)
                    for item in entry.semantic_tags
                ),
                role_tags=tuple(
                    _safe_text(item, limit=80)
                    for item in entry.role_tags
                ),
                side_effect_policy=_safe_text(
                    entry.side_effect_policy,
                    limit=80,
                ),
                input_signatures=tuple(
                    _safe_text(item, limit=120)
                    for item in entry.input_signatures
                ),
                output_signatures=tuple(
                    _safe_text(item, limit=120)
                    for item in entry.output_signatures
                ),
                exec_inputs=inputs,
                exec_outputs=outputs,
            )
        )
        skill_ref_to_entry[opaque] = entry
        skill_ref_to_path[opaque] = str(child_path)
        skill_ref_to_identity[opaque] = (
            capture_saved_blueprint_executable_identity(child_path)
        )

    if len(projected) < 2:
        raise ProductOwnedSkillLibrarySelectionError(
            "EBA10_BOUNDED_LIBRARY_CANDIDATES_INSUFFICIENT",
            str(len(projected)),
        )

    addable_by_skill: dict[
        str, tuple[ParentConnectionSelector, ...]
    ] = {}
    for skill in projected:
        rows: list[ParentConnectionSelector] = []
        for endpoint in topology.endpoints:
            for src_port in endpoint.exec_outputs:
                for dst_port in skill.exec_inputs:
                    rows.append(
                        ParentConnectionSelector(
                            src_ref=endpoint.ref_id,
                            src_port=src_port.port_id,
                            dst_ref=_LOCAL_INSTANCE_REF,
                            dst_port=dst_port.port_id,
                        )
                    )
            for src_port in skill.exec_outputs:
                for dst_port in endpoint.exec_inputs:
                    rows.append(
                        ParentConnectionSelector(
                            src_ref=_LOCAL_INSTANCE_REF,
                            src_port=src_port.port_id,
                            dst_ref=endpoint.ref_id,
                            dst_port=dst_port.port_id,
                        )
                    )
        addable_by_skill[skill.skill_ref] = tuple(rows)

    safe_hash = {
        "schema": SKILL_LIBRARY_SELECTION_PROJECTION_SCHEMA,
        "document_revision": topology.document_revision,
        "registry_revision": result.registry_revision,
        "entry_ref": topology.entry_ref,
        "existing_endpoints": [
            item.safe_dict() for item in topology.endpoints
        ],
        "current_connections": [
            item.safe_dict() for item in topology.connections
        ],
        "library_skills": [item.safe_dict() for item in projected],
        "new_instance_ref": _LOCAL_INSTANCE_REF,
        "limits": {
            "max_edits": 4,
            "select_skill_count": 1,
            "directory_crawl": False,
        },
    }
    projection_revision = "sha256:" + sha256(
        _canonical_json(safe_hash).encode("utf-8")
    ).hexdigest()

    return ProductOwnedSkillLibrarySelectionSnapshot(
        parent_path=str(parent_path),
        parent_identity=deepcopy(topology.parent_identity),
        parent_project_uid=topology.parent_project_uid,
        parent_project=parent,
        topology=topology,
        query=query,
        registry_revision=result.registry_revision,
        library_skills=tuple(projected),
        skill_ref_to_entry=skill_ref_to_entry,
        skill_ref_to_path=skill_ref_to_path,
        skill_ref_to_identity=skill_ref_to_identity,
        addable_connections_by_skill=addable_by_skill,
        projection_revision=projection_revision,
        document_revision=topology.document_revision,
        max_edits=4,
    )


def _response_schema(
    snapshot: ProductOwnedSkillLibrarySelectionSnapshot,
) -> dict[str, Any]:
    addable: list[dict[str, Any]] = []
    for skill_ref, rows in snapshot.addable_connections_by_skill.items():
        for row in rows:
            item = row.safe_dict()
            item["for_skill_ref"] = skill_ref
            addable.append(item)
    return {
        "schema_id": SKILL_LIBRARY_SELECTION_PATCH_SCHEMA,
        "projection_revision_exact": snapshot.projection_revision,
        "new_instance_ref_exact": _LOCAL_INSTANCE_REF,
        "edit_count": {"min": 4, "max": 4},
        "edit_op_enum": [
            "SELECT_LIBRARY_SKILL",
            "REMOVE_PARENT_CONNECTION",
            "ADD_PARENT_CONNECTION",
        ],
        "library_skills": [
            item.safe_dict() for item in snapshot.library_skills
        ],
        "removable_connections": [
            item.safe_dict() for item in snapshot.topology.connections
        ],
        "addable_connections": addable,
    }


def _selector_from_edit(
    edit: Mapping[str, Any],
) -> ParentConnectionSelector:
    return ParentConnectionSelector(
        kind=str(edit.get("kind") or ""),
        src_ref=str(edit.get("src_ref") or ""),
        src_port=str(edit.get("src_port") or ""),
        dst_ref=str(edit.get("dst_ref") or ""),
        dst_port=str(edit.get("dst_port") or ""),
    )


def _validate_patch(
    raw: Any,
    snapshot: ProductOwnedSkillLibrarySelectionSnapshot,
) -> tuple[dict[str, Any], str]:
    if not isinstance(raw, dict):
        raise ProductOwnedSkillLibrarySelectionError("EBA10_PATCH_NOT_OBJECT")
    if set(raw) != {"schema", "projection_revision", "edits"}:
        raise ProductOwnedSkillLibrarySelectionError(
            "EBA10_PATCH_FIELDS_INVALID"
        )
    if str(raw.get("schema") or "") != SKILL_LIBRARY_SELECTION_PATCH_SCHEMA:
        raise ProductOwnedSkillLibrarySelectionError(
            "EBA10_PATCH_SCHEMA_INVALID"
        )
    if str(raw.get("projection_revision") or "") != snapshot.projection_revision:
        raise ProductOwnedSkillLibrarySelectionError(
            "EBA10_PATCH_PROJECTION_REVISION_MISMATCH"
        )
    edits = raw.get("edits")
    if not isinstance(edits, list) or len(edits) != 4:
        raise ProductOwnedSkillLibrarySelectionError(
            "EBA10_PATCH_EDIT_COUNT_INVALID"
        )
    if (
        not isinstance(edits[0], dict)
        or str(edits[0].get("op") or "") != "SELECT_LIBRARY_SKILL"
    ):
        raise ProductOwnedSkillLibrarySelectionError(
            "EBA10_SELECT_MUST_BE_FIRST"
        )

    select = edits[0]
    if set(select) != {"op", "skill_ref", "new_instance_ref"}:
        raise ProductOwnedSkillLibrarySelectionError(
            "EBA10_SELECT_FIELDS_INVALID"
        )
    skill_ref = str(select.get("skill_ref") or "")
    if skill_ref not in snapshot.skill_ref_to_entry:
        raise ProductOwnedSkillLibrarySelectionError(
            "EBA10_SELECTED_SKILL_REF_INVALID",
            skill_ref,
        )
    if str(select.get("new_instance_ref") or "") != _LOCAL_INSTANCE_REF:
        raise ProductOwnedSkillLibrarySelectionError(
            "EBA10_NEW_INSTANCE_LOCAL_REF_INVALID"
        )

    current = {item.key() for item in snapshot.topology.connections}
    removable = set(current)
    addable = {
        item.key()
        for item in snapshot.addable_connections_by_skill[skill_ref]
    }

    for item in edits[1:]:
        if not isinstance(item, dict):
            raise ProductOwnedSkillLibrarySelectionError(
                "EBA10_PATCH_EDIT_NOT_OBJECT"
            )
        if set(item) != {
            "op",
            "kind",
            "src_ref",
            "src_port",
            "dst_ref",
            "dst_port",
        }:
            raise ProductOwnedSkillLibrarySelectionError(
                "EBA10_PATCH_EDIT_FIELDS_INVALID"
            )
        selector = _selector_from_edit(item)
        if selector.kind != "exec":
            raise ProductOwnedSkillLibrarySelectionError(
                "EBA10_NON_EXEC_EDIT_INVALID"
            )
        op = str(item.get("op") or "")
        if op == "REMOVE_PARENT_CONNECTION":
            if selector.key() not in removable or selector.key() not in current:
                raise ProductOwnedSkillLibrarySelectionError(
                    "EBA10_REMOVE_CONNECTION_NOT_CURRENT"
                )
            current.remove(selector.key())
        elif op == "ADD_PARENT_CONNECTION":
            if selector.key() not in addable:
                raise ProductOwnedSkillLibrarySelectionError(
                    "EBA10_ADD_CONNECTION_NOT_PUBLISHED_FOR_SELECTED_SKILL"
                )
            if selector.key() in current:
                raise ProductOwnedSkillLibrarySelectionError(
                    "EBA10_ADD_CONNECTION_ALREADY_PRESENT"
                )
            current.add(selector.key())
        else:
            raise ProductOwnedSkillLibrarySelectionError(
                "EBA10_PATCH_OPERATION_INVALID",
                op,
            )

    selected = next(
        item
        for item in snapshot.library_skills
        if item.skill_ref == skill_ref
    )
    for port in selected.exec_inputs:
        incoming = [
            key
            for key in current
            if key[3] == _LOCAL_INSTANCE_REF
            and key[4] == port.port_id
        ]
        if len(incoming) != 1:
            raise ProductOwnedSkillLibrarySelectionError(
                "EBA10_NEW_INSTANCE_INPUT_NOT_EXACTLY_ONCE",
                f"{port.port_id}:{len(incoming)}",
            )
    if not any(key[1] == _LOCAL_INSTANCE_REF for key in current):
        raise ProductOwnedSkillLibrarySelectionError(
            "EBA10_NEW_INSTANCE_OUTPUT_UNCONNECTED"
        )

    for endpoint in snapshot.topology.endpoints:
        for port in endpoint.exec_inputs:
            if port.accepts_multiple:
                continue
            incoming = [
                key
                for key in current
                if key[3] == endpoint.ref_id
                and key[4] == port.port_id
            ]
            if len(incoming) > 1:
                raise ProductOwnedSkillLibrarySelectionError(
                    "EBA10_FINAL_EXISTING_INPUT_CARDINALITY_CONFLICT",
                    f"{endpoint.ref_id}.{port.port_id}:{len(incoming)}",
                )

    return deepcopy(raw), skill_ref


def _normalized_parent_without_new_composition(
    project: BlueprintV2Project,
    *,
    created_reference_id: str,
    created_instance_id: str,
    baseline_edges: list[dict[str, Any]],
) -> dict[str, Any]:
    payload = deepcopy(project.to_dict())
    if created_reference_id:
        remaining_refs = [
            item
            for item in payload.get("subblueprints", [])
            if str(item.get("id") or "") != created_reference_id
        ]
        if remaining_refs:
            payload["subblueprints"] = remaining_refs
        else:
            payload.pop("subblueprints", None)
    if created_instance_id:
        remaining_instances = [
            item
            for item in payload.get("subblueprint_instances", [])
            if str(item.get("instance_id") or "") != created_instance_id
        ]
        if remaining_instances:
            payload["subblueprint_instances"] = remaining_instances
        else:
            payload.pop("subblueprint_instances", None)
    payload["edges"] = deepcopy(baseline_edges)
    return payload


def edit_product_owned_skill_library_selection_import(
    snapshot: ProductOwnedSkillLibrarySelectionSnapshot,
    registry: NodeRegistry,
    *,
    capability_registry: LearnedCapabilityRegistryRepository,
    provider: ConstrainedGoalModelProvider | None,
    goal_text: str,
    locale: str,
    provider_id: str,
    model_id: str,
    provider_timeout_ms: int = 30_000,
) -> ProductOwnedSkillLibrarySelectionArtifact:
    if provider is None:
        raise ProductOwnedSkillLibrarySelectionError(
            "EBA10_PROVIDER_REQUIRED"
        )

    parent_path = Path(snapshot.parent_path).expanduser().resolve(strict=True)
    verify_current_saved_blueprint_executable_identity(
        parent_path,
        snapshot.parent_identity,
    )

    current = capability_registry.query(snapshot.query, ensure_current=True)
    if current.registry_revision != snapshot.registry_revision:
        raise ProductOwnedSkillLibrarySelectionError(
            "EBA10_REGISTRY_REVISION_CHANGED"
        )

    for skill_ref, identity in snapshot.skill_ref_to_identity.items():
        verify_current_saved_blueprint_executable_identity(
            snapshot.skill_ref_to_path[skill_ref],
            identity,
        )

    request_id = "eba10_" + sha256(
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
        "skill_library_selection_projection": snapshot.brain_projection(),
        "response_schema": _response_schema(snapshot),
        "authority": {
            "runtimeplan": False,
            "runner": False,
            "input": False,
            "shell": False,
            "filesystem_path": False,
            "registry_identity": False,
            "arbitrary_file_selection": False,
            "subblueprint_reference_identity": False,
            "child_blueprint_mutation": False,
            "existing_node_mutation": False,
            "existing_instance_mutation": False,
            "entry_mutation": False,
            "automatic_wiring": False,
        },
    }

    result, elapsed_ms, timed_out, exception = _invoke_provider_bounded(
        provider,
        request_payload,
        int(provider_timeout_ms),
    )
    if timed_out:
        raise ProductOwnedSkillLibrarySelectionError(
            "EBA10_PROVIDER_TIMEOUT"
        )
    if exception is not None:
        raise ProductOwnedSkillLibrarySelectionError(
            "EBA10_PROVIDER_EXCEPTION",
            f"{type(exception).__name__}:{exception}",
        )
    if not isinstance(result, ConstrainedGoalModelProviderResult):
        raise ProductOwnedSkillLibrarySelectionError(
            "EBA10_PROVIDER_RESULT_TYPE_INVALID",
            type(result).__name__,
        )
    if (
        result.provider_id != str(provider_id or "")
        or result.model_id != str(model_id or "")
        or result.request_id != request_id
    ):
        raise ProductOwnedSkillLibrarySelectionError(
            "EBA10_PROVIDER_IDENTITY_MISMATCH"
        )
    if not result.ok:
        raise ProductOwnedSkillLibrarySelectionError(
            result.error_code or "EBA10_PROVIDER_REJECTED",
            result.detail,
        )
    if (
        not result.schema_constrained
        or result.candidate_count != 1
        or result.finish_reason != "schema_complete"
    ):
        raise ProductOwnedSkillLibrarySelectionError(
            "EBA10_PROVIDER_SCHEMA_ATTESTATION_INVALID"
        )
    if (
        result.tool_call_count != 0
        or result.direct_execution
        or result.side_effect_performed
    ):
        raise ProductOwnedSkillLibrarySelectionError(
            "EBA10_PROVIDER_AUTHORITY_VIOLATION"
        )

    patch, skill_ref = _validate_patch(result.candidate, snapshot)
    entry = snapshot.skill_ref_to_entry[skill_ref]
    selected_path = capability_registry.resolve_blueprint_path(entry).resolve(
        strict=True
    )
    expected_selected_path = Path(
        snapshot.skill_ref_to_path[skill_ref]
    ).resolve(strict=True)
    if selected_path != expected_selected_path:
        raise ProductOwnedSkillLibrarySelectionError(
            "EBA10_SELECTED_SKILL_PATH_RESOLUTION_DRIFT"
        )

    selected_identity = snapshot.skill_ref_to_identity[skill_ref]
    verify_current_saved_blueprint_executable_identity(
        selected_path,
        selected_identity,
    )

    parent = deepcopy(snapshot.parent_project)
    selected_projection = next(
        item
        for item in snapshot.library_skills
        if item.skill_ref == skill_ref
    )
    plan = plan_canonical_parent_instance_creation(
        parent,
        parent_path=parent_path,
        child_path=selected_path,
        registry=registry,
        display_name=selected_projection.display_name,
        reuse_existing_reference=True,
    )
    if not plan.reference_created:
        raise ProductOwnedSkillLibrarySelectionError(
            "EBA10_NEW_PARENT_REFERENCE_EXPECTED"
        )
    created_reference_id = str(plan.reference.id or "")
    created = apply_canonical_parent_instance_creation(parent, plan)
    created_instance_id = str(created.instance_id or "")
    if not created_reference_id or not created_instance_id:
        raise ProductOwnedSkillLibrarySelectionError(
            "EBA10_PRODUCT_OWNED_IMPORT_IDENTITY_MISSING"
        )

    local_to_real = dict(snapshot.topology.endpoint_ref_to_real_id)
    local_to_real[_LOCAL_INSTANCE_REF] = created_instance_id
    real_to_local = dict(snapshot.topology.real_id_to_endpoint_ref)
    real_to_local[created_instance_id] = _LOCAL_INSTANCE_REF

    def edge_key(edge: BlueprintV2Edge) -> tuple[str, str, str, str, str]:
        return (
            str(edge.kind or ""),
            real_to_local.get(edge.src_node, ""),
            str(edge.src_port),
            real_to_local.get(edge.dst_node, ""),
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

    for edit in patch["edits"][1:]:
        selector = _selector_from_edit(edit)
        key = selector.key()
        if edit["op"] == "REMOVE_PARENT_CONNECTION":
            matches = [
                edge for edge in parent.edges if edge_key(edge) == key
            ]
            if len(matches) != 1:
                raise ProductOwnedSkillLibrarySelectionError(
                    "EBA10_REMOVE_REAL_RESOLUTION_INVALID",
                    repr(key),
                )
            doomed = matches[0]
            parent.edges = [
                edge for edge in parent.edges if edge.id != doomed.id
            ]
        else:
            src_real = local_to_real.get(selector.src_ref, "")
            dst_real = local_to_real.get(selector.dst_ref, "")
            if not src_real or not dst_real:
                raise ProductOwnedSkillLibrarySelectionError(
                    "EBA10_ADD_REAL_ENDPOINT_RESOLUTION_INVALID"
                )
            parent.edges.append(
                BlueprintV2Edge(
                    id=allocate_edge_id(),
                    kind="exec",
                    src_node=src_real,
                    src_port=selector.src_port,
                    dst_node=dst_real,
                    dst_port=selector.dst_port,
                    note="EBA10 product-owned learned skill import edge",
                )
            )

    if require_project_uid(parent) != snapshot.parent_project_uid:
        raise ProductOwnedSkillLibrarySelectionError(
            "EBA10_PARENT_PROJECT_UID_CHANGED"
        )
    if [item.to_dict() for item in parent.nodes] != [
        item.to_dict() for item in snapshot.parent_project.nodes
    ]:
        raise ProductOwnedSkillLibrarySelectionError(
            "EBA10_EXISTING_NODE_PAYLOAD_CHANGED"
        )
    if [
        item.to_dict()
        for item in parent.subblueprint_instances
        if item.instance_id != created_instance_id
    ] != [
        item.to_dict()
        for item in snapshot.parent_project.subblueprint_instances
    ]:
        raise ProductOwnedSkillLibrarySelectionError(
            "EBA10_EXISTING_INSTANCE_PAYLOAD_CHANGED"
        )
    if [
        item.to_dict()
        for item in parent.subblueprints
        if item.id != created_reference_id
    ] != [
        item.to_dict()
        for item in snapshot.parent_project.subblueprints
    ]:
        raise ProductOwnedSkillLibrarySelectionError(
            "EBA10_EXISTING_DEFINITION_REFS_CHANGED"
        )
    if parent.entry_node != snapshot.parent_project.entry_node:
        raise ProductOwnedSkillLibrarySelectionError(
            "EBA10_PARENT_ENTRY_CHANGED"
        )

    baseline_edges = [
        edge.to_dict() for edge in snapshot.parent_project.edges
    ]
    if _normalized_parent_without_new_composition(
        parent,
        created_reference_id=created_reference_id,
        created_instance_id=created_instance_id,
        baseline_edges=baseline_edges,
    ) != _normalized_parent_without_new_composition(
        snapshot.parent_project,
        created_reference_id="",
        created_instance_id="",
        baseline_edges=baseline_edges,
    ):
        raise ProductOwnedSkillLibrarySelectionError(
            "EBA10_NON_COMPOSITION_PARENT_PAYLOAD_CHANGED"
        )

    instance_report = validate_canonical_subblueprint_instances(
        parent,
        registry,
        source_path=parent_path,
    )
    if not instance_report.ok:
        raise ProductOwnedSkillLibrarySelectionError(
            "EBA10_PARENT_INSTANCE_VALIDATION_FAILED",
            "; ".join(
                item.format() for item in instance_report.issues[:30]
            ),
        )
    validation = validate_blueprint_authoring_document(
        parent,
        registry,
        source_path=parent_path,
    )
    if not validation.ok:
        raise ProductOwnedSkillLibrarySelectionError(
            "EBA10_PARENT_STANDARD_VALIDATION_FAILED",
            "; ".join(validation.errors[:30]),
        )
    try:
        compile_blueprint_authoring_preview(
            parent,
            registry,
            source_path=parent_path,
        )
    except BlueprintAuthoringCompileError as exc:
        raise ProductOwnedSkillLibrarySelectionError(
            "EBA10_PARENT_STANDARD_HIERARCHICAL_COMPILE_FAILED",
            str(exc),
        ) from exc

    staging = parent_path.with_name(
        parent_path.name + ".koyori-eba10.tmp"
    )
    if staging.exists():
        raise ProductOwnedSkillLibrarySelectionError(
            "EBA10_STAGING_FILE_ALREADY_EXISTS",
            staging.name,
        )
    try:
        verify_current_saved_blueprint_executable_identity(
            parent_path,
            snapshot.parent_identity,
        )
        for ref, identity in snapshot.skill_ref_to_identity.items():
            verify_current_saved_blueprint_executable_identity(
                snapshot.skill_ref_to_path[ref],
                identity,
            )
        save_blueprint_v2(parent, staging)
        reopened = load_blueprint_v2(staging)
        if require_project_uid(reopened) != snapshot.parent_project_uid:
            raise ProductOwnedSkillLibrarySelectionError(
                "EBA10_REOPEN_PROJECT_UID_CHANGED"
            )
        reopen_instances = validate_canonical_subblueprint_instances(
            reopened,
            registry,
            source_path=parent_path,
        )
        if not reopen_instances.ok:
            raise ProductOwnedSkillLibrarySelectionError(
                "EBA10_REOPEN_INSTANCE_VALIDATION_FAILED",
                "; ".join(
                    item.format()
                    for item in reopen_instances.issues[:30]
                ),
            )
        reopen_validation = validate_blueprint_authoring_document(
            reopened,
            registry,
            source_path=parent_path,
        )
        if not reopen_validation.ok:
            raise ProductOwnedSkillLibrarySelectionError(
                "EBA10_REOPEN_STANDARD_VALIDATION_FAILED",
                "; ".join(reopen_validation.errors[:30]),
            )
        try:
            compile_blueprint_authoring_preview(
                reopened,
                registry,
                source_path=parent_path,
            )
        except BlueprintAuthoringCompileError as exc:
            raise ProductOwnedSkillLibrarySelectionError(
                "EBA10_REOPEN_STANDARD_HIERARCHICAL_COMPILE_FAILED",
                str(exc),
            ) from exc
        verify_current_saved_blueprint_executable_identity(
            parent_path,
            snapshot.parent_identity,
        )
        staging.replace(parent_path)
    finally:
        if staging.exists():
            staging.unlink()

    identity_after = capture_saved_blueprint_executable_identity(
        parent_path
    )
    if dict(identity_after) == dict(snapshot.parent_identity):
        raise ProductOwnedSkillLibrarySelectionError(
            "EBA10_EDIT_PRODUCED_NO_PARENT_IDENTITY_CHANGE"
        )

    final_parent = load_blueprint_v2(parent_path)
    final_instances = validate_canonical_subblueprint_instances(
        final_parent,
        registry,
        source_path=parent_path,
    )
    if not final_instances.ok:
        raise ProductOwnedSkillLibrarySelectionError(
            "EBA10_FINAL_INSTANCE_VALIDATION_FAILED",
            "; ".join(
                item.format() for item in final_instances.issues[:30]
            ),
        )
    final_validation = validate_blueprint_authoring_document(
        final_parent,
        registry,
        source_path=parent_path,
    )
    if not final_validation.ok:
        raise ProductOwnedSkillLibrarySelectionError(
            "EBA10_FINAL_STANDARD_VALIDATION_FAILED",
            "; ".join(final_validation.errors[:30]),
        )
    try:
        compile_blueprint_authoring_preview(
            final_parent,
            registry,
            source_path=parent_path,
        )
    except BlueprintAuthoringCompileError as exc:
        raise ProductOwnedSkillLibrarySelectionError(
            "EBA10_FINAL_STANDARD_HIERARCHICAL_COMPILE_FAILED",
            str(exc),
        ) from exc

    projected_after = {
        ref: verify_current_saved_blueprint_executable_identity(
            snapshot.skill_ref_to_path[ref],
            identity,
        )
        for ref, identity in snapshot.skill_ref_to_identity.items()
    }
    selected_unchanged = (
        dict(projected_after[skill_ref]) == dict(selected_identity)
    )
    other_unchanged = all(
        dict(projected_after[ref]) == dict(identity)
        for ref, identity in snapshot.skill_ref_to_identity.items()
        if ref != skill_ref
    )

    summary = ProductOwnedSkillLibrarySelectionResult(
        ok=True,
        patch=patch,
        provider_calls=1,
        elapsed_ms=elapsed_ms,
        applied_edit_count=len(patch["edits"]),
        terminal_reason="PRODUCT_OWNED_SKILL_LIBRARY_SELECTION_PATCH_READY",
    )
    return ProductOwnedSkillLibrarySelectionArtifact(
        snapshot=snapshot,
        identity_after_edit=identity_after,
        result=summary,
        selected_skill_ref=skill_ref,
        created_reference_id=created_reference_id,
        created_instance_id=created_instance_id,
        selected_skill_identity=deepcopy(selected_identity),
        selected_skill_unchanged=selected_unchanged,
        other_projected_skills_unchanged=other_unchanged,
        existing_nodes_unchanged=True,
        existing_instances_unchanged=True,
        existing_definition_refs_unchanged=True,
        new_definition_ref_created=True,
        non_composition_parent_payload_unchanged=True,
        canonical_instance_validation_ok=True,
        standard_validation_ok=True,
        standard_hierarchical_compile_preview_ok=True,
    )


def _runtime_result_summary(result: Any | None) -> dict[str, Any]:
    if result is None:
        return {
            "ok": False,
            "run_state": "",
            "error": "EBA10_CANONICAL_RESULT_MISSING",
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


def execute_product_owned_skill_library_selection_canonically(
    artifact: ProductOwnedSkillLibrarySelectionArtifact,
    *,
    application_service: CanonicalApplicationRunService | None = None,
    requested_run_id: str = "",
    source_surface: str = "product_owned_skill_library_selection_reuse",
    self_check: bool = False,
    skip_wait: bool = True,
) -> ProductOwnedSkillLibrarySelectionReuse:
    if not isinstance(
        artifact,
        ProductOwnedSkillLibrarySelectionArtifact,
    ):
        raise TypeError("EBA10_SKILL_LIBRARY_ARTIFACT_REQUIRED")
    if not artifact.ok:
        raise ProductOwnedSkillLibrarySelectionError(
            "EBA10_SKILL_LIBRARY_ARTIFACT_NOT_ACCEPTED"
        )

    parent_path = Path(
        artifact.snapshot.parent_path
    ).expanduser().resolve(strict=True)
    parent_before = verify_current_saved_blueprint_executable_identity(
        parent_path,
        artifact.identity_after_edit,
    )
    skills_before = tuple(
        (
            ref,
            verify_current_saved_blueprint_executable_identity(
                artifact.snapshot.skill_ref_to_path[ref],
                identity,
            ),
        )
        for ref, identity in sorted(
            artifact.snapshot.skill_ref_to_identity.items()
        )
    )

    service = application_service or CanonicalApplicationRunService()
    ticket = service.reserve(
        CanonicalApplicationRunRequest(
            project_path=parent_path,
            execution_mode=APPLICATION_MODE_DRY_RUN,
            requested_run_id=str(requested_run_id or ""),
            source_surface=str(
                source_surface
                or "product_owned_skill_library_selection_reuse"
            ),
            self_check=bool(self_check),
            skip_wait=bool(skip_wait),
        )
    )
    outcome = service.execute(ticket)

    parent_after = verify_current_saved_blueprint_executable_identity(
        parent_path,
        artifact.identity_after_edit,
    )
    skills_after = tuple(
        (
            ref,
            verify_current_saved_blueprint_executable_identity(
                artifact.snapshot.skill_ref_to_path[ref],
                identity,
            ),
        )
        for ref, identity in sorted(
            artifact.snapshot.skill_ref_to_identity.items()
        )
    )
    receipt = outcome.receipt.to_dict()
    if (
        Path(
            receipt.get("source_blueprint_path", "")
        ).resolve(strict=False)
        != parent_path
    ):
        raise ProductOwnedSkillLibrarySelectionError(
            "EBA10_CANONICAL_RECEIPT_SOURCE_PATH_MISMATCH"
        )

    return ProductOwnedSkillLibrarySelectionReuse(
        artifact=artifact,
        run_id=str(outcome.run_id or ""),
        receipt=receipt,
        result_summary=_runtime_result_summary(outcome.result),
        parent_identity_before_run=parent_before,
        parent_identity_after_run=parent_after,
        projected_skill_identities_before_run=skills_before,
        projected_skill_identities_after_run=skills_after,
        canonical_product_service=bool(outcome.canonical_product_service),
        standard_compiler=bool(
            receipt.get("standard_compiler", False)
        ),
        unique_runner=bool(
            outcome.unique_runner
            and receipt.get("unique_runner", False)
        ),
        second_runner=bool(
            outcome.second_runner
            or receipt.get("second_runner", False)
        ),
        direct_runner_fallback=bool(
            outcome.direct_runner_fallback
        ),
        runner_started=bool(receipt.get("runner_started", False)),
    )


__all__ = [
    "SKILL_LIBRARY_SELECTION_PROJECTION_SCHEMA",
    "SKILL_LIBRARY_SELECTION_PATCH_SCHEMA",
    "SKILL_LIBRARY_SELECTION_RESULT_SCHEMA",
    "SKILL_LIBRARY_SELECTION_REUSE_SCHEMA",
    "SKILL_LIBRARY_SELECTION_CONTRACT",
    "ProductOwnedSkillLibrarySelectionError",
    "LibrarySkillProjection",
    "ProductOwnedSkillLibrarySelectionSnapshot",
    "ProductOwnedSkillLibrarySelectionResult",
    "ProductOwnedSkillLibrarySelectionArtifact",
    "ProductOwnedSkillLibrarySelectionReuse",
    "load_product_owned_skill_library_selection_snapshot",
    "edit_product_owned_skill_library_selection_import",
    "execute_product_owned_skill_library_selection_canonically",
]
