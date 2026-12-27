from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QMessageBox, QPushButton, QTableWidget, QTabWidget

from automation_studio import gameplay_trial_workbench as surface
from automation_studio import semantic_observation_product_contract as semantic
from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
from automation_studio.koyori_project_asset_adoption import adopt_observation_blueprint
from automation_studio.koyori_project_home import KoyoriProjectHomeStore
from automation_studio.koyori_project_context import ROLE_OBSERVATION_BLUEPRINT, load_project_context_store
from automation_studio.project_editing_identity import assign_new_project_editing_identity
from automation_studio.resident_environment_context import ResidentEnvironmentContext
from automation_studio.scene_state_source import project_scene_state_age_validity
from automation_studio.project_observation_layer_stack import upsert_project_meter_observation_layer, inspect_project_observation_layer_stack


ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(params=(
    ("koyori_hd_graduation_panel_semantic_observation.blueprint_v2.json", "ui.panel.open", False),
    ("reactive_approved_model_resource_runtime_v4253.blueprint_v2.json", "facts.approved_model_signal", True),
))
def observation(request, tmp_path):
    filename, path, value = request.param
    home = KoyoriProjectHomeStore(tmp_path / "home")
    project = home.create_project(tmp_path / "project", display_name="Semantic inspection")
    source = Path(project.project_root) / "Observation" / "base.blueprint_v2.json"
    source.parent.mkdir()
    document = load_blueprint_v2(ROOT / "examples" / filename)
    original_sha = sha256((ROOT / "examples" / filename).read_bytes()).hexdigest()
    request.addfinalizer(lambda: _assert_original_unchanged(filename, original_sha))
    assign_new_project_editing_identity(document)
    save_blueprint_v2(document, source)
    adopt_observation_blueprint(project.manifest_path, source)
    scene = {"fresh": True, "frame_id": "inspection.frame", "observed_at_ms": 1000}
    current = scene
    parts = path.split(".")
    for part in parts[:-1]:
        current = current.setdefault(part, {})
    current[parts[-1]] = value
    identity = ResidentEnvironmentContext._capture_source_identity(source)
    environment = {
        "source_blueprint_path": str(source), "configured_mode": "ON_DEMAND",
        "configured_source_identity": identity, "last_observation_source_identity": deepcopy(identity),
        "last_observation": scene, "observation_count": 1,
    }
    return SimpleNamespace(home=home, project=project, source=source, path=path, value=value, environment=environment)


def _assert_original_unchanged(filename, fingerprint):
    assert sha256((ROOT / "examples" / filename).read_bytes()).hexdigest() == fingerprint


def test_inspection_reads_normal_saved_source_and_published_fact_without_execution(observation):
    env = observation
    before = {p: p.read_bytes() for p in Path(env.project.project_root).rglob("*") if p.is_file()}
    result = semantic.inspect_semantic_observation_facts(env.source, environment=env.environment, required_scene_paths=(env.path,))
    row = next(item for item in result["rows"] if item["scene_path"] == env.path)
    assert row["declared"] and row["required_by_goal"]
    assert row["value_available"] and row["value"] is env.value
    assert row["status"] == "LAST_OBSERVED"
    assert result["observation_triggered"] is False and result["goal_success_authority"] is False
    assert result["capture_materialized"] is False and result["runner_authority"] is False
    assert before == {p: p.read_bytes() for p in Path(env.project.project_root).rglob("*") if p.is_file()}

def test_passive_projection_refresh_follows_published_snapshot_without_new_authority(observation) -> None:
    projection = semantic.inspect_semantic_observation_facts(
        observation.source,
        environment=observation.environment,
        required_scene_paths=(observation.path,),
    )
    environment = deepcopy(observation.environment)
    current = environment["last_observation"]
    parts = observation.path.split(".")
    for part in parts[:-1]:
        current = current[part]
    next_value = not bool(observation.value)
    current[parts[-1]] = next_value
    environment["last_observation"]["frame_id"] = "inspection.frame.2"
    environment["last_observation"]["observed_at_ms"] = 2000
    refreshed = semantic.refresh_semantic_observation_projection(projection, environment)
    row = next(item for item in refreshed["rows"] if item["scene_path"] == observation.path)
    assert row["value"] is next_value
    assert row["status"] == "LAST_OBSERVED"
    assert refreshed["frame_id"] == "inspection.frame.2"
    assert refreshed["observed_at_ms"] == 2000
    assert refreshed["observation_triggered"] is False
    assert refreshed["capture_materialized"] is False
    assert refreshed["model_runtime_materialized"] is False
    assert refreshed["runner_authority"] is False
    assert refreshed["input_authority"] is False
    assert refreshed["goal_success_authority"] is False

    mismatched = deepcopy(environment)
    mismatched["configured_source_identity"]["sha256"] = "sha256:" + "0" * 64
    rejected = semantic.refresh_semantic_observation_projection(projection, mismatched)
    rejected_row = next(item for item in rejected["rows"] if item["scene_path"] == observation.path)
    assert rejected["source_status"] == "CONFIGURATION_MISMATCH"
    assert rejected_row["value_available"] is False


