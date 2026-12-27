from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import threading

from automation_studio.behavior_learning import behavior_learning_scope_id
from automation_studio.blueprint_v2.serializer import load_blueprint_v2, save_blueprint_v2
from automation_studio.canonical_product_run_service_v4254 import V4254_MINIMAL_PROJECT
from automation_studio.cognition_activation_ingress import (
    RA1_CANDIDATE_ALREADY_CLAIMED,
    CognitionActivationIngress,
)
from automation_studio.cognition_candidate_final_admission import (
    CognitionCandidateApplicabilityContext,
    CognitionCandidateEnvelope,
)
from automation_studio.model_free_deliberation import DeliberationIntentCandidateRef
from automation_studio.resident_application_host import ResidentApplicationHost
from automation_studio.resident_environment_context import OBSERVATION_MODE_ON_DEMAND
from automation_studio.resident_local_control import (
    CONTROL_COGNITION_CANDIDATE_ACTIVATE,
    ResidentLocalControlServer,
)


ROOT = Path(__file__).resolve().parents[1]


class _NoopRegistry:
    def query(self, *_args, **_kwargs):
        raise AssertionError("claim-only test must not query Registry")


def _envelope() -> CognitionCandidateEnvelope:
    candidate = DeliberationIntentCandidateRef(
        intent_candidate_id="intent.claim.fixture",
        cognitive_state_id="cognitive.claim.fixture",
        state_revision=3,
        cycle_id=3,
        goal_ref="goal:claim.fixture",
        plan_candidate_id="plan.claim.fixture",
        capability_candidate_id="capability-candidate.claim.fixture",
        capability_ref="capability:cap.claim.fixture@rev-1",
        evidence_refs=("evidence:claim.fixture",),
        confidence=0.9,
    )
    return CognitionCandidateEnvelope(
        source_run_id="run.claim.source",
        goal_ref="goal:claim.fixture",
        intent_candidate=candidate,
        failure_fingerprint="failure:claim.fixture",
        source_scene_projection={
            "frame_id": "frame-1",
            "materialization_id": "mat-1",
            "source_generation": 1,
            "backend_generation": 1,
            "device_generation": 1,
            "window_generation": 1,
            "coordinate_space": "screen",
            "captured_at_monotonic": 1.0,
            "observed_at_ms": 1001,
            "fresh": True,
        },
        environment_contract_id="env.claim.fixture",
        learning_scope_id="scope.claim.fixture",
        source_evidence_refs=("evidence:claim.fixture",),
    )


def _context(envelope: CognitionCandidateEnvelope) -> CognitionCandidateApplicabilityContext:
    return CognitionCandidateApplicabilityContext(
        goal_id=envelope.goal_ref,
        environment_contract_id=envelope.environment_contract_id,
        learning_scope_id=envelope.learning_scope_id,
        source_run_id="run.current.product",
        source_blueprint_path="current.blueprint_v2.json",
    )


def _seed_ingress(envelope: CognitionCandidateEnvelope) -> CognitionActivationIngress:
    ingress = CognitionActivationIngress(
        capability_registry=_NoopRegistry(),
        strategy_snapshot_provider=lambda: {},
    )
    with ingress._lock:  # focused fixture: seed the process-local RA1 handoff directly
        ingress._latest_ra1_candidate_envelope = envelope
    return ingress


def _scene(frame: int) -> dict:
    return {
        "frame_id": f"frame-{frame}",
        "coordinate_space": "screen",
        "observed_at_ms": 1000 + frame,
        "fresh": True,
        "perception": {
            "frame_manifest": {
                "frame_id": f"frame-{frame}",
                "materialization_id": f"mat-{frame}",
                "source_generation": frame,
                "backend_generation": 1,
                "device_generation": 1,
                "window_generation": 1,
                "coordinate_space": "screen",
                "captured_at_monotonic": 10.0 + frame,
            }
        },
    }


