from __future__ import annotations

import ast
from pathlib import Path

from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio import human_demonstration_capability_candidate_grounding_resolution as hd10c
from automation_studio.human_demonstration_capability_candidate_evidence_binding import (
    HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_EVIDENCE_PACKET_CONTRACT,
    HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_EVIDENCE_PACKET_SCHEMA,
    PRODUCT_EVIDENCE_AUTHORITY,
    bind_human_demonstration_capability_candidate_verified_evidence,
)
from automation_studio.canonical_authoring_contract import (
    compile_blueprint_authoring_preview,
    validate_blueprint_authoring_document,
)
from automation_studio.human_demonstration_episode_evidence import (
    HumanDemonstrationEpisodeEvidenceStore,
)
from automation_studio.koyori_desktop_shell_controller import KoyoriDesktopShellController
from automation_studio.nodes.builtin import default_registry
from automation_studio.resident_demonstration_realization_authoring import (
    RESIDENT_DEMONSTRATION_REALIZATION_AUTHORING_CONTRACT,
    ResidentDemonstrationRealizationAuthoringService,
)
from automation_studio.resident_demonstration_realization_review import (
    ResidentDemonstrationRealizationReviewService,
)
from automation_studio.resident_grounding_review_ingress import ResidentGroundingReviewIngressService
from automation_studio.resident_learned_capability_grounding_verification import (
    ResidentLearnedCapabilityGroundingVerificationService,
)
from automation_studio.resident_learned_capability_lifecycle import (
    ResidentLearnedCapabilityLifecycleService,
)
from automation_studio.resident_local_control import (
    CONTROL_DEMONSTRATION_REALIZATION_AUTHOR_DRAFT,
    RESIDENT_LOCAL_CONTROL_OPERATIONS,
    ResidentLocalControlServer,
)
from tests.test_dr2_demonstration_generic_primitive_mapping import (
    _drag_events,
    _grounded_custom,
    _hotkey_events,
    _keyboard_events,
    _mouse_events,
)


def _product_service(tmp_path: Path, monkeypatch, *, projection: dict, snapshot):
    ingress = ResidentGroundingReviewIngressService(tmp_path / "grounding_review")
    lifecycle = ResidentLearnedCapabilityLifecycleService(
        tmp_path / "lifecycle", grounding_review_ingress=ingress
    )
    grounding = ResidentLearnedCapabilityGroundingVerificationService(
        tmp_path / "grounding_verification", learned_capability_lifecycle=lifecycle
    )
    source_set_hash = "sha256:" + "3" * 64
    monkeypatch.setattr(
        grounding,
        "status",
        lambda: {"latest_source_set_hash": source_set_hash},
    )
    monkeypatch.setattr(
        grounding,
        "projection",
        lambda stage, source_set_hash=None: projection,
    )
    episode_store = HumanDemonstrationEpisodeEvidenceStore(tmp_path / "episodes")
    monkeypatch.setattr(episode_store, "snapshot", lambda: snapshot)
    registry = default_registry()
    review_service = ResidentDemonstrationRealizationReviewService(
        tmp_path / "realization_review", node_registry=registry
    )
    service = ResidentDemonstrationRealizationAuthoringService(
        grounding_verification=grounding,
        episode_store=episode_store,
        node_registry=registry,
        review_service=review_service,
    )
    return service, source_set_hash


def test_dr3_resident_product_service_closes_dr1_dr2_into_normal_saved_blueprint(
    tmp_path: Path, monkeypatch
) -> None:
    projection, resolution_id, snapshot = _grounded_custom(
        tmp_path / "fixture",
        prefix="dr3-keyboard",
        semantic_role="toggle_widget",
        event_factory=_keyboard_events("VK_A"),
    )
    service, source_set_hash = _product_service(
        tmp_path / "product", monkeypatch, projection=projection, snapshot=snapshot
    )
    target = tmp_path / "generated" / "keyboard.blueprint_v2.json"
    result = service.author_draft(
        resolution_id=resolution_id,
        source_set_hash=source_set_hash,
        target_path=target,
    )
    assert result["contract"] == RESIDENT_DEMONSTRATION_REALIZATION_AUTHORING_CONTRACT
    assert result["materialized"] is True
    assert result["reason"] == "DR3_NORMAL_SAVED_BLUEPRINT_MATERIALIZED"
    assert result["human_review_required"] is True
    assert target.is_file()

    registry = default_registry()
    project = load_blueprint_v2(target)
    assert project.meta["demonstration_realization_draft"]["source_candidate_id"].startswith(
        "realization.candidate."
    )
    assert project.meta["demonstration_realization_draft"]["semantic_action_role"] == "toggle_widget"
    assert project.meta["demonstration_realization_draft"]["automatic_execution"] is False
    action = next(node for node in project.nodes if node.spec == "input.key_press")
    assert action.params["key"] == "a"
    validation = validate_blueprint_authoring_document(project, registry, source_path=target)
    assert validation.ok, validation.errors
    preview = compile_blueprint_authoring_preview(project, registry, source_path=target)
    assert len(preview.nodes) == 1

    for key in (
        "automatic_execution",
        "verification_armed",
        "runtime_plan_constructed",
        "runner_invoked",
        "capture_authority",
        "input_authority",
        "execution_authority",
        "registry_mutated",
        "admission_performed",
    ):
        assert result[key] is False


