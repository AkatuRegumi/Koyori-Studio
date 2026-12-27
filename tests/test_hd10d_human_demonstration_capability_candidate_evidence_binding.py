from __future__ import annotations

import ast
from copy import deepcopy
from hashlib import sha256
from pathlib import Path

import pytest

from automation_studio import human_demonstration_capability_candidate_evidence_binding as hd10d
from automation_studio import human_demonstration_capability_candidate_grounding_resolution as hd10c
from automation_studio.blueprint_v2 import load_blueprint_v2, project_uid
from automation_studio.canonical_product_run_service import (
    CANONICAL_PRODUCT_RUN_SERVICE_CONTRACT,
    CANONICAL_PRODUCT_RUN_SERVICE_SCHEMA,
    PRODUCT_RUN_COMPLETED,
)
from tests.test_hd10c_human_demonstration_capability_candidate_grounding_resolution import (
    _candidate,
    _hd10b,
    _packet,
)


ROOT = Path(__file__).resolve().parents[1]
BLUEPRINT = ROOT / "examples" / "p4a_project_capability_composition_v4322" / "text_echo.blueprint_v2.json"


def _file_sha(path: Path) -> str:
    return "sha256:" + sha256(path.read_bytes()).hexdigest()


def _port_payloads() -> tuple[list[dict], list[dict]]:
    project = load_blueprint_v2(BLUEPRINT)
    interface = project.blueprint_interface
    assert interface is not None
    ports = [
        {
            "port_id": port.interface_port_id,
            "direction": port.direction,
            "edge_kind": port.edge_kind,
            "port_type": port.port_type,
            "required": bool(port.required),
            "multiple": bool(port.multiple),
        }
        for port in interface.ports
    ]
    return (
        sorted([item for item in ports if item["direction"] == "input"], key=lambda x: x["port_id"]),
        sorted([item for item in ports if item["direction"] == "output"], key=lambda x: x["port_id"]),
    )


def _grounded_source(*, prefix: str = "hd10d", ambiguous_index: int | None = None) -> dict:
    hd10b_source = _hd10b(
        prefix=prefix,
        support_tags=("same", "same", "same"),
        ambiguous_index=ambiguous_index,
    )
    candidate = _candidate(hd10b_source)
    inputs, outputs = _port_payloads()
    resolutions = {
        "stable_capability_identity_assignment": {
            "capability_id": "capability.text_echo",
        },
        "intent_family_and_signature_grounding": {
            "intent_family": "open_panel",
            "intent_signature": {
                "goal_intent": "open_panel",
                "environment_contract_id": "env.test.panel",
            },
        },
        "typed_input_contract_grounding": {"ports": inputs},
        "typed_output_contract_grounding": {"ports": outputs},
        "canonical_precondition_semantic_mapping": {
            "source_state_predicate_proposal_id": candidate[
                "candidate_precondition_state_predicate_proposal_id"
            ],
            "predicate": {
                "scene_path": "ui.panel.open",
                "operator": "eq",
                "expected": False,
                "require_fresh": True,
            },
        },
        "canonical_effect_semantic_mapping": {
            "source_state_predicate_proposal_id": candidate[
                "candidate_post_effect_state_predicate_proposal_id"
            ],
            "effect": {
                "kind": "verified_scene_state_transition",
                "scene_path": "ui.panel.open",
                "operator": "eq",
                "expected": True,
            },
        },
        "applicability_contract_grounding": {
            "applicability": {
                "learning_scope_id": "scope.test",
                "environment_contract_id": "env.test.panel",
                "composition_family": "ui_interaction",
                "allowed_goal_intents": ["open_panel"],
                "allowed_side_effect_policies": ["OBSERVE"],
                "action_affordance": {"kind": "bounded_observation"},
            }
        },
        "verification_contract_grounding": {
            "verification": {
                "scene_path": "ui.panel.open",
                "operator": "eq",
                "expected": True,
                "require_fresh": True,
                "settle_seconds": 0.05,
            }
        },
        "side_effect_policy_grounding": {"side_effect_policy": "OBSERVE"},
    }
    grounding = _packet(hd10b_source, resolutions=resolutions)
    return hd10c.resolve_human_demonstration_capability_candidate_grounding(
        [hd10b_source], [grounding]
    )


def _resolution(source: dict) -> dict:
    return source["capability_candidate_grounding_resolutions"][0]


def _executable_ref() -> dict:
    project = load_blueprint_v2(BLUEPRINT)
    interface = project.blueprint_interface
    assert interface is not None
    export = next(item for item in project.project_capability_exports if item.capability_id == "capability.text_echo")
    return {
        "blueprint_sha256": _file_sha(BLUEPRINT),
        "project_uid": project_uid(project),
        "definition_document_id": interface.definition_document_id,
        "capability_export_id": export.capability_id,
        "capability_export_revision": export.capability_revision_or_hash,
        "interface_id": interface.interface_id,
        "interface_revision": interface.revision_or_hash,
        "relative_locator": str(BLUEPRINT.relative_to(ROOT)),
    }


