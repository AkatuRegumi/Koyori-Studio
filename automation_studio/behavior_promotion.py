from __future__ import annotations

"""Explicit promotion of eligible learned Behaviors into reusable Blueprint assets.

Phase 13C is deliberately outside the Runner hot path.  It consumes a Phase 13B
``ELIGIBLE`` revision assessment and materializes one *new* normal Saved Blueprint
v2 child definition with a canonical interface plus ProjectCapabilityExport.

Promotion never rewrites the verified source Blueprint, never overwrites an
existing destination, never grants input/side-effect/Runner authority, and never
copies runtime-only authorization/handle state.  The promoted asset remains an
authoring definition: any later execution still goes through the standard
compiler and unique Runner under the consuming parent's normal policy/resources.
"""

from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
import json
import os
import time
from pathlib import Path
from typing import Any, Iterable

from automation_studio.behavior_reliability import (
    RELIABILITY_ELIGIBLE,
    BehaviorReliabilityAssessment,
    BehaviorReliabilityEvaluator,
)
from automation_studio.blueprint_v2 import (
    BlueprintInterfaceBinding,
    BlueprintInterfaceDefinition,
    BlueprintInterfacePort,
    BlueprintV2Project,
    load_blueprint_v2,
    save_blueprint_v2,
)
from automation_studio.canonical_authoring_contract import (
    compile_blueprint_authoring_preview,
    validate_blueprint_definition_document,
)
from automation_studio.canonical_interface_authoring import canonical_interface_revision
from automation_studio.capability_discovery import (
    SOURCE_PROJECT_CAPABILITY,
    build_capability_catalog_snapshot,
)
from automation_studio.nodes import NodeRegistry
from automation_studio.project_capability_authoring import derive_current_capability_export
from automation_studio.learned_capability_manifest import (
    build_promoted_learned_capability_manifest,
    manifest_path_for_blueprint,
    save_learned_capability_manifest,
)


BEHAVIOR_PROMOTION_REQUEST_SCHEMA = "behavior_promotion_request_v0_1"
BEHAVIOR_PROMOTION_RESULT_SCHEMA = "behavior_promotion_result_v0_1"
BEHAVIOR_PROMOTION_METADATA_SCHEMA = "behavior_promotion_metadata_v0_1"
BEHAVIOR_PROMOTION_CONTRACT = (
    "explicit_eligible_revision_exact_verified_source_to_new_normal_saved_blueprint_"
    "canonical_interface_project_capability_export_source_immutable_no_overwrite_"
    "no_runtime_authority_no_reuse_dispatch_no_runner_write_v0_1"
)


class BehaviorPromotionError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        self.code = str(code or "BEHAVIOR_PROMOTION_ERROR")
        self.detail = str(detail or "")
        super().__init__(f"{self.code}: {self.detail}" if self.detail else self.code)


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
        default=str,
    )


def _digest(prefix: str, value: Any, *, length: int = 24) -> str:
    return f"{prefix}.{sha256(_canonical_json(value).encode('utf-8')).hexdigest()[:length]}"


def _file_sha256(path: Path) -> str:
    return "sha256:" + sha256(path.read_bytes()).hexdigest()


def behavior_definition_digest(project: BlueprintV2Project) -> str:
    """Digest the reusable behavior body while excluding promotion wrapper metadata.

    This identity covers executable/editor definition facts that may change behavior
    (graph, resources, settings, composition references/imports, watchers/groups and
    legacy interface), but deliberately excludes the promoted canonical interface,
    ProjectCapabilityExport and promotion/self-authoring metadata wrappers.
    """

    payload = project.to_dict()
    body = {
        key: deepcopy(value)
        for key, value in payload.items()
        if key
        not in {
            "name",
            "meta",
            "blueprint_interface",
            "project_capability_exports",
        }
    }
    return "sha256:" + sha256(_canonical_json(body).encode("utf-8")).hexdigest()


_RUNTIME_ONLY_RESOURCE_KEYS = frozenset(
    {
        "hwnd",
        "window_hwnd",
        "runtime_resolved_hwnd",
        "authorization_id",
        "input_owner",
        "run_id",
        "issued_at_ms",
        "expires_at_ms",
    }
)


