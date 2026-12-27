"""Real Owners/Compiler/Runner; recorded sensors and calibrated teardown only.

These are isolated timing/safety evidence, never Windows WGC/YOLO/input PASS.
"""
from copy import deepcopy
from dataclasses import replace
import time

import pytest

from automation_studio.action_effect_verification import scene_age_evidence
from automation_studio.activity_ledger import ActivityLedgerService
from automation_studio.blueprint_runtime_product import RuntimeServiceBundle
from automation_studio.canonical_application_run_service import (
    CanonicalApplicationRunRequest, CanonicalApplicationRunService, _PreparedObservationAdmission,
)
from automation_studio.product_run_viewmodel import thaw_value
from automation_studio.resident_application_host import ResidentApplicationHost
from automation_studio.resident_environment_context import ResidentEnvironmentContext
from automation_studio.resident_request_inbox import ResidentRequestInbox, ResidentRunSavedBlueprintRequest
from tests.support.l09_fixtures import seed_ledger, write_wait
from tools.v482_p2s9_resident_observation_yield_single_capture import _ObservationRuntime

REGRESSION_META = {"tiers": ("focused",), "area": "prepared_observation_execution",
    "serial": True, "parallel_safe": False, "writes": ("tmp_path",)}


@pytest.mark.parametrize("scenario", ["workspace", "household"])
@pytest.mark.parametrize("fault", ["none", "expired", "cancel", "source_changed"])
def test_preparation_precedes_before_in_one_owner_chain(tmp_path, monkeypatch, record_property, scenario, fault):
    import automation_studio.canonical_product_run_service as product
    action = tmp_path / f"{scenario}.blueprint_v2.json"
    write_wait(action)
    runtimes, phases, samples = [], [], []
    closed = [0]

    class Runtime(_ObservationRuntime):
        @property
        def scene_state_provider(self):
            original = super().scene_state_provider
            def observe():
                response = original()
                scene = response["scene_state"]
                now = time.monotonic()
                scene.update(observed_at_ms=now * 1000, expires_at_ms=now * 1000 + 1000)
                scene["perception"]["frame_manifest"]["captured_at_monotonic"] = now
                samples.append(deepcopy(scene))
                return response
            return observe

        def close(self, reason=""):
            if not self.closed:
                closed[0] += 1
                if closed[0] == 1:
                    # Reproduce the measured 426ms Observer teardown (or real
                    # expiry); not a production sleep or an edited timestamp.
                    time.sleep(1.05 if fault == "expired" else .426)
            super().close(reason)

    def factory(_path, session_id):
        runtime = Runtime(session_id); runtimes.append(runtime); return runtime

    env = ResidentEnvironmentContext(session_factory=factory)
    env.configure(mode="LOW_FREQUENCY", source_blueprint_path=action, low_frequency_interval_ms=1000)
    assert env._await_low_frequency_session_ready()
    old = env.observe_fresh_once().scene_state
    ledger = ActivityLedgerService(tmp_path / "ledger")
    seed_ledger(ledger)
    app = CanonicalApplicationRunService()
    host = ResidentApplicationHost(application_service=app, environment_context=env,
        activity_ledger_service=ledger, journal_path=tmp_path / "journal.json",
        unresolved_work_path=tmp_path / "unresolved.json")
    inbox = ResidentRequestInbox(host, project_root=tmp_path)
    original_compile = product._compile_canonical_product_source
    compiled = []
    def compile_once(*args, **kw):
        time.sleep(1.02)
        result = original_compile(*args, **kw)
        compiled.append(result); phases.append("compiled"); return result
    monkeypatch.setattr(product, "_compile_canonical_product_source", compile_once)
    original_static = app._materialize_post_p_services
    def static(*args, **kw):
        time.sleep(.1)
        result = original_static(*args, **kw)
        phases.append("static_ready"); return result
    monkeypatch.setattr(app, "_materialize_post_p_services", static)
    baseline = {}
    acquired = []
    def acquire(run_id):
        assert phases == ["compiled", "static_ready"]
        assert not env.snapshot().active_task
        assert not scene_age_evidence(old, now_monotonic=time.monotonic())["is_current"]
        observed = host.observe_environment_fresh_once()
        assert observed.ok
        baseline.update(deepcopy(observed.scene_state)); acquired.append(run_id)
        assert baseline["expires_at_ms"] - baseline["observed_at_ms"] == pytest.approx(1000)
        time.sleep(.2)  # measured final semantic/context validation budget
        if fault == "cancel": host.command(run_id, "cancel", reason="test-only")
        if fault == "source_changed":
            action.write_text(action.read_text().replace("Execution latency diagnostic", "changed"))
        return baseline

    def validate():
        snapshot = env.snapshot()
        assert snapshot.active_task and not snapshot.observation_thread_alive
        assert not env.observe_fresh_once().ok  # ACTIVE_TASK never bypasses Owner
        age = scene_age_evidence(baseline, now_monotonic=time.monotonic())
        record_property("before_age_ms", age["age_ms"])
        if not age["is_current"]: raise ValueError("EXPIRED_BEFORE_RUNNER")
        assert age["age_ms"] < 900  # at least 100ms margin in this isolated Wait

    admission = _PreparedObservationAdmission(acquire, validate)
    try:
        submitted = inbox.submit(ResidentRunSavedBlueprintRequest(action, execution_admission_check=admission))
        assert submitted.accepted
        deadline = time.monotonic() + 8
        while host.health().last_terminal_run_id != submitted.run_id or host.health().active_run_id:
            assert time.monotonic() < deadline
            time.sleep(.01)
        snapshot = host.snapshot(submitted.run_id)
        receipt = thaw_value(snapshot.receipt_summary)
        assert len(compiled) == len(acquired) == 1
        assert app.physical_hid_input_ownership.clean
        assert receipt["unique_runner"] and not receipt["second_runner"]
        assert receipt["terminal_cleanup_receipt"]["terminal_input_release_confirmed"] if receipt.get("runner_started") else True
        assert receipt["runner_started"] is (fault == "none")
        assert snapshot.lifecycle_state == {
            "none": "SUCCEEDED", "cancel": "CANCELLED",
            "expired": "FAILED", "source_changed": "FAILED",
        }[fault]
        if fault == "cancel":
            cleanup = receipt["terminal_cleanup_receipt"]
            assert cleanup["physical_down_events_issued"] == 0
            assert cleanup["terminal_input_release_confirmed"] is True
        assert env.snapshot().effective_mode == "LOW_FREQUENCY"
        with pytest.raises(ValueError): admission()  # consumed even on rejection
        again = inbox.submit(ResidentRunSavedBlueprintRequest(action, execution_admission_check=admission))
        assert not again.accepted and not host.health().active_run_id
    finally:
        host.shutdown(timeout=3)


