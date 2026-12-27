from __future__ import annotations

from copy import deepcopy
import time
from automation_studio.action_effect_verification import causal_scene_boundary, causal_effect_verdict
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.body_vocabulary import BodyVocabularyService
from automation_studio.deterministic_body_action_authoring import (
    DeterministicBodyActionAuthoringService,
)
from automation_studio.gameplay_io_profiles import GameplayIOProfileService
from automation_studio.guided_teaching_product_postcondition_verification import (
    guided_teaching_postcondition_contract_ref,
)
from automation_studio.learned_behavior_library import LearnedBehaviorLibraryRepository
from automation_studio.nodes.builtin import default_registry
from automation_studio.product_run_viewmodel import (
    LIFECYCLE_SUCCEEDED,
    PRODUCT_RUN_IDENTITY_SCHEMA,
)
from automation_studio.reviewed_learned_capability_admission import (
    ReviewedLearnedCapabilityAdmissionService,
)
from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
from automation_studio.resident_local_control import (
    CONTROL_GAMEPLAY_SKILL_APPROVE,
    CONTROL_GAMEPLAY_SKILL_BINDING_STATUS,
    CONTROL_GAMEPLAY_SKILL_CANDIDATES,
    CONTROL_GAMEPLAY_SKILL_VERIFY,
    RESIDENT_LOCAL_CONTROL_OPERATIONS,
    RESIDENT_LOCAL_CONTROL_READ_ONLY_OPERATIONS,
    ResidentLocalControlServer,
)
from automation_studio.saved_blueprint_executable_identity import (
    capture_saved_blueprint_executable_identity,
)
from automation_studio.verified_gameplay_skill_binding import (
    STATUS_ADMITTED,
    STATUS_VERIFIED_PENDING_REVIEW,
    VerifiedGameplaySkillBindingError,
    VerifiedGameplaySkillBindingService,
    build_verified_gameplay_semantic_contract,
)


TARGET_PROFILE_ID = "window.target:training.room"
ENVIRONMENT_ID = "environment:dnf-training-room-fixture"
CAPABILITY_ID = "capability.gameplay.training.attack_a"


from automation_studio.resident_application_host import ResidentApplicationHost
from tests.ic5_fixtures import recording_observation_port, scene


class _FakeHost(ResidentApplicationHost):
    def __init__(self) -> None:
        from automation_studio.canonical_application_run_service import CanonicalApplicationRunService
        self.application = CanonicalApplicationRunService()
        super().__init__(application_service=self.application)
        recording_observation_port(self, self._observe_sample)
        self._terminal: Any | None = None
        self.cancelled: list[tuple[str, str]] = []
        self.enemy_present = True
        self.health_value = 1.0
        self.observation_count = 0

    def revalidate_terminal_evidence(self, run_id, **kwargs):
        return self.application.revalidate_terminal_evidence(run_id, **kwargs)

    def health(self):
        return {"active_run_id": "", "last_terminal_run_id": getattr(self._terminal, "run_id", "")}

    def window_target_snapshot(self) -> dict[str, Any]:
        return {
            "status": "BOUND_RESOLVED",
            "active_profile_id": TARGET_PROFILE_ID,
            "active_profile": {
                "profile_id": TARGET_PROFILE_ID,
                "profile_revision": 7,
            },
            "binding_generation": 11,
            "window_generation": 13,
        }

    def current_observation_applicability_facts(self) -> dict[str, Any]:
        return {
            "schema": "resident_observation_applicability_facts_v0_1",
            "environment_contract_id": ENVIRONMENT_ID,
            "target_status": "BOUND_RESOLVED",
            "target_profile_id": TARGET_PROFILE_ID,
            "target_profile_revision": 7,
            "environment_identity_available": True,
            "product_owned": True,
            "caller_declared": False,
            "execution_authority": False,
        }

    def _observe_sample(self):
        self.observation_count += 1
        return SimpleNamespace(
            ok=True,
            reason="OBSERVATION_FRESH_CYCLE_OK",
            observation_session_id=f"obs.pre.{self.observation_count}",
            source_blueprint_path="fixture.observe.blueprint_v2.json",
            observed_at_ms=int(time.monotonic() * 1000),
            scene_state={
                "fresh": True,
                "frame_id": f"frame.pre.{self.observation_count}",
                "observed_at_ms": int(time.monotonic() * 1000),
                "enemy": {"present": bool(self.enemy_present)},
                "measurements": {"health": {"value": self.health_value}},
            },
        )

    def snapshot(self, run_id: str):
        terminal = self._terminal
        if terminal is None:
            return None
        assert run_id == terminal.run_id
        return terminal

    def command(self, run_id: str, command: str, *, reason: str = "") -> None:
        self.cancelled.append((run_id, reason))


