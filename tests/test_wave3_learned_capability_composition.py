from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import numpy as np
from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QDialog, QMessageBox, QPlainTextEdit, QPushButton, QToolButton
import pytest

from automation_studio.architecture_guard import guard_blueprint_file
from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
from automation_studio.canonical_application_run_service import APPLICATION_MODE_LIVE_AUTO, CanonicalApplicationRunRequest
from automation_studio.capability_recovery import RECOVERY_BUDGET, RECOVERY_EXHAUSTED, RECOVERY_MISS, RECOVERY_PORT
from automation_studio.companion_task_awareness import companion_run_event_facts
from automation_studio.external_computer_use_grant import (
    create_external_computer_use_grant, load_active_external_computer_use_grant,
    revoke_external_computer_use_grant, save_external_computer_use_grant,
)
from automation_studio.external_integration import EXTERNAL_INVOCATION_PURPOSE_READ_ONLY_EVIDENCE, ExternalInvocationRequest
from automation_studio.external_integration_host import (
    BoundedExternalIntegrationHost, ExternalCapabilityPolicyRule, parse_standard_mcp_servers_json,
)
from automation_studio.koyori_companion_settings import KoyoriCompanionSettings
from automation_studio.koyori_companion_service import KoyoriCompanionService
from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
from automation_studio.koyori_mcp_gateway import koyori_mcp_server_client_config
from automation_studio.learned_behavior_library import LEARNED_BEHAVIOR_LIBRARY_ROOT_ENV, LearnedBehaviorLibraryRepository
from automation_studio.learned_capability_composition import prepare_composed_blueprint, save_composed_blueprint
from automation_studio.learned_capability_registry import create_default_learned_capability_registry_repository
from automation_studio.nodes import default_registry
from automation_studio.reviewed_learned_capability_admission import ReviewedLearnedCapabilityAdmissionService
from automation_studio.resident_local_control import ResidentLocalControlServer
from automation_studio.run_reports import read_recent_canonical_run_summaries, write_run_reports
from automation_studio.run_storage_settings import RUN_OUTPUT_DIR_ENV
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.supervised_desktop_io import inspect_bound_supervised_policy
from automation_studio.ui_qt.dialogs.compose_capabilities_dialog import ComposeCapabilitiesDialog
from automation_studio.ui_qt.dialogs.home_blueprint_proposals_dialog import HomeBlueprintProposalsDialog
from automation_studio.ui_qt.dialogs.home_capability_library_dialog import HomeCapabilityLibraryDialog
from automation_studio.ui_qt.dialogs.home_run_history_dialog import HomeRunHistoryDialog
from automation_studio.ui_qt.koyori_companion_host import KoyoriCompanionHost
from automation_studio.ui_qt.widgets.template_preview_strip import TemplatePreviewStrip
from dev_harness.recorded_desktop import CrossAppDesktop
from tests.test_blueprint_debug_navigation import app
from tests.test_external_computer_use_mcp import _make_gateway
from tests.test_home_run_history_dialog import _wait_for


def test_pin_settings_validate_and_deduplicate_exact_versions(tmp_path):
    pin = {"capability_id": "app.test", "revision": "one"}
    assert KoyoriCompanionSettings.load(tmp_path).pinned_capabilities == []
    settings = KoyoriCompanionSettings(pinned_capabilities=[pin, pin, dict(pin, revision="two")])
    settings.save(tmp_path)
    assert KoyoriCompanionSettings.load(tmp_path).pinned_capabilities == [pin, dict(pin, revision="two")]
    with pytest.raises(ValueError, match="CAPABILITY_INVALID"):
        KoyoriCompanionSettings(pinned_capabilities=[dict(pin, revision=" ")])
    with pytest.raises(ValueError, match="CAPABILITY_LIMIT"):
        KoyoriCompanionSettings(pinned_capabilities=[dict(pin, revision=str(i)) for i in range(13)])


