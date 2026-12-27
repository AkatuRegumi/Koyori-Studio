from __future__ import annotations

from dataclasses import replace
import json
import inspect
from pathlib import Path
import subprocess
import sys
import threading
import time

import pytest

from automation_studio.blueprint_runtime_product import RuntimeServiceBundle
from automation_studio.canonical_application_run_service import (
    APPLICATION_RUN_BUSY, APPLICATION_SAFETY_QUARANTINED,
    CanonicalApplicationAdmissionError, CanonicalApplicationRunRequest,
    CanonicalApplicationRunService,
)
from automation_studio.canonical_product_run_service_v4254 import V4254_MINIMAL_PROJECT
from automation_studio.resident_application_host import (
    HOST_BUSY, HOST_QUARANTINED, ResidentApplicationHost,
)
from automation_studio.resident_local_control import (
    ResidentLocalControlServer, request_active_resident_run_command,
)
from automation_studio.resident_request_inbox import ResidentRequestInbox
from automation_studio.services.input_service import InputBackend, InputResult, InputService
from tests import test_v4_480_0_p2s7_resident_trusted_live_learned_skill as atomic
from tests import test_v4_481_0_p2s8_supervised_broad_desktop_learned_skill as supervised


ROOT = Path(__file__).resolve().parents[1]
FAMILIES = ("atomic_key_press", "supervised_key_hold")
REGRESSION_META = {
    "tiers": ("focused", "integration_closure"), "area": "application_run_ownership",
    "serial": True, "parallel_safe": False, "writes": ("tmp_path",),
    "source_chain": True, "materializes_shared_artifact": False,
}


class _RecordingBackend(InputBackend):
    """Only the final OS primitive is recorded; InputService owns dispatch admission."""

    def __init__(self, backend_id, transport):
        self.name = backend_id
        self._transport = transport

    def execute(self, request):
        return self._transport.execute(request)


class RecordingTransport:
    """OS boundary double: all application/compiler/Runner/input logic is real."""

    def __init__(self, *, blocked=False, fail_up=False):
        self.blocked = blocked
        self.fail_up = fail_up
        self.entered = threading.Event()
        self.proceed = threading.Event()
        self.requests = []
        self.held_keys = set()
        self.catalog = InputService()
        # Retain canonical per-run dispatch admission and exact-issue checks.
        # The prior direct execute-only replacement lacked with_dispatch_validator.
        for backend_id in ("bound_foreground_pyautogui", "foreground_pyautogui"):
            self.catalog.register_backend(_RecordingBackend(backend_id, self))

    def backend_spec(self, backend_id):
        return self.catalog.backend_spec(backend_id)

    def available_backends(self):
        return self.catalog.available_backends()

    def preflight_backend_transport_settings(self, backend_id, settings):
        return self.catalog.preflight_backend_transport_settings(backend_id, settings)

    def execute(self, request):
        self.requests.append(request)
        if request.action == "key_down":
            self.held_keys.add(request.key)
        if request.action != "key_up":
            self.entered.set()
            if self.blocked and not self.proceed.wait(20):
                raise TimeoutError("test transport was not released")
        metadata = {}
        ok = True
        if request.action == "key_press":
            self.held_keys.add(request.key)
            ok = not self.fail_up
            if ok:
                self.held_keys.discard(request.key)
            metadata["key_press_release"] = {"down_accepted": True, "up_confirmed": ok}
        elif request.action == "key_down":
            self.held_keys.add(request.key)
        elif request.action == "key_up":
            ok = not self.fail_up
            if ok:
                self.held_keys.discard(request.key)
        return InputResult(
            ok=ok, action=request.action, backend=request.backend,
            target_mode=request.target_mode, coordinate_space=request.coordinate_space,
            key=request.key, hwnd=request.hwnd, window_title=request.window_title,
            dry_run=False, requires_foreground=True, foreground_activated=True,
            safety_confirmed=True, real_input_enabled=True, output_backend_v1=True,
            error="TEST_UP_UNCONFIRMED" if not ok else "", metadata=metadata,
        )


