"""Planar contract and RGB-only canonical runs. Never physical input / WGC PASS."""
from collections import Counter
from dataclasses import replace
import json
from pathlib import Path
import time
from uuid import uuid4
from hashlib import sha256

import pytest
from test_continuous_pulse_dispatch_preparation import isolated_dispatch


@pytest.fixture
def group_dispatch(isolated_dispatch):
    """Explicit fixture authorization for four physical events, no product limit change."""
    driver,runtime,service,clock,config,events,advance=isolated_dispatch
    runtime.policy=replace(runtime.policy,max_action_burst=4)
    runtime.rate_tokens=4.0
    return isolated_dispatch
from test_random_target_moveto_acceptance import app, PaintedProduct, PaintedProvider, RecordingInput
from automation_studio.game_control_profile import SemanticControlAction as A
from automation_studio.controller_product import SupervisedSemanticPulseDriver
from automation_studio.blueprint_v2 import load_blueprint_v2,save_blueprint_v2
from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.canonical_application_run_service import (
    CanonicalApplicationRunRequest,APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
)
from tools.random_target_tracking_host import PlanarWorld
from tools.random_target_moveto_acceptance import prepare,summarize


def test_two_keys_share_hold_deadline_overlap_and_individual_receipts(group_dispatch):
    driver,_,_,clock,config,events,_=group_dispatch
    config['activation_delay']=.020
    # Remap both physical keys: the Controller/driver must not know WASD.
    driver.profile=replace(driver.profile,bindings=tuple(replace(b,binding={'a':'j','w':'i'}.get(b.binding,b.binding)) for b in driver.profile.bindings))
    assert driver.pulse_actions((A.MOVE_LEFT,A.MOVE_UP),70)
    assert [(op,key) for op,key,_ in events]==[('key_down','j'),('key_down','i'),('key_up','i'),('key_up','j')]
    assert events[1][2]<events[2][2] and events[2][2]==events[3][2]
    downs=[r for r in driver.receipts if r['phase']=='key_down']
    assert downs[0]['pulse_timing']['deadline_monotonic']==downs[1]['pulse_timing']['deadline_monotonic']
    assert downs[1]['pulse_timing']['sequential_issue_index']==1
    assert all(r['input_result']['metadata']['input_ownership_clean'] is False for r in downs)
    assert all(r['os_atomic_group'] is False for r in driver.receipts if r['phase'].startswith('key_'))
    assert driver.input_clean


@pytest.mark.parametrize('actions',[(A.MOVE_LEFT,A.MOVE_RIGHT),(A.MOVE_UP,A.MOVE_DOWN),
    (A.MOVE_UP,A.MOVE_UP),(A.ATTACK,A.MOVE_LEFT),()])
def test_invalid_group_never_issues(isolated_dispatch,actions):
    driver,_,_,_,_,events,_=isolated_dispatch
    assert not driver.pulse_actions(actions,70)
    assert not events and driver.input_clean


@pytest.mark.parametrize('fault',['focus','cancel','slow','exception'])
def test_second_key_failure_releases_every_attempted_key(isolated_dispatch,fault):
    driver,_,_,clock,config,events,_=isolated_dispatch
    config['activation_delay']=0
    original=driver.supervised_runtime.execute
    calls=[0]
    def execute(node,plan):
        if node.op=='key_down':
            calls[0]+=1
            if calls[0]==2:
                if fault=='focus':config['foreground_ok']=False
                if fault=='cancel':driver.supervised_runtime.human_takeover_requested=lambda:True
                if fault=='slow':clock[0]+=.2
                if fault=='exception':raise RuntimeError('unknown native issue')
        return original(node,plan)
    driver.supervised_runtime.execute=execute
    assert not driver.pulse_actions((A.MOVE_LEFT,A.MOVE_UP),70)
    ups=[r['physical_key'] for r in driver.receipts if r['phase']=='key_up']
    assert ups[:2]==['w','a']
    assert driver.input_clean is (fault!='focus')  # Focus check also blocks native release; UNKNOWN cleanup is retained.
    if fault=='exception':
        down=next(r for r in driver.receipts if r['phase']=='key_down' and r['physical_key']=='w')
        assert down['input_result']['input_issue_state']=='UNKNOWN' and down['real_input'] is None


