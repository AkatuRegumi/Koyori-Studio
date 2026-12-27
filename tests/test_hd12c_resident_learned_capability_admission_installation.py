from __future__ import annotations

from pathlib import Path

import pytest

from automation_studio.learned_behavior_library import LearnedBehaviorLibraryRepository
from automation_studio.learned_capability_registry import LearnedCapabilityRegistryRepository
from automation_studio.resident_learned_capability_admission_installation import (
    RESIDENT_LEARNED_CAPABILITY_ADMISSION_INSTALLATION_CONTRACT,
    ResidentLearnedCapabilityAdmissionInstallationError,
    ResidentLearnedCapabilityAdmissionInstallationService,
)
from automation_studio.resident_local_control import (
    CONTROL_LEARNED_CAPABILITY_ADMISSION_STATUS,
    CONTROL_LEARNED_CAPABILITY_ADMISSION_SUBMIT,
    CONTROL_LEARNED_CAPABILITY_PENDING_ADMISSION,
    ResidentLocalControlServer,
)
from tests.test_hd12b_resident_learned_capability_grounding_verification import (
    ROOT,
    BLUEPRINT,
    _ground,
    _review,
    _service,
    _observed_scene,
    _canonical_receipt,
    _canonical_owner,
)
from tests.test_hd10d_human_demonstration_capability_candidate_evidence_binding import _receipt


def _ready_hd12b(tmp_path: Path, *, tag: str):
    service, source_set_hash, source, _, _ = _service(tmp_path, tag=tag)
    resolution_id = _ground(service, source_set_hash, source)
    _review(service, source_set_hash, resolution_id)
    service.arm_verification(
        source_set_hash=source_set_hash,
        source_capability_candidate_grounding_resolution_id=resolution_id,
        blueprint_path=BLUEPRINT,
        blueprint_root=ROOT,
    )
    for index in range(2):
        run_id = f"run.hd12c.{tag}.{index}"
        service.begin_canonical_run(
            run_id=run_id,
            source_blueprint_path=BLUEPRINT,
            pre_scene_state=_observed_scene(False, service._monotonic_ms),
        )
        completed = service.complete_canonical_run(
            run_id=run_id,
            source_blueprint_path=BLUEPRINT,
            canonical_receipt=_canonical_receipt(run_id),
            application_run_owner=_canonical_owner(run_id),
            post_scene_state=_observed_scene(True, service._monotonic_ms),
        )
        assert completed["accepted"] is True
    hd10d = service.projection("hd10d", source_set_hash=source_set_hash)
    binding = hd10d["capability_candidate_verified_evidence_bindings"][0]
    assert binding["admission_ready"] is True
    return service, source_set_hash, hd10d, binding


def _hd12c(tmp_path: Path, *, tag: str):
    hd12b, source_set_hash, hd10d, binding = _ready_hd12b(tmp_path / tag, tag=tag)
    library_root = tmp_path / tag / "library"
    service = ResidentLearnedCapabilityAdmissionInstallationService(
        tmp_path / tag / "hd12c",
        grounding_verification=hd12b,
        project_root=ROOT,
        library_root=library_root,
        now_ms=lambda: 1_900_000_000_000,
    )
    return service, source_set_hash, hd10d, binding, library_root



def test_hd12c_pending_admission_before_hd10d_is_normal_empty_lifecycle_state(tmp_path: Path) -> None:
    hd12b, source_set_hash, source, _, _ = _service(tmp_path / "pre-hd10d", tag="pre-hd10d")
    _ground(hd12b, source_set_hash, source)
    service = ResidentLearnedCapabilityAdmissionInstallationService(
        tmp_path / "pre-hd10d" / "hd12c",
        grounding_verification=hd12b,
        project_root=ROOT,
        library_root=tmp_path / "pre-hd10d" / "library",
        now_ms=lambda: 1_900_000_000_000,
    )
    pending = service.pending_admission(source_set_hash=source_set_hash)
    assert pending["source_set_hash"] == source_set_hash
    assert pending["hd10d_projection_hash"] == ""
    assert pending["candidate_count"] == 0
    assert pending["admission_ready_count"] == 0
    assert pending["undecided_admission_ready_count"] == 0
    assert pending["lifecycle_ready"] is False
    assert pending["reason"] == "HD10D_NOT_AVAILABLE_YET"


