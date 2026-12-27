from __future__ import annotations

from pathlib import Path
from tests.ic5_fixtures import owned_run, with_effect_boundary

import pytest

from automation_studio.behavior_learning import BehaviorLearningEvidenceStore
from automation_studio.behavior_reuse import (
    BEHAVIOR_REUSE_CONTRACT,
    BEHAVIOR_REUSE_METADATA_SCHEMA,
    REUSE_MODE_LEARNED,
)
from automation_studio.behavior_promotion import BehaviorPromotionRequest, BehaviorPromotionService
from automation_studio.behavior_reliability import BehaviorReliabilityEvaluator
from automation_studio.cognition_activation_ingress import (
    _load_ra1_attempt_context,
    RA1CandidateActivationClaim,
    RA1_CANDIDATE_CLAIM_MISMATCH,
    RA1_CANDIDATE_CLAIM_OK,
)
from automation_studio.cognition_candidate_final_admission import (
    ADMISSION_OK,
    ADMISSION_SCENE_STALE,
    CognitionCandidateApplicabilityContext,
    CognitionCandidateEnvelope,
    CognitionCandidateFinalAdmissionBridge,
)
from automation_studio.learned_behavior_library import LearnedBehaviorLibraryRepository
from automation_studio.learned_capability_registry import (
    LearnedCapabilityRegistryQuery,
    LearnedCapabilityRegistryRepository,
)
from automation_studio.model_free_deliberation import DeliberationIntentCandidateRef
from automation_studio.nodes.builtin import default_registry
from automation_studio.self_authoring_behavior import compose_self_authored_behavior
from automation_studio.capability_discovery import build_capability_catalog_snapshot
from automation_studio.environment_goal_contract import (
    ENVIRONMENT_GOAL_REQUEST_SCHEMA,
    TARGET_DESCRIPTOR_SCHEMA,
    canonicalize_environment_goal_request,
    semantic_goal_id,
)
from automation_studio.phase12d_self_authoring_surface import EXPECTED_TEXT, TITLE
from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.blueprint_v2.serializer import load_blueprint_v2


ROOT = Path(__file__).resolve().parents[1]
SEED = ROOT / "examples" / "phase12d_self_authoring_product_gate" / "environment_seed.blueprint_v2.json"


def _goal() -> dict:
    raw = {
        "schema": ENVIRONMENT_GOAL_REQUEST_SCHEMA,
        "goal_id": "",
        "intent": "type_text",
        "requested_state": EXPECTED_TEXT,
        "target": {
            "schema": TARGET_DESCRIPTOR_SCHEMA,
            "kind": "window",
            "binding_key": "",
            "resource_key": "",
            "application_id": "",
            "process_name": "",
            "title_contains": TITLE,
            "expected_identity": "",
            "metadata": {},
        },
        "side_effect_policy": "SEND_INPUT",
        "preferred_strategies": ["typed_keyboard_input"],
        "constraints": {},
        "metadata": {},
    }
    raw["goal_id"] = semantic_goal_id(raw)
    return canonicalize_environment_goal_request(raw)


def _receipt(path: Path, run_id: str) -> dict:
    return owned_run(path, run_id)[1].receipt.to_dict()



@pytest.fixture(scope="module")
def admitted_fixture(tmp_path_factory):
    root = tmp_path_factory.mktemp("cognition_candidate_registry")
    registry = default_registry()
    source = root / "source.blueprint_v2.json"
    authored = compose_self_authored_behavior(_goal(), registry, seed_blueprint_path=SEED, target_path=source)
    from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
    save_blueprint_v2(with_effect_boundary(load_blueprint_v2(source)), source)
    store = BehaviorLearningEvidenceStore()
    for index in range(3):
        assert store.observe_terminal_receipt(source, _receipt(source, f"cognition-admission-{index}"), application_run_owner=owned_run(source, f"cognition-admission-{index}")[0]).committed
    evidence = store.evidence()[0]
    evaluator = BehaviorReliabilityEvaluator(store)
    catalog_revision = build_capability_catalog_snapshot(registry).catalog_revision
    assessment = evaluator.assess_revision(
        evidence.behavior_revision_id,
        current_catalog_revision=catalog_revision,
        verify_source_integrity=True,
    )
    assert assessment.promotion_eligible

    library = LearnedBehaviorLibraryRepository(root / "library")
    destination = library.destination_for_revision(evidence.behavior_revision_id)
    promotion = BehaviorPromotionService(evaluator, registry).promote(
        BehaviorPromotionRequest(
            behavior_revision_id=evidence.behavior_revision_id,
            destination_path=destination,
            explicit_promotion_requested=True,
            request_id="promotion.cognition-admission",
        ),
        current_catalog_revision=catalog_revision,
    )
    registered = library.register_promotion(promotion)
    assert registered.ok
    capability_registry = LearnedCapabilityRegistryRepository(library.root, library_repository=library)
    capability_registry.synchronize()
    result = capability_registry.query(
        LearnedCapabilityRegistryQuery.create(
            "fixture.exact",
            capability_ids=(promotion.capability_id,),
            allowed_admission_states=("promoted", "approved"),
        )
    )
    assert len(result.matches) == 1
    entry = result.matches[0].entry
    return root, registry, capability_registry, entry


