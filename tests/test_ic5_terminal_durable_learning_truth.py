from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
import threading
import time

import pytest

from automation_studio.action_effect_verification import terminal_receipt_truth
from automation_studio.behavior_learning import BehaviorLearningEvidenceStore, VERIFIED_SUCCESS, VERIFIED_FAILURE, extract_behavior_learning_evidence
from automation_studio.behavior_learning_repository import DurableBehaviorLearningRepository
from automation_studio.blueprint_runtime_product import RuntimeServiceBundle
from automation_studio.blueprint_v2 import save_blueprint_v2
from automation_studio.canonical_application_run_service import CanonicalApplicationRunService, CanonicalApplicationRunRequest
from automation_studio.identity_memory_repository import sha256_payload
from automation_studio.strategy_memory import VerifiedStrategyMemoryStore, build_seed_episode
from automation_studio.strategy_memory_repository import DurableStrategyRepository
from tests.ic5_fixtures import scene, typed_verification
from tests.test_phase13a_behavior_learning_evidence import _project

ROOT = Path(__file__).resolve().parents[1]
REGRESSION_META = {
    "tiers": ("focused", "integration_closure"), "area": "terminal_durable_learning_truth",
    "serial": True, "parallel_safe": False, "writes": ("tmp_path",),
    "source_chain": True, "materializes_shared_artifact": False,
}
FAMILIES = ("panel_open", "scalar_increase")


def _scenario(tmp_path, family, *, condition="positive", store=None, strategy_memory_store=None):
    project = _project(goal_id="goal." + family)
    path = tmp_path / (family + ".blueprint_v2.json")
    field, initial, target = ("ui.panel_open", False, True) if family == "panel_open" else ("player.hp", 1.0, 2.5)
    verify = next(n for n in project.nodes if n.spec == "perception.verify_action_effect")
    verify.params.update(scene_path=field, expected_value=target, timeout_ms=25)
    project.meta["self_authoring_environment_contract"]["verification"].update(scene_path=field, expected=target)
    next(n for n in project.nodes if n.spec == "input.key_press").params["key"] = "m" if family == "panel_open" else "h"
    save_blueprint_v2(project, path)
    state = {"value": target if condition == "already" else initial, "issued": 0.0, "calls": 0}
    owner = CanonicalApplicationRunService(behavior_learning_store=store, strategy_memory_store=strategy_memory_store)
    def observe(**_):
        return {"ok": True, "scene_state": observation("pre")}
    def observation(frame):
        value = scene(False, frame=frame)
        parent, key = field.split(".")
        value[parent] = {key: state["value"]}
        if frame != "pre":
            if condition == "stale": value["fresh"] = False
            if condition == "foreign_run": value["application_run_id"] = "foreign"
            if condition == "foreign_action": value["action_id"] = "foreign"
            if condition == "generation": value["perception"]["frame_manifest"]["source_generation"] = 99
        return value
    def awaiter(**_):
        while time.monotonic() <= state["issued"]:
            time.sleep(.002)
        if condition == "missing": return {"ok": False, "status": "uncertain", "scene_state": {}}
        after = observation("post")
        return {"ok": True, "status": "fresh", "scene_state": after, "frame_manifest": after["perception"]["frame_manifest"]}
    def recording_input(node, plan):
        state["calls"] += 1
        state["issued"] = time.monotonic()
        if condition not in {"negative", "already", "missing"}: state["value"] = target
        control = owner._active[next(iter(owner.active_run_ids()))].control
        if condition in {"cancel", "stop", "timeout"}:
            getattr(control, "request_" + condition)("IC5 injected exact interruption")
        if condition == "exception": raise RuntimeError("recording transport failed")
        return SimpleNamespace(ok=True, detail="recording", input_result={"ok": True, "action": "key_press", "backend": "recording",
            "dry_run": False, "metadata": {"physical_input_issued": True,
                "input_dispatch_issued_at_monotonic": state["issued"],
                "input_dispatch_issue_anchor_contract": "output_backend_input_dispatch_issued_monotonic_v0_1"}})
    services = RuntimeServiceBundle(input_executor=recording_input, scene_state_provider=observe,
        observation_barrier_awaiter=awaiter)
    return path, owner, services, state


