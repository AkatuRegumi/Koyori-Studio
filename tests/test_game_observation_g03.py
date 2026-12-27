"""G03 product-chain proof; synthetic SDK/model/native I/O, no real game input."""
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
import time

import pytest

from test_game_observation_g02 import saved_recognition, _author, _runtime, _scene, _SequenceYOLO
from automation_studio.vision_model_deployment_admission_product import submit_vision_model_admissions
from automation_studio.verified_gameplay_skill_binding import VerifiedGameplaySkillBindingService
from automation_studio.target_bound_semantics import rebind_temporal_target, target_entity_matches


def test_real_temporal_projection_rebinds_new_frame_instance_without_weakening_exact_match(
        saved_recognition, tmp_path, monkeypatch):
    _, _, source, _ = saved_recognition
    derived = Path(_author(source)["blueprint_path"])
    submit_vision_model_admissions(derived, human_confirmed=True)
    runtime, coordinator, _, _ = _runtime(derived, tmp_path, monkeypatch, [[30, 150], [150, 33]])
    try:
        before = _scene(runtime)
        chosen = min(before["entities"], key=lambda e: e["position"]["x"])
        binding = VerifiedGameplaySkillBindingService._target_binding(before, chosen)
        after = _scene(runtime)
        current = next(e for e in after["entities"] if e["track_id"] == chosen["track_id"])
        assert current["entity_id"] != chosen["entity_id"]
        assert not target_entity_matches(binding, current)  # strict legacy guard remains intact
        resolved = rebind_temporal_target(after, binding)
        assert resolved["track_id"] == binding["track_id"]
        assert resolved["entity_id"] == current["entity_id"]
        assert resolved["position"] == current["position"]
        other = next(e for e in after["entities"] if e["track_id"] != chosen["track_id"])
        assert not target_entity_matches(resolved, other)
        for damage in ("evidence", "origin", "model", "source", "missing", "duplicate"):
            bad = deepcopy(after)
            if damage == "evidence": bad["perception"]["resolved_evidence"] = []
            elif damage == "origin":
                for rows in (bad["entities"], bad["temporal_scene"]["current_entities"]):
                    next(e for e in rows if e["track_id"] == chosen["track_id"])["first_seen_ms"] += 1
            elif damage == "model": bad["temporal_scene"]["source_identity"]["model_bindings"] = []
            elif damage == "source": bad["perception"]["frame_manifest"]["window_generation"] += 1
            elif damage == "missing": bad["entities"] = []
            else: bad["entities"].append(deepcopy(current))
            with pytest.raises(ValueError): rebind_temporal_target(bad, binding)
    finally:
        runtime.close()
        coordinator.data_plane.close()


