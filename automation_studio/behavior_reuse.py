from __future__ import annotations

"""Reuse-first authoring for promoted self-authored Behavior assets.

Phase 13D remains an authoring service.  It consumes an already-admitted typed
EnvironmentGoalRequest plus an explicit environment seed and an explicit set of
promoted learned-Behavior Blueprint paths.  Compatible learned assets are
selected only through the existing Phase 12B capability catalog and canonical
ProjectCapability metadata.  The result is another normal Saved Blueprint v2
parent composed through Phase 12C; execution still belongs exclusively to the
standard compiler and unique Runner.

When no *single* compatible learned asset exists, this module falls back to the
sealed Phase 12 self-authoring service.  Stale, mutated, wrong-environment and
ambiguous learned assets are never silently executed.
"""

from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
from typing import Any, Iterable

from automation_studio.behavior_learning import behavior_learning_scope_id
from automation_studio.behavior_promotion import (
    BEHAVIOR_PROMOTION_CONTRACT,
    BEHAVIOR_PROMOTION_METADATA_SCHEMA,
    behavior_definition_digest,
)
from automation_studio.blueprint_draft_authoring import (
    BlueprintDraftEdgeSpec,
    BlueprintDraftObjectSpec,
    BlueprintDraftRecipe,
    MaterializedBlueprintDraft,
    load_blueprint_draft_seed,
    materialize_blueprint_draft,
    save_materialized_blueprint_draft,
)
from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.capability_discovery import (
    SOURCE_NODE_SPEC,
    SOURCE_PROJECT_CAPABILITY,
    CapabilityCatalogSnapshot,
    CapabilityDescriptor,
    CapabilityDiscoveryResult,
    CapabilityGap,
    CapabilityMatch,
    CapabilityQuery,
    CapabilityRequirement,
    CompositionProposal,
    build_capability_catalog_snapshot,
    discover_capabilities,
    propose_composition,
)
from automation_studio.environment_goal_contract import canonicalize_environment_goal_request
from automation_studio.nodes import NodeRegistry
from automation_studio.learned_capability_manifest import (
    LearnedCapabilityManifestError,
    load_manifest_for_blueprint,
    validate_manifest_blueprint_integrity,
)
from automation_studio.learned_capability_registry import (
    LearnedCapabilityRegistryError,
    LearnedCapabilityRegistryQuery,
    infer_registry_repository_for_asset_paths,
)
from automation_studio.self_authoring_behavior import (
    SelfAuthoringBehaviorDraftResult,
    SelfAuthoringEnvironmentContract,
    compose_self_authored_behavior,
    validate_goal_against_self_authoring_seed,
)


BEHAVIOR_REUSE_DECISION_SCHEMA = "behavior_reuse_decision_v0_1"
BEHAVIOR_REUSE_RESULT_SCHEMA = "behavior_reuse_draft_result_v0_1"
BEHAVIOR_REUSE_METADATA_SCHEMA = "behavior_reuse_metadata_v0_1"
BEHAVIOR_REUSE_CONTRACT = (
    "admitted_semantic_goal_plus_environment_scope_to_explicit_promoted_project_capability_"
    "reuse_first_exact_provenance_current_atomic_catalog_integrity_checked_single_match_"
    "normal_blueprintv2_parent_phase12c_composition_or_sealed_self_authoring_fallback_"
    "no_runtime_authority_no_direct_input_no_runner_no_asset_mutation_v0_1"
)

REUSE_MODE_LEARNED = "learned_behavior_reuse"
REUSE_MODE_SELF_AUTHORING = "self_authoring_fallback"


class BehaviorReuseError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        self.code = str(code or "BEHAVIOR_REUSE_ERROR")
        self.detail = str(detail or "")
        super().__init__(f"{self.code}: {self.detail}" if self.detail else self.code)


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False, default=str)


def _digest(prefix: str, value: Any, *, length: int = 24) -> str:
    return f"{prefix}.{sha256(_canonical_json(value).encode('utf-8')).hexdigest()[:length]}"


