from __future__ import annotations

import ast
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

import pytest

from automation_studio.resident_ambient_grounding_review_bridge import (
    AMBIENT_GROUNDING_REVIEW_BRIDGE_CONTRACT,
    AMBIENT_GROUNDING_REVIEW_RECEIPT_SCHEMA,
    AMBIENT_SUPERVISED_SEMANTIC_GROUNDING_EVIDENCE_SCHEMA,
)
from automation_studio import supervised_typed_semantic_transition_proposal as hd9c
from automation_studio import supervised_semantic_state_predicate_proposal as hd9d
from tests.support.hd9_manual_semantic_fixture import manual_hd9c_projection
from automation_studio import supervised_semantic_state_pair_recurrence_evidence as hd9e


def _canonical_json(payload) -> bytes:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _digest(payload) -> str:
    return "sha256:" + sha256(_canonical_json(payload)).hexdigest()


def _ambient_receipt(
    *,
    subject: str,
    receipt_tag: str,
    before: str = "Inventory panel is closed.",
    after: str = "Inventory panel is visible.",
    label: str = "inventory_visibility_change",
    disposition: str = "grounded",
    ambiguous: bool = False,
):
    seed = sha256(receipt_tag.encode("utf-8")).hexdigest()
    evidence = {
        "schema": AMBIENT_SUPERVISED_SEMANTIC_GROUNDING_EVIDENCE_SCHEMA,
        "contract": AMBIENT_GROUNDING_REVIEW_BRIDGE_CONTRACT,
        "source_pattern_hash": "sha256:" + seed,
        "source_pattern_candidate_id": f"ambient.pattern.{subject}",
        "transition_support_signature_hash": "sha256:" + sha256(("support:" + receipt_tag).encode("utf-8")).hexdigest(),
        "application_scope": r"c:\games\semantic-demo.exe",
        "source_learning_session_ids": [
            f"ambient.{receipt_tag}.1",
            f"ambient.{receipt_tag}.2",
            f"ambient.{receipt_tag}.3",
        ],
        "source_learning_provenance_hashes": [
            "sha256:" + sha256((receipt_tag + ":1").encode()).hexdigest(),
            "sha256:" + sha256((receipt_tag + ":2").encode()).hexdigest(),
            "sha256:" + sha256((receipt_tag + ":3").encode()).hexdigest(),
        ],
        "review_disposition": disposition,
        "human_semantic_label": label if disposition == "grounded" else "",
        "human_transition_description": "The reviewed interface changes between the explicitly described states." if disposition == "grounded" else "",
        "human_before_state_description": before if disposition == "grounded" else "",
        "human_after_state_description": after if disposition == "grounded" else "",
        "human_notes": "Human wording only." if disposition == "grounded" else ("Not semantically useful." if disposition == "reject" else ""),
        "human_authored": True,
        "human_review_completed": True,
        "within_session_transition_identity_ambiguous": ambiguous,
        "within_session_transition_choice_performed": False,
        "ambient_pattern_rewritten_as_hd9a": False,
        "ambient_pattern_rewritten_as_human_demonstration": False,
        "semantic_grounding_verified": False,
        "human_claim_is_semantic_truth": False,
        "semantic_identity_inferred": False,
        "semantic_effect_inferred": False,
        "causal_attribution_claimed": False,
        "capability_candidate_formed": False,
        "registry_mutated": False,
        "blueprint_materialized": False,
        "runtime_plan_constructed": False,
        "runner_invoked": False,
        "capture_owned": False,
        "input_observed": False,
        "input_dispatched": False,
    }
    evidence["evidence_hash"] = _digest(evidence)
    receipt = {
        "schema": AMBIENT_GROUNDING_REVIEW_RECEIPT_SCHEMA,
        "contract": AMBIENT_GROUNDING_REVIEW_BRIDGE_CONTRACT,
        "request_id": f"ambient.review.{receipt_tag}",
        "review_source_kind": "ambient_stable_recurrence_pattern",
        "human_review_completed_at_ms": 100000 + int(seed[:6], 16),
        "ambient_semantic_grounding_evidence": evidence,
        "semantic_truth_claimed": False,
        "capability_candidate_formed": False,
        "runner_invoked": False,
        "input_dispatched": False,
    }
    receipt["receipt_hash"] = _digest(receipt)
    return receipt


def _hd9d_source(
    *,
    subject: str,
    receipt_tag: str,
    before: str = "Inventory panel is closed.",
    after: str = "Inventory panel is visible.",
    label: str = "inventory_visibility_change",
    disposition: str = "grounded",
    ambiguous: bool = False,
):
    hd9c_projection = manual_hd9c_projection(
        subject=subject,
        receipt_tag=receipt_tag,
        support_tag="generic",
        before=before,
        after=after,
        label=label,
        disposition=disposition,
        ambiguous=ambiguous,
    )
    return hd9d.project_supervised_semantic_state_predicate_proposals([hd9c_projection])


