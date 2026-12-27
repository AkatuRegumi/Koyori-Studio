"""Formal isolated reference scenes, never Windows/DNF input evidence."""
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
import time

import pytest
from tests.test_game_observation_g01 import saved_recognition

from tests.test_continuous_navigation_product import (
    ProductFixture,trials,configured_movement,controller,readonly_request,
)
from automation_studio.continuous_stateful_real_product_closure_p2_v4320 import (
    _DeterministicMssProvider,_request,
)
from automation_studio.controller_product import SupervisedSemanticPulseDriver
from automation_studio.game_control_profile import GameControlProfile,SemanticControlAction
from automation_studio.blueprint_v2 import load_blueprint_v2,save_blueprint_v2
from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.authoritative_visual_live_client import LiveCanvasFrame
from automation_studio.continuous_navigation_authoring import create_training_free_navigation_trials
from tests.test_gameplay_live_canvas_a09_qt_authoring_actions import _interaction


def test_monotonic_pulse_counts_guard_cost_and_never_repeats_requested_wait_budget():
    clock=[0.0];events=[]
    class Runtime:
        real_input=True;ownership=SimpleNamespace(clean=True)
        def execute(self,node,plan):
            if node.op=='key_down':assert node.dispatch_final_admission(clock[0])['admitted']
            events.append((node.op,clock[0]))
            return SimpleNamespace(ok=True,detail='',input_result={})
    profile=GameControlProfile.from_dict({'profile_id':'timing','bindings':[{
        'semantic_action':'move_right','device_type':'keyboard','binding':'d','action_mode':'hold'}]})
    driver=SupervisedSemanticPulseDriver(profile=profile,supervised_runtime=Runtime(),plan=None,owner='reference',
        monotonic_fn=lambda:clock[0],sleep_fn=lambda seconds:clock.__setitem__(0,clock[0]+seconds))
    driver.bind_hold_guard(lambda: (clock.__setitem__(0,clock[0]+0.025) or True),interval_ms=20)
    assert driver.pulse(SemanticControlAction.MOVE_RIGHT,100)
    assert events[0][0]=='key_down' and events[-1][0]=='key_up'
    assert events[-1][1]==pytest.approx(0.1)


def test_slow_capture_never_occurs_while_navigation_key_is_held(trials):
    path=configured_movement(trials);service=ProductFixture();original=service.capture_provider.capture_frame
    held=[];times={}
    def capture(**kwargs):
        assert not held,'synchronous Capture was called on the held-key path'
        time.sleep(.12)
        return original(**kwargs)
    service.capture_provider.capture_frame=capture
    def issue(request):
        if request.action=='key_down':held.append(request.key);times['down']=time.monotonic()
        if request.action=='key_up':
            held.clear();assert time.monotonic()-times['down'] < .16
    service.input_service.mutate=issue
    outcome=service.run(_request(path,run_id='slow-observation-release-boundary'))
    assert outcome.receipt.ok,controller(outcome)
    assert not held and controller(outcome)['input_clean']


@pytest.mark.parametrize('fault',['no_interface','empty','lost','stale','wrong_track','generation','old_frame'])
def test_latest_owner_failure_is_zero_input_at_final_boundary(trials,monkeypatch,fault):
    import automation_studio.supervised_desktop_io as io
    original=io.SupervisedDesktopInputRuntime.__post_init__
    def materialize(runtime):
        original(runtime)
        peek=runtime.latest_scene_state_peek
        def changed():
            s=deepcopy(peek())
            if fault=='empty':return None
            if fault=='lost':s['entities']=[]
            if fault=='stale':s['fresh']=False
            if fault=='wrong_track':s['entities'][0]['track_id']='replacement'
            if fault=='generation':s['perception']['temporal_scene_state']['source_identity']['window_generation']+=1
            if fault=='old_frame':s['frame_id']='invalid'
            return s
        runtime.latest_scene_state_peek=None if fault=='no_interface' else changed
        return runtime
    monkeypatch.setattr(io.SupervisedDesktopInputRuntime,'__post_init__',materialize)
    path=configured_movement(trials);service=ProductFixture()
    initial_x=service.world.player_x
    outcome=service.run(_request(path,run_id='latest-owner-'+fault))
    assert not outcome.receipt.ok
    # A refused down still permits protective key_up. Keep the release visible
    # while proving that no actuating primitive reached the recording world.
    assert all(r.action in {'key_up','mouse_up'} for r in service.world.requests)
    assert service.world.player_x==initial_x
    if fault!='no_interface':
        assert service.input_service.rejects
        assert all(r['admitted'] is False for r in service.input_service.rejects)
    assert outcome.receipt.terminal_cleanup_receipt['terminal_input_release_confirmed']
    assert outcome.service_diagnostics['supervised_desktop_io']['input_clean']


