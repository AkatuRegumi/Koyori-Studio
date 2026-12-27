"""Prepare/run a bounded Saved Blueprint acceptance, not another Runner.

External objective data is deliberately opened only after the canonical product
returns. The only perception input is the Blueprint's ordinary captured pixels.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
import json
import os
import statistics
from pathlib import Path
import subprocess
import sys
import time
from uuid import uuid4

ROOT=Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:sys.path.insert(0,str(ROOT))

from tools.random_target_tracking_host import TITLE, PLAYER_RGB, TARGET_RGB, EFFECT_RGB
from automation_studio.blueprint_v2 import load_blueprint_v2,save_blueprint_v2,BlueprintV2Node,BlueprintV2Edge
from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.continuous_navigation_authoring import create_continuous_navigation_trials
from automation_studio.project_editing_identity import assign_new_project_editing_identity
from automation_studio.services.input_service import InputService

ARM_PHRASE='ARM COLOR MOVETO 20'
# Worst authored route: 20 * (7s controller + 1.5s world cooldown),
# plus 5s graph overhead and 5s terminal margin. The explicit ARM covers
# this one finite run, never a renewable authorization or another process.
ROUND_TIMEOUT_MS=7000
BETWEEN_ROUNDS_SECONDS=1.5
GATE_TIMEOUT_MS=20*(ROUND_TIMEOUT_MS+int(BETWEEN_ROUNDS_SECONDS*1000))+5000
RUN_TIMEOUT_MS=GATE_TIMEOUT_MS+5000
DYNAMIC_SCENARIOS=('straight','turning','occlusion','composition')


def composition_initial_state(scenes, hwnd):
    """No ARM until the ordinary WGC observation sees the initial effect off."""
    if not scenes:return dict(qualified=False,reason='No observed initial state')
    scene=scenes[-1];manifest=scene['perception']['frame_manifest']
    captured_hwnd=manifest.get('metadata',{}).get('captured_window_hwnd')
    effect=scene.get('ui',{}).get('effect')
    ready=scene['navigation']['control_readiness'].get('ok') is True
    return dict(qualified=bool(effect is False and ready and manifest['backend_id']=='wgc_window' and str(captured_hwnd)==str(hwnd)),
        frame_id=scene['frame_id'],effect=effect,navigation_ready=ready,
        provider=manifest['backend_id'],captured_hwnd=captured_hwnd,expected_hwnd=hwnd)


def composition_metrics(report):
    """External OS-arrival overlap + formal fresh visual proof, AFTER Runner."""
    external=report['external'];events=external.get('key_events',[])
    downs=[e for e in events if e['key']=='j' and e['down']]
    ups=[e for e in events if e['key']=='j' and not e['down']]
    intervals=[];held={}
    for event in events:
        key=event['key']
        if event['down']:held[key]=event['at']
        elif key in held:intervals.append(dict(key=key,start=held.pop(key),end=event['at']))
    action=[i for i in intervals if i['key']=='j'];overlap=[]
    if len(action)==1:
        for move in (i for i in intervals if i['key'] in {'w','a','s','d'}):
            start=max(action[0]['start'],move['start']);end=min(action[0]['end'],move['end'])
            if end>start:overlap.append(dict(key=move['key'],start=start,end=end,duration_ms=(end-start)*1000))
    merged=[]
    for interval in sorted(overlap,key=lambda i:i['start']):
        if merged and interval['start']<=merged[-1][1]:merged[-1][1]=max(merged[-1][1],interval['end'])
        else:merged.append([interval['start'],interval['end']])
    release=ups[0]['at'] if len(ups)==1 else None
    samples=external.get('motion_samples',[])
    at_release=next((s for s in reversed(samples) if release is not None and s['at']<=release),None)
    progress=[s for s in samples if at_release and s['at']>release and
              set(s['held']) & {'w','a','s','d'} and
              sum((a-b)**2 for a,b in zip(s['player'],at_release['player']))>1]
    composites=[r for row in report.get('rounds',[]) for r in row['controller'].get('receipts',[])
                if 'concurrent_action_result' in r.get('payload',{})]
    formal=[]
    for receipt in composites:
        a=receipt['payload']['concurrent_action_result'];v=receipt['payload']['semantic_action_result']
        formal.append(dict(dispatch_id=receipt['dispatch_id'],semantic_action=a['semantic_action'],
            before_frame_id=v['before_scene'].get('frame_id'),after_frame_id=a.get('after_frame_id'),
            before_value=a['before_value'],after_value=a['after_value'],verification_ok=a['verification_ok'],
            input_ok=a['input_ok'],input_clean=a['input_clean'],causal_verification=a['causal_verification']))
    visual=bool(len(formal)==1 and formal[0]['verification_ok'] and formal[0]['input_ok'] and
        formal[0]['input_clean'] and formal[0]['before_value'] is False and formal[0]['after_value'] is True and
        formal[0]['before_frame_id']!=formal[0]['after_frame_id'])
    down_during_move=bool(len(downs)==1 and set(downs[0]['held_before']) & {'w','a','s','d'})
    up_during_move=bool(len(ups)==1 and set(ups[0]['held_before']) & {'w','a','s','d'})
    cleanup=report.get('input_cleanup',{})
    gates=dict(action_once=external.get('action_count')==1 and len(downs)==len(ups)==1,
        actual_input_overlap=bool(overlap) and down_during_move,
        action_released_before_movement=up_during_move and bool(action) and any(i['key'] in {'w','a','s','d'} and i['start']<=action[0]['start'] and i['end']>release for i in intervals) if release is not None else False,
        real_player_progress_after_action_release=bool(progress),fresh_independent_visual_effect=visual,
        no_external_held_keys=not external.get('held'),
        input_ownership_clean=cleanup.get('input_clean') is True and not cleanup.get('held_keys') and not cleanup.get('held_mouse_buttons'),
        frameleases_closed=report.get('capture',{}).get('perception',{}).get('active_lease_count')==0,
        terminal_release_confirmed=report.get('receipt',{}).get('terminal_cleanup_receipt',{}).get('terminal_input_release_confirmed') is True)
    return dict(qualified=all(gates.values()),gates=gates,action_down=downs,action_up=ups,
        overlap_intervals=overlap,overlap_union_ms=sum((b-a)*1000 for a,b in merged),
        first_player_progress_after_release=progress[0] if progress else None,formal_effect=formal,
        physical_delivery_scope='External Qt key events, distinct from native request return timestamps.')


def occlusion_verification(report):
    """Evaluate the knowledge boundary and real external releases after a run.

    A world visibility transition is not yet a product observation. Keep both
    timelines: key events during physical hiding, and inputs after the first
    missing SceneState until a same-identity current observation is available.
    """
    external=report['external'];events=external.get('key_events',[])
    scenes=report.get('scene_observations',[])
    by_frame={str(s['frame_id']):s for s in scenes}
    controllers=[r['controller'] for r in report.get('rounds',[])]
    records=[r for c in controllers for r in c.get('reacquisition_records',[]) if r.get('outcome')=='recovered']

    def held_at(at, *, inclusive=True):
        held=set()
        for event in events:
            if event['at']<at or (inclusive and event['at']==at):
                if event['down']:held.add(event['key'])
                else:held.discard(event['key'])
        return sorted(held)

    intervals=[]
    for record in records:
        lost=by_frame[str(record['initial_frame_id'])];recovered=by_frame[str(record['frame_id'])]
        start=lost['projected_at_monotonic'];end=recovered['projected_at_monotonic']
        lost_ready=lost['navigation']['control_readiness'];ready=recovered['navigation']['control_readiness']
        tracks=[t for t in lost.get('temporal_scene',{}).get('temporarily_lost_tracks',[]) if t.get('role')=='target']
        target_track=ready.get('target',{}).get('track_id')
        same_track=len(tracks)==1 and tracks[0]['track_id']==target_track
        prior=next((s for s in reversed(scenes) if s['projected_at_monotonic']<start and
                    s['navigation']['control_readiness'].get('target',{}).get('track_id')==target_track),None)
        generation_keys=('materialization_id','source_generation','backend_generation','device_generation','window_generation')
        same_source=prior is not None and all(prior['frame_manifest'].get(k) is not None and
            prior['frame_manifest'][k]==recovered['frame_manifest'].get(k) for k in generation_keys)
        held=held_at(start)
        releases={key:next((e['at'] for e in events if not e['down'] and e['key']==key and start<=e['at']<=end),None) for key in held}
        new_downs=[e for e in events if e['down'] and start<=e['at']<end]
        last_up=max((e['at'] for e in events if not e['down'] and e['at']<=start),default=None)
        missing=lost_ready.get('ok') is False and bool(tracks)
        captured=lost['frame_manifest']['captured_at_monotonic']
        hidden=external.get('motion_events',[])
        overlapped=any(e['event']=='target_hidden' and e['at']<=captured and
            any(v['event']=='target_visible' and captured<v['at'] for v in hidden) for e in hidden)
        released=all(at is not None for at in releases.values()) and not held_at(end,inclusive=False)
        intervals.append(dict(missing_frame_id=str(lost['frame_id']),recovered_frame_id=str(recovered['frame_id']),
            missing_observation_captured_at=captured,missing_observation_available_at=start,
            recovered_observation_available_at=end,missing_observation_seen=missing,
            capture_time_in_external_hidden_interval=overlapped,same_target_track=same_track,
            same_source_generation=same_source,recovered_current=ready.get('ok') is True,
            held_at_missing_observation=held,release_times=releases,
            release_delay_ms={k:(at-start)*1000 if at is not None else None for k,at in releases.items()},
            last_external_key_up_before_missing=last_up,
            new_downs_before_readmission=new_downs,all_held_released_before_readmission=released,
            qualified=bool(missing and overlapped and same_track and same_source and ready.get('ok') is True and not new_downs and released)))
    return dict(qualified=bool(intervals) and all(i['qualified'] for i in intervals),intervals=intervals,
        criterion='A missing current observation must be seen; no new down until same-track/source readmission, and every previously held key must be released.')


def dynamic_metrics(report):
    """Post-run external evaluation only. Never supplies product coordinates."""
    external=report['external']; samples=external.get('motion_samples',[])
    events=external.get('key_events',[]); motion=external.get('motion_events',[])
    first=external.get('motion_input_at')
    chase=[s for s in samples if first is not None and s['at']>=first]
    distances=[s['distance'] for s in chase]
    observed=[]
    for scene in report.get('scene_observations',[]):
        manifest=scene.get('frame_manifest',{}) or {}
        captured=manifest.get('captured_at_monotonic'); ready=scene.get('projected_at_monotonic')
        if captured is not None and ready is not None and ready>=captured:
            observed.append((ready-captured)*1000)
    turns=[]
    for turn in (e for e in motion if e['event']=='target_reversed'):
        # Post-run independent world geometry determines whether a direction
        # correction was physically necessary. Turning a moving *target* is
        # not the same thing as reversing player-relative error on that axis.
        # If that error actually flips after a prior axis command, the
        # controller still must deliver a compatible new direction.
        axis = 0 if turn['velocity'][0] else 1
        prior_sample = next((s for s in reversed(chase) if s['at']<=turn['at']),None)
        contact_at = next((r['collision_at'] for r in external.get('rounds',[])
                           if r.get('collision_at') is not None),float('inf'))
        before_error = (prior_sample['target'][axis]-prior_sample['player'][axis]
                        if prior_sample is not None else None)
        crossed = bool(before_error is not None and abs(before_error)>1 and any(
            before_error*(sample['target'][axis]-sample['player'][axis]) < -1
            for sample in chase if turn['at']<sample['at']<=contact_at))
        prior_axis_input = any(e['down'] and e['at']<turn['at'] and
                               ((e['key'] in {'a','d'}) if axis==0 else (e['key'] in {'w','s'}))
                               for e in events)
        # Unknown pre-turn geometry is not proof that correction was unnecessary.
        response_required = prior_sample is None or (crossed and prior_axis_input)
        match=None
        for key in (e for e in events if e['down'] and e['at']>=turn['at']):
            state=next((s for s in reversed(chase) if s['at']<=key['at']),None)
            if state is None:continue
            axis=0 if key['key'] in {'a','d'} else 1
            error=state['target'][axis]-state['player'][axis]
            compatible=error>0 if key['key'] in {'d','s'} else error<0
            # Require an actual change from the previous external key on this
            # axis, not merely another already-compatible dispatch.
            prior=next((e for e in reversed(events) if e['down'] and e['at']<turn['at'] and
                        (e['key'] in {'a','d'})==(axis==0)),None)
            if compatible and prior and prior['key']!=key['key']:
                match=key;break
        turns.append(dict(target_reversed_at=turn['at'],first_corrected_external_key=match,
            external_direction_response_ms=(match['at']-turn['at'])*1000 if match else 'NOT_OBSERVED',
            response_required_by_relative_motion=response_required,
            relative_axis_error_crossed_after_turn=crossed,
            prior_axis_input_seen=prior_axis_input,
            controller_decision_latency_ms='NOT_MEASURABLE',
            limitation='External key arrival is measured; it is not the Controller decision timestamp.'))
    hidden=[]
    for loss in (e for e in motion if e['event']=='target_hidden'):
        restored=next((e for e in motion if e['event']=='target_visible' and e['at']>loss['at']),None)
        end=restored['at'] if restored else float('inf')
        hidden.append(dict(hidden_at=loss['at'],visible_at=restored['at'] if restored else None,
            external_downs_during_occlusion=[e for e in events if e['down'] and loss['at']<=e['at']<end]))
    return dict(schema='dynamic_visual_tracking_metrics_v1',scenario=external.get('scenario'),
        target_distance_px=dict(start=distances[0],minimum=min(distances),final=distances[-1]) if distances else {},
        distinct_target_positions_during_chase=len({tuple(s['target']) for s in chase}),
        position_error_px='NOT_MEASURABLE',
        position_error_reason='Qt paint submission and WGC acquisition do not provide an exact shared presented-frame identity.',
        capture_to_scene_projection_ms=observed,
        observation_latency_scope='WGC provider capture timestamp to product SceneState callback; not display-to-sensor latency.',
        direction_response=turns,occlusions=hidden,
        occlusion_verification=occlusion_verification(report),
        **({'composition':composition_metrics(report)} if external.get('scenario')=='composition' else {}),
        direction_oscillation=report['rounds'][0]['controller'].get('direction_changes') if report['rounds'] else None,
        movement_overshoot=external.get('current',{}).get('overshoot'),
        reacquisition_records=report['rounds'][0]['controller'].get('reacquisition_records',[]) if report['rounds'] else [],
        input_events=events,external_held=external.get('held'),
        terminal_outcome=report['rounds'][0]['controller'].get('reason') if report['rounds'] else None,
        input_release_confirmed=report['receipt'].get('terminal_cleanup_receipt',{}).get('terminal_input_release_confirmed'))


def timing_summary(report):
    """Bounded post-run diagnostics, never an input/arrival authority."""
    def stats(values):
        values=sorted(float(v) for v in values)
        if not values:return {'count':0}
        return dict(count=len(values),min=values[0],median=statistics.median(values),
                    p95=values[min(len(values)-1,int((len(values)-1)*.95))],max=values[-1],total=sum(values))
    rounds=[]
    external=report.get('external',{})
    for row in report.get('rounds',[]):
        c=row['controller'];receipts=c.get('receipts',[]);stages={};inputs=[]
        for receipt in receipts:
            payload=receipt.get('payload',{})
            for k,v in payload.get('semantic_action_result',{}).get('diagnostics',{}).get('stage_timing_ms',{}).items():
                stages.setdefault(k,[]).append(v)
            inputs.extend(payload.get('input_receipts',[]))
        keys=[k for k in external.get('key_events',[]) if k.get('round')==row['round']]
        downs={};holds=[]
        for key in keys:
            if key['down']:downs[key['key']]=key['at']
            elif key['key'] in downs:holds.append((key['at']-downs.pop(key['key']))*1000)
        current=external.get('current',{})
        verdict=row.get('external_verdict') or (current if current.get('round')==row['round'] else {})
        first=next((k['at'] for k in keys if k['down']),None)
        rounds.append(dict(round=row['round'],reason=c.get('reason'),outcome=c.get('outcome'),
            elapsed_ms=c.get('elapsed_ms'),actions=c.get('atomic_action_count'),
            start_distance=c.get('start_distance'),final_distance=c.get('final_distance'),
            shortened_pulse_reobservations=c.get('shortened_pulse_reobservations',0),
            first_received_key_to_contact_ms=(verdict['collision_at']-first)*1000 if first is not None and verdict.get('collision_at') else None,
            target_spawn_to_first_received_key_ms=(first-verdict['started_at'])*1000 if first is not None and verdict.get('started_at',0)>0 else None,
            external_received_hold_ms=stats(holds),stage_ms={k:stats(v) for k,v in stages.items()},
            key_down_call_ms=stats(r['input_result']['elapsed_ms'] for r in inputs if r.get('phase')=='key_down' and 'elapsed_ms' in r.get('input_result',{})),
            failed_atomic_actions=[dict(dispatch_id=r.get('dispatch_id'),status=r.get('status'),detail=r.get('detail'))
                                   for r in receipts if r.get('status')!='SUCCEEDED']))
    from tools.layer6m_external_reactive_latency_benchmark import _thaw
    entries=report.get('trace',{}).get('entries',[])
    terminal=next((e for e in reversed(entries) if e.get('event')=='product_run_terminal'),{})
    result=dict(_thaw(terminal.get('attributes',{})).get('result_summary',{}) or {})
    return dict(schema='random_target_moveto_timing_v1',runner_elapsed_ms=result.get('run_elapsed_ms'),
        runner_starts=sum(e.get('event')=='run_started' for e in entries),
        terminal_state=report.get('receipt',{}).get('run_state'),rounds=rounds,
        capture_frame_total_ms=report.get('capture',{}).get('provider',{}).get('capture_frame_total_ms',{}),
        input_release_confirmed=report.get('receipt',{}).get('terminal_cleanup_receipt',{}).get('terminal_input_release_confirmed'),
        limitations='Native-call return is not physical delivery time. External key timings are post-run verdicts only.')


def prepare(output, *, backend='dry_run', movement_plane='horizontal', scenario='static'):
    """Normal authoring/compile only; no window, capture, input, or user Project mutation."""
    output=Path(output).resolve()
    if output.exists():raise ValueError('Use a new acceptance output directory; never overwrite a prior run')
    if movement_plane not in {'horizontal','xy'}:raise ValueError('Unsupported movement plane')
    if scenario not in ('static',*DYNAMIC_SCENARIOS):raise ValueError('Unsupported scenario')
    dynamic=scenario!='static'
    if dynamic and movement_plane!='xy':raise ValueError('Dynamic scenarios require the XY plane')
    xy=movement_plane=='xy';round_limit=1 if dynamic else 24 if xy else 20
    run_budget=20000 if dynamic else 240000 if xy else RUN_TIMEOUT_MS
    if InputService().backend_spec(backend) is None:raise ValueError('Unknown formal input backend: '+backend)
    output.mkdir(parents=True)
    p=load_blueprint_v2(ROOT/'examples/p2_continuous_stateful_browser_moveto_v4320.blueprint_v2.json')
    p.name='External random target observation'
    assign_new_project_editing_identity(p)
    p.settings.update(dry_run=True,real_input=False,supervised_broad_desktop=False)
    binding='window_binding:random_target_visual_world'
    for r in p.resources:
        if r.resource_type=='window_binding':
            r.value.update(binding_id=binding,title_match={'mode':'exact','value':TITLE})
        elif r.resource_type=='capture_source':
            r.value.update(window_binding_id=binding,roi={'unit':'normalized','x':0.,'y':0.,'width':1.,'height':1.})
        elif r.resource_type=='capture_transport':r.value['provider_id']='wgc_window'
        elif r.resource_type=='supervised_desktop_io_policy':r.value['window_binding_id']=binding
        elif r.resource_type=='output_transport':r.value['backend_id']=backend
    scene=next(n for n in p.nodes if n.spec=='orchestrator.scene_state_source')
    profile=scene.params['perception_profile']
    profile.update(frame_max_age_ms=1000,event_ttl_ms=1000,state_ttl_ms=1000,target_loss_tolerance_frames=0)
    for o,color in zip(profile['observers'],[PLAYER_RGB,TARGET_RGB]):
        o['params'].update(target_rgb=list(color),tolerance=8,min_pixels=80,multi_instance=True,component_min_pixels=80)
    if dynamic:
        # The square's contact geometry is center-based. Explicit resource
        # calibration of its 18px half-height keeps an independent foot anchor
        # from shifting the arrival location; this is not Controller logic.
        profile['observers'][0]['output'].update(position_anchor='bottom_center',position_offset_y=-18)
        profile['observers'][1]['output'].update(position_anchor='center')
    if scenario=='composition':
        profile['observers'].append(dict(observer_id='effect_indicator',observer_type='rgb_color_region',enabled=True,
            params=dict(target_rgb=list(EFFECT_RGB),tolerance=8,min_pixels=30),
            output=dict(kind='presence_flag',scene_path='ui.effect',present_value=True)))
    source=output/'observation.blueprint_v2.json';save_blueprint_v2(p,source)
    result=create_continuous_navigation_trials(source,input_template_path=source,left_key='a',right_key='d',
        stop_radius=18,movement_scope='window_relative_xy' if xy else 'window_relative_horizontal',movement_plane=movement_plane)
    readonly=load_blueprint_v2(result['readonly']['path'])
    next(n for n in readonly.nodes if n.id=='sample_gate').params['max_cycles']=2
    save_blueprint_v2(readonly,result['readonly']['path'])
    compile_saved_blueprint_product(result['readonly']['path'])
    movement=Path(result['movement']['path']);p=load_blueprint_v2(movement)
    p.name=f'{round_limit} visual contacts — canonical MoveTo {movement_plane} — NOT ARMED'
    p.settings.update(max_steps=5000,run_timeout_ms=run_budget)
    p.meta.update(external_verdict_in_control_path=False,acceptance_rounds=round_limit)
    move=next(n for n in p.nodes if n.id=='move')
    move.params.update(max_ticks=48,max_duration_ms=ROUND_TIMEOUT_MS)
    if dynamic:
        move.params.update(max_ticks=150,max_duration_ms=15000)
        if scenario=='occlusion':
            move.params['reacquire_timeout_ms']=500
            temporal=next(r for r in p.resources if r.resource_type=='temporal_scene_profile')
            temporal.value.update(enabled=True,loss_tolerance_frames=12,max_retained_age_ms=750)
        if scenario=='composition':
            move.params['concurrent_action']=dict(semantic_action='attack',press_ms=25,after_move_pulses=1,
                verification=dict(path='ui.effect',operator='changed',required_fresh=True))
            control=next(r for r in p.resources if r.resource_type=='game_control_profile')
            control.value['bindings'].append(dict(semantic_action='attack',device_type='keyboard',binding='j',
                action_mode='press',release_policy='after_press',simultaneous_allowed=True))
    for r in p.resources:
        if r.resource_type=='supervised_desktop_io_policy':
            r.value.update(max_actions=200 if dynamic else 2000,max_total_duration_ms=run_budget)
    p.nodes.extend([
        BlueprintV2Node('round_gate','orchestrator.bounded_cycle_gate',params={
            'max_cycles':round_limit,'max_elapsed_ms':run_budget-5000,'max_dispatches':2000,'complete_on_dispatch_budget':False}),
        BlueprintV2Node('between_rounds','core.wait',params={'seconds':BETWEEN_ROUNDS_SECONDS}),
    ])
    p.edges=[e for e in p.edges if not (e.kind=='exec' and ((e.src_node=='start') or (e.src_node=='move' and e.src_port=='success')))]
    for i,(a,port,b) in enumerate([
        ('start','success','round_gate'),('round_gate','continue','observe'),('round_gate','completed','done'),
        ('round_gate','failure','failed'),('move','success','between_rounds'),('between_rounds','success','round_gate'),
        ('between_rounds','failure','failed')]):
        p.edges.append(BlueprintV2Edge('round_edge_'+str(i),'exec',a,port,b,'exec_in'))
    save_blueprint_v2(p,movement)
    compiled=compile_saved_blueprint_product(movement)
    if compiled.plan.meta.get('runtime_plan_handbuilt') is not False:raise ValueError('Canonical compilation required')
    result.update(movement={'path':str(movement),'formal_compile':'PASS','input_armed':False},backend=backend,
                  movement_plane=movement_plane,run_timeout_ms=run_budget,
                  source=str(source),external_host_reads_in_runtime=False,scenario=scenario)
    if scenario=='composition':
        from automation_studio.runtime_plan.serializer import save_runtime_plan
        plan_path=output/'authored_movement.runtime_plan.json'
        save_runtime_plan(compiled.plan,plan_path)
        result['runtime_plan_path']=str(plan_path)
    (output/'prepared.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    return result


def summarize(outcome, external, scenes, *, validation_tier='ISOLATED_PRODUCT'):
    from tools.layer6m_external_reactive_latency_benchmark import _thaw
    trace=outcome.run_trace
    controllers=[]
    for event in trace.entries:
        if event.event=='controller_task_finished' and event.node_id=='move':
            controllers.append(_thaw(event.attributes).get('controller_result',{}))
    capture=dict(outcome.service_diagnostics.get('capture_backend_product',{}) or {})
    io=dict(outcome.service_diagnostics.get('supervised_desktop_io',{}) or {})
    rounds=[]
    for i,c in enumerate(controllers):
        verdict=external.get('rounds',[])[i] if i<len(external.get('rounds',[])) else None
        rounds.append(dict(round=i+1,controller=c,external_verdict=verdict))
    dynamic=external.get('scenario','static')!='static'
    xy=external.get('movement_plane')=='xy';expected=1 if dynamic else 24 if xy else 20
    directions={tuple(r.get('target_direction',[])):sum(s.get('target_direction')==r.get('target_direction') for s in external.get('rounds',[])) for r in external.get('rounds',[])} if xy else {}
    both_sides=(len(directions)==8 and all(n>=3 for n in directions.values())) if xy else {r.get('target_side') for r in external.get('rounds',[])}=={'left','right'}
    if dynamic:both_sides=True  # one bounded scenario; no eight-direction qualification
    unique_frames=len({(str(s.get('frame_id','')),str(s.get('observed_at_ms',''))) for s in scenes})
    contact_pass=(external.get('finished') is True and external.get('completed_rounds')==expected and
        len(controllers)==expected and all(c.get('verified') and c.get('input_clean') and c.get('real_input')
            and c.get('arrival_confirmations',0)>=2 and c.get('atomic_action_count',0)>0 for c in controllers))
    events=external.get('key_events',[])
    balanced=bool(events) and all(sum(e.get('down') is True and e.get('key')==key for e in events)
        <=sum(e.get('down') is False and e.get('key')==key for e in events) for key in (('a','d','w','s') if xy else ('a','d')))
    wgc=capture.get('binding',{}).get('provider_id')=='wgc_window'
    qualified=bool(contact_pass and both_sides and balanced and outcome.receipt.ok and outcome.receipt.unique_runner
        and not outcome.receipt.second_runner and io.get('input_clean') is True and io.get('closed') is True
        and capture.get('closed') is True and not external.get('held') and unique_frames>=(2 if dynamic else 40) and not trace.truncated)
    if validation_tier=='WINDOWS_REAL_INPUT':qualified=qualified and wgc and os.name=='nt'
    report=dict(schema='random_target_moveto_acceptance_v1',qualified=qualified,
        validation_tier=validation_tier,real_windows=validation_tier=='WINDOWS_REAL_INPUT',
        windows_real_qualified=qualified and validation_tier=='WINDOWS_REAL_INPUT',
        observed_wgc=wgc,external_key_events_balanced=balanced,
        unique_observation_frames=unique_frames,
        receipt=outcome.receipt.to_dict(),rounds=rounds,
        both_directions=both_sides,external=external,scene_observations=scenes,
        eight_direction_counts={str(k):v for k,v in directions.items()},
        reversal_rounds=sum(c.get('direction_changes',0)>0 for c in controllers),
        capture=capture,input_cleanup=io,trace=trace.to_dict(),
        boundary='External collisions are post-run verdicts, never product control input. No DNF authorization.')
    if dynamic:
        metrics=dynamic_metrics(report);report['dynamic_metrics']=metrics
        chase=metrics['target_distance_px']
        moving=metrics['distinct_target_positions_during_chase']>2
        if external.get('scenario')=='turning':
            exercised=bool(metrics['direction_response'] and all(
                (not t['response_required_by_relative_motion']) or
                isinstance(t['external_direction_response_ms'],(float,int))
                for t in metrics['direction_response']))
        elif external.get('scenario')=='occlusion':
            exercised=bool(metrics['occlusions'] and metrics['occlusion_verification']['qualified'])
        elif external.get('scenario')=='composition':exercised=metrics['composition']['qualified']
        else:exercised=True
        report['acceptance_gates']=dict(base_qualified=qualified,motion_exercised=moving,
            scenario_exercised=exercised,
            physical_hidden_interval_without_downs=all(not o['external_downs_during_occlusion'] for o in metrics['occlusions']),
            observed_loss_and_safe_reacquisition=metrics['occlusion_verification']['qualified'])
        report['qualified']=bool(qualified and moving and chase and exercised)
        report['windows_real_qualified']=report['qualified'] and validation_tier=='WINDOWS_REAL_INPUT'
    return report


def run_live(prepared, output, backend):
    from automation_studio.canonical_application_run_service import (
        CanonicalApplicationRunService,CanonicalApplicationRunRequest,APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
        APPLICATION_MODE_READONLY_LIVE_PERCEPTION)
    from automation_studio.continuous_stateful_real_product_closure_p2_v4320 import _wait_for_operator_target_foreground
    from automation_studio.capture_source_registry import WindowBindingResource,resolve_window_target
    from automation_studio.services.window_service import WindowService
    from tools.layer6m_external_reactive_latency_benchmark import _request_host_close

    if os.name!='nt':raise ValueError('Windows real acceptance requires Windows')
    if backend=='dry_run':raise ValueError('Explicitly select a real input transport first')
    if prepared.get('scenario')=='composition' and backend!='bound_foreground_pynput':
        raise ValueError('This Windows composition trial requires explicit bound_foreground_pynput selection')
    host_report=output/'external-world.json'
    env=os.environ.copy();env.pop('QT_QPA_PLATFORM',None)
    process=subprocess.Popen([sys.executable,str(ROOT/'tools/random_target_tracking_host.py'),
                              '--report',str(host_report),'--plane',prepared.get('movement_plane','horizontal'),
                              '--scenario',prepared.get('scenario','static')],cwd=ROOT,env=env)
    hwnd=0;scenes=[];outcome=None
    try:
        project=load_blueprint_v2(prepared['movement']['path'])
        binding=WindowBindingResource.from_blueprint_resource(next(r for r in project.resources if r.resource_type=='window_binding'))
        windows=WindowService();deadline=time.monotonic()+15
        while True:
            if process.poll() is not None:raise RuntimeError('External world exited before acceptance')
            try:
                target=resolve_window_target(windows,binding.to_compiled_dict())
                info=windows.window_info(target.hwnd)
                if info is None:raise ValueError('Target not ready')
                hwnd=int(info.hwnd);break
            except Exception:
                if time.monotonic()>deadline:raise
                time.sleep(.1)
        print('ONLY external color world. Backend:',backend)
        print('Scenario:',prepared.get('scenario','static'),'HWND:',hwnd,
              'Keys: W/A/S/D' if prepared.get('movement_plane')=='xy' else 'Keys: A/D')
        if prepared.get('scenario','static')!='static':print('Bound external process PID:',info.process_id)
        if prepared.get('scenario')=='composition':
            print('W/A/S/D movement + J attack: exactly ONE 25ms press during a 70ms movement pulse.')
            print('20s total budget, 200 input events maximum; J releases independently. No damage/hit claim.')
        print('Bounded visual-only rounds:',project.meta['acceptance_rounds'],'budget ms:',prepared['run_timeout_ms'],
              'No DNF input. Ctrl+C stops; Esc in world hides target and stops movement.')
        # Match the existing P2 host's initial presentation settle. HWND
        # enumeration alone does not attest that a newly shown window painted.
        # This grants neither frame freshness nor capture/input permission.
        time.sleep(.75)
        # The same canonical application service performs a separate, input-free
        # preflight first. No operator ARM prompt until actual WGC facts qualify.
        service=CanonicalApplicationRunService()
        initial_scenes=[]
        if prepared.get('scenario')=='composition':
            service.set_scene_state_projection_observer_factory(lambda _:lambda s:initial_scenes.append(deepcopy(s)))
        preflight=service.run(CanonicalApplicationRunRequest(project_path=prepared['readonly']['path'],
            execution_mode=APPLICATION_MODE_READONLY_LIVE_PERCEPTION,operator_confirmed_real_input=False,
            max_steps=200,run_timeout_ms=30000,source_surface='random_target_before_arm',event_retention=1000),
            detailed_view_projection=False)
        initial=composition_initial_state(initial_scenes,hwnd) if prepared.get('scenario')=='composition' else None
        (output/'before-arm-readonly.json').write_text(json.dumps(dict(receipt=preflight.receipt.to_dict(),initial_effect_precheck=initial,
            data_outputs=getattr(preflight.result,'data_outputs',{}),service_diagnostics=preflight.service_diagnostics),
            ensure_ascii=False,indent=2,default=str),encoding='utf-8')
        if not preflight.receipt.ok:
            raise RuntimeError('WGC read-only preflight rejected; no real-input authorization requested. See before-arm-readonly.json')
        if initial is not None:
            print('WGC initial effect precheck:',initial)
            if not initial['qualified']:raise RuntimeError('Composition initial effect/window evidence rejected; no ARM requested')
        arm_phrase=('ARM MOVE ACTION ONCE' if prepared.get('scenario')=='composition' else
            ('ARM DYNAMIC MOVETO '+prepared['scenario'].upper()) if prepared.get('scenario','static')!='static' else 'ARM COLOR MOVETO XY 24' if prepared.get('movement_plane')=='xy' else ARM_PHRASE)
        if input('Type '+arm_phrase+' to authorize this run: ').strip()!=arm_phrase:
            raise RuntimeError('Not authorized; no canonical run started')
        print('Click the BLUE/RED world now. Waiting for the exact bound window to be foreground...')
        _wait_for_operator_target_foreground(info,wait_seconds=30)
        last_progress=[0.0]
        def observe(scene):
            if len(scenes)>=12000:raise RuntimeError('Acceptance observation recording budget exhausted')
            row={k:deepcopy(scene.get(k)) for k in
                ['frame_id','observed_at_ms','coordinate_space','player','navigation','entities','temporal_scene','ui']}
            row.update(projected_at_monotonic=time.monotonic(),
                       frame_manifest=deepcopy(scene.get('perception',{}).get('frame_manifest',{})))
            scenes.append(row)
            if time.monotonic()-last_progress[0]>=1.0:
                nav=scene.get('navigation',{}) or {}
                print('Fresh frame',scene.get('frame_id'),'distance',nav.get('distance'),
                      'readiness',(nav.get('control_readiness',{}) or {}).get('reason'),flush=True)
                last_progress[0]=time.monotonic()
        service.set_scene_state_projection_observer_factory(lambda _:observe)
        outcome=service.run(CanonicalApplicationRunRequest(
            project_path=prepared['movement']['path'],execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
            operator_confirmed_real_input=True,skip_wait=False,max_steps=5000,run_timeout_ms=prepared['run_timeout_ms'],
            source_surface='external_random_target_acceptance',event_retention=16000),detailed_view_projection=False)
    finally:
        if process.poll() is None:
            _request_host_close(hwnd)
            try:process.wait(timeout=3)
            except subprocess.TimeoutExpired:process.terminate();process.wait(timeout=3)
    # Deliberately no external-report access until product execution has ended.
    external=json.loads(host_report.read_text(encoding='utf-8')) if host_report.is_file() else {}
    if outcome is None:raise RuntimeError('No canonical outcome; external report retained, no success claim')
    report=summarize(outcome,external,scenes,validation_tier='WINDOWS_REAL_INPUT')
    if prepared.get('scenario')=='composition':
        report['formal_execution']=dict(run_id=outcome.receipt.run_id,
            saved_blueprint=prepared['movement']['path'],runtime_plan_path=prepared['runtime_plan_path'],
            plan_scope='Authored canonical Compiler output; run-scoped bindings are materialized by the canonical application service.',
            runner_receipt=outcome.receipt.to_dict())
    (output/'result.json').write_text(json.dumps(report,ensure_ascii=False,indent=2,default=str),encoding='utf-8')
    timing=timing_summary(report)
    (output/'timing-summary.json').write_text(json.dumps(timing,ensure_ascii=False,indent=2),encoding='utf-8')
    print('QUALIFIED' if report['qualified'] else 'NOT QUALIFIED',output/'result.json')
    print('Contacts:',external.get('completed_rounds'),'/',external.get('requested_rounds'),'; reversal rounds:',report['reversal_rounds'])
    for row in timing['rounds']:
        print('Round',row['round'],row['reason'],'elapsed_ms',row['elapsed_ms'],
              'actions',row['actions'],'shortened/reobserved',row['shortened_pulse_reobservations'])
    print('Measured timing:',output/'timing-summary.json')
    if prepared.get('scenario')=='composition':
        composition=report['dynamic_metrics']['composition']
        print('Composition gates:',composition['gates'])
        print('External overlap ms:',composition['overlap_union_ms'],'formal effect:',composition['formal_effect'])
    return report


def run_readonly_preview(prepared, output):
    """Bounded real WGC smoke. No operator input permission and no MoveTo node."""
    from automation_studio.canonical_application_run_service import (
        CanonicalApplicationRunService,CanonicalApplicationRunRequest,APPLICATION_MODE_READONLY_LIVE_PERCEPTION)
    from automation_studio.services.window_service import WindowService
    from tools.layer6m_external_reactive_latency_benchmark import _request_host_close
    env=os.environ.copy();env.pop('QT_QPA_PLATFORM',None)
    process=subprocess.Popen([sys.executable,str(ROOT/'tools/random_target_tracking_host.py'),
        '--report',str(output/'external-readonly.json'),'--plane',prepared.get('movement_plane','horizontal'),
        '--scenario',prepared.get('scenario','static')],cwd=ROOT,env=env)
    hwnd=0;scenes=[]
    try:
        deadline=time.monotonic()+15;windows=WindowService()
        while not hwnd:
            matches=[w for w in windows.list_windows(include_noise=True) if w.title==TITLE]
            if len(matches)>1:raise RuntimeError('External window ambiguous; no capture or input started')
            if matches:hwnd=int(matches[0].hwnd)
            elif process.poll() is not None or time.monotonic()>deadline:raise RuntimeError('External window unavailable')
            else:time.sleep(.1)
        time.sleep(.75)
        service=CanonicalApplicationRunService(scene_state_projection_observer_factory=lambda _:lambda s:scenes.append(dict(s)))
        outcome=service.run(CanonicalApplicationRunRequest(project_path=prepared['readonly']['path'],
            execution_mode=APPLICATION_MODE_READONLY_LIVE_PERCEPTION,max_steps=200,run_timeout_ms=30000,
            operator_confirmed_real_input=False,source_surface='random_target_readonly_preview',event_retention=2000),
            detailed_view_projection=False)
        capture=outcome.service_diagnostics.get('capture_backend_product',{})
        report=dict(validation_tier='WINDOWS_READONLY_CAPTURE',receipt=outcome.receipt.to_dict(),
            capture=capture,scene_count=len(scenes),
            visited=getattr(outcome.result,'visited',[]),data_outputs=getattr(outcome.result,'data_outputs',{}),
            trace=outcome.run_trace.to_dict(),
            frames=[{'frame_id':s.get('frame_id'),'roles':[e.get('role') for e in s.get('entities',[])],
                     'readiness':s.get('navigation',{}).get('control_readiness'),'ui':s.get('ui',{})} for s in scenes],
            input_results=getattr(outcome.result,'input_results',{}),real_input_authorized=False)
        if prepared.get('scenario')=='composition':report['initial_effect_precheck']=composition_initial_state(scenes,hwnd)
        (output/'readonly-result.json').write_text(json.dumps(report,ensure_ascii=False,indent=2,default=str),encoding='utf-8')
        print('READONLY:',outcome.receipt.ok,'scenes',len(scenes),output/'readonly-result.json')
        return report
    finally:
        if process.poll() is None:
            _request_host_close(hwnd)
            try:process.wait(timeout=3)
            except subprocess.TimeoutExpired:process.terminate();process.wait(timeout=3)


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument('--prepare-only',action='store_true')
    mode.add_argument('--readonly-preview',action='store_true')
    parser.add_argument('--plane',choices=['horizontal','xy'],default='horizontal')
    parser.add_argument('--scenario',choices=['static',*DYNAMIC_SCENARIOS],default='static')
    args=parser.parse_args(argv)
    backend='dry_run'
    if not args.prepare_only and not args.readonly_preview:
        choices=[r for r in InputService().available_backends() if
                 (r['backend_id']=='bound_foreground_pynput' if args.scenario=='composition' else r['backend_id'].startswith('bound_foreground_'))]
        for i,r in enumerate(choices,1):print(i,r['backend_id'])
        selected=input('Choose explicit input backend number (blank cancels): ').strip()
        if not selected:return 2
        index=int(selected)-1
        if not 0<=index<len(choices):raise ValueError('Invalid input backend selection')
        backend=choices[index]['backend_id']
    output=ROOT/'runs/agent_checks/random_target_moveto_acceptance'/('run_'+time.strftime('%Y%m%d_%H%M%S')+'_'+uuid4().hex[:8])
    prepared=prepare(output,backend=backend,movement_plane=args.plane,scenario=args.scenario)
    print('Prepared normal Saved Blueprint:',prepared['movement']['path'])
    if args.prepare_only:return 0
    if args.readonly_preview:
        report=run_readonly_preview(prepared,output)
        return 0 if report['receipt']['ok'] and report.get('initial_effect_precheck',{'qualified':True})['qualified'] else 1
    try:
        report=run_live(prepared,output,backend)
    except (Exception,KeyboardInterrupt) as exc:
        failure=dict(qualified=False,exception_type=type(exc).__name__,reason=str(exc) or 'Interrupted',
                     input_issue_state='UNKNOWN',cleanup='Use canonical receipt if available; no success claim')
        (output/'failure.json').write_text(json.dumps(failure,ensure_ascii=False,indent=2),encoding='utf-8')
        print('NOT QUALIFIED:',failure,'Evidence:',output)
        return 1
    if report['qualified']:
        if args.plane=='xy':
            print('Planar color acceptance completed. No DNF or model approval is granted.')
            if args.scenario!='static':print('This qualifies only the selected dynamic scenario; no static 24-round rerun.')
            return 0
        print('Color gate passed. DNF still requires its own unique player/target, explicit transport, Runtime Admission and one GUI input authorization.')
        print('Use the existing Blueprint Studio for the already-prepared DNF movement. No automatic DNF input is performed.')
        from PySide6.QtWidgets import QApplication,QFileDialog
        app=QApplication.instance() or QApplication([])
        path,_=QFileDialog.getOpenFileName(None,'可选：在正常编辑器打开下一份受监督验收蓝图（不运行）',
            str(ROOT/'generated_blueprints'),'Saved Blueprint v2 (*.blueprint_v2.json)')
        if path:
            compile_saved_blueprint_product(path)
            from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
            KoyoriDesktopShellController(project_root=ROOT).launch_blueprint_studio(path)
    return 0 if report['qualified'] else 1


if __name__=='__main__':
    raise SystemExit(main())
