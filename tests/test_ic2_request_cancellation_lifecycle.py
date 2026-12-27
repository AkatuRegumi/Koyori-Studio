"""IC2 ordering proofs. Events control races; only OS boundaries are doubled."""
from __future__ import annotations

import inspect
from dataclasses import replace
from pathlib import Path
import threading
import time
from types import SimpleNamespace

import pytest

from automation_studio.brain_operation_lifecycle import (
    BrainOperationSupervisor, OP_CANCELLED, OP_CANCEL_REQUESTED_EFFECT_UNKNOWN,
    OP_COMPLETED, OP_EFFECT_UNKNOWN, OP_TIMED_OUT_KNOWN_NO_EFFECT,
)
from automation_studio.brain_provider_host import BrainProviderHost
from automation_studio.brain_task_session import BrainTaskKernel, BrainTaskSessionError
from automation_studio.brain_tool_workspace_capability import (
    BrainToolCapabilityBinding, BrainToolWorkspaceCapabilityBus, LocalToolCapabilityResult,
)
from automation_studio.canonical_application_run_service import (
    CanonicalApplicationRunService, CanonicalApplicationRunRequest, CanonicalApplicationAdmissionError,
)
from automation_studio.resident_application_host import ResidentApplicationHost
from automation_studio.resident_request_inbox import (
    ResidentRequestInbox, ResidentNaturalLanguageGoalRequest, ResidentRunOptions,
    ResidentRunSavedBlueprintRequest, REQUEST_CANCELLED, REQUEST_CANCEL_REQUESTED,
    REQUEST_CLARIFICATION_REQUIRED, REQUEST_RESOLUTION_ESCALATION_REQUIRED, REQUEST_AUTHORING_FAILED,
)
from automation_studio.resident_clarification import build_resident_clarification_handoff
from automation_studio.resident_resolution_escalation import build_resolution_escalation_handoff
from automation_studio.resident_higher_model_resolution import ResidentHigherModelResolutionPolicy
from automation_studio.resident_brain_lifecycle import ResidentBrainLifecycleService
from automation_studio.runtime_plan.run_control import RunControl
from tests import test_v4_431_0_be2_brain_provider_host_replaceable_adapter as be2
from tests import test_v4_445_0_resident_brain_lifecycle_integration_foundation as resident
from tests import test_v4_446_0_brain_operation_lifecycle_and_action_closure_generalization as operations
from tests import test_ic1_application_run_ownership as ic1
from tests import test_phase15d_resident_request_goal_inbox as goals
from tests import test_phase18e_clarification_reply_roundtrip as clarification
from tests import test_koyori_organ_oc2_resident_brain_interaction_consumption as oc2
from automation_studio.resident_brain_interaction import ResidentBrainInteractionService
from automation_studio.resident_brain_lifecycle import ResidentBrainLifecycleConfig, ResidentBrainLifecycleError

ROOT = Path(__file__).resolve().parents[1]
REGRESSION_META = {
    "tiers": ("focused", "integration_closure"), "area": "request_cancellation_lifecycle",
    "serial": True, "parallel_safe": False, "writes": ("tmp_path",),
    "source_chain": True, "materializes_shared_artifact": False,
}


def _start(call):
    result = {}
    done = threading.Event()
    def invoke():
        try:
            result["value"] = call()
        except BaseException as exc:
            result["error"] = exc
        finally:
            done.set()
    thread = threading.Thread(target=invoke, daemon=True)
    thread.start()
    return thread, done, result


def _finish(started):
    thread, done, result = started
    assert done.wait(10), "bounded operation did not return"
    thread.join(1)
    assert not thread.is_alive()
    assert "error" not in result, result.get("error")
    return result["value"]


def _provider():
    return BrainProviderHost((be2._spec("brain.ic2", "model.ic2"),), project_root=ROOT)


def _invoke(host, *, session="brain.session.ic2", timeout=5000, cancel_event=None):
    projection, request = be2._projection_and_request(session_id=session)
    call = lambda: host.invoke(projection, request, provider_id="brain.ic2", model_id="model.ic2",
                               timeout_ms=timeout, cancel_event=cancel_event)
    return request, call


