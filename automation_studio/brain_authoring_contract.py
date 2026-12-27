from __future__ import annotations

"""Bounded Brain Authoring contract for BA0→BA5 plus EBA0 resource closure.

A replaceable Brain receives a product-owned *safe authoring projection* derived
from the existing ``NodeRegistry`` / ``PortSpec`` / ``ParamSpec`` truth.  It may
propose a small graph candidate, but it never receives RuntimeMapping, source
paths, owner/binding identities, Runner internals, shell/argv/cwd, or execution
authority. EBA0 may expose only product-authorized opaque typed resource handles
and compatible resource-input destinations; raw saved resource identity/value
remains product-owned.

The accepted candidate is converted mechanically into the already-existing
``CompositionProposal`` + ``BlueprintDraftRecipe`` substrate and materialized
only through ``materialize_blueprint_draft``.  That path owns standard Blueprint
validation and standard compiler preview.  Repair remains explicitly bounded:
sealed callers keep the one-repair default, while newer callers may opt into a
small finite repair budget.  Every revision is still authored by the *same explicit
provider/model* and is independently revalidated; Koyori never repairs the graph.

This module owns no RuntimePlan construction, Runner, scheduler, input, desktop,
shell, filesystem-path authority for the Brain, hidden retry/fallback, model
selection, capability invention, or automatic graph planning.
"""

from copy import deepcopy
from dataclasses import dataclass, field
from hashlib import sha256
import json
from pathlib import Path
import re
from time import monotonic
from queue import Empty, Queue
from threading import Thread
from typing import Any, Iterable

from automation_studio.blueprint_draft_authoring import (
    BlueprintDraftAuthoringError,
    BlueprintDraftEdgeSpec,
    BlueprintDraftObjectSpec,
    BlueprintDraftRecipe,
    BlueprintDraftSeedResourceBinding,
    MaterializedBlueprintDraft,
    load_blueprint_draft_seed,
    materialize_blueprint_draft,
)
from automation_studio.blueprint_v2.validator import BlueprintValidationDiagnostic
from automation_studio.capability_discovery import (
    SOURCE_NODE_SPEC,
    CapabilityCatalogSnapshot,
    CompositionProposal,
    CompositionSelection,
    build_capability_catalog_snapshot,
)
from automation_studio.natural_language_goal_adapter import (
    ConstrainedGoalModelProvider,
    ConstrainedGoalModelProviderResult,
)
from automation_studio.nodes import NodeRegistry
from automation_studio.nodes.param_validation import SUPPORTED_PARAM_TYPES, validate_param_value
from automation_studio.runtime_plan.diagnostics import RuntimePlanCompileDiagnostic
from automation_studio.nodes.port_compatibility import (
    input_port_accepts_multiple_edges,
    validate_new_authoring_connection,
)
from automation_studio.brain_authoring_step_contract import (
    SCHEMA as BRAIN_AUTHORING_EDITOR_STEP_SCHEMA,
    response_schema as editor_step_response_schema,
    validate_response as validate_editor_step_response,
)


BRAIN_AUTHORING_PROJECTION_SCHEMA = "brain_authoring_projection_v0_4"
BRAIN_AUTHORING_CANDIDATE_SCHEMA = "brain_authoring_candidate_v0_1"
BRAIN_AUTHORING_REQUEST_SCHEMA = "brain_authoring_request_v0_1"
BRAIN_AUTHORING_DIAGNOSTIC_SCHEMA = "brain_authoring_diagnostic_v0_1"
BRAIN_AUTHORING_RESULT_SCHEMA = "brain_authoring_cycle_result_v0_1"
BRAIN_AUTHORING_TYPED_EDIT_SCHEMA = "brain_authoring_typed_edit_patch_v0_4"
BRAIN_AUTHORING_TYPED_EDIT_REVISION_RESULT_SCHEMA = "brain_authoring_typed_edit_revision_result_v0_4"
BRAIN_AUTHORING_EXISTING_SKILL_TYPED_EDIT_RESULT_SCHEMA = "brain_authoring_existing_skill_typed_edit_result_v0_1"
BRAIN_AUTHORING_CONTRACT = (
    "product_owned_safe_projection_from_existing_nodespec_portspec_paramspec_with_machine_readable_authoring_semantics_"
    "explicit_provider_model_bounded_graph_candidate_existing_compositionproposal_blueprintdraftrecipe_materialization_"
    "standard_validator_standard_compiler_preview_bounded_structured_repair_rounds_no_progress_detection_no_second_registry_no_second_runtime_"
    "no_runner_no_input_no_shell_no_raw_path_no_model_fallback_no_backend_graph_planning_"
    "opaque_product_authorized_typed_resource_refs_no_resource_identity_leak_v0_7"
)

_SUPPORTED_EDGE_KINDS = frozenset({"exec", "data", "resource"})


_TYPED_EDIT_OPS = frozenset({
    "SET_PARAM",
    "ADD_NODE",
    "REMOVE_NODE",
    "ADD_CONNECTION",
    "REMOVE_CONNECTION",
    "SET_ENTRY",
    "BIND_RESOURCE",
    "UNBIND_RESOURCE",
})
_TYPED_EDIT_EXISTING_REF_FIELD = "existing_ref"
_TYPED_EDIT_LOCAL_REF_FIELD = "local_ref"
_TYPED_EDIT_LOCAL_REF_PATTERN = r"^new_[A-Za-z_][A-Za-z0-9_]*$"
_TYPED_EDIT_LOCAL_REF_RE = re.compile(_TYPED_EDIT_LOCAL_REF_PATTERN)
_TYPED_EDIT_OP_FIELDS: dict[str, frozenset[str]] = {
    "SET_PARAM": frozenset({"op", "object_ref", "parameter", "value"}),
    "ADD_NODE": frozenset({"op", "local_ref", "authoring_id", "params"}),
    "REMOVE_NODE": frozenset({"op", "object_ref"}),
    "ADD_CONNECTION": frozenset({"op", "kind", "src_object_ref", "src_port", "dst_object_ref", "dst_port"}),
    "REMOVE_CONNECTION": frozenset({"op", "kind", "src_object_ref", "src_port", "dst_object_ref", "dst_port"}),
    "SET_ENTRY": frozenset({"op", "object_ref"}),
    "BIND_RESOURCE": frozenset({"op", "ref_id", "dst_object_ref", "dst_port"}),
    "UNBIND_RESOURCE": frozenset({"op", "ref_id", "dst_object_ref", "dst_port"}),
}
_ID_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_QUOTED_RE = re.compile(r"'([^']+)'")
_PARAM_RE = re.compile(r"param\s+'([^']+)'")


class BrainAuthoringError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        self.code = str(code or "BRAIN_AUTHORING_ERROR")
        self.detail = str(detail or "")
        super().__init__(f"{self.code}: {self.detail}" if self.detail else self.code)


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def _digest(prefix: str, value: Any, *, length: int = 28) -> str:
    return f"{prefix}." + sha256(_canonical_json(value).encode("utf-8")).hexdigest()[:length]


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _identifier(value: Any, *, code: str) -> str:
    text = _stable_text(value)
    if not text or _ID_RE.fullmatch(text) is None:
        raise BrainAuthoringError(code, text)
    return text


def _normalize_goal_text(value: str) -> str:
    return " ".join(str(value or "").strip().split())


@dataclass(frozen=True, slots=True)
class BrainAuthoringCycleRequest:
    goal_text: str
    locale: str
    project_name: str
    target_blueprint_path: str | Path
    provider_id: str
    model_id: str
    allowed_authoring_ids: tuple[str, ...]
    document_revision: str = "new_document"
    provider_timeout_ms: int = 30_000
    max_nodes: int = 8
    max_connections: int = 12
    max_repairs: int = 1
    resource_seed_blueprint_path: str | Path | None = None
    max_resource_refs: int = 0
    schema: str = BRAIN_AUTHORING_REQUEST_SCHEMA

    def target_path(self) -> Path:
        return Path(self.target_blueprint_path).expanduser().resolve(strict=False)

    def resource_seed_path(self) -> Path | None:
        if self.resource_seed_blueprint_path is None:
            return None
        return Path(self.resource_seed_blueprint_path).expanduser().resolve(strict=False)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "goal_text_sha256": sha256(_normalize_goal_text(self.goal_text).encode("utf-8")).hexdigest(),
            "locale": self.locale,
            "project_name": self.project_name,
            "provider_id": self.provider_id,
            "model_id": self.model_id,
            "allowed_authoring_ids": list(self.allowed_authoring_ids),
            "document_revision": self.document_revision,
            "provider_timeout_ms": int(self.provider_timeout_ms),
            "max_nodes": int(self.max_nodes),
            "max_connections": int(self.max_connections),
            "max_repairs": int(self.max_repairs),
            "max_resource_refs": int(self.max_resource_refs),
            "resource_authoring_requested": self.resource_seed_blueprint_path is not None,
            "resource_seed_path_exposed_to_brain": False,
            "target_path_exposed_to_brain": False,
        }


@dataclass(frozen=True, slots=True)
class BrainAuthoringAuthorizedResourceGrant:
    """Product-owned opaque resource grant projected to a Brain.

    The grant carries only a request-local opaque ref, resource type and
    compatibility facts derived from canonical PortSpec truth. Saved provider
    node ids, raw resource record ids/values and filesystem paths remain outside
    this object and outside the Brain-facing payload.
    """

    ref_id: str
    resource_type: str
    label: str
    compatible_targets: tuple[dict[str, Any], ...]

    def safe_dict(self) -> dict[str, Any]:
        return {
            "ref_id": self.ref_id,
            "resource_type": self.resource_type,
            "label": self.label,
            "compatible_targets": [deepcopy(item) for item in self.compatible_targets],
            "opaque": True,
            "source_path_exposed": False,
            "provider_node_identity_exposed": False,
            "resource_record_identity_exposed": False,
        }


# Backward-compatible internal name used by the sealed EBA0 implementation.
_AuthorizedBrainResource = BrainAuthoringAuthorizedResourceGrant


@dataclass(frozen=True, slots=True)
class BrainAuthoringDiagnostic:
    code: str
    phase: str
    document_revision: str
    message: str
    node: str = ""
    port: str = ""
    parameter: str = ""
    edge_id: str = ""
    evidence: dict[str, Any] = field(default_factory=dict)
    schema: str = BRAIN_AUTHORING_DIAGNOSTIC_SCHEMA

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "code": self.code,
            "phase": self.phase,
            "document_revision": self.document_revision,
            "node": self.node,
            "port": self.port,
            "parameter": self.parameter,
            "edge_id": self.edge_id,
            "message": self.message,
            **({"evidence": deepcopy(self.evidence)} if self.evidence else {}),
        }


@dataclass(slots=True)
class BrainAuthoringCycleResult:
    ok: bool
    terminal_reason: str
    request: BrainAuthoringCycleRequest
    projection: dict[str, Any]
    initial_candidate: dict[str, Any] = field(default_factory=dict)
    revised_candidate: dict[str, Any] = field(default_factory=dict)
    diagnostic: BrainAuthoringDiagnostic | None = None
    draft: MaterializedBlueprintDraft | None = None
    provider_calls: int = 0
    repairs_used: int = 0
    error_code: str = ""
    detail: str = ""
    schema: str = BRAIN_AUTHORING_RESULT_SCHEMA
    contract: str = BRAIN_AUTHORING_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "ok": bool(self.ok),
            "terminal_reason": self.terminal_reason,
            "request": self.request.to_dict(),
            "projection": deepcopy(self.projection),
            "initial_candidate": deepcopy(self.initial_candidate),
            "revised_candidate": deepcopy(self.revised_candidate),
            "diagnostic": self.diagnostic.to_dict() if self.diagnostic else None,
            "draft": self.draft.to_dict() if self.draft else None,
            "provider_calls": int(self.provider_calls),
            "repairs_used": int(self.repairs_used),
            "error_code": self.error_code,
            "detail": self.detail,
            "brain_selected_graph": True,
            "product_auto_planned_graph": False,
            "runtime_plan_generated": False,
            "runner_invoked": False,
            "execution_performed": False,
            "input_authority": False,
            "shell_authority": False,
        }


@dataclass(slots=True)
class BrainAuthoringTypedEditRevisionResult:
    ok: bool
    terminal_reason: str
    authoring_result: BrainAuthoringCycleResult
    edit_patch: dict[str, Any] = field(default_factory=dict)
    applied_edit_count: int = 0
    identity_allocation: dict[str, Any] = field(default_factory=dict)
    error_code: str = ""
    detail: str = ""
    schema: str = BRAIN_AUTHORING_TYPED_EDIT_REVISION_RESULT_SCHEMA

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "ok": bool(self.ok),
            "terminal_reason": self.terminal_reason,
            "authoring_result": self.authoring_result.to_dict(),
            "edit_patch": deepcopy(self.edit_patch),
            "applied_edit_count": int(self.applied_edit_count),
            "identity_allocation": deepcopy(self.identity_allocation),
            "product_owned_internal_identity_allocation": True,
            "error_code": self.error_code,
            "detail": self.detail,
            "brain_selected_edits": True,
            "product_auto_repaired_graph": False,
            "typed_edit_application_mechanical": True,
            "runtime_plan_generated": False,
            "runner_invoked": False,
            "execution_performed": False,
            "input_authority": False,
            "shell_authority": False,
        }


@dataclass(slots=True)
class BrainAuthoringExistingSkillTypedEditResult:
    """Patch-only typed-edit result for an already-saved Blueprint document.

    This result intentionally stops before Blueprint persistence or RuntimePlan
    construction.  EBA2 owns the saved-document optimistic-concurrency and
    canonical validator/compiler/save/reopen boundary outside this module.
    """

    ok: bool
    terminal_reason: str
    request: BrainAuthoringCycleRequest
    projection: dict[str, Any]
    current_candidate: dict[str, Any] = field(default_factory=dict)
    revised_candidate: dict[str, Any] = field(default_factory=dict)
    diagnostic: BrainAuthoringDiagnostic | None = None
    edit_patch: dict[str, Any] = field(default_factory=dict)
    applied_edit_count: int = 0
    identity_allocation: dict[str, Any] = field(default_factory=dict)
    provider_calls: int = 0
    error_code: str = ""
    detail: str = ""
    schema: str = BRAIN_AUTHORING_EXISTING_SKILL_TYPED_EDIT_RESULT_SCHEMA
    contract: str = BRAIN_AUTHORING_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "ok": bool(self.ok),
            "terminal_reason": self.terminal_reason,
            "request": self.request.to_dict(),
            "projection": deepcopy(self.projection),
            "current_candidate": deepcopy(self.current_candidate),
            "revised_candidate": deepcopy(self.revised_candidate),
            "diagnostic": self.diagnostic.to_dict() if self.diagnostic else None,
            "edit_patch": deepcopy(self.edit_patch),
            "applied_edit_count": int(self.applied_edit_count),
            "identity_allocation": deepcopy(self.identity_allocation),
            "provider_calls": int(self.provider_calls),
            "error_code": self.error_code,
            "detail": self.detail,
            "existing_saved_document": True,
            "brain_selected_edits": True,
            "product_auto_repaired_graph": False,
            "typed_edit_application_mechanical": True,
            "product_owned_internal_identity_allocation": True,
            "runtime_plan_generated": False,
            "runner_invoked": False,
            "execution_performed": False,
            "blueprint_mutation_performed": False,
            "input_authority": False,
            "shell_authority": False,
        }


def _validate_cycle_request(
    request: BrainAuthoringCycleRequest,
    registry: NodeRegistry,
    *,
    require_new_target: bool = True,
    allow_product_resource_grants: bool = False,
) -> tuple[str, ...]:
    goal = _normalize_goal_text(request.goal_text)
    if not goal:
        raise BrainAuthoringError("BA0_GOAL_TEXT_REQUIRED")
    if not _stable_text(request.locale):
        raise BrainAuthoringError("BA0_LOCALE_REQUIRED")
    if not _stable_text(request.project_name):
        raise BrainAuthoringError("BA0_PROJECT_NAME_REQUIRED")
    if not _stable_text(request.provider_id) or not _stable_text(request.model_id):
        raise BrainAuthoringError("BA0_EXPLICIT_PROVIDER_MODEL_REQUIRED")
    if not _stable_text(request.document_revision):
        raise BrainAuthoringError("BA0_DOCUMENT_REVISION_REQUIRED")
    if bool(require_new_target) and request.target_path().exists():
        raise BrainAuthoringError("BA0_TARGET_ALREADY_EXISTS", request.target_path().as_posix())
    if not request.allowed_authoring_ids:
        raise BrainAuthoringError("BA0_ALLOWED_AUTHORING_IDS_REQUIRED")
    if len(set(request.allowed_authoring_ids)) != len(request.allowed_authoring_ids):
        raise BrainAuthoringError("BA0_ALLOWED_AUTHORING_IDS_DUPLICATE")
    if not (1 <= int(request.provider_timeout_ms) <= 120_000):
        raise BrainAuthoringError("BA0_PROVIDER_TIMEOUT_INVALID")
    if not (1 <= int(request.max_nodes) <= 16):
        raise BrainAuthoringError("BA0_MAX_NODES_INVALID")
    if not (0 <= int(request.max_connections) <= 32):
        raise BrainAuthoringError("BA0_MAX_CONNECTIONS_INVALID")
    if not (1 <= int(request.max_repairs) <= 3):
        raise BrainAuthoringError("BA_AUTHORING_REPAIR_BUDGET_OUT_OF_RANGE")
    if not (0 <= int(request.max_resource_refs) <= 16):
        raise BrainAuthoringError("EBA0_MAX_RESOURCE_REFS_INVALID")
    if (
        request.resource_seed_blueprint_path is None
        and int(request.max_resource_refs) != 0
        and not bool(allow_product_resource_grants)
    ):
        raise BrainAuthoringError("EBA0_RESOURCE_BUDGET_WITHOUT_SEED")

    normalized: list[str] = []
    for raw in request.allowed_authoring_ids:
        spec_id = _stable_text(raw)
        if not registry.has(spec_id):
            raise BrainAuthoringError("BA0_ALLOWED_NODE_UNKNOWN", spec_id)
        spec = registry.get(spec_id)
        if spec.authoring_visibility != "active":
            raise BrainAuthoringError("BA0_ALLOWED_NODE_NOT_AUTHORING_ACTIVE", spec_id)
        if spec.runtime is None:
            raise BrainAuthoringError("BA0_ALLOWED_NODE_NOT_COMPILER_SUPPORTED", spec_id)
        if any(str(param.param_type or "").strip() == "path" for param in spec.params):
            raise BrainAuthoringError("BA0_ALLOWED_NODE_EXPOSES_RAW_PATH_PARAM", spec_id)
        normalized.append(spec_id)

    allowed_specs = [registry.get(spec_id) for spec_id in normalized]
    if not any(_spec_entry_capable(spec) for spec in allowed_specs):
        raise BrainAuthoringError("BA0_ALLOWED_ENTRY_NODE_REQUIRED")
    return tuple(normalized)


