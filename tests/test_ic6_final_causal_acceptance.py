from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
import io
import json
from pathlib import Path
import subprocess
import sys
import time
import zipfile

import pytest

from automation_studio.action_effect_verification import (
    causal_effect_verdict, causal_verdict_matches, terminal_receipt_truth,
)
from automation_studio.canonical_application_run_service import CanonicalApplicationRunRequest, CanonicalApplicationRunService
from automation_studio.resident_application_host import ResidentApplicationHost
from automation_studio.scene_state_postcondition_verification import SceneStatePostconditionVerifier
from tests.ic5_fixtures import recording_observation_port, scene, typed_verification
from tests.test_ic5_terminal_durable_learning_truth import _scenario, FAMILIES
from tests.test_s4_3b_next_session_installed_skill_reuse import reuse

ROOT = Path(__file__).resolve().parents[1]
REGRESSION_META = {
    "tiers": ("focused", "integration_closure"), "area": "final_causal_acceptance",
    "serial": True, "parallel_safe": False, "writes": ("tmp_path",),
    "source_chain": True, "materializes_shared_artifact": False,
}


def _run(tmp_path, family, *, entry="normal", condition="positive"):
    path, app, services, world = _scenario(tmp_path, family, condition=condition)
    host = ResidentApplicationHost(application_service=app, journal_path=tmp_path / "journal.json")
    field = "ui.panel_open" if family == "panel_open" else "player.hp"
    contract = {"scene_path": field, "operator": "eq", "expected": True if family == "panel_open" else 2.5,
        "require_fresh": True, "settle_seconds": 0.0}
    frames = []
    def observe():
        while world["issued"] and time.monotonic() <= world["issued"]:
            time.sleep(.002)
        sample = scene(False, frame=f"sensor-{len(frames)}")
        parent, key = field.split(".")
        sample[parent] = {key: world["value"]}
        frames.append(deepcopy(sample))
        return {"ok": True, "scene_state": sample}
    recording_observation_port(host, observe)
    before = host.observe_environment_fresh_once().scene_state
    if entry == "normal":
        result = host.run(CanonicalApplicationRunRequest(path, max_steps=100), services=services)
        run_id = result.run_id
    else:
        from tests.test_v4_434_0_be5_observe_think_act_verify_replan_closed_loop import _setup, _projection
        from automation_studio.brain_action_closed_loop import BrainActionClosedLoopCoordinator
        kernel, session, work, _, _ = _setup("ic6." + family)
        binding = BrainActionClosedLoopCoordinator.create_binding(binding_id="binding." + family,
            project_path=path, project_root=tmp_path, allowed_goal_refs=(session.goal_ref,))
        coordinator = BrainActionClosedLoopCoordinator(kernel, (binding,), project_root=tmp_path, application_run_owner=host)
        admitted = coordinator.admit_action(session_id=session.session_id, work_ref=work.work_ref,
            binding_id=binding.binding_id, current_projection=_projection(kernel, session.session_id, "ic6.admit"))
        result = coordinator.execute_admitted_action(admitted.admission_id, services=services, max_steps=100)
        run_id = result.run_id
    receipt = host.revalidate_terminal_evidence(run_id)
    payload = {"run": {"run_id": run_id}, "before_scene_state": before, "expected_postcondition": contract}
    return host, app, result, receipt, payload, world