@pytest.fixture
def target_product(saved_recognition, tmp_path, monkeypatch, request):
    """Actual Resident/Inbox/RunOwner/Compiler/Runner/Verifier + formal review.

    Only WGC SDK, YOLO worker and native input/OS facts are substituted. A native
    recording changes synthetic model pixels/outputs; it supplies no success or
    verification receipt. The ordinary Owner produces all receipts.
    """
    from test_product_window_target_binding_wb4 import _window, _MutableWindowService, _authority
    from automation_studio import approved_model_runtime_product as models
    from automation_studio.explicit_wgc_window_capture_product_v4244 import _FakeWindowsCaptureModule
    from automation_studio.resident_environment_context import ResidentEnvironmentContext
    from automation_studio.authoritative_visual_handoff import AuthoritativeVisualHandoffCoordinator
    from automation_studio.resident_application_host import ResidentApplicationHost
    from automation_studio.resident_request_inbox import ResidentRequestInbox
    from automation_studio.canonical_application_run_service import CanonicalApplicationRunService
    from automation_studio.blueprint_runtime_product import RuntimeServiceBundle
    from automation_studio.services.input_service import InputService, InputBackend, InputResult
    from automation_studio import services
    import automation_studio.services.input_service as inputs
    from automation_studio.output_dispatch_lifecycle import transition_output_dispatch_lifecycle, DISPATCH_PHASE_ISSUED
    from automation_studio.koyori_project_asset_adoption import adopt_observation_blueprint, adopt_window_target_profile
    from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
    from automation_studio.body_vocabulary import BodyVocabularyService
    from automation_studio.deterministic_body_action_authoring import DeterministicBodyActionAuthoringService
    from automation_studio.gameplay_io_profiles import GameplayIOProfileService
    from automation_studio.learned_behavior_library import LearnedBehaviorLibraryRepository
    from automation_studio.learned_capability_registry import LearnedCapabilityRegistryRepository
    from automation_studio.learned_capability_semantic_index import LearnedCapabilitySemanticIndexRepository
    from automation_studio.reviewed_learned_capability_admission import ReviewedLearnedCapabilityAdmissionService
    from automation_studio.guided_teaching_product_postcondition_verification import GuidedTeachingProductPostconditionVerifier
    from automation_studio.resident_local_control import ResidentLocalControlServer
    from automation_studio.nodes.builtin import default_registry
    node_registry = default_registry()

    manifest, model, source, scenario = saved_recognition
    derived = Path(_author(source)["blueprint_path"])
    submit_vision_model_admissions(derived, human_confirmed=True)
    adopt_observation_blueprint(manifest, derived, replace_selection=True)
    monkeypatch.setattr(models, "PersistentUltralyticsYOLOSession", _SequenceYOLO)
    _SequenceYOLO.frames, _SequenceYOLO.cursor, _SequenceYOLO.on_detect = [[30]], 0, None
    _SequenceYOLO.instances.clear()
    target = _window(1411 if scenario == "marker" else 1512, title=scenario,
        class_name="Editor" if scenario == "marker" else "Drawing", executable=r"C:\Synthetic\G03.exe")
    windows = _MutableWindowService([target])
    authority = _authority(tmp_path, windows, target)
    profile = authority.snapshot().to_dict()["active_profile"]
    adopt_window_target_profile(manifest, profile, repository_path=tmp_path / "profiles.json", replace_selection=True)
    coordinator = AuthoritativeVisualHandoffCoordinator()
    coordinator.subscribe_frame_data_plane("g03-isolated")
    env = ResidentEnvironmentContext(capture_window_service=windows,
        windows_capture_module=_FakeWindowsCaptureModule(bytes((21, 37, 53)) * 320 * 180, 320, 180),
        window_target_lease_provider=authority.resolve_role_lease,
        window_target_lease_validator=authority.validate_runtime_lease,
        window_target_snapshot_provider=authority.snapshot,
        minimum_low_frequency_interval_ms=50)
    calls = []
    behavior = {"effect": True, "before_issue": None, "after_issue": None, "release_confirmed": True}

    class NativeRecorder(InputBackend):
        name = "bound_foreground_sendinput_scancode_pyautogui"
        def execute(self, request):
            behavior["request"] = request
            if behavior["before_issue"]: behavior["before_issue"]()
            rejection = inputs._run_dispatch_final_admission(request, request.metadata)
            if rejection:
                return InputResult(ok=False, action=request.action, backend=self.name,
                    error=rejection["reason"], metadata=dict(request.metadata))
            transition_output_dispatch_lifecycle(request.metadata, DISPATCH_PHASE_ISSUED)
            calls.append(request.action)
            if behavior["effect"]: _SequenceYOLO.frames = [[46]]
            if behavior["after_issue"]: behavior["after_issue"]()
            metadata = dict(request.metadata)
            metadata["sendinput_scancode"] = {"all_events_accepted": True,
                "events": [{"sent_count": 1, "last_error": 0, "key_up": False}]}
            metadata["key_press_release"] = {"down_accepted": True, "up_confirmed": behavior["release_confirmed"]}
            return InputResult(ok=True, action=request.action, backend=self.name, dry_run=False,
                real_input_enabled=True, hwnd=request.hwnd, foreground_activated=True,
                safety_confirmed=True, metadata=metadata)

    input_service = InputService()
    input_service.register_backend(NativeRecorder())
    monkeypatch.setattr(inputs, "_validated_target_process_id_for_integrity_check",
        lambda request: (1, {"validated": True, "status": "VALIDATED"}))
    monkeypatch.setattr(inputs, "project_process_integrity_parity", lambda pid: {"status": "COMPATIBLE"})

    class RecordingApplication(CanonicalApplicationRunService):
        @staticmethod
        def _build_application_services(request):
            return replace(CanonicalApplicationRunService._build_application_services(request),
                input_service=input_service, input_window_service=windows, capture_window_service=windows)

    app = RecordingApplication(window_target_lease_provider=authority.resolve_role_lease,
        window_target_lease_validator=authority.validate_runtime_lease)
    host = ResidentApplicationHost(application_service=app, environment_context=env,
        window_target_authority=authority, authoritative_visual_handoff=coordinator)
    request.addfinalizer(env.close)
    request.addfinalizer(coordinator.data_plane.close)
    inbox = ResidentRequestInbox(host, project_root=tmp_path)
    env.configure(mode="LOW_FREQUENCY", source_blueprint_path=derived, low_frequency_interval_ms=1000)
    deadline = time.monotonic() + 5
    while not host.current_committed_scene_state().get("scene_state") and time.monotonic() < deadline:
        time.sleep(.01)
    scene = host.current_committed_scene_state()["scene_state"]
    role = scene["entities"][0]["role"]
    body = BodyVocabularyService(project_root=tmp_path, state_root=tmp_path / "body", node_registry=node_registry)
    authored = DeterministicBodyActionAuthoringService(project_root=tmp_path, node_registry=node_registry).author_key_press(
        display_name=scenario, key="a" if scenario == "marker" else "b", duration_s=.03)
    body_ref = body.import_blueprint(blueprint_path=authored["blueprint_path"],
        target_profile_id=profile["profile_id"])["entry"]["body_action_ref"]
    library = LearnedBehaviorLibraryRepository(tmp_path / "library")
    registry = LearnedCapabilityRegistryRepository(tmp_path / "library", library_repository=library)
    semantic = LearnedCapabilitySemanticIndexRepository(tmp_path / "library", registry_repository=registry)
    admission = ReviewedLearnedCapabilityAdmissionService(library_repository=library)
    activity = SimpleNamespace(active=False)
    activity.snapshot = lambda: SimpleNamespace(fail_closed=activity.active)
    verifier = GuidedTeachingProductPostconditionVerifier(host)
    service = VerifiedGameplaySkillBindingService(project_root=tmp_path, repository_root=tmp_path / "skills",
        node_registry=node_registry,
        body_vocabulary_service=body, gameplay_io_profile_service=GameplayIOProfileService(project_root=tmp_path, node_registry=node_registry),
        request_inbox=inbox, resident_host=host, postcondition_verifier=verifier.verify,
        admission_service=admission, capability_registry=registry, player1_activity=activity,
        health_admission=lambda **kw: {"admitted": True})
    server = ResidentLocalControlServer(host, inbox, state_dir=tmp_path / "control",
        request_process_stop=lambda reason: None, started_at_ms=1,
        verified_gameplay_skill_binding_service=service,
        learned_capability_registry_repository=registry, learned_capability_semantic_index_repository=semantic)
    try:
        yield SimpleNamespace(service=service, host=host, app=app, env=env, server=server,
            manifest=manifest, body_ref=body_ref, role=role, calls=calls, behavior=behavior,
            source=derived, model=model, authority=authority, windows=windows, activity=activity,
            registry=registry, coordinator=coordinator, scenario=scenario)
    finally:
        host.shutdown()
        env.close()
        coordinator.data_plane.close()


