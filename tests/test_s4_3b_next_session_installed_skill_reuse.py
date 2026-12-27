from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
import time
from types import SimpleNamespace

import pytest

from automation_studio.blueprint_runtime_product import RuntimeServiceBundle
from automation_studio.autonomous_practice_episode import AutonomousPracticeEpisodeProjectionService
from automation_studio.canonical_application_run_service import CanonicalApplicationRunService
from automation_studio.cognition_candidate_final_admission import CognitionCandidateApplicabilityContext
from automation_studio.cognition_semantic_composition_activation import CognitionSemanticCompositionActivation
from automation_studio.cognition_semantic_composition_final_admission import CognitionSemanticCompositionFinalAdmissionBridge
from automation_studio.learned_behavior_library import LearnedBehaviorLibraryRepository
from automation_studio.learned_capability_manifest import load_learned_capability_manifest
from automation_studio.learned_capability_registry import LearnedCapabilityRegistryQuery, LearnedCapabilityRegistryRepository
from automation_studio.learned_capability_semantic_index import LearnedCapabilitySemanticIndexRepository
from automation_studio.nodes.builtin import default_registry
from automation_studio.practice_permission import PracticePermissionRepository, PracticePermissionService
from automation_studio.resident_application_host import ResidentApplicationHost
from automation_studio.resident_request_inbox import ResidentRequestInbox
from automation_studio.supervised_autonomous_practice import SupervisedAutonomousPracticeSessionService
from tests.test_learned_skill_membership_revocation import installed, revoke_payload
from tests.test_s6_1a_input_release_truth_reproduction import (
    TARGETED_BACKEND, _WindowService, _isolated_native_service, _lease, _validator_for,
)


