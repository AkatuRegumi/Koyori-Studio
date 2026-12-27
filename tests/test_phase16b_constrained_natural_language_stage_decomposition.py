from __future__ import annotations

from pathlib import Path
import time

from automation_studio.blueprint_v2 import (
    BlueprintInterfaceBinding,
    BlueprintInterfaceDefinition,
    BlueprintInterfacePort,
    BlueprintV2Node,
    BlueprintV2Project,
    ProjectCapabilityExport,
    load_blueprint_v2,
    save_blueprint_v2,
)
from automation_studio.canonical_authoring_contract import compile_blueprint_authoring_preview
from automation_studio.constrained_multi_stage_goal_decomposition import (
    CONSTRAINED_MULTI_STAGE_DECOMPOSITION_CANDIDATE_SCHEMA,
    CONSTRAINED_MULTI_STAGE_DECOMPOSITION_CONTRACT,
    CONSTRAINED_MULTI_STAGE_DECOMPOSITION_REQUEST_SCHEMA,
    decompose_natural_language_multi_stage_goal,
)
from automation_studio.generalized_multi_stage_authoring import (
    SELECTION_ROLE_ATOMIC,
    SELECTION_ROLE_LEARNED_BEHAVIOR,
    SELECTION_ROLE_SUBBLUEPRINT,
    materialize_generalized_multi_stage_blueprint,
)
from automation_studio.natural_language_goal_adapter import ConstrainedGoalModelProviderResult
from automation_studio.nodes import NodeRegistry
from automation_studio.nodes.specs import NodeSpec, PortSpec, RuntimeMapping
from automation_studio.project_capability_composition import canonical_port_contracts


def _registry() -> NodeRegistry:
    registry = NodeRegistry()
    registry.register(
        NodeSpec(
            spec_id="phase16.atomic_prepare",
            label="Atomic Prepare",
            category="Phase16",
            inputs=[PortSpec("exec_in", "Exec", "exec", "input", "exec")],
            outputs=[PortSpec("success", "Success", "exec", "output", "exec")],
            capabilities=["phase16_prepare", "atomic"],
            role_tags=["logic"],
            runtime=RuntimeMapping(op="log", task_type="diagnostic"),
        )
    )
    registry.register(
        NodeSpec(
            spec_id="phase16.child_body",
            label="Child Body",
            category="Phase16",
            inputs=[PortSpec("exec_in", "Exec", "exec", "input", "exec")],
            outputs=[PortSpec("success", "Success", "exec", "output", "exec")],
            capabilities=["phase16_child_body"],
            role_tags=["logic"],
            runtime=RuntimeMapping(op="log", task_type="diagnostic"),
        )
    )
    return registry


def _saved_capability(
    path: Path,
    *,
    capability_id: str,
    learned: bool,
) -> None:
    interface = BlueprintInterfaceDefinition(
        interface_id=f"interface.{capability_id.replace('.', '_')}",
        definition_document_id=f"definition.{capability_id.replace('.', '_')}",
        revision_or_hash=f"sha256:{capability_id}:interface:v1",
        ports=[
            BlueprintInterfacePort("start", "Start", "input", "exec", "exec", required=True),
            BlueprintInterfacePort("completed", "Completed", "output", "exec", "exec"),
        ],
        bindings=[
            BlueprintInterfaceBinding("start", "body", "exec_in"),
            BlueprintInterfaceBinding("completed", "body", "success"),
        ],
    )
    export = ProjectCapabilityExport(
        capability_id=capability_id,
        interface_id=interface.interface_id,
        interface_revision_or_hash=interface.revision_or_hash,
        capability_revision_or_hash=f"sha256:{capability_id}:v1",
        display_name=capability_id,
        description="Phase16B reusable capability",
        port_contracts=canonical_port_contracts(interface),
        metadata={
            "capability_tags": [capability_id.split(".")[-1], "reusable"],
            "role_tags": ["logic"],
            "side_effect_policy": "OBSERVE",
        },
    )
    project = BlueprintV2Project(
        name=capability_id,
        entry_node="",
        nodes=[BlueprintV2Node(id="body", spec="phase16.child_body", params={})],
        blueprint_interface=interface,
        project_capability_exports=[export],
        meta=(
            {
                "behavior_promotion": {
                    "schema": "behavior_promotion_metadata_v0_1",
                    "contract": "test_phase16b_learned_provenance",
                }
            }
            if learned
            else {}
        ),
    )
    save_blueprint_v2(project, path)