def test_scene_state_age_validity_expires_without_mutating_published_scene() -> None:
    scene = {"fresh": True, "frame_id": "f1", "observed_at_ms": 1_000}
    current = project_scene_state_age_validity(scene, now_ms=5_000, max_age_ms=5_000)
    assert current.status == "CURRENT"
    assert current.is_current is True
    assert current.age_ms == 4_000

    expired = project_scene_state_age_validity(scene, now_ms=6_001, max_age_ms=5_000)
    assert expired.status == "STALE"
    assert expired.is_current is False
    assert expired.age_ms == 5_001
    assert scene == {"fresh": True, "frame_id": "f1", "observed_at_ms": 1_000}


def test_scene_state_age_validity_prefers_producer_expires_at_ms() -> None:
    scene = {
        "fresh": True,
        "frame_id": "f-expiry",
        "observed_at_ms": 10_000,
        "expires_at_ms": 11_000,
    }
    current = project_scene_state_age_validity(scene, now_ms=10_900, max_age_ms=5_000)
    assert current.status == "CURRENT"
    assert current.max_age_ms == 1_000
    assert current.reason == "scene_expires_at_not_exceeded"

    expired = project_scene_state_age_validity(scene, now_ms=11_001, max_age_ms=5_000)
    assert expired.status == "STALE"
    assert expired.max_age_ms == 1_000
    assert expired.reason == "scene_expires_at_exceeded"


def test_semantic_inspection_marks_old_resident_snapshot_stale_and_withholds_authoring_value(observation) -> None:
    environment = deepcopy(observation.environment)
    environment["low_frequency_interval_ms"] = 1_000
    projection = semantic.inspect_semantic_observation_facts(
        observation.source,
        environment=environment,
        required_scene_paths=(observation.path,),
        now_ms=7_000,
    )
    row = next(item for item in projection["rows"] if item["scene_path"] == observation.path)
    assert projection["freshness_state"] == "STALE"
    assert projection["scene_age_ms"] == 6_000
    assert projection["freshness_max_age_ms"] == 5_000
    assert row["status"] == "STALE"
    assert row["value_available"] is True
    assert row["value"] is observation.value
    assert row["authoring_value_available"] is False
    assert row["authoring_value"] is None


def test_semantic_predicate_preview_rejects_age_stale_scene_even_if_producer_fresh_bit_is_true() -> None:
    preview = semantic.project_semantic_predicate_preview(
        {"fresh": True, "observed_at_ms": 1_000, "facts": {"target": True}},
        {"scene_path": "facts.target", "operator": "truthy", "expected": None},
        role="precondition",
        now_ms=7_000,
        max_age_ms=5_000,
    )
    assert preview["status"] == "STALE"
    assert preview["fresh"] is False
    assert preview["satisfied"] is None
    assert preview["freshness_state"] == "STALE"


def test_semantic_fact_human_labels_keep_paths_as_authority_only() -> None:
    assert surface.semantic_fact_human_label("measurements.hp_ratio") == "Meter · hp_ratio"
    assert surface.semantic_fact_human_label("measurements.hp_ratio.value") == "Meter · hp_ratio"
    assert semantic.semantic_authoring_scene_path("measurements.hp_ratio") == "measurements.hp_ratio.value"
    assert semantic.semantic_authoring_scene_path("measurements.hp_ratio.value") == "measurements.hp_ratio.value"
    assert (
        surface.semantic_fact_human_label("observations.template_merchant.matched")
        == "Template · merchant · 是否出现"
    )
    assert (
        surface.semantic_fact_human_label("observations.yolo_training_target.matched")
        == "检测 · training_target · 是否识别"
    )
    assert surface.semantic_fact_human_label("facts.panel.open") == "事实 · panel.open"
    assert surface.semantic_fact_human_label("ui.panel.open") == "界面 · panel.open"
    assert surface.semantic_fact_human_label("navigation.target_id") == "navigation.target_id"


