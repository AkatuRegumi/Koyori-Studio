from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import json
import time
from pathlib import Path

import pytest

from automation_studio.resident_learned_capability_lifecycle import STAGE_HD10B
from automation_studio.human_demonstration_capability_candidate_admission_assessment import (
    assess_human_demonstration_capability_candidate_admission_readiness,
)
from automation_studio.resident_learned_capability_grounding_verification import (
    ARMED,
    EVIDENCE_COMPLETE,
    RESIDENT_LEARNED_CAPABILITY_GROUNDING_VERIFICATION_CONTRACT,
    ResidentLearnedCapabilityGroundingVerificationService,
)
from automation_studio.resident_local_control import (
    CONTROL_LEARNED_CAPABILITY_CANDIDATE_GROUNDING_SUBMIT,
    CONTROL_LEARNED_CAPABILITY_CANDIDATE_PENDING_GROUNDING,
    CONTROL_LEARNED_CAPABILITY_CANDIDATE_REVIEW_SUBMIT,
    CONTROL_LEARNED_CAPABILITY_CANDIDATE_STATUS,
    CONTROL_LEARNED_CAPABILITY_CANDIDATE_VERIFICATION_ARM,
    CONTROL_LEARNED_CAPABILITY_CANDIDATE_VERIFICATION_DISARM,
    ResidentLocalControlServer,
)
from tests.test_hd10c_human_demonstration_capability_candidate_grounding_resolution import (
    _assessment,
    _candidate,
    _hd10b,
)
from tests.test_hd10d_human_demonstration_capability_candidate_evidence_binding import (
    BLUEPRINT,
    ROOT,
    _port_payloads,
    _receipt,
    _review_packet,
)


class _FakeLifecycle:
    def __init__(self, source_set_hash: str, hd10b_projection: dict) -> None:
        self.source_set_hash = source_set_hash
        self.hd10b_projection = deepcopy(hd10b_projection)

    def projection(self, stage: str, *, source_set_hash: str | None = None) -> dict:
        assert stage == STAGE_HD10B
        assert source_set_hash == self.source_set_hash
        return deepcopy(self.hd10b_projection)

    def latest_snapshot(self) -> dict:
        return {"source_set_hash": self.source_set_hash}


def _observed_scene(value, clock):
    time.sleep(.02)
    observed = clock()
    return {"fresh": True, "frame_id": f"frame:{observed}", "observed_at_ms": observed, "ui": {"panel": {"open": value}}}


class _Clock:
    def __init__(self, start: int = 1_000) -> None:
        self.value = start

    def __call__(self) -> int:
        self.value += 100
        return self.value


def _source_hash(tag: str) -> str:
    return "sha256:" + sha256(tag.encode("utf-8")).hexdigest()


def _fixture(tag: str = "base") -> tuple[str, dict, _FakeLifecycle]:
    source_set_hash = _source_hash(tag)
    source = _hd10b(prefix=f"hd12b.{tag}", support_tags=("same", "same", "same"))
    return source_set_hash, source, _FakeLifecycle(source_set_hash, source)


def _grounding_resolutions(source: dict) -> dict:
    candidate = _candidate(source)
    inputs, outputs = _port_payloads()
    return {
        "stable_capability_identity_assignment": {"capability_id": "capability.text_echo"},
        "intent_family_and_signature_grounding": {
            "intent_family": "open_panel",
            "intent_signature": {
                "goal_intent": "open_panel",
                "environment_contract_id": "env.test.panel",
            },
        },
        "typed_input_contract_grounding": {"ports": inputs},
        "typed_output_contract_grounding": {"ports": outputs},
        "canonical_precondition_semantic_mapping": {
            "source_state_predicate_proposal_id": candidate[
                "candidate_precondition_state_predicate_proposal_id"
            ],
            "predicate": {
                "scene_path": "ui.panel.open",
                "operator": "eq",
                "expected": False,
                "require_fresh": True,
            },
        },
        "canonical_effect_semantic_mapping": {
            "source_state_predicate_proposal_id": candidate[
                "candidate_post_effect_state_predicate_proposal_id"
            ],
            "effect": {
                "kind": "verified_scene_state_transition",
                "scene_path": "ui.panel.open",
                "operator": "eq",
                "expected": True,
            },
        },
        "applicability_contract_grounding": {
            "applicability": {
                "learning_scope_id": "scope.test",
                "environment_contract_id": "env.test.panel",
                "composition_family": "ui_interaction",
                "allowed_goal_intents": ["open_panel"],
                "allowed_side_effect_policies": ["OBSERVE"],
                "action_affordance": {"kind": "bounded_observation"},
            }
        },
        "verification_contract_grounding": {
            "verification": {
                "scene_path": "ui.panel.open",
                "operator": "eq",
                "expected": True,
                "require_fresh": True,
                "settle_seconds": 0.05,
            }
        },
        "side_effect_policy_grounding": {"side_effect_policy": "OBSERVE"},
    }