@pytest.mark.parametrize("family", FAMILIES)
@pytest.mark.parametrize("entry", ("normal", "player2"))
def test_two_effect_families_share_owner_terminal_causal_truth_and_learning(tmp_path, family, entry):
    store = BehaviorLearningEvidenceStore(durable_repository=DurableBehaviorLearningRepository(tmp_path / "learning.json"))
    path, owner, services, state = _scenario(tmp_path, family, store=store)
    if entry == "normal":
        outcome = owner.run(CanonicalApplicationRunRequest(path, max_steps=100), services=services)
        run_id = outcome.run_id
    else:
        from tests.test_v4_434_0_be5_observe_think_act_verify_replan_closed_loop import _setup, _projection
        from automation_studio.brain_action_closed_loop import BrainActionClosedLoopCoordinator
        kernel, session, work, _, _ = _setup("ic5." + family)
        binding = BrainActionClosedLoopCoordinator.create_binding(binding_id="binding." + family,
            project_path=path, project_root=tmp_path, allowed_goal_refs=(session.goal_ref,))
        coordinator = BrainActionClosedLoopCoordinator(kernel, (binding,), project_root=tmp_path, application_run_owner=owner)
        admission = coordinator.admit_action(session_id=session.session_id, work_ref=work.work_ref,
            binding_id=binding.binding_id, current_projection=_projection(kernel, session.session_id, "ic5.admit"))
        result = coordinator.execute_admitted_action(admission.admission_id, services=services, max_steps=100)
        assert result.verified, result
        run_id = result.run_id
    receipt = owner.revalidate_terminal_evidence(run_id)
    truth = terminal_receipt_truth(receipt)
    assert truth["canonical_terminal"] and truth["body_clean"] and truth["verified_learning_eligible"]
    assert truth["effect_state"] == "VERIFIED" and truth["retry_safe"] is False
    assert receipt["terminal_cleanup_receipt"]["run_id"] == run_id
    assert state["calls"] == 1 and owner.active_run_ids() == ()
    assert len(store.evidence()) == 1 and store.evidence()[0].outcome == VERIFIED_SUCCESS
    assert store.evidence()[0].run_id == run_id and store.evidence()[0].canonical_owner_revalidated
    restarted = BehaviorLearningEvidenceStore(durable_repository=DurableBehaviorLearningRepository(tmp_path / "learning.json"))
    assert len(restarted.evidence()) == 1 and restarted.evidence()[0].terminal_receipt


@pytest.mark.parametrize("family", FAMILIES)
@pytest.mark.parametrize("condition", ("already", "stale", "foreign_run", "foreign_action", "generation", "missing", "cancel", "stop", "timeout", "exception"))
def test_inadmissible_or_interrupted_work_never_becomes_verified_learning(tmp_path, family, condition):
    store = BehaviorLearningEvidenceStore()
    path, owner, services, state = _scenario(tmp_path, family, condition=condition, store=store)
    outcome = owner.run(CanonicalApplicationRunRequest(path, max_steps=100), services=services)
    receipt = owner.revalidate_terminal_evidence(outcome.run_id, expected_receipt=outcome.receipt)
    truth = terminal_receipt_truth(receipt)
    assert not truth["verified_learning_eligible"] and truth["retry_safe"] is False
    assert truth["effect_state"] == "EFFECT_UNKNOWN"
    assert not store.evidence() and state["calls"] == 1
    if condition in {"cancel", "stop", "timeout"}:
        # A late positive observation cannot replace the immutable terminal.
        positive = typed_verification(receipt)
        assert not terminal_receipt_truth(receipt, postcondition_verification=positive)["verified_learning_eligible"]
        assert owner.revalidate_terminal_evidence(outcome.run_id, expected_receipt=outcome.receipt) == receipt


