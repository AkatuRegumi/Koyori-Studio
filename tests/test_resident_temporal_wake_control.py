"""Existing wake owners through real authenticated control; no model/input."""
from threading import Event
from types import SimpleNamespace

import pytest

from automation_studio.resident_local_control import (
    ResidentLocalControlServer, ResidentLocalControlClient,
    CONTROL_TEMPORAL_WAKE_STATUS, CONTROL_TEMPORAL_WAKE_SCHEDULE,
    CONTROL_TEMPORAL_WAKE_CANCEL, CONTROL_TEMPORAL_WAKE_REASSESS,
    RESIDENT_LOCAL_CONTROL_READ_ONLY_OPERATIONS,
)
from automation_studio.resident_temporal_wake import ResidentTemporalWakeService, DEFAULT_REVALIDATION_REQUIREMENTS
from automation_studio.resident_temporal_wake_reentry import ResidentTemporalWakeReentryService
from tests.test_v4_449_0_fresh_wake_reentry_admission_revalidation import _Brain, _Context, _Foreground


def owners(tmp_path, *, registered=False, busy=False):
    now = [10000]
    wake = ResidentTemporalWakeService(tmp_path/'wake', now_ms=lambda: now[0])
    brain = _Brain(provider_registered=registered)
    reentry = ResidentTemporalWakeReentryService(tmp_path/'reentry', temporal_wake=wake,
        brain_lifecycle=brain, context_service=_Context(now), foreground_context_service=_Foreground(),
        now_ms=lambda: now[0])
    health = SimpleNamespace(active_run_id='busy-run' if busy else '', run_thread_alive=busy)
    host = SimpleNamespace(health=lambda: health)
    return wake, brain, reentry, host, health


@pytest.mark.parametrize('task', ['task.sample.a', 'task.sample.b'])
def test_control_persists_only_intent_and_cannot_weaken_revalidation(tmp_path, task):
    wake, brain, reentry, host, _ = owners(tmp_path)
    server = ResidentLocalControlServer(host, SimpleNamespace(), state_dir=tmp_path/'control',
        request_process_stop=lambda _: None, started_at_ms=1,
        temporal_wake_service=wake, temporal_wake_reentry_service=reentry)
    server.start()
    try:
        client = ResidentLocalControlClient(tmp_path/'control')
        intent = {'task_ref': task, 'goal_ref': 'goal:sample', 'due_at_ms': 9999, 'wake_id': 'wake.sample'}
        for extra in [{'authorization': True}, {'revalidation_requirements': []}, {'due_at_ms': True}]:
            assert not client.request(CONTROL_TEMPORAL_WAKE_SCHEDULE, {**intent, **extra})['ok']
        assert wake.snapshot()['scheduled_count'] == 0
        response = client.request(CONTROL_TEMPORAL_WAKE_SCHEDULE, intent)
        assert response['ok'], response
        assert set(response['result']['revalidation_requirements']) == set(DEFAULT_REVALIDATION_REQUIREMENTS)
        state = wake.path.read_bytes()
        status = client.request(CONTROL_TEMPORAL_WAKE_STATUS)
        assert status['ok'] and not status['result']['execution_authority']
        assert wake.path.read_bytes() == state and not brain.started
        from automation_studio.resident_local_control_cli import main
        assert main(['--state-dir', str(tmp_path/'control'), 'temporal-wake', 'status']) == 0
        wake.reconcile()
        rejected = client.request(CONTROL_TEMPORAL_WAKE_REASSESS)
        assert rejected['ok'] and rejected['result']['blocked']
        assert 'PROVIDER' in rejected['result']['reason'] and not brain.started
        assert wake.snapshot()['pending_event_count'] == 1
        # New independent future intent can be cancelled without removing the due event.
        future = client.request(CONTROL_TEMPORAL_WAKE_SCHEDULE,
            {**intent, 'wake_id': 'wake.future', 'due_at_ms': 20000})
        assert future['ok']
        cancelled = client.request(CONTROL_TEMPORAL_WAKE_CANCEL, {'wake_id': 'wake.future'})
        assert cancelled['ok'] and cancelled['result']['status'] == 'CANCELLED'
        assert wake.snapshot()['pending_event_count'] == 1
    finally:
        server.close()
    assert CONTROL_TEMPORAL_WAKE_STATUS in RESIDENT_LOCAL_CONTROL_READ_ONLY_OPERATIONS
    assert CONTROL_TEMPORAL_WAKE_SCHEDULE not in RESIDENT_LOCAL_CONTROL_READ_ONLY_OPERATIONS


@pytest.mark.parametrize('busy', [False, True])
def test_original_poll_enters_new_due_wake_once_without_idle_retry_loop(tmp_path, busy):
    from automation_studio.resident_product_process import ResidentProductProcess
    wake, brain, reentry, host, health = owners(tmp_path, registered=True, busy=busy)
    wake.schedule(task_ref='task.poll', goal_ref='goal:poll', due_at_ms=9999)
    process = ResidentProductProcess.__new__(ResidentProductProcess)
    process._stop_event = Event()
    process._poll_system_continuity_once = lambda: None
    process._device_health_service = None
    process._temporal_wake_service = wake
    process._temporal_wake_reentry_service = reentry
    process._host = host
    process._poll_interval_s = .25
    process._poll_background_services_once()
    for _ in range(4): process._poll_background_services_once()
    assert len(brain.started) == (0 if busy else 1)
    assert wake.snapshot()['pending_event_count'] == 1  # ACK still requires provider consumption.
    if busy:
        server = ResidentLocalControlServer(host, SimpleNamespace(), state_dir=tmp_path/'control',
            request_process_stop=lambda _: None, started_at_ms=1,
            temporal_wake_service=wake, temporal_wake_reentry_service=reentry)
        server.start()
        try:
            client = ResidentLocalControlClient(tmp_path/'control')
            assert not client.request(CONTROL_TEMPORAL_WAKE_REASSESS)['ok']
            health.active_run_id, health.run_thread_alive = '', False
            response = client.request(CONTROL_TEMPORAL_WAKE_REASSESS)
            assert response['ok'] and response['result']['session_started']
            assert len(brain.started) == 1
        finally:
            server.close()
