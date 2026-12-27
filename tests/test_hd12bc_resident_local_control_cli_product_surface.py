from __future__ import annotations

import json
from pathlib import Path

import automation_studio.resident_local_control_cli as cli
from automation_studio.resident_local_control import (
    CONTROL_LEARNED_CAPABILITY_ADMISSION_SUBMIT,
    CONTROL_LEARNED_CAPABILITY_CANDIDATE_GROUNDING_SUBMIT,
    CONTROL_LEARNED_CAPABILITY_CANDIDATE_PENDING_GROUNDING,
    CONTROL_LEARNED_CAPABILITY_CANDIDATE_REVIEW_SUBMIT,
    CONTROL_LEARNED_CAPABILITY_CANDIDATE_VERIFICATION_ARM,
    CONTROL_LEARNED_CAPABILITY_PENDING_ADMISSION,
)


class _FakeClient:
    calls: list[tuple[str, dict]] = []

    def __init__(self, _state_dir: Path, *, timeout_s: float = 5.0) -> None:
        self.timeout_s = timeout_s

    def request(self, operation: str, payload: dict | None = None):
        data = dict(payload or {})
        self.calls.append((operation, data))
        return {"ok": True, "result": {"operation": operation, "payload": data}}


def _run(monkeypatch, argv: list[str]) -> tuple[str, dict]:
    _FakeClient.calls = []
    monkeypatch.setattr(cli, "ResidentLocalControlClient", _FakeClient)
    assert cli.main(argv) == 0
    assert len(_FakeClient.calls) == 1
    return _FakeClient.calls[0]


def test_candidate_pending_and_grounding_are_exposed_through_normal_resident_cli(monkeypatch) -> None:
    op, payload = _run(monkeypatch, ["candidate-pending", "--source-set-hash", "sha256:abc"])
    assert op == CONTROL_LEARNED_CAPABILITY_CANDIDATE_PENDING_GROUNDING
    assert payload == {"source_set_hash": "sha256:abc"}

    resolutions = {"stable_capability_identity_assignment": {"capability_id": "capability.open_panel"}}
    op, payload = _run(
        monkeypatch,
        [
            "candidate-ground",
            "sha256:abc",
            "assessment.1",
            "candidate.1",
            "--evidence-ref",
            "human:grounding",
            "--resolutions-json",
            json.dumps(resolutions),
        ],
    )
    assert op == CONTROL_LEARNED_CAPABILITY_CANDIDATE_GROUNDING_SUBMIT
    assert payload["source_set_hash"] == "sha256:abc"
    assert payload["source_capability_candidate_admission_assessment_id"] == "assessment.1"
    assert payload["source_capability_candidate_proposal_id"] == "candidate.1"
    assert payload["authority_kind"] == "explicit_human_authoring"
    assert payload["evidence_refs"] == ["human:grounding"]
    assert payload["resolutions"] == resolutions


def test_candidate_review_and_verification_arm_are_exposed_without_execution_authority(monkeypatch) -> None:
    reviews = {"capability_boundary_verification": {"decision": "verified_semantic_boundary"}}
    op, payload = _run(
        monkeypatch,
        [
            "candidate-review",
            "sha256:abc",
            "resolution.1",
            "--evidence-ref",
            "human:review",
            "--reviews-json",
            json.dumps(reviews),
        ],
    )
    assert op == CONTROL_LEARNED_CAPABILITY_CANDIDATE_REVIEW_SUBMIT
    assert payload["source_capability_candidate_grounding_resolution_id"] == "resolution.1"
    assert payload["authority_kind"] == "explicit_human_review"
    assert payload["reviews"] == reviews

    op, payload = _run(
        monkeypatch,
        ["candidate-verification-arm", "sha256:abc", "resolution.1", "project.blueprint_v2.json"],
    )
    assert op == CONTROL_LEARNED_CAPABILITY_CANDIDATE_VERIFICATION_ARM
    assert payload["blueprint_path"] == "project.blueprint_v2.json"
    assert "run" not in payload
    assert "runtime_plan" not in payload


def test_admission_pending_and_explicit_admission_are_exposed_through_same_normal_cli(monkeypatch) -> None:
    op, payload = _run(monkeypatch, ["admission-pending"])
    assert op == CONTROL_LEARNED_CAPABILITY_PENDING_ADMISSION
    assert payload == {}

    op, payload = _run(
        monkeypatch,
        [
            "admission-submit",
            "sha256:abc",
            "sha256:def",
            "binding.1",
            "approve",
            "--evidence-ref",
            "human:admission",
            "--note",
            "explicit graduation review",
        ],
    )
    assert op == CONTROL_LEARNED_CAPABILITY_ADMISSION_SUBMIT
    assert payload["decision"] == "approve"
    assert payload["authority_kind"] == "explicit_human_approval"
    assert payload["evidence_refs"] == ["human:admission"]
    assert payload["note"] == "explicit graduation review"
