"""Ordinary Qt scope operations over actual configuration/Project owners.

Window/capture dependencies are isolated; these are not Windows Live results.
"""
from hashlib import sha256
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton

from automation_studio.koyori_project_context import load_project_context_store, ROLE_OBSERVATION_BLUEPRINT
from automation_studio.koyori_project_home import KoyoriProjectHomeStore
from automation_studio.ui_qt.dialogs.runtime_resources_dialog import RuntimeResourcesDialog
from test_cend_observation_source_ux import configured_product, service
from tests.test_s1_strategy_memory_product_loop import isolated_product_data


@pytest.fixture
def qt(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.mark.parametrize("index", [0, 1])
def test_independent_project_and_resident_operations_are_separate(tmp_path, monkeypatch, qt, index):
    prompts = []

    def confirm(_parent, _title, text, *_buttons):
        prompts.append(text)
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "question", confirm)
    with configured_product(tmp_path, index, monkeypatch) as (bundle, env, owner, controller, ops):
        warnings = []
        monkeypatch.setattr(QMessageBox, "warning", lambda *a: warnings.append(a[-1]))
        original = env.snapshot().to_dict()
        authored = service(tmp_path).author_meter_observation_profile(provider_id="mss_window_client",
            measurement_key="signal", target_rgb=[255, 0, 0], tolerance=20,
            sample_region={"x": 0, "y": 0, "width": 16, "height": 16})
        path = Path(authored["blueprint_path"])
        saved_bytes = path.read_bytes()
        dialog = RuntimeResourcesDialog(None, controller)
        try:
            assert "未选择项目" in dialog.project_status.toPlainText()
            assert not dialog.project_register.isEnabled()
            assert env.snapshot().configuration_revision == original["configuration_revision"]
            dialog.path.setText(str(path))
            inspection = dialog.inspect()
            assert inspection["observer_attached"] and inspection["standard_compile_preview_ok"]
            dialog.findChild(QPushButton, "ApplySavedObservation").click()
            assert not warnings
            assert Path(env.snapshot().source_blueprint_path) == path.resolve()
            assert env.snapshot().observation_count == 0

            home = KoyoriProjectHomeStore(tmp_path / "project-home")
            project = home.create_project(tmp_path / "project", display_name="Independent context")
            controller.koyori_project_manifest_path = Path(project.manifest_path)
            before = env.snapshot().to_dict()
            dialog.refresh()
            project_readback = dialog.project_status.toPlainText()
            short_id = project.project_id.removeprefix("kproj_")[:8]
            assert f"Project：Independent context · {short_id}" in project_readback
            assert "全局 Resident 当前绑定窗口" in project_readback
            assert "当前 Project 已登记的 WindowTarget：未登记" in project_readback
            dialog.findChild(QPushButton, "RegisterProjectResource").click()
            assert f"Independent context（{short_id}）" in prompts[-1]
            assert not warnings
            store = load_project_context_store(project.manifest_path)
            assert store.resolve_selection(ROLE_OBSERVATION_BLUEPRINT).resolved_path
            assert env.snapshot().to_dict() == before
            count = len(store.asset_index_store.load().index.assets)
            dialog.register()
            assert len(store.asset_index_store.load().index.assets) == count
            dialog.select_project()
            assert Path(dialog.path.text()) == path.resolve()
            assert env.snapshot().to_dict() == before
            dialog.resize(960, 760)
            dialog.show()
            qt.processEvents()
            assert dialog.grab().save(str(tmp_path / "runtime-resources-project.png"))
            dialog.tabs.setCurrentIndex(0)
            assert dialog.grab().save(str(tmp_path / "runtime-resources-resident.png"))
            dialog.tabs.setCurrentIndex(2)
            assert dialog.grab().save(str(tmp_path / "runtime-resources-independent.png"))
            controller.koyori_project_manifest_path = None
            dialog.refresh()
            assert env.snapshot().to_dict() == before
            assert path.read_bytes() == saved_bytes
            assert not bundle[6] and not bundle[-1].requests
        finally:
            dialog.close()


