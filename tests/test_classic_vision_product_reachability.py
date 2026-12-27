"""Canonical classic probes consume actual fixture pixels, never mock params."""
from dataclasses import replace
import pytest

from automation_studio.blueprint_v2 import (
    BlueprintV2Project, BlueprintV2Node, BlueprintV2Edge, BlueprintV2Resource,
    save_blueprint_v2,
)
from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_READONLY_LIVE_PERCEPTION, CanonicalApplicationRunService, CanonicalApplicationRunRequest,
)
from automation_studio.runtime_plan.capture_contract import FrameSnapshot
from automation_studio.runtime_plan.headless_screen_capture import ScreenHeadlessCaptureResult


COLOR_SPECS = ['vision.color_match', 'vision.wait_color_match',
               'vision.multi_color_match', 'vision.wait_multi_color_match',
               'watcher.color_match', 'watcher.multi_color_match']


class Pixels:
    def __init__(self, hit_at=1, color=(220, 35, 180), point=(40, 24)):
        self.hit_at, self.color, self.point = hit_at, color, point
        self.calls = 0
        self.closed = False

    def is_available(self):
        return True

    def capture_frame(self, *, region=None, frame_id=1):
        self.calls += 1
        data = bytearray(b'\x10\x20\x30' * (320*240))
        if self.calls >= self.hit_at:
            x, y = self.point
            r, g, b = self.color
            data[(y*320+x)*3:(y*320+x)*3+3] = bytes((r, g, b))
        return FrameSnapshot(width=320, height=240, pixel_format='RGB', data=bytes(data), bytes_per_line=960,
            frame_id=self.calls, provider_id='wgc_window', source='synthetic_isolated_fixture',
            coordinate_space='window_client', region=(0, 0, 320, 240),
            metadata={'synthetic_test': True})

    def close(self, reason=''):
        self.closed = True


def project(spec, *, real=False, color=(220, 35, 180), point=(40, 24)):
    value = {'schema': 'capture_source_resource_v0_1', 'source_id': 'fixture-source',
        'source_kind': 'window_client', 'target_role': 'primary', 'window_binding_id': '',
        'coordinate_space': 'window_client',
        'roi': {'unit': 'normalized', 'x': 0, 'y': 0, 'width': 1, 'height': 1}}
    points = [{'x': point[0], 'y': point[1], 'color': '#%02X%02X%02X' % color}]
    params = {'coordinate_space': 'window_client'}
    if 'wait_' in spec or spec.startswith('watcher.'):
        params.update(timeout=.05, interval=.005)
    return BlueprintV2Project(name='generic pixel evidence', entry_node='start',
        settings={'dry_run': True, 'real_input': False, 'real_perception': real},
        nodes=[BlueprintV2Node('start', 'core.start'),
            BlueprintV2Node('source_node', 'resource.capture_source', params={'resource_id': 'source'}),
            BlueprintV2Node('points', 'resource.color_point_set', params={'points': points, 'space': 'window_client'}),
            BlueprintV2Node('probe', spec, params=params),
            BlueprintV2Node('done', 'core.log', params={'message': 'matched'})],
        resources=[BlueprintV2Resource(id='source', resource_type='capture_source', value=value)],
        edges=[BlueprintV2Edge('start_probe', 'exec', 'start', 'success', 'probe', 'exec_in'),
            BlueprintV2Edge('probe_done', 'exec', 'probe', 'success', 'done', 'exec_in'),
            BlueprintV2Edge('source_probe', 'resource', 'source_node', 'capture_source', 'probe', 'capture_source'),
            BlueprintV2Edge('points_probe', 'resource', 'points', 'color_points', 'probe', 'color_points')])


def execute(tmp_path, pixels, bp, *, with_lease=True):
    path = tmp_path/'probe.blueprint_v2.json'
    save_blueprint_v2(bp, path)
    # Reuse the formal lease fixture rather than inventing a serialized HWND.
    from test_canonical_ocr_window_client_product import _services
    from test_canonical_ocr_window_client_product import _window
    from test_product_window_target_binding_wb4 import _MutableWindowService
    services = _services(pixels, with_window_target=with_lease)
    services = replace(services, capture_window_service=_MutableWindowService([_window()]))
    outcome = CanonicalApplicationRunService().run(
        CanonicalApplicationRunRequest(project_path=path, max_steps=10), services=services)
    return outcome