@pytest.fixture
def reuse(installed, tmp_path, monkeypatch):
    # Installation belongs to the preceding session fixture. No teaching/review
    # object is supplied to the newly constructed reuse services below.
    _, _, _, old_library, _, expected_entry, _, old_host = installed
    target = old_host.window_target_snapshot()
    permission_path = tmp_path / "permissions.json"

    def permission_service():
        return PracticePermissionService(
            PracticePermissionRepository(permission_path),
            window_target_snapshot_provider=lambda: deepcopy(target),
            window_target_reresolve=lambda **_k: deepcopy(target),
        )

    old_permission = permission_service()
    profile = old_permission.upsert_profile({
        "profile_id": "practice.existing",
        "display_name": "Existing permission",
        "target_profile_id": target["active_profile_id"],
        "target_profile_revision": target["active_profile"]["profile_revision"],
        "capability_ids": [expected_entry.capability_id],
        "allowed_side_effect_policies": ["SEND_INPUT"],
        "budget": {"max_session_duration_ms": 10_000, "max_actions": 1, "max_failures": 0},
    }, expected_profile_revision=0)
    del old_permission

    library = LearnedBehaviorLibraryRepository(old_library.root)
    registry = LearnedCapabilityRegistryRepository(library.root, library_repository=library)
    entry = registry.query(LearnedCapabilityRegistryQuery.create("query.new.session")).matches[0].entry
    assert (entry.capability_id, entry.revision, entry.content_hash) == (
        expected_entry.capability_id, expected_entry.revision, expected_entry.content_hash,
    )
    manifest = load_learned_capability_manifest(library.root / entry.manifest_relative_path)
    semantic = LearnedCapabilitySemanticIndexRepository(library.root, registry_repository=registry)
    activation = CognitionSemanticCompositionActivation(semantic_index=semantic)
    admission = CognitionSemanticCompositionFinalAdmissionBridge(
        cognition_activation=activation, registry_repository=registry,
        semantic_index=semantic, node_registry=default_registry(),
    )
    permission = permission_service()
    assert permission.get_profile(profile.profile_id) == profile

    released_keys = []
    native_service, native_calls = _isolated_native_service(monkeypatch, TARGETED_BACKEND, "none", released_keys=released_keys)
    monkeypatch.setattr(CanonicalApplicationRunService, "_build_application_services", staticmethod(
        lambda _request: RuntimeServiceBundle(input_service=native_service, input_window_service=_WindowService())
    ))
    lease = replace(_lease(), profile_id=target["active_profile_id"],
                    binding_generation=target["binding_generation"],
                    window_generation=target["window_generation"])
    app = CanonicalApplicationRunService(
        window_target_lease_provider=lambda role: lease if role == "primary" else None,
        window_target_lease_validator=_validator_for(lease),
    )
    outcomes = []
    execute = app.execute

    def record_execution(*args, **kwargs):
        outcome = execute(*args, **kwargs)
        outcomes.append(outcome)
        return outcome

    monkeypatch.setattr(app, "execute", record_execution)
    host = ResidentApplicationHost(application_service=app, window_target_profile_path=tmp_path / "targets.json")
    monkeypatch.setattr(host, "reresolve_window_target", lambda **_k: deepcopy(target))
    state = SimpleNamespace(effect=True, observations=[], context=None)
    admissions = []
    admit = admission.admit_and_materialize

    def record_admission(**kwargs):
        result = admit(**kwargs)
        admissions.append(result)
        return result

    monkeypatch.setattr(admission, "admit_and_materialize", record_admission)

    def observe():
        n = len(state.observations) + 1
        after = bool(native_calls and native_calls[-1])
        if after:
            time.sleep(0.02)  # A distinct producer tick on Windows, not a fabricated timestamp.
        observed_at = time.monotonic()
        effect = dict(manifest.effect_signature)
        path = str(effect["scene_path"]).split(".")
        expected = effect["expected"]
        actual = expected if after and state.effect else (not expected if isinstance(expected, bool) else 1.0)
        scene = {
            "fresh": True, "frame_id": f"frame.reuse.{n}", "observed_at_ms": int(observed_at * 1000),
            "coordinate_space": "window_content",
            "perception": {"frame_manifest": {
                "frame_id": f"frame.reuse.{n}", "materialization_id": "materialization.reuse",
                "source_generation": target["binding_generation"],
                "backend_generation": 1, "device_generation": 1,
                "window_generation": target["window_generation"], "coordinate_space": "window_content",
                "captured_at_monotonic": observed_at,
            }},
        }
        parent = scene
        for key in path[:-1]:
            parent = parent.setdefault(key, {})
        parent[path[-1]] = actual
        state.observations.append(deepcopy(scene))
        return SimpleNamespace(ok=True, scene_state=scene, observed_at_ms=int(observed_at * 1000),
                               observation_session_id="observation.reuse", source_blueprint_path="observation.json")

    def begin_context():
        state.context = CognitionCandidateApplicabilityContext(
            goal_id=f"goal.reuse.{len(state.observations)}",
            environment_contract_id=manifest.applicability["environment_contract_id"],
            learning_scope_id="scope.reuse",
        )
        return state.context

    # Environment observation/context ports are isolated; SA1, SA2, PP1, inbox,
    # Resident lifecycle, compiler, Runner and postcondition verifier stay real.
    from tests.ic5_fixtures import recording_observation_port
    recording_observation_port(host, observe)
    monkeypatch.setattr(host, "begin_fresh_cognition_applicability_context", begin_context)
    monkeypatch.setattr(host, "current_cognition_applicability_context", lambda: state.context)
    inbox = ResidentRequestInbox(host, project_root=tmp_path)
    episodes = AutonomousPracticeEpisodeProjectionService(tmp_path / "episodes", application_run_owner=host)
    session = SupervisedAutonomousPracticeSessionService(
        permission_service=permission, host=host, semantic_activation=activation,
        semantic_final_admission=admission, request_inbox=inbox,
        materialization_root=tmp_path / "sessions", poll_interval_s=0.01,
        practice_episode_projection=episodes,
    )
    request = {
        "permission_profile_id": profile.profile_id,
        "expected_permission_revision": profile.profile_revision,
        "expected_permission_content_hash": profile.content_hash,
        "requested_budget": profile.budget.to_dict(),
        "completion_policy": "first_observed_success", "inter_goal_delay_ms": 0,
        "goals": [{
            "goal_spec_id": "goal.reuse",
            "goal_predicate": {"kind": "scene_state_predicate", **{
                key: manifest.verification[key]
                for key in ("scene_path", "operator", "expected", "require_fresh")
            }},
            "goal_intent": manifest.intent_family,
            "composition_family": manifest.applicability["composition_family"],
            "side_effect_policy": entry.side_effect_policy,
            "capability_ids": [entry.capability_id],
        }],
    }
    value = SimpleNamespace(session=session, request=request, library=library, registry=registry,
                            entry=entry, permission=permission, target=target, profile=profile,
                            state=state, host=host, app=app, native_calls=native_calls, released_keys=released_keys,
                            permission_path=permission_path, activation=activation,
                            episodes=episodes, outcomes=outcomes, admissions=admissions)
    try:
        yield value
    finally:
        assert session.close(timeout_s=3)
        host.shutdown(timeout=3)


