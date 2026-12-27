from copy import deepcopy
from types import SimpleNamespace

import pytest

from automation_studio.gameplay_trial_workbench import build_gameplay_goal_spec, project_player1_terminal_human_summary
from automation_studio.learned_capability_semantic_contract import normalize_scene_state_verification
from automation_studio.scene_state_postcondition_verification import (
    SceneStatePostconditionVerifier, SceneStatePostconditionVerificationError,
    normalize_scene_state_postcondition_contract,
)
from automation_studio.supervised_autonomous_practice import PracticeGoalSpec
from tests.test_s4_3b_next_session_installed_skill_reuse import reuse
from tests.test_learned_skill_membership_revocation import installed
from tests.test_project_semantic_observation_inspection import observation, window


class Clock:
    value = 1.0

    def monotonic(self):
        return self.value

    def sleep(self, seconds):
        self.value += seconds


def scene(value=0.5, *, present=True, available=True, frame=0, generation=1):
    result = {
        "fresh": True, "frame_id": str(frame), "observed_at_ms": 1000 + frame,
        "observations": {"item": present, "meter_visible": available},
        "perception": {"frame_manifest": {"frame_id": str(frame), "materialization_id": "source.generic",
            "source_generation": generation, "window_generation": generation}},
    }
    if value is not None:
        result["measurements"] = {"level": {"value": value}}
    return result


class Host:
    def __init__(self, samples):
        self.samples = samples
        self.calls = 0
        self.lineage = "run.generic"

    def health(self):
        return {"active_run_id": "", "last_terminal_run_id": self.lineage}

    def snapshot(self, run_id):
        return SimpleNamespace(run_id=run_id, terminal=True, receipt_summary=tuple({
            "run_id": run_id, "runner_run_id": run_id, "runner_started": True,
            "identity_match": True, "run_state": "completed", "run_started_monotonic": 1.0}.items()))

    def observe_environment_fresh_once(self):
        self.calls += 1
        sample = deepcopy(self.samples[min(self.calls - 1, len(self.samples) - 1)])
        sample.setdefault("frame_id", str(self.calls))
        return {"ok": True, "scene_state": sample, "observation_session_id": "session.generic"}


def leaf(path, value):
    return {"scene_path": path, "operator": "eq", "expected": value, "require_fresh": True}


def policy(**overrides):
    return {"verification_window_ms": 300, "sample_interval_ms": 100,
            "min_usable_samples": 2, "min_confirmations": 2, "numeric_deadband": 0.01, **overrides}


def request(**overrides):
    return {"run": {"run_id": "run.generic"}, "before_scene_state": scene(),
            "expected_postcondition": {"scene_path": "measurements.level.value", "operator": "delta_gte",
                "expected": 0.02, "require_fresh": True, "verification_policy": policy(**overrides)}}


def verify(samples, **overrides):
    clock = Clock()
    host = Host(samples)
    verifier = SceneStatePostconditionVerifier(host, monotonic_fn=clock.monotonic, sleep_fn=clock.sleep)
    return verifier.verify(request(**overrides)), host, clock


@pytest.mark.parametrize("values,outcome", [
    ([0.6, 0.6], "CONFIRMED"),
    ([0.5, 0.7, 0.5], "NOT_OBSERVED"),
    ([0.501, 0.502, 0.503], "NOT_OBSERVED"),
    ([0.5, 0.5, 0.5], "NOT_OBSERVED"),
    ([None, None, None], "OBSERVATION_UNCERTAIN"),
    ([None, 0.6, 0.6], "CONFIRMED"),
    ([0.6, None, 0.6], "NOT_OBSERVED"),
])
def test_temporal_numeric_samples(values, outcome):
    result, host, clock = verify([scene(v, frame=i + 1) for i, v in enumerate(values)])
    assert result["outcome"] == outcome, result
    assert result["observed"] is (outcome == "CONFIRMED")
    assert host.calls <= 3 and clock.value <= 1.301
    assert result["second_runner"] is False and result["second_capture_producer"] is False


def test_deadband_prevents_tiny_positive_threshold_success():
    req = request(numeric_deadband=0.01)
    req["expected_postcondition"]["expected"] = 0.001
    host = Host([scene(0.504, frame=1), scene(0.505, frame=2), scene(0.503, frame=3)])
    clock = Clock()
    result = SceneStatePostconditionVerifier(host, monotonic_fn=clock.monotonic, sleep_fn=clock.sleep).verify(req)
    assert result["outcome"] == "NOT_OBSERVED" and result["confirmation_count"] == 0
    assert all(s["noise_only"] for s in result["samples"])