@pytest.mark.parametrize("family", FAMILIES)
@pytest.mark.parametrize("entry", ("normal", "player2"))
def test_formal_producer_receipt_shares_exact_normal_and_player2_lifecycle(tmp_path, family, entry):
    host, app, result, receipt, payload, world = _run(tmp_path, family, entry=entry)
    try:
        post = SceneStatePostconditionVerifier(host).verify(payload)
        assert post["observed"] and post["causal_verification"]["physical_causality_proven"] is False
        assert host.revalidate_postcondition_evidence(receipt["run_id"], expected_verification=post) == post
        assert app.revalidate_postcondition_evidence(receipt["run_id"], expected_verification=post) == post
        assert terminal_receipt_truth(receipt, postcondition_verification=post)["verified_learning_eligible"]
        assert host.snapshot(receipt["run_id"]).receipt_summary == app.snapshot(receipt["run_id"]).receipt_summary
        assert host.journal_snapshot()["history"][-1]["run_id"] == receipt["run_id"]
        assert receipt["terminal_cleanup_receipt"]["terminal_input_release_confirmed"] and world["calls"] == 1
        assert app.active_run_ids() == ()
        # A consumer's mutation cannot rewrite retained producer truth.
        post["causal_verification"]["reason"] = "caller changed proof"
        with pytest.raises(ValueError, match="PRODUCER_RECEIPT_REQUIRED"):
            host.revalidate_postcondition_evidence(receipt["run_id"], expected_verification=post)
    finally:
        host.shutdown()


@pytest.mark.parametrize("family", FAMILIES)
@pytest.mark.parametrize("fault", ("unobserved", "rehashed", "foreign_run", "foreign_action", "physical_claim", "restart"))
def test_content_consistent_hash_is_not_a_producer_receipt(tmp_path, family, fault):
    host, app, _, receipt, payload, _ = _run(tmp_path, family)
    try:
        actual = SceneStatePostconditionVerifier(host).verify(payload)
        forged = deepcopy(actual)
        if fault == "unobserved":
            forged = typed_verification(receipt, contract=actual["verification_contract"])
        else:
            boundary = deepcopy(actual["causal_verification"])
            if fault == "rehashed": boundary["before_frame_id"] = "invented sensor frame"
            if fault == "foreign_run": boundary["run_id"] = "another run"
            if fault == "foreign_action": boundary["action_id"] = "another action"
            if fault == "physical_claim": boundary["physical_causality_proven"] = True
            forged["causal_verification"] = causal_effect_verdict(boundary,
                before_satisfied=False, after_satisfied=True, values_observed=True,
                effect_contract=actual["verification_contract"])
        if fault in {"unobserved", "rehashed"}:
            assert causal_verdict_matches(forged["causal_verification"], run_id=receipt["run_id"],
                action_id=receipt["run_id"], effect_contract=actual["verification_contract"])
            assert terminal_receipt_truth(receipt, postcondition_verification=forged)["verified_learning_eligible"]
        consumer = CanonicalApplicationRunService() if fault == "restart" else app
        with pytest.raises(ValueError, match="PRODUCER_RECEIPT_REQUIRED|EXACT_CANONICAL_TERMINAL_REQUIRED"):
            consumer.revalidate_postcondition_evidence(receipt["run_id"], expected_verification=forged)
    finally:
        host.shutdown()


@pytest.mark.parametrize("family", FAMILIES)
def test_fabricated_baseline_cannot_be_authenticated_by_invoking_real_verifier(tmp_path, family):
    host, _, _, receipt, payload, _ = _run(tmp_path, family, condition="already")
    try:
        parent, key = payload["expected_postcondition"]["scene_path"].split(".")
        payload["before_scene_state"][parent][key] = False if family == "panel_open" else 1.0
        result = SceneStatePostconditionVerifier(host).verify(payload)
        assert not result["observed"] and result["reason"] == "CAUSAL_BASELINE_OWNER_MISMATCH"
        assert not terminal_receipt_truth(receipt, postcondition_verification=result)["verified_learning_eligible"]
    finally:
        host.shutdown()


@pytest.mark.parametrize("family", FAMILIES)
@pytest.mark.parametrize("interruption", ("cancel", "stop", "timeout"))
def test_late_positive_does_not_rewrite_terminal_or_gain_learning_authority(tmp_path, family, interruption):
    host, _, _, receipt, payload, _ = _run(tmp_path, family, condition=interruption)
    try:
        post = SceneStatePostconditionVerifier(host).verify(payload)
        assert not post["observed"]
        assert host.revalidate_terminal_evidence(receipt["run_id"]) == receipt
        assert not terminal_receipt_truth(receipt, postcondition_verification=post)["verified_learning_eligible"]
        assert host.journal_snapshot()["history"][-1]["run_id"] == receipt["run_id"]
    finally:
        host.shutdown()


