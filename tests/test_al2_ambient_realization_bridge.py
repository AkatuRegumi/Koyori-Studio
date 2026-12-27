from __future__ import annotations

import ast
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from typing import Any

import pytest

from automation_studio.action_realization import ActionRealizationError, ActionRealizationService
from automation_studio.ambient_learning_action_realization_provider import (
    AMBIENT_LEARNING_REALIZATION_SOURCE_KIND,
    AmbientLearningActionRealizationProvider,
)
from automation_studio.human_demonstration_action_realization_provider import (
    HUMAN_DEMONSTRATION_REALIZATION_SOURCE_KIND,
    HumanDemonstrationActionRealizationProvider,
)
from automation_studio import human_demonstration_capability_candidate_grounding_resolution as hd10c
from automation_studio.resident_ambient_grounding_review_bridge import (
    ResidentAmbientGroundingReviewBridgeService,
)
from automation_studio.resident_grounding_review_ingress import ResidentGroundingReviewIngressService
from automation_studio.resident_learned_capability_lifecycle import (
    AMBIENT_LEARNING_LIFECYCLE_EXTENSION_CONTRACT,
    STATE_READY,
    STAGE_HD10B,
    ResidentLearnedCapabilityLifecycleService,
)
from automation_studio.supervised_typed_semantic_transition_proposal import SOURCE_KIND_AMBIENT_GR2
from tests.test_dr1_action_realization_seam import (
    _ambient_grounded_projection,
    _manual_grounded_projection,
)
from tests.test_gr2_ambient_pattern_human_review_bridge import _Clock, _build
from tests.test_hd9c_supervised_typed_semantic_transition_proposal import _ambient_receipt


ROOT = Path(__file__).resolve().parents[1]


def _canonical_json(payload: Any) -> bytes:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _digest(payload: Any) -> str:
    return "sha256:" + sha256(_canonical_json(payload)).hexdigest()


def _same_transition_receipts() -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    signature = "sha256:" + "2" * 64
    for suffix in ("a", "b", "c"):
        receipt = deepcopy(_ambient_receipt(suffix=suffix))
        evidence = receipt["ambient_semantic_grounding_evidence"]
        evidence["transition_support_signature_hash"] = signature
        evidence_without_hash = dict(evidence)
        evidence_without_hash.pop("evidence_hash", None)
        evidence["evidence_hash"] = _digest(evidence_without_hash)
        receipt_without_hash = dict(receipt)
        receipt_without_hash.pop("receipt_hash", None)
        receipt["receipt_hash"] = _digest(receipt_without_hash)
        result.append(receipt)
    return result


class _AmbientReceiptSource:
    def __init__(self, receipts: list[dict[str, Any]]) -> None:
        self._receipts = deepcopy(receipts)

    def status(self) -> dict[str, Any]:
        return {"revision": 1}

    def completed_receipts(self, *, limit: int) -> dict[str, Any]:
        values = deepcopy(self._receipts[:limit])
        return {
            "completed_receipts": values,
            "completed_receipt_count": len(self._receipts),
            "returned_receipt_count": len(values),
        }


