from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from automation_studio.blueprint_v2.models import BlueprintV2Project
from automation_studio.nodes.registry import NodeRegistry

INTENT_FRESHNESS_COMPOSITION_CONTRACT = (
    "scene_candidate_arbitration_dispatch_admission_post_action_freshness_lineage_controller_reobservation_v0_2"
)


@dataclass(frozen=True)
class IntentFreshnessCompositionIssue:
    code: str
    node_id: str
    detail: str

    def format(self) -> str:
        return f"{self.code}: node {self.node_id}: {self.detail}"


def _incoming(project: BlueprintV2Project, node_id: str, port: str, *, kind: str) -> list:
    return [
        edge for edge in project.edges
        if edge.enabled and edge.kind == kind and edge.dst_node == node_id and edge.dst_port == port
    ]


def _outgoing(project: BlueprintV2Project, node_id: str, port: str, *, kind: str) -> list:
    return [
        edge for edge in project.edges
        if edge.enabled and edge.kind == kind and edge.src_node == node_id and edge.src_port == port
    ]


def _exec_reaches(
    project: BlueprintV2Project,
    node_specs: dict[str, str],
    starts: Iterable[str],
    *,
    target_spec: str,
    forbidden_specs: frozenset[str],
    max_nodes: int = 256,
) -> tuple[bool, str]:
    queue = list(dict.fromkeys(str(item) for item in starts if str(item)))
    visited: set[str] = set()
    while queue and len(visited) < max_nodes:
        current = queue.pop(0)
        if current in visited:
            continue
        visited.add(current)
        spec = node_specs.get(current, "")
        if spec == target_spec:
            return True, current
        if spec in forbidden_specs:
            return False, current
        queue.extend(
            edge.dst_node for edge in project.edges
            if edge.enabled and edge.kind == "exec" and edge.src_node == current
        )
    return False, ""




def _unsafe_reentry_before_scene_source(
    project: BlueprintV2Project,
    node_specs: dict[str, str],
    starts: Iterable[str],
    *,
    scene_source_id: str,
    max_nodes: int = 256,
) -> str:
    """Return the first scene-derived decision/input node reached before re-observation.

    Controller terminal paths are allowed to end normally.  When they re-enter
    scene-derived decision or dispatch, however, they must cross the exact
    SceneStateSource that supplied the admitted intent first.  Reaching that
    source is a freshness boundary, so traversal stops there.
    """

    queue = list(dict.fromkeys(str(item) for item in starts if str(item)))
    visited: set[str] = set()
    forbidden_specs = frozenset({
        "orchestrator.scene_condition_evaluator",
        "orchestrator.declarative_candidate_evaluator",
        "orchestrator.behavior_profile",
        "orchestrator.route_profile",
        "orchestrator.contextual_decision_profile_stack",
        "orchestrator.intent_arbiter",
        "orchestrator.intent_dispatch_admission",
    })
    while queue and len(visited) < max_nodes:
        current = queue.pop(0)
        if current in visited:
            continue
        visited.add(current)
        if current == scene_source_id:
            # Crossing the exact source is the required structural boundary.
            continue
        spec = node_specs.get(current, "")
        if spec in forbidden_specs or spec.startswith("input."):
            return current
        queue.extend(
            edge.dst_node
            for edge in project.edges
            if edge.enabled and edge.kind == "exec" and edge.src_node == current
        )
    return ""