def test_gt6_rejects_rehashed_registered_action_before_creating_learning_candidates(tmp_path):
    from tests.test_v4_401_0_gt6_verified_learning_feedback_durable_learning_closure import (
        _prepare_session, _action_result, _service, _canonical,
    )
    from automation_studio.teaching_session import ATTEMPT_ACTION
    from automation_studio.guided_teaching_verified_learning_feedback import GuidedTeachingLearningFeedbackError
    teaching, _, correction = _prepare_session()
    action = _action_result(teaching, correction, tmp_path=tmp_path)
    post = action["postcondition"]["verification_result"]
    proof = post["causal_verification"]
    post["causal_verification"] = causal_effect_verdict({**proof, "before_frame_id": "caller-invented"},
        before_satisfied=False, after_satisfied=True, values_observed=True, effect_contract=post["verification_contract"])
    action["action_evidence"]["postcondition"] = deepcopy(action["postcondition"])
    action["result_ref"] = "teaching-action-attempt-result:sha256:" + sha256(_canonical(action["action_evidence"]).encode()).hexdigest()
    session = teaching.snapshot(session_id="teaching.gt6")["session"]
    session = teaching.record_attempt(session_id="teaching.gt6", attempt_kind=ATTEMPT_ACTION, outcome="SUCCEEDED",
        subject_ref="human-instruction:double-click-open", result_ref=action["result_ref"],
        evidence_refs=[correction["verification_ref"]], reason_code="GT5_CANONICAL_ACTION_ATTEMPT_SUCCEEDED",
        expected_revision=session["session_revision"])
    assert causal_verdict_matches(post["causal_verification"], run_id=action["run"]["run_id"],
        action_id=action["run"]["run_id"], effect_contract=post["verification_contract"])
    with pytest.raises(GuidedTeachingLearningFeedbackError, match="CAUSAL_PRODUCER_REVALIDATION_FAILED"):
        _service(tmp_path, teaching).commit(session_id="teaching.gt6", correction_verification=correction,
            action_result=action, expected_session_revision=session["session_revision"])
    assert _service(tmp_path, teaching).recent()["records"] == []


@pytest.mark.parametrize("family", FAMILIES)
def test_practice_durable_writer_rejects_rehashed_proof_before_append(tmp_path, family):
    from automation_studio.autonomous_practice_episode import AutonomousPracticeEpisodeEvidenceStore, build_autonomous_practice_episode
    from automation_studio.identity_memory_repository import sha256_payload
    from tests.test_v4347_practice_learning_feedback import _episode_fields
    host, _, _, receipt, payload, _ = _run(tmp_path, family)
    try:
        post = SceneStatePostconditionVerifier(host).verify(payload)
        post["causal_verification"] = causal_effect_verdict({**post["causal_verification"], "before_frame_id": "invented"},
            before_satisfied=False, after_satisfied=True, values_observed=True, effect_contract=post["verification_contract"])
        fields = _episode_fields(session_id="practice.ic6", sequence=1)
        fields.update(canonical_run_id=receipt["run_id"], canonical_terminal_receipt=receipt,
            receipt_hash=sha256_payload(receipt), postcondition_verification=post,
            postcondition_verification_hash=sha256_payload(post), postcondition_source_run_id=receipt["run_id"])
        episode = build_autonomous_practice_episode(**fields)
        store = AutonomousPracticeEpisodeEvidenceStore(tmp_path / "episodes")
        with pytest.raises(ValueError, match="PRODUCER_RECEIPT_REQUIRED"):
            store.append(episode, application_run_owner=host)
        assert store.snapshot().records == ()
        assert AutonomousPracticeEpisodeEvidenceStore(tmp_path / "episodes").snapshot().records == ()
    finally:
        host.shutdown()


