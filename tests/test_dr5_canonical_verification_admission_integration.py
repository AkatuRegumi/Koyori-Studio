from __future__ import annotations

from pathlib import Path
from tests.ic5_fixtures import owned_run

import pytest

from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
from automation_studio.nodes.builtin import default_registry
from automation_studio.resident_demonstration_realization_review import (
    REVIEW_APPROVED,
    RESIDENT_DEMONSTRATION_REALIZATION_VERIFICATION_HANDOFF_CONTRACT,
    ResidentDemonstrationRealizationReviewError,
    ResidentDemonstrationRealizationReviewService,
)
from automation_studio.resident_learned_capability_admission_installation import (
    ResidentLearnedCapabilityAdmissionInstallationService,
)
from automation_studio.resident_learned_capability_grounding_verification import (
    DR5_REVIEWED_REALIZATION_VERIFICATION_INTEGRATION_CONTRACT,
    ResidentLearnedCapabilityGroundingVerificationError,
)
from automation_studio.resident_local_control import (
    CONTROL_DEMONSTRATION_REALIZATION_VERIFICATION_ARM,
    RESIDENT_LOCAL_CONTROL_OPERATIONS,
    ResidentLocalControlServer,
)
from tests.test_hd10d_human_demonstration_capability_candidate_evidence_binding import (
    BLUEPRINT,
    _receipt,
)
from tests.test_hd12b_resident_learned_capability_grounding_verification import (
    _ground,
    _review,
    _service,
    _observed_scene,
)