def _admit(product):
    product.behavior["effect"] = True
    _SequenceYOLO.frames = [[30]]
    created = product.service.verify(body_action_ref=product.body_ref,
        backend_id="bound_foreground_sendinput_scancode_pyautogui",
        capability_id="capability.test." + product.scenario, display_name=product.scenario,
        goal_intent="move_marker", target_role=product.role,
        expected_postcondition={"scene_path": "navigation.target_position.x", "operator": "delta_gt",
            "expected": 5, "require_fresh": True, "settle_seconds": 0},
        operator_confirmed_real_input=True, operator_confirmed_target_preparation=True)
    assert created.get("ok"), (created.get("stage"), created.get("reason"),
        created.get("run", {}).get("actuation", {}).get("last_input_result", {}).get("error"),
        created.get("run", {}).get("actuation", {}).get("last_receipt", {}).get("reason"),
        created.get("postcondition_verification", {}).get("reason"))
    candidate = created["candidate"]
    admitted = product.service.approve_and_admit(candidate_id=candidate["candidate_id"],
        expected_candidate_hash=candidate["candidate_hash"])
    assert admitted.get("ok"), admitted
    _SequenceYOLO.frames = [[30]]
    assert product.host.observe_environment_fresh_once().ok
    product.calls.clear()


def _preview(product):
    from automation_studio.resident_local_control import CONTROL_GAMEPLAY_TARGET_SKILL_PREVIEW as OP
    request = {"project_manifest_path": str(product.manifest)}
    first = product.server._dispatch(OP, request)
    assert first["targets"] and not first["ready"] and not first["skills"]
    return product.server._dispatch(OP, {**request, "target_ref": first["targets"][0]["target_ref"]})


