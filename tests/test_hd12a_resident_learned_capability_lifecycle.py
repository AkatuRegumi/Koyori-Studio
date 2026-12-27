from __future__ import annotations

import ast
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from automation_studio import human_demonstration_cross_episode_alignment_evidence as hd8a
from automation_studio import human_demonstration_cross_episode_recurrent_pattern_evidence as hd8b
from automation_studio import human_demonstration_cross_episode_recurrence_consolidation_evidence as hd8c
from automation_studio import human_demonstration_stable_recurrence_core_evidence as hd9a
from automation_studio.human_demonstration_capability_candidate_admission_assessment import (
    validate_human_demonstration_capability_candidate_admission_assessment,
)
from automation_studio.learning_session_provenance import LEARNING_PURPOSE_VALIDATION
from automation_studio.resident_grounding_review_ingress import (
    REQUEST_COMPLETED,
    ResidentGroundingReviewIngressService,
)
from automation_studio.resident_learned_capability_lifecycle import (
    RESIDENT_LEARNED_CAPABILITY_LIFECYCLE_CONTRACT,
    STATE_READY,
    STAGES,
    STAGE_HD10B,
    ResidentLearnedCapabilityLifecycleError,
    ResidentLearnedCapabilityLifecycleService,
)
from automation_studio.resident_product_process import (
    RESIDENT_COLD_START_TIMEOUT_S, RESIDENT_ORDERLY_STOP_WAIT_TIMEOUT_S,
    EXIT_OK,
    request_resident_shutdown,
    wait_for_resident_running,
    wait_for_resident_stopped,
)
from tests.test_gr1_grounding_review_product_ingress import (
    _Clock,
    _build_hd7,
    _provenance,
)


ROOT = Path(__file__).resolve().parents[1]


def _hd9a_source(tmp_path: Path, *, prefix: str) -> dict:
    projections = [
        _build_hd7(tmp_path, tag=f"{prefix}.a"),
        _build_hd7(tmp_path, tag=f"{prefix}.bb"),
        _build_hd7(tmp_path, tag=f"{prefix}.ccc"),
    ]
    aligned = hd8a.project_human_demonstration_cross_episode_alignment_evidence(projections)
    recurrent = hd8b.project_human_demonstration_cross_episode_recurrent_pattern_evidence(aligned)
    consolidated = hd8c.project_human_demonstration_cross_episode_recurrence_consolidation_evidence(recurrent)
    source = hd9a.project_human_demonstration_stable_recurrence_core_evidence(consolidated)
    assert source["stable_recurrence_core_candidate_count"] == 1
    return source


def _complete_grounded_review(
    service: ResidentGroundingReviewIngressService,
    source: dict,
    *,
    provenance: dict | None = None,
) -> dict:
    request = service.enqueue_hd9a_projection(
        source,
        learning_provenance=provenance or _provenance(),
    )
    core_id = request["review_items"][0]["stable_recurrence_core_candidate_id"]
    completed = service.submit_decision(
        request_id=request["request_id"],
        stable_recurrence_core_candidate_id=core_id,
        review_disposition="grounded",
        human_semantic_label="opened_inventory",
        human_transition_description="The reviewed target changes from the normal game view to the inventory view.",
        human_before_state_description="Normal game view.",
        human_after_state_description="Inventory visible.",
        human_notes="Explicit human teaching claim only.",
    )
    assert completed["state"] == REQUEST_COMPLETED
    return completed


def _build_three_completed_sources(tmp_path: Path) -> ResidentGroundingReviewIngressService:
    grounding = ResidentGroundingReviewIngressService(tmp_path / "grounding", now_ms=_Clock())
    for index in range(3):
        source = _hd9a_source(tmp_path / f"source_{index}", prefix=f"subject{index}")
        _complete_grounded_review(grounding, source)
    return grounding


def test_hd12a_gr1_completed_receipt_enumeration_is_readonly_and_excludes_pending_or_filtered(tmp_path: Path) -> None:
    grounding = ResidentGroundingReviewIngressService(tmp_path / "grounding", now_ms=_Clock())

    completed_source = _hd9a_source(tmp_path / "completed", prefix="completed")
    _complete_grounded_review(grounding, completed_source)

    pending_source = _hd9a_source(tmp_path / "pending", prefix="pending")
    grounding.enqueue_hd9a_projection(pending_source, learning_provenance=_provenance())

    filtered_source = _hd9a_source(tmp_path / "filtered", prefix="filtered")
    grounding.enqueue_hd9a_projection(
        filtered_source,
        learning_provenance=_provenance(purpose=LEARNING_PURPOSE_VALIDATION),
    )

    result = grounding.completed_receipts(limit=100)
    assert result["completed_receipt_count"] == 1
    assert result["returned_receipt_count"] == 1
    assert result["pending_or_filtered_receipts_included"] is False
    receipt = result["completed_receipts"][0]
    assert receipt["schema"] == "resident_grounding_review_receipt_v0_1"
    assert receipt["hd9b_projection"]["supervised_semantic_grounding_claim_count"] == 1
    assert result["semantic_inference_performed"] is False
    assert result["runner_authority"] is False
    assert result["input_authority"] is False


