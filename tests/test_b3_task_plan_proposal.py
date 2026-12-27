"""Actual BE2 subprocess + BE0/1/3/4 + B1 CAS + ordinary Qt; no cloud/input."""
from copy import deepcopy
import json
from pathlib import Path
import threading
import time
from types import SimpleNamespace
from uuid import uuid4

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox, QPushButton

from automation_studio.brain_provider_host import BrainProviderHost, BrainProviderRegistry
from automation_studio.project_task_plan import TaskPlanError, _hash
from automation_studio.project_task_plan_proposal import ProjectTaskPlanProposalService
from automation_studio.ui_qt.dialogs.task_plan_dialog import TaskPlanDialog
from test_b1_project_task_plan import project, draft, save, select, qt

ROOT = Path(__file__).resolve().parents[1]
REGRESSION_META = {"tiers": ("focused",), "area": "b3_task_plan", "serial": True,
    "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True}


def wire_items(items, prefix="step"):
    aliases = {row["item_id"]: f"{prefix}_{n}" for n, row in enumerate(items, 1)}
    result = []
    for row in items:
        item = deepcopy(row)
        item["local_ref"] = aliases[item.pop("item_id")]
        parent = item.pop("parent_id")
        item["parent_ref"] = aliases[parent] if parent else ""
        item["dependencies"] = [aliases[ref] for ref in item["dependencies"]]
        result.append(item)
    return result


def arguments(service, scenario="文档编辑"):
    d = draft(service, scenario)
    if "DNF" in scenario:
        for row, title, kind in zip(d["items"][1:],
                ("进入副本（人工确认入场）", "处理战斗（待确认适用技能）", "人工确认副本完成"),
                ("MANUAL_REVIEW", "ACTION_VERIFIED", "MANUAL_REVIEW")):
            row.update(title=title, completion={"kind": kind})
        d["items"].append({"item_id": "item_" + uuid4().hex, "kind": "SUBTASK",
            "parent_id": d["items"][0]["item_id"], "title": "领取奖励并人工核对", "description": "游戏机制待用户确认；无固定按键或场景路径",
            "dependencies": [d["items"][-1]["item_id"]], "completion": {"kind": "MANUAL_REVIEW"}})
    else:
        for row, title in zip(d["items"][1:], ("打开并检查指定文本文件", "修改内容", "检查并保存结果")):
            row["title"] = title
    return {"goal": d["goal"], "items": wire_items(d["items"]), "explanation": "提出待人审的阶段和依赖。",
        "uncertainties": ["尚无游戏机制或场景路径证据，请人工确认。"]}


def owner(tmp_path, *, args=None, delay=0, invalid=False):
    home, service = project(tmp_path)
    args = args or arguments(service)
    response = tmp_path / "model.json"
    response.write_text(json.dumps(args), encoding="utf8")
    worker = tmp_path / "recording_worker.py"
    worker.write_text('''import json,sys,time
sys.path.insert(0, sys.argv[1])
from ollama_brain_provider_worker import _bind_trusted_provider_candidate
e=json.load(sys.stdin);t=e['turn'];time.sleep(float(sys.argv[3]))
a=json.load(open(sys.argv[2],encoding='utf8'))
c={'disposition':'CANDIDATE','summary':'测试模型规划','error_code':'','intent':{
 'intent_kind':'PROPOSE_TASK_PLAN','summary':'定义候选待人工审核','capability_handle':'','confidence':0.8,'arguments':a}}
if sys.argv[4]=='True': print('invalid JSON')
else: print(json.dumps({'schema':'brain_provider_worker_result_v0_1','ok':True,
 'provider_id':e['provider_id'],'model_id':e['model_id'],'request_id':t['request_id'],
 'candidate':_bind_trusted_provider_candidate(t,c),'error_code':'','detail':'RECORDING ONLY'}))
''', encoding="utf8")
    registry = BrainProviderRegistry.from_dict({"schema": "brain_provider_registry_v0_1", "providers": [{
        "provider_id": "recording.b3", "model_id": "recording.plan", "network_scope": "NONE",
        "worker_argv": ["{python}", str(worker), str(ROOT / "provider_workers"), str(response), str(delay), str(invalid)]}]})
    health = SimpleNamespace(new_work_admission=lambda **kw: {"schema": "device_health_new_work_admission_v0_1",
        "source": "DeviceHealthBodyService", "workload": kw["workload"], "device": kw.get("device", ""),
        "admitted": True, "reason": "HEALTH_ADMITTED"})
    host = BrainProviderHost(registry, device_health_service=health)
    p = ProjectTaskPlanProposalService(service, host, current_project_id=lambda: home.load().active_project_id,
        evidence_dir=tmp_path / "evidence")
    return p, service, home, response


def generate(p, *, base=None):
    p.prepare("规划任务定义，不执行任何动作。", base=base)
    return p.generate("recording.b3", "recording.plan")


@pytest.mark.parametrize("scenario", ["文本文件编辑与检查", "DNF 副本挑战"])
def test_two_scenarios_proposal_edit_review_save_reopen_ec3(tmp_path, scenario):
    from automation_studio.project_task_agenda import ProjectTaskAgenda
    p, service, home, response = owner(tmp_path)
    response.write_text(json.dumps(arguments(service, scenario)), encoding="utf8")
    proposal = generate(p)
    if "DNF" in scenario:
        assert len(proposal.draft["items"]) == 5
        assert all("skill_binding" not in i and "predicate" not in i["completion"] for i in proposal.draft["items"])
    assert not service.plans() and service.selected() is None
    assert p.session.turns_committed == 1
    assert proposal.evidence["state"] == "UNREVIEWED"
    assert proposal.evidence["admission"]["ticket"]["route_owner"] == "project.task_plan.review_candidate"
    changed = proposal.draft
    changed["items"][1]["title"] += "（人工编辑）"
    changed["items"][3]["dependencies"] = [changed["items"][1]["item_id"]]
    plan = p.approve(proposal, changed, reviewed_hash=_hash(changed))
    assert plan.payload["author"] == "USER" and plan.payload["approval"] == "DRAFT"
    assert plan.payload["revision"] == 1
    select(service, plan)
    assert type(service)(service.manifest.manifest_path).selected().payload == plan.payload
    agenda = ProjectTaskAgenda(service)
    assert agenda.definition["content_hash"] == plan.payload["content_hash"]
    assert not agenda.session.turns_started and agenda.pending_run is None
    review = json.loads((p.evidence_dir / ("review-" + proposal.proposal_id + ".json")).read_bytes())
    assert review["decision"] == "APPROVED" and not review["execution_authorized"]
    assert p.host.active_worker_count() == 0


def test_revise_uses_be1_baseline_and_original_cas(tmp_path):
    p, service, _, response = owner(tmp_path)
    original = save(service, draft(service)); select(service, original)
    args = {**arguments(service), "goal": original.payload["goal"], "items": wire_items(original.payload["items"], "existing")}
    args["items"][1]["description"] = "模型提出的修订"
    response.write_text(json.dumps(args), encoding="utf8")
    proposal = generate(p, base=original)
    assert service.selected().payload == original.payload
    snapshot = proposal.evidence["snapshot"]
    assert any(r["source_schema"] == "koyori_task_plan_v1" for r in snapshot["selected"])
    second = p.approve(proposal, proposal.draft, reviewed_hash=_hash(proposal.draft))
    assert second.payload["revision"] == 2 and second.payload["plan_id"] == original.payload["plan_id"]
    with pytest.raises(ValueError): p.approve(proposal, proposal.draft, reviewed_hash=_hash(proposal.draft))


@pytest.mark.parametrize("bad", ["schema", "unknown-skill", "unapproved-skill", "cycle", "scene-path"])
def test_bad_model_candidate_never_saves(tmp_path, bad):
    p, service, _, response = owner(tmp_path)
    a = arguments(service)
    if bad == "schema": a["execution_authorized"] = True
    if bad in {"unknown-skill", "unapproved-skill"}:
        a["items"][1]["skill_binding"] = {"capability_id": "capability." + bad, "revision": "1"}
    if bad == "cycle": a["items"][1]["dependencies"] = [a["items"][3]["local_ref"]]
    if bad == "scene-path": a["items"][1]["completion"] = {"kind": "SCENE_PREDICATE", "predicate": {
        "scene_path": "facts.invented_game_win", "operator": "eq", "expected": True}}
    response.write_text(json.dumps(a), encoding="utf8")
    with pytest.raises(ValueError): generate(p)
    assert not service.plans() and p.proposal is None
    assert p.session.status == "CANCELLED"
    evidence = json.loads(next(p.evidence_dir.glob("brain.request.*.json")).read_bytes())
    assert evidence["state"] == "REJECTED"


@pytest.mark.parametrize("change", ["revision", "project", "context", "expiry", "reject", "identity", "draft-hash"])
def test_review_binding_rejects_stale_or_wrong_candidate(tmp_path, change):
    p, service, home, _ = owner(tmp_path)
    original = save(service, draft(service)); select(service, original)
    proposal = generate(p, base=original)
    before = service.selected().payload
    value = proposal.draft
    digest = _hash(value)
    if change == "revision":
        d = original.payload; d["goal"]["title"] = "并发保存"
        before = save(service, d).payload
    if change == "project":
        other = home.create_project(tmp_path / "other", display_name="另一个Project")
        home.open_project(other.manifest_path)
    if change == "context":
        service.select("task.plan." + original.payload["plan_id"], expected_context_revision=service.context.load().context_revision)
    if change == "expiry": p.now_ms = lambda: p.session.created_at_ms + p.session.policy.max_elapsed_ms + 1
    if change == "reject": p.reject()
    if change == "identity": value["plan_id"] = "plan_" + uuid4().hex; digest = _hash(value)
    if change == "draft-hash": value["goal"]["title"] = "审阅后被修改"
    with pytest.raises(ValueError): p.approve(proposal, value, reviewed_hash=digest)
    assert service.selected().payload == before


@pytest.mark.parametrize("mode", ["cancel", "project-change", "revision-change", "bad-provider", "expired-request"])
def test_pending_provider_failure_and_late_response(tmp_path, mode):
    p, service, home, _ = owner(tmp_path, delay=.45, invalid=mode == "bad-provider")
    original = save(service, draft(service)); select(service, original)
    p.prepare("规划任务，不执行", base=original)
    if mode == "expired-request":
        p.now_ms = lambda: p.request.expires_at_ms + 1
    errors = []
    def call():
        try: p.generate("recording.b3", "recording.plan")
        except ValueError as exc: errors.append(exc)
    thread = threading.Thread(target=call); thread.start()
    if mode == "cancel": time.sleep(.1); p.cancel()
    if mode == "project-change":
        other = home.create_project(tmp_path / "other", display_name="other"); home.open_project(other.manifest_path)
    if mode == "revision-change":
        d = original.payload; d["goal"]["title"] = "用户修改"; save(service, d)
    thread.join(10)
    assert not thread.is_alive() and errors and p.proposal is None
    assert p.host.active_worker_count() == 0
    assert len(service.plans()) == 1


@pytest.mark.parametrize("scenario", ["打开文本文件修改、检查并保存", "DNF进入副本、战斗、确认完成和领取奖励"])
def test_ordinary_qt_brain_review_edit_save_entry(tmp_path, monkeypatch, qt, scenario):
    p, service, home, response = owner(tmp_path)
    response.write_text(json.dumps(arguments(service, scenario)), encoding="utf8")
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: warnings.append(a[-1]))
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.StandardButton.Yes)
    dialog = TaskPlanDialog(None, service.manifest.manifest_path, proposal_owner=p)
    try:
        dialog.brain_goal.setText(scenario)
        dialog.findChild(QPushButton, "ProposeTaskPlan").click()
        assert dialog.brain_busy and not dialog.save_button.isEnabled()
        deadline = time.monotonic() + 10
        while dialog.brain_busy and time.monotonic() < deadline:
            qt.processEvents(); time.sleep(.01)
        assert dialog.brain_candidate is not None, dialog.brain_text.toPlainText()
        assert not service.plans()
        assert scenario in dialog.brain_text.toPlainText()
        dialog.tree.setCurrentItem(dialog.tree.topLevelItem(0).child(0))
        dialog.title.setText("人工修改步骤")
        dialog.tree.setCurrentItem(dialog.tree.topLevelItem(0).child(2))
        for i in range(dialog.dependencies.count()):
            row = dialog.dependencies.item(i)
            row.setSelected(row.data(Qt.ItemDataRole.UserRole) == dialog.draft["items"][1]["item_id"])
        dialog.findChild(QPushButton, "SaveTaskPlan").click()
        assert not warnings, warnings
        assert dialog.draft["revision"] == 1 and dialog.draft["items"][1]["title"] == "人工修改步骤"
        dialog.findChild(QPushButton, "SelectCurrentTaskPlan").click()
        reopened = TaskPlanDialog(None, service.manifest.manifest_path, proposal_owner=p)
        assert reopened.draft == dialog.draft
        reopened.accept()
    finally: dialog.accept()