@pytest.mark.parametrize("family", FAMILIES)
def test_explicit_negative_records_failure_experience_without_success_or_promotion(tmp_path, family):
    store = BehaviorLearningEvidenceStore()
    path, owner, services, _ = _scenario(tmp_path, family, condition="negative", store=store)
    outcome = owner.run(CanonicalApplicationRunRequest(path, max_steps=100), services=services)
    truth = terminal_receipt_truth(outcome.receipt.to_dict())
    assert truth["effect_state"] == "REJECTED" and not truth["execution_succeeded"]
    assert len(store.evidence()) == 1 and store.evidence()[0].outcome == VERIFIED_FAILURE, {
        "learning_observation": store.snapshot().get("last_observation", {}),
        "receipt_error": outcome.receipt.error,
        "receipt_state": outcome.receipt.run_state,
        "semantic_verification": outcome.receipt.to_dict().get("semantic_verification", {}),
        "terminal_cleanup": outcome.receipt.to_dict().get("terminal_cleanup_receipt", {}),
    }
    assert store.snapshot()["promotion_enabled"] is False

    # A real negative verifier may attach its preceding failure to core.fail's
    # authored terminal reason. Only the exact canonical attribution is learnable.
    terminal = outcome.receipt.to_dict()
    provenance = dict(terminal.get("failure_provenance", {}) or {})
    assert provenance.get("authored_reason") == "SELF_AUTHORED_POSTCONDITION_FAILED"
    assert provenance.get("terminal_node_id") and provenance.get("cause_node_id")
    assert provenance.get("cause_reason")
    assert terminal["error"] == (
        f"{provenance['authored_reason']}; "
        f"cause[{provenance['cause_node_id']}/{provenance['cause_outcome']}]: "
        f"{provenance['cause_reason']}"
    )
    forged = deepcopy(terminal)
    forged["failure_provenance"]["cause_reason"] = "a_different_failure"
    evidence, reason = extract_behavior_learning_evidence(path, forged)
    assert evidence is None and reason == "terminal_outcome_not_attributable"


def test_completion_ui_provider_worker_and_feedback_strings_cannot_supply_effect_truth(tmp_path):
    from tests.ic5_fixtures import owned_run
    from tests.test_hd10d_human_demonstration_capability_candidate_evidence_binding import BLUEPRINT
    owner, outcome = owned_run(BLUEPRINT, "ic5.completion.only")
    receipt = outcome.receipt.to_dict()
    assert receipt["ok"] and receipt["run_state"] == "completed"
    receipt.update(ui_completed=True, provider_success=True, worker_exit=0, feedback="VERIFIED_SUCCESS")
    assert terminal_receipt_truth(receipt)["effect_state"] == "EFFECT_UNKNOWN"
    assert not terminal_receipt_truth(receipt)["verified_learning_eligible"]
    with pytest.raises(ValueError, match="RECEIPT_MISMATCH"):
        owner.revalidate_terminal_evidence(outcome.run_id, expected_receipt=receipt)


def test_forged_receipt_rehashed_proof_and_restart_cannot_substitute_owner_record(tmp_path):
    path, owner, services, _ = _scenario(tmp_path, "panel_open", condition="already")
    outcome = owner.run(CanonicalApplicationRunRequest(path, max_steps=100), services=services)
    forged = outcome.receipt.to_dict()
    forged.update(ok=True, error="", run_state="completed")
    proof = typed_verification(forged)
    forged["semantic_verification"] = {"goal_id": "goal.panel_open", "causal_verification": proof["causal_verification"]}
    assert sha256_payload(forged).startswith("sha256:")  # Integrity is not authority.
    store = BehaviorLearningEvidenceStore()
    assert not store.observe_terminal_receipt(path, forged, application_run_owner=owner).committed
    with pytest.raises(ValueError, match="EXACT_CANONICAL_TERMINAL"):
        CanonicalApplicationRunService().revalidate_terminal_evidence(outcome.run_id, expected_receipt=forged)