@pytest.mark.parametrize("winner", ("result", "cancel"))
def test_provider_terminal_commit_has_single_winner_through_validation(monkeypatch, winner):
    host = _provider()
    request, invoke = _invoke(host)
    entered, release, cancel_ready, cancel_go = (threading.Event() for _ in range(4))
    parse = host._parse_worker_result
    def blocked_parse(*args, **kwargs):
        entered.set()
        assert release.wait(10)
        return parse(*args, **kwargs)
    monkeypatch.setattr(host, "_parse_worker_result", blocked_parse)
    running = _start(invoke)
    cancellation = None
    try:
        assert entered.wait(8)
        def cancel():
            cancel_ready.set()
            assert cancel_go.wait(10)
            return host.cancel_request(request.request_id, reason="ic2_exact_cancel")
        cancellation = _start(cancel)
        assert cancel_ready.wait(2)
        # Both contenders exist; these gates define which terminal claim wins.
        if winner == "cancel":
            cancel_go.set()
            assert _finish(cancellation) is True  # signal, parsing remains blocked
            assert not running[1].is_set()
            assert host.active_worker_count(session_id=request.session_id) == 1
            release.set()
            result = _finish(running)
            assert result.status == "CANCELLED" and result.response is None
        else:
            release.set()
            result = _finish(running)
            assert result.status == "COMPLETED" and result.response is not None
            cancel_go.set()
            assert _finish(cancellation) is False
        assert result.request_id == request.request_id
        assert host.cancel_request(request.request_id) is False
        assert host.active_worker_count() == 0
        counts = host.diagnostics()
        assert counts["completed_count"] == (winner == "result")
        assert counts["cancelled_count"] == (winner == "cancel")
        assert counts["timeout_count"] == 0
    finally:
        release.set()
        cancel_go.set()
        _finish(running)
        if cancellation is not None:
            _finish(cancellation)


def test_provider_deadline_wins_even_if_validation_finishes_late(monkeypatch):
    host = _provider()
    request, invoke = _invoke(host)
    parse = host._parse_worker_result
    def expire_during_validation(*args, **kwargs):
        # Advance the existing worker deadline at the validation barrier, without sleeping.
        with host._lock:
            host._active[request.request_id].deadline_monotonic = time.monotonic() - 1
        return parse(*args, **kwargs)
    monkeypatch.setattr(host, "_parse_worker_result", expire_during_validation)
    result = invoke()
    assert result.status == "TIMED_OUT" and result.response is None
    assert host.diagnostics()["completed_count"] == 0
    assert host.diagnostics()["timeout_count"] == 1
    assert not host.cancel_request(request.request_id)


def test_rejected_provider_call_cannot_claim_another_invocation_with_same_request_id(monkeypatch):
    host = _provider()
    projection, request = be2._projection_and_request(session_id="brain.session.ic2.same-id")
    entered, release = threading.Event(), threading.Event()
    parse = host._parse_worker_result
    def blocked(*args, **kwargs):
        entered.set()
        assert release.wait(10)
        return parse(*args, **kwargs)
    monkeypatch.setattr(host, "_parse_worker_result", blocked)
    running = _start(lambda: host.invoke(projection, request, provider_id="brain.ic2", model_id="model.ic2", timeout_ms=5000))
    try:
        assert entered.wait(8)
        rejected = host.invoke(projection, request, provider_id="foreign.provider", model_id="foreign.model", timeout_ms=5000)
        assert rejected.status != "COMPLETED"
        assert not host._active[request.request_id].terminal_claimed
        assert host.cancel_request(request.request_id)
        release.set()
        assert _finish(running).status == "CANCELLED"
    finally:
        release.set()
        _finish(running)


def test_session_signal_before_issue_does_not_start_provider(monkeypatch):
    import automation_studio.brain_provider_host as source
    host = _provider()
    cancelled = threading.Event()
    cancelled.set()
    request, invoke = _invoke(host, cancel_event=cancelled)
    def forbidden(*args, **kwargs):
        pytest.fail("cancelled session issued a worker")
    monkeypatch.setattr(source.subprocess, "Popen", forbidden)
    result = invoke()
    assert result.status == "CANCELLED" and result.request_id == request.request_id
    assert host.active_worker_count() == 0


@pytest.mark.parametrize("operation", ("cancel", "timeout"))
def test_real_provider_worker_bounded_termination_is_not_signal_receipt(monkeypatch, operation):
    import automation_studio.brain_provider_host as source
    host = BrainProviderHost((be2._spec("brain.ic2", "model.ic2", sleep_ms=30000),), project_root=ROOT)
    entered = threading.Event()
    children = []
    popen = source.subprocess.Popen
    def observed_popen(*args, **kwargs):
        child = popen(*args, **kwargs)
        children.append(child)
        communicate = child.communicate
        def observed_communicate(*args, **kwargs):
            entered.set()  # existing active registry is already populated here
            return communicate(*args, **kwargs)
        child.communicate = observed_communicate
        return child
    monkeypatch.setattr(source.subprocess, "Popen", observed_popen)
    request, invoke = _invoke(host, timeout=600 if operation == "timeout" else 5000)
    running = _start(invoke)
    try:
        assert entered.wait(5)
        assert host.cancel_session("foreign.session") == 0
        if operation == "cancel":
            assert host.cancel_session(request.session_id, reason="shutdown") == 1
        result = _finish(running)
        assert result.status == ("CANCELLED" if operation == "cancel" else "TIMED_OUT")
        assert result.response is None
        assert children[0].poll() is not None
        assert host.active_worker_count() == 0
    finally:
        host.cancel_session(request.session_id)
        _finish(running)