def test_dr3_mouse_fragment_is_materialized_as_normal_target_plus_click_blueprint(
    tmp_path: Path, monkeypatch
) -> None:
    projection, resolution_id, snapshot = _grounded_custom(
        tmp_path / "fixture",
        prefix="dr3-mouse",
        semantic_role="activate_widget",
        event_factory=_mouse_events(),
    )
    service, source_set_hash = _product_service(
        tmp_path / "product", monkeypatch, projection=projection, snapshot=snapshot
    )
    target = tmp_path / "generated" / "mouse.blueprint_v2.json"
    result = service.author_draft(
        resolution_id=resolution_id,
        source_set_hash=source_set_hash,
        target_path=target,
    )
    assert result["materialized"] is True
    project = load_blueprint_v2(target)
    by_spec = {node.spec: node for node in project.nodes}
    assert by_spec["target.point"].params["x"] == 120
    assert by_spec["target.point"].params["coordinate_space"] == "window_client"
    assert by_spec["input.mouse_click"].params["target_mode"] == "connected_action_target"
    assert {
        (edge.kind, edge.src_node, edge.src_port, edge.dst_node, edge.dst_port)
        for edge in project.edges
    } == {
        ("exec", "realized_target", "success", "realized_action", "exec_in"),
        ("data", "realized_target", "target", "realized_action", "target"),
    }


def test_dr3_ambiguous_dr2_mapping_fails_closed_without_blueprint_file(
    tmp_path: Path, monkeypatch
) -> None:
    projection, resolution_id, snapshot = _grounded_custom(
        tmp_path / "fixture",
        prefix="dr3-mouse-vary",
        semantic_role="activate_widget",
        event_factory=_mouse_events(varying=True),
    )
    service, source_set_hash = _product_service(
        tmp_path / "product", monkeypatch, projection=projection, snapshot=snapshot
    )
    target = tmp_path / "generated" / "must_not_exist.blueprint_v2.json"
    result = service.author_draft(
        resolution_id=resolution_id,
        source_set_hash=source_set_hash,
        target_path=target,
    )
    assert result["materialized"] is False
    assert result["reason"] == "DR3_PRIMITIVE_MAPPING_NOT_READY"
    assert result["primitive_mapping"]["ready_for_blueprint_draft"] is False
    assert not target.exists()


def test_dr3_is_reachable_through_resident_typed_product_control(
    tmp_path: Path, monkeypatch
) -> None:
    projection, resolution_id, snapshot = _grounded_custom(
        tmp_path / "fixture",
        prefix="dr3-control",
        semantic_role="toggle_widget",
        event_factory=_keyboard_events("VK_RETURN"),
    )
    service, source_set_hash = _product_service(
        tmp_path / "product", monkeypatch, projection=projection, snapshot=snapshot
    )
    assert CONTROL_DEMONSTRATION_REALIZATION_AUTHOR_DRAFT in RESIDENT_LOCAL_CONTROL_OPERATIONS
    server = ResidentLocalControlServer(
        object(),
        object(),
        state_dir=tmp_path / "resident_state",
        request_process_stop=lambda _reason: None,
        started_at_ms=1,
        demonstration_realization_authoring_service=service,
    )
    target = tmp_path / "generated" / "through_control.blueprint_v2.json"
    result = server._dispatch(
        CONTROL_DEMONSTRATION_REALIZATION_AUTHOR_DRAFT,
        {
            "source_set_hash": source_set_hash,
            "source_capability_candidate_grounding_resolution_id": resolution_id,
            "target_path": str(target),
        },
    )
    assert result["materialized"] is True
    assert target.is_file()


