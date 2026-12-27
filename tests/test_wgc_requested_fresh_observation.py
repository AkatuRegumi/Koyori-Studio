"""Formal WGC/Observer/Resident owners with isolated SDK pixels; no Windows Live."""
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import threading
import time
from types import SimpleNamespace

import pytest

from automation_studio.explicit_wgc_readonly_product_bridge_v4242 import _FakeWgcFrame, _FakeWindowService
from automation_studio.wgc_window_capture import WgcWindowCaptureProvider, ExplicitWgcCaptureProfile
from automation_studio.runtime_plan.capture_contract import CaptureProviderTransientIdle
from automation_studio.resident_environment_context import ResidentEnvironmentContext
from automation_studio.unified_perception import ObserverRuntimeRegistry
from automation_studio.runtime_adapters import OCRBackendRegistry
from automation_studio.services.window_service import RectInfo
from tests.test_koyori_backend_bc3_ocr_unified_perception_adapter import _FakeOCRAdapter
from tests.test_cend_observation_source_ux import configured_product
from tests.test_runtime_resources_dialog import isolated_product_data

ROOT = Path(__file__).resolve().parents[1]
REGRESSION_META = {"tiers": ("focused",), "area": "wgc_requested_fresh_observation",
    "serial": True, "parallel_safe": False, "writes": ("tmp_path",)}


def sdk(*, width=8, height=6, fail=""):
    captures = []
    class Control:
        stopped = False
        def stop(self): self.stopped = True
        def is_finished(self): return self.stopped
        def wait(self):
            if fail == "teardown": raise RuntimeError("isolated session wait failed")
            assert self.stopped
    class Capture:
        def __init__(self, **kwargs):
            self.handlers, self.control = {}, Control()
            captures.append(self)
        def event(self, fn):
            self.handlers[fn.__name__] = fn
            return fn
        def emit(self, value=40):
            frame = _FakeWgcFrame(bytes([value, 50, 60]) * width * height, width, height)
            if len(captures) > 1 and fail == "old_time": frame.timespan -= 10_000_000
            if len(captures) > 1 and fail == "no_time": frame.timespan = 0
            if len(captures) > 1 and fail == "future_time": frame.timespan += 10_000_000
            self.handlers["on_frame_arrived"](frame, self.control)
        def start_free_threaded(self):
            if len(captures) > 1 and fail == "start": raise RuntimeError("isolated device lost")
            if not (len(captures) > 1 and fail == "no_frame"): self.emit()
            return self.control
    return SimpleNamespace(WindowsCapture=Capture), captures


@pytest.mark.parametrize("scenario", ("document", "static-menu"))
def test_request_fresh_sample_is_explicit_and_does_not_change_cruise_profile(scenario):
    module, captures = sdk()
    p = WgcWindowCaptureProvider(window_title=scenario,
        profile=ExplicitWgcCaptureProfile(enabled=True, allow_real_capture=True,
            first_frame_timeout_ms=100, max_frame_wait_ms=10),
        window_service=_FakeWindowService(scenario, width=8, height=6), windows_capture_module=module)
    try:
        a = p.capture_frame(frame_id=1)
        with pytest.raises(CaptureProviderTransientIdle) as idle: p.capture_frame(frame_id=2)
        assert idle.value.capture_health["status"] == "UNKNOWN"
        assert idle.value.capture_health["session_running"] is True
        assert len(captures) == 1 and not p.profile.require_fresh_frame
        b = p.capture_frame(frame_id=3, require_fresh_frame=True)
        assert a.data == b.data and len(captures) == 2
        assert captures[0].control.stopped
        assert b.metadata["capture_time_lower_bound"]
        assert b.metadata["capture_health"]["fresh_capture"] is True
        assert b.metadata["capture_health"]["visual_change"] == "UNKNOWN"
        assert b.metadata["sample_request_generation"] == 3
        assert b.metadata["system_relative_time_100ns"] > a.metadata["system_relative_time_100ns"]
        assert a.metadata["window_generation"] == b.metadata["window_generation"] == 1
        assert p.summary()["backend_generation"] == 1
        with pytest.raises(CaptureProviderTransientIdle): p.capture_frame(frame_id=4)
        assert len(captures) == 2 and not p.profile.require_fresh_frame
    finally: p.close()