@pytest.mark.parametrize("cancel_source", ("close", "session"))
def test_resident_cancelled_provider_cannot_cross_be3_or_restart_turn(tmp_path, monkeypatch, cancel_source):
    service = ResidentBrainLifecycleService(
        config=resident._enabled_config(resident._registry(tmp_path)), project_root=ROOT,
        context_service=resident._ContextService(), visual_context_service=resident._VisualContextService(),
    )
    entered, release = threading.Event(), threading.Event()
    host = service._provider_host
    parse = host._parse_worker_result
    def blocked_parse(*args, **kwargs):
        entered.set()
        assert release.wait(10)
        return parse(*args, **kwargs)
    monkeypatch.setattr(host, "_parse_worker_result", blocked_parse)
    admitted = []
    admit = service._router.admit
    def observed_admit(*args, **kwargs):
        admitted.append(args[0].request_id)
        return admit(*args, **kwargs)
    monkeypatch.setattr(service._router, "admit", observed_admit)
    try:
        service.start()
        session_id = service.session_id
        assert entered.wait(8)
        session = service._kernel.session(session_id)
        request = session.active_request
        assert request is not None
        if cancel_source == "close":
            assert service.close(timeout_s=0) is False
        else:
            service._kernel.cancel(session_id, now_ms=int(time.time() * 1000))
        assert session.status == "CANCELLED" and session.active_request is None
        assert session.cancellation_event.is_set()
        # Terminal cognitive state and accepted cancellation do not claim worker cleanup.
        assert host.active_worker_count(session_id=session_id) == 1
        release.set()
        assert service.wait(timeout_s=5)
        assert not admitted
        assert session.turns_started == 1 and session.turns_committed == 0
        assert not session.pending_work()
        assert service.health()["observation_count"] == 0
        assert host.active_worker_count() == 0
        assert host.diagnostics()["cancelled_count"] == 1
        with pytest.raises(BrainTaskSessionError):
            service._kernel.resume(session_id)
    finally:
        release.set()
        assert service.close(timeout_s=5)


def test_close_before_worker_registration_propagates_session_fence(tmp_path, monkeypatch):
    import automation_studio.brain_provider_host as source
    service = ResidentBrainLifecycleService(
        config=resident._enabled_config(resident._registry(tmp_path)), project_root=ROOT,
        context_service=resident._ContextService(), visual_context_service=resident._VisualContextService(),
    )
    entered, release = threading.Event(), threading.Event()
    build = service._provider_host._provider_turn_input
    def blocked_input(*args, **kwargs):
        entered.set()
        assert release.wait(10)
        return build(*args, **kwargs)
    monkeypatch.setattr(service._provider_host, "_provider_turn_input", blocked_input)
    monkeypatch.setattr(source.subprocess, "Popen", lambda *a, **k: pytest.fail("late worker issued after close"))
    try:
        service.start()
        session_id = service.session_id
        assert entered.wait(5)
        assert service._provider_host.active_worker_count() == 0
        assert service.close(timeout_s=0) is False
        release.set()
        assert service.wait(timeout_s=5)
        assert service._kernel.session(session_id).status == "CANCELLED"
        assert service.health()["turn_count"] == 1
    finally:
        release.set()
        assert service.close(timeout_s=5)


@pytest.mark.parametrize("effect", ("READ_ONLY", "BOUNDED_WORKSPACE_TASK"))
@pytest.mark.parametrize("termination", ("cancel", "timeout"))
def test_existing_operation_supervisor_preserves_effect_and_discards_late_owner(effect, termination, monkeypatch):
    supervisor = BrainOperationSupervisor(name="ic2")
    entered, release, worker_done, cancel_event = (threading.Event() for _ in range(4))
    worker = supervisor._worker
    def observed_worker(*args):
        try:
            return worker(*args)
        finally:
            worker_done.set()
    monkeypatch.setattr(supervisor, "_worker", observed_worker)
    def owner(plan):
        entered.set()
        assert release.wait(10)
        return {"late": True}
    running = _start(lambda: supervisor.invoke(
        operation_id="op.ic2.exact", owner=owner, plan=object(), effect_class=effect,
        timeout_ms=150 if termination == "timeout" else 5000, cancel_event=cancel_event,
    ))
    try:
        assert entered.wait(2)
        handle = supervisor._active["op.ic2.exact"]
        if termination == "cancel":
            cancel_event.set()
        outcome = _finish(running)
        read_only = effect == "READ_ONLY"
        expected = (OP_CANCELLED if read_only else OP_CANCEL_REQUESTED_EFFECT_UNKNOWN) if termination == "cancel" else (
            OP_TIMED_OUT_KNOWN_NO_EFFECT if read_only else OP_EFFECT_UNKNOWN)
        assert outcome.state == expected and outcome.value is None
        assert outcome.effect_known is read_only and outcome.retry_safe is read_only
        assert outcome.late_result_possible and supervisor.active_count() == 1
        release.set()
        assert worker_done.wait(2)
        assert supervisor.active_count() == 0
        assert supervisor.diagnostics()["late_result_discarded_count"] == 1, (handle.completed_at_monotonic, handle.terminalized_at_monotonic, handle.late_recorded, handle.terminal_state)
        assert supervisor.diagnostics()["completed_count"] == 0
    finally:
        release.set()
        _finish(running)
        assert worker_done.wait(2)


