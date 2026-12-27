"""Causal baseline admission; isolated Owner/Compiler/Runner, never native input.

The historical run did not preserve Before capture/expiry or input issue time.
Its known observation/action interval alone does not prove the cause of expiry.
"""
from copy import deepcopy
from dataclasses import replace
from types import MethodType
import time
import sys
from types import SimpleNamespace

import pytest

from automation_studio.action_effect_verification import causal_scene_boundary, scene_age_evidence
from automation_studio.gameplay_trial_workbench import project_player1_terminal_human_summary
from automation_studio.resident_application_host import ResidentApplicationHost
from automation_studio.resident_request_inbox import ResidentRequestInbox
from automation_studio.scene_state_postcondition_verification import SceneStatePostconditionVerifier
from automation_studio.product_run_viewmodel import thaw_value
from tests.ic5_fixtures import recording_observation_port
from tests.test_v4345_supervised_autonomous_practice_session import _goal, _request, _service

REGRESSION_META = {"tiers": ("focused",), "area": "practice_causal_baseline",
    "serial": True, "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True}


def scene(at, *, frame="before", ttl=1000, capture=None):
    return {"fresh": True, "frame_id": frame, "observed_at_ms": at * 1000,
        "expires_at_ms": at * 1000 + ttl,
        "perception": {"frame_manifest": {"frame_id": frame, "materialization_id": "test-source",
            "captured_at_monotonic": at if capture is None else capture,
            "backend_id": "recorded", "source_generation": 1, "window_generation": 1}}}


def test_known_real_interval_does_not_itself_establish_expiry():
    # Only these two monotonic timestamps are retained for the original Before.
    before = {"fresh": True, "frame_id": "210", "observed_at_ms": 269157640}
    evidence = scene_age_evidence(before, now_monotonic=269158.750)
    assert evidence["age_ms"] == pytest.approx(1110)
    assert evidence["is_current"]  # existing fallback age limit, not an invented TTL
    assert evidence["captured_at_monotonic"] is None and evidence["expires_at_ms"] is None


@pytest.mark.parametrize("cause,detail", [
    ("expired", "scene_expires_at_exceeded"),
    ("old_capture", "observation_age_exceeded"),
    ("future", "observation_time_in_future"),
])
def test_verifier_keeps_exact_reason_and_same_evidence_timestamps(cause, detail):
    before = scene(99.9)
    if cause == "expired": before["expires_at_ms"] = 99950
    if cause == "old_capture":
        before.pop("expires_at_ms")
        before["perception"]["frame_manifest"]["captured_at_monotonic"] = 90
    if cause == "future": before["perception"]["frame_manifest"]["captured_at_monotonic"] = 110
    unchanged = deepcopy(before)
    proof = causal_scene_boundary(before, scene(100.1, frame="after"), run_id="run", action_id="run",
        action_started_monotonic=100, now_monotonic=100.2)
    assert proof["reason"] == "CAUSAL_BASELINE_NOT_CURRENT_AT_ACTION"
    assert proof["before_timing"]["reason"] == detail
    assert proof["before_timing"]["frame_id"] == "before"
    assert proof["after_timing"]["is_current"]
    assert before == unchanged


@pytest.mark.parametrize("field", ["expires_at_ms", "captured_at_monotonic"])
def test_invalid_producer_times_fail_closed(field):
    before = scene(100)
    facts = before if field == "expires_at_ms" else before["perception"]["frame_manifest"]
    facts[field] = float("nan")
    evidence = scene_age_evidence(before, now_monotonic=100.1)
    assert not evidence["is_current"] and evidence["reason"] == "observation_time_invalid"


@pytest.mark.parametrize("family,path", [("ui", "ui.target.ready"), ("player", "player.meter")])
@pytest.mark.parametrize("phase", ["request", "compiled_execution", "current"])
def test_ap1_existing_inbox_and_canonical_owner_recheck_without_retry(tmp_path, monkeypatch, family, path, phase):
    import automation_studio.supervised_autonomous_practice as module
    service, _, host, activation, _ = _service(tmp_path)
    # Keep the canonical Host's real lifecycle/snapshot/cleanup, with recorded
    # observation/target endpoints. The Blueprint is core.log, with no input.
    for method in ("health", "snapshot"):
        setattr(host, method, MethodType(getattr(ResidentApplicationHost, method), host))
    observations = []
    def observe():
        baseline = scene(time.monotonic(), frame=f"frame-{len(observations)}")
        baseline.update(ui={"target": {"ready": False}}, player={"meter": .1})
        observations.append(deepcopy(baseline))
        return {"ok": True, "scene_state": baseline}
    recording_observation_port(host, observe)
    real_inbox = ResidentRequestInbox(host, project_root=tmp_path)
    submissions = []
    class DryRunInbox:
        def submit(self, request):
            submission = real_inbox.submit(replace(request, run=replace(request.run, execution_mode="dry_run")))
            submissions.append(submission)
            return submission
    service._inbox = DryRunInbox()
    evidence_fn = module.scene_age_evidence
    checks = []
    def timed_evidence(baseline, **_):
        index = len(checks)
        # Simulate elapsed time at the existing admission boundaries, not a
        # second scheduler or a changed system/Runner clock.
        expired = phase == "request" or (phase == "compiled_execution" and index > 0)
        checked = baseline["observed_at_ms"] / 1000 + (1.110 if expired else .01)
        result = evidence_fn(baseline, now_monotonic=checked)
        checks.append(result)
        return result
    monkeypatch.setattr(module, "scene_age_evidence", timed_evidence)
    goal = _goal("goal." + family)
    goal["goal_predicate"]["scene_path"] = path
    if family == "player": goal["goal_predicate"].update(operator="delta_gt", expected=.2)
    try:
        assert service.start(_request(goals=[goal], actions=3, failures=2)).accepted
        terminal = service.wait_terminal(timeout_s=4)
        assert terminal["terminal"], terminal
        if phase != "current":
            assert terminal["state"] == "OBSERVATION_UNCERTAIN", terminal["reason"]
            assert terminal["failure_count"] == 0
            assert activation.activate_calls == 1 and len(submissions) == 1
            details = terminal["last_postcondition_verification"]["baseline_admission"]
            # Request admits static preparation without claiming a Before. The
            # two age checks now surround the final fresh observation/handoff.
            rejected = "prepared_observation" if phase == "request" else phase
            assert details["rejected_phase"] == rejected
            assert details[rejected]["reason"] == "scene_expires_at_exceeded"
            assert submissions[0].accepted
            snapshot = host.snapshot(submissions[0].run_id)
            assert snapshot.terminal and snapshot.lifecycle_state != "SUCCEEDED"
            assert dict(snapshot.receipt_summary).get("runner_started") is not True
            assert not host.health().active_run_id
            assert len(observations) == 3  # planning, preparation, final Before; no retry
        else:
            assert len(checks) >= 2 and all(check["is_current"] for check in checks), terminal["reason"]
            assert submissions[0].accepted
            assert dict(host.snapshot(submissions[0].run_id).receipt_summary)["runner_started"]
    finally:
        service.close(); host.shutdown(timeout=3)


def test_baseline_check_preserves_original_application_admission(tmp_path, monkeypatch):
    import automation_studio.supervised_autonomous_practice as module
    service, _, host, _, _ = _service(tmp_path)
    for method in ("health", "snapshot"):
        setattr(host, method, MethodType(getattr(ResidentApplicationHost, method), host))
    real_inbox = ResidentRequestInbox(host, project_root=tmp_path)
    service._inbox = real_inbox
    def reject(*_): raise RuntimeError("SCENE_POSTCONDITION_APPLICATION_OWNER_CHANGED")
    monkeypatch.setattr(SceneStatePostconditionVerifier, "revalidate_application_boundary", reject)
    monkeypatch.setattr(module, "scene_age_evidence", lambda *_a, **_k: pytest.fail("Original guard must run first"))
    try:
        assert service.start(_request()).accepted
        terminal = service.wait_terminal(timeout_s=3)
        assert terminal["state"] == "FAILED" and terminal["action_count"] == 0
        assert terminal["last_postcondition_verification"] == {}
        assert not host.health().active_run_id
    finally:
        service.close(); host.shutdown(timeout=3)


def test_late_goal_satisfaction_prevents_input_without_skill_failure(tmp_path, monkeypatch):
    service, _, host, _, _ = _service(tmp_path)
    for method in ("health", "snapshot"):
        setattr(host, method, MethodType(getattr(ResidentApplicationHost, method), host))
    samples = []
    def observe():
        value = scene(time.monotonic(), frame=f"frame-{len(samples)}")
        value["ui"] = {"target": {"ready": False}}
        samples.append(value)
        return {"ok": True, "scene_state": value}
    recording_observation_port(host, observe)
    monkeypatch.setattr(service._final_admission, "revalidate", lambda **_: SimpleNamespace(
        admitted=False, reason="SA2_GOAL_ALREADY_SATISFIED"))
    inbox = ResidentRequestInbox(host, project_root=tmp_path)
    submissions = []
    class DryRunInbox:
        def submit(self, request):
            result = inbox.submit(replace(request, run=replace(request.run, execution_mode="dry_run")))
            submissions.append(result)
            return result
    service._inbox = DryRunInbox()
    try:
        assert service.start(_request(actions=1)).accepted
        result = service.wait_terminal(timeout_s=4)
        assert result["state"] == "COMPLETED" and result["no_op_count"] == 1, result["reason"]
        assert result["failure_count"] == 0 and len(submissions) == 1
        assert result["last_postcondition_verification"]["outcome"] == "NO_ACTION"
        assert not thaw_value(host.snapshot(submissions[0].run_id).receipt_summary)["runner_started"]
    finally:
        service.close(); host.shutdown(timeout=3)


@pytest.mark.parametrize("canonical", ["SUCCEEDED", "FAILED", "无"])
def test_gameplay_result_distinguishes_execution_from_uncertain_effect(canonical):
    reason = "PRACTICE_SESSION_POSTCONDITION_NOT_OBSERVED:CAUSAL_BASELINE_NOT_CURRENT_AT_ACTION"
    text = project_player1_terminal_human_summary({"session": {"session_id": "test-session", "terminal": True,
        "state": "OBSERVATION_UNCERTAIN", "reason": reason},
        "last_episode": {"outcome_class": "observation_uncertain", "outcome_reason": reason,
            "canonical_lifecycle_state": canonical}})
    assert "动作前观察已不满足当前有效性要求" in text
    assert "不会自动重复动作" in text and "未消耗技能失败预算" in text
    assert ("动作已执行并完成" in text) is (canonical == "SUCCEEDED")


@pytest.mark.parametrize("path", ["ui.target.ready", "player.meter"])
@pytest.mark.parametrize("mode", ["current", "slow_preparation", "expired_after_compilation", "expired_after_preflight", "revoked_after_preflight", "foreign_run", "cancel", "takeover"])
def test_exact_input_boundary_uses_same_before_through_canonical_owner(tmp_path, monkeypatch, record_property, path, mode):
    """Actual InputService/transport; only native APIs and elapsed time recorded."""
    import automation_studio.supervised_autonomous_practice as ap1
    import automation_studio.services.input_service as inputs
    from automation_studio.blueprint_runtime_product import RuntimeServiceBundle
    from tests.test_atomic_input_product_real_dispatch_hotfix import _write_atomic_blueprint, _lease, _validator_for, _WindowService

    service, _, host, activation, _ = _service(tmp_path)
    for method in ("health", "snapshot"):
        setattr(host, method, MethodType(getattr(ResidentApplicationHost, method), host))
    base = time.monotonic()
    clock = [base]
    monkeypatch.setattr(ap1, "time", SimpleNamespace(monotonic=lambda: clock[0], time=time.time, sleep=time.sleep))
    observations, native_events, captured_requests, outcomes, input_results, verifier_inputs = [], [], [], [], [], []
    effect = [False]

    class Native:
        PAUSE = 0
        FAILSAFE = True
        def keyDown(self, key):
            native_events.append(("down", key)); effect[0] = True
        def keyUp(self, key): native_events.append(("up", key))
        def press(self, key): self.keyDown(key); self.keyUp(key)
    monkeypatch.setitem(sys.modules, "pyautogui", Native())
    def activate(*_a, **_kw):
        if mode == "revoked_after_preflight":
            service._permission.reject_on_call = len(service._permission.calls) + 1
        if mode == "expired_after_preflight": clock[0] = base + 1.047
        if mode == "cancel": service.cancel(session_id=service.status()["session_id"])
        if mode == "takeover": service.takeover(session_id=service.status()["session_id"])
        return True, ""
    monkeypatch.setattr(inputs, "_activate_foreground_window_bounded", activate)
    monkeypatch.setattr(inputs, "_exact_foreground_preissue_check", lambda *_a, **_k: (True, ""))
    monkeypatch.setattr(inputs, "project_process_integrity_parity", lambda *_a: {"status": "compatible"})

    def observe():
        at = (max(time.monotonic(), clock[0]) if effect[0] or mode == "slow_preparation" else base)
        sample = scene(at, frame=f"frame-{len(observations)}")
        sample["observed_at_ms"] = (at + .015) * 1000
        sample["expires_at_ms"] = (at + 1.015) * 1000
        sample.update(ui={"target": {"ready": effect[0]}}, player={"meter": .5 if effect[0] else .1})
        observations.append(deepcopy(sample))
        return {"ok": True, "scene_state": sample}
    recording_observation_port(host, observe)
    original_materialize = service._final_admission.admit_and_materialize
    def materialize(**kw):
        admitted = original_materialize(**kw)
        _write_atomic_blueprint(kw["target_path"])
        # Deliberately exceed the unmodified 1s producer TTL in static prep.
        # This is test latency, never a production wait or a timestamp edit.
        if mode == "slow_preparation": time.sleep(1.1)
        clock[0] = time.monotonic() if mode == "slow_preparation" else base + .265
        return admitted
    monkeypatch.setattr(service._final_admission, "admit_and_materialize", materialize)
    # Model elapsed time at the same production service-materialization seam.
    original_resources = host._application_service._materialize_post_p_services
    def resources(*args, **kw):
        result = original_resources(*args, **kw)
        clock[0] = time.monotonic() if mode == "slow_preparation" else base + (1.047 if mode == "expired_after_compilation" else .99 if mode == "expired_after_preflight" else .02)
        return result
    monkeypatch.setattr(host._application_service, "_materialize_post_p_services", resources)
    original_age = ap1.scene_age_evidence
    def age_at_compilation(baseline, **kw):
        # Request is checked at +265ms; compiled admission has 15ms left.
        if "compiled_execution" not in observed_checks and observed_checks:
            clock[0] = time.monotonic() if mode == "slow_preparation" else base + 1.0 if mode.startswith("expired_") else base + .01
            kw["now_monotonic"] = clock[0]
            observed_checks.append("compiled_execution")
        elif not observed_checks: observed_checks.append("request")
        return original_age(baseline, **kw)
    observed_checks = []
    monkeypatch.setattr(ap1, "scene_age_evidence", age_at_compilation)
    lease = _lease()
    class RecordingService(inputs.InputService):
        def execute(self, request):
            if mode == "foreign_run":
                request = replace(request, metadata={**request.metadata, "atomic_input_run_id": "other-run"})
            result = super().execute(request)
            input_results.append(result)
            return result
    bundle = RuntimeServiceBundle(input_service=RecordingService(), input_window_service=_WindowService(),
        window_target_lease_provider=lambda _role: lease, window_target_lease_validator=_validator_for(lease))
    original_verify = service._postcondition_verifier
    def verify_exact(payload):
        verifier_inputs.append(deepcopy(payload))
        return original_verify(payload)
    service._postcondition_verifier = verify_exact
    original_submit = host.submit
    def submit(request, **kw):
        captured_requests.append(request)
        # Reproduce the retained ~573ms pre-compile handoff interval, while
        # leaving the production Owner/Compiler/Runner path intact.
        if mode == "slow_preparation": time.sleep(.573)
        kw.update(services=bundle, completion_callback=lambda outcome, error: outcomes.append((outcome, error)))
        return original_submit(request, **kw)
    monkeypatch.setattr(host, "submit", submit)
    service._inbox = ResidentRequestInbox(host, project_root=tmp_path)
    goal = _goal()
    goal["goal_predicate"]["scene_path"] = path
    if path == "player.meter": goal["goal_predicate"].update(operator="delta_gt", expected=.2)
    try:
        assert service.start(_request(goals=[goal], actions=1, failures=2)).accepted
        terminal = service.wait_terminal(timeout_s=5)
        assert terminal["terminal"], terminal["reason"]
        assert len(captured_requests) == 1 and captured_requests[0].input_dispatch_admission_check
        run_id = captured_requests[0].requested_run_id
        receipt = thaw_value(host.snapshot(run_id).receipt_summary)
        if mode == "expired_after_compilation":
            assert not receipt["runner_started"]
            assert not native_events and not input_results and not verifier_inputs
            assert terminal["state"] == "OBSERVATION_UNCERTAIN" and terminal["failure_count"] == 0
            assert terminal["last_postcondition_verification"]["baseline_admission"]["rejected_phase"] == "prepared_observation"
            assert not host.health().active_run_id
            return
        assert receipt["runner_started"] and receipt["unique_runner"], (terminal["reason"], receipt.get("error"))
        assert receipt["terminal_cleanup_receipt"]["terminal_input_release_confirmed"]
        assert not host.health().active_run_id
        if mode in {"current", "slow_preparation"}:
            assert native_events == [("down", "o"), ("up", "o")]
            assert terminal["last_postcondition_verification"]["observed"], terminal["last_postcondition_verification"]
            result = outcomes[0][0].result
            assert result.ok
            from automation_studio.activity_ledger import safe_sha256_payload
            fact = input_results[0].metadata["output_dispatch_final_admission"]
            assert fact["run_id"] == run_id
            assert fact["baseline_scene_hash"] == safe_sha256_payload(verifier_inputs[0]["before_scene_state"])
            assert verifier_inputs[0]["before_scene_state"] == observations[2]
            assert "underlying_final_admission" in fact
            if mode == "slow_preparation":
                phases = terminal["last_postcondition_verification"]["baseline_admission"]
                timing = phases["preparation"]
                assert timing["static_preparation_ms"] > 1000
                assert observations[1]["expires_at_ms"] < timing["before_requested_monotonic"] * 1000
                assert observations[2]["observed_at_ms"] > observations[1]["expires_at_ms"]
                assert phases["input_dispatch"]["last_check"]["timing"]["is_current"]
                record_property("preparation_ms", timing["static_preparation_ms"])
                record_property("before_to_input_ms", fact["timing"]["age_ms"])
                record_property("request_to_compiled_ms", phases["compiled_execution"]["now_ms"] - phases["request"]["now_ms"])
            # Expiry/cancellation must not block release primitives. This uses
            # the same scoped InputService; the recording endpoint cannot issue
            # actual Windows input.
            clock[0] = base + 2
            release = bundle.input_service.with_dispatch_validator(captured_requests[0].input_dispatch_admission_check).execute(
                inputs.InputRequest(action="key_up", backend="foreground_pyautogui", key="o"))
            assert release.ok and native_events[-1] == ("up", "o")
        elif mode == "revoked_after_preflight":
            assert not native_events and not verifier_inputs
            assert terminal["state"] == "FAILED" and "STALE_REVISION" in terminal["reason"], terminal["reason"]
        elif mode in {"cancel", "takeover"}:
            assert native_events == []
            assert terminal["state"] == ("CANCELLED" if mode == "cancel" else "TAKEN_OVER"), terminal["reason"]
            assert terminal["failure_count"] == 0 and not verifier_inputs
        else:
            assert native_events == []
            assert terminal["state"] == "OBSERVATION_UNCERTAIN", terminal["reason"]
            assert terminal["failure_count"] == 0 and activation.activate_calls == 1
            facts = terminal["last_postcondition_verification"]["baseline_admission"]
            assert facts["compiled_execution"]["is_current"]
            assert facts["rejected_phase"] == "input_dispatch"
            last = facts["input_dispatch"]["last_check"]
            assert last["detail"] == ("input_run_identity_mismatch" if mode == "foreign_run" else "scene_expires_at_exceeded")
            assert input_results[0].metadata["input_not_issued"]
            assert not verifier_inputs
            if mode == "expired_after_preflight":
                assert facts["input_dispatch"]["first_check"]["admitted"]
                assert facts["input_dispatch"]["check_count"] >= 2
            assert len(observations) == 3  # no replacement of final Before/post-observe/retry
    finally:
        service.close(); host.shutdown(timeout=3)


def test_input_refusal_is_not_reported_as_executed_even_if_flow_succeeded():
    reason = "PRACTICE_SESSION_CAUSAL_BASELINE_INPUT_REJECTED"
    text = project_player1_terminal_human_summary({"session": {"session_id": "one", "terminal": True,
        "state": "OBSERVATION_UNCERTAIN", "reason": reason},
        "last_episode": {"outcome_class": "observation_uncertain", "outcome_reason": reason,
                         "canonical_lifecycle_state": "SUCCEEDED"}})
    assert "本次输入已阻断" in text and "动作已执行并完成" not in text


@pytest.mark.parametrize("path", ["ui.target.ready", "player.meter"])
@pytest.mark.parametrize("mode", ["reused_frame", "changed_chain", "changed_source", "revoked_permission"])
def test_preparation_cannot_authorize_an_invalid_final_before(tmp_path, monkeypatch, path, mode):
    service, permission, host, _, inbox = _service(tmp_path)
    for method in ("health", "snapshot"):
        setattr(host, method, MethodType(getattr(ResidentApplicationHost, method), host))
    real_inbox = ResidentRequestInbox(host, project_root=tmp_path)
    submissions = []
    class DryRunInbox:
        def submit(self, request):
            result = real_inbox.submit(replace(request, run=replace(request.run, execution_mode="dry_run")))
            submissions.append(result)
            return result
    service._inbox = DryRunInbox()
    samples = []
    source_revision = [1]
    monkeypatch.setattr(host, "environment_snapshot", lambda: {
        "source_blueprint_path": "recorded-source", "configured_source_identity": {"revision": source_revision[0]}})
    def observe():
        sample = scene(time.monotonic(), frame=str(len(samples)))
        sample.update(ui={"target": {"ready": False}}, player={"meter": .1})
        if len(samples) == 2:
            if mode == "reused_frame": sample = deepcopy(samples[1])
            if mode == "changed_source": source_revision[0] = 2
            if mode == "revoked_permission": permission.reject_on_call = len(permission.calls) + 1
        samples.append(deepcopy(sample))
        return {"ok": True, "scene_state": sample}
    recording_observation_port(host, observe)
    if mode == "changed_chain":
        monkeypatch.setattr(service._final_admission, "revalidate", lambda **_: SimpleNamespace(
            admitted=False, reason="SA2_FRESH_REPLAN_CHANGED_PROPOSAL"))
    goal = _goal()
    goal["goal_predicate"]["scene_path"] = path
    if path == "player.meter": goal["goal_predicate"].update(operator="delta_gt", expected=.2)
    try:
        assert service.start(_request(goals=[goal], actions=1, failures=2)).accepted
        terminal = service.wait_terminal(timeout_s=3)
        assert terminal["terminal"] and terminal["state"] in {"FAILED", "OBSERVATION_UNCERTAIN"}
        assert len(submissions) == 1 and submissions[0].accepted
        snapshot = host.snapshot(submissions[0].run_id)
        assert snapshot.terminal and not dict(snapshot.receipt_summary).get("runner_started")
        assert terminal["failure_count"] == 0 and not host.health().active_run_id
        assert service._final_admission.calls == 1 and len(samples) == 3
        expected = {"reused_frame": "same_capture_observation", "changed_chain": "SA2_FRESH_REPLAN_CHANGED_PROPOSAL",
                    "changed_source": "PRODUCT_CONTEXT_LINEAGE_CHANGED", "revoked_permission": "PERMISSION_REJECTED"}
        assert expected[mode] in terminal["reason"]
    finally:
        service.close(); host.shutdown(timeout=3)


@pytest.mark.parametrize("change", ["none", "registry", "chain", "context"])
def test_sa2_revalidates_prepared_chain_without_rewriting_or_execution(tmp_path, monkeypatch, change):
    from tests.test_sa2_semantic_composition_cognition_final_admission import (
        _stack, _activate, _scene, _context, _entry)
    import automation_studio.cognition_semantic_composition_final_admission as sa2
    registry, _, activation, bridge = _stack(tmp_path)
    assert _activate(activation).activated
    envelope = activation.latest_proposal_envelope()
    # Any call to SC4 here would repeat the preparation work and fail the test.
    monkeypatch.setattr(sa2, "materialize_semantic_composition_proposal", lambda *_a, **_k: pytest.fail("Repeated static preparation"))
    sample, context = _scene(3, ready=change == "chain"), _context()
    if change == "registry": registry.entries.append(_entry(tmp_path, "capability.new", effect_path="other.done"))
    if change == "context": context = replace(context, environment_contract_id="other")
    result = bridge.revalidate(envelope=envelope, current_scene_state=sample,
        current_applicability_context=context, now_ms=3000)
    assert result.admitted is (change == "none")
    assert not result.materialized and result.materialization is None
    for key in ("execution_authority", "runtime_plan_authority", "runner_authority", "input_authority", "capture_authority"):
        assert result.to_dict()[key] is False
