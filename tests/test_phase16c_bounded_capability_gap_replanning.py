from __future__ import annotations

import ast
from copy import deepcopy
from pathlib import Path
import time

from automation_studio.blueprint_v2 import (
    BlueprintInterfaceBinding,
    BlueprintInterfaceDefinition,
    BlueprintInterfacePort,
    BlueprintV2Node,
    BlueprintV2Project,
    ProjectCapabilityExport,
    save_blueprint_v2,
)
from automation_studio.bounded_capability_gap_replanning import (
    BOUNDED_CAPABILITY_GAP_REPLAN_CONTRACT,
    BOUNDED_CAPABILITY_GAP_REPLAN_REQUEST_SCHEMA,
    replan_capability_gaps_bounded,
)
from automation_studio.constrained_multi_stage_goal_decomposition import (
    CONSTRAINED_MULTI_STAGE_DECOMPOSITION_CANDIDATE_SCHEMA,
    decompose_natural_language_multi_stage_goal,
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


def _saved_capability(path: Path, *, capability_id: str, learned: bool) -> None:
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
        description="Phase16C reusable capability",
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
                    "contract": "test_phase16c_learned_provenance",
                }
            }
            if learned
            else {}
        ),
    )
    save_blueprint_v2(project, path)


def _candidate(catalog_revision: str, *, middle_capability: str = "capability.phase16_learned") -> dict:
    return {
        "schema": CONSTRAINED_MULTI_STAGE_DECOMPOSITION_CANDIDATE_SCHEMA,
        "catalog_revision": catalog_revision,
        "entry_stage_id": "prepare",
        "stages": [
            {"stage_id": "prepare", "object_id": "prepare_atomic", "capability_id": "phase16.atomic_prepare"},
            {"stage_id": "learned", "object_id": "learned_child", "capability_id": middle_capability},
            {"stage_id": "sub", "object_id": "sub_child", "capability_id": "capability.phase16_sub"},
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


def _provider(candidate_factory, *, mutate=None):
    def provider(request: dict) -> ConstrainedGoalModelProviderResult:
        candidate = candidate_factory(request)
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
        return mutate(result) if mutate is not None else result

    return provider


def _setup(tmp_path: Path):
    registry = _registry()
    learned = tmp_path / "learned.blueprint_v2.json"
    sub = tmp_path / "sub.blueprint_v2.json"
    _saved_capability(learned, capability_id="capability.phase16_learned", learned=True)
    _saved_capability(sub, capability_id="capability.phase16_sub", learned=False)
    paths = [learned, sub]
    return registry, paths


def _decompose(tmp_path: Path, *, middle_capability: str):
    registry, paths = _setup(tmp_path)
    initial = decompose_natural_language_multi_stage_goal(
        "先准备，再做中间步骤，最后收尾。",
        "zh-CN",
        registry,
        project_name="Phase16C Bounded Replanning",
        provider=_provider(lambda request: _candidate(request["catalog"]["catalog_revision"], middle_capability=middle_capability)),
        provider_id="local.test",
        model_id="qwen-test",
        capability_blueprint_paths=paths,
    )
    assert initial.ok is True
    return registry, paths, initial


def _replan(initial, registry, paths, provider, *, max_revisions=3, timeout_ms=5_000):
    return replan_capability_gaps_bounded(
        initial,
        "先准备，再做中间步骤，最后收尾。",
        "zh-CN",
        registry,
        project_name="Phase16C Bounded Replanning",
        provider=provider,
        provider_id="local.test",
        model_id="qwen-test",
        capability_blueprint_paths=paths,
        provider_timeout_ms=timeout_ms,
        max_revisions=max_revisions,
    )


def test_phase16c_two_revision_gap_correction_reaches_verified_ready_plan(tmp_path: Path) -> None:
    registry, paths, initial = _decompose(tmp_path, middle_capability="capability.not_present")
    assert [gap.code for gap in initial.plan.gaps] == ["CAPABILITY_GAP_NO_TYPED_MATCH"]
    seen = []

    def factory(request: dict) -> dict:
        seen.append(deepcopy(request))
        assert request["schema"] == BOUNDED_CAPABILITY_GAP_REPLAN_REQUEST_SCHEMA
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
        candidate = deepcopy(request["current"]["candidate"])
        candidate["stages"][1]["capability_id"] = "capability.phase16_learned"
        if request["revision"]["revision_index"] == 1:
            candidate["connections"][0]["src_port"] = "invented_port"
        else:
            candidate["connections"][0]["src_port"] = "success"
        return candidate

    result = _replan(initial, registry, paths, _provider(factory), max_revisions=3)
    assert result.ok is True
    assert result.resolved is True
    assert result.ready_for_materialization is True
    assert result.terminal_reason == "READY"
    assert result.revisions_used == 2
    assert result.contract == BOUNDED_CAPABILITY_GAP_REPLAN_CONTRACT
    assert [gap.code for gap in result.revisions[0].output_gaps] == [
        "CAPABILITY_GAP_CONNECTION_SOURCE_PORT_MISSING"
    ]
    assert result.revisions[1].output_gaps == ()
    assert result.revisions[1].parent_revision_id == result.revisions[0].revision_id
    assert seen[1]["revision"]["prior_revisions"][0]["revision_id"] == result.revisions[0].revision_id
    assert result.to_dict()["blueprint_mutated"] is False
    assert result.to_dict()["runtime_plan_generated"] is False


def test_phase16c_ready_initial_plan_skips_provider_entirely(tmp_path: Path) -> None:
    registry, paths, initial = _decompose(tmp_path, middle_capability="capability.phase16_learned")
    assert initial.ready_for_materialization is True
    calls = 0

    def factory(request: dict) -> dict:
        nonlocal calls
        calls += 1
        return deepcopy(request["current"]["candidate"])

    result = _replan(initial, registry, paths, _provider(factory))
    assert result.ok is True
    assert result.resolved is True
    assert result.terminal_reason == "NO_REPLANNING_REQUIRED"
    assert result.revisions_used == 0
    assert calls == 0


def test_phase16c_revision_budget_is_hard_and_never_loops_unbounded(tmp_path: Path) -> None:
    registry, paths, initial = _decompose(tmp_path, middle_capability="capability.not_present")
    calls = []

    def factory(request: dict) -> dict:
        calls.append(request["revision"]["revision_index"])
        candidate = deepcopy(request["current"]["candidate"])
        candidate["stages"][1]["capability_id"] = f"capability.still_missing_{request['revision']['revision_index']}"
        return candidate

    result = _replan(initial, registry, paths, _provider(factory), max_revisions=2)
    assert result.ok is True
    assert result.resolved is False
    assert result.terminal_reason == "BUDGET_EXHAUSTED"
    assert result.revisions_used == 2
    assert calls == [1, 2]
    assert [gap.code for gap in result.remaining_gaps] == ["CAPABILITY_GAP_NO_TYPED_MATCH"]


def test_phase16c_identical_candidate_stops_as_no_progress_without_second_provider_call(tmp_path: Path) -> None:
    registry, paths, initial = _decompose(tmp_path, middle_capability="capability.not_present")
    calls = 0

    def factory(request: dict) -> dict:
        nonlocal calls
        calls += 1
        return deepcopy(request["current"]["candidate"])

    result = _replan(initial, registry, paths, _provider(factory), max_revisions=3)
    assert result.ok is True
    assert result.resolved is False
    assert result.terminal_reason == "NO_PROGRESS"
    assert calls == 1
    assert result.revisions_used == 0


def test_phase16c_candidate_cycle_is_detected_before_budget_exhaustion(tmp_path: Path) -> None:
    registry, paths, initial = _decompose(tmp_path, middle_capability="capability.not_present")
    root_candidate = deepcopy(initial.candidate)

    def factory(request: dict) -> dict:
        if request["revision"]["revision_index"] == 1:
            candidate = deepcopy(request["current"]["candidate"])
            candidate["stages"][1]["capability_id"] = "capability.other_missing"
            return candidate
        return deepcopy(root_candidate)

    result = _replan(initial, registry, paths, _provider(factory), max_revisions=4)
    assert result.ok is True
    assert result.resolved is False
    assert result.terminal_reason == "CYCLE_DETECTED"
    assert result.revisions_used == 1


def test_phase16c_provider_receives_exact_typed_gap_feedback_and_current_selection_facts(tmp_path: Path) -> None:
    registry, paths, initial = _decompose(tmp_path, middle_capability="capability.not_present")
    seen = {}

    def factory(request: dict) -> dict:
        seen.update(deepcopy(request))
        return deepcopy(request["current"]["candidate"])

    _replan(initial, registry, paths, _provider(factory), max_revisions=1)
    assert seen["current"]["gaps"] == [gap.to_dict() for gap in initial.plan.gaps]
    assert {item["stage_id"] for item in seen["current"]["selections"]} == {"prepare", "sub"}
    assert all("source_path" not in item for item in seen["current"]["selections"])
    assert seen["response_schema"]["provider_may_create_capabilities"] is False


def test_phase16c_provider_authority_violation_fails_closed(tmp_path: Path) -> None:
    registry, paths, initial = _decompose(tmp_path, middle_capability="capability.not_present")

    def provider(request: dict) -> ConstrainedGoalModelProviderResult:
        return ConstrainedGoalModelProviderResult(
            ok=True,
            provider_id=request["provider_id"],
            model_id=request["model_id"],
            request_id=request["request_id"],
            candidate=deepcopy(request["current"]["candidate"]),
            candidate_count=1,
            finish_reason="schema_complete",
            schema_constrained=True,
            tool_call_count=1,
            direct_execution=True,
            side_effect_performed=False,
        )

    result = _replan(initial, registry, paths, provider)
    assert result.ok is False
    assert result.error_code == "CAPABILITY_REPLAN_PROVIDER_AUTHORITY_VIOLATION"
    assert result.ready_for_materialization is False


def test_phase16c_provider_timeout_is_bounded_and_no_later_revision_runs(tmp_path: Path) -> None:
    registry, paths, initial = _decompose(tmp_path, middle_capability="capability.not_present")
    calls = 0

    def slow_provider(request: dict) -> ConstrainedGoalModelProviderResult:
        nonlocal calls
        calls += 1
        time.sleep(0.08)
        return ConstrainedGoalModelProviderResult(
            ok=True,
            provider_id=request["provider_id"],
            model_id=request["model_id"],
            request_id=request["request_id"],
            candidate=deepcopy(request["current"]["candidate"]),
            candidate_count=1,
            finish_reason="schema_complete",
            schema_constrained=True,
        )

    result = _replan(initial, registry, paths, slow_provider, max_revisions=3, timeout_ms=10)
    assert result.ok is False
    assert result.error_code == "CAPABILITY_REPLAN_PROVIDER_TIMEOUT"
    assert calls == 1


def test_phase16c_stale_catalog_echo_fails_closed_before_plan_replacement(tmp_path: Path) -> None:
    registry, paths, initial = _decompose(tmp_path, middle_capability="capability.not_present")

    def factory(request: dict) -> dict:
        candidate = deepcopy(request["current"]["candidate"])
        candidate["catalog_revision"] = "stale.catalog"
        candidate["stages"][1]["capability_id"] = "capability.phase16_learned"
        return candidate

    result = _replan(initial, registry, paths, _provider(factory))
    assert result.ok is False
    assert result.error_code == "MULTI_STAGE_DECOMPOSITION_CATALOG_REVISION_MISMATCH"
    assert result.final_plan.plan_id == initial.plan.plan_id


def test_phase16c_revision_history_is_snapshot_based_not_mutated_by_later_provider_work(tmp_path: Path) -> None:
    registry, paths, initial = _decompose(tmp_path, middle_capability="capability.not_present")
    first_output = None

    def factory(request: dict) -> dict:
        nonlocal first_output
        candidate = deepcopy(request["current"]["candidate"])
        if request["revision"]["revision_index"] == 1:
            candidate["stages"][1]["capability_id"] = "capability.phase16_learned"
            candidate["connections"][0]["src_port"] = "invented_port"
            first_output = candidate
            return candidate
        assert first_output is not None
        first_output["stages"][1]["capability_id"] = "tampered.after.return"
        candidate["connections"][0]["src_port"] = "success"
        return candidate

    result = _replan(initial, registry, paths, _provider(factory), max_revisions=3)
    assert result.resolved is True
    assert result.revisions[0].output_candidate["stages"][1]["capability_id"] == "capability.phase16_learned"
    assert result.revisions[0].to_dict()["immutable"] is True
    assert result.to_dict()["revision_history_immutable"] is True


def test_phase16c_invalid_revision_budget_is_rejected_before_provider(tmp_path: Path) -> None:
    registry, paths, initial = _decompose(tmp_path, middle_capability="capability.not_present")
    calls = 0

    def factory(request: dict) -> dict:
        nonlocal calls
        calls += 1
        return deepcopy(request["current"]["candidate"])

    result = _replan(initial, registry, paths, _provider(factory), max_revisions=99)
    assert result.ok is False
    assert result.error_code == "CAPABILITY_REPLAN_REVISION_BUDGET_INVALID"
    assert calls == 0


def test_phase16c_module_has_no_runtime_runner_input_or_blueprint_materialization_imports() -> None:
    source_path = Path(__file__).resolve().parents[1] / "automation_studio" / "bounded_capability_gap_replanning.py"
    tree = ast.parse(source_path.read_text(encoding="utf-8"))
    imported = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.append(node.module or "")
    forbidden = (
        "automation_studio.runtime_plan.runner",
        "automation_studio.blueprint_runtime_product",
        "automation_studio.generic_input_product",
        "automation_studio.supervised_desktop_io",
        "automation_studio.blueprint_draft",
    )
    assert not any(name.startswith(prefix) for name in imported for prefix in forbidden)
    text = source_path.read_text(encoding="utf-8")
    assert "materialize_generalized_multi_stage_blueprint" not in text
    assert "run_canonical_product" not in text
