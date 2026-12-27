from __future__ import annotations

from copy import deepcopy
import ast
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
from tests.support.hd9_manual_semantic_fixture import manual_hd9b_projection


def _canonical_json(payload) -> bytes:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _digest(payload) -> str:
    return "sha256:" + sha256(_canonical_json(payload)).hexdigest()


def _ambient_receipt(
    *,
    suffix: str,
    before: str,
    after: str,
    label: str = "inventory_visibility_change",
    transition: str = "The application changes from one reviewed state to another.",
    disposition: str = "grounded",
    ambiguous: bool = False,
):
    token = sha256(suffix.encode("utf-8")).hexdigest()
    token2 = sha256((suffix + ":sig").encode("utf-8")).hexdigest()
    evidence = {
        "schema": AMBIENT_SUPERVISED_SEMANTIC_GROUNDING_EVIDENCE_SCHEMA,
        "contract": AMBIENT_GROUNDING_REVIEW_BRIDGE_CONTRACT,
        "source_pattern_hash": "sha256:" + token,
        "source_pattern_candidate_id": f"ambient.pattern.{suffix}",
        "transition_support_signature_hash": "sha256:" + token2,
        "application_scope": r"c:\games\hd9d-demo.exe",
        "source_learning_session_ids": [f"ambient.{suffix}.1", f"ambient.{suffix}.2", f"ambient.{suffix}.3"],
        "source_learning_provenance_hashes": [
            "sha256:" + sha256((suffix + ":p1").encode()).hexdigest(),
            "sha256:" + sha256((suffix + ":p2").encode()).hexdigest(),
            "sha256:" + sha256((suffix + ":p3").encode()).hexdigest(),
        ],
        "review_disposition": disposition,
        "human_semantic_label": label if disposition == "grounded" else "",
        "human_transition_description": transition if disposition == "grounded" else "",
        "human_before_state_description": before if disposition == "grounded" else "",
        "human_after_state_description": after if disposition == "grounded" else "",
        "human_notes": "Explicit human interpretation only." if disposition == "grounded" else ("Not semantically useful." if disposition == "reject" else ""),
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
        "request_id": f"ambient.review.{suffix}",
        "review_source_kind": "ambient_stable_recurrence_pattern",
        "human_review_completed_at_ms": 123456,
        "ambient_semantic_grounding_evidence": evidence,
        "semantic_truth_claimed": False,
        "capability_candidate_formed": False,
        "runner_invoked": False,
        "input_dispatched": False,
    }
    receipt["receipt_hash"] = _digest(receipt)
    return receipt


def _hd9c_projection(*receipts) -> dict:
    # Generic HD9D cardinality tests need one grounded subject per source.
    # Ambient GR2 now correctly expands one reviewed recurrence into three
    # independent session subjects, so use the real manual HD9B path here.
    manual_sources = []
    for index, receipt in enumerate(receipts):
        evidence = receipt["ambient_semantic_grounding_evidence"]
        manual_sources.append(manual_hd9b_projection(
            subject=f"generic-{index}",
            receipt_tag=str(receipt["request_id"]),
            before=str(evidence["human_before_state_description"]),
            after=str(evidence["human_after_state_description"]),
            label=str(evidence["human_semantic_label"] or "inventory_visibility_change"),
            disposition=str(evidence["review_disposition"]),
            ambiguous=bool(evidence["within_session_transition_identity_ambiguous"]),
        ))
    return hd9c.project_supervised_typed_semantic_transition_proposals(
        manual_hd9b_projections=manual_sources
    )


def test_one_typed_transition_becomes_two_opaque_predicates_and_one_ordered_pair() -> None:
    source = _hd9c_projection(_ambient_receipt(suffix="one", before="Inventory panel is closed.", after="Inventory panel is visible."))
    projection = hd9d.project_supervised_semantic_state_predicate_proposals([source])
    assert projection["semantic_state_predicate_proposal_count"] == 2
    assert projection["semantic_state_pair_signature_proposal_count"] == 1
    pair = projection["semantic_state_pair_signature_proposals"][0]
    assert pair["before_state_predicate_proposal_id"] != pair["after_state_predicate_proposal_id"]
    assert pair["machine_comparable_state_pair_formed"] is True
    assert pair["ordered_pair_signature_is_semantic_identity_truth"] is False
    assert projection["natural_language_semantic_parsing_performed"] is False
    assert projection["capability_candidate_formed"] is False