def _service(tmp_path: Path, *, tag: str = "base"):
    source_set_hash, source, lifecycle = _fixture(tag)
    clock = _Clock()
    service = ResidentLearnedCapabilityGroundingVerificationService(
        tmp_path / "hd12b",
        learned_capability_lifecycle=lifecycle,  # type: ignore[arg-type]
        now_ms=clock,
        monotonic_ms=lambda: int(time.monotonic() * 1000),
    )
    return service, source_set_hash, source, lifecycle, clock


def _canonical_receipt(run_id):
    from tests.ic5_fixtures import owned_run
    return owned_run(BLUEPRINT, run_id)[1].receipt.to_dict()


def _canonical_owner(run_id):
    from tests.ic5_fixtures import owned_run
    return owned_run(BLUEPRINT, run_id)[0]


def _ground(service, source_set_hash: str, source: dict) -> str:
    assessment = _assessment(source)
    result = service.submit_grounding(
        source_set_hash=source_set_hash,
        source_capability_candidate_admission_assessment_id=assessment[
            "capability_candidate_admission_assessment_id"
        ],
        source_capability_candidate_proposal_id=assessment[
            "source_capability_candidate_proposal_id"
        ],
        authority_kind="explicit_human_authoring",
        authority_reference="resident.user.explicit.grounding",
        evidence_refs=("human:grounding",),
        resolutions=_grounding_resolutions(source),
    )
    assert result["hd10c_authoritative_grounding_performed"] is True
    projection = service.projection("hd10c", source_set_hash=source_set_hash)
    resolution = projection["capability_candidate_grounding_resolutions"][0]
    assert resolution["grounding_scope_complete"] is True
    assert resolution["admission_ready"] is False
    return str(resolution["capability_candidate_grounding_resolution_id"])


def _review(service, source_set_hash: str, resolution_id: str) -> dict:
    hd10c = service.projection("hd10c", source_set_hash=source_set_hash)
    packet = _review_packet(hd10c, suffix="hd12b")
    result = service.submit_review(
        source_set_hash=source_set_hash,
        source_capability_candidate_grounding_resolution_id=resolution_id,
        authority_kind="explicit_human_review",
        authority_reference="resident.user.explicit.review",
        evidence_refs=("human:boundary-review",),
        reviews=packet["reviews"],
    )
    assert result["explicit_review_performed"] is True
    assert result["hd10e_admission_performed"] is False
    return result


def test_hd12b_explicit_grounding_is_durable_and_does_not_cross_into_hd10d_or_hd10e(tmp_path: Path) -> None:
    service, source_set_hash, source, lifecycle, _ = _service(tmp_path, tag="ground")
    resolution_id = _ground(service, source_set_hash, source)

    pending = service.pending_grounding(source_set_hash=source_set_hash)
    assert pending["candidate_count"] == 1
    assert pending["candidates"][0]["hd10c_grounded"] is True
    assert pending["candidates"][0]["hd10c_resolution_id"] == resolution_id
    status = service.status()
    assert status["hd10c_explicit_product_ingress"] is True
    assert status["hd10d_canonical_run_evidence_observer"] is True
    assert status["hd10e_admission_performed"] is False
    assert status["runner_invoked"] is False
    assert status["input_authority"] is False
    assert status["learned_behavior_library_mutated"] is False
    assert status["learned_capability_registry_mutated"] is False

    restarted = ResidentLearnedCapabilityGroundingVerificationService(
        tmp_path / "hd12b",
        learned_capability_lifecycle=lifecycle,  # type: ignore[arg-type]
        now_ms=_Clock(10_000),
        monotonic_ms=_Clock(20_000),
    )
    assert restarted.projection("hd10c", source_set_hash=source_set_hash) == service.projection(
        "hd10c", source_set_hash=source_set_hash
    )