def _assert_partial_progress_surfaces(tmp_path, monkeypatch, app, gateway, state_dir, owner, outcome):
    output = gateway.runs_root / "latest"
    monkeypatch.setenv(RUN_OUTPUT_DIR_ENV, str(output))
    progress = outcome.receipt.task_progress
    write_run_reports(outcome.result, project_path=outcome.receipt.source_blueprint_path, output_dir=output,
                      canonical_outcome=outcome, include_project_mirror=False)
    archived, = read_recent_canonical_run_summaries(output)
    assert archived["task_progress"] == progress
    recent = next(row for row in gateway.koyori_inspect_recent_runs()["runs"] if row["run_id"] == outcome.run_id)
    assert recent["task_progress"] == progress

    server = ResidentLocalControlServer(
        owner, SimpleNamespace(), state_dir=state_dir, request_process_stop=lambda _: None, started_at_ms=1,
    )
    server.start()
    try:
        status = gateway.koyori_get_run_status(outcome.run_id)
        assert status["task_progress"] == progress
        assert status["effect_verdict"] == outcome.receipt.semantic_verification["state"] != "VERIFIED"
        assert not status["execution_completed"] and str(tmp_path) not in str(status["task_progress"])
        controller = KoyoriDesktopShellController(project_root=gateway.project_root, state_dir=state_dir)
        monkeypatch.setattr(controller, "active_run_ids", owner.active_run_ids)
        history = HomeRunHistoryDialog(controller)
        try:
            _wait_for(lambda: any(row["run_id"] == outcome.run_id and row["live"] for row in history.records))
            history.history.selectRow(next(i for i, row in enumerate(history.records) if row["run_id"] == outcome.run_id))
            assert "已验证 2 / 3 轮" in history.details.toPlainText()
            assert "第 3 轮 · " + progress["stages"][-1]["label"] in history.details.toPlainText()
            history.copy_context.click()
            assert json.loads(app.clipboard().text())["task_progress"] == progress
        finally:
            history.close()

        service = KoyoriCompanionService(
            KoyoriCompanionSettings(proactive_run_narration=True), base_dir=tmp_path / "companion",
        )
        companion = KoyoriCompanionHost(service=service, capability_run_snapshot=controller.run_snapshot)
        try:
            companion._observe_capability_run(outcome.run_id, "组合任务")
            companion.poll_inbox()
            assert "已验证 2 / 3 轮" in companion.panel.capability_status.text()
            assert "已验证 2 / 3 轮" in service.snapshot().bubble_text
            assert "完成啦" not in service.snapshot().bubble_text
        finally:
            companion.close()
    finally:
        server.close()


@contextmanager
def _reviewed_indicator_pair(tmp_path, monkeypatch):
    desktop = CrossAppDesktop(monkeypatch)
    desktop.foreground = 101
    clicks = [(245, 115), (350, 185)]
    regions = [{"x": 30 + i * 35, "y": 14, "width": 11, "height": 12} for i in range(2)]
    patterns = np.random.default_rng(24).integers(0, 256, (2, 49, 49, 4), dtype=np.uint8)
    patterns[:, :, :, 3] = 255
    changed = set()
    visibility = SimpleNamespace(hide=lambda _index: False)
    grab, mouse_down = desktop.grab, desktop.mouse_down

    def draw(monitor):
        frame = grab(monitor)
        canvas = np.frombuffer(frame.bgra, np.uint8).reshape(frame.height, frame.width, 4).copy()
        for index, (x, y) in enumerate(clicks):
            left = x - monitor["left"]
            if not visibility.hide(index):
                canvas[y - 24:y + 25, left - 24:left + 25] = patterns[index]
            if index in changed:
                region = regions[index]
                left = region["x"]
                canvas[14:26, left:left + 11] = patterns[index, :12, :11]
        frame.bgra = canvas.tobytes()
        return frame

    def react(button, **kwargs):
        mouse_down(button, **kwargs)
        # Selecting one indicator clears the other, so every round needs a
        # fresh observed transition to verify each step.
        changed.clear()
        changed.add(clicks.index(desktop.pointer))

    monkeypatch.setattr(desktop, "grab", draw)
    monkeypatch.setattr(desktop, "mouse_down", react)
    gateway, state_dir = _make_gateway(tmp_path, desktop)
    library = LearnedBehaviorLibraryRepository(tmp_path / "learned")
    monkeypatch.setenv(LEARNED_BEHAVIOR_LIBRARY_ROOT_ENV, str(library.root))
    repository = create_default_learned_capability_registry_repository()
    review = ReviewedLearnedCapabilityAdmissionService(library_repository=library)
    save_external_computer_use_grant(state_dir, create_external_computer_use_grant(
        window_rules=[{"process": "ApplicationFrameHost.exe"}], confirmed_real_input=True,
    ))
    identities, paths = [], []
    try:
        for index, (x, y) in enumerate(clicks):
            changed.clear()
            sid = gateway.koyori_computer_use_start(f"Reveal indicator {index + 1}")["session_id"]
            owner = gateway._cu_loop.application
            before = gateway.koyori_computer_use_observe(sid, include_image=False)
            dispatched = gateway.koyori_computer_use_act(
                sid, before["frame_id"], "click", point={"space": "screen", "x": x, "y": y},
            )
            assert dispatched["ok"], dispatched
            after = gateway.koyori_computer_use_observe(sid, include_image=False)
            region = regions[index]
            source = gateway.examples_root / f"indicator_{index}.blueprint_v2.json"
            queued = gateway.koyori_export_computer_use_blueprint(
                sid, str(source), display_name=f"显示标记{index + 1}", effect_verification={
                    "kind": "template_present", "region": region, "timeout_ms": 1000, "frame_id": after["frame_id"],
                    "crop_rect": dict(region, x=after["capture_region"][0] + region["x"]),
                },
            )
            assert queued["ok"], queued
            gateway.patch_store.mark_status(queued["proposal_id"], "applied")
            gateway.koyori_computer_use_stop(sid)
            project = load_blueprint_v2(source)
            for node in project.nodes:
                if node.spec == "vision.wait_template_match":
                    node.params.update(timeout=0.06, interval=0.01)
            save_blueprint_v2(project, source)
            changed.clear()
            outcome = desktop.run(owner, source)
            assert outcome.receipt.ok and outcome.receipt.semantic_verification["state"] == "VERIFIED", outcome.receipt
            capability_id = load_blueprint_v2(source).project_capability_exports[0].capability_id
            candidate = review.propose_saved_run(run_ref=outcome.run_id, capability_id=capability_id, evidence_owner=owner)
            approved = review.approve_authored_candidate(
                candidate_id=candidate["candidate_id"], expected_candidate_hash=candidate["candidate_hash"],
                human_review_confirmed=True, review_ref=f"isolated-wave3-{index}", evidence_owner=owner,
            )
            paths.append(Path(approved["library_blueprint_path"]))
            identities.append((capability_id, approved["learned_capability_revision"]))
        yield SimpleNamespace(
            desktop=desktop, gateway=gateway, state_dir=state_dir, owner=owner, library=library,
            repository=repository, identities=identities, paths=paths, visibility=visibility,
            changed=changed, clicks=clicks, react=react,
        )
    finally:
        gateway.close()


