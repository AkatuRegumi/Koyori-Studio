from __future__ import annotations

import ast
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from threading import Event, Thread
from types import SimpleNamespace
import time

import pytest

from automation_studio.canonical_application_run_service import CanonicalApplicationRunService
from automation_studio.cognition_candidate_final_admission import CognitionCandidateApplicabilityContext
from automation_studio.cognition_semantic_composition_activation import CognitionSemanticCompositionActivation
from automation_studio.cognition_semantic_composition_final_admission import CognitionSemanticCompositionFinalAdmissionBridge
from automation_studio.learned_behavior_library import LearnedBehaviorLibraryManifestAsset, LearnedBehaviorLibraryRepository
from automation_studio.learned_capability_registry import (
    LearnedCapabilityRegistryEntry, LearnedCapabilityRegistryQuery, LearnedCapabilityRegistryRepository,
)
from automation_studio.learned_capability_manifest import (
    LearnedCapabilityManifest, compute_learned_capability_content_hash,
    load_learned_capability_manifest, save_learned_capability_manifest,
)
from automation_studio.learned_capability_semantic_index import LearnedCapabilitySemanticIndexRepository
from automation_studio.nodes.builtin import default_registry
from automation_studio.resident_application_host import ResidentApplicationHost
from automation_studio.resident_local_control import (
    CONTROL_INSTALLED_SKILL_INVOKE, ResidentLocalControlServer,
)
from automation_studio.resident_request_inbox import ResidentRequestInbox
from tests.test_learned_skill_membership_revocation import installed, revoke_payload
from tests.test_s4_3b_next_session_installed_skill_reuse import reuse
from tests.test_sc4_proposal_existing_composition_product_closure import _capability_asset, _file_sha


ROOT = Path(__file__).resolve().parents[1]
REGRESSION_META = {
    "tiers": ("focused", "integration_closure"), "area": "exact_installed_skill_identity",
    "serial": True, "parallel_safe": False, "writes": ("tmp_path",),
    "source_chain": True, "materializes_shared_artifact": False,
}


def _install(library, capability_id, effect_path, *, display_name=None, revision=None, asset_subdir=""):
    asset_root = library.root / asset_subdir
    entry = _capability_asset(asset_root, capability_id, effect_path=effect_path)
    blueprint_path = asset_root / entry.blueprint_relative_path
    manifest_path = asset_root / entry.manifest_relative_path
    manifest = load_learned_capability_manifest(manifest_path)
    if display_name is not None or revision is not None:
        payload = manifest.to_dict()
        if display_name is not None:
            payload["display_name"] = display_name
        if revision is not None:
            payload["revision"] = revision
        payload["content_hash"] = compute_learned_capability_content_hash(payload)
        manifest = LearnedCapabilityManifest.from_dict(payload)
        manifest_path = manifest_path.with_name(manifest_path.stem + ".reviewed.json")
        save_learned_capability_manifest(manifest, manifest_path)
    registered = library.register_manifest_assets([LearnedBehaviorLibraryManifestAsset(
        membership_revision_id=f"membership.{capability_id}.{manifest.revision}", capability_id=entry.capability_id,
        learned_capability_revision=manifest.revision, learned_capability_content_hash=manifest.content_hash,
        asset_path=str(blueprint_path), manifest_path=str(manifest_path),
        blueprint_sha256=_file_sha(blueprint_path), manifest_sha256=_file_sha(manifest_path),
        source_kind="reviewed_fixture", source_reference=f"fixture.{capability_id}",
        evidence_ids=(f"evidence.{capability_id}",), membership_policy_id="fixture.reviewed",
    )])
    assert registered.ok
    return entry


def _server(stack, started_at_ms=1):
    return ResidentLocalControlServer(
        stack.host, stack.inbox, state_dir=stack.root / "control",
        request_process_stop=lambda: None, started_at_ms=started_at_ms,
        learned_capability_registry_repository=stack.registry,
        learned_capability_semantic_index_repository=stack.semantic,
        cognition_semantic_composition_activation=stack.activation,
        cognition_semantic_composition_final_admission=stack.admission,
    )