def _invoke(product, preview):
    from automation_studio.resident_local_control import CONTROL_GAMEPLAY_TARGET_SKILL_INVOKE as OP
    return product.server._dispatch(OP, {"project_manifest_path": str(product.manifest),
        "preview_ref": preview["preview_ref"], "skill_ref": preview["skills"][0]["skill_ref"],
        "operator_confirmed_real_input": True})


def test_target_preview_cannot_promote_body_binding_to_skill(target_product):
    p = target_product
    before = len(p.calls)
    preview = _preview(p)
    assert preview["reason"] == "NO_ADMITTED_SKILL"
    assert preview["read_only"] and not preview["input_authority"]
    assert len(p.calls) == before
    assert not p.host.health().active_run_id


def test_target_skill_one_canonical_run_new_observer_effect_and_replay_rejection(target_product):
    p = target_product
    _admit(p)
    preview = _preview(p)
    assert preview["ready"], preview
    _SequenceYOLO.frames = [[33]]
    result = _invoke(p, preview)
    assert result["status"] == "EXECUTED_EFFECT_VERIFIED", (result["status"], result.get("reason"),
        result.get("run", {}).get("receipt", {}).get("error"), result.get("run", {}).get("terminal_reason"))
    assert result["input_cleanup"]["body_clean"]
    assert result["verification"]["fresh_observation"]
    assert result["pre_frame_id"]
    assert result["target"]["entity_id"] != preview["selected_target"]["entity_id"]
    assert result["target"]["track_id"] == preview["selected_target"]["track_id"]
    assert result["verification"]["causal_verification"]["outcome"] == "CONFIRMED"
    assert p.calls == ["key_press"]
    repeated = _invoke(p, preview)
    assert repeated["status"] == "NOT_EXECUTED"
    assert p.calls == ["key_press"]


@pytest.mark.parametrize("damage", ["missing", "replacement", "source", "source_revision", "model", "window", "capture", "skill_revoke", "player1", "expired"])
def test_target_preview_drift_rejects_before_any_native_input(target_product, damage):
    p = target_product
    _admit(p)
    preview = _preview(p)
    assert preview["ready"], preview
    if damage == "missing": _SequenceYOLO.frames = [[]]
    elif damage == "replacement": _SequenceYOLO.frames = [[280]]
    elif damage == "source": p.source.write_bytes(p.source.read_bytes() + b"\n")
    elif damage == "source_revision": p.env.configure(mode="LOW_FREQUENCY", source_blueprint_path=p.source, low_frequency_interval_ms=1000)
    elif damage == "model":
        artifact = p.env._session.model_runtime.model.artifact_path
        artifact.write_bytes(artifact.read_bytes() + b"changed")
    elif damage == "window": p.windows.windows.clear()
    elif damage == "capture":
        reset = p.env._session.scene_source.capture_session.reset_device_generation("isolated active capture reset")
        assert reset.ok
    elif damage == "skill_revoke":
        entry = next(iter(p.service._target_previews[preview["preview_ref"]]["candidates"].values()))["entry"]
        library = p.registry.library_repository
        state = library.load().state
        library.revoke_membership(capability_id=entry.capability_id, learned_capability_revision=entry.revision,
            expected_content_hash=entry.content_hash, expected_library_revision=state["revision"], human_confirmed=True)
    elif damage == "player1":
        p.activity.active = True
        p.service._target_previews[preview["preview_ref"]]["expires"] = time.monotonic() + .01
    else: p.service._target_previews[preview["preview_ref"]]["expires"] = time.monotonic() - 1
    result = _invoke(p, preview)
    assert result["status"] in {"ADMISSION_REJECTED", "NOT_EXECUTED"}, result
    assert not p.calls and not result.get("executed")