def _json_type_name(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, (list, tuple)):
        return "array"
    if isinstance(value, dict):
        return "object"
    return "unsupported"


def _parameter_value_contract(param: Any) -> dict[str, Any]:
    param_type = str(param.param_type or "").strip()
    if param_type not in SUPPORTED_PARAM_TYPES:
        raise BrainAuthoringError("BA0_PARAM_TYPE_UNSUPPORTED", f"{param.name}:{param_type}")
    if param_type in {"string", "path"}:
        accepted = ["string"]
    elif param_type == "bool":
        accepted = ["boolean"]
    elif param_type == "int":
        accepted = ["integer"]
    elif param_type == "float":
        accepted = ["number"]
    elif param_type == "choice":
        accepted = sorted({_json_type_name(item) for item in (param.choices or [])}) or [
            "boolean", "integer", "number", "string"
        ]
    else:  # json
        accepted = ["array", "boolean", "integer", "null", "number", "object", "string"]
    if not param.required and "null" not in accepted:
        accepted = [*accepted, "null"]
    return {
        "accepted_json_types": accepted,
        "nullable": not bool(param.required),
        "no_implicit_coercion": True,
    }


def _spec_entry_capable(spec: Any) -> bool:
    """Project the canonical NodeSpec entry role without inventing a second registry."""
    roles = {str(item or "").strip() for item in (getattr(spec, "role_tags", ()) or ())}
    capabilities = {str(item or "").strip() for item in (getattr(spec, "capabilities", ()) or ())}
    return "entry" in roles or "entry" in capabilities


def _resource_identity_param_names(spec: Any) -> set[str]:
    """Derive legacy resource-id bypass parameters from canonical resource input names.

    EBA0 authoring uses opaque typed resource refs through resource ports.  It
    therefore withholds equivalent string identity parameters from the Brain so
    a model cannot bypass the resource grant contract by guessing saved ids.
    """
    resource_inputs = {str(port.name) for port in spec.inputs if port.layer == "resource"}
    result = {"resource_id"}
    result.update(f"{name}_id" for name in resource_inputs)
    return result


def _load_authorized_brain_resources(
    request: BrainAuthoringCycleRequest,
    registry: NodeRegistry,
    allowed_ids: tuple[str, ...],
) -> tuple[_AuthorizedBrainResource, ...]:
    seed_path = request.resource_seed_path()
    if seed_path is None:
        return ()
    try:
        seed = load_blueprint_draft_seed(seed_path, registry)
    except BlueprintDraftAuthoringError as exc:
        raise BrainAuthoringError("EBA0_RESOURCE_SEED_INVALID", f"{exc.code}:{exc.detail}") from exc
    except Exception as exc:
        raise BrainAuthoringError("EBA0_RESOURCE_SEED_INVALID", f"{type(exc).__name__}: {exc}") from exc

    node_by_id = {node.id: node for node in seed.project.nodes}
    allowed_specs = [registry.get(spec_id) for spec_id in allowed_ids]
    grants: list[_AuthorizedBrainResource] = []
    for resource_type, provider_node_id, provider_port_id in seed.resource_providers:
        provider_node = node_by_id.get(provider_node_id)
        if provider_node is None:
            raise BrainAuthoringError("EBA0_RESOURCE_PROVIDER_NODE_MISSING", provider_node_id)
        provider_spec = registry.get(provider_node.spec)
        src = next(
            (port for port in provider_spec.outputs if port.name == provider_port_id and port.layer == "resource"),
            None,
        )
        if src is None:
            raise BrainAuthoringError("EBA0_RESOURCE_PROVIDER_PORT_MISSING", f"{provider_node_id}.{provider_port_id}")
        compatible: list[dict[str, Any]] = []
        for dst_spec in allowed_specs:
            for dst in dst_spec.inputs:
                if not (dst.layer == "resource" and dst.authoring_connectable and dst.authoring_visible):
                    continue
                verdict = validate_new_authoring_connection(src, dst)
                if verdict.ok:
                    compatible.append(
                        {
                            "dst_authoring_id": dst_spec.spec_id,
                            "dst_port": dst.name,
                            "required": bool(dst.required),
                            "accepts_multiple": input_port_accepts_multiple_edges(dst),
                        }
                    )
        if not compatible:
            continue
        ref_id = "resource_ref_" + sha256(
            f"{seed.source_sha256}|{resource_type}|{provider_node_id}|{provider_port_id}".encode("utf-8")
        ).hexdigest()[:24]
        grants.append(
            _AuthorizedBrainResource(
                ref_id=ref_id,
                resource_type=str(resource_type),
                label=f"Authorized {resource_type} resource",
                compatible_targets=tuple(sorted(compatible, key=lambda row: (row["dst_authoring_id"], row["dst_port"]))),
            )
        )
    grants.sort(key=lambda item: (item.resource_type, item.ref_id))
    return tuple(grants)


def _validate_required_resource_satisfiability(
    allowed_ids: tuple[str, ...],
    registry: NodeRegistry,
    resources: tuple[_AuthorizedBrainResource, ...],
) -> None:
    allowed_specs = [registry.get(spec_id) for spec_id in allowed_ids]
    external_targets = {
        (target["dst_authoring_id"], target["dst_port"])
        for grant in resources
        for target in grant.compatible_targets
    }
    for dst_spec in allowed_specs:
        for dst in dst_spec.inputs:
            if not (dst.required and dst.layer == "resource" and dst.authoring_connectable):
                continue
            internal = any(
                validate_new_authoring_connection(src, dst).ok
                for src_spec in allowed_specs
                for src in src_spec.outputs
            )
            external = (dst_spec.spec_id, dst.name) in external_targets
            if not internal and not external:
                raise BrainAuthoringError(
                    "BA0_REQUIRED_RESOURCE_INPUT_UNSATISFIABLE",
                    f"{dst_spec.spec_id}.{dst.name}",
                )


def _prepare_authoring_context(
    request: BrainAuthoringCycleRequest,
    registry: NodeRegistry,
    *,
    require_new_target: bool = True,
    authorized_resources_override: Iterable[BrainAuthoringAuthorizedResourceGrant] | None = None,
) -> tuple[tuple[str, ...], tuple[_AuthorizedBrainResource, ...]]:
    use_product_grants = authorized_resources_override is not None
    allowed_ids = _validate_cycle_request(
        request,
        registry,
        require_new_target=bool(require_new_target),
        allow_product_resource_grants=use_product_grants,
    )
    if use_product_grants:
        if request.resource_seed_blueprint_path is not None:
            raise BrainAuthoringError("EBA3_RESOURCE_SEED_AND_PRODUCT_GRANTS_CONFLICT")
        resources = tuple(authorized_resources_override or ())
        if any(not isinstance(item, BrainAuthoringAuthorizedResourceGrant) for item in resources):
            raise BrainAuthoringError("EBA3_PRODUCT_RESOURCE_GRANT_INVALID")
        ref_ids = [_stable_text(item.ref_id) for item in resources]
        if any(not ref for ref in ref_ids) or len(ref_ids) != len(set(ref_ids)):
            raise BrainAuthoringError("EBA3_PRODUCT_RESOURCE_GRANT_REF_INVALID")
        if int(request.max_resource_refs) > 0 and not resources:
            raise BrainAuthoringError("EBA3_RESOURCE_BUDGET_WITHOUT_PRODUCT_GRANTS")
    else:
        resources = _load_authorized_brain_resources(request, registry, allowed_ids)
    _validate_required_resource_satisfiability(allowed_ids, registry, resources)
    if len(resources) > 16:
        raise BrainAuthoringError("EBA0_AUTHORIZED_RESOURCE_COUNT_EXCEEDED", str(len(resources)))
    return allowed_ids, resources


def build_safe_brain_authoring_projection(
    registry: NodeRegistry,
    *,
    allowed_authoring_ids: Iterable[str],
    document_revision: str,
    max_nodes: int,
    max_connections: int,
    authorized_resources: Iterable[_AuthorizedBrainResource] = (),
    max_resource_refs: int = 0,
    max_repairs: int = 1,
) -> dict[str, Any]:
    """Project existing authoring truth without exposing execution internals.

    BA1 extends the BA0 projection with machine-readable parameter and connection
    semantics derived directly from canonical ``ParamSpec`` / ``PortSpec`` and
    the canonical connection validator.  It remains a projection, not a second
    registry.  EBA0 may additionally project a bounded list of product-owned
    opaque typed resource grants derived from an existing resource-only seed.
    Raw resource ids, provider nodes, saved values and source paths remain hidden.
    """

    ids = tuple(_stable_text(item) for item in allowed_authoring_ids if _stable_text(item))
    nodes: list[dict[str, Any]] = []
    specs = [registry.get(spec_id) for spec_id in ids]
    for spec in specs:
        ports: list[dict[str, Any]] = []
        for port in tuple(spec.inputs) + tuple(spec.outputs):
            if not port.authoring_visible:
                continue
            row = {
                "port_id": port.name,
                "label": port.label,
                "direction": port.direction,
                "connection_role": port.layer,
                "port_type": port.port_type,
                "type_policy": port.type_policy,
                "required": bool(port.required),
                "multiple": bool(port.multiple),
                "accepts_multiple_incoming": (
                    input_port_accepts_multiple_edges(port) if port.direction == "input" else False
                ),
                "authoring_role": port.authoring_role,
                "connectable": bool(port.authoring_connectable),
                "description": port.description,
            }
            ports.append(row)
        params: list[dict[str, Any]] = []
        hidden_resource_identity_params = _resource_identity_param_names(spec)
        for param in spec.params:
            if param.name in hidden_resource_identity_params:
                continue
            if str(param.param_type or "").strip() == "path":
                # Raw filesystem paths are not a Brain-facing authoring identity.
                # A future resource-ref projection must mediate such values.
                raise BrainAuthoringError("BA0_RAW_PATH_PARAM_PROJECTION_FORBIDDEN", f"{spec.spec_id}.{param.name}")
            row: dict[str, Any] = {
                "name": param.name,
                "label": param.label,
                "param_type": param.param_type,
                "required": bool(param.required),
                "default": deepcopy(param.default),
                "description": param.description,
                "value_contract": _parameter_value_contract(param),
            }
            if param.choices is not None:
                row["choices"] = deepcopy(param.choices)
            if param.min_value is not None:
                row["min_value"] = param.min_value
            if param.max_value is not None:
                row["max_value"] = param.max_value
            params.append(row)
        nodes.append(
            {
                "authoring_id": spec.spec_id,
                "label": spec.label,
                "category": spec.category,
                "description": spec.description,
                "entry_capable": _spec_entry_capable(spec),
                "ports": ports,
                "params": params,
                "resource_identity_params_hidden": sorted(
                    name for name in hidden_resource_identity_params if any(param.name == name for param in spec.params)
                ),
            }
        )

    allowed_connections: list[dict[str, Any]] = []
    for src_spec in specs:
        for src in src_spec.outputs:
            if not src.authoring_visible:
                continue
            for dst_spec in specs:
                for dst in dst_spec.inputs:
                    if not dst.authoring_visible:
                        continue
                    verdict = validate_new_authoring_connection(src, dst)
                    if not verdict.ok:
                        continue
                    allowed_connections.append(
                        {
                            "src_authoring_id": src_spec.spec_id,
                            "src_port": src.name,
                            "dst_authoring_id": dst_spec.spec_id,
                            "dst_port": dst.name,
                            "kind": src.layer,
                            "source_type": src.port_type,
                            "destination_type": dst.port_type,
                            "source_type_policy": src.type_policy,
                            "destination_accepts_multiple": input_port_accepts_multiple_edges(dst),
                        }
                    )
    allowed_connections.sort(
        key=lambda row: (
            row["src_authoring_id"], row["src_port"], row["dst_authoring_id"], row["dst_port"], row["kind"]
        )
    )
    resource_rows = [item.safe_dict() for item in tuple(authorized_resources)]
    resource_limit = min(max(0, int(max_resource_refs)), len(resource_rows))

    public_body = {
        "schema": BRAIN_AUTHORING_PROJECTION_SCHEMA,
        "document_revision": _stable_text(document_revision),
        "limits": {
            "max_nodes": int(max_nodes),
            "max_connections": int(max_connections),
            "max_resource_refs": int(resource_limit),
            "repair_rounds": int(max_repairs),
        },
        "authoring_semantics": {
            "edge_direction": "output_to_input",
            "edge_kind_equals_port_connection_role": True,
            "port_compatibility_source": "canonical_validate_new_authoring_connection",
            "type_compatibility": "exact_or_destination_any_or_dynamic_source",
            "parameter_validation_source": "canonical_validate_param_value",
            "parameter_values_are_not_coerced": True,
            "optional_null_is_legal": True,
            "required_null_is_forbidden": True,
            "entry_object_reference": {
                "references": "nodes[].object_id",
                "must_reference_declared_node": True,
                "must_reference_entry_capable_node": True,
                "object_id_is_candidate_local_identity": True,
                "authoring_id_is_node_type_identity": True,
                "free_form_entry_labels_forbidden": True,
                "entry_capability_source": "canonical_nodespec_role_tags_or_capabilities",
            },
            "resource_reference": {
                "shape": "resource_refs[].{ref_id,dst_object_id,dst_port}",
                "ref_id_must_be_authorized": True,
                "destination_must_be_declared_candidate_node": True,
                "destination_port_must_be_compatible_projected_resource_input": True,
                "resource_record_identity_exposed": False,
                "provider_node_identity_exposed": False,
                "raw_resource_value_exposed": False,
                "backend_materialization_is_mechanical_binding_only": True,
            },
            "backend_auto_completes_graph": False,
        },
        "nodes": nodes,
        "entry_capable_authoring_ids": [
            item["authoring_id"] for item in nodes if item.get("entry_capable") is True
        ],
        "allowed_connections": allowed_connections,
        "authorized_resources": resource_rows,
        "resource_authoring_enabled": bool(resource_limit > 0),
        "edge_kinds": sorted(_SUPPORTED_EDGE_KINDS),
        "source_paths_exposed": False,
        "runtime_mappings_exposed": False,
        "runner_internals_exposed": False,
        "owner_binding_wiring_exposed": False,
    }
    public_body["projection_revision"] = _digest("authoring_projection", public_body, length=32)
    return public_body


def _response_schema(projection: dict[str, Any]) -> dict[str, Any]:
    limits = projection["limits"]
    return {
        "schema_id": BRAIN_AUTHORING_CANDIDATE_SCHEMA,
        "projection_revision_exact": projection["projection_revision"],
        "document_revision_exact": projection["document_revision"],
        "authoring_id_allowlist": [item["authoring_id"] for item in projection["nodes"]],
        "entry_authoring_id_allowlist": list(projection.get("entry_capable_authoring_ids", [])),
        "resource_ref_allowlist": [item["ref_id"] for item in projection.get("authorized_resources", [])],
        "node_count": {"min": 1, "max": int(limits["max_nodes"])},
        "connection_count": {"min": 0, "max": int(limits["max_connections"])},
        "resource_ref_count": {"min": 0, "max": int(limits.get("max_resource_refs", 0))},
        "connection_kind_enum": sorted(_SUPPORTED_EDGE_KINDS),
        "provider_may_create_node_types": False,
        "provider_may_create_resources": False,
        "provider_may_bind_only_authorized_resources": True,
        "provider_may_execute": False,
    }



def _typed_edit_reference_context(current_candidate: dict[str, Any]) -> dict[str, Any]:
    """Build a Brain-facing repair view with product-owned opaque existing refs.

    Candidate ``object_id`` / ``edge_id`` values remain internal application identities.
    The Brain sees stable-for-this-request opaque handles plus semantic node/edge data.
    """

    object_id_to_existing_ref: dict[str, str] = {}
    existing_ref_to_object_id: dict[str, str] = {}
    public_nodes: list[dict[str, Any]] = []
    for index, row in enumerate(current_candidate.get("nodes", []), start=1):
        if not isinstance(row, dict):
            continue
        object_id = _stable_text(row.get("object_id"))
        if not object_id:
            continue
        existing_ref = f"existing_node_{index}"
        object_id_to_existing_ref[object_id] = existing_ref
        existing_ref_to_object_id[existing_ref] = object_id
        public_nodes.append(
            {
                "existing_ref": existing_ref,
                "authoring_id": _stable_text(row.get("authoring_id")),
                "params": deepcopy(row.get("params") if isinstance(row.get("params"), dict) else {}),
                "entry": object_id == _stable_text(current_candidate.get("entry_object_id")),
            }
        )

    public_connections: list[dict[str, Any]] = []
    for row in current_candidate.get("connections", []):
        if not isinstance(row, dict):
            continue
        src_ref = object_id_to_existing_ref.get(_stable_text(row.get("src_object_id")), "")
        dst_ref = object_id_to_existing_ref.get(_stable_text(row.get("dst_object_id")), "")
        if not src_ref or not dst_ref:
            continue
        public_connections.append(
            {
                "kind": _stable_text(row.get("kind")),
                "src_object_ref": {"existing_ref": src_ref},
                "src_port": _stable_text(row.get("src_port")),
                "dst_object_ref": {"existing_ref": dst_ref},
                "dst_port": _stable_text(row.get("dst_port")),
            }
        )

    public_resource_refs: list[dict[str, Any]] = []
    for row in current_candidate.get("resource_refs", []):
        if not isinstance(row, dict):
            continue
        dst_ref = object_id_to_existing_ref.get(_stable_text(row.get("dst_object_id")), "")
        if not dst_ref:
            continue
        public_resource_refs.append(
            {
                "ref_id": _stable_text(row.get("ref_id")),
                "dst_object_ref": {"existing_ref": dst_ref},
                "dst_port": _stable_text(row.get("dst_port")),
            }
        )

    entry_ref = object_id_to_existing_ref.get(_stable_text(current_candidate.get("entry_object_id")), "")
    return {
        "schema": "brain_authoring_typed_edit_current_candidate_view_v0_1",
        "document_revision": _stable_text(current_candidate.get("document_revision")),
        "projection_revision": _stable_text(current_candidate.get("projection_revision")),
        "entry_object_ref": ({"existing_ref": entry_ref} if entry_ref else None),
        "nodes": public_nodes,
        "connections": public_connections,
        "resource_refs": public_resource_refs,
        "existing_ref_to_object_id": existing_ref_to_object_id,
        "object_id_to_existing_ref": object_id_to_existing_ref,
    }