def test_project_layers_survive_declined_replacement(tmp_path, monkeypatch, qt):
    from automation_studio.project_observation_layer_stack import upsert_project_meter_observation_layer
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    with configured_product(tmp_path, 0, monkeypatch) as (bundle, env, owner, controller, ops):
        project = KoyoriProjectHomeStore(tmp_path / "home").create_project(tmp_path / "project", display_name="Layers")
        controller.koyori_project_manifest_path = Path(project.manifest_path)
        authored = service(tmp_path).author_meter_observation_profile(provider_id="wgc_window", measurement_key="base",
            target_rgb=[1, 2, 3], tolerance=20, sample_region={"x": 0, "y": 0, "width": 8, "height": 8})
        dialog = RuntimeResourcesDialog(None, controller)
        try:
            dialog.path.setText(authored["blueprint_path"])
            dialog.register()
            upsert_project_meter_observation_layer(project.manifest_path, base_observation_path=authored["blueprint_path"],
                measurement_key="signal", target_rgb=[1, 2, 3], tolerance=20,
                sample_region={"x": 0, "y": 0, "width": 8, "height": 8})
            dialog.select_project()
            assert len(dialog.selected_layers) == 1
            dialog.apply()
            assert len(env.snapshot().observation_layer_paths) == 1
            assert "1（以下均启用）" in dialog.runtime_status.toPlainText()
            before = env.snapshot().to_dict()
            dialog.selected_layers = []
            monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.No)
            dialog.apply()
            assert env.snapshot().to_dict() == before
        finally:
            dialog.close()


@pytest.mark.parametrize("index,text", [(0, "Document ready"), (1, "Menu ready")])
def test_applied_ocr_observer_reaches_resident_and_brain_history_without_retiming(tmp_path, monkeypatch, qt, index, text):
    from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
    from automation_studio.runtime_adapters import OCRBackendRegistry
    from automation_studio.unified_perception import ObserverRuntimeRegistry
    from tests.test_koyori_backend_bc3_ocr_unified_perception_adapter import _FakeOCRAdapter, _profile_payload
    from tests.test_s4_grounded_action_preparation import setup
    adapter = _FakeOCRAdapter(text=text)
    registry = ObserverRuntimeRegistry(ocr_backend_registry=OCRBackendRegistry([adapter]))
    with configured_product(tmp_path, index, monkeypatch, observer_registry=registry) as (bundle, env, owner, controller, ops):
        source = service(tmp_path).author_meter_observation_profile(provider_id="wgc_window", measurement_key="seed",
            target_rgb=[1, 2, 3], tolerance=20, sample_region={"x": 0, "y": 0, "width": 8, "height": 8})
        path = Path(source["blueprint_path"])
        project = load_blueprint_v2(path)
        profile = _profile_payload()
        profile["observers"][0]["params"]["expected_text"] = text
        next(r for r in project.resources if r.resource_type == "observer_profile").value.update(profile)
        save_blueprint_v2(project, path)
        bundle[2]._host.observe_environment_fresh_once = owner.observe_environment_fresh_once
        dialog = RuntimeResourcesDialog(None, controller)
        (tmp_path / "brain").mkdir()
        brain, context, *_ = setup(tmp_path / "brain", scenario="document")
        try:
            dialog.path.setText(str(path))
            monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
            dialog.apply()
            dialog.observe()
            from tests.test_s3_workbench_repair import _until
            _until(qt, lambda: dialog.observe_worker is None)
            observed = env.snapshot().last_observation
            scene = observed
            assert "text" in scene, (scene, dialog.details.toPlainText())
            assert adapter.recognize_count > 0 and scene["text"]["primary"]["value"] == text
            original = context.current
            def context_readback(**kwargs):
                value = original(**kwargs)
                value["sample"]["observation"] = observed
                value["sample"]["environment"] = env.snapshot().to_dict()
                return value
            context.current = context_readback
            facts, _, _ = brain._proposal_context(include_scene=True, prepare_action=True)
            fact = next(f for f in facts if f.ref == "resident.current-scene")
            assert fact.payload["text"]["primary"]["value"] == text
            assert fact.payload["historical_only"] is True and fact.freshness == "STALE"
            assert scene["expires_at_ms"] > scene["observed_at_ms"]
            assert observed == env.snapshot().last_observation
            assert not bundle[-1].requests
        finally:
            brain.close()
            dialog.close()