def test_explicit_zero_radius_remains_zero_and_does_not_use_default(trials):
    from automation_studio.controller_product import _validate_authorable_continuous_move_to_params
    path=configured_movement(trials);p=load_blueprint_v2(path)
    move=next(n for n in p.nodes if n.id=='move');move.params['stop_radius']=0
    move.params['max_ticks']=1;move.params['minimum_progress']=0;move.params['max_direction_changes']=0
    _validate_authorable_continuous_move_to_params(move.params);save_blueprint_v2(p,path)
    service=ProductFixture();service.world.player_x=650;service.world.target_x=700
    outcome=service.run(_request(path,run_id='explicit-zero-radius'))
    assert not outcome.receipt.ok
    assert any(r.action=='key_down' for r in service.world.requests),controller(outcome)


class PatternProvider(_DeterministicMssProvider):
    def __init__(self,world,variant=0):
        super().__init__(world);self.variant=variant
    def capture_frame(self,**kwargs):
        result=super().capture_frame(**kwargs);frame=result.frame;pixels=bytearray(frame.data)
        self.regions={}
        for role,x,y,seed in [('player',self.world.player_x+10,int(frame.height*.42)+10,23),
                              ('target',self.world.target_x+10,int(frame.height*.42)+10,87),('context',240,140,149)]:
            self.regions[role]=(x,y,8,8)
            if role=='target' and not self.world.target_visible:continue
            for dy in range(8):
                for dx in range(8):
                    color=((seed+self.variant+dx*17)%250,(seed+self.variant+dy*29)%250,(seed+self.variant+(dx+dy)*11)%250,255)
                    at=((y+dy)*frame.width+x+dx)*4;pixels[at:at+4]=bytes(color)
        result.frame=replace(frame,data=bytes(pixels))
        self.last_frame=result.frame
        return result


def initialized(trials,*,reverse=False,methods=None):
    source,result=trials;service=ProductFixture()
    service.world.target_x=650
    if reverse:service.world.player_x,service.world.target_x=650,300
    service.capture_provider=PatternProvider(service.world,variant=37 if reverse else 0)
    first=Path(result['readonly']['path']);bp=load_blueprint_v2(first)
    next(n for n in bp.nodes if n.id=='sample_gate').params['max_cycles']=1;save_blueprint_v2(bp,first)
    outcome=service.run(readonly_request(first))
    assert service.scenes,outcome.receipt.to_dict()
    scene=service.scenes[-1];manifest=deepcopy(scene['perception']['frame_manifest'])
    f=service.capture_provider.last_frame
    # Use the exact canonical ROI, not the provider's larger backing image.
    width,height=manifest['content_size']
    ox=manifest['capture_region'][0]-f.region[0];oy=manifest['capture_region'][1]-f.region[1]
    bgra=memoryview(f.data);rgb=bytearray(width*height*3)
    for y in range(height):
        for x in range(width):
            at=((y+oy)*f.width+x+ox)*4;dest=(y*width+x)*3
            rgb[dest:dest+3]=bytes((bgra[at+2],bgra[at+1],bgra[at]))
    projection={'authority_epoch':1,'publication_sequence':int(scene['frame_id']),'frame':manifest}
    frozen=LiveCanvasFrame(True,'fixture',width=width,height=height,stride=width*3,
        pixel_format='RGB',frame_id=str(scene['frame_id']),buffer=rgb,projection=projection)
    selections={role:_interaction(projection,rect=((x-ox-6,y-oy-6,32,32)
                if (methods or {}).get(role)=='color' else (x-ox,y-oy,w,h)))
                for role,(x,y,w,h) in service.capture_provider.regions.items()}
    assert all(0<=item['frame_local_rect'][0] and 0<=item['frame_local_rect'][1]
        and item['frame_local_rect'][0]+item['frame_local_rect'][2]<=width
        and item['frame_local_rect'][1]+item['frame_local_rect'][3]<=height for item in selections.values()), {
            'size':[width,height],'regions':{k:v['frame_local_rect'] for k,v in selections.items()}}
    output=create_training_free_navigation_trials(source,frozen_frame=frozen,selections=selections,
        current_visual_projection=projection,human_confirmed=True,input_template_path=source,
        left_key='a',right_key='d',stop_radius=72,methods=methods)
    return source,output,service,frozen,selections