def test_semantic_predicate_preview_reuses_shared_predicate_language_without_authority() -> None:
    preview = semantic.project_semantic_predicate_preview(
        {"fresh": True, "frame_id": "frame.preview", "observed_at_ms": 42, "meter": {"value": 7}},
        {"scene_path": "meter.value", "operator": "gte", "expected": 5},
        role="precondition",
    )
    assert preview["status"] == "SATISFIED"
    assert preview["actual"] == 7
    assert preview["satisfied"] is True
    assert preview["fresh"] is True
    assert preview["verification_authority"] is False
    assert preview["goal_success_authority"] is False
    assert preview["runner_authority"] is False
    assert preview["input_authority"] is False


def test_semantic_transition_effect_preview_is_baseline_only_and_not_effect_success() -> None:
    preview = semantic.project_semantic_predicate_preview(
        {"fresh": True, "frame_id": "frame.baseline", "meter": {"value": 7}},
        {"scene_path": "meter.value", "operator": "delta_lt", "expected": 0},
        role="effect",
    )
    assert preview["status"] == "BASELINE_READY"
    assert preview["actual"] == 7
    assert preview["transition"] is True
    assert preview["satisfied"] is None
    with pytest.raises(ValueError, match="PRECONDITION_TRANSITION_UNSUPPORTED"):
        semantic.project_semantic_predicate_preview(
            {"fresh": True, "meter": {"value": 7}},
            {"scene_path": "meter.value", "operator": "delta_lt", "expected": 0},
            role="precondition",
        )


def test_semantic_predicate_preview_fails_closed_on_nonfresh_or_missing_fact() -> None:
    stale = semantic.project_semantic_predicate_preview(
        {"fresh": False, "meter": {"value": 7}},
        {"scene_path": "meter.value", "operator": "eq", "expected": 7},
        role="precondition",
    )
    assert stale["status"] == "NOT_FRESH" and stale["satisfied"] is None
    missing = semantic.project_semantic_predicate_preview(
        {"fresh": True},
        {"scene_path": "meter.value", "operator": "eq", "expected": 7},
        role="effect",
    )
    assert missing["status"] == "MISSING"
    assert missing["path_found"] is False
    assert missing["satisfied"] is None



@pytest.mark.parametrize("change,status,available", (
    ("missing", "MISSING", False), ("none", "LAST_OBSERVED", True),
    ("stale", "STALE", True), ("unknown-freshness", "FRESHNESS_UNKNOWN", True),
    ("no-record", "NO_OBSERVATION", False), ("unconfigured", "UNCONFIGURED", False),
    ("different-path", "CONFIGURATION_MISMATCH", False),
    ("different-sha", "CONFIGURATION_MISMATCH", False),
    ("configured-schema-missing", "CONFIGURATION_MISMATCH", False),
    ("observed-schema-missing", "OBSERVATION_IDENTITY_UNKNOWN", False),
    ("unknown-source", "OBSERVATION_IDENTITY_UNKNOWN", False),
    ("old-source", "OBSERVATION_SOURCE_MISMATCH", False),
))
def test_missing_false_null_stale_and_unknown_sources_are_not_conflated(observation, change, status, available):
    env = deepcopy(observation.environment)
    if change in {"missing", "none"}:
        container = env["last_observation"]
        for part in observation.path.split(".")[:-1]:
            container = container[part]
        if change == "missing":
            container.pop(observation.path.split(".")[-1])
        else:
            container[observation.path.split(".")[-1]] = None
    elif change == "stale":
        env["last_observation"]["fresh"] = False
    elif change == "unknown-freshness":
        env["last_observation"].pop("fresh")
    elif change == "no-record":
        env["last_observation"] = {}
    elif change == "unconfigured":
        env["configured_source_identity"] = {}
    elif change == "different-path":
        env["source_blueprint_path"] = "another.blueprint_v2.json"
    elif change == "different-sha":
        env["configured_source_identity"]["sha256"] = "sha256:" + "0" * 64
    elif change == "configured-schema-missing":
        env["configured_source_identity"].pop("schema")
    elif change == "observed-schema-missing":
        env["last_observation_source_identity"].pop("schema")
    elif change == "unknown-source":
        env["last_observation_source_identity"] = {}
    else:
        env["last_observation_source_identity"]["sha256"] = "sha256:" + "0" * 64
    original = deepcopy(env)
    result = semantic.inspect_semantic_observation_facts(observation.source, environment=env)
    row = next(item for item in result["rows"] if item["scene_path"] == observation.path)
    assert row["status"] == status and row["value_available"] is available
    assert env == original
    assert result["goal_success_authority"] is False
    if not available:
        assert row["value"] is None
    if change == "none":
        assert row["value"] is None