def test_hd12c_pending_admission_after_explicit_review_exposes_nonready_hd10d_binding(tmp_path: Path) -> None:
    hd12b, source_set_hash, source, _, _ = _service(tmp_path / "review-only", tag="review-only")
    resolution_id = _ground(hd12b, source_set_hash, source)
    _review(hd12b, source_set_hash, resolution_id)
    service = ResidentLearnedCapabilityAdmissionInstallationService(
        tmp_path / "review-only" / "hd12c",
        grounding_verification=hd12b,
        project_root=ROOT,
        library_root=tmp_path / "review-only" / "library",
        now_ms=lambda: 1_900_000_000_000,
    )
    pending = service.pending_admission(source_set_hash=source_set_hash)
    assert pending["lifecycle_ready"] is True
    assert pending["reason"] == "HD10D_AVAILABLE"
    assert pending["candidate_count"] == 1
    assert pending["admission_ready_count"] == 0
    assert pending["undecided_admission_ready_count"] == 0
    assert pending["candidates"][0]["admission_ready"] is False

def test_hd12c_explicit_approval_materializes_hd10e_and_installs_exact_library_membership(tmp_path: Path) -> None:
    service, source_set_hash, hd10d, binding, library_root = _hd12c(tmp_path, tag="approve")
    pending = service.pending_admission(source_set_hash=source_set_hash)
    assert pending["undecided_admission_ready_count"] == 1

    result = service.submit_admission(
        source_set_hash=source_set_hash,
        source_hd10d_projection_hash=hd10d["projection_hash"],
        source_capability_candidate_verified_evidence_binding_id=binding[
            "capability_candidate_verified_evidence_binding_id"
        ],
        decision="approve",
        authority_kind="explicit_human_approval",
        authority_reference="resident.user.explicit.admission",
        evidence_refs=("human:admission",),
        note="explicit product admission",
    )
    assert result["accepted"] is True
    assert result["idempotent"] is False
    assert result["hd10e_explicit_admission_performed"] is True
    assert result["learned_behavior_library_membership_installed"] is True
    assert result["learned_capability_registry_directly_mutated"] is False
    assert result["runner_invoked"] is False

    library = LearnedBehaviorLibraryRepository(library_root).load()
    assert library.ok is True
    entries = list((library.state or {}).get("entries", []))
    assert len(entries) == 1
    assert entries[0]["capability_id"] == "capability.text_echo"

    registry = LearnedCapabilityRegistryRepository(
        library_root,
        library_repository=LearnedBehaviorLibraryRepository(library_root),
    )
    snapshot = registry.snapshot()
    assert snapshot["entry_count"] == 1
    assert snapshot["runtime_authority"] is False

    status = service.status()
    assert status["approved_admission_count"] == 1
    assert status["library_membership_install_count"] == 1
    assert status["learned_capability_registry_direct_mutation"] is False


def test_hd12c_rejection_is_terminal_without_library_mutation(tmp_path: Path) -> None:
    service, source_set_hash, hd10d, binding, library_root = _hd12c(tmp_path, tag="reject")
    result = service.submit_admission(
        source_set_hash=source_set_hash,
        source_hd10d_projection_hash=hd10d["projection_hash"],
        source_capability_candidate_verified_evidence_binding_id=binding[
            "capability_candidate_verified_evidence_binding_id"
        ],
        decision="reject",
        authority_kind="explicit_human_approval",
        authority_reference="resident.user.explicit.reject",
        evidence_refs=("human:reject",),
    )
    assert result["accepted"] is True
    assert result["learned_behavior_library_membership_installed"] is False
    loaded = LearnedBehaviorLibraryRepository(library_root).load()
    assert loaded.ok is True
    assert list((loaded.state or {}).get("entries", [])) == []