@pytest.fixture(params=[("capability.panel", "facts.panel_open"), ("capability.report", "facts.report_ready")])
def stack(tmp_path, request, monkeypatch):
    capability_id, effect_path = request.param
    library = LearnedBehaviorLibraryRepository(tmp_path / "library")
    _install(library, capability_id, effect_path)
    registry = LearnedCapabilityRegistryRepository(library.root, library_repository=library)
    entry = registry.query(LearnedCapabilityRegistryQuery.create("fixture.current")).matches[0].entry
    semantic = LearnedCapabilitySemanticIndexRepository(library.root, registry_repository=registry)
    activation = CognitionSemanticCompositionActivation(semantic_index=semantic)
    admission = CognitionSemanticCompositionFinalAdmissionBridge(
        cognition_activation=activation, registry_repository=registry,
        semantic_index=semantic, node_registry=default_registry(),
    )
    app = CanonicalApplicationRunService()
    host = ResidentApplicationHost(application_service=app, journal_path=tmp_path / "journal.json")
    inbox = ResidentRequestInbox(host, project_root=tmp_path)
    value = SimpleNamespace(root=tmp_path, library=library, registry=registry, entry=entry,
                            semantic=semantic, activation=activation, admission=admission,
                            app=app, host=host, inbox=inbox, observations=0, outcomes=[])

    def observe():
        # Match the real Resident observation fence after active-task handoff.
        assert not app.active_run_ids(), "Resident capture is deferred during the canonical active run"
        value.observations += 1
        n = value.observations
        return SimpleNamespace(ok=True, reason="fresh", scene_state={
            "fresh": True, "frame_id": f"frame.{n}", "observed_at_ms": 1000 + n,
            "coordinate_space": "window_content",
            "perception": {"frame_manifest": {
                "frame_id": f"frame.{n}", "materialization_id": "fixture.materialization",
                "source_generation": 1, "backend_generation": 1, "device_generation": 1,
                "window_generation": 1, "coordinate_space": "window_content", "captured_at_monotonic": float(n),
            }},
            "facts": {effect_path.split(".")[1]: False},
        })

    context = CognitionCandidateApplicabilityContext(
        goal_id="goal.exact", environment_contract_id="environment.sc4", learning_scope_id="scope.sc4",
    )
    monkeypatch.setattr(host, "observe_environment_fresh_once", observe)
    monkeypatch.setattr(host, "begin_fresh_cognition_applicability_context", lambda: context)
    def cognition_context():
        # The real host switches to canonical run context after handoff. A fresh
        # semantic goal context cannot be treated as the active run's identity.
        assert not app.active_run_ids()
        return context
    monkeypatch.setattr(host, "current_cognition_applicability_context", cognition_context)
    monkeypatch.setattr(host, "current_observation_applicability_facts", lambda: {
        "environment_contract_id": "environment.sc4", "product_owned": True,
    })
    execute = app.execute

    def record(*args, **kwargs):
        outcome = execute(*args, **kwargs)
        value.outcomes.append(outcome)
        return outcome

    monkeypatch.setattr(app, "execute", record)
    value.server = _server(value)
    try:
        yield value
    finally:
        host.shutdown(timeout=3)


def _card(stack):
    preview = stack.server._installed_skill_preview(user_text=stack.entry.display_name)
    assert preview["match"]["status"] == "MATCHED", preview
    return deepcopy(preview["match"]["selected"])


def _invoke(stack, card, request_id="request.exact"):
    return stack.server._dispatch(CONTROL_INSTALLED_SKILL_INVOKE, {
        "text": card["display_name"], "expected_entry_key": card["entry_key"],
        "expected_skill": card["confirmation"], "request_id": request_id,
        "run": {"execution_mode": "dry_run", "max_steps": 30, "skip_wait": True},
    })


def _terminal(stack, result):
    run_id = result["submission"]["run_id"]
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        view = stack.host.snapshot(run_id)
        if view is not None and view.terminal and stack.outcomes:
            return stack.outcomes[-1]
        time.sleep(0.01)
    raise AssertionError(f"run did not terminate: {run_id}")