class _FakeInbox:
    def __init__(self, host: _FakeHost) -> None:
        self.host = host
        self.requests: list[Any] = []

    def submit(self, request: Any):
        self.requests.append(request)
        pinned = capture_saved_blueprint_executable_identity(request.project_path)
        from automation_studio.canonical_application_run_service import CanonicalApplicationRunRequest
        from automation_studio.blueprint_runtime_product import RuntimeServiceBundle
        def record_input(node, plan):
            self.host.enemy_present = False
            self.host.health_value = 0.0
            return SimpleNamespace(ok=True, detail="recording-only", input_result={"ok": True})
        outcome = self.host.run(CanonicalApplicationRunRequest(
            request.project_path, requested_run_id="run.v500.fixture", execution_mode="dry_run", skip_wait=True, max_steps=100),
            services=RuntimeServiceBundle(input_executor=record_input), detailed_view_projection=True)
        run_id = outcome.run_id
        self.host._terminal = outcome.view_model
        return SimpleNamespace(
            accepted=True,
            reason="REQUEST_RUN_ACCEPTED",
            host_submission={"run_id": run_id},
            to_dict=lambda: {
                "accepted": True,
                "reason": "REQUEST_RUN_ACCEPTED",
                "host_submission": {"run_id": run_id},
            },
        )


def _services(tmp_path: Path, *, key="a"):
    registry = default_registry()
    author = DeterministicBodyActionAuthoringService(
        project_root=tmp_path,
        node_registry=registry,
    )
    authored = author.author_key_press(
        display_name="Training Attack A",
        key=key,
        duration_s=0.03,
        note="known physical body primitive",
    )
    body = BodyVocabularyService(
        project_root=tmp_path,
        state_root=tmp_path / "state" / "body_vocabulary",
        node_registry=registry,
        now_ms=lambda: 100,
    )
    imported = body.import_blueprint(
        blueprint_path=authored["blueprint_path"],
        target_profile_id=TARGET_PROFILE_ID,
    )
    body_ref = imported["entry"]["body_action_ref"]

    gameplay_io = GameplayIOProfileService(
        project_root=tmp_path,
        node_registry=registry,
    )
    host = _FakeHost()
    inbox = _FakeInbox(host)
    library = LearnedBehaviorLibraryRepository(tmp_path / "learned_library")
    admission = ReviewedLearnedCapabilityAdmissionService(
        library_repository=library,
        now_ms=lambda: 500,
    )

    postcondition_calls: list[dict[str, Any]] = []

    def _postcondition(payload: dict[str, Any]) -> dict[str, Any]:
        postcondition_calls.append(deepcopy(payload))
        from automation_studio.guided_teaching_product_postcondition_verification import GuidedTeachingProductPostconditionVerifier
        while time.monotonic() <= dict(host._terminal.receipt_summary)["run_started_monotonic"]:
            time.sleep(.002)
        return GuidedTeachingProductPostconditionVerifier(host).verify(payload)

    service = VerifiedGameplaySkillBindingService(
        project_root=tmp_path,
        repository_root=tmp_path / "state" / "verified_gameplay_skill_binding",
        node_registry=registry,
        body_vocabulary_service=body,
        gameplay_io_profile_service=gameplay_io,
        request_inbox=inbox,  # type: ignore[arg-type]
        resident_host=host,
        postcondition_verifier=_postcondition,
        admission_service=admission,
        now_ms=iter([1000, 2000]).__next__,
        sleep_fn=time.sleep,
    )
    return service, body_ref, inbox, host, library, postcondition_calls