@pytest.mark.parametrize("invalid", [float("nan"), float("inf"), "broken", True])
def test_nonfinite_and_malformed_never_become_zero(invalid):
    result, _, _ = verify([scene(invalid, frame=i) for i in (1, 2, 3)])
    assert result["outcome"] == "OBSERVATION_UNCERTAIN"
    assert result["usable_sample_count"] == 0 and not result["observed"]


@pytest.mark.parametrize("invalid", [float("nan"), "broken", True])
@pytest.mark.parametrize("operator", ["ne", "gte"])
def test_numeric_policy_gates_share_strict_predicate_types(invalid, operator):
    gate = {"scene_path": "measurements.guard.value", "operator": operator, "expected": 0.5, "require_fresh": True}
    req = request(preconditions=[gate])
    req["before_scene_state"]["measurements"]["guard"] = {"value": invalid}
    contract = normalize_scene_state_postcondition_contract(req["expected_postcondition"])
    assert "PRECONDITION_NOT_SATISFIED" in SceneStatePostconditionVerifier.precondition_error(contract, req["before_scene_state"])
    samples = [scene(0.8, frame=i) for i in (1, 2, 3)]
    for sample in samples:
        sample["measurements"]["guard"] = {"value": invalid}
    req = request(availability=[gate])
    req["before_scene_state"]["measurements"]["guard"] = {"value": 0.8}
    clock = Clock()
    result = SceneStatePostconditionVerifier(Host(samples), monotonic_fn=clock.monotonic, sleep_fn=clock.sleep).verify(req)
    assert result["outcome"] == "OBSERVATION_UNCERTAIN" and result["usable_sample_count"] == 0


@pytest.mark.parametrize("explicit", [False, True])
def test_disappearance_requires_explicit_alternative_and_pre_action_presence(explicit):
    alternatives = [{**leaf("observations.item", False), "before_expected": True}] if explicit else []
    result, _, _ = verify([scene(None, present=False, frame=i) for i in (1, 2, 3)], alternatives=alternatives)
    assert result["outcome"] == ("CONFIRMED" if explicit else "OBSERVATION_UNCERTAIN")
    if explicit:
        assert result["confirmed_branch"] == 1 and result["confirmation_count"] == 2


def test_one_disappearance_then_reappearance_does_not_succeed():
    result, _, _ = verify([scene(present=v, frame=i + 1) for i, v in enumerate([False, True, True])],
                          alternatives=[{**leaf("observations.item", False), "before_expected": True}])
    assert result["outcome"] == "NOT_OBSERVED" and result["confirmation_count"] == 1


def test_availability_is_independent_of_present_target_and_scalar_zero():
    result, _, _ = verify([scene(0.8, available=False, frame=i) for i in (1, 2, 3)],
                          availability=[leaf("observations.meter_visible", True)])
    assert result["outcome"] == "OBSERVATION_UNCERTAIN" and result["usable_sample_count"] == 0


def test_transient_failed_observation_does_not_invent_generation_change():
    samples = [scene(0.8, frame=i) for i in (1, 2, 3)]
    for sample in samples:
        sample["perception"]["frame_manifest"]["metadata"] = {"product_binding_generation": 4}
    host = Host(samples)
    observe = host.observe_environment_fresh_once

    def temporarily_unavailable():
        if host.calls == 0:
            host.calls += 1
            return {"ok": False, "reason": "CAPTURE_TEMPORARILY_UNAVAILABLE"}
        return observe()

    host.observe_environment_fresh_once = temporarily_unavailable
    req = request()
    req["before_scene_state"]["perception"]["frame_manifest"]["metadata"] = {"product_binding_generation": 4}
    clock = Clock()
    result = SceneStatePostconditionVerifier(host, monotonic_fn=clock.monotonic, sleep_fn=clock.sleep).verify(req)
    assert result["outcome"] == "CONFIRMED", result
    assert host.calls == 3 and result["usable_sample_count"] == 2
    assert result["samples"][0]["usable"] is False