def test_unchanged_card_retains_exact_asset_through_real_sa1_sa2_inbox_owner_runner(stack):
    card = _card(stack)
    result = _invoke(stack, card)
    assert result["submitted"], result
    outcome = _terminal(stack, result)
    assert outcome.receipt.ok and outcome.receipt.runner_started and outcome.unique_runner
    step = result["activation"]["proposal"]["steps"][0]
    assert tuple(step[key] for key in ("entry_key", "capability_id", "revision", "content_hash")) == (
        stack.entry.entry_key, stack.entry.capability_id, stack.entry.revision, stack.entry.content_hash,
    )
    assert stack.app.active_run_ids() == ()
    assert stack.observations == 3
    assert stack.host.journal_snapshot()["history"][-1]["run_id"] == outcome.run_id
    assert outcome.service_diagnostics["canonical_terminal_cleanup"]["terminal_input_release_confirmed"]


@pytest.mark.parametrize("field,value", [("revision", "r2"), ("content_hash", "sha256:" + "b" * 64)])
def test_same_key_or_family_cannot_replace_confirmed_revision_or_hash(stack, field, value):
    card = _card(stack)
    card["confirmation"]["entry"][field] = value
    result = _invoke(stack, card)
    assert not result["submitted"] and "RECONFIRM_REQUIRED" in result["reason"]
    assert not stack.outcomes and stack.app.active_run_ids() == ()
    if field == "revision":
        with pytest.raises(ValueError, match="ENTRY_KEY"):
            LearnedCapabilityRegistryEntry.from_dict(card["confirmation"]["entry"])


@pytest.mark.parametrize("change", ["registry", "revoked", "manifest", "blueprint", "restart", "root"])
def test_current_truth_drift_after_presentation_never_replaces_old_confirmation(stack, change):
    card = _card(stack)
    if change == "registry":
        _install(stack.library, "capability.other", "facts.other")
        # The original exact asset still exists, but P2S0/SA2 require the same snapshot.
        assert stack.registry.resolve_blueprint_path(stack.entry).is_file()
    elif change == "revoked":
        stack.library.revoke_membership(**revoke_payload(stack.library, stack.entry))
    elif change in {"manifest", "blueprint"}:
        path = stack.library.root / getattr(stack.entry, f"{change}_relative_path")
        path.write_bytes(path.read_bytes() + b"\n")
    elif change == "restart":
        stack.registry = LearnedCapabilityRegistryRepository(stack.library.root,
            library_repository=LearnedBehaviorLibraryRepository(stack.library.root))
        stack.semantic = LearnedCapabilitySemanticIndexRepository(stack.library.root, registry_repository=stack.registry)
        stack.activation = CognitionSemanticCompositionActivation(semantic_index=stack.semantic)
        stack.admission = CognitionSemanticCompositionFinalAdmissionBridge(
            cognition_activation=stack.activation, registry_repository=stack.registry,
            semantic_index=stack.semantic, node_registry=default_registry(),
        )
        stack.server = _server(stack, started_at_ms=2)
    else:
        card["confirmation"]["registry_root"] = str(stack.root / "other_library")
    try:
        result = _invoke(stack, card)
    except ValueError:
        pass  # Existing owner integrity failures are fail-closed protocol errors.
    else:
        assert not result["submitted"], result
    assert not stack.outcomes and stack.app.active_run_ids() == ()
    if change == "restart":
        fresh_card = _card(stack)
        assert fresh_card["confirmation"]["resident_instance"] != card["confirmation"]["resident_instance"]
        assert fresh_card["confirmation"]["entry"] == card["confirmation"]["entry"]
        current = _invoke(stack, fresh_card, "request.after_restart")
        assert current["submitted"] and _terminal(stack, current).receipt.ok


def test_registry_rebuild_without_membership_change_preserves_content_addressed_snapshot(stack):
    card = _card(stack)
    stack.registry.path.write_text("{}", encoding="utf-8")
    result = _invoke(stack, card)
    assert result["submitted"], result
    assert _terminal(stack, result).receipt.ok


def test_new_revision_and_hash_of_same_capability_cannot_upgrade_old_card(stack):
    card = _card(stack)
    stack.library.revoke_membership(**revoke_payload(stack.library, stack.entry))
    _install(stack.library, stack.entry.capability_id, "facts.replacement",
             revision="r2", asset_subdir="replacement")
    current = stack.registry.query(LearnedCapabilityRegistryQuery.create("replacement")).matches[0].entry
    assert current.capability_id == stack.entry.capability_id
    assert current.revision != stack.entry.revision and current.content_hash != stack.entry.content_hash
    result = _invoke(stack, card)
    assert not result["submitted"] and "RECONFIRM_REQUIRED" in result["reason"]
    assert not stack.outcomes