@contextmanager
def resident(tmp_path, monkeypatch, scenario, *, fail="", initial_text=None, continuous=False):
    width, height = 80, 60
    text = initial_text if initial_text is not None else ("Document ready" if scenario == "document" else "Menu paused")
    module, captures = sdk(width=width, height=height, fail=fail)
    adapter = _FakeOCRAdapter(text=text)
    observer = ObserverRuntimeRegistry(ocr_backend_registry=OCRBackendRegistry([adapter]))
    with configured_product(tmp_path, 0, monkeypatch) as (bundle, unused_env, unused_owner, controller, operations):
        authority, windows = bundle[4], bundle[5]
        windows.windows[0] = replace(windows.windows[0], rect=RectInfo(0,0,width,height), client_rect=RectInfo(0,0,width,height))
        authority.resolve_active(reason="isolated static source")
        asset = json.loads((ROOT/'examples/koyori_primary_window_wgc_ocr_observation.blueprint_v2.json').read_text(encoding='utf-8'))
        for r in asset['resources']:
            if r['resource_type']=='capture_transport': r['value']['settings']={'first_frame_timeout_ms':100,'max_frame_wait_ms':10}
            if r['resource_type']=='observer_profile': r['value']['observers'][0]['params']['region']={'x':0,'y':0,'width':width,'height':height}
        path=tmp_path/'static-observation.blueprint_v2.json'
        path.write_text(json.dumps(asset),encoding='utf-8')
        from automation_studio.authoritative_visual_data_plane import SharedLatestFrameDataPlane
        from automation_studio.authoritative_visual_handoff import AuthoritativeVisualHandoffCoordinator
        plane=SharedLatestFrameDataPlane(slot_capacity_bytes=65536) if continuous else None
        handoff=AuthoritativeVisualHandoffCoordinator(data_plane=plane) if continuous else None
        if plane: plane.subscribe('isolated-viewer')
        env=ResidentEnvironmentContext(capture_window_service=windows, windows_capture_module=module, observer_registry=observer,
            visual_frame_publisher_factory=handoff.frame_data_plane_publisher_for_resident_session if handoff else None,
            window_target_lease_provider=authority.resolve_role_lease, window_target_lease_validator=authority.validate_runtime_lease,
            window_target_snapshot_provider=authority.snapshot)
        try:
            env.configure(mode='LOW_FREQUENCY', source_blueprint_path=path, low_frequency_interval_ms=60000)
            assert env._await_low_frequency_session_ready(timeout_s=3)
            deadline=time.monotonic()+3
            while not env.snapshot().observation_count:
                assert time.monotonic()<deadline
                time.sleep(.001)
            yield env, captures, text, adapter, windows, authority
        finally:
            env.close(); observer.close()
            if handoff: handoff.close()


@pytest.mark.parametrize("scenario", ("document", "static-menu"))
def test_resident_explicit_request_reaches_same_formal_wgc_observer_framebus(tmp_path, monkeypatch, scenario):
    with resident(tmp_path,monkeypatch,scenario) as (env,captures,text,adapter,windows,authority):
        original=deepcopy(env.snapshot().last_observation)
        assert original['text']['primary']['value']==text
        result=env.observe_fresh_once()
        assert result.ok and not result.scene_state.get('perception',{}).get('capture_idle'), result.to_dict()
        scene=result.scene_state
        assert scene['text']['primary']['value']==text
        before=original['perception']['frame_manifest']; after=scene['perception']['frame_manifest']
        assert after['captured_at_monotonic'] > before['captured_at_monotonic']
        assert after['frame_id'] != before['frame_id']
        assert all(before[k]==after[k] for k in ('materialization_id','source_generation','backend_generation','device_generation','window_generation'))
        assert scene['perception']['capture_health']['fresh_capture'] is True
        assert len(captures)==2 and captures[0].control.stopped
        runtime=env._session
        assert runtime.scene_source.capture_session.active_lease_count==0
        # Normal cruise still reports idle without another session or old OCR.
        with env._session_cycle_lock:
            idle=env._observe_runtime(runtime)
        assert idle['perception']['capture_idle'] and not idle.get('text')
        assert idle['perception']['capture_health']['status']=='UNKNOWN'
        assert len(captures)==2


