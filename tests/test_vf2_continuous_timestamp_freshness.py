"""Recorded WGC SDK boundary, real canonical capture/shared plane/codec/Store.

No real Windows FPS or three-minute acceptance is asserted here.
"""
from dataclasses import replace
import json
import time
from types import SimpleNamespace

import pytest

from automation_studio.authoritative_visual_data_plane import SharedLatestFrameDataPlane
from automation_studio.authoritative_visual_handoff import AuthoritativeVisualHandoffCoordinator
from automation_studio.authoritative_visual_live_client import AuthoritativeVisualLiveClient
from automation_studio.authoritative_visual_recording import inspect_recording_location
from automation_studio.authoritative_video_recording import AuthoritativeVideoRecording
from automation_studio.gameplay_video import read_index, video_assets
from automation_studio.product_window_target_binding import ProductWindowTargetAuthority
from automation_studio.resident_application_host import ResidentApplicationHost
from automation_studio.resident_environment_context import ResidentEnvironmentContext
from automation_studio.resident_local_control import ResidentLocalControlServer
from automation_studio.resident_request_inbox import ResidentRequestInbox
from automation_studio.replay_review_workbench import ReplayReviewSession
from automation_studio.services.window_service import RectInfo
from automation_studio.window_target_profile_repository import WindowTargetProfileRepository
from automation_studio.explicit_wgc_window_capture_product_v4244 import _FakeWindowsCaptureModule
from tests.test_gtw11_windows_live_target_recovery import _GameplayController
from tests.test_product_window_target_binding_wb2 import _MutableWindowService, _window, _target_role_payload
from tests.test_v4_497_0_gameplay_io_profile_selection_diagnostics import _service
from tests.test_vf1_continuous_visual_capture import capture_owner, wait_until
from tests.test_vf2_authorized_video_recording import options, fresh_anchor