def test_duplicate_semantic_skill_after_presentation_requires_new_unambiguous_confirmation(stack):
    card = _card(stack)
    _install(stack.library, "capability.duplicate", stack.entry.effect_signature["scene_path"],
             display_name=stack.entry.display_name)
    result = _invoke(stack, card)
    assert not result["submitted"] and result["reason"] == "INSTALLED_SKILL_AMBIGUOUS"
    assert not stack.outcomes


def test_sa1_claim_preserves_detached_complete_confirmation(stack, monkeypatch):
    captured = []
    original = stack.admission.admit_and_materialize
    def record(**kwargs):
        envelope = kwargs["envelope"]
        captured.append(envelope)
        return original(**kwargs)
    monkeypatch.setattr(stack.admission, "admit_and_materialize", record)
    card = _card(stack)
    result = _invoke(stack, card)
    assert result["submitted"] and _terminal(stack, result).receipt.ok
    envelope = captured[0]
    assert envelope.confirmed_entry.to_dict() == card["confirmation"]["entry"]
    assert envelope.confirmed_registry_revision == card["confirmation"]["registry_revision"]
    assert envelope.confirmed_registry_root == card["confirmation"]["registry_root"]


def test_normal_conversation_reuses_installed_input_asset_with_isolated_os_boundary(reuse, tmp_path, monkeypatch):
    manifest = load_learned_capability_manifest(reuse.library.root / reuse.entry.manifest_relative_path)
    monkeypatch.setattr(reuse.host, "current_observation_applicability_facts", lambda: {
        "environment_contract_id": manifest.applicability["environment_contract_id"], "product_owned": True,
    })
    value = SimpleNamespace(root=tmp_path, host=reuse.host,
        inbox=ResidentRequestInbox(reuse.host, project_root=tmp_path), registry=reuse.registry,
        semantic=reuse.activation._semantic_index, activation=reuse.activation,
        admission=CognitionSemanticCompositionFinalAdmissionBridge(
            cognition_activation=reuse.activation, registry_repository=reuse.registry,
            semantic_index=reuse.activation._semantic_index, node_registry=default_registry(),
        ), entry=reuse.entry, outcomes=reuse.outcomes)
    value.server = _server(value)
    card = _card(value)
    result = value.server._dispatch(CONTROL_INSTALLED_SKILL_INVOKE, {
        "text": card["display_name"], "expected_entry_key": card["entry_key"],
        "expected_skill": card["confirmation"], "request_id": "normal.isolated.input",
        "run": {"execution_mode": "live_auto", "operator_confirmed_real_input": True,
                "emergency_stop_armed": True, "human_takeover_priority": True, "max_steps": 30},
    })
    assert result["submitted"], result
    outcome = _terminal(value, result)
    assert outcome.receipt.ok and outcome.receipt.runner_started
    assert reuse.native_calls == [False, True]
    assert outcome.service_diagnostics["canonical_terminal_cleanup"]["terminal_input_release_confirmed"]


def test_sa1_cannot_substitute_other_revision_with_same_semantic_effect(stack):
    card = _card(stack)
    goal = {
        "kind": "scene_state_predicate", "scene_path": stack.entry.effect_signature["scene_path"],
        "operator": "eq", "expected": True, "require_fresh": True,
    }
    result = stack.activation.activate(
        scene_state=stack.host.observe_environment_fresh_once().scene_state,
        product_context=stack.host.begin_fresh_cognition_applicability_context(), goal_ref="goal.exact",
        goal_predicate=goal, goal_intent=stack.entry.intent_family,
        composition_family=stack.entry.applicability["composition_family"],
        side_effect_policy=stack.entry.side_effect_policy,
        confirmed_entry=replace(stack.entry, content_hash="sha256:" + "c" * 64),
        confirmed_registry_revision=card["confirmation"]["registry_revision"],
        confirmed_registry_root=card["confirmation"]["registry_root"],
    )
    assert not result.activated and result.reason == "SA1_CONFIRMED_SKILL_IDENTITY_MISMATCH"
    assert stack.activation.latest_proposal_envelope() is None


