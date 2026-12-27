"""Shipped observation asset through real owners, with isolated pixel/OCR I/O.

These checks are not Windows Live OCR acceptance and never invoke a model.
"""
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QMessageBox

from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.blueprint_v2.validator import validate_blueprint_v2
from automation_studio.nodes.builtin import default_registry
from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
from automation_studio.koyori_project_context import ROLE_OBSERVATION_BLUEPRINT, load_project_context_store
from automation_studio.koyori_project_home import KoyoriProjectHomeStore
from automation_studio.resident_application_host import ResidentApplicationHost
from automation_studio.resident_environment_context import ResidentEnvironmentContext
from automation_studio.resident_context_ring import ResidentContextService
from automation_studio.resident_request_inbox import ResidentRequestInbox
from automation_studio.runtime_adapters import OCRBackendRegistry
from automation_studio.unified_perception import ObserverRuntimeRegistry
from automation_studio.services.window_service import RectInfo
from automation_studio.ui_qt.dialogs.runtime_resources_dialog import RuntimeResourcesDialog
from tests.test_wgc_requested_fresh_observation import sdk
from test_cend_observation_source_ux import configured_product
from tests.test_koyori_backend_bc3_ocr_unified_perception_adapter import _FakeOCRAdapter
from tests.test_runtime_resources_dialog import qt, isolated_product_data
from tests.test_s3_workbench_repair import _until
from tests.test_s4_grounded_action_preparation import setup

ROOT = Path(__file__).resolve().parents[1]
ASSET = ROOT / "examples/koyori_primary_window_wgc_ocr_observation.blueprint_v2.json"
BASE = ROOT / "examples/koyori_primary_window_wgc_context.blueprint_v2.json"


def test_shipped_readonly_asset_keeps_base_capture_resources_and_standard_edges():
    project, base = load_blueprint_v2(ASSET), load_blueprint_v2(BASE)
    result = validate_blueprint_v2(project, default_registry(), source_path=ASSET)
    assert not result.errors
    assert project.settings["real_input"] is False and project.settings["dry_run"] is True
    assert [r.to_dict() for r in project.resources[:2]] == [r.to_dict() for r in base.resources]
    assert all(n.spec.startswith(("core.", "resource.")) or n.spec == "orchestrator.scene_state_source" for n in project.nodes)
    assert {e.dst_port for e in project.edges if e.kind == "resource"} == {"capture_source", "capture_transport", "observer_profile"}
    observer = next(r for r in project.resources if r.resource_type == "observer_profile").value["observers"][0]
    assert observer["observer_type"] == "ocr_text"
    assert observer["params"]["backend_id"] == "rapidocr"
    assert observer["params"]["expected_text"] == "" and observer["params"]["match_mode"] == "non_empty"
    assert "mock_ok" not in observer["params"] and "mock_text" not in observer["params"]
    inspected = KoyoriDesktopShellController().inspect_saved_resource(source_blueprint_path=ASSET, role=ROLE_OBSERVATION_BLUEPRINT)
    assert inspected["standard_validation_ok"] and inspected["standard_compile_preview_ok"]
    assert inspected["observer_attached"] and inspected["declared_semantic_scene_paths"] == ["text.primary"]
    assert inspected["resource_graph_capture_parity"] and inspected["resource_graph_observer_parity"]


@pytest.mark.parametrize("size,text", [((1101, 666), "Open document for review"),
    ((1400, 800), "Menu ready for another task"), ((1101, 666), "")])
def test_normal_ui_applies_exact_asset_and_observer_text_reaches_brain_history(
    tmp_path, monkeypatch, qt, size, text,
):
    width, height = size
    adapter = _FakeOCRAdapter(text=text)
    observers = ObserverRuntimeRegistry(ocr_backend_registry=OCRBackendRegistry([adapter]))
    asset_bytes, base_bytes = ASSET.read_bytes(), BASE.read_bytes()
    with configured_product(tmp_path, 0, monkeypatch) as (bundle, unused_environment, unused_owner, controller, ops):
        authority, windows, server = bundle[4], bundle[5], bundle[2]
        windows.windows[0] = replace(windows.windows[0], rect=RectInfo(0, 0, width, height), client_rect=RectInfo(0, 0, width, height))
        authority.resolve_active(reason="isolated adjustable client dimensions")
        environment = ResidentEnvironmentContext(capture_window_service=windows,
            windows_capture_module=sdk(width=width,height=height)[0],
            observer_registry=observers, window_target_lease_provider=authority.resolve_role_lease,
            window_target_lease_validator=authority.validate_runtime_lease,
            window_target_snapshot_provider=authority.snapshot)
        host = ResidentApplicationHost(application_service=SimpleNamespace(application_safety_snapshot=lambda: {}),
            environment_context=environment, window_target_authority=authority,
            journal_path=tmp_path / "observation-journal.json", unresolved_work_path=tmp_path / "observation-unresolved.json")
        for name in ("configure_environment_observation", "environment_snapshot", "window_target_snapshot", "observe_environment_fresh_once", "observation_capture_policy"):
            setattr(server._host, name, getattr(host, name))
        dialog = RuntimeResourcesDialog(None, controller)
        (tmp_path / "brain").mkdir()
        brain, *_ = setup(tmp_path / "brain")
        brain._context_service = ResidentContextService(host, ResidentRequestInbox(host, project_root=tmp_path))
        monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
        try:
            assert controller.koyori_project_manifest_path is None
            assert environment.snapshot().observation_count == 0
            dialog.path.setText(str(ASSET))
            assert dialog.inspect()["declared_semantic_scene_paths"] == ["text.primary"]
            dialog.apply()
            assert environment.snapshot().source_blueprint_path == str(ASSET)
            assert environment.snapshot().observation_count == 0
            dialog.observe()
            _until(qt, lambda: dialog.observe_worker is None)
            scene = deepcopy(environment.snapshot().last_observation)
            assert adapter.recognize_count > 0 and scene["fresh"]
            frame = scene["perception"]["frame_manifest"]
            assert frame["backend_id"] == "wgc_window" and frame["captured_at_monotonic"] > 0
            assert scene["expires_at_ms"] - scene["observed_at_ms"] == 5000
            if text:
                assert scene["text"]["primary"]["value"] == text
                assert scene["text"]["primary"]["evidence_ids"]
                facts, _, _ = brain._proposal_context(include_scene=True, prepare_action=True)
                history = next(f for f in facts if f.ref == "resident.current-scene")
                assert history.payload["text"]["primary"]["value"] == text
                assert history.freshness == "STALE" and history.payload["historical_only"]
                assert history.expires_at_ms - history.observed_at_ms == 5000
                for name, value in history.payload["generations"].items():
                    assert value == frame[name]
            else:
                assert not scene.get("text", {}).get("primary", {}).get("value")
            assert environment.snapshot().last_observation == scene
            home = KoyoriProjectHomeStore(tmp_path / "home").create_project(tmp_path / "project", display_name="Optional OCR resource")
            controller.koyori_project_manifest_path = Path(home.manifest_path)
            before = environment.snapshot().to_dict()
            dialog.register()
            assert load_project_context_store(home.manifest_path).resolve_selection(ROLE_OBSERVATION_BLUEPRINT).resolved_path
            assert environment.snapshot().to_dict() == before
            assert ASSET.read_bytes() == asset_bytes and BASE.read_bytes() == base_bytes
            assert not bundle[-1].requests
        finally:
            brain.close()
            dialog.close()
            environment.close()
