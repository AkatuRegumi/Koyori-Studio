"""W0–W5. Only the product can plan, admit and dispatch actions."""
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
import json
import time
from types import SimpleNamespace as NS

import pytest
from PySide6.QtWidgets import QApplication, QPushButton, QMessageBox, QInputDialog

from automation_studio.learned_capability_registry import LearnedCapabilityRegistryRepository
from automation_studio.autonomous_practice_episode import AutonomousPracticeEpisodeProjectionService
from automation_studio.blueprint_runtime_product import RuntimeServiceBundle
from automation_studio.canonical_application_run_service import CanonicalApplicationRunService
from automation_studio.cognition_candidate_final_admission import CognitionCandidateApplicabilityContext
from automation_studio.cognition_semantic_composition_activation import CognitionSemanticCompositionActivation
from automation_studio.cognition_semantic_composition_final_admission import CognitionSemanticCompositionFinalAdmissionBridge
from automation_studio.companion_task_awareness import task_agenda_text
from automation_studio.koyori_companion_service import KoyoriCompanionService
from automation_studio.koyori_companion_settings import KoyoriCompanionSettings
from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
from automation_studio.learned_behavior_library import LearnedBehaviorLibraryRepository
from automation_studio.learned_capability_semantic_index import LearnedCapabilitySemanticIndexRepository
from automation_studio.nodes.builtin import default_registry
from automation_studio.practice_permission import PracticePermissionRepository, PracticePermissionService
from automation_studio.project_task_agenda import MANUAL_HOLD, ProjectTaskAgenda, read_active_project_task_summary
from automation_studio.resident_application_host import ResidentApplicationHost
from automation_studio.resident_local_control import ResidentLocalControlServer
from automation_studio.resident_request_inbox import ResidentRequestInbox
from automation_studio.supervised_autonomous_practice import SupervisedAutonomousPracticeSessionService
from automation_studio.ui_qt.panels.koyori_companion_panel import KoyoriCompanionHubPanel
from automation_studio.project_task_plan import TaskPlanError
from automation_studio.project_task_plan_proposal import ProjectTaskPlanProposalService
from automation_studio.ui_qt.dialogs.task_plan_dialog import TaskPlanDialog
from automation_studio.ui_qt.widgets.task_agenda_panel import TaskAgendaPanel
from tests.ic5_fixtures import recording_observation_port
from tests.test_b1_project_task_plan import project, draft, save, select
from tests.test_v4_500_0_verified_gameplay_skill_binding import _services, TARGET_PROFILE_ID, ENVIRONMENT_ID
from tests.test_s6_1a_input_release_truth_reproduction import (
    TARGETED_BACKEND, _WindowService, _isolated_native_service, _lease, _validator_for,
)
from tests.test_learned_skill_membership_revocation import revoke_payload
from tools.unattended_workday_exam import WorkdayDesktop, observe_lamps


@pytest.fixture
def qt():
    return QApplication.instance() or QApplication([])


def _predicate(name):
    return dict(scene_path=f"ui.{name}.active", operator="eq", expected=True, require_fresh=True)


def _teach(tmp_path, desk, name, *, identifier=None):
    desk.reset(lesson=name)
    key = desk.shortcuts[name]
    service, ref, _, host, library, _ = _services(tmp_path, key=key)
    original = host._environment_context.observe_fresh_once

    def observe():
        sample = original()
        sample.scene_state["ui"] = observe_lamps(desk.frame(), desk.labels)
        return sample

    recording_observation_port(host, observe)
    try:
        with pytest.MonkeyPatch.context() as ports:
            native, calls = _isolated_native_service(ports, TARGETED_BACKEND, "none",
                released_keys=NS(append=lambda vk: desk.receive(chr(vk).lower())))
            run = host.run

            def run_lesson(request, *, services, **kwargs):
                return run(replace(request, execution_mode="live_auto", operator_confirmed_real_input=True),
                    services=replace(services, input_executor=None, input_service=native,
                        input_window_service=_WindowService(), window_target_lease_provider=lambda _: _lease(),
                        window_target_lease_validator=lambda lease: lease.to_window_info()), **kwargs)

            ports.setattr(host, "run", run_lesson)
            result = service.verify(
                body_action_ref=ref, backend_id=TARGETED_BACKEND, capability_id=identifier or "desk." + name,
                display_name=desk.labels[name], goal_intent="office_work",
                operator_confirmed_real_input=True, expected_postcondition={**_predicate(name), "settle_seconds": 0.01},
                required_scene_preconditions=[_predicate(req) for req in desk.dependencies.get(name, ())],
            )
            assert result["ok"] and calls == [False, True] and desk.history == [name], result
        candidate = result["candidate"]
        service.approve_and_admit(candidate_id=candidate["candidate_id"],
                                  expected_candidate_hash=candidate["candidate_hash"])
        return library
    finally:
        host.shutdown(timeout=3)


