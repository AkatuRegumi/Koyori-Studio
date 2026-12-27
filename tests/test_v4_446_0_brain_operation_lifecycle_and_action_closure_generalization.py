from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
import inspect
import threading
import time

import pytest

from automation_studio.brain_action_closed_loop import (
    BrainActionClosedLoopCoordinator,
    RESULT_EFFECT_UNKNOWN as ACTION_EFFECT_UNKNOWN,
)
from automation_studio.brain_active_perception import (
    BrainActivePerceptionCoordinator,
    BrainObservationCapabilityBinding,
    LocalObservationBundle,
    RESULT_TIMED_OUT as OBSERVATION_TIMED_OUT,
)
from automation_studio.brain_context_projection import create_brain_context_source_fact, project_brain_context
from automation_studio.brain_embodiment_contract import validate_brain_provider_candidate
from automation_studio.brain_intent_admission_routing import BrainIntentAdmissionRouter, BrainIntentAdmissionScope
from automation_studio.brain_operation_lifecycle import (
    BrainOperationSupervisor,
    OP_CANCEL_REQUESTED_EFFECT_UNKNOWN,
    OP_EFFECT_UNKNOWN,
    OP_TIMED_OUT_KNOWN_NO_EFFECT,
)
from automation_studio.brain_task_session import BrainTaskKernel
from automation_studio.brain_tool_workspace_capability import (
    BrainToolCapabilityBinding,
    BrainToolWorkspaceCapabilityBus,
    LocalToolCapabilityResult,
    RESULT_CANCEL_REQUESTED_EFFECT_UNKNOWN,
    RESULT_EFFECT_UNKNOWN,
)


REGRESSION_META = {
    "tiers": ("focused", "resident_brain_productization"),
    "area": "brain_operation_lifecycle_action_closure_generalization",
    "serial": True,
    "parallel_safe": False,
    "writes": (),
    "source_chain": True,
    "materializes_shared_artifact": False,
}

ROOT = Path(__file__).resolve().parents[1]


def _fresh_fact(ref: str, *, now: int, freshness: str = "FRESH"):
    return create_brain_context_source_fact(
        kind="FRESH_EVIDENCE",
        ref=ref,
        source_schema="v446_test_fact_v0_1",
        payload={"ref": ref},
        summary=f"V4.446 evidence {ref}",
        observed_at_ms=max(1, now - (60_000 if freshness == "STALE" else 0)),
        expires_at_ms=(now - 1 if freshness == "STALE" else now + 60_000),
        freshness=freshness,
        priority=100,
    )


def _route_tool_work(
    bus: BrainToolWorkspaceCapabilityBus,
    kernel: BrainTaskKernel,
    *,
    binding: BrainToolCapabilityBinding,
    now: int,
):
    evidence_ref = "evidence:v446:tool"
    projection = project_brain_context(
        goal_ref="goal:v446:tool",
        goal_summary="Run one bounded local capability.",
        source_facts=(_fresh_fact(evidence_ref, now=now), bus.available_capability_source_facts(now_ms=now)[0]),
        constraints=("Use only exact product-owned capability bindings.",),
        now_ms=now,
        projection_id="brain.context.projection.v446.tool",
    )
    session = kernel.create_session(
        session_id="brain.session.v446.tool",
        goal_ref="goal:v446:tool",
        goal_summary="Run one bounded local capability.",
        constraints=("Use only exact product-owned capability bindings.",),
        now_ms=now,
    )
    request = kernel.begin_turn(session.session_id, projection, now_ms=now)
    response = validate_brain_provider_candidate(
        request,
        {
            "schema": "brain_provider_candidate_v0_1",
            "request_id": request.request_id,
            "session_id": request.session_id,
            "turn_id": request.turn_id,
            "goal_ref": request.goal_ref,
            "context_digest": request.context_digest,
            "disposition": "CANDIDATE",
            "summary": "Use exact local capability.",
            "intent": {
                "schema": "brain_intent_candidate_v0_1",
                "intent_kind": "REQUEST_REASONING",
                "summary": "Use exact local capability.",
                "subject_ref": binding.capability_ref,
                "candidate_ref": binding.binding_id,
                "evidence_refs": [evidence_ref],
                "constraint_refs": ["brain.constraints.current-turn"],
                "confidence": 0.95,
            },
            "error_code": "",
        },
        provider_id="brain.fixture.v446",
        model_id="model-v446",
        received_at_ms=now,
    )
    routed = BrainIntentAdmissionRouter().admit(
        request,
        response,
        current_scope=BrainIntentAdmissionScope.from_request(
            request, authoritative_subject_refs=bus.authoritative_capability_refs()
        ),
        now_ms=now,
    )
    assert routed.admitted and routed.ticket is not None
    kernel.accept_route_ticket(session.session_id, request, routed.ticket, now_ms=now)
    return session, projection, kernel.session(session.session_id).pending_work()[0]


