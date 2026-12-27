from __future__ import annotations

from types import SimpleNamespace

import pytest

from automation_studio.blueprint_v2 import BlueprintV2Project, BlueprintV2Node, save_blueprint_v2
from automation_studio.blueprint_runtime_product import RuntimeServiceBundle
from automation_studio.canonical_application_run_service import CanonicalApplicationRunRequest, CanonicalApplicationRunService
from automation_studio.resident_local_control import (
    CONTROL_CAPABILITIES, CONTROL_AUTHORING_SEARCH, CONTROL_BLUEPRINT_PREFLIGHT,
    RESIDENT_LOCAL_CONTROL_OPERATIONS, RESIDENT_LOCAL_CONTROL_READ_ONLY_OPERATIONS,
    ResidentLocalControlServer, ResidentLocalControlClient,
)


def saved(tmp_path, *, input=False):
    path = tmp_path / ('input' if input else 'logic')
    save_blueprint_v2(BlueprintV2Project(name='bounded source', entry_node='n',
        nodes=[BlueprintV2Node('n', 'input.key_press', params={'key': 'a'})] if input else
              [BlueprintV2Node('n', 'core.log', params={'message': 'not executed'})]), path)
    return path


@pytest.mark.parametrize('input', [False, True])
def test_preflight_is_compiler_projection_not_execution(tmp_path, monkeypatch, input):
    import automation_studio.canonical_product_run_service as product
    from automation_studio.services.input_service import InputService
    def forbidden(*a, **kw):
        pytest.fail('read-only preflight attempted execution or authorization')
    monkeypatch.setattr(product, 'run_compiled_blueprint_product', forbidden)
    monkeypatch.setattr(InputService, 'execute', forbidden)
    app = CanonicalApplicationRunService()
    monkeypatch.setattr(app, '_build_application_services', forbidden)
    path = saved(tmp_path, input=input)
    before = path.read_bytes()
    result = app.preflight(CanonicalApplicationRunRequest(project_path=path,
        execution_mode='approved_real_input', operator_confirmed_real_input=True))
    assert result['compile_ok'] and not result['runtime_authorized']
    assert not result['runner_started'] and not result['input_dispatched']
    assert result['human_authorization_required'] and not result['input_authorization_created']
    assert path.read_bytes() == before and app.active_run_ids() == ()
    if input:
        assert 'input_executor' in result['missing_host_capabilities']
        assert result['status'] == 'HOST_MATERIALIZATION_REQUIRED'


def test_current_capability_presence_does_not_invoke_it(tmp_path):
    def forbidden(*a, **kw):
        pytest.fail('executor invoked by preflight')
    result = CanonicalApplicationRunService().preflight(
        CanonicalApplicationRunRequest(project_path=saved(tmp_path, input=True)),
        services=RuntimeServiceBundle(input_executor=forbidden))
    assert 'input_executor' in result['available_host_capabilities']
    assert 'input_executor' not in result['missing_host_capabilities']
    assert not result['runtime_authorized']


def test_resource_binding_projection_is_serializable_without_capture(tmp_path):
    import json
    from test_classic_vision_product_reachability import project
    path = tmp_path/'colors.json'
    save_blueprint_v2(project('vision.color_match', real=True), path)
    report = CanonicalApplicationRunService().preflight(CanonicalApplicationRunRequest(project_path=path))
    assert report['compile_ok']
    assert 'capture_source' in {r['resource_type'] for r in report['resources']}
    assert next(n for n in report['nodes'] if n['node_id'] == 'probe')['resource_bindings']
    assert json.loads(json.dumps(report)) == report


def test_preflight_reads_exact_model_admission_without_loading_model(tmp_path, monkeypatch):
    from test_v4357_rm2_runtime_model_admission_enforcement import _copy_rm2_fixture, _admit_all
    import automation_studio.approved_model_runtime_product as model_owner
    def forbidden(*a, **kw):
        pytest.fail('read-only admission query attempted model loading')
    monkeypatch.setattr(model_owner, 'materialize_approved_model_runtime', forbidden)
    monkeypatch.setattr(model_owner, '_load_yolo_artifact', forbidden)
    path = _copy_rm2_fixture(tmp_path)
    app = CanonicalApplicationRunService()
    request = CanonicalApplicationRunRequest(project_path=path, execution_mode='readonly_live_perception')
    before = path.read_bytes()
    report = app.preflight(request)
    assert report['compile_ok'] and report['status'] == 'DEPENDENCY_REJECTED'
    assert not report['dependency_checks'][0]['ok']
    _admit_all(path)  # isolated fake artifact fixture; never a user model/Fact
    report = app.preflight(request)
    assert report['dependency_checks'][0]['ok']
    assert report['dependency_checks'][0]['state'] == 'EXACT_ADMISSION_PRESENT'
    assert not report['dependency_checks'][0]['model_loaded'] and not report['runtime_authorized']
    assert path.read_bytes() == before


def test_compiler_failure_is_typed_nonempty_diagnostic(tmp_path):
    path = tmp_path / 'broken.json'
    path.write_text('{', encoding='utf-8')
    report = CanonicalApplicationRunService().preflight(CanonicalApplicationRunRequest(project_path=path))
    assert report['status'] == 'COMPILE_REJECTED'
    assert report['reason'] and ':' in report['reason']