def test_exact_receipt_callbacks_are_idempotent_and_source_drift_is_rejected(tmp_path):
    path, owner, services, _ = _scenario(tmp_path, "panel_open")
    outcome = owner.run(CanonicalApplicationRunRequest(path, max_steps=100), services=services)
    store = BehaviorLearningEvidenceStore(durable_repository=DurableBehaviorLearningRepository(tmp_path / "learning.json"))
    first = store.observe_terminal_receipt(path, outcome.receipt, application_run_owner=owner)
    second = store.observe_terminal_receipt(path, outcome.receipt, application_run_owner=owner)
    assert first.committed and not second.committed and len(store.evidence()) == 1
    path.write_bytes(path.read_bytes() + b"\n")
    assert not store.observe_terminal_receipt(path, outcome.receipt, application_run_owner=owner).committed


@pytest.mark.parametrize("fault", ("uncommitted", "exception"))
def test_durable_strategy_failure_rolls_back_and_never_claims_success(tmp_path, monkeypatch, fault):
    repository = DurableStrategyRepository(tmp_path / "strategy.json")
    memory = VerifiedStrategyMemoryStore(durable_repository=repository)
    from automation_studio.verified_strategy_memory_foundation_p6a_v4328 import _goal_request, _project_path
    from automation_studio.blueprint_v2 import load_blueprint_v2
    episode = build_seed_episode(_goal_request(load_blueprint_v2(_project_path(ROOT))),
        strategy_id="strategy", success=True, duration_ms=20)
    def fail(*_, **__):
        if fault == "exception": raise OSError("injected durable failure")
        from automation_studio.strategy_memory_repository import DurableStrategyRepositoryCommitResult
        return DurableStrategyRepositoryCommitResult(ok=True, committed=False, path=str(repository.path),
            expected_revision=0, observed_revision=0, committed_revision=0, error_code="INJECTED_NOT_COMMITTED")
    monkeypatch.setattr(repository, "compare_and_swap_write", fail)
    receipt = memory.compare_and_swap_commit(episode, expected_revision=0, max_history_per_signature=64)
    assert not receipt["ok"] and not receipt["committed"]
    assert memory.snapshot()["episode_count"] == 0 and memory.snapshot()["revision"] == 0
    assert VerifiedStrategyMemoryStore(durable_repository=DurableStrategyRepository(tmp_path / "strategy.json")).snapshot()["episode_count"] == 0


@pytest.mark.parametrize("fail_up", (False, True))
def test_player1_takeover_preserves_exact_cleanup_and_cannot_commit_learning(tmp_path, fail_up):
    from tests.test_ic1_application_run_ownership import _assemble, _start, _finish, _body
    host, owner, handoff, activity, transport, consume = _assemble(tmp_path, "supervised_key_hold",
        blocked=True, fail_up=fail_up, followup_input=True)
    thread, completed, result = _start(consume)
    try:
        assert transport.entered.wait(5)
        run_id = host.health().active_run_id
        activity._backend.physical("keyboard")
        transport.proceed.set()
        body = _body(_finish(thread, completed, result))
        receipt = host.revalidate_terminal_evidence(run_id)
        assert receipt["terminal_cleanup_receipt"] == body.turn.dispatch.be5_result.terminal_cleanup_receipt
        truth = terminal_receipt_truth(receipt)
        assert not truth["verified_learning_eligible"] and not truth["execution_succeeded"]
        assert truth["body_clean"] is (not fail_up) and body.status != "EXECUTED_CLEAN"
        assert owner.behavior_learning_diagnostics()["evidence_count"] == 0
        assert owner.strategy_memory_diagnostics()["episode_count"] == 0
    finally:
        transport.proceed.set(); thread.join(5); host.shutdown(); activity.close()


