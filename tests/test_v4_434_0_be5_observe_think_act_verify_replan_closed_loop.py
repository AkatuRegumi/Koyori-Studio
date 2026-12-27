from __future__ import annotations

import ast
from pathlib import Path
import shutil
import time

import pytest

from automation_studio.canonical_application_run_service import CanonicalApplicationRunService
from automation_studio.blueprint_runtime_product import RuntimeServiceBundle
from automation_studio.brain_action_closed_loop import (
    BrainActionClosedLoopCoordinator,
    BrainActionClosedLoopError,
    brain_action_closed_loop_authority_facts,
)
from automation_studio.brain_context_projection import create_brain_context_source_fact, project_brain_context
from automation_studio.brain_intent_admission_routing import BrainIntentAdmissionRouter, BrainIntentAdmissionScope
from automation_studio.brain_provider_host import BrainProviderHost, BrainProviderSpec
from automation_studio.brain_task_session import BrainTaskKernel
from automation_studio.semantic_action_product_path_v4224 import SimulatedSemanticActionWorld, _make_executor

ROOT = Path(__file__).resolve().parents[1]
WORKER = "{project_root}/tools/be2_brain_provider_worker_fixture.py"
PROJECT = "examples/reactive_openmenu_bounded_product_path.blueprint_v2.json"


def _fact(session_id: str, suffix: str, *, fresh: bool = True):
    now = int(time.time() * 1000)
    return create_brain_context_source_fact(
        kind="FRESH_EVIDENCE",
        ref=f"evidence:be5:{session_id}:{suffix}",
        source_schema="be5_test_evidence_v0_1",
        payload={"surface": "menu", "visible": True, "suffix": suffix},
        summary=f"BE5 fresh menu evidence {suffix}.",
        observed_at_ms=now,
        expires_at_ms=now + 120_000,
        freshness="FRESH" if fresh else "STALE",
        priority=100,
        provenance_refs=(f"frame:be5:{suffix}",),
        relevance_terms=("menu", suffix),
    )


def _projection(kernel: BrainTaskKernel, session_id: str, suffix: str, *, extra=(), include_fresh: bool = True):
    s = kernel.session(session_id)
    facts = []
    if include_fresh:
        facts.append(_fact(session_id, suffix))
    facts.extend(kernel.outstanding_work_source_facts(session_id))
    facts.extend(extra)
    return project_brain_context(
        goal_ref=s.goal_ref,
        goal_summary=s.goal_summary,
        constraints=s.constraints,
        source_facts=tuple(facts),
        projection_id=f"brain.context.projection.be5.{suffix}",
    )


def _action_work(kernel: BrainTaskKernel, session_id: str, suffix: str):
    projection = _projection(kernel, session_id, suffix)
    request = kernel.begin_turn(session_id, projection)
    spec = BrainProviderSpec.from_dict(
        {
            "provider_id": f"brain.fixture.be5.{suffix}",
            "model_id": "model-be5",
            "worker_argv": ["{python}", WORKER],
            "settings": {"intent_kind": "PROPOSE_ACTION", "summary_prefix": suffix},
            "network_scope": "NONE",
        }
    )
    invocation = BrainProviderHost((spec,), project_root=ROOT).invoke(
        projection,
        request,
        provider_id=spec.provider_id,
        model_id=spec.model_id,
        timeout_ms=5_000,
    )
    assert invocation.status == "COMPLETED" and invocation.response is not None
    routed = BrainIntentAdmissionRouter().admit(
        request,
        invocation.response,
        current_scope=BrainIntentAdmissionScope.from_request(request),
    )
    assert routed.admitted and routed.ticket is not None
    kernel.accept_route_ticket(session_id, request, routed.ticket)
    work = kernel.session(session_id).pending_work()[0]
    assert work.work_kind == "ACTION_PROPOSAL"
    assert work.evidence_refs
    return work


def _setup(suffix: str):
    kernel = BrainTaskKernel()
    session = kernel.create_session(
        session_id=f"brain.task.session.be5.{suffix}",
        goal_ref=f"goal:be5:{suffix}",
        goal_summary="Open the menu through the canonical product path and verify the observed result.",
        constraints=("Brain output cannot directly own body execution.",),
    )
    work = _action_work(kernel, session.session_id, suffix)
    binding = BrainActionClosedLoopCoordinator.create_binding(
        binding_id=f"binding.be5.{suffix}.open_menu",
        project_path=PROJECT,
        project_root=ROOT,
        allowed_goal_refs=(session.goal_ref,),
    )
    coordinator = BrainActionClosedLoopCoordinator(kernel, (binding,), project_root=ROOT, application_run_owner=CanonicalApplicationRunService())
    return kernel, session, work, binding, coordinator


