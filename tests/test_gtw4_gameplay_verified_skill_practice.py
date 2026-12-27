"""Standard Runner and real RGB observers; only native OS endpoints are recorded.

No injected SceneState, postcondition result, Runner, inbox or admission result.
This is deterministic product integration, not Windows gameplay acceptance.
"""
from dataclasses import replace
from types import SimpleNamespace
import threading
import time
import uuid
import json

import pytest

from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2, BlueprintV2Node, BlueprintV2Edge
from automation_studio.blueprint_v2.models import BlueprintV2Resource
from automation_studio.blueprint_runtime_product import RuntimeServiceBundle
from automation_studio.canonical_application_run_service import CanonicalApplicationRunRequest
from automation_studio.gameplay_teaching_blueprint_candidate import GameplayTeachingBlueprintCandidate, TeachingCandidateBindings
from automation_studio.external_bounded_input import InputExecutionPolicy
from automation_studio.guided_teaching_product_postcondition_verification import GuidedTeachingProductPostconditionVerifier
from automation_studio.learned_behavior_library import LearnedBehaviorLibraryRepository
from automation_studio.learned_capability_registry import LearnedCapabilityRegistryRepository, LearnedCapabilityRegistryQuery
from automation_studio.nodes.builtin import default_registry
from automation_studio.product_window_target_binding import ProductWindowTargetAuthority
from automation_studio.resident_application_host import ResidentApplicationHost
from automation_studio.resident_environment_context import ResidentEnvironmentContext
from automation_studio.resident_request_inbox import ResidentRequestInbox
from automation_studio.reviewed_learned_capability_admission import ReviewedLearnedCapabilityAdmissionService
from automation_studio.runtime_plan.headless_screen_capture import ScreenMssHeadlessCaptureProvider
from automation_studio.services.input_service import InputBackend, InputService, InputResult
from automation_studio.services.window_service import RectInfo
from automation_studio.verified_gameplay_skill_binding import VerifiedGameplaySkillBindingService
from tests.test_gtw1_gameplay_replay_timeline import _recorded_project, qapp
from tests.test_gtw3_gameplay_teaching_blueprint_candidate import resource_seed, saved_teaching
from tests.test_product_window_target_binding_wb2 import _MutableWindowService, _window