@pytest.mark.parametrize('reverse',[False,True])
def test_training_free_template_continuous_positions_and_runner_arrival(trials,reverse):
    source,paths,service,frozen,selections=initialized(trials,reverse=reverse)
    readonly=Path(paths['readonly']['path'])
    p=load_blueprint_v2(readonly);next(n for n in p.nodes if n.id=='sample_gate').params['max_cycles']=3
    save_blueprint_v2(p,readonly)
    service=ProductFixture();service.capture_provider=PatternProvider(service.world,variant=37 if reverse else 0)
    service.world.target_x=650
    if reverse:service.world.player_x,service.world.target_x=650,300
    outcome=service.run(readonly_request(readonly))
    assert outcome.receipt.ok,(outcome.receipt.to_dict(),service.scenes[-1] if service.scenes else {})
    assert len(service.scenes)==3 and not service.world.requests
    assert all(s['navigation']['context_control_readiness']['ok'] for s in service.scenes)
    movement=Path(paths['movement']['path']);p=load_blueprint_v2(movement)
    p.settings.update(dry_run=False,real_input=True,supervised_broad_desktop=True)
    # Explicit fixture scope: current pixel-relative control, no room identity
    # claim. The authored default still requires scene proof and is tested to
    # reject below in the dedicated qualification regressions.
    next(n for n in p.nodes if n.id=='move').params['require_scene_context']=False
    save_blueprint_v2(p,movement)
    service=ProductFixture();service.capture_provider=PatternProvider(service.world,variant=37 if reverse else 0)
    service.world.target_x=650
    if reverse:service.world.player_x,service.world.target_x=650,300
    outcome=service.run(_request(movement,run_id='template-reference-'+str(reverse)))
    assert outcome.receipt.ok,controller(outcome)
    assert controller(outcome)['arrival_confirmations']==2 and controller(outcome)['input_clean']
    assert len({s['player']['position']['x'] for s in service.scenes if s.get('player',{}).get('position')})>1


def test_training_free_cancel_and_source_change_leave_original_bytes(trials):
    source,paths,service,frozen,selections=initialized(trials)
    original=source.read_bytes();before=set(source.parent.iterdir())
    with pytest.raises(ValueError,match='CONFIRMATION'):
        create_training_free_navigation_trials(source,frozen_frame=frozen,selections=selections,
            current_visual_projection=frozen.projection,human_confirmed=False)
    changed=deepcopy(frozen.projection);changed['frame']['window_generation']+=1
    with pytest.raises(ValueError):
        create_training_free_navigation_trials(source,frozen_frame=frozen,selections=selections,
            current_visual_projection=changed,human_confirmed=True)
    assert original==source.read_bytes() and before==set(source.parent.iterdir())


def test_capture_only_base_produces_real_observer_variant_without_modifying_base(trials):
    source,old=trials
    for path in (source,Path(old['readonly']['path'])):
        bp=load_blueprint_v2(path);node=next(n for n in bp.nodes if n.spec=='orchestrator.scene_state_source')
        node.params['perception_profile'].update(observation_mode='frame_probe_only',observers=[],model_bindings=[])
        save_blueprint_v2(bp,path)
    original=source.read_bytes()
    _,paths,_,_,_=initialized(trials)
    service=ProductFixture();service.capture_provider=PatternProvider(service.world);service.world.target_x=650
    outcome=service.run(readonly_request(paths['readonly']['path']))
    assert outcome.receipt.ok,outcome.receipt.to_dict()
    assert service.scenes and all(s['navigation']['context_control_readiness']['ok'] for s in service.scenes)
    assert not service.world.requests and source.read_bytes()==original