@pytest.fixture
def reviewed_indicator_pair(tmp_path, monkeypatch):
    with _reviewed_indicator_pair(tmp_path, monkeypatch) as pair:
        yield pair


def test_two_verified_recognition_capabilities_compose_via_mcp_and_home(tmp_path, monkeypatch, app):
    with _reviewed_indicator_pair(tmp_path, monkeypatch) as pair:
        desktop, gateway, state_dir, owner = pair.desktop, pair.gateway, pair.state_dir, pair.owner
        library, repository, identities, paths = pair.library, pair.repository, pair.identities, pair.paths
        changed, clicks, react = pair.changed, pair.clicks, pair.react
        original = {path: path.read_bytes() for path in library.assets_dir.rglob("*") if path.is_file()}
        rows = repository.synchronize(persist=False)["entries"]
        assert len(rows) == 2
        direct = save_composed_blueprint(gateway.examples_root / "direct.blueprint_v2.json", identities, "Direct", repository)
        assert not guard_blueprint_file(direct).issues
        assert all(node.spec != "orchestrator.bounded_cycle_gate" for node in load_blueprint_v2(direct).nodes)
        direct_bytes = direct.read_bytes()
        with pytest.raises(ValueError, match="NEW_BLUEPRINT_TARGET_EXISTS"):
            save_composed_blueprint(direct, identities, "Replace", repository)
        assert direct.read_bytes() == direct_bytes

        collision_target = gateway.examples_root / "collision.blueprint_v2.json"
        _, assets = prepare_composed_blueprint(collision_target, identities, "Collision", repository)
        reserved_locator = next(reversed(assets))
        reserved = collision_target.parent / reserved_locator
        reserved.parent.mkdir(parents=True)
        reserved.write_bytes(b"existing")
        with pytest.raises(FileExistsError):
            save_composed_blueprint(collision_target, identities, "Collision", repository)
        assert not collision_target.exists() and reserved.read_bytes() == b"existing"
        assert not any((collision_target.parent / path).exists() for path in assets if path != reserved_locator)

        launched = []
        ui_target = gateway.examples_root / "home_sequence.blueprint_v2.json"

        def compose(dialog):
            choices = {tuple(dialog.candidates.itemData(i)): i for i in range(dialog.candidates.count())}
            for index in (1, 0, 1):
                dialog.candidates.setCurrentIndex(choices[identities[index]])
                dialog.add_button.click()
            dialog.remove.click()
            dialog.up.click()
            assert [dialog.steps.item(i).text() for i in range(2)] == [
                dialog.candidates.itemText(choices[identity]) for identity in identities
            ]
            dialog.name.setText("Home sequence")
            dialog.destination.setText(str(ui_target))
            dialog.repeat_count.setValue(3)
            dialog.round_wait_ms.setValue(10)
            dialog.save_button.click()
            assert ui_target.is_file(), dialog.status.text()
            dialog.open_button.click()

        monkeypatch.setattr(ComposeCapabilitiesDialog, "exec", compose)
        capability_dialog = HomeCapabilityLibraryDialog(SimpleNamespace(
            koyori_project_manifest_path=None, launch_blueprint_studio=launched.append,
            activity_ledger_status=lambda **_: {},
        ))
        capability_dialog.compose_button.click()
        capability_dialog.close()
        assert launched == [ui_target]
        ui_project = load_blueprint_v2(ui_target)
        assert ui_project.name == "Home sequence"
        assert ui_project.node_map()["round_wait"].params["seconds"] == 0.01

        root = Path(__file__).resolve().parents[1]
        names = ("koyori_query_learned_capabilities", "koyori_propose_composed_blueprint")
        config = koyori_mcp_server_client_config(root)
        server = config["mcpServers"]["koyori"]
        server["args"][-1] = str(gateway.project_root)
        server["env"] = {LEARNED_BEHAVIOR_LIBRARY_ROOT_ENV: str(library.root), "LOCALAPPDATA": str(tmp_path / "stdio")}
        spec, = parse_standard_mcp_servers_json(json.dumps(config))
        spec = replace(spec, capability_policy=tuple(ExternalCapabilityPolicyRule(name, name, "OBSERVE") for name in names))
        host = BoundedExternalIntegrationHost([spec], project_root=root)
        target = gateway.examples_root / "review" / "combined.blueprint_v2.json"
        recovery_target = gateway.examples_root / "review" / "combined_recovery.blueprint_v2.json"
        try:
            discovery = host.discover("koyori", request_id="wave3.discover", timeout_ms=30_000)
            assert discovery.ok and set(names) <= {row.external_name for row in discovery.capabilities}

            def invoke(name, arguments):
                result = host.invoke(ExternalInvocationRequest(
                    f"wave3.{name}", "wave3", "koyori", name,
                    EXTERNAL_INVOCATION_PURPOSE_READ_ONLY_EVIDENCE, arguments, 30_000,
                ))
                assert result.status == "SUCCEEDED", (result.error_code, result.detail, result.content)
                return result.structured_content

            found = invoke(names[0], {})["capabilities"]
            assert len(found) == 2 and all(row["typed_inputs"][0]["port_id"] == "invoke" for row in found)
            assert all(row["typed_outputs"][0]["port_id"] == "completed" for row in found)
            assert all(row["side_effect_policy"] for row in found)
            assert all(row["source_blueprint_path"].startswith("examples/indicator_") for row in found)
            assert str(library.root).casefold().replace("\\", "/") not in json.dumps(found).replace("\\\\", "/").casefold()
            arguments = {
                "target_blueprint_path": str(target),
                "capabilities": [dict(capability_id=cid, revision=rev) for cid, rev in identities],
                "repeat_count": 3, "round_wait_ms": 10,
            }
            assert invoke(names[1], dict(arguments, repeat_count=101))["error_code"] == "COMPOSED_REPEAT_COUNT_INVALID"
            invalid_type = host.invoke(ExternalInvocationRequest(
                "wave8.invalid_type", "wave3", "koyori", names[1],
                EXTERNAL_INVOCATION_PURPOSE_READ_ONLY_EVIDENCE, dict(arguments, repeat_count=True), 30_000,
            ))
            assert invalid_type.status != "SUCCEEDED"
            queued = invoke(names[1], arguments)
            assert queued["ok"] and queued["status"] == "pending", queued
            retry = dict(arguments, target_blueprint_path=str(recovery_target), max_recovery_attempts=3)
            retry["capabilities"] = deepcopy(arguments["capabilities"])
            retry["capabilities"][1]["max_retries"] = True
            assert invoke(names[1], retry)["error_code"] == "COMPOSED_STEP_MAX_RETRIES_INVALID"
            retry["capabilities"][1].update(
                max_retries=2, retry_wait_ms=10, recovery_capability_id=identities[0][0],
                recovery_revision=identities[0][1],
            )
            recovery_proposal = invoke(names[1], retry)
            assert recovery_proposal["ok"] and recovery_proposal["status"] == "pending", recovery_proposal
        finally:
            host.close()

        assert not target.parent.exists()
        # Read the same proposal store as the gateway subprocess.
        from automation_studio.blueprint_live_patch import BlueprintPatchProposalStore
        from automation_studio.resident_product_process import default_resident_state_dir

        monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "stdio"))
        store = BlueprintPatchProposalStore(default_resident_state_dir(cwd=gateway.project_root))
        monkeypatch.setattr(QMessageBox, "warning", lambda *args: pytest.fail(str(args[-1])))
        dialog = HomeBlueprintProposalsDialog(store, lambda _path: None)
        dialog.show()
        for proposal in (queued, recovery_proposal):
            dialog.proposals.setCurrentRow(next(i for i in range(dialog.proposals.count())
                                                if dialog.proposals.item(i).data(Qt.UserRole) == proposal["proposal_id"]))
            dialog.review_button.click()
            diff = next(child for child in dialog.findChildren(QDialog) if child.isVisible())
            assert "已验证步骤 0 / 2" in diff.findChild(QPlainTextEdit).toPlainText()
            assert len(diff.findChild(TemplatePreviewStrip).findChildren(QToolButton)) == 4
            save = next(button for button in diff.findChildren(QPushButton) if button.text() == "确认保存新蓝图")
            save.click()
            app.sendPostedEvents(diff, QEvent.Type.DeferredDelete)
            assert not dialog.findChildren(QDialog)
        dialog.close()
        assert load_blueprint_v2(recovery_target).settings[RECOVERY_BUDGET] == 3
        assert not guard_blueprint_file(recovery_target).issues

        assert target.is_file() and not guard_blueprint_file(target).issues
        parent = load_blueprint_v2(target)
        planned = compile_blueprint_v2_to_runtime_plan(parent, default_registry(), source_path=target)
        assert parent.node_map()["repeat_round"].params["max_cycles"] == 2
        single_plan = compile_blueprint_v2_to_runtime_plan(load_blueprint_v2(direct), default_registry(), source_path=direct)
        single_policy, _ = inspect_bound_supervised_policy(single_plan)
        repeat_policy, _ = inspect_bound_supervised_policy(planned)
        assert repeat_policy.max_actions == single_policy.max_actions * 3
        assert repeat_policy.max_action_burst == single_policy.max_action_burst
        assert repeat_policy.max_actions_per_second == single_policy.max_actions_per_second
        # Observation-only imports also take part in the loop without
        # contributing an input allowance of their own.
        mixed = deepcopy(planned)
        for node in mixed.nodes:
            if node.provenance.get("instance_path") == "step_2":
                node.input_bindings.pop("supervised_desktop_io_policy", None)
        assert inspect_bound_supervised_policy(mixed)[0].max_actions * 2 == repeat_policy.max_actions
        assert parent.settings["run_timeout_ms"] == ui_project.settings["run_timeout_ms"]
        assert len(parent.project_capability_imports) == 2 and len(parent.subblueprint_instances) == 2
        assert all(ref.path.startswith("composed_capabilities/") for ref in parent.subblueprints)
        for ref, source in zip(parent.subblueprints, paths):
            assert (target.parent / ref.path).read_bytes() == source.read_bytes()
        observer_templates = [
            observer["params"]["template_path"]
            for node in planned.nodes if node.op == "scene_state_source"
            for observer in node.params["perception_profile"]["observers"]
            if "template_path" in observer["params"]
        ]
        assert len(observer_templates) == 4 and len(set(observer_templates)) == 4

        changed.clear()
        desktop.events.clear()
        live_request = CanonicalApplicationRunRequest(
            target, execution_mode=APPLICATION_MODE_LIVE_AUTO, operator_confirmed_real_input=True,
        )
        actual = owner.run(live_request, services=desktop.services())
        assert actual.receipt.ok, (actual.receipt.error, actual.receipt.failure_provenance.get("node_error_code"),
                                   actual.receipt.failure_provenance.get("node_detail"))
        assert all(actual.result.data_outputs[f"step_{i}/step_001_verify_effect"]["verified"] for i in (1, 2))
        assert all(actual.result.visited.count(f"step_{i}/step_001_verify_effect") == 3 for i in (1, 2))
        assert [tuple(row[1:]) for row in desktop.events if row[0] == "move"] == clicks * 3
        assert actual.result.visited.count("round_wait") == 2
        assert changed == {1} and owner.physical_hid_input_ownership.clean
        assert actual.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
        assert actual.receipt.semantic_verification["state"] == "VERIFIED"
        assert actual.receipt.task_progress["overall_verdict"] == "achieved", actual.receipt.task_progress
        assert actual.receipt.task_progress["verified_rounds"] == 3
        assert all(path.read_bytes() == data for path, data in original.items())

        changed.clear()
        desktop.events.clear()
        pair.visibility.hide = lambda i: i == 1 and sum(row[0] == "move" for row in desktop.events) >= 5
        partial = owner.run(live_request, services=desktop.services())
        assert not partial.receipt.ok and partial.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
        assert [tuple(row[1:]) for row in desktop.events if row[0] == "move"] == (clicks * 3)[:5]
        progress = partial.receipt.task_progress
        assert [progress[key] for key in ("target_rounds", "completed_rounds", "verified_rounds")] == [3, 2, 2]
        assert [(row["round_index"], row["stage_id"], row["effect_state"]) for row in progress["stages"]] == [
            (round_index, f"step_{step}", "UNVERIFIED" if (round_index, step) == (3, 2) else "VERIFIED")
            for round_index in (1, 2, 3) for step in (1, 2)
        ]
        assert progress["stages"][-1]["execution_state"] in {"failed", "interrupted"}
        _assert_partial_progress_surfaces(tmp_path, monkeypatch, app, gateway, state_dir, owner, partial)
        pair.visibility.hide = lambda _index: False

        desktop.events.clear()
        cancellation = Event()

        def cancel_after_first_click(button, **kwargs):
            react(button, **kwargs)
            cancellation.set()

        monkeypatch.setattr(desktop, "mouse_down", cancel_after_first_click)
        stopped = owner.run(CanonicalApplicationRunRequest(
            target, execution_mode=APPLICATION_MODE_LIVE_AUTO, operator_confirmed_real_input=True,
            cancellation_event=cancellation,
        ), services=desktop.services())
        assert not stopped.receipt.ok and "cancel" in stopped.receipt.error.lower()
        assert [tuple(row[1:]) for row in desktop.events if row[0] == "move"] == clicks[:1]
        assert stopped.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
        assert owner.physical_hid_input_ownership.clean

        broken = direct.parent / load_blueprint_v2(direct).subblueprints[0].path
        child = load_blueprint_v2(broken)
        next(res for res in child.resources if res.resource_type == "template_image").value["path"] = str(
            tmp_path / "elsewhere.png",
        )
        save_blueprint_v2(child, broken)
        with pytest.raises(ValueError, match="CANONICAL_HIERARCHICAL_TEMPLATE_PATH_OUTSIDE_ROOT"):
            compile_blueprint_v2_to_runtime_plan(load_blueprint_v2(direct), default_registry(), source_path=direct)


