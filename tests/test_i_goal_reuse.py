"""Persistent fixture library. Log-only bodies prove planning and execution, not world effects."""
from dataclasses import replace
import pytest

from automation_studio.behavior_promotion import BEHAVIOR_PROMOTION_CONTRACT, BEHAVIOR_PROMOTION_METADATA_SCHEMA
from automation_studio.canonical_application_run_service import CanonicalApplicationRunService
from automation_studio.cognition_semantic_composition_activation import CognitionSemanticCompositionActivation
from automation_studio.cognition_semantic_composition_final_admission import CognitionSemanticCompositionFinalAdmissionBridge
from automation_studio.learned_behavior_library import LearnedBehaviorLibraryRepository, LearnedBehaviorLibraryAdmittedAsset
from automation_studio.learned_capability_composition import resolve_goal_request, inspect_reuse_asset
from automation_studio.learned_capability_registry import LearnedCapabilityRegistryRepository
from automation_studio.learned_capability_semantic_index import LearnedCapabilitySemanticIndexRepository
from automation_studio.nodes import default_registry
from automation_studio.semantic_composition_product_closure import run_semantic_composition_product_closure
from tests.test_sc4_proposal_existing_composition_product_closure import _capability_asset, _predicate, _token
from tests.test_sa2_semantic_composition_cognition_final_admission import _scene, _context
from tests.test_s4_3b_next_session_installed_skill_reuse import installed, reuse
from tests.test_recognition_flight_recorder import canonical_run
from tests.test_canonical_yolo_action_target_product import FrameProvider


class WindowCapture(FrameProvider):
    """Isolated WGC contract double. No desktop pixels or physical input."""
    def capture_frame(self, **kwargs):
        return replace(super().capture_frame(**kwargs), source="window-test", metadata={"test_double": True})


@pytest.mark.parametrize("capture", [FrameProvider, WindowCapture])
def test_only_confirmed_clean_recognition_misses_can_replan(canonical_run, capture):
    from automation_studio.supervised_autonomous_practice import _can_replan_after_miss
    from automation_studio.product_run_viewmodel import freeze_value, thaw_value

    _, inputs, _, service, outcome, _ = canonical_run("vision.yolo_detect", None, capture=capture)
    snapshot = service.snapshot(outcome.receipt.run_id)
    assert snapshot.lifecycle_state == "FAILED" and not inputs.calls
    if capture is FrameProvider:
        assert not _can_replan_after_miss(snapshot)
        return
    assert _can_replan_after_miss(snapshot), outcome.receipt.failure_provenance
    for section, field, value in (
        ("terminal_cleanup_receipt", "terminal_input_release_confirmed", False),
        ("terminal_control", "stop_requested", True),
        ("failure_provenance", "evaluated_recognition_miss", False),
    ):
        receipt = thaw_value(snapshot.receipt_summary)
        receipt[section][field] = value
        assert not _can_replan_after_miss(replace(snapshot, receipt_summary=freeze_value(receipt)))


@pytest.fixture
def library(tmp_path):
    root = tmp_path / "library"
    assets = []
    for name, effect, requires in [
        ("c.outcome", "goal.done", "workspace.ready"),
        ("a.other", "other.done", ""),
        ("z.method", "workspace.ready", "state.open"),
        ("b.other", "goal.done", "state.conflict"),
        ("x.method", "workspace.ready", "state.open"),
        ("p.method", "state.open", ""),
    ]:
        entry = _capability_asset(root, name, effect_path=effect, admission_state="approved",
            required_predicates=([_predicate(requires, True), _predicate(requires, False)]
                                 if requires == "state.conflict" else [_predicate(requires, True)] if requires else []),
            promotion_metadata=dict(schema=BEHAVIOR_PROMOTION_METADATA_SCHEMA,
                                    contract=BEHAVIOR_PROMOTION_CONTRACT, behavior_revision_id=name))
        assets.append(LearnedBehaviorLibraryAdmittedAsset(
            name, "scope.sc4", name, _token(f"{name}:export:v1"), entry.revision, entry.content_hash,
            str(root / entry.blueprint_relative_path), str(root / entry.manifest_relative_path),
            entry.blueprint_sha256, entry.manifest_sha256, entry.blueprint_sha256, "policy.fixture",
            evidence_ids=("fixture",), package_id="test", package_version="1",
            package_content_hash=_token("package"), admission_record_id="test"))
    assert LearnedBehaviorLibraryRepository(root).register_admitted_assets(assets).ok
    return LearnedCapabilityRegistryRepository(root)