def _write_context_blueprint(
    path: Path,
    *,
    goal_id: str,
    environment_contract_id: str,
) -> Path:
    project = deepcopy(load_blueprint_v2(ROOT / V4254_MINIMAL_PROJECT))
    project.meta = dict(project.meta or {})
    scope = behavior_learning_scope_id(goal_id, environment_contract_id)
    project.meta["behavior_reuse"] = {
        "mode": "learned_behavior_reuse",
        "goal_id": goal_id,
        "environment_contract_id": environment_contract_id,
        "learning_scope_id": scope,
    }
    project.meta["self_authoring_environment_contract"] = {
        "contract_id": environment_contract_id,
    }
    save_blueprint_v2(project, path)
    return path


def test_resident_current_applicability_context_is_host_owned_and_tracks_observation_environment(tmp_path: Path) -> None:
    goal_id = "goal:product-context"
    env_a = "environment.contract.A"
    env_b = "environment.contract.B"
    run_source = _write_context_blueprint(
        tmp_path / "run-a.blueprint_v2.json",
        goal_id=goal_id,
        environment_contract_id=env_a,
    )
    observation_a = _write_context_blueprint(
        tmp_path / "observe-a.blueprint_v2.json",
        goal_id=goal_id,
        environment_contract_id=env_a,
    )
    observation_b = _write_context_blueprint(
        tmp_path / "observe-b.blueprint_v2.json",
        goal_id=goal_id,
        environment_contract_id=env_b,
    )

    host = ResidentApplicationHost(
        journal_path=tmp_path / "resident-journal.json",
        unresolved_work_path=tmp_path / "unresolved-work.json",
    )
    host.configure_environment_observation(
        mode=OBSERVATION_MODE_ON_DEMAND,
        source_blueprint_path=observation_a,
    )
    with host._lock:  # focused lifecycle fixture: emulate the latest canonical terminal fact
        host._last_terminal_run_id = "run.context.A"
        host._last_terminal_source_blueprint_path = str(run_source)

    context = host.current_cognition_applicability_context()
    assert context is not None
    assert context.product_owned is True
    assert context.caller_declared is False
    assert context.cognition_declared is False
    assert context.goal_id == goal_id
    assert context.environment_contract_id == env_a
    assert context.learning_scope_id == behavior_learning_scope_id(goal_id, env_a)
    assert "resident_last_terminal_canonical_run" in context.source_kind
    assert "resident_observation_environment" in context.source_kind

    # Switching only the Resident-owned observation environment invalidates the
    # previous run context.  Candidate/caller data cannot override this mismatch.
    host.configure_environment_observation(
        mode=OBSERVATION_MODE_ON_DEMAND,
        source_blueprint_path=observation_b,
    )
    assert host.current_cognition_applicability_context() is None


