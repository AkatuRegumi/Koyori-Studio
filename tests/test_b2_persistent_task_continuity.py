"""Project-owned completion evidence across real process and Qt restarts. No live I/O."""
from dataclasses import replace
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

from automation_studio.project_task_agenda import ProjectTaskAgenda, _resolution_ref
from automation_studio.project_task_plan import ProjectTaskPlanService, TaskPlanError
from tests.test_b1_project_task_plan import project, draft, save, select
from tests.test_b2_project_task_agenda import agenda, canonical
from tests.ic5_fixtures import scene

REGRESSION_META = {"tiers": ("focused",), "area": "b2_persistent_task_continuity",
    "serial": True, "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True}


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.setenv("AUTOMATION_STUDIO_DATA_ROOT", str(tmp_path / "data"))
    monkeypatch.setenv("AUTOMATION_STUDIO_RESIDENT_STATE_DIR", str(tmp_path / "resident"))
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")


def manual(tmp_path):
    return agenda(tmp_path, "MANUAL_REVIEW")


def complete(a, first):
    a.manual_review(first, approved=True, note="Explicit isolated user confirmation")


def history_asset(s, a):
    return next(x for x in s.index.load().index.assets if x.asset_id == a._history_asset_id())


def republish(s, entry, data):
    raw = (json.dumps(data, sort_keys=True) + "\n").encode()
    (s.manifest.project_root / entry.locator.relative_path).write_bytes(raw)
    index = s.index.load().index
    changed = replace(entry, fingerprint={"sha256": "sha256:" + sha256(raw).hexdigest()})
    s.index.compare_and_swap_write(replace(index, index_revision=index.index_revision + 1,
        assets=tuple(changed if x.asset_id == entry.asset_id else x for x in index.assets)), expected_revision=index.index_revision)


@pytest.mark.parametrize("kind", ["MANUAL_REVIEW", "OBSERVATION_ONLY", "SCENE_PREDICATE", "ACTION_VERIFIED", "ACTION_THEN_SCENE"])
def test_real_process_restart_recovers_only_exact_completion(tmp_path, kind):
    run_child("create", tmp_path, kind)
    before = json.loads((tmp_path / "before.json").read_text())
    run_child("reopen", tmp_path, kind)
    after = json.loads((tmp_path / "after.json").read_text())
    assert before["session_id"] != after["session_id"]
    assert before["completed_at_ms"] == after["completed_at_ms"]
    assert after["ec3_completed_at_ms"] == before["completed_at_ms"]
    assert after["first"] == "COMPLETED" and after["second"] == "READY"
    assert not after["old_session_present"] and not after["armed_item"] and after["pending_run"] is None
    assert after["turns_started"] == 0 and after["outstanding_work"] == 0
    assert after["observation_calls"] == 0 and not after["snapshot"]["execution_authorization_restored"]


def test_actual_qt_panel_across_application_processes(tmp_path):
    run_child("ui-create", tmp_path, "MANUAL_REVIEW")
    run_child("ui-reopen", tmp_path, "MANUAL_REVIEW")
    after = json.loads((tmp_path / "after.json").read_text())
    assert "COMPLETED" in after["ui_text"] and "READY" in after["ui_text"]
    assert "历史完成" in after["ui_text"] and not after["reconfirmed"]


def test_idempotent_confirmation_and_no_parent_auto_completion(tmp_path):
    _, s, a, first, _ = manual(tmp_path)
    complete(a, first)
    revision = s.index.load().index.index_revision
    record = a.details[first]
    complete(a, first)
    assert s.index.load().index.index_revision == revision
    assert a.details[first] == record and len(a._history_records) == 1
    b = ProjectTaskAgenda(s)
    assert b.agenda.items[first].state == "COMPLETED"
    assert all(i.state != "COMPLETED" for i in b.agenda.items.values() if i.item_kind != "SUBTASK")
    assert b.details[first]["current_condition_satisfied"] is None


@pytest.mark.parametrize("change", ["revision", "hash", "another-plan", "project"])
def test_plan_identity_changes_never_inherit_progress(tmp_path, change):
    _, s, a, first, _ = manual(tmp_path)
    complete(a, first)
    entry = history_asset(s, a); old_path = s.manifest.project_root / entry.locator.relative_path
    original = old_path.read_bytes()
    if change == "project":
        _, other = project(tmp_path / "other", "other")
        p = save(other, draft(other)); select(other, p); current = other
    elif change == "another-plan":
        p = save(s, draft(s)); select(s, p); current = s
    elif change == "revision":
        d = s.selected().payload; d["goal"]["description"] = "new revision"; save(s, d); current = s
    else:
        from automation_studio.project_task_plan import _hash
        index = s.index.load().index; asset = next(x for x in index.assets if x.asset_kind == "task.plan")
        file = s.manifest.project_root / asset.locator.relative_path
        data = json.loads(file.read_text()); data["goal"]["description"] = "same revision, other content"
        data["content_hash"] = _hash({k:v for k,v in data.items() if k != "content_hash"})
        republish(s, asset, data); current = s
    b = ProjectTaskAgenda(current)
    assert not b.restored_items and all(i.state != "COMPLETED" for i in b.agenda.items.values())
    assert old_path.read_bytes() == original
    if change in {"revision", "hash"}: assert "VERSION_CHANGED" in b.history_reason


def test_project_move_preserves_relative_history_and_approved_facts(tmp_path):
    _, s, a, first, second = manual(tmp_path); complete(a, first)
    old = s.manifest.project_root.resolve(); new = (tmp_path / "moved-project").resolve()
    assert old.parent == new.parent == tmp_path.resolve() and not new.exists()
    os.rename(old, new)
    b = ProjectTaskAgenda(ProjectTaskPlanService(new / s.manifest.manifest_path.name))
    assert b.agenda.items[first].state == "COMPLETED" and b.agenda.items[second].state == "READY"
    assert b.armed_item == "" and b.pending_run is None


@pytest.mark.parametrize("bad", ["missing", "damaged", "literal-completed", "item", "project", "review", "dependency"])
def test_missing_damaged_or_forged_history_never_restores_completion(tmp_path, bad):
    _, s, a, first, second = manual(tmp_path)
    if bad == "dependency":
        d = s.selected().payload; d['items'][2]['completion'] = {"kind": "MANUAL_REVIEW"}
        save(s, d); a = ProjectTaskAgenda(s)
    complete(a, first)
    entry = history_asset(s, a); p = s.manifest.project_root / entry.locator.relative_path
    d = json.loads(p.read_text())
    if bad == "missing": p.unlink()
    elif bad == "damaged": p.write_text('{"partial":', encoding="utf-8")
    else:
        if bad == "literal-completed": d["records"] = [{"item_id": first, "state": "COMPLETED"}]
        if bad == "item": d["records"][0]["item_id"] = "item_" + "f" * 32
        if bad == "project": d["project_id"] = "kproj_" + "f" * 32
        if bad == "review":
            d["records"][0]["evidence"]["actor"] = "MODEL"
            d["records"][0]["resolution_ref"] = _resolution_ref(d["records"][0]["evidence"])
        if bad == "dependency":
            record = d["records"][0];record["item_id"] = second;record["evidence"]["item_id"] = second
            record["resolution_ref"] = _resolution_ref(record["evidence"])
        republish(s, entry, d)
    b = ProjectTaskAgenda(s)
    assert b.history_status == "UNAVAILABLE" and not b.restored_items
    if bad == "dependency": assert "DEPENDENCY_EVIDENCE_MISSING" in b.history_reason
    assert all(i.state != "COMPLETED" for i in b.agenda.items.values())
    with pytest.raises(ValueError): complete(b, first)


def test_two_windows_conflict_without_overwriting_or_false_completion(tmp_path):
    _, s, a, first, _ = manual(tmp_path)
    b = ProjectTaskAgenda(ProjectTaskPlanService(s.manifest.manifest_path))
    complete(a, first)
    entry = history_asset(s, a); raw = (s.manifest.project_root / entry.locator.relative_path).read_bytes()
    with pytest.raises(ValueError, match="REVISION_CONFLICT"): complete(b, first)
    assert b.agenda.items[first].state != "COMPLETED"
    assert (s.manifest.project_root / entry.locator.relative_path).read_bytes() == raw
    assert ProjectTaskAgenda(s).agenda.items[first].state == "COMPLETED"


@pytest.mark.parametrize("phase,restored", [("crash-before", False), ("crash-after", True)])
def test_process_exit_at_index_publication_boundary(tmp_path, phase, restored):
    run_child("prepare", tmp_path, "MANUAL_REVIEW")
    run_child(phase, tmp_path, "MANUAL_REVIEW", expected=73)
    meta = json.loads((tmp_path / "meta.json").read_text())
    b = ProjectTaskAgenda(ProjectTaskPlanService(meta["manifest"]))
    assert (b.agenda.items[meta["first"]].state == "COMPLETED") is restored
    assert not b.armed_item and b.pending_run is None
    # A fully written but unindexed revision is not authority after an exit.
    assert list((Path(meta["manifest"]).parent / "task_plans").rglob("completion_history/*/*.json"))


def test_write_failure_does_not_claim_persisted_or_ec3_completed(tmp_path, monkeypatch):
    _, s, a, first, _ = manual(tmp_path)
    def rejected(*args, **kwargs): raise OSError("isolated index write failure")
    monkeypatch.setattr(s.index, "compare_and_swap_write", rejected)
    with pytest.raises(OSError): complete(a, first)
    assert a.agenda.items[first].state != "COMPLETED" and a.history_status != "SAVED"
    assert not ProjectTaskAgenda(s).restored_items


def test_published_fact_survives_projection_failure_without_double_commit(tmp_path, monkeypatch):
    _, s, a, first, _ = manual(tmp_path)
    original = a.ec3.complete_item
    def projection_failed(*args, **kwargs): raise ValueError('isolated projection interruption after commit')
    monkeypatch.setattr(a.ec3, 'complete_item', projection_failed)
    with pytest.raises(ValueError, match='projection interruption'): complete(a, first)
    assert a.history_status == 'SAVED' and a.agenda.items[first].state != 'COMPLETED'
    assert a.details[first]['reason'] == 'B2_HISTORY_COMMITTED_PROJECTION_PENDING'
    record = a._history_records[0]
    index_revision = s.index.load().index.index_revision
    b = ProjectTaskAgenda(s)
    assert b.agenda.items[first].state == 'COMPLETED'
    monkeypatch.setattr(a.ec3, 'complete_item', original)
    a._complete(first, record['evidence'])  # Redelivery of that exact owner-validated event, no new review/input.
    assert len(a._history_records) == 1 and s.index.load().index.index_revision == index_revision
    assert a.details[first]['completed_at_ms'] == record['completed_at_ms']


@pytest.mark.parametrize("case", ["unknown", "rejected", "stop", "cancel"])
def test_unverified_or_interrupted_canonical_run_has_no_durable_completion(tmp_path, monkeypatch, case):
    from tests.test_s3_physical_text_blueprint import _owner
    owner = _owner(tmp_path)
    _, s, a, first, _ = agenda(tmp_path / "plan", "ACTION_VERIFIED", application=owner)
    original = owner._record_task_evidence
    def event(payload):
        original(payload)
        if case in {"stop", "cancel"} and payload.get("event") == "node_enter":
            owner.command(payload['run_id'], case, reason='explicit isolated interruption')
    monkeypatch.setattr(owner, '_record_task_evidence', event)
    try:
        _, outcome, world = canonical(a, tmp_path, condition=case if case in {'unknown', 'rejected'} else 'normal')
        a.accept_outcome(outcome)
        b = ProjectTaskAgenda(s)
        assert b.agenda.items[first].state == 'READY' and b._history_revision == 0
        assert not b._history_records and not b.armed_item and b.pending_run is None
        assert not outcome.result.strategy_memory_commit_receipts
    finally: owner.close_task_journal()


def run_child(phase, root, kind, expected=0):
    env = dict(os.environ, AUTOMATION_STUDIO_DATA_ROOT=str(root / "child-data"),
        AUTOMATION_STUDIO_RESIDENT_STATE_DIR=str(root / "child-state"), QT_QPA_PLATFORM="offscreen",
        PYTHONPATH=str(Path(__file__).parent))  # Same fixture import root as pytest.
    r = subprocess.run([sys.executable, "-X", "utf8", "-B", "-m", "tests.test_b2_persistent_task_continuity",
        phase, str(root), kind], env=env, capture_output=True, encoding="utf-8", timeout=30)
    (root / (phase + "-stderr.txt")).write_text(r.stderr, encoding="utf-8")
    assert r.returncode == expected, r.stderr[-4000:]


def child(phase, root, kind):
    root = Path(root)
    creating = phase in {"create", "ui-create", "prepare"}
    if creating:
        home, s = project(root / "fixture"); d = draft(s); d['items'][1]['completion'] = {"kind": kind}
        if kind in {"SCENE_PREDICATE", "ACTION_THEN_SCENE"}:
            d['items'][1]['completion']['predicate'] = {"scene_path": "facts.done" if kind == "SCENE_PREDICATE" else "text.primary.value",
                "operator": "eq", "expected": True if kind == "SCENE_PREDICATE" else "1359"}
        p = save(s, d); select(s, p)
        meta = {"manifest": str(s.manifest.manifest_path), "home_state": str(home.state_dir),
            "first": d['items'][1]['item_id'], "second": d['items'][2]['item_id']}
        (root / "meta.json").write_text(json.dumps(meta))
    else:
        meta = json.loads((root / "meta.json").read_text());s = ProjectTaskPlanService(meta['manifest'])
    if phase == "prepare": return
    calls = []
    def observe():
        if not creating: raise AssertionError("restart requested a new observation")
        calls.append(1); return {"ok": True, "scene_state": scene(True, frame="formal-observation")}
    a = ProjectTaskAgenda(s, observation_supplier=observe)
    panel = app = None
    if phase.startswith('ui-'):
        from PySide6.QtWidgets import QApplication, QPushButton, QInputDialog, QMessageBox
        from automation_studio.ui_qt.widgets.task_agenda_panel import TaskAgendaPanel
        app = QApplication([])
        panel = TaskAgendaPanel(controller=SimpleNamespace(state_dir=meta['home_state'], observe_fresh_once=observe))
        panel.findChild(QPushButton, 'LoadTaskAgenda').click();a = panel.coordinator
        QInputDialog.getText = lambda *args: ('isolated explicit Qt review', True)
        QMessageBox.question = lambda *args: QMessageBox.StandardButton.Yes
    if phase.startswith('crash-'):
        original = s.index.compare_and_swap_write
        def exit_at_publication(*args, **kwargs):
            if phase == 'crash-after': original(*args, **kwargs)
            os._exit(73)
        s.index.compare_and_swap_write = exit_at_publication
        complete(a, meta['first'])
        raise AssertionError('expected process exit')
    if creating:
        if phase == 'ui-create': panel.findChild(QPushButton, 'ReviewTaskAgenda').click()
        elif kind == 'MANUAL_REVIEW': complete(a, meta['first'])
        elif kind in {'OBSERVATION_ONLY','SCENE_PREDICATE'}: a.observe(meta['first'])
        else:
            from tests.test_s3_physical_text_blueprint import _owner
            owner = _owner(root);a.application_service = owner
            try:
                _, outcome, world = canonical(a, root)
                a.accept_outcome(outcome)
                assert world.keys == ['backspace'] and outcome.receipt.unique_runner
            finally: owner.close_task_journal()
        (root / 'before.json').write_text(json.dumps({'session_id':a.session.session_id,
            'completed_at_ms':a.details[meta['first']]['completed_at_ms']}))
    else:
        before = json.loads((root/'before.json').read_text())
        before_revision = a._history_revision
        if phase == 'ui-reopen':
            QInputDialog.getText = lambda *args: (_ for _ in ()).throw(AssertionError('asked to confirm old completion'))
            panel.findChild(QPushButton, 'ReviewTaskAgenda').click()
        result = {'session_id':a.session.session_id,'first':a.agenda.items[meta['first']].state,
            'second':a.agenda.items[meta['second']].state,'old_session_present':before['session_id'] in a.kernel._sessions,
            'completed_at_ms':a.details[meta['first']]['completed_at_ms'], 'observation_calls':len(calls),
            'ec3_completed_at_ms':a.agenda.items[meta['first']].completed_at_ms,
            'armed_item':a.armed_item,'pending_run':a.pending_run,'turns_started':a.session.turns_started,
            'outstanding_work':len(a.session.outstanding_work),'snapshot':a.snapshot(),
            'ui_text':panel.text.toPlainText() if panel else '', 'reconfirmed':a._history_revision != before_revision}
        (root/'after.json').write_text(json.dumps(result))
    if panel: panel.close();app.processEvents()


if __name__ == '__main__': child(*sys.argv[1:4])