@dataclass(frozen=True, slots=True)
class BehaviorReuseCandidateRejection:
    descriptor_id: str
    capability_id: str
    code: str
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "descriptor_id": self.descriptor_id,
            "capability_id": self.capability_id,
            "code": self.code,
            "detail": self.detail,
        }


@dataclass(frozen=True, slots=True)
class BehaviorReuseDecision:
    goal_id: str
    environment_contract_id: str
    learning_scope_id: str
    current_atomic_catalog_revision: str
    catalog: CapabilityCatalogSnapshot
    query: CapabilityQuery
    discovery: CapabilityDiscoveryResult
    selected_match: CapabilityMatch | None
    selected_descriptor: CapabilityDescriptor | None
    selected_behavior_revision_id: str = ""
    selected_source_blueprint_sha256: str = ""
    selected_behavior_definition_digest: str = ""
    rejections: tuple[BehaviorReuseCandidateRejection, ...] = ()
    reason: str = ""
    schema: str = BEHAVIOR_REUSE_DECISION_SCHEMA
    contract: str = BEHAVIOR_REUSE_CONTRACT

    @property
    def reusable(self) -> bool:
        return self.selected_match is not None and self.selected_descriptor is not None

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "goal_id": self.goal_id,
            "environment_contract_id": self.environment_contract_id,
            "learning_scope_id": self.learning_scope_id,
            "current_atomic_catalog_revision": self.current_atomic_catalog_revision,
            "catalog_revision": self.catalog.catalog_revision,
            "query": self.query.to_dict(),
            "discovery": self.discovery.to_dict(),
            "reusable": self.reusable,
            "reason": self.reason,
            "selected_match": self.selected_match.to_dict() if self.selected_match is not None else {},
            "selected_descriptor": self.selected_descriptor.to_dict() if self.selected_descriptor is not None else {},
            "selected_behavior_revision_id": self.selected_behavior_revision_id,
            "selected_source_blueprint_sha256": self.selected_source_blueprint_sha256,
            "selected_behavior_definition_digest": self.selected_behavior_definition_digest,
            "rejections": [item.to_dict() for item in self.rejections],
            "runtime_plan_generated": False,
            "runner_created": False,
            "input_authority": False,
            "asset_mutated": False,
        }


@dataclass(slots=True)
class BehaviorReuseDraftResult:
    mode: str
    decision: BehaviorReuseDecision
    saved_path: Path
    selected_capability_id: str = ""
    selected_behavior_revision_id: str = ""
    proposal: CompositionProposal | None = None
    recipe: BlueprintDraftRecipe | None = None
    draft: MaterializedBlueprintDraft | None = None
    fallback: SelfAuthoringBehaviorDraftResult | None = None
    schema: str = BEHAVIOR_REUSE_RESULT_SCHEMA
    contract: str = BEHAVIOR_REUSE_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "mode": self.mode,
            "decision": self.decision.to_dict(),
            "saved_path": self.saved_path.as_posix(),
            "selected_capability_id": self.selected_capability_id,
            "selected_behavior_revision_id": self.selected_behavior_revision_id,
            "proposal": self.proposal.to_dict() if self.proposal is not None else {},
            "recipe": self.recipe.to_dict() if self.recipe is not None else {},
            "draft": self.draft.to_dict() if self.draft is not None else {},
            "fallback": self.fallback.to_dict() if self.fallback is not None else {},
            "learned_behavior_reused": self.mode == REUSE_MODE_LEARNED,
            "self_authoring_fallback": self.mode == REUSE_MODE_SELF_AUTHORING,
            "runtime_plan_generated": False,
            "runner_created": False,
            "direct_input": False,
            "side_effect_authority_granted": False,
            "strategy_memory_write": False,
            "promotion_performed": False,
        }


