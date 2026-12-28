"""Synthetic project, actual plan/agenda owners, no network or desktop input."""
import json
import time
from types import SimpleNamespace as NS

import pytest
from PySide6.QtWidgets import QApplication

from automation_studio.companion_task_awareness import read_companion_task_context
from automation_studio.koyori_companion_service import KoyoriCompanionService
from automation_studio.koyori_companion_settings import KoyoriCompanionSettings
from automation_studio.koyori_desktop_shell import _save_reviewed_project_plan
from automation_studio.koyori_project_home import KoyoriProjectHomeStore
from automation_studio.project_task_agenda import ProjectTaskAgenda, read_active_project_task_summary
from automation_studio.project_task_plan import ProjectTaskPlanService, TaskPlanError
from automation_studio.project_task_plan_proposal import ProjectTaskPlanProposalService
from automation_studio.ui_qt.dialogs.task_plan_dialog import TaskPlanDialog
from automation_studio.ui_qt.panels.koyori_companion_panel import KoyoriCompanionHubPanel


def arguments():
    goal = dict(title="整理资料", description="归档并复核", completion={"kind": "MANUAL_REVIEW"})
    return dict(goal=goal, explanation="先整理再核对", uncertainties=["尚缺技能"], items=[
        dict(goal, kind="MILESTONE", local_ref="m", parent_ref="", dependencies=[]),
        dict(goal, kind="SUBTASK", local_ref="a", parent_ref="m", dependencies=[],
             title="归档文档", completion={"kind": "ACTION_VERIFIED"}),
        dict(goal, kind="SUBTASK", local_ref="b", parent_ref="m", dependencies=["a"], title="核对文件"),
    ])


@pytest.fixture
def env(tmp_path):
    home = KoyoriProjectHomeStore(tmp_path / "home")
    project = home.create_project(tmp_path / "desktop", display_name="桌面")
    home.open_project(project.manifest_path)
    current = lambda: home.load().active_project_id
    owner = ProjectTaskPlanProposalService(ProjectTaskPlanService(project.manifest_path), None,
                                          current_project_id=current)
    calls, replies = [], []

    def invoke(projection, request, **options):
        assert options["cloud_consent"] and options["sensory_attachment_repository"] is None
        calls.append(str((projection, request)))
        args = replies.pop(0)
        intent = NS(intent_kind="PROPOSE_TASK_PLAN", capability_handle="", summary="", arguments=args)
        return NS(response=NS(intent=intent) if args is not None else None, error_code="PAID_ERROR",
                  detail=json.dumps({"usage": {"prompt_tokens": 1100, "completion_tokens": 30}}))

    service = KoyoriCompanionService(KoyoriCompanionSettings(chat_backend="brain_provider",
        chat_provider_id="openai", chat_model_id="model"), base_dir=tmp_path / "notes",
        provider_host=NS(resolve=lambda *_: NS(network_scope="OFFICIAL_HTTPS"), invoke=invoke))
    app = QApplication.instance() or QApplication([])
    panel = KoyoriCompanionHubPanel(service, recent_run_summary=lambda: "")
    panel.configure_project_plans(tmp_path / "home", current, None, _save_reviewed_project_plan)
    panel.refresh_agenda(project.manifest_path)
    yield NS(panel=panel, app=app, owner=owner, service=service, calls=calls, replies=replies,
             home=home, path=project.manifest_path, state=tmp_path / "home")
    panel.close_background_jobs()
    panel.close()
    service.close()


def request(env):
    env.panel.task_button.click()
    end = time.monotonic() + 10
    while env.panel.draft_busy and time.monotonic() < end:
        env.app.processEvents()
        time.sleep(.005)
    assert not env.panel.task_card.isHidden(), env.panel.chat_status.text()
    return env.panel.task_text.toPlainText()


