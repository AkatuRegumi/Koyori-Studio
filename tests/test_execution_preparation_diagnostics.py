"""Formal owners and low-frequency lifetime; recorded sensors, no native input.

These tests establish diagnostic fidelity, not Windows timing or AP1 acceptance.
"""
from collections import deque
import json
import os
from types import SimpleNamespace

import pytest

from automation_studio import activity_ledger as ledger_module
from automation_studio.background_work_diagnostics import background_work
from automation_studio.canonical_application_run_service import CanonicalApplicationRunService
from automation_studio.resident_application_host import ResidentApplicationHost
from automation_studio.resident_environment_context import ResidentEnvironmentContext
from automation_studio.resident_local_control import _jsonable
from automation_studio.resident_request_inbox import ResidentRequestInbox, ResidentRunSavedBlueprintRequest
from tools.practice_execution_latency_audit import collect_once, project_report, write_wait
from tools.v482_p2s9_resident_observation_yield_single_capture import _ObservationFactory

REGRESSION_META = {"tiers": ("focused",), "area": "execution_preparation_diagnostics",
    "serial": True, "parallel_safe": False, "writes": ("tmp_path",)}


@pytest.fixture
def enabled(monkeypatch):
    for key, value in {"enabled": True, "_deadline": None, "_session_dir": None,
            "_records": {}, "_events": deque(maxlen=2048), "_facts": deque(maxlen=4096),
            "_event_count": 0, "_fact_count": 0}.items():
        monkeypatch.setattr(background_work, key, value)


def seed_ledger(service, count=639):
    state = ledger_module._empty_state()
    previous = ""
    flags = {"projection_only", "business_truth_authority", "chain_of_thought_persisted",
        "strategy_memory_authority", "user_memory_authority", "runtime_plan_authority",
        "runner_authority", "input_authority", "automatic_resume_authority"}
    for n in range(1, count + 1):
        row = ledger_module.ActivityRecord(n, ledger_module.activity_record_id(f"synthetic:{n}"),
            f"synthetic:{n}", ledger_module.EVENT_OBSERVATION_COMMITTED, n,
            f"observation:synthetic-{n}", "", "", (), ("blueprint:sha256:" + "a" * 64,),
            "LOW_FREQUENCY", ledger_module.AUTHORITY_READONLY_OBSERVATION, previous, "").to_dict()
        row["record_hash"] = ledger_module._record_hash({k: v for k, v in row.items() if k not in flags})
        previous = row["record_hash"]
        state["records"].append(row)
    state["revision"] = count
    state["state_hash"] = ledger_module._state_hash(state)
    service.repository._atomic_write_unlocked(state)


@pytest.mark.parametrize("scenario", ["workspace", "household"])
def test_single_wait_profiles_real_owners_with_low_frequency_and_durable_ledger(tmp_path, enabled, record_property, scenario):
    source = tmp_path / f"{scenario}.blueprint_v2.json"
    write_wait(source)
    env = ResidentEnvironmentContext(session_factory=_ObservationFactory())
    env.configure(mode="LOW_FREQUENCY", source_blueprint_path=source, low_frequency_interval_ms=1000)
    assert env._await_low_frequency_session_ready()
    ledger = ledger_module.ActivityLedgerService(tmp_path / "ledger")
    seed_ledger(ledger)
    app = CanonicalApplicationRunService()
    host = ResidentApplicationHost(application_service=app, environment_context=env,
        journal_path=tmp_path / "journal.json", unresolved_work_path=tmp_path / "unresolved.json",
        activity_ledger_service=ledger)
    inbox = ResidentRequestInbox(host, project_root=tmp_path)
    class Controller:
        def status(self):
            return SimpleNamespace(connected=True, process_id=os.getpid(), started_at_ms=100)
        def _request_result(self, operation, payload):
            if operation == "background_work_diagnostics": return background_work.snapshot()
            assert operation == "health"
            return {"host": host.health().to_dict(), "practice_session": {}}
        def environment_snapshot(self): return env.snapshot().to_dict()
        def submit_saved_blueprint(self, *, project_path, approved_real_input, request_id):
            assert approved_real_input is False
            from automation_studio.blueprint_v2 import load_blueprint_v2
            assert [n.spec for n in load_blueprint_v2(project_path).nodes] == ["core.wait"]
            return inbox.submit(ResidentRunSavedBlueprintRequest(project_path, request_id=request_id)).to_dict()
        def run_snapshot(self, *, run_id): return {"run": _jsonable(host.snapshot(run_id))}
    try:
        host.observe_environment_fresh_once()
        evidence = {}
        identity = {"process_id": os.getpid(), "started_at_ms": 100}
        report = collect_once(Controller(), tmp_path, expected_resident=identity, evidence=evidence)
        assert report["state"] == "SUCCEEDED" and report["host_terminal_handback_confirmed"]
        assert report["ap1_acceptance"] == "NOT_TESTED" and report["model_shutdown_measured"] is False
        assert report["resident_identity"] == identity and evidence["wait_submission_attempted"] is True
        labels = {e["source"] for e in report["events"]}
        assert {"execution_prepare.host.observation_handoff", "execution_prepare.application.reserve",
            "execution_prepare.application.baseline_pin", "execution_prepare.journal.admit",
            "execution_prepare.host.verification_arm_check", "execution_prepare.observation.stop_worker",
            "execution_prepare.ledger.load", "execution_prepare.ledger.write",
            "execution_prepare.application.build_services"} <= labels
        assert env.snapshot().effective_mode == "LOW_FREQUENCY"
        assert not host.health().active_run_id and app.physical_hid_input_ownership.clean
        record_property("observed_phase_maxima_ms", json.dumps({label: round(max(
            e["elapsed_ms"] for e in report["events"] if e["source"] == label), 2) for label in labels}))
    finally:
        host.shutdown(timeout=3)