def _catalog(tmp_path, desk):
    for name in desk.labels:
        if name != "checked":
            library = _teach(tmp_path, desk, name)
    registry = LearnedCapabilityRegistryRepository(library.root, library_repository=library)
    entries = registry.synchronize()["entries"]
    ids = [row["capability_id"] for row in entries]
    assert len(ids) >= 20 and ids.index("desk.sorted") >= 8
    return registry


def test_late_catalog(tmp_path):
    home, service = project(tmp_path)
    desk = WorkdayDesktop()
    for i in range(73):
        _teach(tmp_path, desk, "filter_00", identifier=f"desk.extra_{i:02}")
    registry = _catalog(tmp_path, desk)
    ids = [e["capability_id"] for e in registry.synchronize()["entries"]]
    assert len(ids) == 95 and ids[94] == "desk.sorted"
    owner = ProjectTaskPlanProposalService(service, None, current_project_id=lambda: home.load().active_project_id,
                                          registry=registry)
    before = registry.path.read_bytes()
    owner.prepare("请整理资料，生成预览，提交正本并归档回执")
    assert {"desk.sorted", "desk.preview", "desk.sent", "desk.archived"} <= {r["capability_id"] for r in owner.catalog}
    assert owner.approved_choices("sorted preview")[0]["capability_id"] in ("desk.preview", "desk.sorted")
    p = draft(service)
    match = next(r for r in owner.catalog if r["capability_id"] == "desk.sorted")
    p["items"][2]["skill_binding"] = {k: match[k] for k in ("capability_id", "revision")}
    catalog = owner.prepare_definition("设置筛选器", base=save(service, p))["approved_skill_choices"]
    assert match in catalog and len(catalog) == 20
    assert registry.path.read_bytes() == before


def _action_plan(tmp_path):
    home, service = project(tmp_path)
    p = draft(service)
    p["items"] = [p["items"][0], p["items"][2]]
    p["items"][1]["dependencies"] = []
    saved = save(service, p)
    select(service, saved)
    return home, service, saved.payload["items"][1]["item_id"]


def test_saved_skill(tmp_path, qt):
    from automation_studio.learned_capability_registry import LearnedCapabilityRegistryQuery
    home, service, _ = _action_plan(tmp_path)
    library = _teach(tmp_path, WorkdayDesktop(), "checked")
    registry = LearnedCapabilityRegistryRepository(library.root, library_repository=library)
    entry = registry.query(LearnedCapabilityRegistryQuery.create("test")).matches[0].entry
    dialog = TaskPlanDialog(None, home.load().entries[0].manifest_path, registry=registry)
    dialog.open_plan()
    dialog.tree.setCurrentItem(dialog.tree.topLevelItem(0).child(0))
    assert dialog.skill.isEnabled()
    dialog.skill_filter.setText("检查")
    dialog.skill.setCurrentIndex(1)
    dialog.save_plan()
    second = service.selected().payload
    assert second["revision"] == 2 and second["items"][1]["skill_binding"]["revision"] == entry.revision
    library.revoke_membership(**revoke_payload(library, entry))
    with pytest.raises(TaskPlanError, match="NOT_IN_APPROVED_CATALOG"):
        dialog.save_plan()
    assert second == service.selected().payload
    dialog.open_plan()
    dialog.tree.setCurrentItem(dialog.tree.topLevelItem(0).child(0))
    assert "已撤销" in dialog.skill.currentText()
    dialog.close()


def test_authorize_button(tmp_path, qt):
    panel = TaskAgendaPanel(controller=NS(state_dir=tmp_path))
    assert panel.findChild(QPushButton, "StartTaskAgenda")
    panel.close()


def _uncertain_action(tmp_path):
    from tests.ic5_fixtures import owned_run
    from tests.test_v4_412_0_gtl6_source_neutral_learned_capability_reviewed_admission import _gt5_verified_blueprint
    from automation_studio.project_task_plan import _hash

    home, service, item = _action_plan(tmp_path)
    path, _ = _gt5_verified_blueprint(tmp_path)
    owner, outcome = owned_run(path, "run.pending")
    receipt = owner.revalidate_terminal_evidence(outcome.run_id, expected_receipt=outcome.receipt)
    episode = {"episode_id": "ep.pending", "session_id": "session.pending", "goal_spec_id": item,
               "canonical_run": {"run_id": outcome.run_id, "terminal_receipt": receipt}}
    episode["content_hash"] = _hash(episode)
    agenda = ProjectTaskAgenda(service, application_service=owner)
    agenda.reconcile_uncertain_action(item, session_snapshot={"session_id": episode["session_id"]}, episode=episode)
    return home, service, item, agenda, receipt