def test_interval_clock_advance_does_not_request_negative_sleep():
    ticks = iter((1.0, 1.05, 1.2, 1.3))
    sleeps = []
    verifier = SceneStatePostconditionVerifier(Host([]), monotonic_fn=lambda: next(ticks), sleep_fn=sleeps.append)
    verifier._wait_interval(0.1, 2.0)
    assert sleeps == [0.0]


def test_duplicate_frames_are_not_confirmations():
    result, host, _ = verify([scene(0.8, frame=1)])
    assert result["outcome"] == "OBSERVATION_UNCERTAIN" and result["usable_sample_count"] == 1
    assert host.calls == 3


def test_generation_change_and_lineage_change_stop_without_more_observations():
    result, host, _ = verify([scene(0.8, frame=1, generation=2)])
    assert result["reason"] == "SCENE_POSTCONDITION_GENERATION_CHANGED" and host.calls == 1
    host = Host([scene(0.8, frame=1)])
    host.lineage = "other.run"
    result = SceneStatePostconditionVerifier(host).verify(request())
    assert "LINEAGE" in result["reason"] and host.calls == 0


def test_cancellation_is_a_safe_observation_boundary():
    host = Host([scene(0.8, frame=1)])
    result = SceneStatePostconditionVerifier(host, cancel_requested=lambda: True).verify(request())
    assert result["outcome"] == "OBSERVATION_UNCERTAIN" and host.calls == 0
    assert result["reason"] == "SCENE_POSTCONDITION_VERIFICATION_CANCELLED"


def test_late_positive_does_not_replace_two_in_window_negatives():
    clock = Clock()
    host = Host([scene(frame=1), scene(frame=2), scene(0.8, frame=3)])
    observe = host.observe_environment_fresh_once

    def sample():
        if host.calls == 2:
            clock.value += 1
        return observe()

    host.observe_environment_fresh_once = sample
    result = SceneStatePostconditionVerifier(host, monotonic_fn=clock.monotonic, sleep_fn=clock.sleep).verify(request())
    assert host.calls == 3 and result["sample_count"] == 2
    assert result["outcome"] == "NOT_OBSERVED"
    assert result["scene_state"]["frame_id"] == "2"


def test_window_excludes_late_result_and_does_not_spawn_timeout_worker():
    clock = Clock()
    host = Host([scene(0.8, frame=1)])
    observe = host.observe_environment_fresh_once
    def late():
        clock.value += 1
        return observe()
    host.observe_environment_fresh_once = late
    result = SceneStatePostconditionVerifier(host, monotonic_fn=clock.monotonic, sleep_fn=clock.sleep).verify(request())
    assert host.calls == 1 and not result["observed"] and result["sample_count"] == 0
    assert result["reason"] == "SCENE_POSTCONDITION_VERIFICATION_WINDOW_EXHAUSTED"


@pytest.mark.parametrize("change", [
    {"verification_window_ms": 30001}, {"sample_interval_ms": 0},
    {"min_confirmations": 1}, {"min_usable_samples": True},
    {"numeric_deadband": float("nan")}, {"numeric_deadband": -1},
    {"min_confirmations": 4}, {"unknown": True},
    {"alternatives": [leaf("observations.item", False)]},
])
def test_typed_policy_fail_closed(change):
    req = request(**change)
    with pytest.raises(SceneStatePostconditionVerificationError):
        normalize_scene_state_postcondition_contract(req["expected_postcondition"])


def test_policy_contract_round_trip_without_rewriting_old_facts():
    compact = request()["expected_postcondition"]
    fact = normalize_scene_state_verification(compact)
    assert fact.to_dict()["verification_policy"]["min_confirmations"] == 2
    old = {k: v for k, v in compact.items() if k != "verification_policy"}
    assert set(normalize_scene_state_postcondition_contract(old)) == {"scene_path", "operator", "expected", "require_fresh", "settle_seconds"}
    goal = build_gameplay_goal_spec({**old, "verification_policy": policy(), "goal_spec_id": "goal.generic",
        "goal_intent": "adjust_level", "composition_family": "atomic", "side_effect_policy": "SEND_INPUT", "capability_ids": ["capability.generic"]})
    loaded = PracticeGoalSpec.from_dict(goal).to_dict()
    assert loaded["verification_policy"]["min_confirmations"] == 2
    assert "verification_policy" not in loaded["goal_predicate"]


