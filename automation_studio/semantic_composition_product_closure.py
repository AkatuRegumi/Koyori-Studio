from __future__ import annotations

"""SC4 semantic proposal -> existing composition product closure.

SC4 is the explicit bridge from the SC3 proposal-only semantic planner into the
already-sealed structural/product stack.  It does not execute Registry entries,
construct RuntimePlan objects, or invoke the Runner directly.

The boundary is intentionally two-step:

1. an explicit admission authorizes one exact SC3 proposal to be materialized;
2. the proposal is resolved to exact admitted learned-capability revisions and
   handed to Phase16 generalized multi-stage authoring, which emits a normal
   Saved Blueprint v2;
3. only a separate explicit product-closure call submits that Saved Blueprint to
   CanonicalApplicationRunService, whose standard compiler and unique Runner stay
   the sole execution authority.

The first SC4 structural bridge is deliberately conservative.  It supports a
linear semantic proposal when every selected capability exposes exactly one exec
input and one exec output and has no additional *required* non-exec input.  Any
richer data/resource binding remains a typed structural-composition problem and
fails closed rather than being guessed from semantic state predicates.
"""

from copy import deepcopy
from dataclasses import dataclass, field
from hashlib import sha256
import json
from pathlib import Path
from tempfile import mkdtemp
from typing import Any, Callable, Mapping, Protocol

from automation_studio.learned_capability_dependency_closure import (
    materialize_dependency_closure, verify_materialized_dependency_closure,
)
from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_DRY_RUN,
    CanonicalApplicationAdmissionError,
    CanonicalApplicationRunOutcome,
    CanonicalApplicationRunRequest,
    CanonicalApplicationRunService,
)
from automation_studio.capability_discovery import SOURCE_PROJECT_CAPABILITY
from automation_studio.generalized_multi_stage_authoring import (
    GeneralizedMultiStageAuthoringResult,
    GeneralizedMultiStageCompositionPlan,
    MultiStageCapabilityStage,
    MultiStageConnection,
    materialize_generalized_multi_stage_blueprint,
    plan_generalized_multi_stage_composition,
)
from automation_studio.learned_capability_manifest import (
    LearnedCapabilityManifest,
    load_manifest_for_blueprint,
    validate_manifest_blueprint_integrity,
)
from automation_studio.learned_capability_registry import (
    LearnedCapabilityRegistryEntry,
    LearnedCapabilityRegistryError,
)
from automation_studio.nodes import NodeRegistry
from automation_studio.semantic_composition_planner import SemanticCompositionProposal


SC4_ADMISSION_SCHEMA = "semantic_composition_materialization_admission_v0_1"
SC4_MATERIALIZATION_SCHEMA = "semantic_composition_materialization_result_v0_1"
SC4_PRODUCT_RESULT_SCHEMA = "semantic_composition_product_closure_result_v0_1"
SC4_CONTRACT = (
    "explicit_exact_sc3_proposal_admission_exact_registry_revision_and_content_hash_resolution_"
    "phase16_structural_composition_normal_saved_blueprint_v2_standard_compiler_canonical_"
    "application_service_unique_runner_terminal_receipt_no_registry_execution_no_plannerrunner_"
    "no_graphruntime_no_direct_runtimeplan_no_direct_runner_no_automatic_submission_v0_1"
)

SC4_REGISTRY_EXECUTION_AUTHORITY = False
SC4_RUNTIME_PLAN_CONSTRUCTION_AUTHORITY = False
SC4_DIRECT_RUNNER_AUTHORITY = False
SC4_AUTOMATIC_PRODUCT_SUBMISSION = False
SC4_INPUT_BACKEND_AUTHORITY = False
SC4_CAPTURE_AUTHORITY = False
SC4_CONTROLLER_AUTHORITY = False
SC4_REGISTRY_MUTATION_AUTHORITY = False


class SemanticCompositionProductClosureError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        self.code = str(code or "SC4_PRODUCT_CLOSURE_ERROR")
        self.detail = str(detail or "")
        super().__init__(f"{self.code}: {self.detail}" if self.detail else self.code)


class ExactLearnedCapabilityRegistryPort(Protocol):
    def synchronize(self) -> dict[str, Any]: ...

    def resolve_blueprint_path(self, entry: LearnedCapabilityRegistryEntry) -> Path: ...

    def resolve_blueprint_bundle(self, entry: LearnedCapabilityRegistryEntry) -> tuple[Path, dict[str, Any] | None]: ...


PostconditionVerifier = Callable[[CanonicalApplicationRunOutcome], "SemanticCompositionProductVerification"]


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _stable_id(prefix: str, payload: Mapping[str, Any]) -> str:
    return f"{prefix}.{sha256(_canonical_json(dict(payload)).encode('utf-8')).hexdigest()[:24]}"


def _port_signature(port) -> str:
    return f"{port.direction}:{port.edge_kind}:{port.port_type}"