def test_v446_supervisor_readonly_timeout_returns_control_and_discards_late_result() -> None:
    supervisor = BrainOperationSupervisor(name="v446-readonly")

    def owner(plan):
        time.sleep(0.20)
        return {"late": True}

    started = time.monotonic()
    outcome = supervisor.invoke(
        operation_id="op:v446:readonly-timeout",
        owner=owner,
        plan=object(),
        timeout_ms=50,
        effect_class="READ_ONLY",
    )
    elapsed = time.monotonic() - started
    assert elapsed < 0.18
    assert outcome.state == OP_TIMED_OUT_KNOWN_NO_EFFECT
    assert outcome.effect_known is True
    assert outcome.retry_safe is True
    assert outcome.late_result_possible is True
    time.sleep(0.22)
    diagnostics = supervisor.diagnostics()
    assert diagnostics["late_result_discarded_count"] == 1
    assert diagnostics["active_operation_count"] == 0


def test_v446_supervisor_side_effect_cancel_returns_effect_unknown_without_retry() -> None:
    supervisor = BrainOperationSupervisor(name="v446-side-effect")
    owner_started = threading.Event()
    result_box: list[object] = []

    def owner(plan, *, operation_context):
        owner_started.set()
        assert operation_context.cancel_event.wait(1.0)
        time.sleep(0.02)
        return {"possibly_applied": True}

    def invoke() -> None:
        result_box.append(
            supervisor.invoke(
                operation_id="op:v446:cancel-unknown",
                owner=owner,
                plan=object(),
                timeout_ms=1000,
                effect_class="BOUNDED_WORKSPACE_TASK",
            )
        )

    thread = threading.Thread(target=invoke)
    thread.start()
    assert owner_started.wait(0.5)
    assert supervisor.cancel("op:v446:cancel-unknown", reason="test_cancel") is True
    thread.join(0.5)
    assert not thread.is_alive()
    outcome = result_box[0]
    assert outcome.state == OP_CANCEL_REQUESTED_EFFECT_UNKNOWN
    assert outcome.effect_known is False
    assert outcome.retry_safe is False