@pytest.mark.parametrize("damage", ["model", "source", "window", "player1", "cancel", "request_id"])
def test_final_native_boundary_rechecks_after_compilation_and_handoff(target_product, damage):
    p = target_product
    _admit(p)
    preview = _preview(p)
    artifact = p.env._session.model_runtime.model.artifact_path
    def drift():
        if damage == "model": artifact.write_bytes(artifact.read_bytes() + b"drift")
        elif damage == "source": p.source.write_bytes(p.source.read_bytes() + b"\n")
        elif damage == "window": p.windows.windows.clear()
        elif damage == "player1": p.activity.active = True
        elif damage == "request_id": p.behavior["request"].metadata["atomic_input_run_id"] = "foreign-run"
        else: p.service.cancel_target_skill_invocation(preview_ref=preview["preview_ref"])
    p.behavior["before_issue"] = drift
    result = _invoke(p, preview)
    assert result["status"] == "ADMISSION_REJECTED", result
    assert not result["executed"] and not p.calls
    assert result["run"]["receipt"]["runner_started"]
    assert result["input_cleanup"]["body_clean"]


def test_no_effect_stays_rejected_and_no_automatic_retry(target_product):
    p = target_product
    _admit(p)
    p.behavior["effect"] = False
    result = _invoke(p, _preview(p))
    assert result["executed"] and result["status"] == "EXECUTED_EFFECT_NOT_VERIFIED", result
    assert result["input_cleanup"]["body_clean"] and len(p.calls) == 1
    assert not result["learned_capability_mutated"] and not result["automatic_retry"]


@pytest.mark.parametrize("phase", ["preview", "exact_issue"])
def test_health_owner_rejection_never_upgrades_to_input_permission(target_product, phase):
    p = target_product
    _admit(p)
    reject = lambda **kw: {"admitted": False, "allowed": True, "reason": "HEALTH_STATE_UNKNOWN"}
    if phase == "preview":
        p.service._health_admission = reject
        preview = _preview(p)
        assert not preview["ready"] and preview["reason"] == "TARGET_SKILL_DEVICE_HEALTH_REJECTED"
    else:
        preview = _preview(p)
        p.behavior["before_issue"] = lambda: setattr(p.service, "_health_admission", reject)
        result = _invoke(p, preview)
        assert result["status"] == "ADMISSION_REJECTED" and not result["executed"]
    assert not p.calls


@pytest.mark.parametrize("interrupt", ["stop", "cancel", "timeout", "post_unavailable", "release_failure"])
def test_issued_action_interrupt_and_post_unknown_keep_terminal_truth(target_product, interrupt):
    p = target_product
    _admit(p)
    preview = _preview(p)
    if interrupt in {"stop", "cancel"}:
        p.behavior["after_issue"] = lambda: p.host.command(p.host.health().active_run_id,
            interrupt, reason="isolated explicit operator command")
    elif interrupt == "timeout":
        # Trigger the real run's existing deadline signal, not a fake terminal.
        p.behavior["after_issue"] = lambda: p.app._active[p.host.health().active_run_id].control.request_timeout("isolated deadline")
    elif interrupt == "post_unavailable": p.behavior["after_issue"] = lambda: p.windows.windows.clear()
    else: p.behavior["release_confirmed"] = False
    result = _invoke(p, preview)
    assert result["executed"] and len(p.calls) == 1, result
    if interrupt == "release_failure":
        assert result["status"] == "INPUT_CLEANUP_FAILED"
        assert not result["input_cleanup"]["body_clean"]
    else:
        assert result["status"] == "EFFECT_UNKNOWN", result
        assert result["input_cleanup"]["body_clean"]
        if interrupt in {"stop", "cancel", "timeout"}: assert result["input_cleanup"]["interrupted"]
    assert not result["automatic_retry"] and not result["learned_capability_mutated"]