def _services(*, mutate: bool = True):
    world = SimulatedSemanticActionWorld(mode="open_menu", mutate=mutate)
    executor, driver = _make_executor(world, owner="be5-test")
    bundle = RuntimeServiceBundle(
        goal_dispatch_executor=executor,
        goal_dispatch_executor_real_input=False,
        scene_state_provider=world.provider,
    )
    return bundle, world, executor, driver


def test_be5_explicit_local_admission_then_canonical_unique_runner_verified_action() -> None:
    kernel, session, work, binding, coordinator = _setup("success")
    current = _projection(kernel, session.session_id, "admit")
    admission = coordinator.admit_action(
        session_id=session.session_id,
        work_ref=work.work_ref,
        binding_id=binding.binding_id,
        current_projection=current,
    )
    services, world, executor, driver = _services(mutate=True)
    result = coordinator.execute_admitted_action(admission.admission_id, services=services, max_steps=60)
    assert result.verified is True
    assert result.status == "VERIFIED"
    assert result.semantic_terminal_reason == "semantic_action_post_observation_verified"
    assert world.menu_open is True
    assert executor.invocation_count == 1
    assert driver.input_clean is True
    assert not kernel.session(session.session_id).pending_work()


def test_be5_recent_action_result_returns_to_next_be1_context_for_replan() -> None:
    kernel, session, work, binding, coordinator = _setup("feedback")
    admission = coordinator.admit_action(
        session_id=session.session_id,
        work_ref=work.work_ref,
        binding_id=binding.binding_id,
        current_projection=_projection(kernel, session.session_id, "feedback-admit"),
    )
    services, *_ = _services(mutate=True)
    result = coordinator.execute_admitted_action(admission.admission_id, services=services, max_steps=60)
    facts = coordinator.recent_action_result_source_facts(session.session_id)
    projection = _projection(kernel, session.session_id, "feedback-next", extra=facts)
    recent = [item for item in projection.selected if item.source.kind == "RECENT_ACTION_RESULT"]
    assert recent
    assert recent[0].source.ref == result.result_id
    assert recent[0].source.payload["verified"] is True


def test_be5_fresh_current_evidence_is_required_before_local_action_admission() -> None:
    kernel, session, work, binding, coordinator = _setup("fresh")
    projection = _projection(kernel, session.session_id, "no-fresh", include_fresh=False)
    with pytest.raises(BrainActionClosedLoopError, match="BE5_FRESH_CURRENT_EVIDENCE_REQUIRED"):
        coordinator.admit_action(
            session_id=session.session_id,
            work_ref=work.work_ref,
            binding_id=binding.binding_id,
            current_projection=projection,
        )


def test_be5_failed_post_observation_becomes_terminal_result_without_automatic_retry() -> None:
    kernel, session, work, binding, coordinator = _setup("failed-verify")
    admission = coordinator.admit_action(
        session_id=session.session_id,
        work_ref=work.work_ref,
        binding_id=binding.binding_id,
        current_projection=_projection(kernel, session.session_id, "failed-admit"),
    )
    services, world, executor, driver = _services(mutate=False)
    result = coordinator.execute_admitted_action(admission.admission_id, services=services, max_steps=60)
    assert result.verified is False
    assert result.status == "FAILED"
    assert world.menu_open is False
    assert executor.invocation_count == 1
    assert driver.input_clean is True
    assert not kernel.session(session.session_id).pending_work()
    assert coordinator.diagnostics()["automatic_retry"] is False
    facts = coordinator.recent_action_result_source_facts(session.session_id)
    assert facts[0].payload["verified"] is False


def test_be5_admission_is_single_use_and_cannot_replay_body_execution() -> None:
    kernel, session, work, binding, coordinator = _setup("replay")
    admission = coordinator.admit_action(
        session_id=session.session_id,
        work_ref=work.work_ref,
        binding_id=binding.binding_id,
        current_projection=_projection(kernel, session.session_id, "replay-admit"),
    )
    services, *_ = _services(mutate=True)
    coordinator.execute_admitted_action(admission.admission_id, services=services, max_steps=60)
    with pytest.raises(BrainActionClosedLoopError, match="BE5_ADMISSION_REPLAY_REJECTED"):
        coordinator.execute_admitted_action(admission.admission_id, services=services, max_steps=60)