def test_dr3_desktop_shell_controller_exposes_typed_product_consumer_without_authoring_locally(
    tmp_path: Path, monkeypatch
) -> None:
    controller = KoyoriDesktopShellController(project_root=tmp_path, state_dir=tmp_path / "state")
    observed = {}

    def fake_request(operation, payload=None, *, timeout_s=None):
        observed["operation"] = operation
        observed["payload"] = dict(payload or {})
        observed["timeout_s"] = timeout_s
        return {"materialized": True}

    monkeypatch.setattr(controller, "_request_result", fake_request)
    target = tmp_path / "draft.blueprint_v2.json"
    result = controller.author_demonstration_realization_draft(
        source_capability_candidate_grounding_resolution_id="hd10c.resolution.fixture",
        target_path=target,
        source_set_hash="sha256:" + "4" * 64,
    )
    assert result["materialized"] is True
    assert observed["operation"] == CONTROL_DEMONSTRATION_REALIZATION_AUTHOR_DRAFT
    assert observed["payload"]["target_path"] == str(target.resolve(strict=False))


def test_dr3_product_wiring_is_not_a_focused_test_only_island() -> None:
    root = Path(__file__).resolve().parents[1] / "automation_studio"
    product_process = (root / "resident_product_process.py").read_text(encoding="utf-8")
    local_control = (root / "resident_local_control.py").read_text(encoding="utf-8")
    shell_controller = (root / "koyori_desktop_shell_controller.py").read_text(encoding="utf-8")
    local_control_cli = (root / "resident_local_control_cli.py").read_text(encoding="utf-8")
    assert "ResidentDemonstrationRealizationAuthoringService(" in product_process
    assert "demonstration_realization_authoring_service=self._demonstration_realization_authoring_service" in product_process
    assert "CONTROL_DEMONSTRATION_REALIZATION_AUTHOR_DRAFT" in local_control
    assert "def author_demonstration_realization_draft(" in shell_controller
    assert 'sub.add_parser("demonstration-realization-author-draft")' in local_control_cli
    assert "CONTROL_DEMONSTRATION_REALIZATION_AUTHOR_DRAFT" in local_control_cli