@dataclass(frozen=True, slots=True)
class SemanticCompositionMaterializationAdmission:
    proposal_id: str
    source_registry_revision: str
    source_semantic_index_revision: str
    approved: bool
    admission_id: str = ""
    schema: str = SC4_ADMISSION_SCHEMA
    contract: str = SC4_CONTRACT

    def __post_init__(self) -> None:
        if self.schema != SC4_ADMISSION_SCHEMA:
            raise SemanticCompositionProductClosureError("SC4_ADMISSION_SCHEMA_UNSUPPORTED")
        if self.contract != SC4_CONTRACT:
            raise SemanticCompositionProductClosureError("SC4_ADMISSION_CONTRACT_UNSUPPORTED")
        if not _stable_text(self.proposal_id):
            raise SemanticCompositionProductClosureError("SC4_ADMISSION_PROPOSAL_ID_REQUIRED")
        if not _stable_text(self.source_registry_revision):
            raise SemanticCompositionProductClosureError("SC4_ADMISSION_REGISTRY_REVISION_REQUIRED")
        if not _stable_text(self.source_semantic_index_revision):
            raise SemanticCompositionProductClosureError("SC4_ADMISSION_SEMANTIC_INDEX_REVISION_REQUIRED")
        if not bool(self.approved):
            raise SemanticCompositionProductClosureError("SC4_EXPLICIT_ADMISSION_REQUIRED")
        if not _stable_text(self.admission_id):
            object.__setattr__(
                self,
                "admission_id",
                _stable_id(
                    "semantic_materialization_admission",
                    {
                        "proposal_id": self.proposal_id,
                        "source_registry_revision": self.source_registry_revision,
                        "source_semantic_index_revision": self.source_semantic_index_revision,
                        "approved": True,
                    },
                ),
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "admission_id": self.admission_id,
            "proposal_id": self.proposal_id,
            "source_registry_revision": self.source_registry_revision,
            "source_semantic_index_revision": self.source_semantic_index_revision,
            "approved": True,
            "runtime_authority": False,
            "input_authority": False,
        }


@dataclass(frozen=True, slots=True)
class ResolvedSemanticCompositionStep:
    ordinal: int
    stage_id: str
    object_id: str
    entry_key: str
    capability_id: str
    revision: str
    content_hash: str
    blueprint_path: str
    blueprint_sha256: str
    capability_export_revision: str
    exec_input_port: str
    exec_output_port: str
    side_effect_policy: str
    visual_click: bool = False
    bounded_dynamic: bool = False
    sequence_presses: int = 0

    def exact_ref(self) -> str:
        return f"{self.capability_id}@{self.revision}#{self.content_hash}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "ordinal": int(self.ordinal),
            "stage_id": self.stage_id,
            "object_id": self.object_id,
            "entry_key": self.entry_key,
            "capability_id": self.capability_id,
            "revision": self.revision,
            "content_hash": self.content_hash,
            "exact_ref": self.exact_ref(),
            "blueprint_path": self.blueprint_path,
            "blueprint_sha256": self.blueprint_sha256,
            "capability_export_revision": self.capability_export_revision,
            "exec_input_port": self.exec_input_port,
            "exec_output_port": self.exec_output_port,
            "side_effect_policy": self.side_effect_policy,
            **({"bounded_dynamic": True} if self.bounded_dynamic else {}),
            **({"sequence_presses": self.sequence_presses} if self.sequence_presses else {}),
        }


@dataclass(slots=True)
class SemanticCompositionMaterializationResult:
    ok: bool
    terminal_reason: str
    proposal_id: str
    admission_id: str
    target_blueprint_path: str
    resolved_steps: tuple[ResolvedSemanticCompositionStep, ...] = ()
    structural_plan: GeneralizedMultiStageCompositionPlan | None = None
    authoring: GeneralizedMultiStageAuthoringResult | None = None
    error_code: str = ""
    detail: str = ""
    schema: str = SC4_MATERIALIZATION_SCHEMA
    contract: str = SC4_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "ok": bool(self.ok),
            "terminal_reason": self.terminal_reason,
            "proposal_id": self.proposal_id,
            "admission_id": self.admission_id,
            "target_blueprint_path": self.target_blueprint_path,
            "resolved_steps": [item.to_dict() for item in self.resolved_steps],
            "structural_plan": self.structural_plan.to_dict() if self.structural_plan is not None else None,
            "saved_blueprint_path": (
                self.authoring.saved_path.as_posix() if self.authoring is not None else ""
            ),
            "standard_validation_ok": bool(self.authoring and self.authoring.draft.standard_validation_ok),
            "standard_compile_preview_ok": bool(self.authoring and self.authoring.draft.standard_compile_preview_ok),
            "error_code": self.error_code,
            "detail": self.detail,
            "explicit_admission_required": True,
            "registry_direct_execution": False,
            "runtime_plan_constructed_here": False,
            "runner_invoked_here": False,
            "automatic_product_submission": False,
            "input_authority": False,
            "capture_authority": False,
            "controller_authority": False,
        }


@dataclass(frozen=True, slots=True)
class SemanticCompositionProductVerification:
    ok: bool
    code: str = "CANONICAL_TERMINAL_SUCCESS"
    detail: str = ""
    diagnostics: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": bool(self.ok),
            "code": self.code,
            "detail": self.detail,
            "diagnostics": deepcopy(dict(self.diagnostics)),
        }


@dataclass(slots=True)
class SemanticCompositionProductClosureResult:
    ok: bool
    terminal_reason: str
    materialization: SemanticCompositionMaterializationResult
    canonical_outcome: CanonicalApplicationRunOutcome | None = None
    verification: SemanticCompositionProductVerification | None = None
    error_code: str = ""
    detail: str = ""
    schema: str = SC4_PRODUCT_RESULT_SCHEMA
    contract: str = SC4_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        outcome = self.canonical_outcome
        return {
            "schema": self.schema,
            "contract": self.contract,
            "ok": bool(self.ok),
            "terminal_reason": self.terminal_reason,
            "materialization": self.materialization.to_dict(),
            "canonical_run_id": outcome.run_id if outcome is not None else "",
            "canonical_receipt": outcome.receipt.to_dict() if outcome is not None else None,
            "verification": self.verification.to_dict() if self.verification is not None else None,
            "error_code": self.error_code,
            "detail": self.detail,
            "normal_saved_blueprint_v2": bool(self.materialization.authoring is not None),
            "standard_compiler_required": True,
            "canonical_application_service_required": True,
            "unique_runner_required": True,
            "registry_direct_execution": False,
            "planner_runtime_plan_generation": False,
            "planner_runner_creation": False,
            "automatic_product_submission": False,
            "second_runtime": False,
        }