def test_v446_ec1_readonly_owner_deadline_is_real_and_retry_safe() -> None:
    now = int(time.time() * 1000)
    capability_ref = "observation.capability.v446.current-environment"
    binding = BrainObservationCapabilityBinding(
        binding_id="observation.binding.v446.current-environment",
        capability_ref=capability_ref,
        owner_id="resident.perception.v446",
        target_ref="resident.current_environment",
        source_kinds=("SCENE_STATE",),
        deadline_ms=100,
        max_fresh_age_ms=10_000,
    )

    def owner(plan):
        time.sleep(0.25)
        return LocalObservationBundle(True, "OK", binding.owner_id, binding.target_ref)

    kernel = BrainTaskKernel()
    coordinator = BrainActivePerceptionCoordinator(kernel, (binding,), {binding.owner_id: owner})
    evidence_ref = "evidence:v446:observation"
    projection = project_brain_context(
        goal_ref="goal:v446:observation",
        goal_summary="Request one fresh observation.",
        source_facts=(_fresh_fact(evidence_ref, now=now), coordinator.available_capability_source_facts(now_ms=now)[0]),
        now_ms=now,
    )
    session = kernel.create_session(
        session_id="brain.session.v446.observation",
        goal_ref="goal:v446:observation",
        goal_summary="Request one fresh observation.",
        now_ms=now,
    )
    request = kernel.begin_turn(session.session_id, projection, now_ms=now)
    response = validate_brain_provider_candidate(
        request,
        {
            "schema": "brain_provider_candidate_v0_1",
            "request_id": request.request_id,
            "session_id": request.session_id,
            "turn_id": request.turn_id,
            "goal_ref": request.goal_ref,
            "context_digest": request.context_digest,
            "disposition": "CANDIDATE",
            "summary": "Observe.",
            "intent": {
                "schema": "brain_intent_candidate_v0_1",
                "intent_kind": "REQUEST_OBSERVATION",
                "summary": "Observe current environment.",
                "subject_ref": capability_ref,
                "candidate_ref": binding.binding_id,
                "evidence_refs": [evidence_ref],
                "constraint_refs": [],
                "confidence": 0.95,
            },
            "error_code": "",
        },
        provider_id="brain.fixture.v446",
        model_id="model-v446",
        received_at_ms=now,
    )
    routed = BrainIntentAdmissionRouter().admit(
        request,
        response,
        current_scope=BrainIntentAdmissionScope.from_request(
            request, authoritative_subject_refs=coordinator.authoritative_capability_refs()
        ),
        now_ms=now,
    )
    assert routed.admitted and routed.ticket is not None
    kernel.accept_route_ticket(session.session_id, request, routed.ticket, now_ms=now)
    work = kernel.session(session.session_id).pending_work()[0]
    plan = coordinator.create_plan(
        session_id=session.session_id,
        work_ref=work.work_ref,
        current_projection=projection,
        now_ms=now,
    )
    started = time.monotonic()
    result = coordinator.perform_plan(plan.plan_id)
    assert time.monotonic() - started < 0.22
    assert result.status == OBSERVATION_TIMED_OUT
    assert result.operation_state == OP_TIMED_OUT_KNOWN_NO_EFFECT
    assert result.effect_known is True
    assert result.retry_safe is True


def test_v446_ec2_side_effect_timeout_is_first_class_effect_unknown_and_late_result_cannot_reopen() -> None:
    now = int(time.time() * 1000)
    binding = BrainToolCapabilityBinding(
        binding_id="tool.binding.v446.write",
        capability_ref="tool.capability.v446.write",
        capability_family="CONTROLLED_TASK",
        effect_class="BOUNDED_WORKSPACE_TASK",
        owner_id="product.v446.write-owner",
        target_ref="workspace.v446",
        operation_ref="workspace.v446.bounded-write",
        profile_ref="workspace.v446.profile",
        result_schema="v446_write_result_v0_1",
        deadline_ms=100,
    )

    def owner(plan):
        time.sleep(0.25)
        return LocalToolCapabilityResult(
            True,
            "OK",
            binding.owner_id,
            binding.target_ref,
            binding.result_schema,
            {"state": "late-complete"},
            int(time.time() * 1000),
        )

    kernel = BrainTaskKernel()
    bus = BrainToolWorkspaceCapabilityBus(kernel, (binding,), {binding.owner_id: owner})
    session, projection, work = _route_tool_work(bus, kernel, binding=binding, now=now)
    plan = bus.create_plan(session_id=session.session_id, work_ref=work.work_ref, current_projection=projection, now_ms=now)
    result = bus.perform_plan(plan.plan_id)
    assert result.status == RESULT_EFFECT_UNKNOWN
    assert result.operation_state == OP_EFFECT_UNKNOWN
    assert result.effect_known is False
    assert result.retry_safe is False
    assert result.late_result_possible is True
    result_id = result.result_id
    time.sleep(0.22)
    assert bus.diagnostics()["operation_lifecycle"]["late_result_discarded_count"] == 1
    assert bus.recent_result_source_facts(session.session_id)[0].ref == result_id