def _postcondition() -> dict[str, Any]:
    return {
        "scene_path": "enemy.present",
        "operator": "eq",
        "expected": False,
        "require_fresh": True,
        "settle_seconds": 0.0,
    }


def test_v500_semantic_binding_does_not_infer_gameplay_meaning_from_key() -> None:
    semantic = build_verified_gameplay_semantic_contract(
        goal_intent="defeat_training_target",
        environment_contract_id=ENVIRONMENT_ID,
        body_action_ref="body_action.fixture",
        physical_control="a",
        expected_postcondition=_postcondition(),
        required_scene_preconditions=[
            {
                "scene_path": "enemy.present",
                "operator": "eq",
                "expected": True,
                "require_fresh": True,
            }
        ],
    )
    assert semantic["intent_family"] == "defeat_training_target"
    assert semantic["intent_signature"]["physical_control"] == "a"
    assert semantic["intent_signature"]["body_action_ref"] == "body_action.fixture"
    assert semantic["effect_signature"] == {
        "kind": "verified_scene_state_transition",
        "scene_path": "enemy.present",
        "operator": "eq",
        "expected": False,
    }
    assert semantic["preconditions"][0] == {
        "kind": "environment_contract",
        "contract_id": ENVIRONMENT_ID,
    }
    assert semantic["preconditions"][2]["kind"] == "scene_state_predicate"
    assert semantic["side_effect_policy"] == "SEND_INPUT"


def test_v500_verify_creates_review_candidate_only_after_canonical_run_and_fresh_effect(
    tmp_path: Path,
) -> None:
    service, body_ref, inbox, _host, library, verifier_calls = _services(tmp_path)

    result = service.verify(
        body_action_ref=body_ref,
        backend_id="targeted_win32_message",
        capability_id=CAPABILITY_ID,
        display_name="Training-room attack A",
        description="Attack the current training target with the verified A body primitive.",
        goal_intent="defeat_training_target",
        expected_postcondition=_postcondition(),
        required_scene_preconditions=[
            {
                "scene_path": "enemy.present",
                "operator": "eq",
                "expected": True,
            }
        ],
        operator_confirmed_real_input=True,
    )

    assert result["ok"] is True
    assert result["stage"] == "verified_pending_review"
    candidate = result["candidate"]
    assert candidate["status"] == STATUS_VERIFIED_PENDING_REVIEW
    assert candidate["human_review_required"] is True
    assert candidate["human_review_approved"] is False
    assert candidate["learned_capability_mutated"] is False
    assert candidate["semantic_contract"]["intent_family"] == "defeat_training_target"
    assert candidate["semantic_contract"]["effect_signature"]["scene_path"] == "enemy.present"
    assert candidate["semantic_contract"]["effect_signature"]["expected"] is False
    assert candidate["environment_contract_id"] == ENVIRONMENT_ID
    assert candidate["target_profile_id"] == TARGET_PROFILE_ID
    assert candidate["output_backend_id"] == "targeted_win32_message"
    assert candidate["postcondition_verification"]["fresh_observation"] is True
    assert candidate["run"]["canonical_product_service"] is True
    assert candidate["run"]["unique_runner"] is True
    assert candidate["run"]["second_runner"] is False
    assert verifier_calls and verifier_calls[0]["run"]["run_id"] == "run.v500.fixture"

    # Exactly one existing Resident Saved-Blueprint request was used. The binding
    # service did not call a Runner or InputService itself.
    assert len(inbox.requests) == 1
    options = inbox.requests[0].run
    assert options.operator_confirmed_real_input is True
    assert options.execution_mode == "approved_real_input"
    assert options.source_surface == "verified_gameplay_skill_binding_v500"

    blueprint = load_blueprint_v2(Path(candidate["capability_blueprint_path"]))
    assert blueprint.blueprint_interface is not None
    assert len(blueprint.project_capability_exports) == 1
    export = blueprint.project_capability_exports[0]
    assert export.capability_id == CAPABILITY_ID
    assert export.interface_id == blueprint.blueprint_interface.interface_id
    assert export.interface_revision_or_hash == blueprint.blueprint_interface.revision_or_hash
    assert export.metadata["semantic_effect_verified_at_authoring"] is False

    # Verification alone cannot mutate LearnedCapability truth.
    loaded = library.load()
    assert loaded.ok is True
    assert int((loaded.state or {}).get("revision", 0) or 0) == 0


