from __future__ import annotations

import ast
from pathlib import Path

import pytest

from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
from automation_studio.human_demonstration_episode_evidence import HumanDemonstrationEpisodeEvidenceStore
from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
from automation_studio.nodes.builtin import default_registry
from automation_studio.resident_demonstration_realization_authoring import (
    ResidentDemonstrationRealizationAuthoringService,
)
from automation_studio.resident_demonstration_realization_review import (
    REVIEW_APPROVED,
    REVIEW_PENDING,
    REVIEW_REJECTED,
    RESIDENT_DEMONSTRATION_REALIZATION_REVIEW_CONTRACT,
    ResidentDemonstrationRealizationReviewError,
    ResidentDemonstrationRealizationReviewService,
)
from automation_studio.resident_grounding_review_ingress import ResidentGroundingReviewIngressService
from automation_studio.resident_learned_capability_grounding_verification import (
    ResidentLearnedCapabilityGroundingVerificationService,
)
from automation_studio.resident_learned_capability_lifecycle import ResidentLearnedCapabilityLifecycleService
from automation_studio.resident_local_control import (
    CONTROL_DEMONSTRATION_REALIZATION_AUTHOR_DRAFT,
    CONTROL_DEMONSTRATION_REALIZATION_REVIEW_PENDING,
    CONTROL_DEMONSTRATION_REALIZATION_REVIEW_STATUS,
    CONTROL_DEMONSTRATION_REALIZATION_REVIEW_SUBMIT,
    RESIDENT_LOCAL_CONTROL_OPERATIONS,
    ResidentLocalControlServer,
)
from tests.test_dr2_demonstration_generic_primitive_mapping import _grounded_custom, _keyboard_events


def _services(tmp_path: Path, monkeypatch):
    projection, resolution_id, snapshot = _grounded_custom(
        tmp_path / "fixture",
        prefix="dr4-keyboard",
        semantic_role="toggle_widget",
        event_factory=_keyboard_events("VK_A"),
    )
    ingress = ResidentGroundingReviewIngressService(tmp_path / "grounding_review")
    lifecycle = ResidentLearnedCapabilityLifecycleService(
        tmp_path / "lifecycle", grounding_review_ingress=ingress
    )
    grounding = ResidentLearnedCapabilityGroundingVerificationService(
        tmp_path / "grounding_verification", learned_capability_lifecycle=lifecycle
    )
    source_set_hash = "sha256:" + "7" * 64
    monkeypatch.setattr(grounding, "status", lambda: {"latest_source_set_hash": source_set_hash})
    monkeypatch.setattr(grounding, "projection", lambda stage, source_set_hash=None: projection)
    episode_store = HumanDemonstrationEpisodeEvidenceStore(tmp_path / "episodes")
    monkeypatch.setattr(episode_store, "snapshot", lambda: snapshot)
    registry = default_registry()
    review = ResidentDemonstrationRealizationReviewService(
        tmp_path / "realization_review", node_registry=registry, now_ms=lambda: 1788345000000
    )
    author = ResidentDemonstrationRealizationAuthoringService(
        grounding_verification=grounding,
        episode_store=episode_store,
        node_registry=registry,
        review_service=review,
    )
    return author, review, source_set_hash, resolution_id


def _author_one(tmp_path: Path, monkeypatch):
    author, review, source_set_hash, resolution_id = _services(tmp_path, monkeypatch)
    target = tmp_path / "drafts" / "machine.blueprint_v2.json"
    result = author.author_draft(
        source_set_hash=source_set_hash,
        resolution_id=resolution_id,
        target_path=target,
    )
    return author, review, target, result


def test_dr4_dr3_registration_creates_durable_pending_review_and_immutable_machine_snapshot(
    tmp_path: Path, monkeypatch
) -> None:
    _author, review, target, result = _author_one(tmp_path, monkeypatch)
    registration = result["review"]
    assert result["materialized"] is True
    assert registration["status"] == REVIEW_PENDING
    assert registration["review_id"].startswith("dr4.review.")
    assert Path(registration["machine_snapshot_path"]).is_file()
    assert Path(registration["machine_snapshot_path"]).read_bytes() == target.read_bytes()
    status = review.status()
    assert status["pending_count"] == 1
    assert status["approved_count"] == 0
    assert status["capability_truth_authority"] is False
    assert status["runtime_plan_authority"] is False