@pytest.mark.parametrize('source,space,binding', [
    ('screen', 'window', 'valid'),
    ('screen', 'window_client', 'missing'),
    ('screen', 'window', 'stale'),
    ('screen', 'window', 'resized'),
    ('screen', 'screen', 'missing'),
    ('screen', 'capture', 'missing'),
    ('window_client', 'window_client', 'valid'),
    ('window_client', 'screen', 'valid'),
    ('window_client', 'capture', 'valid'),
    ('mss_virtual_desktop', 'window', 'valid'),
])
def test_saved_template_region_projects_from_the_authoritative_space(tmp_path, source, space, binding):
    import random
    from PIL import Image
    from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
    from automation_studio.io_transport_resources import CaptureProviderRegistry
    from automation_studio.services.window_service import RectInfo
    from test_canonical_ocr_window_client_product import _services, _window
    from test_product_window_target_binding_wb4 import _MutableWindowService

    pattern = random.Random(137).randbytes(9 * 7 * 3)
    template = tmp_path / 'region-template.png'
    Image.frombytes('RGB', (9, 7), pattern).save(template)
    desktop = (-300, -100, 520, 250)
    origins = [(-210, -55), (-186, -42)]
    local = (40, 30, 56, 36)
    fixed = (-150, -14, 56, 36)
    saved = fixed if space == 'screen' else local
    window = _window()
    calls = []
    capture_offset = (16, 12) if source == 'window_client' and space == 'capture' else (0, 0)

    def current_window():
        i = min(len(calls), 1)
        left, top = origins[i]
        width = 36 if binding == 'resized' and i == 1 else 160
        return replace(window, client_rect=RectInfo(left, top, left + width, top + 120), dpi=(144 if i else 96))

    class RegionPixels(Pixels):
        def capture_frame(self, *, region=None, frame_id=1):
            live = current_window().client_rect
            bound = source == 'window_client'
            rect = region or ((0, 0, 160, 120) if bound else desktop)
            calls.append(region)
            left, top, width, height = rect
            if space == 'window' and not bound:
                expected = (live.left + local[0], live.top + local[1])
            elif space == 'screen' and bound:
                expected = (fixed[0] - live.left, fixed[1] - live.top)
            elif space == 'capture' and not bound:
                expected = (desktop[0] + local[0], desktop[1] + local[1])
            else:
                expected = (saved[0] + capture_offset[0], saved[1] + capture_offset[1])
            px, py = expected[0] + 5 - left, expected[1] + 6 - top
            data = bytearray(b'\x10\x20\x30' * (width * height))
            assert 0 <= px <= width - 9 and 0 <= py <= height - 7
            for y in range(7):
                start = ((py + y) * width + px) * 3
                data[start:start + 27] = pattern[y*27:(y+1)*27]
            frame = FrameSnapshot(width=width, height=height, pixel_format='RGB', data=bytes(data),
                                  bytes_per_line=width*3, frame_id=frame_id, source='synthetic_isolated_fixture',
                                  provider_id='wgc_window' if bound else 'screen_mss_headless',
                                  coordinate_space='window_client' if bound else 'screen', region=rect,
                                  metadata={'synthetic_test': True})
            return frame if bound else ScreenHeadlessCaptureResult(ok=True, captured=True, frame=frame)

    pixels = RegionPixels()
    services = _services(pixels, with_window_target=binding != 'missing')
    if binding != 'missing':
        services = replace(services, window_target_lease_validator=lambda lease:
                           None if binding == 'stale' and calls else current_window())
    services = replace(services, mss_capture_provider=pixels,
                       capture_window_service=_MutableWindowService([window]))
    bp = project('vision.template_match', real=True)
    if source == 'screen':
        bp.resources.clear()
        next(node for node in bp.nodes if node.id == 'source_node').params = {'source': 'screen'}
    elif source == 'mss_virtual_desktop':
        bp.resources[0].value.update(source_kind='virtual_desktop', coordinate_space='screen',
                                      target_role='', provider_id='mss_virtual_desktop')
        services = replace(services, capture_provider_registry=CaptureProviderRegistry.default())
    if capture_offset != (0, 0):
        bp.resources[0].value['roi'].update(x=.1, y=.1, width=.9, height=.9)
    bp.resources.append(BlueprintV2Resource(id='region_3', resource_type='region',
        value=dict(zip(('x', 'y', 'w', 'h'), saved), coordinate_space=space)))
    bp.nodes = [node for node in bp.nodes if node.id != 'points']
    probe = next(node for node in bp.nodes if node.id == 'probe')
    probe.params['threshold'] = .98
    bp.nodes.extend([
        BlueprintV2Node('region_node', 'resource.region', params={'resource_id': 'region_3',
            'x': 0, 'y': 0, 'width': 0, 'height': 0, 'space': 'screen'}),
        BlueprintV2Node('template', 'resource.template_image', params={'path': str(template)}),
        replace(probe, id='second'),
    ])
    bp.edges = [edge for edge in bp.edges if edge.id not in {'points_probe', 'probe_done'}]
    bp.edges.extend([BlueprintV2Edge('next', 'exec', 'probe', 'success', 'second', 'exec_in'),
                     BlueprintV2Edge('done_edge', 'exec', 'second', 'success', 'done', 'exec_in')])
    for name in ('probe', 'second'):
        bp.edges.extend([
            BlueprintV2Edge(f'template_{name}', 'resource', 'template', 'template', name, 'template'),
            BlueprintV2Edge(f'region_{name}', 'resource', 'region_node', 'region', name, 'region'),
        ])
    bp.edges.append(BlueprintV2Edge('second_source', 'resource', 'source_node', 'capture_source', 'second', 'capture_source'))
    path = tmp_path / 'region.blueprint_v2.json'
    save_blueprint_v2(bp, path)
    original = path.read_bytes()
    compiled = compile_saved_blueprint_product(path)
    region = compiled.plan.resource_map()['region_node'].value
    assert (region['x'], region['y'], region['w'], region['h'], region['coordinate_space']) == (*saved, space)
    outcome = CanonicalApplicationRunService().run(CanonicalApplicationRunRequest(
        path, execution_mode=APPLICATION_MODE_READONLY_LIVE_PERCEPTION), services=services)
    assert outcome.receipt.standard_compiler and outcome.receipt.unique_runner
    assert path.read_bytes() == original
    if (binding == 'missing' and space == 'window_client') or binding in {'stale', 'resized'}:
        assert not outcome.receipt.ok
        assert len(calls) == (0 if binding == 'missing' else 1)
        detail = outcome.result.trace[-1].detail
        assert any(code in detail for code in ('CLASSIC_VISION_WINDOW_TARGET_REQUIRED',
            'CLASSIC_VISION_WINDOW_LEASE_CHANGED', 'CAPTURE_REGION_OUTSIDE_WINDOW_CLIENT'))
        return
    assert outcome.receipt.ok, (outcome.receipt.to_dict(), outcome.result.log_lines if outcome.result else None)
    boxes = [outcome.result.recognition_results[name]['box'] for name in ('probe', 'second')]
    if space == 'window' and source != 'window_client':
        expected = [(x + local[0] + 5, y + local[1] + 6) for x, y in origins]
    elif space == 'screen' and source == 'window_client':
        expected = [(fixed[0] - x + 5, fixed[1] - y + 6) for x, y in origins]
    elif space == 'capture' and source != 'window_client':
        expected = [(desktop[0] + local[0] + 5, desktop[1] + local[1] + 6)] * 2
    else:
        expected = [(saved[0] + capture_offset[0] + 5, saved[1] + capture_offset[1] + 6)] * 2
    assert [(box['x'], box['y']) for box in boxes] == expected
    if source == 'screen' and space == 'screen':
        assert calls == [fixed, fixed]
    assert not outcome.result.input_results


