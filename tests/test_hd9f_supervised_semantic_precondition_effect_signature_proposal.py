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
from automation_studio import supervised_semantic_precondition_effect_signature_proposal as hd9f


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


def _hd9e_recurrence(
    *,
    prefix: str = "core",
    before: str = "Inventory panel is closed.",
    after: str = "Inventory panel is visible.",
    labels: tuple[str, str, str] = ("inventory_visibility_change",) * 3,
    ambiguous_index: int | None = None,
):
    sources = []
    for index, tag in enumerate(("a", "b", "c")):
        sources.append(_hd9d_source(
            subject=f"{prefix}-{tag}",
            receipt_tag=f"{prefix}-{tag}",
            before=before,
            after=after,
            label=labels[index],
            ambiguous=index == ambiguous_index,
        ))
    return hd9e.project_supervised_semantic_state_pair_recurrence_evidence(sources)


def test_recurrent_non_identity_pair_forms_candidate_precondition_and_post_effect_roles() -> None:
    source = _hd9e_recurrence()
    projection = hd9f.project_supervised_semantic_precondition_effect_signature_proposals([source])
    assert projection["semantic_precondition_effect_signature_proposal_count"] == 1
    proposal = projection["semantic_precondition_effect_signature_proposals"][0]
    assert proposal["candidate_precondition_role_proposed"] is True
    assert proposal["candidate_post_effect_role_proposed"] is True
    assert proposal["candidate_precondition_normalized_human_literal"] == "Inventory panel is closed."
    assert proposal["candidate_post_effect_normalized_human_literal"] == "Inventory panel is visible."
    assert proposal["semantic_precondition_verified"] is False
    assert proposal["semantic_effect_verified"] is False
    assert proposal["capability_candidate_formed"] is False


def test_identity_recurrent_pair_is_residual_not_effect_proposal() -> None:
    source = _hd9e_recurrence(prefix="identity", before="Inventory panel is visible.", after="Inventory panel is visible.")
    assert source["semantic_state_pair_recurrence_candidate_count"] == 1
    projection = hd9f.project_supervised_semantic_precondition_effect_signature_proposals([source])
    assert projection["semantic_precondition_effect_signature_proposal_count"] == 0
    assert projection["semantic_precondition_effect_signature_residual_count"] == 1
    residual = projection["semantic_precondition_effect_signature_residuals"][0]
    assert residual["residual_kind"] == "recurrent_identity_state_pair_has_no_observed_state_delta"
    assert residual["precondition_effect_role_proposal_formed"] is False
    assert projection["recurrent_identity_pairs_promoted_as_effects"] is False


def test_before_state_is_candidate_precondition_not_verified_necessary_or_sufficient() -> None:
    proposal = hd9f.project_supervised_semantic_precondition_effect_signature_proposals([_hd9e_recurrence(prefix="pre")])[
        "semantic_precondition_effect_signature_proposals"
    ][0]
    assert proposal["observed_before_state_is_verified_precondition"] is False
    assert proposal["observed_before_state_necessity_verified"] is False
    assert proposal["observed_before_state_sufficiency_verified"] is False


def test_after_state_is_candidate_post_effect_not_verified_causal_effect() -> None:
    proposal = hd9f.project_supervised_semantic_precondition_effect_signature_proposals([_hd9e_recurrence(prefix="post")])[
        "semantic_precondition_effect_signature_proposals"
    ][0]
    assert proposal["observed_after_state_is_verified_effect"] is False
    assert proposal["observed_after_state_causality_verified"] is False
    assert proposal["causal_attribution_claimed"] is False


def test_different_human_labels_for_same_recurrent_pair_are_preserved_without_canonical_label_choice() -> None:
    source = _hd9e_recurrence(prefix="labels", labels=("open_inventory", "show_inventory", "inventory_visible"))
    proposal = hd9f.project_supervised_semantic_precondition_effect_signature_proposals([source])[
        "semantic_precondition_effect_signature_proposals"
    ][0]
    assert proposal["human_semantic_labels"] == ["inventory_visible", "open_inventory", "show_inventory"]
    assert proposal["human_label_consensus_present"] is False
    assert proposal["human_label_used_for_role_signature"] is False
    assert "canonical_semantic_label" not in proposal


def test_source_identity_ambiguity_is_preserved_without_hidden_choice() -> None:
    source = _hd9e_recurrence(prefix="amb", ambiguous_index=1)
    proposal = hd9f.project_supervised_semantic_precondition_effect_signature_proposals([source])[
        "semantic_precondition_effect_signature_proposals"
    ][0]
    assert proposal["source_identity_ambiguity_present"] is True
    assert proposal["source_identity_choice_performed"] is False
    assert hd9f.project_supervised_semantic_precondition_effect_signature_proposals([source])["source_identity_choice_performed"] is False


def test_insufficient_hd9e_recurrence_propagates_and_never_forms_roles() -> None:
    hd9d_sources = [
        _hd9d_source(subject="ins-a", receipt_tag="ins-a"),
        _hd9d_source(subject="ins-b", receipt_tag="ins-b"),
    ]
    source = hd9e.project_supervised_semantic_state_pair_recurrence_evidence(hd9d_sources)
    assert source["semantic_state_pair_recurrence_candidate_count"] == 0
    projection = hd9f.project_supervised_semantic_precondition_effect_signature_proposals([source])
    assert projection["semantic_precondition_effect_signature_proposal_count"] == 0
    assert projection["semantic_precondition_effect_signature_residual_count"] == 1
    assert projection["semantic_precondition_effect_signature_residuals"][0]["residual_kind"] == "insufficient_exact_state_pair_recurrence"