def test_dr4_approve_unchanged_normal_blueprint_records_review_without_execution_authority(
    tmp_path: Path, monkeypatch
) -> None:
    _author, review, target, result = _author_one(tmp_path, monkeypatch)
    review_id = result["review"]["review_id"]
    approved = review.submit_review(review_id=review_id, decision="approve", human_notes="looks correct")
    assert approved["status"] == REVIEW_APPROVED
    assert approved["review_decision"] == "approve"
    assert approved["corrections_detected"] is False
    assert approved["standard_validation_ok"] is True
    assert approved["standard_compile_preview_ok"] is True
    assert approved["verification_armed"] is False
    assert approved["capability_truth_mutated"] is False
    assert approved["admission_performed"] is False

    project = load_blueprint_v2(target)
    stamp = project.meta["demonstration_realization_review"]
    assert stamp["review_id"] == review_id
    assert stamp["decision"] == "approve"
    assert stamp["human_notes"] == "looks correct"
    assert stamp["correction_summary"]["corrections_detected"] is False
    assert stamp["automatic_execution"] is False
    assert Path(approved["reviewed_snapshot_path"]).read_bytes() == target.read_bytes()


def test_dr4_human_edit_save_reopen_then_approve_preserves_exact_before_after_and_correction_summary(
    tmp_path: Path, monkeypatch
) -> None:
    _author, review, target, result = _author_one(tmp_path, monkeypatch)
    registration = result["review"]
    machine_snapshot = Path(registration["machine_snapshot_path"])
    machine_project = load_blueprint_v2(machine_snapshot)
    machine_action = next(node for node in machine_project.nodes if node.spec == "input.key_press")
    assert machine_action.params["key"] == "a"

    # Simulate ordinary Blueprint Studio editing/saving; DR4 owns no editor path.
    edited = load_blueprint_v2(target)
    action = next(node for node in edited.nodes if node.spec == "input.key_press")
    action.params["key"] = "b"
    action.note = "human corrected after reviewing machine draft"
    save_blueprint_v2(edited, target)
    reopened = load_blueprint_v2(target)
    assert next(node for node in reopened.nodes if node.spec == "input.key_press").params["key"] == "b"

    approved = review.submit_review(
        review_id=registration["review_id"], decision="approve", human_notes="corrected key"
    )
    assert approved["status"] == REVIEW_APPROVED
    assert approved["corrections_detected"] is True
    assert "realized_action" in approved["correction_summary"]["nodes_changed"]
    assert approved["human_content_sha256"] != approved["machine_blueprint_sha256"]

    # Machine evidence is immutable; reviewed snapshot captures exact accepted state.
    still_machine = load_blueprint_v2(machine_snapshot)
    assert next(node for node in still_machine.nodes if node.spec == "input.key_press").params["key"] == "a"
    accepted = load_blueprint_v2(Path(approved["reviewed_snapshot_path"]))
    assert next(node for node in accepted.nodes if node.spec == "input.key_press").params["key"] == "b"
    stamp = accepted.meta["demonstration_realization_review"]
    assert stamp["machine_blueprint_sha256"] == registration["machine_blueprint_sha256"]
    assert stamp["human_content_sha256"] == approved["human_content_sha256"]
    assert stamp["source_evidence_refs"]