@pytest.mark.parametrize("index", [0, 1])
def test_full_replacement_requires_confirmation_and_capture_shortcut_cannot_erase_semantics(tmp_path, monkeypatch, qt, index):
    with configured_product(tmp_path, index, monkeypatch) as (bundle, env, owner, controller, ops):
        authored = service(tmp_path).author_meter_observation_profile(provider_id="wgc_window",
            measurement_key="signal", target_rgb=[1, 2, 3], tolerance=20,
            sample_region={"x": 0, "y": 0, "width": 8, "height": 8})
        owner.configure_environment_observation(source_blueprint_path=authored["blueprint_path"], mode="ON_DEMAND")
        current = controller.observation_source_status(force_refresh=True)
        with pytest.raises(RuntimeError, match="SEMANTIC_REPLACEMENT_CONFIRMATION_REQUIRED"):
            controller.apply_observation_source(provider_id="mss_window_client", source_kind="window_client",
                expected_configuration_revision=current["configuration_revision"], expected_window_lease=current["window_target"]["runtime_lease"])
        capture = service(tmp_path).author_observation_profile(provider_id="mss_window_client")
        dialog = RuntimeResourcesDialog(None, controller)
        try:
            dialog.path.setText(capture["blueprint_path"])
            before = env.snapshot().to_dict()
            confirmations = []
            monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: confirmations.append(a[2]) or QMessageBox.StandardButton.No)
            dialog.apply()
            assert "ObserverProfile" in confirmations[0] and "capture-only" in confirmations[0]
            assert env.snapshot().to_dict() == before
            monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
            dialog.apply()
            assert env.snapshot().configuration_revision == before["configuration_revision"] + 1
            assert not dialog.inspect_path(env.snapshot().source_blueprint_path, ROLE_OBSERVATION_BLUEPRINT)["observer_attached"]
            assert not bundle[6] and not bundle[-1].requests
        finally:
            dialog.close()


def test_disconnected_resident_does_not_block_independent_compile_or_editor(tmp_path, monkeypatch, qt):
    from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
    from automation_studio.koyori_project_context import ROLE_GAMEPLAY_BLUEPRINT
    controller = KoyoriDesktopShellController(project_root=tmp_path, state_dir=tmp_path / "state")
    monkeypatch.setattr(controller, "_request_result", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("OFFLINE")))
    opened = []
    monkeypatch.setattr(controller, "launch_blueprint_studio", opened.append)
    path = Path(__file__).resolve().parents[1] / "examples/s3_failure_repair/parse_integer.blueprint_v2.json"
    before = sha256(path.read_bytes()).hexdigest()
    dialog = RuntimeResourcesDialog(None, controller)
    try:
        assert "回读不可用" in dialog.runtime_status.toPlainText()
        dialog.role.setCurrentIndex(dialog.role.findData(ROLE_GAMEPLAY_BLUEPRINT))
        dialog.path.setText(str(path))
        assert dialog.inspect()["standard_compile_ok"]
        dialog.edit()
        assert opened == [str(path)]
        assert sha256(path.read_bytes()).hexdigest() == before
    finally:
        dialog.close()


def test_independent_saved_blueprint_runs_canonical_without_project(tmp_path, isolated_product_data):
    from automation_studio.canonical_application_run_service import CanonicalApplicationRunRequest, CanonicalApplicationRunService
    path = Path(__file__).resolve().parents[1] / "examples/s3_failure_repair/parse_integer.blueprint_v2.json"
    application = CanonicalApplicationRunService(journal_path=tmp_path / "task-journal.json")
    try:
        outcome = application.run(CanonicalApplicationRunRequest(path))
        assert outcome.receipt.run_state == "failed"
        assert "DATA_PARSE_INVALID" in str(outcome.result)
        assert not outcome.result.input_results
        assert outcome.receipt.to_dict()["terminal_cleanup_receipt"]["cleanup_complete"]
    finally:
        application.close_task_journal()