@pytest.mark.parametrize("family", FAMILIES)
def test_strategy_writer_revalidates_actual_result_instead_of_rehashed_terminal_projection(tmp_path, family):
    from automation_studio.strategy_memory import StrategyEpisodeCommitService, VerifiedStrategyMemoryStore
    from automation_studio.strategy_memory_repository import DurableStrategyRepository
    from automation_studio.strategy_candidate_episode import build_strategy_dispatch_evidence
    from tests.test_v4332_phase10c_generic_strategy_episode_attribution import _active, _dispatch_result, _policy
    from automation_studio.blueprint_v2 import load_blueprint_v2
    path, app, services, _ = _scenario(tmp_path, family)
    ticket = app.reserve(CanonicalApplicationRunRequest(path, max_steps=100))
    control = app._active[ticket.run_id].control
    actual = app.execute(ticket, services=services)
    receipt = actual.receipt.to_dict()
    proof = receipt["semantic_verification"]["causal_verification"]
    forged = deepcopy(receipt)
    forged["semantic_verification"]["causal_verification"] = causal_effect_verdict({**proof, "before_frame_id": "invented"},
        before_satisfied=False, after_satisfied=True, values_observed=True)
    assert causal_verdict_matches(forged["semantic_verification"]["causal_verification"],
        run_id=ticket.run_id, action_id=proof["action_id"])
    repository = DurableStrategyRepository(tmp_path / "strategy.json")
    memory = VerifiedStrategyMemoryStore(durable_repository=repository)
    snapshot = memory.immutable_snapshot()
    committer = StrategyEpisodeCommitService(memory, defer_until_run_terminal=True, run_snapshot=snapshot)
    active = _active(snapshot_revision=snapshot["revision"], snapshot_hash=snapshot["snapshot_hash"])
    dispatch = _dispatch_result(active)
    for key in ("dispatch_envelope", "dispatch_receipt"):
        dispatch[key].update(dispatch_id=proof["action_id"], goal_id=receipt["semantic_verification"]["goal_id"])
    dispatch["goal_result_feedback"]["goal_id"] = receipt["semantic_verification"]["goal_id"]
    assert committer.commit_candidate_dispatch(active.to_dict(), build_strategy_dispatch_evidence(dispatch),
        _policy(), run_id=ticket.run_id).ok
    final = committer.finalize_run_terminal(True, terminal_evidence=forged, run_control=control,
        canonical_result=actual.result, canonical_project=load_blueprint_v2(path))
    assert final["aborted"] and not final["final_receipts"][0]["committed"]
    assert memory.snapshot()["episode_count"] == 0
    assert VerifiedStrategyMemoryStore(durable_repository=DurableStrategyRepository(repository.path)).snapshot()["episode_count"] == 0


@pytest.mark.parametrize("snippet", (
    "def check():\n    host.observe_environment_fresh_once()\nrequest(execution_admission_check=check)",
    "from x import run_canonical_product as alias\nrequest(execution_admission_check=lambda: alias())",
    "def check():\n    service.execute()\nrequest(execution_admission_check=check)",
    "request(execution_admission_check=host.observe_environment_fresh_once)",
    "check = service.execute\nrequest(execution_admission_check=check)",
    "def helper():\n    service.execute()\ndef check():\n    helper()\nrequest(execution_admission_check=check)",
    "request(execution_admission_check=getattr(host, 'observe_environment_once'))",
    "owner._retain_postcondition_evidence('run', {}, {})",
    "write = getattr(owner, '_retain_postcondition_evidence')\nwrite('run', {}, {})",
    "getattr(owner, '_retain_postcondition_evidence')('run', {}, {})",
))
def test_architecture_guard_rejects_admission_authority_and_caller_registration(tmp_path, snippet):
    from automation_studio.architecture_guard import guard_source_tree
    source = tmp_path / "automation_studio" / "consumer.py"
    source.parent.mkdir(); source.write_text(snippet, encoding="utf-8")
    report = guard_source_tree(tmp_path)
    assert any(issue.code in {"EXECUTION_ADMISSION_CHECK_AUTHORITY_FORBIDDEN",
        "CAUSAL_VERIFICATION_PRODUCER_WRITE_FORBIDDEN"} for issue in report.errors)