def test_cancel_during_two_key_hold_and_cleanup_failure_are_truthful(isolated_dispatch):
    driver,_,_,_,config,events,_=isolated_dispatch
    config['activation_delay']=0
    config['after_sleep']=lambda:setattr(driver.supervised_runtime,'cancel_requested',lambda:True)
    assert not driver.pulse_actions((A.MOVE_RIGHT,A.MOVE_DOWN),70)
    assert {key for op,key,_ in events if op=='key_up'}=={'d','s'} and driver.input_clean


def test_release_failure_is_not_clean(group_dispatch):
    driver,_,_,_,config,events,_=group_dispatch
    config['activation_delay']=0;config['release_failures']=100
    assert not driver.pulse_actions((A.MOVE_LEFT,A.MOVE_UP),70)
    assert not driver.input_clean


def planar_plan(tmp_path,rounds=24):
    prepared=prepare(tmp_path/'case',backend='bound_foreground_pyautogui',movement_plane='xy')
    path=Path(prepared['movement']['path']);p=load_blueprint_v2(path)
    next(r for r in p.resources if r.resource_type=='capture_transport').value['provider_id']='mss_window_client'
    next(n for n in p.nodes if n.id=='round_gate').params['max_cycles']=rounds
    # XY now issues one authorized axis per fresh observation. Extend the
    # fixture tick budget, not the per-issue hold or the 7s round deadline.
    next(n for n in p.nodes if n.id=='move').params['max_ticks']=96
    save_blueprint_v2(p,path)
    return path


def run_pixels(path,world,fault=''):
    service=PaintedProduct(world,fault)
    if hasattr(world,'title'):
        service.window_service.info=replace(service.window_service.info,title=world.title,hwnd=5321)
    try:
        outcome=service.run(CanonicalApplicationRunRequest(project_path=path,
            execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,operator_confirmed_real_input=True,
            max_steps=5000,run_timeout_ms=240000,skip_wait=False,event_retention=30000),detailed_view_projection=False)
        world.advance(time.monotonic())
        assert outcome.service_diagnostics['capture_backend_product']['closed']
        assert outcome.service_diagnostics['capture_backend_product']['perception']['active_lease_count']==0
    finally:
        # Same ownership as the original painted-world tests: MSS closes its
        # adapter; the injected RGB fixture itself is owned by this caller.
        service.capture_provider.close()
    return outcome,service