def _explicitly_ground_hd10b(hd10b_projection: dict[str, Any]) -> tuple[dict[str, Any], str]:
    hd10a_projection = hd10b_projection["source_hd10a_projections"][0]
    candidate = hd10a_projection["capability_candidate_proposals"][0]
    assessment = hd10b_projection["capability_candidate_admission_assessments"][0]
    semantic_role = "ambient_toggle_indicator"
    scene_path = "ui.indicator.active"
    environment_contract_id = "env.fixture.ambient.indicator"
    packet = {
        "schema": hd10c.HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_GROUNDING_PACKET_SCHEMA,
        "contract": hd10c.HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_GROUNDING_PACKET_CONTRACT,
        "source_hd10b_projection_hash": hd10b_projection["projection_hash"],
        "source_capability_candidate_admission_assessment_id": assessment[
            "capability_candidate_admission_assessment_id"
        ],
        "source_capability_candidate_proposal_id": assessment[
            "source_capability_candidate_proposal_id"
        ],
        "authority_kind": "explicit_human_authoring",
        "authority_reference": "al2.fixture.explicit.human.review",
        "evidence_refs": ["al2:ambient:explicit-grounding"],
        "resolutions": {
            "stable_capability_identity_assignment": {
                "capability_id": "learned.capability.ambient_toggle_indicator",
            },
            "intent_family_and_signature_grounding": {
                "intent_family": semantic_role,
                "intent_signature": {
                    "goal_intent": semantic_role,
                    "environment_contract_id": environment_contract_id,
                },
            },
            "typed_input_contract_grounding": {"ports": []},
            "typed_output_contract_grounding": {"ports": []},
            "canonical_precondition_semantic_mapping": {
                "source_state_predicate_proposal_id": candidate[
                    "candidate_precondition_state_predicate_proposal_id"
                ],
                "predicate": {
                    "scene_path": scene_path,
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
                    "scene_path": scene_path,
                    "operator": "eq",
                    "expected": True,
                },
            },
            "applicability_contract_grounding": {
                "applicability": {
                    "learning_scope_id": "scope.ambient.indicator",
                    "environment_contract_id": environment_contract_id,
                    "composition_family": "ui_interaction",
                    "allowed_goal_intents": [semantic_role],
                    "allowed_side_effect_policies": ["SEND_INPUT"],
                }
            },
            "verification_contract_grounding": {
                "verification": {
                    "scene_path": scene_path,
                    "operator": "eq",
                    "expected": True,
                    "require_fresh": True,
                    "settle_seconds": 0.05,
                }
            },
            "side_effect_policy_grounding": {"side_effect_policy": "SEND_INPUT"},
        },
    }
    projection = hd10c.resolve_human_demonstration_capability_candidate_grounding(
        [hd10b_projection], [packet]
    )
    resolution_id = projection["capability_candidate_grounding_resolutions"][0][
        "capability_candidate_grounding_resolution_id"
    ]
    return projection, resolution_id


def test_al2_ambient_provider_emits_source_neutral_candidate_without_inventing_input() -> None:
    projection, resolution_id = _ambient_grounded_projection(
        prefix="al2-ambient",
        semantic_role="ambient_open_panel",
        scene_path="ui.panel.open",
        environment_contract_id="env.fixture.ambient.panel",
    )
    service = ActionRealizationService([AmbientLearningActionRealizationProvider()])
    result = service.realize(
        source_kind=AMBIENT_LEARNING_REALIZATION_SOURCE_KIND,
        source_payload={"projection": projection, "resolution_id": resolution_id},
    ).to_dict()
    candidate = result["candidates"][0]
    assert candidate["source_kind"] == "ambient_learning"
    assert candidate["semantic_action_role"] == "ambient_open_panel"
    assert candidate["support"]["grounded_source_kinds"] == [SOURCE_KIND_AMBIENT_GR2]
    assert candidate["support"]["pure_ambient_learning_source"] is True
    assert candidate["support"]["causal_input_evidence_present"] is False
    assert candidate["support"]["primitive_mapping_allowed_without_additional_evidence"] is False
    assert candidate["provenance"]["ambient_evidence_relabelled_as_human_demonstration"] is False
    assert candidate["provenance"]["causal_input_inferred_from_ambient_transition"] is False
    assert candidate["provenance"]["ambient_transition_requires_future_realization_review"] is True
    assert candidate["primitive_requirements"]
    assert all(item["requirement_family"] == "observed_transition_realization" for item in candidate["primitive_requirements"])
    assert all(item["mapping_status"] == "unresolved" for item in candidate["primitive_requirements"])
    for key in (
        "nodespec_selection_performed",
        "param_mapping_performed",
        "blueprint_materialized",
        "runtime_plan_constructed",
        "runner_invoked",
        "capture_authority",
        "input_authority",
        "execution_authority",
        "registry_mutated",
        "admission_performed",
    ):
        assert candidate[key] is False