def test_exact_normalized_text_deduplicates_syntactically_across_sources_without_semantic_truth() -> None:
    first = _hd9c_projection(_ambient_receipt(suffix="a", before="Inventory panel is closed.", after="Inventory panel is visible."))
    second = _hd9c_projection(_ambient_receipt(suffix="b", before="Inventory panel is closed.", after="Inventory panel is visible."))
    projection = hd9d.project_supervised_semantic_state_predicate_proposals([first, second])
    assert projection["semantic_state_predicate_proposal_count"] == 2
    assert projection["semantic_state_pair_signature_proposal_count"] == 2
    pairs = projection["semantic_state_pair_signature_proposals"]
    assert pairs[0]["ordered_state_pair_signature_hash"] == pairs[1]["ordered_state_pair_signature_hash"]
    assert projection["exact_ordered_pair_signature_repeat_count"] == 1
    assert projection["exact_textual_identity_is_semantic_identity_truth"] is False
    assert projection["cross_source_semantic_identity_merge_performed"] is False
    assert all(item["distinct_source_projection_count"] == 2 for item in projection["semantic_state_predicate_proposals"])


def test_unicode_and_edge_whitespace_normalization_is_textual_only() -> None:
    # U+00E9 and e + combining acute normalize to the same NFC text; internal
    # wording/punctuation is otherwise untouched.
    first = _hd9c_projection(_ambient_receipt(suffix="nfc-a", before="  Caf\u00e9 closed.\r\n", after="Ready."))
    second = _hd9c_projection(_ambient_receipt(suffix="nfc-b", before="Cafe\u0301 closed.", after="Ready."))
    projection = hd9d.project_supervised_semantic_state_predicate_proposals([first, second])
    assert projection["semantic_state_predicate_proposal_count"] == 2
    cafe = next(item for item in projection["semantic_state_predicate_proposals"] if "Caf" in item["normalized_human_state_literal"])
    assert cafe["normalized_human_state_literal"] == "Caf\u00e9 closed."
    assert len(cafe["source_surface_forms"]) == 2
    assert cafe["semantic_equivalence_inferred"] is False
    assert projection["textual_normalization_only"] is True


def test_ordered_pair_direction_is_preserved_and_reverse_transition_has_different_signature() -> None:
    forward = _hd9c_projection(_ambient_receipt(suffix="forward", before="Closed.", after="Open."))
    reverse = _hd9c_projection(_ambient_receipt(suffix="reverse", before="Open.", after="Closed."))
    projection = hd9d.project_supervised_semantic_state_predicate_proposals([forward, reverse])
    signatures = {item["ordered_state_pair_signature_hash"] for item in projection["semantic_state_pair_signature_proposals"]}
    assert len(signatures) == 2
    assert projection["semantic_state_predicate_proposal_count"] == 2


def test_same_human_label_with_different_state_pairs_is_not_merged() -> None:
    first = _hd9c_projection(_ambient_receipt(suffix="label-a", before="A0", after="A1", label="shared_label"))
    second = _hd9c_projection(_ambient_receipt(suffix="label-b", before="B0", after="B1", label="shared_label"))
    projection = hd9d.project_supervised_semantic_state_predicate_proposals([first, second])
    assert projection["semantic_state_pair_signature_proposal_count"] == 2
    assert len({item["ordered_state_pair_signature_hash"] for item in projection["semantic_state_pair_signature_proposals"]}) == 2
    assert projection["cross_source_semantic_identity_merge_performed"] is False