def test_tracked_prerequisites_execute_from_export_without_ignored_assets(tmp_path):
    # Only declared candidate resources may supplement a fresh HEAD export.
    # After delivery they are tracked; this also tests an uncommitted candidate
    # without pulling in unrelated ignored assets from the developer machine.
    archive = subprocess.check_output(["git", "-c", f"safe.directory={ROOT.as_posix()}", "archive", "--format=zip", "HEAD"], cwd=ROOT)
    checkout = tmp_path / "checkout"
    zipfile.ZipFile(io.BytesIO(archive)).extractall(checkout)
    assert not (checkout / "runs").exists() and not (checkout / ".venv").exists()
    manifest_path = "tests/support/full_regression_resource_contract.json"
    resources = json.loads((ROOT / manifest_path).read_text(encoding="utf-8"))
    explicit = [manifest_path, ".gitignore", ".gitattributes", *resources["files"],
        "tests/test_ic6_final_regression_root_causes.py"]
    for relative in explicit:
        destination = checkout / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes((ROOT / relative).read_bytes())
    assert (checkout / "examples/models/layer6a_fake_yolo.pt").read_bytes() == b"AUTOMATION_STUDIO_LAYER6A_FAKE_YOLO_ARTIFACT\n"
    changed = subprocess.check_output(["git", "-c", f"safe.directory={ROOT.as_posix()}", "diff", "--name-only", "--diff-filter=ACMRT"], cwd=ROOT, text=True).splitlines()
    for relative in changed:
        if relative.endswith(".py"):
            (checkout / relative).write_bytes((ROOT / relative).read_bytes())
    child = subprocess.run([sys.executable, "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "--tb=short",
        "tests/test_ic5_terminal_durable_learning_truth.py::test_predecessor_prerequisites_are_explicit_byte_pinned_and_reproducible",
        "tests/test_ic6_final_regression_root_causes.py::test_declared_resources_are_byte_pinned_and_small",
        "tests/test_v4254_canonical_product_run_service.py"], cwd=checkout, capture_output=True, text=True)
    assert child.returncode == 0, child.stdout + child.stderr
    assert "passed" in child.stdout