def test_qt_reject_and_cancel_leave_formal_definition_unchanged(tmp_path, monkeypatch, qt):
    p, service, _, _ = owner(tmp_path)
    original = save(service, draft(service)); select(service, original)
    dialog = TaskPlanDialog(None, service.manifest.manifest_path, proposal_owner=p)
    dialog.brain_goal.setText("提出新的计划")
    dialog.request_brain()
    deadline = time.monotonic() + 10
    while dialog.brain_busy and time.monotonic() < deadline: qt.processEvents(); time.sleep(.01)
    assert dialog.brain_candidate is not None
    dialog.findChild(QPushButton, "RejectTaskPlanCandidate").click()
    assert dialog.draft == original.payload and service.selected().payload == original.payload
    assert dialog.brain_candidate is None
    dialog.request_brain(); dialog.findChild(QPushButton, "CancelTaskPlanProposal").click()
    deadline = time.monotonic() + 10
    while dialog.brain_busy and time.monotonic() < deadline: qt.processEvents(); time.sleep(.01)
    assert dialog.brain_candidate is None and service.selected().payload == original.payload
    dialog.accept()


def test_qt_revise_decline_approval_then_conflict(tmp_path, monkeypatch, qt):
    p, service, _, response = owner(tmp_path)
    original = save(service, draft(service)); select(service, original)
    a = arguments(service); a.update(goal=original.payload["goal"], items=wire_items(original.payload["items"], "existing"))
    a["items"][2]["title"] = "Brain 调整后的步骤"
    response.write_text(json.dumps(a), encoding="utf8")
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: warnings.append(a[-1]))
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.StandardButton.No)
    dialog = TaskPlanDialog(None, service.manifest.manifest_path, proposal_owner=p)
    dialog.brain_mode.setCurrentIndex(dialog.brain_mode.findData("REVISE"))
    dialog.brain_goal.setText("修订现有任务")
    dialog.request_brain()
    deadline = time.monotonic() + 10
    while dialog.brain_busy and time.monotonic() < deadline: qt.processEvents(); time.sleep(.01)
    assert dialog.brain_candidate is not None
    assert "Brain 调整后的步骤" in dialog.brain_text.toPlainText()
    dialog.save_button.click()
    assert service.selected().payload == original.payload and dialog.brain_candidate is not None
    newer = original.payload; newer["goal"]["description"] = "用户在别处修订"
    saved = save(service, newer)
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.StandardButton.Yes)
    dialog.save_button.click()
    assert any("B3_BASE_PLAN_CHANGED" in w for w in warnings)
    assert service.selected().payload == saved.payload
    dialog.accept()