@pytest.mark.parametrize(("params", "error"), [
    ({"repeat_count": 0}, "COMPOSED_REPEAT_COUNT_INVALID"),
    ({"repeat_count": 101}, "COMPOSED_REPEAT_COUNT_INVALID"),
    ({"repeat_count": True}, "COMPOSED_REPEAT_COUNT_INVALID"),
    ({"round_wait_ms": -1}, "COMPOSED_ROUND_WAIT_INVALID"),
    ({"round_wait_ms": 30_001}, "COMPOSED_ROUND_WAIT_INVALID"),
    ({"round_wait_ms": 10.5}, "COMPOSED_ROUND_WAIT_INVALID"),
])
def test_composed_round_bounds_before_authoring(tmp_path, params, error):
    target = tmp_path / "out.blueprint_v2.json"
    with pytest.raises(ValueError, match=error):
        prepare_composed_blueprint(target, [], "", None, **params)
    assert not target.exists()


def test_composed_recognition_recovery_stays_in_one_verified_run(reviewed_indicator_pair, tmp_path):
    pair = reviewed_indicator_pair
    desktop = pair.desktop
    target = pair.gateway.examples_root / "bounded_retry.blueprint_v2.json"
    save_composed_blueprint(
        target, pair.identities, "Bounded retry", pair.repository, repeat_count=2,
        step_recovery=[{}, {"max_retries": 2, "retry_wait_ms": 10}], max_recovery_attempts=1,
    )
    assert not guard_blueprint_file(target).issues
    pair.changed.clear()
    desktop.events.clear()
    pair.visibility.hide = lambda index: index == 1

    def settle(event):
        if event["event"] == "node_exit" and event["node_id"] == "step_2_retry_wait":
            pair.visibility.hide = lambda _index: False

    request = CanonicalApplicationRunRequest(
        target, execution_mode=APPLICATION_MODE_LIVE_AUTO, operator_confirmed_real_input=True,
    )
    outcome = pair.owner.execute(pair.owner.reserve(request), services=desktop.services(), execution_evidence_sink=settle)
    assert outcome.receipt.ok, (outcome.receipt.error, outcome.receipt.failure_provenance, outcome.result.trace[-12:])
    receipt, progress = outcome.receipt, outcome.receipt.task_progress
    assert receipt.semantic_verification["state"] == "VERIFIED"
    assert progress["completed_rounds"] == progress["verified_rounds"] == 2
    assert progress["recovery_attempts"] == progress["recovery_budget"] == 1
    assert progress["recovery_outcome"] == "verified_after_recovery"
    assert [entry["reason"] for entry in outcome.result.capability_invocation_results if not entry["ok"]] == [
        RECOVERY_MISS,
    ]
    assert {entry["run_id"] for entry in outcome.result.capability_invocation_results} == {outcome.run_id}
    assert outcome.result.visited.count("step_2_retry_wait") == 1
    assert [tuple(row[1:]) for row in desktop.events if row[0] == "move"] == pair.clicks * 2
    assert receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
    assert pair.owner.physical_hid_input_ownership.clean

    pair.changed.clear()
    desktop.events.clear()
    pair.visibility.hide = lambda index: index == 1
    exhausted = pair.owner.run(request, services=desktop.services())
    receipt, progress = exhausted.receipt, exhausted.receipt.task_progress
    assert not receipt.ok and receipt.error.startswith(RECOVERY_EXHAUSTED), receipt
    assert progress["recovery_attempts"] == progress["recovery_budget"] == 1
    assert progress["recovery_outcome"] == "budget_exhausted"
    assert progress["verified_rounds"] == 0 and receipt.semantic_verification["state"] != "VERIFIED"
    assert exhausted.result.visited.count("step_2_retry_wait") == 1
    assert [tuple(row[1:]) for row in desktop.events if row[0] == "move"] == pair.clicks[:1]
    assert receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
    assert pair.owner.physical_hid_input_ownership.clean
    companion = KoyoriCompanionService(
        KoyoriCompanionSettings(proactive_run_narration=True), base_dir=tmp_path / "recovery-narration",
    )
    try:
        facts = companion_run_event_facts(receipt.to_dict(), exhausted.result.recognition_health)
        companion.notify_workbench_event("run_failed", {"blueprint_name": "Bounded retry", **facts})
        snapshot = companion.snapshot()
        assert snapshot.emotion == "alert"
        assert "恢复预算耗尽" in snapshot.bubble_text and "已尝试恢复 1 / 1 次" in snapshot.bubble_text
        assert "停在第 1 轮" in snapshot.bubble_text and "已安全停住" in snapshot.bubble_text
    finally:
        companion.close()