def _candidate(catalog_revision: str) -> dict:
    return {
        "schema": CONSTRAINED_MULTI_STAGE_DECOMPOSITION_CANDIDATE_SCHEMA,
        "catalog_revision": catalog_revision,
        "entry_stage_id": "prepare",
        "stages": [
            {
                "stage_id": "prepare",
                "object_id": "prepare_atomic",
                "capability_id": "phase16.atomic_prepare",
            },
            {
                "stage_id": "learned",
                "object_id": "learned_child",
                "capability_id": "capability.phase16_learned",
            },
            {
                "stage_id": "sub",
                "object_id": "sub_child",
                "capability_id": "capability.phase16_sub",
            },
        ],
        "connections": [
            {
                "connection_id": "edge_prepare_learned",
                "kind": "exec",
                "src_stage_id": "prepare",
                "src_port": "success",
                "dst_stage_id": "learned",
                "dst_port": "start",
            },
            {
                "connection_id": "edge_learned_sub",
                "kind": "exec",
                "src_stage_id": "learned",
                "src_port": "completed",
                "dst_stage_id": "sub",
                "dst_port": "start",
            },
        ],
    }


def _provider_from_candidate_factory(factory, *, mutate_result=None):
    def provider(request: dict) -> ConstrainedGoalModelProviderResult:
        candidate = factory(request)
        result = ConstrainedGoalModelProviderResult(
            ok=True,
            provider_id=request["provider_id"],
            model_id=request["model_id"],
            request_id=request["request_id"],
            candidate=candidate,
            candidate_count=1,
            finish_reason="schema_complete",
            schema_constrained=True,
            tool_call_count=0,
            direct_execution=False,
            side_effect_performed=False,
        )
        if mutate_result is None:
            return result
        return mutate_result(result)

    return provider


def _setup(tmp_path: Path):
    registry = _registry()
    learned = tmp_path / "learned.blueprint_v2.json"
    sub = tmp_path / "sub.blueprint_v2.json"
    _saved_capability(learned, capability_id="capability.phase16_learned", learned=True)
    _saved_capability(sub, capability_id="capability.phase16_sub", learned=False)
    return registry, learned, sub


def test_phase16b_schema_constrained_goal_decomposes_into_phase16a_typed_plan(tmp_path: Path) -> None:
    registry, learned, sub = _setup(tmp_path)
    seen = {}

    def factory(request: dict) -> dict:
        seen.update(request)
        assert request["schema"] == CONSTRAINED_MULTI_STAGE_DECOMPOSITION_REQUEST_SCHEMA
        assert request["authority"] == {
            "candidate_only": True,
            "blueprint_mutation": False,
            "runtime_plan": False,
            "runner": False,
            "dispatch": False,
            "real_input": False,
            "shell": False,
            "memory_write": False,
            "direct_execution": False,
        }
        assert all("source_path" not in item for item in request["catalog"]["capabilities"])
        assert request["response_schema"]["catalog_revision_exact"] == request["catalog"]["catalog_revision"]
        return _candidate(request["catalog"]["catalog_revision"])

    result = decompose_natural_language_multi_stage_goal(
        "先准备，再执行已经学会的步骤，最后运行可复用收尾。",
        "zh-CN",
        registry,
        project_name="Phase16B Natural Language Composition",
        provider=_provider_from_candidate_factory(factory),
        provider_id="local.test",
        model_id="qwen-test",
        capability_blueprint_paths=[learned, sub],
    )
    assert result.ok is True
    assert result.contract == CONSTRAINED_MULTI_STAGE_DECOMPOSITION_CONTRACT
    assert result.ready_for_materialization is True
    assert result.requires_replanning is False
    assert result.plan is not None
    assert [stage.stage_id for stage in result.plan.stages] == ["prepare", "learned", "sub"]
    assert {item.stage_id: item.selection_role for item in result.plan.selections} == {
        "prepare": SELECTION_ROLE_ATOMIC,
        "learned": SELECTION_ROLE_LEARNED_BEHAVIOR,
        "sub": SELECTION_ROLE_SUBBLUEPRINT,
    }
    assert result.to_dict()["bounded_replanning_performed"] is False
    assert result.to_dict()["blueprint_mutated"] is False
    assert seen["response_schema"]["provider_may_create_capabilities"] is False

    target = tmp_path / "composed.blueprint_v2.json"
    materialized = materialize_generalized_multi_stage_blueprint(result.plan, registry, target_path=target)
    assert materialized.draft.standard_validation_ok is True
    assert materialized.draft.standard_compile_preview_ok is True
    saved = load_blueprint_v2(target)
    preview = compile_blueprint_authoring_preview(saved, registry, source_path=target)
    assert len(preview.nodes) == 3
    assert preview.meta["canonical_hierarchical_unique_runner"] is True