def test_real_same_family_alternative_revision_cannot_replace_the_confirmed_entry(stack):
    # Both versions are legitimately enabled. The existing goal planner prefers
    # r0; the human matcher uniquely presents r1 by its distinct display label.
    _install(stack.library, stack.entry.capability_id, stack.entry.effect_signature["scene_path"],
             revision="r0", display_name="Alternative wording", asset_subdir="alternative")
    card = _card(stack)
    assert card["entry_key"] == stack.entry.entry_key
    result = _invoke(stack, card)
    assert not result["submitted"], result
    assert result["reason"] == "SA1_CONFIRMED_SKILL_IDENTITY_MISMATCH", result
    assert not stack.outcomes and stack.app.active_run_ids() == ()


@pytest.mark.parametrize("stage", ["sa2", "inbox", "compiled"])
@pytest.mark.parametrize("change", ["revoked", "manifest", "blueprint"])
def test_drift_after_confirmation_is_rechecked_at_existing_admission_and_pre_runner(stack, monkeypatch, stage, change):
    card = _card(stack)
    def mutate():
        if change == "revoked":
            stack.library.revoke_membership(**revoke_payload(stack.library, stack.entry))
        else:
            path = stack.library.root / getattr(stack.entry, f"{change}_relative_path")
            path.write_bytes(path.read_bytes() + b"\n")
    if stage == "sa2":
        original = stack.admission.admit_and_materialize
        def changed(**kwargs):
            mutate()
            return original(**kwargs)
        monkeypatch.setattr(stack.admission, "admit_and_materialize", changed)
    elif stage == "inbox":
        original = stack.inbox.submit
        def changed(request):
            mutate()
            return original(request)
        monkeypatch.setattr(stack.inbox, "submit", changed)
    else:
        original = stack.app.execute
        def changed(ticket, **kwargs):
            mutate()
            return original(ticket, **kwargs)
        monkeypatch.setattr(stack.app, "execute", changed)
    result = _invoke(stack, card)
    if result["submitted"]:
        outcome = _terminal(stack, result)
        assert not outcome.receipt.ok and not outcome.receipt.runner_started
    else:
        assert not stack.outcomes
    assert stack.app.active_run_ids() == ()


def test_ic2_cancel_wins_between_confirmed_selection_and_application_handoff(stack, monkeypatch):
    card = _card(stack)
    entered, proceed = Event(), Event()
    original = stack.registry.resolve_exact_entry
    def blocked(*args, **kwargs):
        if stack.inbox.health().processing_request:
            entered.set()
            assert proceed.wait(5)
        return original(*args, **kwargs)
    monkeypatch.setattr(stack.registry, "resolve_exact_entry", blocked)
    results = []
    worker = Thread(target=lambda: results.append(_invoke(stack, card)), daemon=True)
    worker.start()
    try:
        assert entered.wait(5)
        cancellation = stack.inbox.cancel_request("request.exact")
        assert cancellation["accepted"] and not cancellation["cleanup_confirmed"]
    finally:
        proceed.set()
        worker.join(5)
    assert not worker.is_alive() and not results[0]["submitted"]
    assert not stack.outcomes and stack.app.active_run_ids() == ()
    assert not _invoke(stack, card)["submitted"]  # terminal request cannot be replayed


def test_stale_semantic_entry_is_not_presented_as_exact_current_asset(stack, monkeypatch):
    state = stack.semantic.synchronize()
    state["entries"][0]["content_hash"] = "sha256:" + "d" * 64
    monkeypatch.setattr(stack.semantic, "synchronize", lambda: deepcopy(state))
    with pytest.raises(ValueError, match="SEMANTIC_ENTRY_STALE"):
        _card(stack)
    assert not stack.outcomes


