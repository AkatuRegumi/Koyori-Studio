"""S3-W1 controlled painted pixels/recording IO. NOT Windows WGC or OS input."""
from collections import Counter
from copy import deepcopy
import json
import os
from pathlib import Path
import time

os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import pytest

from tools.random_target_tracking_host import PlanarWorld, create_window
from tools.random_target_moveto_acceptance import prepare, summarize, dynamic_metrics, occlusion_verification
from tests.test_random_target_moveto_acceptance import app, PaintedProduct
from automation_studio.blueprint_v2 import load_blueprint_v2,save_blueprint_v2
from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.canonical_application_run_service import CanonicalApplicationRunRequest,APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP


@pytest.mark.parametrize('scenario',['straight','turning','occlusion'])
def test_external_autonomous_motion_without_player_input(scenario):
    w=PlanarWorld(rounds=1,width=780,height=540,scenario=scenario)
    player=(w.player_x,w.player_y);target=(w.target_x,w.target_y)
    for i in range(12):w.advance(10+i*.016)
    assert (w.player_x,w.player_y)==player and not w.key_events
    assert (w.target_x,w.target_y)!=target
    # Only real external key arrival starts the bounded mid-chase event clock.
    w.key('d',True,10.2);w.key('d',False,10.21)
    for i in range(1,60):w.advance(10.21+i*.016)
    if scenario=='turning':assert len([e for e in w.motion_events if e['event']=='target_reversed'])==1
    if scenario=='occlusion':
        assert [e['event'] for e in w.motion_events if e['event'].startswith('target_')]==['target_hidden','target_visible']
        assert all(e['same_external_target'] for e in w.motion_events)


def test_real_qt_timer_animates_target_without_keys(app):
    from PySide6.QtTest import QTest
    w=PlanarWorld(rounds=1,scenario='straight');window=create_window(w)
    player=(w.player_x,w.player_y);target=(w.target_x,w.target_y)
    window.show();QTest.qWait(120)
    assert (w.target_x,w.target_y)!=target and (w.player_x,w.player_y)==player
    assert w.paint_samples and not w.key_events
    window.close();assert w.closed and not window.timer.isActive()


@pytest.mark.parametrize('scenario,size',[
    ('straight',(640,480)),('turning',(920,620)),('turning',(660,500)),('occlusion',(760,540))])
def test_dynamic_host_pixels_keep_truthful_verdict_through_unique_runner(app,tmp_path,scenario,size):
    prepared=prepare(tmp_path/'case',backend='bound_foreground_pyautogui',movement_plane='xy',scenario=scenario)
    path=Path(prepared['movement']['path']);bp=load_blueprint_v2(path)
    # This fixture alone injects painted pixels via the established capture seam.
    next(r for r in bp.resources if r.resource_type=='capture_transport').value['provider_id']='mss_window_client'
    save_blueprint_v2(bp,path)
    plan=compile_saved_blueprint_product(path).plan
    assert plan.meta['runtime_plan_handbuilt'] is False
    world=PlanarWorld(rounds=1,width=size[0],height=size[1],scenario=scenario)
    product=PaintedProduct(world);scenes=[]
    def observe(scene):
        row=deepcopy(scene);row['projected_at_monotonic']=time.monotonic()
        row['frame_manifest']=deepcopy(scene.get('perception',{}).get('frame_manifest',{}));scenes.append(row)
    product.set_scene_state_projection_observer_factory(lambda _:observe)
    try:
        outcome=product.run(CanonicalApplicationRunRequest(project_path=path,
            execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,operator_confirmed_real_input=True,
            max_steps=5000,run_timeout_ms=prepared['run_timeout_ms'],event_retention=16000),detailed_view_projection=False)
    finally:product.capture_provider.close()
    # The real Host has an independent timer during the graph's cooldown. The
    # painted fixture has no event loop; advance its external clock after run.
    world.advance(time.monotonic())
    report=summarize(outcome,world.report(),scenes,validation_tier='CONTROLLED_RGB_RECORDING_ONLY')
    (tmp_path/'result.json').write_text(json.dumps(report,default=str),encoding='utf-8')
    control=outcome.result.data_outputs.get('move',{}).get('controller_result',{})
    assert outcome.receipt.unique_runner and outcome.result.visited.count('move')==1
    assert outcome.receipt.ok,(control.get('reason'),outcome.receipt.error)
    if not report['qualified']:
        pytest.fail("DYNAMIC_VERDICT_UNQUALIFIED "
                    + f"scenario={scenario} size={size} gates={report.get('acceptance_gates')}"
                    + f" world_finished={world.finished}"
                    + f" external_motion={list(world.motion_events)}"
                    + f" direction_response={report['dynamic_metrics']['direction_response']}"
                    + f" controller={control.get('reason')}", pytrace=False)
    assert not report['windows_real_qualified']
    assert world.finished and len(world.rounds)==1 and not world.held
    assert Counter(e['key'] for e in world.key_events if e['down'])==Counter(e['key'] for e in world.key_events if not e['down'])
    assert control['reason']=='continuous_move_to_arrived'
    assert report['dynamic_metrics']['position_error_px']=='NOT_MEASURABLE'
    current=[s for s in scenes if s['navigation']['control_readiness']['ok']]
    assert len({s['navigation']['control_readiness']['target']['track_id'] for s in current})==1
    assert len({tuple(s['navigation']['target_position'].values()) for s in current})>2
    if scenario=='occlusion':
        assert control['reacquisition_records']
        verification=report['dynamic_metrics']['occlusion_verification']
        assert verification['qualified']
        assert all(not i['new_downs_before_readmission'] and i['all_held_released_before_readmission']
                   for i in verification['intervals'])