def test_normal_installed_skill_retains_formal_receipt_and_full_causal_proof(reuse):
    assert reuse.session.start(reuse.request).accepted
    assert reuse.session.wait_terminal(timeout_s=15)["state"] == "COMPLETED"
    episode = reuse.episodes.recent()["records"][-1]
    receipt = episode["canonical_run"]["terminal_receipt"]
    proof = episode["postcondition"]["verification"]
    assert reuse.host.revalidate_terminal_evidence(receipt["run_id"], expected_receipt=receipt) == receipt
    assert terminal_receipt_truth(receipt, postcondition_verification=proof)["verified_learning_eligible"]
    assert episode["canonical_run"]["receipt_hash"] == sha256_payload(receipt)
    assert episode["postcondition"]["verification_hash"] == sha256_payload(proof)
    assert episode["capability_truth"] is False and episode["capability_promotion_authority"] is False


# The ordinary installed-skill fixture uses isolated recording transport only.
from tests.test_s4_3b_next_session_installed_skill_reuse import reuse
from tests.test_learned_skill_membership_revocation import installed


@pytest.mark.parametrize("family", ("atomic_key_press", "supervised_key_hold"))
def test_verified_effect_does_not_override_unconfirmed_physical_release(tmp_path, family):
    from tests.test_ic1_application_run_ownership import _assemble, _body
    host, owner, _, activity, transport, consume = _assemble(tmp_path, family, fail_up=True)
    try:
        body = _body(consume())
        run_id = body.turn.dispatch.be5_result.run_id
        receipt = host.revalidate_terminal_evidence(run_id)
        post = typed_verification(receipt)
        truth = terminal_receipt_truth(receipt, postcondition_verification=post)
        assert post["causal_verification"]["outcome"] == "CONFIRMED"
        assert truth["effect_state"] == "VERIFIED"
        assert not truth["body_clean"] and not truth["verified_learning_eligible"]
        assert transport.held_keys and body.status != "EXECUTED_CLEAN"
        assert owner.behavior_learning_diagnostics()["evidence_count"] == 0
    finally:
        host.shutdown(); activity.close()


@pytest.mark.parametrize("fault", ("exception", "uncommitted", "false_duplicate", "conflicting_duplicate"))
def test_behavior_durable_ack_must_confirm_exact_commit(tmp_path, monkeypatch, fault):
    path, owner, services, _ = _scenario(tmp_path, "panel_open")
    outcome = owner.run(CanonicalApplicationRunRequest(path, max_steps=100), services=services)
    repo = DurableBehaviorLearningRepository(tmp_path / "learning.json")
    store = BehaviorLearningEvidenceStore(durable_repository=repo)
    def fail(data, **__):
        if fault == "exception": raise OSError("injected durable failure")
        existing = deepcopy(data) if fault == "conflicting_duplicate" else {"evidence_id": "foreign"}
        if fault == "conflicting_duplicate":
            existing["terminal_receipt"]["terminal_cleanup_receipt"]["terminal_input_release_confirmed"] = False
        return {"ok": True, "committed": False, "duplicate": fault in {"false_duplicate", "conflicting_duplicate"},
            "state": {"revision": 1, "evidence": [existing]}}
    monkeypatch.setattr(repo, "append_evidence", fail)
    result = store.observe_terminal_receipt(path, outcome.receipt, application_run_owner=owner)
    assert not result.committed and not store.evidence()
    assert not BehaviorLearningEvidenceStore(durable_repository=DurableBehaviorLearningRepository(tmp_path / "learning.json")).evidence()