def test_region_details_show_resolved_values_and_keep_inline_defaults():
    pytest.importorskip('PySide6')
    from PySide6.QtWidgets import QApplication, QLabel
    from automation_studio.nodes.builtin import default_registry
    from automation_studio.ui_qt.panels.details_panel import DetailsPanel

    app = QApplication.instance() or QApplication([])
    panel = DetailsPanel()
    node = BlueprintV2Node('region_node', 'resource.region', params={'resource_id': 'region_3'})
    resource = BlueprintV2Resource(id='region_3', resource_type='region',
        value={'x': 1262, 'y': 89, 'w': 288, 'h': 114, 'coordinate_space': 'window'})
    panel.show_node(node, default_registry().get(node.spec), [resource])
    app.processEvents()
    assert any(label.text() == 'region=(1262,89,288,114) · window' for label in panel.findChildren(QLabel))
    assert all(panel._param_widgets[name][1].isHidden() for name in ('x', 'y', 'width', 'height', 'space'))
    panel._node_resource_id_edit.setCurrentIndex(0)
    assert all(not panel._param_widgets[name][1].isHidden() for name in ('x', 'y', 'width', 'height', 'space'))
    assert node.params == {'resource_id': 'region_3'}
    panel.close()


@pytest.mark.parametrize('spec', COLOR_SPECS)
@pytest.mark.parametrize('real', [False, True])
def test_missing_pixels_cannot_become_default_mock_success(tmp_path, spec, real):
    pixels = Pixels(hit_at=999)
    outcome = execute(tmp_path, pixels, project(spec, real=real))
    assert outcome.receipt.runner_started, outcome.receipt.to_dict()
    assert 'probe' in outcome.result.recognition_results, outcome.result.log_lines
    result = outcome.result.recognition_results['probe']
    assert not result['matched'] and result['evidence_origin'] == 'synthetic'
    assert pixels.calls > 0 and pixels.closed