def _exact_registry_entries(
    registry_repository: ExactLearnedCapabilityRegistryPort,
    *,
    expected_revision: str,
    required_keys: set[str],
) -> dict[str, LearnedCapabilityRegistryEntry]:
    sync_fn = getattr(registry_repository, "_synchronize_state_readonly", registry_repository.synchronize)
    state = sync_fn()
    actual_revision = _stable_text(state.get("registry_revision"))
    if actual_revision != _stable_text(expected_revision):
        raise SemanticCompositionProductClosureError(
            "SC4_REGISTRY_REVISION_DRIFT_REPLAN_REQUIRED",
            f"expected={expected_revision} actual={actual_revision}",
        )
    entries: dict[str, LearnedCapabilityRegistryEntry] = {}
    for raw in state["entries"]:
        if raw["entry_key"] not in required_keys:
            continue
        entry = LearnedCapabilityRegistryEntry.from_dict(raw)
        entries[entry.entry_key] = entry
    return entries


def _validate_proposal_and_admission(
    proposal: SemanticCompositionProposal,
    admission: SemanticCompositionMaterializationAdmission,
) -> None:
    if not bool(proposal.candidate_only):
        raise SemanticCompositionProductClosureError("SC4_PROPOSAL_MUST_BE_CANDIDATE_ONLY")
    if any(
        bool(value)
        for value in (
            proposal.execution_authority,
            proposal.runtime_plan_created,
            proposal.blueprint_materialized,
            proposal.product_run_submitted,
            proposal.input_authority,
            proposal.capture_authority,
            proposal.controller_authority,
            proposal.registry_mutated,
            proposal.model_truth_used,
        )
    ):
        raise SemanticCompositionProductClosureError("SC4_PROPOSAL_AUTHORITY_FENCE_VIOLATION")
    if not proposal.steps:
        raise SemanticCompositionProductClosureError("SC4_PROPOSAL_STEPS_REQUIRED")
    if admission.proposal_id != proposal.proposal_id:
        raise SemanticCompositionProductClosureError("SC4_ADMISSION_PROPOSAL_ID_MISMATCH")
    if admission.source_registry_revision != proposal.source_registry_revision:
        raise SemanticCompositionProductClosureError("SC4_ADMISSION_REGISTRY_REVISION_MISMATCH")
    if admission.source_semantic_index_revision != proposal.source_semantic_index_revision:
        raise SemanticCompositionProductClosureError("SC4_ADMISSION_SEMANTIC_INDEX_REVISION_MISMATCH")