def test_restored_hold(tmp_path, qt):
    from automation_studio.project_task_plan import _hash

    home, service, item, agenda, receipt = _uncertain_action(tmp_path)
    assert read_active_project_task_summary(home.state_dir)["manual_confirmation_required"]
    reopened = ProjectTaskAgenda(service)
    assert reopened.task_status_projection()["stop_reason"] == MANUAL_HOLD
    with pytest.raises(TaskPlanError, match=MANUAL_HOLD):
        reopened.next_ready_subtask()
    for actor, decision, note in (("MODEL", "MARK_APPLIED", "done"), ("USER", "MARK_APPLIED", " "),
                                  ("USER", "AUTO_RUN", "yes")):
        with pytest.raises(TaskPlanError, match="EXPLICIT_USER_DECISION"):
            reopened.resolve_manual_confirmation(item, actor=actor, decision=decision, note=note)
    reopened.resolve_manual_confirmation(item, decision="MARK_APPLIED", note="已看到回执")
    with pytest.raises(TaskPlanError, match="HISTORY_REVISION_CONFLICT"):
        agenda.resolve_manual_confirmation(item, decision="ALLOW_SINGLE_RETRY", note="过期确认")
    checked = ProjectTaskAgenda(service)
    evidence = checked.details[item]["evidence"]
    assert evidence["verified_learning_eligible"] is False and evidence["actor"] == "USER"
    assert evidence["run_id"] == receipt["run_id"] and evidence["receipt_hash"] == _hash(receipt)
    assert not checked.manual_confirmation_items and not checked.task_status_projection()["all_subtasks_verified"]


@pytest.mark.parametrize("field,bad", [("receipt_hash", "forged"), ("plan_content_hash", "other"),
    ("item_id", "unrelated"), ("retry_count", 1), ("requires_human_confirmation", False)])
def test_invalid_lock_refuses_restoration_and_input(tmp_path, field, bad):
    from tests.test_b2_persistent_task_continuity import history_asset, republish

    _, service, item, agenda, _ = _uncertain_action(tmp_path)
    asset = history_asset(service, agenda)
    data = json.loads((service.manifest.project_root / asset.locator.relative_path).read_bytes())
    data["unresolved_side_effects"][item][field] = bad
    republish(service, asset, data)
    reopened = ProjectTaskAgenda(service)
    assert reopened.history_status == "UNAVAILABLE" and not reopened.restored_items
    with pytest.raises(TaskPlanError, match="HISTORY_UNAVAILABLE"):
        reopened.next_ready_subtask()


def _wait(qt, condition, *, timeout=40):
    end = time.monotonic() + timeout
    while not condition() and time.monotonic() < end:
        qt.processEvents()
        time.sleep(.01)
    assert condition(), "product UI did not finish"


def _agenda_terminal(qt, env):
    # Match Home's monitor cadence. Consume the terminal snapshot once.
    deadline = time.monotonic() + 75
    interval = env.panel.timer.interval() / 1000
    while time.monotonic() < deadline:
        qt.processEvents()
        status = env.controller.practice_task_agenda_status()
        if not status["active"]:
            return status
        time.sleep(interval)
    raise AssertionError("agenda did not finish within 75 seconds")


def _language_port(projection, request, **kwargs):
    """Only the real user utterance and the candidate list shown to the provider are visible."""
    assert kwargs["cloud_consent"] and kwargs["sensory_attachment_repository"] is None
    facts = projection.to_dict()["selected"]
    payload = next(row["payload"] for row in facts if row["ref"] == "project.task-plan.authoring")
    assert not payload["execution_authorized"]
    names = {choice["display_name"]: choice for choice in payload["approved_skill_choices"]}
    goal = {"title": projection.goal_summary, "description": "处理本批文件", "completion": {"kind": "MANUAL_REVIEW"}}
    rows = [dict(goal, kind="MILESTONE", local_ref="batch", parent_ref="", dependencies=[])]
    missing = []
    for i, title in enumerate(projection.goal_summary.split("，")):
        row = dict(title=title, description=title, local_ref=f"step{i}", parent_ref="batch",
                   dependencies=[rows[-1]["local_ref"]] if i else [],
                   kind="SUBTASK", completion={"kind": "ACTION_VERIFIED"})
        if title in names:
            row["skill_binding"] = {k: names[title][k] for k in ("capability_id", "revision")}
        else:
            missing.append(title)
        rows.append(row)
    args = dict(goal=goal, items=rows, explanation="按用户给出的顺序", uncertainties=missing)
    intent = NS(intent_kind="PROPOSE_TASK_PLAN", capability_handle="", summary="", arguments=args)
    return NS(response=NS(intent=intent), detail="", error_code="")