def test_current_player1_fresh_precondition_blocks_real_input_before_submission(
    tmp_path: Path,
) -> None:
    service, body_ref, inbox, host, library, verifier_calls = _services(tmp_path)
    host.enemy_present = False

    result = service.verify(
        body_action_ref=body_ref,
        backend_id="targeted_win32_message",
        capability_id=CAPABILITY_ID,
        display_name="Training-room attack A",
        description="Must not dispatch when the fresh target precondition is false.",
        goal_intent="defeat_training_target",
        expected_postcondition=_postcondition(),
        required_scene_preconditions=[
            {
                "scene_path": "enemy.present",
                "operator": "eq",
                "expected": True,
            }
        ],
        operator_confirmed_real_input=True,
    )

    assert result["ok"] is False
    assert result["stage"] == "precondition_verification"
    assert result["reason"] == "VERIFIED_GAMEPLAY_SKILL_PRECONDITION_NOT_SATISFIED"
    assert result["canonical_submission_performed"] is False
    assert result["candidate_created"] is False
    assert result["precondition_verification"] == [
        {
            "scene_path": "enemy.present",
            "operator": "eq",
            "expected": True,
            "path_found": True,
            "actual": False,
            "satisfied": False,
            "fresh_scene": True,
        }
    ]
    assert host.observation_count == 1
    assert inbox.requests == []
    assert verifier_calls == []
    assert library.load().state["revision"] == 0


def test_current_player1_delta_verification_reuses_exact_fresh_pre_action_scene(
    tmp_path: Path,
) -> None:
    service, body_ref, inbox, host, _library, verifier_calls = _services(tmp_path)
    delta_postcondition = {
        "scene_path": "measurements.health.value",
        "operator": "delta_lt",
        "expected": 0,
        "require_fresh": True,
        "settle_seconds": 0.0,
    }

    result = service.verify(
        body_action_ref=body_ref,
        backend_id="targeted_win32_message",
        capability_id=CAPABILITY_ID,
        display_name="Training-room attack A",
        goal_intent="defeat_training_target",
        expected_postcondition=delta_postcondition,
        required_scene_preconditions=[
            {
                "scene_path": "measurements.health.value",
                "operator": "eq",
                "expected": 1.0,
            }
        ],
        operator_confirmed_real_input=True,
    )

    assert result["ok"] is True
    assert host.observation_count == 2
    assert len(inbox.requests) == 1
    assert len(verifier_calls) == 1
    baseline = verifier_calls[0]["before_scene_state"]
    assert baseline["fresh"] is True
    assert baseline["frame_id"] == "frame.pre.1"
    assert baseline["measurements"]["health"]["value"] == 1.0
    assert not isinstance(baseline["measurements"]["health"]["value"], bool)
    assert result["pre_action_scene_hash"].startswith("sha256:")
    assert result["candidate"]["pre_action_scene_hash"] == result["pre_action_scene_hash"]
    assert result["candidate"]["precondition_verification"][0]["satisfied"] is True


def test_v500_explicit_review_reuses_generic_reviewed_admission_and_exact_blueprint(
    tmp_path: Path,
) -> None:
    service, body_ref, _inbox, _host, library, _calls = _services(tmp_path)
    verified = service.verify(
        body_action_ref=body_ref,
        backend_id="targeted_win32_message",
        capability_id=CAPABILITY_ID,
        display_name="Training-room attack A",
        goal_intent="defeat_training_target",
        expected_postcondition=_postcondition(),
        operator_confirmed_real_input=True,
    )
    candidate = verified["candidate"]
    source = Path(candidate["capability_blueprint_path"])
    before = source.read_bytes()

    admitted = service.approve_and_admit(
        candidate_id=candidate["candidate_id"],
        expected_candidate_hash=candidate["candidate_hash"],
        human_notes="Observed the declared fresh training-room postcondition.",
    )
    assert admitted["ok"] is True
    assert admitted["stage"] == "admitted"
    assert admitted["candidate"]["status"] == STATUS_ADMITTED
    assert admitted["admission"]["learned_capability_admitted"] is True
    assert admitted["admission"]["capability_id"] == CAPABILITY_ID
    assert admitted["admission"]["source_specific_hd12c_route_reused"] is False
    assert admitted["admission"]["registry_direct_mutation_performed"] is False
    assert admitted["admission"]["semantic_index_direct_mutation_performed"] is False
    assert admitted["automatic_promotion_performed"] is False
    assert source.read_bytes() == before
    library_copy = Path(admitted["admission"]["library_blueprint_path"])
    assert library_copy.read_bytes() == before
    assert library.load().state["revision"] == 1

    again = service.approve_and_admit(
        candidate_id=candidate["candidate_id"],
        expected_candidate_hash=candidate["candidate_hash"],
        human_notes="ignored on exact already-admitted candidate",
    )
    assert again["ok"] is True
    assert again["idempotent"] is True
    assert library.load().state["revision"] == 1