@pytest.mark.parametrize("effect", ("READ_ONLY", "BOUNDED_WORKSPACE_TASK"))
def test_operation_cancel_before_issue_is_known_no_effect(effect):
    cancelled = threading.Event()
    cancelled.set()
    supervisor = BrainOperationSupervisor(name="ic2")
    result = supervisor.invoke(operation_id="op.ic2.unissued", owner=lambda p: pytest.fail("issued"),
                               plan=object(), timeout_ms=1000, effect_class=effect, cancel_event=cancelled)
    assert result.state == OP_CANCELLED
    assert result.effect_known and result.retry_safe and not result.late_result_possible
    assert supervisor.active_count() == 0


@pytest.mark.parametrize("effect", ("READ_ONLY", "BOUNDED_WORKSPACE_TASK"))
def test_ec2_session_cancel_does_not_publish_late_tool_or_resolve_cancelled_work(effect, monkeypatch):
    now = int(time.time() * 1000)
    binding = BrainToolCapabilityBinding(
        binding_id="tool.binding.ic2", capability_ref="tool.capability.ic2",
        capability_family="CONTROLLED_TASK", effect_class=effect, owner_id="product.ic2.tool-owner",
        target_ref="workspace.ic2", operation_ref="workspace.ic2.operation", profile_ref="workspace.ic2.profile",
        result_schema="ic2_tool_result_v0_1", deadline_ms=5000,
    )
    entered, release, worker_done = (threading.Event() for _ in range(3))
    def owner(plan):
        entered.set()
        assert release.wait(10)
        return LocalToolCapabilityResult(True, "OK", binding.owner_id, binding.target_ref,
                                         binding.result_schema, {"state": "late"}, int(time.time() * 1000))
    kernel = BrainTaskKernel()
    bus = BrainToolWorkspaceCapabilityBus(kernel, (binding,), {binding.owner_id: owner})
    session, projection, work = operations._route_tool_work(bus, kernel, binding=binding, now=now)
    plan = bus.create_plan(session_id=session.session_id, work_ref=work.work_ref, current_projection=projection, now_ms=now)
    worker = bus._operation_supervisor._worker
    def observed_worker(*args):
        try:
            return worker(*args)
        finally:
            worker_done.set()
    monkeypatch.setattr(bus._operation_supervisor, "_worker", observed_worker)
    running = _start(lambda: bus.perform_plan(plan.plan_id))
    try:
        assert entered.wait(2)
        assert bus.cancel_session("foreign.session") == 0
        kernel.cancel(session.session_id, now_ms=now + 1)
        result = _finish(running)
        assert not result.ok and result.effect_known == (effect == "READ_ONLY")
        assert result.retry_safe == (effect == "READ_ONLY")
        assert result.operation_state == (OP_CANCELLED if effect == "READ_ONLY" else OP_CANCEL_REQUESTED_EFFECT_UNKNOWN)
        assert not bus.recent_result_source_facts(session.session_id)
        assert session.outstanding_work[work.work_ref].status == "CANCELLED"
        release.set()
        assert worker_done.wait(2)
        assert not bus.recent_result_source_facts(session.session_id)
        assert bus.diagnostics()["owner_invocation_count"] == 1
    finally:
        release.set()
        _finish(running)


@pytest.mark.parametrize("family", ic1.FAMILIES)
@pytest.mark.parametrize("fail_up", (False, True))
def test_session_cancellation_crosses_exact_ic1_run_and_preserves_cleanup(tmp_path, monkeypatch, family, fail_up):
    host, application, handoff, activity, transport, consume = ic1._assemble(
        tmp_path, family, blocked=True, fail_up=fail_up,
    )
    lineage = inspect.getclosurevars(consume).nonlocals
    kernel, session = lineage["kernel"], lineage["session"]
    cancelled = threading.Event()
    command = host.command
    commands = []
    def observed_command(run_id, command_name, **kwargs):
        receipt = command(run_id, command_name, **kwargs)
        if command_name == "cancel":
            commands.append((run_id, receipt))
            cancelled.set()
        return receipt
    monkeypatch.setattr(host, "command", observed_command)
    running = ic1._start(consume)
    try:
        assert transport.entered.wait(5)
        run_id = host.health().active_run_id
        control = application._active[run_id].control
        assert control.cancellation_event is session.cancellation_event
        kernel.cancel(session.session_id, now_ms=int(time.time() * 1000))
        assert cancelled.wait(3)
        assert commands[0][0] == run_id and commands[0][1].accepted
        assert not running[1].is_set()  # exact Cancel accepted; physical cleanup still blocked
        transport.proceed.set()
        body = ic1._body(ic1._finish(*running))
        be5 = body.turn.dispatch.be5_result
        receipt = be5.terminal_cleanup_receipt
        assert control.run_id == be5.run_id == receipt["run_id"] == run_id
        assert control.snapshot()["state"] == "cancelled"
        assert not be5.execution_completed and body.status != "EXECUTED_CLEAN"
        assert receipt["terminal_input_release_confirmed"] is (not fail_up)
        assert receipt["cleanup_complete"] is (not fail_up)
        if fail_up:
            assert body.terminal_body_check.status != "BODY_CLEAN"
            assert host.health().state == "QUARANTINED" and transport.held_keys
        else:
            assert body.terminal_body_check.status == "BODY_CLEAN" and not transport.held_keys
        assert not application.active_run_ids()
        assert session.status == "CANCELLED"
        assert session.active_request is None
    finally:
        transport.proceed.set()
        ic1._finish(*running)
        host.shutdown()
        activity.close()