def test_hd12a_product_owned_lifecycle_advances_three_completed_hd9b_sources_through_hd10b(tmp_path: Path) -> None:
    grounding = _build_three_completed_sources(tmp_path)
    lifecycle = ResidentLearnedCapabilityLifecycleService(
        tmp_path / "lifecycle",
        grounding_review_ingress=grounding,
        now_ms=_Clock(100_000),
    )

    result = lifecycle.process_pending_once()
    assert result["state"] == STATE_READY
    assert result["projection_performed"] is True
    assert result["unique_hd9b_projection_count"] == 3
    assert result["hd10a_capability_candidate_proposal_count"] == 1
    assert result["hd10b_candidate_assessment_count"] == 1

    snapshot = lifecycle.latest_snapshot()
    assert snapshot["contract"] == RESIDENT_LEARNED_CAPABILITY_LIFECYCLE_CONTRACT
    completed_requests = grounding.completed_receipts(limit=100)["completed_receipts"]
    first_request_id = completed_requests[0]["request_id"]
    by_request = lifecycle.latest_snapshot_for_grounding_request(first_request_id)
    assert by_request["found"] is True
    assert by_request["matching_snapshot_count"] == 1
    assert by_request["latest_snapshot"]["source_set_hash"] == snapshot["source_set_hash"]
    assert by_request["cumulative_source_sets_possible"] is True
    assert snapshot["state"] == STATE_READY
    assert snapshot["source_grounding_receipt_count"] == 3
    assert snapshot["unique_hd9b_projection_count"] == 3
    assert snapshot["duplicate_exact_hd9b_receipt_count"] == 0
    assert snapshot["hd10a_capability_candidate_proposal_count"] == 1
    assert snapshot["hd10b_candidate_assessment_count"] == 1
    assert snapshot["hd10b_admission_ready_count"] == 0
    assert set(snapshot["stage_artifacts"]) == set(STAGES)
    for ref in snapshot["stage_artifacts"].values():
        assert Path(ref["artifact_path"]).is_file()
        assert str(ref["projection_hash"]).startswith("sha256:")

    hd10b = lifecycle.projection(STAGE_HD10B)
    validate_human_demonstration_capability_candidate_admission_assessment(hd10b)
    assert hd10b["capability_candidate_admission_assessment_count"] == 1
    assert hd10b["admission_ready_count"] == 0
    assert hd10b["authoritative_grounding_evidence_consumed"] is False
    assert hd10b["admission_performed"] is False
    assert hd10b["registry_mutated"] is False
    assert hd10b["runner_invoked"] is False
    assert hd10b["input_dispatched"] is False

    status = lifecycle.status()
    assert status["observed_completed_receipt_count"] == 3
    assert status["observed_unique_hd9b_projection_count"] == 3
    stable_revision = status["revision"]
    idle_poll = lifecycle.process_pending_once()
    assert idle_poll["grounding_revision_unchanged"] is True
    assert lifecycle.status()["revision"] == stable_revision
    assert status["product_owned_hd9b_to_hd10b_lifecycle"] is True
    assert status["deterministic_derivation_stages_automatic"] is True
    assert status["restart_safe_reconciliation"] is True
    assert status["hd10c_authoritative_grounding_performed"] is False
    assert status["hd10d_canonical_execution_evidence_bound"] is False
    assert status["hd10e_admission_performed"] is False
    assert status["runner_authority"] is False
    assert status["input_authority"] is False