def test_pending_grounding_does_not_report_zero_packet_peer_resolution_as_grounded(
    tmp_path: Path,
) -> None:
    source_a = _hd10b(prefix="hd12b.multi.a", support_tags=("same", "same", "same"))
    source_b = _hd10b(prefix="hd12b.multi.b", support_tags=("same", "same", "same"))
    merged = assess_human_demonstration_capability_candidate_admission_readiness(
        [*source_a["source_hd10a_projections"], *source_b["source_hd10a_projections"]]
    )
    source_set_hash = _source_hash("multi-grounding-ui")
    lifecycle = _FakeLifecycle(source_set_hash, merged)
    clock = _Clock()
    service = ResidentLearnedCapabilityGroundingVerificationService(
        tmp_path / "hd12b",
        learned_capability_lifecycle=lifecycle,  # type: ignore[arg-type]
        now_ms=clock,
        monotonic_ms=lambda: int(time.monotonic() * 1000),
    )

    target_candidate_id = _candidate(source_a)["capability_candidate_proposal_id"]
    target_assessment = next(
        item
        for item in merged["capability_candidate_admission_assessments"]
        if item["source_capability_candidate_proposal_id"] == target_candidate_id
    )
    service.submit_grounding(
        source_set_hash=source_set_hash,
        source_capability_candidate_admission_assessment_id=target_assessment[
            "capability_candidate_admission_assessment_id"
        ],
        source_capability_candidate_proposal_id=target_candidate_id,
        authority_kind="explicit_human_authoring",
        authority_reference="resident.user.explicit.grounding",
        evidence_refs=("human:grounding",),
        resolutions=_grounding_resolutions(source_a),
    )

    pending = service.pending_grounding(source_set_hash=source_set_hash)
    assert pending["candidate_count"] == 2
    by_id = {
        item["source_capability_candidate_proposal_id"]: item
        for item in pending["candidates"]
    }
    assert by_id[target_candidate_id]["hd10c_grounded"] is True
    peer = next(item for candidate_id, item in by_id.items() if candidate_id != target_candidate_id)
    assert peer["hd10c_grounded"] is False
    assert peer["hd10c_resolution_id"] == ""


def test_hd12b_arm_validates_exact_saved_blueprint_without_executing_it(tmp_path: Path) -> None:
    service, source_set_hash, source, _, _ = _service(tmp_path, tag="arm")
    resolution_id = _ground(service, source_set_hash, source)
    arm = service.arm_verification(
        source_set_hash=source_set_hash,
        source_capability_candidate_grounding_resolution_id=resolution_id,
        blueprint_path=BLUEPRINT,
        blueprint_root=ROOT,
    )
    assert arm["state"] == ARMED
    assert arm["normal_canonical_run_required"] is True
    assert arm["learning_service_will_execute_blueprint"] is False
    binding = arm["binding"]
    assert binding["executable_blueprint_integrity_verified"] is True
    assert binding["verified_transition_run_count"] == 0
    assert binding["admission_ready"] is False
    assert service.wants_canonical_run(BLUEPRINT) is True
    assert service.status()["runner_invoked"] is False