def _require_bounded_dynamic_skill(project, manifest, closure):
    """One reviewed loop, one causal exit. Removing the gate must leave a DAG."""
    from graphlib import TopologicalSorter, CycleError

    def require(ok, reason):
        if not ok:
            raise SemanticCompositionProductClosureError("SC4_DYNAMIC_" + reason)

    require(
        manifest.admission_state == "approved"
        and manifest.side_effect_policy == "SEND_INPUT"
        and closure
        and not project.subblueprint_instances,
        "APPROVAL_REQUIRED",
    )
    nodes = project.node_map()
    allowed = {
        "orchestrator.bounded_cycle_gate",
        "orchestrator.scene_state_source",
        "control.camera_navigation_step",
        "logic.scene_state_path_condition",
        "input.mouse_move_relative",
        "input.key_press",
        "perception.verify_action_effect",
        "core.wait",
        "core.log",
        "core.fail",
    }
    require(
        all(n.enabled and (n.spec.startswith("resource.") or n.spec in allowed) for n in project.nodes),
        "UNSUPPORTED_BODY",
    )
    gates = [n for n in project.nodes if n.spec == "orchestrator.bounded_cycle_gate"]
    checks = [n for n in project.nodes if n.spec == "perception.verify_action_effect"]
    require(
        len(gates) == 1
        and all(
            type(gates[0].params.get(k)) is int and 0 < gates[0].params[k] <= cap
            for k, cap in (("max_cycles", 100), ("max_dispatches", 100), ("max_elapsed_ms", 30000))
        ),
        "BOUND_REQUIRED",
    )
    require(
        len(checks) == 1
        and not checks[0].params.get("calibration_only")
        and checks[0].params.get("effect_kind") == "scene_path_equals"
        and checks[0].params.get("scene_path") == manifest.effect_signature.get("scene_path")
        and checks[0].params.get("expected_value") == manifest.effect_signature.get("expected")
        and checks[0].params.get("require_same_generation", True),
        "EFFECT_REQUIRED",
    )
    gate, check = gates[0], checks[0]
    edges = [e for e in project.edges if e.enabled]
    resources = {r.id: r for r in project.resources}

    def source(n, port, kind):
        links = [
            e
            for e in edges
            if e.dst_node == n.id and e.dst_port == port and e.kind == kind and e.src_port == port
        ]
        require(len(links) == 1, "BINDING_REQUIRED")
        return nodes[links[0].src_node]

    scenes = [n for n in project.nodes if n.spec == "orchestrator.scene_state_source"]
    inputs = [n for n in project.nodes if n.spec.startswith("input.")]
    require(scenes and inputs, "OBSERVED_INPUT_REQUIRED")
    for n in scenes + inputs:
        port = "capture_source" if n in scenes else "supervised_desktop_io_policy"
        provider = source(n, port, "resource")
        resource = resources.get(provider.params.get("resource_id"))
        require(resource and resource.resource_type == port, "RESOURCE_REQUIRED")
        v = resource.value
        if n in scenes:
            require(
                n.params.get("required_fresh") is True
                and v.get("source_kind") == "window_client"
                and v.get("target_role") == "primary",
                "FRESH_WINDOW_REQUIRED",
            )
        else:
            require(
                v.get("capture_scope") == "window"
                and v.get("window_binding_id")
                and v.get("allow_human_takeover", True),
                "WINDOW_POLICY_REQUIRED",
            )
    action = source(check, "action_receipt", "data")
    baseline = source(check, "scene_state", "data")
    require(action in inputs and baseline in scenes, "CAUSAL_BINDING_REQUIRED")
    flow = [e for e in edges if e.kind == "exec"]
    # Only an explicitly bound, reversible pair can precede the loop.
    probes = {}
    for edge in edges:
        if edge.dst_port in {"probe_out", "probe_back"}:
            require(
                edge.kind == "data"
                and edge.src_port == "action_receipt"
                and nodes[edge.dst_node].spec == "control.camera_navigation_step"
                and nodes[edge.src_node].spec == "input.mouse_move_relative"
                and edge.dst_port not in probes,
                "INVALID_PROBE",
            )
            probes[edge.dst_port] = edge.src_node
    if probes:
        require(
            set(probes) == {"probe_out", "probe_back"} and len(set(probes.values())) == 2, "INVALID_PROBE"
        )
        for axis in ("dx", "dy"):
            d = nodes[probes["probe_out"]].params.get(axis)
            require(
                type(d) is int
                and 0 < abs(d) <= 24
                and nodes[probes["probe_back"]].params.get(axis) == -d
                and not any(e.dst_node in probes.values() and e.dst_port == axis for e in edges),
                "INVALID_PROBE",
            )
    dag = TopologicalSorter()
    for e in flow:
        if gate.id not in (e.src_node, e.dst_node):
            dag.add(e.dst_node, e.src_node)
    try:
        dag.prepare()
    except CycleError:
        require(False, "GATE_BYPASS")
    interface = project.blueprint_interface
    require(interface and len(interface.bindings) == 2, "INTERFACE_REQUIRED")
    ports = {b.interface_port_id: b for b in interface.bindings}
    require(
        len(manifest.typed_inputs) == len(manifest.typed_outputs) == 1
        and set(ports) == {manifest.typed_inputs[0].port_id, manifest.typed_outputs[0].port_id},
        "INTERFACE_REQUIRED",
    )
    start = ports[manifest.typed_inputs[0].port_id].internal_node_id
    end = ports[manifest.typed_outputs[0].port_id]
    require(
        nodes[end.internal_node_id].spec == "core.log"
        and end.internal_port_id == "success"
        and [(e.src_node, e.src_port) for e in flow if e.dst_node == end.internal_node_id]
        == [(check.id, "success")]
        and [(e.src_node, e.src_port) for e in flow if e.dst_node == check.id] == [(action.id, "success")]
        and not any(e.src_node == end.internal_node_id for e in flow),
        "VERIFIED_EXIT_REQUIRED",
    )
    # Traverse all paths, including failure ports. An exit cannot bypass a
    # fresh sample or the current iteration's continue branch.
    pending = [(start, False, None, 0)]
    seen = set()
    while pending:
        state = pending.pop()
        if state in seen:
            continue
        seen.add(state)
        node_id, gated, fresh, measured = state
        if not gated and nodes[node_id] in inputs:
            require(
                measured < len(probes) and node_id == probes[("probe_out", "probe_back")[measured]],
                "UNGATED_INPUT",
            )
            measured += 1
        if node_id == gate.id:
            require(measured == len(probes), "PROBE_BYPASS")
        if nodes[node_id] in inputs:
            require(fresh is not None, "FRESH_SAMPLE_REQUIRED")
        if node_id == action.id:
            require(gated and fresh == baseline.id, "GATE_BYPASS")
        for e in flow:
            if e.src_node != node_id:
                continue
            if e.src_port in {"failure", "timeout", "cancelled_before_issue"} or (
                node_id == gate.id and e.src_port != "continue"
            ):
                require(nodes[e.dst_node].spec == "core.fail", "FAILURE_MUST_STOP")
            pending.append(
                (
                    e.dst_node,
                    gated or node_id == gate.id,
                    node_id
                    if nodes[node_id] in scenes
                    else None
                    if node_id == gate.id or nodes[node_id] in inputs
                    else fresh,
                    measured,
                )
            )
    require((action.id, True, baseline.id, len(probes)) in seen, "UNREACHABLE_ACTION")