REGRESSION_META = {"tiers": ("focused",), "area": "gameplay_skill_practice", "serial": True,
    "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True}


class NativeEndpoints(InputService):
    def __init__(self):
        super().__init__()
        self.effect = self.no_effect = False
        self.requests = []
        self.entered = threading.Event()
        self.continue_input = None
        orig_backends = dict(self._backends)
        self._backends = {'dry_run': self._backends['dry_run']}
        owner = self
        for backend_id, orig in orig_backends.items():
            if backend_id == 'dry_run':
                continue
            class _Backend(InputBackend):
                name = backend_id
                def execute(self, request):
                    return owner._native_execute(request)
            backend = _Backend()
            if hasattr(orig, 'preflight_transport_settings'):
                backend.preflight_transport_settings = orig.preflight_transport_settings
            self.register_backend(backend)

    def __enter__(self): return self
    def __exit__(self, *_): pass

    def grab(self, monitor):
        w, h = monitor['width'], monitor['height']
        # Both formal observers evaluate actual pixels. No scene/result is supplied.
        colors = [(50, 30, 10, 255)] * (w*h)
        if self.effect:
            colors[w*h//2:] = [(110, 90, 70, 255)] * (w*h-w*h//2)
        return SimpleNamespace(width=w, height=h, bgra=b''.join(bytes(c) for c in colors))

    def _native_execute(self, request):
        self.requests.append(request.to_dict())
        self.entered.set()
        if self.continue_input is not None:
            assert self.continue_input.wait(3)
        if not self.no_effect: self.effect = True
        return InputResult(ok=True, action=request.action, backend=request.backend, key=request.key,
            hwnd=request.hwnd, window_title=request.window_title, dry_run=False, safety_confirmed=True,
            real_input_enabled=True, background=True, requires_foreground=False, metadata=dict(request.metadata or {}))


class EndpointHost(ResidentApplicationHost):
    """Supply recorded native ports; submit/run/control remain normal product code."""
    def submit(self, request, **kwargs):
        kwargs.setdefault('services', self.native_services)
        return super().submit(request, **kwargs)


@pytest.fixture(params=[0, 1])
def practice(tmp_path, request):
    family = request.param
    size = ((24, 18), (32, 20))[family]
    dataset = _recorded_project(tmp_path)
    replay, seq, records = saved_teaching(dataset['store'].root, sequence=family)
    seed_path = tmp_path / 'resources.json'
    trigger, result, action, key = resource_seed(seed_path, family)
    project = load_blueprint_v2(seed_path)
    next(r for r in project.resources if r.resource_type == 'observer_profile').value['scope'] = {
        'environment_contract_id': 'environment.practice.canvas.' + str(family)}
    transport = next(r for r in project.resources if r.resource_type == 'capture_transport')
    transport.value['provider_id'] = 'mss_window_client'
    capture = next(r for r in project.resources if r.resource_type == 'capture_source')
    capture.value['roi'] = dict(x=0, y=0, width=1, height=1)  # Normalized whole client; no coordinate action.
    project.resources.extend([
        BlueprintV2Resource('output', 'output_transport', value={'schema': 'output_transport_resource_v0_1',
            'transport_id': 'output', 'backend_id': 'targeted_win32_message', 'enabled': True, 'fallback_policy': 'none'}),
        BlueprintV2Resource('policy', 'input_execution_policy', value=InputExecutionPolicy(
            policy_id='policy', mode='', backend='', window_binding_id='', target_role='primary', allowed_actions=(action,),
            max_dispatches=1, max_total_duration_ms=5000, max_press_ms=100).to_dict()),
    ])
    for r in project.resources[-2:]:
        project.nodes.append(BlueprintV2Node('res_' + r.id, 'resource.' + r.resource_type, params={'resource_id': r.id}))
    save_blueprint_v2(project, seed_path)
    candidate = GameplayTeachingBlueprintCandidate(replay.store.root, replay.project.project_id, seq.sequence_id)
    candidate.select_resources(seed_path)
    b = TeachingCandidateBindings(*(r.record_id for r in records), trigger_path=trigger,
        verification_path=result, semantic_action=action, timing='immediate', press_ms=30,
        targetless_confirmed=True, human_confirmed=True)
    path = tmp_path / 'candidate.json'
    assert candidate.build(b, target_path=path) == 'COMPILE_OK', candidate.gaps
    candidate.save(path)
    reviewed = candidate.save_for_practice(tmp_path / 'reviewed.json', capability_id='capability.practice.' + action,
        display_name='Reviewed ' + action)
    window = replace(_window(301+family, title='Independent canvas ' + str(family), class_name='View' + str(family),
        executable='C:\\Apps\\source' + str(family) + '.exe', pid=3001+family), client_rect=RectInfo(8, 13, 8+size[0], 13+size[1]))
    windows = _MutableWindowService([window])
    authority = ProductWindowTargetAuthority(window_service=windows)
    authority.bind_selected_window(window, profile_id='window.target.practice.' + str(family))
    native = NativeEndpoints()
    provider = ScreenMssHeadlessCaptureProvider()
    provider._mss_module = SimpleNamespace(mss=lambda: native)
    environment = ResidentEnvironmentContext(capture_window_service=windows, mss_capture_provider=provider,
        window_target_lease_provider=authority.resolve_role_lease, window_target_lease_validator=authority.validate_runtime_lease,
        window_target_snapshot_provider=authority.snapshot)
    host = EndpointHost(environment_context=environment, window_target_authority=authority,
        journal_path=tmp_path/'journal.json', unresolved_work_path=tmp_path/'unfinished.json')
    host.native_services = RuntimeServiceBundle(capture_window_service=windows, mss_capture_provider=provider,
        input_window_service=windows, input_service=native)
    host.configure_environment_observation(mode='ON_DEMAND', source_blueprint_path=reviewed.saved_path)
    inbox = ResidentRequestInbox(host, project_root=tmp_path)
    library = LearnedBehaviorLibraryRepository(tmp_path / 'library')
    admission = ReviewedLearnedCapabilityAdmissionService(library_repository=library)
    verifier = GuidedTeachingProductPostconditionVerifier(host)
    service = VerifiedGameplaySkillBindingService(project_root=tmp_path, repository_root=tmp_path/'reviews',
        node_registry=default_registry(), body_vocabulary_service=None, gameplay_io_profile_service=None,
        request_inbox=inbox, resident_host=host, postcondition_verifier=verifier.verify, admission_service=admission)
    yield SimpleNamespace(candidate=reviewed, service=service, host=host, library=library, native=native,
        seed=seed_path, replay=replay, records=records, authority=authority, key=key, tmp=tmp_path)
    host.shutdown(timeout=3); replay.close()


def verify(p, **overrides):
    kwargs = dict(blueprint_path=p.candidate.saved_path, expected_blueprint_sha256=p.candidate.saved_sha256,
        expected_target=p.host.window_target_snapshot(), operator_confirmed_real_input=True,
        requested_run_id='practice.' + uuid.uuid4().hex)
    kwargs.update(overrides)
    return p.service.verify_teaching_candidate(**kwargs)


def test_real_runner_rgb_observers_exact_receipt_human_review_library_reload(practice):
    p = practice
    result = verify(p)
    assert result['ok'], result
    c = result['candidate']
    assert c['status'] == 'VERIFIED_PENDING_REVIEW'
    assert not p.library.load().state.get('entries', [])
    assert p.native.requests[0]['key'] == p.key
    assert p.native.requests[0]['hwnd'] == p.authority.current_lease().resolved_hwnd
    receipt = p.host.revalidate_terminal_evidence(c['run']['run_id'], expected_receipt=c['canonical_owner_receipt'])
    assert receipt['runner_started'] and receipt['unique_runner'] and receipt['standard_compiler']
    assert receipt['terminal_cleanup_receipt']['terminal_input_release_confirmed'] is True
    assert c['postcondition_verification']['causal_verification']['outcome'] == 'CONFIRMED'
    approved = p.service.approve_and_admit(candidate_id=c['candidate_id'], expected_candidate_hash=c['candidate_hash'])
    assert approved['admission']['learned_capability_admitted']
    assert p.service.approve_and_admit(candidate_id=c['candidate_id'], expected_candidate_hash=c['candidate_hash'])['idempotent']
    library = LearnedBehaviorLibraryRepository(p.library.root)
    assert len(library.load().state['entries']) == 1
    # Real installed Registry membership and exact Library byte revalidation.
    registry = LearnedCapabilityRegistryRepository(library.root, library_repository=library)
    snapshot = registry.query(LearnedCapabilityRegistryQuery.create('gtw4.reload'))
    assert snapshot.matches, snapshot
    entry = snapshot.matches[0].entry
    installed_path = registry.resolve_exact_entry(entry, expected_registry_revision=snapshot.registry_revision,
        expected_root=registry.root)
    assert installed_path.read_bytes() == p.candidate.saved_path.read_bytes()
    p.native.effect = False
    rerun = p.host.run(CanonicalApplicationRunRequest(installed_path, execution_mode='live_auto',
        operator_confirmed_real_input=True, run_timeout_ms=10000), services=p.host.native_services)
    assert rerun.receipt.ok and rerun.receipt.unique_runner, rerun


@pytest.mark.parametrize('defect', ['permission', 'target', 'already_true', 'no_effect', 'resource', 'teaching'])
def test_failure_never_admits_or_uses_unreviewed_bindings(practice, defect):
    p = practice
    options = {}
    if defect == 'permission': options['operator_confirmed_real_input'] = False
    if defect == 'target':
        options['expected_target'] = p.host.window_target_snapshot()
        p.authority.invalidate_runtime_continuity(reason='native_window_destroyed', block_resolution=True)
    if defect == 'already_true': p.native.effect = True
    if defect == 'no_effect': p.native.no_effect = True
    if defect == 'resource':
        seed = load_blueprint_v2(p.seed); seed.resources[-1].value['max_dispatches'] = 2; save_blueprint_v2(seed, p.seed)
    if defect == 'teaching':
        p.replay.save_gameplay_teaching(replace(p.records[0], description='unreviewed change'),
            expected_revision=p.replay.project.revision, expected_project_hash=p.replay.project.project_hash, expected_record_revision=1)
    try:
        result = verify(p, **options)
        assert result['ok'] is False, result
        assert not result.get('candidate_created')
    except ValueError:
        assert defect in {'permission', 'target', 'resource', 'teaching'}
    assert not p.service.list_candidates()['candidates']
    assert not p.library.load().state.get('entries', [])
    if defect in {'permission', 'target', 'resource', 'teaching'}: assert not p.native.requests


def test_exact_cancellation_and_cleanup_no_admission(practice):
    p = practice
    p.native.continue_input = threading.Event()
    run_id = 'practice.cancel.' + uuid.uuid4().hex
    result = {}
    worker = threading.Thread(target=lambda: result.update(verify(p, requested_run_id=run_id)))
    worker.start()
    assert p.native.entered.wait(3)
    assert p.host.health().active_run_id == run_id
    assert p.host.command(run_id, 'cancel', reason='explicit human cancellation').accepted
    p.native.continue_input.set()
    worker.join(5)
    assert not worker.is_alive() and result['ok'] is False
    receipt = p.host.revalidate_terminal_evidence(run_id)
    assert receipt['terminal_control']['cancel_requested']
    assert receipt['terminal_cleanup_receipt']['terminal_input_release_confirmed']
    assert not p.service.list_candidates()['candidates']


@pytest.mark.parametrize('drift', ['teaching', 'blueprint', 'resource', 'restart', 'write_failure'])
def test_review_reproves_source_and_owner_write_failure_never_reports_membership(practice, drift, monkeypatch):
    p = practice
    result = verify(p)
    assert result['ok'], result
    c = result['candidate']
    if drift == 'teaching':
        p.replay.save_gameplay_teaching(replace(p.records[0], description='changed after execution'),
            expected_revision=p.replay.project.revision, expected_project_hash=p.replay.project.project_hash, expected_record_revision=1)
    if drift == 'resource':
        project = load_blueprint_v2(p.seed); project.resources[-1].value['max_dispatches'] = 2; save_blueprint_v2(project, p.seed)
    if drift == 'blueprint':
        project = load_blueprint_v2(p.candidate.saved_path); project.name = 'unreviewed revision'; save_blueprint_v2(project, p.candidate.saved_path)
    if drift == 'restart':
        replacement = ResidentApplicationHost()
        monkeypatch.setattr(p.service, '_host', replacement)
    if drift == 'write_failure':
        def failed_write(*_, **__): raise OSError('recorded durable write failure')
        monkeypatch.setattr(p.library, 'register_manifest_assets', failed_write)
    try:
        with pytest.raises((ValueError, OSError)):
            p.service.approve_and_admit(candidate_id=c['candidate_id'], expected_candidate_hash=c['candidate_hash'])
        assert p.service.candidate(c['candidate_id'])['status'] == 'VERIFIED_PENDING_REVIEW'
        assert not p.library.load().state.get('entries', [])
    finally:
        if drift == 'restart': replacement.shutdown()


def test_hash_is_not_review_or_runtime_authority_and_other_observer_source_rejected(practice):
    from automation_studio.gameplay_teaching_blueprint_candidate import KEY, _graph_identity
    p = practice
    # A self-consistent user hash cannot relabel a changed action binding.
    project = load_blueprint_v2(p.candidate.saved_path)
    next(n for n in project.nodes if n.id == 'gtw_action').params['press_ms'] = 95
    project.meta[KEY]['graph_sha256'] = _graph_identity(project)
    save_blueprint_v2(project, p.candidate.saved_path)
    candidate = GameplayTeachingBlueprintCandidate.open(p.candidate.saved_path)
    assert candidate.state == 'COMPILE_OK'  # Compilation is only structural truth.
    with pytest.raises(ValueError, match='结构与人工教学绑定'):
        candidate.practice_facts()
    assert not p.native.requests


def test_current_observation_configuration_must_be_exact_reviewed_source(practice):
    p = practice
    p.host.configure_environment_observation(mode='ON_DEMAND', source_blueprint_path=p.seed)
    with pytest.raises(ValueError, match='OBSERVATION_SOURCE_MISMATCH'):
        verify(p)
    assert not p.native.requests and not p.library.load().state.get('entries', [])


@pytest.mark.parametrize('context', ['compatible', 'foreign', 'revision'])
def test_project_resource_permission_matches_exact_authorized_profile(practice, context):
    from automation_studio.koyori_project_home import KoyoriProjectHomeStore
    from automation_studio.koyori_project_asset_adoption import adopt_window_target_profile
    from automation_studio.product_window_target_binding import WindowTargetProfile
    from automation_studio.window_target_profile_repository import WindowTargetProfileRepository
    p = practice
    project = KoyoriProjectHomeStore(p.tmp/'home').create_project(p.tmp/'resource-project', display_name='Explicit resource owner')
    profile = WindowTargetProfile.from_dict(p.host.window_target_snapshot()['active_profile'])
    if context == 'foreign': profile = replace(profile, profile_id='foreign-window', content_hash='')
    if context == 'revision': profile = profile.with_revision(profile.profile_revision + 1)
    profile = WindowTargetProfile.from_dict(profile.to_dict())
    repo = WindowTargetProfileRepository(p.tmp/'project-profiles.json')
    repo.compare_and_swap({'revision': 1, 'profiles': [profile.to_dict()]}, expected_revision=0)
    adopt_window_target_profile(project.manifest_path, profile.to_dict(), repository_path=repo.path)
    if context == 'compatible':
        assert verify(p, project_manifest_path=str(project.manifest_path))['ok']
    else:
        with pytest.raises(ValueError, match='PROJECT_TARGET_INCOMPATIBLE'):
            verify(p, project_manifest_path=str(project.manifest_path))
        assert not p.native.requests


def test_authenticated_control_and_existing_qt_candidate_ui_to_real_library(practice, qapp, monkeypatch):
    from automation_studio.resident_local_control import ResidentLocalControlServer
    from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
    from automation_studio.ui_qt.replay_review_workbench import ProjectReplayReviewWidget
    from PySide6.QtWidgets import QMessageBox
    p = practice
    server = ResidentLocalControlServer(p.host, p.service._inbox, state_dir=p.tmp/'control', started_at_ms=1,
        request_process_stop=lambda _: None, verified_gameplay_skill_binding_service=p.service,
        learned_capability_registry_repository=LearnedCapabilityRegistryRepository(p.library.root, library_repository=p.library))
    server.start()
    controller = KoyoriDesktopShellController(project_root=p.tmp, state_dir=p.tmp/'control', control_timeout_s=2)
    panel = ProjectReplayReviewWidget(lambda: None, practice_controller=controller)
    panel.set_active(True); panel.open_saved_sequence(p.replay.store.root, p.candidate.evidence['sequence_id'])
    editor = panel.teaching_editor.candidate_editor
    editor.candidate = GameplayTeachingBlueprintCandidate.open(p.candidate.saved_path)
    editor.target_path = p.candidate.saved_path
    editor._fill()
    original = p.candidate.saved_path.read_bytes()
    assert editor.verify_button.isEnabled()
    monkeypatch.setattr(QMessageBox, 'question', lambda *_: QMessageBox.No)
    editor.verify_candidate()
    assert not p.native.requests and editor._practice_worker is None
    monkeypatch.setattr(QMessageBox, 'question', lambda *_: QMessageBox.Yes)
    try:
        editor.configure_practice_observation()
        editor.verify_candidate()
        deadline = time.monotonic() + 6
        while editor._practice_worker and time.monotonic() < deadline:
            qapp.processEvents(); time.sleep(.01)
        assert editor._practice_worker is None, editor.practice_status.text()
        assert editor.practice_result['ok'], editor.practice_result
        assert editor.admit_button.isEnabled()
        assert not p.library.load().state.get('entries', [])
        editor.approve_practice()
        while editor._practice_worker and time.monotonic() < deadline:
            qapp.processEvents(); time.sleep(.01)
        assert p.library.load().state['entries'], editor.practice_status.text()
        assert '正式技能库' in editor.practice_status.text()
        from automation_studio.gameplay_trial_workbench import project_installed_capability_choices
        choices = project_installed_capability_choices(controller.learned_capability_catalog())
        assert choices['choice_count'] == 1 and choices['choices'][0]['capability_id'] == p.candidate.practice_facts()['capability_id']
        assert choices['choices'][0]['admission_state'] == 'approved'
        assert p.candidate.saved_path.read_bytes() == original
    finally:
        panel.set_active(False); panel.close(); server.close()


def test_ui_cannot_silently_repin_changed_file_under_old_human_review(practice, qapp, monkeypatch):
    from automation_studio.ui_qt.replay_review_workbench import ProjectReplayReviewWidget
    from PySide6.QtWidgets import QMessageBox
    p = practice
    panel = ProjectReplayReviewWidget(lambda: None, practice_controller=SimpleNamespace())
    editor = panel.teaching_editor.candidate_editor
    editor.candidate = p.candidate
    editor.target_path = p.candidate.saved_path
    editor._fill()
    project = load_blueprint_v2(p.candidate.saved_path)
    project.name = 'Changed on disk after review'
    save_blueprint_v2(project, p.candidate.saved_path)
    monkeypatch.setattr(QMessageBox, 'question', lambda *_: pytest.fail('Changed source must be rejected before asking permission'))
    editor.verify_candidate()
    assert '重新打开审核' in editor.practice_status.text()
    assert not p.native.requests and editor._practice_worker is None
    with pytest.raises(ValueError, match='重新打开审核'):
        p.candidate.save_for_practice(p.tmp/'other.json', capability_id='capability.other', display_name='Other')
    panel.close()


def test_cross_drive_dataset_locator_reopens_without_copy_or_mutation(practice, monkeypatch):
    import automation_studio.gameplay_teaching_blueprint_candidate as module
    p = practice
    original = module.os.path.relpath
    before = p.replay.store.path.read_bytes()
    def different_drive(source, directory):
        if str(source) == str(p.candidate.dataset_root):
            raise ValueError("path is on a different Windows mount")
        return original(source, directory)
    monkeypatch.setattr(module.os.path, 'relpath', different_drive)
    path = p.tmp/'explicit-export.json'
    exported = p.candidate.save_for_practice(path, capability_id='capability.cross_drive', display_name='Cross drive')
    assert load_blueprint_v2(path).meta[module.KEY]['dataset_location'] == str(p.candidate.dataset_root)
    assert GameplayTeachingBlueprintCandidate.open(path).practice_facts()['evidence'] == p.candidate.evidence
    assert p.replay.store.path.read_bytes() == before
    assert exported.saved_path == path and not p.native.requests