def test_goal_required_undeclared_fact_remains_missing_without_semantic_guess(observation):
    result = semantic.inspect_semantic_observation_facts(
        observation.source, environment=observation.environment, required_scene_paths=("arbitrary.missing.contract",),
    )
    row = next(item for item in result["rows"] if item["scene_path"] == "arbitrary.missing.contract")
    assert not row["declared"] and row["required_by_goal"]
    assert row["status"] == "MISSING" and not row["value_available"]


def test_real_layer_contract_is_composed_and_old_layer_snapshot_not_reused(observation):
    result = upsert_project_meter_observation_layer(
        observation.project.manifest_path, base_observation_path=observation.source, measurement_key="inspection_measurement",
        target_rgb=[32, 32, 32], tolerance=12, sample_region={"x": 1, "y": 1, "width": 8, "height": 8},
    )
    stack = inspect_project_observation_layer_stack(observation.project.manifest_path, base_observation_path=observation.source)
    layers = stack["layer_paths"]
    environment = deepcopy(observation.environment)
    identity = ResidentEnvironmentContext._capture_source_identity(observation.source, layers)
    environment["configured_source_identity"] = identity
    environment["last_observation_source_identity"] = deepcopy(identity)
    environment["last_observation"]["measurements"] = {"inspection_measurement": {"value": 0.4}}
    required = "measurements.inspection_measurement.value"
    projection = semantic.inspect_semantic_observation_facts(
        observation.source, observation_layer_paths=layers, environment=environment, required_scene_paths=(required,),
    )
    row = next(item for item in projection["rows"] if item["scene_path"] == required)
    assert row["declared"] and row["required_by_goal"] and row["value"] == 0.4
    declared_meter = next(
        item
        for item in projection["rows"]
        if item["scene_path"] == "measurements.inspection_measurement"
    )
    assert declared_meter["authoring_scene_path"] == required
    assert declared_meter["authoring_value_available"] is True
    assert declared_meter["authoring_value"] == 0.4
    numeric_preview = semantic.project_semantic_predicate_preview(
        environment["last_observation"],
        {"scene_path": declared_meter["authoring_scene_path"], "operator": "gte", "expected": 0.3},
        role="precondition",
    )
    assert numeric_preview["status"] == "SATISFIED"
    assert numeric_preview["actual"] == 0.4
    assert "meter_inspection_measurement" in projection["source_contract"]["observer_ids"]
    environment["last_observation_source_identity"] = observation.environment["last_observation_source_identity"]
    old = semantic.inspect_semantic_observation_facts(observation.source, observation_layer_paths=layers, environment=environment)
    assert old["source_status"] == "OBSERVATION_SOURCE_MISMATCH"
    assert all(not item["value_available"] for item in old["rows"])
    # Current layer declarations cannot be paired with a previously configured stack.
    stale = semantic.inspect_semantic_observation_facts(observation.source, observation_layer_paths=layers, environment=observation.environment)
    assert stale["source_status"] == "CONFIGURATION_MISMATCH"
    assert result["kind"] == "meter_observation_layer"
    assert result["runtime_authority"] is False
    assert result["base_blueprint_mutated"] is False


def test_changed_saved_blueprint_during_compile_rejects_mixed_inspection(observation, monkeypatch):
    inspect = semantic.inspect_semantic_observation_blueprint

    def changing(*args, **kwargs):
        contract = inspect(*args, **kwargs)
        document = load_blueprint_v2(observation.source)
        document.name += " changed"
        save_blueprint_v2(document, observation.source)
        return contract

    monkeypatch.setattr(semantic, "inspect_semantic_observation_blueprint", changing)
    with pytest.raises(ValueError, match="SOURCE_CHANGED_DURING_INSPECTION"):
        semantic.inspect_semantic_observation_facts(observation.source, environment=observation.environment)