def test_goal_only_with_distractors_and_failed_alternative(library, tmp_path):
    rows = library.synchronize()["entries"]
    assert len(rows) == 6
    assert inspect_reuse_asset(library, rows[0])[1].planning_eligible
    with pytest.raises(ValueError, match="唯一"):
        resolve_goal_request("generic_action", library)
    goal = resolve_goal_request("请帮我 c.outcome！", library)
    context = replace(_context(), environment_contract_id="environment.sc4", learning_scope_id="scope.sc4")
    semantic = LearnedCapabilitySemanticIndexRepository(library.root, registry_repository=library)
    semantic.synchronize()
    activation = CognitionSemanticCompositionActivation(semantic_index=semantic)
    bridge = CognitionSemanticCompositionFinalAdmissionBridge(
        cognition_activation=activation, registry_repository=library, semantic_index=semantic,
        node_registry=default_registry())
    failed = set()

    def plan(n, ids):
        return activation.activate(**goal, scene_state=dict(_scene(n), state={"open": False}),
            product_context=context, goal_ref="goal.sa2", side_effect_policy="OBSERVE",
            permitted_ids=ids, failed_chains=frozenset(failed), monotonic_ms=lambda: 100)

    ids = tuple(row["capability_id"] for row in rows)
    assert not plan(1, ()).activated
    assert plan(1, ("b.other",)).reason == "SEMANTIC_CONFLICT_REJECTED"
    assert not plan(1, tuple(i for i in ids if i != "p.method")).activated
    for n in (2, 4):
        result = plan(n, ids)
        assert result.activated, result.reason
        envelope = activation.claim_latest_proposal().envelope
        steps = envelope.proposal.steps
        assert len(steps) == 3
        assert steps[0].capability_id == "p.method" and steps[-1].capability_id == "c.outcome"
        admitted = bridge.admit_and_materialize(
            envelope=envelope, current_scene_state=dict(_scene(n + 1), state={"open": False}),
            current_applicability_context=context, target_path=tmp_path / f"plan{n}.blueprint_v2.json",
            now_ms=2000)
        assert admitted.ok, admitted.to_dict()
        closed = run_semantic_composition_product_closure(
            admitted.materialization, application_service=CanonicalApplicationRunService())
        assert closed.ok and closed.canonical_outcome.receipt.unique_runner
        failed.add(tuple(step.entry_key for step in steps))
    assert len(failed) == 2
    assert plan(6, ids).reason == "NO_ALTERNATIVE_AFTER_UNOBSERVED_EFFECT"


def test_step_exclusion_tracks_declared_facts_not_frame_identity(library):
    semantic = LearnedCapabilitySemanticIndexRepository(library.root, registry_repository=library)
    semantic.synchronize()
    activation = CognitionSemanticCompositionActivation(semantic_index=semantic)
    context = replace(_context(), environment_contract_id="environment.sc4", learning_scope_id="scope.sc4")
    goal = resolve_goal_request("p.method", library)

    def plan(n, value, failed=()):
        return activation.activate(**goal, scene_state=dict(_scene(n), state={"open": value}, noise=n),
            product_context=context, goal_ref="goal.sa2", side_effect_policy="OBSERVE",
            permitted_ids=("p.method",), failed_chains=frozenset(failed), stepwise=True, monotonic_ms=lambda: 100)

    first = plan(1, "blocked")
    assert first.activated
    excluded = [(first.proposal["steps"][0]["state_key"],)]
    assert plan(2, "blocked", excluded).reason == "NO_ALTERNATIVE_AFTER_UNOBSERVED_EFFECT"
    assert plan(3, "ready", excluded).activated


def _permit(reuse, *extra_ids, max_actions=3):
    profile = reuse.profile.to_dict()
    del profile["content_hash"]
    profile["capability_ids"] = [reuse.entry.capability_id, *extra_ids]
    reuse.request["goals"][0]["capability_ids"] = profile["capability_ids"]
    profile["budget"].update(max_actions=max_actions, max_failures=2)
    updated = reuse.permission.upsert_profile(profile, expected_profile_revision=reuse.profile.profile_revision)
    reuse.request.update(expected_permission_revision=updated.profile_revision,
                         expected_permission_content_hash=updated.content_hash, requested_budget=updated.budget.to_dict())