def test_al2_provider_source_authority_is_strict_and_human_provider_remains_unchanged(tmp_path: Path) -> None:
    manual_projection, manual_resolution = _manual_grounded_projection(
        tmp_path,
        prefix="al2-manual-negative",
        semantic_role="open_panel",
        scene_path="ui.panel.open",
        environment_contract_id="env.fixture.manual",
    )
    with pytest.raises(ActionRealizationError, match="AL2_AMBIENT_REALIZATION_SOURCE_KIND_NOT_PURE_AMBIENT"):
        AmbientLearningActionRealizationProvider().realize(
            {"projection": manual_projection, "resolution_id": manual_resolution}
        )

    service = ActionRealizationService(
        [HumanDemonstrationActionRealizationProvider(), AmbientLearningActionRealizationProvider()]
    )
    manual = service.realize(
        source_kind=HUMAN_DEMONSTRATION_REALIZATION_SOURCE_KIND,
        source_payload={"projection": manual_projection, "resolution_id": manual_resolution},
    ).to_dict()["candidates"][0]
    assert manual["source_kind"] == "human_demonstration"
    assert manual["support"]["pure_human_demonstration_source"] is True


def test_al2_gr2_completed_receipt_enumeration_is_readonly_and_preserves_ambient_provenance(tmp_path: Path) -> None:
    _repo, _service, bridge, _result = _build(tmp_path)
    assert isinstance(bridge, ResidentAmbientGroundingReviewBridgeService)
    request = bridge.pending()["pending_requests"][0]
    bridge.submit_decision(
        request_id=request["request_id"],
        review_subject_id=request["review_subject_id"],
        review_disposition="grounded",
        human_semantic_label="ambient_ui_change",
        human_transition_description="The reviewed ambient region repeatedly changes state.",
        human_before_state_description="Ambient state A.",
        human_after_state_description="Ambient state B.",
        human_notes="Explicit human interpretation only.",
    )
    completed = bridge.completed_receipts(limit=100)
    assert completed["completed_receipt_count"] == 1
    assert completed["returned_receipt_count"] == 1
    assert completed["pending_receipts_included"] is False
    assert completed["ambient_provenance_preserved"] is True
    assert completed["ambient_pattern_rewritten_as_human_demonstration"] is False
    assert completed["runner_authority"] is False
    assert completed["input_authority"] is False
    receipt = completed["completed_receipts"][0]
    assert "ambient_semantic_grounding_evidence" in receipt
    assert "hd9b_projection" not in receipt


def test_al2_one_reviewed_gr2_pattern_with_three_exact_sessions_reaches_hd10b(tmp_path: Path) -> None:
    manual = ResidentGroundingReviewIngressService(tmp_path / "manual", now_ms=_Clock())
    # One GR2 pattern already represents recurrence across three independent Ambient
    # Learning sessions.  AL2 must not demand three separately reviewed patterns.
    ambient = _AmbientReceiptSource([_ambient_receipt(suffix="a")])
    lifecycle = ResidentLearnedCapabilityLifecycleService(
        tmp_path / "lifecycle",
        grounding_review_ingress=manual,
        ambient_grounding_review_bridge=ambient,  # type: ignore[arg-type]
        now_ms=_Clock(500_000),
    )
    result = lifecycle.process_pending_once()
    assert result["state"] == STATE_READY
    assert result["unique_hd9b_projection_count"] == 0
    assert result["unique_ambient_gr2_receipt_count"] == 1
    assert result["hd10a_capability_candidate_proposal_count"] == 1
    snapshot = lifecycle.latest_snapshot()
    assert snapshot["source_kind_counts"] == {"manual_hd9b": 0, "ambient_gr2": 1}
    assert snapshot["ambient_learning_lifecycle_extension_contract"] == AMBIENT_LEARNING_LIFECYCLE_EXTENSION_CONTRACT
    assert snapshot["ambient_provenance_preserved"] is True
    assert snapshot["ambient_evidence_rewritten_as_human_demonstration"] is False
    hd10b_projection = lifecycle.projection(STAGE_HD10B)
    candidate = hd10b_projection["source_hd10a_projections"][0]["capability_candidate_proposals"][0]
    assert {item["source_kind"] for item in candidate["supporting_grounded_source_subjects"]} == {SOURCE_KIND_AMBIENT_GR2}

    grounded_projection, resolution_id = _explicitly_ground_hd10b(hd10b_projection)
    realized = AmbientLearningActionRealizationProvider().realize(
        {"projection": grounded_projection, "resolution_id": resolution_id}
    )[0].to_dict()
    assert realized["source_kind"] == "ambient_learning"
    assert realized["semantic_action_role"] == "ambient_toggle_indicator"
    assert realized["support"]["causal_input_evidence_present"] is False
    assert realized["runtime_plan_constructed"] is False
    assert realized["runner_invoked"] is False
    assert realized["input_authority"] is False


