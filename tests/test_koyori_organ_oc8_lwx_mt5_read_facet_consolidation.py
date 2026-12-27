from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest

from automation_studio.guided_teaching_learning_progress import (
    STAGE_LIFECYCLE_DERIVATION_PENDING,
    GuidedTeachingLearningProgressService,
)
from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
from automation_studio.learning_workflow_projection import (
    LEARNING_WORKFLOW_FACET_NAMES,
    build_learning_workflow_projection,
    collect_learning_workflow_facets,
)
from automation_studio.resident_local_control import (
    CONTROL_AMBIENT_REALIZATION_CANDIDATES,
    CONTROL_DEMONSTRATION_REALIZATION_REVIEW_STATUS,
    CONTROL_GROUNDING_REVIEW_PENDING,
    CONTROL_LEARNED_CAPABILITY_ADMISSION_STATUS,
    CONTROL_LEARNED_CAPABILITY_CANDIDATE_PENDING_GROUNDING,
    CONTROL_LEARNED_CAPABILITY_CANDIDATE_STATUS,
    CONTROL_LEARNED_CAPABILITY_PENDING_ADMISSION,
    CONTROL_LEARNING_PROJECTION_STATUS,
)


ROOT = Path(__file__).resolve().parents[1]


def _empty_mapping() -> dict[str, Any]:
    return {}


def test_oc8_shared_collector_single_owns_facet_family_and_fails_closed() -> None:
    facets = collect_learning_workflow_facets(
        learning_projection_reader=lambda: {"source_count": 1},
        grounding_reviews_reader=lambda: {
            "pending_request_count": 0,
            "pending_requests": [],
        },
        candidate_status_reader=None,
        candidate_pending_reader=lambda: {
            "source_set_hash": "",
            "candidate_count": 0,
            "candidates": [],
        },
        realization_reviews_reader=lambda: {"records": []},
        admission_status_reader=lambda: {"library_membership_install_count": 0},
        admission_pending_reader=lambda: [],
        ambient_realization_reader=_empty_mapping,
    )

    assert tuple(facets) == LEARNING_WORKFLOW_FACET_NAMES
    assert facets["candidate_status"] == {
        "ok": False,
        "error": "LWX1_FACET_READER_UNAVAILABLE:candidate_status",
    }
    assert facets["admission_pending"]["ok"] is False
    assert (
        facets["admission_pending"]["error"]
        == "LWX1_FACET_READ_RESULT_MAPPING_REQUIRED:admission_pending:list"
    )

    projection = build_learning_workflow_projection(facets)
    assert projection["facet_health"]["candidate_status"]["ok"] is False
    assert projection["facet_health"]["admission_pending"]["ok"] is False
    assert projection["persistent_state_created"] is False
    assert projection["mutation_authority"] is False
    assert projection["runner_authority"] is False
    assert projection["input_authority"] is False


