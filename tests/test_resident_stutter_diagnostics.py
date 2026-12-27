"""Diagnostic evidence contracts; synthetic delays are not Windows stutter proof."""
import json
import os
from pathlib import Path
import subprocess
import threading
import time
from types import SimpleNamespace

import pytest

from automation_studio.background_work_diagnostics import BackgroundWorkDiagnostics
from tools import background_responsiveness_audit as audit


def test_inflight_native_thread_stack_and_separate_slow_ring_are_bounded():
    profiler = BackgroundWorkDiagnostics(enabled=True, max_events=2, max_slow_events=1, slow_threshold_ms=10)
    entered, finish = threading.Event(), threading.Event()

    @profiler.observe('device_health_body.NvidiaSmiTelemetryProvider._run_fixed')
    def blocked(private_payload):
        entered.set()
        assert finish.wait(3)
        return private_payload

    worker = threading.Thread(target=lambda: blocked('PRIVATE_SENTINEL'))
    worker.start()
    try:
        assert entered.wait(1)
        time.sleep(.21)
        snapshot = profiler.snapshot()
        assert len(snapshot['in_flight']) == 1
        work = snapshot['in_flight'][0]
        assert work['elapsed_ms'] >= 200 and work['native_thread_id'] > 0
        assert work['thread_id'] == worker.ident and snapshot['in_flight_stacks']
        assert 'PRIVATE_SENTINEL' not in json.dumps(snapshot)
        assert all('/' not in loc['file'] and '\\' not in loc['file']
            for row in snapshot['in_flight_stacks'] for loc in row['locations'])
    finally:
        finish.set();worker.join(2)
    assert not worker.is_alive()
    for _ in range(10):
        profiler.observe('resident.fast')(lambda: None)()
    snapshot = profiler.snapshot()
    assert snapshot['in_flight'] == [] and len(snapshot['recent_events']) == 2
    assert snapshot['dropped_events'] == 9 and len(snapshot['recent_slow_events']) == 1
    event = snapshot['recent_slow_events'][0]
    assert event['ended_monotonic_ms'] >= event['started_monotonic_ms']
    assert event['elapsed_ms'] >= 200 and event['thread_cpu_ms'] < event['elapsed_ms']


def test_stop_via_typed_snapshot_does_not_wait_for_or_cancel_inflight_work(tmp_path):
    profiler = BackgroundWorkDiagnostics(enabled=True, session_dir=str(tmp_path), duration_s=600)
    entered, finish = threading.Event(), threading.Event()

    def work():
        with profiler.span('resident.poll.cycle'):
            entered.set();finish.wait(3)

    thread = threading.Thread(target=work);thread.start()
    try:
        assert entered.wait(1)
        nonce = audit.write_request(tmp_path, 'STOP')
        snapshot = profiler.snapshot()
        assert snapshot['enabled'] is False and snapshot['in_flight']
        assert thread.is_alive()  # STOP concerns diagnostics, not the product owner.
        saved = json.loads((tmp_path/f'{os.getpid()}.json').read_text())
        assert saved['nonce'] == nonce and not saved['diagnostics']['enabled']
        assert saved['diagnostics']['diagnostic_session_id'] == tmp_path.name
    finally:
        finish.set();thread.join(2)
    before = profiler.snapshot()['sources']
    assert profiler.observe('disabled')(lambda: 17)() == 17
    assert profiler.snapshot()['sources'] == before


def test_expiry_cardinality_errors_and_disabled_zero_io(tmp_path, monkeypatch):
    disabled = BackgroundWorkDiagnostics(session_dir=str(tmp_path))
    with monkeypatch.context() as patch:
        patch.setattr(Path, 'open', lambda *_a, **_k: pytest.fail('disabled diagnostic IO'))
        patch.setattr(threading, 'Thread', lambda *_a, **_k: pytest.fail('new scheduler'))
        assert disabled.observe('off')(lambda: 5)() == 5
        assert disabled.snapshot()['in_flight'] == []
    profiler = BackgroundWorkDiagnostics(enabled=True, max_inflight=1)
    with profiler.span('outer'):
        with profiler.span('inner'):
            assert profiler.snapshot()['dropped_inflight'] == 1
    with pytest.raises(ValueError, match='original'):
        with profiler.span('failed'):
            raise ValueError('original')
    assert next(r for r in profiler.snapshot()['sources'] if r['source'] == 'failed')['error_count'] == 1
    profiler._deadline = time.monotonic()-1
    assert not profiler.active()