def test_legacy_single_predicate_still_requests_exactly_one_scene():
    host = Host([scene(0.8, frame=1)])
    req = request()
    req["expected_postcondition"].pop("verification_policy")
    result = SceneStatePostconditionVerifier(host, monotonic_fn=Clock().monotonic).verify(req)
    assert result["observed"] and host.calls == 1 and len(result["evidence_refs"]) == 1


@pytest.mark.parametrize("missing", [False, True])
def test_real_canonical_isolated_reuse_issues_once_and_separates_uncertainty(reuse, missing):
    library_bytes = reuse.library.path.read_bytes()
    blueprint_path = reuse.registry.resolve_blueprint_path(reuse.entry)
    blueprint_bytes = blueprint_path.read_bytes()
    reuse.state.effect = False
    reuse.request["goals"][0]["verification_policy"] = policy()
    if missing:
        observe = reuse.host.observe_environment_fresh_once
        def missing_after():
            result = observe()
            if reuse.native_calls:
                result.scene_state.clear()
                result.scene_state.update({"fresh": True, "frame_id": f"missing.{len(reuse.state.observations)}"})
            return result
        reuse.host.observe_environment_fresh_once = missing_after
    assert reuse.session.start(reuse.request).accepted
    result = reuse.session.wait_terminal(timeout_s=15)
    assert len(reuse.outcomes) == 1 and reuse.native_calls == [False, True]
    assert result["action_count"] == 1
    assert reuse.library.path.read_bytes() == library_bytes
    assert blueprint_path.read_bytes() == blueprint_bytes
    assert reuse.outcomes[0].unique_runner and reuse.outcomes[0].receipt.runner_started
    if missing:
        assert result["state"] == "OBSERVATION_UNCERTAIN" and result["failure_count"] == 0, result
        assert reuse.episodes.recent()["records"][-1]["outcome"]["class"] == "observation_uncertain"
    else:
        assert result["state"] == "FAILED" and result["failure_count"] == 1, result


def test_precondition_absent_never_submits_input(reuse):
    reuse.request["goals"][0]["verification_policy"] = policy(preconditions=[leaf("observations.item", True)])
    assert reuse.session.start(reuse.request).accepted
    result = reuse.session.wait_terminal(timeout_s=15)
    assert "PRECONDITION_NOT_SATISFIED" in result["reason"]
    assert reuse.native_calls == [] and reuse.outcomes == [] and result["action_count"] == 0


@pytest.mark.parametrize("disappearance", [False, True])
def test_canonical_reuse_confirms_multiple_fresh_scenes_without_reissuing_action(reuse, disappearance):
    library_bytes = reuse.library.path.read_bytes()
    policy_value = policy()
    if disappearance:
        policy_value.update(preconditions=[leaf("observations.item", True)],
                            alternatives=[{**leaf("observations.item", False), "before_expected": True}])
        reuse.state.effect = False
        observe = reuse.host._environment_context.observe_fresh_once
        def observation():
            result = observe()
            result.scene_state["observations"] = {"item": not bool(reuse.native_calls)}
            return result
        from tests.ic5_fixtures import recording_observation_port
        recording_observation_port(reuse.host, observation)
    reuse.request["goals"][0]["verification_policy"] = policy_value
    assert reuse.session.start(reuse.request).accepted
    result = reuse.session.wait_terminal(timeout_s=15)
    verification = result["last_postcondition_verification"]
    assert result["state"] == "COMPLETED", result
    assert verification["outcome"] == "CONFIRMED" and verification["confirmation_count"] == 2
    assert verification["confirmed_branch"] == int(disappearance)
    assert len(reuse.outcomes) == 1 and reuse.native_calls == [False, True]
    assert reuse.library.path.read_bytes() == library_bytes
    assert result["action_count"] == 1 and result["failure_count"] == 0


def test_ui_projects_formal_uncertainty_and_sample_diagnostics():
    result, _, _ = verify([scene(None, frame=i) for i in (1, 2, 3)])
    text = project_player1_terminal_human_summary({"session": {"session_id": "session.test", "terminal": True,
        "state": "OBSERVATION_UNCERTAIN", "last_postcondition_verification": result}})
    assert "UNCERTAIN" in text and "有效样本 0/3" in text and "不会自动重复动作" in text