def _promoted_metadata(descriptor: CapabilityDescriptor) -> tuple[dict[str, Any], Any]:
    path = Path(descriptor.source_path).expanduser().resolve(strict=False)
    manifest = load_manifest_for_blueprint(path)
    if manifest is not None:
        if manifest.capability_id != descriptor.capability_id:
            raise BehaviorReuseError("BEHAVIOR_REUSE_MANIFEST_CAPABILITY_MISMATCH", descriptor.capability_id)
        if manifest.executable_blueprint_ref.capability_export_revision != descriptor.revision_or_hash:
            raise BehaviorReuseError("BEHAVIOR_REUSE_MANIFEST_EXPORT_REVISION_MISMATCH", descriptor.capability_id)
    # Keep the sealed Phase13D rejection precedence: exact promotion metadata and
    # behavior-body checks run before LC1's stronger exact-Blueprint manifest hash
    # check, so existing root-cause diagnostics are not masked by a generic hash
    # mismatch after a deliberate mutation test.
    project = load_blueprint_v2(path)
    exports = [
        item
        for item in project.project_capability_exports
        if bool(item.enabled) and _stable_text(item.capability_id) == descriptor.capability_id
    ]
    if len(exports) != 1:
        raise BehaviorReuseError("BEHAVIOR_REUSE_PROMOTED_EXPORT_AMBIGUOUS", f"{descriptor.capability_id}: {len(exports)}")
    export = exports[0]
    metadata = dict(export.metadata or {})
    if _stable_text(metadata.get("schema")) != BEHAVIOR_PROMOTION_METADATA_SCHEMA:
        raise BehaviorReuseError("BEHAVIOR_REUSE_PROMOTION_METADATA_SCHEMA_MISMATCH", descriptor.capability_id)
    if _stable_text(metadata.get("contract")) != BEHAVIOR_PROMOTION_CONTRACT:
        raise BehaviorReuseError("BEHAVIOR_REUSE_PROMOTION_CONTRACT_MISMATCH", descriptor.capability_id)
    promotion_meta = dict(project.meta.get("behavior_promotion", {}) or {})
    if _stable_text(promotion_meta.get("schema")) != BEHAVIOR_PROMOTION_METADATA_SCHEMA:
        raise BehaviorReuseError("BEHAVIOR_REUSE_PROMOTION_PROJECT_METADATA_MISSING", descriptor.capability_id)
    return metadata, project


def _candidate_rejection(
    descriptor: CapabilityDescriptor,
    *,
    goal_id: str,
    environment_contract_id: str,
    learning_scope_id: str,
    current_atomic_catalog_revision: str,
) -> BehaviorReuseCandidateRejection | tuple[dict[str, Any], Any]:
    try:
        metadata, project = _promoted_metadata(descriptor)
    except BehaviorReuseError as exc:
        return BehaviorReuseCandidateRejection(descriptor.descriptor_id, descriptor.capability_id, exc.code, exc.detail)

    exact_checks = (
        ("BEHAVIOR_REUSE_SCOPE_MISMATCH", _stable_text(metadata.get("learning_scope_id")), learning_scope_id),
        ("BEHAVIOR_REUSE_GOAL_MISMATCH", _stable_text(metadata.get("goal_id")), goal_id),
        ("BEHAVIOR_REUSE_ENVIRONMENT_MISMATCH", _stable_text(metadata.get("environment_contract_id")), environment_contract_id),
        (
            "BEHAVIOR_REUSE_ATOMIC_CATALOG_STALE",
            _stable_text(metadata.get("source_catalog_revision")),
            current_atomic_catalog_revision,
        ),
    )
    for code, actual, expected in exact_checks:
        if not actual or actual != expected:
            return BehaviorReuseCandidateRejection(
                descriptor.descriptor_id,
                descriptor.capability_id,
                code,
                f"expected={expected!r} actual={actual!r}",
            )

    expected_digest = _stable_text(metadata.get("source_behavior_definition_digest"))
    if not expected_digest:
        return BehaviorReuseCandidateRejection(
            descriptor.descriptor_id,
            descriptor.capability_id,
            "BEHAVIOR_REUSE_DEFINITION_DIGEST_MISSING",
            "promotion predates reusable behavior body integrity contract",
        )
    actual_digest = behavior_definition_digest(project)
    if actual_digest != expected_digest:
        return BehaviorReuseCandidateRejection(
            descriptor.descriptor_id,
            descriptor.capability_id,
            "BEHAVIOR_REUSE_PROMOTED_ASSET_MUTATED",
            f"expected={expected_digest} actual={actual_digest}",
        )

    behavior_revision_id = _stable_text(metadata.get("behavior_revision_id"))
    source_sha = _stable_text(metadata.get("source_blueprint_sha256"))
    if not behavior_revision_id or not source_sha:
        return BehaviorReuseCandidateRejection(
            descriptor.descriptor_id,
            descriptor.capability_id,
            "BEHAVIOR_REUSE_PROMOTION_PROVENANCE_INCOMPLETE",
        )

    manifest = load_manifest_for_blueprint(descriptor.source_path)
    if manifest is not None:
        provenance = dict(manifest.provenance or {})
        provenance_checks = (
            ("BEHAVIOR_REUSE_MANIFEST_BEHAVIOR_REVISION_MISMATCH", provenance.get("behavior_revision_id"), behavior_revision_id),
            ("BEHAVIOR_REUSE_MANIFEST_SCOPE_MISMATCH", provenance.get("learning_scope_id"), metadata.get("learning_scope_id")),
            ("BEHAVIOR_REUSE_MANIFEST_SOURCE_HASH_MISMATCH", provenance.get("source_blueprint_sha256"), source_sha),
        )
        for code, manifest_value, blueprint_value in provenance_checks:
            if _stable_text(manifest_value) != _stable_text(blueprint_value):
                return BehaviorReuseCandidateRejection(descriptor.descriptor_id, descriptor.capability_id, code)
        try:
            validate_manifest_blueprint_integrity(manifest, descriptor.source_path, load_project=False)
        except LearnedCapabilityManifestError as exc:
            return BehaviorReuseCandidateRejection(
                descriptor.descriptor_id,
                descriptor.capability_id,
                "BEHAVIOR_REUSE_MANIFEST_INTEGRITY_FAILED",
                str(exc),
            )
    return metadata, project