def test_v500_rejects_review_before_verified_candidate_or_with_stale_hash(
    tmp_path: Path,
) -> None:
    service, body_ref, _inbox, _host, _library, _calls = _services(tmp_path)
    with pytest.raises(VerifiedGameplaySkillBindingError, match="CANDIDATE_NOT_FOUND"):
        service.approve_and_admit(
            candidate_id="gameplay.skill.candidate.missing",
            expected_candidate_hash="sha256:" + "0" * 64,
        )

    verified = service.verify(
        body_action_ref=body_ref,
        backend_id="targeted_win32_message",
        capability_id=CAPABILITY_ID,
        display_name="Training-room attack A",
        goal_intent="defeat_training_target",
        expected_postcondition=_postcondition(),
        operator_confirmed_real_input=True,
    )
    with pytest.raises(VerifiedGameplaySkillBindingError, match="STALE_REVIEW_CANDIDATE"):
        service.approve_and_admit(
            candidate_id=verified["candidate"]["candidate_id"],
            expected_candidate_hash="sha256:" + "0" * 64,
        )


def test_v500_requires_explicit_real_input_confirmation_before_execution(
    tmp_path: Path,
) -> None:
    service, body_ref, inbox, _host, _library, _calls = _services(tmp_path)
    with pytest.raises(
        VerifiedGameplaySkillBindingError,
        match="REAL_INPUT_CONFIRMATION_REQUIRED",
    ):
        service.verify(
            body_action_ref=body_ref,
            backend_id="targeted_win32_message",
            capability_id=CAPABILITY_ID,
            display_name="Training-room attack A",
            goal_intent="defeat_training_target",
            expected_postcondition=_postcondition(),
            operator_confirmed_real_input=False,
        )
    assert inbox.requests == []


class _ControlFixtureService:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def status(self) -> dict[str, Any]:
        self.calls.append(("status", {}))
        return {"available": True}

    def list_candidates(self, *, limit: int = 100) -> dict[str, Any]:
        self.calls.append(("list", {"limit": limit}))
        return {"candidates": [], "candidate_count": 0}

    def verify(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("verify", deepcopy(kwargs)))
        return {"ok": True, "stage": "verified_pending_review"}

    def approve_and_admit(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("approve", deepcopy(kwargs)))
        return {
            "ok": True,
            "stage": "admitted",
            "admission": {
                "learned_capability_admitted": False,
                "capability_id": "capability.fixture",
                "learned_capability_revision": "revision.fixture",
            },
        }