@pytest.mark.parametrize("drift", ("missing_owner", "deferred_review", "source_bytes"))
def test_review_flags_cannot_replace_exact_approved_source(tmp_path, drift):
    from tests.test_v4_418_0_ic5_learned_capability_dependency_portability_closure import _fixture, _direct_admission
    from automation_studio.learned_behavior_library import LearnedBehaviorLibraryRepository
    from automation_studio.reviewed_learned_capability_admission import ReviewedLearnedCapabilityAdmissionService
    from automation_studio.guided_teaching_verified_feedback_candidate_review import DECISION_DEFER
    path, result = _fixture._gt5_verified_blueprint(tmp_path)
    library = LearnedBehaviorLibraryRepository(tmp_path / "library")
    admission, review = _direct_admission(path, result, library)
    if drift == "deferred_review":
        current = review.snapshot(feedback_id=admission["feedback_id"], candidate_id=admission["source_subject_id"])
        review.submit(feedback_id=admission["feedback_id"], candidate_id=admission["source_subject_id"],
            decision=DECISION_DEFER, expected_feedback_content_hash=current["feedback_content_hash"],
            expected_source_binding_hash=current["source_binding_hash"], expected_review_revision=current["review_revision"])
    if drift == "source_bytes": path.write_bytes(path.read_bytes() + b"\n")
    with pytest.raises(ValueError):
        ReviewedLearnedCapabilityAdmissionService(library_repository=library).admit(admission,
            review_owner=None if drift == "missing_owner" else review)
    assert library.load().state["revision"] == 0 and not library.load().state["entries"]


def test_capability_failed_durable_write_is_retryable_once_with_attested_truth(tmp_path, monkeypatch):
    from tests.test_v4_418_0_ic5_learned_capability_dependency_portability_closure import _fixture, _direct_admission
    from automation_studio.learned_behavior_library import LearnedBehaviorLibraryRepository
    from automation_studio.reviewed_learned_capability_admission import ReviewedLearnedCapabilityAdmissionService
    from automation_studio.learned_capability_manifest import load_learned_capability_manifest
    path, result = _fixture._gt5_verified_blueprint(tmp_path)
    library = LearnedBehaviorLibraryRepository(tmp_path / "library")
    admission, review = _direct_admission(path, result, library)
    service = ReviewedLearnedCapabilityAdmissionService(library_repository=library)
    with monkeypatch.context() as patch:
        patch.setattr(library, "register_manifest_assets", lambda *_: SimpleNamespace(ok=False, error_code="INJECTED_WRITE_FAILED"))
        with pytest.raises(ValueError, match="REGISTRATION_FAILED"):
            service.admit(admission, review_owner=review)
    assert library.load().state["revision"] == 0 and not library.load().state["entries"]
    first = service.admit(admission, review_owner=review)
    second = service.admit(admission, review_owner=review)
    assert first["changed"] and second["idempotent"] and first["library_revision"] == second["library_revision"]
    facts = load_learned_capability_manifest(first["library_manifest_path"]).provenance["terminal_learning_evidence"]
    assert terminal_receipt_truth(facts["canonical_terminal_receipt"],
        postcondition_verification=facts["postcondition_verification"])["verified_learning_eligible"]
    restarted = LearnedBehaviorLibraryRepository(library.root).snapshot(validate_assets=True)
    assert restarted["entries"][0]["integrity_ok"] is True


def test_unrelated_verified_predicate_is_not_learning_proof_for_declared_goal(tmp_path):
    store = BehaviorLearningEvidenceStore()
    path, owner, services, _ = _scenario(tmp_path, "panel_open", store=store)
    from automation_studio.blueprint_v2 import load_blueprint_v2
    project = load_blueprint_v2(path)
    project.meta["self_authoring_environment_contract"]["verification"]["scene_path"] = "another.actor.effect"
    save_blueprint_v2(project, path)
    outcome = owner.run(CanonicalApplicationRunRequest(path, max_steps=100), services=services)
    assert terminal_receipt_truth(outcome.receipt.to_dict())["effect_state"] == "VERIFIED"
    assert not store.evidence()