def _scene(frame: int, *, fresh: bool = True) -> dict:
    return {
        "frame_id": f"frame-{frame}",
        "coordinate_space": "screen",
        "observed_at_ms": 1000 + frame,
        "fresh": fresh,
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


def _projection(frame: int) -> dict:
    scene = _scene(frame)
    manifest = scene["perception"]["frame_manifest"]
    return {
        **manifest,
        "observed_at_ms": scene["observed_at_ms"],
        "fresh": True,
    }


def _envelope(entry) -> CognitionCandidateEnvelope:
    goal_ref = str(dict(entry.intent_signature or {}).get("goal_id", "") or "")
    applicability = dict(entry.applicability or {})
    candidate = DeliberationIntentCandidateRef(
        intent_candidate_id="intent.ra1.alt.fixture",
        cognitive_state_id="cognitive.fixture",
        state_revision=5,
        cycle_id=5,
        goal_ref=goal_ref,
        plan_candidate_id="plan.fixture",
        capability_candidate_id="candidate.fixture",
        capability_ref=f"capability:{entry.entry_key}",
        evidence_refs=("evidence:verified-failure",),
        confidence=0.91,
    )
    return CognitionCandidateEnvelope(
        source_run_id="failed-run-2",
        goal_ref=goal_ref,
        intent_candidate=candidate,
        failure_fingerprint="failure:fixture",
        source_scene_projection=_projection(2),
        environment_contract_id=str(applicability.get("environment_contract_id", "") or ""),
        learning_scope_id=str(applicability.get("learning_scope_id", "") or ""),
        source_evidence_refs=("evidence:verified-failure",),
    )


def _context(entry, *, goal_id: str | None = None, environment_contract_id: str | None = None) -> CognitionCandidateApplicabilityContext:
    applicability = dict(entry.applicability or {})
    resolved_goal_id = goal_id or str(dict(entry.intent_signature or {}).get("goal_id", "") or "")
    resolved_environment = environment_contract_id or str(applicability.get("environment_contract_id", "") or "")
    from automation_studio.behavior_learning import behavior_learning_scope_id
    return CognitionCandidateApplicabilityContext(
        goal_id=resolved_goal_id,
        environment_contract_id=resolved_environment,
        learning_scope_id=behavior_learning_scope_id(resolved_goal_id, resolved_environment),
        source_run_id="current-product-run",
        source_blueprint_path="current-product.blueprint_v2.json",
    )


def _context_for_envelope(envelope: CognitionCandidateEnvelope) -> CognitionCandidateApplicabilityContext:
    return CognitionCandidateApplicabilityContext(
        goal_id=envelope.goal_ref,
        environment_contract_id=envelope.environment_contract_id,
        learning_scope_id=envelope.learning_scope_id,
        source_run_id="current-product-run",
        source_blueprint_path="current-product.blueprint_v2.json",
    )


def test_exact_ra1_candidate_uses_existing_arbiter_and_materializes_normal_saved_blueprint(admitted_fixture) -> None:
    root, registry, capability_registry, entry = admitted_fixture
    bridge = CognitionCandidateFinalAdmissionBridge(capability_registry=capability_registry, node_registry=registry)
    target = root / "admissions" / "candidate.blueprint_v2.json"
    result = bridge.admit(
        envelope=_envelope(entry),
        current_scene_state=_scene(3),
        current_applicability_context=_context(entry),
        target_path=target,
        now_ms=5000,
    )
    assert result.ok is True
    assert result.admitted is True
    assert result.reason == ADMISSION_OK
    assert result.capability_id == entry.capability_id
    assert result.capability_revision == entry.revision
    assert result.arbitration_revision.startswith("arbitration:")
    assert result.active_intent["candidate_id"] == "intent.ra1.alt.fixture"
    assert result.saved_blueprint_path == str(target.resolve(strict=False))
    assert result.automatic_submission is False
    assert result.execution_authority is False
    assert result.runtime_plan_authority is False
    assert result.input_authority is False

    project = load_blueprint_v2(target)
    assert project.meta["cognition_candidate_admission"]["intent_candidate_id"] == "intent.ra1.alt.fixture"
    assert project.meta["cognition_candidate_admission"]["automatic_submission"] is False

    reuse = dict(project.meta.get("behavior_reuse", {}) or {})
    assert reuse["schema"] == BEHAVIOR_REUSE_METADATA_SCHEMA
    assert reuse["contract"] == BEHAVIOR_REUSE_CONTRACT
    assert reuse["mode"] == REUSE_MODE_LEARNED
    assert reuse["goal_id"] == _envelope(entry).goal_ref
    assert reuse["environment_contract_id"] == _envelope(entry).environment_contract_id
    assert reuse["learning_scope_id"] == _envelope(entry).learning_scope_id
    assert reuse["selected_capability_id"] == entry.capability_id
    assert reuse["selected_capability_revision_or_hash"] == entry.revision
    assert reuse["selected_behavior_revision_id"] == str(entry.provenance.get("behavior_revision_id", "") or "")
    assert reuse["selected_source_blueprint_sha256"] == str(entry.provenance.get("source_blueprint_sha256", "") or "")
    assert reuse["selected_behavior_definition_digest"] == str(entry.provenance.get("source_behavior_definition_digest", "") or "")
    assert reuse["current_atomic_catalog_revision"] == build_capability_catalog_snapshot(registry).catalog_revision
    assert reuse["self_authoring_fallback_used"] is False
    assert reuse["runtime_authority"] is False
    assert reuse["input_authority"] is False

    # The Saved Blueprint created by cognition recovery must be consumable by the
    # *existing* RA1 failure-attribution loader.  This proves a later verified failure
    # does not fall out of the canonical learned-behavior recovery path after one hop.
    attempt = _load_ra1_attempt_context(target)
    assert attempt is not None
    assert attempt.goal_ref == reuse["goal_id"]
    assert attempt.environment_contract_id == reuse["environment_contract_id"]
    assert attempt.learning_scope_id == reuse["learning_scope_id"]
    assert attempt.attempted_capability_id == entry.capability_id
    assert attempt.attempted_capability_ref == f"learned-capability:{entry.capability_id}@{entry.revision}"
    assert attempt.attempt_binding_ref.startswith("attempt-binding:sha256:")

    assert [item.capability_id for item in project.project_capability_imports] == [entry.capability_id]
    compiled = compile_saved_blueprint_product(target)
    assert compiled.plan.meta["compiler"] == "blueprint_v2_to_runtime_plan"
    assert compiled.plan.meta["product_path"] == "saved_blueprint_v2_to_runtime_plan_to_unique_runner"
    assert compiled.plan.meta.get("second_runner", False) is False


def test_admission_requires_strictly_newer_fresh_scene(admitted_fixture) -> None:
    root, registry, capability_registry, entry = admitted_fixture
    bridge = CognitionCandidateFinalAdmissionBridge(capability_registry=capability_registry, node_registry=registry)
    result = bridge.admit(
        envelope=_envelope(entry),
        current_scene_state=_scene(2),
        current_applicability_context=_context(entry),
        target_path=root / "admissions" / "stale.blueprint_v2.json",
        now_ms=5000,
    )
    assert result.ok is True
    assert result.admitted is False
    assert result.reason == ADMISSION_SCENE_STALE
    assert not (root / "admissions" / "stale.blueprint_v2.json").exists()


def test_exact_registry_revision_is_required_and_no_submission_authority(admitted_fixture) -> None:
    root, registry, capability_registry, entry = admitted_fixture
    bridge = CognitionCandidateFinalAdmissionBridge(capability_registry=capability_registry, node_registry=registry)
    wrong = DeliberationIntentCandidateRef(
        intent_candidate_id="intent.ra1.alt.wrong-revision",
        cognitive_state_id="cognitive.fixture",
        state_revision=5,
        cycle_id=5,
        goal_ref="goal:fixture",
        plan_candidate_id="plan.fixture",
        capability_candidate_id="candidate.fixture",
        capability_ref=f"capability:{entry.capability_id}@definitely-not-current",
        evidence_refs=("evidence:verified-failure",),
        confidence=0.91,
    )
    envelope = CognitionCandidateEnvelope(
        source_run_id="failed-run-2",
        goal_ref="goal:fixture",
        intent_candidate=wrong,
        failure_fingerprint="failure:fixture",
        source_scene_projection=_projection(2),
    )
    result = bridge.admit(
        envelope=envelope,
        current_scene_state=_scene(3),
        current_applicability_context=_context(entry),
        target_path=root / "admissions" / "wrong.blueprint_v2.json",
        now_ms=5000,
    )
    assert result.admitted is False
    assert result.execution_authority is False
    assert result.runner_authority is False
    assert result.input_authority is False
    assert bridge.automatic_submission is False


def test_typed_resident_control_product_operation_uses_host_fresh_observation_and_never_auto_submits(tmp_path: Path) -> None:
    from types import SimpleNamespace
    from automation_studio.resident_local_control import (
        CONTROL_COGNITION_CANDIDATE_ADMIT,
        ResidentLocalControlServer,
    )

    candidate = DeliberationIntentCandidateRef(
        intent_candidate_id="intent.control.fixture",
        cognitive_state_id="cognitive.control",
        state_revision=2,
        cycle_id=2,
        goal_ref="goal:control",
        plan_candidate_id="plan.control",
        capability_candidate_id="cap.control",
        capability_ref="capability:cap.control@rev-1",
        evidence_refs=("evidence:control",),
        confidence=0.8,
    )
    envelope = CognitionCandidateEnvelope(
        source_run_id="run-control-failed",
        goal_ref="goal:control",
        intent_candidate=candidate,
        failure_fingerprint="failure:control",
        source_scene_projection=_projection(5),
    )

    class FakeIngress:
        def latest_ra1_candidate_envelope(self):
            return envelope

    class FakeHost:
        calls = 0

        def observe_environment_fresh_once(self):
            self.calls += 1
            return SimpleNamespace(ok=True, reason="fresh", scene_state=_scene(6))

        def current_cognition_applicability_context(self):
            return _context_for_envelope(envelope)

    class FakeBridge:
        def __init__(self):
            self.calls = []

        def admit(self, **kwargs):
            self.calls.append(kwargs)
            return SimpleNamespace(
                admitted=True,
                to_dict=lambda: {
                    "ok": True,
                    "admitted": True,
                    "reason": ADMISSION_OK,
                    "saved_blueprint_path": str(kwargs["target_path"]),
                    "automatic_submission": False,
                    "execution_authority": False,
                    "runtime_plan_authority": False,
                    "runner_authority": False,
                    "input_authority": False,
                    "capture_authority": False,
                },
            )

    class FailIfSubmittedInbox:
        def submit(self, _request):
            raise AssertionError("candidate admission must not auto-submit a run")

    host = FakeHost()
    bridge = FakeBridge()
    server = ResidentLocalControlServer(
        host,
        FailIfSubmittedInbox(),
        state_dir=tmp_path,
        request_process_stop=lambda _reason: None,
        started_at_ms=1,
        cognition_activation_ingress=FakeIngress(),
        cognition_candidate_final_admission=bridge,
    )
    result = server._dispatch(CONTROL_COGNITION_CANDIDATE_ADMIT, {})
    assert result["admitted"] is True
    assert result["explicit_submit_required"] is True
    assert result["next_product_operation"] == "submit_saved_blueprint"
    assert result["automatic_run_submission"] is False
    assert host.calls == 1
    assert len(bridge.calls) == 1
    assert bridge.calls[0]["envelope"].intent_candidate.intent_candidate_id == "intent.control.fixture"
    assert bridge.calls[0]["current_scene_state"]["frame_id"] == "frame-6"


def test_admission_rejects_applicability_context_mismatch(admitted_fixture) -> None:
    root, registry, capability_registry, entry = admitted_fixture
    bridge = CognitionCandidateFinalAdmissionBridge(capability_registry=capability_registry, node_registry=registry)
    envelope = _envelope(entry)
    mismatched = CognitionCandidateEnvelope(
        source_run_id=envelope.source_run_id,
        goal_ref=envelope.goal_ref,
        intent_candidate=envelope.intent_candidate,
        failure_fingerprint=envelope.failure_fingerprint,
        source_scene_projection=envelope.source_scene_projection,
        environment_contract_id="different.environment.contract",
        learning_scope_id=envelope.learning_scope_id,
        source_evidence_refs=envelope.source_evidence_refs,
    )
    target = root / "admissions" / "applicability-mismatch.blueprint_v2.json"
    result = bridge.admit(
        envelope=mismatched,
        current_scene_state=_scene(3),
        current_applicability_context=_context(entry),
        target_path=target,
        now_ms=5000,
    )
    assert result.admitted is False
    assert "COGNITION_CANDIDATE_APPLICABILITY_MISMATCH:current_environment_contract_id" in result.reason
    assert not target.exists()


def test_explicit_candidate_activation_revalidates_then_submits_only_through_existing_inbox(tmp_path: Path) -> None:
    from types import SimpleNamespace
    from automation_studio.resident_local_control import (
        CONTROL_COGNITION_CANDIDATE_ACTIVATE,
        ResidentLocalControlServer,
    )
    from automation_studio.resident_request_inbox import ResidentRunSavedBlueprintRequest

    candidate = DeliberationIntentCandidateRef(
        intent_candidate_id="intent.activate.fixture",
        cognitive_state_id="cognitive.activate",
        state_revision=3,
        cycle_id=3,
        goal_ref="goal:activate",
        plan_candidate_id="plan.activate",
        capability_candidate_id="cap.activate",
        capability_ref="capability:cap.activate@rev-1",
        evidence_refs=("evidence:activate",),
        confidence=0.88,
    )
    envelope = CognitionCandidateEnvelope(
        source_run_id="run-activate-source",
        goal_ref="goal:activate",
        intent_candidate=candidate,
        failure_fingerprint="failure:activate",
        source_scene_projection=_projection(10),
        environment_contract_id="env.activate",
        learning_scope_id="scope.activate",
    )

    class FakeIngress:
        def __init__(self):
            self.committed = []
            self.released = []

        def latest_ra1_candidate_envelope(self):
            return envelope

        def claim_latest_ra1_candidate(self, *, intent_candidate_id, source_run_id):
            if intent_candidate_id != candidate.intent_candidate_id or source_run_id != envelope.source_run_id:
                return RA1CandidateActivationClaim(
                    claimed=False,
                    reason=RA1_CANDIDATE_CLAIM_MISMATCH,
                    envelope=envelope,
                )
            return RA1CandidateActivationClaim(
                claimed=True,
                reason=RA1_CANDIDATE_CLAIM_OK,
                claim_token="claim.activate",
                envelope=envelope,
            )

        def commit_ra1_candidate_activation_claim(self, **kwargs):
            self.committed.append(kwargs)
            return True

        def release_ra1_candidate_activation_claim(self, **kwargs):
            self.released.append(kwargs)
            return True

    class FakeHost:
        calls = 0

        def observe_environment_fresh_once(self):
            self.calls += 1
            return SimpleNamespace(ok=True, reason="fresh", scene_state=_scene(11))

        def current_cognition_applicability_context(self):
            return _context_for_envelope(envelope)

    class FakeBridge:
        def __init__(self):
            self.calls = []

        def admit(self, **kwargs):
            self.calls.append(kwargs)
            path = Path(kwargs["target_path"]).resolve(strict=False)
            return SimpleNamespace(
                admitted=True,
                saved_blueprint_path=str(path),
                to_dict=lambda: {
                    "ok": True,
                    "admitted": True,
                    "reason": ADMISSION_OK,
                    "saved_blueprint_path": str(path),
                    "automatic_submission": False,
                },
            )

    class FakeInbox:
        def __init__(self):
            self.requests = []

        def submit(self, request):
            self.requests.append(request)
            return SimpleNamespace(
                accepted=True,
                to_dict=lambda: {
                    "accepted": True,
                    "reason": "REQUEST_RUN_ACCEPTED",
                    "request_id": "request.activate",
                },
            )

    ingress = FakeIngress()
    host = FakeHost()
    bridge = FakeBridge()
    inbox = FakeInbox()
    server = ResidentLocalControlServer(
        host,
        inbox,
        state_dir=tmp_path,
        request_process_stop=lambda _reason: None,
        started_at_ms=1,
        cognition_activation_ingress=ingress,
        cognition_candidate_final_admission=bridge,
    )
    result = server._dispatch(
        CONTROL_COGNITION_CANDIDATE_ACTIVATE,
        {
            "intent_candidate_id": candidate.intent_candidate_id,
            "source_run_id": envelope.source_run_id,
            "run": {"execution_mode": "dry_run"},
            "request_id": "request.activate",
        },
    )
    assert result["submitted"] is True
    assert result["reason"] == "COGNITION_CANDIDATE_PRODUCT_SUBMISSION_ACCEPTED"
    assert result["explicit_activation"] is True
    assert result["automatic_activation"] is False
    assert result["existing_request_inbox_only"] is True
    assert result["canonical_product_path_only"] is True
    assert result["direct_runner_authority"] is False
    assert host.calls == 1
    assert len(bridge.calls) == 1
    assert len(inbox.requests) == 1
    submitted = inbox.requests[0]
    assert isinstance(submitted, ResidentRunSavedBlueprintRequest)
    assert submitted.project_path == result["admission"]["saved_blueprint_path"]
    assert submitted.run.execution_mode == "dry_run"
    assert submitted.request_id == "request.activate"
    assert len(ingress.committed) == 1
    assert ingress.committed[0]["intent_candidate_id"] == candidate.intent_candidate_id
    assert ingress.released == []
    assert result["candidate_retired"] is True


def test_explicit_candidate_activation_requires_exact_displayed_candidate_and_does_not_observe_on_mismatch(tmp_path: Path) -> None:
    from types import SimpleNamespace
    from automation_studio.resident_local_control import (
        CONTROL_COGNITION_CANDIDATE_ACTIVATE,
        ResidentLocalControlServer,
    )

    candidate = DeliberationIntentCandidateRef(
        intent_candidate_id="intent.latest.fixture",
        cognitive_state_id="cognitive.latest",
        state_revision=1,
        cycle_id=1,
        goal_ref="goal:latest",
        plan_candidate_id="plan.latest",
        capability_candidate_id="cap.latest",
        capability_ref="capability:cap.latest@rev-1",
        evidence_refs=(),
        confidence=0.7,
    )
    envelope = CognitionCandidateEnvelope(
        source_run_id="run-latest",
        goal_ref="goal:latest",
        intent_candidate=candidate,
        failure_fingerprint="failure:latest",
        source_scene_projection=_projection(1),
        environment_contract_id="env.latest",
        learning_scope_id="scope.latest",
    )

    class FakeIngress:
        def latest_ra1_candidate_envelope(self):
            return envelope

        def claim_latest_ra1_candidate(self, *, intent_candidate_id, source_run_id):
            return RA1CandidateActivationClaim(
                claimed=False,
                reason=RA1_CANDIDATE_CLAIM_MISMATCH,
                envelope=envelope,
            )

    class FailIfObservedHost:
        def observe_environment_fresh_once(self):
            raise AssertionError("mismatched explicit activation must fail before observation")

    class FailIfCalledBridge:
        def admit(self, **_kwargs):
            raise AssertionError("mismatched explicit activation must not enter final admission")

    class FailIfSubmittedInbox:
        def submit(self, _request):
            raise AssertionError("mismatched explicit activation must not submit")

    server = ResidentLocalControlServer(
        FailIfObservedHost(),
        FailIfSubmittedInbox(),
        state_dir=tmp_path,
        request_process_stop=lambda _reason: None,
        started_at_ms=1,
        cognition_activation_ingress=FakeIngress(),
        cognition_candidate_final_admission=FailIfCalledBridge(),
    )
    result = server._dispatch(
        CONTROL_COGNITION_CANDIDATE_ACTIVATE,
        {
            "intent_candidate_id": "intent.user-saw-older",
            "source_run_id": "run-latest",
        },
    )
    assert result["submitted"] is False
    assert result["reason"] == RA1_CANDIDATE_CLAIM_MISMATCH
    assert result["actual_intent_candidate_id"] if "actual_intent_candidate_id" in result else result["intent_candidate_id"] == candidate.intent_candidate_id


def test_rejected_existing_inbox_submission_keeps_candidate_available_for_explicit_retry(tmp_path: Path) -> None:
    from types import SimpleNamespace
    from automation_studio.resident_local_control import (
        CONTROL_COGNITION_CANDIDATE_ACTIVATE,
        ResidentLocalControlServer,
    )

    candidate = DeliberationIntentCandidateRef(
        intent_candidate_id="intent.retry.fixture",
        cognitive_state_id="cognitive.retry",
        state_revision=1,
        cycle_id=1,
        goal_ref="goal:retry",
        plan_candidate_id="plan.retry",
        capability_candidate_id="cap.retry",
        capability_ref="capability:cap.retry@rev-1",
        evidence_refs=(),
        confidence=0.7,
    )
    envelope = CognitionCandidateEnvelope(
        source_run_id="run-retry",
        goal_ref="goal:retry",
        intent_candidate=candidate,
        failure_fingerprint="failure:retry",
        source_scene_projection=_projection(1),
        environment_contract_id="env.retry",
        learning_scope_id="scope.retry",
    )

    class FakeIngress:
        released = []
        committed = []
        def latest_ra1_candidate_envelope(self):
            return envelope
        def claim_latest_ra1_candidate(self, *, intent_candidate_id, source_run_id):
            return RA1CandidateActivationClaim(
                claimed=True,
                reason=RA1_CANDIDATE_CLAIM_OK,
                claim_token="claim.retry",
                envelope=envelope,
            )
        def commit_ra1_candidate_activation_claim(self, **kwargs):
            self.committed.append(kwargs)
            return True
        def release_ra1_candidate_activation_claim(self, **kwargs):
            self.released.append(kwargs)
            return True

    class FakeHost:
        def observe_environment_fresh_once(self):
            return SimpleNamespace(ok=True, reason="fresh", scene_state=_scene(2))

        def current_cognition_applicability_context(self):
            return _context_for_envelope(envelope)

    class FakeBridge:
        def admit(self, **kwargs):
            return SimpleNamespace(
                admitted=True,
                saved_blueprint_path=str(Path(kwargs["target_path"]).resolve(strict=False)),
                to_dict=lambda: {"ok": True, "admitted": True, "reason": ADMISSION_OK},
            )

    class RejectingInbox:
        def submit(self, _request):
            return SimpleNamespace(
                accepted=False,
                to_dict=lambda: {"accepted": False, "reason": "REQUEST_HOST_REJECTED"},
            )

    ingress = FakeIngress()
    server = ResidentLocalControlServer(
        FakeHost(),
        RejectingInbox(),
        state_dir=tmp_path,
        request_process_stop=lambda _reason: None,
        started_at_ms=1,
        cognition_activation_ingress=ingress,
        cognition_candidate_final_admission=FakeBridge(),
    )
    result = server._dispatch(
        CONTROL_COGNITION_CANDIDATE_ACTIVATE,
        {
            "intent_candidate_id": candidate.intent_candidate_id,
            "source_run_id": envelope.source_run_id,
        },
    )
    assert result["submitted"] is False
    assert result["reason"] == "COGNITION_CANDIDATE_PRODUCT_SUBMISSION_REJECTED"
    assert result["candidate_retired"] is False
    assert ingress.committed == []
    assert len(ingress.released) == 1


def test_explicit_activation_real_inbox_translates_admitted_blueprint_into_one_canonical_application_request(admitted_fixture, tmp_path: Path) -> None:
    from types import SimpleNamespace
    from automation_studio.resident_application_host import ResidentHostSubmission
    from automation_studio.resident_local_control import (
        CONTROL_COGNITION_CANDIDATE_ACTIVATE,
        ResidentLocalControlServer,
    )
    from automation_studio.resident_request_inbox import ResidentRequestInbox

    root, registry, capability_registry, entry = admitted_fixture
    envelope = _envelope(entry)
    bridge = CognitionCandidateFinalAdmissionBridge(
        capability_registry=capability_registry,
        node_registry=registry,
    )

    class FakeIngress:
        def __init__(self):
            self.committed = []
            self.released = []
        def latest_ra1_candidate_envelope(self):
            return envelope
        def claim_latest_ra1_candidate(self, *, intent_candidate_id, source_run_id):
            return RA1CandidateActivationClaim(
                claimed=True,
                reason=RA1_CANDIDATE_CLAIM_OK,
                claim_token="claim.real-inbox",
                envelope=envelope,
            )
        def commit_ra1_candidate_activation_claim(self, **kwargs):
            self.committed.append(kwargs)
            return True
        def release_ra1_candidate_activation_claim(self, **kwargs):
            self.released.append(kwargs)
            return True

    class CanonicalHostBoundary:
        def health(self):
            return SimpleNamespace(state="IDLE")
        def __init__(self):
            self.requests = []
            self.observation_calls = 0
        def observe_environment_fresh_once(self):
            self.observation_calls += 1
            return SimpleNamespace(ok=True, reason="fresh", scene_state=_scene(3))
        def current_cognition_applicability_context(self):
            return _context_for_envelope(envelope)
        def submit(self, request):
            self.requests.append(request)
            return ResidentHostSubmission(
                schema="resident_host_submission_v0_1",
                contract="test_existing_canonical_host_boundary",
                accepted=True,
                run_id="run.from.existing.host",
                host_state="RUNNING",
                reason="HOST_ACCEPTED",
                submitted_at_ms=5001,
                process_id=123,
            )

    host = CanonicalHostBoundary()
    inbox = ResidentRequestInbox(host, registry=registry, project_root=root)
    ingress = FakeIngress()
    server = ResidentLocalControlServer(
        host,
        inbox,
        state_dir=tmp_path,
        request_process_stop=lambda _reason: None,
        started_at_ms=1,
        now_ms=lambda: 5000,
        cognition_activation_ingress=ingress,
        cognition_candidate_final_admission=bridge,
    )
    result = server._dispatch(
        CONTROL_COGNITION_CANDIDATE_ACTIVATE,
        {
            "intent_candidate_id": envelope.intent_candidate.intent_candidate_id,
            "source_run_id": envelope.source_run_id,
            "run": {
                "execution_mode": "dry_run",
                "max_steps": 8,
                "run_timeout_ms": 15000,
            },
            "request_id": "request.cognition.explicit.activation",
        },
    )
    assert result["submitted"] is True
    assert result["submission"]["accepted"] is True
    assert result["submission"]["run_id"] == "run.from.existing.host"
    assert result["candidate_retired"] is True
    assert host.observation_calls == 1
    assert len(host.requests) == 1
    canonical_request = host.requests[0]
    assert str(canonical_request.project_path).endswith(".blueprint_v2.json")
    assert canonical_request.execution_mode == "dry_run"
    assert canonical_request.max_steps == 8
    assert canonical_request.run_timeout_ms == 15000
    assert canonical_request.source_surface == "resident_local_control"
    assert len(ingress.committed) == 1
    assert ingress.committed[0]["intent_candidate_id"] == envelope.intent_candidate.intent_candidate_id
    assert ingress.released == []


def test_admission_rejects_activation_time_current_context_mismatch(admitted_fixture) -> None:
    root, registry, capability_registry, entry = admitted_fixture
    bridge = CognitionCandidateFinalAdmissionBridge(capability_registry=capability_registry, node_registry=registry)
    envelope = _envelope(entry)
    current = _context(entry, environment_contract_id="environment.contract.current.other")
    target = root / "admissions" / "current-context-mismatch.blueprint_v2.json"
    result = bridge.admit(
        envelope=envelope,
        current_scene_state=_scene(3),
        current_applicability_context=current,
        target_path=target,
        now_ms=5000,
    )
    assert result.admitted is False
    assert "COGNITION_CANDIDATE_APPLICABILITY_MISMATCH:current_environment_contract_id" in result.reason
    assert not target.exists()


def test_admission_fails_closed_when_current_product_context_is_unavailable(admitted_fixture) -> None:
    root, registry, capability_registry, entry = admitted_fixture
    bridge = CognitionCandidateFinalAdmissionBridge(capability_registry=capability_registry, node_registry=registry)
    target = root / "admissions" / "current-context-unavailable.blueprint_v2.json"
    result = bridge.admit(
        envelope=_envelope(entry),
        current_scene_state=_scene(3),
        current_applicability_context=None,
        target_path=target,
        now_ms=5000,
    )
    assert result.admitted is False
    assert result.reason == "COGNITION_CANDIDATE_APPLICABILITY_CONTEXT_MISSING"
    assert not target.exists()