class _ShellClient:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.timeout_s = 0.35

    def request(
        self,
        operation: str,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        del payload
        self.calls.append(operation)
        if operation == CONTROL_LEARNED_CAPABILITY_CANDIDATE_STATUS:
            raise RuntimeError("OC8_FIXTURE")
        results: dict[str, dict[str, Any]] = {
            CONTROL_LEARNING_PROJECTION_STATUS: {"source_count": 0},
            CONTROL_GROUNDING_REVIEW_PENDING: {
                "pending_request_count": 0,
                "pending_requests": [],
            },
            CONTROL_LEARNED_CAPABILITY_CANDIDATE_PENDING_GROUNDING: {
                "source_set_hash": "",
                "candidate_count": 0,
                "candidates": [],
            },
            CONTROL_DEMONSTRATION_REALIZATION_REVIEW_STATUS: {"records": []},
            CONTROL_LEARNED_CAPABILITY_ADMISSION_STATUS: {
                "library_membership_install_count": 0
            },
            CONTROL_LEARNED_CAPABILITY_PENDING_ADMISSION: {
                "source_set_hash": "",
                "candidates": [],
            },
            CONTROL_AMBIENT_REALIZATION_CANDIDATES: {
                "candidate_count": 0,
                "candidates": [],
                "residuals": [],
            },
        }
        return {
            "ok": True,
            "reason": "CONTROL_OK",
            "result": deepcopy(results[operation]),
        }


class _Demo:
    def status(self) -> dict[str, Any]:
        return {
            "latest_teaching_session_id": "teaching.oc8",
            "latest_learning_session_id": "learning.oc8",
            "guided_teaching_demonstration_armed": False,
        }


class _Evidence:
    def source_for_learning_session(
        self,
        *,
        learning_session_id: str,
    ) -> dict[str, Any]:
        return {
            "found": True,
            "source": {
                "learning_session_id": learning_session_id,
                "episode_id": "episode.oc8",
                "cohort_key": "cohort.oc8",
                "state": "HD7_READY",
            },
        }

    def cohort_progress(self, *, cohort_key: str) -> dict[str, Any]:
        assert cohort_key == "cohort.oc8"
        return {
            "cohort_key": cohort_key,
            "ready_unconsumed_source_count": 0,
            "automatic_batch_size": 3,
            "batch_count": 1,
            "latest_batch": {
                "batch_id": "batch.oc8",
                "grounding_review_request_id": "grounding.oc8",
                "stable_core_count": 1,
            },
        }

    def status(self) -> dict[str, Any]:
        return {
            "source_count": 3,
            "largest_ready_cohort_size": 3,
            "automatic_batch_size": 3,
        }


class _Grounding:
    def request_snapshot(self, request_id: str) -> dict[str, Any]:
        assert request_id == "grounding.oc8"
        return {
            "request_id": request_id,
            "state": "COMPLETED",
            "review_item_count": 1,
        }

    def pending(self, *, limit: int = 100) -> dict[str, Any]:
        assert limit >= 1
        return {
            "pending_request_count": 0,
            "pending_requests": [],
        }


class _Lifecycle:
    def latest_snapshot_for_grounding_request(
        self,
        request_id: str,
    ) -> dict[str, Any]:
        assert request_id == "grounding.oc8"
        return {
            "request_id": request_id,
            "found": True,
            "matching_snapshot_count": 1,
            "latest_snapshot": {
                "source_set_hash": "sha256:oc8-source",
                "state": "READY",
            },
        }


class _FailingCandidate:
    def status(self) -> dict[str, Any]:
        raise RuntimeError("OC8_FIXTURE")

    def pending_grounding(
        self,
        *,
        source_set_hash: str | None = None,
    ) -> dict[str, Any]:
        return {
            "source_set_hash": source_set_hash or "",
            "candidate_count": 0,
            "candidates": [],
        }


class _Realization:
    def status(self) -> dict[str, Any]:
        return {"records": []}


class _Admission:
    def status(self) -> dict[str, Any]:
        return {"library_membership_install_count": 0}

    def pending_admission(
        self,
        *,
        source_set_hash: str | None = None,
    ) -> dict[str, Any]:
        return {
            "source_set_hash": source_set_hash or "",
            "candidates": [],
        }


def test_oc8_shell_and_mt5_share_identical_failed_facet_health(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _ShellClient()
    controller = KoyoriDesktopShellController(
        project_root=tmp_path,
        state_dir=tmp_path / "state",
    )
    monkeypatch.setattr(controller, "_client", lambda: client)

    shell_projection = controller.learning_workflow_projection()
    shell_failure = shell_projection["facet_health"]["candidate_status"]
    assert shell_failure == {
        "ok": False,
        "error": "RuntimeError: OC8_FIXTURE",
    }

    progress = GuidedTeachingLearningProgressService(
        demonstration_observation_service=_Demo(),
        learning_evidence_projection_provider=lambda: _Evidence(),
        grounding_review_provider=lambda: _Grounding(),
        learned_capability_lifecycle_provider=lambda: _Lifecycle(),
        candidate_verification_provider=lambda: _FailingCandidate(),
        realization_review_provider=lambda: _Realization(),
        admission_provider=lambda: _Admission(),
    )
    teacher_result = progress.snapshot(teaching_session_id="teaching.oc8")

    assert teacher_result["stage"] == STAGE_LIFECYCLE_DERIVATION_PENDING
    teacher_failure = teacher_result["workflow"]["facet_health"]["candidate_status"]
    assert teacher_failure == shell_failure
    assert teacher_result["workflow_read_failures"] == [
        {
            "facet": "candidate_status",
            "error": "RuntimeError: OC8_FIXTURE",
        }
    ]
    assert teacher_result["blueprint_materialized"] is False
    assert teacher_result["canonical_run_submitted"] is False
    assert teacher_result["input_dispatched"] is False
    assert teacher_result["runner_invoked"] is False


def test_oc8_shell_and_mt5_source_use_one_lwx_facet_collector_without_local_facet_loops() -> None:
    shell_source = (
        ROOT / "automation_studio" / "koyori_desktop_shell_controller.py"
    ).read_text(encoding="utf-8")
    mt5_source = (
        ROOT / "automation_studio" / "guided_teaching_learning_progress.py"
    ).read_text(encoding="utf-8")
    lwx_source = (
        ROOT / "automation_studio" / "learning_workflow_projection.py"
    ).read_text(encoding="utf-8")

    shell_method = shell_source.split(
        "    def learning_workflow_projection(self)", 1
    )[1].split("    def prepare_learning_workflow_mechanical_step", 1)[0]
    mt5_workflow_region = mt5_source.split(
        "        candidate = _call_service(self._candidate_verification_provider)", 1
    )[1].split("        matching_subjects = [", 1)[0]

    assert "collect_learning_workflow_facets(" in shell_method
    assert "collect_learning_workflow_facets(" in mt5_workflow_region
    assert "calls = (" not in shell_method
    assert 'facets: dict[str, Any] = {' not in mt5_workflow_region
    assert "LEARNING_WORKFLOW_FACET_NAMES" in lwx_source
    assert "for name in LEARNING_WORKFLOW_FACET_NAMES:" in lwx_source
    assert "class LearningWorkflowFacetStore" not in lwx_source
    assert "class LearningWorkflowFacetScheduler" not in lwx_source


def test_oc8_living_checklist_has_one_active_or_one_sealed_state_after_oc7() -> None:
    checklist = (
        ROOT / "TEMP_KOYORI_ORGAN_MATURITY_COMPLETION_CHECKLIST.md"
    ).read_text(encoding="utf-8")
    active, ledger = checklist.split("# Completed Ledger", 1)

    assert "## OC7 — Human Demonstration Product Guidance" not in active
    assert ledger.count("OC7 Human Demonstration Product Guidance — SEALED") == 1

    active_count = active.count("## OC8 — LWX / MT5 Read Facet Consolidation")
    sealed_count = ledger.count("OC8 LWX / MT5 Read Facet Consolidation — SEALED")
    assert (active_count, sealed_count) in {(1, 0), (0, 1)}
