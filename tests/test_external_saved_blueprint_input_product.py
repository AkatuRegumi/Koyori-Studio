"""External authenticated submission, normal Application assembly, unique Runner.

These are isolated dispatch tests, never physical-click acceptance.
"""
import time

import pytest

from automation_studio.blueprint_v2 import BlueprintV2Node, BlueprintV2Project, save_blueprint_v2
from automation_studio.canonical_application_run_service import CanonicalApplicationRunService
from automation_studio.resident_application_host import ResidentApplicationHost
from automation_studio.resident_request_inbox import ResidentRequestInbox
from automation_studio.resident_local_control import (
    CONTROL_SUBMIT_SAVED_BLUEPRINT, ResidentLocalControlServer, ResidentLocalControlClient,
)
from automation_studio.services.input_service import InputService


@pytest.mark.parametrize('spec,params', [
    ('input.mouse_click', {'x': 130, 'y': 90}),
    ('input.key_press', {'key': 'a'}),
])
def test_external_saved_assets_use_normal_dry_input_materialization(tmp_path, monkeypatch, spec, params):
    path = tmp_path/'external.json'
    save_blueprint_v2(BlueprintV2Project(name='external authored asset', entry_node='action',
        nodes=[BlueprintV2Node('action', spec, params=params)]), path)
    original = path.read_bytes()
    requests = []
    execute = InputService.execute
    def inspect(service, request):
        assert request.backend == 'dry_run' and not request.real_input_enabled
        requests.append(request)
        return execute(service, request)
    monkeypatch.setattr(InputService, 'execute', inspect)
    app = CanonicalApplicationRunService()
    host = ResidentApplicationHost(application_service=app, journal_path=tmp_path/'journal.json',
        window_target_profile_path=tmp_path/'profiles.json', unresolved_work_path=tmp_path/'unresolved.json')
    inbox = ResidentRequestInbox(host, project_root=tmp_path)
    server = ResidentLocalControlServer(host, inbox, state_dir=tmp_path/'control',
        request_process_stop=lambda reason: None, started_at_ms=1)
    server.start()
    try:
        response = ResidentLocalControlClient(tmp_path/'control').request(CONTROL_SUBMIT_SAVED_BLUEPRINT,
            {'project_path': str(path), 'run': {'execution_mode': 'dry_run', 'max_steps': 8}})
        assert response['ok'] and response['result']['accepted'], response
        run_id = response['result']['run_id']
        deadline = time.monotonic()+5
        while time.monotonic() < deadline:
            view = host.snapshot(run_id)
            if view is not None and view.terminal and not host.health().run_thread_alive:
                break
            time.sleep(.005)
        assert view is not None and view.terminal
        assert view.lifecycle_state == 'SUCCEEDED', view
        assert len(requests) == 1 and requests[0].metadata['run_id'] == run_id
        assert path.read_bytes() == original
        # The same submission surface must NOT grant real input from the saved
        # asset or from the mere existence of a physical backend.
        denied = ResidentLocalControlClient(tmp_path/'control').request(CONTROL_SUBMIT_SAVED_BLUEPRINT,
            {'project_path': str(path), 'run': {'execution_mode': 'approved_real_input', 'max_steps': 8}})
        # Inbox acceptance is asynchronous request acceptance, not admission.
        if denied.get('result', {}).get('accepted', False):
            deadline = time.monotonic()+5
            while time.monotonic() < deadline:
                blocked = host.snapshot(denied['result']['run_id'])
                if blocked is not None and blocked.terminal and not host.health().run_thread_alive:
                    break
                time.sleep(.005)
            assert blocked is not None and blocked.terminal
            assert blocked.lifecycle_state == 'FAILED', blocked
        assert len(requests) == 1
    finally:
        server.close()
        host.shutdown()