def test_dr4_reject_preserves_evidence_even_if_human_draft_is_now_invalid_and_does_not_promote_truth(
    tmp_path: Path, monkeypatch
) -> None:
    _author, review, target, result = _author_one(tmp_path, monkeypatch)
    registration = result["review"]
    machine_snapshot = Path(registration["machine_snapshot_path"])
    target.write_text("{ definitely not valid blueprint json", encoding="utf-8")
    rejected = review.submit_review(
        review_id=registration["review_id"], decision="reject", human_notes="machine draft misunderstood action"
    )
    assert rejected["status"] == REVIEW_REJECTED
    assert rejected["review_decision"] == "reject"
    assert rejected["corrections_detected"] is True
    assert rejected["reviewed_blueprint_validated"] is False
    assert rejected["capability_truth_mutated"] is False
    assert rejected["verification_armed"] is False
    assert rejected["admission_performed"] is False
    assert machine_snapshot.is_file()
    assert Path(rejected["reviewed_snapshot_path"]).is_file()
    assert Path(rejected["reviewed_snapshot_path"]).read_text(encoding="utf-8") == "{ definitely not valid blueprint json"
    assert load_blueprint_v2(machine_snapshot).meta["demonstration_realization_draft"]["human_review_required"] is True


def test_dr4_approve_invalid_current_blueprint_fails_closed_and_review_remains_pending(
    tmp_path: Path, monkeypatch
) -> None:
    _author, review, target, result = _author_one(tmp_path, monkeypatch)
    review_id = result["review"]["review_id"]
    target.write_text("not-json", encoding="utf-8")
    with pytest.raises(ResidentDemonstrationRealizationReviewError, match="DR4_BLUEPRINT_LOAD_FAILED"):
        review.submit_review(review_id=review_id, decision="approve")
    pending = review.pending()
    assert pending["pending_count"] == 1
    assert pending["records"][0]["review_id"] == review_id
    assert pending["records"][0]["status"] == REVIEW_PENDING


def test_dr4_review_identity_cannot_be_rebound_to_different_machine_provenance(
    tmp_path: Path, monkeypatch
) -> None:
    _author, review, target, result = _author_one(tmp_path, monkeypatch)
    project = load_blueprint_v2(target)
    project.meta["demonstration_realization_draft"]["source_fragment_id"] = "other.fragment"
    save_blueprint_v2(project, target)
    with pytest.raises(ResidentDemonstrationRealizationReviewError, match="DR4_SOURCE_IDENTITY_MISMATCH"):
        review.submit_review(review_id=result["review"]["review_id"], decision="approve")


def test_dr4_is_reachable_through_resident_typed_product_control(tmp_path: Path, monkeypatch) -> None:
    author, review, source_set_hash, resolution_id = _services(tmp_path, monkeypatch)
    for operation in (
        CONTROL_DEMONSTRATION_REALIZATION_AUTHOR_DRAFT,
        CONTROL_DEMONSTRATION_REALIZATION_REVIEW_STATUS,
        CONTROL_DEMONSTRATION_REALIZATION_REVIEW_PENDING,
        CONTROL_DEMONSTRATION_REALIZATION_REVIEW_SUBMIT,
    ):
        assert operation in RESIDENT_LOCAL_CONTROL_OPERATIONS
    server = ResidentLocalControlServer(
        object(),
        object(),
        state_dir=tmp_path / "state",
        request_process_stop=lambda _reason: None,
        started_at_ms=1,
        demonstration_realization_authoring_service=author,
        demonstration_realization_review_service=review,
    )
    target = tmp_path / "control.blueprint_v2.json"
    authored = server._dispatch(
        CONTROL_DEMONSTRATION_REALIZATION_AUTHOR_DRAFT,
        {
            "source_set_hash": source_set_hash,
            "source_capability_candidate_grounding_resolution_id": resolution_id,
            "target_path": str(target),
        },
    )
    review_id = authored["review"]["review_id"]
    assert server._dispatch(CONTROL_DEMONSTRATION_REALIZATION_REVIEW_STATUS, {})["pending_count"] == 1
    assert server._dispatch(CONTROL_DEMONSTRATION_REALIZATION_REVIEW_PENDING, {})["record_count"] == 1
    approved = server._dispatch(
        CONTROL_DEMONSTRATION_REALIZATION_REVIEW_SUBMIT,
        {"review_id": review_id, "decision": "approve", "human_notes": "explicit human review"},
    )
    assert approved["status"] == REVIEW_APPROVED


