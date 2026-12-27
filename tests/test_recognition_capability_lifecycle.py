"""Exercise the recognizer, effect verifier, review owner and exact installed reuse."""
from hashlib import sha256
import json
from pathlib import Path
import shutil
import sys
from time import monotonic
from types import SimpleNamespace

import numpy as np
from PIL import Image
import pytest
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog, QInputDialog, QToolButton

from automation_studio.blueprint_live_patch import preview_blueprint_patch
from automation_studio.blueprint_v2 import (
    BlueprintV2Edge, BlueprintV2Node, BlueprintV2Project, BlueprintV2Resource, BlueprintV2SubBlueprintRef,
    load_blueprint_v2, save_blueprint_v2,
)
from automation_studio.external_computer_use_grant import create_external_computer_use_grant, save_external_computer_use_grant
from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
from automation_studio.learned_behavior_library import LEARNED_BEHAVIOR_LIBRARY_ROOT_ENV, LearnedBehaviorLibraryRepository
from automation_studio.learned_capability_dependency_closure import (
    LearnedCapabilityDependencyClosureError, build_learned_capability_dependency_closure,
    materialize_dependency_closure, read_materialized_template_pngs, verify_materialized_dependency_closure,
)
from automation_studio.learned_capability_registry import LearnedCapabilityRegistryRepository
from automation_studio.resident_local_control import ResidentLocalControlServer
from automation_studio.reviewed_learned_capability_admission import ReviewedLearnedCapabilityAdmissionService
from automation_studio.ui_qt.dialogs.home_capability_library_dialog import HomeCapabilityLibraryDialog
from automation_studio.ui_qt.dialogs.home_run_history_dialog import HomeRunHistoryDialog
from automation_studio.ui_qt.widgets.authored_skill_review_panel import AuthoredSkillReviewPanel
from automation_studio.runtime_plan.ocr_runtime import OCRBackendResult
from dev_harness.recorded_desktop import CrossAppDesktop
from tests.test_b2_computer_use_workbench_ui import provider
from tests.test_b3_computer_use_closure import make_loop
from tests.test_blueprint_debug_navigation import app
from tests.test_external_computer_use_mcp import _make_gateway


def test_template_dependency_moves_with_nested_blueprint_and_checks_exact_bytes(tmp_path):
    source = tmp_path / "source"
    child = source / "module" / "child.blueprint_v2.json"
    root = source / "main.blueprint_v2.json"
    image = source / "buttons" / "button.png"
    image.parent.mkdir(parents=True)
    Image.new("RGB", (5, 5), "blue").save(image)
    project = BlueprintV2Project(name="nested", entry_node="", nodes=[
        BlueprintV2Node("button", "resource.template_image", params={"path": "../buttons/button.png"}),
    ])
    save_blueprint_v2(project, child)
    save_blueprint_v2(BlueprintV2Project(name="root", entry_node="", subblueprints=[
        BlueprintV2SubBlueprintRef("child", "module/child.blueprint_v2.json"),
    ], resources=[
        BlueprintV2Resource("button", "template_image", value={"path": "buttons/button.png"}),
    ]), root)
    closure = build_learned_capability_dependency_closure(root)
    rows = {row["kind"]: row for row in closure["dependencies"]}
    assert rows["template_image"]["relative_locator"] == "buttons/button.png"
    assert rows["template_image"]["sha256"] == "sha256:" + sha256(image.read_bytes()).hexdigest()
    assert rows["subblueprint_document"]["relative_locator"] == "module/child.blueprint_v2.json"
    bundle = tmp_path / "bundle"
    materialize_dependency_closure(root, bundle / root.name, closure)
    shutil.copyfile(root, bundle / root.name)
    moved = bundle.rename(tmp_path / "moved")
    assert verify_materialized_dependency_closure(moved / root.name, closure)["ok"]
    assert (moved / root.name).read_bytes() == root.read_bytes()

    copied = moved / "buttons" / "button.png"
    copied.write_bytes(b"tampered")
    with pytest.raises(LearnedCapabilityDependencyClosureError, match="MATERIALIZED_FILE_HASH_MISMATCH"):
        verify_materialized_dependency_closure(moved / root.name, closure)
    copied.unlink()
    with pytest.raises(LearnedCapabilityDependencyClosureError, match="MATERIALIZED_FILE_MISSING"):
        verify_materialized_dependency_closure(moved / root.name, closure)
    escaped = {"dependencies": [dict(rows["template_image"], relative_locator="../source/buttons/button.png")]}
    with pytest.raises(LearnedCapabilityDependencyClosureError, match="DESTINATION_ESCAPES_BUNDLE"):
        list(read_materialized_template_pngs(moved / root.name, escaped))
    project.nodes[0].params["path"] = "../../outside.png"
    save_blueprint_v2(project, child)
    with pytest.raises(LearnedCapabilityDependencyClosureError, match="TEMPLATE_ESCAPES_ROOT"):
        build_learned_capability_dependency_closure(root)
    project.nodes[0].params["path"] = str(image)
    save_blueprint_v2(project, child)
    with pytest.raises(LearnedCapabilityDependencyClosureError, match="TEMPLATE_LOCATOR_INVALID"):
        build_learned_capability_dependency_closure(root)
    project.nodes[0].params["path"] = "missing.png"
    save_blueprint_v2(project, child)
    with pytest.raises(LearnedCapabilityDependencyClosureError, match="TEMPLATE_MISSING"):
        build_learned_capability_dependency_closure(root)