def test_cancelled_application_request_cannot_reserve_and_paused_control_observes_signal(tmp_path, monkeypatch):
    cancelled = threading.Event()
    cancelled.set()
    application = CanonicalApplicationRunService()
    with pytest.raises(CanonicalApplicationAdmissionError, match="APPLICATION_REQUEST_CANCELLED_BEFORE_ADMISSION"):
        application.reserve(CanonicalApplicationRunRequest(project_path=ic1.ROOT / ic1.V4254_MINIMAL_PROJECT,
                                                           cancellation_event=cancelled))
    assert not application.active_run_ids()
    cancelled.clear()
    control = RunControl(run_id="ic2.paused", cancellation_event=cancelled)
    control.start()
    control.request_pause()
    waiting = threading.Event()
    wait = control._cond.wait
    def observed_wait(*args, **kwargs):
        waiting.set()
        return wait(*args, **kwargs)
    monkeypatch.setattr(control._cond, "wait", observed_wait)
    running = _start(control.checkpoint)
    assert waiting.wait(2)
    cancelled.set()
    assert _finish(running) == "cancelled"
    assert control.run_id == "ic2.paused"


def test_resident_shutdown_does_not_claim_quiescence_while_observation_owner_alive(tmp_path, monkeypatch):
    entered, release, worker_done = (threading.Event() for _ in range(3))
    visual = resident._VisualContextService()
    materialize = visual.materialize_cognition_evidence
    def blocked_materialize():
        entered.set()
        assert release.wait(10)
        return materialize()
    monkeypatch.setattr(visual, "materialize_cognition_evidence", blocked_materialize)
    service = ResidentBrainLifecycleService(
        config=resident._enabled_config(resident._registry(tmp_path)), project_root=ROOT,
        context_service=resident._ContextService(), visual_context_service=visual,
    )
    owner = service._observation
    worker = owner._operation_supervisor._worker
    def observed_worker(*args):
        try:
            return worker(*args)
        finally:
            worker_done.set()
    monkeypatch.setattr(owner._operation_supervisor, "_worker", observed_worker)
    try:
        service.start()
        assert entered.wait(8)
        sid = service.session_id
        assert service.close(timeout_s=3) is False
        assert service._kernel.session(sid).status == "CANCELLED"
        assert owner.diagnostics()["operation_lifecycle"]["active_operation_count"] == 1
        assert service.health()["observation_count"] == 0
        assert not owner.recent_observation_source_facts(sid)
        # A fresh lifecycle cannot retire an old session with a live owner.
        assert service._start_new_session(goal_ref="goal.ic2.new", goal_summary="Fresh goal") == ""
        release.set()
        assert worker_done.wait(3)
        assert service.close(timeout_s=3) is True
        assert owner.diagnostics()["operation_lifecycle"]["late_result_discarded_count"] == 1
    finally:
        release.set()
        assert worker_done.wait(3)
        assert service.close(timeout_s=3)


def _inbox(tmp_path, **kwargs):
    host = ResidentApplicationHost(application_service=CanonicalApplicationRunService(), journal_path=tmp_path / "journal.json")
    return host, ResidentRequestInbox(host, project_root=ROOT, **kwargs)


def test_inbox_cancel_during_authoring_fences_exact_handoff_and_keeps_other_identity(tmp_path, monkeypatch):
    host, inbox = _inbox(tmp_path)
    entered, release = threading.Event(), threading.Event()
    author = inbox._goal_authorer
    def blocked_author(*args, **kwargs):
        entered.set()
        assert release.wait(10)
        return author(*args, **kwargs)
    monkeypatch.setattr(inbox, "_goal_authorer", blocked_author)
    submissions = []
    submit = host.submit
    def observed_submit(request):
        submissions.append(request)
        return submit(request)
    monkeypatch.setattr(host, "submit", observed_submit)
    request = ResidentNaturalLanguageGoalRequest(
        seed_blueprint_path=goals._saved_seed(tmp_path), target_blueprint_path=tmp_path / "authored.json",
        raw_goal_text=goals.PHRASE, locale="zh-CN", learned_behavior_paths=(), request_id="request.ic2.authoring",
        run=ResidentRunOptions(execution_mode="dry_run", skip_wait=True),
    )
    running = _start(lambda: inbox.submit(request))
    try:
        assert entered.wait(5)
        assert inbox.cancel_request("foreign.request")["accepted"] is False
        receipt = inbox.cancel_request(request.request_id)
        assert receipt["accepted"] and not receipt["terminal_confirmed"] and not receipt["cleanup_confirmed"]
        release.set()
        result = _finish(running)
        assert result.reason == REQUEST_CANCELLED and not result.accepted
        assert not submissions and not host.health().active_run_id
        assert inbox.submit(request).reason == "REQUEST_DUPLICATE_ID"
        # Cancellation is exact; another request still uses normal admission.
        other = inbox.submit(ResidentRunSavedBlueprintRequest(project_path=goals.PROJECT, request_id="request.ic2.other"))
        assert other.accepted and other.request_id != request.request_id
    finally:
        release.set()
        _finish(running)
        host.shutdown()