def test_template_ambiguity_geometry_and_missing_are_not_positions(trials):
    _,paths,_,_,_=initialized(trials)
    for fault in ('duplicate','lost','appearance','context_lost','geometry'):
        service=ProductFixture();provider=PatternProvider(service.world);original=provider.capture_frame
        def changed(_fault=fault,**kw):
            result=original(**kw);frame=result.frame;pixels=bytearray(frame.data)
            x,y,w,h=provider.regions['target' if _fault not in {'context_lost'} else 'context']
            if _fault=='duplicate':
                for dy in range(h):
                    a=((y+dy)*frame.width+x)*4;b=((y+dy)*frame.width+x-100)*4
                    pixels[b:b+w*4]=pixels[a:a+w*4]
            elif _fault!='geometry':
                for dy in range(h):
                    at=((y+dy)*frame.width+x)*4;pixels[at:at+w*4]=bytes((12,34,56,255))*w
            if _fault=='geometry':result.frame=replace(frame,region=(frame.region[0]+1,*frame.region[1:]))
            else:result.frame=replace(frame,data=bytes(pixels))
            return result
        provider.capture_frame=changed;service.capture_provider=provider
        if fault=='geometry':
            path=Path(paths['readonly']['path']);bp=load_blueprint_v2(path)
            next(r for r in bp.resources if r.resource_type=='capture_source').value['roi']['x']+=.01
            save_blueprint_v2(bp,path)
        outcome=service.run(readonly_request(paths['readonly']['path']))
        assert not outcome.receipt.ok,fault
        assert not service.world.requests


@pytest.mark.parametrize('reverse',[False,True])
def test_training_free_color_components_share_formal_temporal_chain(trials,reverse):
    _,paths,_,_,_=initialized(trials,reverse=reverse,methods={'player':'color','target':'color'})
    service=ProductFixture();service.capture_provider=PatternProvider(service.world,variant=37 if reverse else 0)
    service.world.target_x=650
    if reverse:service.world.player_x,service.world.target_x=650,300
    p=Path(paths['movement']['path']);bp=load_blueprint_v2(p)
    bp.settings.update(dry_run=False,real_input=True,supervised_broad_desktop=True)
    next(n for n in bp.nodes if n.id=='move').params['require_scene_context']=False
    save_blueprint_v2(bp,p)
    outcome=service.run(_request(p,run_id='color-reference-'+str(reverse)))
    assert outcome.receipt.ok,controller(outcome)
    assert controller(outcome)['arrival_confirmations']==2 and controller(outcome)['input_clean']


@pytest.mark.parametrize('kind',['cancel_requested','emergency_stop_requested','human_takeover_requested'])
def test_pulse_polls_original_control_signals_and_always_releases(kind):
    events=[];cancel=[False]
    class Runtime:
        ownership=SimpleNamespace(clean=True);real_input=True
        def execute(self,node,plan):
            events.append(node.op)
            return SimpleNamespace(ok=True,input_result={})
    runtime=Runtime();setattr(runtime,kind,lambda:cancel[0])
    profile=GameControlProfile.from_dict({'profile_id':'cancel','bindings':[{
        'semantic_action':'move_right','device_type':'keyboard','binding':'d','action_mode':'hold'}]})
    driver=SupervisedSemanticPulseDriver(profile=profile,supervised_runtime=runtime,plan=None,owner='reference',
        sleep_fn=lambda _:cancel.__setitem__(0,True))
    assert not driver.pulse(SemanticControlAction.MOVE_RIGHT,250)
    assert events==['key_down','key_up']