@pytest.mark.parametrize('color,point', [((220, 35, 180), (40, 24)), ((30, 190, 75), (107, 51))])
@pytest.mark.parametrize('spec', COLOR_SPECS)
def test_two_independent_pixel_scenes_use_formal_capture_and_runner(tmp_path, color, point, spec):
    pixels = Pixels(color=color, point=point)
    outcome = execute(tmp_path, pixels, project(spec, real=True, color=color, point=point))
    assert outcome.receipt.ok, outcome.receipt.to_dict()
    result = outcome.result.recognition_results['probe']
    assert result['matched'] and result['center'] == {'x': point[0], 'y': point[1]}
    assert result['evidence_origin'] == 'synthetic'
    assert pixels.closed and outcome.result.input_results == {}


def test_wait_really_captures_again_until_pixels_appear(tmp_path):
    pixels = Pixels(hit_at=3)
    outcome = execute(tmp_path, pixels, project('vision.wait_color_match', real=True))
    assert outcome.receipt.ok, outcome.receipt.to_dict()
    assert pixels.calls == 3


def test_wait_timeout_is_reported_without_fake_match_or_global_timeout(tmp_path):
    pixels = Pixels(hit_at=999)
    outcome = execute(tmp_path, pixels, project('vision.wait_color_match', real=True))
    assert not outcome.receipt.ok and outcome.result.run_state == 'failed'
    result = outcome.result.recognition_results['probe']
    assert result['probe_outcome'] == 'timeout' and result['probe_attempts'] > 1
    assert not result['matched'] and pixels.closed
    assert 'CLASSIC_VISION_WAIT_TIMEOUT' in outcome.result.trace[-1].detail


def test_missing_window_authority_fails_before_runner(tmp_path):
    pixels = Pixels()
    outcome = execute(tmp_path, pixels, project('vision.color_match', real=True), with_lease=False)
    assert not outcome.receipt.ok and not outcome.receipt.runner_started
    assert pixels.calls == 0


@pytest.mark.parametrize('spec', ['vision.color_match', 'watcher.multi_color_match'])
@pytest.mark.parametrize('binding_ref', ['binding-resource', 'stable-binding'])
def test_saved_window_binding_declaration_resolves_without_resource_node(tmp_path, spec, binding_ref):
    from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
    from test_canonical_ocr_window_client_product import _window
    window = _window()
    bp = project(spec, real=True)
    bp.resources[0].value.update(target_role='', window_binding_id=binding_ref)
    bp.resources.append(BlueprintV2Resource(id='binding-resource', resource_type='window_binding', value={
        'schema': 'window_binding_resource_v0_1', 'binding_id': 'stable-binding',
        'title_match': {'mode': 'exact', 'value': window.title},
        'window_class': window.class_name, 'process_executable': window.process_executable,
        'ambiguity_policy': 'fail_closed'}))
    path = tmp_path/'declared-binding.json'
    save_blueprint_v2(bp, path)
    # The standard Compiler intentionally emits only runtime resource nodes.
    assert not any(r.resource_type == 'window_binding' for r in compile_saved_blueprint_product(path).plan.resources)
    pixels = Pixels()
    outcome = execute(tmp_path, pixels, bp, with_lease=False)
    assert outcome.receipt.ok, outcome.receipt.to_dict()
    assert outcome.result.recognition_results['probe']['matched']
    assert pixels.calls == 1 and pixels.closed and not outcome.result.input_results