def test_recovery_capability_and_hard_stops(reviewed_indicator_pair):
    pair = reviewed_indicator_pair
    desktop = pair.desktop
    helper, revision = pair.identities[0]
    options = {"max_retries": 1, "retry_wait_ms": 10, "recovery_capability_id": helper, "recovery_revision": revision}
    target = pair.gateway.examples_root / "approved_recovery.blueprint_v2.json"
    save_composed_blueprint(target, pair.identities, "Approved recovery", pair.repository,
                            step_recovery=[{}, options], max_recovery_attempts=1)
    project = load_blueprint_v2(target)
    helper_instance = next(instance for instance in project.subblueprint_instances if instance.instance_id == "recovery_2")
    child = target.parent / next(ref.path for ref in project.subblueprints if ref.id == helper_instance.definition_ref)
    assert child.read_bytes() == pair.paths[0].read_bytes()
    assert (child.parent / "replay_templates").is_dir()
    assert not guard_blueprint_file(target).issues

    def check_grant(_window):
        _grant, reason = load_active_external_computer_use_grant(pair.state_dir)
        return reason

    def run(event_callback):
        pair.changed.clear()
        desktop.events.clear()
        pair.visibility.hide = lambda index: index == 1
        ticket = pair.owner.reserve(CanonicalApplicationRunRequest(
            target, execution_mode=APPLICATION_MODE_LIVE_AUTO, operator_confirmed_real_input=True,
            player1_activity_takeover_enabled=True, desktop_handoff_window_check=check_grant,
        ))
        # Drive the recorded desktop at the synchronous execution boundary.
        # Workbench's best-effort observer can receive events after the next node.
        return pair.owner.execute(ticket, services=desktop.services(), execution_evidence_sink=event_callback)

    def recover(event):
        if event["event"] != "node_exit":
            return
        if event["node_id"] == "step_1/step_001_verify_effect":
            pair.changed.clear()  # The popup changes the indicator that the approved helper will restore.
        elif event["node_id"] == "recovery_2/step_001_verify_effect":
            pair.visibility.hide = lambda _index: False

    outcome = run(recover)
    assert outcome.receipt.ok and outcome.receipt.semantic_verification["state"] == "VERIFIED", outcome.receipt
    assert outcome.receipt.task_progress["recovery_outcome"] == "verified_after_recovery"
    assert [row["instance_path"] for row in outcome.result.capability_invocation_results] == [
        "step_1", "step_2", "recovery_2", "step_2",
    ]
    assert [tuple(row[1:]) for row in desktop.events if row[0] == "move"] == [pair.clicks[0], *pair.clicks]

    template = next((child.parent / "replay_templates").glob("*.png"))
    original = template.read_bytes()
    template.write_bytes(original + b"changed")
    try:
        assert any("COMPOSED_RECOVERY_DEPENDENCY_CLOSURE_INVALID" in issue.message
                   for issue in guard_blueprint_file(target).errors)
    finally:
        template.write_bytes(original)

    for interrupt, expected_state, expected_error in (
        (lambda: desktop.activity.emit_physical("mouse"), "cancelled", ""),
        (lambda: revoke_external_computer_use_grant(pair.state_dir), "failed", "EXTERNAL_COMPUTER_USE_GRANT_REVOKED"),
    ):
        interrupted = False

        def interrupt_after_miss(event):
            nonlocal interrupted
            if event["event"] == "node_exit" and event.get("outcome") == RECOVERY_PORT:
                interrupt()
                interrupted = True

        blocked = run(interrupt_after_miss)
        assert interrupted and not blocked.receipt.ok
        assert blocked.receipt.run_state == expected_state, blocked.receipt.error
        if expected_error:
            assert expected_error in blocked.receipt.error
        assert blocked.receipt.task_progress["recovery_attempts"] == 0
        assert "step_2_retry_wait" not in blocked.result.visited
        assert all(row["instance_path"] != "recovery_2" for row in blocked.result.capability_invocation_results)
        assert [tuple(row[1:]) for row in desktop.events if row[0] == "move"] == pair.clicks[:1]
        assert blocked.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
        assert pair.owner.physical_hid_input_ownership.clean

    save_external_computer_use_grant(pair.state_dir, create_external_computer_use_grant(
        window_rules=[{"process": "ApplicationFrameHost.exe"}], confirmed_real_input=True,
    ))

    def revoke_while_waiting(event):
        if event["event"] == "node_enter" and event["node_id"] == "step_2_retry_wait":
            revoke_external_computer_use_grant(pair.state_dir)

    revoked = run(revoke_while_waiting)
    assert revoked.receipt.task_progress["recovery_attempts"] == 1
    assert "EXTERNAL_COMPUTER_USE_GRANT_REVOKED" in revoked.receipt.error
    assert [row["instance_path"] for row in revoked.result.capability_invocation_results] == ["step_1", "step_2"]
    assert revoked.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
    assert pair.owner.physical_hid_input_ownership.clean