def test_cloud_send_requires_per_request_consent_before_worker_or_credentials(tmp_path):
    p, service, _, _ = owner(tmp_path)
    p.host = BrainProviderHost.from_registry_file(ROOT / "config/resident_brain_provider_registry.json")
    p.prepare("只规划任务，不授权发送云端")
    with pytest.raises(TaskPlanError, match="BE2_CLOUD_PROJECTION_NOT_AUTHORIZED"):
        p.generate("provider.deepseek.api", "deepseek-flash")
    assert p.host.diagnostics()["started_count"] == 0
    assert not service.plans()


def test_new_plan_does_not_ignore_selected_plan_revision_change(tmp_path):
    p, service, _, _ = owner(tmp_path)
    original = save(service, draft(service)); select(service, original)
    proposal = generate(p)
    changed = original.payload; changed["goal"]["title"] = "并发更改当前计划"
    newer = save(service, changed)
    with pytest.raises(TaskPlanError, match="B3_BASE_PLAN_CHANGED"):
        p.approve(proposal, proposal.draft, reviewed_hash=_hash(proposal.draft))
    assert len(service.plans()) == 1 and service.selected().payload == newer.payload


def test_official_worker_schema_preserves_model_plan_arguments(tmp_path, monkeypatch):
    import importlib
    from automation_studio.brain_embodiment_contract import validate_brain_provider_candidate
    monkeypatch.syspath_prepend(str(ROOT / "provider_workers"))
    worker = importlib.import_module("deepseek_brain_provider_worker")
    p, service, _, _ = owner(tmp_path)
    request = p.prepare("规划一个任务定义")
    turn = p.host._provider_turn_input(p.projection, request)
    args = arguments(service)
    semantics = {"summary": "模型候选待人工审阅", "confidence": .8, "plan": args}
    monkeypatch.setenv("DEEPSEEK_API_KEY", "isolated-test-key-not-user-credential")
    sent = []
    def http(path, key, timeout, body):
        sent.append(body)
        return {"model": "deepseek-flash", "choices": [{"finish_reason": "stop",
            "message": {"content": json.dumps(semantics)}}]}
    monkeypatch.setattr(worker, "_http", http)
    result = worker.handle({"schema": "brain_provider_worker_request_v0_1", "provider_id": "provider.deepseek.api",
        "model_id": "deepseek-flash", "network_scope": "OFFICIAL_HTTPS", "turn": turn,
        "settings": {"api_base_url": "https://api.deepseek.com"}})
    assert result["ok"], result
    assert result["candidate"]["intent"]["arguments"] == args
    parsed = validate_brain_provider_candidate(request, result["candidate"], provider_id="provider.deepseek.api", model_id="deepseek-flash")
    assert parsed.intent.subject_ref == "project.task-plan.authoring"
    assert "isolated-test-key" not in json.dumps(sent) + json.dumps(result)
    assert not service.plans()