def _pending_continuation(inbox, tmp_path, *, kind):
    original = ResidentNaturalLanguageGoalRequest(
        seed_blueprint_path=goals.PROJECT, target_blueprint_path=tmp_path / "continuation.json",
        raw_goal_text="Inspect the bounded workspace goal.", locale="en-US", request_id="request.ic2.parent",
    )
    if kind == "clarification":
        handoff = build_resident_clarification_handoff(parent_request_id=original.request_id,
                                                      advisor=clarification._advisor(), created_at_ms=100)
        record = inbox._submission(request_id=original.request_id, kind=original.kind, accepted=False,
                                   reason=REQUEST_CLARIFICATION_REQUIRED, clarification_handoff=handoff)
        inbox._clarification_continuations[handoff.clarification_id] = original
    else:
        handoff = build_resolution_escalation_handoff(chain_id="chain.ic2", root_request_id=original.request_id,
                                                     parent_request_id=original.request_id, chain_depth=2,
                                                     max_chain_depth=2, created_at_ms=100)
        record = inbox._submission(request_id=original.request_id, kind=original.kind, accepted=False,
                                   reason=REQUEST_RESOLUTION_ESCALATION_REQUIRED, resolution_escalation_handoff=handoff)
        inbox._resolution_continuations[handoff.escalation_id] = original
    inbox._record(record)
    return original, handoff


@pytest.mark.parametrize("kind", ("clarification", "resolution"))
def test_cancelled_continuation_discards_claimed_late_reply_or_provider(tmp_path, monkeypatch, kind):
    import automation_studio.resident_request_inbox as source
    provider_host = SimpleNamespace(diagnostics=lambda: {}, resolve=lambda *a: (lambda r: {}))
    host, inbox = _inbox(tmp_path, provider_host=provider_host, higher_model_resolution_policy=
                         ResidentHigherModelResolutionPolicy(enabled=True, provider_id="provider.ic2", model_id="model.ic2"))
    original, handoff = _pending_continuation(inbox, tmp_path, kind=kind)
    entered, release = threading.Event(), threading.Event()
    if kind == "clarification":
        build = source.build_clarification_reply_goal_text
        def blocked_reply(**kwargs):
            entered.set()
            assert release.wait(10)
            return build(**kwargs)
        monkeypatch.setattr(source, "build_clarification_reply_goal_text", blocked_reply)
        call = lambda: inbox.reply_to_clarification(clarification_id=handoff.clarification_id,
                                                  reply_text="Use the bounded read-only capability.")
    else:
        def blocked_consult(**kwargs):
            entered.set()
            assert release.wait(10)
            return SimpleNamespace(ok=True)  # cancellation must discard before examining late answer
        monkeypatch.setattr(source, "consult_higher_model_resolution", blocked_consult)
        call = lambda: inbox.resolve_resolution_escalation(handoff.escalation_id)
    running = _start(call)
    try:
        assert entered.wait(3)
        assert inbox.cancel_request(original.request_id)["accepted"]
        release.set()
        result = _finish(running)
        assert (result.code if kind == "clarification" else result["code"]) == REQUEST_CANCELLED
        assert len(inbox.recent()) == 1
        assert inbox.snapshot(original.request_id).reason == REQUEST_CANCELLED
        assert not inbox._clarification_continuations and not inbox._resolution_continuations
        assert not host.health().active_run_id
        stale = call()
        assert (stale.code if kind == "clarification" else stale["code"]) != REQUEST_CANCELLED
    finally:
        release.set()
        _finish(running)
        host.shutdown()


def test_inbox_cancel_cannot_rewrite_already_terminal_request(tmp_path):
    host, inbox = _inbox(tmp_path)
    terminal = inbox._record(inbox._submission(request_id="request.ic2.failed", kind="GOAL", accepted=False,
                                               reason=REQUEST_AUTHORING_FAILED))
    try:
        assert inbox.cancel_request(terminal.request_id) == {
            "accepted": False, "request_id": terminal.request_id, "terminal_confirmed": True,
        }
        assert inbox.snapshot(terminal.request_id) is terminal
    finally:
        host.shutdown()