@pytest.mark.parametrize('case', ['missing', 'identity', 'ambiguous'])
def test_declared_window_binding_retains_identity_and_ambiguity_rejections(tmp_path, case):
    from test_canonical_ocr_window_client_product import _window
    from test_product_window_target_binding_wb4 import _MutableWindowService
    from test_canonical_ocr_window_client_product import _services
    window = _window()
    bp = project('vision.color_match', real=True)
    bp.resources[0].value.update(target_role='', window_binding_id='declared')
    if case != 'missing':
        bp.resources.append(BlueprintV2Resource(id='declared', resource_type='window_binding', value={
            'schema': 'window_binding_resource_v0_1', 'binding_id': 'declared',
            'title_match': {'mode': 'exact', 'value': window.title},
            'window_class': 'WrongClass' if case == 'identity' else window.class_name,
            'process_executable': window.process_executable, 'ambiguity_policy': 'fail_closed'}))
    path = tmp_path/'binding-rejection.json'
    save_blueprint_v2(bp, path)
    pixels = Pixels()
    windows = [window, replace(window, hwnd=window.hwnd+1)] if case == 'ambiguous' else [window]
    services = replace(_services(pixels, with_window_target=False), capture_window_service=_MutableWindowService(windows))
    outcome = CanonicalApplicationRunService().run(CanonicalApplicationRunRequest(project_path=path), services=services)
    assert not outcome.receipt.ok and not outcome.receipt.runner_started
    # Missing declarations are rejected even earlier by the existing Validator.
    assert {'missing': 'BlueprintValidationError', 'identity': 'WINDOW_IDENTITY_MISMATCH',
            'ambiguous': 'WINDOW_TARGET_AMBIGUOUS'}[case] in outcome.receipt.error
    assert pixels.calls == 0


@pytest.mark.parametrize('spec', ['watcher.template_match', 'watcher.multi_template_match'])
@pytest.mark.parametrize('hit', [False, True])
def test_template_watchers_match_saved_template_pixels(tmp_path, spec, hit):
    import random
    from PIL import Image
    pattern = random.Random(932).randbytes(9*7*3)
    template = tmp_path/'generic_pattern.png'
    Image.frombytes('RGB', (9, 7), pattern).save(template)

    class TemplatePixels(Pixels):
        def capture_frame(self, **kwargs):
            frame = super().capture_frame(**kwargs)
            data = bytearray(frame.data)
            if hit:
                for y in range(7):
                    start = ((24+y)*320+40)*3
                    data[start:start+27] = pattern[y*27:(y+1)*27]
            return replace(frame, data=bytes(data))

    bp = project(spec, real=True)
    bp.nodes = [n for n in bp.nodes if n.id != 'points']
    bp.edges = [e for e in bp.edges if e.id != 'points_probe']
    bp.nodes.append(BlueprintV2Node('template', 'resource.template_image', params={'path': str(template)}))
    bp.edges.append(BlueprintV2Edge('template_probe', 'resource', 'template', 'template',
                                  'probe', 'templates' if 'multi_' in spec else 'template'))
    pixels = TemplatePixels()
    outcome = execute(tmp_path, pixels, bp)
    assert outcome.receipt.runner_started, outcome.receipt.to_dict()
    result = outcome.result.recognition_results['probe']
    assert result['matched'] is hit and result['evidence_origin'] == 'synthetic'
    assert result['watcher_outcome'] == ('found' if hit else 'timeout')
    assert pixels.closed and not outcome.result.input_results