def _find_runtime_only_keys(value: Any, *, path: str = "") -> tuple[str, ...]:
    found: list[str] = []
    if isinstance(value, dict):
        for key, child in value.items():
            key_text = str(key)
            child_path = f"{path}.{key_text}" if path else key_text
            if key_text in _RUNTIME_ONLY_RESOURCE_KEYS:
                found.append(child_path)
            found.extend(_find_runtime_only_keys(child, path=child_path))
    elif isinstance(value, (list, tuple)):
        for index, child in enumerate(value):
            child_path = f"{path}[{index}]"
            found.extend(_find_runtime_only_keys(child, path=child_path))
    return tuple(found)


def _assert_authoring_resources_only(project: BlueprintV2Project) -> None:
    violations: list[str] = []
    for resource in project.resources:
        for key_path in _find_runtime_only_keys(resource.value, path=f"resource:{resource.id}"):
            violations.append(key_path)
    if violations:
        raise BehaviorPromotionError(
            "BEHAVIOR_PROMOTION_RUNTIME_AUTHORITY_MATERIAL_PRESENT",
            ", ".join(sorted(set(violations))[:20]),
        )


def _rebase_subblueprint_paths(
    project: BlueprintV2Project,
    *,
    source_path: Path,
    destination_path: Path,
) -> None:
    if source_path.parent == destination_path.parent:
        return
    for reference in project.subblueprints:
        raw = _stable_text(reference.path)
        if not raw:
            continue
        absolute = (source_path.parent / raw).resolve(strict=False)
        try:
            relative = os.path.relpath(absolute, destination_path.parent)
        except ValueError as exc:
            raise BehaviorPromotionError(
                "BEHAVIOR_PROMOTION_SUBBLUEPRINT_REBASE_UNAVAILABLE",
                f"{reference.id}: {absolute}",
            ) from exc
        reference.path = Path(relative).as_posix()


def _port_spec(registry: NodeRegistry, project: BlueprintV2Project, node_id: str, port_id: str, direction: str):
    node = project.node_map().get(node_id)
    if node is None or not registry.has(node.spec):
        return None
    spec = registry.get(node.spec)
    ports = spec.inputs if direction == "input" else spec.outputs
    return next((item for item in ports if item.name == port_id), None)


def _reachable_exec_nodes(project: BlueprintV2Project, start_node_id: str) -> set[str]:
    adjacency: dict[str, list[str]] = {}
    for edge in project.edges:
        if edge.kind != "exec":
            continue
        adjacency.setdefault(str(edge.src_node), []).append(str(edge.dst_node))
    seen: set[str] = set()
    stack = [str(start_node_id)]
    while stack:
        current = stack.pop()
        if current in seen:
            continue
        seen.add(current)
        stack.extend(adjacency.get(current, ()))
    return seen


def _derive_reusable_boundary(
    project: BlueprintV2Project,
    registry: NodeRegistry,
) -> tuple[tuple[str, str], tuple[str, str]]:
    """Derive the canonical invocation and verified-success boundary.

    Canonical Phase 12 seed-backed drafts have one root handoff edge from the
    environment entry marker into the generated goal behavior.  The verified
    success branch ends at one reachable sink node exposing a conventional
    ``success`` exec output.  Fail-closed terminal nodes (for example core.fail)
    expose no continuation and therefore are intentionally not exported.
    """

    root = _stable_text(project.entry_node)
    if not root:
        raise BehaviorPromotionError(
            "BEHAVIOR_PROMOTION_SOURCE_ENTRY_MISSING",
            "verified self-authored source has no root entry_node",
        )
    handoff = [
        edge
        for edge in project.edges
        if edge.kind == "exec" and str(edge.src_node) == root
    ]
    if len(handoff) != 1:
        raise BehaviorPromotionError(
            "BEHAVIOR_PROMOTION_ENTRY_HANDOFF_AMBIGUOUS",
            f"expected exactly one root exec handoff, got {len(handoff)}",
        )
    entry_edge = handoff[0]
    entry_port = _port_spec(
        registry,
        project,
        str(entry_edge.dst_node),
        str(entry_edge.dst_port),
        "input",
    )
    if entry_port is None or str(entry_port.layer) != "exec" or str(entry_port.port_type) != "exec":
        raise BehaviorPromotionError(
            "BEHAVIOR_PROMOTION_ENTRY_ENDPOINT_INVALID",
            f"{entry_edge.dst_node}.{entry_edge.dst_port}",
        )

    reachable = _reachable_exec_nodes(project, str(entry_edge.dst_node))
    outgoing_sources = {
        str(edge.src_node)
        for edge in project.edges
        if edge.kind == "exec" and str(edge.src_node) in reachable
    }
    success_endpoints: list[tuple[str, str]] = []
    for node_id in sorted(reachable):
        if node_id in outgoing_sources:
            continue
        node = project.node_map().get(node_id)
        if node is None or not registry.has(node.spec):
            continue
        spec = registry.get(node.spec)
        success_port = next(
            (
                port
                for port in spec.outputs
                if port.name == "success"
                and str(port.layer) == "exec"
                and str(port.port_type) == "exec"
            ),
            None,
        )
        if success_port is not None:
            success_endpoints.append((node_id, str(success_port.name)))
    if len(success_endpoints) != 1:
        raise BehaviorPromotionError(
            "BEHAVIOR_PROMOTION_SUCCESS_BOUNDARY_AMBIGUOUS",
            f"expected one reachable success sink, got {success_endpoints!r}",
        )
    return (
        (str(entry_edge.dst_node), str(entry_edge.dst_port)),
        success_endpoints[0],
    )