@pytest.mark.parametrize("operation", ("shutdown", "timeout"))
def test_resident_blocked_real_provider_has_exact_terminal_lineage(tmp_path, monkeypatch, operation):
    import automation_studio.brain_provider_host as source
    service = ResidentBrainLifecycleService(
        config=resident._enabled_config(resident._registry(tmp_path, sleep_ms=30000),
                                        timeout_ms=600 if operation == "timeout" else 5000),
        project_root=ROOT, context_service=resident._ContextService(),
        visual_context_service=resident._VisualContextService(),
    )
    entered = threading.Event()
    popen = source.subprocess.Popen
    children = []
    def observed_popen(*args, **kwargs):
        child = popen(*args, **kwargs)
        children.append(child)
        communicate = child.communicate
        def observed_communicate(*args, **kwargs):
            entered.set()
            return communicate(*args, **kwargs)
        child.communicate = observed_communicate
        return child
    monkeypatch.setattr(source.subprocess, "Popen", observed_popen)
    try:
        service.start()
        assert entered.wait(5)
        sid = service.session_id
        session = service._kernel.session(sid)
        request = session.active_request
        assert request.session_id == sid
        if operation == "shutdown":
            assert service.close(timeout_s=5)
            assert session.status == "CANCELLED"
        else:
            assert service.wait(timeout_s=5)
            assert session.status == "PAUSED"
            assert session.interrupted_turn_id == request.turn_id
            assert service._last_provider_status == "TIMED_OUT"
        assert session.active_request is None and session.turns_committed == 0
        assert session.turns_started == 1 and not session.pending_work()
        assert children[0].poll() is not None
        assert service._provider_host.active_worker_count(session_id=sid) == 0
    finally:
        service.close(timeout_s=5)


@pytest.mark.parametrize("continuation", ("reply", "memory_review"))
def test_cancelled_paused_resident_cannot_reenter_or_write_review(tmp_path, monkeypatch, continuation):
    service = ResidentBrainLifecycleService(config=ResidentBrainLifecycleConfig(enabled=False), project_root=ROOT,
                                          context_service=resident._ContextService(), visual_context_service=resident._VisualContextService(),
                                          now_ms=lambda: 2000)
    session, work = oc2._admitted_work(service._kernel, intent_kind="ASK_USER", suffix="ic2-paused",
                                      arguments={"question": "Continue this bounded request?"})
    service._interaction = ResidentBrainInteractionService(service._kernel, now_ms=lambda: 2000)
    presented = service._interaction.consume_user_query(session_id=session.session_id, work_ref=work.work_ref)
    service._kernel.pause(session.session_id, now_ms=2000)
    service._session_id, service._state = session.session_id, "PAUSED"
    assert service.cancel_session(session.session_id)
    # No continuation method may consume a reply or write memory before rejecting terminal state.
    monkeypatch.setattr(service._interaction, "submit_user_reply", lambda **k: pytest.fail("stale reply consumed"))
    monkeypatch.setattr(service._interaction, "review_memory_candidate", lambda **k: pytest.fail("stale review written"))
    args = {"session_id": session.session_id, "work_ref": work.work_ref, "event_id": presented["event"]["event_id"]}
    with pytest.raises(ResidentBrainLifecycleError):
        if continuation == "reply":
            service.submit_user_reply(**args, reply_text="Continue")
        else:
            service.submit_memory_review(**args, decision="ACCEPT", target_kind="USER_MEMORY")
    assert session.status == "CANCELLED" and session.turns_started == 1
    assert service._thread is None


def test_superseded_clarification_rejects_already_claimed_reply(tmp_path, monkeypatch):
    import automation_studio.resident_request_inbox as source
    host, inbox = _inbox(tmp_path)
    original, handoff = _pending_continuation(inbox, tmp_path, kind="clarification")
    entered, release = threading.Event(), threading.Event()
    build = source.build_clarification_reply_goal_text
    def blocked(**kwargs):
        entered.set()
        assert release.wait(10)
        return build(**kwargs)
    monkeypatch.setattr(source, "build_clarification_reply_goal_text", blocked)
    running = _start(lambda: inbox.reply_to_clarification(clarification_id=handoff.clarification_id, reply_text="Continue"))
    try:
        assert entered.wait(3)
        inbox._supersede_pending_clarifications_in_chain(replace(handoff, clarification_id="clarification.ic2.new"))
        release.set()
        assert not _finish(running).ok
        assert inbox.snapshot(original.request_id).clarification_handoff["status"] == "SUPERSEDED"
        assert len(inbox.recent()) == 1 and not inbox._clarification_continuations
    finally:
        release.set()
        _finish(running)
        host.shutdown()


def test_operation_completion_wins_and_later_cancel_does_not_change_result():
    supervisor = BrainOperationSupervisor(name="ic2")
    event = threading.Event()
    result = supervisor.invoke(operation_id="op.ic2.completed", owner=lambda p: "completed", plan=object(),
                               effect_class="BOUNDED_WORKSPACE_TASK", timeout_ms=5000, cancel_event=event)
    assert result.state == OP_COMPLETED and result.value == "completed"
    event.set()
    assert not supervisor.cancel("op.ic2.completed")
    assert result.state == OP_COMPLETED and supervisor.diagnostics()["completed_count"] == 1