def test_hd12c_same_explicit_decision_is_restart_safe_idempotent_and_conflict_fails_closed(tmp_path: Path) -> None:
    service, source_set_hash, hd10d, binding, library_root = _hd12c(tmp_path, tag="restart")
    kwargs = dict(
        source_set_hash=source_set_hash,
        source_hd10d_projection_hash=hd10d["projection_hash"],
        source_capability_candidate_verified_evidence_binding_id=binding[
            "capability_candidate_verified_evidence_binding_id"
        ],
        decision="approve",
        authority_kind="explicit_human_approval",
        authority_reference="resident.user.explicit.restart",
        evidence_refs=("human:restart",),
    )
    first = service.submit_admission(**kwargs)
    restarted = ResidentLearnedCapabilityAdmissionInstallationService(
        tmp_path / "restart" / "hd12c",
        grounding_verification=service._grounding_verification,  # noqa: SLF001 - restart fixture
        project_root=ROOT,
        library_root=library_root,
        now_ms=lambda: 1_900_000_100_000,
    )
    again = restarted.submit_admission(**kwargs)
    assert first["admission"]["admission_id"] == again["admission"]["admission_id"]
    assert again["idempotent"] is True
    with pytest.raises(
        ResidentLearnedCapabilityAdmissionInstallationError,
        match="HD12C_BINDING_ALREADY_HAS_DIFFERENT_TERMINAL_DECISION",
    ):
        restarted.submit_admission(**{**kwargs, "decision": "reject"})


def test_hd12c_authenticated_local_control_exposes_typed_pending_status_and_submit_only(tmp_path: Path) -> None:
    service, source_set_hash, hd10d, binding, _ = _hd12c(tmp_path, tag="control")
    server = ResidentLocalControlServer(
        object(),  # type: ignore[arg-type]
        object(),  # type: ignore[arg-type]
        state_dir=tmp_path / "control-server",
        request_process_stop=lambda _reason: None,
        started_at_ms=1,
        learned_capability_admission_installation_service=service,
    )
    pending = server._dispatch(  # noqa: SLF001
        CONTROL_LEARNED_CAPABILITY_PENDING_ADMISSION,
        {"source_set_hash": source_set_hash},
    )
    assert pending["undecided_admission_ready_count"] == 1
    admitted = server._dispatch(  # noqa: SLF001
        CONTROL_LEARNED_CAPABILITY_ADMISSION_SUBMIT,
        {
            "source_set_hash": source_set_hash,
            "source_hd10d_projection_hash": hd10d["projection_hash"],
            "source_capability_candidate_verified_evidence_binding_id": binding[
                "capability_candidate_verified_evidence_binding_id"
            ],
            "decision": "approve",
            "authority_kind": "explicit_human_approval",
            "authority_reference": "resident.local.control.hd12c",
            "evidence_refs": ["human:control"],
        },
    )
    assert admitted["learned_behavior_library_membership_installed"] is True
    status = server._dispatch(CONTROL_LEARNED_CAPABILITY_ADMISSION_STATUS, {})  # noqa: SLF001
    assert status["hd10e_explicit_product_ingress"] is True
    assert status["runner_authority"] is False


def test_hd12c_contract_keeps_registry_and_execution_authority_outside_service() -> None:
    assert RESIDENT_LEARNED_CAPABILITY_ADMISSION_INSTALLATION_CONTRACT.endswith("_v0_1")
    assert "no_direct_registry_or_semantic_index_sync" in RESIDENT_LEARNED_CAPABILITY_ADMISSION_INSTALLATION_CONTRACT
    assert "no_blueprint_authoring_runtimeplan_runner_capture_input_or_model_authority" in RESIDENT_LEARNED_CAPABILITY_ADMISSION_INSTALLATION_CONTRACT