def test_atomic_candidate_claim_allows_exactly_one_concurrent_product_activation(tmp_path: Path) -> None:
    envelope = _envelope()
    ingress = _seed_ingress(envelope)
    first_observing = threading.Event()
    release_first = threading.Event()

    class Host:
        def __init__(self):
            self.observation_calls = 0

        def observe_environment_fresh_once(self):
            self.observation_calls += 1
            first_observing.set()
            assert release_first.wait(timeout=5.0)
            return SimpleNamespace(ok=True, reason="fresh", scene_state=_scene(2))

        def current_cognition_applicability_context(self):
            return _context(envelope)

    class Bridge:
        def __init__(self):
            self.calls = 0

        def admit(self, **kwargs):
            self.calls += 1
            path = Path(kwargs["target_path"]).resolve(strict=False)
            return SimpleNamespace(
                admitted=True,
                saved_blueprint_path=str(path),
                to_dict=lambda: {
                    "ok": True,
                    "admitted": True,
                    "reason": "COGNITION_CANDIDATE_ADMITTED",
                    "saved_blueprint_path": str(path),
                },
            )

    class Inbox:
        def __init__(self):
            self.requests = []
            self.lock = threading.Lock()

        def submit(self, request):
            with self.lock:
                self.requests.append(request)
            return SimpleNamespace(
                accepted=True,
                to_dict=lambda: {"accepted": True, "reason": "REQUEST_RUN_ACCEPTED"},
            )

    host = Host()
    bridge = Bridge()
    inbox = Inbox()
    server = ResidentLocalControlServer(
        host,
        inbox,
        state_dir=tmp_path,
        request_process_stop=lambda _reason: None,
        started_at_ms=1,
        cognition_activation_ingress=ingress,
        cognition_candidate_final_admission=bridge,
    )
    payload = {
        "intent_candidate_id": envelope.intent_candidate.intent_candidate_id,
        "source_run_id": envelope.source_run_id,
    }
    results: list[dict] = []

    def activate() -> None:
        results.append(server._dispatch(CONTROL_COGNITION_CANDIDATE_ACTIVATE, payload))

    first = threading.Thread(target=activate)
    first.start()
    assert first_observing.wait(timeout=5.0)
    second = threading.Thread(target=activate)
    second.start()
    second.join(timeout=5.0)
    assert not second.is_alive()
    release_first.set()
    first.join(timeout=5.0)
    assert not first.is_alive()

    assert len(results) == 2
    assert sum(1 for item in results if item.get("submitted") is True) == 1
    blocked = [item for item in results if item.get("submitted") is not True]
    assert len(blocked) == 1
    assert blocked[0]["reason"] == RA1_CANDIDATE_ALREADY_CLAIMED
    assert host.observation_calls == 1
    assert bridge.calls == 1
    assert len(inbox.requests) == 1
    assert ingress.latest_ra1_candidate_envelope() is None


def test_rejected_submission_releases_claim_and_next_explicit_activation_revalidates(tmp_path: Path) -> None:
    envelope = _envelope()
    ingress = _seed_ingress(envelope)

    class Host:
        def __init__(self):
            self.observation_calls = 0

        def observe_environment_fresh_once(self):
            self.observation_calls += 1
            return SimpleNamespace(
                ok=True,
                reason="fresh",
                scene_state=_scene(self.observation_calls + 1),
            )

        def current_cognition_applicability_context(self):
            return _context(envelope)

    class Bridge:
        def __init__(self):
            self.calls = 0

        def admit(self, **kwargs):
            self.calls += 1
            path = Path(kwargs["target_path"]).resolve(strict=False)
            return SimpleNamespace(
                admitted=True,
                saved_blueprint_path=str(path),
                to_dict=lambda: {"ok": True, "admitted": True, "reason": "COGNITION_CANDIDATE_ADMITTED"},
            )

    class Inbox:
        def __init__(self):
            self.calls = 0

        def submit(self, _request):
            self.calls += 1
            accepted = self.calls >= 2
            return SimpleNamespace(
                accepted=accepted,
                to_dict=lambda: {
                    "accepted": accepted,
                    "reason": "REQUEST_RUN_ACCEPTED" if accepted else "REQUEST_HOST_REJECTED",
                },
            )

    host = Host()
    bridge = Bridge()
    inbox = Inbox()
    server = ResidentLocalControlServer(
        host,
        inbox,
        state_dir=tmp_path,
        request_process_stop=lambda _reason: None,
        started_at_ms=1,
        cognition_activation_ingress=ingress,
        cognition_candidate_final_admission=bridge,
    )
    payload = {
        "intent_candidate_id": envelope.intent_candidate.intent_candidate_id,
        "source_run_id": envelope.source_run_id,
    }

    first = server._dispatch(CONTROL_COGNITION_CANDIDATE_ACTIVATE, payload)
    assert first["submitted"] is False
    assert first["reason"] == "COGNITION_CANDIDATE_PRODUCT_SUBMISSION_REJECTED"
    assert ingress.latest_ra1_candidate_envelope() is not None
    assert ingress.health()["ra1_candidate_claimed"] is False

    second = server._dispatch(CONTROL_COGNITION_CANDIDATE_ACTIVATE, payload)
    assert second["submitted"] is True
    assert second["candidate_retired"] is True
    assert ingress.latest_ra1_candidate_envelope() is None
    assert host.observation_calls == 2
    assert bridge.calls == 2
    assert inbox.calls == 2