@pytest.mark.parametrize("change", ["none", "source", "target", "unavailable"])
def test_on_demand_session_reset_uses_pinned_product_context_not_frame_counter(change):
    samples = [scene(0.8, frame=0) for _ in range(2)]
    for index, sample in enumerate(samples):
        sample["perception"]["frame_manifest"]["materialization_id"] = f"materialization.{index}"
    host = Host(samples)
    snapshot = {"source_blueprint_path": "observation.json", "configured_source_identity": {"sha256": "source.exact"},
                "window_target_lineage": {"binding_generation": 1, "window_generation": 1}}
    host.environment_snapshot = lambda: deepcopy(snapshot)
    req = request()
    req["before_observation_context"] = SceneStatePostconditionVerifier.observation_context(host)
    observe = host.observe_environment_fresh_once
    def observation():
        value = observe()
        value.update(source_blueprint_path="observation.json", session_summary={"source_identity": {"sha256": "source.exact"}})
        if change == "source":
            value["session_summary"]["source_identity"]["sha256"] = "other.source"
        elif change == "target":
            snapshot["window_target_lineage"]["binding_generation"] = 2
        elif change == "unavailable":
            host.environment_snapshot = lambda: (_ for _ in ()).throw(ValueError("unavailable"))
        return value
    host.observe_environment_fresh_once = observation
    clock = Clock()
    result = SceneStatePostconditionVerifier(host, monotonic_fn=clock.monotonic, sleep_fn=clock.sleep).verify(req)
    assert result["outcome"] == ("CONFIRMED" if change == "none" else "OBSERVATION_UNCERTAIN")
    assert host.calls == (2 if change == "none" else 1)


def test_rematerialization_without_formal_context_is_not_generation_permission():
    sample = scene(0.8, frame=1)
    sample["perception"]["frame_manifest"]["materialization_id"] = "replacement"
    result, host, _ = verify([sample])
    assert result["reason"] == "SCENE_POSTCONDITION_PRODUCT_CONTEXT_REQUIRED" and host.calls == 1


def test_boolean_disappearance_does_not_treat_missing_or_zero_as_false():
    samples = [scene(None, present=value, frame=i + 1) for i, value in enumerate([None, 0, "false"])]
    result, _, _ = verify(samples, alternatives=[{**leaf("observations.item", False), "before_expected": True}])
    assert result["outcome"] == "OBSERVATION_UNCERTAIN" and result["usable_sample_count"] == 0


def test_negative_delta_uses_same_deadband_and_scalar_path():
    req = request()
    req["expected_postcondition"].update(operator="delta_lte", expected=-0.02)
    host = Host([scene(0.4, frame=1), scene(0.4, frame=2)])
    clock = Clock()
    result = SceneStatePostconditionVerifier(host, monotonic_fn=clock.monotonic, sleep_fn=clock.sleep).verify(req)
    assert result["outcome"] == "CONFIRMED" and result["transition_delta"] == pytest.approx(-0.1)


def test_overflowing_delta_is_not_finite_evidence():
    req = request()
    req["before_scene_state"] = scene(-1e308)
    host = Host([scene(1e308, frame=i) for i in (1, 2, 3)])
    clock = Clock()
    result = SceneStatePostconditionVerifier(host, monotonic_fn=clock.monotonic, sleep_fn=clock.sleep).verify(req)
    assert result["outcome"] == "OBSERVATION_UNCERTAIN" and result["usable_sample_count"] == 0


def test_active_run_handoff_cannot_exceed_temporal_window():
    host = Host([scene(0.8, frame=1)])
    host.health = lambda: {"active_run_id": "run.generic"}
    clock = Clock()
    result = SceneStatePostconditionVerifier(host, monotonic_fn=clock.monotonic, sleep_fn=clock.sleep).verify(request())
    assert result["outcome"] == "OBSERVATION_UNCERTAIN" and host.calls == 0
    assert clock.value <= 1.311


def test_remaining_practice_budget_shortens_observation_without_new_worker():
    req = request()
    req["remaining_verification_budget_ms"] = 50
    host = Host([scene(0.8, frame=1)])
    clock = Clock()
    result = SceneStatePostconditionVerifier(host, monotonic_fn=clock.monotonic, sleep_fn=clock.sleep).verify(req)
    assert result["outcome"] == "OBSERVATION_UNCERTAIN" and host.calls == 1
    assert result["diagnostics"]["effective_verification_window_ms"] == 50