def test_hd12a_restart_reuses_same_immutable_source_set_snapshot_without_replaying_tools(tmp_path: Path) -> None:
    grounding_root = tmp_path / "grounding"
    lifecycle_root = tmp_path / "lifecycle"
    first_grounding = _build_three_completed_sources(tmp_path)
    assert first_grounding.root == grounding_root.resolve(strict=False)
    first = ResidentLearnedCapabilityLifecycleService(
        lifecycle_root,
        grounding_review_ingress=first_grounding,
        now_ms=_Clock(200_000),
    )
    first_result = first.process_pending_once()
    first_snapshot = first.latest_snapshot()
    first_hd10b = first.projection(STAGE_HD10B)

    # Simulate a fresh Resident process: both services are reconstructed only
    # from their durable product-owned state directories.
    restarted_grounding = ResidentGroundingReviewIngressService(
        grounding_root,
        now_ms=_Clock(300_000),
    )
    restarted = ResidentLearnedCapabilityLifecycleService(
        lifecycle_root,
        grounding_review_ingress=restarted_grounding,
        now_ms=_Clock(300_000),
    )
    restarted_result = restarted.process_pending_once()

    assert restarted_result["state"] == STATE_READY
    assert restarted_result["projection_performed"] is False
    assert restarted_result["restart_safe_snapshot_reused"] is True
    assert restarted_result["source_set_hash"] == first_result["source_set_hash"]
    assert restarted.latest_snapshot()["source_set_hash"] == first_snapshot["source_set_hash"]
    assert restarted.status()["snapshot_count"] == 1
    assert restarted.projection(STAGE_HD10B) == first_hd10b


def test_hd12a_durable_stage_tamper_fails_closed_on_restart_reconciliation(tmp_path: Path) -> None:
    grounding = _build_three_completed_sources(tmp_path)
    lifecycle_root = tmp_path / "lifecycle"
    first = ResidentLearnedCapabilityLifecycleService(
        lifecycle_root,
        grounding_review_ingress=grounding,
        now_ms=_Clock(400_000),
    )
    first.process_pending_once()
    snapshot = first.latest_snapshot()
    hd10b_path = Path(snapshot["stage_artifacts"][STAGE_HD10B]["artifact_path"])
    payload = json.loads(hd10b_path.read_text(encoding="utf-8"))
    payload["admission_performed"] = True
    hd10b_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    restarted = ResidentLearnedCapabilityLifecycleService(
        lifecycle_root,
        grounding_review_ingress=grounding,
        now_ms=_Clock(500_000),
    )
    with pytest.raises(Exception):
        restarted.process_pending_once()


def test_hd12a_source_has_no_grounding_admission_library_registry_runtime_capture_input_or_model_authority_imports() -> None:
    source_path = ROOT / "automation_studio" / "resident_learned_capability_lifecycle.py"
    tree = ast.parse(source_path.read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    forbidden_fragments = (
        "human_demonstration_capability_candidate_grounding_resolution",
        "human_demonstration_capability_candidate_evidence_binding",
        "human_demonstration_capability_candidate_admission_materialization",
        "learned_behavior_library",
        "learned_capability_registry",
        "runtime_plan.runner",
        "blueprint_runtime_product",
        "canonical_product_run",
        "canonical_application_run_service",
        "capture",
        "input_dispatch",
        "generic_input_product",
        "model_provider",
        "ollama",
        "openai",
    )
    assert not any(fragment in name for name in imported for fragment in forbidden_fragments)


def test_hd12a_normal_resident_product_process_materializes_and_starts_lifecycle(tmp_path: Path) -> None:
    state_dir = tmp_path / "resident"
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "automation_studio.resident_product_process",
            "--state-dir",
            str(state_dir),
            "--poll-ms",
            "40",
            "--lifetime-seconds",
            "30",
        ],
        cwd=ROOT,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        running = wait_for_resident_running(state_dir, timeout_s=RESIDENT_COLD_START_TIMEOUT_S, poll_interval_s=0.025)
        assert running["learned_capability_lifecycle_materialized"] is True
        assert running["product_owned_hd9b_to_hd10b_learning_lifecycle_materialized"] is True
        lifecycle = running["learned_capability_lifecycle"]
        assert lifecycle["contract"] == RESIDENT_LEARNED_CAPABILITY_LIFECYCLE_CONTRACT
        assert lifecycle["running"] is True
        assert lifecycle["product_owned_hd9b_to_hd10b_lifecycle"] is True
        assert lifecycle["runner_authority"] is False
        assert lifecycle["input_authority"] is False

        request_resident_shutdown(state_dir)
        stopped = wait_for_resident_stopped(state_dir, timeout_s=RESIDENT_ORDERLY_STOP_WAIT_TIMEOUT_S, poll_interval_s=0.025)
        assert stopped["process_state"] == "STOPPED"
        assert process.wait(timeout=3) == EXIT_OK
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=3)