@pytest.mark.parametrize("kind", ["template_present", "template_absent", "ocr_text"])
def test_exported_effect_produces_causal_review_and_replays_without_provider(tmp_path, monkeypatch, app, kind):
    desktop = CrossAppDesktop(monkeypatch)
    desktop.foreground = 101
    changed = False
    reveal_button_at = 0.0
    region = {"x": 26, "y": 14, "width": 11, "height": 12}
    roi = np.s_[14:26, 26:37]
    click_patch = np.random.default_rng(11).integers(0, 256, (49, 49, 4), dtype=np.uint8)
    indicator = click_patch[:12, :11].copy()
    original_grab, original_down, original_ocr = desktop.grab, desktop.mouse_down, desktop.recognize

    def draw(monitor):
        frame = original_grab(monitor)
        canvas = np.frombuffer(frame.bgra, dtype=np.uint8).reshape(frame.height, frame.width, 4).copy()
        x = 221 - monitor["left"]
        if monotonic() >= reveal_button_at:
            canvas[91:140, x:x + 49] = click_patch
        if changed != (kind == "template_absent"):
            canvas[roi] = indicator
        frame.bgra = canvas.tobytes()
        return frame

    def react(button, **kwargs):
        nonlocal changed
        original_down(button, **kwargs)
        changed = True

    def recognize(frame, request):
        if request.node_id != "replay_effect":
            return original_ocr(frame, request)
        assert (frame.width, frame.height) == (region["width"], region["height"])
        return OCRBackendResult(ok=True, text="Ready" if changed else "Waiting", confidence=1.0, backend_id="rapidocr")

    monkeypatch.setattr(desktop, "grab", draw)
    monkeypatch.setattr(desktop, "mouse_down", react)
    monkeypatch.setattr(desktop, "recognize", recognize)
    gateway, state_dir = _make_gateway(tmp_path, desktop)
    library = LearnedBehaviorLibraryRepository(tmp_path / "library")
    review = ReviewedLearnedCapabilityAdmissionService(library_repository=library)
    registry = LearnedCapabilityRegistryRepository(library.root, library_repository=library)
    goal = "Verify the indicator"
    try:
        save_external_computer_use_grant(state_dir, create_external_computer_use_grant(
            window_rules=[{"process": "ApplicationFrameHost.exe"}], confirmed_real_input=True,
            pointer_mode=("win32_sendinput_relative" if kind == "template_absent" and sys.platform == "win32"
                          else "win32_sendinput" if sys.platform == "win32" else "set_cursor_pos"),
        ))
        sid = gateway.koyori_computer_use_start(goal)["session_id"]
        before = gateway.koyori_computer_use_observe(sid, include_image=False)
        action = gateway.koyori_computer_use_act(
            sid, before["frame_id"], "click", point={"space": "screen", "x": 245, "y": 115},
        )
        assert action["ok"], action
        owner = gateway._cu_loop.application
        effect = {"kind": kind, "region": region, "timeout_ms": 800}
        if kind == "template_present":
            after = gateway.koyori_computer_use_observe(sid, include_image=False)
            effect.update(frame_id=after["frame_id"], crop_rect=dict(region, x=after["capture_region"][0] + region["x"]))
        elif kind == "template_absent":
            path = gateway.examples_root / "indicator.png"
            Image.fromarray(indicator[:, :, [2, 1, 0]]).save(path)
            effect["template_path"] = path.relative_to(gateway.project_root).as_posix()
        else:
            effect["expected_text"] = "Ready"
        source = gateway.examples_root / "verified_effect.blueprint_v2.json"
        proposed = gateway.koyori_export_computer_use_blueprint(
            sid, str(source), effect_verification=effect, template_threshold=.87, step_settle_ms=100,
        )
        assert proposed["ok"], proposed
        assert not source.exists() and not (source.parent / "replay_templates").exists()
        gateway.patch_store.mark_status(proposed["proposal_id"], "applied")
        current_mode = gateway.koyori_computer_use_status()["pointer_mode"]
        project = load_blueprint_v2(source)
        output, = [row for row in project.resources if row.resource_type == "output_transport"]
        assert output.value["settings"]["pointer_mode"] == current_mode
        assert gateway.koyori_computer_use_stop(sid)["ok"]
        capability_id = project.project_capability_exports[0].capability_id
        changed = False
        if kind == "template_present":
            reveal_button_at = monotonic() + 1.3
        outcome = desktop.run(owner, source)
        assert outcome.receipt.ok, json.dumps({
            "failure": outcome.receipt.failure_provenance,
            "verification": outcome.result.data_outputs.get("step_001_verify_effect", {}).get("verification_result"),
            "trace": outcome.result.trace[-3:],
        }, ensure_ascii=False, default=str)
        assert outcome.receipt.semantic_verification["state"] == "VERIFIED"
        assert outcome.receipt.task_progress["overall_verdict"] == "achieved"
        assert outcome.receipt.task_progress["verified_rounds"] == 1
        verifier, = outcome.receipt.task_progress["stages"]
        assert verifier["stage_id"] == "step_001_verify_effect" and verifier["effect_state"] == "VERIFIED"
        candidate = review.propose_saved_run(run_ref=outcome.run_id, capability_id=capability_id, evidence_owner=owner)
        approved = review.approve_authored_candidate(
            candidate_id=candidate["candidate_id"], expected_candidate_hash=candidate["candidate_hash"],
            human_review_confirmed=True, review_ref="isolated-effect", evidence_owner=owner,
        )
        assert approved["dependency_count"] == (1 if kind == "ocr_text" else 2)
        spec, brain = provider("http://127.0.0.1:9")
        monkeypatch.setattr(brain, "invoke", lambda *args, **kwargs: pytest.fail("retained replay called a provider"))
        changed = False
        memory_before = owner.strategy_memory_context_snapshot()["revision"]
        replay = make_loop(tmp_path / "replay", desktop, brain, spec, application=owner, goal=goal,
                           prefer_retained=True, capability_registry=registry)
        assert replay.run() == "COMPLETED", replay.cognition_trace
        assert changed and "0 Token" in replay.last_message and owner.physical_hid_input_ownership.clean
        memory_after = owner.strategy_memory_context_snapshot()
        assert memory_after["revision"] == memory_before + 1
        assert any(entry["strategy_id"] == capability_id and entry["verified_successes"] >= 1
                   for entry in memory_after["performance"])

        if kind == "ocr_text":
            server = ResidentLocalControlServer(
                owner, SimpleNamespace(), state_dir=state_dir, request_process_stop=lambda reason: None,
                started_at_ms=1, reviewed_learned_capability_admission_service=review,
            )
            server.start()
            try:
                controller = KoyoriDesktopShellController(project_root=gateway.project_root, state_dir=state_dir)
                rows = controller.completed_run_summaries()
                row = next(row for row in rows if row["run_id"] == outcome.run_id)
                assert row["effect_state"] == "VERIFIED" and row["cleanup_complete"]
                assert row["real_input"] and not row["dry_run"]
                assert row["elapsed_ms"] == outcome.result.run_elapsed_ms
                assert row["finished_at"] == outcome.result.run_finished_at
                monkeypatch.setattr(controller, "activity_ledger_status", lambda **kwargs: {})
                monkeypatch.setenv(LEARNED_BEHAVIOR_LIBRARY_ROOT_ENV, str(library.root))
                dialog = HomeCapabilityLibraryDialog(controller)
                for manual in (False, True):
                    def select(_parent, _title, _prompt, choices, **kwargs):
                        assert "VERIFIED" in choices[0] and "实跑" in choices[0]
                        return (choices[-1] if manual else next(label for label in choices if outcome.run_id in label), True)
                    monkeypatch.setattr(QInputDialog, "getItem", select)
                    monkeypatch.setattr(QInputDialog, "getText", lambda *args: (outcome.run_id, True))
                    def inspect(modal):
                        panel = modal.findChild(AuthoredSkillReviewPanel)
                        assert panel.receipt["run_id"] == outcome.run_id and panel.prepare.isEnabled()
                        return QDialog.Accepted
                    monkeypatch.setattr(QDialog, "exec", inspect)
                    dialog._review_run()
                dialog.close()
                # This fixture's server has the canonical service directly for
                # snapshot/review tests, with no Resident health projection.
                monkeypatch.setattr(controller, "active_run_ids", owner.active_run_ids)
                history = HomeRunHistoryDialog(controller)
                try:
                    deadline = monotonic() + 5
                    while not history.records and monotonic() < deadline:
                        QTest.qWait(20)
                    index = next(i for i, row in enumerate(history.records) if row["run_id"] == outcome.run_id)
                    history.history.selectRow(index)
                    assert "本轮可审阅" in history.history.item(index, 1).text()
                    assert history.review_run.isEnabled()
                    history.review_run.click()
                finally:
                    history.reject()
            finally:
                server.close()
    finally:
        gateway.close()