def _typed_edit_public_candidate_view(current_candidate: dict[str, Any]) -> dict[str, Any]:
    context = _typed_edit_reference_context(current_candidate)
    return {
        key: deepcopy(value)
        for key, value in context.items()
        if key not in {"existing_ref_to_object_id", "object_id_to_existing_ref"}
    }


def _typed_edit_budget_ledger(
    current_candidate: dict[str, Any],
    *,
    projection: dict[str, Any],
) -> dict[str, Any]:
    """Expose only product-owned repair-state capacity facts to the Brain.

    These counts are mechanical facts about the current candidate and the already
    published authoring limits.  They do not select edits or infer a graph repair.
    """

    limits = projection.get("limits") if isinstance(projection.get("limits"), dict) else {}
    current_nodes = len(current_candidate.get("nodes", [])) if isinstance(current_candidate.get("nodes"), list) else 0
    current_connections = (
        len(current_candidate.get("connections", [])) if isinstance(current_candidate.get("connections"), list) else 0
    )
    current_resources = (
        len(current_candidate.get("resource_refs", [])) if isinstance(current_candidate.get("resource_refs"), list) else 0
    )
    max_nodes = max(0, int(limits.get("max_nodes", 0) or 0))
    max_connections = max(0, int(limits.get("max_connections", 0) or 0))
    max_resources = max(0, int(limits.get("max_resource_refs", 0) or 0))
    public_view = _typed_edit_public_candidate_view(current_candidate)
    bindings_by_ref: dict[str, list[dict[str, Any]]] = {}
    for row in public_view.get("resource_refs", []):
        if not isinstance(row, dict):
            continue
        ref_id = _stable_text(row.get("ref_id"))
        if not ref_id:
            continue
        bindings_by_ref.setdefault(ref_id, []).append(
            {
                "dst_object_ref": deepcopy(row.get("dst_object_ref")),
                "dst_port": _stable_text(row.get("dst_port")),
            }
        )
    return {
        "schema": "brain_authoring_typed_edit_budget_ledger_v0_1",
        "result_candidate_limits_apply_after_patch": True,
        "nodes": {
            "current": current_nodes,
            "limit": max_nodes,
            "remaining_without_removal": max(0, max_nodes - current_nodes),
        },
        "connections": {
            "current": current_connections,
            "limit": max_connections,
            "remaining_without_removal": max(0, max_connections - current_connections),
        },
        "resource_bindings": {
            "current": current_resources,
            "limit": max_resources,
            "remaining_without_unbind": max(0, max_resources - current_resources),
            "by_ref": bindings_by_ref,
        },
        "operation_semantics": {
            "ADD_NODE": "additive_only_existing_nodes_remain_until_explicit_REMOVE_NODE",
            "ADD_CONNECTION": "additive_only_existing_connections_remain_until_explicit_REMOVE_CONNECTION",
            "BIND_RESOURCE": "additive_only_existing_bindings_remain_until_explicit_UNBIND_RESOURCE",
            "SET_PARAM": "mutates_one_existing_or_same_patch_node_parameter",
            "REMOVE_NODE": "removes_only_the_selected_node_and_does_not_auto_remove_edges",
            "REMOVE_CONNECTION": "removes_only_one_exact_selected_connection",
            "UNBIND_RESOURCE": "removes_only_one_exact_selected_binding",
        },
    }


def _typed_edit_set_param_targets(
    current_candidate: dict[str, Any],
    *,
    projection: dict[str, Any],
) -> list[dict[str, Any]]:
    """Publish exact safe parameter-value contracts for existing opaque refs.

    The rows are derived only from the already-published safe projection and the
    request-local opaque existing-node handles. Internal object ids remain hidden.
    Provider-side constrained schemas may use these rows to force SET_PARAM values
    to the canonical ParamSpec JSON type instead of accepting an unconstrained
    arbitrary JSON object.
    """

    context = _typed_edit_reference_context(current_candidate)
    object_to_ref = context["object_id_to_existing_ref"]
    projected_by_authoring_id = {
        _stable_text(item.get("authoring_id")): item
        for item in projection.get("nodes", [])
        if isinstance(item, dict)
    }
    rows: list[dict[str, Any]] = []
    for node in current_candidate.get("nodes", []):
        if not isinstance(node, dict):
            continue
        object_id = _stable_text(node.get("object_id"))
        existing_ref = object_to_ref.get(object_id, "")
        authoring_id = _stable_text(node.get("authoring_id"))
        projected = projected_by_authoring_id.get(authoring_id)
        if not existing_ref or not isinstance(projected, dict):
            continue
        for param in projected.get("params", []):
            if not isinstance(param, dict):
                continue
            row = {
                "existing_ref": existing_ref,
                "authoring_id": authoring_id,
                "parameter": _stable_text(param.get("name")),
                "value_contract": deepcopy(param.get("value_contract") or {}),
            }
            if "choices" in param:
                row["choices"] = deepcopy(param.get("choices"))
            if "min_value" in param:
                row["min_value"] = param.get("min_value")
            if "max_value" in param:
                row["max_value"] = param.get("max_value")
            rows.append(row)
    return rows


def _typed_edit_response_schema(
    projection: dict[str, Any],
    *,
    current_candidate: dict[str, Any] | None = None,
) -> dict[str, Any]:
    limits = projection["limits"]
    max_edits = max(
        4,
        min(
            24,
            int(limits.get("max_nodes", 0))
            + int(limits.get("max_connections", 0))
            + int(limits.get("max_resource_refs", 0)),
        ),
    )
    existing_refs: list[str] = []
    existing_connection_selectors: list[dict[str, Any]] = []
    if isinstance(current_candidate, dict):
        ref_context = _typed_edit_reference_context(current_candidate)
        existing_refs = sorted(ref_context["existing_ref_to_object_id"])
        existing_connection_selectors = deepcopy(ref_context["connections"])
    resource_refs = [item["ref_id"] for item in projection.get("authorized_resources", [])]
    available_ops = set(_TYPED_EDIT_OPS)
    if not resource_refs:
        available_ops -= {"BIND_RESOURCE", "UNBIND_RESOURCE"}
    return {
        "schema_id": BRAIN_AUTHORING_TYPED_EDIT_SCHEMA,
        "projection_revision_exact": projection["projection_revision"],
        "document_revision_exact": projection["document_revision"],
        "authoring_id_allowlist": [item["authoring_id"] for item in projection["nodes"]],
        "resource_ref_allowlist": resource_refs,
        "connection_kind_enum": sorted(_SUPPORTED_EDGE_KINDS),
        "edit_op_enum": sorted(available_ops),
        "existing_object_ref_allowlist": existing_refs,
        "existing_connection_selectors": existing_connection_selectors,
        "set_param_targets": (
            _typed_edit_set_param_targets(current_candidate, projection=projection)
            if isinstance(current_candidate, dict)
            else []
        ),
        "object_ref_shapes": ["existing_ref", "local_ref"],
        "local_ref_pattern": _TYPED_EDIT_LOCAL_REF_PATTERN,
        "edit_count": {"min": 1, "max": max_edits},
        "provider_may_return_complete_candidate": False,
        "provider_may_allocate_object_id": False,
        "provider_may_allocate_edge_id": False,
        "provider_may_read_internal_object_id": False,
        "provider_may_read_internal_edge_id": False,
        "provider_may_execute": False,
        "same_patch_local_refs": True,
        "opaque_existing_object_refs": True,
        "product_owned_internal_identity_allocation": True,
        "remove_connection_uses_exact_selector": True,
        "product_applies_edits_mechanically": True,
        "result_candidate_budget": (
            _typed_edit_budget_ledger(current_candidate, projection=projection)
            if isinstance(current_candidate, dict)
            else {}
        ),
        "additive_operations_do_not_replace_existing_state": True,
    }


def _typed_edit_local_ref(value: Any, *, code: str) -> str:
    ref = _identifier(value, code=code)
    if _TYPED_EDIT_LOCAL_REF_RE.fullmatch(ref) is None:
        raise BrainAuthoringError(code, ref)
    return ref


def _strict_typed_edit_object_ref(
    raw: Any,
    *,
    field_name: str,
    existing_ref_to_object_id: dict[str, str],
    declared_local_refs: set[str],
) -> dict[str, str]:
    if not isinstance(raw, dict) or len(raw) != 1:
        raise BrainAuthoringError("BA_AUTHORING_TYPED_EDIT_OBJECT_REF_INVALID", field_name)
    if _TYPED_EDIT_EXISTING_REF_FIELD in raw:
        if set(raw) != {_TYPED_EDIT_EXISTING_REF_FIELD}:
            raise BrainAuthoringError("BA_AUTHORING_TYPED_EDIT_OBJECT_REF_INVALID", field_name)
        ref = _identifier(raw.get(_TYPED_EDIT_EXISTING_REF_FIELD), code="BA_AUTHORING_TYPED_EDIT_EXISTING_REF_INVALID")
        if ref not in existing_ref_to_object_id:
            raise BrainAuthoringError("BA_AUTHORING_TYPED_EDIT_EXISTING_OBJECT_REF_UNKNOWN", f"{field_name}:{ref}")
        return {_TYPED_EDIT_EXISTING_REF_FIELD: ref}
    if _TYPED_EDIT_LOCAL_REF_FIELD in raw:
        if set(raw) != {_TYPED_EDIT_LOCAL_REF_FIELD}:
            raise BrainAuthoringError("BA_AUTHORING_TYPED_EDIT_OBJECT_REF_INVALID", field_name)
        ref = _typed_edit_local_ref(raw.get(_TYPED_EDIT_LOCAL_REF_FIELD), code="BA_AUTHORING_TYPED_EDIT_LOCAL_REF_INVALID")
        if ref not in declared_local_refs:
            raise BrainAuthoringError("BA_AUTHORING_TYPED_EDIT_LOCAL_REF_NOT_DECLARED", f"{field_name}:{ref}")
        return {_TYPED_EDIT_LOCAL_REF_FIELD: ref}
    raise BrainAuthoringError("BA_AUTHORING_TYPED_EDIT_OBJECT_REF_INVALID", field_name)

def _strict_typed_edit_patch(
    raw: Any,
    *,
    projection: dict[str, Any],
    current_candidate: dict[str, Any],
) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise BrainAuthoringError("BA_AUTHORING_TYPED_EDIT_NOT_OBJECT")
    allowed_top = {"schema", "projection_revision", "document_revision", "edits"}
    extra = sorted(set(raw) - allowed_top)
    if extra:
        raise BrainAuthoringError("BA_AUTHORING_TYPED_EDIT_ADDITIONAL_FIELD", ",".join(extra))
    if _stable_text(raw.get("schema")) != BRAIN_AUTHORING_TYPED_EDIT_SCHEMA:
        raise BrainAuthoringError("BA_AUTHORING_TYPED_EDIT_SCHEMA_INVALID")
    if _stable_text(raw.get("projection_revision")) != projection["projection_revision"]:
        raise BrainAuthoringError("BA_AUTHORING_TYPED_EDIT_PROJECTION_REVISION_MISMATCH")
    if _stable_text(raw.get("document_revision")) != projection["document_revision"]:
        raise BrainAuthoringError("BA_AUTHORING_TYPED_EDIT_DOCUMENT_REVISION_MISMATCH")
    edits_raw = raw.get("edits")
    if not isinstance(edits_raw, list):
        raise BrainAuthoringError("BA_AUTHORING_TYPED_EDIT_LIST_INVALID")
    max_edits = int(
        _typed_edit_response_schema(projection, current_candidate=current_candidate)["edit_count"]["max"]
    )
    if not (1 <= len(edits_raw) <= max_edits):
        raise BrainAuthoringError("BA_AUTHORING_TYPED_EDIT_BUDGET_INVALID", str(len(edits_raw)))

    allowed_authoring_ids = {item["authoring_id"] for item in projection["nodes"]}
    allowed_resource_refs = {item["ref_id"] for item in projection.get("authorized_resources", [])}
    ref_context = _typed_edit_reference_context(current_candidate)
    existing_ref_to_object_id = ref_context["existing_ref_to_object_id"]
    declared_local_refs: set[str] = set()
    edits: list[dict[str, Any]] = []
    for index, item in enumerate(edits_raw):
        if not isinstance(item, dict):
            raise BrainAuthoringError("BA_AUTHORING_TYPED_EDIT_ITEM_NOT_OBJECT", str(index))
        op = _stable_text(item.get("op"))
        if op not in _TYPED_EDIT_OPS:
            raise BrainAuthoringError("BA_AUTHORING_TYPED_EDIT_OP_INVALID", op)
        required_fields = _TYPED_EDIT_OP_FIELDS[op]
        if set(item) != required_fields:
            missing = sorted(required_fields - set(item))
            extra_fields = sorted(set(item) - required_fields)
            raise BrainAuthoringError(
                "BA_AUTHORING_TYPED_EDIT_FIELDS_INVALID",
                f"{index}:{op}:missing={','.join(missing)}:extra={','.join(extra_fields)}",
            )
        normalized: dict[str, Any] = {"op": op}

        if op == "SET_PARAM":
            normalized["object_ref"] = _strict_typed_edit_object_ref(
                item.get("object_ref"),
                field_name="object_ref",
                existing_ref_to_object_id=existing_ref_to_object_id,
                declared_local_refs=declared_local_refs,
            )
            normalized["parameter"] = _identifier(item.get("parameter"), code="BA_AUTHORING_TYPED_EDIT_PARAMETER_INVALID")
            normalized["value"] = deepcopy(item.get("value"))
        elif op == "ADD_NODE":
            local_ref = _typed_edit_local_ref(item.get("local_ref"), code="BA_AUTHORING_TYPED_EDIT_LOCAL_REF_INVALID")
            if local_ref in declared_local_refs:
                raise BrainAuthoringError("BA_AUTHORING_TYPED_EDIT_LOCAL_REF_DUPLICATE", local_ref)
            normalized["local_ref"] = local_ref
            normalized["authoring_id"] = _stable_text(item.get("authoring_id"))
            if normalized["authoring_id"] not in allowed_authoring_ids:
                raise BrainAuthoringError("BA_AUTHORING_TYPED_EDIT_AUTHORING_ID_NOT_ALLOWED", normalized["authoring_id"])
            if not isinstance(item.get("params"), dict):
                raise BrainAuthoringError("BA_AUTHORING_TYPED_EDIT_PARAMS_INVALID", str(index))
            normalized["params"] = deepcopy(item.get("params"))
            declared_local_refs.add(local_ref)
        elif op in {"REMOVE_NODE", "SET_ENTRY"}:
            normalized["object_ref"] = _strict_typed_edit_object_ref(
                item.get("object_ref"),
                field_name="object_ref",
                existing_ref_to_object_id=existing_ref_to_object_id,
                declared_local_refs=declared_local_refs,
            )
        elif op in {"ADD_CONNECTION", "REMOVE_CONNECTION"}:
            normalized["kind"] = _stable_text(item.get("kind"))
            if normalized["kind"] not in _SUPPORTED_EDGE_KINDS:
                raise BrainAuthoringError("BA_AUTHORING_TYPED_EDIT_EDGE_KIND_INVALID", normalized["kind"])
            normalized["src_object_ref"] = _strict_typed_edit_object_ref(
                item.get("src_object_ref"),
                field_name="src_object_ref",
                existing_ref_to_object_id=existing_ref_to_object_id,
                declared_local_refs=declared_local_refs,
            )
            normalized["src_port"] = _identifier(item.get("src_port"), code="BA_AUTHORING_TYPED_EDIT_SRC_PORT_INVALID")
            normalized["dst_object_ref"] = _strict_typed_edit_object_ref(
                item.get("dst_object_ref"),
                field_name="dst_object_ref",
                existing_ref_to_object_id=existing_ref_to_object_id,
                declared_local_refs=declared_local_refs,
            )
            normalized["dst_port"] = _identifier(item.get("dst_port"), code="BA_AUTHORING_TYPED_EDIT_DST_PORT_INVALID")
        elif op in {"BIND_RESOURCE", "UNBIND_RESOURCE"}:
            normalized["ref_id"] = _stable_text(item.get("ref_id"))
            if normalized["ref_id"] not in allowed_resource_refs:
                raise BrainAuthoringError("BA_AUTHORING_TYPED_EDIT_RESOURCE_REF_NOT_AUTHORIZED", normalized["ref_id"])
            normalized["dst_object_ref"] = _strict_typed_edit_object_ref(
                item.get("dst_object_ref"),
                field_name="dst_object_ref",
                existing_ref_to_object_id=existing_ref_to_object_id,
                declared_local_refs=declared_local_refs,
            )
            normalized["dst_port"] = _identifier(item.get("dst_port"), code="BA_AUTHORING_TYPED_EDIT_DST_PORT_INVALID")
        edits.append(normalized)
    return {
        "schema": BRAIN_AUTHORING_TYPED_EDIT_SCHEMA,
        "projection_revision": projection["projection_revision"],
        "document_revision": projection["document_revision"],
        "edits": edits,
    }