def test_preview_multiple_targets_requires_choice_and_cancellation_consumes_ticket(target_product):
    p = target_product
    _admit(p)
    _SequenceYOLO.frames = [[30, 140]]
    assert p.host.observe_environment_fresh_once().ok
    from automation_studio.resident_local_control import CONTROL_GAMEPLAY_TARGET_SKILL_PREVIEW as OP
    initial = p.server._dispatch(OP, {"project_manifest_path": str(p.manifest)})
    assert len(initial["targets"]) == 2 and initial["reason"] == "SELECT_TARGET"
    assert not initial["preview_ref"] and not initial["skills"]
    preview = _preview(p)
    p.service.cancel_target_skill_invocation(preview_ref=preview["preview_ref"])
    result = _invoke(p, preview)
    assert result["status"] == "NOT_EXECUTED" and not p.calls


def test_qt_real_target_choice_confirmation_single_use_and_formal_http(target_product, monkeypatch):
    from PySide6.QtWidgets import QApplication, QMessageBox
    from PySide6.QtTest import QTest
    from PySide6.QtCore import Qt
    from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
    from automation_studio.ui_qt.gameplay_target_skill import GameplayTargetSkillDialog
    p = target_product
    _admit(p)
    app = QApplication.instance() or QApplication([])
    p.server.start()
    controller = KoyoriDesktopShellController(project_root=p.manifest.parent,
        state_dir=p.server._state_dir, koyori_project_manifest_path=p.manifest)
    assert p.host.observe_environment_fresh_once().ok
    dialog = GameplayTargetSkillDialog(controller)
    def wait(predicate):
        until = time.monotonic() + 12
        while not predicate() and time.monotonic() < until:
            app.processEvents()
            time.sleep(.01)
        assert predicate(), dialog.status.text()
    try:
        dialog.show()
        wait(lambda: dialog.targets.topLevelItemCount() > 0)
        assert dialog.targets.currentItem() is None and not dialog.execute_button.isEnabled()
        item = dialog.targets.topLevelItem(0)
        QTest.mouseClick(dialog.targets.viewport(), Qt.MouseButton.LeftButton,
            pos=dialog.targets.visualItemRect(item).center())
        wait(lambda: dialog.skills.topLevelItemCount() == 1)
        assert dialog.skills.currentItem() is None
        skill = dialog.skills.topLevelItem(0)
        QTest.mouseClick(dialog.skills.viewport(), Qt.MouseButton.LeftButton,
            pos=dialog.skills.visualItemRect(skill).center())
        assert dialog.execute_button.isEnabled()
        monkeypatch.setattr(QMessageBox, "question", lambda *a, **kw: QMessageBox.StandardButton.No)
        QTest.mouseClick(dialog.execute_button, Qt.MouseButton.LeftButton)
        assert not dialog.busy and not p.calls
        monkeypatch.setattr(QMessageBox, "question", lambda *a, **kw: QMessageBox.StandardButton.Yes)
        QTest.mouseClick(dialog.execute_button, Qt.MouseButton.LeftButton)
        assert dialog.busy and not dialog.execute_button.isEnabled()
        QTest.mouseClick(dialog.execute_button, Qt.MouseButton.LeftButton)
        wait(lambda: not dialog.busy)
        assert "EXECUTED_EFFECT_VERIFIED" in dialog.status.text(), dialog.evidence.toPlainText()
        assert len(p.calls) == 1
        # A late old invocation response cannot overwrite a newly refreshed preview.
        dialog.refresh()
        dialog._completed({"status": "wrong-old-result"}, "foreign-request")
        assert "wrong-old-result" not in dialog.status.text()
    finally:
        dialog.close()
        QTest.qWait(100)
        p.server.close()