def test_alternative_acceptance_cannot_install_primary_numeric_promise():
    from automation_studio.verified_gameplay_skill_binding import build_verified_gameplay_semantic_contract, VerifiedGameplaySkillBindingError
    with pytest.raises(VerifiedGameplaySkillBindingError, match="ALTERNATIVE_EFFECT_NOT_A_PRIMARY_PROMISE"):
        build_verified_gameplay_semantic_contract(goal_intent="adjust_level", environment_contract_id="environment.generic",
            body_action_ref="body.generic", physical_control="x",
            expected_postcondition=request(alternatives=[{**leaf("observations.item", False), "before_expected": True}])["expected_postcondition"])


def test_alternative_verification_manifest_is_not_a_planner_primary_effect():
    from tests.test_sc1_semantic_capability_contract_normalization import _manifest
    from automation_studio.learned_capability_semantic_contract import project_learned_capability_semantics
    compact = request(alternatives=[{**leaf("observations.item", False), "before_expected": True}])["expected_postcondition"]
    effect = {k: v for k, v in compact.items() if k in {"scene_path", "operator", "expected"}}
    manifest = _manifest("cap.generic", verification=compact, effect_signature={"kind": "verified_scene_state_transition", **effect})
    projection = project_learned_capability_semantics(manifest)
    assert not projection.planning_eligible
    assert "verification_alternative_does_not_prove_primary_effect" in projection.ineligibility_reasons


def test_verified_skill_policy_uses_existing_pre_input_gate_and_manifest_preconditions():
    from automation_studio.verified_gameplay_skill_binding import build_verified_gameplay_semantic_contract
    compact = request(preconditions=[leaf("observations.item", True)],
                      availability=[leaf("observations.meter_visible", True)])["expected_postcondition"]
    semantic = build_verified_gameplay_semantic_contract(goal_intent="adjust_level", environment_contract_id="environment.generic",
        body_action_ref="body.generic", physical_control="x", expected_postcondition=compact)
    required = [p["scene_path"] for p in semantic["preconditions"] if p["kind"] == "scene_state_predicate"]
    assert required == ["observations.item", "observations.meter_visible"]


def test_malformed_numeric_inequality_is_uncertain_not_a_different_number():
    req = request()
    req["expected_postcondition"].update(operator="ne", expected=0.5)
    host = Host([scene("malformed", frame=i) for i in (1, 2, 3)])
    clock = Clock()
    result = SceneStatePostconditionVerifier(host, monotonic_fn=clock.monotonic, sleep_fn=clock.sleep).verify(req)
    assert result["outcome"] == "OBSERVATION_UNCERTAIN" and result["usable_sample_count"] == 0


def test_frozen_authoring_pixel_has_no_capture_and_respects_stride():
    from automation_studio.gameplay_trial_workbench import frozen_meter_pixel_rgb, GameplayTrialWorkbenchError
    data = bytes([1, 2, 3, 4, 5, 6, 0, 0, 7, 8, 9, 10, 11, 12, 0, 0])
    frame = SimpleNamespace(pixel_format="RGB", width=2, height=2, stride=8, buffer=data)
    assert frozen_meter_pixel_rgb(frame, 1, 1) == (10, 11, 12)
    assert frame.buffer == data
    with pytest.raises(GameplayTrialWorkbenchError):
        frozen_meter_pixel_rgb(frame, 2, 0)


@pytest.mark.parametrize("value", [float("nan"), float("inf"), "invalid", True])
def test_nonfinite_baseline_rejected_at_existing_pre_input_gate(value):
    from automation_studio.supervised_autonomous_practice import SupervisedAutonomousPracticeSessionService
    goal = PracticeGoalSpec.from_dict({"goal_spec_id": "goal.generic",
        "goal_predicate": {"scene_path": "measurements.level.value", "operator": "delta_gte", "expected": 0.02},
        "goal_intent": "adjust_level", "composition_family": "atomic", "side_effect_policy": "SEND_INPUT",
        "capability_ids": ["capability.generic"], "verification_policy": policy()})
    assert "BASELINE_NUMERIC_REQUIRED" in SupervisedAutonomousPracticeSessionService._transition_goal_baseline_error(goal, scene(value))