def test_be5_saved_blueprint_hash_is_rechecked_between_admission_and_execution(tmp_path: Path) -> None:
    root = tmp_path / "project"
    root.mkdir()
    project = root / "action.blueprint_v2.json"
    shutil.copy2(ROOT / PROJECT, project)
    kernel = BrainTaskKernel()
    session = kernel.create_session(
        session_id="brain.task.session.be5.hash",
        goal_ref="goal:be5:hash",
        goal_summary="Verify exact bound Saved Blueprint integrity.",
    )
    work = _action_work(kernel, session.session_id, "hash")
    binding = BrainActionClosedLoopCoordinator.create_binding(
        binding_id="binding.be5.hash",
        project_path=project,
        project_root=root,
        allowed_goal_refs=(session.goal_ref,),
    )
    coordinator = BrainActionClosedLoopCoordinator(kernel, (binding,), project_root=root, application_run_owner=CanonicalApplicationRunService())
    admission = coordinator.admit_action(
        session_id=session.session_id,
        work_ref=work.work_ref,
        binding_id=binding.binding_id,
        current_projection=_projection(kernel, session.session_id, "hash-admit"),
    )
    project.write_text(project.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    services, *_ = _services(mutate=True)
    with pytest.raises(BrainActionClosedLoopError, match="BE5_BINDING_PROJECT_CHANGED_AFTER_ADMISSION"):
        coordinator.execute_admitted_action(admission.admission_id, services=services, max_steps=60)



def test_be5_local_admission_expires_before_body_execution_and_cannot_be_reused_late() -> None:
    kernel, session, work, binding, coordinator = _setup("expiry")
    admission = coordinator.admit_action(
        session_id=session.session_id,
        work_ref=work.work_ref,
        binding_id=binding.binding_id,
        current_projection=_projection(kernel, session.session_id, "expiry-admit"),
        now_ms=1_000,
    )
    services, *_ = _services(mutate=True)
    with pytest.raises(BrainActionClosedLoopError, match="BE5_ADMISSION_EXPIRED"):
        coordinator.execute_admitted_action(admission.admission_id, services=services, max_steps=60, now_ms=31_001)


def test_be5_recent_action_result_freshness_cannot_be_laundered_by_later_projection() -> None:
    kernel, session, work, binding, coordinator = _setup("freshness-history")
    admission = coordinator.admit_action(
        session_id=session.session_id,
        work_ref=work.work_ref,
        binding_id=binding.binding_id,
        current_projection=_projection(kernel, session.session_id, "freshness-admit"),
    )
    services, *_ = _services(mutate=True)
    result = coordinator.execute_admitted_action(admission.admission_id, services=services, max_steps=60)
    later = result.completed_at_ms + 5 * 60 * 1000 + 1
    facts = coordinator.recent_action_result_source_facts(session.session_id, now_ms=later)
    assert facts[0].freshness == "STALE"
    assert facts[0].expires_at_ms == result.completed_at_ms + 5 * 60 * 1000

def test_be5_product_binding_is_local_and_brain_cannot_choose_arbitrary_project_path() -> None:
    kernel, session, work, _binding, coordinator = _setup("unknown-binding")
    with pytest.raises(BrainActionClosedLoopError, match="BE5_BINDING_NOT_FOUND"):
        coordinator.admit_action(
            session_id=session.session_id,
            work_ref=work.work_ref,
            binding_id="provider.supplied.arbitrary.path",
            current_projection=_projection(kernel, session.session_id, "unknown-admit"),
        )


def test_be5_authority_inventory_and_ast_preserve_one_canonical_body_path() -> None:
    facts = brain_action_closed_loop_authority_facts()
    assert facts["explicit_local_action_admission_required"] is True
    assert facts["fresh_be1_grounding_required"] is True
    assert facts["admission_expiry_required"] is True
    assert facts["bounded_run_timeout_required"] is True
    assert facts["saved_blueprint_hash_binding_required"] is True
    assert facts["canonical_product_service_used"] is True
    assert facts["standard_compiler_required"] is True
    assert facts["unique_runner_required"] is True
    assert facts["post_observation_verification_required"] is True
    assert facts["recent_action_result_projection_present"] is True
    assert facts["second_runtime_present"] is False
    assert facts["provider_execution_authority"] is False
    assert facts["direct_runner_authority"] is False
    assert facts["direct_input_authority"] is False
    assert facts["background_scheduler_present"] is False
    assert facts["automatic_retry"] is False

    source = (ROOT / "automation_studio" / "brain_action_closed_loop.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported_modules = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported_modules.add(node.module or "")
    forbidden = ("runtime_plan", "runner", "input_service", "generic_input_product", "desktop_actuation")
    assert not any(fragment in name for name in imported_modules for fragment in forbidden)
    assert "automation_studio.canonical_application_run_service" in imported_modules
    assert "run_canonical_product(" not in source
