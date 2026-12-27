"""Saved product composition; rendered RGB and recording IO, never live acceptance."""
from pathlib import Path

import pytest

from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.continuous_navigation_authoring import create_continuous_navigation_trials
from automation_studio.continuous_stateful_real_product_closure_p2_v4320 import _request
from tests.test_continuous_navigation_product import ProductFixture

ROOT = Path(__file__).resolve().parents[1]
ACTION = dict(semantic_action='interact', key='e', verification_path='ui.effect')


def make_trials(tmp_path, action=ACTION):
    source = tmp_path / 'source.json'
    p = load_blueprint_v2(ROOT / 'examples/p2_continuous_stateful_browser_moveto_v4320.blueprint_v2.json')
    observe = next(n for n in p.nodes if n.spec == 'orchestrator.scene_state_source')
    observe.params['perception_profile']['observers'].append(dict(
        observer_id='effect_indicator', observer_type='rgb_color_region', enabled=True,
        params=dict(target_rgb=[30, 240, 40], tolerance=8, min_pixels=30),
        output=dict(kind='presence_flag', scene_path='ui.effect', present_value=True)))
    save_blueprint_v2(p, source)
    before = source.read_bytes()
    paths = create_continuous_navigation_trials(source, input_template_path=source,
        left_key='a', right_key='d', stop_radius=72, movement_scope='window_relative_horizontal',
        after_arrival_action=action)
    assert source.read_bytes() == before
    return paths


def test_authoring_is_single_attempt_non_armed_and_resource_bound(tmp_path):
    paths = make_trials(tmp_path)
    p = load_blueprint_v2(paths['movement']['path'])
    assert p.settings['dry_run'] and not p.settings['real_input']
    action = next(n for n in p.nodes if n.id == 'after_arrival')
    assert action.spec == 'controller.bounded_verified_action_task'
    assert action.params['max_attempts'] == 1
    assert action.params['retry_policy'] == 'single_attempt'
    assert action.params['required_newer_scene']
    assert action.params['verification_operator'] == 'changed'
    assert any(e.src_node == 'move' and e.src_port == 'success' and e.dst_node == action.id for e in p.edges)
    plan = compile_saved_blueprint_product(paths['movement']['path']).plan
    for port in ('game_control_profile', 'output_transport', 'supervised_desktop_io_policy'):
        assert plan.node_map()['move'].input_bindings[port].resource_id == plan.node_map()[action.id].input_bindings[port].resource_id
    readonly = load_blueprint_v2(paths['readonly']['path'])
    assert not any(n.spec.startswith('controller.') for n in readonly.nodes)