def test_phase16b_unknown_required_capability_is_preserved_as_typed_gap_not_created(tmp_path: Path) -> None:
    registry, learned, sub = _setup(tmp_path)

    def factory(request: dict) -> dict:
        candidate = _candidate(request["catalog"]["catalog_revision"])
        candidate["stages"][1]["capability_id"] = "capability.not_present"
        return candidate

    result = decompose_natural_language_multi_stage_goal(
        "需要一个目前不存在的中间能力。",
        "zh-CN",
        registry,
        project_name="Gap",
        provider=_provider_from_candidate_factory(factory),
        provider_id="local.test",
        model_id="qwen-test",
        capability_blueprint_paths=[learned, sub],
    )
    assert result.ok is True
    assert result.ready_for_materialization is False
    assert result.requires_replanning is True
    assert result.plan is not None
    assert [gap.code for gap in result.plan.gaps] == ["CAPABILITY_GAP_NO_TYPED_MATCH"]
    assert result.plan.gaps[0].requirement_id == "learned"


def test_phase16b_invalid_connection_becomes_phase16a_structural_gap_for_later_replanning(tmp_path: Path) -> None:
    registry, learned, sub = _setup(tmp_path)

    def factory(request: dict) -> dict:
        candidate = _candidate(request["catalog"]["catalog_revision"])
        candidate["connections"][0]["src_port"] = "invented_port"
        return candidate

    result = decompose_natural_language_multi_stage_goal(
        "把三个已有能力按顺序连接。",
        "zh-CN",
        registry,
        project_name="Structural Gap",
        provider=_provider_from_candidate_factory(factory),
        provider_id="local.test",
        model_id="qwen-test",
        capability_blueprint_paths=[learned, sub],
    )
    assert result.ok is True
    assert result.requires_replanning is True
    assert result.plan is not None
    assert [gap.code for gap in result.plan.gaps] == ["CAPABILITY_GAP_CONNECTION_SOURCE_PORT_MISSING"]


def test_phase16b_provider_cannot_smuggle_params_or_extra_authority_fields(tmp_path: Path) -> None:
    registry, learned, sub = _setup(tmp_path)

    def factory(request: dict) -> dict:
        candidate = _candidate(request["catalog"]["catalog_revision"])
        candidate["stages"][0]["params"] = {"shell": "powershell"}
        return candidate

    result = decompose_natural_language_multi_stage_goal(
        "组合三个阶段。",
        "zh-CN",
        registry,
        project_name="Reject Extra",
        provider=_provider_from_candidate_factory(factory),
        provider_id="local.test",
        model_id="qwen-test",
        capability_blueprint_paths=[learned, sub],
    )
    assert result.ok is False
    assert result.error_code == "MULTI_STAGE_DECOMPOSITION_STAGE_ADDITIONAL_FIELD"
    assert result.plan is None