def test_v446_ec2_side_effect_cancellation_is_effect_unknown_and_cooperative() -> None:
    now = int(time.time() * 1000)
    binding = BrainToolCapabilityBinding(
        binding_id="tool.binding.v446.cancel",
        capability_ref="tool.capability.v446.cancel",
        capability_family="CONTROLLED_TASK",
        effect_class="BOUNDED_WORKSPACE_TASK",
        owner_id="product.v446.cancel-owner",
        target_ref="workspace.v446",
        operation_ref="workspace.v446.cancel-test",
        profile_ref="workspace.v446.profile",
        result_schema="v446_cancel_result_v0_1",
        deadline_ms=1000,
    )
    started = threading.Event()

    def owner(plan, *, operation_context):
        started.set()
        assert operation_context.cancel_event.wait(1.0)
        time.sleep(0.02)
        return LocalToolCapabilityResult(
            True,
            "OK",
            binding.owner_id,
            binding.target_ref,
            binding.result_schema,
            {"state": "cancel-race"},
            int(time.time() * 1000),
        )

    kernel = BrainTaskKernel()
    bus = BrainToolWorkspaceCapabilityBus(kernel, (binding,), {binding.owner_id: owner})
    session, projection, work = _route_tool_work(bus, kernel, binding=binding, now=now)
    plan = bus.create_plan(session_id=session.session_id, work_ref=work.work_ref, current_projection=projection, now_ms=now)
    box: list[object] = []
    thread = threading.Thread(target=lambda: box.append(bus.perform_plan(plan.plan_id)))
    thread.start()
    assert started.wait(0.5)
    assert bus.cancel_plan(plan.plan_id, reason="v446_test_cancel") is True
    thread.join(0.5)
    assert not thread.is_alive()
    result = box[0]
    assert result.status == RESULT_CANCEL_REQUESTED_EFFECT_UNKNOWN
    assert result.operation_state == OP_CANCEL_REQUESTED_EFFECT_UNKNOWN
    assert result.effect_known is False
    assert result.retry_safe is False


def test_v446_stale_scene_can_reobserve_from_current_body_authority_without_retimestamping_or_prompt_capability_authority() -> None:
    now = int(time.time() * 1000)
    capability_ref = "observation.capability.v446.bootstrap"
    binding = BrainObservationCapabilityBinding(
        binding_id="observation.binding.v446.bootstrap",
        capability_ref=capability_ref,
        owner_id="resident.perception.v446.bootstrap",
        target_ref="resident.current_environment",
        source_kinds=("SCENE_STATE",),
        deadline_ms=1000,
        max_fresh_age_ms=10_000,
    )
    kernel = BrainTaskKernel()
    coordinator = BrainActivePerceptionCoordinator(
        kernel, (binding,), {binding.owner_id: lambda plan: LocalObservationBundle(True, "OK", binding.owner_id, binding.target_ref)}
    )
    stale_ref = "evidence:v446:stale-scene"
    stale = _fresh_fact(stale_ref, now=now, freshness="STALE")
    projection = project_brain_context(
        goal_ref="goal:v446:bootstrap",
        goal_summary="Re-observe after all scene evidence expired.",
        source_facts=(stale,),
        now_ms=now,
        projection_id="brain.context.projection.v446.bootstrap",
    )
    authority = next(item for item in projection.selected if item.source.kind == "AUTHORITY")
    assert all(item.source.ref != capability_ref for item in projection.selected)
    assert stale.freshness == "STALE"
    assert stale.observed_at_ms < now

    session = kernel.create_session(
        session_id="brain.session.v446.bootstrap",
        goal_ref="goal:v446:bootstrap",
        goal_summary="Re-observe after all scene evidence expired.",
        now_ms=now,
    )
    request = kernel.begin_turn(session.session_id, projection, now_ms=now)
    response = validate_brain_provider_candidate(
        request,
        {
            "schema": "brain_provider_candidate_v0_1",
            "request_id": request.request_id,
            "session_id": request.session_id,
            "turn_id": request.turn_id,
            "goal_ref": request.goal_ref,
            "context_digest": request.context_digest,
            "disposition": "CANDIDATE",
            "summary": "Use body authority to request a new observation.",
            "intent": {
                "schema": "brain_intent_candidate_v0_1",
                "intent_kind": "REQUEST_OBSERVATION",
                "summary": "Request a new current environment observation.",
                "subject_ref": capability_ref,
                "candidate_ref": binding.binding_id,
                "evidence_refs": [authority.source.ref],
                "constraint_refs": [],
                "confidence": 0.99,
            },
            "error_code": "",
        },
        provider_id="brain.fixture.v446",
        model_id="model-v446",
        received_at_ms=now,
    )
    routed = BrainIntentAdmissionRouter().admit(
        request,
        response,
        current_scope=BrainIntentAdmissionScope.from_request(
            request, authoritative_subject_refs=coordinator.authoritative_capability_refs()
        ),
        now_ms=now,
    )
    assert routed.admitted and routed.ticket is not None
    assert routed.diagnostics["subject_admitted_from_authoritative_catalog"] is True
    assert routed.diagnostics["trusted_reobservation_bootstrap_used"] is True
    kernel.accept_route_ticket(session.session_id, request, routed.ticket, now_ms=now)
    work = kernel.session(session.session_id).pending_work()[0]
    plan = coordinator.create_plan(
        session_id=session.session_id,
        work_ref=work.work_ref,
        current_projection=projection,
        now_ms=now,
    )
    assert plan.grounding_mode == "TRUSTED_REOBSERVATION_BOOTSTRAP"
    assert plan.source_evidence_refs == (authority.source.ref,)
    assert stale.freshness == "STALE"
    assert stale.observed_at_ms < now