def test_dr3_authoring_and_resident_bridge_have_no_runtime_runner_capture_or_input_backend_imports() -> None:
    root = Path(__file__).resolve().parents[1] / "automation_studio"
    for filename in (
        "resident_demonstration_realization_authoring.py",
        "blueprint_draft_authoring.py",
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



def _re_ground_with_product_exec_boundary(projection: dict) -> tuple[dict, str]:
    """Rebuild the fixture HD10C through the real product-style start/completed contract."""
    source = projection["source_hd10b_projections"][0]
    assessment = source["capability_candidate_admission_assessments"][0]
    candidate = source["source_hd10a_projections"][0]["capability_candidate_proposals"][0]
    previous = projection["capability_candidate_grounding_resolutions"][0]["grounded_manifest_facing_facts"]
    pre = previous["canonical_precondition_semantic_mapping"]["canonical_manifest_precondition"]
    effect = previous["canonical_effect_semantic_mapping"]["canonical_manifest_effect"]
    verification = previous["verification_contract_grounding"]["verification"]
    resolutions = {
        "stable_capability_identity_assignment": {
            "capability_id": previous["stable_capability_identity_assignment"]["capability_id"],
        },
        "intent_family_and_signature_grounding": previous["intent_family_and_signature_grounding"],
        "typed_input_contract_grounding": {
            "ports": [{
                "port_id": "start",
                "direction": "input",
                "edge_kind": "exec",
                "port_type": "exec",
                "required": True,
                "multiple": False,
            }]
        },
        "typed_output_contract_grounding": {
            "ports": [{
                "port_id": "completed",
                "direction": "output",
                "edge_kind": "exec",
                "port_type": "exec",
                "required": False,
                "multiple": False,
            }]
        },
        "canonical_precondition_semantic_mapping": {
            "source_state_predicate_proposal_id": candidate[
                "candidate_precondition_state_predicate_proposal_id"
            ],
            "predicate": {
                "scene_path": pre["scene_path"],
                "operator": pre["operator"],
                "expected": pre["expected"],
                "require_fresh": pre["require_fresh"],
            },
        },
        "canonical_effect_semantic_mapping": {
            "source_state_predicate_proposal_id": candidate[
                "candidate_post_effect_state_predicate_proposal_id"
            ],
            "effect": {
                "kind": effect["kind"],
                "scene_path": effect["scene_path"],
                "operator": effect["operator"],
                "expected": effect["expected"],
            },
        },
        "applicability_contract_grounding": previous["applicability_contract_grounding"],
        "verification_contract_grounding": {"verification": dict(verification)},
        "side_effect_policy_grounding": previous["side_effect_policy_grounding"],
    }
    packet = {
        "schema": hd10c.HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_GROUNDING_PACKET_SCHEMA,
        "contract": hd10c.HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_GROUNDING_PACKET_CONTRACT,
        "source_hd10b_projection_hash": source["projection_hash"],
        "source_capability_candidate_admission_assessment_id": assessment[
            "capability_candidate_admission_assessment_id"
        ],
        "source_capability_candidate_proposal_id": assessment[
            "source_capability_candidate_proposal_id"
        ],
        "authority_kind": "explicit_human_authoring",
        "authority_reference": "dr3.fixture.product.exec.boundary",
        "evidence_refs": ["dr3:product-exec-boundary"],
        "resolutions": resolutions,
    }
    rebuilt = hd10c.resolve_human_demonstration_capability_candidate_grounding([source], [packet])
    resolution_id = rebuilt["capability_candidate_grounding_resolutions"][0][
        "capability_candidate_grounding_resolution_id"
    ]
    return rebuilt, resolution_id


def test_dr3_product_artifact_carries_exact_hd10c_interface_and_export_for_existing_hd12b(
    tmp_path: Path, monkeypatch
) -> None:
    base_projection, _base_resolution_id, snapshot = _grounded_custom(
        tmp_path / "fixture",
        prefix="dr3-hd12b-contract",
        semantic_role="activate_indicator",
        event_factory=_keyboard_events("VK_O"),
    )
    projection, resolution_id = _re_ground_with_product_exec_boundary(base_projection)
    service, source_set_hash = _product_service(
        tmp_path / "product", monkeypatch, projection=projection, snapshot=snapshot
    )
    target = tmp_path / "generated" / "hd12b_ready.blueprint_v2.json"
    result = service.author_draft(
        resolution_id=resolution_id,
        source_set_hash=source_set_hash,
        target_path=target,
    )
    assert result["materialized"] is True

    project = load_blueprint_v2(target)
    assert project.blueprint_interface is not None
    assert [
        (p.interface_port_id, p.direction, p.edge_kind, p.port_type, p.required, p.multiple)
        for p in project.blueprint_interface.ports
    ] == [
        ("start", "input", "exec", "exec", True, False),
        ("completed", "output", "exec", "exec", False, False),
    ]
    assert len(project.project_capability_exports) == 1
    export = project.project_capability_exports[0]
    assert export.enabled is True
    assert export.capability_id == "learned.capability.activate_indicator"
    assert export.interface_id == project.blueprint_interface.interface_id
    assert export.interface_revision_or_hash == project.blueprint_interface.revision_or_hash
    assert export.metadata["side_effect_policy"] == "SEND_INPUT"

    # Prove the exact generated artifact passes the existing HD12B/HD10D executable
    # reference and typed-interface integrity verifier; this is the product gap that
    # the old DR5 fixture (which copied an already-exported capability Blueprint)
    # could not catch.
    grounding = service._grounding  # existing product-owned verification service
    executable_ref = grounding._build_executable_reference(
        hd10c=projection,
        resolution_id=resolution_id,
        blueprint_root=target.parent,
        blueprint_path=target,
    )
    packet = {
        "schema": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_EVIDENCE_PACKET_SCHEMA,
        "contract": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_EVIDENCE_PACKET_CONTRACT,
        "source_hd10c_projection_hash": projection["projection_hash"],
        "source_capability_candidate_grounding_resolution_id": resolution_id,
        "authority_kind": PRODUCT_EVIDENCE_AUTHORITY,
        "authority_reference": "resident.verification.arm:dr3-product-regression",
        "evidence_refs": ["verification-arm:dr3-product-regression"],
        "executable_blueprint_ref": executable_ref,
    }
    bound = bind_human_demonstration_capability_candidate_verified_evidence(
        [projection], [packet], blueprint_root=target.parent
    )
    binding = bound["capability_candidate_verified_evidence_bindings"][0]
    assert binding["executable_blueprint_integrity_verified"] is True
    assert binding["verified_executable_blueprint_ref"]["capability_export_id"] == (
        "learned.capability.activate_indicator"
    )