def _manifest_candidate_precheck(
    descriptor: CapabilityDescriptor,
    *,
    goal_id: str,
    goal_intent: str,
    environment_contract_id: str,
    learning_scope_id: str,
    current_atomic_catalog_revision: str,
) -> BehaviorReuseCandidateRejection | dict[str, Any] | None:
    """Reject/accept manifest-backed candidates without parsing Blueprint bodies.

    A ``None`` return means this is a legacy/non-manifest asset and must use the
    sealed Phase13D Blueprint-body validation path.  A dict return is only a
    metadata precheck; the one finally selected candidate is still materialized
    through ``_candidate_rejection`` and exact Blueprint integrity checks.
    """
    manifest = load_manifest_for_blueprint(descriptor.source_path)
    if manifest is None:
        return None
    if manifest.capability_id != descriptor.capability_id:
        return BehaviorReuseCandidateRejection(
            descriptor.descriptor_id, descriptor.capability_id, "BEHAVIOR_REUSE_MANIFEST_CAPABILITY_MISMATCH"
        )
    if manifest.executable_blueprint_ref.capability_export_revision != descriptor.revision_or_hash:
        return BehaviorReuseCandidateRejection(
            descriptor.descriptor_id, descriptor.capability_id, "BEHAVIOR_REUSE_MANIFEST_EXPORT_REVISION_MISMATCH"
        )
    applicability = dict(manifest.applicability or {})
    intent_signature = dict(manifest.intent_signature or {})
    provenance = dict(manifest.provenance or {})
    exact_checks = (
        ("BEHAVIOR_REUSE_SCOPE_MISMATCH", applicability.get("learning_scope_id"), learning_scope_id),
        ("BEHAVIOR_REUSE_GOAL_MISMATCH", intent_signature.get("goal_id"), goal_id),
        ("BEHAVIOR_REUSE_ENVIRONMENT_MISMATCH", applicability.get("environment_contract_id"), environment_contract_id),
        ("BEHAVIOR_REUSE_ATOMIC_CATALOG_STALE", provenance.get("source_catalog_revision"), current_atomic_catalog_revision),
    )
    for code, actual, expected in exact_checks:
        if _stable_text(actual) != _stable_text(expected):
            return BehaviorReuseCandidateRejection(
                descriptor.descriptor_id, descriptor.capability_id, code, f"expected={expected!r} actual={actual!r}"
            )
    allowed_intents = {_stable_text(item) for item in list(applicability.get("allowed_goal_intents", []) or [])}
    if _stable_text(goal_intent) and _stable_text(goal_intent) not in allowed_intents:
        return BehaviorReuseCandidateRejection(
            descriptor.descriptor_id, descriptor.capability_id, "BEHAVIOR_REUSE_INTENT_MISMATCH", _stable_text(goal_intent)
        )
    if manifest.admission_state not in {"promoted", "approved"}:
        return BehaviorReuseCandidateRejection(
            descriptor.descriptor_id, descriptor.capability_id, "BEHAVIOR_REUSE_MANIFEST_NOT_ADMITTED", manifest.admission_state
        )
    return {
        "behavior_revision_id": _stable_text(provenance.get("behavior_revision_id")),
        "source_blueprint_sha256": _stable_text(provenance.get("source_blueprint_sha256")),
        "source_behavior_definition_digest": _stable_text(provenance.get("source_behavior_definition_digest")),
        "manifest_prechecked": True,
    }