@pytest.fixture
def window(observation, monkeypatch, request, tmp_path):
    app = QApplication.instance() or QApplication([])
    controller = KoyoriDesktopShellController(project_root=tmp_path, state_dir=tmp_path / "resident")
    controller.activate_koyori_project(observation.project.manifest_path)
    requests, errors = [], []

    def request_result(operation, *args, **kwargs):
        requests.append(operation)
        if operation == "environment_snapshot":
            return deepcopy(observation.environment)
        return {}

    monkeypatch.setattr(controller, "_request_result", request_result)
    monkeypatch.setattr(QTimer, "singleShot", lambda *args: None)
    for name in ("warning", "critical"):
        monkeypatch.setattr(QMessageBox, name, lambda _parent, title, message: errors.append((title, message)))
    dialog = surface.open_gameplay_trial_workbench(None, controller)
    for timer in dialog.findChildren(QTimer):
        timer.stop()

    def close():
        dialog._facts_refresh_lifetime.close()
        dialog._layout_refresh_lifetime.close()
        dialog.close()
        dialog.deleteLater()
        app.processEvents()

    request.addfinalizer(close)
    requests.clear()
    return SimpleNamespace(dialog=dialog, controller=controller, requests=requests, errors=errors)


def test_normal_gameplay_has_readonly_semantic_fact_entry(window, observation):
    tabs = next((tab for tab in window.dialog.findChildren(QTabWidget)
                 if any(tab.tabText(i) == "观察事实" for i in range(tab.count()))), None)
    assert tabs is not None
    button = window.dialog.findChild(QPushButton, "semanticFactsRefresh")
    assert button is not None
    button.click()
    table = window.dialog.findChild(QTableWidget, "semanticFactsTable")
    assert table is not None and table.rowCount() > 0
    rows = {table.item(row, 0).text(): row for row in range(table.rowCount())}
    row = rows[observation.path]
    assert table.item(row, 2).text() == ("true" if observation.value else "false")
    assert table.item(row, 3).text() == "最近观测"
    assert window.requests == ["environment_snapshot"]
    assert window.errors == []


def _refresh(window):
    window.dialog.findChild(QPushButton, "semanticFactsRefresh").click()
    return window.dialog.findChild(QTableWidget, "semanticFactsTable")


@pytest.mark.parametrize("same_source", [True, False])
def test_failed_fresh_preview_shows_only_current_source_diagnostic(window, observation, monkeypatch, same_source):
    environment = deepcopy(observation.environment)
    environment["last_observation"] = {}
    environment["last_error"] = "MODEL_RUNTIME_ARTIFACT_NOT_FOUND: missing model"
    if not same_source:
        environment["source_blueprint_path"] = str(observation.source.with_name("other.blueprint_v2.json"))
    requests = []

    def request_result(operation, *args, **kwargs):
        requests.append(operation)
        if operation == "environment_snapshot":
            return deepcopy(environment)
        if operation == "observe_fresh_once":
            return {"ok": False, "reason": "OBSERVATION_CYCLE_FAILED"}
        return window.controller_result(operation, *args, **kwargs)

    monkeypatch.setattr(window.controller, "_request_result", request_result)
    window.dialog.findChild(QPushButton, "semanticFactsFreshPreview").click()
    status = window.dialog.findChild(QLabel, "semanticFactsStatus").text()
    assert "OBSERVATION_CYCLE_FAILED" in status
    assert ("MODEL_RUNTIME_ARTIFACT_NOT_FOUND" in status) is same_source
    assert window.dialog.findChild(QTableWidget, "semanticFactsTable").rowCount() == 0
    assert requests.count("observe_fresh_once") == 1
    assert not any("run" in request or "verify" in request for request in requests)