def test_three_distinct_grounded_subjects_form_one_exact_ordered_pair_recurrence_candidate() -> None:
    sources = [
        _hd9d_source(subject="a", receipt_tag="a"),
        _hd9d_source(subject="b", receipt_tag="b"),
        _hd9d_source(subject="c", receipt_tag="c"),
    ]
    projection = hd9e.project_supervised_semantic_state_pair_recurrence_evidence(sources)
    assert projection["semantic_state_pair_recurrence_candidate_count"] == 1
    candidate = projection["semantic_state_pair_recurrence_candidates"][0]
    assert candidate["distinct_grounded_source_subject_count"] == 3
    assert candidate["exact_ordered_pair_recurrence_observed"] is True
    assert candidate["semantic_precondition_verified"] is False
    assert candidate["semantic_effect_verified"] is False
    assert candidate["capability_candidate_formed"] is False


def test_only_two_independent_subjects_remain_insufficient_residual() -> None:
    projection = hd9e.project_supervised_semantic_state_pair_recurrence_evidence([
        _hd9d_source(subject="a", receipt_tag="a2"),
        _hd9d_source(subject="b", receipt_tag="b2"),
    ])
    assert projection["semantic_state_pair_recurrence_candidate_count"] == 0
    assert projection["insufficient_recurrence_residual_count"] == 1
    residual = projection["insufficient_recurrence_residuals"][0]
    assert residual["distinct_grounded_source_subject_count"] == 2
    assert residual["recurrence_candidate_formed"] is False


def test_repeated_occurrences_of_same_subject_cannot_fake_independence() -> None:
    projection = hd9e.project_supervised_semantic_state_pair_recurrence_evidence([
        _hd9d_source(subject="same", receipt_tag="same-a"),
        _hd9d_source(subject="same", receipt_tag="same-b"),
        _hd9d_source(subject="same", receipt_tag="same-c"),
    ])
    assert projection["semantic_state_pair_recurrence_candidate_count"] == 0
    residual = projection["insufficient_recurrence_residuals"][0]
    assert residual["distinct_grounded_source_subject_count"] == 1
    assert residual["source_pair_occurrence_count"] == 3
    assert residual["duplicate_grounded_subject_occurrence_count"] == 2
    assert projection["duplicate_occurrence_can_increase_independence"] is False


def test_same_human_label_with_different_state_pairs_never_merges() -> None:
    sources = [
        _hd9d_source(subject="a", receipt_tag="label-a", before="A0", after="A1", label="same_label"),
        _hd9d_source(subject="b", receipt_tag="label-b", before="B0", after="B1", label="same_label"),
        _hd9d_source(subject="c", receipt_tag="label-c", before="C0", after="C1", label="same_label"),
    ]
    projection = hd9e.project_supervised_semantic_state_pair_recurrence_evidence(sources)
    assert projection["semantic_state_pair_recurrence_candidate_count"] == 0
    assert projection["insufficient_recurrence_residual_count"] == 3
    assert projection["human_label_equality_used_for_grouping"] is False


def test_reverse_ordered_pair_is_not_same_recurrence_signature() -> None:
    sources = [
        _hd9d_source(subject="a", receipt_tag="rev-a", before="Closed", after="Open"),
        _hd9d_source(subject="b", receipt_tag="rev-b", before="Closed", after="Open"),
        _hd9d_source(subject="c", receipt_tag="rev-c", before="Open", after="Closed"),
    ]
    projection = hd9e.project_supervised_semantic_state_pair_recurrence_evidence(sources)
    assert projection["semantic_state_pair_recurrence_candidate_count"] == 0
    assert projection["insufficient_recurrence_residual_count"] == 2


def test_source_identity_ambiguity_is_preserved_without_hidden_choice() -> None:
    sources = [
        _hd9d_source(subject="a", receipt_tag="amb-a", ambiguous=True),
        _hd9d_source(subject="b", receipt_tag="amb-b"),
        _hd9d_source(subject="c", receipt_tag="amb-c"),
    ]
    projection = hd9e.project_supervised_semantic_state_pair_recurrence_evidence(sources)
    candidate = projection["semantic_state_pair_recurrence_candidates"][0]
    assert candidate["source_identity_ambiguity_present"] is True
    assert candidate["source_identity_choice_performed"] is False
    assert projection["source_identity_choice_performed"] is False


