from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest

from automation_studio.body_proprioception import project_body_proprioception
from automation_studio.canonical_application_run_service import CanonicalApplicationRunRequest, CanonicalApplicationRunService
from automation_studio.desktop_actuation_product import DesktopActuationProductRuntime
from automation_studio.input_ownership import InputOwnership
from automation_studio.resident_application_host import ResidentApplicationHost
from automation_studio.resident_environment_context import ResidentEnvironmentContext
from automation_studio.resident_product_process import ResidentProductProcess


ROOT = Path(__file__).resolve().parents[1]


def forbidden(*args, **kwargs):
    raise AssertionError("read triggered an execution/mutation authority")


@pytest.fixture(params=["ON_DEMAND", "LOW_FREQUENCY"])
def sources(request):
    identity = {"schema": "resident_observation_source_identity_v0_1", "sha256": "sha256:one",
                "source_blueprint_path": "observation.blueprint_v2.json", "byte_size": 12}
    target = {"status": "BOUND_RESOLVED", "active_profile_id": "target:a", "binding_generation": 2,
              "window_generation": 3, "runtime_lease": {"lease_id": "lease:a", "runtime_hwnd": 123,
              "runtime_pid": 456, "resolved_at_ms": 10000}}
    env = {"configured_mode": request.param, "effective_mode": request.param, "closed": False,
           "source_blueprint_path": identity["source_blueprint_path"], "observation_generation": 8,
           "configured_source_identity": identity, "last_observation_source_identity": deepcopy(identity),
           "last_observation": {"fresh": True, "observed_at_ms": 1000, "expires_at_ms": 1800,
                                "perception": {"observer_activation": {"enabled": True,
                                               "active_observer_ids": ["observer:one"], "active_model_resource_ids": ["model:one"]}}},
           "last_observation_lineage": {"observation_context_generation": 8,
                                        "product_window_target_authority_consumed": True,
                                        "product_window_target_profile_id": "target:a",
                                        "product_binding_generation": 2, "product_window_generation": 3,
                                        "product_window_target_lease_id": "lease:a"}}
    return {"host": {"host_epoch": "epoch:one", "state": "IDLE"}, "target": target, "environment": env,
            "input_state": {"active_run_ids": [], "quarantined": False, "actuation": {}},
            "permission": {"state_revision": 4, "profiles": [{"profile_id": "pp:one", "enabled": True,
                                            "target_profile_id": "target:a", "budget": {"max_actions": 1}}]},
            "device": {"state": "UNKNOWN", "fresh": False, "health_generation": 6,
                       "reason_codes": ["HEALTH_SENSOR_STALE"], "risk_coverage": {"cpu_temperature": "UNSUPPORTED"}}}


def project(sources, **kw):
    return project_body_proprioception(**sources, now_ms=12000, monotonic_ms=1200, **kw)


def test_projection_distinguishes_all_axes_and_clock_basis_without_mutation(sources):
    original = deepcopy(sources)
    body = project(sources)
    rows = body["capabilities"]
    assert rows["observation"]["configured"] is True
    assert rows["observation"]["currently_valid"] is True
    assert rows["observation"]["authorized"] is None
    assert rows["input"]["authorized"] is False
    assert rows["input"]["occupied"] is False
    assert rows["output_transport"]["configured"] is None
    assert rows["output_transport"]["unavailable_reason"] == "NO_ACTIVE_RUN_TRANSPORT"
    assert rows["input"]["facts"]["logical_clean"] is None
    assert rows["practice_permission"]["configured"] is True
    assert rows["practice_permission"]["authorized"] is False
    assert rows["device_health"]["currently_valid"] is False
    assert rows["device_health"]["facts"]["risk_coverage"]["cpu_temperature"] == "UNSUPPORTED"
    assert rows["observation"]["freshness"]["clock_basis"] == "observed_at_ms_monotonic"
    assert rows["device_health"]["freshness"]["clock_basis"] == "unix_ms"
    assert rows["window_target"]["facts"]["lease_id"] == "lease:a"
    assert "runtime_hwnd" not in rows["window_target"]["facts"]
    assert "source_blueprint_path" not in rows["observation"]["facts"]["source_identity"]
    assert sources == original
    body["capabilities"]["practice_permission"]["facts"]["profiles"][0]["enabled"] = False
    assert sources == original


