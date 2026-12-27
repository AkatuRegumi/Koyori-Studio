"""Controlled pixel detections and recording IO only; no Windows/live qualification."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from dataclasses import replace
import time
import json
import pytest

from automation_studio.nodes.builtin import default_registry
from automation_studio.unified_perception import ObserverOutputProfile


def test_formal_target_anchor_choices_include_bottom_center():
    param = next(p for p in default_registry().get('target.from_recognition').params if p.name == 'anchor')
    assert 'bottom_center' in param.choices


def test_observer_output_has_explicit_per_role_anchor_without_default_drift():
    old = dict(kind='entity_position', entity_role='player', entity_id='player', scene_path='',
               present_value=True, measurement_unit='ratio')
    assert ObserverOutputProfile.from_dict(old).to_dict() == old
    configured = dict(old, position_anchor='bottom_center', position_offset_y=-3)
    output = ObserverOutputProfile.from_dict(configured).to_dict()
    assert output['position_anchor'] == 'bottom_center'
    assert output['position_offset_y'] == -3


@pytest.mark.parametrize('anchor', ['center', 'bottom_center'])
def test_actual_pixel_recognition_to_action_target_saved_product(tmp_path, anchor):
    from automation_studio.blueprint_v2.demo import make_headless_template_action_target_dry_run_demo_project
    from automation_studio.blueprint_v2 import save_blueprint_v2
    from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product, RuntimeServiceBundle
    from automation_studio.canonical_application_run_service import CanonicalApplicationRunService, CanonicalApplicationRunRequest
    from automation_studio.runtime_plan.headless_template_action_target import _make_synthetic_frame_and_template
    from automation_studio.runtime_plan.headless_template_runtime import build_gated_headless_template_probe_executor
    frame, template, _ = _make_synthetic_frame_and_template(tmp_path)
    bp = make_headless_template_action_target_dry_run_demo_project()
    bp.settings.update(dry_run=True, real_input=False, real_perception=True)
    bp.nodes = [n for n in bp.nodes if n.id != 'click_target']
    bp.edges = [e for e in bp.edges if e.src_node != 'click_target' and e.dst_port != 'target']
    next(e for e in bp.edges if e.src_node == 'target_from_match' and e.src_port == 'success').dst_node = 'log_done'
    next(n for n in bp.nodes if n.id == 'template_asset').params['path'] = str(template)
    next(n for n in bp.nodes if n.id == 'target_from_match').params.update(anchor=anchor, offset_x=2, offset_y=-3)
    path = tmp_path / 'template-anchor.json';save_blueprint_v2(bp,path)
    compiled = compile_saved_blueprint_product(path)
    executor = build_gated_headless_template_probe_executor(compiled.plan, project_root=tmp_path,
        require_real_capture=False, allow_synthetic_fallback=False, frame_provider=lambda _: frame)
    outcome = CanonicalApplicationRunService().run(CanonicalApplicationRunRequest(project_path=path),
        services=RuntimeServiceBundle(probe_executor=executor))
    assert outcome.receipt.ok, outcome.receipt.error
    rec = outcome.result.recognition_results['template_match']
    box = rec['box']
    from automation_studio.runtime_plan.runner import _recognition_anchor_xy
    x, y, source = _recognition_anchor_xy(rec, anchor)
    assert box and source == 'box.' + anchor
    target = outcome.result.action_targets['target_from_match']
    assert (target['x'], target['y']) == (x+2, y-3)
    assert target['coordinate_space'] == rec['coordinate_space'] == 'screen'
    assert target['metadata']['anchor_source'] == source
    # Inline recognition publishes its EventBus identity before building the target.
    assert rec['event_id'] and rec['event_id'] == rec['detection_event_id']
    assert target['metadata']['recognition'] == rec
    assert not outcome.result.input_results


class AnchorPixels:
    """RGB fixture using the existing provider contract; never a position service."""
    provider_id = 'controlled_anchor_rgb'
    def __init__(self, world, changing):
        self.world, self.changing, self.count, self.closed = world, changing, 0, False
        self.rendered = {}
    def capture_frame(self, *, region, frame_id):
        from PySide6.QtGui import QImage, QPainter, QColor
        from automation_studio.runtime_plan.capture_contract import FrameSnapshot
        from types import SimpleNamespace
        self.count += 1
        self.world.advance(time.monotonic())
        if self.changing: self.world.target_x += 2
        image = QImage(self.world.width, self.world.height, QImage.Format_ARGB32)
        image.fill(QColor(25, 25, 30))
        p = QPainter(image)
        ph = (60 if self.count % 2 else 100) if self.changing else 100
        th = (24 if self.count % 2 else 40) if self.changing else 24
        # A wide red rectangle can bisect the 24px blue player near arrival,
        # creating two genuine color components in this positive fixture.
        # Keep the target independently detectable without fragmenting player.
        tw = 8
        self.rendered[str(frame_id)] = dict(
            player=dict(x=int(self.world.player_x)-12, y=int(self.world.player_y)-ph, width=24, height=ph),
            target=dict(x=int(self.world.target_x)-tw//2, y=int(self.world.target_y)-th//2, width=tw, height=th))
        # Different visual heights; player bottom edge is its external stance.
        p.fillRect(int(self.world.player_x)-12, int(self.world.player_y)-ph, 24, ph, QColor(40,120,230))
        p.fillRect(int(self.world.target_x)-tw//2, int(self.world.target_y)-th//2, tw, th, QColor(230,50,50))
        p.end()
        return SimpleNamespace(ok=True, captured=True, error='', frame=FrameSnapshot(
            width=image.width(), height=image.height(), pixel_format='BGRA', data=bytes(image.bits()),
            bytes_per_line=image.bytesPerLine(), frame_id=frame_id, source=self.provider_id,
            provider_id=self.provider_id, coordinate_space='window_client', region=region,
            metadata={'backend_generation':1, 'device_generation':1}))
    def close(self, *args, **kwargs): self.closed = True


@pytest.mark.parametrize('changing,size', [(False,(640,480)), (True,(920,620))])
def test_independent_bbox_anchors_through_visual_scene_temporal_and_runner(app, tmp_path, changing, size):
    from tests.test_continuous_move_to_2d import planar_plan
    from tests.test_random_target_moveto_acceptance import PaintedProduct, RecordingInput
    from tools.random_target_tracking_host import PlanarWorld
    from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
    from automation_studio.canonical_application_run_service import CanonicalApplicationRunRequest, APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP
    from automation_studio.services.input_service import InputService, InputBackend
    path = planar_plan(tmp_path, rounds=1)
    bp = load_blueprint_v2(path)
    move = next(n for n in bp.nodes if n.id == 'move')
    # The changing-height case checks bbox anchor projection, not melee
    # collision. Stop before the two opaque colored sprites overlap: their
    # occlusion can legitimately split one RGB component into two accepted
    # candidates, which navigation must reject as ambiguous rather than
    # arbitrarily selecting one.
    move.params.update(max_ticks=70, max_duration_ms=10000,
                       **({'stop_radius': 150} if changing else {}))
    if not changing:
        next(r for r in bp.resources if r.resource_type=='capture_source').value['roi'] = dict(
            unit='normalized', x=.05, y=.05, width=.9, height=.9)
    observers = next(n for n in bp.nodes if n.id == 'observe').params['perception_profile']['observers']
    for o, role, color, anchor in zip(observers, ['player','target'], [(40,120,230),(230,50,50)], ['bottom_center','center']):
        o['params']['target_rgb'] = list(color)
        o['output'].update(position_anchor=anchor, position_offset_y=-2 if role=='player' else 0)
    if changing:
        # The second scene uses the normal typed resource edge, not only inline
        # node parameters. Save/reopen/compile must preserve each role's anchor.
        from copy import deepcopy
        from automation_studio.blueprint_v2 import BlueprintV2Resource, BlueprintV2Node, BlueprintV2Edge
        profile = deepcopy(next(n for n in bp.nodes if n.id=='observe').params['perception_profile'])
        profile['profile_id'] = 'controlled_anchor_profile'
        bp.resources.append(BlueprintV2Resource('anchor_profile','observer_profile',value=profile))
        bp.nodes.append(BlueprintV2Node('anchor_profile_node','resource.observer_profile',params={'resource_id':'anchor_profile'}))
        bp.edges.append(BlueprintV2Edge('anchor_profile_edge','resource','anchor_profile_node','observer_profile','observe','observer_profile'))
    save_blueprint_v2(bp,path)
    world = PlanarWorld(rounds=1, width=size[0], height=size[1], speed_x=300, speed_y=300)
    world.player_x, world.player_y = 80, 350
    world.target_x, world.target_y = 370 if not changing else 550, 210
    product = PaintedProduct(world);product.capture_provider = AnchorPixels(world, changing)
    if changing: product.window_service.info = replace(product.window_service.info, dpi=144)
    recorder = RecordingInput(world)
    class Backend(InputBackend):
        name = 'bound_foreground_pyautogui'
        def execute(self, r): return recorder.execute(r)
    product.input_service = InputService();product.input_service.register_backend(Backend())
    try:
        outcome = product.run(CanonicalApplicationRunRequest(project_path=path,
            execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
            operator_confirmed_real_input=True, max_steps=5000, run_timeout_ms=15000,
            event_retention=4000), detailed_view_projection=False)
    finally: product.capture_provider.close()
    control = outcome.result.data_outputs.get('move',{}).get('controller_result',{}) if outcome.result else {}
    if not outcome.receipt.ok:
        # Keep the failure informative without pytest recursively repr'ing
        # a multi-megabyte run receipt containing all SceneStates.
        failed = [(scene.get('frame_id'),
                   scene.get('navigation', {}).get('control_readiness', {}).get('reason'),
                   {role:sum(e.get('role')==role and e.get('visible') is True
                             for e in scene.get('entities', []))
                    for role in ('player', 'target')})
                  for scene in product.scenes
                  if scene.get('navigation', {}).get('control_readiness', {}).get('ok') is not True]
        pytest.fail(f"ANCHOR_VISUAL_RUN_FAILED reason={control.get('reason')} "
                    + f"error={outcome.receipt.error} invalid_scenes={failed[:8]}",
                    pytrace=False)
    assert control['reason'] == 'continuous_move_to_arrived' and control['arrival_confirmations'] >= 2
    assert outcome.receipt.unique_runner and outcome.result.visited.count('move') == 1
    assert not world.held and outcome.receipt.terminal_cleanup_receipt['terminal_input_release_confirmed']
    tracks, heights, positions = set(), set(), set()
    for scene in product.scenes:
        nav = scene['navigation']['control_readiness']
        assert nav['ok'] and scene['coordinate_space'] == 'window_client'
        tracks.add((nav['identity']['player_track_id'],nav['identity']['target_track_id']))
        for r in scene['perception']['resolved_evidence']:
            if r['output_kind'] != 'entity_position': continue
            box=r['resolved_bbox'];pr=r['source_provenance'][0]['position_projection']
            expected_box = dict(product.capture_provider.rendered[str(scene['frame_id'])][r['semantic_role']])
            if not changing:
                # Existing window-client source-frame coordinates are ROI-local.
                # This task preserves that origin/ROI metadata, not a full-window
                # re-projection or a new coordinate transform.
                expected_box['x'] -= int(world.width*.05)
                expected_box['y'] -= int(world.height*.05)
            assert box == expected_box
            expected_y=box['y']+box['height'] if r['semantic_role']=='player' else box['y']+box['height']/2
            assert pr['anchor_position'] == {'x':box['x']+box['width']/2,'y':expected_y}
            assert r['resolved_position'] == pr['navigation_position']
            if r['semantic_role']=='player':
                assert r['resolved_position']['y']==expected_y-2
                assert expected_y-pr['detection_position']['y']>25
                heights.add(box['height'])
            assert r['frame_id']==scene['frame_id'] and r['coordinate_space']=='window_client'
        positions.add(scene['navigation']['target_position']['x'])
    assert len(tracks)==1
    if changing: assert len(heights)>1 and len(positions)>3
    (tmp_path/'controlled-anchor-result.json').write_text(json.dumps(dict(
        qualification='CONTROLLED_RGB_RECORDING_ONLY',physical_input_count=0,changing=changing,
        size=size,player_anchor='bottom_center',player_offset_y=-2,target_anchor='center',
        frames=len(product.scenes),player_bbox_heights=sorted(heights),
        target_positions=len(positions),track_pairs=len(tracks),reason=control['reason'],
        pulses=control['atomic_action_count'],terminal_release=True)),encoding='utf-8')


@pytest.mark.parametrize('player_y', [210, 240])
def test_anchor_fixture_overlap_keeps_one_component_per_role(app, player_y):
    """A target passing through the player must not split this positive RGB fixture."""
    import numpy as np
    from tools.random_target_tracking_host import PlanarWorld
    from automation_studio.unified_perception import _component_instances_from_mask

    world = PlanarWorld(rounds=1, width=640, height=480)
    world.player_x, world.player_y = 370, player_y
    world.target_x, world.target_y = 370, 210
    provider = AnchorPixels(world, False)
    frame = provider.capture_frame(region=(0, 0, world.width, world.height), frame_id='overlap').frame
    pixels = np.frombuffer(frame.data, dtype=np.uint8).reshape(world.height, frame.bytes_per_line)
    pixels = pixels[:, :world.width * 4].reshape(world.height, world.width, 4)
    for role, rgb in [('player', (40, 120, 230)), ('target', (230, 50, 50))]:
        # QImage.Format_ARGB32 is BGRA in the little-endian Windows test host.
        mask = np.all(pixels[:, :, :3] == np.asarray(rgb[::-1], dtype=np.uint8), axis=2)
        instances, complete, _ = _component_instances_from_mask(
            mask, min_pixels=80, max_instances=64, connectivity=8)
        assert complete and len(instances) == 1, (role, [v.bbox for v in instances])
        expected = provider.rendered['overlap'][role]
        assert instances[0].bbox == tuple(expected[key] for key in ('x', 'y', 'width', 'height'))


@pytest.fixture
def app():
    pytest.importorskip('PySide6')
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.mark.parametrize('anchor', ['feet', 'BOTTOM_CENTER'])
def test_invalid_observer_anchor_rejected(anchor):
    with pytest.raises(ValueError, match='position_anchor'):
        ObserverOutputProfile.from_dict(dict(kind='entity_position', position_anchor=anchor))


def test_bottom_center_requires_bbox_instead_of_point_fallback():
    from automation_studio.runtime_plan.runner import _recognition_anchor_xy
    assert _recognition_anchor_xy({'point':{'x':20,'y':30}}, 'center')[:2] == (20,30)
    assert _recognition_anchor_xy({'point':{'x':20,'y':30}}, 'bottom_center')[:2] == (None,None)


@pytest.mark.parametrize('anchor,expected', [('center',(20,35)),('top_left',(10,20)),
    ('top_right',(31,20)),('bottom_left',(10,51)),('bottom_right',(31,51)),('bottom_center',(20,51))])
def test_existing_edge_convention_and_integer_action_target_compatibility(anchor, expected):
    from automation_studio.runtime_plan.runner import _recognition_anchor_xy
    rec={'box':dict(x=10,y=20,width=21,height=31)}
    assert _recognition_anchor_xy(rec,anchor)[:2]==expected


@pytest.mark.parametrize('fault,reason', [('missing_box','position_anchor_bbox_required'),
                                         ('wrong_space','coordinate_space_mismatch')])
def test_resolution_rejects_missing_geometry_and_coordinate_mix(fault, reason):
    from automation_studio.evidence_resolution import EvidenceResolver, EvidenceResolutionProfile
    resolver=EvidenceResolver(EvidenceResolutionProfile.from_dict(dict(profile_id='anchor-negative',
        required_coordinate_space='window_client', max_evidence_age_ms=100, minimum_confidence=.5)))
    manifest=dict(frame_id=1,frame_age_ms=5,backend_id='b',backend_generation=2,device_generation=3,window_generation=4)
    envelope=dict(event_id='event',frame_id='1',scope='perception',source_type='observer',source_node='observer',
        source_op='rgb_color_region',timestamp_monotonic=10.,expires_at_monotonic=11.,
        coordinate_space='screen' if fault=='wrong_space' else 'window_client',
        payload=dict(confidence=.8,output=dict(kind='entity_position',entity_role='target',entity_id='t',
                     position_anchor='bottom_center'),point=dict(x=10,y=20)),
        target_provenance=dict(backend_id='b',backend_generation=2,device_generation=3,window_generation=4,
                              observer_id='observer',observer_type='rgb_color_region'))
    if fault!='missing_box':envelope['payload']['box']=dict(x=5,y=10,width=10,height=20)
    resolved=resolver.resolve([envelope],frame_manifest=manifest,now_monotonic=10.01)[0]
    assert resolved.status=='rejected' and resolved.resolution_reason==reason
    if fault=='missing_box':assert resolved.resolved_position is None


def test_saved_target_without_box_fails_without_input(tmp_path):
    from automation_studio.blueprint_v2 import BlueprintV2Project, BlueprintV2Node as Node, BlueprintV2Edge as Edge, save_blueprint_v2
    from automation_studio.canonical_application_run_service import CanonicalApplicationRunService, CanonicalApplicationRunRequest
    p=BlueprintV2Project(name='missing-bbox negative',entry_node='point',
        settings=dict(dry_run=True,real_input=False),nodes=[Node('point','data.literal',params={'value':
            dict(matched=True,point=dict(x=20,y=30),coordinate_space='window_client')}),
            Node('target','target.from_recognition',params=dict(anchor='bottom_center'))],
        edges=[Edge('next','exec','point','success','target','exec_in'),Edge('rec','data','point','value','target','recognition')])
    path=tmp_path/'missing-bbox.json';save_blueprint_v2(p,path)
    outcome=CanonicalApplicationRunService().run(CanonicalApplicationRunRequest(project_path=path))
    assert not outcome.receipt.ok and outcome.receipt.runner_started
    assert not outcome.result.input_results


def test_invalid_saved_target_anchor_is_rejected_by_standard_compiler(tmp_path):
    from automation_studio.blueprint_v2 import BlueprintV2Project, BlueprintV2Node, save_blueprint_v2
    from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
    p=BlueprintV2Project(name='invalid-anchor',entry_node='target',nodes=[
        BlueprintV2Node('target','target.from_recognition',params={'anchor':'feet'})])
    path=tmp_path/'invalid.json';save_blueprint_v2(p,path)
    with pytest.raises(ValueError,match='PARAM_CHOICE_INVALID'):
        compile_saved_blueprint_product(path)