def test_source_change_during_compile_is_not_a_current_projection(tmp_path, monkeypatch):
    import automation_studio.canonical_product_run_service as product
    path = saved(tmp_path)
    compile_source = product._compile_canonical_product_source
    def change(*a, **kw):
        result = compile_source(*a, **kw)
        path.write_bytes(path.read_bytes() + b' ')
        return result
    monkeypatch.setattr(product, '_compile_canonical_product_source', change)
    report = CanonicalApplicationRunService().preflight(CanonicalApplicationRunRequest(project_path=path))
    assert report['status'] == 'COMPILE_REJECTED'
    assert 'CANONICAL_COMPILE_SOURCE_CHANGED' in report['reason']


def test_authenticated_control_discovers_actual_registry_and_preflights_two_sources(tmp_path):
    app = CanonicalApplicationRunService()
    host = SimpleNamespace(preflight_saved_blueprint=lambda path, execution_mode='dry_run':
        app.preflight(CanonicalApplicationRunRequest(project_path=path, execution_mode=execution_mode)))
    server = ResidentLocalControlServer(host, SimpleNamespace(), state_dir=tmp_path/'state',
        request_process_stop=lambda reason: None, started_at_ms=1)
    server.start()
    try:
        client = ResidentLocalControlClient(tmp_path/'state')
        caps = client.request(CONTROL_CAPABILITIES)
        assert caps['ok']
        assert {o['operation'] for o in caps['result']['operations']} == RESIDENT_LOCAL_CONTROL_OPERATIONS
        for op in (CONTROL_CAPABILITIES, CONTROL_AUTHORING_SEARCH, CONTROL_BLUEPRINT_PREFLIGHT):
            assert op in RESIDENT_LOCAL_CONTROL_READ_ONLY_OPERATIONS
        query = client.request(CONTROL_AUTHORING_SEARCH, {'spec_ids': ['vision.color_match'],
            'execution_context': 'canonical_live_product'})
        assert query['ok'] and query['result']['candidate_count'] == 1
        node = query['result']['candidates'][0]
        assert node['spec_id'] == 'vision.color_match'
        assert not query['result']['runtime_invoked']
        forged = client.request(CONTROL_AUTHORING_SEARCH, {'available_host_capabilities': ['input_executor']})
        assert not forged['ok']
        for input in (False, True):
            result = client.request(CONTROL_BLUEPRINT_PREFLIGHT, {'project_path': str(saved(tmp_path, input=input))})
            assert result['ok'] and result['result']['compile_ok']
            assert not result['result']['runtime_authorized']
        forged = client.request(CONTROL_BLUEPRINT_PREFLIGHT,
            {'project_path': str(saved(tmp_path)), 'operator_confirmed_real_input': True})
        assert not forged['ok']
        assert app.active_run_ids() == ()
    finally:
        server.close()


@pytest.mark.parametrize('argv,operation', [
    (['capabilities'], CONTROL_CAPABILITIES),
    (['provider-status'], 'goal_provider_status'),
    (['health-summary'], 'health_summary'),
    (['authoring-search', '--spec', 'vision.color_match'], CONTROL_AUTHORING_SEARCH),
    (['preflight-blueprint', 'saved.json'], CONTROL_BLUEPRINT_PREFLIGHT),
    (['window-target', 'profiles'], 'window_target_profiles'),
    (['window-target', 'candidates'], 'window_target_candidates'),
    (['window-target', 'lease', '--role', 'generic-window'], 'window_target_resolve_lease'),
])
def test_cli_is_thin_existing_control_client(monkeypatch, argv, operation):
    from test_hd12bc_resident_local_control_cli_product_surface import _run
    op, payload = _run(monkeypatch, argv)
    assert op == operation


def test_provider_status_distinguishes_unconfigured_and_invalid_registry(tmp_path, monkeypatch):
    from automation_studio.resident_request_inbox import ResidentRequestInbox
    inbox = ResidentRequestInbox.__new__(ResidentRequestInbox)
    inbox._provider_host = None
    inbox._project_root = tmp_path
    monkeypatch.delenv('AUTOMATION_STUDIO_GOAL_MODEL_PROVIDER_REGISTRY', raising=False)
    report = inbox.goal_provider_diagnostics()
    assert report['configuration_reason'] == 'GOAL_MODEL_PROVIDER_REGISTRY_NOT_CONFIGURED'
    assert not report['worker_started_by_query'] and report['started_count'] == 0
    invalid = tmp_path/'registry.json'
    invalid.write_text('{}', encoding='utf-8')
    monkeypatch.setenv('AUTOMATION_STUDIO_GOAL_MODEL_PROVIDER_REGISTRY', str(invalid))
    report = inbox.goal_provider_diagnostics()
    assert report['registry_blocked'] and report['registry_error']
    assert report['started_count'] == 0


def test_window_candidates_are_bounded_ephemeral_selection_not_binding(tmp_path):
    from automation_studio.product_window_target_binding import ProductWindowTargetAuthority, WindowTargetProfileRepository
    from test_product_window_target_binding_wb4 import _MutableWindowService
    from test_canonical_ocr_window_client_product import _window
    owner = ProductWindowTargetAuthority(window_service=_MutableWindowService([_window()]),
        repository=WindowTargetProfileRepository(tmp_path/'profiles.json'))
    before = owner.snapshot().to_dict()
    candidates = owner.list_candidate_windows(limit=1)
    assert len(candidates) == 1 and candidates[0]['hwnd'] == _window().hwnd
    assert owner.snapshot().to_dict() == before
    assert owner.current_lease() is None