@pytest.mark.parametrize('scenario',['straight','turning','occlusion'])
def test_dynamic_preparation_is_not_armed_and_contains_no_external_truth(tmp_path,scenario):
    prepared=prepare(tmp_path/'case',movement_plane='xy',scenario=scenario)
    bp=load_blueprint_v2(prepared['movement']['path'])
    assert not bp.settings['real_input'] and not bp.meta['input_armed']
    assert next(n for n in bp.nodes if n.id=='round_gate').params['max_cycles']==1
    assert next(n for n in bp.nodes if n.id=='move').params.get('concurrent_action',{})=={}
    assert all('motion_samples' not in json.dumps(r.value) and 'external-world' not in json.dumps(r.value) for r in bp.resources)
    observers=next(n for n in bp.nodes if n.id=='observe').params['perception_profile']['observers']
    assert [o['output']['position_anchor'] for o in observers]==['bottom_center','center']
    assert prepared['run_timeout_ms']==20000
    if scenario=='occlusion':assert next(n for n in bp.nodes if n.id=='move').params['reacquire_timeout_ms']==500


def test_dynamic_requires_xy_without_partial_output(tmp_path):
    with pytest.raises(ValueError,match='XY'):prepare(tmp_path/'invalid',scenario='turning')
    assert not (tmp_path/'invalid').exists()


def test_metrics_do_not_claim_exact_visual_or_native_delivery_timing():
    m=dynamic_metrics(dict(external=dict(scenario='straight',motion_input_at=None),
        scene_observations=[],rounds=[],receipt={}))
    assert m['position_error_px']=='NOT_MEASURABLE'
    assert m['target_distance_px']=={} and m['capture_to_scene_projection_ms']==[]

def test_target_velocity_turn_only_demands_opposite_input_after_relative_sign_crossing():
    # This independent post-run verdict must never invent a reverse input from
    # an external target velocity flip. Actual relative-error reversal *after*
    # an already-issued axis input still requires corrective delivery.
    def inspect(*, crossed, correction):
        events=[
            dict(at=10.2,key='s',down=True),
            dict(at=10.25,key='s',down=False),
        ]
        if correction:
            events.append(dict(at=10.91,key='w',down=True))
        sample_y = 50 if crossed else 95
        samples=[
            dict(at=10.1,player=[20,70],target=[50,100],distance=42),
            dict(at=10.7,player=[20,70],target=[50,108],distance=48),
            dict(at=10.9,player=[20,70],target=[50,sample_y],distance=36),
        ]
        report=dict(
            external=dict(scenario='turning',motion_input_at=10.0,
                motion_samples=samples,motion_events=[
                    dict(event='target_reversed',at=10.7,velocity=[0,-36])],
                key_events=events,rounds=[dict(collision_at=11)]),
            scene_observations=[],rounds=[],receipt={},
        )
        return dynamic_metrics(report)['direction_response'][0]
    no_cross=inspect(crossed=False,correction=False)
    assert not no_cross['response_required_by_relative_motion']
    assert no_cross['external_direction_response_ms']=='NOT_OBSERVED'
    uncorrected=inspect(crossed=True,correction=False)
    assert uncorrected['relative_axis_error_crossed_after_turn']
    assert uncorrected['response_required_by_relative_motion']
    assert uncorrected['external_direction_response_ms']=='NOT_OBSERVED'
    corrected=inspect(crossed=True,correction=True)
    assert corrected['response_required_by_relative_motion']
    assert corrected['external_direction_response_ms']==pytest.approx(210)