@dataclass(frozen=True, slots=True)
class _AppliedTypedEditPatch:
    candidate: dict[str, Any]
    allocated_node_ids: dict[str, str]
    allocated_connection_ids: tuple[str, ...]


def _apply_typed_edit_patch(
    current_candidate: dict[str, Any],
    patch: dict[str, Any],
    *,
    projection: dict[str, Any],
    registry: NodeRegistry,
    reserved_object_ids: Iterable[str] = (),
    reserved_edge_ids: Iterable[str] = (),
) -> _AppliedTypedEditPatch:
    current = _strict_candidate(current_candidate, projection=projection)
    strict_patch = _strict_typed_edit_patch(
        patch,
        projection=projection,
        current_candidate=current,
    )
    candidate = deepcopy(current)
    ref_context = _typed_edit_reference_context(current)
    existing_ref_to_object_id = ref_context["existing_ref_to_object_id"]
    local_object_ids: dict[str, str] = {}
    used_object_ids = {item["object_id"] for item in candidate["nodes"]}
    used_object_ids.update(_stable_text(item) for item in reserved_object_ids if _stable_text(item))
    used_edge_ids = {item["edge_id"] for item in candidate["connections"]}
    used_edge_ids.update(_stable_text(item) for item in reserved_edge_ids if _stable_text(item))
    allocated_connection_ids: list[str] = []

    def allocate_internal_id(prefix: str, used: set[str]) -> str:
        index = 1
        while True:
            value = f"koyori_{prefix}_{index}"
            if value not in used:
                used.add(value)
                return value
            index += 1

    def resolve_object_ref(object_ref: dict[str, str]) -> str:
        if _TYPED_EDIT_EXISTING_REF_FIELD in object_ref:
            try:
                return existing_ref_to_object_id[object_ref[_TYPED_EDIT_EXISTING_REF_FIELD]]
            except KeyError as exc:  # strict patch validation should prevent this
                raise BrainAuthoringError(
                    "BA_AUTHORING_TYPED_EDIT_EXISTING_OBJECT_REF_UNKNOWN",
                    object_ref[_TYPED_EDIT_EXISTING_REF_FIELD],
                ) from exc
        try:
            return local_object_ids[object_ref[_TYPED_EDIT_LOCAL_REF_FIELD]]
        except KeyError as exc:  # strict patch ordering should prevent this
            raise BrainAuthoringError(
                "BA_AUTHORING_TYPED_EDIT_LOCAL_REF_NOT_MATERIALIZED",
                object_ref[_TYPED_EDIT_LOCAL_REF_FIELD],
            ) from exc

    def node_index(object_id: str) -> int:
        for index, node in enumerate(candidate["nodes"]):
            if node["object_id"] == object_id:
                return index
        raise BrainAuthoringError("BA_AUTHORING_TYPED_EDIT_NODE_UNKNOWN", object_id)

    for edit_index, edit in enumerate(strict_patch["edits"], start=1):
        op = edit["op"]
        if op == "SET_PARAM":
            object_id = resolve_object_ref(edit["object_ref"])
            idx = node_index(object_id)
            node = candidate["nodes"][idx]
            projected = next((item for item in projection["nodes"] if item["authoring_id"] == node["authoring_id"]), None)
            allowed_params = {item["name"] for item in (projected or {}).get("params", [])}
            if edit["parameter"] not in allowed_params:
                raise BrainAuthoringError(
                    "BA_AUTHORING_TYPED_EDIT_PARAMETER_UNKNOWN",
                    f"{object_id}.{edit['parameter']}",
                )
            spec = registry.get(node["authoring_id"])
            param_spec = next((item for item in spec.params if item.name == edit["parameter"]), None)
            if param_spec is None:
                raise BrainAuthoringError(
                    "BA_AUTHORING_TYPED_EDIT_PARAMETER_UNKNOWN",
                    f"{object_id}.{edit['parameter']}",
                )
            param_errors = validate_param_value(param_spec, edit["value"])
            if param_errors:
                raise BrainAuthoringError(
                    "BA_AUTHORING_TYPED_EDIT_PARAMETER_VALUE_INVALID",
                    f"{object_id}.{edit['parameter']}:" + "; ".join(param_errors),
                )
            node["params"][edit["parameter"]] = deepcopy(edit["value"])
        elif op == "ADD_NODE":
            spec = registry.get(edit["authoring_id"])
            declared_params = {item.name: item for item in spec.params}
            unknown = sorted(set(edit["params"]) - set(declared_params))
            if unknown:
                raise BrainAuthoringError(
                    "BA_AUTHORING_TYPED_EDIT_PARAMETER_UNKNOWN",
                    f"{edit['authoring_id']}:{','.join(unknown)}",
                )
            for param_name, param_value in edit["params"].items():
                param_errors = validate_param_value(declared_params[param_name], param_value)
                if param_errors:
                    raise BrainAuthoringError(
                        "BA_AUTHORING_TYPED_EDIT_PARAMETER_VALUE_INVALID",
                        f"{edit['authoring_id']}.{param_name}:" + "; ".join(param_errors),
                    )
            object_id = allocate_internal_id("node", used_object_ids)
            local_object_ids[edit["local_ref"]] = object_id
            candidate["nodes"].append(
                {
                    "object_id": object_id,
                    "authoring_id": edit["authoring_id"],
                    "params": deepcopy(edit["params"]),
                }
            )
        elif op == "REMOVE_NODE":
            object_id = resolve_object_ref(edit["object_ref"])
            idx = node_index(object_id)
            candidate["nodes"].pop(idx)
        elif op == "ADD_CONNECTION":
            edge_id = allocate_internal_id("edge", used_edge_ids)
            allocated_connection_ids.append(edge_id)
            candidate["connections"].append(
                {
                    "edge_id": edge_id,
                    "kind": edit["kind"],
                    "src_object_id": resolve_object_ref(edit["src_object_ref"]),
                    "src_port": edit["src_port"],
                    "dst_object_id": resolve_object_ref(edit["dst_object_ref"]),
                    "dst_port": edit["dst_port"],
                }
            )
        elif op == "REMOVE_CONNECTION":
            selector = {
                "kind": edit["kind"],
                "src_object_id": resolve_object_ref(edit["src_object_ref"]),
                "src_port": edit["src_port"],
                "dst_object_id": resolve_object_ref(edit["dst_object_ref"]),
                "dst_port": edit["dst_port"],
            }
            matching = [
                index
                for index, edge in enumerate(candidate["connections"])
                if all(edge.get(key) == value for key, value in selector.items())
            ]
            if not matching:
                raise BrainAuthoringError(
                    "BA_AUTHORING_TYPED_EDIT_CONNECTION_SELECTOR_UNKNOWN",
                    f"edit_index={edit_index}:{_canonical_json(selector)}",
                )
            if len(matching) != 1:
                raise BrainAuthoringError(
                    "BA_AUTHORING_TYPED_EDIT_CONNECTION_SELECTOR_AMBIGUOUS",
                    f"edit_index={edit_index}:matches={len(matching)}:{_canonical_json(selector)}",
                )
            candidate["connections"].pop(matching[0])
        elif op == "SET_ENTRY":
            object_id = resolve_object_ref(edit["object_ref"])
            node_index(object_id)
            candidate["entry_object_id"] = object_id
        elif op == "BIND_RESOURCE":
            row = {
                "ref_id": edit["ref_id"],
                "dst_object_id": resolve_object_ref(edit["dst_object_ref"]),
                "dst_port": edit["dst_port"],
            }
            if row in candidate["resource_refs"]:
                raise BrainAuthoringError(
                    "BA_AUTHORING_TYPED_EDIT_RESOURCE_BINDING_ALREADY_EXISTS",
                    f"edit_index={edit_index}",
                )
            candidate["resource_refs"].append(row)
        elif op == "UNBIND_RESOURCE":
            row = {
                "ref_id": edit["ref_id"],
                "dst_object_id": resolve_object_ref(edit["dst_object_ref"]),
                "dst_port": edit["dst_port"],
            }
            try:
                candidate["resource_refs"].remove(row)
            except ValueError as exc:
                raise BrainAuthoringError(
                    "BA_AUTHORING_TYPED_EDIT_RESOURCE_BINDING_UNKNOWN",
                    f"edit_index={edit_index}",
                ) from exc

    try:
        strict_candidate = _strict_candidate(candidate, projection=projection)
    except BrainAuthoringError as exc:
        limits = projection.get("limits") if isinstance(projection.get("limits"), dict) else {}
        if exc.code == "EBA0_CANDIDATE_RESOURCE_BUDGET_EXCEEDED":
            raise BrainAuthoringError(
                exc.code,
                (
                    f"current={len(current.get('resource_refs', []))};final={len(candidate.get('resource_refs', []))};"
                    f"limit={int(limits.get('max_resource_refs', 0) or 0)};"
                    "BIND_RESOURCE_is_additive_and_does_not_replace_existing_bindings;"
                    "if_moving_a_bound_resource_UNBIND_RESOURCE_must_precede_BIND_RESOURCE_in_the_same_patch"
                ),
            ) from exc
        if exc.code == "BA0_CANDIDATE_NODE_BUDGET_INVALID":
            raise BrainAuthoringError(
                exc.code,
                (
                    f"current={len(current.get('nodes', []))};final={len(candidate.get('nodes', []))};"
                    f"limit={int(limits.get('max_nodes', 0) or 0)};"
                    "ADD_NODE_is_additive_and_does_not_replace_existing_nodes"
                ),
            ) from exc
        if exc.code == "BA0_CANDIDATE_CONNECTION_BUDGET_EXCEEDED":
            raise BrainAuthoringError(
                exc.code,
                (
                    f"current={len(current.get('connections', []))};final={len(candidate.get('connections', []))};"
                    f"limit={int(limits.get('max_connections', 0) or 0)};"
                    "ADD_CONNECTION_is_additive_and_does_not_replace_existing_connections"
                ),
            ) from exc
        raise

    return _AppliedTypedEditPatch(
        candidate=strict_candidate,
        allocated_node_ids=deepcopy(local_object_ids),
        allocated_connection_ids=tuple(allocated_connection_ids),
    )


@dataclass(frozen=True, slots=True)
class _ProviderTypedEditAttempt:
    patch: dict[str, Any] | None
    raw_patch: dict[str, Any] | None = None
    error_code: str = ""
    detail: str = ""


def _provider_typed_edit(
    *,
    provider: ConstrainedGoalModelProvider,
    request: BrainAuthoringCycleRequest,
    projection: dict[str, Any],
    goal_id: str,
    repair_candidate: dict[str, Any],
    diagnostic: BrainAuthoringDiagnostic,
    request_index: int,
    revision_budget_remaining: int,
    document_is_new: bool = True,
) -> _ProviderTypedEditAttempt:
    request_id = _digest(
        "brain_authoring_typed_edit_request",
        {
            "goal_id": goal_id,
            "projection_revision": projection["projection_revision"],
            "document_revision": projection["document_revision"],
            "provider_id": request.provider_id,
            "model_id": request.model_id,
            "request_index": int(request_index),
            "diagnostic": diagnostic.to_dict(),
        },
        length=32,
    )
    payload: dict[str, Any] = {
        "schema": BRAIN_AUTHORING_REQUEST_SCHEMA,
        "request_id": request_id,
        "run_id": "",
        "provider_id": request.provider_id,
        "model_id": request.model_id,
        "timeout_ms": int(request.provider_timeout_ms),
        "goal": {"text": _normalize_goal_text(request.goal_text), "locale": request.locale, "goal_id": goal_id},
        "document": {
            "project_name": request.project_name,
            "document_revision": projection["document_revision"],
            "is_new_document": bool(document_is_new),
        },
        "authoring_projection": deepcopy(projection),
        "response_schema": _typed_edit_response_schema(projection, current_candidate=repair_candidate),
        "repair_context": {
            "current_candidate": _typed_edit_public_candidate_view(repair_candidate),
            "state_budget": _typed_edit_budget_ledger(repair_candidate, projection=projection),
            "diagnostic": diagnostic.to_dict(),
            "revision_budget_remaining": int(revision_budget_remaining),
            "revision_mode": "typed_graph_edit",
            "typed_edit_protocol": {
                "operations": sorted(_TYPED_EDIT_OPS),
                "application": "ordered_mechanical_application_only",
                "per_operation_discriminated_schema": True,
                "new_node_identity": "product_owned_internal_object_id_from_add_node_local_ref",
                "new_connection_identity": "product_owned_internal_edge_id",
                "object_ref_shape": "either {existing_ref: opaque_existing_handle} or {local_ref: new_patch_local_ref}",
                "existing_ref_rule": "use only existing_ref handles published in current_candidate.nodes; internal object_id is not exposed",
                "local_ref_rule": "ADD_NODE local_ref must start with new_ and must appear before any later operation that references it",
                "remove_connection": "exact_connection_selector_without_edge_id",
                "complete_candidate_return_forbidden": True,
                "backend_graph_repair": False,
                "additive_operation_semantics": True,
                "result_budget_applies_to_final_candidate": True,
                "resource_rebind_rule": "when_at_capacity_UNBIND_RESOURCE_must_precede_BIND_RESOURCE_in_the_same_patch",
            },
            "instruction": (
                "Return only a bounded typed graph-edit patch, not the complete candidate. Select the smallest ordered edits that materially "
                "resolve the supplied diagnostic while preserving already-valid graph parts. This patch is a delta over current_candidate: unchanged nodes, connections, entry, and resource bindings remain automatically, so do not recreate or restate them. "
                "ADD_NODE, ADD_CONNECTION, and BIND_RESOURCE are strictly additive: they do not replace an existing node, connection, or binding. Before using any ADD_* or BIND_RESOURCE operation, inspect current_candidate and state_budget; if the required object/edge/binding already exists, reuse or mutate it instead of recreating it. "
                "If an existing node differs only by a parameter, use SET_PARAM. If an existing connection is wrong, REMOVE_CONNECTION that exact edge before adding a replacement. If a resource is already bound and the resource-binding budget is full, do not bind it again; to move it, UNBIND_RESOURCE the old exact binding before BIND_RESOURCE in the same patch. "
                "All node/connection/resource limits apply to the resulting candidate after the ordered patch, not merely to the edits list. ADD_NODE names a same-patch local_ref only; Koyori "
                "allocates the actual candidate object_id. ADD_CONNECTION never supplies edge_id; Koyori allocates it. Refer to existing nodes only through "
                "the opaque handles published as {existing_ref: existing_node_N}; refer to nodes added earlier in this patch as {local_ref: new_name}. "
                "Internal object_id/edge_id values are not part of this repair ABI. Koyori applies exactly "
                "the selected edits mechanically and then re-runs the normal candidate validator/materializer/compiler; Koyori will not infer missing graph changes."
            ),
        },
        "authority": {
            "candidate_only": True,
            "blueprint_mutation": False,
            "runtime_plan": False,
            "runner": False,
            "dispatch": False,
            "real_input": False,
            "shell": False,
            "raw_path": False,
            "memory_write": False,
            "direct_execution": False,
        },
    }
    result, _elapsed_ms, timed_out, exception = _invoke_provider_bounded(provider, payload, int(request.provider_timeout_ms))
    if timed_out:
        return _ProviderTypedEditAttempt(None, error_code="BA0_PROVIDER_TIMEOUT")
    if exception is not None:
        return _ProviderTypedEditAttempt(None, error_code="BA0_PROVIDER_EXCEPTION", detail=f"{type(exception).__name__}: {exception}")
    if not isinstance(result, ConstrainedGoalModelProviderResult):
        return _ProviderTypedEditAttempt(None, error_code="BA0_PROVIDER_RESULT_TYPE_INVALID", detail=type(result).__name__)
    if result.provider_id != request.provider_id or result.model_id != request.model_id or result.request_id != request_id:
        return _ProviderTypedEditAttempt(None, error_code="BA0_PROVIDER_IDENTITY_MISMATCH")
    if not result.ok:
        return _ProviderTypedEditAttempt(None, error_code=result.error_code or "BA0_PROVIDER_REJECTED", detail=result.detail)
    if not result.schema_constrained or result.candidate_count != 1 or result.finish_reason != "schema_complete":
        return _ProviderTypedEditAttempt(None, error_code="BA0_PROVIDER_SCHEMA_ATTESTATION_INVALID", detail=result.finish_reason)
    if result.tool_call_count != 0 or result.direct_execution or result.side_effect_performed:
        return _ProviderTypedEditAttempt(None, error_code="BA0_PROVIDER_AUTHORITY_VIOLATION")
    raw_patch = deepcopy(result.candidate) if isinstance(result.candidate, dict) else None
    try:
        patch = _strict_typed_edit_patch(result.candidate, projection=projection, current_candidate=repair_candidate)
        return _ProviderTypedEditAttempt(patch=patch, raw_patch=raw_patch)
    except BrainAuthoringError as exc:
        return _ProviderTypedEditAttempt(None, raw_patch=raw_patch, error_code=exc.code, detail=exc.detail)


def _invoke_provider_bounded(
    provider: ConstrainedGoalModelProvider,
    request_payload: dict[str, Any],
    timeout_ms: int,
) -> tuple[ConstrainedGoalModelProviderResult | None, int, bool, Exception | None]:
    bounded = getattr(provider, "invoke_bounded", None)
    if callable(bounded):
        result, elapsed_ms, timed_out, exception = bounded(request_payload, timeout_ms)
        return result, int(elapsed_ms or 0), bool(timed_out), exception

    queue: Queue[tuple[str, Any]] = Queue(maxsize=1)

    def worker() -> None:
        try:
            queue.put(("result", provider(deepcopy(request_payload))))
        except Exception as exc:  # pragma: no cover - public result covers behavior
            queue.put(("error", exc))

    started = monotonic()
    thread = Thread(target=worker, name="ba0-bounded-brain-authoring-provider", daemon=True)
    thread.start()
    thread.join(max(0.001, timeout_ms / 1000.0))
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


