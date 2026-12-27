"""Rendered pixels/recording IO only; no DNF, real WGC, model load or OS input."""
from dataclasses import replace
import json
import pytest

from tests.test_random_target_moveto_acceptance import app, PaintedProduct, PaintedProvider
from tests.test_continuous_move_to_2d import planar_plan
from tools.random_target_tracking_host import PlanarWorld
from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
from automation_studio.continuous_navigation_authoring import create_continuous_navigation_trials
from automation_studio.canonical_application_run_service import (
    CanonicalApplicationRunRequest, APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
    APPLICATION_MODE_READONLY_LIVE_PERCEPTION,
)
from automation_studio.perception_telemetry import BoundedPerceptionTelemetry, PerceptionTelemetryProfile


SCENES = [((640, 480), ((32, 96, 255), (255, 64, 64))),
          ((920, 620), ((220, 170, 40), (50, 210, 130)))]


def configured_scene(tmp_path, size, colors):
    path = planar_plan(tmp_path, rounds=1)
    bp = load_blueprint_v2(path)
    profile = next(n for n in bp.nodes if n.id == 'observe').params['perception_profile']
    for observer, color in zip(profile['observers'], colors):
        observer['params']['target_rgb'] = list(color)
    temporal = next(r for r in bp.resources if r.resource_type == 'temporal_scene_profile')
    temporal.value.update(association_distance_px=48, replacement_distance_px=160,
                          loss_tolerance_frames=0, max_retained_age_ms=750)
    world = PlanarWorld(rounds=1, width=size[0], height=size[1])
    world.player_rgb, world.target_rgb = colors
    world.player_x, world.player_y = size[0] * .25, size[1] * .75
    world.target_x, world.target_y = size[0] * .7, size[1] * .25
    return path, bp, profile, world


@pytest.mark.parametrize('size,colors', SCENES)
@pytest.mark.parametrize('motion', ['target_jump', 'common_translation'])
def test_large_visual_discontinuity_does_not_reuse_movement_identity(app, tmp_path, size, colors, motion):
    path, bp, _, world = configured_scene(tmp_path, size, colors)
    next(n for n in bp.nodes if n.id == 'move').params.update(reacquire_timeout_ms=500)
    save_blueprint_v2(bp, path)
    product = PaintedProduct(world)
    class Provider(PaintedProvider):
        def capture_frame(self, **kw):
            if self.count == 5:
                if motion == 'target_jump': world.target_x -= 247
                else:
                    world.player_x -= 120
                    world.target_x -= 120
                self.downs_at_change = sum(e['down'] for e in world.key_events)
            return super().capture_frame(**kw)
    provider = Provider(world); product.capture_provider = provider
    try:
        out = product.run(CanonicalApplicationRunRequest(project_path=path,
            execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
            operator_confirmed_real_input=True, run_timeout_ms=15000, max_steps=5000))
    finally: provider.close()
    control = out.result.data_outputs['move']['controller_result']
    (tmp_path/'receipt.json').write_text(json.dumps(dict(receipt=out.receipt.to_dict(),
        controller=control, scenes=product.scenes), default=str), encoding='utf-8')
    assert out.receipt.unique_runner and not out.second_runner and not out.receipt.ok
    assert control['reason'] == 'NAVIGATION_TASK_IDENTITY_CHANGED', control['reason']
    assert provider.downs_at_change == sum(e['down'] for e in world.key_events)
    assert not world.held and out.receipt.terminal_cleanup_receipt['terminal_input_release_confirmed']
    selections = [s['perception']['temporal_scene_state']['role_selections'] for s in product.scenes]
    assert selections[-1]['target']['track_id'] != selections[0]['target']['track_id']
    for s in product.scenes:
        selected = s['perception']['temporal_scene_state']['role_selections']['target']
        entity = next(e for e in s['entities'] if e['track_id'] == selected['track_id'])
        assert s['navigation']['target_position'] == entity['position']


@pytest.mark.parametrize('size,colors', SCENES)
@pytest.mark.parametrize('cycles', [17, 24])
def test_nearby_targets_stay_distinct_and_existing_telemetry_respects_sample_count(app, tmp_path, size, colors, cycles):
    path, bp, profile, world = configured_scene(tmp_path, size, colors)
    profile['diagnostics'] = dict(telemetry=dict(enabled=True))
    save_blueprint_v2(bp, path)
    paths = create_continuous_navigation_trials(path, input_template_path=path,
        movement_plane='xy', movement_scope='window_relative_xy')
    readonly = load_blueprint_v2(paths['readonly']['path'])
    next(n for n in readonly.nodes if n.id == 'sample_gate').params['max_cycles'] = cycles
    # This test measures perception continuity, not eligibility to drive a
    # multiply-observed target. Author the saved read-only Blueprint to gate
    # on current Temporal evidence; navigation authority must remain denied.
    next(n for n in readonly.nodes if n.id == 'check').params['path'] = 'perception.temporal_scene_state.ok'
    # Existing core.wait authoring, not a new sampler or control frequency.
    next(n for n in readonly.nodes if n.id == 'wait').params['seconds'] = .01
    save_blueprint_v2(readonly, paths['readonly']['path'])
    product = PaintedProduct(world)
    class Provider(PaintedProvider):
        def capture_frame(self, **kw):
            result = super().capture_frame(**kw)
            # A second visible body approaches the first while remaining separate.
            # The fixture only renders; Temporal still owns every association.
            pixels = bytearray(result.frame.data)
            x = int(world.target_x + max(40, size[0]*.15-self.count*6))
            y = int(world.target_y-10)
            for dy in range(20):
                for dx in range(24):
                    k = (y+dy)*result.frame.bytes_per_line+(x+dx)*4
                    pixels[k:k+4] = bytes((*world.target_rgb[::-1], 255))
            result.frame = replace(result.frame, data=bytes(pixels))
            return result
    provider = Provider(world); product.capture_provider = provider
    telemetry = BoundedPerceptionTelemetry(PerceptionTelemetryProfile(enabled=True))
    request = CanonicalApplicationRunRequest(project_path=paths['readonly']['path'],
        execution_mode=APPLICATION_MODE_READONLY_LIVE_PERCEPTION, max_steps=250, run_timeout_ms=15000)
    services = replace(product._build_application_services(request),
                       perception_diagnostics_observer=telemetry.record_cycle)
    try: out = product.run(request, services=services)
    finally: provider.close()
    assert out.receipt.ok, out.receipt.error
    assert out.receipt.unique_runner and not world.key_events
    tracks = []
    for s in product.scenes:
        entities = [e for e in s['entities'] if e['role'] == 'target']
        assert len(entities) == len({e['track_id'] for e in entities}) == 2
        selected = s['perception']['temporal_scene_state']['role_selections']['target']
        assert s['navigation']['target_track_id'] == selected['track_id']
        admission = s['navigation']['control_readiness']
        assert admission['ok'] is False and admission['reason'] == 'NAVIGATION_TARGET_AMBIGUOUS', admission
        tracks.append(selected['track_id'])
    assert len(set(tracks)) == 1
    summary = telemetry.summary()
    (tmp_path/'telemetry.json').write_text(json.dumps(summary), encoding='utf-8')
    assert summary['measurement_cycle_count'] == cycles and summary['metrics']
    for metric in summary['metrics'].values():
        assert metric['p50']['value'] is not None
        assert metric['rolling_sample_count'] == cycles
        # The existing contract retains descriptive values but labels small
        # samples low_confidence. Such values do not qualify a P95 conclusion.
        assert metric['p95']['status'] == ('available' if cycles >= 20 else 'low_confidence')