@pytest.mark.parametrize("case", ["stale", "generation", "target", "source", "disabled", "model", "missing_time", "closed"])
def test_unavailable_observation_never_becomes_valid_from_enabled_or_old_true(sources, case):
    env = sources["environment"]
    if case == "stale": env["last_observation"]["expires_at_ms"] = 1100
    if case == "generation": env["observation_generation"] += 1
    if case == "target": sources["target"]["window_generation"] += 1
    if case == "source": env["configured_source_identity"]["sha256"] = "sha256:changed"
    if case == "disabled": env["effective_mode"] = "DISABLED"
    if case == "model": env["last_error"] = "MODEL_RUNTIME_ADMISSION_REQUIRED"
    if case == "missing_time": env["last_observation"].pop("observed_at_ms"); env["last_observation"].pop("expires_at_ms")
    if case == "closed": env["closed"] = True
    row = project(sources)["capabilities"]["observation"]
    assert row["configured"] is True
    assert row["currently_valid"] is False
    assert row["unavailable_reason"]


def test_cached_lease_and_frame_probe_do_not_imply_semantics_or_new_permission(sources):
    sources["environment"]["last_observation_lineage"] = {}
    sources["environment"]["last_observation"]["perception"] = {}
    rows = project(sources)["capabilities"]
    assert rows["window_target"]["currently_valid"] is None
    assert rows["window_target"]["unavailable_reason"] == "CACHED_LEASE_REQUIRES_RUNTIME_REVALIDATION"
    assert rows["observation"]["facts"]["semantic_activation_enabled"] is None
    assert rows["observation"]["facts"]["active_observer_ids"] == []


def test_fresh_frame_probe_does_not_advertise_active_semantic_observers(sources):
    scene = sources["environment"]["last_observation"]
    scene["observation_mode"] = "frame_probe_only"
    scene["perception"]["observer_activation"] = {"enabled": False, "active_observer_ids": []}
    row = project(sources)["capabilities"]["observation"]
    assert row["currently_valid"] is True
    assert row["facts"]["semantic_activation_enabled"] is False
    assert row["unavailable_reason"] == "SEMANTIC_OBSERVERS_INACTIVE"


def test_occupied_and_release_uncertain_are_independent_of_logical_clean(sources):
    inputs = sources["input_state"]
    inputs.update(active_run_ids=["run:a"], run_id="run:a", execution_mode="approved_real_input")
    inputs["actuation"] = {"bindings": [{"backend_id": "targeted_win32_message"}],
                            "ownership": [{"logical_clean": True}], "logical_clean": True,
                            "release_uncertain": True}
    row = project(sources)["capabilities"]["input"]
    assert row["occupied"] is True
    assert row["facts"]["logical_clean"] is True
    assert row["facts"]["release_uncertain"] is True
    assert row["currently_valid"] is False
    assert row["authorized"] is False
    assert row["facts"]["terminal_input_release_confirmed"] is None
    inputs.update(quarantined=True, reason="TERMINAL_INPUT_RELEASE_UNCONFIRMED",
                  cleanup_receipt={"terminal_input_release_confirmed": False})
    row = project(sources)["capabilities"]["input"]
    assert row["currently_valid"] is False
    assert row["authorized"] is False
    assert row["facts"]["terminal_input_release_confirmed"] is False


@pytest.mark.parametrize("expired", [False, True])
def test_reading_exact_run_grant_is_not_final_admission(sources, expired):
    inputs = sources["input_state"]
    inputs.update(active_run_ids=["run:a"], run_id="run:a")
    inputs["actuation"] = {"bindings": [{"backend_id": "bound_foreground_sendinput_scancode"}],
        "authorizations": [{"authorization_id": "auth:a", "issued_at_ms": 10000,
                            "expires_at_ms": 11000 if expired else 14000}]}
    row = project(sources)["capabilities"]["output_transport"]
    assert row["authorized"] is (not expired)
    assert row["currently_valid"] is None
    assert row["unavailable_reason"] == (
        "RUNTIME_AUTHORIZATION_EXPIRED_OR_CLOSED" if expired else "RUNTIME_FINAL_ADMISSION_REQUIRED"
    )


