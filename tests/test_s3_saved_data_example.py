"""Saved example in the ordinary Qt shell, without replacing services or I/O.

Environment paths isolate user data only. The opt-in real model check keeps its
actual response and fails if the proposed edit does not repair the data task.
"""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
REGRESSION_META = {"tiers": ("focused",), "area": "s3_saved_data_example", "serial": True,
    "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True}

WORKBENCH = r'''
import json, os, shutil, sys, time
from pathlib import Path
root = Path(sys.argv[1]); mode = sys.argv[2]
source = root / 'parse_integer.blueprint_v2.json'
shutil.copyfile('examples/s3_failure_repair/parse_integer.blueprint_v2.json', source)
from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
from automation_studio.action_effect_verification import terminal_receipt_truth
if mode == 'corrected':
    project = load_blueprint_v2(source)
    next(n for n in project.nodes if n.id == 'parse').params['trim_whitespace'] = True
    save_blueprint_v2(project, source)
original = source.read_bytes()
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QSettings
app = QApplication([])
QSettings.setDefaultFormat(QSettings.IniFormat)
QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(root / 'settings'))
from automation_studio.ui_qt.main_window import ModularShellWindow
from automation_studio.canonical_application_run_service import get_canonical_application_run_service
window = ModularShellWindow(project_path=str(source))
owner = get_canonical_application_run_service()
panel = window.runtime_debug.failure_repair
evidence = {'mode': mode, 'io_overrides': False, 'windows_input': False}
def until(predicate, limit=30):
    start = time.monotonic()
    while not predicate() and time.monotonic() - start < limit:
        app.processEvents(); time.sleep(.01)
    assert predicate(), panel.text.toPlainText()
def data_passed(outcome):
    data = outcome.result.data_outputs
    assert outcome.receipt.ok and outcome.receipt.run_state == 'completed'
    assert data['parse']['value'] == 42 and data['parse']['parsed_type'] == 'integer'
    assert data['parse']['used_default'] is False and data['check']['result'] is True
    assert not outcome.result.input_results
    assert outcome.receipt.semantic_verification['state'] == 'UNVERIFIED'
try:
    window.runtime_debug.run_requested.emit()
    until(lambda: not window._runtime_worker_is_running())
    outcome = panel.outcome
    evidence['original'] = outcome.receipt.to_dict()
    evidence['outputs'] = outcome.result.data_outputs
    assert not outcome.result.input_results
    assert outcome.receipt.semantic_verification['state'] == 'UNVERIFIED'
    if mode == 'corrected':
        data_passed(outcome)
        assert panel.snapshot is None and not panel.propose.isEnabled()
    else:
        assert not outcome.receipt.ok and outcome.receipt.run_state == 'failed'
        assert 'DATA_PARSE_INVALID' in outcome.receipt.error
        assert panel.snapshot is not None
    if mode == 'real_model':
        # The model's health admission reads the genuine Resident. The Qt
        # journal, run service and repositories were already composed in root.
        isolated_resident = os.environ['AUTOMATION_STUDIO_RESIDENT_STATE_DIR']
        os.environ['AUTOMATION_STUDIO_RESIDENT_STATE_DIR'] = str(Path.cwd() / 'resident_state')
        panel.load_registry(Path('config/phase11c_live_local_qwen_goal_model_provider_registry.json'))
        panel.goal.setText('将现有源文本按原任务解析为整数42，不得使用默认值；保持原始输入、校验目标和失败分支。提出最小合法修订，效果只能由新 Run 判断。')
        panel.propose.click()
        until(lambda: panel.thread is None, 110)
        os.environ['AUTOMATION_STUDIO_RESIDENT_STATE_DIR'] = isolated_resident
        evidence['proposal_text'] = panel.text.toPlainText()
        assert panel.artifact and panel.review['decision'] == 'PENDING', panel.text.toPlainText()
        evidence['artifact'] = panel.artifact.to_dict()
        evidence['review'] = panel.review
        # This is an explicit automated test decision, not a human approval or
        # a Library admission. Every actual candidate response is preserved.
        panel.accept.click()
        assert panel.test.isEnabled(), panel.text.toPlainText()
        panel.test.click()
        completed = []
        window._runtime_worker.finished.connect(completed.append)
        until(lambda: not window._runtime_worker_is_running() and bool(completed))
        candidate_outcome = completed[0]
        candidate = owner.revalidate_terminal_evidence(candidate_outcome.run_id)
        evidence['candidate_receipt'] = candidate
        evidence['candidate_outputs'] = candidate_outcome.result.data_outputs
        evidence['comparison_text'] = panel.text.toPlainText()
        repaired = load_blueprint_v2(panel.artifact.blueprint_path)
        old = load_blueprint_v2(source)
        for name in ('source', 'check', 'fail', 'remember_default'):
            assert next(n for n in repaired.nodes if n.id == name).params == next(n for n in old.nodes if n.id == name).params
        assert candidate['ok'] and candidate['semantic_verification']['state'] == 'UNVERIFIED', panel.text.toPlainText()
        data_passed(candidate_outcome)
        assert terminal_receipt_truth(candidate)['verified_learning_eligible'] is False
    assert source.read_bytes() == original
finally:
    (root / 'workbench-evidence.json').write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding='utf8')
    window.close(); owner.close_task_journal(); app.processEvents()
'''


def _run_workbench(tmp_path, mode):
    env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8",
        QT_QPA_PLATFORM="offscreen", AUTOMATION_STUDIO_DATA_ROOT=str(tmp_path / "data"),
        AUTOMATION_STUDIO_RESIDENT_STATE_DIR=str(tmp_path / "resident"),
        AUTOMATION_STUDIO_RUN_OUTPUT_DIR=str(tmp_path / "ui-runs"))
    for name in ("STRATEGY_MEMORY", "BEHAVIOR_LEARNING"):
        for suffix in ("ROOT", "PATH"):
            env.pop(f"AUTOMATION_STUDIO_{name}_{suffix}", None)
    result = subprocess.run([sys.executable, "-B", "-c", WORKBENCH, str(tmp_path), mode],
        cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf8", timeout=160)
    (tmp_path / "process-output.txt").write_text(result.stdout + result.stderr, encoding="utf8")
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads((tmp_path / "workbench-evidence.json").read_text(encoding="utf8"))


@pytest.mark.parametrize("mode", ["original", "corrected"])
def test_saved_example_in_ordinary_workbench_without_service_overrides(tmp_path, mode):
    evidence = _run_workbench(tmp_path, mode)
    assert evidence["original"]["unique_runner"] and not evidence["io_overrides"]


@pytest.mark.skipif(os.environ.get("KOYORI_S3_REAL_PROVIDER") != "1", reason="explicit local model acceptance")
def test_real_model_repairs_saved_data_task_via_normal_ui(tmp_path):
    _run_workbench(tmp_path, "real_model")