def _registry_filtered_paths(
    learned_behavior_paths: Iterable[str | Path],
    *,
    goal: dict[str, Any],
    goal_id: str,
    environment_contract_id: str,
    learning_scope_id: str,
    current_atomic_catalog_revision: str,
) -> tuple[Path, ...]:
    normalized = tuple(Path(item).expanduser().resolve(strict=False) for item in learned_behavior_paths)
    repository = infer_registry_repository_for_asset_paths(normalized)
    if repository is None:
        return normalized
    try:
        repository.ensure_for_explicit_paths(normalized)
        result = repository.query(
            LearnedCapabilityRegistryQuery.create(
                _digest(
                    "behavior_reuse_registry_query",
                    {
                        "goal_id": goal_id,
                        "intent": _stable_text(goal.get("intent")),
                        "environment_contract_id": environment_contract_id,
                        "learning_scope_id": learning_scope_id,
                        "atomic_catalog_revision": current_atomic_catalog_revision,
                        "side_effect_policy": _stable_text(goal.get("side_effect_policy")),
                    },
                ),
                required_semantic_tags=["learned_behavior", f"learning_scope:{learning_scope_id}"],
                allowed_side_effect_policies=[_stable_text(goal.get("side_effect_policy"))],
                required_input_signatures=["input:exec:exec"],
                required_output_signatures=["output:exec:exec"],
                required_applicability={
                    "learning_scope_id": learning_scope_id,
                    "environment_contract_id": environment_contract_id,
                    "allowed_goal_intents": [_stable_text(goal.get("intent"))],
                },
                required_intent_signature={"goal_id": goal_id},
                required_provenance={"source_catalog_revision": current_atomic_catalog_revision},
                allowed_admission_states=["promoted", "approved"],
                max_results=32,
            ),
            ensure_current=False,
        )
    except LearnedCapabilityRegistryError as exc:
        raise BehaviorReuseError("BEHAVIOR_REUSE_LEARNED_CAPABILITY_REGISTRY_BLOCKED", str(exc)) from exc

    allowed_input = set(normalized)
    selected_paths: list[Path] = []
    for match in result.matches:
        path = repository.resolve_blueprint_path(match.entry)
        if path in allowed_input:
            selected_paths.append(path)
    for relative in result.legacy_unindexed_paths:
        legacy = (repository.root / relative).resolve(strict=False)
        if legacy in allowed_input and legacy.is_file():
            selected_paths.append(legacy)
    # Preserve deterministic explicit-input semantics and never broaden beyond the
    # paths supplied by the caller.
    return tuple(sorted(set(selected_paths), key=lambda item: item.as_posix().casefold()))