def _review_and_rebind(tmp_path, home, service, desk, registry, qt):
    current = lambda: home.load().active_project_id
    path = home.load().entries[0].manifest_path
    chat = KoyoriCompanionService(KoyoriCompanionSettings(chat_backend="brain_provider",
        chat_provider_id="openai", chat_model_id="fixture"), base_dir=tmp_path / "notes",
        provider_host=NS(resolve=lambda *_: NS(network_scope="OFFICIAL_HTTPS"), invoke=_language_port))
    panel = KoyoriCompanionHubPanel(chat, recent_run_summary=lambda: "")
    panel._capability_registry = registry
    reviewed = []
    panel.configure_project_plans(home.state_dir, current, reviewed.append, None)
    panel.refresh_agenda(path)
    try:
        panel.chat_input.setText("整理资料，生成预览，检查结果，提交正本，归档回执")
        panel.cloud_consent.setChecked(True)
        panel.task_button.click()
        _wait(qt, lambda: not panel.draft_busy)
        assert not panel.task_card.isHidden(), panel.chat_status.text()
        assert panel.task_text.toPlainText().count("缺少技能") == 1, panel.task_text.toPlainText()
        assert not service.plans() and not desk.history
        with desk.operate("审阅保存并选用初稿"):
            panel.task_edit.click()
            owner, result = reviewed.pop()
            dialog = TaskPlanDialog(None, path, registry=registry, current_project_id=current)
            dialog.review_draft(owner, result["draft"])
            dialog.save_plan()
            dialog.select_plan()
            dialog.close()
        first = service.selected().payload
        assert first["revision"] == 1
        panel._agenda_ready((path, read_active_project_task_summary(home.state_dir, registry=registry)))
        jumps = []
        panel.agenda_requested.connect(lambda: jumps.append(True))
        next(b for b in panel.agenda_bar.findChildren(QPushButton) if b.text() == "查看任务议程…").click()
        assert jumps == [True] and not desk.history
        assert not panel.fill_step.isHidden()
        panel.fill_step.click()
        title = panel.chat_input.text()
        assert title == "检查结果"
        with desk.operate("示教并批准缺失技能"):
            _teach(tmp_path, WorkdayDesktop(seed=desk.seed), next(k for k, v in desk.labels.items() if v == title))
        with desk.operate("补绑并复核新版"):
            editor = TaskPlanDialog(None, path, registry=registry, current_project_id=current)
            editor.open_plan()
            root = editor.tree.topLevelItem(0)
            for index in range(root.childCount()):
                editor.tree.setCurrentItem(root.child(index))
                if not editor.skill.currentData():
                    editor.skill_filter.setText(editor.title.text())
                    assert editor.skill.count() == 2
                    editor.skill.setCurrentIndex(1)
                # User explicitly asks to re-check the approved skill's declared effect.
                editor.completion.setCurrentIndex(editor.completion.findData("ACTION_THEN_SCENE"))
                assert json.loads(editor.predicate.toPlainText())["scene_path"]
            editor.save_plan()
            editor.close()
        saved = service.selected().payload
        assert saved["plan_id"] == first["plan_id"] and saved["revision"] == 2
        assert all(r.get("skill_binding") for r in saved["items"] if r["kind"] == "SUBTASK")
        assert not desk.history
        return saved
    finally:
        panel.close_background_jobs()
        panel.close()
        chat.close()