@pytest.mark.parametrize("fail", ("start", "teardown", "no_frame", "old_time", "no_time", "future_time"))
def test_resample_failure_never_reuses_pixels_or_reports_fresh(tmp_path, monkeypatch, fail):
    with resident(tmp_path,monkeypatch,'document',fail=fail) as (env,captures,text,adapter,windows,authority):
        result=env.observe_fresh_once()
        assert not result.ok, result.to_dict()
        assert not result.scene_state.get('perception',{}).get('frame_manifest')
        assert len(captures) <= 2


def test_provider_stopped_is_not_idle_or_implicitly_resurrected():
    module,captures=sdk()
    p=WgcWindowCaptureProvider(window_title='stopped',
        profile=ExplicitWgcCaptureProfile(enabled=True,allow_real_capture=True,first_frame_timeout_ms=100,max_frame_wait_ms=10),
        window_service=_FakeWindowService('stopped',width=8,height=6),windows_capture_module=module)
    try:
        p.capture_frame(frame_id=1)
        captures[0].control.stopped=True
        with pytest.raises(RuntimeError,match='WGC_CAPTURE_SESSION_TERMINATED'):
            p.capture_frame(frame_id=2,require_fresh_frame=True)
        assert len(captures)==1
    finally: p.close()


@pytest.mark.parametrize('scenario', ('document', 'static-menu'))
def test_paired_visual_request_on_static_source_samples_same_frame_under_original_lease(tmp_path,monkeypatch,scenario):
    with resident(tmp_path,monkeypatch,scenario) as (env,captures,text,adapter,windows,authority):
        source=env._session.scene_source
        raw,detached=source.provider_with_detached_frame()
        scene=raw.get('scene_state',raw)
        assert not scene.get('perception',{}).get('capture_idle'),raw
        assert scene['text']['primary']['value']==text
        assert detached['payload'] and detached['frame_manifest']['frame_id']==scene['perception']['frame_manifest']['frame_id']
        assert detached['frame_manifest']['captured_at_monotonic']==scene['perception']['frame_manifest']['captured_at_monotonic']
        assert scene['perception']['capture_health']['fresh_capture']
        assert len(captures)==2 and captures[0].control.stopped
        assert source.capture_session.active_lease_count==0


def test_destroyed_target_rejects_before_new_sample(tmp_path, monkeypatch):
    with resident(tmp_path,monkeypatch,'document') as (env,captures,text,adapter,windows,authority):
        windows.windows.clear()
        result=env.observe_fresh_once()
        assert not result.ok and not result.scene_state
        assert len(captures)==1