def _assemble(tmp_path, family, *, blocked=False, fail_up=False, environment_context=None, followup_input=False):
    tmp_path.mkdir(parents=True, exist_ok=True)
    if family == "atomic_key_press":
        _, provider, validator = atomic._window_authority()
        fixture = atomic
    else:
        provider = validator = None
        fixture = supervised
    service = CanonicalApplicationRunService(
        window_target_lease_provider=provider, window_target_lease_validator=validator,
    )
    host = ResidentApplicationHost(
        application_service=service, journal_path=tmp_path / "journal.json",
        unresolved_work_path=tmp_path / "unresolved.json",
        environment_context=environment_context,
    )
    # An independent stateful input family, including terminal UP dispatch.
    with pytest.MonkeyPatch.context() as patch:
        if family == "supervised_key_hold":
            build = supervised._supervised_skill_project
            def hold_project():
                project = build()
                for node in project.nodes:
                    if node.spec == "input.key_press":
                        node.spec = "input.key_down"
                        node.params = {"key": "f8"}
                if followup_input:
                    first = next(n for n in project.nodes if n.spec == "input.key_down")
                    second = replace(first, id="after_hold", params={"key": "f9"})
                    project.nodes.append(second)
                    project.edges.extend([
                        replace(edge, id=edge.id + ".after_hold", dst_node=second.id)
                        for edge in tuple(project.edges) if edge.dst_node == first.id
                    ])
                    project.edges.append(supervised.BlueprintV2Edge(
                        id="continue_after_hold", kind="exec", src_node=first.id,
                        src_port="success", dst_node=second.id, dst_port="exec_in",
                    ))
                    project.blueprint_interface.bindings = [
                        replace(binding, internal_node_id=second.id) if binding.interface_port_id == "completed" else binding
                        for binding in project.blueprint_interface.bindings
                    ]
                for resource in project.resources:
                    if resource.resource_type == "supervised_desktop_io_policy":
                        resource.value["allowed_actions"] = ["key_down", "key_up"]
                        resource.value["max_actions"] = 2
                return project
            patch.setattr(supervised, "_supervised_skill_project", hold_project)
        clock, activity, live, scene, handoff, kernel, session = fixture._fixture(
            tmp_path, live_permission=True, application_run_owner=host,
        )
    transport = RecordingTransport(blocked=blocked, fail_up=fail_up)
    services = RuntimeServiceBundle(
        input_service=transport.catalog, input_window_service=fixture._FakeWindowService(),
        capture_window_service=fixture._FakeWindowService(), input_now_ms=clock,
        input_sleep_fn=lambda _seconds: None,
    )
    turns = 0
    def consume():
        nonlocal turns
        turns += 1
        clock.advance(1)
        work = fixture._add_work(session, clock)
        work = replace(work, work_ref=f"{work.work_ref}.{turns}", source_turn_id=f"{work.source_turn_id}.{turns}", candidate_ref=f"{work.candidate_ref}.{turns}")
        session.outstanding_work[work.work_ref] = work
        return handoff.consume(
            kernel, session_id=session.session_id, work_ref=work.work_ref,
            services=services, now_ms=clock(), max_candidates=8,
            max_steps=20, run_timeout_ms=5000,
        )
    return host, service, handoff, activity, transport, consume


def _start(consume):
    completed = threading.Event()
    result = {}
    def work():
        try:
            result["outcome"] = consume()
        except Exception as exc:
            result["error"] = exc
        finally:
            completed.set()
    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    return thread, completed, result


def _finish(thread, completed, result):
    assert completed.wait(10), "application terminal sequence did not finish"
    thread.join(1)
    assert not thread.is_alive()
    assert "error" not in result, result.get("error")
    return result["outcome"]


def _body(outcome):
    return outcome.p2s4_outcome.player2_outcome


@pytest.mark.parametrize("family", FAMILIES)
def test_two_input_families_share_owner_and_return_exact_cleanup(tmp_path, family):
    host, service, handoff, activity, transport, consume = _assemble(tmp_path, family)
    try:
        outcome = consume()
        body = _body(outcome)
        result = body.turn.dispatch.be5_result
        assert body.status == "EXECUTED_CLEAN", (result.error, body.safe_dict())
        assert body.terminal_body_check.status == "BODY_CLEAN"
        assert result.terminal_cleanup_receipt["run_id"] == result.run_id
        assert result.terminal_cleanup_receipt["terminal_input_release_confirmed"] is True
        assert handoff.physical_hid_input_ownership is service.physical_hid_input_ownership
        assert host.health().last_terminal_run_id == result.run_id
        terminal = host.journal_snapshot()["history"][-1]
        assert terminal["run_id"] == result.run_id
        assert terminal["cleanup_complete"] and terminal["terminal_input_release_confirmed"]
        assert service.snapshot(result.run_id).terminal
        assert service.active_run_ids() == ()
        assert not transport.held_keys
        assert [r.action for r in transport.requests] == (
            ["key_press"] if family == "atomic_key_press" else ["key_down", "key_up"]
        )
    finally:
        host.shutdown()
        activity.close()


