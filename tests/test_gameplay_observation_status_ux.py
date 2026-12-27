"""L04 read-only status wording and real Qt navigation over isolated owners."""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import os
import time

import pytest
from PySide6.QtCore import QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QPlainTextEdit, QPushButton, QMessageBox

from automation_studio import gameplay_trial_workbench as ui
from automation_studio.gameplay_guided_progression import (
    ACTION_CONFIGURE_OBSERVATION, ACTION_OBSERVE_SCENE, ACTION_RETURN_PROJECT_GUIDE,
    build_gameplay_guided_progression,
)
from tests.test_gameplay_live_canvas_a14_guided_progression import _project, _facts
from tests.test_game_observation_g01 import _UiController, saved_recognition


REGRESSION_META = {
    "tiers": ("focused",), "area": "gameplay", "serial": True,
    "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True,
}


def _input(source, case, now):
    facts = _facts()
    facts['environment'].update(source_blueprint_path=str(source), observation_thread_alive=False)
    scene = {"fresh": True, "frame_id": "current-frame", "observed_at_ms": now - 20,
             "expires_at_ms": now + 980, "entities": [{"entity_id": "object-a"}]}
    identity = {"source_blueprint_path": str(source), "sha256": "sha256:configured"}
    facts['environment'].update(last_observation={"scene_state": scene},
        configured_source_identity=identity, last_observation_source_identity=deepcopy(identity))
    facts['observation']['scene_state'] = {"fresh": False, "entities": [{"entity_id": "old-cached"}]}
    visual = {"view_mode": "LIVE", "frame_present": True,
              "overlay": {"state": "CURRENT", "overlays": [{"state": "CURRENT"}]}}
    if case == 'mismatch':
        other = str(Path(source).parent / 'other.json')
        facts['environment']['source_blueprint_path'] = other
        facts['environment']['configured_source_identity'] = {'source_blueprint_path': other, 'sha256': 'sha256:other'}
        facts['environment']['last_observation_source_identity'] = deepcopy(facts['environment']['configured_source_identity'])
    if case == 'disabled': facts['environment']['configured_mode'] = 'DISABLED'
    if case == 'stale': scene.update(observed_at_ms=now - 2000, expires_at_ms=now - 1000)
    if case == 'missing_target': facts['target'].update(status='NOT_FOUND', profile_id='')
    if case == 'worker_stopped': facts['environment']['configured_mode'] = 'LOW_FREQUENCY'
    if case == 'unknown': scene.pop('observed_at_ms'); scene.pop('expires_at_ms')
    if case == 'old_source': facts['environment']['last_observation_source_identity']['sha256'] = 'sha256:old'
    if case == 'frame_rejected': visual.update(frame_present=False, read_rejected=True)
    if case == 'frozen': visual['view_mode'] = 'FROZEN'
    if case == 'replay': visual['view_mode'] = 'REPLAY'
    if case == 'no_target': scene['entities'] = []; visual['overlay'] = {}
    if case == 'active':
        facts['environment']['active_task'] = True
        facts['session'].update(session_id='session.current', state='RUNNING', terminal=False)
    return facts, visual


def _build(project, facts, visual, now):
    return build_gameplay_guided_progression(project_context=project, runtime_facts=facts,
        body_vocabulary={}, installed_capabilities={}, verified_skill_status={},
        selected_pp1={}, visual_view=visual, now_ms=now)


@pytest.mark.parametrize('name', ('workshop', 'gallery'))
@pytest.mark.parametrize('case,expected,action', (
    ('normal', '同帧有效识别框', None),
    ('mismatch', '观察来源与当前项目不一致', ACTION_CONFIGURE_OBSERVATION),
    ('disabled', '正式观察尚未启用', ACTION_CONFIGURE_OBSERVATION),
    ('stale', '旧识别已过期', ACTION_OBSERVE_SCENE),
    ('missing_target', '游戏窗口尚未绑定或已不可用', ACTION_RETURN_PROJECT_GUIDE),
    ('worker_stopped', '观察服务当前未运行', ACTION_CONFIGURE_OBSERVATION),
    ('unknown', '尚无时效已确认', ACTION_OBSERVE_SCENE),
    ('old_source', '最近结果来自旧观察配置', ACTION_OBSERVE_SCENE),
    ('frame_rejected', '画面未通过来源或时效校验', ACTION_OBSERVE_SCENE),
    ('frozen', '已冻结', None),
    ('replay', '回放保存画面', None),
    ('no_target', '没有可确认的目标识别结果', None),
    ('active', '独立观察暂停', None),
))
def test_status_separates_window_pixels_observer_project_recognition_and_action(name, case, expected, action):
    project = _project(); project['observation_blueprint_path'] = f'/{name}/observe.json'
    facts, visual = _input(project['observation_blueprint_path'], case, 10000)
    original = deepcopy((project, facts, visual))
    report = _build(project, facts, visual, 10000)
    status = report['observation_status']
    text = '\n'.join(row['text'] for row in status['rows']) + status['primary_reason']
    assert [row['label'] for row in status['rows']] == ['游戏窗口', '实时画面', '正式观察', '项目匹配', '目标识别', '能否行动']
    assert expected in text
    assert status['read_only'] and not status['execution_authority']
    assert not report['capture_authority'] and not report['input_authority']
    if action is not None: assert report['next_action']['action_id'] == action
    if case == 'mismatch':
        assert '已收到当前授权窗口画面' in text
        assert '不可用于当前项目' in text  # pixels never make the old observer current
        assert not status['current_observation']
    if case == 'normal': assert status['current_observation']  # current Owner record wins over old UI cache
    assert (project, facts, visual) == original