def test_dr4_desktop_shell_controller_is_thin_typed_review_consumer_and_opens_exact_blueprint(
    tmp_path: Path, monkeypatch
) -> None:
    controller = KoyoriDesktopShellController(project_root=tmp_path, state_dir=tmp_path / "state")
    observed: list[tuple[str, dict]] = []

    def fake_request(operation, payload=None, *, timeout_s=None):
        observed.append((operation, dict(payload or {})))
        return {"ok": True}

    monkeypatch.setattr(controller, "_request_result", fake_request)
    controller.demonstration_realization_review_status()
    controller.pending_demonstration_realization_reviews()
    controller.submit_demonstration_realization_review(
        review_id="dr4.review.fixture", decision="approve", human_notes="checked"
    )
    assert [item[0] for item in observed] == [
        CONTROL_DEMONSTRATION_REALIZATION_REVIEW_STATUS,
        CONTROL_DEMONSTRATION_REALIZATION_REVIEW_PENDING,
        CONTROL_DEMONSTRATION_REALIZATION_REVIEW_SUBMIT,
    ]
    assert observed[-1][1] == {
        "review_id": "dr4.review.fixture",
        "decision": "approve",
        "human_notes": "checked",
    }

    launched = {}

    def fake_launch(module, args=()):
        launched["module"] = module
        launched["args"] = list(args)
        return object()

    monkeypatch.setattr(controller, "_launch_module", fake_launch)
    project = tmp_path / "draft.blueprint_v2.json"
    controller.launch_blueprint_studio(project)
    assert launched["module"] == "automation_studio.ui_qt.app"
    assert launched["args"] == ["--project", str(project.resolve(strict=False))]


def test_dr4_product_wiring_and_normal_shell_surface_are_not_focused_test_only_islands() -> None:
    root = Path(__file__).resolve().parents[1]
    package = root / "automation_studio"
    product_process = (package / "resident_product_process.py").read_text(encoding="utf-8")
    local_control = (package / "resident_local_control.py").read_text(encoding="utf-8")
    shell_controller = (package / "koyori_desktop_shell_controller.py").read_text(encoding="utf-8")
    shell_ui = (package / "koyori_desktop_shell.py").read_text(encoding="utf-8")
    cli = (package / "resident_local_control_cli.py").read_text(encoding="utf-8")
    assert "ResidentDemonstrationRealizationReviewService(" in product_process
    assert "review_service=self._demonstration_realization_review_service" in product_process
    assert "demonstration_realization_review_service=self._demonstration_realization_review_service" in product_process
    assert "CONTROL_DEMONSTRATION_REALIZATION_REVIEW_SUBMIT" in local_control
    assert "def submit_demonstration_realization_review(" in shell_controller
    assert "可从示教记录生成蓝图草稿" in shell_ui
    assert "controller.launch_blueprint_studio(path)" in shell_ui
    assert 'sub.add_parser("demonstration-realization-review-submit")' in cli
    # Preserve the same verification and reuse tabs with user-facing captions.
    assert 'tabs.addTab(verification, "④ 验证与能力入库")' in shell_ui
    assert 'tabs.addTab(reuse, "⑤ 复用已学能力")' in shell_ui


def test_dr4_review_service_has_no_runtime_runner_capture_input_or_capability_promotion_imports() -> None:
    root = Path(__file__).resolve().parents[1] / "automation_studio"
    tree = ast.parse((root / "resident_demonstration_realization_review.py").read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add(str(node.module or ""))
    forbidden_prefixes = (
        "automation_studio.runtime_plan",
        "automation_studio.capture_backend",
        "automation_studio.generic_input",
        "automation_studio.atomic_input",
    )
    assert not any(name.startswith(forbidden_prefixes) for name in imported)
    assert "automation_studio.canonical_product_run_service" not in imported
    assert "automation_studio.resident_learned_capability_admission_installation" not in imported
    assert "automation_studio.human_demonstration_capability_candidate_admission_materialization" not in imported


def test_dr4_contract_explicitly_fences_execution_verification_and_capability_truth() -> None:
    assert "no_capability_truth" in RESIDENT_DEMONSTRATION_REALIZATION_REVIEW_CONTRACT
    assert "runtimeplan_runner_capture_input_registry" in RESIDENT_DEMONSTRATION_REALIZATION_REVIEW_CONTRACT