@contextmanager
def _desktop_session(tmp_path, desk, *, input_fault="none", max_actions=14, live_review=False):
    """Restartable Home + authenticated loopback Resident; only the device ports are synthetic."""
    with pytest.MonkeyPatch.context() as ports:
        library = LearnedBehaviorLibraryRepository(tmp_path / "learned_library")
        registry = LearnedCapabilityRegistryRepository(library.root, library_repository=library)
        ids = [r["capability_id"] for r in registry.synchronize()["entries"]]
        index = LearnedCapabilitySemanticIndexRepository(library.root, registry_repository=registry)
        activation = CognitionSemanticCompositionActivation(semantic_index=index)
        admission = CognitionSemanticCompositionFinalAdmissionBridge(cognition_activation=activation,
            registry_repository=registry, semantic_index=index, node_registry=default_registry())
        target = {"active_profile_id": TARGET_PROFILE_ID, "status": "BOUND_RESOLVED",
                  "active_profile": {"profile_id": TARGET_PROFILE_ID, "profile_revision": 7},
                  "binding_generation": 11, "window_generation": 13}
        lease = replace(_lease(), profile_id=TARGET_PROFILE_ID, binding_generation=11, window_generation=13)
        native, calls = _isolated_native_service(ports, TARGETED_BACKEND, input_fault,
            released_keys=NS(append=lambda vk: desk.receive(chr(vk).lower())))
        app = CanonicalApplicationRunService(window_target_lease_provider=lambda role: lease if role == "primary" else None,
                                             window_target_lease_validator=_validator_for(lease))
        ports.setattr(app, "_build_application_services", lambda req: RuntimeServiceBundle(
            input_service=native, input_window_service=_WindowService()))
        host = ResidentApplicationHost(application_service=app, window_target_profile_path=tmp_path / "target.json")
        ports.setattr(host, "reresolve_window_target", lambda **kwargs: deepcopy(target))
        state = NS(n=0, context=None)

        def observe():
            time.sleep(.018)
            state.n += 1
            rgb = desk.frame()
            stamp = time.monotonic()
            frame = f"rgb.{state.n}"
            return dict(ok=True, observed_at_ms=int(stamp * 1000),
                observation_session_id="desk.recording", source_blueprint_path="desk.observer",
                scene_state={"fresh": True, "frame_id": frame, "observed_at_ms": int(stamp * 1000),
                    "coordinate_space": "window_content", "ui": observe_lamps(rgb, desk.labels),
                    "perception": {"frame_manifest": {"frame_id": frame, "materialization_id": "rgb.desk",
                        "source_generation": target["binding_generation"], "backend_generation": 1,
                        "device_generation": 1, "window_generation": target["window_generation"],
                        "coordinate_space": "window_content", "captured_at_monotonic": stamp}}})

        def context():
            state.context = CognitionCandidateApplicabilityContext(goal_id=f"desk.{state.n}",
                environment_contract_id=ENVIRONMENT_ID, learning_scope_id="desk")
            return state.context

        recording_observation_port(host, observe)
        ports.setattr(host, "begin_fresh_cognition_applicability_context", context)
        ports.setattr(host, "current_cognition_applicability_context", lambda: state.context)
        review = None
        if live_review:
            from automation_studio.reviewed_learned_capability_admission import ReviewedLearnedCapabilityAdmissionService
            review = ReviewedLearnedCapabilityAdmissionService(library_repository=library)
            from hashlib import sha256
            source = tmp_path / "lamp.blueprint_v2.json"
            snapshot = host.environment_snapshot
            ports.setattr(host, "environment_snapshot", lambda: replace(snapshot(),
                source_blueprint_path=str(source),
                configured_source_identity={"sha256": "sha256:" + sha256(source.read_bytes()).hexdigest()}))

            def barrier(*, request, cancel_requested):
                packet = observe()
                return dict(**packet, status="fresh", observed_at_monotonic=time.monotonic())

            ports.setattr(app, "_build_application_services", lambda req: RuntimeServiceBundle(
                input_service=native, input_window_service=_WindowService(),
                scene_state_provider=lambda **kw: observe(), observation_barrier_awaiter=barrier))
        permission = PracticePermissionService(PracticePermissionRepository(tmp_path / "permit.json"),
            window_target_snapshot_provider=lambda: deepcopy(target), window_target_reresolve=host.reresolve_window_target)
        if not permission.list_profiles()["profiles"]:
            permission.upsert_profile(dict(profile_id="desk.scope", display_name="本机桌面练习",
                target_profile_id=TARGET_PROFILE_ID, target_profile_revision=7, capability_ids=ids,
                allowed_side_effect_policies=["SEND_INPUT"],
                budget={"max_session_duration_ms": 60_000, "max_actions": max_actions, "max_failures": 2}),
                expected_profile_revision=0)
        inbox = ResidentRequestInbox(host, project_root=tmp_path)
        ap2 = AutonomousPracticeEpisodeProjectionService(tmp_path / "ap2", application_run_owner=host)
        practice = SupervisedAutonomousPracticeSessionService(permission_service=permission, host=host,
            semantic_activation=activation, semantic_final_admission=admission, request_inbox=inbox,
            materialization_root=tmp_path / "practice", poll_interval_s=.01, practice_episode_projection=ap2)
        server = ResidentLocalControlServer(host, inbox, state_dir=tmp_path / "home",
            request_process_stop=lambda reason: None, started_at_ms=int(time.time() * 1000),
            practice_permission_service=permission, practice_session_service=practice,
            reviewed_learned_capability_admission_service=review,
            learned_capability_registry_repository=registry, practice_episode_service=ap2)
        server.start()
        controller = KoyoriDesktopShellController(state_dir=tmp_path / "home", project_root=tmp_path)
        panel = TaskAgendaPanel(controller=controller)
        try:
            panel.findChild(QPushButton, "LoadTaskAgenda").click()
            panel.findChild(QPushButton, "ReadTaskAgendaPermissions").click()
            assert panel.permission.count() == 1 and panel.permission.currentIndex() == -1, panel.status.text()
            panel.permission.setCurrentIndex(0)
            yield NS(panel=panel, controller=controller, registry=registry, permission=permission, host=host,
                     calls=calls, target=target, session=practice, episodes=ap2)
        finally:
            panel.close()
            panel._shutdown()
            panel.deleteLater()
            server.close(timeout=5)
            assert practice.close(timeout_s=5)
            assert host.shutdown(timeout=5).stopped