def _strict_candidate(
    raw: Any,
    *,
    projection: dict[str, Any],
) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise BrainAuthoringError("BA0_CANDIDATE_NOT_OBJECT")
    allowed_top = {
        "schema",
        "projection_revision",
        "document_revision",
        "entry_object_id",
        "nodes",
        "connections",
        "resource_refs",
    }
    extra = sorted(set(raw) - allowed_top)
    if extra:
        raise BrainAuthoringError("BA0_CANDIDATE_ADDITIONAL_FIELD", ",".join(extra))
    if _stable_text(raw.get("schema")) != BRAIN_AUTHORING_CANDIDATE_SCHEMA:
        raise BrainAuthoringError("BA0_CANDIDATE_SCHEMA_INVALID")
    if _stable_text(raw.get("projection_revision")) != projection["projection_revision"]:
        raise BrainAuthoringError("BA0_CANDIDATE_PROJECTION_REVISION_MISMATCH")
    if _stable_text(raw.get("document_revision")) != projection["document_revision"]:
        raise BrainAuthoringError("BA0_CANDIDATE_DOCUMENT_REVISION_MISMATCH")

    nodes_raw = raw.get("nodes")
    edges_raw = raw.get("connections")
    resources_raw = raw.get("resource_refs")
    if not isinstance(nodes_raw, list):
        raise BrainAuthoringError("BA0_CANDIDATE_NODES_INVALID")
    if not isinstance(edges_raw, list):
        raise BrainAuthoringError("BA0_CANDIDATE_CONNECTIONS_INVALID")
    if not isinstance(resources_raw, list):
        raise BrainAuthoringError("BA0_CANDIDATE_RESOURCE_REFS_INVALID")
    limits = projection["limits"]
    if not (1 <= len(nodes_raw) <= int(limits["max_nodes"])):
        raise BrainAuthoringError("BA0_CANDIDATE_NODE_BUDGET_INVALID", str(len(nodes_raw)))
    if len(edges_raw) > int(limits["max_connections"]):
        raise BrainAuthoringError("BA0_CANDIDATE_CONNECTION_BUDGET_EXCEEDED", str(len(edges_raw)))
    if len(resources_raw) > int(limits.get("max_resource_refs", 0)):
        raise BrainAuthoringError("EBA0_CANDIDATE_RESOURCE_BUDGET_EXCEEDED", str(len(resources_raw)))
    if resources_raw and not bool(projection.get("resource_authoring_enabled")):
        raise BrainAuthoringError("BA0_RESOURCE_REFS_NOT_AUTHORIZED")

    allowed_node_ids = {item["authoring_id"] for item in projection["nodes"]}
    param_names = {
        item["authoring_id"]: {param["name"] for param in item["params"]}
        for item in projection["nodes"]
    }
    nodes: list[dict[str, Any]] = []
    object_ids: set[str] = set()
    authoring_id_by_object: dict[str, str] = {}
    for index, item in enumerate(nodes_raw):
        if not isinstance(item, dict):
            raise BrainAuthoringError("BA0_CANDIDATE_NODE_NOT_OBJECT", str(index))
        extra_node = sorted(set(item) - {"object_id", "authoring_id", "params"})
        if extra_node:
            raise BrainAuthoringError("BA0_CANDIDATE_NODE_ADDITIONAL_FIELD", f"{index}:" + ",".join(extra_node))
        object_id = _identifier(item.get("object_id"), code="BA0_CANDIDATE_OBJECT_ID_INVALID")
        if object_id in object_ids:
            raise BrainAuthoringError("BA0_CANDIDATE_OBJECT_ID_DUPLICATE", object_id)
        object_ids.add(object_id)
        authoring_id = _stable_text(item.get("authoring_id"))
        if authoring_id not in allowed_node_ids:
            raise BrainAuthoringError("BA0_CANDIDATE_NODE_NOT_AUTHORIZED", authoring_id)
        params = item.get("params", {})
        if not isinstance(params, dict) or any(not isinstance(key, str) for key in params):
            raise BrainAuthoringError("BA0_CANDIDATE_PARAMS_INVALID", object_id)
        unknown_params = sorted(set(params) - param_names[authoring_id])
        if unknown_params:
            # Keep this as a bounded candidate diagnostic rather than silently
            # deleting unknown model output.
            raise BrainAuthoringError(
                "BA0_CANDIDATE_PARAM_UNDECLARED",
                f"object {object_id!r} contains undeclared params for {authoring_id}: {unknown_params}",
            )
        authoring_id_by_object[object_id] = authoring_id
        nodes.append({"object_id": object_id, "authoring_id": authoring_id, "params": deepcopy(params)})

    entry_object_id = _identifier(raw.get("entry_object_id"), code="BA0_CANDIDATE_ENTRY_OBJECT_ID_INVALID")
    if entry_object_id not in object_ids:
        raise BrainAuthoringError("BA0_CANDIDATE_ENTRY_OBJECT_UNKNOWN", entry_object_id)
    entry_capable_ids = {
        item["authoring_id"] for item in projection["nodes"] if item.get("entry_capable") is True
    }
    if authoring_id_by_object[entry_object_id] not in entry_capable_ids:
        raise BrainAuthoringError("BA0_CANDIDATE_ENTRY_OBJECT_NOT_ENTRY_CAPABLE", entry_object_id)

    connections: list[dict[str, Any]] = []
    edge_ids: set[str] = set()
    for index, item in enumerate(edges_raw):
        if not isinstance(item, dict):
            raise BrainAuthoringError("BA0_CANDIDATE_CONNECTION_NOT_OBJECT", str(index))
        allowed_edge = {"edge_id", "kind", "src_object_id", "src_port", "dst_object_id", "dst_port"}
        extra_edge = sorted(set(item) - allowed_edge)
        if extra_edge:
            raise BrainAuthoringError("BA0_CANDIDATE_CONNECTION_ADDITIONAL_FIELD", f"{index}:" + ",".join(extra_edge))
        edge_id = _identifier(item.get("edge_id"), code="BA0_CANDIDATE_EDGE_ID_INVALID")
        if edge_id in edge_ids:
            raise BrainAuthoringError("BA0_CANDIDATE_EDGE_ID_DUPLICATE", edge_id)
        edge_ids.add(edge_id)
        kind = _stable_text(item.get("kind"))
        if kind not in _SUPPORTED_EDGE_KINDS:
            raise BrainAuthoringError("BA0_CANDIDATE_EDGE_KIND_INVALID", kind)
        src_object_id = _identifier(item.get("src_object_id"), code="BA0_CANDIDATE_EDGE_OBJECT_ID_INVALID")
        dst_object_id = _identifier(item.get("dst_object_id"), code="BA0_CANDIDATE_EDGE_OBJECT_ID_INVALID")
        if src_object_id not in object_ids or dst_object_id not in object_ids:
            raise BrainAuthoringError("BA0_CANDIDATE_EDGE_OBJECT_UNKNOWN", f"{src_object_id}->{dst_object_id}")
        src_port = _identifier(item.get("src_port"), code="BA0_CANDIDATE_EDGE_PORT_INVALID")
        dst_port = _identifier(item.get("dst_port"), code="BA0_CANDIDATE_EDGE_PORT_INVALID")
        connections.append(
            {
                "edge_id": edge_id,
                "kind": kind,
                "src_object_id": src_object_id,
                "src_port": src_port,
                "dst_object_id": dst_object_id,
                "dst_port": dst_port,
            }
        )

    authorized_by_ref = {item["ref_id"]: item for item in projection.get("authorized_resources", [])}
    resource_refs: list[dict[str, str]] = []
    resource_targets: set[tuple[str, str]] = set()
    for index, item in enumerate(resources_raw):
        if not isinstance(item, dict):
            raise BrainAuthoringError("EBA0_CANDIDATE_RESOURCE_REF_NOT_OBJECT", str(index))
        extra_resource = sorted(set(item) - {"ref_id", "dst_object_id", "dst_port"})
        if extra_resource:
            raise BrainAuthoringError(
                "EBA0_CANDIDATE_RESOURCE_REF_ADDITIONAL_FIELD", f"{index}:" + ",".join(extra_resource)
            )
        ref_id = _stable_text(item.get("ref_id"))
        grant = authorized_by_ref.get(ref_id)
        if grant is None:
            raise BrainAuthoringError("EBA0_CANDIDATE_RESOURCE_REF_NOT_AUTHORIZED", ref_id)
        dst_object_id = _identifier(item.get("dst_object_id"), code="EBA0_CANDIDATE_RESOURCE_DST_OBJECT_INVALID")
        if dst_object_id not in object_ids:
            raise BrainAuthoringError("EBA0_CANDIDATE_RESOURCE_DST_OBJECT_UNKNOWN", dst_object_id)
        dst_port = _identifier(item.get("dst_port"), code="EBA0_CANDIDATE_RESOURCE_DST_PORT_INVALID")
        target = next(
            (
                row for row in grant.get("compatible_targets", [])
                if row.get("dst_authoring_id") == authoring_id_by_object[dst_object_id]
                and row.get("dst_port") == dst_port
            ),
            None,
        )
        if target is None:
            raise BrainAuthoringError(
                "EBA0_CANDIDATE_RESOURCE_TARGET_INCOMPATIBLE", f"{ref_id}->{dst_object_id}.{dst_port}"
            )
        target_key = (dst_object_id, dst_port)
        if target_key in resource_targets and not bool(target.get("accepts_multiple")):
            raise BrainAuthoringError(
                "EBA0_CANDIDATE_RESOURCE_TARGET_DUPLICATE", f"{dst_object_id}.{dst_port}"
            )
        resource_targets.add(target_key)
        resource_refs.append({"ref_id": ref_id, "dst_object_id": dst_object_id, "dst_port": dst_port})

    incoming_resource_edges = {
        (edge["dst_object_id"], edge["dst_port"])
        for edge in connections
        if edge.get("kind") == "resource"
    }
    projected_node_by_id = {item["authoring_id"]: item for item in projection["nodes"]}
    for node in nodes:
        projected = projected_node_by_id[node["authoring_id"]]
        for port in projected.get("ports", []):
            if not (
                port.get("direction") == "input"
                and port.get("connection_role") == "resource"
                and port.get("required") is True
            ):
                continue
            key = (node["object_id"], port["port_id"])
            if key not in incoming_resource_edges and key not in resource_targets:
                raise BrainAuthoringError(
                    "EBA0_CANDIDATE_REQUIRED_RESOURCE_UNBOUND", f"{node['object_id']}.{port['port_id']}"
                )

    return {
        "schema": BRAIN_AUTHORING_CANDIDATE_SCHEMA,
        "projection_revision": projection["projection_revision"],
        "document_revision": projection["document_revision"],
        "entry_object_id": entry_object_id,
        "nodes": nodes,
        "connections": connections,
        "resource_refs": resource_refs,
    }


@dataclass(frozen=True, slots=True)
class _ProviderCandidateAttempt:
    candidate: dict[str, Any] | None
    raw_candidate: dict[str, Any] | None = None
    error_code: str = ""
    detail: str = ""


def _provider_candidate(
    *,
    provider: ConstrainedGoalModelProvider,
    request: BrainAuthoringCycleRequest,
    projection: dict[str, Any],
    goal_id: str,
    repair_candidate: dict[str, Any] | None = None,
    diagnostic: BrainAuthoringDiagnostic | None = None,
    request_index: int,
    revision_budget_remaining: int | None = None,
) -> _ProviderCandidateAttempt:
    request_id = _digest(
        "brain_authoring_request",
        {
            "goal_id": goal_id,
            "projection_revision": projection["projection_revision"],
            "document_revision": projection["document_revision"],
            "provider_id": request.provider_id,
            "model_id": request.model_id,
            "request_index": int(request_index),
            "repair": diagnostic.to_dict() if diagnostic else None,
        },
        length=32,
    )
    payload: dict[str, Any] = {
        "schema": BRAIN_AUTHORING_REQUEST_SCHEMA,
        "request_id": request_id,
        "run_id": "",
        "provider_id": request.provider_id,
        "model_id": request.model_id,
        "timeout_ms": int(request.provider_timeout_ms),
        "goal": {"text": _normalize_goal_text(request.goal_text), "locale": request.locale, "goal_id": goal_id},
        "document": {
            "project_name": request.project_name,
            "document_revision": projection["document_revision"],
            "is_new_document": True,
        },
        "authoring_projection": deepcopy(projection),
        "response_schema": _response_schema(projection),
        "authority": {
            "candidate_only": True,
            "blueprint_mutation": False,
            "runtime_plan": False,
            "runner": False,
            "dispatch": False,
            "real_input": False,
            "shell": False,
            "raw_path": False,
            "memory_write": False,
            "direct_execution": False,
        },
    }
    if diagnostic is not None and repair_candidate is not None:
        remaining = int(request.max_repairs if revision_budget_remaining is None else revision_budget_remaining)
        if remaining < 1 or remaining > int(request.max_repairs):
            raise BrainAuthoringError("BA_AUTHORING_REVISION_BUDGET_REMAINING_INVALID", str(remaining))
        payload["repair_context"] = {
            "current_candidate": deepcopy(repair_candidate),
            "diagnostic": diagnostic.to_dict(),
            "revision_budget_remaining": remaining,
            "instruction": (
                "Return the complete revised candidate. Make a material graph/edge/parameter/resource-reference change when the supplied "
                "diagnostic is not already satisfied; do not merely echo the unchanged candidate. Preserve the user goal and other valid graph parts."
            ),
        }

    result, _elapsed_ms, timed_out, exception = _invoke_provider_bounded(
        provider, payload, int(request.provider_timeout_ms)
    )
    if timed_out:
        return _ProviderCandidateAttempt(None, error_code="BA0_PROVIDER_TIMEOUT")
    if exception is not None:
        return _ProviderCandidateAttempt(None, error_code="BA0_PROVIDER_EXCEPTION", detail=f"{type(exception).__name__}: {exception}")
    if not isinstance(result, ConstrainedGoalModelProviderResult):
        return _ProviderCandidateAttempt(None, error_code="BA0_PROVIDER_RESULT_TYPE_INVALID", detail=type(result).__name__)
    if result.provider_id != request.provider_id or result.model_id != request.model_id or result.request_id != request_id:
        return _ProviderCandidateAttempt(None, error_code="BA0_PROVIDER_IDENTITY_MISMATCH")
    if not result.ok:
        return _ProviderCandidateAttempt(None, error_code=result.error_code or "BA0_PROVIDER_REJECTED", detail=result.detail)
    if not result.schema_constrained or result.candidate_count != 1 or result.finish_reason != "schema_complete":
        return _ProviderCandidateAttempt(None, error_code="BA0_PROVIDER_SCHEMA_ATTESTATION_INVALID", detail=result.finish_reason)
    if result.tool_call_count != 0 or result.direct_execution or result.side_effect_performed:
        return _ProviderCandidateAttempt(None, error_code="BA0_PROVIDER_AUTHORITY_VIOLATION")
    raw_candidate = deepcopy(result.candidate) if isinstance(result.candidate, dict) else None
    try:
        candidate = _strict_candidate(result.candidate, projection=projection)
        return _ProviderCandidateAttempt(candidate, raw_candidate=raw_candidate)
    except BrainAuthoringError as exc:
        return _ProviderCandidateAttempt(None, raw_candidate=raw_candidate, error_code=exc.code, detail=exc.detail)


def _canonical_catalog(registry: NodeRegistry) -> CapabilityCatalogSnapshot:
    """Reuse the existing product-owned capability catalog truth without creating a parallel registry."""
    return build_capability_catalog_snapshot(registry)


def _materialize_candidate(
    candidate: dict[str, Any],
    *,
    request: BrainAuthoringCycleRequest,
    registry: NodeRegistry,
    catalog: CapabilityCatalogSnapshot,
    goal_id: str,
) -> MaterializedBlueprintDraft:
    descriptor_map = {item.capability_id: item for item in catalog.descriptors if item.source_kind == SOURCE_NODE_SPEC}
    selections: list[CompositionSelection] = []
    objects: list[BlueprintDraftObjectSpec] = []
    requirement_by_object: dict[str, str] = {}
    for index, node in enumerate(candidate["nodes"]):
        object_id = node["object_id"]
        authoring_id = node["authoring_id"]
        descriptor = descriptor_map.get(authoring_id)
        if descriptor is None:
            raise BrainAuthoringError("BA0_DESCRIPTOR_NOT_IN_SAFE_CATALOG", authoring_id)
        requirement_id = f"req_{index + 1}_{object_id}"
        requirement_by_object[object_id] = requirement_id
        selections.append(
            CompositionSelection(
                requirement_id=requirement_id,
                descriptor_id=descriptor.descriptor_id,
                capability_id=descriptor.capability_id,
                source_kind=descriptor.source_kind,
            )
        )
        objects.append(
            BlueprintDraftObjectSpec.create(
                requirement_id,
                object_id,
                title=descriptor.display_name or authoring_id,
                params=node["params"],
                x=float(index * 320),
                y=0.0,
            )
        )
    edges = tuple(
        BlueprintDraftEdgeSpec(
            edge["edge_id"],
            edge["kind"],
            requirement_by_object[edge["src_object_id"]],
            edge["src_port"],
            requirement_by_object[edge["dst_object_id"]],
            edge["dst_port"],
        )
        for edge in candidate["connections"]
    )
    proposal_payload = {
        "goal_id": goal_id,
        "catalog_revision": catalog.catalog_revision,
        "nodes": candidate["nodes"],
        "connections": candidate["connections"],
    }
    proposal = CompositionProposal(
        proposal_id=_digest("brain_authoring_proposal", proposal_payload, length=32),
        query_id=_digest("brain_authoring_query", {"goal_id": goal_id, "projection": candidate["projection_revision"]}, length=32),
        goal_id=goal_id,
        catalog_revision=catalog.catalog_revision,
        selections=tuple(selections),
        gaps=(),
    )
    recipe = BlueprintDraftRecipe(
        recipe_id=_digest("brain_authoring_recipe", proposal_payload, length=32),
        project_name=request.project_name,
        entry_requirement_id=requirement_by_object[candidate["entry_object_id"]],
        objects=tuple(objects),
        edges=edges,
    )
    grant_by_ref = {
        item["ref_id"]: item for item in build_safe_brain_authoring_projection(
            registry,
            allowed_authoring_ids=request.allowed_authoring_ids,
            document_revision=request.document_revision,
            max_nodes=request.max_nodes,
            max_connections=request.max_connections,
            authorized_resources=_load_authorized_brain_resources(request, registry, tuple(request.allowed_authoring_ids)),
            max_resource_refs=request.max_resource_refs,
        ).get("authorized_resources", [])
    }
    resource_bindings: list[BlueprintDraftSeedResourceBinding] = []
    for item in candidate.get("resource_refs", []):
        grant = grant_by_ref.get(item["ref_id"])
        if grant is None:
            raise BrainAuthoringError("EBA0_RESOURCE_REF_RESOLUTION_FAILED", item["ref_id"])
        resource_bindings.append(
            BlueprintDraftSeedResourceBinding(
                resource_type=grant["resource_type"],
                dst_requirement_id=requirement_by_object[item["dst_object_id"]],
                dst_port=item["dst_port"],
            )
        )
    return materialize_blueprint_draft(
        proposal,
        catalog,
        recipe,
        registry,
        target_path=request.target_path(),
        seed_blueprint_path=request.resource_seed_path(),
        seed_entry_handoff=False if request.resource_seed_path() is not None else True,
        seed_resource_bindings=tuple(resource_bindings) if request.resource_seed_path() is not None else None,
    )