def test_v446_be5_generic_verification_accepts_renamed_result_node_without_fixed_goal_close_or_terminal_string(tmp_path: Path) -> None:
    from dataclasses import replace
    from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
    from automation_studio.canonical_application_run_service import CanonicalApplicationRunRequest, CanonicalApplicationRunService
    from copy import deepcopy
    from tests.test_v4_434_0_be5_observe_think_act_verify_replan_closed_loop import _services, PROJECT

    project = load_blueprint_v2(ROOT / PROJECT)
    renamed = {"dispatch": "totally_renamed_dispatch_node", "goal_close": "renamed_lifecycle"}
    for node in project.nodes:
        node.id = renamed.get(node.id, node.id)
    for edge in project.edges:
        edge.src_node = renamed.get(edge.src_node, edge.src_node)
        edge.dst_node = renamed.get(edge.dst_node, edge.dst_node)
    path = tmp_path / "renamed.blueprint_v2.json"
    save_blueprint_v2(project, path)
    services, world, executor, driver = _services()

    def different_presentation_detail(**kwargs):
        # The existing executor still produces every action/proof fact. Only
        # presentation wording changes; the canonical owner freezes the Receipt.
        receipt = executor(**kwargs)
        payload = deepcopy(receipt.payload)
        detail = "verification_succeeded_with_a_different_reason"
        payload["semantic_action_result"]["terminal_reason"] = detail
        return replace(receipt, detail=detail, payload=payload)

    services = replace(services, goal_dispatch_executor=different_presentation_detail)
    owner = CanonicalApplicationRunService()
    outcome = owner.run(CanonicalApplicationRunRequest(path, max_steps=60), services=services)
    owned = owner.revalidate_terminal_evidence(outcome.run_id, expected_receipt=outcome.receipt)
    proof = owned["semantic_verification"]["causal_verification"]
    dispatch = outcome.result.goal_dispatch_results["totally_renamed_dispatch_node"]
    state, goal_id, reason, evidence, source = BrainActionClosedLoopCoordinator._semantic_verification(outcome)
    assert state == "VERIFIED"
    assert goal_id == dispatch["dispatch_envelope"]["goal_id"]
    assert reason == "verification_succeeded_with_a_different_reason"
    assert evidence == tuple(dict.fromkeys((*dispatch["dispatch_envelope"]["source_evidence_ids"], proof["evidence_ref"])))
    assert "totally_renamed_dispatch_node" in source
    assert "goal_close" not in source
    assert world.menu_open and driver.input_clean and executor.invocation_count == 1
    legacy = SimpleNamespace(**{name: getattr(outcome.receipt, name) for name in (
        "standard_compiler", "unique_runner", "second_runner", "identity_match",
        "runner_started", "run_state", "run_id", "runner_run_id")})
    assert BrainActionClosedLoopCoordinator._semantic_verification(replace(outcome, receipt=legacy))[0] == "UNVERIFIED"


def test_v446_be5_preserves_runtimeplan_wait_and_unknown_effect_contract_is_explicit() -> None:
    source = inspect.getsource(BrainActionClosedLoopCoordinator.execute_admitted_action)
    assert "skip_wait=False" in source
    assert "skip_wait=True" not in source
    diagnostics_source = inspect.getsource(BrainActionClosedLoopCoordinator.diagnostics)
    assert "runtimeplan_wait_semantics_preserved" in diagnostics_source
    assert "fixed_goal_close_node_required" in diagnostics_source
    assert ACTION_EFFECT_UNKNOWN == "EFFECT_UNKNOWN"