@pytest.mark.parametrize("family", FAMILIES)
@pytest.mark.parametrize("command", ("stop", "cancel"))
def test_frontend_controls_exact_p2_run_and_both_admission_directions_match(tmp_path, family, command):
    host, service, handoff, activity, transport, consume = _assemble(tmp_path, family, blocked=True)
    inbox = ResidentRequestInbox(host, project_root=ROOT)
    server = ResidentLocalControlServer(
        host, inbox, state_dir=tmp_path, request_process_stop=lambda _reason: None,
        started_at_ms=int(time.time() * 1000),
    )
    server.start()
    thread, completed, result = _start(consume)
    try:
        assert transport.entered.wait(5)
        run_id = host.health().active_run_id
        assert run_id and service.active_run_ids() == (run_id,)
        assert host.journal_snapshot()["active_run"]["run_id"] == run_id
        physical_owner = service.physical_hid_input_ownership.current_owner
        assert physical_owner and not handoff.input_coexistence.player2_has_lease
        assert not handoff.input_coexistence.release_player2_control().ok
        assert service.physical_hid_input_ownership.current_owner == physical_owner
        ordinary = CanonicalApplicationRunRequest(project_path=ROOT / V4254_MINIMAL_PROJECT, max_steps=32)
        rejected = host.submit(ordinary)
        assert not rejected.accepted and rejected.reason == HOST_BUSY
        with pytest.raises(CanonicalApplicationAdmissionError, match=APPLICATION_RUN_BUSY):
            service.reserve(ordinary)
        response = request_active_resident_run_command(tmp_path, command=command, timeout_s=2)
        assert response["ok"] and response["active_run_id"] == run_id
        assert response["result"]["run_id"] == run_id
        transport.proceed.set()
        outcome = _finish(thread, completed, result)
        body = _body(outcome)
        assert body.turn.dispatch.be5_result.run_id == run_id
        assert body.turn.dispatch.be5_result.execution_completed is False
        assert body.status != "EXECUTED_CLEAN"
        assert host.snapshot(run_id).terminal
        assert service.active_run_ids() == ()
        # An ordinary active run excludes the complete P2 route in reverse too.
        from automation_studio.canonical_application_run_service import APPLICATION_MODE_LIVE_AUTO
        transport.entered.clear()
        transport.proceed.clear()
        normal = host.submit(
            CanonicalApplicationRunRequest(
                project_path=host.journal_snapshot()["history"][-1]["source_blueprint_path"],
                execution_mode=APPLICATION_MODE_LIVE_AUTO,
                operator_confirmed_real_input=True,
                emergency_stop_armed=True, human_takeover_priority=True,
                source_surface="ordinary_application", max_steps=20,
            ),
            services=RuntimeServiceBundle(
                input_service=transport.catalog, input_window_service=atomic._FakeWindowService(),
                capture_window_service=atomic._FakeWindowService(),
            ),
        )
        assert normal.accepted and transport.entered.wait(5)
        assert normal.run_id != run_id
        assert service.active_run_ids() == (normal.run_id,)
        try:
            denied = consume()
            assert not denied.executed
            assert _body(denied).ownership_admission.ok is False
            assert service.active_run_ids() == (normal.run_id,)
            with pytest.raises(CanonicalApplicationAdmissionError, match=APPLICATION_RUN_BUSY):
                service.reserve(ordinary)
        finally:
            host.command(normal.run_id, "cancel")
            transport.proceed.set()
            deadline = time.monotonic() + 5
            while host.health().active_run_id and time.monotonic() < deadline:
                time.sleep(0.01)
        assert not host.health().active_run_id
        assert host.journal_snapshot()["history"][-1]["run_id"] == normal.run_id
    finally:
        transport.proceed.set()
        host.shutdown()
        thread.join(5)
        server.close()
        activity.close()