def test_export_failure_is_counted_without_changing_wrapped_result(tmp_path):
    profiler = BackgroundWorkDiagnostics(enabled=True, session_dir=str(tmp_path))
    (tmp_path/'request.json').write_text('not-json')
    assert profiler.observe('resident.poll.cycle')(lambda: 17)() == 17
    assert profiler.snapshot()['export_errors'] >= 1


def test_timing_export_excludes_old_local_experiment_facts_without_changing_snapshot_api(tmp_path):
    profiler = BackgroundWorkDiagnostics(enabled=True, session_dir=str(tmp_path))
    original = profiler.snapshot
    def with_old_facts():
        return dict(original(), recent_facts=[{'private': 'PRIVATE_SENTINEL'}])
    profiler.snapshot = with_old_facts
    audit.write_request(tmp_path, 'RUN', timing_only=True)
    profiler.service_snapshot_request()
    assert 'PRIVATE_SENTINEL' not in (tmp_path/f'{os.getpid()}.json').read_text()
    assert 'PRIVATE_SENTINEL' in json.dumps(profiler.snapshot())


def test_report_allowlist_excludes_private_facts_paths_titles_and_thread_names():
    raw = dict(process_id=123, enabled=True, sampled_at=100, recent_facts=[{'secret': 'PRIVATE_SENTINEL'}],
        sources=[dict(source='PRIVATE_SENTINEL', wake_count=1, thread_name='PRIVATE_SENTINEL')],
        recent_events=[dict(source='device_health_body.NvidiaSmiTelemetryProvider._run_fixed', elapsed_ms=90,
            wake=10, args='PRIVATE_SENTINEL')],
        in_flight_stacks=[{'thread_id': 1, 'locals': 'PRIVATE_SENTINEL', 'locations': [
            dict(file='C:/PRIVATE_SENTINEL.py', function='x', line=2),
            dict(file='device_health_body.py', function='_run_fixed', line=3)]}])
    safe = audit.safe_diagnostics(raw)
    assert 'PRIVATE_SENTINEL' not in json.dumps(safe)
    assert safe['recent_events'][0]['elapsed_ms'] == 90
    assert safe['in_flight_stacks'][0]['locations'][0]['file'] == 'device_health_body.py'


@pytest.mark.parametrize('stop', ['duration', 'q', 'interrupt', 'error', 'pid_reused'])
def test_single_collector_rates_partial_evidence_and_stop_are_bounded(tmp_path, stop):
    clock = [1.0];calls = [];samples = [];presses = [0]

    def sleep(seconds):
        clock[0] += .5
        if stop == 'interrupt' and clock[0] > 3:
            raise KeyboardInterrupt

    def metrics(pid, threads):
        samples.append(clock[0])
        if stop == 'error':
            raise OSError('PRIVATE_SENTINEL')
        return dict(available=True, created_filetime=(2 if stop == 'pid_reused' and len(samples)>1 else 1))

    def children(pid):
        calls.append(clock[0]);return {'children': []}

    def keys():
        presses[0] += 1
        if presses[0] == 1:
            return '\r'
        return 'q' if stop == 'q' and presses[0] > 3 else ''

    result = audit.collect_resident(12, 123, tmp_path, read_pointer=lambda: (998877, 665544),
        keys=keys, metrics=metrics, children=children, monotonic=lambda: clock[0],
        sleep=sleep, wall=lambda: 100+clock[0])
    assert json.loads((tmp_path/'request.json').read_text())['phase'] == 'STOP'
    assert result['root_cause'] == 'UNKNOWN' and result['user_marks']
    assert all(b-a >= 1 for a,b in zip(samples,samples[1:]))
    assert all(b-a >= 5 for a,b in zip(calls,calls[1:]))
    assert '998877' not in json.dumps(result) and 'PRIVATE_SENTINEL' not in json.dumps(result)
    expected = dict(duration='duration', q='user_stop', interrupt='keyboard_interrupt',
                    error='collector_error', pid_reused='resident_exited_or_pid_reused')
    assert result['stopped'] == expected[stop]
    assert result['missing_export_windows'] > 0  # No report does not mean no work.