@pytest.mark.parametrize("source", (
    "from automation_studio.runtime_plan.runner import Runner as Body\nCreate = Body\nCreate()\n",
    "from automation_studio.canonical_application_run_service import get_canonical_application_run_service as owner\n",
    "import automation_studio.canonical_application_run_service as app\ngetattr(app, 'get_canonical_application_run_service')()\n",
    "class RequestCancellationManager:\n    pass\n",
    "from automation_studio.brain_operation_lifecycle import BrainOperationSupervisor as Other\nOther(name='second')\n",
))
def test_architecture_guard_rejects_parallel_cancellation_or_execution_authority(tmp_path, source):
    from automation_studio.architecture_guard import guard_source_tree
    package = tmp_path / "automation_studio"
    package.mkdir()
    (package / "resident_request_inbox.py").write_text(source, encoding="utf-8")
    report = guard_source_tree(tmp_path)
    assert any(item.code == "IC2_SECOND_LIFECYCLE_AUTHORITY" for item in report.errors)


def test_terminal_session_shutdown_still_signals_exact_unresolved_operation(tmp_path, monkeypatch):
    service = ResidentBrainLifecycleService(
        config=resident._enabled_config(resident._registry(tmp_path)), project_root=ROOT,
        context_service=resident._ContextService(), visual_context_service=resident._VisualContextService(),
    )
    session = service._kernel.create_session(goal_ref="goal.ic2.cleanup", goal_summary="Terminal cleanup")
    service._session_id = session.session_id
    service._kernel.cancel(session.session_id)
    supervisor = service._observation._operation_supervisor
    entered, release, finished = (threading.Event() for _ in range(3))
    worker = supervisor._worker
    def observed_worker(*args):
        try:
            return worker(*args)
        finally:
            finished.set()
    monkeypatch.setattr(supervisor, "_worker", observed_worker)
    def owner(plan):
        entered.set()
        assert release.wait(10)
        return None
    # Retain an actual operation handle for the existing exact session plan.
    plan_id = "observation.ic2.unresolved"
    service._observation._plans[plan_id] = SimpleNamespace(session_id=session.session_id, plan_id=plan_id)
    running = _start(lambda: supervisor.invoke(operation_id=plan_id, owner=owner, plan=object(),
                                               effect_class="READ_ONLY", timeout_ms=150))
    try:
        assert entered.wait(2)
        handle = supervisor._active[plan_id]
        assert _finish(running).state == OP_TIMED_OUT_KNOWN_NO_EFFECT
        assert not handle.context.cancel_requested
        assert service.close(timeout_s=0) is False
        assert handle.context.cancel_requested
        assert session.status == "CANCELLED"
        release.set()
        assert finished.wait(2)
        assert service.close(timeout_s=2)
    finally:
        release.set()
        _finish(running)
        assert finished.wait(2)
        service.close(timeout_s=2)


def test_superseded_handoff_cannot_be_rewritten_by_late_terminal_update(tmp_path):
    from automation_studio.resident_clarification import mark_resident_clarification_answered
    host, inbox = _inbox(tmp_path)
    original, handoff = _pending_continuation(inbox, tmp_path, kind="clarification")
    try:
        inbox._supersede_pending_clarifications_in_chain(replace(handoff, clarification_id="clarification.ic2.new"))
        late = mark_resident_clarification_answered(handoff, reply_request_id="request.ic2.child", reply_sha256="a" * 64,
                                                  replied_at_ms=200)
        inbox._update_clarification_handoff(late)
        assert inbox.snapshot(original.request_id).clarification_handoff["status"] == "SUPERSEDED"
    finally:
        host.shutdown()


def test_exact_abandon_guard_preserves_foreign_active_request():
    kernel = BrainTaskKernel()
    projection, _ = be2._projection_and_request()
    session = kernel.create_session(goal_ref=projection.goal_ref, goal_summary=projection.goal_summary)
    request = kernel.begin_turn(session.session_id, projection)
    with pytest.raises(BrainTaskSessionError, match="BE4_REQUEST_ID_NOT_ACTIVE"):
        kernel.abandon_active_turn(session.session_id, request_id="foreign.request", reason_ref="foreign_failure")
    assert session.active_request is request and session.status == "RUNNING"
    kernel.abandon_active_turn(session.session_id, request_id=request.request_id, reason_ref="exact_failure")
    assert session.active_request is None and session.interrupted_turn_id == request.turn_id


def test_architecture_guard_rejects_second_resident_provider_factory(tmp_path):
    from automation_studio.architecture_guard import guard_source_tree
    package = tmp_path / "automation_studio"
    package.mkdir()
    (package / "resident_brain_lifecycle.py").write_text(
        "from automation_studio.brain_provider_host import BrainProviderHost as Host\n"
        "first = Host.from_registry_file('registry')\nsecond = Host()\n", encoding="utf-8",
    )
    assert any(item.code == "IC2_SECOND_LIFECYCLE_AUTHORITY" for item in guard_source_tree(tmp_path).errors)