def test_review_before_save_reuse_and_agenda(env):
    p = env.panel
    p.chat_input.setText(r"整理资料 D:\Private Folder\secret-folder\x，hwnd=0xDEADBEEF")
    p.cloud_consent.setChecked(True)
    env.replies.extend([{"invalid": True}, arguments()])
    text = request(env)
    assert "2260 Token" in text and "依赖 归档文档" in text and "缺少技能" in text and "尚缺技能" in text
    assert len(env.calls) == 2 and "arguments_schema" in env.calls[0]
    assert all("secret-folder" not in c and "DEADBEEF" not in c for c in env.calls)
    assert not env.owner.service.plans() and not p.task_select.isChecked()
    p.task_select.setChecked(True)
    p.task_save.click()
    assert env.owner.service.selected().payload["approval"] == "DRAFT"
    for query in ("", "整理资料", "归档文档", "归档并复核"):
        p.chat_input.setText(query)
        assert "0 Token" in request(env)
        assert not p.task_force.isHidden() and p.task_save.isHidden()
    assert len(env.calls) == 2 and not p.cloud_consent.isChecked()
    summary = read_active_project_task_summary(env.state)
    assert not summary["execution_authority"]
    p._agenda_ready((env.path, summary))
    assert "已验证 0/2" in p.agenda_text.text()
    p.fill_step.click()
    assert p.chat_input.text() == "归档文档"
    env.replies.append(arguments())
    p.cloud_consent.setChecked(True)
    p.task_force.click()
    end = time.monotonic() + 10
    while p.draft_busy and time.monotonic() < end:
        env.app.processEvents()
    assert len(env.calls) == 3 and not p.task_save.isHidden()
    p.task_discard.click()
    assert len(env.owner.service.plans()) == 1


def test_official_plan_schema_round_trip(env, monkeypatch, capsys):
    import sys
    from io import BytesIO
    from automation_studio.brain_embodiment_contract import validate_brain_provider_candidate
    from automation_studio.brain_provider_host import BrainProviderHost
    from provider_workers import openai_brain_provider_worker as worker

    monkeypatch.setenv("AUTOMATION_STUDIO_BRAIN_PROVIDER_NETWORK_SCOPE", "OFFICIAL_HTTPS")
    monkeypatch.setenv("OPENAI_API_KEY", "fixture-only")

    def respond(url, payload, **kwargs):
        assert "PROPOSE_TASK_PLAN" in str(payload["messages"]) and "secret-folder" not in str(payload)
        raw = dict(disposition="CANDIDATE", summary="待审", error_code="", intent=dict(
            intent_kind="PROPOSE_TASK_PLAN", capability_handle="", confidence=.8, summary="待审",
            arguments=arguments()))
        return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(raw)}}],
                "usage": {"total_tokens": 57}}

    def invoke(projection, request, **kw):
        turn = BrainProviderHost._provider_turn_input(projection, request)
        assert not turn["sensory_attachment_count"]
        envelope = dict(schema=worker.WORKER_REQUEST_SCHEMA, provider_id=worker.OPENAI_PROVIDER,
            model_id="model", network_scope="OFFICIAL_HTTPS", settings={"api_base_url": "https://api.openai.com/v1"},
            turn=turn)
        monkeypatch.setattr(sys, "stdin", NS(buffer=BytesIO(json.dumps(envelope).encode())))
        worker.main()
        result = json.loads(capsys.readouterr().out)
        assert result["ok"], result
        response = validate_brain_provider_candidate(request, result["candidate"],
            provider_id=worker.OPENAI_PROVIDER, model_id="model")
        assert response.intent.subject_ref == "project.task-plan.authoring"
        return NS(response=response, detail=result["detail"], error_code="")

    monkeypatch.setattr(worker, "request_completion", respond)
    monkeypatch.setattr(env.service.provider_host(), "invoke", invoke)
    result = env.service.draft_project_plan(r"整理 D:\secret-folder\x", env.owner, cloud_consent=True)
    assert result["tokens"] == 57 and not env.owner.service.plans()


def test_failure_billed_and_fused(env):
    env.service.set_cloud_token_budget(1000)
    env.replies.append(None)
    with pytest.raises(ValueError, match="NOT_AUTHORIZED"):
        env.service.draft_project_plan("新任务", env.owner)
    for reason in ("PAID_ERROR", "BUDGET_EXCEEDED"):
        with pytest.raises(ValueError, match=reason):
            env.service.draft_project_plan("新任务", env.owner, cloud_consent=True)
    assert env.service.usage_snapshot().cloud_total_tokens == 1130 and len(env.calls) == 1
    assert not env.owner.service.plans()


def test_no_invented_skill_or_stale_approval(env):
    bad = arguments()
    bad["items"][1]["skill_binding"] = {"capability_id": "fiction", "revision": "1"}
    env.replies.extend([bad, bad])
    with pytest.raises(TaskPlanError, match="NOT_IN_APPROVED_CATALOG"):
        env.service.draft_project_plan("新任务", env.owner, cloud_consent=True)
    env.replies.append(arguments())
    candidate = env.service.draft_project_plan("新任务", env.owner, cloud_consent=True)
    env.owner.current_project_id = lambda: "other"
    with pytest.raises(TaskPlanError, match="CONTEXT_CHANGED"):
        _save_reviewed_project_plan((env.owner, candidate), False)
    assert not env.owner.service.plans()