def _receipt(run_id: str, *, blueprint_path: Path = BLUEPRINT, second_runner: bool = False) -> dict:
    from tests.ic5_fixtures import owned_run
    owner, outcome = owned_run(BLUEPRINT, run_id)
    receipt = owner.revalidate_terminal_evidence(run_id, expected_receipt=outcome.receipt)
    receipt.update(source_blueprint_path=str(blueprint_path.resolve()), second_runner=second_runner)
    return receipt


def _run(run_id: str, *, before: bool = False, after: bool = True, offset: int = 0) -> dict:
    return {
        "run_id": run_id,
        "canonical_receipt": {**_receipt(run_id), "run_started_monotonic": (1050 + offset) / 1000.0},
        "pre_scene_state": {
            "scene_state_id": f"scene.{run_id}.pre",
            "observed_at_monotonic_ms": 1000 + offset,
            "state": {"fresh": True, "frame_id": f"{run_id}:pre", "observed_at_ms": 1000 + offset, "ui": {"panel": {"open": before}}},
        },
        "post_scene_state": {
            "scene_state_id": f"scene.{run_id}.post",
            "observed_at_monotonic_ms": 1100 + offset,
            "state": {"fresh": True, "frame_id": f"{run_id}:post", "observed_at_ms": 1100 + offset, "ui": {"panel": {"open": after}}},
        },
    }


def _product_packet(source: dict, *, runs: list[dict], executable_ref: dict | None = None, suffix: str = "p") -> dict:
    resolution = _resolution(source)
    payload = {
        "schema": hd10d.HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_EVIDENCE_PACKET_SCHEMA,
        "contract": hd10d.HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_EVIDENCE_PACKET_CONTRACT,
        "source_hd10c_projection_hash": source["projection_hash"],
        "source_capability_candidate_grounding_resolution_id": resolution[
            "capability_candidate_grounding_resolution_id"
        ],
        "authority_kind": "canonical_product_evidence",
        "authority_reference": f"canonical.product.{suffix}",
        "evidence_refs": [f"evidence:product:{suffix}"],
        "verified_transition_runs": runs,
    }
    if executable_ref is not None:
        payload["executable_blueprint_ref"] = executable_ref
    return payload


def _review_packet(source: dict, *, include_source_review: bool = False, include_counter_review: bool = False, suffix: str = "r") -> dict:
    resolution = _resolution(source)
    reviews = {
        "capability_boundary_verification": {
            "semantic_precondition_effect_signature_hash": resolution[
                "semantic_precondition_effect_signature_hash"
            ],
            "decision": "verified_semantic_boundary",
            "reviewed_behavior_variant_count": resolution["behavior_correspondence_variant_count"],
            "action_count_used_for_boundary": False,
            "canonical_behavior_variant_selected": False,
            "counterevidence_preserved": True,
            "source_identity_ambiguity_preserved": True,
        },
        "capability_granularity_verification": {
            "semantic_precondition_effect_signature_hash": resolution[
                "semantic_precondition_effect_signature_hash"
            ],
            "decision": "verified_semantic_granularity",
            "granularity_basis": "semantic_precondition_effect_signature",
            "action_count_based": False,
        },
    }
    if include_source_review:
        reviews["source_identity_ambiguity_resolution_or_admission_policy_handling"] = {
            "source_identity_ambiguity_present": True,
            "disposition": "policy_handled_bounded_ambiguity",
            "source_identity_ambiguity_preserved": True,
            "resolved_source_subjects": [],
        }
    if include_counter_review:
        reviews["counterevidence_review_or_admission_policy_handling"] = {
            "counterevidence_present": True,
            "disposition": "reviewed_accept_with_known_counterevidence",
            "counterevidence_preserved": True,
        }
    return {
        "schema": hd10d.HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_EVIDENCE_PACKET_SCHEMA,
        "contract": hd10d.HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_EVIDENCE_PACKET_CONTRACT,
        "source_hd10c_projection_hash": source["projection_hash"],
        "source_capability_candidate_grounding_resolution_id": resolution[
            "capability_candidate_grounding_resolution_id"
        ],
        "authority_kind": "explicit_human_review",
        "authority_reference": f"human.review.{suffix}",
        "evidence_refs": [f"evidence:review:{suffix}"],
        "reviews": reviews,
    }