@pytest.mark.parametrize('size,speeds,normalized',[
    ((640,480),(340.,340.),True),((1000,680),(260.,180.),False),
])
def test_eight_directions_three_times_two_scenes_via_pixels_unique_runner(app,tmp_path,size,speeds,normalized):
    path=planar_plan(tmp_path)
    world=PlanarWorld(rounds=24,width=size[0],height=size[1],speed_x=speeds[0],speed_y=speeds[1],normalize_diagonal=normalized)
    if not normalized:
        world.title='Independent planar scene';world.player_rgb=(230,180,30);world.target_rgb=(60,210,120)
        p=load_blueprint_v2(path)
        next(r for r in p.resources if r.resource_type=='window_binding').value['title_match']['value']=world.title
        # Change the formal color Observer configuration, never Controller code.
        profile=next(n for n in p.nodes if n.id=='observe').params['perception_profile']
        for o,color in zip(profile['observers'],[world.player_rgb,world.target_rgb]):o['params']['target_rgb']=list(color)
        save_blueprint_v2(p,path)
    outcome,service=run_pixels(path,world)
    report=summarize(outcome,world.report(),service.scenes)
    (tmp_path/'isolated-planar-result.json').write_text(json.dumps(report,default=str),encoding='utf-8')
    # Keep bounded machine evidence outside pytest's rotating temporary folders.
    # Never publish these generated receipts as source or Windows acceptance.
    evidence=Path('runs/agent_checks/moveto2d_isolated')/uuid4().hex
    evidence.mkdir(parents=True)
    compact={k:v for k,v in report.items() if k not in {'trace','scene_observations'}}
    compact['scene_observations']=[{k:s.get(k) for k in ['frame_id','observed_at_ms','coordinate_space','player','navigation']} for s in service.scenes]
    compact['scenario']=dict(size=size,speeds=speeds,normalized=normalized,colors=[getattr(world,'player_rgb',None),getattr(world,'target_rgb',None)])
    compact['source_sha256']={p:sha256(Path(p).read_bytes()).hexdigest() for p in ['automation_studio/controller_product.py','automation_studio/game_control_profile.py','automation_studio/semantic_action_executor.py','automation_studio/services/input_service.py','tools/random_target_tracking_host.py']}
    (evidence/'result.json').write_text(json.dumps(compact,default=str),encoding='utf-8')
    (evidence/'movement.blueprint_v2.json').write_bytes(path.read_bytes())
    assert outcome.receipt.ok,(outcome.receipt.error,[(r['controller']['reason'],r['controller'].get('final_distance')) for r in report['rounds']])
    assert report['qualified'],{k:v for k,v in report.items() if k not in {'trace','scene_observations','rounds'}}
    assert Counter(tuple(r['target_direction']) for r in world.rounds)==Counter({d:3 for d in world.DIRECTIONS})
    assert all(r['target_direction']==[(v>0)-(v<0) for v in r['initial_offset']] for r in world.rounds)
    assert all(r['controller']['movement_plane']=='xy' for r in report['rounds'])
    assert outcome.receipt.unique_runner and not outcome.receipt.second_runner
    assert not world.held and service.capture_provider.closed
    assert len({s['frame_id'] for s in service.scenes})>=48
    assert all(s['navigation']['control_readiness']['ok'] for s in service.scenes)
    groups=[r['controller']['receipts'] for r in report['rounds']]
    downs_by_action = [
        [item for item in action.get('payload', {}).get('input_receipts', [])
         if item.get('phase') == 'key_down']
        for group in groups for action in group
    ]
    assert downs_by_action and all(len(downs) == 1 for downs in downs_by_action)
    # The external world must observe both axes on diagonal rounds; do not
    # equate the input driver's separate dual-key capability with XY policy.
    diagonal_rounds = {r['round'] for r in world.rounds if all(r['target_direction'])}
    assert len(diagonal_rounds) == 12
    for number in diagonal_rounds:
        issued = {e['key'] for e in world.key_events if e['round'] == number and e['down']}
        assert issued & {'a', 'd'} and issued & {'w', 's'}, (number, issued)


@pytest.mark.parametrize('fault',['late_missing','late_ambiguous'])
def test_planar_visual_loss_or_ambiguity_stops_and_releases(app,tmp_path,fault):
    world=PlanarWorld(rounds=1,width=900,height=620)
    outcome,service=run_pixels(planar_plan(tmp_path,1),world,fault)
    if fault == 'late_missing':
        assert not outcome.receipt.ok and not world.finished
    else:
        # The original track may remain unambiguous after a distractor appears.
        # If successful, verify external contact with that ORIGINAL target.
        assert world.extra_target
        if outcome.receipt.ok:
            assert world.finished and world.current['collision'], world.report()
            assert len(world.rounds) == 1 and world.rounds[0]['collision']
    assert not world.held and service.capture_provider.closed
    assert outcome.receipt.terminal_cleanup_receipt['terminal_input_release_confirmed']


