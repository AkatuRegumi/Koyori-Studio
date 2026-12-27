from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

import pytest

from automation_studio.koyori_desktop_shell import _grounding_review_candidates, _grounding_review_submission_fields
from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
from automation_studio.resident_local_control import (
    CONTROL_GROUNDING_REVIEW_PENDING,
    CONTROL_GROUNDING_REVIEW_SUBMIT,
    CONTROL_LEARNED_CAPABILITY_CANDIDATE_STATUS,
)


PROJECT_ROOT = Path(__file__).resolve().parents[1]


class FakeClient:
    def __init__(self, responses: list[dict[str, Any]]) -> None:
        self.responses = list(responses)
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def request(self, operation: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        self.calls.append((operation, dict(payload or {})))
        if not self.responses:
            raise AssertionError(f"unexpected request: {operation}")
        return self.responses.pop(0)


def _ok(result: dict[str, Any]) -> dict[str, Any]:
    return {"ok": True, "reason": "CONTROL_OK", "result": result}


def _controller(tmp_path: Path, client: FakeClient, monkeypatch: pytest.MonkeyPatch) -> KoyoriDesktopShellController:
    controller = KoyoriDesktopShellController(project_root=PROJECT_ROOT, state_dir=tmp_path / "resident_state")
    monkeypatch.setattr(controller, "_client", lambda: client)
    return controller


def test_grounding_review_queue_uses_existing_typed_product_ingress(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = FakeClient([_ok({"pending_request_count": 1, "pending_requests": []})])
    controller = _controller(tmp_path, client, monkeypatch)
    result = controller.grounding_review_pending(limit=12)
    assert result["pending_request_count"] == 1
    assert client.calls == [(CONTROL_GROUNDING_REVIEW_PENDING, {"limit": 12})]


def test_grounding_review_submit_preserves_explicit_human_fields_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = FakeClient([_ok({"state": "COMPLETED"})])
    controller = _controller(tmp_path, client, monkeypatch)
    result = controller.submit_grounding_review(
        request_id="review.1",
        stable_recurrence_core_candidate_id="core.1",
        review_disposition="grounded",
        human_semantic_label="open_panel",
        human_transition_description="open the panel",
        human_before_state_description="panel closed",
        human_after_state_description="panel open",
        human_notes="explicit human review",
    )
    assert result["state"] == "COMPLETED"
    assert client.calls == [
        (
            CONTROL_GROUNDING_REVIEW_SUBMIT,
            {
                "request_id": "review.1",
                "stable_recurrence_core_candidate_id": "core.1",
                "review_disposition": "grounded",
                "human_semantic_label": "open_panel",
                "human_transition_description": "open the panel",
                "human_before_state_description": "panel closed",
                "human_after_state_description": "panel open",
                "human_notes": "explicit human review",
            },
        )
    ]


def test_grounding_review_submit_rejects_unknown_disposition_before_control(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = FakeClient([])
    controller = _controller(tmp_path, client, monkeypatch)
    with pytest.raises(ValueError, match="KOYORI_GROUNDING_REVIEW_DISPOSITION_INVALID"):
        controller.submit_grounding_review(
            request_id="review.2",
            stable_recurrence_core_candidate_id="core.2",
            review_disposition="auto_accept",
        )
    assert client.calls == []


def test_candidate_status_is_readonly_observation_of_existing_hd12a_lifecycle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = FakeClient([_ok({"candidate_source_count": 3})])
    controller = _controller(tmp_path, client, monkeypatch)
    result = controller.learned_candidate_status()
    assert result["candidate_source_count"] == 3
    assert client.calls == [(CONTROL_LEARNED_CAPABILITY_CANDIDATE_STATUS, {})]




def test_grounding_review_ui_normalizer_accepts_direct_ambient_gr2_request_shape() -> None:
    pending = {
        "pending_requests": [
            {
                "request_id": "gr2.ambient.request.abc",
                "review_source_kind": "ambient_stable_recurrence_pattern",
                "review_subject_id": "ls4.ambient.pattern.abc",
                "source_pattern_hash": "sha256:" + "a" * 64,
                "source_pattern_candidate_id": "ls4.ambient.pattern.abc",
                "state": "PENDING_REVIEW",
                "review_disposition": "item_pending",
                "created_at_ms": 200,
                "review_context": {
                    "transition_support_signature_hash": "sha256:" + "b" * 64,
                    "distinct_learning_session_count": 3,
                    "source_learning_session_ids": ["s1", "s2", "s3"],
                },
            }
        ]
    }
    candidates = _grounding_review_candidates(pending)
    assert len(candidates) == 1
    assert candidates[0]["request_id"] == "gr2.ambient.request.abc"
    assert candidates[0]["subject_id"] == "ls4.ambient.pattern.abc"
    assert candidates[0]["source_label"] == "Ambient LS4"
    assert candidates[0]["context"]["review_context"]["source_learning_session_ids"] == ["s1", "s2", "s3"]


def test_grounding_review_ui_normalizer_keeps_manual_gr1_and_defaults_newest_first() -> None:
    pending = {
        "pending_requests": [
            {
                "request_id": "manual.older",
                "created_at_ms": 100,
                "review_items": [
                    {
                        "stable_recurrence_core_candidate_id": "core.older",
                        "review_disposition": "item_pending",
                        "transition_support_signature_hash": "sha256:" + "1" * 64,
                        "review_context": {"kind": "manual"},
                    }
                ],
            },
            {
                "request_id": "gr2.ambient.request.new",
                "review_source_kind": "ambient_stable_recurrence_pattern",
                "review_subject_id": "ls4.ambient.pattern.new",
                "state": "PENDING_REVIEW",
                "review_disposition": "item_pending",
                "created_at_ms": 200,
                "review_context": {"transition_support_signature_hash": "sha256:" + "2" * 64},
            },
        ]
    }
    candidates = _grounding_review_candidates(pending)
    assert [item["request_id"] for item in candidates] == ["gr2.ambient.request.new", "manual.older"]
    assert candidates[1]["source_label"] == "Human Demonstration GR1"


def test_shell_c_ui_is_a_generic_grounding_review_surface_not_exam_specific() -> None:
    path = PROJECT_ROOT / "automation_studio" / "koyori_desktop_shell.py"
    source = path.read_text(encoding="utf-8")
    ast.parse(source)
    assert "学习审核" in source
    assert "示教与旁观学习的待审核记录" in source
    assert "Ambient LS4" in source
    assert "review_subject_id" in source
    assert "request_picker" in source
    assert "确认动作含义" in source
    assert "稍后处理" in source
    assert "拒绝并注明原因" in source
    assert "review_context" in source
    assert "Koyori Human Demonstration Graduation Target" not in source
    assert "open_panel" in source  # placeholder/example only, never branch identity
    assert "candidate-status" not in source


def test_shell_c_controller_has_no_execution_core_authority_imports() -> None:
    path = PROJECT_ROOT / "automation_studio" / "koyori_desktop_shell_controller.py"
    source = path.read_text(encoding="utf-8")
    ast.parse(source)
    forbidden = (
        "runtime_plan.runner",
        "CanonicalApplicationRunService",
        "InputOwnership",
        "capture_service",
        "CaptureService",
        "LearnedCapabilityRegistryRepository",
        "ollama",
        "model_provider",
    )
    for token in forbidden:
        assert token not in source


def test_grounding_review_submit_uses_bounded_authoritative_mutation_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = FakeClient([_ok({"state": "COMPLETED"})])
    client.timeout_s = 0.35  # type: ignore[attr-defined]
    controller = KoyoriDesktopShellController(
        project_root=PROJECT_ROOT,
        state_dir=tmp_path / "resident_state",
        control_timeout_s=0.35,
        authoritative_control_timeout_s=8.0,
    )
    monkeypatch.setattr(controller, "_client", lambda: client)
    controller.submit_grounding_review(
        request_id="gr2.ambient.request.current",
        stable_recurrence_core_candidate_id="ls4.ambient.pattern.current",
        review_disposition="grounded",
        human_semantic_label="activate_ambient_lamp",
        human_transition_description="inactive to active",
    )
    assert client.timeout_s == 8.0  # type: ignore[attr-defined]
    assert controller.control_timeout_s == 0.35


def test_grounding_review_reject_discards_stale_semantic_fields_and_requires_notes() -> None:
    fields = _grounding_review_submission_fields(
        "reject",
        semantic_label="stale_grounded_label",
        transition_description="stale transition",
        before_description="false",
        after_description="true",
        notes="not meaningful",
    )
    assert fields == {
        "human_semantic_label": "",
        "human_transition_description": "",
        "human_before_state_description": "",
        "human_after_state_description": "",
        "human_notes": "not meaningful",
    }
    with pytest.raises(ValueError, match="KOYORI_GROUNDING_REVIEW_REJECT_NOTES_REQUIRED"):
        _grounding_review_submission_fields("reject", semantic_label="stale", notes="")


def test_grounding_review_defer_discards_all_stale_human_text() -> None:
    fields = _grounding_review_submission_fields(
        "defer",
        semantic_label="stale",
        transition_description="stale",
        before_description="stale",
        after_description="stale",
        notes="stale",
    )
    assert set(fields.values()) == {""}