def test_activation_exception_releases_claim_without_consuming_candidate(tmp_path: Path) -> None:
    import pytest

    envelope = _envelope()
    ingress = _seed_ingress(envelope)

    class ExplodingHost:
        def observe_environment_fresh_once(self):
            raise RuntimeError("synthetic observation failure")

        def current_cognition_applicability_context(self):
            return _context(envelope)

    class NeverBridge:
        def admit(self, **_kwargs):
            raise AssertionError("observation failure must stop before admission")

    class NeverInbox:
        def submit(self, _request):
            raise AssertionError("observation failure must stop before submission")

    server = ResidentLocalControlServer(
        ExplodingHost(),
        NeverInbox(),
        state_dir=tmp_path,
        request_process_stop=lambda _reason: None,
        started_at_ms=1,
        cognition_activation_ingress=ingress,
        cognition_candidate_final_admission=NeverBridge(),
    )
    payload = {
        "intent_candidate_id": envelope.intent_candidate.intent_candidate_id,
        "source_run_id": envelope.source_run_id,
    }
    with pytest.raises(RuntimeError, match="synthetic observation failure"):
        server._dispatch(CONTROL_COGNITION_CANDIDATE_ACTIVATE, payload)

    assert ingress.health()["ra1_candidate_claimed"] is False
    assert ingress.latest_ra1_candidate_envelope() is not None
    claim = ingress.claim_latest_ra1_candidate(
        intent_candidate_id=envelope.intent_candidate.intent_candidate_id,
        source_run_id=envelope.source_run_id,
    )
    assert claim.claimed is True
    assert ingress.release_ra1_candidate_activation_claim(
        claim_token=claim.claim_token,
        intent_candidate_id=envelope.intent_candidate.intent_candidate_id,
        source_run_id=envelope.source_run_id,
    ) is True


def test_resident_lifecycle_records_last_canonical_source_for_current_applicability(tmp_path: Path) -> None:
    import time
    from automation_studio.canonical_application_run_service import CanonicalApplicationRunRequest

    goal_id = "goal:lifecycle-context"
    environment_contract_id = "environment.contract.lifecycle"
    source = _write_context_blueprint(
        tmp_path / "lifecycle-context.blueprint_v2.json",
        goal_id=goal_id,
        environment_contract_id=environment_contract_id,
    )
    host = ResidentApplicationHost(
        journal_path=tmp_path / "resident-lifecycle-journal.json",
        unresolved_work_path=tmp_path / "resident-lifecycle-unresolved.json",
    )
    host.configure_environment_observation(
        mode=OBSERVATION_MODE_ON_DEMAND,
        source_blueprint_path=source,
    )
    submission = host.submit(
        CanonicalApplicationRunRequest(
            project_path=source,
            execution_mode="dry_run",
            requested_run_id="run.lifecycle-context",
            skip_wait=True,
            max_steps=32,
            source_surface="cognition_candidate_blocker_repair_test",
        )
    )
    assert submission.accepted is True
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline and host.health().active_run_id:
        time.sleep(0.005)
    assert host.health().active_run_id == ""

    context = host.current_cognition_applicability_context()
    assert context is not None
    assert context.source_run_id == submission.run_id
    assert context.goal_id == goal_id
    assert context.environment_contract_id == environment_contract_id
    assert context.learning_scope_id == behavior_learning_scope_id(goal_id, environment_contract_id)
    assert host.shutdown(timeout=2.0).stopped is True