def _default_capability_id(assessment: BehaviorReliabilityAssessment) -> str:
    # LC1: logical capability identity is semantic-scope stable.  A new learned
    # behavior revision must not manufacture a different logical capability ID.
    return _digest(
        "behavior.learned",
        {"learning_scope_id": assessment.learning_scope_id},
        length=24,
    )


@dataclass(frozen=True, slots=True)
class BehaviorPromotionRequest:
    behavior_revision_id: str
    destination_path: Path
    capability_id: str = ""
    display_name: str = ""
    description: str = ""
    explicit_promotion_requested: bool = False
    request_id: str = ""
    schema: str = BEHAVIOR_PROMOTION_REQUEST_SCHEMA
    contract: str = BEHAVIOR_PROMOTION_CONTRACT

    def __post_init__(self) -> None:
        if not _stable_text(self.behavior_revision_id):
            raise BehaviorPromotionError("BEHAVIOR_PROMOTION_REVISION_ID_EMPTY")
        if not Path(self.destination_path).name:
            raise BehaviorPromotionError("BEHAVIOR_PROMOTION_DESTINATION_REQUIRED")
        if not bool(self.explicit_promotion_requested):
            raise BehaviorPromotionError("BEHAVIOR_PROMOTION_EXPLICIT_REQUEST_REQUIRED")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "request_id": self.request_id,
            "behavior_revision_id": self.behavior_revision_id,
            "destination_path": Path(self.destination_path).as_posix(),
            "capability_id": self.capability_id,
            "display_name": self.display_name,
            "description": self.description,
            "explicit_promotion_requested": True,
            "runner_authority": False,
            "input_authority": False,
            "reuse_authority": False,
        }


@dataclass(frozen=True, slots=True)
class BehaviorPromotionResult:
    request_id: str
    behavior_revision_id: str
    learning_scope_id: str
    source_blueprint_path: str
    source_blueprint_sha256: str
    promoted_asset_path: str
    promoted_asset_sha256: str
    capability_id: str
    capability_revision_or_hash: str
    interface_id: str
    interface_revision_or_hash: str
    policy_id: str
    evidence_ids: tuple[str, ...]
    standard_definition_validation_ok: bool
    standard_compile_preview_ok: bool
    capability_discovery_ok: bool
    learned_capability_manifest_path: str = ""
    learned_capability_manifest_sha256: str = ""
    learned_capability_revision: str = ""
    learned_capability_content_hash: str = ""
    schema: str = BEHAVIOR_PROMOTION_RESULT_SCHEMA
    contract: str = BEHAVIOR_PROMOTION_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "request_id": self.request_id,
            "behavior_revision_id": self.behavior_revision_id,
            "learning_scope_id": self.learning_scope_id,
            "source_blueprint_path": self.source_blueprint_path,
            "source_blueprint_sha256": self.source_blueprint_sha256,
            "promoted_asset_path": self.promoted_asset_path,
            "promoted_asset_sha256": self.promoted_asset_sha256,
            "capability_id": self.capability_id,
            "capability_revision_or_hash": self.capability_revision_or_hash,
            "interface_id": self.interface_id,
            "interface_revision_or_hash": self.interface_revision_or_hash,
            "policy_id": self.policy_id,
            "evidence_ids": list(self.evidence_ids),
            "standard_definition_validation_ok": bool(self.standard_definition_validation_ok),
            "standard_compile_preview_ok": bool(self.standard_compile_preview_ok),
            "capability_discovery_ok": bool(self.capability_discovery_ok),
            "learned_capability_manifest_path": self.learned_capability_manifest_path,
            "learned_capability_manifest_sha256": self.learned_capability_manifest_sha256,
            "learned_capability_revision": self.learned_capability_revision,
            "learned_capability_content_hash": self.learned_capability_content_hash,
            "source_mutated": False,
            "destination_overwritten": False,
            "runtime_authority_copied": False,
            "input_authority_granted": False,
            "side_effect_authority_granted": False,
            "runner_authority_granted": False,
            "behavior_reused": False,
        }