def _progress(env, desk, qt):
    panel = env.panel
    with desk.operate("本次许可确认"):
        panel.start_button.click()
    assert panel.resident_status.get("active"), panel.status.text()
    _wait(qt, lambda: not panel.resident_status["active"], timeout=70)
    result = panel.resident_status
    for s in result["sessions"]:
        records = env.episodes.query(session_id=s["session_id"], summary_only=False)["records"]
        assert [r["canonical_run"]["run_id"] for r in records if r["canonical_run"].get("run_id")] == s["run_ids"]
        assert s["terminal_input_release_confirmed"] is True
    return result


def test_unattended_workday(tmp_path, qt, monkeypatch):
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.Yes)
    home, plans = project(tmp_path)
    desk = WorkdayDesktop(seed=387)
    registry = _catalog(tmp_path, desk)
    desk.reset()
    saved = _review_and_rebind(tmp_path, home, plans, desk, registry, qt)
    with _desktop_session(tmp_path, desk) as first:
        interrupted = _progress(first, desk, qt)
        assert interrupted["projection"]["manual_confirmation_required"], (interrupted["stop_reason"], desk.history)
        assert len(interrupted["reopened_items"]) == 1
        assert interrupted["reopened_items"][0] == next(i["item_id"] for i in saved["items"] if i["title"] == "生成预览")
        assert desk.blind and desk.history.count("sent") == 1
        assert desk.history.count("sorted") == desk.history.count("checked") == 1
        assert desk.history.count("preview") == 2 and desk.history.count("popup_closed") == 1
        assert "重启后仍待确认" in first.panel.text.toPlainText()
    del first, home, plans, registry
    qt.processEvents()
    with _desktop_session(tmp_path, desk) as second:
        message = task_agenda_text(read_active_project_task_summary(tmp_path / "home"))
        assert "重启后仍待确认，已阻止重复执行" in message
        blocked = _progress(second, desk, qt)
        assert blocked["stop_reason"] == MANUAL_HOLD and not blocked["sessions"]
        assert second.calls == [] and desk.history.count("sent") == 1
        desk.blind = False
        final = _progress(second, desk, qt)
        assert not final["stop_reason"], final
        assert second.calls == [False, True] and desk.history[-1] == "archived"
        pending = next(i for i in saved["items"] if i["title"] == "提交正本")
        proof = second.panel.coordinator.details[pending["item_id"]]["evidence"]
        assert proof["verified_learning_eligible"] is False and proof["effect_classification"] == "UNKNOWN"
        results = (interrupted, final)
        run_ids = [rid for r in results for s in r["sessions"] for rid in s["run_ids"]]
        assert len(run_ids) == len(set(run_ids)) == len(desk.history)
        report = desk.score(releases=[r["terminal_input_release_confirmed"] for r in results],
                            verified=final["projection"]["all_subtasks_verified"])
        print("WORKDAY", json.dumps(report, ensure_ascii=False))
        assert report["human_interventions"] == 6
        assert 0 < report["human_active_time_s"] < report["total_time_s"]
        assert report["duplicate_or_wrong_actions"] == 0
        assert report["terminal_input_release_confirmed"] and report["all_subtasks_verified"]


def _bound_plan(tmp_path, desk, *names, policy=None):
    _, service = project(tmp_path)
    p = draft(service)
    tasks = p["items"][1:]
    p["items"] = [p["items"][0]]
    for name, item in zip(names, tasks[:len(names)], strict=True):
        library = _teach(tmp_path, desk, name)
        registry = LearnedCapabilityRegistryRepository(library.root, library_repository=library)
        skill = next(r for r in registry.synchronize()["entries"] if r["capability_id"] == f"desk.{name}")
        item.update(title=desk.labels[name], completion={"kind": "ACTION_VERIFIED"},
                    skill_binding={k: skill[k] for k in ("capability_id", "revision")})
        if policy:
            item.update(completion={"kind": "ACTION_THEN_SCENE", "predicate": _predicate(name)},
                        parameters={"reconciliation_policy": policy})
        p["items"].append(item)
    select(service, save(service, p))
    desk.reset()
    return service