def test_coherence_drift_and_source_errors_do_not_report_healthy(sources):
    body = project(sources, coherent=False)
    assert all(row["currently_valid"] is None for row in body["capabilities"].values())
    sources["device"] = {"read_error": "sensor missing"}
    row = project(sources)["capabilities"]["device_health"]
    assert row["configured"] is None
    assert row["unavailable_reason"] == "sensor missing"


def test_existing_actuation_owner_reads_both_ledgers_without_release_or_trace_writes():
    physical, targeted = InputOwnership(), InputOwnership()
    targeted.key_down("other", "left")
    atomic = SimpleNamespace(ownership=targeted, terminal_input_release_confirmed=False, authorization=None)
    runtime = DesktopActuationProductRuntime(atomic_runtime=atomic, physical_hid_ownership=physical,
                                             exact_window_ownerships={"lease:a": targeted})
    before = (physical.trace_dicts(), targeted.trace_dicts())
    fact = runtime.proprioception_snapshot()
    assert fact["logical_clean"] is False
    assert fact["release_uncertain"] is True
    assert fact["terminal_input_release_confirmed"] is None
    assert fact["ownership"][1]["owner"] == "other"
    assert before == (physical.trace_dicts(), targeted.trace_dicts())


def test_owner_peeks_never_reconcile_or_expire_reservations(tmp_path, monkeypatch):
    service = CanonicalApplicationRunService()
    env = ResidentEnvironmentContext()
    monkeypatch.setattr(env, "_sync_window_target_lineage", forbidden)
    target = SimpleNamespace(snapshot=lambda: SimpleNamespace(to_dict=lambda: {"status": "UNBOUND"}))
    host = object.__new__(ResidentApplicationHost)
    import threading
    host._lock = threading.RLock()
    host._host_epoch, host._state, host._active_run_id = "epoch:a", "IDLE", ""
    host._window_target_authority, host._environment_context, host._application_service = target, env, service
    monkeypatch.setattr(service, "_expire_abandoned_reservations_locked", forbidden)
    data = host.peek_body_sources()
    assert data["input_state"]["active_run_ids"] == []
    assert data["environment"]["observation_count"] == 0
    monkeypatch.undo()
    env.close()


def test_canonical_run_removes_read_callback_even_after_runner_failure(monkeypatch, tmp_path):
    import automation_studio.canonical_application_run_service as application
    service = CanonicalApplicationRunService(process_admission=SimpleNamespace(acquire=lambda: SimpleNamespace(release=lambda: None)))
    ticket = service.reserve(CanonicalApplicationRunRequest(project_path=ROOT / "examples" / "blueprint_v2_demo.json",
                                                            requested_run_id="body-run", execution_mode="dry_run"))
    seen = []
    def run(request, **kwargs):
        kwargs["services"].actuation_snapshot_observer(lambda: {"logical_clean": True})
        seen.append(service.peek_body_input_state())
        raise RuntimeError("isolated runner failure")
    monkeypatch.setattr(application, "run_canonical_product", run)
    with pytest.raises(RuntimeError, match="isolated runner failure"):
        service.execute(ticket)
    assert seen[0]["actuation"]["logical_clean"] is True
    assert service.peek_body_input_state()["actuation"] == {}
    assert service.peek_body_input_state()["active_run_ids"] == []