@pytest.mark.parametrize("family", FAMILIES)
def test_release_failure_blocks_clean_handback_and_survives_restart(tmp_path, family):
    from automation_studio.resident_environment_context import (
        OBSERVATION_MODE_ACTIVE_TASK, OBSERVATION_MODE_LOW_FREQUENCY, ResidentEnvironmentContext,
    )
    from tools.v482_p2s9_resident_observation_yield_single_capture import _ObservationFactory, _wait_until
    context = ResidentEnvironmentContext(
        session_factory=_ObservationFactory(), minimum_low_frequency_interval_ms=10,
    )
    context.configure(
        mode=OBSERVATION_MODE_LOW_FREQUENCY,
        source_blueprint_path=ROOT / V4254_MINIMAL_PROJECT, low_frequency_interval_ms=10,
    )
    _wait_until(lambda: context.snapshot().observation_thread_alive)
    host, service, handoff, activity, transport, consume = _assemble(
        tmp_path, family, fail_up=True, environment_context=context,
    )
    try:
        body = _body(consume())
        result = body.turn.dispatch.be5_result
        cleanup = result.terminal_cleanup_receipt
        assert transport.held_keys  # DOWN accepted; physical UP remained unconfirmed.
        assert cleanup["terminal_input_release_confirmed"] is False
        assert cleanup["cleanup_complete"] is False
        assert body.status == "TERMINAL_BODY_DIRTY"
        assert body.terminal_body_check.status != "BODY_CLEAN"
        assert body.terminal_body_check.input_clean is False
        if family == "atomic_key_press":
            assert service.physical_hid_input_ownership.clean  # Logical cleanup is insufficient.
        assert service.application_safety_snapshot()["quarantined"]
        assert host.health().state == "QUARANTINED"
        assert context.snapshot().effective_mode == OBSERVATION_MODE_ACTIVE_TASK
        assert not context.snapshot().observation_thread_alive
        assert not context.snapshot().active_observation_session_id
        assert not handoff.input_coexistence.observe_player1_idle().ok
        assert not handoff.input_coexistence.admit_player2_turn().ok
        ordinary = CanonicalApplicationRunRequest(project_path=ROOT / V4254_MINIMAL_PROJECT, max_steps=32)
        assert host.submit(ordinary).reason == HOST_QUARANTINED
        with pytest.raises(CanonicalApplicationAdmissionError, match=APPLICATION_SAFETY_QUARANTINED):
            service.reserve(ordinary)
        terminal = host.journal_snapshot()["history"][-1]
        assert terminal["run_id"] == result.run_id and terminal["input_safety_uncertain"]
        host.shutdown()
        restarted = ResidentApplicationHost(
            application_service=CanonicalApplicationRunService(),
            journal_path=tmp_path / "journal.json", unresolved_work_path=tmp_path / "unresolved.json",
        )
        try:
            assert restarted.health().state == "QUARANTINED"
            assert restarted.journal_snapshot()["safety"]["run_id"] == result.run_id
            assert not restarted.submit(ordinary).accepted
        finally:
            restarted.shutdown()
    finally:
        host.shutdown()
        activity.close()


@pytest.mark.parametrize("family", FAMILIES)
def test_shutdown_cancels_owned_p2_run_before_confirming_journal(tmp_path, family):
    host, service, handoff, activity, transport, consume = _assemble(tmp_path, family, blocked=True)
    thread, completed, result = _start(consume)
    try:
        assert transport.entered.wait(5)
        run_id = host.health().active_run_id
        first = host.shutdown(timeout=0.01)
        assert not first.stopped and first.active_run_id == run_id
        assert not host.journal_snapshot()["current_host"]["shutdown_confirmed"]
        transport.proceed.set()
        outcome = _finish(thread, completed, result)
        assert _body(outcome).turn.dispatch.be5_result.run_id == run_id
        assert host.shutdown(timeout=2).stopped
        journal = host.journal_snapshot()
        assert journal["current_host"]["shutdown_confirmed"]
        assert journal["history"][-1]["run_id"] == run_id
        assert journal["history"][-1]["terminal_input_release_confirmed"]
    finally:
        transport.proceed.set()
        host.shutdown()
        thread.join(5)
        activity.close()


def _crash_probe(path, family):
    root = Path(path)
    host, service, handoff, activity, transport, consume = _assemble(root, family, blocked=True)
    _start(consume)
    assert transport.entered.wait(10)
    print(json.dumps({"run_id": host.health().active_run_id}), flush=True)
    threading.Event().wait(30)