@pytest.mark.parametrize('change_at',['before_issue','during_hold'])
def test_windowtarget_lease_loss_stops_down_and_still_releases(trials,tmp_path,change_at):
    from test_product_window_target_binding_wb4 import _MutableWindowService,_window,_authority
    from automation_studio.services.window_service import RectInfo
    from automation_studio.blueprint_runtime_product import RuntimeServiceBundle
    from automation_studio.continuous_navigation_authoring import create_continuous_navigation_trials
    source,_=trials;p=load_blueprint_v2(source)
    removed={n.id for n in p.nodes if n.spec=='resource.window_binding'}
    p.nodes=[n for n in p.nodes if n.id not in removed]
    p.edges=[e for e in p.edges if e.src_node not in removed and e.dst_node not in removed]
    p.resources=[r for r in p.resources if r.resource_type!='window_binding']
    for r in p.resources:
        if r.resource_type=='capture_source':r.value.update(window_binding_id='',target_role='primary')
        if r.resource_type=='supervised_desktop_io_policy':r.value.update(window_binding_id='',capture_scope='virtual_desktop')
    save_blueprint_v2(p,source)
    paths=create_continuous_navigation_trials(source,input_template_path=source,left_key='a',right_key='d',stop_radius=72)
    path=configured_movement((source,paths))
    target=replace(_window(923,title='Reference'),rect=RectInfo(100,100,1100,700),
        client_rect=RectInfo(100,100,1100,700),dpi=96)
    windows=_MutableWindowService([target]);authority=_authority(tmp_path,windows,target)
    service=ProductFixture();service.window_service=windows
    if change_at=='before_issue':
        service.input_service.mutate=lambda request: windows.windows.clear() if request.action=='key_down' else None
    else:
        original=service.input_service.execute
        def issue(request):
            result=original(request)
            if request.action=='key_down':windows.windows.clear()
            return result
        service.input_service.execute=issue
    outcome=service.run(_request(path,run_id='lease-loss-'+change_at),services=RuntimeServiceBundle(
        window_target_lease_provider=authority.resolve_role_lease,
        window_target_lease_validator=authority.validate_runtime_lease))
    assert not outcome.receipt.ok
    assert outcome.service_diagnostics['supervised_desktop_io']['input_clean']
    downs=sum(r.action=='key_down' for r in service.world.requests)
    ups=sum(r.action=='key_up' for r in service.world.requests)
    assert downs==int(change_at=='during_hold') and ups>=downs


def training_free_rgb_frame():
    """Synthetic pixels/lineage only; no Capture, WGC SDK or model runtime."""
    from tests.test_gameplay_live_canvas_a09_qt_authoring_actions import _projection
    width,height=256,128
    projection=_projection(width=width,height=height)
    frame=LiveCanvasFrame(True,'synthetic',width=width,height=height,stride=width*3,
        pixel_format='RGB',frame_id=projection['frame']['frame_id'],projection=projection,
        buffer=bytearray((x*17+y*29+c*61)%256 for y in range(height) for x in range(width) for c in range(3)))
    selections={role:_interaction(projection,rect=(x,12,8,8))
                for role,x in [('player',4),('target',80),('context',160)]}
    return frame,selections


@pytest.mark.parametrize('binding_mode',['edge','profile_id','resource_id'])
def test_training_free_saved_profile_resource_is_not_runtime_producer_id(saved_recognition,binding_mode):
    # Two independent formally approved synthetic model definitions, matching the
    # actual WGC source's distinct producer / resource / domain identities.
    _,model,source,_=saved_recognition
    p=load_blueprint_v2(source);node=next(n for n in p.nodes if n.spec=='orchestrator.scene_state_source')
    resource=next(r for r in p.resources if r.resource_type=='observer_profile')
    compiled=compile_saved_blueprint_product(source).plan.node_map()[node.id]
    binding=compiled.input_bindings['observer_profile']
    assert binding.resource_id!=resource.id
    assert resource.id!=resource.value['profile_id']
    if binding_mode!='edge':
        p.edges=[e for e in p.edges if not (e.dst_node==node.id and e.dst_port=='observer_profile')]
        node.params['observer_profile_id']=resource.id if binding_mode=='resource_id' else resource.value['profile_id']
        save_blueprint_v2(p,source)
    original=source.read_bytes(),model.read_bytes()
    from automation_studio.continuous_navigation_authoring import inspect_navigation_observation
    info=inspect_navigation_observation(source)
    from hashlib import sha256
    artifact_hashes={Path(m['artifact_path']):sha256(Path(m['artifact_path']).read_bytes()).hexdigest() for m in info['models']}
    frame,selections=training_free_rgb_frame()
    result=create_training_free_navigation_trials(source,frozen_frame=frame,selections=selections,
        current_visual_projection=frame.projection,human_confirmed=True)
    for key in ('observation','readonly','movement'):
        saved=load_blueprint_v2(result[key]['path']);plan=compile_saved_blueprint_product(result[key]['path']).plan
        observation=next(n for n in plan.nodes if n.op=='scene_state_source')
        assert {o['observer_id'] for o in observation.params['perception_profile']['observers']}=={
            'navigation_player','navigation_target','navigation_context'}
        assert not observation.params['perception_profile'].get('model_bindings')
        assert not [r for r in saved.resources if r.resource_type=='model_resource']
        assert saved.settings['real_input'] is False and saved.settings['dry_run'] is True
        retained=next(r for r in saved.resources if r.resource_type=='observer_profile')
        assert retained.id==resource.id and retained.value['profile_id']==resource.value['profile_id']
        if key=='movement':
            assert plan.node_map()['move'].params['require_scene_context']
    assert original==(source.read_bytes(),model.read_bytes())
    assert all(sha256(p.read_bytes()).hexdigest()==h for p,h in artifact_hashes.items())
    assert result['unique_game_room_proven'] is False and result['live_moveto']=='PENDING'