def _require_key_sequence(project, manifest, closure):
    """Only the reviewed one/two-press chain with a fresh negative baseline for each press."""
    nodes = project.node_map()
    steps = [n for n in project.nodes if n.spec == "input.key_press"]
    count = len(steps)
    goal = manifest.effect_signature.get("scene_path")
    from automation_studio.input_backend_registry import default_input_backend_descriptor_registry
    outputs = [r for r in project.resources if r.resource_type == "output_transport"]
    backends = default_input_backend_descriptor_registry()
    policies = [r.value for r in project.resources if r.resource_type == "supervised_desktop_io_policy"]
    if (len(outputs) != 1 or backends.require(outputs[0].value["backend_id"]).actuation_target_scope != "exact_window"
            or not closure or manifest.admission_state != "approved" or manifest.side_effect_policy != "SEND_INPUT"
            or project.subblueprint_instances or project.watchers or count not in (1, 2)
            or not goal or manifest.effect_signature.get("expected") is not True
            or len(policies) != 1 or policies[0]["max_actions"] != count
            or policies[0]["allowed_actions"] != ["key_press"] or not policies[0]["allow_human_takeover"]):
        raise SemanticCompositionProductClosureError("SC4_SEQUENCE_SCOPE_INVALID")
    specs = {"effect": "perception.verify_action_effect", "done": "core.log", "blocked": "core.fail"}
    links = {("effect", "success", "done", "exec_in"), ("effect", "timeout", "blocked", "exec_in")}
    for i in range(1, count + 1):
        view, idle, press = f"before_{i}", f"idle_{i}", f"press_{i}"
        specs.update({view: "orchestrator.scene_state_source", idle: "logic.scene_state_path_condition",
                      press: "input.key_press"})
        links.update({(view, "success", idle, "exec_in"), (view, "scene_state", idle, "scene_state"),
                      (idle, "true", press, "exec_in"), (idle, "false", "blocked", "exec_in"),
                      (press, "success", "effect" if i == count else f"before_{i+1}", "exec_in")})
    links.update({(view, "scene_state", "effect", "scene_state"), (press, "action_receipt", "effect", "action_receipt")})
    if (any({e.dst_port for e in project.edges if e.enabled and e.kind == "resource" and e.dst_node == n.id}
            != {"output_transport", "supervised_desktop_io_policy"} for n in steps)
            or project.entry_node != "before_1" or
            {n.id: n.spec for n in project.nodes if not n.spec.startswith("resource.")} != specs
            or any(not n.enabled for n in project.nodes)
            or {(e.src_node, e.src_port, e.dst_node, e.dst_port) for e in project.edges
                if e.enabled and e.kind != "resource"} != links):
        raise SemanticCompositionProductClosureError("SC4_SEQUENCE_GRAPH_INVALID")
    verify = nodes["effect"].params
    if (verify.get("effect_kind") != "scene_path_equals" or verify.get("scene_path") != goal
            or verify.get("expected_value") is not True or verify.get("calibration_only")
            or not verify.get("require_same_generation", True)
            or any(not nodes[f"before_{i}"].params.get("required_fresh")
                   or nodes[f"idle_{i}"].params.get("path") != goal
                   or nodes[f"idle_{i}"].params.get("operator") != "=="
                   or nodes[f"idle_{i}"].params.get("expected") is not False for i in range(1, count + 1))):
        raise SemanticCompositionProductClosureError("SC4_SEQUENCE_EFFECT_INVALID")
    return count


def _require_visual_click(project, manifest, closure):
    """One approved, window-scoped recognition action per AP1 budget unit."""
    if (manifest.admission_state != "approved" or manifest.side_effect_policy != "SEND_INPUT"
            or not closure or not manifest.applicability.get("composition_family")):
        raise SemanticCompositionProductClosureError("SC4_APPROVED_VISUAL_BUNDLE_REQUIRED")
    active = [n for n in project.nodes if not n.spec.startswith("resource.")]
    probes = [n for n in active if n.spec in {"vision.template_match", "vision.wait_template_match", "vision.yolo_detect"}]
    targets = [n for n in active if n.spec in {"target.from_recognition", "target.from_scene_state"}]
    scenes = [n for n in active if n.spec == "orchestrator.scene_state_source"]
    clicks = [n for n in active if n.spec == "input.click_target"]
    passive = {"core.start", "core.log", "core.wait", "core.fail", "core.end",
               "perception.verify_action_effect", "perception.await_fresh_observation"}
    if (project.subblueprint_instances or len(probes) != 1 or len(targets) != 1 or len(clicks) != 1
            or len(scenes) != int(targets[0].spec == "target.from_scene_state")
            or len([n for n in active if n.spec not in passive]) != 3 + len(scenes)):
        raise SemanticCompositionProductClosureError("SC4_SINGLE_RECOGNITION_CLICK_REQUIRED")
    probe, target, click = probes[0], targets[0], clicks[0]
    links = {(e.src_node, e.src_port, e.dst_node, e.dst_port) for e in project.edges if e.enabled}
    if probe.spec == "vision.yolo_detect" and not any(
        n.spec == "resource.yolo_model" and (n.id, "model", probe.id, "model") in links
        for n in project.nodes
    ):
        raise SemanticCompositionProductClosureError("SC4_MATCHED_CLICK_TARGET_REQUIRED")
    if target.params.get("max_issue_source_frame_age_ms", 0) <= 0:
        raise SemanticCompositionProductClosureError("SC4_CLICK_FRAME_AGE_LIMIT_REQUIRED")
    if scenes:
        scene = scenes[0]
        observers = scene.params["perception_profile"]["observers"]
        entities = [o for o in observers if o["output"]["kind"] == "entity_position"]
        if (len(entities) != 1 or entities[0]["observer_type"] != "rgb_patch_template"
                or entities[0]["output"].get("entity_role") != "target"
                or entities[0]["params"].get("reject_ambiguous") is not True
                or not target.params.get("require_visible", True) or not target.params.get("require_fresh", True)
                or (probe.id, "success", scene.id, "exec_in") not in links
                or (scene.id, "success", target.id, "exec_in") not in links
                or (scene.id, "scene_state", target.id, "scene_state") not in links
                or not any((n.id, "template", probe.id, "template") in links
                           and n.params.get("resource_id") == entities[0]["params"].get("template_resource_id")
                           for n in project.nodes)):
            raise SemanticCompositionProductClosureError("SC4_MATCHED_CLICK_TARGET_REQUIRED")
    elif (not target.params.get("require_match", True) or target.params.get("allow_fallback")
            or (probe.id, "result", target.id, "recognition") not in links):
        raise SemanticCompositionProductClosureError("SC4_MATCHED_CLICK_TARGET_REQUIRED")
    if ((target.id, "target", click.id, "target") not in links
            or (target.id, "success", click.id, "exec_in") not in links):
        raise SemanticCompositionProductClosureError("SC4_MATCHED_CLICK_TARGET_REQUIRED")
    resources = {r.id: r.value for r in project.resources}
    for consumer, port, field, expected in (
        *((n, "capture_source", k, v) for n in [probe, *scenes]
          for k, v in (("source_kind", "window_client"), ("target_role", "primary"))),
        (click, "supervised_desktop_io_policy", "capture_scope", "window"),
    ):
        sources = [n for n in project.nodes if (n.id, port, consumer.id, port) in links]
        if len(sources) != 1 or resources[sources[0].params["resource_id"]][field] != expected:
            raise SemanticCompositionProductClosureError("SC4_WINDOW_SCOPED_CLICK_REQUIRED")