def test_later_unverified_action_cannot_reuse_an_earlier_effect_proof(tmp_path):
    store = BehaviorLearningEvidenceStore()
    path, owner, services, _ = _scenario(tmp_path, "panel_open", store=store)
    from automation_studio.blueprint_v2 import load_blueprint_v2, BlueprintV2Edge
    project = load_blueprint_v2(path)
    action = next(n for n in project.nodes if n.spec == "input.key_press")
    project.nodes.append(replace(action, id="later_unverified", params={"key": "x", "duration": 0.0}))
    edge = next(e for e in project.edges if e.id == "ic5_e_yes")
    previous = edge.dst_node; edge.dst_node = "later_unverified"
    project.edges.append(BlueprintV2Edge("after_later", "exec", "later_unverified", "success", previous, "exec_in"))
    save_blueprint_v2(project, path)
    outcome = owner.run(CanonicalApplicationRunRequest(path, max_steps=100), services=services)
    assert outcome.receipt.ok
    assert terminal_receipt_truth(outcome.receipt.to_dict())["effect_state"] == "EFFECT_UNKNOWN"
    assert not store.evidence()


@pytest.mark.parametrize("snippet", (
    "from automation_studio.canonical_application_run_service import get_canonical_application_run_service as hidden\nowner = hidden()\n",
    "class OtherEffectRegistry: pass\n",
    "from automation_studio.runtime_plan.runner import Runner as hidden\nruntime = hidden()\n",
))
def test_durable_consumer_cannot_acquire_parallel_execution_or_effect_truth(tmp_path, snippet):
    from automation_studio.architecture_guard import guard_source_tree
    source = tmp_path / "automation_studio" / "reviewed_strategy_episode_admission.py"
    source.parent.mkdir(); source.write_text(snippet, encoding="utf-8")
    report = guard_source_tree(tmp_path)
    assert any(issue.code.startswith("CAUSAL_VERIFICATION_") for issue in report.errors)


def test_human_demonstration_keeps_physical_receipt_and_rejects_missing_release_truth():
    from tests.test_hd10d_human_demonstration_capability_candidate_evidence_binding import _receipt, hd10d
    receipt = _receipt("ic5.human.receipt")
    normalized = hd10d._normalize_canonical_success_receipt(receipt, run_id=receipt["run_id"])
    assert normalized["terminal_cleanup_receipt"] == receipt["terminal_cleanup_receipt"]
    assert normalized["terminal_control"] == receipt["terminal_control"]
    receipt["terminal_cleanup_receipt"]["terminal_input_release_confirmed"] = False
    with pytest.raises(hd10d.HumanDemonstrationCapabilityCandidateEvidenceBindingError, match="TERMINAL_RELEASE_REQUIRED"):
        hd10d._normalize_canonical_success_receipt(receipt, run_id=receipt["run_id"])


def test_predecessor_prerequisites_are_explicit_byte_pinned_and_reproducible():
    from hashlib import sha256
    import json
    pins = json.loads((ROOT / "tests/fixtures/ic5_historical_prerequisites/SHA256.json").read_text(encoding="utf-8"))
    assert len(pins) == 7
    for relative, expected in pins.items():
        assert sha256((ROOT / relative).read_bytes()).hexdigest() == expected
        assert relative.endswith((".txt", "v4253_green_signal_rgb_linear.json"))


def test_concurrent_learning_snapshots_refresh_exact_durable_duplicate_despite_callback_time(tmp_path, monkeypatch):
    import automation_studio.behavior_learning as learning
    path, owner, services, _ = _scenario(tmp_path, "panel_open")
    outcome = owner.run(CanonicalApplicationRunRequest(path, max_steps=100), services=services)
    repository_path = tmp_path / "learning.json"
    first = BehaviorLearningEvidenceStore(durable_repository=DurableBehaviorLearningRepository(repository_path))
    stale = BehaviorLearningEvidenceStore(durable_repository=DurableBehaviorLearningRepository(repository_path))
    monkeypatch.setattr(learning.time, "time", lambda: 5000.0)
    committed = first.observe_terminal_receipt(path, outcome.receipt, application_run_owner=owner)
    monkeypatch.setattr(learning.time, "time", lambda: 6000.0)
    duplicate = stale.observe_terminal_receipt(path, outcome.receipt, application_run_owner=owner)
    assert committed.committed and not duplicate.committed
    assert duplicate.reason == "evidence_already_recorded_durable"
    assert len(stale.evidence()) == 1 and stale.evidence()[0].to_dict() == first.evidence()[0].to_dict()
    assert stale.snapshot()["revision"] == first.snapshot()["revision"] == 1
    restarted = BehaviorLearningEvidenceStore(durable_repository=DurableBehaviorLearningRepository(repository_path))
    assert restarted.evidence()[0].to_dict() == committed.evidence.to_dict()