def test_source_identity_ambiguity_survives_predicate_shaping_without_hidden_choice() -> None:
    source = _hd9c_projection(_ambient_receipt(suffix="ambiguous", before="Before.", after="After.", ambiguous=True))
    projection = hd9d.project_supervised_semantic_state_predicate_proposals([source])
    pair = projection["semantic_state_pair_signature_proposals"][0]
    assert pair["source_identity_ambiguity_present"] is True
    assert pair["source_identity_choice_performed"] is False
    assert projection["source_identity_choice_performed"] is False


def test_hd9c_rejected_residual_is_propagated_and_cannot_create_predicates() -> None:
    source = _hd9c_projection(_ambient_receipt(suffix="reject", before="", after="", disposition="reject"))
    assert source["typed_semantic_transition_proposal_count"] == 0
    projection = hd9d.project_supervised_semantic_state_predicate_proposals([source])
    assert projection["semantic_state_predicate_proposal_count"] == 0
    assert projection["semantic_state_pair_signature_proposal_count"] == 0
    assert projection["propagated_hd9c_residual_count"] == 1
    assert projection["propagated_hd9c_residuals"][0]["predicate_proposal_formed"] is False


def test_duplicate_exact_hd9c_source_is_rejected_instead_of_double_counted() -> None:
    source = _hd9c_projection(_ambient_receipt(suffix="dup", before="Before.", after="After."))
    with pytest.raises(hd9d.SupervisedSemanticStatePredicateProposalError, match="HD9D_DUPLICATE_HD9C_SOURCE_HASH"):
        hd9d.project_supervised_semantic_state_predicate_proposals([source, source])


def test_hd9c_source_tamper_fails_closed_through_upstream_validator() -> None:
    source = _hd9c_projection(_ambient_receipt(suffix="tamper", before="Before.", after="After."))
    tampered = deepcopy(source)
    tampered["typed_semantic_transition_proposals"][0]["human_semantic_label"] = "tampered"
    with pytest.raises(Exception):
        hd9d.project_supervised_semantic_state_predicate_proposals([tampered])


def test_projection_is_deterministic_across_source_order_and_validator_recomputes() -> None:
    first = _hd9c_projection(_ambient_receipt(suffix="det-a", before="A", after="B"))
    second = _hd9c_projection(_ambient_receipt(suffix="det-b", before="C", after="D"))
    a = hd9d.project_supervised_semantic_state_predicate_proposals([first, second])
    b = hd9d.project_supervised_semantic_state_predicate_proposals([second, first])
    assert a == b
    assert hd9d.validate_supervised_semantic_state_predicate_proposals(a) == a
    tampered = deepcopy(a)
    tampered["semantic_state_pair_signature_proposals"][0]["semantic_transition_verified"] = True
    with pytest.raises(hd9d.SupervisedSemanticStatePredicateProposalError, match="HD9D_PROJECTION_RECOMPUTE_MISMATCH"):
        hd9d.validate_supervised_semantic_state_predicate_proposals(tampered)


def test_cli_accepts_committed_hd9c_harness_report(tmp_path: Path) -> None:
    source = _hd9c_projection(_ambient_receipt(suffix="cli", before="Closed", after="Visible"))
    harness = {"ok": True, "projection": source}
    source_path = tmp_path / "hd9c_report.json"
    source_path.write_text(json.dumps(harness, ensure_ascii=False), encoding="utf-8")
    result = subprocess.run(
        [
            sys.executable,
            "tools/hd9d_supervised_semantic_state_predicate_proposal.py",
            "--project-root",
            str(tmp_path),
            "--report",
            str(source_path),
        ],
        cwd=Path(__file__).resolve().parents[1],
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "predicates=2 state_pairs=1" in result.stdout
    latest = tmp_path / "runs" / "latest" / "hd9d_supervised_semantic_state_predicate_proposal" / "latest_report.json"
    assert latest.is_file()


def test_architecture_guard_has_no_runtime_capture_input_registry_or_model_authority_imports() -> None:
    root = Path(__file__).resolve().parents[1]
    source = (root / "automation_studio" / "supervised_semantic_state_predicate_proposal.py").read_text(encoding="utf-8")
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
    assert all(not any(module == token or module.startswith(token + ".") for module in imported_modules) for token in forbidden)