def test_hd12b_two_distinct_observed_canonical_runs_plus_explicit_review_reach_hd10d_readiness_only(tmp_path: Path) -> None:
    service, source_set_hash, source, _, _ = _service(tmp_path, tag="ready")
    resolution_id = _ground(service, source_set_hash, source)
    _review(service, source_set_hash, resolution_id)
    arm = service.arm_verification(
        source_set_hash=source_set_hash,
        source_capability_candidate_grounding_resolution_id=resolution_id,
        blueprint_path=BLUEPRINT,
        blueprint_root=ROOT,
    )

    for index in range(2):
        run_id = f"run.hd12b.ready.{index}"
        begin = service.begin_canonical_run(
            run_id=run_id,
            source_blueprint_path=BLUEPRINT,
            pre_scene_state=_observed_scene(False, service._monotonic_ms),
        )
        assert begin["accepted"] is True
        completed = service.complete_canonical_run(
            run_id=run_id,
            source_blueprint_path=BLUEPRINT,
            canonical_receipt=_canonical_receipt(run_id),
            application_run_owner=_canonical_owner(run_id),
            post_scene_state=_observed_scene(True, service._monotonic_ms),
        )
        assert completed["accepted"] is True
        assert arm["arm_id"] in completed["accepted_arm_ids"]

    projection = service.projection("hd10d", source_set_hash=source_set_hash)
    binding = projection["capability_candidate_verified_evidence_bindings"][0]
    assert binding["verified_transition_run_count"] == 2
    assert binding["causal_binding_verified"] is True
    assert binding["capability_boundary_verified"] is True
    assert binding["capability_granularity_verified"] is True
    assert binding["blocking_requirement_ids"] == []
    assert binding["admission_ready"] is True
    assert projection["admission_performed"] is False
    assert projection["learned_capability_manifest_materialized"] is False
    assert projection["registry_mutated"] is False
    assert projection["runner_invoked"] is False
    status = service.status()
    assert status["evidence_complete_arm_count"] == 1
    state = json.loads((tmp_path / "hd12b" / "learned_capability_grounding_verification_state_v1.json").read_text())
    persisted_arm = state["sources"][0]["verification_arms"][0]
    assert persisted_arm["state"] == EVIDENCE_COMPLETE
    assert persisted_arm["captured_successful_run_ids"] == ["run.hd12b.ready.0", "run.hd12b.ready.1"]


def test_hd12b_semantically_invalid_observed_run_is_rejected_without_poisoning_durable_evidence(tmp_path: Path) -> None:
    service, source_set_hash, source, _, _ = _service(tmp_path, tag="reject")
    resolution_id = _ground(service, source_set_hash, source)
    _review(service, source_set_hash, resolution_id)
    arm = service.arm_verification(
        source_set_hash=source_set_hash,
        source_capability_candidate_grounding_resolution_id=resolution_id,
        blueprint_path=BLUEPRINT,
        blueprint_root=ROOT,
    )
    state_path = tmp_path / "hd12b" / "learned_capability_grounding_verification_state_v1.json"
    before = json.loads(state_path.read_text())
    initial_product_refs = len(before["sources"][0]["product_packet_refs"])

    run_id = "run.hd12b.bad"
    service.begin_canonical_run(
        run_id=run_id,
        source_blueprint_path=BLUEPRINT,
        pre_scene_state=_observed_scene(True, service._monotonic_ms),
    )
    rejected = service.complete_canonical_run(
        run_id=run_id,
        source_blueprint_path=BLUEPRINT,
        canonical_receipt=_canonical_receipt(run_id),
            application_run_owner=_canonical_owner(run_id),
        post_scene_state=_observed_scene(True, service._monotonic_ms),
    )
    assert rejected["accepted"] is False
    assert arm["arm_id"] in rejected["rejected_arms"]
    after_bad = json.loads(state_path.read_text())
    assert len(after_bad["sources"][0]["product_packet_refs"]) == initial_product_refs

    good_id = "run.hd12b.good"
    service.begin_canonical_run(
        run_id=good_id,
        source_blueprint_path=BLUEPRINT,
        pre_scene_state=_observed_scene(False, service._monotonic_ms),
    )
    good = service.complete_canonical_run(
        run_id=good_id,
        source_blueprint_path=BLUEPRINT,
        canonical_receipt=_canonical_receipt(good_id),
        application_run_owner=_canonical_owner(good_id),
        post_scene_state=_observed_scene(True, service._monotonic_ms),
    )
    assert good["accepted"] is True
    binding = service.projection("hd10d", source_set_hash=source_set_hash)[
        "capability_candidate_verified_evidence_bindings"
    ][0]
    assert binding["verified_transition_run_count"] == 1