def test_report_excludes_paths_payloads_and_unrelated_diagnostics():
    diagnostics = {"enabled": True, "recent_events": [
        {"source": "execution_prepare.host.observation_handoff", "wake": 2, "elapsed_ms": 23,
            "password": "private-marker", "args": "private-marker"},
        {"source": "unrelated", "wake": 2, "elapsed_ms": 90},
        {"source": "execution_prepare.ledger.load", "wake": 0, "elapsed_ms": 1}]}
    run = {"run_id": "run", "lifecycle_state": "SUCCEEDED", "source_blueprint_path": "private-marker",
        "run_trace": {"entries": [{"event": "product_compile_started", "detail": "private-marker"}]}}
    report = project_report(run, diagnostics, 1, 3)
    assert len(report["events"]) == 1 and "private-marker" not in json.dumps(report)
    assert report["ap1_acceptance"] == "NOT_TESTED"


@pytest.mark.parametrize("cause", ["active", "not_low_frequency", "disabled"])
def test_diagnostic_refuses_without_one_valid_product_context(tmp_path, cause):
    class Controller:
        def _request_result(self, operation, payload):
            if operation == "health": return {"host": {"active_run_id": "existing" if cause == "active" else ""}}
            return {"enabled": cause != "disabled"}
        def environment_snapshot(self): return {"effective_mode": "ON_DEMAND" if cause == "not_low_frequency" else "LOW_FREQUENCY",
                                                "observation_thread_alive": True}
        def submit_saved_blueprint(self, **_): pytest.fail("Must not submit")
    with pytest.raises(RuntimeError): collect_once(Controller(), tmp_path)


@pytest.mark.parametrize("active", [False, True])
def test_instrumentation_keeps_corruption_failure_and_default_off_semantics(tmp_path, enabled, monkeypatch, active):
    monkeypatch.setattr(background_work, "enabled", active)
    repo = ledger_module.ActivityLedgerRepository(tmp_path)
    repo.path.write_text("{invalid", encoding="utf-8")
    with pytest.raises(ledger_module.ActivityLedgerError, match="ACTIVITY_LEDGER_READ_FAILED"):
        repo.load()
    events = background_work.snapshot()["recent_events"]
    assert bool(events) is active
    if active: assert events[-1]["failed"] is True


def test_collector_never_starts_a_second_resident(monkeypatch):
    from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
    from tools.practice_execution_latency_audit import main
    monkeypatch.setattr(KoyoriDesktopShellController, "status", lambda self: SimpleNamespace(
        connected=True, process_state="RUNNING"))
    monkeypatch.setattr(KoyoriDesktopShellController, "ensure_resident_running", lambda *_: pytest.fail("Second startup"))
    assert main() == 2