def test_hd10d_without_evidence_preserves_deferred_blockers_deterministically() -> None:
    source = _grounded_source(prefix="none")
    first = hd10d.bind_human_demonstration_capability_candidate_verified_evidence([source], blueprint_root=ROOT)
    second = hd10d.bind_human_demonstration_capability_candidate_verified_evidence([source], blueprint_root=ROOT)
    assert first == second
    binding = first["capability_candidate_verified_evidence_bindings"][0]
    assert binding["verified_transition_run_count"] == 0
    assert binding["executable_blueprint_integrity_verified"] is False
    assert binding["admission_ready"] is False
    assert set(binding["blocking_requirement_ids"]) == {
        "executable_blueprint_reference_grounding",
        "semantic_precondition_verification",
        "semantic_effect_verification",
        "causal_binding_verification",
        "capability_boundary_verification",
        "capability_granularity_verification",
    }


def test_hd10d_one_verified_run_resolves_executable_precondition_effect_but_not_causal() -> None:
    source = _grounded_source(prefix="one")
    product = _product_packet(source, runs=[_run("run.one")], executable_ref=_executable_ref())
    projection = hd10d.bind_human_demonstration_capability_candidate_verified_evidence(
        [source], [product], blueprint_root=ROOT
    )
    binding = projection["capability_candidate_verified_evidence_bindings"][0]
    assert binding["executable_blueprint_integrity_verified"] is True
    assert binding["semantic_precondition_verified"] is True
    assert binding["semantic_effect_verified"] is True
    assert binding["causal_binding_verified"] is False
    assert "causal_binding_verification" in binding["blocking_requirement_ids"]
    assert binding["runner_invoked"] is False


def test_hd10d_two_distinct_canonical_runs_plus_reviews_reach_admission_readiness_without_admission() -> None:
    source = _grounded_source(prefix="ready")
    product = _product_packet(
        source,
        runs=[_run("run.ready.a"), _run("run.ready.b", offset=500)],
        executable_ref=_executable_ref(),
    )
    review = _review_packet(source)
    projection = hd10d.bind_human_demonstration_capability_candidate_verified_evidence(
        [source], [review, product], blueprint_root=ROOT
    )
    hd10d.validate_human_demonstration_capability_candidate_verified_evidence_binding(projection)
    binding = projection["capability_candidate_verified_evidence_bindings"][0]
    assert binding["causal_binding_verified"] is True
    assert binding["capability_boundary_verified"] is True
    assert binding["capability_granularity_verified"] is True
    assert binding["blocking_requirement_ids"] == []
    assert binding["evidence_scope_complete"] is True
    assert binding["admission_ready"] is True
    assert projection["admission_ready_count"] == 1
    assert projection["admission_performed"] is False
    assert projection["learned_capability_manifest_materialized"] is False
    assert projection["registry_mutated"] is False
    assert projection["runner_invoked"] is False


def test_hd10d_executable_hash_mismatch_fails_closed() -> None:
    source = _grounded_source(prefix="hash")
    ref = _executable_ref()
    ref["blueprint_sha256"] = "sha256:" + "0" * 64
    product = _product_packet(source, runs=[_run("run.hash")], executable_ref=ref)
    with pytest.raises(
        hd10d.HumanDemonstrationCapabilityCandidateEvidenceBindingError,
        match="HD10D_EXECUTABLE_BLUEPRINT_HASH_MISMATCH",
    ):
        hd10d.bind_human_demonstration_capability_candidate_verified_evidence(
            [source], [product], blueprint_root=ROOT
        )


def test_hd10d_transition_evidence_requires_canonical_unique_runner_receipt() -> None:
    source = _grounded_source(prefix="runner")
    run = _run("run.runner")
    run["canonical_receipt"]["second_runner"] = True
    product = _product_packet(source, runs=[run], executable_ref=_executable_ref())
    with pytest.raises(
        hd10d.HumanDemonstrationCapabilityCandidateEvidenceBindingError,
        match="HD10D_SECOND_RUNNER_FORBIDDEN",
    ):
        hd10d.bind_human_demonstration_capability_candidate_verified_evidence(
            [source], [product], blueprint_root=ROOT
        )


def test_hd10d_transition_evidence_must_match_grounded_precondition_and_effect() -> None:
    source = _grounded_source(prefix="semantic")
    product = _product_packet(
        source,
        runs=[_run("run.semantic", before=True)],
        executable_ref=_executable_ref(),
    )
    with pytest.raises(
        hd10d.HumanDemonstrationCapabilityCandidateEvidenceBindingError,
        match="HD10D_PRECONDITION_NOT_SATISFIED_BY_EVIDENCE",
    ):
        hd10d.bind_human_demonstration_capability_candidate_verified_evidence(
            [source], [product], blueprint_root=ROOT
        )