@pytest.mark.parametrize('broken', [False, True])
def test_original_poll_order_failsoft_and_reentry_errors_preserved(monkeypatch, broken):
    import automation_studio.resident_product_process as module
    process = object.__new__(module.ResidentProductProcess)
    calls = [];profiler = BackgroundWorkDiagnostics(enabled=True)
    monkeypatch.setattr(module, 'background_work', profiler)
    process._poll_interval_s = .25

    def operation(name, **kwargs):
        calls.append(name)
        if broken:
            raise RuntimeError('original owner error')

    process._poll_system_continuity_once = lambda: operation('continuity')
    process._device_health_service = SimpleNamespace(sample_if_due=lambda: operation('health'))
    process._temporal_wake_service = SimpleNamespace(reconcile=lambda **kw: operation('wake', **kw),
        record_diagnostic_error=lambda exc: calls.append('wake_error'))
    process._temporal_wake_reentry_service = SimpleNamespace(reconcile_safe_handoff=lambda: operation('reentry'))
    process._poll_background_services_once()
    expected = ['continuity', 'health', 'wake'] + (['wake_error'] if broken else []) + ['reentry']
    assert calls == expected
    reentry = next(r for r in profiler.snapshot()['sources'] if r['source'] == 'resident.poll.temporal_reentry')
    assert reentry['error_count'] == int(broken)


def test_provider_timeout_and_stale_health_contract_unchanged(tmp_path):
    from automation_studio.device_health_body import NvidiaSmiTelemetryProvider, DeviceHealthBodyService
    path = tmp_path/'test-smi';path.write_bytes(b'fixture-not-executable')
    clock = [100_000];calls = []

    def timeout(executable, timeout_s):
        calls.append(timeout_s)
        raise subprocess.TimeoutExpired('PRIVATE_SENTINEL', timeout_s)

    provider = NvidiaSmiTelemetryProvider(executable=path, runner=timeout)
    service = DeviceHealthBodyService(providers=[provider], now_ms=lambda: clock[0])
    first = service.sample_if_due(force=True)
    assert calls == [1.5]
    assert first['provider_status'][0]['error'] == 'RTU0_NVIDIA_SMI_TIMEOUT'
    assert first['state'] != 'HEALTHY'
    service.sample_if_due();assert calls == [1.5]
    clock[0] += 9000
    stale = service.snapshot()
    assert stale['state'] == 'UNKNOWN' and stale['fresh'] is False


@pytest.mark.skipif(os.name != 'nt', reason='Windows read-only process accounting')
def test_native_process_and_observed_thread_accounting_smoke_no_gpu_or_children():
    result = audit.resident_process_facts(os.getpid(), [threading.get_native_id()])
    assert result['available'], result
    assert result['cpu_seconds'] >= 0 and result['created_filetime'] > 0
    assert result['working_set_bytes'] > 0 and result['observed_threads']
    assert not result['exited']
    census = audit.child_process_facts(os.getpid())
    assert census['available']
    assert all(r['kind'] in ('nvidia_smi', 'python', 'other') for r in census['children'])