def test_v500_resident_control_exposes_typed_verify_review_without_direct_authority(
    tmp_path: Path,
) -> None:
    service = _ControlFixtureService()
    server = ResidentLocalControlServer(
        object(),  # type: ignore[arg-type]
        object(),  # type: ignore[arg-type]
        state_dir=tmp_path / "resident",
        request_process_stop=lambda _reason: None,
        started_at_ms=1,
        verified_gameplay_skill_binding_service=service,  # type: ignore[arg-type]
    )
    assert CONTROL_GAMEPLAY_SKILL_BINDING_STATUS in RESIDENT_LOCAL_CONTROL_OPERATIONS
    assert CONTROL_GAMEPLAY_SKILL_CANDIDATES in RESIDENT_LOCAL_CONTROL_OPERATIONS
    assert CONTROL_GAMEPLAY_SKILL_VERIFY in RESIDENT_LOCAL_CONTROL_OPERATIONS
    assert CONTROL_GAMEPLAY_SKILL_APPROVE in RESIDENT_LOCAL_CONTROL_OPERATIONS
    assert CONTROL_GAMEPLAY_SKILL_BINDING_STATUS in RESIDENT_LOCAL_CONTROL_READ_ONLY_OPERATIONS
    assert CONTROL_GAMEPLAY_SKILL_CANDIDATES in RESIDENT_LOCAL_CONTROL_READ_ONLY_OPERATIONS
    assert CONTROL_GAMEPLAY_SKILL_VERIFY not in RESIDENT_LOCAL_CONTROL_READ_ONLY_OPERATIONS
    assert CONTROL_GAMEPLAY_SKILL_APPROVE not in RESIDENT_LOCAL_CONTROL_READ_ONLY_OPERATIONS

    assert server._dispatch(CONTROL_GAMEPLAY_SKILL_BINDING_STATUS, {})["available"] is True  # noqa: SLF001
    assert server._dispatch(CONTROL_GAMEPLAY_SKILL_CANDIDATES, {"limit": 7})["candidate_count"] == 0  # noqa: SLF001
    verified = server._dispatch(  # noqa: SLF001
        CONTROL_GAMEPLAY_SKILL_VERIFY,
        {
            "body_action_ref": "body_action.fixture",
            "backend_id": "targeted_win32_message",
            "capability_id": "capability.fixture",
            "display_name": "Fixture",
            "goal_intent": "attack_enemy",
            "expected_postcondition": _postcondition(),
            "required_scene_preconditions": [],
            "operator_confirmed_real_input": True,
        },
    )
    assert verified["stage"] == "verified_pending_review"
    approved = server._dispatch(  # noqa: SLF001
        CONTROL_GAMEPLAY_SKILL_APPROVE,
        {
            "candidate_id": "gameplay.skill.candidate.fixture",
            "expected_candidate_hash": "sha256:" + "1" * 64,
            "human_notes": "approved",
        },
    )
    assert approved["stage"] == "admitted"
    names = [name for name, _payload in service.calls]
    assert names == ["status", "list", "verify", "approve"]


class _RecordingController(KoyoriDesktopShellController):
    def __init__(self, project_root: Path) -> None:
        super().__init__(
            project_root=project_root,
            state_dir=project_root / "state",
        )
        self.calls: list[tuple[str, dict[str, Any], float | None]] = []

    def _request_result(self, operation, payload=None, *, timeout_s=None):  # type: ignore[override]
        self.calls.append((str(operation), dict(payload or {}), timeout_s))
        return {"ok": True}


def test_v500_desktop_facade_is_typed_control_only(tmp_path: Path) -> None:
    shell = _RecordingController(tmp_path)
    shell.verified_gameplay_skill_binding_status()
    shell.verified_gameplay_skill_candidates(limit=17)
    shell.verify_gameplay_skill(
        body_action_ref="body_action.fixture",
        backend_id="bound_foreground_pynput",
        capability_id="capability.fixture",
        display_name="Fixture",
        goal_intent="attack_enemy",
        expected_postcondition=_postcondition(),
        operator_confirmed_real_input=True,
        operator_confirmed_target_preparation=True,
    )
    shell.approve_verified_gameplay_skill(
        candidate_id="gameplay.skill.candidate.fixture",
        expected_candidate_hash="sha256:" + "1" * 64,
        human_notes="reviewed",
    )

    assert [call[0] for call in shell.calls] == [
        CONTROL_GAMEPLAY_SKILL_BINDING_STATUS,
        CONTROL_GAMEPLAY_SKILL_CANDIDATES,
        CONTROL_GAMEPLAY_SKILL_VERIFY,
        CONTROL_GAMEPLAY_SKILL_APPROVE,
    ]
    verify_payload = shell.calls[2][1]
    assert verify_payload["backend_id"] == "bound_foreground_pynput"
    assert verify_payload["operator_confirmed_real_input"] is True
    assert verify_payload["operator_confirmed_target_preparation"] is True