def test_rejected_grounding_propagates_as_residual_and_never_forms_recurrence() -> None:
    source = _hd9d_source(subject="reject", receipt_tag="reject", disposition="reject")
    assert source["semantic_state_pair_signature_proposal_count"] == 0
    projection = hd9e.project_supervised_semantic_state_pair_recurrence_evidence([source])
    assert projection["source_state_pair_occurrence_count"] == 0
    assert projection["semantic_state_pair_recurrence_candidate_count"] == 0
    assert projection["propagated_hd9d_residual_count"] == 1
    assert projection["propagated_hd9d_residuals"][0]["recurrence_candidate_formed"] is False


def test_duplicate_exact_hd9d_source_is_rejected_instead_of_double_counted() -> None:
    source = _hd9d_source(subject="dup", receipt_tag="dup")
    with pytest.raises(hd9e.SupervisedSemanticStatePairRecurrenceEvidenceError, match="HD9E_DUPLICATE_HD9D_SOURCE_HASH"):
        hd9e.project_supervised_semantic_state_pair_recurrence_evidence([source, source])


def test_hd9d_source_tamper_fails_closed_through_upstream_validator() -> None:
    source = _hd9d_source(subject="tamper", receipt_tag="tamper")
    tampered = deepcopy(source)
    tampered["semantic_state_pair_signature_proposals"][0]["semantic_effect_inferred"] = True
    with pytest.raises(Exception):
        hd9e.project_supervised_semantic_state_pair_recurrence_evidence([tampered])


def test_projection_is_deterministic_across_source_order_and_validator_recomputes() -> None:
    sources = [
        _hd9d_source(subject="a", receipt_tag="det-a"),
        _hd9d_source(subject="b", receipt_tag="det-b"),
        _hd9d_source(subject="c", receipt_tag="det-c"),
    ]
    forward = hd9e.project_supervised_semantic_state_pair_recurrence_evidence(sources)
    reverse = hd9e.project_supervised_semantic_state_pair_recurrence_evidence(list(reversed(sources)))
    assert forward == reverse
    assert hd9e.validate_supervised_semantic_state_pair_recurrence_evidence(forward) == forward
    tampered = deepcopy(forward)
    tampered["semantic_state_pair_recurrence_candidates"][0]["semantic_effect_verified"] = True
    with pytest.raises(hd9e.SupervisedSemanticStatePairRecurrenceEvidenceError, match="HD9E_PROJECTION_RECOMPUTE_MISMATCH"):
        hd9e.validate_supervised_semantic_state_pair_recurrence_evidence(tampered)


def test_exact_pair_recurrence_keeps_human_literals_as_context_not_semantic_truth() -> None:
    projection = hd9e.project_supervised_semantic_state_pair_recurrence_evidence([
        _hd9d_source(subject="a", receipt_tag="literal-a"),
        _hd9d_source(subject="b", receipt_tag="literal-b"),
        _hd9d_source(subject="c", receipt_tag="literal-c"),
    ])
    candidate = projection["semantic_state_pair_recurrence_candidates"][0]
    assert candidate["before_state_normalized_human_literal"] == "Inventory panel is closed."
    assert candidate["after_state_normalized_human_literal"] == "Inventory panel is visible."
    assert candidate["exact_textual_identity_is_semantic_identity_truth"] is False
    assert candidate["ordered_pair_signature_is_semantic_identity_truth"] is False


def test_cli_accepts_committed_hd9d_reports_and_forms_recurrence(tmp_path: Path) -> None:
    reports = []
    for tag in ("a", "b", "c"):
        source = _hd9d_source(subject=tag, receipt_tag=f"cli-{tag}")
        path = tmp_path / f"hd9d_{tag}.json"
        path.write_text(json.dumps({"ok": True, "projection": source}, ensure_ascii=False), encoding="utf-8")
        reports.append(path)
    cmd = [
        sys.executable,
        "tools/hd9e_supervised_semantic_state_pair_recurrence_evidence.py",
        "--project-root",
        str(tmp_path),
    ]
    for path in reports:
        cmd.extend(["--report", str(path)])
    result = subprocess.run(
        cmd,
        cwd=Path(__file__).resolve().parents[1],
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "recurrence_candidates=1" in result.stdout
    latest = tmp_path / "runs" / "latest" / "hd9e_supervised_semantic_state_pair_recurrence_evidence" / "latest_report.json"
    assert latest.is_file()


def test_architecture_guard_has_no_runtime_capture_input_registry_or_model_authority_imports() -> None:
    root = Path(__file__).resolve().parents[1]
    source = (root / "automation_studio" / "supervised_semantic_state_pair_recurrence_evidence.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported_modules = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_modules.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported_modules.append(node.module)
    forbidden = (
        "automation_studio.runtime_plan.runner",
        "automation_studio.learned_capability_registry",
        "automation_studio.capture_backend",
        "automation_studio.input_dispatch",
        "pyautogui",
        "pynput",
        "ollama",
        "openai",
    )
    assert all(not any(module == token or module.startswith(token + ".") for token in forbidden) for module in imported_modules)