def test_run_scoped_input_guards_do_not_mutate_shared_service_and_allow_release():
    from automation_studio.services.input_service import InputService, InputRequest
    base = InputService()
    denied = base.with_dispatch_validator(lambda request, moment: {"ok": False, "reason": "isolated_target_lost"})
    allowed = base.with_dispatch_validator(lambda request, moment: {"ok": True, "admitted": True, "reason": "isolated_current"})
    def request(action="key_press"): return InputRequest(action=action, backend="dry_run", key="q")
    assert base.execute(request()).ok
    result = denied.execute(request())
    assert not result.ok and result.error == "isolated_target_lost"
    assert result.metadata["output_dispatch_lifecycle"]["phase"] == "CANCELLED_BEFORE_ISSUE"
    assert allowed.execute(request()).ok and base.execute(request()).ok
    assert denied.execute(request("key_up")).ok


@pytest.mark.parametrize("guard", ["request", "stacked", "current"])
@pytest.mark.parametrize("verdict", [
    {"ok": True, "admitted": False}, {"ok": True},
    {"ok": False, "admitted": True}, {"admitted": True},
])
def test_composed_input_guard_never_upgrades_incomplete_or_rejected_permission(guard, verdict):
    from automation_studio.services.input_service import InputService, InputRequest
    allow = lambda *args: {"ok": True, "admitted": True}
    deny = lambda *args: {**verdict, "reason": "prior_permission_not_granted"}
    base = InputService()
    request = InputRequest(action="key_press", backend="dry_run", key="q")
    if guard == "request":
        request.dispatch_final_admission = deny
        scoped = base.with_dispatch_validator(allow)
    elif guard == "stacked":
        scoped = base.with_dispatch_validator(deny).with_dispatch_validator(allow)
    else:
        scoped = base.with_dispatch_validator(deny)
    result = scoped.execute(request)
    assert not result.ok and result.error == "prior_permission_not_granted"
    assert result.metadata["output_dispatch_final_admission"]["admitted"] is False
    assert result.metadata["output_dispatch_lifecycle"]["phase"] == "CANCELLED_BEFORE_ISSUE"
    assert scoped.execute(InputRequest(action="key_up", backend="dry_run", key="q")).ok
    assert base.execute(InputRequest(action="key_press", backend="dry_run", key="q")).ok


def test_gameplay_entry_opens_actual_target_dialog_and_replay_disables_entry(saved_recognition, monkeypatch):
    from PySide6.QtCore import QTimer, Qt
    from PySide6.QtWidgets import QApplication, QPushButton, QComboBox
    from PySide6.QtTest import QTest
    from test_game_observation_g01 import _UiController
    from automation_studio import gameplay_trial_workbench as ui
    from automation_studio.ui_qt.gameplay_target_skill import GameplayTargetSkillDialog
    manifest, _, source, _ = saved_recognition
    app = QApplication.instance() or QApplication([])
    controller = _UiController(manifest, source)
    defaults = ui.project_gameplay_workbench_defaults(manifest)
    defaults.update(window_target_status="RESOLVED", window_target_profile_id="project-target", window_target_configured=True)
    monkeypatch.setattr(ui, "project_gameplay_workbench_defaults", lambda p: defaults)
    monkeypatch.setattr(QTimer, "singleShot", lambda *a: None)
    workbench = ui.open_gameplay_trial_workbench(None, controller)
    try:
        for timer in workbench.findChildren(QTimer): timer.stop()
        button = workbench.findChild(QPushButton, "gameplayTargetSkill")
        assert button and button.isEnabled()
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        app.processEvents()
        child = workbench.findChild(GameplayTargetSkillDialog)
        assert child and child.isVisible()
        child.close()
        selector = next(combo for combo in workbench.findChildren(QComboBox) if combo.findData("REPLAY") >= 0)
        selector.setCurrentIndex(selector.findData("REPLAY"))
        app.processEvents()
        assert not button.isEnabled()
    finally:
        workbench.close()
        app.processEvents()