def test_al2_manual_only_source_set_identity_remains_backward_compatible(tmp_path: Path) -> None:
    # Existing HD12A tests cover the full manual path.  This guard additionally
    # ensures merely wiring an empty Ambient bridge does not change manual-only identity.
    from tests.test_hd12a_resident_learned_capability_lifecycle import _build_three_completed_sources

    grounding = _build_three_completed_sources(tmp_path)
    first = ResidentLearnedCapabilityLifecycleService(
        tmp_path / "first",
        grounding_review_ingress=grounding,
        now_ms=_Clock(700_000),
    )
    no_ambient_hash = first.process_pending_once()["source_set_hash"]

    empty_ambient = _AmbientReceiptSource([])
    second = ResidentLearnedCapabilityLifecycleService(
        tmp_path / "second",
        grounding_review_ingress=grounding,
        ambient_grounding_review_bridge=empty_ambient,  # type: ignore[arg-type]
        now_ms=_Clock(700_000),
    )
    with_ambient_bridge_hash = second.process_pending_once()["source_set_hash"]
    assert with_ambient_bridge_hash == no_ambient_hash


def test_al2_architecture_guard_preserves_candidate_only_no_execution_authority() -> None:
    provider_path = ROOT / "automation_studio" / "ambient_learning_action_realization_provider.py"
    provider_source = provider_path.read_text(encoding="utf-8")
    forbidden_provider_tokens = (
        "human_demonstration_primitive_mapper",
        "HumanDemonstrationEpisodeEvidenceStore",
        "runtime_plan.runner",
        "canonical_product_run",
        "learned_capability_registry",
        "InputOwnership",
        "CaptureService",
        "pyautogui",
    )
    for token in forbidden_provider_tokens:
        assert token not in provider_source

    lifecycle_path = ROOT / "automation_studio" / "resident_learned_capability_lifecycle.py"
    tree = ast.parse(lifecycle_path.read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    for forbidden in (
        "runtime_plan.runner",
        "canonical_product_run",
        "learned_capability_registry",
        "generic_input_product",
        "model_provider",
    ):
        assert all(forbidden not in name for name in imported)


def test_al2_typed_resident_control_exposes_candidate_readonly_without_creating_a_second_product_path(tmp_path: Path) -> None:
    from automation_studio.resident_local_control import (
        AL2_AMBIENT_REALIZATION_CONTROL_CONTRACT,
        CONTROL_AMBIENT_REALIZATION_CANDIDATES,
        ResidentLocalControlServer,
    )

    projection, resolution_id = _ambient_grounded_projection(
        prefix="al2-control",
        semantic_role="ambient_control_candidate",
        scene_path="ui.control.active",
        environment_contract_id="env.fixture.ambient.control",
    )

    class _GroundingProjectionSource:
        def status(self) -> dict[str, Any]:
            return {"latest_source_set_hash": "sha256:" + "a" * 64}

        def projection(self, stage: str, *, source_set_hash: str | None = None) -> dict[str, Any]:
            assert stage == "hd10c"
            assert source_set_hash == "sha256:" + "a" * 64
            return deepcopy(projection)

    server = ResidentLocalControlServer(
        object(),
        object(),
        state_dir=tmp_path / "resident",
        request_process_stop=lambda _reason: None,
        started_at_ms=1,
        learned_capability_grounding_verification_service=_GroundingProjectionSource(),  # type: ignore[arg-type]
    )
    response = server._dispatch(
        CONTROL_AMBIENT_REALIZATION_CANDIDATES,
        {"resolution_id": resolution_id},
    )
    assert response["contract"] == AL2_AMBIENT_REALIZATION_CONTROL_CONTRACT
    assert response["candidate_count"] == 1
    assert response["residual_count"] == 0
    assert response["candidates"][0]["source_kind"] == "ambient_learning"
    assert response["explicit_hd10c_grounding_required"] is True
    assert response["input_inference_performed"] is False
    assert response["blueprint_materialized"] is False
    assert response["runtime_plan_constructed"] is False
    assert response["runner_invoked"] is False
    assert response["input_authority"] is False


def test_al2_product_wiring_feeds_existing_resident_lifecycle_with_existing_gr2_bridge() -> None:
    source = (ROOT / "automation_studio" / "resident_product_process.py").read_text(encoding="utf-8")
    assert "ambient_grounding_review_bridge=self._ambient_grounding_review_bridge_service" in source
    assert "ResidentLearnedCapabilityLifecycleService(" in source
    assert "AmbientLearningActionRealizationProvider" not in source  # realization remains a control-plane read-only consumer, not process authority


def _ambient_authoring_service(tmp_path: Path, monkeypatch, *, projection: dict[str, Any]):
    from automation_studio.nodes.builtin import default_registry
    from automation_studio.resident_ambient_realization_authoring import (
        ResidentAmbientRealizationAuthoringService,
    )
    from automation_studio.resident_demonstration_realization_review import (
        ResidentDemonstrationRealizationReviewService,
    )
    from automation_studio.resident_learned_capability_grounding_verification import (
        ResidentLearnedCapabilityGroundingVerificationService,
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
    registry = default_registry()
    review = ResidentDemonstrationRealizationReviewService(
        tmp_path / "review", node_registry=registry
    )
    service = ResidentAmbientRealizationAuthoringService(
        grounding_verification=grounding,
        node_registry=registry,
        review_service=review,
    )
    return service, source_set_hash, review


def test_al2_explicit_human_keyboard_correction_maps_ambient_candidate_without_causal_inference() -> None:
    from automation_studio.action_realization_primitive_mapping import ActionRealizationPrimitiveMappingService
    from automation_studio.ambient_learning_explicit_primitive_mapper import (
        AmbientLearningExplicitHumanPrimitiveMapper,
    )
    from automation_studio.nodes.builtin import default_registry

    projection, resolution_id = _ambient_grounded_projection(
        prefix="al2-correction-key",
        semantic_role="ambient_toggle_panel",
        scene_path="ui.panel.open",
        environment_contract_id="env.fixture.ambient.correction",
    )
    candidate = AmbientLearningActionRealizationProvider().realize(
        {"projection": projection, "resolution_id": resolution_id}
    )[0]
    result = ActionRealizationPrimitiveMappingService(
        default_registry(), [AmbientLearningExplicitHumanPrimitiveMapper()]
    ).map_candidate(
        candidate=candidate,
        source_payload={
            "projection": projection,
            "resolution_id": resolution_id,
            "human_primitive_correction": {
                "primitive_family": "keyboard_press",
                "params": {"key": "enter", "duration": 0.0},
                "human_reference": "test.explicit.human",
            },
        },
    ).to_dict()
    assert result["ready_for_blueprint_draft"] is True
    mapping = result["mappings"][0]
    assert mapping["primitive_family"] == "keyboard_press"
    assert mapping["fragment"]["nodes"][0]["nodespec_id"] == "input.key_press"
    assert mapping["fragment"]["nodes"][0]["params"]["key"] == "enter"
    assert mapping["provenance"]["explicit_human_primitive_correction"] is True
    assert mapping["provenance"]["ambient_causal_input_inference_performed"] is False
    assert mapping["provenance"]["semantic_action_name_rule_used"] is False


def test_al2_explicit_human_mouse_correction_maps_generic_target_plus_click() -> None:
    from automation_studio.action_realization_primitive_mapping import ActionRealizationPrimitiveMappingService
    from automation_studio.ambient_learning_explicit_primitive_mapper import AmbientLearningExplicitHumanPrimitiveMapper
    from automation_studio.nodes.builtin import default_registry

    projection, resolution_id = _ambient_grounded_projection(
        prefix="al2-correction-mouse",
        semantic_role="ambient_activate_control",
        scene_path="ui.control.active",
        environment_contract_id="env.fixture.ambient.mouse",
    )
    candidate = AmbientLearningActionRealizationProvider().realize(
        {"projection": projection, "resolution_id": resolution_id}
    )[0]
    result = ActionRealizationPrimitiveMappingService(
        default_registry(), [AmbientLearningExplicitHumanPrimitiveMapper()]
    ).map_candidate(
        candidate=candidate,
        source_payload={
            "projection": projection,
            "resolution_id": resolution_id,
            "human_primitive_correction": {
                "primitive_family": "mouse_button_click_exact_point",
                "params": {"button": "left", "x": 88, "y": 42, "coordinate_space": "window_client"},
                "human_reference": "test.explicit.human.mouse",
            },
        },
    ).to_dict()
    assert result["ready_for_blueprint_draft"] is True
    fragment = result["mappings"][0]["fragment"]
    assert [node["nodespec_id"] for node in fragment["nodes"]] == ["target.point", "input.mouse_click"]
    assert fragment["nodes"][0]["params"]["x"] == 88
    assert fragment["nodes"][1]["params"]["button"] == "left"
    assert len(fragment["connections"]) == 2


def test_al2_ambient_authoring_materializes_normal_blueprint_only_after_explicit_human_correction(
    tmp_path: Path, monkeypatch
) -> None:
    from automation_studio.blueprint_v2 import load_blueprint_v2
    from automation_studio.resident_ambient_realization_authoring import (
        RESIDENT_AMBIENT_REALIZATION_AUTHORING_CONTRACT,
    )

    projection, resolution_id = _ambient_grounded_projection(
        prefix="al2-authoring",
        semantic_role="ambient_toggle_widget",
        scene_path="ui.widget.active",
        environment_contract_id="env.fixture.ambient.authoring",
    )
    service, source_set_hash, _review = _ambient_authoring_service(
        tmp_path / "product", monkeypatch, projection=projection
    )
    target = tmp_path / "generated" / "ambient.blueprint_v2.json"
    result = service.author_draft(
        resolution_id=resolution_id,
        source_set_hash=source_set_hash,
        target_path=target,
        human_primitive_correction={
            "primitive_family": "keyboard_press",
            "params": {"key": "o", "duration": 0.0},
            "human_reference": "test.explicit.human",
            "human_notes": "The user explicitly identifies the causal control.",
        },
    )
    assert result["contract"] == RESIDENT_AMBIENT_REALIZATION_AUTHORING_CONTRACT
    assert result["materialized"] is True
    assert result["ambient_provenance_preserved"] is True
    assert result["ambient_rewritten_as_human_demonstration"] is False
    assert result["causal_input_inferred_from_ambient_transition"] is False
    project = load_blueprint_v2(target)
    meta = project.meta["demonstration_realization_draft"]
    assert meta["realization_source_kind"] == "ambient_learning"
    assert meta["ambient_observation_rewritten_as_human_demonstration"] is False
    assert meta["human_realization_correction_required"] is True
    assert meta["source_authoring_provenance"]["explicit_human_primitive_correction"] is True
    action = next(node for node in project.nodes if node.spec == "input.key_press")
    assert action.params["key"] == "o"
    assert result["review"]["status"] == "PENDING_REVIEW"
    for key in (
        "automatic_execution", "verification_armed", "runtime_plan_constructed", "runner_invoked",
        "capture_authority", "input_authority", "execution_authority", "registry_mutated", "admission_performed",
    ):
        assert result[key] is False


def test_al2_ambient_authoring_is_typed_resident_control_and_shell_only_forwards_correction(
    tmp_path: Path, monkeypatch
) -> None:
    from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
    from automation_studio.resident_local_control import (
        CONTROL_AMBIENT_REALIZATION_AUTHOR_DRAFT,
        RESIDENT_LOCAL_CONTROL_OPERATIONS,
        ResidentLocalControlServer,
    )

    projection, resolution_id = _ambient_grounded_projection(
        prefix="al2-control-authoring",
        semantic_role="ambient_toggle_widget",
        scene_path="ui.widget.active",
        environment_contract_id="env.fixture.ambient.control",
    )
    service, source_set_hash, _review = _ambient_authoring_service(
        tmp_path / "product", monkeypatch, projection=projection
    )
    assert CONTROL_AMBIENT_REALIZATION_AUTHOR_DRAFT in RESIDENT_LOCAL_CONTROL_OPERATIONS
    server = ResidentLocalControlServer(
        object(), object(), state_dir=tmp_path / "state", request_process_stop=lambda _reason: None,
        started_at_ms=1, ambient_realization_authoring_service=service,
    )
    target = tmp_path / "generated" / "control.blueprint_v2.json"
    result = server._dispatch(
        CONTROL_AMBIENT_REALIZATION_AUTHOR_DRAFT,
        {
            "source_set_hash": source_set_hash,
            "source_capability_candidate_grounding_resolution_id": resolution_id,
            "target_path": str(target),
            "human_primitive_correction": {
                "primitive_family": "keyboard_press",
                "params": {"key": "space", "duration": 0.0},
                "human_reference": "test.local.control",
            },
        },
    )
    assert result["materialized"] is True

    controller = KoyoriDesktopShellController(project_root=tmp_path, state_dir=tmp_path / "shell-state")
    observed: dict[str, Any] = {}
    def fake_request(operation, payload=None, *, timeout_s=None):
        observed["operation"] = operation
        observed["payload"] = deepcopy(dict(payload or {}))
        return {"materialized": True}
    monkeypatch.setattr(controller, "_request_result", fake_request)
    shell_target = tmp_path / "shell.blueprint_v2.json"
    controller.author_ambient_realization_draft(
        source_capability_candidate_grounding_resolution_id=resolution_id,
        target_path=shell_target,
        primitive_family="keyboard_press",
        primitive_params={"key": "tab", "duration": 0.0},
        source_set_hash=source_set_hash,
    )
    assert observed["operation"] == CONTROL_AMBIENT_REALIZATION_AUTHOR_DRAFT
    assert observed["payload"]["human_primitive_correction"]["params"]["key"] == "tab"


def test_al2_ambient_authoring_modules_do_not_import_runtime_runner_capture_or_input_backend() -> None:
    root = ROOT / "automation_studio"
    for filename in (
        "ambient_learning_explicit_primitive_mapper.py",
        "resident_ambient_realization_authoring.py",
    ):
        tree = ast.parse((root / filename).read_text(encoding="utf-8"))
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                imported.add(str(node.module or ""))
        assert not any(name.startswith("automation_studio.runtime_plan") for name in imported)
        assert "automation_studio.product_run_service" not in imported
        assert "automation_studio.capture_backend_v2_runtime" not in imported
        assert "automation_studio.input_backend" not in imported