def test_phase16b_catalog_revision_echo_is_mandatory_and_stale_candidate_fails_closed(tmp_path: Path) -> None:
    registry, learned, sub = _setup(tmp_path)

    def factory(request: dict) -> dict:
        candidate = _candidate(request["catalog"]["catalog_revision"])
        candidate["catalog_revision"] = "stale.catalog.revision"
        return candidate

    result = decompose_natural_language_multi_stage_goal(
        "组合已有能力。",
        "zh-CN",
        registry,
        project_name="Stale",
        provider=_provider_from_candidate_factory(factory),
        provider_id="local.test",
        model_id="qwen-test",
        capability_blueprint_paths=[learned, sub],
    )
    assert result.ok is False
    assert result.error_code == "MULTI_STAGE_DECOMPOSITION_CATALOG_REVISION_MISMATCH"


def test_phase16b_provider_authority_violation_fails_before_typed_plan(tmp_path: Path) -> None:
    registry, learned, sub = _setup(tmp_path)

    def provider(request: dict) -> ConstrainedGoalModelProviderResult:
        return ConstrainedGoalModelProviderResult(
            ok=True,
            provider_id=request["provider_id"],
            model_id=request["model_id"],
            request_id=request["request_id"],
            candidate=_candidate(request["catalog"]["catalog_revision"]),
            candidate_count=1,
            finish_reason="schema_complete",
            schema_constrained=True,
            tool_call_count=1,
            direct_execution=True,
            side_effect_performed=False,
        )

    result = decompose_natural_language_multi_stage_goal(
        "组合已有能力。",
        "zh-CN",
        registry,
        project_name="Authority Fence",
        provider=provider,
        provider_id="local.test",
        model_id="qwen-test",
        capability_blueprint_paths=[learned, sub],
    )
    assert result.ok is False
    assert result.error_code == "MULTI_STAGE_PROVIDER_AUTHORITY_VIOLATION"
    assert result.plan is None


def test_phase16b_provider_timeout_is_bounded_and_creates_no_plan(tmp_path: Path) -> None:
    registry, learned, sub = _setup(tmp_path)

    def provider(_request: dict) -> ConstrainedGoalModelProviderResult:
        time.sleep(0.08)
        raise AssertionError("late provider result must not become a plan")

    started = time.monotonic()
    result = decompose_natural_language_multi_stage_goal(
        "组合已有能力。",
        "zh-CN",
        registry,
        project_name="Timeout",
        provider=provider,
        provider_id="local.test",
        model_id="qwen-test",
        capability_blueprint_paths=[learned, sub],
        provider_timeout_ms=20,
    )
    elapsed = time.monotonic() - started
    assert result.ok is False
    assert result.error_code == "MULTI_STAGE_PROVIDER_TIMEOUT"
    assert result.plan is None
    assert elapsed < 0.07


def test_phase16b_uses_provider_invoke_bounded_when_available(tmp_path: Path) -> None:
    registry, learned, sub = _setup(tmp_path)

    class BoundedProvider:
        def __init__(self) -> None:
            self.timeout_seen = None

        def __call__(self, _request):  # pragma: no cover - must not be used
            raise AssertionError("direct provider call is not allowed when invoke_bounded exists")

        def invoke_bounded(self, request: dict, timeout_ms: int):
            self.timeout_seen = timeout_ms
            return (
                ConstrainedGoalModelProviderResult(
                    ok=True,
                    provider_id=request["provider_id"],
                    model_id=request["model_id"],
                    request_id=request["request_id"],
                    candidate=_candidate(request["catalog"]["catalog_revision"]),
                    candidate_count=1,
                    finish_reason="schema_complete",
                    schema_constrained=True,
                ),
                7,
                False,
                None,
            )

    provider = BoundedProvider()
    result = decompose_natural_language_multi_stage_goal(
        "组合已有能力。",
        "zh-CN",
        registry,
        project_name="Bounded",
        provider=provider,
        provider_id="local.test",
        model_id="qwen-test",
        capability_blueprint_paths=[learned, sub],
        provider_timeout_ms=3210,
    )
    assert result.ok is True
    assert provider.timeout_seen == 3210
    assert result.provider_elapsed_ms == 7