def _candidate_connection(candidate: dict[str, Any], edge_id: str) -> dict[str, Any] | None:
    return next((item for item in candidate.get("connections", []) if item.get("edge_id") == edge_id), None)


_CANDIDATE_REPAIRABLE_CODES = frozenset({
    "BA0_CANDIDATE_ENTRY_OBJECT_UNKNOWN",
    "BA0_CANDIDATE_ENTRY_OBJECT_NOT_ENTRY_CAPABLE",
    "BA0_CANDIDATE_OBJECT_ID_DUPLICATE",
    "BA0_CANDIDATE_PARAM_UNDECLARED",
    "BA0_CANDIDATE_EDGE_ID_DUPLICATE",
    "BA0_CANDIDATE_EDGE_OBJECT_UNKNOWN",
    "EBA0_CANDIDATE_RESOURCE_REF_NOT_AUTHORIZED",
    "EBA0_CANDIDATE_RESOURCE_DST_OBJECT_UNKNOWN",
    "EBA0_CANDIDATE_RESOURCE_TARGET_INCOMPATIBLE",
    "EBA0_CANDIDATE_RESOURCE_TARGET_DUPLICATE",
    "EBA0_CANDIDATE_REQUIRED_RESOURCE_UNBOUND",
})


def _diagnostic_from_candidate_error(
    code: str,
    detail: str,
    *,
    candidate: dict[str, Any],
    projection: dict[str, Any],
    document_revision: str,
) -> BrainAuthoringDiagnostic:
    message = str(detail or code)
    node = ""
    port = ""
    parameter = ""
    edge_id = ""
    if code == "BA0_CANDIDATE_ENTRY_OBJECT_UNKNOWN":
        entry = _stable_text(candidate.get("entry_object_id")) or _stable_text(detail)
        node = entry
        message = (
            f"entry_object_id {entry!r} must reference one declared nodes[].object_id value. "
            "object_id is the candidate-local node identity; authoring_id is the node type identity. "
            "Choose a declared node whose projected entry_capable value is true."
        )
    elif code == "BA0_CANDIDATE_ENTRY_OBJECT_NOT_ENTRY_CAPABLE":
        entry = _stable_text(candidate.get("entry_object_id")) or _stable_text(detail)
        node = entry
        authoring_id = ""
        for item in candidate.get("nodes", []):
            if isinstance(item, dict) and _stable_text(item.get("object_id")) == entry:
                authoring_id = _stable_text(item.get("authoring_id"))
                break
        message = (
            f"entry_object_id {entry!r} references declared node type {authoring_id!r}, but that node type is not "
            "entry-capable in the current product-owned projection. Choose a declared node whose projected "
            "entry_capable value is true."
        )
    elif code == "BA0_CANDIDATE_OBJECT_ID_DUPLICATE":
        node = _stable_text(detail)
        message = f"nodes[].object_id values must be unique; duplicate object_id: {node!r}."
    elif code == "BA0_CANDIDATE_EDGE_ID_DUPLICATE":
        edge_id = _stable_text(detail)
        message = f"connections[].edge_id values must be unique; duplicate edge_id: {edge_id!r}."
    elif code == "BA0_CANDIDATE_EDGE_OBJECT_UNKNOWN":
        message = (
            f"Connection object references must use object_id values declared in nodes[]; invalid reference: {detail}."
        )
    elif code == "BA0_CANDIDATE_PARAM_UNDECLARED":
        message = (
            f"{detail}. Use only parameters declared for that node type in the product-owned authoring projection; "
            "do not invent or rename parameters."
        )
    elif code.startswith("EBA0_CANDIDATE_RESOURCE_") or code == "EBA0_CANDIDATE_REQUIRED_RESOURCE_UNBOUND":
        message = (
            f"Opaque authorized resource binding is invalid: {detail or code}. Use only authorized_resources[].ref_id, "
            "bind it to one declared candidate node and one compatible projected resource input port, and ensure every "
            "required resource input is satisfied. Do not invent saved resource ids, provider nodes or raw resource values."
        )
    return BrainAuthoringDiagnostic(
        code=code,
        phase="candidate",
        document_revision=document_revision,
        node=node,
        port=port,
        parameter=parameter,
        edge_id=edge_id,
        message=message,
    )


def _candidate_error_repairable(code: str, raw_candidate: dict[str, Any] | None) -> bool:
    return isinstance(raw_candidate, dict) and str(code or "") in _CANDIDATE_REPAIRABLE_CODES


def _diagnostic_from_structured_row(
    row: dict[str, Any],
    *,
    document_revision: str,
) -> BrainAuthoringDiagnostic:
    """Project one canonical validator/compiler diagnostic without prose parsing."""

    code = _stable_text(row.get("code")) or "BRAIN_AUTHORING_STRUCTURED_DIAGNOSTIC_UNKNOWN"
    phase = _stable_text(row.get("phase")) or "validate"
    node = (
        _stable_text(row.get("node"))
        or _stable_text(row.get("dst_node"))
        or _stable_text(row.get("src_node"))
        or _stable_text(row.get("source_node_id"))
    )
    port = (
        _stable_text(row.get("port"))
        or _stable_text(row.get("dst_port"))
        or _stable_text(row.get("src_port"))
        or _stable_text(row.get("source_port_id"))
    )
    edge_id = _stable_text(row.get("edge_id")) or _stable_text(row.get("source_edge_id"))
    parameter = _stable_text(row.get("parameter"))
    message = _stable_text(row.get("message")) or code
    return BrainAuthoringDiagnostic(
        code=code,
        phase=phase,
        document_revision=document_revision,
        node=node,
        port=port,
        parameter=parameter,
        edge_id=edge_id,
        message=message,
    )


def project_blueprint_validation_diagnostic_for_brain(
    diagnostic: BlueprintValidationDiagnostic,
    *,
    document_revision: str,
) -> BrainAuthoringDiagnostic:
    """Convert a canonical Blueprint validator diagnostic into the Brain repair ABI."""

    if not isinstance(diagnostic, BlueprintValidationDiagnostic):
        raise BrainAuthoringError(
            "BA3_VALIDATION_DIAGNOSTIC_TYPE_INVALID", type(diagnostic).__name__
        )
    return _diagnostic_from_structured_row(
        diagnostic.to_dict(), document_revision=_stable_text(document_revision)
    )


def project_runtime_plan_compile_diagnostic_for_brain(
    diagnostic: RuntimePlanCompileDiagnostic,
    *,
    document_revision: str,
) -> BrainAuthoringDiagnostic:
    """Convert a canonical RuntimePlan compiler diagnostic into the Brain repair ABI."""

    if not isinstance(diagnostic, RuntimePlanCompileDiagnostic):
        raise BrainAuthoringError(
            "BA3_COMPILE_DIAGNOSTIC_TYPE_INVALID", type(diagnostic).__name__
        )
    return _diagnostic_from_structured_row(
        diagnostic.to_dict(), document_revision=_stable_text(document_revision)
    )


def _diagnostic_from_authoring_error(
    exc: BlueprintDraftAuthoringError,
    *,
    candidate: dict[str, Any],
    document_revision: str,
) -> BrainAuthoringDiagnostic:
    structured = tuple(getattr(exc, "structured_diagnostics", ()) or ())
    if structured:
        first = structured[0]
        if isinstance(first, dict):
            return _diagnostic_from_structured_row(
                first, document_revision=document_revision
            )

    # Legacy materializer diagnostics predate BA3's structured validator/compiler
    # surfaces.  Keep the bounded compatibility fallback here; BA3 does not
    # expand this prose parsing into a second validator.
    detail = str(exc.detail or "")
    node = ""
    port = ""
    parameter = ""
    edge_id = ""
    quoted = _QUOTED_RE.findall(detail)
    if quoted and "object" in detail:
        node = quoted[0]
    param_match = _PARAM_RE.search(detail)
    if param_match:
        parameter = param_match.group(1)

    if exc.code.startswith("BLUEPRINT_DRAFT_") and ("PORT" in exc.code or "EDGE" in exc.code):
        if quoted and "edge" in detail:
            edge_id = quoted[0]
        edge = _candidate_connection(candidate, edge_id) if edge_id else None
        if edge:
            if exc.code == "BLUEPRINT_DRAFT_SOURCE_PORT_UNKNOWN":
                node, port = edge["src_object_id"], edge["src_port"]
            elif exc.code == "BLUEPRINT_DRAFT_DESTINATION_PORT_UNKNOWN":
                node, port = edge["dst_object_id"], edge["dst_port"]
            else:
                node, port = edge["dst_object_id"], edge["dst_port"]

    phase = "materialize"
    if "STANDARD_VALIDATION" in exc.code:
        phase = "validate"
    elif "STANDARD_COMPILE" in exc.code:
        phase = "compile"
    return BrainAuthoringDiagnostic(
        code=exc.code,
        phase=phase,
        document_revision=document_revision,
        node=node,
        port=port,
        parameter=parameter,
        edge_id=edge_id,
        message=detail,
    )


def _repairable(diagnostic: BrainAuthoringDiagnostic) -> bool:
    return diagnostic.code in {
        "BLUEPRINT_DRAFT_PARAM_INVALID",
        "BLUEPRINT_DRAFT_REQUIRED_PARAM_MISSING",
        "BLUEPRINT_DRAFT_SOURCE_PORT_UNKNOWN",
        "BLUEPRINT_DRAFT_DESTINATION_PORT_UNKNOWN",
        "BLUEPRINT_DRAFT_EDGE_KIND_MISMATCH",
        "BLUEPRINT_DRAFT_EDGE_TYPE_MISMATCH",
        "BLUEPRINT_DRAFT_INPUT_CARDINALITY_EXCEEDED",
        "BLUEPRINT_DRAFT_STANDARD_VALIDATION_FAILED",
        "BLUEPRINT_DRAFT_STANDARD_COMPILE_FAILED",
        # BA3 canonical validator-origin diagnostics.
        "PARAM_REQUIRED_VALUE_MISSING",
        "PARAM_TYPE_MISMATCH",
        "PARAM_CHOICE_INVALID",
        "PARAM_VALUE_BELOW_MIN",
        "PARAM_VALUE_ABOVE_MAX",
        "PARAM_VALUE_NONFINITE",
        "PARAM_JSON_INVALID",
        "BLUEPRINT_NODE_PARAM_UNDECLARED",
        "BLUEPRINT_NODE_REQUIRED_PARAM_MISSING",
        "BLUEPRINT_EDGE_SRC_PORT_UNKNOWN",
        "BLUEPRINT_EDGE_DST_PORT_UNKNOWN",
        "BLUEPRINT_EDGE_KIND_UNSUPPORTED",
        "BLUEPRINT_EDGE_LAYER_MISMATCH",
        "BLUEPRINT_EDGE_PORT_TYPE_MISMATCH",
        "BLUEPRINT_ENTRY_NODE_UNKNOWN",
    }


def project_authoring_semantic_diagnostic_for_brain(
    *,
    code: str,
    message: str,
    document_revision: str,
    evidence: dict[str, Any] | None = None,
    node: str = "",
    port: str = "",
    parameter: str = "",
    edge_id: str = "",
) -> BrainAuthoringDiagnostic:
    """Project caller-owned authoring-semantic evidence into the bounded repair ABI.

    This adapter does not interpret the goal, choose nodes, or repair the graph.
    A caller that independently verifies authored-graph semantics may provide only
    bounded structured facts here; the same explicit Brain must still author the
    revision and the normal validator/compiler remain authoritative afterwards.
    """

    stable_code = _stable_text(code)
    stable_message = _stable_text(message)
    stable_revision = _stable_text(document_revision)
    if not stable_code:
        raise BrainAuthoringError("EBA0_SEMANTIC_DIAGNOSTIC_CODE_REQUIRED")
    if not stable_message:
        raise BrainAuthoringError("EBA0_SEMANTIC_DIAGNOSTIC_MESSAGE_REQUIRED")
    if not stable_revision:
        raise BrainAuthoringError("EBA0_SEMANTIC_DIAGNOSTIC_DOCUMENT_REVISION_REQUIRED")
    return BrainAuthoringDiagnostic(
        code=stable_code,
        phase="semantic",
        document_revision=stable_revision,
        message=stable_message,
        node=_stable_text(node),
        port=_stable_text(port),
        parameter=_stable_text(parameter),
        edge_id=_stable_text(edge_id),
        evidence=deepcopy(evidence or {}),
    )


def run_bounded_brain_authoring_revision(
    request: BrainAuthoringCycleRequest,
    registry: NodeRegistry,
    *,
    provider: ConstrainedGoalModelProvider | None,
    current_candidate: dict[str, Any],
    diagnostic: BrainAuthoringDiagnostic,
    repair_index: int = 1,
    revision_budget_remaining: int | None = None,
) -> BrainAuthoringCycleResult:
    """Run one bounded Brain revision within the caller's explicit repair budget.

    The caller supplies a current bounded candidate plus a structured diagnostic
    projected from the canonical validator/compiler.  Koyori does not modify the
    graph itself: the same explicit provider/model must return the revised graph,
    which is then revalidated through the existing candidate/materializer/standard
    validator/compiler path.
    """

    try:
        allowed_ids, authorized_resources = _prepare_authoring_context(request, registry)
    except BrainAuthoringError as exc:
        return BrainAuthoringCycleResult(
            ok=False,
            terminal_reason="REQUEST_INVALID",
            request=request,
            projection={},
            initial_candidate=deepcopy(current_candidate if isinstance(current_candidate, dict) else {}),
            diagnostic=diagnostic if isinstance(diagnostic, BrainAuthoringDiagnostic) else None,
            error_code=exc.code,
            detail=exc.detail,
        )
    if provider is None:
        return BrainAuthoringCycleResult(
            ok=False,
            terminal_reason="PROVIDER_UNAVAILABLE",
            request=request,
            projection={},
            initial_candidate=deepcopy(current_candidate if isinstance(current_candidate, dict) else {}),
            diagnostic=diagnostic if isinstance(diagnostic, BrainAuthoringDiagnostic) else None,
            error_code="BA0_PROVIDER_UNAVAILABLE",
        )
    if not isinstance(diagnostic, BrainAuthoringDiagnostic):
        return BrainAuthoringCycleResult(
            ok=False,
            terminal_reason="REVISION_DIAGNOSTIC_INVALID",
            request=request,
            projection={},
            initial_candidate=deepcopy(current_candidate if isinstance(current_candidate, dict) else {}),
            error_code="BA3_DIAGNOSTIC_TYPE_INVALID",
            detail=type(diagnostic).__name__,
        )
    if diagnostic.phase not in {"validate", "compile", "runtime", "semantic"}:
        return BrainAuthoringCycleResult(
            ok=False,
            terminal_reason="REVISION_DIAGNOSTIC_INVALID",
            request=request,
            projection={},
            initial_candidate=deepcopy(current_candidate if isinstance(current_candidate, dict) else {}),
            diagnostic=diagnostic,
            error_code="BA3_DIAGNOSTIC_PHASE_INVALID",
            detail=diagnostic.phase,
        )
    try:
        repair_number = int(repair_index)
        remaining = int(
            int(request.max_repairs) - repair_number + 1
            if revision_budget_remaining is None
            else revision_budget_remaining
        )
    except (TypeError, ValueError):
        repair_number = 0
        remaining = 0
    if repair_number < 1 or repair_number > int(request.max_repairs) or remaining < 1 or remaining > int(request.max_repairs):
        return BrainAuthoringCycleResult(
            ok=False,
            terminal_reason="REVISION_BUDGET_INVALID",
            request=request,
            projection={},
            initial_candidate=deepcopy(current_candidate if isinstance(current_candidate, dict) else {}),
            diagnostic=diagnostic,
            error_code="BA_AUTHORING_REVISION_BUDGET_INVALID",
            detail=f"repair_index={repair_index},remaining={revision_budget_remaining}",
        )

    projection = build_safe_brain_authoring_projection(
        registry,
        allowed_authoring_ids=allowed_ids,
        document_revision=request.document_revision,
        max_nodes=request.max_nodes,
        max_connections=request.max_connections,
        authorized_resources=authorized_resources,
        max_resource_refs=request.max_resource_refs,
        max_repairs=request.max_repairs,
    )
    if diagnostic.document_revision != projection["document_revision"]:
        return BrainAuthoringCycleResult(
            ok=False,
            terminal_reason="REVISION_DIAGNOSTIC_INVALID",
            request=request,
            projection=projection,
            initial_candidate=deepcopy(current_candidate if isinstance(current_candidate, dict) else {}),
            diagnostic=diagnostic,
            error_code="BA3_DIAGNOSTIC_DOCUMENT_REVISION_MISMATCH",
            detail=f"{diagnostic.document_revision!r}!={projection['document_revision']!r}",
        )
    try:
        current = _strict_candidate(current_candidate, projection=projection)
    except BrainAuthoringError as exc:
        return BrainAuthoringCycleResult(
            ok=False,
            terminal_reason="REVISION_SOURCE_CANDIDATE_INVALID",
            request=request,
            projection=projection,
            initial_candidate=deepcopy(current_candidate if isinstance(current_candidate, dict) else {}),
            diagnostic=diagnostic,
            error_code=exc.code,
            detail=exc.detail,
        )

    goal_id = _digest(
        "brain_authoring_goal",
        {"locale": request.locale, "text": _normalize_goal_text(request.goal_text)},
        length=32,
    )
    catalog = _canonical_catalog(registry)
    revised_attempt = _provider_candidate(
        provider=provider,
        request=request,
        projection=projection,
        goal_id=goal_id,
        repair_candidate=current,
        diagnostic=diagnostic,
        request_index=repair_number + 1,
        revision_budget_remaining=remaining,
    )
    revised = revised_attempt.candidate
    if revised is None:
        return BrainAuthoringCycleResult(
            ok=False,
            terminal_reason="REVISION_PROPOSAL_FAILED",
            request=request,
            projection=projection,
            initial_candidate=current,
            revised_candidate=deepcopy(revised_attempt.raw_candidate or {}),
            diagnostic=diagnostic,
            provider_calls=1,
            repairs_used=1,
            error_code=revised_attempt.error_code,
            detail=revised_attempt.detail,
        )
    if int(request.max_repairs) > 1 and _canonical_json(revised) == _canonical_json(current):
        no_progress_evidence = deepcopy(diagnostic.evidence or {})
        no_progress_evidence.update(
            {
                "candidate_unchanged": True,
                "previous_diagnostic_code": diagnostic.code,
                "repair_index": repair_number,
                "revision_budget_remaining_after_this_attempt": max(0, remaining - 1),
                "backend_graph_repair": False,
            }
        )
        no_progress = BrainAuthoringDiagnostic(
            code="BA_AUTHORING_REVISION_NO_PROGRESS",
            phase=diagnostic.phase,
            document_revision=diagnostic.document_revision,
            message=(
                "The previous bounded revision returned a canonically unchanged candidate, so the supplied diagnostic remains unresolved. "
                "A later bounded revision must materially change the complete candidate rather than echo it."
            ),
            node=diagnostic.node,
            port=diagnostic.port,
            parameter=diagnostic.parameter,
            edge_id=diagnostic.edge_id,
            evidence=no_progress_evidence,
        )
        return BrainAuthoringCycleResult(
            ok=False,
            terminal_reason="REVISION_NO_PROGRESS",
            request=request,
            projection=projection,
            initial_candidate=current,
            revised_candidate=revised,
            diagnostic=no_progress,
            provider_calls=1,
            repairs_used=1,
            error_code=no_progress.code,
            detail=no_progress.message,
        )

    try:
        draft = _materialize_candidate(
            revised, request=request, registry=registry, catalog=catalog, goal_id=goal_id
        )
    except BlueprintDraftAuthoringError as exc:
        followup = _diagnostic_from_authoring_error(
            exc, candidate=revised, document_revision=projection["document_revision"]
        )
        return BrainAuthoringCycleResult(
            ok=False,
            terminal_reason="REVISION_DID_NOT_COMPILE",
            request=request,
            projection=projection,
            initial_candidate=current,
            revised_candidate=revised,
            diagnostic=followup,
            provider_calls=1,
            repairs_used=1,
            error_code=followup.code,
            detail=followup.message,
        )
    except BrainAuthoringError as exc:
        return BrainAuthoringCycleResult(
            ok=False,
            terminal_reason="REVISION_MATERIALIZATION_FAILED",
            request=request,
            projection=projection,
            initial_candidate=current,
            revised_candidate=revised,
            diagnostic=diagnostic,
            provider_calls=1,
            repairs_used=1,
            error_code=exc.code,
            detail=exc.detail,
        )

    return BrainAuthoringCycleResult(
        ok=True,
        terminal_reason=(
            "COMPILE_PASS_AFTER_RUNTIME_GUIDED_REVISION"
            if diagnostic.phase == "runtime"
            else (
                "COMPILE_PASS_AFTER_SEMANTIC_GUIDED_REVISION"
                if diagnostic.phase == "semantic"
                else "COMPILE_PASS_AFTER_COMPILER_GUIDED_REVISION"
            )
        ),
        request=request,
        projection=projection,
        initial_candidate=current,
        revised_candidate=revised,
        diagnostic=diagnostic,
        draft=draft,
        provider_calls=1,
        repairs_used=1,
    )