class EffectFixture(ProductFixture):
    """Only paints the external effect; product observes it through its RGB Owner."""
    def __init__(self, *, key, effect=True, reject=False, **kwargs):
        super().__init__(**kwargs)
        self.acted = 0
        self.effect = False
        capture = self.capture_provider.capture_frame
        execute = self.input_service.execute

        def read_frame(**kw):
            result = capture(**kw)
            if self.effect:
                from dataclasses import replace
                frame = result.frame
                pixels = bytearray(frame.data)
                # Keep the indicator inside the saved 18%/18% capture ROI.
                for y in range(frame.height // 4, frame.height // 4 + 15):
                    for x in range(frame.width // 2, frame.width // 2 + 15):
                        offset = y * frame.bytes_per_line + x * 4
                        pixels[offset:offset + 4] = bytes((40, 240, 30, 255))
                result.frame = replace(frame, data=bytes(pixels))
            return result

        def input_request(r):
            if r.action in {'key_down', 'key_press'} and r.key == key:
                self.acted += 1
                if reject:
                    from automation_studio.services.input_service import InputResult
                    return InputResult(ok=False, action=r.action, backend=r.backend,
                                       dry_run=False, error='FIXTURE_ACTION_REFUSED')
                self.effect = effect
            return execute(r)

        self.capture_provider.capture_frame = read_frame
        from automation_studio.services.input_service import InputBackend, InputService
        class Backend(InputBackend):
            name = 'bound_foreground_pyautogui'
            def execute(self, r):
                return input_request(r)
        self.input_service = InputService()
        self.input_service.register_backend(Backend())


@pytest.mark.parametrize('semantic,key,player,target', [
    ('interact', 'e', 300, 700), ('attack', 'j', 700, 300)])
@pytest.mark.parametrize('fault', ['none', 'no_effect', 'move_stuck', 'target_missing', 'action_refused'])
def test_canonical_move_action_fresh_effect_and_failure_boundaries(tmp_path, semantic, key, player, target, fault):
    paths = make_trials(tmp_path, dict(ACTION, semantic_action=semantic, key=key))
    path = Path(paths['movement']['path'])
    p = load_blueprint_v2(path)
    # Explicit fixture-only permission; the real backend is replaced by recording IO.
    p.settings.update(dry_run=False, real_input=True, supervised_broad_desktop=True)
    save_blueprint_v2(p, path)
    host = EffectFixture(key=key, effect=fault != 'no_effect', reject=fault == 'action_refused',
                         move_on_input=fault != 'move_stuck', target_visible=fault != 'target_missing')
    host.world.player_x, host.world.target_x = player, target
    outcome = host.run(_request(path, run_id='s2-recording-fixture'))
    assert outcome.result is not None, outcome.receipt.to_dict()
    outputs = outcome.result.data_outputs
    move = outputs.get('move', {}).get('controller_result', {})
    action = outputs.get('after_arrival', {}).get('controller_result', {})
    assert bool(outcome.receipt.ok) == (fault == 'none'), (move, action, outcome.receipt.to_dict())
    assert host.acted == (0 if fault in {'move_stuck', 'target_missing'} else 1)
    if fault == 'none':
        assert move['reason'] == 'continuous_move_to_arrived'
        assert action['ok'] and action['atomic_action_count'] == 1
        assert len({s['frame_id'] for s in host.scenes}) >= 3
        assert host.scenes[-1]['ui']['effect'] is True
        receipt = action['attempts'][0]['receipt']
        effect = receipt['payload']['semantic_action_result']
        assert effect['input_ok'] and effect['verification_ok']
        assert effect['before_value'] is False and effect['after_value'] is True
        assert effect['causal_verification']['outcome'] == 'CONFIRMED'
        assert effect['causal_verification']['admissible']
        assert outcome.receipt.runner_started and not outcome.second_runner
    if action:
        assert action['input_clean']
        effect = action['attempts'][0]['receipt']['payload']['semantic_action_result']
        if fault == 'no_effect':
            assert effect['input_ok'] and not effect['verification_ok']
            assert effect['detail'] == 'SEMANTIC_ACTION_POST_OBSERVATION_NOT_VERIFIED'
        elif fault == 'action_refused':
            assert not effect['input_ok']
            assert effect['detail'] == 'SEMANTIC_ACTION_INPUT_FAILED'
    assert outcome.service_diagnostics['supervised_desktop_io']['input_clean']
    assert outcome.service_diagnostics['supervised_desktop_io']['closed']
    assert outcome.service_diagnostics['capture_backend_product']['closed']
    assert outcome.receipt.terminal_cleanup_receipt['terminal_input_release_confirmed']


def test_invalid_action_is_rejected_before_publishing(tmp_path):
    with pytest.raises(RuntimeError, match='VERIFICATION_PATH_REQUIRED'):
        make_trials(tmp_path, dict(ACTION, verification_path=''))
    assert len(list(tmp_path.glob('*.json'))) == 1


@pytest.mark.parametrize('accept', [False, True])
def test_real_qt_configure_existing_dialog_and_cancel_is_zero_write(tmp_path, monkeypatch, accept):
    import os
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    pytest.importorskip('PySide6')
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QMessageBox
    from automation_studio.ui_qt.dialogs.navigation_trials_dialog import NavigationTrialsDialog

    app = QApplication.instance() or QApplication([])
    make_trials(tmp_path)
    source = tmp_path / 'source.json'
    before = {p.name: p.read_bytes() for p in tmp_path.glob('*.json')}
    dialog = NavigationTrialsDialog(source_path=source, input_template_path=source)
    dialog.show(); app.processEvents()
    dialog.after_action.setChecked(True)
    dialog.action_key.setText('e')
    assert dialog.effect_path.findText('ui.effect') >= 0
    dialog.effect_path.setCurrentText('ui.effect')
    prompts = []
    def confirm(*args, **kwargs):
        prompts.append(args[2])
        return QMessageBox.Yes if accept else QMessageBox.No
    monkeypatch.setattr(QMessageBox, 'question', confirm)
    QTest.mouseClick(dialog.create, Qt.LeftButton); app.processEvents()
    assert prompts
    if accept:
        assert dialog.result_paths
        p = load_blueprint_v2(dialog.result_paths['movement']['path'])
        action = next(n for n in p.nodes if n.id == 'after_arrival')
        assert action.params['semantic_action'] == 'interact'
        assert action.params['verification_path'] == 'ui.effect'
        assert p.settings['real_input'] is False
    else:
        assert dialog.result_paths is None
        assert before == {p.name: p.read_bytes() for p in tmp_path.glob('*.json')}
    dialog.close(); app.processEvents()