def resolve_learned_behavior_reuse(
    admitted_goal_request: dict[str, Any],
    registry: NodeRegistry,
    *,
    seed_blueprint_path: str | Path,
    learned_behavior_paths: Iterable[str | Path],
) -> BehaviorReuseDecision:
    canonical_goal = canonicalize_environment_goal_request(admitted_goal_request)
    if canonical_goal != admitted_goal_request:
        raise BehaviorReuseError(
            "BEHAVIOR_REUSE_GOAL_NOT_CANONICAL",
            "learned reuse requires the exact admitted canonical EnvironmentGoalRequest",
        )
    goal = deepcopy(dict(canonical_goal))
    seed = load_blueprint_draft_seed(seed_blueprint_path, registry)
    environment = SelfAuthoringEnvironmentContract.from_seed_project(seed.project)
    validate_goal_against_self_authoring_seed(goal, environment, seed.project)

    goal_id = _stable_text(goal.get("goal_id"))
    learning_scope = behavior_learning_scope_id(goal_id, environment.contract_id)
    atomic_catalog = build_capability_catalog_snapshot(registry)
    filtered_learned_paths = _registry_filtered_paths(
        learned_behavior_paths,
        goal=goal,
        goal_id=goal_id,
        environment_contract_id=environment.contract_id,
        learning_scope_id=learning_scope,
        current_atomic_catalog_revision=atomic_catalog.catalog_revision,
    )
    catalog = build_capability_catalog_snapshot(registry, blueprint_paths=filtered_learned_paths)
    query = CapabilityQuery(
        query_id=_digest(
            "behavior_reuse_query",
            {
                "goal_id": goal_id,
                "environment_contract_id": environment.contract_id,
                "learning_scope_id": learning_scope,
                "atomic_catalog_revision": atomic_catalog.catalog_revision,
            },
        ),
        goal_id=goal_id,
        requirements=(
            CapabilityRequirement.create(
                "start",
                capability_id="core.start",
                accepted_source_kinds=[SOURCE_NODE_SPEC],
                require_runtime_mapping=True,
            ),
            CapabilityRequirement.create(
                "learned",
                required_tags=["learned_behavior", f"learning_scope:{learning_scope}"],
                accepted_source_kinds=[SOURCE_PROJECT_CAPABILITY],
                required_input_signatures=["input:exec:exec"],
                required_output_signatures=["output:exec:exec"],
                allowed_side_effect_policies=[_stable_text(goal.get("side_effect_policy"))],
                require_declared_side_effect=True,
                require_runtime_mapping=True,
            ),
        ),
        max_matches_per_requirement=32,
    )
    discovery = discover_capabilities(query, catalog)
    descriptors = {item.descriptor_id: item for item in catalog.descriptors}
    accepted_prechecked: list[tuple[CapabilityMatch, CapabilityDescriptor, dict[str, Any] | None]] = []
    rejections: list[BehaviorReuseCandidateRejection] = []
    for match in discovery.matches_for("learned"):
        descriptor = descriptors.get(match.descriptor_id)
        if descriptor is None:
            continue
        prechecked = _manifest_candidate_precheck(
            descriptor,
            goal_id=goal_id,
            goal_intent=_stable_text(goal.get("intent")),
            environment_contract_id=environment.contract_id,
            learning_scope_id=learning_scope,
            current_atomic_catalog_revision=atomic_catalog.catalog_revision,
        )
        if isinstance(prechecked, BehaviorReuseCandidateRejection):
            rejections.append(prechecked)
            continue
        if prechecked is None:
            # Legacy assets have no Manifest metadata index; preserve their sealed
            # exact Blueprint-body validation semantics.
            candidate = _candidate_rejection(
                descriptor,
                goal_id=goal_id,
                environment_contract_id=environment.contract_id,
                learning_scope_id=learning_scope,
                current_atomic_catalog_revision=atomic_catalog.catalog_revision,
            )
            if isinstance(candidate, BehaviorReuseCandidateRejection):
                rejections.append(candidate)
                continue
            metadata, _project = candidate
            accepted_prechecked.append((match, descriptor, metadata))
        else:
            accepted_prechecked.append((match, descriptor, prechecked))

    accepted: list[tuple[CapabilityMatch, CapabilityDescriptor, dict[str, Any]]] = []
    if len(accepted_prechecked) == 1:
        match, descriptor, metadata = accepted_prechecked[0]
        if metadata is not None and bool(metadata.get("manifest_prechecked", False)):
            # LC2 lazy materialization: only the single finally selected manifest-
            # indexed candidate parses its Blueprint body.
            candidate = _candidate_rejection(
                descriptor,
                goal_id=goal_id,
                environment_contract_id=environment.contract_id,
                learning_scope_id=learning_scope,
                current_atomic_catalog_revision=atomic_catalog.catalog_revision,
            )
            if isinstance(candidate, BehaviorReuseCandidateRejection):
                rejections.append(candidate)
            else:
                full_metadata, _project = candidate
                accepted.append((match, descriptor, full_metadata))
        else:
            accepted.append((match, descriptor, metadata or {}))
    elif len(accepted_prechecked) > 1:
        # Ambiguity is decided from Manifest/registry metadata.  Do not parse every
        # candidate Blueprint merely to rediscover that no unique choice exists.
        accepted = [(match, descriptor, metadata or {}) for match, descriptor, metadata in accepted_prechecked]

    selected_match: CapabilityMatch | None = None
    selected_descriptor: CapabilityDescriptor | None = None
    selected_revision = ""
    selected_source_sha = ""
    selected_definition_digest = ""
    if len(accepted) == 1:
        selected_match, selected_descriptor, metadata = accepted[0]
        selected_revision = _stable_text(metadata.get("behavior_revision_id"))
        selected_source_sha = _stable_text(metadata.get("source_blueprint_sha256"))
        selected_definition_digest = _stable_text(metadata.get("source_behavior_definition_digest"))
        reason = "single_compatible_promoted_behavior"
    elif len(accepted) > 1:
        reason = "multiple_compatible_promoted_behaviors_fail_closed"
        for match, descriptor, _metadata in accepted:
            rejections.append(
                BehaviorReuseCandidateRejection(
                    descriptor.descriptor_id,
                    descriptor.capability_id,
                    "BEHAVIOR_REUSE_COMPATIBLE_CANDIDATE_AMBIGUOUS",
                    "multiple exact compatible learned behaviors require a future explicit ranking policy",
                )
            )
    else:
        reason = "no_compatible_promoted_behavior"

    return BehaviorReuseDecision(
        goal_id=goal_id,
        environment_contract_id=environment.contract_id,
        learning_scope_id=learning_scope,
        current_atomic_catalog_revision=atomic_catalog.catalog_revision,
        catalog=catalog,
        query=query,
        discovery=discovery,
        selected_match=selected_match,
        selected_descriptor=selected_descriptor,
        selected_behavior_revision_id=selected_revision,
        selected_source_blueprint_sha256=selected_source_sha,
        selected_behavior_definition_digest=selected_definition_digest,
        rejections=tuple(rejections),
        reason=reason,
    )