@pytest.fixture(params=[("ui.panel_open", False, "m"), ("measurements.health.value", 0.0, "h")])
def installed(tmp_path, request, monkeypatch):
    """Real request/Host/Runner/verification/review/Library with recording I/O."""
    from automation_studio.blueprint_runtime_product import RuntimeServiceBundle
    from automation_studio.guided_teaching_product_postcondition_verification import GuidedTeachingProductPostconditionVerifier
    from automation_studio.learned_capability_registry import LearnedCapabilityRegistryRepository, LearnedCapabilityRegistryQuery
    from automation_studio.resident_request_inbox import ResidentRequestInbox
    from tests.test_v4_500_0_verified_gameplay_skill_binding import _services
    from tests.test_s6_1a_input_release_truth_reproduction import (
        TARGETED_BACKEND, _WindowService, _isolated_native_service, _lease, _validator_for,
    )
    field, expected, key = request.param
    service, body_ref, _, old_host, library, _ = _services(tmp_path, key=key)
    target = old_host.window_target_snapshot()
    native, calls = _isolated_native_service(monkeypatch, TARGETED_BACKEND, "none")
    monkeypatch.setattr(CanonicalApplicationRunService, "_build_application_services", staticmethod(
        lambda _: RuntimeServiceBundle(input_service=native, input_window_service=_WindowService())))
    lease = replace(_lease(), profile_id=target["active_profile_id"],
        binding_generation=target["binding_generation"], window_generation=target["window_generation"])
    app = CanonicalApplicationRunService(window_target_lease_provider=lambda role: lease if role == "primary" else None,
        window_target_lease_validator=_validator_for(lease))
    host = ResidentApplicationHost(application_service=app, journal_path=tmp_path / "learning-journal.json")
    monkeypatch.setattr(host, "window_target_snapshot", lambda: deepcopy(target))
    monkeypatch.setattr(host, "reresolve_window_target", lambda **_: deepcopy(target))
    monkeypatch.setattr(host, "current_observation_applicability_facts", old_host.current_observation_applicability_facts)
    n = 0
    def observe():
        nonlocal n
        n += 1
        if calls: time.sleep(.02)
        observed = scene(False, frame=f"frame-{n}")
        parent = observed
        parts = field.split(".")
        for part in parts[:-1]: parent = parent.setdefault(part, {})
        parent[parts[-1]] = expected if calls else (not expected if isinstance(expected, bool) else 1.0)
        return {"ok": True, "scene_state": observed}
    recording_observation_port(host, observe)
    inbox = ResidentRequestInbox(host, project_root=tmp_path)
    service._host, service._inbox = host, inbox
    service._postcondition_verifier = GuidedTeachingProductPostconditionVerifier(host).verify
    verified = service.verify(body_action_ref=body_ref, backend_id=TARGETED_BACKEND,
        capability_id="capability.generic.bounded", display_name="Bounded verified skill",
        goal_intent="complete_bounded_goal", expected_postcondition={"scene_path": field, "operator": "eq",
            "expected": expected, "require_fresh": True, "settle_seconds": 0.0}, operator_confirmed_real_input=True)
    assert verified["ok"], verified
    candidate = verified["candidate"]
    assert candidate["human_review_required"] and not candidate["human_review_approved"]
    assert library.load().state["revision"] == 0
    receipt = host.revalidate_terminal_evidence(candidate["run"]["run_id"])
    post = candidate["postcondition_verification"]
    assert host.revalidate_postcondition_evidence(receipt["run_id"], expected_verification=post) == post
    assert terminal_receipt_truth(receipt, postcondition_verification=post)["verified_learning_eligible"]
    assert calls and receipt["terminal_cleanup_receipt"]["terminal_input_release_confirmed"]
    admitted = service.approve_and_admit(candidate_id=candidate["candidate_id"], expected_candidate_hash=candidate["candidate_hash"])
    registry = LearnedCapabilityRegistryRepository(library.root, library_repository=library)
    entry = registry.query(LearnedCapabilityRegistryQuery.create("query.after.durable.review")).matches[0].entry
    try:
        yield service, candidate, admitted, library, registry, entry, inbox, host
    finally:
        host.shutdown(); old_host.shutdown()