def _resolve_step(
    proposal_step,
    *,
    ordinal: int,
    target: Path,
    stepwise: bool,
    entries: Mapping[str, LearnedCapabilityRegistryEntry],
    registry_repository: ExactLearnedCapabilityRegistryPort,
) -> tuple[ResolvedSemanticCompositionStep, LearnedCapabilityManifest, Path]:
    entry = entries.get(proposal_step.entry_key)
    if entry is None:
        raise SemanticCompositionProductClosureError(
            "SC4_EXACT_REGISTRY_ENTRY_MISSING", proposal_step.entry_key
        )
    if (
        entry.capability_id != proposal_step.capability_id
        or entry.revision != proposal_step.revision
        or entry.content_hash != proposal_step.content_hash
    ):
        raise SemanticCompositionProductClosureError(
            "SC4_EXACT_REGISTRY_IDENTITY_MISMATCH", proposal_step.entry_key
        )
    try:
        if stepwise:
            blueprint_path, closure = registry_repository.resolve_blueprint_bundle(entry)
        else:
            blueprint_path = registry_repository.resolve_blueprint_path(entry)
    except LearnedCapabilityRegistryError as exc:
        raise SemanticCompositionProductClosureError(exc.args[0] if exc.args else "SC4_BLUEPRINT_RESOLUTION_FAILED") from exc
    manifest = load_manifest_for_blueprint(blueprint_path)
    if manifest is None:
        raise SemanticCompositionProductClosureError("SC4_SELECTED_MANIFEST_MISSING", blueprint_path.as_posix())
    if (
        manifest.capability_id != entry.capability_id
        or manifest.revision != entry.revision
        or manifest.content_hash != entry.content_hash
    ):
        raise SemanticCompositionProductClosureError("SC4_SELECTED_MANIFEST_IDENTITY_MISMATCH")
    project = validate_manifest_blueprint_integrity(manifest, blueprint_path, load_project=True)
    from automation_studio.body_vocabulary import observed_key_press
    dynamic = stepwise and manifest.applicability.get("composition_family") == "bounded_dynamic"
    sequence = stepwise and manifest.applicability.get("composition_family") == "verified_key_sequence"
    presses = _require_key_sequence(project, manifest, closure) if sequence else 0
    visual_click = stepwise and not dynamic and not sequence and not (
        manifest.applicability.get("composition_family") == "verified_atomic_side_effect"
        and not project.subblueprint_instances
        and ([n.spec for n in project.nodes if not n.spec.startswith("resource.")] == ["input.key_press"]
             or observed_key_press(project) is not None)
    )
    if dynamic:
        _require_bounded_dynamic_skill(project, manifest, closure)
    if visual_click:
        _require_visual_click(project, manifest, closure)
    if visual_click or dynamic or sequence:
        # Hierarchical template references must stay inside the new parent root.
        target.parent.mkdir(parents=True, exist_ok=True)
        local = Path(mkdtemp(prefix="visual_", dir=target.parent)) / blueprint_path.name
        materialize_dependency_closure(blueprint_path, local, closure)
        local.write_bytes(blueprint_path.read_bytes())
        verify_materialized_dependency_closure(local, closure)
        blueprint_path = local

    exec_inputs = [item for item in manifest.typed_inputs if item.edge_kind == "exec"]
    exec_outputs = [item for item in manifest.typed_outputs if item.edge_kind == "exec"]
    if len(exec_inputs) != 1 or len(exec_outputs) != 1:
        raise SemanticCompositionProductClosureError(
            "SC4_LINEAR_EXEC_INTERFACE_REQUIRED_V0_1",
            f"{entry.entry_key}: exec_inputs={len(exec_inputs)} exec_outputs={len(exec_outputs)}",
        )
    required_non_exec = [
        item for item in manifest.typed_inputs if item.edge_kind != "exec" and bool(item.required)
    ]
    if required_non_exec:
        raise SemanticCompositionProductClosureError(
            "SC4_REQUIRED_NON_EXEC_BINDING_UNSUPPORTED_V0_1",
            f"{entry.entry_key}: " + ",".join(item.port_id for item in required_non_exec),
        )
    if not bool(exec_inputs[0].required):
        raise SemanticCompositionProductClosureError(
            "SC4_EXEC_INPUT_MUST_BE_REQUIRED_V0_1", entry.entry_key
        )

    stage_id = f"semantic_step_{ordinal:03d}"
    object_id = f"semantic_capability_{ordinal:03d}_{sha256(entry.entry_key.encode('utf-8')).hexdigest()[:8]}"
    resolved = ResolvedSemanticCompositionStep(
        ordinal=ordinal,
        stage_id=stage_id,
        object_id=object_id,
        entry_key=entry.entry_key,
        capability_id=entry.capability_id,
        revision=entry.revision,
        content_hash=entry.content_hash,
        blueprint_path=blueprint_path.resolve(strict=False).as_posix(),
        blueprint_sha256=entry.blueprint_sha256,
        capability_export_revision=manifest.executable_blueprint_ref.capability_export_revision,
        exec_input_port=exec_inputs[0].port_id,
        exec_output_port=exec_outputs[0].port_id,
        side_effect_policy=manifest.side_effect_policy,
        visual_click=visual_click, bounded_dynamic=dynamic, sequence_presses=presses,
    )
    return resolved, manifest, blueprint_path.resolve(strict=False)