def test_rejected_grounding_residual_propagates_without_reviving_semantics() -> None:
    hd9d_source = _hd9d_source(subject="reject", receipt_tag="reject-hd9f", disposition="reject")
    source = hd9e.project_supervised_semantic_state_pair_recurrence_evidence([hd9d_source])
    projection = hd9f.project_supervised_semantic_precondition_effect_signature_proposals([source])
    assert projection["semantic_precondition_effect_signature_proposal_count"] == 0
    assert projection["semantic_precondition_effect_signature_residual_count"] == 1
    residual = projection["semantic_precondition_effect_signature_residuals"][0]
    assert residual["residual_kind"] == "propagated_hd9e_upstream_non_pair_residual"
    assert residual["capability_candidate_formed"] is False


def test_role_signature_is_directional() -> None:
    forward = hd9f.project_supervised_semantic_precondition_effect_signature_proposals([
        _hd9e_recurrence(prefix="fwd", before="Closed", after="Open")
    ])["semantic_precondition_effect_signature_proposals"][0]
    reverse = hd9f.project_supervised_semantic_precondition_effect_signature_proposals([
        _hd9e_recurrence(prefix="rev", before="Open", after="Closed")
    ])["semantic_precondition_effect_signature_proposals"][0]
    assert forward["semantic_precondition_effect_signature_hash"] != reverse["semantic_precondition_effect_signature_hash"]


def test_no_natural_language_delta_add_delete_negation_or_cleanup_inference() -> None:
    projection = hd9f.project_supervised_semantic_precondition_effect_signature_proposals([
        _hd9e_recurrence(prefix="noinfer", before="Inventory is not visible.", after="Inventory is visible.")
    ])
    proposal = projection["semantic_precondition_effect_signature_proposals"][0]
    assert proposal["transition_delta_inferred"] is False
    assert proposal["predicate_add_delete_inferred"] is False
    assert proposal["negation_relationship_inferred"] is False
    assert proposal["cleanup_semantics_inferred"] is False
    assert projection["natural_language_semantic_parsing_performed"] is False


def test_duplicate_exact_hd9e_source_is_rejected() -> None:
    source = _hd9e_recurrence(prefix="dup")
    with pytest.raises(hd9f.SupervisedSemanticPreconditionEffectSignatureProposalError, match="HD9F_DUPLICATE_HD9E_SOURCE_HASH"):
        hd9f.project_supervised_semantic_precondition_effect_signature_proposals([source, source])


def test_hd9e_source_tamper_fails_closed_through_upstream_validator() -> None:
    source = _hd9e_recurrence(prefix="tamper")
    tampered = deepcopy(source)
    tampered["semantic_state_pair_recurrence_candidates"][0]["semantic_effect_verified"] = True
    with pytest.raises(Exception):
        hd9f.project_supervised_semantic_precondition_effect_signature_proposals([tampered])


def test_projection_is_deterministic_and_validator_recomputes() -> None:
    source_a = _hd9e_recurrence(prefix="det-a", before="A", after="B")
    source_b = _hd9e_recurrence(prefix="det-b", before="C", after="D")
    forward = hd9f.project_supervised_semantic_precondition_effect_signature_proposals([source_a, source_b])
    reverse = hd9f.project_supervised_semantic_precondition_effect_signature_proposals([source_b, source_a])
    assert forward == reverse
    assert hd9f.validate_supervised_semantic_precondition_effect_signature_proposals(forward) == forward
    tampered = deepcopy(forward)
    tampered["semantic_precondition_effect_signature_proposals"][0]["semantic_effect_verified"] = True
    with pytest.raises(hd9f.SupervisedSemanticPreconditionEffectSignatureProposalError, match="HD9F_PROJECTION_RECOMPUTE_MISMATCH"):
        hd9f.validate_supervised_semantic_precondition_effect_signature_proposals(tampered)


def test_cli_accepts_committed_hd9e_report_and_forms_role_proposal(tmp_path: Path) -> None:
    source = _hd9e_recurrence(prefix="cli")
    report_path = tmp_path / "hd9e.json"
    report_path.write_text(json.dumps({"ok": True, "projection": source}, ensure_ascii=False), encoding="utf-8")
    result = subprocess.run(
        [
            sys.executable,
            "tools/hd9f_supervised_semantic_precondition_effect_signature_proposal.py",
            "--project-root",
            str(tmp_path),
            "--report",
            str(report_path),
        ],
        cwd=Path(__file__).resolve().parents[1],
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "role_proposals=1" in result.stdout
    latest = tmp_path / "runs" / "latest" / "hd9f_supervised_semantic_precondition_effect_signature_proposal" / "latest_report.json"
    assert latest.is_file()


def test_architecture_guard_has_no_runtime_capture_input_registry_or_model_authority_imports() -> None:
    root = Path(__file__).resolve().parents[1]
    source = (root / "automation_studio" / "supervised_semantic_precondition_effect_signature_proposal.py").read_text(encoding="utf-8")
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