@pytest.mark.parametrize("scenario", ["workspace", "household"])
@pytest.mark.parametrize("failure", ["startup_disabled", "later_disabled", "resident_replaced", "wrong_reply_pid"])
def test_collector_binds_diagnostic_lease_and_preserves_safe_failure_evidence(
        tmp_path, monkeypatch, scenario, failure):
    import os
    from tools import practice_execution_latency_audit as audit
    from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
    calls = {"started": False, "launched": False}

    def status(_):
        return SimpleNamespace(connected=calls["started"], process_state="RUNNING" if calls["started"] else "OFFLINE",
            process_id=12 if calls["launched"] and failure == "resident_replaced" else 11,
            started_at_ms=200 if calls["launched"] and failure == "resident_replaced" else 100)

    def start(controller):
        assert controller.control_timeout_s == 5.0
        assert os.environ["KOYORI_BACKGROUND_DIAGNOSTICS"] == "1"
        assert os.environ["KOYORI_BACKGROUND_DIAGNOSTICS_DIR"] == str(tmp_path)
        calls["started"] = True
        return status(None)

    def launch(*args):
        assert failure != "startup_disabled"
        calls["launched"] = True

    def request(_, operation, payload):
        assert operation == "background_work_diagnostics" and payload == {}
        return {"enabled": failure != "startup_disabled" and not (calls["launched"] and failure == "later_disabled"),
                "process_id": 99 if calls["launched"] and failure == "wrong_reply_pid" else 11}

    monkeypatch.setattr(audit.tempfile, "mkdtemp", lambda **_: str(tmp_path))
    monkeypatch.setattr("builtins.input", lambda _: "")
    monkeypatch.setattr(KoyoriDesktopShellController, "status", status)
    monkeypatch.setattr(KoyoriDesktopShellController, "ensure_resident_running", start)
    monkeypatch.setattr(KoyoriDesktopShellController, "_launch_module", launch)
    monkeypatch.setattr(KoyoriDesktopShellController, "_request_result", request)
    monkeypatch.setattr(KoyoriDesktopShellController, "submit_saved_blueprint", lambda **_: pytest.fail("Must not submit"))
    monkeypatch.setenv("KOYORI_BACKGROUND_DIAGNOSTICS", "previous")
    monkeypatch.setenv("KOYORI_BACKGROUND_DIAGNOSTICS_DIR", scenario)
    assert audit.main() == 2
    evidence = json.loads((tmp_path / "failure.json").read_text())
    assert evidence["stage"] == ("STARTUP_LEASE_CHECK" if failure == "startup_disabled" else "BEFORE_WAIT")
    assert evidence["failure"] == ("DIAGNOSTIC_RESIDENT_CHANGED" if failure in {"resident_replaced", "wrong_reply_pid"}
                                   else "DIAGNOSTIC_LEASE_NOT_ENABLED_OR_EXPIRED")
    assert evidence["wait_submission_attempted"] is False and evidence["physical_input_requested"] is False
    assert not (tmp_path / "wait.blueprint_v2.json").exists()
    assert json.loads((tmp_path / "request.json").read_text())["phase"] == "STOP"
    assert os.environ["KOYORI_BACKGROUND_DIAGNOSTICS"] == "previous"
    assert os.environ["KOYORI_BACKGROUND_DIAGNOSTICS_DIR"] == scenario


def test_submission_timeout_keeps_identity_and_never_retries(tmp_path):
    calls = []
    class Controller:
        def _request_result(self, operation, payload):
            if operation == "health": return {"host": {}, "practice_session": {}}
            assert operation == "background_work_diagnostics"
            return {"enabled": True}
        def environment_snapshot(self):
            return {"effective_mode": "LOW_FREQUENCY", "observation_thread_alive": True}
        def submit_saved_blueprint(self, **kwargs):
            calls.append(kwargs)
            assert kwargs["approved_real_input"] is False
            raise TimeoutError("private-message-must-not-be-exported")
        def run_snapshot(self, **_): pytest.fail("No guessed Run ID")
    evidence = {}
    with pytest.raises(RuntimeError, match="^WAIT_SUBMISSION_RESPONSE_TIMEOUT_NO_RETRY$"):
        collect_once(Controller(), tmp_path, evidence=evidence)
    assert len(calls) == 1 and evidence["wait_submission_attempted"] is True
    assert evidence["request_id"] == calls[0]["request_id"]
    assert evidence["submission_started_at_ms"] > 0
    assert "private-message" not in json.dumps(evidence)
    assert not (tmp_path / "latency.json").exists()