def _edge(identifier, kind, source, output, target, port):
    return {"op": "add_edge", "edge": {
        "id": identifier, "kind": kind, "src_node": source, "src_port": output, "dst_node": target, "dst_port": port,
    }}


def _apply_typed_patch(gateway, path, operations):
    base = gateway.koyori_read_blueprint(str(path))["base_sha256"]
    proposed = gateway.koyori_propose_blueprint_patch(str(path), base, operations)
    assert proposed["ok"], proposed
    record = gateway.patch_store.get_proposal(proposed["proposal_id"])
    preview = preview_blueprint_patch(load_blueprint_v2(path), record["operations"], source_path=path)
    assert preview["ok"], preview["issues"]
    assert preview["candidate_sha256"] == record["candidate_sha256"]
    save_blueprint_v2(preview["candidate"], path)
    gateway.patch_store.mark_status(proposed["proposal_id"], "applied")


def test_external_recognition_live_effect_review_zero_model_and_new_revision(tmp_path, monkeypatch, app):
    desktop = CrossAppDesktop(monkeypatch)
    desktop.foreground = 101
    click = (245, 115)
    effect = False
    grab = desktop.grab
    pixels = np.random.default_rng(8).integers(0, 256, size=(49, 49, 4), dtype=np.uint8)
    pixels[:, :, 3] = 255

    def draw(monitor):
        frame = grab(monitor)
        canvas = np.frombuffer(frame.bgra, dtype=np.uint8).reshape(frame.height, frame.width, 4).copy()
        x, y = click[0] - monitor["left"], click[1] - monitor["top"]
        canvas[y - 24:y + 25, x - 24:x + 25] = pixels
        if effect:
            canvas[0, 0] = (255, 0, 255, 255)
        frame.bgra = canvas.tobytes()
        return frame

    mouse_down = desktop.mouse_down

    def react(button, **kwargs):
        nonlocal effect
        mouse_down(button, **kwargs)
        effect = True

    monkeypatch.setattr(desktop, "grab", draw)
    monkeypatch.setattr(desktop, "mouse_down", react)
    gateway, state_dir = _make_gateway(tmp_path, desktop)
    library = LearnedBehaviorLibraryRepository(tmp_path / "library")
    registry = LearnedCapabilityRegistryRepository(library.root, library_repository=library)
    review = ReviewedLearnedCapabilityAdmissionService(library_repository=library)
    goal = "Show the verified indicator"
    try:
        save_external_computer_use_grant(state_dir, create_external_computer_use_grant(
            window_rules=[{"process": "ApplicationFrameHost.exe"}], confirmed_real_input=True,
        ))
        sid = gateway.koyori_computer_use_start(goal)["session_id"]
        observed = gateway.koyori_computer_use_observe(sid, include_image=False)
        result = gateway.koyori_computer_use_act(
            sid, observed["frame_id"], "click", point={"space": "screen", "x": click[0], "y": click[1]},
        )
        assert result["ok"], result
        owner = gateway._cu_loop.application
        assert gateway.koyori_computer_use_stop(sid)["ok"]
        source = gateway.examples_root / "reviewed_replay.blueprint_v2.json"
        submitted = gateway.koyori_export_computer_use_blueprint(sid, str(source))
        assert submitted["ok"], submitted
        gateway.patch_store.mark_status(submitted["proposal_id"], "applied")
        project = load_blueprint_v2(source)
        capability_id = project.project_capability_exports[0].capability_id
        assert [port.interface_port_id for port in project.blueprint_interface.ports] == ["invoke", "completed"]

        unverified = desktop.run(owner, source)
        assert unverified.receipt.ok and unverified.receipt.semantic_verification["state"] == "UNVERIFIED"
        with pytest.raises(ValueError, match="VERIFIED_EFFECT_REQUIRED"):
            review.propose_saved_run(run_ref=unverified.run_id, capability_id=capability_id, evidence_owner=owner)
        assert library.load().state["entries"] == []

        profile = project.nodes[next(i for i, node in enumerate(project.nodes) if node.id == "step_001_observe")].params["perception_profile"]
        profile["observers"][0]["params"]["target_rgb"] = [255, 0, 255]
        project.nodes.append(BlueprintV2Node("verify_effect", "perception.verify_action_effect", params={
            "effect_kind": "scene_path_equals", "scene_path": "measurements.desktop_sample.value",
            "expected_value": 1.0, "timeout_ms": 600,
        }))
        project.edges = [edge for edge in project.edges if edge.id != "replay_done"]
        project.edges.extend(BlueprintV2Edge.from_dict(row["edge"]) for row in [
            _edge("click_verify", "exec", "step_001_action", "success", "verify_effect", "exec_in"),
            _edge("verified_done", "exec", "verify_effect", "success", "done", "exec_in"),
            _edge("verify_receipt", "data", "step_001_action", "action_receipt", "verify_effect", "action_receipt"),
            _edge("verify_target", "data", "step_001_recognized_target", "target", "verify_effect", "action_target"),
            _edge("verify_scene", "data", "step_001_observe", "scene_state", "verify_effect", "scene_state"),
        ])
        save_blueprint_v2(project, source)
        dry = desktop.run(owner, source, mode="dry_run")
        with pytest.raises(ValueError, match="VERIFIED_EFFECT_REQUIRED|LIVE_VERIFICATION_REQUIRED"):
            review.propose_saved_run(run_ref=dry.run_id, capability_id=capability_id, evidence_owner=owner)
        assert library.load().state["entries"] == []

        def publish(*, check_tampering=False):
            nonlocal effect
            effect = False
            run = desktop.run(owner, source)
            assert run.receipt.ok, (run.receipt.error, run.result.logs[-8:])
            assert run.receipt.semantic_verification["state"] == "VERIFIED"
            assert run.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
            candidate = review.propose_saved_run(run_ref=run.run_id, capability_id=capability_id, evidence_owner=owner)
            assert library.load().state["revision"] == len(library.load().state["entries"])
            with pytest.raises(ValueError, match="EXPLICIT_HUMAN_REVIEW_REQUIRED"):
                review.approve_authored_candidate(
                    candidate_id=candidate["candidate_id"], expected_candidate_hash=candidate["candidate_hash"],
                    human_review_confirmed=False, review_ref="isolated-review", evidence_owner=owner,
                )
            if check_tampering:
                server = ResidentLocalControlServer(
                    owner, SimpleNamespace(), state_dir=state_dir, request_process_stop=lambda reason: None,
                    started_at_ms=1, reviewed_learned_capability_admission_service=review,
                )
                server.start()
                try:
                    for evidence_run, verdict in ((unverified, "UNVERIFIED"), (run, "VERIFIED")):
                        status = gateway.koyori_get_run_status(evidence_run.run_id)
                        assert status["terminal"] and status["execution_completed"] is True
                        assert status["effect_verdict"] == status["semantic_verification"]["state"] == verdict
                    panel = AuthoredSkillReviewPanel(resident_controller=KoyoriDesktopShellController(
                        project_root=source.parent.parent, state_dir=state_dir,
                    ))
                    panel.set_resident_run(run.run_id)
                    assert panel.prepare.isEnabled() and "VERIFIED" in panel.text.toPlainText()
                    panel.prepare.click()
                    assert panel.publish.isEnabled() and panel.candidate["candidate_id"] == candidate["candidate_id"]
                    panel.close()
                finally:
                    server.close()
                template, = source.parent.glob("replay_templates/*.png")
                original = template.read_bytes()
                Image.new("RGB", (49, 49), "orange").save(template)
                with pytest.raises(ValueError, match="RECOGNITION_DEPENDENCIES_CHANGED"):
                    review.approve_authored_candidate(
                        candidate_id=candidate["candidate_id"], expected_candidate_hash=candidate["candidate_hash"],
                        human_review_confirmed=True, review_ref="changed-template", evidence_owner=owner,
                    )
                assert not review.authored_candidate(candidate["candidate_id"])["review"]
                template.write_bytes(original)
            return review.approve_authored_candidate(
                candidate_id=candidate["candidate_id"], expected_candidate_hash=candidate["candidate_hash"],
                human_review_confirmed=True, review_ref=f"isolated-review.{run.run_id}", evidence_owner=owner,
            )

        first = publish(check_tampering=True)
        from automation_studio.learned_capability_composition import resolve_goal_request
        recalled = resolve_goal_request(goal, registry)
        assert recalled["goal_predicate"]["scene_path"] == registry.match_approved_chat_trigger(goal).effect_signature["scene_path"]
        old, = library.load().state["entries"]
        installed = Path(first["library_blueprint_path"])
        old_bytes = installed.read_bytes()
        assert old_bytes == source.read_bytes()
        assert first["dependency_count"] == 1

        spec, brain = provider("http://127.0.0.1:9")
        provider_calls = []

        def deny_provider(*args, **kwargs):
            provider_calls.append((args, kwargs))
            pytest.fail("retained replay must not call a model")

        monkeypatch.setattr(brain, "invoke", deny_provider)
        effect = False
        loop = make_loop(tmp_path / "reused", desktop, brain, spec, application=owner,
                         goal=goal, prefer_retained=True, capability_registry=registry)
        assert loop.run() == "COMPLETED", loop.cognition_trace
        assert effect and provider_calls == [] and "0 Token" in loop.last_message

        _apply_typed_patch(gateway, source, [
            {"op": "update_node_params", "node_id": "step_001_wait_template", "params": {"interval": .12}},
        ])
        assert installed.read_bytes() == old_bytes and installed.read_bytes() != source.read_bytes()
        assert library.load().state["revision"] == 1
        second = publish()
        entries = library.load().state["entries"]
        assert len(entries) == 2 and {row["capability_id"] for row in entries} == {capability_id}
        assert first["learned_capability_revision"] != second["learned_capability_revision"]
        library.revoke_membership(
            capability_id=capability_id, learned_capability_revision=old["learned_capability_revision"],
            expected_content_hash=old["learned_capability_content_hash"], expected_library_revision=2, human_confirmed=True,
        )
        row, = registry.synchronize()["entries"]
        assert row["revision"] == second["learned_capability_revision"]
        assert resolve_goal_request(goal, registry) == recalled
        assert installed.read_bytes() == old_bytes and owner.physical_hid_input_ownership.clean

        # With the indicator already present, the existing causality gate rejects a replay.
        failure = desktop.run(owner, source)
        assert not failure.receipt.ok
        archive_dir = tmp_path / "history"
        monkeypatch.setenv("AUTOMATION_STUDIO_RUN_OUTPUT_DIR", str(archive_dir))
        monkeypatch.setenv(LEARNED_BEHAVIOR_LIBRARY_ROOT_ENV, str(library.root))
        folder = archive_dir / "canonical_runs" / failure.run_id
        folder.mkdir(parents=True)
        (folder / "canonical_run_evidence.json").write_text(
            json.dumps({"receipt": failure.receipt.to_dict()}, ensure_ascii=False), encoding="utf-8",
        )
        from PySide6.QtCore import Qt

        dialog = HomeCapabilityLibraryDialog(SimpleNamespace(activity_ledger_status=lambda **kwargs: {}))
        current = next(dialog.entries.item(i) for i in range(dialog.entries.count())
                       if dialog.entries.item(i).data(Qt.UserRole)["learned_capability_revision"] == row["revision"])
        dialog.entries.setCurrentItem(current)
        assert not dialog.template_preview.isHidden()
        thumbnail, = dialog.template_preview.findChildren(QToolButton)
        assert "49×49" in thumbnail.text() and not thumbnail.icon().isNull()
        dialog.copy_revision_button.click()
        context = json.loads(app.clipboard().text())
        assert context["source_blueprint_path"] == str(source) and context["revision"] == row["revision"]
        assert context["recent_failures"][0]["run_id"] == failure.run_id
        assert context["recent_failures"][0]["failure_provenance"]["node_id"] == "verify_effect"
        dialog.close()
    finally:
        gateway.close()