def test_hd12b_pre_success_disarm_revokes_stale_executable_packet_and_allows_corrected_rearm(
    tmp_path: Path,
) -> None:
    service, source_set_hash, source, _, _ = _service(tmp_path, tag="pre-success-rearm")
    resolution_id = _ground(service, source_set_hash, source)
    _review(service, source_set_hash, resolution_id)

    blueprint_root = tmp_path / "project"
    blueprint_root.mkdir(parents=True)
    blueprint_path = blueprint_root / "text_echo.blueprint_v2.json"
    blueprint_path.write_bytes(BLUEPRINT.read_bytes())

    first = service.arm_verification(
        source_set_hash=source_set_hash,
        source_capability_candidate_grounding_resolution_id=resolution_id,
        blueprint_path=blueprint_path,
        blueprint_root=blueprint_root,
    )
    state_before = json.loads(service.state_path.read_text(encoding="utf-8"))
    source_before = state_before["sources"][0]
    assert len(source_before["verification_arms"]) == 1
    assert len(source_before["product_packet_refs"]) == 1

    disarmed = service.disarm_verification(arm_id=first["arm_id"])
    assert disarmed["state"] == "DISARMED"
    assert disarmed["pre_success_disarm"] is True
    assert disarmed["active_arm_removed"] is True
    assert disarmed["revoked_product_packet_count"] == 1
    assert disarmed["immutable_packet_artifacts_preserved"] is True
    assert disarmed["rearm_allowed"] is True
    assert service.status()["armed_verification_count"] == 0
    assert service.status()["armed_verifications"] == []
    assert service.wants_canonical_run(blueprint_path) is False

    state_after = json.loads(service.state_path.read_text(encoding="utf-8"))
    source_after = state_after["sources"][0]
    assert source_after["verification_arms"] == []
    assert source_after["product_packet_refs"] == []
    assert len(source_after["verification_arm_history"]) == 1
    history = source_after["verification_arm_history"][0]
    assert history["arm"]["arm_id"] == first["arm_id"]
    assert len(history["revoked_product_packet_refs"]) == 1
    assert Path(history["revoked_product_packet_refs"][0]["artifact_path"]).is_file()

    corrected = json.loads(blueprint_path.read_text(encoding="utf-8"))
    corrected["name"] = corrected["name"] + " corrected"
    blueprint_path.write_text(json.dumps(corrected, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    second = service.arm_verification(
        source_set_hash=source_set_hash,
        source_capability_candidate_grounding_resolution_id=resolution_id,
        blueprint_path=blueprint_path,
        blueprint_root=blueprint_root,
    )
    assert second["arm_id"] != first["arm_id"]
    assert second["state"] == ARMED
    status = service.status()
    assert status["armed_verification_count"] == 1
    assert status["armed_verifications"][0]["arm_id"] == second["arm_id"]
    assert status["armed_verifications"][0]["blueprint_path"] == str(blueprint_path.resolve())
    assert service.wants_canonical_run(blueprint_path) is True


def test_hd12b_restart_abandons_only_inflight_observation_not_verification_arm(tmp_path: Path) -> None:
    service, source_set_hash, source, lifecycle, _ = _service(tmp_path, tag="restart")
    resolution_id = _ground(service, source_set_hash, source)
    arm = service.arm_verification(
        source_set_hash=source_set_hash,
        source_capability_candidate_grounding_resolution_id=resolution_id,
        blueprint_path=BLUEPRINT,
        blueprint_root=ROOT,
    )
    service.begin_canonical_run(
        run_id="run.interrupted",
        source_blueprint_path=BLUEPRINT,
        pre_scene_state=_observed_scene(False, service._monotonic_ms),
    )
    assert service.has_pending_canonical_run("run.interrupted") is True

    restarted = ResidentLearnedCapabilityGroundingVerificationService(
        tmp_path / "hd12b",
        learned_capability_lifecycle=lifecycle,  # type: ignore[arg-type]
        now_ms=_Clock(50_000),
        monotonic_ms=_Clock(60_000),
    )
    assert restarted.has_pending_canonical_run("run.interrupted") is False
    status = restarted.status()
    assert status["abandoned_inflight_run_count"] == 1
    assert status["armed_verification_count"] == 1
    assert restarted.wants_canonical_run(BLUEPRINT) is True
    disarmed = restarted.disarm_verification(arm_id=arm["arm_id"])
    assert disarmed["state"] == "DISARMED"
    assert restarted.wants_canonical_run(BLUEPRINT) is False


def test_hd12b_authenticated_local_control_exposes_only_typed_grounding_review_and_arm_operations(tmp_path: Path) -> None:
    service, source_set_hash, source, _, _ = _service(tmp_path, tag="control")
    server = ResidentLocalControlServer(
        object(),  # type: ignore[arg-type]
        object(),  # type: ignore[arg-type]
        state_dir=tmp_path / "control",
        request_process_stop=lambda _reason: None,
        started_at_ms=1,
        learned_capability_grounding_verification_service=service,
    )
    pending = server._dispatch(  # noqa: SLF001 - focused typed ingress contract test
        CONTROL_LEARNED_CAPABILITY_CANDIDATE_PENDING_GROUNDING,
        {"source_set_hash": source_set_hash},
    )
    assessment = _assessment(source)
    assert pending["candidate_count"] == 1

    grounded = server._dispatch(  # noqa: SLF001
        CONTROL_LEARNED_CAPABILITY_CANDIDATE_GROUNDING_SUBMIT,
        {
            "source_set_hash": source_set_hash,
            "source_capability_candidate_admission_assessment_id": assessment[
                "capability_candidate_admission_assessment_id"
            ],
            "source_capability_candidate_proposal_id": assessment[
                "source_capability_candidate_proposal_id"
            ],
            "authority_kind": "explicit_human_authoring",
            "authority_reference": "resident.local.control.test",
            "evidence_refs": ["human:grounding"],
            "resolutions": _grounding_resolutions(source),
        },
    )
    assert grounded["hd10c_authoritative_grounding_performed"] is True
    hd10c = service.projection("hd10c", source_set_hash=source_set_hash)
    resolution_id = hd10c["capability_candidate_grounding_resolutions"][0][
        "capability_candidate_grounding_resolution_id"
    ]
    review = _review_packet(hd10c, suffix="control")
    reviewed = server._dispatch(  # noqa: SLF001
        CONTROL_LEARNED_CAPABILITY_CANDIDATE_REVIEW_SUBMIT,
        {
            "source_set_hash": source_set_hash,
            "source_capability_candidate_grounding_resolution_id": resolution_id,
            "authority_kind": "explicit_human_review",
            "authority_reference": "resident.local.control.review",
            "evidence_refs": ["human:review"],
            "reviews": review["reviews"],
        },
    )
    assert reviewed["explicit_review_performed"] is True
    armed = server._dispatch(  # noqa: SLF001
        CONTROL_LEARNED_CAPABILITY_CANDIDATE_VERIFICATION_ARM,
        {
            "source_set_hash": source_set_hash,
            "source_capability_candidate_grounding_resolution_id": resolution_id,
            "blueprint_path": str(BLUEPRINT),
            "blueprint_root": str(ROOT),
        },
    )
    assert armed["learning_service_will_execute_blueprint"] is False
    status = server._dispatch(CONTROL_LEARNED_CAPABILITY_CANDIDATE_STATUS, {})  # noqa: SLF001
    assert status["runner_invoked"] is False
    assert status["hd10e_admission_performed"] is False
    disarmed = server._dispatch(  # noqa: SLF001
        CONTROL_LEARNED_CAPABILITY_CANDIDATE_VERIFICATION_DISARM,
        {"arm_id": armed["arm_id"]},
    )
    assert disarmed["state"] == "DISARMED"


def test_hd12b_contract_explicitly_keeps_learning_service_non_executing() -> None:
    assert RESIDENT_LEARNED_CAPABILITY_GROUNDING_VERIFICATION_CONTRACT.endswith("_v0_1")
    assert "unique_runner_only" in RESIDENT_LEARNED_CAPABILITY_GROUNDING_VERIFICATION_CONTRACT
    assert "no_learning_owned_execution" in RESIDENT_LEARNED_CAPABILITY_GROUNDING_VERIFICATION_CONTRACT
    assert "no_hd10e_admission" in RESIDENT_LEARNED_CAPABILITY_GROUNDING_VERIFICATION_CONTRACT


def test_hd12b_resident_host_observes_pre_and_post_scene_around_normal_canonical_run_without_owning_execution() -> None:
    import threading
    import time

    from automation_studio.canonical_application_run_service import (
        CanonicalApplicationRunRequest,
        CanonicalApplicationRunService,
    )
    from automation_studio.canonical_product_run_service_v4254 import V4254_MINIMAL_PROJECT
    from automation_studio.resident_application_host import ResidentApplicationHost
    from automation_studio.resident_environment_context import (
        OBSERVATION_MODE_ON_DEMAND,
        ResidentEnvironmentContext,
    )
    from tests.test_phase15e_resident_environment_observation_context import _FakeSessionFactory

    project = ROOT / V4254_MINIMAL_PROJECT

    class _Ingress:
        def __init__(self) -> None:
            self.pending: set[str] = set()
            self.begin_calls: list[dict] = []
            self.complete_calls: list[dict] = []
            self.abandon_calls: list[tuple[str, str]] = []
            self.completed = threading.Event()

        def wants_canonical_run(self, source_blueprint_path) -> bool:
            return Path(source_blueprint_path).resolve() == project.resolve()

        def canonical_run_observation_requirements(self, source_blueprint_path):
            return {
                "armed": self.wants_canonical_run(source_blueprint_path),
                "required_scene_paths": [],
                "require_fresh": False,
            }

        def begin_canonical_run(self, *, run_id, source_blueprint_path, pre_scene_state, before_observation_context=None):
            self.pending.add(str(run_id))
            self.begin_calls.append(
                {
                    "run_id": str(run_id),
                    "source_blueprint_path": str(source_blueprint_path),
                    "pre_scene_state": deepcopy(dict(pre_scene_state)),
                }
            )
            return {"accepted": True}

        def has_pending_canonical_run(self, run_id: str) -> bool:
            return str(run_id) in self.pending

        def complete_canonical_run(
            self, *, run_id, source_blueprint_path, canonical_receipt, post_scene_state, after_observation_context=None, application_run_owner=None
        ):
            self.pending.discard(str(run_id))
            self.complete_calls.append(
                {
                    "run_id": str(run_id),
                    "source_blueprint_path": str(source_blueprint_path),
                    "canonical_receipt": deepcopy(dict(canonical_receipt)),
                    "post_scene_state": deepcopy(dict(post_scene_state)),
                }
            )
            self.completed.set()
            return {"accepted": True}

        def abandon_canonical_run(self, *, run_id, reason):
            self.pending.discard(str(run_id))
            self.abandon_calls.append((str(run_id), str(reason)))
            return {"abandoned": True}

    factory = _FakeSessionFactory()
    context = ResidentEnvironmentContext(session_factory=factory)
    host = ResidentApplicationHost(
        application_service=CanonicalApplicationRunService(),
        environment_context=context,
    )
    ingress = _Ingress()
    host.configure_learned_capability_verification(ingress=ingress)
    host.configure_environment_observation(
        mode=OBSERVATION_MODE_ON_DEMAND,
        source_blueprint_path=project,
    )
    run_id = "hd12b.host.observed.canonical"
    submission = host.submit(
        CanonicalApplicationRunRequest(
            project_path=project,
            execution_mode="dry_run",
            requested_run_id=run_id,
            skip_wait=True,
            max_steps=32,
            source_surface="hd12b_test",
        )
    )
    assert submission.accepted is True
    assert ingress.completed.wait(timeout=4.0)
    deadline = time.monotonic() + 4.0
    while time.monotonic() < deadline and host.health().active_run_id:
        time.sleep(0.005)

    assert len(ingress.begin_calls) == 1
    assert len(ingress.complete_calls) == 1
    assert ingress.abandon_calls == []
    observed = ingress.complete_calls[0]
    receipt = observed["canonical_receipt"]
    assert receipt["run_id"] == run_id
    assert receipt["standard_compiler"] is True
    assert receipt["unique_runner"] is True
    assert receipt["second_runner"] is False
    assert ingress.begin_calls[0]["pre_scene_state"]
    assert observed["post_scene_state"]
    assert len(factory.created) == 2, "HD12B must reuse host-owned on-demand observation, not add a capture producer"
    assert all(runtime.closed for runtime in factory.created)
    host.shutdown()


def test_hd12b_active_arm_exposes_derived_semantic_observation_requirements_without_capture_authority(tmp_path: Path) -> None:
    service, source_set_hash, source, _, _ = _service(tmp_path, tag="semantic-requirements")
    resolution_id = _ground(service, source_set_hash, source)
    arm = service.arm_verification(
        source_set_hash=source_set_hash,
        source_capability_candidate_grounding_resolution_id=resolution_id,
        blueprint_path=BLUEPRINT,
        blueprint_root=ROOT,
    )
    assert arm["required_semantic_scene_paths"] == ["ui.panel.open"]
    assert arm["require_fresh_scene_state"] is True

    requirements = service.canonical_run_observation_requirements(BLUEPRINT)
    assert requirements["armed"] is True
    assert requirements["arm_ids"] == [arm["arm_id"]]
    assert requirements["required_scene_paths"] == ["ui.panel.open"]
    assert requirements["require_fresh"] is True
    assert requirements["execution_authority"] is False
    assert requirements["capture_authority"] is False