def run_bounded_brain_authoring_typed_edit_revision(
    request: BrainAuthoringCycleRequest,
    registry: NodeRegistry,
    *,
    provider: ConstrainedGoalModelProvider | None,
    current_candidate: dict[str, Any],
    diagnostic: BrainAuthoringDiagnostic,
    repair_index: int = 1,
    revision_budget_remaining: int | None = None,
) -> BrainAuthoringTypedEditRevisionResult:
    """Ask the same explicit Brain for bounded typed graph edits and apply them mechanically.

    The Brain selects operations; Koyori only validates the typed patch, applies it
    in order to the caller-supplied candidate, and then reuses the normal strict
    candidate/materializer/validator/compiler path. No semantic diagnostic is
    interpreted into graph changes by the product.
    """

    def wrapped(
        result: BrainAuthoringCycleResult,
        *,
        patch: dict[str, Any] | None = None,
        count: int = 0,
        identity_allocation: dict[str, Any] | None = None,
    ) -> BrainAuthoringTypedEditRevisionResult:
        return BrainAuthoringTypedEditRevisionResult(
            ok=bool(result.ok),
            terminal_reason=result.terminal_reason,
            authoring_result=result,
            edit_patch=deepcopy(patch or {}),
            applied_edit_count=int(count),
            identity_allocation=deepcopy(identity_allocation or {}),
            error_code=result.error_code,
            detail=result.detail,
        )

    try:
        allowed_ids, authorized_resources = _prepare_authoring_context(request, registry)
    except BrainAuthoringError as exc:
        result = BrainAuthoringCycleResult(
            ok=False,
            terminal_reason="REQUEST_INVALID",
            request=request,
            projection={},
            initial_candidate=deepcopy(current_candidate if isinstance(current_candidate, dict) else {}),
            diagnostic=diagnostic if isinstance(diagnostic, BrainAuthoringDiagnostic) else None,
            error_code=exc.code,
            detail=exc.detail,
        )
        return wrapped(result)
    if provider is None:
        result = BrainAuthoringCycleResult(
            ok=False,
            terminal_reason="PROVIDER_UNAVAILABLE",
            request=request,
            projection={},
            initial_candidate=deepcopy(current_candidate if isinstance(current_candidate, dict) else {}),
            diagnostic=diagnostic if isinstance(diagnostic, BrainAuthoringDiagnostic) else None,
            error_code="BA0_PROVIDER_UNAVAILABLE",
        )
        return wrapped(result)
    if not isinstance(diagnostic, BrainAuthoringDiagnostic) or diagnostic.phase not in {"validate", "compile", "runtime", "semantic"}:
        result = BrainAuthoringCycleResult(
            ok=False,
            terminal_reason="REVISION_DIAGNOSTIC_INVALID",
            request=request,
            projection={},
            initial_candidate=deepcopy(current_candidate if isinstance(current_candidate, dict) else {}),
            diagnostic=diagnostic if isinstance(diagnostic, BrainAuthoringDiagnostic) else None,
            error_code=("BA3_DIAGNOSTIC_TYPE_INVALID" if not isinstance(diagnostic, BrainAuthoringDiagnostic) else "BA3_DIAGNOSTIC_PHASE_INVALID"),
            detail=(type(diagnostic).__name__ if not isinstance(diagnostic, BrainAuthoringDiagnostic) else diagnostic.phase),
        )
        return wrapped(result)

    try:
        repair_number = int(repair_index)
        remaining = int(
            int(request.max_repairs) - repair_number + 1
            if revision_budget_remaining is None
            else revision_budget_remaining
        )
    except (TypeError, ValueError):
        repair_number = 0
        remaining = 0
    if repair_number < 1 or repair_number > int(request.max_repairs) or remaining < 1 or remaining > int(request.max_repairs):
        result = BrainAuthoringCycleResult(
            ok=False,
            terminal_reason="REVISION_BUDGET_INVALID",
            request=request,
            projection={},
            initial_candidate=deepcopy(current_candidate if isinstance(current_candidate, dict) else {}),
            diagnostic=diagnostic,
            error_code="BA_AUTHORING_REVISION_BUDGET_INVALID",
            detail=f"repair_index={repair_index},remaining={revision_budget_remaining}",
        )
        return wrapped(result)

    projection = build_safe_brain_authoring_projection(
        registry,
        allowed_authoring_ids=allowed_ids,
        document_revision=request.document_revision,
        max_nodes=request.max_nodes,
        max_connections=request.max_connections,
        authorized_resources=authorized_resources,
        max_resource_refs=request.max_resource_refs,
        max_repairs=request.max_repairs,
    )
    if diagnostic.document_revision != projection["document_revision"]:
        result = BrainAuthoringCycleResult(
            ok=False,
            terminal_reason="REVISION_DIAGNOSTIC_INVALID",
            request=request,
            projection=projection,
            initial_candidate=deepcopy(current_candidate if isinstance(current_candidate, dict) else {}),
            diagnostic=diagnostic,
            error_code="BA3_DIAGNOSTIC_DOCUMENT_REVISION_MISMATCH",
            detail=f"{diagnostic.document_revision!r}!={projection['document_revision']!r}",
        )
        return wrapped(result)
    try:
        current = _strict_candidate(current_candidate, projection=projection)
    except BrainAuthoringError as exc:
        result = BrainAuthoringCycleResult(
            ok=False,
            terminal_reason="REVISION_SOURCE_CANDIDATE_INVALID",
            request=request,
            projection=projection,
            initial_candidate=deepcopy(current_candidate if isinstance(current_candidate, dict) else {}),
            diagnostic=diagnostic,
            error_code=exc.code,
            detail=exc.detail,
        )
        return wrapped(result)

    goal_id = _digest(
        "brain_authoring_goal",
        {"locale": request.locale, "text": _normalize_goal_text(request.goal_text)},
        length=32,
    )
    attempt = _provider_typed_edit(
        provider=provider,
        request=request,
        projection=projection,
        goal_id=goal_id,
        repair_candidate=current,
        diagnostic=diagnostic,
        request_index=repair_number + 1,
        revision_budget_remaining=remaining,
    )
    if attempt.patch is None:
        proposal_followup = BrainAuthoringDiagnostic(
            code="BA_AUTHORING_TYPED_EDIT_PROPOSAL_INVALID",
            phase=diagnostic.phase,
            document_revision=diagnostic.document_revision,
            message="The Brain-authored typed edit proposal did not satisfy the typed-edit ABI and was not applied.",
            evidence={
                "edit_error_code": attempt.error_code,
                "edit_error_detail": attempt.detail,
                "previous_diagnostic_code": diagnostic.code,
                "previous_diagnostic": diagnostic.to_dict(),
                "repair_index": repair_number,
                "revision_budget_remaining_after_this_attempt": max(0, remaining - 1),
                "failed_edit_patch": deepcopy(attempt.raw_patch or {}),
                "candidate_preserved": True,
                "backend_graph_repair": False,
            },
        )
        result = BrainAuthoringCycleResult(
            ok=False,
            terminal_reason="TYPED_EDIT_PROPOSAL_FAILED",
            request=request,
            projection=projection,
            initial_candidate=current,
            revised_candidate={},
            diagnostic=proposal_followup,
            provider_calls=1,
            repairs_used=1,
            error_code=attempt.error_code,
            detail=attempt.detail,
        )
        return BrainAuthoringTypedEditRevisionResult(
            ok=False,
            terminal_reason=result.terminal_reason,
            authoring_result=result,
            edit_patch=deepcopy(attempt.raw_patch or {}),
            applied_edit_count=0,
            error_code=result.error_code,
            detail=result.detail,
        )

    try:
        applied_patch = _apply_typed_edit_patch(current, attempt.patch, projection=projection, registry=registry)
        revised = applied_patch.candidate
    except BrainAuthoringError as exc:
        followup = BrainAuthoringDiagnostic(
            code="BA_AUTHORING_TYPED_EDIT_APPLY_FAILED",
            phase=diagnostic.phase,
            document_revision=diagnostic.document_revision,
            message="The Brain-authored typed edit patch could not be mechanically applied to the current candidate.",
            evidence={
                "edit_error_code": exc.code,
                "edit_error_detail": exc.detail,
                "previous_diagnostic_code": diagnostic.code,
                "previous_diagnostic": diagnostic.to_dict(),
                "repair_index": repair_number,
                "revision_budget_remaining_after_this_attempt": max(0, remaining - 1),
                "failed_edit_patch": deepcopy(attempt.patch),
                "candidate_preserved": True,
                "backend_graph_repair": False,
            },
        )
        result = BrainAuthoringCycleResult(
            ok=False,
            terminal_reason="TYPED_EDIT_APPLY_FAILED",
            request=request,
            projection=projection,
            initial_candidate=current,
            revised_candidate={},
            diagnostic=followup,
            provider_calls=1,
            repairs_used=1,
            error_code=exc.code,
            detail=exc.detail,
        )
        return wrapped(result, patch=attempt.patch, count=0)

    if _canonical_json(revised) == _canonical_json(current):
        no_progress_evidence = deepcopy(diagnostic.evidence or {})
        no_progress_evidence.update(
            {
                "candidate_unchanged": True,
                "typed_edit_patch_nonempty": True,
                "previous_diagnostic_code": diagnostic.code,
                "repair_index": repair_number,
                "revision_budget_remaining_after_this_attempt": max(0, remaining - 1),
                "backend_graph_repair": False,
            }
        )
        no_progress = BrainAuthoringDiagnostic(
            code="BA_AUTHORING_TYPED_EDIT_NO_PROGRESS",
            phase=diagnostic.phase,
            document_revision=diagnostic.document_revision,
            message=(
                "The Brain-authored typed edit patch produced no canonical candidate change, so the supplied diagnostic remains unresolved. "
                "A later bounded revision must select materially different typed edits."
            ),
            evidence=no_progress_evidence,
        )
        result = BrainAuthoringCycleResult(
            ok=False,
            terminal_reason="TYPED_EDIT_NO_PROGRESS",
            request=request,
            projection=projection,
            initial_candidate=current,
            revised_candidate=revised,
            diagnostic=no_progress,
            provider_calls=1,
            repairs_used=1,
            error_code=no_progress.code,
            detail=no_progress.message,
        )
        return wrapped(
            result,
            patch=attempt.patch,
            count=len(attempt.patch["edits"]),
            identity_allocation={
                "nodes": deepcopy(applied_patch.allocated_node_ids),
                "connections": list(applied_patch.allocated_connection_ids),
            },
        )

    catalog = _canonical_catalog(registry)
    try:
        draft = _materialize_candidate(revised, request=request, registry=registry, catalog=catalog, goal_id=goal_id)
    except BlueprintDraftAuthoringError as exc:
        followup = _diagnostic_from_authoring_error(
            exc, candidate=revised, document_revision=projection["document_revision"]
        )
        result = BrainAuthoringCycleResult(
            ok=False,
            terminal_reason="TYPED_EDIT_DID_NOT_COMPILE",
            request=request,
            projection=projection,
            initial_candidate=current,
            revised_candidate=revised,
            diagnostic=followup,
            provider_calls=1,
            repairs_used=1,
            error_code=followup.code,
            detail=followup.message,
        )
        return wrapped(
            result,
            patch=attempt.patch,
            count=len(attempt.patch["edits"]),
            identity_allocation={
                "nodes": deepcopy(applied_patch.allocated_node_ids),
                "connections": list(applied_patch.allocated_connection_ids),
            },
        )
    except BrainAuthoringError as exc:
        result = BrainAuthoringCycleResult(
            ok=False,
            terminal_reason="TYPED_EDIT_MATERIALIZATION_FAILED",
            request=request,
            projection=projection,
            initial_candidate=current,
            revised_candidate=revised,
            diagnostic=diagnostic,
            provider_calls=1,
            repairs_used=1,
            error_code=exc.code,
            detail=exc.detail,
        )
        return wrapped(
            result,
            patch=attempt.patch,
            count=len(attempt.patch["edits"]),
            identity_allocation={
                "nodes": deepcopy(applied_patch.allocated_node_ids),
                "connections": list(applied_patch.allocated_connection_ids),
            },
        )

    result = BrainAuthoringCycleResult(
        ok=True,
        terminal_reason=(
            "COMPILE_PASS_AFTER_RUNTIME_GUIDED_TYPED_EDIT"
            if diagnostic.phase == "runtime"
            else (
                "COMPILE_PASS_AFTER_SEMANTIC_GUIDED_TYPED_EDIT"
                if diagnostic.phase == "semantic"
                else "COMPILE_PASS_AFTER_COMPILER_GUIDED_TYPED_EDIT"
            )
        ),
        request=request,
        projection=projection,
        initial_candidate=current,
        revised_candidate=revised,
        diagnostic=diagnostic,
        draft=draft,
        provider_calls=1,
        repairs_used=1,
    )
    return wrapped(
        result,
        patch=attempt.patch,
        count=len(attempt.patch["edits"]),
        identity_allocation={
            "nodes": deepcopy(applied_patch.allocated_node_ids),
            "connections": list(applied_patch.allocated_connection_ids),
        },
    )