def test_process_and_brain_use_same_read_only_projection(sources, monkeypatch, tmp_path):
    from test_v4_447_0_minimal_living_body_package import _Harness
    process = ResidentProductProcess(state_dir=tmp_path)
    host_sources = {key: value for key, value in sources.items() if key not in {"permission", "device"}}
    process._host = SimpleNamespace(peek_body_sources=lambda: deepcopy(host_sources), health=forbidden,
                                   observe_environment_fresh_once=forbidden, resolve_window_target_lease=forbidden)
    process._practice_permission_service = SimpleNamespace(list_profiles=lambda: deepcopy(sources["permission"]),
                                                          evaluate=forbidden, upsert_profile=forbidden)
    process._device_health_service = SimpleNamespace(brain_projection=lambda: deepcopy(sources["device"]), sample_if_due=forbidden)
    monkeypatch.setattr("automation_studio.resident_product_process.time.monotonic", lambda: 1.2)
    process._now_ms = lambda: 12000
    expected = process.body_proprioception_snapshot()
    harness = _Harness()
    harness.body._body_proprioception_supplier = process.body_proprioception_snapshot
    harness.body._host_health_supplier = forbidden
    harness.body._visual_health_supplier = forbidden
    result = harness.run("resident.body.health.snapshot", summary="body proprioception")
    assert result.ok, result
    assert result.output["proprioception"] == expected
    assert not list(tmp_path.iterdir())


def test_typed_control_and_controller_forward_same_zero_argument_read(tmp_path):
    from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
    from automation_studio.resident_local_control import (CONTROL_BODY_PROPRIOCEPTION,
        RESIDENT_LOCAL_CONTROL_READ_ONLY_OPERATIONS, ResidentLocalControlServer)
    expected = {"schema": "body_proprioception_snapshot_v0_1", "read_only": True}
    server = ResidentLocalControlServer(host=SimpleNamespace(), inbox=SimpleNamespace(), state_dir=tmp_path,
        request_process_stop=forbidden, started_at_ms=12000,
        body_proprioception_provider=lambda: expected)
    assert CONTROL_BODY_PROPRIOCEPTION in RESIDENT_LOCAL_CONTROL_READ_ONLY_OPERATIONS
    assert server._dispatch(CONTROL_BODY_PROPRIOCEPTION, {}) == expected
    with pytest.raises(ValueError): server._dispatch(CONTROL_BODY_PROPRIOCEPTION, {"refresh": True})
    controller = KoyoriDesktopShellController(project_root=ROOT, state_dir=tmp_path)
    calls = []
    controller._request_result = lambda op, payload: calls.append((op, payload)) or expected
    assert controller.body_proprioception() == expected
    assert calls == [(CONTROL_BODY_PROPRIOCEPTION, {})]


def test_authenticated_control_read_remains_read_only_during_shutdown(tmp_path):
    from automation_studio.resident_local_control import (
        CONTROL_BODY_PROPRIOCEPTION, ResidentLocalControlClient, ResidentLocalControlServer,
    )
    reads = []
    def read():
        reads.append(1)
        return {"read_only": True, "capabilities": {}}
    server = ResidentLocalControlServer(host=SimpleNamespace(), inbox=SimpleNamespace(), state_dir=tmp_path,
        request_process_stop=forbidden, started_at_ms=12000, body_proprioception_provider=read)
    server.start()
    try:
        client = ResidentLocalControlClient(tmp_path)
        assert client.request(CONTROL_BODY_PROPRIOCEPTION)["result"]["read_only"] is True
        server.begin_shutdown()
        assert client.request(CONTROL_BODY_PROPRIOCEPTION)["ok"] is True
        assert len(reads) == 2
        assert client.request(CONTROL_BODY_PROPRIOCEPTION, {"capture": True})["ok"] is False
        assert len(reads) == 2
    finally:
        server.close()


def test_process_fences_target_change_during_read(sources, tmp_path):
    process = ResidentProductProcess(state_dir=tmp_path)
    snapshots = [{key: deepcopy(value) for key, value in sources.items() if key not in {"permission", "device"}}]
    snapshots.append(deepcopy(snapshots[0]))
    snapshots[1]["target"]["window_generation"] += 1
    process._host = SimpleNamespace(peek_body_sources=lambda: snapshots.pop(0))
    process._practice_permission_service = SimpleNamespace(list_profiles=lambda: sources["permission"])
    process._device_health_service = SimpleNamespace(brain_projection=lambda: sources["device"])
    body = process.body_proprioception_snapshot()
    assert body["coherent"] is False
    assert all(row["currently_valid"] is None for row in body["capabilities"].values())
    assert not list(tmp_path.iterdir())