def test_private_baseline_binding_requires_exact_pre_runner_owner_window(tmp_path):
    action = tmp_path / "wait.blueprint_v2.json"; write_wait(action)
    app = CanonicalApplicationRunService()
    ticket = app.reserve(CanonicalApplicationRunRequest(action))
    try:
        with pytest.raises(ValueError, match="CAUSAL_BASELINE_ADMISSION_REQUIRED"):
            app._pin_prepared_verification_baseline(ticket, {"fresh": True})
        with pytest.raises(ValueError, match="CAUSAL_BASELINE_ADMISSION_REQUIRED"):
            app._pin_prepared_verification_baseline(replace(ticket, reservation_token="foreign"), {})
    finally:
        app.abort_reservation(ticket)


@pytest.mark.parametrize("scenario", ["workspace", "household"])
def test_prepared_before_reaches_existing_issue_boundary_with_calibrated_costs(
        tmp_path, monkeypatch, record_property, scenario):
    """Real clock and formal input stack; native I/O and sensor are recordings.

    Calibrated costs are sensitivity evidence, not Windows attack acceptance.
    """
    import sys
    import automation_studio.services.input_service as inputs
    from automation_studio.resident_request_inbox import ResidentRunOptions
    from tests.test_atomic_input_product_real_dispatch_hotfix import (
        _write_atomic_blueprint, _lease, _validator_for, _WindowService,
    )

    action = tmp_path / f"{scenario}.blueprint_v2.json"
    _write_atomic_blueprint(action)
    native = []
    class Native:
        PAUSE = 0
        FAILSAFE = True
        def keyDown(self, key): native.append(("down", key))
        def keyUp(self, key): native.append(("up", key))
        def press(self, key): self.keyDown(key); self.keyUp(key)
    monkeypatch.setitem(sys.modules, "pyautogui", Native())
    def activate(*_a, **_kw):
        time.sleep(.188)
        return True, ""
    monkeypatch.setattr(inputs, "_activate_foreground_window_bounded", activate)
    monkeypatch.setattr(inputs, "_exact_foreground_preissue_check", lambda *_a, **_k: (True, ""))
    monkeypatch.setattr(inputs, "project_process_integrity_parity", lambda *_: {"status": "compatible"})
    class Runtime(_ObservationRuntime):
        @property
        def scene_state_provider(self):
            original = super().scene_state_provider
            def observe():
                response = original(); scene = response["scene_state"]
                now = time.monotonic()
                scene.update(observed_at_ms=now * 1000, expires_at_ms=now * 1000 + 1000)
                scene["perception"]["frame_manifest"]["captured_at_monotonic"] = now
                time.sleep(.057)  # capture/recognition-to-return, excluding ledger
                return response
            return observe
        def close(self, reason=""):
            if not self.closed: time.sleep(.426)
            super().close(reason)
    env = ResidentEnvironmentContext(session_factory=lambda _p, sid: Runtime(sid))
    env.configure(mode="LOW_FREQUENCY", source_blueprint_path=action, low_frequency_interval_ms=1000)
    assert env._await_low_frequency_session_ready()
    ledger = ActivityLedgerService(tmp_path / "ledger"); seed_ledger(ledger)
    app = CanonicalApplicationRunService()
    host = ResidentApplicationHost(application_service=app, environment_context=env,
        activity_ledger_service=ledger, journal_path=tmp_path / "journal.json",
        unresolved_work_path=tmp_path / "unresolved.json")
    inbox = ResidentRequestInbox(host, project_root=tmp_path)
    before, facts, results = {}, [], []
    def acquire(_run_id):
        result = host.observe_environment_fresh_once(); assert result.ok
        before.update(deepcopy(result.scene_state))
        time.sleep(.203)  # retained SA2/context validation interval
        return before
    def validate():
        assert env.snapshot().active_task
        age = scene_age_evidence(before, now_monotonic=time.monotonic())
        record_property("compiled_before_age_ms", age["age_ms"])
        if not age["is_current"]: raise ValueError("EXPIRED_BEFORE_RUNNER")
    def dispatch(request, moment):
        age = scene_age_evidence(before, now_monotonic=max(moment, time.monotonic()))
        facts.append(age)
        return {"ok": age["is_current"], "admitted": age["is_current"],
                "reason": "CALIBRATED_CURRENT" if age["is_current"] else "CALIBRATED_EXPIRED"}
    class RecordingService(inputs.InputService):
        def execute(self, request):
            result = super().execute(request); results.append(result); return result
    lease = _lease()
    bundle = RuntimeServiceBundle(input_service=RecordingService(), input_window_service=_WindowService(),
        window_target_lease_provider=lambda _: lease, window_target_lease_validator=_validator_for(lease))
    original = host.submit
    monkeypatch.setattr(host, "submit", lambda request, **kw: original(request, services=bundle, **kw))
    try:
        result = inbox.submit(ResidentRunSavedBlueprintRequest(action,
            execution_admission_check=_PreparedObservationAdmission(acquire, validate),
            input_dispatch_admission_check=dispatch,
            run=ResidentRunOptions(execution_mode="live_auto", operator_confirmed_real_input=True)))
        assert result.accepted
        deadline = time.monotonic() + 8
        while host.health().last_terminal_run_id != result.run_id or host.health().active_run_id:
            assert time.monotonic() < deadline; time.sleep(.01)
        record_property("issue_before_age_ms", facts[-1]["age_ms"] if facts else "NO_ISSUE")
        assert len(facts) >= 2
        assert facts[-1]["is_current"], "Calibrated budget exhausted; no Windows acceptance can be claimed"
        assert native == [("down", "o"), ("up", "o")]
        assert all(result.ok for result in results)
        assert host.snapshot(result.run_id).lifecycle_state == "SUCCEEDED"
        assert app.physical_hid_input_ownership.clean
    finally:
        host.shutdown(timeout=3)