def test_fresh_preview_uses_one_resident_observation_and_never_requests_input(window, observation, monkeypatch):
    environment = deepcopy(observation.environment)
    requests: list[str] = []

    def request_result(operation, *args, **kwargs):
        requests.append(operation)
        if operation == "environment_snapshot":
            return deepcopy(environment)
        if operation == "observe_fresh_once":
            environment["observation_count"] = int(environment.get("observation_count", 0)) + 1
            environment["last_observation"] = deepcopy(observation.environment["last_observation"])
            return {
                "ok": True,
                "reason": "OBSERVATION_FRESH_CYCLE_OK",
                "source_blueprint_path": str(observation.source),
                "observed_at_ms": 1001,
                "scene_state": deepcopy(environment["last_observation"]),
            }
        raise AssertionError(f"unexpected resident operation: {operation}")

    monkeypatch.setattr(window.controller, "_request_result", request_result)
    button = window.dialog.findChild(QPushButton, "semanticFactsFreshPreview")
    assert button is not None
    button.click()
    table = window.dialog.findChild(QTableWidget, "semanticFactsTable")
    assert table is not None and table.rowCount() > 0
    assert requests == ["environment_snapshot", "observe_fresh_once", "environment_snapshot"]
    assert "已获取新观察" in window.dialog.findChild(QLabel, "semanticFactsStatus").text()
    assert not any(
        name in requests
        for name in (
            "submit_saved_blueprint",
            "gameplay_skill_verify",
            "practice_session_start",
            "canonical_product_run",
        )
    )


@pytest.mark.parametrize("change", ("missing", "drift", "different-owner", "cleared-owner", "bad-snapshot"))
def test_failed_inspection_clears_old_values_and_never_changes_selection_or_requests_input(window, observation, change, monkeypatch):
    table = _refresh(window)
    assert table.rowCount() > 0
    store = load_project_context_store(observation.project.manifest_path)
    before = (store.path.read_bytes(), store.asset_index_store.path.read_bytes())
    window.requests.clear()
    if change == "missing":
        observation.source.unlink()
    elif change == "drift":
        doc = load_blueprint_v2(observation.source)
        doc.name += " changed"
        save_blueprint_v2(doc, observation.source)
    elif change == "different-owner":
        other = observation.home.create_project(Path(observation.project.project_root).parent / "other", display_name="Other")
        window.controller.activate_koyori_project(other.manifest_path)
    elif change == "cleared-owner":
        window.controller.koyori_project_manifest_path = None
    else:
        monkeypatch.setattr(window.controller, "environment_snapshot", lambda: (_ for _ in ()).throw(ValueError("offline")))
    _refresh(window)
    assert table.rowCount() == 0
    assert "无法检查" in window.dialog.findChild(QLabel, "semanticFactsStatus").text()
    assert before == (store.path.read_bytes(), store.asset_index_store.path.read_bytes())
    assert window.requests == []


def test_context_revision_change_during_compile_rejects_rendering(window, observation, monkeypatch):
    _refresh(window)
    inspect = surface.inspect_semantic_observation_facts
    store = load_project_context_store(observation.project.manifest_path)

    def changing(*args, **kwargs):
        result = inspect(*args, **kwargs)
        state = store.load()
        store.set_selection(ROLE_OBSERVATION_BLUEPRINT, state.selections[ROLE_OBSERVATION_BLUEPRINT], expected_revision=state.context_revision)
        return result

    monkeypatch.setattr(surface, "inspect_semantic_observation_facts", changing)
    assert _refresh(window).rowCount() == 0
    assert "CHANGED_DURING_INSPECTION" in window.dialog.findChild(QLabel, "semanticFactsStatus").text()


def test_poll_refresh_auto_follows_published_semantic_snapshot_without_compile_or_observe(window, observation, monkeypatch):
    _refresh(window)
    table = window.dialog.findChild(QTableWidget, "semanticFactsTable")
    rows = {table.item(row, 0).text(): row for row in range(table.rowCount())}
    row_index = rows[observation.path]
    before = table.item(row_index, 2).text()

    current = observation.environment["last_observation"]
    parts = observation.path.split(".")
    for part in parts[:-1]:
        current = current[part]
    next_value = not bool(observation.value)
    current[parts[-1]] = next_value
    observation.environment["last_observation"]["frame_id"] = "inspection.auto.follow"
    observation.environment["last_observation"]["observed_at_ms"] = 2500

    monkeypatch.setattr(surface, "inspect_semantic_observation_facts", lambda *a, **k: pytest.fail("No compile on poll"))
    window.requests.clear()
    window.dialog._v490_poll_timer.timeout.emit()

    after = table.item(row_index, 2).text()
    assert after != before
    assert after == ("true" if next_value else "false")
    status = window.dialog.findChild(QLabel, "semanticFactsStatus").text()
    assert "自动跟随已发布记录" in status
    assert "inspection.auto.follow" in status
    assert "environment_snapshot" in window.requests
    assert not any(name in window.requests for name in ("observe_once", "configure_environment", "practice_session_start"))