def test_real_health_and_permission_owners_read_without_sampling_or_grant(tmp_path, monkeypatch):
    from automation_studio.device_health_body import DeviceHealthBodyService
    from automation_studio.practice_permission import PracticePermissionRepository, PracticePermissionService
    sensor = SimpleNamespace(provider_id="isolated", sample=forbidden)
    health = DeviceHealthBodyService(providers=[sensor], now_ms=lambda: 12000)
    permission = PracticePermissionService(PracticePermissionRepository(tmp_path / "permission.json"),
        window_target_snapshot_provider=forbidden, window_target_reresolve=forbidden)
    profile = permission.upsert_profile({
        "profile_id": "pp:existing", "display_name": "Existing policy", "target_profile_id": "target:a",
        "target_profile_revision": 1, "capability_ids": ["skill:existing"],
        "allowed_side_effect_policies": ["SEND_INPUT"],
        "budget": {"max_session_duration_ms": 1000, "max_actions": 1, "max_failures": 0},
    }, expected_profile_revision=0)
    before = {item.name: item.read_bytes() for item in tmp_path.iterdir()}
    monkeypatch.setattr(permission, "evaluate", forbidden)
    monkeypatch.setattr(permission, "upsert_profile", forbidden)
    assert permission.list_profiles()["profiles"][0]["profile_id"] == profile.profile_id
    assert health.brain_projection()["fresh"] is False
    assert before == {item.name: item.read_bytes() for item in tmp_path.iterdir()}


def test_canonical_success_exposes_only_live_owner_and_never_retains_callback(tmp_path, monkeypatch):
    from automation_studio.blueprint_v2 import BlueprintV2Node, BlueprintV2Project, save_blueprint_v2
    from automation_studio.services.input_service import InputService
    path = tmp_path / "key.blueprint_v2.json"
    save_blueprint_v2(BlueprintV2Project(name="body", entry_node="key", nodes=[
        BlueprintV2Node(id="key", spec="input.key_press", params={"key": "x"}),
    ]), path)
    service = CanonicalApplicationRunService()
    execute, reads = InputService.execute, []
    def checked_execute(owner, request):
        assert request.backend == "dry_run"
        reads.append(service.peek_body_input_state())
        return execute(owner, request)
    monkeypatch.setattr(InputService, "execute", checked_execute)
    outcome = service.run(CanonicalApplicationRunRequest(project_path=path, execution_mode="dry_run"))
    assert outcome.receipt.ok and outcome.unique_runner
    assert reads[0]["run_id"] == outcome.run_id
    assert reads[0]["actuation"]["read_only"] is True
    assert service.peek_body_input_state()["actuation"] == {}
    assert service.peek_body_input_state()["active_run_ids"] == []


def test_qt_read_projection_and_failed_refresh_clear_old_truth(sources, monkeypatch):
    from PySide6.QtWidgets import QApplication
    from automation_studio.ui_qt.body_proprioception_dialog import BodyProprioceptionDialog
    app = QApplication.instance() or QApplication([])
    state = [project(sources)]
    calls = []
    def read():
        calls.append(1)
        if isinstance(state[0], Exception): raise state[0]
        return state[0]
    dialog = BodyProprioceptionDialog(read)
    assert len(calls) == 1
    assert dialog.table.rowCount() == 6
    assert dialog.table.item(1, 3).text() == "是"
    assert dialog.table.item(1, 4).text() == "未知"
    assert dialog.table.item(1, 7).text() == "200 ms / 8"
    assert dialog.table.item(4, 7).text() == "未知 / 4"
    dialog.refresh_button.click()
    assert len(calls) == 2
    state[0] = RuntimeError("Resident offline")
    dialog.refresh_button.click()
    assert dialog.table.rowCount() == 0
    assert dialog.details.toPlainText() == ""
    assert "Resident offline" in dialog.status.text()
    dialog.close()
    app.processEvents()