def materialize_semantic_composition_proposal(
    proposal: SemanticCompositionProposal,
    admission: SemanticCompositionMaterializationAdmission,
    registry_repository: ExactLearnedCapabilityRegistryPort,
    node_registry: NodeRegistry,
    *,
    project_name: str,
    target_blueprint_path: str | Path,
    seed_blueprint_path: str | Path | None = None,
    overwrite_target: bool = False,
    _catalogs: dict | None = None,
) -> SemanticCompositionMaterializationResult:
    """Explicitly materialize one exact SC3 proposal through existing Phase16 authoring."""

    target = Path(target_blueprint_path).expanduser().resolve(strict=False)
    try:
        _validate_proposal_and_admission(proposal, admission)
        if target.exists() and not overwrite_target:
            raise SemanticCompositionProductClosureError("SC4_TARGET_ALREADY_EXISTS", target.as_posix())
        entries = _exact_registry_entries(
            registry_repository, expected_revision=proposal.source_registry_revision,
            required_keys={step.entry_key for step in proposal.steps},
        )
        resolved_rows: list[ResolvedSemanticCompositionStep] = []
        manifests: list[LearnedCapabilityManifest] = []
        blueprint_paths: list[Path] = []
        seen_capability_revisions: dict[str, tuple[str, str]] = {}
        for ordinal, proposal_step in enumerate(proposal.steps, start=1):
            resolved, manifest, blueprint_path = _resolve_step(
                proposal_step,
                ordinal=ordinal,
                target=target,
                stepwise=bool(proposal.planned_route),
                entries=entries,
                registry_repository=registry_repository,
            )
            prior = seen_capability_revisions.get(resolved.capability_id)
            current = (resolved.revision, resolved.content_hash)
            if prior is not None and prior != current:
                raise SemanticCompositionProductClosureError(
                    "SC4_MULTIPLE_REVISIONS_SAME_CAPABILITY_UNSUPPORTED_V0_1",
                    resolved.capability_id,
                )
            seen_capability_revisions[resolved.capability_id] = current
            resolved_rows.append(resolved)
            manifests.append(manifest)
            blueprint_paths.append(blueprint_path)

        stages = tuple(
            MultiStageCapabilityStage.create(
                resolved.stage_id,
                object_id=resolved.object_id,
                capability_id=resolved.capability_id,
                accepted_source_kinds=[SOURCE_PROJECT_CAPABILITY],
                required_input_signatures=[_port_signature(item) for item in manifest.typed_inputs],
                required_output_signatures=[_port_signature(item) for item in manifest.typed_outputs],
                allowed_side_effect_policies=[manifest.side_effect_policy],
                require_declared_side_effect=True,
                require_runtime_mapping=True,
                title=manifest.display_name or manifest.capability_id,
                x=float((resolved.ordinal - 1) * 320),
                y=0.0,
            )
            for resolved, manifest in zip(resolved_rows, manifests)
        )
        connections = tuple(
            MultiStageConnection(
                connection_id=f"semantic_exec_{left.ordinal:03d}_{right.ordinal:03d}",
                kind="exec",
                src_stage_id=left.stage_id,
                src_port=left.exec_output_port,
                dst_stage_id=right.stage_id,
                dst_port=right.exec_input_port,
            )
            for left, right in zip(resolved_rows, resolved_rows[1:])
        )
        # Always resolve and integrity-check the exact manifest and asset above.
        # Visual bundles are relocated per action and must never reuse paths.
        key = resolved_rows[0]
        reusable = _catalogs is not None and len(resolved_rows) == 1 and not (key.visual_click or key.bounded_dynamic or key.sequence_presses)
        structural_plan = plan_generalized_multi_stage_composition(
            proposal.goal_ref,
            node_registry,
            project_name=_stable_text(project_name) or "Semantic Composition",
            entry_stage_id=key.stage_id,
            stages=stages,
            connections=connections,
            capability_blueprint_paths=tuple(dict.fromkeys(blueprint_paths)),
            _catalog=_catalogs.get(key) if reusable else None,
        )
        if not structural_plan.ready_for_materialization:
            details = ";".join(f"{gap.code}:{gap.detail}" for gap in structural_plan.gaps)
            raise SemanticCompositionProductClosureError(
                "SC4_EXISTING_STRUCTURAL_COMPOSITION_REJECTED", details
            )

        selections = {item.stage_id: item for item in structural_plan.selections}
        for resolved, manifest in zip(resolved_rows, manifests):
            selected = selections.get(resolved.stage_id)
            if selected is None:
                raise SemanticCompositionProductClosureError(
                    "SC4_STRUCTURAL_SELECTION_MISSING", resolved.stage_id
                )
            if Path(selected.source_path).resolve(strict=False).as_posix() != resolved.blueprint_path:
                raise SemanticCompositionProductClosureError(
                    "SC4_STRUCTURAL_SELECTION_SOURCE_DRIFT", resolved.entry_key
                )
            if selected.revision_or_hash != manifest.executable_blueprint_ref.capability_export_revision:
                raise SemanticCompositionProductClosureError(
                    "SC4_STRUCTURAL_SELECTION_EXPORT_REVISION_DRIFT", resolved.entry_key
                )

        if reusable and len(_catalogs) < 32:
            _catalogs[key] = structural_plan.catalog
        if target.exists() and overwrite_target:
            target.unlink()
        semantic_closure = {
            "require_unique_visual_target": any(row.visual_click for row in resolved_rows),
            "schema": SC4_MATERIALIZATION_SCHEMA,
            "contract": SC4_CONTRACT,
            "proposal_id": proposal.proposal_id,
            "admission_id": admission.admission_id,
            "source_scene_ref": proposal.source_scene_ref,
            "source_scene_identity": deepcopy(dict(proposal.source_scene_identity)),
            "source_registry_revision": proposal.source_registry_revision,
            "source_semantic_index_revision": proposal.source_semantic_index_revision,
            "exact_capability_refs": [item.exact_ref() for item in resolved_rows],
            "explicit_materialization_admission": True,
            "planner_runtime_plan_generation": False,
            "planner_runner_creation": False,
            "registry_direct_execution": False,
            "automatic_product_submission": False,
        }
        authoring = materialize_generalized_multi_stage_blueprint(
            structural_plan,
            node_registry,
            target_path=target,
            seed_blueprint_path=seed_blueprint_path,
            semantic_closure=semantic_closure,
        )
        return SemanticCompositionMaterializationResult(
            ok=True,
            terminal_reason="MATERIALIZED_NORMAL_SAVED_BLUEPRINT",
            proposal_id=proposal.proposal_id,
            admission_id=admission.admission_id,
            target_blueprint_path=target.as_posix(),
            resolved_steps=tuple(resolved_rows),
            structural_plan=structural_plan,
            authoring=authoring,
        )
    except Exception as exc:
        code = exc.code if isinstance(exc, SemanticCompositionProductClosureError) else "SC4_MATERIALIZATION_FAILED"
        detail = exc.detail if isinstance(exc, SemanticCompositionProductClosureError) else f"{type(exc).__name__}: {exc}"
        return SemanticCompositionMaterializationResult(
            ok=False,
            terminal_reason="MATERIALIZATION_REJECTED",
            proposal_id=proposal.proposal_id,
            admission_id=admission.admission_id,
            target_blueprint_path=target.as_posix(),
            error_code=code,
            detail=detail,
        )