def test_home_composition_recovery_settings_follow_the_exact_step(reviewed_indicator_pair, app):
    pair = reviewed_indicator_pair
    dialog = ComposeCapabilitiesDialog(
        list(zip(pair.identities, ("First", "Second"))),
        pair.repository, None, pair.gateway.examples_root,
    )
    try:
        dialog.show()
        assert not dialog.recovery_settings.isVisible()
        dialog.add_button.click()
        dialog.candidates.setCurrentIndex(1)
        dialog.add_button.click()
        dialog.max_retries.setValue(2)
        dialog.step_repeat.setValue(2)
        dialog.step_wait.setValue(77)
        dialog.retry_wait_ms.setValue(777)
        dialog.recovery_capability.setCurrentIndex(1)
        dialog.recovery_budget.setValue(3)
        dialog.steps.setCurrentRow(0)
        assert dialog.step_repeat.value() == 1 and dialog.step_wait.value() == 0
        assert dialog.max_retries.value() == 0 and dialog.recovery_capability.currentIndex() == 0
        dialog.steps.setCurrentRow(1)
        assert dialog.max_retries.value() == 2 and dialog.recovery_capability.currentIndex() == 1
        dialog.up.click()
        dialog.save_button.click()
        assert dialog.saved_path and dialog.saved_path.is_file(), dialog.status.text()
        project = load_blueprint_v2(dialog.saved_path)
        assert project.settings[RECOVERY_BUDGET] == 3
        assert project.node_map()["step_wait_1"].params["seconds"] == .077
        assert project.node_map()["step_2_retry_limit"].params["max_cycles"] == 2
        assert project.node_map()["step_1_retry_limit"].params["max_cycles"] == 2
        assert project.node_map()["step_1_retry_wait"].params["seconds"] >= 0.777
        assert project.subblueprint_instances[0].instance_id == "step_1"
        assert any(instance.instance_id == "recovery_1" for instance in project.subblueprint_instances)
        assert not guard_blueprint_file(dialog.saved_path).issues
    finally:
        dialog.close()