@pytest.mark.parametrize("index", [0, 1])
@pytest.mark.parametrize("choice", ["accept", "cancel", "invalid", "revision-change", "target-change"])
def test_old_resident_file_is_visible_and_does_not_gate_strict_new_resource_replacement(
    tmp_path, monkeypatch, qt, index, choice,
):
    from automation_studio.blueprint_v2 import load_blueprint_v2
    from automation_studio.gameplay_io_profiles import GameplayIOProfileError
    from automation_studio.koyori_project_context import ROLE_GAMEPLAY_BLUEPRINT
    from automation_studio import resident_local_control as control

    root = Path(__file__).resolve().parents[1]
    old = root / "examples/koyori_resident_virtual_desktop_context.blueprint_v2.json"
    original_bytes = old.read_bytes()
    document = load_blueprint_v2(old)
    # Exact shipped structure: a CaptureSource node/resource exists, but only
    # CaptureTransport has a resource edge into SceneStateSource.
    assert any(n.spec == "resource.capture_source" for n in document.nodes)
    assert not any(e.kind == "resource" and e.dst_port == "capture_source" for e in document.edges)

    with configured_product(tmp_path, index, monkeypatch) as (bundle, env, owner, controller, ops):
        owner.configure_environment_observation(source_blueprint_path=str(old), mode="ON_DEMAND")
        current = controller.observation_source_status(force_refresh=True)
        assert current["capture_policy"]["provider_id"] == "mss_virtual_desktop"
        assert current["capture_policy_error"] == ""
        assert current["window_target"]["status"] == "BOUND_RESOLVED"
        with pytest.raises(GameplayIOProfileError, match="CAPTURE_SOURCE_RESOURCE_EDGE_REQUIRED"):
            controller.inspect_saved_resource(source_blueprint_path=old, role=ROLE_OBSERVATION_BLUEPRINT)

        project = KoyoriProjectHomeStore(tmp_path / "home").create_project(tmp_path / "project", display_name="Existing associations")
        controller.koyori_project_manifest_path = Path(project.manifest_path)
        store = load_project_context_store(project.manifest_path)
        project_files = [Path(project.manifest_path), store.path, store.asset_index_store.path]
        authored = service(tmp_path).author_meter_observation_profile(provider_id="wgc_window",
            measurement_key="replacement", target_rgb=[1, 2, 3], tolerance=20,
            sample_region={"x": 0, "y": 0, "width": 8, "height": 8})
        new = Path(authored["blueprint_path"])
        new_bytes = new.read_bytes()
        if index == 1:
            from automation_studio.koyori_project_asset_adoption import adopt_observation_blueprint
            adopt_observation_blueprint(project.manifest_path, new)
        project_before = {p: p.read_bytes() for p in project_files}
        selected_before = dict(store.load().selections)
        warnings, confirmations = [], []
        monkeypatch.setattr(QMessageBox, "warning", lambda *a: warnings.append(a[-1]))
        dialog = RuntimeResourcesDialog(None, controller)
        try:
            displayed = dialog.runtime_status.toPlainText()
            assert "BOUND_RESOLVED" in displayed and "mss_virtual_desktop / virtual_desktop" in displayed
            assert str(old) in displayed and "ON_DEMAND" in displayed
            assert f"配置版本 {current['configuration_revision']}" in displayed
            assert "应用中观察层：0" in displayed and "次数 0" in displayed
            assert "Resident 回读不可用" not in displayed
            assert "不兼容（未通过 Gameplay 资源检查）" in displayed
            assert "CAPTURE_SOURCE_RESOURCE_EDGE_REQUIRED" in displayed
            assert "基础 ObserverProfile：未确认" in displayed
            assert "Gameplay 资源检查通过" not in displayed
            assert dialog.resident["source_blueprint_path"] == str(old)
            before = env.snapshot().to_dict()
            dialog.path.setText(str(old if choice == "invalid" else new))
            ops.clear()

            def confirm(*args, **kwargs):
                confirmations.append(args[2])
                if choice == "revision-change":
                    owner.configure_environment_observation(source_blueprint_path=str(old), mode="ON_DEMAND")
                elif choice == "target-change":
                    bundle[4].unbind()
                return QMessageBox.StandardButton.No if choice == "cancel" else QMessageBox.StandardButton.Yes

            monkeypatch.setattr(QMessageBox, "question", confirm)
            dialog.findChild(QPushButton, "ApplySavedObservation").click()
            if choice == "accept":
                assert not warnings
                assert Path(env.snapshot().source_blueprint_path) == new.resolve()
                assert env.snapshot().configuration_revision == before["configuration_revision"] + 1
                assert "Gameplay 资源检查通过" in dialog.runtime_status.toPlainText()
                assert "不兼容（未通过" not in dialog.runtime_status.toPlainText()
                assert controller.observation_source_status(force_refresh=True)["capture_policy"]["provider_id"] == "wgc_window"
            else:
                assert env.snapshot().source_blueprint_path == str(old)
                assert bool(warnings) == (choice != "cancel")
                if choice in {"cancel", "invalid"}:
                    assert env.snapshot().to_dict() == before
                    assert not any(op == control.CONTROL_CONFIGURE_OBSERVATION for op, _ in ops)
            if choice == "invalid":
                assert not confirmations
            else:
                assert "原 ObserverProfile：未确认" in confirmations[0]
                assert "CAPTURE_SOURCE_RESOURCE_EDGE_REQUIRED" in confirmations[0]
                assert str(new) in confirmations[0] and "原 Layers：[]" in confirmations[0]
            assert {p: p.read_bytes() for p in project_files} == project_before
            assert dict(store.load().selections) == selected_before
            assert old.read_bytes() == original_bytes and new.read_bytes() == new_bytes
            assert env.snapshot().observation_count == 0
            assert not bundle[6] and not bundle[-1].requests
            assert not any(op == control.CONTROL_SUBMIT_SAVED_BLUEPRINT for op, _ in ops)
        finally:
            dialog.close()