@pytest.mark.parametrize("scenario", ["arrival", "reappears", "blackout", "never_seen", "wall", "far", "disabled"])
def test_near_static_target_latch_uses_fresh_pixels_and_releases(app, tmp_path, scenario):
    class DoorWorld(PlanarWorld):
        def advance(self, now):
            super().advance(now)
            if scenario == "wall":
                self.player_x = min(self.player_x, 168)
            distance = self.target_x - self.player_x
            self.hidden_target = scenario == "never_seen" or distance < 110
            if scenario == "reappears" and distance <= 68:
                self.hidden_target = False
            if scenario == "blackout" and distance <= 24:
                self.player_rgb = (20, 24, 30)

    path = planar_plan(tmp_path, 1)
    project = load_blueprint_v2(path)
    move = next(node for node in project.nodes if node.id == "move")
    move.params.update(latch_target_on_occlusion=scenario != "disabled",
                       latch_max_distance_px=50 if scenario == "far" else 240,
                       stop_radius=15, arrival_confirmation_frames=1, stuck_tick_limit=2,
                       post_action_verify_attempts=2, reacquire_timeout_ms=0)
    if scenario == "reappears":
        temporal = next(item for item in project.resources if item.resource_type == "temporal_scene_profile")
        temporal.value["loss_tolerance_frames"] = 4
    if scenario == "never_seen":
        # Exercise MoveTo's own initial-frame gate even when an author wires
        # the Controller directly, with no scene-path condition in front.
        for edge in project.edges:
            if edge.kind == "exec" and edge.src_node == "observe":
                edge.dst_node = "move"
    if scenario == "blackout":
        from automation_studio.blueprint_v2 import BlueprintV2Edge, BlueprintV2Node
        from automation_studio.blueprint_v2.models import Position
        project.nodes.append(BlueprintV2Node("transition_wait", "core.wait", "过渡等待", Position(0, 0),
                                            {"seconds": .45}))
        project.edges.append(BlueprintV2Edge("transition_route", "exec", "move", "target_lost",
                                             "transition_wait", "exec_in"))
    save_blueprint_v2(project, path)

    world = DoorWorld(rounds=1, width=640, height=480, speed_x=340)
    world.player_x, world.player_y = 100, 240
    world.target_x, world.target_y = 270, 240
    outcome, service = run_pixels(path, world)
    control = outcome.result.data_outputs["move"]["controller_result"]
    assert control["input_clean"] and not world.held
    assert outcome.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
    assert service.capture_provider.closed
    downs = [event for event in world.key_events if event["down"]]
    if scenario == "arrival":
        assert control["ok"] and control["navigation_admission"]["target_latched"]
        assert abs(world.player_x - world.target_x) <= 15 and len(downs) >= 3
    elif scenario == "reappears":
        assert control["ok"] and not control["navigation_admission"].get("target_latched"), control["reason"]
        navigation = [scene["navigation"] for scene in service.scenes if scene.get("navigation")]
        assert len({nav["target_track_id"] for nav in navigation if nav.get("target_position")}) == 1
        assert any(not nav.get("target_position") for nav in navigation)
    elif scenario == "blackout":
        assert not control["verified"] and control["navigation_admission"]["latched_target_transition"]
        assert "transition_wait" in outcome.result.visited
        assert outcome.receipt.run_state == "completed"
    elif scenario == "wall":
        assert control["reason"] == "CONTINUOUS_MOVE_TO_STUCK_WITHOUT_PROGRESS"
        assert world.player_x == 168
    elif scenario == "never_seen":
        assert control["reason"] == "NAVIGATION_TARGET_MISSING" and not downs
    else:
        assert not control["ok"] and world.target_x - world.player_x > 15 and downs


@pytest.mark.parametrize("reobserve", [False, True])
def test_predispatch_observation_gap_only_reobserves_through_authored_route(app, tmp_path, monkeypatch, reobserve):
    from automation_studio.blueprint_v2 import BlueprintV2Edge, BlueprintV2Node
    from automation_studio.blueprint_v2.models import Position

    capture_frame = PaintedProvider.capture_frame
    inputs_at_reentry = []

    def one_missing_frame(self, **kwargs):
        if self.count == 2:
            inputs_at_reentry.append(len(self.world.key_events))
        if self.count != 1:
            return capture_frame(self, **kwargs)
        self.world.player_rgb = (20, 24, 30)
        self.world.hidden_target = True
        frame = capture_frame(self, **kwargs)
        del self.world.player_rgb
        self.world.hidden_target = False
        return frame

    monkeypatch.setattr(PaintedProvider, "capture_frame", one_missing_frame)
    path = planar_plan(tmp_path, 2)
    project = load_blueprint_v2(path)
    if reobserve:
        port = "observation_lost_before_input"
        project.nodes.append(BlueprintV2Node("observe_wait", "core.wait", "重新观察前等待", Position(0, 0),
                                            {"seconds": .05}))
        project.edges.extend([
            BlueprintV2Edge("gap_wait", "exec", "move", port, "observe_wait", "exec_in"),
            BlueprintV2Edge("gap_reobserve", "exec", "observe_wait", "success", "round_gate", "exec_in"),
        ])
    save_blueprint_v2(project, path)
    world = PlanarWorld(rounds=1, width=640, height=480, speed_x=340)
    world.player_x, world.player_y = 160, 240
    world.target_x, world.target_y = 280, 240
    outcome, _ = run_pixels(path, world)
    moves = [entry for entry in outcome.result.trace if entry.node_id == "move"]
    assert moves[0].detail == "NAVIGATION_PLAYER_MISSING"
    assert outcome.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
    assert not world.held
    if reobserve:
        assert inputs_at_reentry == [0]
        assert [entry.outcome for entry in moves] == ["observation_lost_before_input", "success"]
        assert outcome.receipt.ok and any(event["down"] for event in world.key_events)
    else:
        assert [entry.outcome for entry in moves] == ["failure"]
        assert not outcome.receipt.ok and not world.key_events