def _reviewable_blueprint(
    path: Path,
    *,
    source_candidate_id: str = "action-realization.candidate.dr5",
    source_fragment_id: str = "action-realization.fragment.dr5",
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(BLUEPRINT.read_bytes())
    project = load_blueprint_v2(path)
    project.meta = dict(project.meta or {})
    project.meta["demonstration_realization_draft"] = {
        "schema": "action_realization_blueprint_draft_v0_1",
        "contract": "dr5-test-normal-saved-blueprint",
        "source_candidate_id": source_candidate_id,
        "source_fragment_id": source_fragment_id,
        "environment_contract_id": "env.test.panel",
        "semantic_action_role": "open_panel",
        "source_evidence_refs": ["human-demonstration:dr5"],
        "human_review_required": True,
        "automatic_execution": False,
        "runtime_plan_constructed": False,
        "runner_invoked": False,
        "input_authority": False,
        "registry_mutated": False,
        "admission_performed": False,
    }
    save_blueprint_v2(project, path)


def _approved_review(tmp_path: Path, *, tag: str):
    grounding, source_set_hash, source, _, _ = _service(tmp_path / "hd12b", tag=tag)
    resolution_id = _ground(grounding, source_set_hash, source)
    _review(grounding, source_set_hash, resolution_id)

    project_root = tmp_path / "project"
    blueprint_path = project_root / "reviewed.blueprint_v2.json"
    _reviewable_blueprint(blueprint_path)
    review = ResidentDemonstrationRealizationReviewService(
        tmp_path / "dr4",
        node_registry=default_registry(),
        now_ms=lambda: 1_900_100_000_000,
    )
    registration = review.register_machine_draft(
        target_path=blueprint_path,
        source_set_hash=source_set_hash,
        resolution_id=resolution_id,
    )
    approved = review.submit_review(
        review_id=registration["review_id"],
        decision="approve",
        human_notes="approved for DR5 canonical verification",
    )
    assert approved["status"] == REVIEW_APPROVED
    grounding.configure_demonstration_realization_review_source(review)
    return grounding, review, source_set_hash, resolution_id, project_root, blueprint_path, approved


def test_dr5_approved_dr4_draft_uses_existing_hd12b_then_existing_hd10e_library_install(
    tmp_path: Path,
) -> None:
    (
        grounding,
        review,
        source_set_hash,
        _resolution_id,
        project_root,
        blueprint_path,
        approved,
    ) = _approved_review(tmp_path, tag="positive")

    handoff = review.approved_verification_handoff(review_id=approved["review_id"])
    assert handoff["contract"] == RESIDENT_DEMONSTRATION_REALIZATION_VERIFICATION_HANDOFF_CONTRACT
    assert handoff["final_blueprint_sha256"] == approved["final_blueprint_sha256"]
    assert handoff["verification_armed"] is False
    assert handoff["admission_authority"] is False

    arm = grounding.arm_reviewed_demonstration_realization(
        review_id=approved["review_id"],
        blueprint_root=project_root,
    )
    assert arm["contract"] == DR5_REVIEWED_REALIZATION_VERIFICATION_INTEGRATION_CONTRACT
    assert arm["dr5_reviewed_realization_handoff"] is True
    assert arm["existing_hd12b_verification_arm_used"] is True
    assert arm["source_dr4_review_id"] == approved["review_id"]
    assert arm["blueprint_path"] == str(blueprint_path.resolve())
    assert arm["blueprint_sha256"] == approved["final_blueprint_sha256"]
    assert arm["normal_canonical_run_required"] is True
    assert arm["automatic_run_submission"] is False
    assert arm["automatic_admission"] is False
    assert arm["runner_invoked_here"] is False
    assert arm["input_authority"] is False

    for index in range(2):
        run_id = f"run.dr5.positive.{index}"
        begun = grounding.begin_canonical_run(
            run_id=run_id,
            source_blueprint_path=blueprint_path,
            pre_scene_state=_observed_scene(False, grounding._monotonic_ms),
        )
        assert begun["accepted"] is True
        completed = grounding.complete_canonical_run(
            run_id=run_id,
            source_blueprint_path=blueprint_path,
            canonical_receipt=owned_run(blueprint_path, run_id)[1].receipt.to_dict(),
            application_run_owner=owned_run(blueprint_path, run_id)[0],
            post_scene_state=_observed_scene(True, grounding._monotonic_ms),
        )
        assert completed["accepted"] is True

    hd10d = grounding.projection("hd10d", source_set_hash=source_set_hash)
    binding = hd10d["capability_candidate_verified_evidence_bindings"][0]
    assert binding["admission_ready"] is True
    assert binding["verified_transition_run_count"] == 2

    library_root = tmp_path / "library"
    admission = ResidentLearnedCapabilityAdmissionInstallationService(
        tmp_path / "hd12c",
        grounding_verification=grounding,
        project_root=project_root,
        library_root=library_root,
        now_ms=lambda: 1_900_100_100_000,
    )
    admitted = admission.submit_admission(
        source_set_hash=source_set_hash,
        source_hd10d_projection_hash=hd10d["projection_hash"],
        source_capability_candidate_verified_evidence_binding_id=binding[
            "capability_candidate_verified_evidence_binding_id"
        ],
        decision="approve",
        authority_kind="explicit_human_approval",
        authority_reference="resident.user.explicit.dr5",
        evidence_refs=(f"dr4-review:{approved['review_id']}",),
        note="explicit DR5 admission after normal canonical verification",
    )
    assert admitted["learned_behavior_library_membership_installed"] is True
    assert admitted["learned_capability_registry_directly_mutated"] is False
    assert admitted["runner_invoked"] is False


def test_dr5_pending_or_post_approval_modified_draft_fails_closed(tmp_path: Path) -> None:
    grounding, source_set_hash, source, _, _ = _service(tmp_path / "hd12b", tag="failclosed")
    resolution_id = _ground(grounding, source_set_hash, source)
    project_root = tmp_path / "project"
    blueprint_path = project_root / "draft.blueprint_v2.json"
    _reviewable_blueprint(blueprint_path)
    review = ResidentDemonstrationRealizationReviewService(
        tmp_path / "dr4", node_registry=default_registry()
    )
    registration = review.register_machine_draft(
        target_path=blueprint_path,
        source_set_hash=source_set_hash,
        resolution_id=resolution_id,
    )
    grounding.configure_demonstration_realization_review_source(review)

    with pytest.raises(
        ResidentLearnedCapabilityGroundingVerificationError,
        match="DR5_REVIEW_NOT_APPROVED",
    ):
        grounding.arm_reviewed_demonstration_realization(
            review_id=registration["review_id"], blueprint_root=project_root
        )

    approved = review.submit_review(review_id=registration["review_id"], decision="approve")
    project = load_blueprint_v2(blueprint_path)
    project.name = project.name + " human edit after approval"
    save_blueprint_v2(project, blueprint_path)
    with pytest.raises(
        ResidentLearnedCapabilityGroundingVerificationError,
        match="DR5_APPROVED_BLUEPRINT_CHANGED_AFTER_REVIEW",
    ):
        grounding.arm_reviewed_demonstration_realization(
            review_id=approved["review_id"], blueprint_root=project_root
        )
    assert grounding.status()["armed_verification_count"] == 0


def test_dr5_existing_hd12b_expected_hash_guard_fails_before_arm_state_mutation(tmp_path: Path) -> None:
    grounding, source_set_hash, source, _, _ = _service(tmp_path / "hd12b", tag="hash-guard")
    resolution_id = _ground(grounding, source_set_hash, source)
    with pytest.raises(
        ResidentLearnedCapabilityGroundingVerificationError,
        match="DR5_APPROVED_BLUEPRINT_HASH_CHANGED_BEFORE_HD12B_ARM",
    ):
        grounding.arm_verification(
            source_set_hash=source_set_hash,
            source_capability_candidate_grounding_resolution_id=resolution_id,
            blueprint_path=BLUEPRINT,
            blueprint_root=BLUEPRINT.parents[2],
            expected_blueprint_sha256="sha256:" + "0" * 64,
        )
    assert grounding.status()["verification_arm_count"] == 0


def test_dr5_authenticated_local_control_and_desktop_shell_controller_are_thin_explicit_consumers(
    tmp_path: Path, monkeypatch
) -> None:
    grounding, review, _source_set_hash, _resolution_id, project_root, _path, approved = _approved_review(
        tmp_path, tag="control"
    )
    assert CONTROL_DEMONSTRATION_REALIZATION_VERIFICATION_ARM in RESIDENT_LOCAL_CONTROL_OPERATIONS
    server = ResidentLocalControlServer(
        object(),  # type: ignore[arg-type]
        object(),  # type: ignore[arg-type]
        state_dir=tmp_path / "control",
        request_process_stop=lambda _reason: None,
        started_at_ms=1,
        learned_capability_grounding_verification_service=grounding,
        demonstration_realization_review_service=review,
    )
    armed = server._dispatch(  # noqa: SLF001 - focused typed product ingress contract
        CONTROL_DEMONSTRATION_REALIZATION_VERIFICATION_ARM,
        {"review_id": approved["review_id"], "blueprint_root": str(project_root)},
    )
    assert armed["existing_hd12b_verification_arm_used"] is True
    assert armed["automatic_run_submission"] is False

    controller = KoyoriDesktopShellController(project_root=tmp_path, state_dir=tmp_path / "state")
    observed: list[tuple[str, dict]] = []

    def fake_request(operation, payload=None, *, timeout_s=None):
        observed.append((operation, dict(payload or {})))
        return {"ok": True}

    monkeypatch.setattr(controller, "_request_result", fake_request)
    controller.arm_approved_demonstration_realization_verification(
        review_id="dr4.review.fixture", blueprint_root=tmp_path
    )
    assert observed == [
        (
            CONTROL_DEMONSTRATION_REALIZATION_VERIFICATION_ARM,
            {
                "review_id": "dr4.review.fixture",
                "blueprint_root": str(tmp_path.resolve(strict=False)),
            },
        )
    ]


def test_dr5_product_wiring_reuses_existing_hd12b_hd10e_surfaces_and_creates_no_promotion_service() -> None:
    root = Path(__file__).resolve().parents[1]
    package = root / "automation_studio"
    product_process = (package / "resident_product_process.py").read_text(encoding="utf-8")
    local_control = (package / "resident_local_control.py").read_text(encoding="utf-8")
    shell_controller = (package / "koyori_desktop_shell_controller.py").read_text(encoding="utf-8")
    shell_ui = (package / "koyori_desktop_shell.py").read_text(encoding="utf-8")
    cli = (package / "resident_local_control_cli.py").read_text(encoding="utf-8")

    assert "configure_demonstration_realization_review_source(" in product_process
    assert "CONTROL_DEMONSTRATION_REALIZATION_VERIFICATION_ARM" in local_control
    assert "def arm_approved_demonstration_realization_verification(" in shell_controller
    assert "授权验证已批准草稿…" in shell_ui
    assert "controller.arm_approved_demonstration_realization_verification(" in shell_ui
    assert 'sub.add_parser("demonstration-realization-verification-arm")' in cli
    assert 'tabs.addTab(verification, "④ 验证与能力入库")' in shell_ui
    assert 'tabs.addTab(reuse, "⑤ 复用已学能力")' in shell_ui
    assert not (package / "dr_promotion_service.py").exists()
    assert not (package / "resident_demonstration_realization_runner.py").exists()


def test_dr5_contracts_explicitly_keep_execution_and_admission_outside_handoff() -> None:
    assert "existing_hd12b_verification" in DR5_REVIEWED_REALIZATION_VERIFICATION_INTEGRATION_CONTRACT
    assert "no_auto_run" in DR5_REVIEWED_REALIZATION_VERIFICATION_INTEGRATION_CONTRACT
    assert "no_auto_admission" in DR5_REVIEWED_REALIZATION_VERIFICATION_INTEGRATION_CONTRACT
    assert "no_new_promotion_service" in DR5_REVIEWED_REALIZATION_VERIFICATION_INTEGRATION_CONTRACT
    assert "no_arm_execution_admission_registry" in RESIDENT_DEMONSTRATION_REALIZATION_VERIFICATION_HANDOFF_CONTRACT