def test_reopened_skill_and_existing_permission_complete_canonical_reuse(reuse):
    library_bytes = reuse.library.path.read_bytes()
    permission_bytes = reuse.permission_path.read_bytes()
    blueprint_path = reuse.registry.resolve_blueprint_path(reuse.entry)
    blueprint_bytes = blueprint_path.read_bytes()
    start = reuse.session.start(reuse.request)
    assert start.accepted, start.reason
    result = reuse.session.wait_terminal(timeout_s=15)
    assert result["state"] == "COMPLETED", reuse.episodes.recent()["records"][-1]["outcome"]
    assert reuse.native_calls == [False, True]
    assert result["action_count"] == 1 and result["failure_count"] == 0
    steps = reuse.admissions[0].materialization.resolved_steps
    assert [(step.capability_id, step.revision, step.content_hash) for step in steps] == [
        (reuse.entry.capability_id, reuse.entry.revision, reuse.entry.content_hash)
    ]
    verification = result["last_postcondition_verification"]
    assert verification["observed"] and verification["fresh_observation"] and verification["evidence_refs"]
    terminal = reuse.host.snapshot(verification["source_run_id"])
    assert terminal.lifecycle_state == "SUCCEEDED"
    outcome = reuse.outcomes[0]
    assert outcome.receipt.runner_started and outcome.receipt.ok and outcome.unique_runner
    assert outcome.service_diagnostics["canonical_terminal_cleanup"]["terminal_input_release_confirmed"] is True
    assert len(reuse.state.observations) >= 3
    assert len({s["frame_id"] for s in reuse.state.observations}) == len(reuse.state.observations)
    assert reuse.library.path.read_bytes() == library_bytes
    assert reuse.permission_path.read_bytes() == permission_bytes
    assert blueprint_path.read_bytes() == blueprint_bytes
    assert reuse.app.active_run_ids() == ()
    assert reuse.episodes.recent()["records"][-1]["outcome"]["class"] == "success"


def test_canonical_success_without_fresh_effect_does_not_graduate_reuse(reuse):
    reuse.state.effect = False
    assert reuse.session.start(reuse.request).accepted
    result = reuse.session.wait_terminal(timeout_s=15)
    assert result["state"] == "FAILED", result["reason"]
    assert reuse.native_calls == [False, True]
    assert result["last_postcondition_verification"]["observed"] is False
    assert reuse.host.snapshot(result["last_postcondition_verification"]["source_run_id"]).lifecycle_state == "SUCCEEDED"


@pytest.mark.parametrize("change", ["revoked", "hash", "permission", "generation"])
def test_next_session_rechecks_authorities_before_input(reuse, change):
    if change == "revoked":
        reuse.library.revoke_membership(**revoke_payload(reuse.library, reuse.entry))
    elif change == "hash":
        path = reuse.registry.resolve_blueprint_path(reuse.entry)
        path.write_bytes(path.read_bytes() + b"\n")
    elif change == "permission":
        reuse.permission.set_enabled(reuse.profile.profile_id,
                                     expected_profile_revision=reuse.profile.profile_revision, enabled=False)
    else:
        activate = reuse.activation.activate

        def changed(**kwargs):
            result = activate(**kwargs)
            reuse.target["binding_generation"] += 1
            return result

        reuse.activation.activate = changed
    start = reuse.session.start(reuse.request)
    if start.accepted:
        result = reuse.session.wait_terminal(timeout_s=15)
        assert result["state"] == "FAILED", result
    else:
        assert "PERMISSION" in start.reason
    assert reuse.native_calls == []
    assert reuse.app.active_run_ids() == ()