REGRESSION_META = {"tiers": ("focused",), "area": "authorized_video", "serial": True,
    "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True}


@pytest.fixture(params=[(48,32),(36,44)])
def wgc_resident(tmp_path, request):
    width,height = request.param
    index = 1 if width == 48 else 2
    selected = replace(_window(301*index, title=f"Independent canvas {index}", class_name=f"Canvas{index}",
        executable=rf"C:\Apps\canvas{index}.exe", pid=3001*index),
        rect=RectInfo(8,13,8+width,13+height), client_rect=RectInfo(8,13,8+width,13+height), dpi=96)
    windows = _MutableWindowService([selected])
    authority = ProductWindowTargetAuthority(window_service=windows,
        repository=WindowTargetProfileRepository(tmp_path / "profiles.json"))
    plane = SharedLatestFrameDataPlane(slot_capacity_bytes=32768)
    handoff = AuthoritativeVisualHandoffCoordinator(data_plane=plane)
    sdk = _FakeWindowsCaptureModule(bytes((37,89,173))*width*height,width,height)
    env = ResidentEnvironmentContext(capture_window_service=windows, windows_capture_module=sdk,
        window_target_lease_provider=authority.resolve_role_lease,
        window_target_lease_validator=authority.validate_runtime_lease, window_target_snapshot_provider=authority.snapshot)
    host = ResidentApplicationHost(environment_context=env, window_target_authority=authority,
        authoritative_visual_handoff=handoff, journal_path=tmp_path/"journal.json", unresolved_work_path=tmp_path/"unfinished.json")
    server = ResidentLocalControlServer(host,ResidentRequestInbox(host,project_root=tmp_path),
        state_dir=tmp_path/"state",request_process_stop=lambda _:None,started_at_ms=1,gameplay_io_profile_service=_service(tmp_path))
    server.start()
    controller = _GameplayController(project_root=tmp_path,state_dir=tmp_path/"state",control_timeout_s=2)
    payload = _target_role_payload()
    params = next(n for n in payload['nodes'] if n['id']=='scene_source')['params']
    params['perception_profile']['capture_backend'].update(schema_version='explicit_wgc_window_capture_profile_v0_1',provider_id='wgc_window')
    params['perception_profile'].update(observers=[],observation_mode='frame_probe_only')
    path=tmp_path/'source.blueprint_v2.json'; path.write_text(json.dumps(payload),encoding='utf-8')
    controller.bind_window_target_selected(hwnd=selected.hwnd)
    host.set_continuous_visual_admission_provider(lambda:{'admitted':True})
    env.configure(mode='LOW_FREQUENCY',source_blueprint_path=path,low_frequency_interval_ms=250)
    wait_until(lambda:env.snapshot().observation_count>=1)
    yield SimpleNamespace(env=env,host=host,controller=controller,plane=plane,handoff=handoff,windows=windows)
    server.close(); host.shutdown(timeout=2)


@pytest.mark.parametrize('pause', ['same_tick_new_sequence','cached_frame_loading'])
def test_wgc_original_timestamp_survives_adapter_and_idle_recovers_h264_replay(wgc_resident,tmp_path,monkeypatch,pause):
    f=wgc_resident
    session=f.env._capture_session_for_runtime(f.env._session)
    adapter=session._capture_provider.__self__; native=adapter.provider
    original=native.capture_frame
    state={'hold':False,'stamp':None,'sequence':None}
    def recorded_provider(**kwargs):
        frame=original(**kwargs)
        if not state['hold']: return frame
        metadata={
            **frame.metadata,
            'captured_at_monotonic':state['stamp'],
            'source_frame_captured_at_monotonic':state['stamp'],
        }
        if pause=='cached_frame_loading': metadata['source_sequence']=state['sequence']
        return replace(frame,captured_at_monotonic=state['stamp'],metadata=metadata)
    # Only the native provider return boundary is recorded. All typed conversion,
    # admission, FrameBus, projection and Recorder behavior is the product code.
    monkeypatch.setattr(native,'capture_frame',recorded_provider)
    client=AuthoritativeVisualLiveClient(f.controller); client.start()
    target=f.controller.window_target_status(); anchor=fresh_anchor(client,target)
    root=tmp_path/'explicit-dataset'
    job=AuthoritativeVideoRecording(root,controller=f.controller,target=target,anchor=anchor,
        location=inspect_recording_location(root),options=options(segment_s=1))
    try:
        wait_until(lambda:job.snapshot()['written_frames']>=6 or job.snapshot()['done'])
        assert job.snapshot()['state']=='RECORDING',job.snapshot()
        with session._capture_condition:
            manifest=session.bus.latest().manifest()
            assert manifest['captured_at_monotonic']==float(manifest['metadata']['source_frame_captured_at_monotonic'])
            assert manifest['continuous_visual'] and manifest['backend_id']=='wgc_window'
            state.update(hold=True,stamp=session._continuous_seen_timestamp,sequence=session._continuous_seen_sequence)
            before=session.continuous_snapshot(); publication=f.handoff.snapshot()['publication_sequence']
        wait_until(lambda:session.continuous_snapshot()['idle_count']>before['idle_count'])
        if pause=='cached_frame_loading':
            # Cross the existing 2s perception wait without a fake clock. The
            # already-defined idle SceneState has no image, detections or target.
            scene=f.env._session.scene_source
            wait_until(lambda:scene.last_cycle.get('capture_idle') is True,timeout=2.7)
            assert scene.last_cycle['lease_acquire_count_this_cycle']==0
            assert not scene.last_scene_state['perception']['frame_manifest']
            assert not scene.last_scene_state['perception']['action_target_admissible']
        else: time.sleep(.12)
        with session._capture_condition:
            idle=session.continuous_snapshot(); anomaly=idle['first_timestamp_anomaly']
            assert idle['active'] and not idle['first_terminal_cause']
            assert idle['unique_frames']==before['unique_frames']
            assert f.handoff.snapshot()['publication_sequence']==publication
            assert anomaly['reason']=='CONTINUOUS_VISUAL_TIMESTAMP_NOT_NEW' and anomaly['non_new']
            assert anomaly['provider_capture_timestamp']==state['stamp']==anomaly['normalized_capture_timestamp']
            if pause=='same_tick_new_sequence': assert anomaly['source_sequence']>anomaly['previous_source_sequence']
            state['hold']=False
        assert job.snapshot()['state']=='RECORDING',job.snapshot()
        reads=job.snapshot()['successful_reads']
        wait_until(lambda:job.snapshot()['successful_reads']>=reads+6 or job.snapshot()['done'])
        assert job.snapshot()['state']=='RECORDING',job.snapshot()
        assert session.continuous_snapshot()['first_timestamp_anomaly']==anomaly
        job.stop_and_save(target=f.controller.window_target_status()); wait_until(lambda:job.snapshot()['done'],timeout=8)
        saved=job.snapshot(); assert saved['state']=='SAVED',saved
        asset=video_assets(job.store.load())[0]
        rows=read_index(root/asset['index_path'],frame_count=asset['frame_count'])
        assert all(b[0]>a[0] and b[1]>a[1] for a,b in zip(rows,rows[1:]))
        assert len({r[2] for r in rows})==len(rows)
        assert all(not(state['stamp']<=r[1]<=state['stamp']+.000001) for r in rows[6:])
        if pause=='cached_frame_loading': assert max(b[0]-a[0] for a,b in zip(rows,rows[1:]))>2_000_000
        replay=ReplayReviewSession(root)
        try:
            for index in (0,len(rows)-1,len(rows)//2):
                replay.seek_index(index); assert replay.current_image_bytes()[:2]==b'BM'
        finally:replay.close()
        assert f.windows.foreground_calls==0 and not f.env.continuous_visual_snapshot()['active']
    finally:job.abort('test cleanup'); job._worker.join(6); client.stop()


@pytest.mark.parametrize('fault,code',[
    ('backward','TIMESTAMP_REGRESSED'),('future','TIMESTAMP_CLOCK_MISMATCH'),
    ('nan','TIMESTAMP_INVALID'),('missing','TIMESTAMP_INVALID'),
    ('sequence_backward','SOURCE_SEQUENCE_REGRESSED'),('sequence_missing','SOURCE_SEQUENCE_MISSING'),
    ('sequence_retimed','SOURCE_SEQUENCE_TIMESTAMP_MISMATCH'),('fields','TIMESTAMP_FIELDS_MISMATCH'),
])
def test_invalid_provider_time_or_sequence_remains_terminal(capture_owner,monkeypatch,fault,code):
    session,producer,handoff=capture_owner
    original=producer.__call__; state={'fault':False,'sequence':0,'stamp':None}
    def provider(**kwargs):
        frame=original(**kwargs); metadata=dict(frame.metadata)
        metadata.pop('captured_at_monotonic'); sequence=producer.calls
        stamp=time.monotonic()
        if state['fault']:
            if fault=='backward':stamp=state['stamp']-.03
            if fault=='future':stamp=time.monotonic()+60
            if fault=='nan':stamp=float('nan')
            if fault=='missing':stamp=0.
            if fault=='sequence_backward':sequence=state['sequence']-1
            if fault=='sequence_retimed':sequence=state['sequence']
            if fault=='fields':metadata['source_frame_captured_at_monotonic']=stamp+1
        if not(state['fault'] and fault=='sequence_missing'):metadata['source_sequence']=sequence
        return replace(frame,captured_at_monotonic=stamp,metadata=metadata)
    session._capture_provider=provider
    session.request_continuous('video',fps=30,duration_s=10,admission_guard=lambda:{'admitted':True})
    wait_until(lambda:session.continuous_snapshot()['unique_frames']>=3)
    with session._capture_condition:
        state.update(fault=True,sequence=session._continuous_seen_sequence,stamp=session._continuous_seen_timestamp)
        count=handoff.snapshot()['publication_sequence']
    wait_until(lambda:not session.continuous_snapshot()['worker_alive'])
    ended=session.continuous_snapshot(); assert ended['reason']=='CONTINUOUS_VISUAL_'+code,ended
    assert handoff.snapshot()['publication_sequence']==count and not ended['active']
    facts=ended['first_terminal_cause']['capture_event']['capture_timestamp_facts']
    assert facts['previous_provider_timestamp']==state['stamp']
    assert ended['first_timestamp_anomaly']['reason']==ended['reason']
    json.dumps(ended,allow_nan=False)  # bad floats cannot poison recovery diagnostics
    assert producer.max_active==1


def test_sustained_non_new_frames_hit_owner_deadline_without_fake_publications(capture_owner):
    session,producer,handoff=capture_owner
    session.request_continuous('video',fps=30,duration_s=10,admission_guard=lambda:{'admitted':True})
    wait_until(lambda:session.continuous_snapshot()['unique_frames']>=3)
    with session._capture_condition:
        producer.timestamp=session._continuous_seen_timestamp; producer.same_timestamp=True
        start=time.monotonic(); count=handoff.snapshot()['publication_sequence']; before=session.continuous_snapshot()
    event,lease,reason=session.capture_and_acquire()
    assert event.ok and event.event=='capture_idle' and lease is None and reason=='capture_idle'
    assert session.continuous_snapshot()['active']
    wait_until(lambda:not session.continuous_snapshot()['worker_alive'],timeout=2)
    ended=session.continuous_snapshot()
    assert 2.8<=time.monotonic()-start<4
    assert ended['reason']=='CONTINUOUS_VISUAL_NO_FRESH_PROGRESS'
    assert ended['unique_frames']==before['unique_frames'] and handoff.snapshot()['publication_sequence']==count
    assert ended['idle_count']<130 and producer.max_active==1