class BehaviorPromotionService:
    """Explicit authoring service for one eligible learned Behavior revision."""

    def __init__(self, evaluator: BehaviorReliabilityEvaluator, registry: NodeRegistry) -> None:
        self._evaluator = evaluator
        self._registry = registry

    def promote(
        self,
        request: BehaviorPromotionRequest,
        *,
        current_catalog_revision: str,
    ) -> BehaviorPromotionResult:
        destination = Path(request.destination_path).expanduser().resolve(strict=False)
        if destination.exists():
            raise BehaviorPromotionError(
                "BEHAVIOR_PROMOTION_DESTINATION_ALREADY_EXISTS",
                destination.as_posix(),
            )

        assessment = self._evaluator.assess_revision(
            request.behavior_revision_id,
            current_catalog_revision=_stable_text(current_catalog_revision),
            verify_source_integrity=True,
        )
        if assessment.status != RELIABILITY_ELIGIBLE or not assessment.promotion_eligible:
            raise BehaviorPromotionError(
                "BEHAVIOR_PROMOTION_REVISION_NOT_ELIGIBLE",
                f"status={assessment.status}; reasons={list(assessment.reasons)}",
            )

        source = Path(assessment.source_blueprint_path).expanduser().resolve(strict=False)
        if not source.is_file():
            raise BehaviorPromotionError("BEHAVIOR_PROMOTION_SOURCE_MISSING", source.as_posix())
        source_sha = _file_sha256(source)
        if source_sha != assessment.blueprint_sha256:
            raise BehaviorPromotionError(
                "BEHAVIOR_PROMOTION_SOURCE_HASH_CHANGED",
                f"expected={assessment.blueprint_sha256} actual={source_sha}",
            )
        source_before = source.read_bytes()
        project = load_blueprint_v2(source)
        _assert_authoring_resources_only(project)

        meta = dict(project.meta or {})
        draft_meta = meta.get("self_authoring_draft")
        environment_meta = meta.get("self_authoring_environment_contract")
        if not isinstance(draft_meta, dict) or not isinstance(environment_meta, dict):
            raise BehaviorPromotionError(
                "BEHAVIOR_PROMOTION_SELF_AUTHORING_PROVENANCE_MISSING"
            )
        if _stable_text(draft_meta.get("goal_id")) != assessment.goal_id:
            raise BehaviorPromotionError("BEHAVIOR_PROMOTION_GOAL_PROVENANCE_MISMATCH")
        if _stable_text(environment_meta.get("contract_id")) != assessment.environment_contract_id:
            raise BehaviorPromotionError("BEHAVIOR_PROMOTION_ENVIRONMENT_PROVENANCE_MISMATCH")

        side_effects = environment_meta.get("allowed_side_effect_policies", [])
        if not isinstance(side_effects, list) or len(side_effects) != 1 or not _stable_text(side_effects[0]):
            raise BehaviorPromotionError(
                "BEHAVIOR_PROMOTION_SIDE_EFFECT_POLICY_AMBIGUOUS",
                repr(side_effects),
            )
        side_effect_policy = _stable_text(side_effects[0])

        entry_endpoint, success_endpoint = _derive_reusable_boundary(project, self._registry)
        revision_token = sha256(assessment.behavior_revision_id.encode("utf-8")).hexdigest()[:24]
        interface = BlueprintInterfaceDefinition(
            interface_id=f"interface.learned.{revision_token}",
            definition_document_id=f"definition.learned.{revision_token}",
            revision_or_hash="",
            ports=[
                BlueprintInterfacePort(
                    interface_port_id="invoke",
                    display_name="Invoke",
                    direction="input",
                    edge_kind="exec",
                    port_type="exec",
                    required=True,
                    description="Invoke this promoted verified Behavior.",
                ),
                BlueprintInterfacePort(
                    interface_port_id="completed",
                    display_name="Completed",
                    direction="output",
                    edge_kind="exec",
                    port_type="exec",
                    description="The verified-success branch completed.",
                ),
            ],
            bindings=[
                BlueprintInterfaceBinding(
                    interface_port_id="invoke",
                    internal_node_id=entry_endpoint[0],
                    internal_port_id=entry_endpoint[1],
                ),
                BlueprintInterfaceBinding(
                    interface_port_id="completed",
                    internal_node_id=success_endpoint[0],
                    internal_port_id=success_endpoint[1],
                ),
            ],
            description="Promoted reusable interface derived from an eligible self-authored Behavior revision.",
        )
        interface.revision_or_hash = canonical_interface_revision(interface)
        project.blueprint_interface = interface

        # Relative child paths may need rebasing when the reusable asset is placed
        # in another library directory.  The integrity digest is computed after
        # that semantics-preserving rebase and excludes the promotion wrapper.
        _rebase_subblueprint_paths(project, source_path=source, destination_path=destination)
        source_behavior_definition_digest = behavior_definition_digest(project)

        capability_id = _stable_text(request.capability_id) or _default_capability_id(assessment)
        export = derive_current_capability_export(project, capability_id=capability_id)
        export.display_name = _stable_text(request.display_name) or f"Learned Behavior · {project.name}"
        export.description = _stable_text(request.description) or (
            "Reusable Behavior promoted from terminal verified self-authored learning evidence."
        )
        export.metadata = {
            "schema": BEHAVIOR_PROMOTION_METADATA_SCHEMA,
            "contract": BEHAVIOR_PROMOTION_CONTRACT,
            "capability_tags": [
                "learned_behavior",
                "self_authored_behavior",
                f"learning_scope:{assessment.learning_scope_id}",
            ],
            "role_tags": ["behavior", "learned", "self_authored"],
            "side_effect_policy": side_effect_policy,
            "learning_scope_id": assessment.learning_scope_id,
            "behavior_revision_id": assessment.behavior_revision_id,
            "goal_id": assessment.goal_id,
            "environment_contract_id": assessment.environment_contract_id,
            "source_blueprint_sha256": assessment.blueprint_sha256,
            "source_behavior_definition_digest": source_behavior_definition_digest,
            "source_catalog_revision": assessment.catalog_revision,
            "promotion_policy_id": assessment.policy_id,
            "verified_success_count": assessment.verified_success_count,
            "verified_failure_count": assessment.verified_failure_count,
            "evidence_ids": list(assessment.evidence_ids),
            "runtime_authority_copied": False,
            "input_authority_granted": False,
            "runner_authority_granted": False,
        }
        export.capability_revision_or_hash = "sha256:" + sha256(
            _canonical_json(
                {
                    "behavior_revision_id": assessment.behavior_revision_id,
                    "interface_revision": interface.revision_or_hash,
                    "source_blueprint_sha256": assessment.blueprint_sha256,
                    "source_behavior_definition_digest": source_behavior_definition_digest,
                    "promotion_policy_id": assessment.policy_id,
                }
            ).encode("utf-8")
        ).hexdigest()
        project.project_capability_exports = [export]

        project.meta = dict(project.meta or {})
        project.meta["behavior_promotion"] = {
            "schema": BEHAVIOR_PROMOTION_METADATA_SCHEMA,
            "contract": BEHAVIOR_PROMOTION_CONTRACT,
            "behavior_revision_id": assessment.behavior_revision_id,
            "learning_scope_id": assessment.learning_scope_id,
            "source_blueprint_sha256": assessment.blueprint_sha256,
            "source_behavior_definition_digest": source_behavior_definition_digest,
            "source_catalog_revision": assessment.catalog_revision,
            "promotion_policy_id": assessment.policy_id,
            "evidence_ids": list(assessment.evidence_ids),
            "capability_id": capability_id,
            "capability_revision_or_hash": export.capability_revision_or_hash,
            "source_mutated": False,
            "runtime_authority_copied": False,
            "reuse_authority": False,
        }

        validation = validate_blueprint_definition_document(
            project,
            self._registry,
            source_path=destination,
        )
        if not validation.ok:
            raise BehaviorPromotionError(
                "BEHAVIOR_PROMOTION_STANDARD_VALIDATION_FAILED",
                "; ".join(validation.errors[:30]),
            )
        try:
            compile_blueprint_authoring_preview(
                project,
                self._registry,
                source_path=destination,
            )
        except Exception as exc:
            raise BehaviorPromotionError(
                "BEHAVIOR_PROMOTION_STANDARD_COMPILE_PREVIEW_FAILED",
                str(exc),
            ) from exc

        destination.parent.mkdir(parents=True, exist_ok=True)
        save_blueprint_v2(project, destination)
        try:
            reopened = load_blueprint_v2(destination)
            reopened_validation = validate_blueprint_definition_document(
                reopened,
                self._registry,
                source_path=destination,
            )
            if not reopened_validation.ok:
                raise BehaviorPromotionError(
                    "BEHAVIOR_PROMOTION_REOPEN_VALIDATION_FAILED",
                    "; ".join(reopened_validation.errors[:30]),
                )
            catalog = build_capability_catalog_snapshot(
                self._registry,
                blueprint_paths=[destination],
            )
            matches = [
                item
                for item in catalog.descriptors
                if item.source_kind == SOURCE_PROJECT_CAPABILITY
                and item.capability_id == capability_id
                and item.revision_or_hash == export.capability_revision_or_hash
            ]
            if len(matches) != 1:
                raise BehaviorPromotionError(
                    "BEHAVIOR_PROMOTION_CAPABILITY_DISCOVERY_FAILED",
                    f"matches={len(matches)}",
                )
        except Exception:
            try:
                destination.unlink(missing_ok=True)
            finally:
                raise

        if source.read_bytes() != source_before:
            destination.unlink(missing_ok=True)
            raise BehaviorPromotionError("BEHAVIOR_PROMOTION_SOURCE_MUTATED")

        promoted_sha = _file_sha256(destination)
        manifest_path = manifest_path_for_blueprint(destination)
        try:
            manifest = build_promoted_learned_capability_manifest(
                project=reopened,
                blueprint_path=destination,
                capability_id=capability_id,
                behavior_revision_id=assessment.behavior_revision_id,
                learning_scope_id=assessment.learning_scope_id,
                goal_id=assessment.goal_id,
                environment_contract=environment_meta,
                source_blueprint_sha256=assessment.blueprint_sha256,
                source_behavior_definition_digest=source_behavior_definition_digest,
                source_catalog_revision=assessment.catalog_revision,
                promotion_policy_id=assessment.policy_id,
                evidence_ids=assessment.evidence_ids,
                created_at_ms=int(time.time() * 1000),
            )
            save_learned_capability_manifest(manifest, manifest_path)
            manifest_sha = _file_sha256(manifest_path)
        except Exception:
            try:
                manifest_path.unlink(missing_ok=True)
                destination.unlink(missing_ok=True)
            finally:
                raise

        return BehaviorPromotionResult(
            request_id=_stable_text(request.request_id),
            behavior_revision_id=assessment.behavior_revision_id,
            learning_scope_id=assessment.learning_scope_id,
            source_blueprint_path=source.as_posix(),
            source_blueprint_sha256=source_sha,
            promoted_asset_path=destination.as_posix(),
            promoted_asset_sha256=promoted_sha,
            capability_id=capability_id,
            capability_revision_or_hash=export.capability_revision_or_hash,
            interface_id=interface.interface_id,
            interface_revision_or_hash=interface.revision_or_hash,
            policy_id=assessment.policy_id,
            evidence_ids=assessment.evidence_ids,
            standard_definition_validation_ok=True,
            standard_compile_preview_ok=True,
            capability_discovery_ok=True,
            learned_capability_manifest_path=manifest_path.as_posix(),
            learned_capability_manifest_sha256=manifest_sha,
            learned_capability_revision=manifest.revision,
            learned_capability_content_hash=manifest.content_hash,
        )


__all__ = [
    "BEHAVIOR_PROMOTION_REQUEST_SCHEMA",
    "BEHAVIOR_PROMOTION_RESULT_SCHEMA",
    "BEHAVIOR_PROMOTION_METADATA_SCHEMA",
    "BEHAVIOR_PROMOTION_CONTRACT",
    "behavior_definition_digest",
    "BehaviorPromotionError",
    "BehaviorPromotionRequest",
    "BehaviorPromotionResult",
    "BehaviorPromotionService",
]