@pytest.mark.parametrize("multi", [False, True])
def test_ap1_switches_on_fresh_negative_observation(reuse, tmp_path, multi):
    from tests.test_v4_500_0_verified_gameplay_skill_binding import _services

    service, ref, *_ = _services(tmp_path, key="b")
    goal = reuse.request["goals"][0]
    predicate = goal["goal_predicate"]
    other = "capability.generic.secondary"
    candidate = service.verify(
        body_action_ref=ref, backend_id="targeted_win32_message", capability_id=other,
        display_name="Second method", goal_intent=goal["goal_intent"],
        expected_postcondition={k: predicate[k] for k in ("scene_path", "operator", "expected", "require_fresh")},
        operator_confirmed_real_input=True)["candidate"]
    service.approve_and_admit(candidate_id=candidate["candidate_id"], expected_candidate_hash=candidate["candidate_hash"])
    _permit(reuse, other)
    if multi:
        reuse.request["goals"].insert(0, dict(goal, goal_spec_id="restricted", capability_ids=[reuse.entry.capability_id]))

    class World:
        def __bool__(self):
            return ord("B") in reuse.released_keys

    reuse.state.effect = World()
    assert reuse.session.start(reuse.request).accepted
    result = reuse.session.wait_terminal(timeout_s=15)
    assert result["state"] == "COMPLETED", result
    assert result["last_postcondition_verification"]["observed"]
    expected = [ord("A")] * (2 if multi else 1) + [ord("B")]
    assert reuse.released_keys == expected
    assert len(reuse.admissions) == len(reuse.outcomes) == len(expected)
    assert all(a.admitted and a.materialized for a in reuse.admissions)
    assert reuse.native_calls == [False, True] * len(expected)
    assert all(o.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"] for o in reuse.outcomes)
    assert [a.materialization.resolved_steps[0].capability_id for a in reuse.admissions] == (
        [reuse.entry.capability_id] * (len(expected) - 1) + [other])


def test_ap1_no_second_dispatch_without_an_alternative(reuse):
    reuse.state.effect = False
    _permit(reuse)
    assert reuse.session.start(reuse.request).accepted
    result = reuse.session.wait_terminal(timeout_s=15)
    assert result["state"] == "FAILED"
    assert "NO_ALTERNATIVE" in result["reason"]
    assert reuse.native_calls == [False, True]


def test_practice_form_uses_full_profile_without_starting(library, monkeypatch):
    from types import SimpleNamespace
    from PySide6.QtWidgets import QApplication, QLineEdit, QPushButton, QMessageBox
    from automation_studio.practice_control_center import open_practice_control_center

    app = QApplication.instance() or QApplication([])
    ids = [row["capability_id"] for row in library.synchronize()["entries"]]
    profile = dict(profile_id="test", capability_ids=ids)
    controller = SimpleNamespace(window_target_status=dict, practice_session_status=dict,
        learned_skill_library_snapshot=lambda **kw: library.library_repository.snapshot(),
        practice_permission_profiles=lambda: [profile])
    errors = []
    monkeypatch.setattr(QMessageBox, "critical", lambda *args: errors.append(args[-1]))
    dialog = open_practice_control_center(None, controller)
    buttons = {button.text(): button for button in dialog.findChildren(QPushButton)}
    buttons["载入选中配置"].click()
    fields = dialog.findChildren(QLineEdit)
    next(f for f in fields if "触发词" in f.placeholderText()).setText("c.outcome")
    buttons["从能力库填入目标"].click()
    assert not errors
    assert "goal.done" in [f.text() for f in fields]
    assert next(f for f in fields if "精确 capability_id" in f.placeholderText()).text() == ", ".join(ids)
    del profile["capability_ids"]
    invalid = open_practice_control_center(None, controller)
    invalid_buttons = {button.text(): button for button in invalid.findChildren(QPushButton)}
    invalid_buttons["载入选中配置"].click()
    invalid_buttons["从能力库填入目标"].click()
    assert "PP1 capability_ids" in errors[-1]
    invalid.close()
    dialog.close()
    app.processEvents()