def run_bounded_brain_existing_skill_typed_edit(
    request: BrainAuthoringCycleRequest,
    registry: NodeRegistry,
    *,
    provider: ConstrainedGoalModelProvider | None,
    current_candidate: dict[str, Any],
    diagnostic: BrainAuthoringDiagnostic,
    repair_index: int = 1,
    revision_budget_remaining: int | None = None,
    authorized_resources: Iterable[BrainAuthoringAuthorizedResourceGrant] | None = None,
    reserved_object_ids: Iterable[str] = (),
    reserved_edge_ids: Iterable[str] = (),
) -> BrainAuthoringExistingSkillTypedEditResult:
    """Return one bounded typed-edit delta for an existing Saved Blueprint.

    This is deliberately a patch-only authoring boundary.  It reuses the exact
    EBA0 typed-edit ABI, opaque existing-node handles, strict patch validation,
    ordered mechanical application and product-owned internal identity allocation.
    It does not persist a Blueprint, compile a RuntimePlan, invoke Runner, or
    grant filesystem/input/shell authority to the Brain.
    """

    def result(
        *,
        ok: bool,
        terminal_reason: str,
        projection: dict[str, Any] | None = None,
        current: dict[str, Any] | None = None,
        revised: dict[str, Any] | None = None,
        patch: dict[str, Any] | None = None,
        count: int = 0,
        allocation: dict[str, Any] | None = None,
        provider_calls: int = 0,
        error_code: str = "",
        detail: str = "",
    ) -> BrainAuthoringExistingSkillTypedEditResult:
        return BrainAuthoringExistingSkillTypedEditResult(
            ok=bool(ok),
            terminal_reason=str(terminal_reason),
            request=request,
            projection=deepcopy(projection or {}),
            current_candidate=deepcopy(current or {}),
            revised_candidate=deepcopy(revised or {}),
            diagnostic=diagnostic if isinstance(diagnostic, BrainAuthoringDiagnostic) else None,
            edit_patch=deepcopy(patch or {}),
            applied_edit_count=int(count),
            identity_allocation=deepcopy(allocation or {}),
            provider_calls=int(provider_calls),
            error_code=str(error_code or ""),
            detail=str(detail or ""),
        )

    try:
        allowed_ids, authorized_resource_grants = _prepare_authoring_context(
            request,
            registry,
            require_new_target=False,
            authorized_resources_override=authorized_resources,
        )
    except BrainAuthoringError as exc:
        return result(
            ok=False,
            terminal_reason="REQUEST_INVALID",
            current=current_candidate if isinstance(current_candidate, dict) else {},
            error_code=exc.code,
            detail=exc.detail,
        )
    if provider is None:
        return result(
            ok=False,
            terminal_reason="PROVIDER_UNAVAILABLE",
            current=current_candidate if isinstance(current_candidate, dict) else {},
            error_code="BA0_PROVIDER_UNAVAILABLE",
        )
    if not isinstance(diagnostic, BrainAuthoringDiagnostic) or diagnostic.phase not in {
        "validate",
        "compile",
        "runtime",
        "semantic",
    }:
        return result(
            ok=False,
            terminal_reason="REVISION_DIAGNOSTIC_INVALID",
            current=current_candidate if isinstance(current_candidate, dict) else {},
            error_code=(
                "BA3_DIAGNOSTIC_TYPE_INVALID"
                if not isinstance(diagnostic, BrainAuthoringDiagnostic)
                else "BA3_DIAGNOSTIC_PHASE_INVALID"
            ),
            detail=(
                type(diagnostic).__name__
                if not isinstance(diagnostic, BrainAuthoringDiagnostic)
                else diagnostic.phase
            ),
        )

    try:
        repair_number = int(repair_index)
        remaining = int(
            int(request.max_repairs) - repair_number + 1
            if revision_budget_remaining is None
            else revision_budget_remaining
        )
    except (TypeError, ValueError):
        repair_number = 0
        remaining = 0
    if (
        repair_number < 1
        or repair_number > int(request.max_repairs)
        or remaining < 1
        or remaining > int(request.max_repairs)
    ):
        return result(
            ok=False,
            terminal_reason="REVISION_BUDGET_INVALID",
            current=current_candidate if isinstance(current_candidate, dict) else {},
            error_code="BA_AUTHORING_REVISION_BUDGET_INVALID",
            detail=f"repair_index={repair_index},remaining={revision_budget_remaining}",
        )

    projection = build_safe_brain_authoring_projection(
        registry,
        allowed_authoring_ids=allowed_ids,
        document_revision=request.document_revision,
        max_nodes=request.max_nodes,
        max_connections=request.max_connections,
        authorized_resources=authorized_resource_grants,
        max_resource_refs=request.max_resource_refs,
        max_repairs=request.max_repairs,
    )
    if diagnostic.document_revision != projection["document_revision"]:
        return result(
            ok=False,
            terminal_reason="REVISION_DIAGNOSTIC_INVALID",
            projection=projection,
            current=current_candidate if isinstance(current_candidate, dict) else {},
            error_code="BA3_DIAGNOSTIC_DOCUMENT_REVISION_MISMATCH",
            detail=f"{diagnostic.document_revision!r}!={projection['document_revision']!r}",
        )
    try:
        current = _strict_candidate(current_candidate, projection=projection)
    except BrainAuthoringError as exc:
        return result(
            ok=False,
            terminal_reason="REVISION_SOURCE_CANDIDATE_INVALID",
            projection=projection,
            current=current_candidate if isinstance(current_candidate, dict) else {},
            error_code=exc.code,
            detail=exc.detail,
        )

    goal_id = _digest(
        "brain_authoring_goal",
        {"locale": request.locale, "text": _normalize_goal_text(request.goal_text)},
        length=32,
    )
    attempt = _provider_typed_edit(
        provider=provider,
        request=request,
        projection=projection,
        goal_id=goal_id,
        repair_candidate=current,
        diagnostic=diagnostic,
        request_index=repair_number + 1,
        revision_budget_remaining=remaining,
        document_is_new=False,
    )
    if attempt.patch is None:
        return result(
            ok=False,
            terminal_reason="TYPED_EDIT_PROPOSAL_FAILED",
            projection=projection,
            current=current,
            patch=attempt.raw_patch,
            provider_calls=1,
            error_code=attempt.error_code,
            detail=attempt.detail,
        )

    try:
        applied = _apply_typed_edit_patch(
            current,
            attempt.patch,
            projection=projection,
            registry=registry,
            reserved_object_ids=reserved_object_ids,
            reserved_edge_ids=reserved_edge_ids,
        )
    except BrainAuthoringError as exc:
        return result(
            ok=False,
            terminal_reason="TYPED_EDIT_APPLY_FAILED",
            projection=projection,
            current=current,
            patch=attempt.patch,
            provider_calls=1,
            error_code=exc.code,
            detail=exc.detail,
        )

    revised = applied.candidate
    allocation = {
        "nodes": deepcopy(applied.allocated_node_ids),
        "connections": list(applied.allocated_connection_ids),
    }
    if _canonical_json(revised) == _canonical_json(current):
        return result(
            ok=False,
            terminal_reason="TYPED_EDIT_NO_PROGRESS",
            projection=projection,
            current=current,
            revised=revised,
            patch=attempt.patch,
            count=len(attempt.patch["edits"]),
            allocation=allocation,
            provider_calls=1,
            error_code="BA_AUTHORING_TYPED_EDIT_NO_PROGRESS",
            detail="Brain-authored typed edit produced no canonical candidate change.",
        )

    return result(
        ok=True,
        terminal_reason="EXISTING_SKILL_TYPED_EDIT_PATCH_READY",
        projection=projection,
        current=current,
        revised=revised,
        patch=attempt.patch,
        count=len(attempt.patch["edits"]),
        allocation=allocation,
        provider_calls=1,
    )



def run_bounded_brain_authoring_cycle(
    request: BrainAuthoringCycleRequest,
    registry: NodeRegistry,
    *,
    provider: ConstrainedGoalModelProvider | None,
) -> BrainAuthoringCycleResult:
    """Run proposal -> materialize/compile with the legacy at-most-one immediate authoring repair.

    Callers that opt into a larger request repair budget may consume remaining rounds
    explicitly through :func:`run_bounded_brain_authoring_revision`; this function
    intentionally preserves the sealed BA0→BA5 first-cycle behavior.
    """

    try:
        allowed_ids, authorized_resources = _prepare_authoring_context(request, registry)
    except BrainAuthoringError as exc:
        return BrainAuthoringCycleResult(
            ok=False,
            terminal_reason="REQUEST_INVALID",
            request=request,
            projection={},
            error_code=exc.code,
            detail=exc.detail,
        )
    if provider is None:
        return BrainAuthoringCycleResult(
            ok=False,
            terminal_reason="PROVIDER_UNAVAILABLE",
            request=request,
            projection={},
            error_code="BA0_PROVIDER_UNAVAILABLE",
        )

    projection = build_safe_brain_authoring_projection(
        registry,
        allowed_authoring_ids=allowed_ids,
        document_revision=request.document_revision,
        max_nodes=request.max_nodes,
        max_connections=request.max_connections,
        authorized_resources=authorized_resources,
        max_resource_refs=request.max_resource_refs,
        max_repairs=request.max_repairs,
    )
    goal_id = _digest(
        "brain_authoring_goal",
        {"locale": request.locale, "text": _normalize_goal_text(request.goal_text)},
        length=32,
    )
    catalog = _canonical_catalog(registry)

    initial_attempt = _provider_candidate(
        provider=provider,
        request=request,
        projection=projection,
        goal_id=goal_id,
        request_index=1,
    )
    initial = initial_attempt.candidate
    if initial is None:
        if _candidate_error_repairable(initial_attempt.error_code, initial_attempt.raw_candidate):
            raw_initial = deepcopy(initial_attempt.raw_candidate or {})
            diagnostic = _diagnostic_from_candidate_error(
                initial_attempt.error_code,
                initial_attempt.detail,
                candidate=raw_initial,
                projection=projection,
                document_revision=projection["document_revision"],
            )
            revised_attempt = _provider_candidate(
                provider=provider,
                request=request,
                projection=projection,
                goal_id=goal_id,
                repair_candidate=raw_initial,
                diagnostic=diagnostic,
                request_index=2,
            )
            revised = revised_attempt.candidate
            if revised is None:
                second_diagnostic = diagnostic
                terminal_reason = "REPAIR_PROPOSAL_FAILED"
                if _candidate_error_repairable(revised_attempt.error_code, revised_attempt.raw_candidate):
                    second_diagnostic = _diagnostic_from_candidate_error(
                        revised_attempt.error_code,
                        revised_attempt.detail,
                        candidate=deepcopy(revised_attempt.raw_candidate or {}),
                        projection=projection,
                        document_revision=projection["document_revision"],
                    )
                    terminal_reason = "REPAIR_BUDGET_EXHAUSTED"
                return BrainAuthoringCycleResult(
                    ok=False,
                    terminal_reason=terminal_reason,
                    request=request,
                    projection=projection,
                    initial_candidate=raw_initial,
                    revised_candidate=deepcopy(revised_attempt.raw_candidate or {}),
                    diagnostic=second_diagnostic,
                    provider_calls=2,
                    repairs_used=1,
                    error_code=revised_attempt.error_code,
                    detail=revised_attempt.detail,
                )
            try:
                draft = _materialize_candidate(
                    revised, request=request, registry=registry, catalog=catalog, goal_id=goal_id
                )
            except BlueprintDraftAuthoringError as second_exc:
                second_diag = _diagnostic_from_authoring_error(
                    second_exc, candidate=revised, document_revision=projection["document_revision"]
                )
                return BrainAuthoringCycleResult(
                    ok=False,
                    terminal_reason="REPAIR_BUDGET_EXHAUSTED",
                    request=request,
                    projection=projection,
                    initial_candidate=raw_initial,
                    revised_candidate=revised,
                    diagnostic=second_diag,
                    provider_calls=2,
                    repairs_used=1,
                    error_code=second_diag.code,
                    detail=second_diag.message,
                )
            except BrainAuthoringError as second_exc:
                return BrainAuthoringCycleResult(
                    ok=False,
                    terminal_reason="REPAIR_MATERIALIZATION_FAILED",
                    request=request,
                    projection=projection,
                    initial_candidate=raw_initial,
                    revised_candidate=revised,
                    diagnostic=diagnostic,
                    provider_calls=2,
                    repairs_used=1,
                    error_code=second_exc.code,
                    detail=second_exc.detail,
                )
            return BrainAuthoringCycleResult(
                ok=True,
                terminal_reason="COMPILE_PASS_AFTER_ONE_BOUNDED_REPAIR",
                request=request,
                projection=projection,
                initial_candidate=raw_initial,
                revised_candidate=revised,
                diagnostic=diagnostic,
                draft=draft,
                provider_calls=2,
                repairs_used=1,
            )
        return BrainAuthoringCycleResult(
            ok=False,
            terminal_reason="INITIAL_PROPOSAL_FAILED",
            request=request,
            projection=projection,
            initial_candidate=deepcopy(initial_attempt.raw_candidate or {}),
            provider_calls=1,
            error_code=initial_attempt.error_code,
            detail=initial_attempt.detail,
        )

    try:
        draft = _materialize_candidate(initial, request=request, registry=registry, catalog=catalog, goal_id=goal_id)
    except BlueprintDraftAuthoringError as exc:
        diagnostic = _diagnostic_from_authoring_error(
            exc, candidate=initial, document_revision=projection["document_revision"]
        )
        if not _repairable(diagnostic):
            return BrainAuthoringCycleResult(
                ok=False,
                terminal_reason="AUTHORING_NOT_REPAIRABLE_IN_BA0",
                request=request,
                projection=projection,
                initial_candidate=initial,
                diagnostic=diagnostic,
                provider_calls=1,
                error_code=diagnostic.code,
                detail=diagnostic.message,
            )
        revised_attempt = _provider_candidate(
            provider=provider,
            request=request,
            projection=projection,
            goal_id=goal_id,
            repair_candidate=initial,
            diagnostic=diagnostic,
            request_index=2,
        )
        revised = revised_attempt.candidate
        if revised is None:
            second_diagnostic = diagnostic
            terminal_reason = "REPAIR_PROPOSAL_FAILED"
            if _candidate_error_repairable(revised_attempt.error_code, revised_attempt.raw_candidate):
                second_diagnostic = _diagnostic_from_candidate_error(
                    revised_attempt.error_code,
                    revised_attempt.detail,
                    candidate=deepcopy(revised_attempt.raw_candidate or {}),
                    projection=projection,
                    document_revision=projection["document_revision"],
                )
                terminal_reason = "REPAIR_BUDGET_EXHAUSTED"
            return BrainAuthoringCycleResult(
                ok=False,
                terminal_reason=terminal_reason,
                request=request,
                projection=projection,
                initial_candidate=initial,
                revised_candidate=deepcopy(revised_attempt.raw_candidate or {}),
                diagnostic=second_diagnostic,
                provider_calls=2,
                repairs_used=1,
                error_code=revised_attempt.error_code,
                detail=revised_attempt.detail,
            )
        try:
            draft = _materialize_candidate(
                revised, request=request, registry=registry, catalog=catalog, goal_id=goal_id
            )
        except BlueprintDraftAuthoringError as second_exc:
            second_diag = _diagnostic_from_authoring_error(
                second_exc, candidate=revised, document_revision=projection["document_revision"]
            )
            return BrainAuthoringCycleResult(
                ok=False,
                terminal_reason="REPAIR_BUDGET_EXHAUSTED",
                request=request,
                projection=projection,
                initial_candidate=initial,
                revised_candidate=revised,
                diagnostic=second_diag,
                provider_calls=2,
                repairs_used=1,
                error_code=second_diag.code,
                detail=second_diag.message,
            )
        except BrainAuthoringError as second_exc:
            return BrainAuthoringCycleResult(
                ok=False,
                terminal_reason="REPAIR_MATERIALIZATION_FAILED",
                request=request,
                projection=projection,
                initial_candidate=initial,
                revised_candidate=revised,
                diagnostic=diagnostic,
                provider_calls=2,
                repairs_used=1,
                error_code=second_exc.code,
                detail=second_exc.detail,
            )
        return BrainAuthoringCycleResult(
            ok=True,
            terminal_reason="COMPILE_PASS_AFTER_ONE_BOUNDED_REPAIR",
            request=request,
            projection=projection,
            initial_candidate=initial,
            revised_candidate=revised,
            diagnostic=diagnostic,
            draft=draft,
            provider_calls=2,
            repairs_used=1,
        )
    except BrainAuthoringError as exc:
        return BrainAuthoringCycleResult(
            ok=False,
            terminal_reason="MATERIALIZATION_FAILED",
            request=request,
            projection=projection,
            initial_candidate=initial,
            provider_calls=1,
            error_code=exc.code,
            detail=exc.detail,
        )

    return BrainAuthoringCycleResult(
        ok=True,
        terminal_reason="COMPILE_PASS_FIRST_PROPOSAL",
        request=request,
        projection=projection,
        initial_candidate=initial,
        draft=draft,
        provider_calls=1,
        repairs_used=0,
    )


__all__ = [
    "BRAIN_AUTHORING_EDITOR_STEP_SCHEMA",
    "editor_step_response_schema",
    "validate_editor_step_response",
    "BRAIN_AUTHORING_PROJECTION_SCHEMA",
    "BRAIN_AUTHORING_CANDIDATE_SCHEMA",
    "BRAIN_AUTHORING_REQUEST_SCHEMA",
    "BRAIN_AUTHORING_DIAGNOSTIC_SCHEMA",
    "BRAIN_AUTHORING_RESULT_SCHEMA",
    "BRAIN_AUTHORING_TYPED_EDIT_SCHEMA",
    "BRAIN_AUTHORING_TYPED_EDIT_REVISION_RESULT_SCHEMA",
    "BRAIN_AUTHORING_EXISTING_SKILL_TYPED_EDIT_RESULT_SCHEMA",
    "BrainAuthoringAuthorizedResourceGrant",
    "BRAIN_AUTHORING_CONTRACT",
    "BrainAuthoringError",
    "BrainAuthoringCycleRequest",
    "BrainAuthoringDiagnostic",
    "BrainAuthoringCycleResult",
    "BrainAuthoringTypedEditRevisionResult",
    "BrainAuthoringExistingSkillTypedEditResult",
    "build_safe_brain_authoring_projection",
    "project_blueprint_validation_diagnostic_for_brain",
    "project_runtime_plan_compile_diagnostic_for_brain",
    "project_authoring_semantic_diagnostic_for_brain",
    "run_bounded_brain_authoring_revision",
    "run_bounded_brain_authoring_typed_edit_revision",
    "run_bounded_brain_existing_skill_typed_edit",
    "run_bounded_brain_authoring_cycle",
]