@pytest.mark.parametrize('role',['player','target','context'])
def test_all_role_native_pixel_sizes_rejected_before_extract_or_publish(trials,monkeypatch,role):
    import automation_studio.gameplay_canvas_authoring_ingress as ingress
    from automation_studio.continuous_navigation_authoring import NavigationAuthoringError
    source,_=trials;frame,selections=training_free_rgb_frame()
    selections[role]=_interaction(frame.projection,rect=(4,12,65,9))
    def no_pixels(*a,**kw):pytest.fail('oversized geometry must fail before RGB extraction')
    monkeypatch.setattr(ingress,'extract_rgb_patch_from_frozen_frame',no_pixels)
    before={p:p.read_bytes() for p in source.parent.iterdir() if p.is_file()}
    with pytest.raises(NavigationAuthoringError,match=role+r'.*65×9') as exc:
        create_training_free_navigation_trials(source,frozen_frame=frame,selections=selections,
            current_visual_projection=frame.projection,human_confirmed=True)
    assert exc.value.stage=='selection_preflight'
    assert before=={p:p.read_bytes() for p in source.parent.iterdir() if p.is_file()}


def test_native_pixel_preflight_reports_all_roles_and_accepts_exact_64_boundary():
    from automation_studio.continuous_navigation_authoring import prepare_training_free_navigation_regions
    frame,selections=training_free_rgb_frame()
    for role in selections:selections[role]=_interaction(frame.projection,rect=(4,12,64,64))
    assert len(prepare_training_free_navigation_regions(frozen_frame=frame,selections=selections,
        current_visual_projection=frame.projection))==3
    selections.update(player=_interaction(frame.projection,rect=(4,12,71,9)),
        target=_interaction(frame.projection,rect=(4,12,8,70)),
        context=_interaction(frame.projection,rect=(4,12,65,65)))
    with pytest.raises(ValueError) as exc:
        prepare_training_free_navigation_regions(frozen_frame=frame,selections=selections,
            current_visual_projection=frame.projection)
    for text in ('player','71×9','target','8×70','context','65×65','64×64'):
        assert text in str(exc.value)


@pytest.mark.parametrize('stage,prefix',[('compile_observation','navigation_training_free_'),
    ('compile_readonly','navigation_readonly_'),('compile_movement','navigation_moveto_NOT_ARMED_')])
def test_blank_compiler_errors_have_stage_type_and_rollback_only_owned_files(trials,monkeypatch,stage,prefix):
    import automation_studio.continuous_navigation_authoring as author
    source,_=trials;frame,selections=training_free_rgb_frame();compile_original=author.compile_saved_blueprint_product
    before={p:p.read_bytes() for p in source.parent.iterdir() if p.is_file()}
    def fail(path,*args,**kw):
        if Path(path).name.startswith(prefix):raise RuntimeError()
        return compile_original(path,*args,**kw)
    monkeypatch.setattr(author,'compile_saved_blueprint_product',fail)
    with pytest.raises(author.NavigationAuthoringError) as exc:
        author.create_training_free_navigation_trials(source,frozen_frame=frame,selections=selections,
            current_visual_projection=frame.projection,human_confirmed=True)
    assert exc.value.stage==stage
    assert 'RuntimeError' in str(exc.value) and str(exc.value).strip()
    assert before=={p:p.read_bytes() for p in source.parent.iterdir() if p.is_file()}