def compose_reused_or_self_authored_behavior(
    admitted_goal_request: dict[str, Any],
    registry: NodeRegistry,
    *,
    seed_blueprint_path: str | Path,
    learned_behavior_paths: Iterable[str | Path],
    target_path: str | Path,
) -> BehaviorReuseDraftResult:
    decision = resolve_learned_behavior_reuse(
        admitted_goal_request,
        registry,
        seed_blueprint_path=seed_blueprint_path,
        learned_behavior_paths=learned_behavior_paths,
    )
    if not decision.reusable:
        fallback = compose_self_authored_behavior(
            admitted_goal_request,
            registry,
            seed_blueprint_path=seed_blueprint_path,
            target_path=target_path,
        )
        return BehaviorReuseDraftResult(
            mode=REUSE_MODE_SELF_AUTHORING,
            decision=decision,
            saved_path=fallback.saved_path,
            fallback=fallback,
        )

    selected = decision.selected_descriptor
    assert selected is not None
    selected_match = decision.selected_match
    assert selected_match is not None

    # Keep the ordinary Phase 12B proposal boundary: one normal platform start
    # plus one exact selected ProjectCapability.  No learned asset is directly
    # executed by this authoring service.
    filtered_matches = tuple(
        item
        for item in decision.discovery.matches
        if item.requirement_id == "start" or item.descriptor_id == selected_match.descriptor_id
    )
    filtered_gaps = tuple(item for item in decision.discovery.gaps if item.requirement_id != "learned")
    filtered_discovery = CapabilityDiscoveryResult(
        query_id=decision.discovery.query_id,
        catalog_revision=decision.discovery.catalog_revision,
        matches=filtered_matches,
        gaps=filtered_gaps,
    )
    proposal = propose_composition(decision.query, decision.catalog, discovery=filtered_discovery)
    if not proposal.ready_for_blueprint_draft:
        first_gap: CapabilityGap | None = proposal.gaps[0] if proposal.gaps else None
        raise BehaviorReuseError(
            first_gap.code if first_gap is not None else "BEHAVIOR_REUSE_COMPOSITION_PROPOSAL_INCOMPLETE",
            first_gap.detail if first_gap is not None else _canonical_json(proposal.to_dict()),
        )

    recipe = BlueprintDraftRecipe(
        recipe_id=_digest(
            "behavior_reuse_recipe",
            {
                "goal_id": decision.goal_id,
                "learning_scope_id": decision.learning_scope_id,
                "capability_id": selected.capability_id,
                "capability_revision": selected.revision_or_hash,
                "behavior_revision_id": decision.selected_behavior_revision_id,
            },
        ),
        project_name=f"Learned reuse · {decision.goal_id[-8:]}",
        entry_requirement_id="start",
        objects=(
            BlueprintDraftObjectSpec.create("start", "reuse_start", title="Reuse Start", x=-260, y=0),
            BlueprintDraftObjectSpec.create("learned", "learned_behavior", title=selected.display_name or "Learned Behavior", x=100, y=0),
        ),
        edges=(
            BlueprintDraftEdgeSpec(
                "reuse_e_start_learned",
                "exec",
                "start",
                "success",
                "learned",
                "invoke",
            ),
        ),
    )
    draft = materialize_blueprint_draft(
        proposal,
        decision.catalog,
        recipe,
        registry,
        target_path=target_path,
    )
    draft.project.meta = dict(draft.project.meta or {})
    draft.project.meta["behavior_reuse"] = {
        "schema": BEHAVIOR_REUSE_METADATA_SCHEMA,
        "contract": BEHAVIOR_REUSE_CONTRACT,
        "mode": REUSE_MODE_LEARNED,
        "goal_id": decision.goal_id,
        "environment_contract_id": decision.environment_contract_id,
        "learning_scope_id": decision.learning_scope_id,
        "selected_capability_id": selected.capability_id,
        "selected_capability_revision_or_hash": selected.revision_or_hash,
        "selected_behavior_revision_id": decision.selected_behavior_revision_id,
        "selected_source_blueprint_sha256": decision.selected_source_blueprint_sha256,
        "selected_behavior_definition_digest": decision.selected_behavior_definition_digest,
        "current_atomic_catalog_revision": decision.current_atomic_catalog_revision,
        "self_authoring_fallback_used": False,
        "runtime_authority": False,
        "input_authority": False,
    }
    saved_path = save_materialized_blueprint_draft(draft, registry)
    return BehaviorReuseDraftResult(
        mode=REUSE_MODE_LEARNED,
        decision=decision,
        saved_path=saved_path,
        selected_capability_id=selected.capability_id,
        selected_behavior_revision_id=decision.selected_behavior_revision_id,
        proposal=proposal,
        recipe=recipe,
        draft=draft,
    )


__all__ = [
    "BEHAVIOR_REUSE_DECISION_SCHEMA",
    "BEHAVIOR_REUSE_RESULT_SCHEMA",
    "BEHAVIOR_REUSE_METADATA_SCHEMA",
    "BEHAVIOR_REUSE_CONTRACT",
    "REUSE_MODE_LEARNED",
    "REUSE_MODE_SELF_AUTHORING",
    "BehaviorReuseError",
    "BehaviorReuseCandidateRejection",
    "BehaviorReuseDecision",
    "BehaviorReuseDraftResult",
    "resolve_learned_behavior_reuse",
    "compose_reused_or_self_authored_behavior",
]