@pytest.mark.parametrize("scenario", ["stuck", "timeout", "stop", "cancel", "input_rejected"])
def test_only_clean_local_movement_failure_reenters_the_authored_budget(app, tmp_path, scenario):
    from automation_studio.blueprint_v2 import BlueprintV2Edge

    path = planar_plan(tmp_path, 2)
    project = load_blueprint_v2(path)
    move = next(node for node in project.nodes if node.id == "move")
    move.params.update(hold_mode="continuous_differential", hold_lease_ms=300,
                       stuck_tick_limit=2, max_duration_ms=300 if scenario == "timeout" else 4000)
    if scenario == "timeout":
        move.params["stuck_tick_limit"] = 20
    project.edges.append(BlueprintV2Edge("blocked_reentry", "exec", "move", "movement_blocked_released",
                                         "between_rounds", "exec_in"))
    save_blueprint_v2(project, path)

    world = PlanarWorld(rounds=2, width=640, height=480)
    world.speed_x = 0.  # The painted world's horizontal travel is blocked.
    world.player_x, world.player_y = 150, 220
    world.target_x, world.target_y = 390, 220
    service = PaintedProduct(world)
    request = CanonicalApplicationRunRequest(project_path=path,
        execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP, operator_confirmed_real_input=True,
        max_steps=40, run_timeout_ms=8000, skip_wait=False)
    ticket = service.reserve(request)
    if scenario in {"stop", "cancel"}:
        def interrupt(_request):
            assert service.command(ticket.run_id, scenario).accepted
        service.input_service.before_native_apply = interrupt
    if scenario == "input_rejected":
        def reject(_request):
            raise RuntimeError("recording transport rejected KeyDown")
        service.input_service.before_native_apply = reject
    try:
        outcome = service.execute(ticket)
    finally:
        service.capture_provider.close()

    assert outcome.receipt.unique_runner
    assert outcome.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"] and not world.held
    result = outcome.result
    if scenario in {"stuck", "timeout"}:
        assert result.visited.count("observe") == result.visited.count("between_rounds") == 2, result.error
        assert [entry.outcome for entry in result.trace if entry.node_id == "move"] == [
            "movement_blocked_released", "movement_blocked_released"]
        ctrl = result.data_outputs["move"]["controller_result"]
        assert ctrl["input_clean"] and not ctrl["ok"]
        assert ctrl["reason"] == ("CONTINUOUS_MOVE_TO_STUCK_WITHOUT_PROGRESS" if scenario == "stuck"
                                  else "CONTINUOUS_MOVE_TO_DEADLINE_EXCEEDED")
    else:
        assert "between_rounds" not in result.visited and result.visited.count("observe") == 1
        assert outcome.receipt.run_state == {"stop": "stopped", "cancel": "cancelled",
                                             "input_rejected": "failed"}[scenario]


def test_xy_author_keeps_not_armed_and_rejects_non_simultaneous_binding(tmp_path):
    path=planar_plan(tmp_path,1)
    p=load_blueprint_v2(path)
    assert not p.settings['real_input'] and p.settings['dry_run']
    controls=next(r for r in p.resources if r.resource_type=='game_control_profile')
    assert {b['semantic_action'] for b in controls.value['bindings']}=={'move_up','move_down','move_left','move_right'}
    assert all(b['simultaneous_allowed'] for b in controls.value['bindings'])
    controls.value['bindings'][0]['simultaneous_allowed']=False
    save_blueprint_v2(p,path)
    # Canonical materialization (not static compile) validates the actual group.
    service=PaintedProduct(PlanarWorld(rounds=1))
    outcome=service.run(CanonicalApplicationRunRequest(project_path=path,
        execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,operator_confirmed_real_input=True))
    assert not outcome.receipt.runner_started and 'XY_BINDINGS_INVALID' in outcome.receipt.error
    assert not service.input_service.requests