def test_poll_marks_old_resident_snapshot_stale_without_requesting_observation(window, observation, monkeypatch):
    observation.environment["low_frequency_interval_ms"] = 1_000
    observation.environment["last_observation"]["observed_at_ms"] = 1_000
    monkeypatch.setattr(surface.time, "monotonic", lambda: 7.0)
    table = _refresh(window)
    rows = {table.item(row, 0).text(): row for row in range(table.rowCount())}
    row = rows[observation.path]
    assert table.item(row, 3).text() == "旧记录"
    assert table.item(row, 2).text() == ("true" if observation.value else "false")
    status = window.dialog.findChild(QLabel, "semanticFactsStatus").text()
    assert "age=6000ms/5000ms" in status
    window.requests.clear()
    window.dialog._v490_poll_timer.timeout.emit()
    assert table.item(row, 3).text() == "旧记录"
    assert "environment_snapshot" in window.requests
    assert not any(name in window.requests for name in ("observe_once", "configure_environment", "practice_session_start"))


def test_normal_goal_picker_marks_required_fact_without_executing_goal(window, observation, monkeypatch):
    profile = {
        "profile_id": "inspection.pp1", "profile_revision": 1, "enabled": True,
        "capability_ids": ["inspection.capability"], "allowed_side_effect_policies": ["SEND_INPUT"],
    }
    catalog = {
        "available": True,
        "matches": [{"entry": {
            "entry_key": "inspection.entry", "capability_id": "inspection.capability",
            "display_name": "Verified inspection effect", "side_effect_policy": "SEND_INPUT",
            "intent_family": "gameplay", "intent_signature": {"allowed_goal_intents": ["attack"]},
            "effect_signature": {"kind": "verified_scene_state_transition", "scene_path": observation.path,
                                 "operator": "eq", "expected": observation.value},
            "applicability": {"composition_family": "gameplay_interaction", "allowed_goal_intents": ["attack"]},
        }}],
        "eligibility": {"items": [{"entry_key": "inspection.entry", "selectable_for_pp1": True}]},
    }
    monkeypatch.setattr(window.controller, "practice_permission_profiles", lambda: [profile])
    monkeypatch.setattr(window.controller, "learned_capability_catalog", lambda **kwargs: deepcopy(catalog))
    monkeypatch.setattr(QDialog, "exec", lambda self: QDialog.DialogCode.Accepted)
    window.dialog.findChild(QPushButton, "gameplayRefreshPermissions").click()
    next(button for button in window.dialog.findChildren(QPushButton) if button.text() == "+ 添加目标").click()
    window.requests.clear()
    table = _refresh(window)
    row = next(row for row in range(table.rowCount()) if table.item(row, 0).text() == observation.path)
    assert table.item(row, 1).text() == "已声明 · Goal"
    assert window.errors == []
    assert window.requests == ["environment_snapshot"]


def test_real_qt_inspection_layout_renders_at_desktop_and_small_window(window, observation, tmp_path, request):
    _refresh(window)
    tabs = next(tab for tab in window.dialog.findChildren(QTabWidget)
                if any(tab.tabText(i) == "观察事实" for i in range(tab.count())))
    tabs.setCurrentIndex(next(i for i in range(tabs.count()) if tabs.tabText(i) == "观察事实"))
    window.dialog.show()
    app = QApplication.instance()
    original_font = app.font()
    font_path = Path("C:/Windows/Fonts/msyh.ttc")
    if font_path.exists():
        font_id = QFontDatabase.addApplicationFont(str(font_path))
        families = QFontDatabase.applicationFontFamilies(font_id)
        if families:
            app.setFont(QFont(families[0], 9))
            request.addfinalizer(lambda: app.setFont(original_font))
            request.addfinalizer(lambda: QFontDatabase.removeApplicationFont(font_id))
    for width, height in ((1540, 940), (1100, 760)):
        window.dialog.resize(width, height)
        app.processEvents()
        table = window.dialog.findChild(QTableWidget, "semanticFactsTable")
        button = window.dialog.findChild(QPushButton, "semanticFactsRefresh")
        assert table.isVisible() and button.isVisible()
        assert table.viewport().width() > 100 and table.viewport().height() > 150
        assert table.horizontalScrollBar().maximum() == 0
        assert not table.geometry().intersects(button.geometry())
        assert window.dialog.grab().save(str(tmp_path / f"semantic_inspection_{width}.png"))