def test_hd10d_post_scene_must_be_strictly_newer() -> None:
    source = _grounded_source(prefix="time")
    run = _run("run.time")
    run["post_scene_state"]["observed_at_monotonic_ms"] = run["pre_scene_state"]["observed_at_monotonic_ms"]
    product = _product_packet(source, runs=[run], executable_ref=_executable_ref())
    with pytest.raises(
        hd10d.HumanDemonstrationCapabilityCandidateEvidenceBindingError,
        match="HD10D_POST_SCENE_MUST_BE_STRICTLY_NEWER",
    ):
        hd10d.bind_human_demonstration_capability_candidate_verified_evidence(
            [source], [product], blueprint_root=ROOT
        )


def test_hd10d_boundary_review_cannot_select_a_canonical_behavior_variant() -> None:
    source = _grounded_source(prefix="variant")
    review = _review_packet(source)
    review["reviews"]["capability_boundary_verification"]["canonical_behavior_variant_selected"] = True
    with pytest.raises(
        hd10d.HumanDemonstrationCapabilityCandidateEvidenceBindingError,
        match="HD10D_CANONICAL_BEHAVIOR_VARIANT_SELECTION_FORBIDDEN",
    ):
        hd10d.bind_human_demonstration_capability_candidate_verified_evidence(
            [source], [review], blueprint_root=ROOT
        )


def test_hd10d_review_and_product_authorities_cannot_cross_claim_domains() -> None:
    source = _grounded_source(prefix="authority")
    packet = _product_packet(source, runs=[_run("run.authority")], executable_ref=_executable_ref())
    packet["reviews"] = _review_packet(source)["reviews"]
    with pytest.raises(
        hd10d.HumanDemonstrationCapabilityCandidateEvidenceBindingError,
        match="HD10D_PRODUCT_AUTHORITY_CANNOT_SUPPLY_SEMANTIC_REVIEW",
    ):
        hd10d.bind_human_demonstration_capability_candidate_verified_evidence(
            [source], [packet], blueprint_root=ROOT
        )


def test_hd10d_source_ambiguity_requires_explicit_review_handling_when_present() -> None:
    source = _grounded_source(prefix="amb", ambiguous_index=0)
    product = _product_packet(
        source,
        runs=[_run("run.amb.a"), _run("run.amb.b", offset=500)],
        executable_ref=_executable_ref(),
    )
    review_without = _review_packet(source, include_source_review=False)
    projection = hd10d.bind_human_demonstration_capability_candidate_verified_evidence(
        [source], [product, review_without], blueprint_root=ROOT
    )
    binding = projection["capability_candidate_verified_evidence_bindings"][0]
    assert "source_identity_ambiguity_resolution_or_admission_policy_handling" in binding[
        "blocking_requirement_ids"
    ]
    review_with = _review_packet(source, include_source_review=True, include_counter_review=True)
    projection2 = hd10d.bind_human_demonstration_capability_candidate_verified_evidence(
        [source], [product, review_with], blueprint_root=ROOT
    )
    assert projection2["capability_candidate_verified_evidence_bindings"][0]["admission_ready"] is True


def test_hd10d_residual_only_source_propagates_without_inventing_binding() -> None:
    # An HD10C source may validly contain only propagated residuals. Reuse the same
    # kind of zero-candidate shape exercised by the real user lineage.
    hd10b_source = _hd10b(prefix="residual", support_tags=("a", "b", "c"))
    hd10c_source = hd10c.resolve_human_demonstration_capability_candidate_grounding([hd10b_source])
    if hd10c_source["capability_candidate_grounding_resolution_count"] != 0:
        pytest.skip("synthetic source formed a candidate under current HD9 fixtures")
    projection = hd10d.bind_human_demonstration_capability_candidate_verified_evidence(
        [hd10c_source], blueprint_root=ROOT
    )
    assert projection["capability_candidate_verified_evidence_binding_count"] == 0
    assert projection["capability_candidate_verified_evidence_binding_residual_count"] > 0
    assert projection["admission_performed"] is False


def test_hd10d_projection_tampering_is_detected() -> None:
    source = _grounded_source(prefix="tamper")
    projection = hd10d.bind_human_demonstration_capability_candidate_verified_evidence(
        [source], blueprint_root=ROOT
    )
    broken = deepcopy(projection)
    broken["admission_ready_count"] = 999
    with pytest.raises(
        hd10d.HumanDemonstrationCapabilityCandidateEvidenceBindingError,
        match="HD10D_PROJECTION_HASH_MISMATCH",
    ):
        hd10d.validate_human_demonstration_capability_candidate_verified_evidence_binding(broken)


def test_hd10d_source_has_no_registry_or_runner_execution_imports() -> None:
    path = ROOT / "automation_studio" / "human_demonstration_capability_candidate_evidence_binding.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module or "")
    assert not any("learned_capability_registry" in name for name in imported)
    assert not any(name.endswith("runtime_plan.runner") for name in imported)
    source_text = path.read_text(encoding="utf-8")
    assert "run_canonical_product(" not in source_text
    assert "compile_saved_blueprint_product(" not in source_text