@pytest.mark.parametrize('axis',['x','y'])
def test_true_axis_reversal_across_inactive_ticks_remains_bounded(app,tmp_path,axis):
    prepared=prepare(tmp_path/'case',backend='bound_foreground_pyautogui',movement_plane='xy',scenario='straight')
    path=Path(prepared['movement']['path']);bp=load_blueprint_v2(path)
    next(r for r in bp.resources if r.resource_type=='capture_transport').value['provider_id']='mss_window_client'
    move=next(n for n in bp.nodes if n.id=='move')
    move.params['max_direction_changes']=0
    # This is an *opposite-command* test, not an arrival or contact test.
    # Keep the stop radius smaller than the deliberately induced overshoot,
    # with an axis deadzone that also satisfies the formal XY constraint:
    # deadzone <= stop_radius / sqrt(2). The previous 1px radius + default
    # 6px deadzone correctly failed before Runner materialization.
    move.params['stop_radius']=1
    move.params['axis_deadzone']=0.5
    save_blueprint_v2(bp,path)
    world=PlanarWorld(rounds=1,width=760,height=540,scenario='straight')
    world.player_x,world.player_y=110,300
    # Preserve visible sprite geometry and independent collision rules.
    # The old X setup (280,430) at -220px/s sometimes let the one-axis
    # controller finish X and Y together: true arrival then legitimately
    # preempted any opposite-axis command. Start farther right and below,
    # so an X command is issued first, the controller can spend several
    # pulses on Y, and the autonomously moving target crosses X while the
    # player remains physically separated on Y. This tests right -> inactive
    # -> left instead of relying on incidental collision timing.
    #
    # At -340px/s, each capped 100ms physics advance moves <=34px.
    # Temporal association checks observed displacement between frames
    # against its unchanged 48px bound (not each physics tick). In the
    # 116-case S3 closure, the Y fixture's -500px/s velocity jumped 63px
    # between two projected scenes and correctly changed target track ID
    # before any opposite-axis action. Keep the Y target physically moving
    # upward at -220px/s: its initial 170px Y gap versus a 130px X gap
    # still demands an initial downward action, then a real player-relative
    # Y reversal while the untouched X separation prevents early contact.
    # No Controller, tracker admission, or collision semantics are modified.
    world.target_x,world.target_y=(380,490) if axis=='x' else (240,470)
    world.target_velocity=[-340.,0.] if axis=='x' else [0.,-220.]
    product=PaintedProduct(world)
    try:
        outcome=product.run(CanonicalApplicationRunRequest(project_path=path,
            execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,operator_confirmed_real_input=True,
            max_steps=5000,run_timeout_ms=20000,event_retention=16000),detailed_view_projection=False)
    finally:product.capture_provider.close()
    if outcome.result is None:
        pytest.fail(
            "REVERSAL_NO_RUNNER_RESULT "
            + f"axis={axis} phase={outcome.receipt.phase} state={outcome.receipt.run_state} "
            + f"error={outcome.receipt.error} reason={outcome.receipt.terminal_reason} "
            + f"runner_started={outcome.receipt.runner_started} "
            + f"source={outcome.receipt.source_blueprint_path}",
            pytrace=False,
        )
    c=outcome.result.data_outputs.get('move', {}).get('controller_result', {})
    if outcome.receipt.ok or c.get('reason')!='CONTINUOUS_MOVE_TO_DIRECTION_OSCILLATION_LIMIT':
        # Native product SceneState remains authoritative. Summarize only the
        # first changing track/identity frames; do not explode a full receipt
        # or replace Navigation's strict identity gate with test-only trust.
        scene_ids = []
        for scene in product.scenes:
            nav = scene.get('navigation', {}).get('control_readiness', {})
            selected = scene.get('perception', {}).get('temporal_scene_state', {}).get('role_selections', {})
            tracks = tuple((role, selected.get(role, {}).get('track_id', ''))
                           for role in ('player', 'target'))
            scene_ids.append((str(scene.get('frame_id', '')), nav.get('reason', ''),
                              tracks, scene.get('navigation', {}).get('target_position')))
        changes = [item for i, item in enumerate(scene_ids)
                   if i == 0 or item[2] != scene_ids[i-1][2]
                   or 'CHANGED' in str(item[1])]
        pytest.fail("REVERSAL_BUDGET_NOT_EXERCISED "
                    + f"axis={axis} ok={outcome.receipt.ok} reason={c.get('reason')}"
                    + f" changes={c.get('direction_changes')} "
                    + f" terminal={outcome.receipt.terminal_reason} "
                    + f" target={world.target_x,world.target_y} player={world.player_x,world.player_y}"
                    + f" issued_axis_downs={[e['key'] for e in world.key_events if e.get('down') and e.get('key') in {'a','d','w','s'}][:32]}"
                    + f" track_changes={changes[:8]} frames={len(scene_ids)}",
                    pytrace=False)
    assert c['direction_changes']==1
    final=product.scenes[-1];p=final['player']['position'];t=final['navigation']['target_position']
    assert t[axis]-p[axis]<-6  # actual opposite sign, not a dropped diagonal member
    assert not world.held and outcome.receipt.terminal_cleanup_receipt['terminal_input_release_confirmed']