@pytest.mark.parametrize("change", ["goal_satisfied", "environment", "not_fresh", "goal_context"])
def test_current_scene_and_applicability_change_after_admission_prevents_runner(stack, monkeypatch, change):
    card = _card(stack)
    observe = stack.host.observe_environment_fresh_once
    def changed():
        result = observe()
        if stack.observations >= 3:
            if change == "goal_satisfied":
                result.scene_state["facts"][stack.entry.effect_signature["scene_path"].split(".")[1]] = True
            elif change == "not_fresh":
                result.scene_state["fresh"] = False
            elif change == "environment":
                monkeypatch.setattr(stack.host, "current_observation_applicability_facts", lambda: {
                    "environment_contract_id": "environment.changed", "product_owned": True,
                })
            else:
                monkeypatch.setattr(stack.host, "current_cognition_applicability_context", lambda: None)
        return result
    monkeypatch.setattr(stack.host, "observe_environment_fresh_once", changed)
    result = _invoke(stack, card)
    assert not result["submitted"], result
    assert not stack.outcomes and stack.app.active_run_ids() == ()


def test_missing_full_confirmation_fails_fast(stack):
    card = _card(stack)
    with pytest.raises(ValueError, match="expected_skill"):
        stack.server._dispatch(CONTROL_INSTALLED_SKILL_INVOKE, {
            "text": card["display_name"], "expected_entry_key": card["entry_key"],
        })
    assert not stack.outcomes


@pytest.mark.parametrize("filename", ["installed_skill_product.py", "cognition_semantic_composition_activation.py",
    "cognition_semantic_composition_final_admission.py", "resident_conversation_window.py"])
@pytest.mark.parametrize("authority", ["LearnedBehaviorLibraryRepository", "LearnedCapabilityRegistryRepository",
    "LearnedCapabilitySemanticIndexRepository", "Runner", "InputOwnership", "run_canonical_product"])
def test_architecture_rejects_aliased_replacement_skill_or_runtime_authority(tmp_path, filename, authority):
    from automation_studio.architecture_guard import guard_source_tree
    package = tmp_path / "automation_studio"
    package.mkdir()
    (package / filename).write_text(f"from automation_studio.owner import {authority} as bypass\nbypass()\n", encoding="utf-8")
    report = guard_source_tree(tmp_path)
    assert any(item.code == "INSTALLED_SKILL_AUTHORITY_FORBIDDEN" for item in report.errors)


def test_normal_and_player2_call_same_existing_registry_verifier():
    for filename in ("resident_local_control.py", "resident_learned_skill_dispatch.py", "cognition_semantic_composition_final_admission.py"):
        tree = ast.parse((ROOT / "automation_studio" / filename).read_text(encoding="utf-8"))
        assert any(isinstance(node, ast.Attribute) and node.attr == "resolve_exact_entry" for node in ast.walk(tree))


def test_real_normal_and_player2_dispatch_share_verifier_and_application_owner(stack, monkeypatch):
    from automation_studio.resident_learned_skill_dispatch import dispatch_resident_learned_skill_once
    from tests.test_v4_473_0_p2s0_resident_learned_skill_dispatch import (
        _library_fixture, _session_with_action, _projection,
    )
    calls = []
    original = LearnedCapabilityRegistryRepository.resolve_exact_entry
    def record(repository, entry, **kwargs):
        calls.append((repository.root, entry.entry_key, deepcopy(kwargs)))
        return original(repository, entry, **kwargs)
    monkeypatch.setattr(LearnedCapabilityRegistryRepository, "resolve_exact_entry", record)
    normal = _invoke(stack, _card(stack))
    assert _terminal(stack, normal).receipt.ok
    _, p2_registry, _, _, _ = _library_fixture(stack.root / "p2")
    kernel, session, work = _session_with_action()
    result = dispatch_resident_learned_skill_once(
        kernel, p2_registry, session_id=session.session_id, work_ref=work.work_ref,
        current_projection=_projection(kernel, session), max_candidates=8,
        max_steps=20, run_timeout_ms=5000, application_run_owner=stack.host,
    )
    assert result.be5_result.execution_completed
    assert len([call for call in calls if call[0] == stack.registry.root]) >= 4
    assert len([call for call in calls if call[0] == p2_registry.root]) >= 2
    history = stack.host.journal_snapshot()["history"]
    assert len(history) == 2 and len({item["run_id"] for item in history}) == 2
    assert stack.app.active_run_ids() == ()