def test_phase16b_stage_and_connection_budgets_are_fail_closed(tmp_path: Path) -> None:
    registry, learned, sub = _setup(tmp_path)

    def factory(request: dict) -> dict:
        candidate = _candidate(request["catalog"]["catalog_revision"])
        candidate["stages"].append(
            {"stage_id": "fourth", "object_id": "fourth_obj", "capability_id": "phase16.atomic_prepare"}
        )
        return candidate

    result = decompose_natural_language_multi_stage_goal(
        "组合太多阶段。",
        "zh-CN",
        registry,
        project_name="Budget",
        provider=_provider_from_candidate_factory(factory),
        provider_id="local.test",
        model_id="qwen-test",
        capability_blueprint_paths=[learned, sub],
        max_stages=3,
    )
    assert result.ok is False
    assert result.error_code == "MULTI_STAGE_DECOMPOSITION_STAGE_BUDGET_EXCEEDED"


def test_phase16b_identity_is_deterministic_for_same_goal_catalog_provider_and_candidate(tmp_path: Path) -> None:
    registry, learned, sub = _setup(tmp_path)
    provider = _provider_from_candidate_factory(
        lambda request: _candidate(request["catalog"]["catalog_revision"])
    )
    kwargs = dict(
        project_name="Deterministic",
        provider=provider,
        provider_id="local.test",
        model_id="qwen-test",
        capability_blueprint_paths=[learned, sub],
    )
    first = decompose_natural_language_multi_stage_goal("组合已有能力。", "zh-CN", registry, **kwargs)
    second = decompose_natural_language_multi_stage_goal("组合已有能力。", "zh-CN", registry, **kwargs)
    assert first.ok and second.ok
    assert first.goal_id == second.goal_id
    assert first.request_id == second.request_id
    assert first.request_sha256 == second.request_sha256
    assert first.response_sha256 == second.response_sha256
    assert first.plan is not None and second.plan is not None
    assert first.plan.plan_id == second.plan.plan_id


def test_phase16b_module_has_no_blueprint_mutation_runner_input_shell_or_memory_authority_imports() -> None:
    source = (
        Path(__file__).resolve().parents[1]
        / "automation_studio"
        / "constrained_multi_stage_goal_decomposition.py"
    ).read_text(encoding="utf-8")
    forbidden = (
        "runtime_plan.runner",
        "CanonicalApplicationRunService",
        "CanonicalProductRunService",
        "materialize_generalized_multi_stage_blueprint",
        "save_blueprint_v2",
        "generic_input_product",
        "supervised_desktop_io",
        "InputOwnership",
        "subprocess",
        "os.system",
        "StrategyMemory",
    )
    assert all(token not in source for token in forbidden)


def test_phase16b_caller_owned_required_stage_capability_sequence_is_fail_closed(tmp_path: Path) -> None:
    registry, learned, sub = _setup(tmp_path)

    def factory(request: dict) -> dict:
        revision = request["catalog"]["catalog_revision"]
        return {
            "schema": CONSTRAINED_MULTI_STAGE_DECOMPOSITION_CANDIDATE_SCHEMA,
            "catalog_revision": revision,
            "entry_stage_id": "stage_01",
            "stages": [
                {"stage_id": "stage_01", "object_id": "first", "capability_id": "phase16.atomic_prepare"},
                {"stage_id": "stage_02", "object_id": "second", "capability_id": "capability.phase16_sub"},
                {"stage_id": "stage_03", "object_id": "third", "capability_id": "capability.phase16_learned"},
            ],
            "connections": [],
        }

    result = decompose_natural_language_multi_stage_goal(
        "Use the exact caller-owned sequence.",
        "en-US",
        registry,
        project_name="Required Sequence",
        provider=_provider_from_candidate_factory(factory),
        provider_id="local.test",
        model_id="qwen-test",
        capability_blueprint_paths=[learned, sub],
        max_stages=3,
        required_stage_capability_ids=(
            "phase16.atomic_prepare",
            "capability.phase16_learned",
            "capability.phase16_sub",
        ),
    )
    assert result.ok is False
    assert result.error_code == "MULTI_STAGE_DECOMPOSITION_REQUIRED_CAPABILITY_MISMATCH"
    assert "stage_02" in result.detail