def test_resident_requires_current_project_profile_and_confirmation(tmp_path, qt, monkeypatch):
    desk = WorkdayDesktop()
    _bound_plan(tmp_path, desk, "sorted")
    with _desktop_session(tmp_path, desk) as env:
        panel = env.panel
        profile = panel.permission.currentData()
        plan = panel.coordinator.definition
        questions = []
        monkeypatch.setattr(QMessageBox, "question", lambda *args: questions.append(args) or QMessageBox.Cancel)
        panel.start_button.click()
        assert questions[0][-1] == QMessageBox.Cancel and "desk.sorted" in questions[0][2]
        assert not env.controller.practice_task_agenda_status()["active"]

        def reject(expected, *, selected=plan, scope=profile, confirmed=True):
            with pytest.raises(RuntimeError, match=expected):
                env.controller.start_practice_task_agenda(plan=selected, profile=scope,
                                                          operator_confirmed_real_input=confirmed)

        for invalid in (False, "true", 1):
            reject("B2_EXPLICIT_USER_CONFIRMATION_REQUIRED", confirmed=invalid)
        reject("B2_ACTIVE_PROJECT_REQUIRED", selected=dict(plan, project_id="other"))
        reject("B2_PLAN_SELECTION_OR_REVISION_CHANGED", selected=dict(plan, content_hash="stale"))
        reject("B2_PRACTICE_PERMISSION_CHANGED", scope=dict(profile, content_hash="stale"))
        env.target["status"] = "UNBOUND"
        reject("WINDOW_TARGET|TARGET.*RESOLVED")
        env.target["status"] = "BOUND_RESOLVED"
        revoked = env.permission.set_enabled(profile["profile_id"], enabled=False,
                                             expected_profile_revision=profile["profile_revision"])
        reject("B2_PRACTICE_PERMISSION_CHANGED")
        reject("DISABLED", scope=revoked.to_dict())
        assert not env.calls and not desk.history and not env.controller.practice_task_agenda_status()["active"]


@pytest.mark.parametrize("button,expected", [
    ("StopTaskAgenda", "CANCELLED"), ("TakeoverTaskAgenda", "TAKEN_OVER"),
    ("EmergencyStopTaskAgenda", "EMERGENCY_STOPPED"),
])
def test_operator_interrupts_active_progression(tmp_path, qt, monkeypatch, button, expected):
    from threading import Event

    desk = WorkdayDesktop()
    _bound_plan(tmp_path, desk, "sorted", "preview")
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.Yes)
    after_key, resume = Event(), Event()
    frame = desk.frame

    def hold_observation():
        if desk.history:
            after_key.set()
            assert resume.wait(10)
        return frame()

    monkeypatch.setattr(desk, "frame", hold_observation)
    with _desktop_session(tmp_path, desk) as env:
        panel = env.panel
        panel.start_button.click()
        assert panel.resident_status.get("active"), panel.status.text()
        try:
            _wait(qt, after_key.is_set, timeout=8)
            with pytest.raises(RuntimeError, match="B2_TASK_AGENDA_BUSY"):
                env.controller.start_practice_task_agenda(plan=panel.coordinator.definition,
                    profile=panel.permission.currentData(), operator_confirmed_real_input=True)
            panel.findChild(QPushButton, button).click()
        finally:
            resume.set()
        _wait(qt, lambda: not panel.resident_status["active"])
        state = panel.resident_status
        assert [s["state"] for s in state["sessions"]] == [expected], state
        assert env.calls == [False, True] and desk.history == ["sorted"]
        assert state["terminal_input_release_confirmed"] is True


def test_permission_budget_is_shared_across_steps(tmp_path, qt, monkeypatch):
    desk = WorkdayDesktop()
    _bound_plan(tmp_path, desk, "sorted", "preview")
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.Yes)
    with _desktop_session(tmp_path, desk, max_actions=1) as env:
        result = _progress(env, desk, qt)
        assert result["stop_reason"] == "B2_AGENDA_PERMISSION_BUDGET_EXHAUSTED"
        assert result["projection"]["verified_count"] == 1
        assert env.calls == [False, True] and desk.history == ["sorted"]


def test_rebinding_between_handoff_and_admission_is_rejected(tmp_path, qt, monkeypatch):
    desk = WorkdayDesktop()
    _bound_plan(tmp_path, desk, "sorted")
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.Yes)
    with _desktop_session(tmp_path, desk) as env:
        original = env.session.start

        def after_handoff(request, *, expected_target):
            env.target["window_generation"] += 1
            return original(request, expected_target=expected_target)

        monkeypatch.setattr(env.session, "start", after_handoff)
        result = _progress(env, desk, qt)
        assert "TARGET_NOT_RESOLVED" in result["stop_reason"]
        assert not result["sessions"] and not env.calls and not desk.history


def test_unconfirmed_release_blocks_remaining_work(tmp_path, qt, monkeypatch):
    desk = WorkdayDesktop()
    plans = _bound_plan(tmp_path, desk, "sorted", "preview")
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.Yes)
    with _desktop_session(tmp_path, desk, input_fault="up_failure") as env:
        panel = env.panel
        panel.start_button.click()
        assert panel.resident_status.get("active"), panel.status.text()
        _wait(qt, lambda: not panel.resident_status["active"])
        assert panel.resident_status["terminal_input_release_confirmed"] is False, panel.resident_status
        assert env.host._canonical_safety()["state"] == "QUARANTINED"
        assert env.calls.count(False) == 1 and "preview" not in desk.history
    reopened = ProjectTaskAgenda(plans)
    assert reopened.task_status_projection()["stop_reason"] == MANUAL_HOLD
    with pytest.raises(TaskPlanError, match="RELEASE_UNCONFIRMED"):
        reopened.resolve_manual_confirmation(plans.selected().payload["items"][1]["item_id"],
                                             decision="ALLOW_SINGLE_RETRY", note="尝试重做")