def test_bound_skill_rechecked_at_save(env, tmp_path):
    from tests.test_companion_soul_loop_blueprint_draft_and_reuse import _make_approved_registry

    registry, entry = _make_approved_registry(tmp_path)
    env.owner.registry = registry
    env.owner.prepare_definition()
    draft, _ = env.owner.materialize_arguments(arguments())
    editor = TaskPlanDialog(None, env.path)
    editor.review_draft(env.owner, draft)
    editor.tree.setCurrentItem(editor.tree.topLevelItem(0).child(0))
    editor.skill.setCurrentIndex(1)
    editor._flush()
    assert editor.draft["items"][1]["skill_binding"] == {k: entry[k] for k in ("capability_id", "revision")}
    env.owner.check_review(editor.draft)
    repo = registry.library_repository
    repo.revoke_membership(capability_id=entry["capability_id"], learned_capability_revision=entry["revision"],
        expected_content_hash=entry["content_hash"], expected_library_revision=repo.load().state["revision"],
        human_confirmed=True)
    with pytest.raises(TaskPlanError, match="NOT_IN_APPROVED_CATALOG"):
        editor.save_plan()
    assert not env.owner.service.plans()
    editor.deleteLater()


def test_editor_and_reconciliation(env, monkeypatch):
    env.owner.prepare_definition()
    draft, _ = env.owner.materialize_arguments(arguments())
    editor = TaskPlanDialog(None, env.path)
    editor.review_draft(env.owner, draft)
    editor.tree.setCurrentItem(editor.tree.topLevelItem(0).child(0))
    editor.policy.setCurrentIndex(2)
    editor.title.setText("存档")
    editor.completion.setCurrentIndex(editor.completion.findData("SCENE_PREDICATE"))
    editor.predicate.setPlainText('{"scene_path":"facts.done","operator":"eq","expected":true}')
    editor.tree.setCurrentItem(editor.tree.topLevelItem(0).child(1))
    editor.completion.setCurrentIndex(editor.completion.findData("ACTION_VERIFIED"))
    assert not env.owner.service.plans()
    editor.save_plan()
    editor.select_plan()
    item = env.owner.service.selected().payload["items"][1]
    assert item["parameters"]["reconciliation_policy"]["reversibility"] == "RETRY_IF_CONFIRMED_UNAPPLIED"
    editor.close()
    def observe():
        at = time.monotonic()
        frame = str(at)
        return {"ok": True, "scene_state": {"fresh": True, "frame_id": frame, "observed_at_ms": int(at * 1000),
            "facts": {"done": done}, "perception": {"frame_manifest": {
                "frame_id": frame, "materialization_id": "recording", "source_generation": 1,
                "backend_generation": 1, "window_generation": 1, "captured_at_monotonic": at}}}}

    done = True
    agenda = ProjectTaskAgenda(env.owner.service, observation_supplier=observe)
    agenda.observe(item["item_id"])
    registry = NS(synchronize=lambda **kw: {"entries": []})
    monkeypatch.setattr("automation_studio.companion_task_awareness._recent_runs", lambda _: [])
    for state, label in [("retained", "历史已验证成果已保留"), ("regressed", "回退待修 1 项"),
                         ("unknown", "副作用不确定，需人工确认")]:
        done = state != "regressed"
        if state != "unknown":
            agenda.reconcile_world_state()
        else:
            agenda.observe(item["item_id"])
            agenda.reconcile_uncertain_action(agenda.definition["items"][2]["item_id"],
                                              session_snapshot={}, episode={})
        before = env.owner.service.index.load().index.index_revision
        summary = read_active_project_task_summary(env.state)
        assert summary["verified_count"] == int(done)
        if state == "unknown":
            assert summary["last_effect_state"] == "UNKNOWN" and summary["cleanup_confirmed"] is None
        env.panel._agenda_ready((env.path, summary))
        context = read_companion_task_context(NS(state_dir=env.state), registry=registry,
                                              proposals=NS(count_pending=lambda: 0))
        for text in (context, env.panel.agenda_text.text()):
            assert label in text
            if state == "regressed":
                assert "存档" in text
        assert env.owner.service.index.load().index.index_revision == before
    assert env.owner.service.selected().payload["revision"] == 1