def test_two_families_review_durable_restart_normal_and_player2_reuse(reuse, installed):
    from automation_studio.brain_action_closed_loop import ACTION_ROUTE_OWNER
    from automation_studio.brain_task_session import BrainTaskKernel, BrainTaskWorkItem
    from automation_studio.brain_context_projection import create_brain_context_source_fact, project_brain_context
    from automation_studio.resident_learned_skill_dispatch import plan_resident_learned_skill_dispatch, execute_resident_learned_skill_dispatch_plan
    from automation_studio.learned_capability_manifest import load_learned_capability_manifest
    from tests.test_learned_skill_membership_revocation import revoke_payload
    _, candidate, _, _, _, initial_entry, _, previous_host = installed
    assert reuse.host is not previous_host and reuse.app is not previous_host._application_service
    assert reuse.entry.entry_key == initial_entry.entry_key
    assert reuse.session.start(reuse.request).accepted
    assert reuse.session.wait_terminal(timeout_s=15)["state"] == "COMPLETED"
    episode = reuse.episodes.recent()["records"][-1]
    receipt = episode["canonical_run"]["terminal_receipt"]
    post = episode["postcondition"]["verification"]
    assert terminal_receipt_truth(receipt, postcondition_verification=post)["verified_learning_eligible"]
    assert reuse.host.revalidate_postcondition_evidence(receipt["run_id"], expected_verification=post) == post
    assert episode["capability_truth"] is False  # Practice evidence never becomes a second Library.
    # Restarted exact Registry entry is used again through the existing P2S0/BE5 path.
    manifest = load_learned_capability_manifest(reuse.library.root / reuse.entry.manifest_relative_path)
    reuse.native_calls.clear()
    before = reuse.host.observe_environment_fresh_once().scene_state
    kernel = BrainTaskKernel()
    session = kernel.create_session(session_id="brain.ic6.reuse", goal_ref="goal.ic6.reuse",
        goal_summary=manifest.intent_family + " " + reuse.entry.display_name)
    now = int(time.time() * 1000)
    work = BrainTaskWorkItem(work_ref="brain.ic6.action", work_kind="ACTION_PROPOSAL",
        route_ticket_id="route.ic6", route_owner=ACTION_ROUTE_OWNER, route_effect="PROPOSE_LOCAL_CANONICAL_ACTION",
        source_turn_id="turn.ic6", summary=manifest.intent_family, subject_ref="semantic_action:" + manifest.intent_family,
        candidate_ref="", provider_id="recording", model_id="recording", evidence_refs=("evidence.ic6",),
        constraint_refs=(), created_at_ms=now, arguments={"semantic_action": manifest.intent_family})
    session.outstanding_work[work.work_ref] = work
    fact = create_brain_context_source_fact(kind="FRESH_EVIDENCE", ref="evidence.ic6", source_schema="recording_scene",
        payload=before, summary=manifest.intent_family, observed_at_ms=now, expires_at_ms=now + 120_000,
        freshness="FRESH", priority=100, provenance_refs=(before["frame_id"],), relevance_terms=(manifest.intent_family,))
    projection = project_brain_context(goal_ref=session.goal_ref, goal_summary=session.goal_summary,
        constraints=session.constraints, source_facts=(fact, *kernel.outstanding_work_source_facts(session.session_id, now_ms=now)),
        now_ms=now, projection_id="projection.ic6")
    plan = plan_resident_learned_skill_dispatch(kernel, reuse.registry, session_id=session.session_id,
        work_ref=work.work_ref, current_projection=projection)
    assert plan.selected_entry == reuse.entry
    outcome = execute_resident_learned_skill_dispatch_plan(kernel, reuse.registry, plan,
        current_projection=projection, execution_settings={"real_input": True, "dry_run": False},
        application_run_owner=reuse.host, max_steps=100)
    p2_receipt = reuse.host.revalidate_terminal_evidence(outcome.be5_result.run_id)
    assert p2_receipt["run_id"] != receipt["run_id"] and p2_receipt["ok"]
    assert outcome.be5_result.terminal_cleanup_receipt == p2_receipt["terminal_cleanup_receipt"]
    assert reuse.host._application_service is reuse.app and reuse.app.active_run_ids() == ()
    post = SceneStatePostconditionVerifier(reuse.host).verify({"run": {"run_id": p2_receipt["run_id"]},
        "expected_postcondition": manifest.verification, "before_scene_state": before})
    assert post["observed"], post
    assert reuse.host.revalidate_postcondition_evidence(p2_receipt["run_id"], expected_verification=post) == post
    assert terminal_receipt_truth(p2_receipt, postcondition_verification=post)["verified_learning_eligible"]
    # Reuse still fails closed after a genuine human revocation; no new actuation.
    count = len(reuse.native_calls)
    reuse.library.revoke_membership(**revoke_payload(reuse.library, reuse.entry))
    with pytest.raises(ValueError, match="REGISTRY_REVISION_CHANGED|INTEGRITY_INVALID|MEMBERSHIP_DISABLED"):
        execute_resident_learned_skill_dispatch_plan(kernel, reuse.registry, plan, current_projection=projection,
            application_run_owner=reuse.host, max_steps=100)
    assert len(reuse.native_calls) == count