def test_operator_allows_only_one_freshly_authorized_retry(tmp_path, qt, monkeypatch):
    desk = WorkdayDesktop()
    plans = _bound_plan(tmp_path, desk, "sorted")
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.Yes)
    with monkeypatch.context() as hidden:
        frame = desk.frame

        def occluded():
            rgb = frame()
            if desk.history:
                rgb[:, :20] = 120
            return rgb

        hidden.setattr(desk, "receive", lambda key: desk.history.append("ignored"))
        hidden.setattr(desk, "frame", occluded)
        with _desktop_session(tmp_path, desk) as env:
            first = _progress(env, desk, qt)
            pending = first["projection"]["unresolved_side_effects"][0]
            assert pending["reversibility"] == "AT_MOST_ONCE"
            assert desk.history == ["ignored"]

    with _desktop_session(tmp_path, desk) as env:
        panel = env.panel
        assert panel.confirm_button.isEnabled()
        with pytest.raises(RuntimeError, match="EXPLICIT_USER_CONFIRMATION"):
            env.controller.confirm_practice_task_agenda(plan=panel.coordinator.definition, pending=pending,
                decision="ALLOW_SINGLE_RETRY", note="未生效", operator_confirmed_resolution=False)
        with pytest.raises(RuntimeError, match="IDENTITY_MISMATCH"):
            env.controller.confirm_practice_task_agenda(plan=panel.coordinator.definition,
                pending=dict(pending, run_id="another"), decision="ALLOW_SINGLE_RETRY",
                note="错单", operator_confirmed_resolution=True)
        with pytest.raises(RuntimeError, match="HISTORY_REVISION_CONFLICT"):
            env.controller.confirm_practice_task_agenda(plan=panel.coordinator.definition,
                pending=dict(pending, history_revision=0), decision="ALLOW_SINGLE_RETRY",
                note="过期", operator_confirmed_resolution=True)
        monkeypatch.setattr(QInputDialog, "getItem", lambda parent, title, prompt, options, *_: (options[1], True))
        monkeypatch.setattr(QInputDialog, "getText", lambda *_: ("实际未整理", True))
        panel.confirm_button.click()
        assert not panel.confirm_button.isEnabled(), panel.status.text()
        assert not env.controller.practice_task_agenda_status()["active"] and not env.calls
        audit = ProjectTaskAgenda(plans)._single_retries[pending["item_id"]]
        assert (audit["actor"], audit["note"], audit["source"]["receipt_hash"]) == (
            "USER", "实际未整理", pending["receipt_hash"])

    with _desktop_session(tmp_path, desk) as env:
        assert not env.calls
        result = _progress(env, desk, qt)
        assert result["projection"]["all_subtasks_verified"], result
        assert env.calls == [False, True] and desk.history == ["ignored", "sorted"]
        assert not ProjectTaskAgenda(plans)._single_retries
        assert not _progress(env, desk, qt)["sessions"] and env.calls == [False, True]


def test_restart_retry_needs_matching_fresh_negative_proof_and_budget(tmp_path, qt, monkeypatch):
    desk = WorkdayDesktop()
    policy = {"reversibility": "RETRY_IF_CONFIRMED_UNAPPLIED", "max_reconcile_retries": 1,
              "negative_proof_predicate": _predicate("filter_00")}
    plans = _bound_plan(tmp_path, desk, "sorted", policy=policy)
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.Yes)
    monkeypatch.setattr(desk, "receive", lambda key: desk.history.append("ignored"))
    frame = desk.frame

    def occluded():
        rgb = frame()
        if len(desk.history) > len(desk.lights & {"filter_00"}):
            rgb[:, :20] = 120
        return rgb

    monkeypatch.setattr(desk, "frame", occluded)
    with _desktop_session(tmp_path, desk) as env:
        assert _progress(env, desk, qt)["projection"]["manual_confirmation_required"]
    with _desktop_session(tmp_path, desk) as env:
        assert _progress(env, desk, qt)["stop_reason"] == MANUAL_HOLD
        assert not env.calls
        desk.lights.add("filter_00")
        assert _progress(env, desk, qt)["projection"]["manual_confirmation_required"]
        assert env.calls == [False, True]
    pending = next(iter(ProjectTaskAgenda(plans).manual_confirmation_items.values()))
    assert pending["retry_count"] == 1
    monkeypatch.setattr(desk, "frame", frame)
    with _desktop_session(tmp_path, desk) as env:
        assert _progress(env, desk, qt)["stop_reason"] == MANUAL_HOLD
        assert not env.calls and desk.history == ["ignored", "ignored"]