@pytest.mark.parametrize('loaded', [False, True])
def test_single_entry_inherits_environment_verifies_real_lease_and_restores_it(tmp_path, monkeypatch, loaded):
    import automation_studio.koyori_desktop_shell_controller as module
    directory = tmp_path/'owned-diagnostic';directory.mkdir();calls = []
    status_path = tmp_path/'status.json';status_path.write_text('{}')

    class Controller:
        def __init__(self, **kw):self.status_path = status_path
        def status(self):return SimpleNamespace(connected=False, process_state='STOPPED')
        def ensure_resident_running(self, **kw):
            calls.append(('start', os.environ['KOYORI_BACKGROUND_DIAGNOSTICS'],
                          os.environ['KOYORI_BACKGROUND_DIAGNOSTICS_DIR']))
            return SimpleNamespace(connected=True, process_id=123)
        def environment_snapshot(self):return {'active_task': False, 'private': 'PRIVATE_SENTINEL'}
        def _request_result(self, op):
            assert op == 'body_proprioception'
            return {'capabilities': {'device_health': {'facts': {'state': 'UNKNOWN'}}}}
        def background_work_diagnostics(self):
            stop = (directory/'request.json').exists()
            return dict(enabled=not stop, process_id=123, diagnostic_session_id=directory.name,
                diagnostic_implementation='bounded_spans_v2' if loaded else 'legacy')

    monkeypatch.setattr(module, 'KoyoriDesktopShellController', Controller)
    monkeypatch.setattr(audit.tempfile, 'mkdtemp', lambda **kw: str(directory))
    monkeypatch.setattr('builtins.input', lambda *a: '')
    monkeypatch.setenv('KOYORI_BACKGROUND_DIAGNOSTICS', 'old-value')
    monkeypatch.delenv('KOYORI_BACKGROUND_DIAGNOSTICS_DIR', raising=False)
    def collect(*a, **kw):calls.append(('collect',));return {'stopped': 'duration', 'root_cause': 'UNKNOWN'}
    monkeypatch.setattr(audit, 'collect_resident', collect)
    result = audit.resident_audit(180)
    assert result == (0 if loaded else 2)
    assert calls[0] == ('start', '1', str(directory))
    assert any(v[0] == 'collect' for v in calls) is loaded
    assert os.environ['KOYORI_BACKGROUND_DIAGNOSTICS'] == 'old-value'
    assert 'KOYORI_BACKGROUND_DIAGNOSTICS_DIR' not in os.environ
    report = json.loads((directory/'resident-stutter-report.json').read_text())
    assert report['stop_acknowledged'] and report['root_cause'] == 'UNKNOWN'
    assert 'PRIVATE_SENTINEL' not in json.dumps(report)


def test_single_entry_cancellation_before_start_is_zero_work(monkeypatch):
    monkeypatch.setattr('builtins.input', lambda *a: (_ for _ in ()).throw(KeyboardInterrupt))
    assert audit.resident_audit(180) == 130


def test_cli_resident_mode_and_duration_are_single_entry(monkeypatch):
    called = []
    monkeypatch.setattr(audit, 'resident_audit', lambda seconds: called.append(seconds) or 17)
    assert audit.main(['--resident', '--duration', '90']) == 17
    assert called == [90]


def test_legacy_four_phase_helpers_preserved_without_real_start(tmp_path, monkeypatch):
    import automation_studio.koyori_desktop_shell_controller as module
    directory = tmp_path/'legacy';directory.mkdir()
    status = tmp_path/'status.json';status.write_text('{}');calls = []

    class Controller:
        def __init__(self, **kw):self.status_path = status
        def status(self):return SimpleNamespace(connected=False, process_state='STOPPED')
        def ensure_resident_running(self):calls.append('resident');return SimpleNamespace(connected=True)
        def _launch_module(self, module, args):calls.append(module)
        def environment_snapshot(self):return dict(active_task=False, observation_thread_alive=False, observation_count=0)

    monkeypatch.setattr(module, 'KoyoriDesktopShellController', Controller)
    monkeypatch.setattr(audit.tempfile, 'mkdtemp', lambda **kw: str(directory))
    monkeypatch.setattr('builtins.input', lambda *a: 'PRIVATE_SENTINEL')
    monkeypatch.setattr(audit.time, 'sleep', lambda seconds: None)
    monkeypatch.setattr(audit, 'pointer_reader', lambda: lambda: None)
    monkeypatch.setattr(audit, 'collect_schedule', lambda *a: {'schedule_gap': {'count': 0}})
    assert audit.main(['--seconds', '10']) == 0
    summary = json.loads((directory/'summary.json').read_text())
    assert [p['phase'] for p in summary['phases']] == ['A', 'B', 'C', 'D']
    assert calls == ['resident', 'automation_studio.koyori_desktop_shell']
    assert 'PRIVATE_SENTINEL' not in json.dumps(summary)