def _default_verifier(outcome: CanonicalApplicationRunOutcome) -> SemanticCompositionProductVerification:
    receipt = outcome.receipt
    result = outcome.result
    ok = bool(
        receipt.ok
        and receipt.standard_compiler
        and receipt.unique_runner
        and not receipt.second_runner
        and receipt.identity_match
        and receipt.runner_started
        and result is not None
        and bool(result.ok)
    )
    return SemanticCompositionProductVerification(
        ok=ok,
        code="CANONICAL_TERMINAL_SUCCESS" if ok else "CANONICAL_TERMINAL_NOT_VERIFIED",
        diagnostics={
            "receipt_ok": bool(receipt.ok),
            "standard_compiler": bool(receipt.standard_compiler),
            "unique_runner": bool(receipt.unique_runner),
            "second_runner": bool(receipt.second_runner),
            "identity_match": bool(receipt.identity_match),
            "runner_started": bool(receipt.runner_started),
            "result_ok": bool(result is not None and result.ok),
        },
    )


def run_semantic_composition_product_closure(
    materialization: SemanticCompositionMaterializationResult,
    *,
    application_service: CanonicalApplicationRunService | None = None,
    postcondition_verifier: PostconditionVerifier | None = None,
    execution_mode: str = APPLICATION_MODE_DRY_RUN,
    max_steps: int | None = None,
    run_timeout_ms: int | None = None,
    skip_wait: bool = True,
    self_check: bool = False,
    requested_run_id: str = "",
    event_retention: int = 64,
) -> SemanticCompositionProductClosureResult:
    """Explicitly submit an already-materialized Saved Blueprint to the canonical host."""

    if not materialization.ok or materialization.authoring is None:
        return SemanticCompositionProductClosureResult(
            ok=False,
            terminal_reason="MATERIALIZATION_REQUIRED",
            materialization=materialization,
            error_code="SC4_MATERIALIZATION_REQUIRED",
        )
    service = application_service or CanonicalApplicationRunService()
    request = CanonicalApplicationRunRequest(
        project_path=materialization.target_blueprint_path,
        max_steps=max_steps,
        run_timeout_ms=run_timeout_ms,
        self_check=self_check,
        skip_wait=skip_wait,
        execution_mode=execution_mode,
        requested_run_id=requested_run_id,
        source_surface="sc4_semantic_composition_product_closure",
        event_retention=event_retention,
    )
    try:
        outcome = service.run(request)
    except CanonicalApplicationAdmissionError as exc:
        return SemanticCompositionProductClosureResult(
            ok=False,
            terminal_reason="CANONICAL_ADMISSION_FAILED",
            materialization=materialization,
            error_code=exc.code,
            detail=exc.detail,
        )
    except Exception as exc:
        return SemanticCompositionProductClosureResult(
            ok=False,
            terminal_reason="CANONICAL_EXECUTION_FAILED",
            materialization=materialization,
            error_code="SC4_CANONICAL_EXECUTION_FAILED",
            detail=f"{type(exc).__name__}: {exc}",
        )
    verification = (postcondition_verifier or _default_verifier)(outcome)
    if not verification.ok:
        return SemanticCompositionProductClosureResult(
            ok=False,
            terminal_reason="POSTCONDITION_FAILED",
            materialization=materialization,
            canonical_outcome=outcome,
            verification=verification,
            error_code=verification.code,
            detail=verification.detail,
        )
    return SemanticCompositionProductClosureResult(
        ok=True,
        terminal_reason="SEMANTIC_COMPOSITION_PRODUCT_CLOSED",
        materialization=materialization,
        canonical_outcome=outcome,
        verification=verification,
    )


__all__ = [
    "SC4_ADMISSION_SCHEMA",
    "SC4_MATERIALIZATION_SCHEMA",
    "SC4_PRODUCT_RESULT_SCHEMA",
    "SC4_CONTRACT",
    "SemanticCompositionProductClosureError",
    "SemanticCompositionMaterializationAdmission",
    "ResolvedSemanticCompositionStep",
    "SemanticCompositionMaterializationResult",
    "SemanticCompositionProductVerification",
    "SemanticCompositionProductClosureResult",
    "materialize_semantic_composition_proposal",
    "run_semantic_composition_product_closure",
]