def occlusion_report():
    """Normalized offline timeline matching the observed Windows knowledge gap.

    This is an evaluator fixture, never injected into a Controller/Runner.
    """
    manifest=dict(materialization_id='fixture',source_generation=1,backend_generation=1,device_generation=1,window_generation=1)
    def scene(frame,at,ready):
        return dict(frame_id=str(frame),projected_at_monotonic=at,
            frame_manifest=dict(manifest,captured_at_monotonic=at-.031),
            navigation=dict(control_readiness=dict(ok=ready,reason='NAVIGATION_CURRENT_SAME_FRAME_ENTITIES' if ready else 'NAVIGATION_TARGET_MISSING',target=dict(track_id='same') if ready else {})),
            temporal_scene=dict(temporarily_lost_tracks=[] if ready else [dict(role='target',track_id='same')]))
    return dict(external=dict(motion_events=[dict(event='target_hidden',at=10.),dict(event='target_visible',at=10.125)],
        key_events=[dict(at=10.016,key='d',down=True),dict(at=10.094,key='d',down=False),
                    dict(at=10.234,key='d',down=True),dict(at=10.312,key='d',down=False)]),
        scene_observations=[scene(6,10.,True),scene(7,10.125,False),scene(8,10.234,True)],
        rounds=[dict(controller=dict(reacquisition_records=[dict(initial_frame_id='7',frame_id='8',outcome='recovered')]))])


def test_occlusion_evaluator_uses_observed_loss_not_omniscient_visibility():
    report=occlusion_report();verdict=occlusion_verification(report)
    assert verdict['qualified']
    interval=verdict['intervals'][0]
    assert interval['held_at_missing_observation']==[]
    assert interval['last_external_key_up_before_missing']==10.094
    assert not interval['new_downs_before_readmission']


@pytest.mark.parametrize('fault',['unreleased','new_down','different_track','different_source','not_observed'])
def test_occlusion_evaluator_rejects_unsafe_or_unexercised_loss(fault):
    report=occlusion_report()
    if fault=='unreleased':report['external']['key_events'].pop(1)
    elif fault=='new_down':report['external']['key_events'].insert(2,dict(at=10.15,key='a',down=True))
    elif fault=='different_track':report['scene_observations'][-1]['navigation']['control_readiness']['target']['track_id']='replacement'
    elif fault=='different_source':report['scene_observations'][-1]['frame_manifest']['source_generation']=2
    elif fault=='not_observed':report['rounds'][0]['controller']['reacquisition_records']=[]
    assert not occlusion_verification(report)['qualified']


def test_occlusion_evaluator_checks_release_of_already_held_key():
    report=occlusion_report();report['external']['key_events'][1]['at']=10.145
    verdict=occlusion_verification(report)
    assert verdict['qualified']
    interval=verdict['intervals'][0]
    assert interval['held_at_missing_observation']==['d']
    assert interval['release_times']=={'d':10.145}
    assert interval['release_delay_ms']['d']==pytest.approx(20)