@pytest.mark.parametrize("family", FAMILIES)
@pytest.mark.parametrize("negative", (False, True))
def test_strategy_terminal_consumer_keeps_exact_positive_or_negative_causal_truth(tmp_path, family, negative):
    from automation_studio.strategy_memory import StrategyEpisodeCommitService
    from automation_studio.strategy_candidate_episode import build_strategy_dispatch_evidence
    from tests.test_v4332_phase10c_generic_strategy_episode_attribution import _active, _dispatch_result, _policy
    from automation_studio.blueprint_v2 import load_blueprint_v2
    repository = DurableStrategyRepository(tmp_path / "strategy.json")
    memory = VerifiedStrategyMemoryStore(durable_repository=repository)
    path, owner, services, _ = _scenario(tmp_path, family,
        condition="negative" if negative else "positive", strategy_memory_store=memory)
    if negative:
        # The existing contract allows a handled, decisive negative experience.
        # Runner completion still does not turn that negative effect into success.
        project = load_blueprint_v2(path)
        node = next(n for n in project.nodes if n.id == "ic5_negative")
        node.spec = "core.log"; node.params = {"message": "explicit negative handled"}
        save_blueprint_v2(project, path)
    reservation = owner.reserve(CanonicalApplicationRunRequest(path, max_steps=100))
    control = owner._active[reservation.run_id].control
    outcome = owner.execute(reservation, services=services)
    receipt = owner.revalidate_terminal_evidence(outcome.run_id, expected_receipt=outcome.receipt)
    assert receipt["terminal_cleanup_receipt"]["cleanup_complete"]
    snapshot = memory.immutable_snapshot()
    committer = StrategyEpisodeCommitService(memory, defer_until_run_terminal=True, run_snapshot=snapshot)
    active = _active(snapshot_revision=snapshot["revision"], snapshot_hash=snapshot["snapshot_hash"])
    dispatch = _dispatch_result(active, status="FAILED" if negative else "SUCCEEDED")
    verification = receipt["semantic_verification"]
    for key in ("dispatch_envelope", "dispatch_receipt"):
        dispatch[key].update(dispatch_id=verification["causal_verification"]["action_id"], goal_id=verification["goal_id"])
    dispatch["goal_result_feedback"]["goal_id"] = verification["goal_id"]
    staged = committer.commit_candidate_dispatch(active.to_dict(), build_strategy_dispatch_evidence(dispatch),
        _policy(), run_id=outcome.run_id)
    assert staged.ok and staged.commit_receipt["staged"]
    final = committer.finalize_run_terminal(True, terminal_evidence=receipt, run_control=control,
        canonical_result=outcome.result, canonical_project=load_blueprint_v2(path))
    assert final["ok"] and final["final_receipts"][0]["committed"]
    episode = memory.snapshot()["episodes"][-1]
    assert episode["run_id"] == outcome.run_id and episode["success"] is (not negative)
    assert episode["canonical_terminal_evidence"] == receipt
    assert terminal_receipt_truth(receipt)["effect_state"] == ("REJECTED" if negative else "VERIFIED")
    assert not committer.finalize_run_terminal(True, terminal_evidence=receipt, run_control=control,
        canonical_result=outcome.result, canonical_project=load_blueprint_v2(path))["final_receipts"]
    assert memory.snapshot()["revision"] == 1
    restarted = VerifiedStrategyMemoryStore(durable_repository=DurableStrategyRepository(repository.path))
    assert restarted.snapshot()["episodes"][-1]["canonical_terminal_evidence"] == receipt