def test_dynamic_continuous_owner_services_fresh_request_without_recreating_session(tmp_path,monkeypatch):
    with resident(tmp_path,monkeypatch,'static-menu',continuous=True) as (env,captures,text,adapter,windows,authority):
        runtime=env._session
        raw=runtime.capture_runtime.provider.provider
        session=runtime.scene_source.capture_session
        stop=threading.Event()
        def callbacks():
            completed=1
            while not stop.is_set():
                with raw._condition:
                    raw._condition.wait_for(lambda: raw._pending_request_generation>completed or stop.is_set(),timeout=.1)
                    request=raw._pending_request_generation
                if request>completed:
                    captures[0].emit(40+request%10)
                    completed=request
        worker=threading.Thread(target=callbacks)
        worker.start()
        try:
            session.request_continuous('isolated-viewer',fps=30,duration_s=2,
                admission_guard=lambda:{'admitted':True},on_revoke=lambda reason:None)
            result=env.observe_fresh_once()
            assert result.ok and result.scene_state.get('perception',{}).get('frame_manifest'),result.to_dict()
            assert len(captures)==1 and not raw.profile.require_fresh_frame
            assert session.continuous_snapshot()['unique_frames']>=1
            assert session.active_lease_count==0
        finally:
            session.stop_continuous('isolated-test-complete')
            stop.set()
            with raw._condition: raw._condition.notify_all()
            worker.join(2)
            assert not worker.is_alive()


@pytest.mark.parametrize('case,expected', [('verified','VERIFIED'),('rejected','REJECTED'),('unknown','EFFECT_UNKNOWN')])
def test_canonical_semantic_action_before_after_use_real_owner_samples(tmp_path,monkeypatch,case,expected):
    from automation_studio.blueprint_v2 import load_blueprint_v2,save_blueprint_v2
    from automation_studio.canonical_application_run_service import CanonicalApplicationRunRequest
    from automation_studio.action_effect_verification import terminal_receipt_truth
    from tests.test_s3_physical_text_blueprint import _services,_owner
    from tests.test_s2_text_live_blueprints import _TextBuffer
    with resident(tmp_path,monkeypatch,'document',initial_text='13579') as (env,captures,text,adapter,windows,authority):
        project=load_blueprint_v2(ROOT/'examples/s4_reviewed_text_skill/delete_left_once.blueprint_v2.json')
        project.settings.update(real_input=False,dry_run=True,real_perception=True)
        for r in project.resources:
            if r.resource_type=='output_transport': r.value.update(backend_id='dry_run',settings={})
            if r.resource_type=='window_binding':
                r.value.update(title_match={'mode':'exact','value':windows.windows[0].title},process_executable='')
            if r.resource_type=='observer_profile':
                r.value['observers'][0]['params']['region']={'x':0,'y':0,'width':80,'height':60}
        path=tmp_path/'canonical-skill.blueprint_v2.json'
        save_blueprint_v2(project,path)
        world=_TextBuffer(cursor=5 if case=='rejected' else 4)
        apply=world.apply
        def apply_and_observe(request):
            apply(request)
            adapter.text='' if case=='unknown' and world.keys else world.value
        world.apply=apply_and_observe
        # The ordinary P2 handoff yields Resident capture before Canonical owns
        # its run-scoped provider; never have two producers for the target.
        module=SimpleNamespace(WindowsCapture=type(captures[0]))
        env.enter_active_task()
        assert captures[0].control.stopped
        services=replace(_services(world),scene_state_provider=None,
            windows_capture_module=module,capture_window_service=windows,
            ocr_backend_registry=OCRBackendRegistry([adapter]),
            window_target_lease_provider=authority.resolve_role_lease,
            window_target_lease_validator=authority.validate_runtime_lease)
        owner=_owner(tmp_path)
        try:
            outcome=owner.run(CanonicalApplicationRunRequest(path,skip_wait=True),services=services)
            assert outcome.result is not None,outcome.receipt.to_dict()
            assert terminal_receipt_truth(outcome.receipt.to_dict())['effect_state']==expected, (outcome.result.error,outcome.result.goal_dispatch_results)
            assert world.keys==['backspace'], (outcome.result.error,outcome.result.goal_dispatch_results)
            assert outcome.receipt.standard_compiler and outcome.receipt.unique_runner
            clean=outcome.receipt.to_dict()['terminal_cleanup_receipt']
            assert clean['cleanup_complete'] and clean['terminal_input_release_confirmed']
            assert not outcome.result.strategy_memory_commit_receipts
            assert len(captures)>=3 and all(c.control.stopped for c in captures)
        finally: owner.close_task_journal()