def test_real_observation_uses_existing_watcher_rearm_lifecycle(tmp_path):
    from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
    from automation_studio.classic_vision_product import materialize_classic_vision_product
    from test_canonical_ocr_window_client_product import _services, _window
    from test_product_window_target_binding_wb4 import _MutableWindowService
    bp = project('watcher.color_match', real=True)
    next(n for n in bp.nodes if n.id == 'probe').params.update(timeout=0., cooldown=0., rearm_on_disappear=True)
    path = tmp_path/'watcher.json'
    save_blueprint_v2(bp, path)
    compiled = compile_saved_blueprint_product(path)
    pixels = Pixels()
    services = replace(_services(pixels), capture_window_service=_MutableWindowService([_window()]))
    runtime = materialize_classic_vision_product(compiled, services)
    node = next(n for n in compiled.plan.nodes if n.id == 'probe')
    try:
        assert runtime(node, compiled.plan).matched
        second = runtime(node, compiled.plan)
        assert not second.matched and second.recognition_result['suppressed_by_disarmed']
        pixels.hit_at = 999
        assert runtime(node, compiled.plan).recognition_result['rearmed_by_disappear']
        pixels.hit_at = 1
        assert runtime(node, compiled.plan).matched
    finally:
        runtime.close()
    assert pixels.closed


def test_frame_stride_and_rgb_alias_are_not_interpreted_as_packed_bgra():
    from automation_studio.runtime_plan.headless_color_probe import match_color_on_headless_frame
    from automation_studio.runtime_plan.models import RuntimeNode
    frame = FrameSnapshot(width=2, height=2, pixel_format='RGB', bytes_per_line=8,
        data=bytes((0, 0, 0, 0, 0, 0, 255, 255, 10, 20, 30, 0, 0, 0, 255, 255)))
    node = RuntimeNode(id='padded', op='color_match', params={'mock_x': 0, 'mock_y': 1, 'color': '#0A141E'})
    result = match_color_on_headless_frame(frame, node)
    assert result.matched and result.recognition_result['observed_color'] == '#0A141E'


def test_failed_capture_availability_releases_allocated_provider(tmp_path):
    class Unavailable(Pixels):
        def is_available(self):
            return False
    pixels = Unavailable()
    outcome = execute(tmp_path, pixels, project('vision.color_match', real=True))
    assert not outcome.receipt.ok and not outcome.receipt.runner_started
    assert pixels.calls == 0 and pixels.closed


def test_two_global_watchers_share_source_frame_without_forging_producer_identity(tmp_path):
    from copy import deepcopy
    from automation_studio.blueprint_v2.models import BlueprintV2Watcher
    from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
    from automation_studio.classic_vision_product import materialize_classic_vision_product
    from automation_studio.global_watcher_scheduler import GlobalWatcherScheduler, GlobalWatcherObservation
    from test_canonical_ocr_window_client_product import _services, _window
    from test_product_window_target_binding_wb4 import _MutableWindowService
    bp = project('watcher.color_match', real=True)
    bp.settings['global_watcher_scheduler_enabled'] = True
    probe = deepcopy(next(n for n in bp.nodes if n.id == 'probe'))
    probe.id = 'second'
    bp.nodes.append(probe)
    for edge in list(bp.edges):
        if edge.kind == 'resource' and edge.dst_node == 'probe':
            other = deepcopy(edge)
            other.id += '_second'
            other.dst_node = 'second'
            bp.edges.append(other)
    bp.watchers = [BlueprintV2Watcher('w1', 'one', watch_node='probe', action='publish_event', stable_hits=1),
                   BlueprintV2Watcher('w2', 'two', watch_node='second', action='publish_event', stable_hits=1)]
    path = tmp_path/'global.json'
    save_blueprint_v2(bp, path)
    compiled = compile_saved_blueprint_product(path)
    pixels = Pixels()
    runtime = materialize_classic_vision_product(compiled,
        replace(_services(pixels), capture_window_service=_MutableWindowService([_window()])))
    scheduler = GlobalWatcherScheduler(compiled.plan.watchers, run_id='isolated.global', enabled=True)
    scheduler.start()
    def probe(watcher, cycle):
        result = runtime.observe_global(next(n for n in compiled.plan.nodes if n.id == watcher.watch_node),
            compiled.plan, cycle_id=cycle)
        return GlobalWatcherObservation(result.ok, result.matched, result.recognition_result, result.detail)
    try:
        triggers = scheduler.tick(probe=probe)
        assert len(triggers) == 2 and pixels.calls == 1
        assert {t.frame_id for t in triggers} == {'1'}
        for trigger in triggers:
            assert trigger.recognition['frame_id'] == '1'
            assert trigger.recognition['metadata']['frame_id'] == '1'
            assert trigger.recognition['global_watcher_cycle_id'] != '1'
        runtime.observe_global(next(n for n in compiled.plan.nodes if n.id == 'probe'),
            compiled.plan, cycle_id='next-cycle')
        assert pixels.calls == 2
    finally:
        scheduler.stop('test done')
        runtime.close()
    assert pixels.closed