@pytest.mark.parametrize("family", FAMILIES)
def test_process_cut_leaves_exact_p2_unfinished_journal_for_cold_host(tmp_path, family):
    process = subprocess.Popen(
        [sys.executable, "-B", "-c",
         "from tests.test_ic1_application_run_ownership import _crash_probe; import sys; _crash_probe(sys.argv[1],sys.argv[2])",
         str(tmp_path), family], cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    try:
        deadline = time.monotonic() + 15
        journal_path = tmp_path / "journal.json"
        journal = {}
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise AssertionError(process.communicate())
            if journal_path.exists():
                from automation_studio.resident_run_journal import ResidentRunJournalRepository
                journal = ResidentRunJournalRepository(journal_path).read()
                if journal.get("active_run", {}).get("run_id"):
                    break
            time.sleep(0.02)
        run_id = journal.get("active_run", {}).get("run_id")
        assert run_id
        assert journal["active_run"]["may_have_real_input"]
        process.kill()
        process.wait(5)
        restarted = ResidentApplicationHost(
            application_service=CanonicalApplicationRunService(), journal_path=journal_path,
            unresolved_work_path=tmp_path / "unresolved.json",
        )
        try:
            reconciliation = restarted.health().startup_reconciliation
            assert reconciliation["recovered_run_id"] == run_id
            assert reconciliation["recovered_terminal_reason"] == "ABORTED_HOST_RESTART"
            assert reconciliation["input_safety_uncertain"]
            assert restarted.health().state == "QUARANTINED"
            assert restarted.physical_hid_input_ownership.clean
            assert restarted.journal_snapshot()["safety"]["run_id"] == run_id
        finally:
            restarted.shutdown()
    finally:
        if process.poll() is None:
            process.kill()
        process.communicate(timeout=5)


def test_missing_or_foreign_cleanup_never_confirms_body_clean(tmp_path):
    host, service, handoff, activity, transport, consume = _assemble(tmp_path, "atomic_key_press")
    try:
        result = _body(consume()).turn.dispatch.be5_result
        fence = handoff.input_coexistence
        assert not fence.verify_player2_turn_terminal_clean(run_id=result.run_id, cleanup_receipt=None).ok
        assert not fence.verify_player2_turn_terminal_clean(
            run_id="another.run", cleanup_receipt=result.terminal_cleanup_receipt,
        ).ok
        assert not fence.observe_player1_idle().ok
        assert fence.verify_player2_turn_terminal_clean(
            run_id=result.run_id, cleanup_receipt=result.terminal_cleanup_receipt,
        ).ok
    finally:
        host.shutdown()
        activity.close()


@pytest.mark.parametrize("family", FAMILIES)
def test_canonical_close_exception_quarantines_same_p2_owner(tmp_path, family, monkeypatch):
    from automation_studio.atomic_input_product import AtomicInputProductRuntime
    from automation_studio.supervised_desktop_io import SupervisedDesktopInputRuntime
    runtime = AtomicInputProductRuntime if family == "atomic_key_press" else SupervisedDesktopInputRuntime
    close = runtime.close
    def fail_after_release(self):
        close(self)
        raise RuntimeError("TEST_CANONICAL_CLOSE_FAILED")
    monkeypatch.setattr(runtime, "close", fail_after_release)
    host, service, handoff, activity, transport, consume = _assemble(tmp_path, family)
    try:
        body = _body(consume())
        result = body.turn.dispatch.be5_result
        cleanup = result.terminal_cleanup_receipt
        assert not transport.held_keys
        assert cleanup["cleanup_complete"] is False
        assert any("TEST_CANONICAL_CLOSE_FAILED" in item["close_error"] for item in cleanup["items"])
        assert body.status == "TERMINAL_BODY_DIRTY" and not body.terminal_body_check.ok
        assert service.application_safety_snapshot()["run_id"] == result.run_id
        assert host.health().state == "QUARANTINED"
        assert host.journal_snapshot()["safety"]["run_id"] == result.run_id
        assert not handoff.input_coexistence.release_player2_control().ok
    finally:
        host.shutdown()
        activity.close()


def test_terminal_sequence_exception_wakes_p2_caller_and_preserves_unfinished_journal(tmp_path, monkeypatch):
    host, service, handoff, activity, transport, consume = _assemble(tmp_path, "atomic_key_press")
    safety = host._canonical_safety
    def fail_at_terminal():
        run_id = host._active_run_id
        snapshot = service.snapshot(run_id) if run_id else None
        if snapshot is not None and snapshot.terminal:
            raise RuntimeError("TEST_TERMINAL_SEQUENCE_FAILED")
        return safety()
    monkeypatch.setattr(host, "_canonical_safety", fail_at_terminal)
    thread, completed, result = _start(consume)
    try:
        assert completed.wait(5), "terminal failure left the caller waiting"
        thread.join(1)
        assert not thread.is_alive()
        assert "TEST_TERMINAL_SEQUENCE_FAILED" in str(result.get("error"))
        assert service.application_safety_snapshot()["quarantined"]
        assert not host.health().active_run_id
        unfinished = host.journal_snapshot()["active_run"]
        assert unfinished["run_id"] and not unfinished["terminal_confirmed"]
    finally:
        host.shutdown()
        activity.close()


def test_architecture_guard_rejects_aliased_player2_bypass(tmp_path):
    from automation_studio.architecture_guard import guard_source_tree
    package = tmp_path / "automation_studio"
    package.mkdir()
    (package / "brain_action_closed_loop.py").write_text(
        "from automation_studio.canonical_product_run_service import run_canonical_product as bypass\n"
        "from automation_studio.input_ownership import InputOwnership as SecondOwner\n"
        "def execute():\n    bypass(None)\n    SecondOwner()\n", encoding="utf-8",
    )
    report = guard_source_tree(tmp_path)
    assert len([i for i in report.errors if i.code == "PLAYER2_APPLICATION_OWNER_BYPASS"]) == 2


@pytest.mark.parametrize("family", FAMILIES)
def test_supplied_services_cannot_replace_application_authorization(tmp_path, family, monkeypatch):
    host, service, handoff, activity, transport, consume = _assemble(tmp_path, family)
    build = handoff._runtime_services
    def unauthorized_materializer(*args, **kwargs):
        raise AssertionError("caller must not become an authorization authority")
    monkeypatch.setattr(
        handoff, "_runtime_services",
        lambda services: replace(build(services), compiled_actuation_service_materializer=unauthorized_materializer),
    )
    try:
        body = _body(consume())
        assert body.status == "EXECUTED_CLEAN" and transport.requests
        assert body.turn.dispatch.be5_result.terminal_cleanup_receipt["terminal_input_release_confirmed"]
        assert service.active_run_ids() == ()
    finally:
        host.shutdown()
        activity.close()


@pytest.mark.parametrize("physical_kind", ("keyboard", "mouse"))
@pytest.mark.parametrize("fail_up", (False, True))
def test_player1_takeover_terminates_exact_application_control_and_preserves_release_truth(
    tmp_path, physical_kind, fail_up,
):
    host, service, handoff, activity, transport, consume = _assemble(
        tmp_path, "supervised_key_hold", blocked=True, fail_up=fail_up, followup_input=True,
    )
    thread, completed, result = _start(consume)
    try:
        assert transport.entered.wait(5)
        run_id = host.health().active_run_id
        assert run_id and service.active_run_ids() == (run_id,)
        reserved = service._active[run_id]
        control = reserved.control
        assert control.run_id == run_id and control.snapshot()["state"] == "running"
        assert transport.held_keys == {"f8"}
        assert not handoff.input_coexistence.player2_has_lease
        # Compatibility fence acknowledgement must never pretend to cancel this run.
        assert handoff.input_coexistence._cancel_player2("player1_takeover") is False
        assert control.snapshot()["state"] == "running"
        assert not completed.is_set()

        activity._backend.physical(physical_kind)
        assert activity.takeover_requested()
        transport.proceed.set()
        outcome = _finish(thread, completed, result)
        body = _body(outcome)
        be5 = body.turn.dispatch.be5_result
        cleanup = be5.terminal_cleanup_receipt
        # The supervised runtime rejects the second action; the sole Runner
        # finishes its original RunControl as failed and invokes canonical close.
        assert be5.run_id == run_id == control.run_id == cleanup["run_id"]
        assert control.snapshot()["terminal"] and control.snapshot()["state"] == "failed"
        assert any(e["event"] == "finished" and e["state"] == "failed" for e in control.events_as_dicts())
        assert cleanup == reserved.cleanup_receipt
        assert be5.execution_completed is False
        assert body.status != "EXECUTED_CLEAN" and outcome.status != "EXECUTED_CLEAN"
        assert [r.action for r in transport.requests if r.action != "key_up"] == ["key_down"]
        assert any(r.action == "key_up" and r.key == "f8" for r in transport.requests)
        assert handoff.diagnostics()["sealed_p2s6"]["live_takeover_check_count"] > 0
        assert "SUPERVISED_DESKTOP_IO_USER_TAKEOVER" in str(host.snapshot(run_id))
        assert service.active_run_ids() == () and host.health().last_terminal_run_id == run_id
        terminal = host.journal_snapshot()["history"][-1]
        assert terminal["run_id"] == run_id
        assert cleanup["terminal_input_release_confirmed"] is (not fail_up)
        assert terminal["terminal_input_release_confirmed"] is (not fail_up)
        if fail_up:
            assert transport.held_keys == {"f8"}
            assert body.terminal_body_check.status != "BODY_CLEAN"
            assert host.health().state == "QUARANTINED"
            assert service.application_safety_snapshot()["run_id"] == run_id
            assert not handoff.input_coexistence.observe_player1_idle().ok
        else:
            assert not transport.held_keys and service.physical_hid_input_ownership.clean
            assert body.terminal_body_check.status == "BODY_CLEAN"
            assert not service.application_safety_snapshot()["quarantined"]
    finally:
        transport.proceed.set()
        thread.join(5)
        host.shutdown()
        activity.close()


@pytest.mark.parametrize("source", (
    "from automation_studio.canonical_application_run_service import get_canonical_application_run_service as owner\nowner()\n",
    "from automation_studio import canonical_application_run_service as app\nowner = app.get_canonical_application_run_service\nowner()\n",
    "import automation_studio.canonical_application_run_service as app\nowner = getattr(app, 'get_canonical_application_run_service')\nowner()\n",
    "from automation_studio.canonical_application_run_service import *\nget_canonical_application_run_service()\n",
))
@pytest.mark.parametrize("filename", ("brain_action_closed_loop.py", "player2_multistep_session.py", "resident_player2_safe_handoff.py", "resident_reuse_first_turn.py"))
def test_architecture_guard_rejects_global_owner_getter_aliases(tmp_path, source, filename):
    from automation_studio.architecture_guard import guard_source_tree
    package = tmp_path / "automation_studio"
    package.mkdir()
    (package / filename).write_text(source, encoding="utf-8")
    report = guard_source_tree(tmp_path)
    assert any(i.code == "PLAYER2_GLOBAL_APPLICATION_OWNER_FORBIDDEN" for i in report.errors)


def test_every_player2_be5_execution_entry_requires_explicit_non_null_owner():
    from automation_studio.brain_action_closed_loop import BrainActionClosedLoopCoordinator
    from automation_studio.player2_multistep_session import Player2MultistepSessionCoordinator
    from automation_studio.player2_missing_skill_escalation import Player2MissingSkillEscalationCoordinator
    from automation_studio.player2_resident_action_handoff import Player2ResidentActionHandoffService
    from automation_studio.resident_player2_safe_handoff import ResidentSafePlayer2ActionHandoffService
    from automation_studio.resident_player2_live_execution import ResidentTrustedLivePlayer2ActionHandoffService
    from automation_studio.resident_player2_single_capture_handoff import ResidentSingleCapturePlayer2ActionHandoffService
    from automation_studio.resident_reuse_first_turn import ResidentReuseFirstTurnCoordinator
    from automation_studio.resident_learned_skill_dispatch import (
        dispatch_resident_learned_skill_once, execute_resident_learned_skill_dispatch_plan,
    )
    entries = (
        BrainActionClosedLoopCoordinator, Player2MultistepSessionCoordinator,
        Player2MissingSkillEscalationCoordinator, Player2ResidentActionHandoffService,
        ResidentSafePlayer2ActionHandoffService, ResidentTrustedLivePlayer2ActionHandoffService,
        ResidentSingleCapturePlayer2ActionHandoffService, ResidentReuseFirstTurnCoordinator,
        dispatch_resident_learned_skill_once, execute_resident_learned_skill_dispatch_plan,
    )
    for entry in entries:
        signature = inspect.signature(entry)
        assert signature.parameters["application_run_owner"].default is inspect.Parameter.empty
        arguments = {
            name: None for name, param in signature.parameters.items()
            if param.default is inspect.Parameter.empty
        }
        with pytest.raises(TypeError, match="application_run_owner"):
            entry(**{k: v for k, v in arguments.items() if k != "application_run_owner"})
        with pytest.raises(TypeError, match="IC1_APPLICATION_RUN_OWNER_REQUIRED"):
            entry(**arguments)
