"""Controlled RGB + recording input / offscreen Qt only. NOT Windows input."""
from copy import deepcopy
from dataclasses import replace
import json
import os
from pathlib import Path
import time

os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import pytest

from tools.random_target_tracking_host import PlanarWorld,create_window
from tools.random_target_moveto_acceptance import prepare,summarize,composition_metrics,composition_initial_state
from tests.test_random_target_moveto_acceptance import app,PaintedProduct,PaintedProvider,RecordingInput
from automation_studio.blueprint_v2 import load_blueprint_v2,save_blueprint_v2
from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.canonical_application_run_service import CanonicalApplicationRunRequest,APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP
from automation_studio.services.input_service import InputBackend,InputService


def run_case(tmp_path,fault=''):
    prepared=prepare(tmp_path/'case',backend='bound_foreground_pyautogui',movement_plane='xy',scenario='composition')
    path=Path(prepared['movement']['path']);bp=load_blueprint_v2(path)
    next(r for r in bp.resources if r.resource_type=='capture_transport').value['provider_id']='mss_window_client'
    if fault=='same_key':
        next(r for r in bp.resources if r.resource_type=='game_control_profile').value['bindings'][-1]['binding']='d'
    save_blueprint_v2(bp,path)
    world=PlanarWorld(rounds=1,width=700,height=520,scenario='composition')
    world.effect_enabled=fault not in {'no_effect','gap_unknown'}
    product=PaintedProduct(world);scenes=[];recorder=RecordingInput(world)
    def observe(scene):
        s=deepcopy(scene);s['projected_at_monotonic']=time.monotonic()
        s['frame_manifest']=deepcopy(scene['perception']['frame_manifest']);scenes.append(s)
    product.set_scene_state_projection_observer_factory(lambda _:observe)
    class Provider(PaintedProvider):
        def capture_frame(self,**kw):
            result=super().capture_frame(**kw)
            if fault=='gap_unknown' and world.action_count:
                # Controlled visual occlusion; no coordinates/receipts injected.
                import numpy as np
                pixels=np.frombuffer(result.frame.data,dtype=np.uint8).reshape(result.frame.height,result.frame.bytes_per_line//4,4).copy()
                pixels[(pixels[:,:,:3]==(64,64,255)).all(axis=2)]=(30,24,20,255)
                result.frame=replace(result.frame,data=pixels.tobytes())
            return result
    provider=Provider(world);product.capture_provider=provider
    class Backend(InputBackend):
        name='bound_foreground_pyautogui'
        def execute(self,request):
            result=recorder.execute(request)
            if result.ok and request.key=='j' and request.action=='key_down' and fault=='cancel':
                assert product.command('s3w2-recording','cancel',reason='Cancel during action overlap').accepted
            return result
    product.input_service=InputService();product.input_service.register_backend(Backend())
    try:
        outcome=product.run(CanonicalApplicationRunRequest(project_path=path,requested_run_id='s3w2-recording',
            execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,operator_confirmed_real_input=True,
            max_steps=5000,run_timeout_ms=20000,event_retention=16000),detailed_view_projection=False)
    finally:provider.close()
    world.advance(time.monotonic())
    report=summarize(outcome,world.report(),scenes,validation_tier='CONTROLLED_RGB_RECORDING_ONLY')
    (tmp_path/'result.json').write_text(json.dumps(report,default=str),encoding='utf-8')
    return outcome,report,world


def test_formal_move_action_uses_real_host_paint_feedback_and_independent_release(app,tmp_path):
    outcome,report,world=run_case(tmp_path)
    assert outcome.receipt.ok,outcome.receipt.error
    assert report['qualified'] and not report['windows_real_qualified']
    assert outcome.receipt.unique_runner and outcome.result.visited.count('move')==1
    m=report['dynamic_metrics']['composition']
    assert all(m['gates'].values()) and m['overlap_union_ms']>0
    assert world.action_count==1 and world.finished and world.current['collision']
    assert m['formal_effect'][0]['before_value'] is False and m['formal_effect'][0]['after_value'] is True
    assert m['formal_effect'][0]['verification_ok']
    assert m['first_player_progress_after_release']['at']>m['action_up'][0]['at']
    assert not world.held and outcome.receipt.terminal_cleanup_receipt['terminal_input_release_confirmed']


@pytest.mark.parametrize('fault',['no_effect','same_key','cancel','gap_unknown'])
def test_failed_or_uncertain_action_is_not_replayed_and_cleans_all_keys(app,tmp_path,fault):
    outcome,report,world=run_case(tmp_path,fault)
    assert not outcome.receipt.ok and not report['qualified']
    assert world.action_count<=1 and not world.held
    assert outcome.receipt.terminal_cleanup_receipt['terminal_input_release_confirmed']
    if fault=='same_key':assert not world.key_events
    else:assert world.action_count==1
    if fault=='cancel':assert outcome.receipt.run_state=='cancelled'
    if fault in {'no_effect','gap_unknown'}:
        m=report['dynamic_metrics']['composition']
        assert not m['gates']['fresh_independent_visual_effect']
        assert not report['rounds'][0]['controller']['reacquisition_records']


def test_host_never_lights_effect_until_it_receives_j():
    w=PlanarWorld(rounds=1,scenario='composition')
    for i in range(10):w.advance(10+i*.016)
    w.key('d',True,10.2);w.key('d',False,10.25)
    assert not w.effect and w.action_count==0
    w.key('j',True,10.3);assert w.effect and w.action_count==1
    w.key('j',False,10.325);assert not w.held


def test_real_qt_host_j_handler_records_overlap_without_os_input(app):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    w=PlanarWorld(rounds=1,scenario='composition');window=create_window(w);window.show()
    QTest.keyPress(window,Qt.Key.Key_D);QTest.keyPress(window,Qt.Key.Key_J)
    assert w.effect and set(w.action_events[0]['held_before'])=={'d'}
    QTest.keyRelease(window,Qt.Key.Key_J)
    assert 'd' in w.held and 'j' not in w.held
    QTest.keyRelease(window,Qt.Key.Key_D);window.close();assert not w.held


def test_composition_authoring_uses_existing_typed_contract_and_is_not_armed(tmp_path):
    prepared=prepare(tmp_path/'case',movement_plane='xy',scenario='composition')
    bp=load_blueprint_v2(prepared['movement']['path']);plan=compile_saved_blueprint_product(prepared['movement']['path']).plan
    assert plan.meta['runtime_plan_handbuilt'] is False and not bp.settings['real_input'] and not bp.meta['input_armed']
    move=next(n for n in bp.nodes if n.id=='move')
    assert move.params['concurrent_action']==dict(semantic_action='attack',press_ms=25,after_move_pulses=1,
        verification=dict(path='ui.effect',operator='changed',required_fresh=True))
    binding=next(r for r in bp.resources if r.resource_type=='game_control_profile').value['bindings'][-1]
    assert binding['binding']=='j' and binding['action_mode']=='press' and binding['release_policy']=='after_press'
    assert binding['simultaneous_allowed']
    profile=next(n for n in bp.nodes if n.id=='observe').params['perception_profile']
    assert profile['observers'][-1]['output']['scene_path']=='ui.effect'
    assert 'external-world' not in json.dumps([r.value for r in bp.resources])
    assert not composition_initial_state([],123)['qualified']


def test_external_overlap_and_action_receipt_alone_are_not_effect_verification():
    # Evaluator-only evidence, never a SceneState/Controller input.
    report=dict(external=dict(action_count=1,held=[],motion_samples=[],key_events=[
        dict(at=1.,key='d',down=True,held_before=[]),dict(at=1.01,key='j',down=True,held_before=['d']),
        dict(at=1.035,key='j',down=False,held_before=['d','j']),dict(at=1.07,key='d',down=False,held_before=['d'])]),rounds=[])
    m=composition_metrics(report)
    assert m['overlap_union_ms']==pytest.approx(25)
    assert m['gates']['actual_input_overlap'] and not m['gates']['fresh_independent_visual_effect']
    assert not m['qualified']


@pytest.mark.parametrize('bad_initial',['effect_already_on','wrong_hwnd','no_observation'])
def test_invalid_readonly_initial_state_never_requests_arm(tmp_path,monkeypatch,bad_initial):
    """UI gate unit test only; mocked readonly response is NOT WGC evidence."""
    from types import SimpleNamespace
    import tools.random_target_moveto_acceptance as tool
    import tools.layer6m_external_reactive_latency_benchmark as previous
    import automation_studio.capture_source_registry as bindings
    import automation_studio.services.window_service as windows
    import automation_studio.canonical_application_run_service as application
    prepared=prepare(tmp_path/'case',backend='bound_foreground_pynput',movement_plane='xy',scenario='composition')
    class Process:
        returncode=None
        def poll(self):return self.returncode
        def wait(self,timeout):self.returncode=0
    process=Process();closed=[]
    monkeypatch.setattr(tool.subprocess,'Popen',lambda *a,**kw:process)
    monkeypatch.setattr(bindings,'resolve_window_target',lambda *a,**kw:SimpleNamespace(hwnd=123))
    monkeypatch.setattr(windows,'WindowService',lambda:SimpleNamespace(window_info=lambda _:SimpleNamespace(hwnd=123,process_id=321)))
    monkeypatch.setattr(previous,'_request_host_close',lambda hwnd:closed.append(hwnd))
    monkeypatch.setattr('builtins.input',lambda _:pytest.fail('Invalid initial evidence must not reach ARM'))
    class Service:
        def set_scene_state_projection_observer_factory(self,factory):self.factory=factory
        def run(self,request,**kw):
            assert not request.operator_confirmed_real_input
            if bad_initial!='no_observation':
                self.factory(None)(dict(frame_id='1',ui=dict(effect=bad_initial=='effect_already_on'),
                    navigation=dict(control_readiness=dict(ok=True)),
                    perception=dict(frame_manifest=dict(backend_id='wgc_window',
                        metadata=dict(captured_window_hwnd=456 if bad_initial=='wrong_hwnd' else 123)))))
            return SimpleNamespace(receipt=SimpleNamespace(ok=True,to_dict=lambda:dict(ok=True)),result=None,service_diagnostics={})
    monkeypatch.setattr(application,'CanonicalApplicationRunService',Service)
    with pytest.raises(RuntimeError,match='initial effect/window evidence rejected'):
        tool.run_live(prepared,tmp_path/'case','bound_foreground_pynput')
    assert closed==[123] and process.returncode==0