def test_explicit_screen_capture_alias_survives_region_result_authoring():
    # Compile the original shipped example through the canonical compiler.
    # Its color probe outputs region coordinates, but source_node captures
    # screen pixels and crops the connected region afterward.
    from pathlib import Path
    from automation_studio.blueprint_runtime_product import (
        RuntimeServiceBundle, compile_saved_blueprint_product,
    )
    from automation_studio.classic_vision_product import ClassicVisionProduct

    path = Path(__file__).resolve().parents[1] / "examples/capture_region_recognition_target_demo.blueprint_v2.json"
    compiled = compile_saved_blueprint_product(path)
    probe = next(node for node in compiled.plan.nodes if node.id == "color_match_region")
    _, _, kind, space, provider = ClassicVisionProduct(
        compiled, RuntimeServiceBundle(),
    )._source(probe, compiled.plan)
    assert probe.params["coordinate_space"] == "region"
    assert (kind, space, provider) == ("virtual_desktop", "screen", "screen_mss_headless")


def test_screen_envelope_bgra_color_through_canonical_runner(tmp_path):
    """ScreenHeadlessCaptureResult is an envelope, never a FrameSnapshot adapter input."""
    import time

    from automation_studio.blueprint_v2 import make_watcher_vision_headless_audit_demo_project
    from automation_studio.blueprint_runtime_product import RuntimeServiceBundle
    from automation_studio.runtime_plan.headless_screen_capture import ScreenHeadlessCaptureResult

    bp = make_watcher_vision_headless_audit_demo_project()
    bp.nodes = [
        node for node in bp.nodes
        if node.id in {'start', 'cap_screen', 'colors', 'watch_color', 'log_done'}
    ]
    bp.edges = [
        edge for edge in bp.edges
        if edge.id in {'e_colors_watch_color', 'e_capture_watch_color'}
    ] + [
        BlueprintV2Edge('e_start_color_only', 'exec', 'start', 'success', 'watch_color', 'exec_in'),
        BlueprintV2Edge('e_color_done_only', 'exec', 'watch_color', 'success', 'log_done', 'exec_in'),
    ]
    path = tmp_path / 'screen-envelope.blueprint_v2.json'
    save_blueprint_v2(bp, path)

    class BGRAEnvelopeCapture:
        def __init__(self):
            self.calls = 0
            self.closed = False

        def is_available(self):
            return True

        def capture_frame(self, *, region=None, frame_id=1):
            assert region is None
            self.calls += 1
            width, height = 512, 256
            pixels = bytearray(width * height * 4)
            position = (213 * width + 370) * 4
            pixels[position:position + 4] = bytes((0x5A, 0xAA, 0xF0, 255))
            return ScreenHeadlessCaptureResult(
                ok=True, captured=True,
                frame=FrameSnapshot(
                    width=width, height=height,
                    pixel_format='bgra8', data=bytes(pixels),
                    bytes_per_line=width * 4, frame_id=frame_id,
                    provider_id='screen_mss_headless',
                    source='synthetic_screen_test', coordinate_space='screen',
                    region=(0, 0, width, height),
                    captured_at_monotonic=time.monotonic(),
                    metadata={'synthetic_test': True},
                ),
            )

        def close(self, reason=''):
            self.closed = True

    screen = BGRAEnvelopeCapture()
    outcome = CanonicalApplicationRunService().run(
        CanonicalApplicationRunRequest(project_path=path, max_steps=8),
        services=RuntimeServiceBundle(mss_capture_provider=screen),
    )
    assert outcome.receipt.ok, outcome.receipt.to_dict()
    assert outcome.receipt.runner_started
    assert outcome.result.recognition_results['watch_color']['matched'] is True
    assert outcome.result.recognition_results['watch_color']['evidence_origin'] == 'synthetic'
    assert screen.calls == 1 and screen.closed
    assert not outcome.result.input_results