@pytest.mark.parametrize("missing_when_reopened", [False, True])
def test_normal_qt_goal_authoring_round_trips_policy_without_runtime_authority(window, observation, monkeypatch, tmp_path, request, missing_when_reopened):
    from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QPushButton, QSpinBox, QTableWidget
    from automation_studio import gameplay_trial_workbench as surface
    from PySide6.QtGui import QFont, QFontDatabase
    app = QApplication.instance()
    original_font = app.font()
    font_id = QFontDatabase.addApplicationFont("C:/Windows/Fonts/msyh.ttc")
    families = QFontDatabase.applicationFontFamilies(font_id)
    if families:
        app.setFont(QFont(families[0], 9))
        request.addfinalizer(lambda: app.setFont(original_font))
        request.addfinalizer(lambda: QFontDatabase.removeApplicationFont(font_id))
    profile = {"profile_id": "inspection.pp1", "profile_revision": 1, "enabled": True,
               "capability_ids": ["inspection.capability"], "allowed_side_effect_policies": ["SEND_INPUT"]}
    catalog = {"available": True, "matches": [{"entry": {
        "entry_key": "inspection.entry", "capability_id": "inspection.capability", "display_name": "Verified inspection effect",
        "side_effect_policy": "SEND_INPUT", "intent_family": "gameplay", "intent_signature": {"allowed_goal_intents": ["inspect"]},
        "effect_signature": {"kind": "verified_scene_state_transition", "scene_path": observation.path, "operator": "eq", "expected": observation.value},
        "applicability": {"composition_family": "gameplay_interaction", "allowed_goal_intents": ["inspect"]}}}],
        "eligibility": {"items": [{"entry_key": "inspection.entry", "selectable_for_pp1": True}]}}
    monkeypatch.setattr(window.controller, "practice_permission_profiles", lambda: [profile])
    monkeypatch.setattr(window.controller, "learned_capability_catalog", lambda **kwargs: deepcopy(catalog))
    captures = []
    builder = surface.build_gameplay_goal_spec
    def build(draft):
        result = builder(draft)
        captures.append(deepcopy(result))
        return result
    monkeypatch.setattr(surface, "build_gameplay_goal_spec", build)
    visits = []
    def interact(editor):
        visits.append(editor)
        assert editor.windowTitle() == "设置试跑目标"
        target = editor.findChild(QComboBox, "effect_target_presence")
        assert target.findData(observation.path) > 0
        if len(visits) == 1:
            target.setCurrentIndex(target.findData(observation.path))
            editor.findChild(QCheckBox, "effect_allow_disappearance").setChecked(True)
            editor.findChild(QDoubleSpinBox, "effect_numeric_deadband").setValue(0.02)
        else:
            assert target.currentData() == observation.path
            assert editor.findChild(QCheckBox, "effect_allow_disappearance").isChecked()
            assert editor.findChild(QDoubleSpinBox, "effect_numeric_deadband").value() == 0.02
        editor.resize(680, 560)
        editor.show()
        QApplication.instance().processEvents()
        buttons = editor.findChild(QDialogButtonBox)
        assert buttons.geometry().bottom() <= editor.height()
        assert editor.grab().save(str(tmp_path / "effect_goal_editor.png"))
        return QDialog.DialogCode.Accepted
    monkeypatch.setattr(QDialog, "exec", interact)
    window.dialog.findChild(QPushButton, "gameplayRefreshPermissions").click()
    next(b for b in window.dialog.findChildren(QPushButton) if b.text() == "+ 添加目标").click()
    assert window.errors == []
    goal_table = next(t for t in window.dialog.findChildren(QTableWidget) if t.columnCount() == 4 and t.horizontalHeaderItem(0).text() == "目标 ID")
    goal_table.selectRow(0)
    if missing_when_reopened:
        observation.environment["last_observation"] = {}
    next(b for b in window.dialog.findChildren(QPushButton) if b.text() == "编辑目标").click()
    assert window.errors == [] and len(visits) == 2
    policy_value = captures[-1]["verification_policy"]
    assert policy_value["verification_window_ms"] == 5000
    assert policy_value["min_confirmations"] == 3 and policy_value["numeric_deadband"] == 0.02
    assert policy_value["alternatives"][0]["scene_path"] == observation.path
    assert policy_value["preconditions"] == policy_value["availability"]
    assert not any(op in window.requests for op in ("observe_once", "practice_session_start", "configure_environment"))