class _Controller(_UiController):
    def __init__(self, manifest, source, facts):
        super().__init__(manifest, source)
        self.facts = facts
        self.read_failed = False
        self.observe_calls = 0
    def environment_snapshot(self):
        if self.read_failed: raise OSError('isolated Owner read failure')
        return deepcopy(self.facts['environment'])
    def window_target_status(self):
        target = super().window_target_status()
        target['status'] = self.facts['target']['status']
        return target
    def practice_session_status(self): return deepcopy(self.facts['session'])
    def configure_observation(self, **kwargs):
        self.configure_calls.append(kwargs)
        self.facts['environment'].update(source_blueprint_path=kwargs['source_blueprint_path'], configured_mode=kwargs['mode'])
        self.facts['environment']['configured_source_identity'] = {
            'source_blueprint_path': kwargs['source_blueprint_path'], 'sha256': 'sha256:configured',
        }
        return self.environment_snapshot()
    def observe_once(self):
        self.observe_calls += 1
        return deepcopy(self.facts['environment']['last_observation'])


@pytest.fixture(scope='module')
def qapp():
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    app = QApplication.instance() or QApplication([])
    app.setQuitOnLastWindowClosed(False)
    return app


@pytest.mark.parametrize('case,expected', (
    ('normal', '按需观察已启用'), ('mismatch', '不匹配'), ('disabled', '未启用'),
    ('stale', '已过期'), ('missing_target', '未绑定或当前不可用'),
    ('worker_stopped', '观察服务当前未运行'),
))
def test_qt_ordinary_guide_reports_owner_facts_without_observing_or_switching(saved_recognition, qapp, monkeypatch, case, expected):
    manifest, model, source, _ = saved_recognition
    now = time.monotonic() * 1000
    facts, _ = _input(source, case, now)
    facts['target']['profile_id'] = 'project-target'
    controller = _Controller(manifest, source, facts)
    defaults = ui.project_gameplay_workbench_defaults(manifest)
    defaults.update(window_target_status='RESOLVED', window_target_profile_id='project-target', window_target_configured=True)
    monkeypatch.setattr(ui, 'project_gameplay_workbench_defaults', lambda path: defaults)
    monkeypatch.setattr(QTimer, 'singleShot', lambda *args: None)  # no live subscription/producer in this Qt test
    monkeypatch.setattr(QMessageBox, 'critical', lambda *args: pytest.fail('unexpected error dialog'))
    before = {p: sha256(p.read_bytes()).hexdigest() for p in Path(manifest).parent.rglob('*') if p.is_file()}
    model_before = model.read_bytes(); source_before = source.read_bytes()
    dialog = ui.open_gameplay_trial_workbench(None, controller)
    try:
        for timer in dialog.findChildren(QTimer): timer.stop()
        qapp.processEvents()
        status = dialog.findChild(QPlainTextEdit, 'gameplayGuideStatus')
        summary = dialog.findChild(QLabel, 'gameplayGuideNextStep')
        assert status and status.isVisible() and summary.isVisible()
        assert expected in status.toPlainText()
        for label in ('游戏窗口：', '实时画面：', '正式观察：', '项目匹配：', '目标识别：', '能否行动：'):
            assert label in status.toPlainText()
        assert dialog.findChild(QLabel, 'gameplayTaskStatus').text() == '任务：未运行'
        refresh = next(b for b in dialog.findChildren(QPushButton) if b.text() == '刷新指南')
        QTest.mouseClick(refresh, Qt.LeftButton); qapp.processEvents()
        assert expected in status.toPlainText()
        assert not controller.configure_calls and controller.observe_calls == 0
        if case == 'mismatch':
            assert '不会自动切换' in summary.text()
            button = next(b for b in dialog.findChildren(QPushButton) if b.text() == '启用本项目观察')
            assert button.isEnabled()
            # The same pre-existing configuration owner is reached only after
            # the explicit click, never by reading or rendering the status.
            QTest.mouseClick(button, Qt.LeftButton); qapp.processEvents()
            assert len(controller.configure_calls) == 1
            assert Path(controller.configure_calls[0]['source_blueprint_path']).resolve() == source.resolve()
            assert '最近结果来自旧观察配置' in status.toPlainText()
            assert controller.observe_calls == 0
            assert not any(word in summary.text() for word in ('自动修复成功', '已执行'))
        controller.read_failed = True
        QTest.mouseClick(refresh, Qt.LeftButton); qapp.processEvents()
        assert '读取失败' in summary.text()
        assert '不沿用旧状态' in status.toPlainText()
        assert 'isolated Owner read failure' not in status.toPlainText()
        assert model.read_bytes() == model_before and source.read_bytes() == source_before
        assert before == {p: sha256(p.read_bytes()).hexdigest() for p in Path(manifest).parent.rglob('*') if p.is_file()}
    finally:
        dialog._facts_refresh_lifetime.close(); dialog._layout_refresh_lifetime.close()
        dialog.close(); dialog.deleteLater(); qapp.processEvents()