def validate_intent_freshness_composition(
    project: BlueprintV2Project,
    registry: NodeRegistry,
) -> tuple[IntentFreshnessCompositionIssue, ...]:
    """Validate the formal scene-derived intent execution lineage.

    This guard activates only when ``orchestrator.intent_dispatch_admission`` is
    authored. It does not require visual freshness for unrelated input nodes.
    For target-bound scene decisions it guarantees that the same SceneState
    feeds candidate production, arbitration and dispatch admission, and that a
    dispatched action receipt must pass through the generic fresh-observation
    barrier before another scene-derived decision or input dispatch.
    """

    node_by_id = {node.id: node for node in project.nodes}
    specs = {node.id: node.spec for node in project.nodes}
    issues: list[IntentFreshnessCompositionIssue] = []
    admissions = [
        node for node in project.nodes
        if node.spec == "orchestrator.intent_dispatch_admission" and node.enabled
    ]
    for admission in admissions:
        active_edges = _incoming(project, admission.id, "active_intent", kind="data")
        revision_edges = _incoming(project, admission.id, "arbitration_revision", kind="data")
        scene_edges = _incoming(project, admission.id, "scene_state", kind="data")
        if len(active_edges) != 1:
            issues.append(IntentFreshnessCompositionIssue(
                "INTENT_ADMISSION_ACTIVE_INTENT_LINEAGE_REQUIRED",
                admission.id,
                "exactly one active_intent data edge is required",
            ))
            continue
        arbiter_id = active_edges[0].src_node
        if specs.get(arbiter_id) != "orchestrator.intent_arbiter" or active_edges[0].src_port != "active_intent":
            issues.append(IntentFreshnessCompositionIssue(
                "INTENT_ADMISSION_ACTIVE_INTENT_SOURCE_INVALID",
                admission.id,
                "active_intent must come from orchestrator.intent_arbiter.active_intent",
            ))
            continue
        if len(revision_edges) != 1 or revision_edges[0].src_node != arbiter_id or revision_edges[0].src_port != "arbitration_revision":
            issues.append(IntentFreshnessCompositionIssue(
                "INTENT_ADMISSION_ARBITRATION_REVISION_LINEAGE_REQUIRED",
                admission.id,
                "arbitration_revision must come from the same IntentArbiter selection",
            ))
        if len(scene_edges) != 1 or scene_edges[0].src_port != "scene_state":
            issues.append(IntentFreshnessCompositionIssue(
                "INTENT_ADMISSION_SCENE_LINEAGE_REQUIRED",
                admission.id,
                "exactly one current scene_state edge is required",
            ))
            continue
        scene_source_id = scene_edges[0].src_node
        if specs.get(scene_source_id) != "orchestrator.scene_state_source":
            issues.append(IntentFreshnessCompositionIssue(
                "INTENT_ADMISSION_SCENE_SOURCE_INVALID",
                admission.id,
                "dispatch admission must consume orchestrator.scene_state_source.scene_state",
            ))

        arbiter_scene = _incoming(project, arbiter_id, "scene_state", kind="data")
        if len(arbiter_scene) != 1 or arbiter_scene[0].src_node != scene_source_id:
            issues.append(IntentFreshnessCompositionIssue(
                "INTENT_ARBITER_SCENE_LINEAGE_MISMATCH",
                arbiter_id,
                "arbiter and dispatch admission must consume the same SceneState fact",
            ))
        candidate_edges = _incoming(project, arbiter_id, "candidates", kind="data")
        if len(candidate_edges) != 1:
            issues.append(IntentFreshnessCompositionIssue(
                "INTENT_ARBITER_CANDIDATE_LINEAGE_REQUIRED",
                arbiter_id,
                "exactly one intent_candidate_list source is required",
            ))
        else:
            producer_id = candidate_edges[0].src_node
            producer = node_by_id.get(producer_id)
            producer_spec = registry.get(producer.spec) if producer is not None and registry.has(producer.spec) else None
            candidate_port = next(
                (port for port in (producer_spec.outputs if producer_spec is not None else ()) if port.name == candidate_edges[0].src_port),
                None,
            )
            if candidate_port is None or candidate_port.port_type != "intent_candidate_list":
                issues.append(IntentFreshnessCompositionIssue(
                    "INTENT_ARBITER_CANDIDATE_SOURCE_INVALID",
                    arbiter_id,
                    "candidates must come from a formal intent_candidate_list output",
                ))
            producer_scene = _incoming(project, producer_id, "scene_state", kind="data")
            if producer_scene and (len(producer_scene) != 1 or producer_scene[0].src_node != scene_source_id):
                issues.append(IntentFreshnessCompositionIssue(
                    "INTENT_CANDIDATE_SCENE_LINEAGE_MISMATCH",
                    producer_id,
                    "candidate producer must consume the same SceneState used by arbitration and admission",
                ))

        action_edges = _outgoing(project, admission.id, "action_target", kind="data")
        semantic_edges = _outgoing(
            project, admission.id, "semantic_action_request", kind="data"
        )
        if not action_edges and not semantic_edges:
            issues.append(IntentFreshnessCompositionIssue(
                "INTENT_ADMISSION_ACTION_TARGET_CONSUMER_REQUIRED",
                admission.id,
                "admitted ActionTarget or semantic_action_request must have an explicit downstream consumer",
            ))
            continue

        formal_input_edges = [
            edge for edge in action_edges
            if specs.get(edge.dst_node, "").startswith("input.")
        ]
        formal_controller_edges = []
        for edge in action_edges:
            consumer = node_by_id.get(edge.dst_node)
            consumer_spec = (
                registry.get(consumer.spec)
                if consumer is not None and registry.has(consumer.spec)
                else None
            )
            action_port = next(
                (port for port in (consumer_spec.inputs if consumer_spec is not None else ()) if port.name == edge.dst_port),
                None,
            )
            capabilities = set(getattr(consumer_spec, "capabilities", ()) or ())
            runtime = getattr(consumer_spec, "runtime", None)
            if (
                edge.dst_port == "action_target"
                and action_port is not None
                and action_port.port_type == "action_target"
                and runtime is not None
                and str(getattr(runtime, "op", "") or "") == "controller_task"
                and {
                    "stateful_controller",
                    "continuous_scene_observation",
                    "newer_frame_progress",
                    "terminal_input_release",
                    "action_target_exact_preissue_revalidation",
                    "no_direct_input_backend",
                }.issubset(capabilities)
            ):
                formal_controller_edges.append(edge)
        allowed_verification_edges = [
            edge for edge in action_edges
            if specs.get(edge.dst_node, "") == "perception.verify_action_effect"
            and edge.dst_port == "action_target"
        ]
        invalid_edges = [
            edge for edge in action_edges
            if edge not in formal_input_edges
            and edge not in formal_controller_edges
            and edge not in allowed_verification_edges
        ]
        for action_edge in invalid_edges:
            issues.append(IntentFreshnessCompositionIssue(
                "INTENT_ADMISSION_ACTION_TARGET_CONSUMER_INVALID",
                admission.id,
                f"ActionTarget consumer {action_edge.dst_node} is neither a formal input node, an exact-preissue stateful controller, nor the formal effect verifier",
            ))
        if action_edges and not formal_input_edges and not formal_controller_edges:
            issues.append(IntentFreshnessCompositionIssue(
                "INTENT_ADMISSION_ACTION_TARGET_INPUT_REQUIRED",
                admission.id,
                "at least one formal input node or exact-preissue stateful controller must consume the admitted ActionTarget",
            ))

        valid_semantic_controller_edges = []
        for semantic_edge in semantic_edges:
            consumer = node_by_id.get(semantic_edge.dst_node)
            consumer_spec = (
                registry.get(consumer.spec)
                if consumer is not None and registry.has(consumer.spec)
                else None
            )
            semantic_port = next(
                (
                    port
                    for port in (consumer_spec.inputs if consumer_spec is not None else ())
                    if port.name == semantic_edge.dst_port
                ),
                None,
            )
            capabilities = set(getattr(consumer_spec, "capabilities", ()) or ())
            runtime = getattr(consumer_spec, "runtime", None)
            valid_semantic_controller = bool(
                semantic_edge.dst_port == "semantic_action_request"
                and semantic_port is not None
                and semantic_port.port_type == "semantic_action_request"
                and runtime is not None
                and str(getattr(runtime, "op", "") or "") == "controller_task"
                and {
                    "stateful_controller",
                    "bounded_verified_action",
                    "observe_action_observe",
                    "post_action_verification",
                    "semantic_action_request_exact_preissue_revalidation",
                    "no_direct_input_backend",
                    "no_direct_capture",
                }.issubset(capabilities)
            )
            if valid_semantic_controller:
                valid_semantic_controller_edges.append(semantic_edge)
            else:
                issues.append(IntentFreshnessCompositionIssue(
                    "INTENT_ADMISSION_SEMANTIC_REQUEST_CONSUMER_INVALID",
                    admission.id,
                    (
                        f"semantic_action_request consumer {semantic_edge.dst_node} must be the "
                        "exact-preissue bounded verified ControllerTask boundary"
                    ),
                ))
        if semantic_edges and not valid_semantic_controller_edges:
            issues.append(IntentFreshnessCompositionIssue(
                "INTENT_ADMISSION_SEMANTIC_REQUEST_CONTROLLER_REQUIRED",
                admission.id,
                "at least one exact-preissue bounded verified ControllerTask must consume semantic_action_request",
            ))

        # A Controller may terminate the run directly.  If a terminal branch
        # re-enters scene-derived decision/dispatch, it must cross the exact
        # SceneStateSource first.  This forbids stale ActiveIntent/Candidate
        # resume without imposing a second scheduler or requiring every
        # Controller terminal to loop.
        formal_controller_ids = {
            edge.dst_node for edge in [*formal_controller_edges, *valid_semantic_controller_edges]
        }
        for controller_id in sorted(formal_controller_ids):
            for terminal_port in ("success", "cancelled", "failure", "timeout"):
                starts = [
                    edge.dst_node for edge in project.edges
                    if edge.enabled
                    and edge.kind == "exec"
                    and edge.src_node == controller_id
                    and edge.src_port == terminal_port
                ]
                if not starts:
                    continue
                unsafe_node = _unsafe_reentry_before_scene_source(
                    project,
                    specs,
                    starts,
                    scene_source_id=scene_source_id,
                )
                if unsafe_node:
                    issues.append(IntentFreshnessCompositionIssue(
                        "INTENT_CONTROLLER_REOBSERVATION_LINEAGE_INVALID",
                        controller_id,
                        (
                            f"{terminal_port} terminal path reaches scene-derived node {unsafe_node} "
                            "before the exact SceneStateSource; re-arbitration must re-observe first"
                        ),
                    ))

        for action_edge in formal_input_edges:
            input_id = action_edge.dst_node
            receipt_edges = _outgoing(project, input_id, "action_receipt", kind="data")
            barrier_ids = {
                edge.dst_node for edge in receipt_edges
                if specs.get(edge.dst_node) == "perception.await_fresh_observation"
                and edge.dst_port == "action_receipt"
            }
            if not barrier_ids:
                issues.append(IntentFreshnessCompositionIssue(
                    "INTENT_POST_ACTION_BARRIER_REQUIRED",
                    input_id,
                    "scene-derived input must connect action_receipt to perception.await_fresh_observation",
                ))
                continue
            success_starts = [
                edge.dst_node for edge in project.edges
                if edge.enabled and edge.kind == "exec" and edge.src_node == input_id and edge.src_port == "success"
            ]
            reached, reached_node = _exec_reaches(
                project,
                specs,
                success_starts,
                target_spec="perception.await_fresh_observation",
                forbidden_specs=frozenset({
                    "orchestrator.scene_condition_evaluator",
                    "orchestrator.declarative_candidate_evaluator",
                    "orchestrator.behavior_profile",
                    "orchestrator.route_profile",
                    "orchestrator.contextual_decision_profile_stack",
                    "orchestrator.intent_arbiter",
                    "orchestrator.intent_dispatch_admission",
                }),
            )
            if not reached:
                issues.append(IntentFreshnessCompositionIssue(
                    "INTENT_POST_ACTION_EXEC_LINEAGE_INVALID",
                    input_id,
                    f"success exec path must reach Fresh Observation Barrier before reevaluation; stopped at {reached_node or 'no path'}",
                ))
            for barrier_id in sorted(barrier_ids):
                reference_edges = _incoming(project, barrier_id, "reference_scene_state", kind="data")
                if len(reference_edges) != 1 or reference_edges[0].src_node != scene_source_id:
                    issues.append(IntentFreshnessCompositionIssue(
                        "INTENT_BARRIER_REFERENCE_SCENE_MISMATCH",
                        barrier_id,
                        "Fresh Observation Barrier must use the same pre-action SceneState lineage",
                    ))
                barrier_success = [
                    edge.dst_node for edge in project.edges
                    if edge.enabled and edge.kind == "exec" and edge.src_node == barrier_id and edge.src_port == "success"
                ]
                reached_scene, reached_node = _exec_reaches(
                    project,
                    specs,
                    barrier_success,
                    target_spec="orchestrator.scene_state_source",
                    forbidden_specs=frozenset({
                        "orchestrator.scene_condition_evaluator",
                        "orchestrator.declarative_candidate_evaluator",
                        "orchestrator.behavior_profile",
                        "orchestrator.route_profile",
                        "orchestrator.contextual_decision_profile_stack",
                        "orchestrator.intent_arbiter",
                        "orchestrator.intent_dispatch_admission",
                        specs.get(input_id, ""),
                    }),
                )
                if not reached_scene:
                    issues.append(IntentFreshnessCompositionIssue(
                        "INTENT_BARRIER_REEVALUATION_LINEAGE_INVALID",
                        barrier_id,
                        f"barrier success must reach a fresh SceneState before another decision/input; stopped at {reached_node or 'no path'}",
                    ))
    return tuple(issues)


__all__ = [
    "INTENT_FRESHNESS_COMPOSITION_CONTRACT",
    "IntentFreshnessCompositionIssue",
    "validate_intent_freshness_composition",
]
