"""Multi-target accepted pixel evidence through the canonical product Runner.

No real capture/input, model, or injected SceneState/Controller position.
"""
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import json
import pytest
from tests.test_random_target_moveto_acceptance import app,PaintedProvider,PaintedProduct
from tests.test_continuous_move_to_2d import planar_plan
from tools.random_target_tracking_host import PlanarWorld
from automation_studio.blueprint_v2 import load_blueprint_v2,save_blueprint_v2
from automation_studio.canonical_application_run_service import CanonicalApplicationRunRequest,APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP
from automation_studio.services.input_service import InputService,InputBackend


@pytest.mark.parametrize('size,colors',[( (640,480),((32,96,255),(255,64,64)) ),
                                      ( (920,620),((220,170,40),(50,210,130)) )])
@pytest.mark.parametrize('fault,unbound_distractor',
    [(fault,False) for fault in ('none','occlusion','replacement','source_changed','cancel','takeover')]
    + [('none',True)])
def test_selected_target_projection_evidence_and_pinned_runtime_identity(app,tmp_path,size,colors,fault,unbound_distractor):
    path=planar_plan(tmp_path,rounds=1);bp=load_blueprint_v2(path)
    move=next(n for n in bp.nodes if n.id=='move');move.params.update(reacquire_timeout_ms=500,max_ticks=100,max_duration_ms=12000)
    temporal=next(r for r in bp.resources if r.resource_type=='temporal_scene_profile')
    temporal.value.update(enabled=True,loss_tolerance_frames=0 if fault=='replacement' else 3,max_retained_age_ms=750)
    observers=next(n for n in bp.nodes if n.id=='observe').params['perception_profile']['observers']
    for o,color,anchor,offset in zip(observers,colors,['bottom_center','bottom_center'],[-18,-10]):
        o['params']['target_rgb']=list(color);o['output'].update(position_anchor=anchor,position_offset_y=offset)
    save_blueprint_v2(bp,path)
    world=PlanarWorld(rounds=1,width=size[0],height=size[1]);world.player_rgb,world.target_rgb=colors
    world.player_x,world.player_y=size[0]*.15,size[1]*.8
    world.target_x,world.target_y=size[0]*.8,size[1]*.7
    product=PaintedProduct(world)
    recorder=product.input_service
    class Backend(InputBackend):
        name='bound_foreground_pyautogui'
        def execute(self,request):return recorder.execute(request)
    product.input_service=InputService();product.input_service.register_backend(Backend())
    takeover=[False]
    class Provider(PaintedProvider):
        def __init__(self):
            super().__init__(world);self.loss_downs=None;self.recovery_downs=None;self.source_change_downs=None;self.control_downs=None
        def capture_frame(self,**kw):
            # Render the actual primary target as absent before PaintedProvider
            # paints the frame. Merely skipping an extra distractor does not
            # simulate occlusion or replacement of the original target.
            next_frame=self.count+1
            if fault in {'occlusion','replacement'}:
                world.hidden_target=(next_frame in (6,7) if fault=='occlusion' else next_frame>=6)
            result=super().capture_frame(**kw);n=self.count
            absent=world.hidden_target if fault in {'occlusion','replacement'} else False
            downs=sum(e['down'] for e in world.key_events)
            if n==6 and fault in {'cancel','takeover'}:
                self.control_downs=downs
                if fault=='cancel':assert product.command('g1-temporal','cancel',reason='isolated operator cancellation').accepted
                else:takeover[0]=True
            if absent and self.loss_downs is None:self.loss_downs=downs
            if fault=='occlusion' and n==8:self.recovery_downs=downs
            if (not absent and unbound_distractor) or (absent and fault=='replacement'):
                # The alternate target exists only in the actual rendered
                # pixels, not in an injected SceneState or control decision.
                # During replacement it is spatially distinct from the hidden
                # original, so Temporal must create a different identity.
                pixels=bytearray(result.frame.data)
                x,y=(int(size[0]*.18),int(size[1]*.3)) if fault=='replacement' else (int(size[0]*.65),int(size[1]*.25))
                for dy in range(20):
                    for dx in range(24):
                        k=(y+dy)*result.frame.bytes_per_line+(x+dx)*4
                        pixels[k:k+4]=bytes((*world.target_rgb[::-1],255))
                result.frame=replace(result.frame,data=bytes(pixels))
            if fault=='source_changed' and n>=6:
                if self.source_change_downs is None:self.source_change_downs=downs
                result.frame=replace(result.frame,metadata={**result.frame.metadata,'device_generation':2})
            return result
    provider=Provider();product.capture_provider=provider
    request=CanonicalApplicationRunRequest(project_path=path,requested_run_id='g1-temporal',
        execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,operator_confirmed_real_input=True,
        run_timeout_ms=15000,max_steps=5000,event_retention=12000)
    services=replace(product._build_application_services(request),supervised_desktop_human_takeover_requested=lambda:takeover[0])
    try:
        out=product.run(request,services=services,detailed_view_projection=False)
    finally:provider.close()
    assert out.result is not None,out.receipt.error
    c=out.result.data_outputs.get('move',{}).get('controller_result',{})
    (tmp_path/'result.json').write_text(json.dumps(dict(receipt=out.receipt.to_dict(),controller=c,scenes=product.scenes),default=str),encoding='utf-8')
    assert out.receipt.unique_runner
    assert out.receipt.terminal_cleanup_receipt['terminal_input_release_confirmed'] and not world.held
    for scene in product.scenes:
        selection=scene['temporal_scene']['role_selections']['target']
        nav=scene['navigation'];current=[e for e in scene['entities'] if e['role']=='target' and e['track_id']==selection['track_id']]
        if selection['visible']:
            assert len(current)==1
            entity=current[0]
            assert nav['target_position']==entity['position'] and nav['target_id']==entity['entity_id']
            assert nav['target_track_id']==entity['track_id']
            accepted={r['evidence_id']:r for r in scene['perception']['resolved_evidence'] if r['status']=='accepted'}
            assert all(accepted[eid]['resolved_position']==entity['position'] for eid in entity['evidence_ids'])
        else:assert nav['target_position'] is None and not nav['control_readiness']['ok']
    if unbound_distractor:
        assert any(sum(e['role']=='target' for e in s['entities'])==2 for s in product.scenes)
        # Lack of a formally bound target must refuse movement before issue.
        # This does NOT replace the single-target positive controller cases.
        assert out.result.visited.count('move')==0 and 'check' in out.result.visited
        assert not out.receipt.ok and 'NAVIGATION_POSITION_EVIDENCE_NOT_READY' in out.receipt.error
        assert not world.key_events
        return
    assert out.result.visited.count('move')==1
    if fault in {'none','occlusion'}:
        assert out.receipt.ok,(out.receipt.error,c)
        if fault=='occlusion':
            assert provider.loss_downs==provider.recovery_downs and c['reacquisition_records']
            # Occlusion removes the only target from rendered pixels. A lost
            # Temporal selection must not invent a current target or input
            # permission; the previous two-target assertion belonged to the
            # separate unbound-distractor scenario.
            assert any(
                s['temporal_scene']['role_selections']['target']['visible'] is False
                and s['navigation']['target_position'] is None
                and s['navigation']['control_readiness']['ok'] is False
                and not any(e['role']=='target' and e.get('visible') is True for e in s['entities'])
                for s in product.scenes
            )
    else:
        receipt_ok=out.receipt.ok
        assert not receipt_ok,(out.receipt.run_state,out.receipt.error,c.get('reason'))
        if fault in {'cancel','takeover'}:
            assert provider.control_downs==sum(e['down'] for e in world.key_events)
            if fault=='cancel':assert out.receipt.run_state=='cancelled'
            else:assert 'SUPERVISED_DESKTOP_IO_USER_TAKEOVER' in c['reason']
        elif fault=='source_changed':
            effect=c['receipts'][-1]['payload']['semantic_action_result']
            assert effect['causal_verification']['reason']=='CAUSAL_GENERATION_CHANGED'
            assert not effect['verification_ok'] and not effect['causal_verification']['admissible']
            assert provider.source_change_downs==sum(e['down'] for e in world.key_events)
        else:
            assert 'IDENTITY' in (c.get('reason','')+out.receipt.error).upper()