@pytest.mark.parametrize('change',[
    {'require_entity_evidence':False},{'target_mode':'action_target'},
    {'player_y_path':'unrelated.y'},{'axis_deadzone':100.},
    {'axis_deadzone':float('nan')},{'recovery_policy':{'enabled':True}},
])
def test_xy_requires_strict_same_frame_contract_and_bounded_deadzone(change):
    from automation_studio.controller_product import _validate_authorable_continuous_move_to_params,ControllerProductError
    params=dict(movement_plane='xy',require_entity_evidence=True,stop_radius=18.)
    params.update(change)
    with pytest.raises((ControllerProductError,ValueError)):_validate_authorable_continuous_move_to_params(params)


def test_target_replacement_is_not_silently_followed(app,tmp_path):
    from test_random_target_moveto_acceptance import PaintedProvider
    world=PlanarWorld(rounds=1,width=900,height=620)
    service=PaintedProduct(world)
    class ReplacingProvider(PaintedProvider):
        def capture_frame(self,**kw):
            if self.count==3:self.world.target_x=50.;self.world.target_y=90.
            return super().capture_frame(**kw)
    provider=ReplacingProvider(world);service.capture_provider=provider
    try:
        outcome=service.run(CanonicalApplicationRunRequest(project_path=planar_plan(tmp_path,1),
            execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,operator_confirmed_real_input=True,
            run_timeout_ms=10000,event_retention=2000),detailed_view_projection=False)
        assert not outcome.receipt.ok and outcome.receipt.runner_started
        assert 'IDENTITY_CHANGED' in outcome.receipt.error or 'NOT_CURRENT_TRACK' in outcome.receipt.error
        assert not world.held and outcome.receipt.terminal_cleanup_receipt['terminal_input_release_confirmed']
    finally:provider.close()


def test_qt_existing_author_can_publish_xy_without_arming(app,tmp_path,monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from automation_studio.ui_qt.dialogs.navigation_trials_dialog import NavigationTrialsDialog
    paths=prepare(tmp_path/'source')
    monkeypatch.setattr(QMessageBox,'question',lambda *a,**k:QMessageBox.Yes)
    dialog=NavigationTrialsDialog(source_path=paths['source'],input_template_path=paths['source'])
    dialog.plane.setCurrentIndex(1);dialog.movement_scope.setCurrentIndex(1)
    assert dialog.up_key.isEnabled() and '二维' in dialog.scope_hint.text()
    dialog.create.click()
    assert dialog.result_paths
    p=load_blueprint_v2(dialog.result_paths['movement']['path'])
    assert next(n for n in p.nodes if n.id=='move').params['movement_plane']=='xy'
    assert not p.settings['real_input'] and not p.meta['input_armed']
    assert compile_saved_blueprint_product(dialog.result_paths['movement']['path']).plan.meta['runtime_plan_handbuilt'] is False
    dialog.close()


def test_two_event_burst_rejects_group_release_but_attempts_owner_cleanup(isolated_dispatch):
    driver,_,_,_,config,events,_=isolated_dispatch
    config['activation_delay']=0
    assert not driver.pulse_actions((A.MOVE_LEFT,A.MOVE_UP),70)
    assert any('RATE_BUDGET_EXHAUSTED' in r.get('dispatch_detail','') for r in driver.receipts)
    assert {key for op,key,_ in events if op=='key_up'}=={'a','w'}
    assert driver.input_clean


@pytest.mark.parametrize('bad',[23,'move_left',{},[],['move_left','move_right']])
def test_malformed_semantic_group_returns_failure_before_input(bad):
    from test_v4224_semantic_action_executor import _envelope
    from automation_studio.semantic_action_product_path_v4224 import SimulatedSemanticActionWorld,_make_executor
    from automation_studio.runtime_plan.run_control import RunControl
    world=SimulatedSemanticActionWorld(mode='open_menu')
    executor,driver=_make_executor(world,owner='invalid-group')
    envelope=_envelope(intent_kind='move_left',verification={'path':'ui.menu_open','operator':'eq','expected':True})
    envelope['payload']['semantic_actions']=bad
    receipt=executor(envelope=envelope,node=None,plan=None,run_control=RunControl(run_id='invalid-group'))
    assert receipt.status=='FAILED' and not world.menu_open and driver.input_clean
