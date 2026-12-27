from __future__ import annotations

import ast
from copy import deepcopy
from pathlib import Path

from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.canonical_application_run_service import CanonicalApplicationRunService
from automation_studio.generalized_multi_stage_self_authoring_product import (
    GeneralizedMultiStageProductVerification,
    GeneralizedMultiStageSelfAuthoringProductRequest,
    run_generalized_multi_stage_self_authoring_product,
)
from automation_studio.natural_language_goal_adapter import ConstrainedGoalModelProviderResult
from automation_studio.nodes.builtin import default_registry


PROVIDER_ID = "phase16d.test.provider"
MODEL_ID = "phase16d.test.model"


def _candidate(request: dict, *, middle: str = "core.log", bad_port: bool = False) -> dict:
    return {
        "schema": "constrained_multi_stage_decomposition_candidate_v0_1",
        "catalog_revision": request["catalog"]["catalog_revision"],
        "entry_stage_id": "start",
        "stages": [
            {"stage_id": "start", "object_id": "start_node", "capability_id": "core.start"},
            {"stage_id": "middle", "object_id": "middle_node", "capability_id": middle},
            {"stage_id": "finish", "object_id": "finish_node", "capability_id": "core.log"},
        ],
        "connections": [
            {
                "connection_id": "edge_start_middle",
                "kind": "exec",
                "src_stage_id": "start",
                "src_port": "invented" if bad_port else "success",
                "dst_stage_id": "middle",
                "dst_port": "exec_in",
            },
            {
                "connection_id": "edge_middle_finish",
                "kind": "exec",
                "src_stage_id": "middle",
                "src_port": "success",
                "dst_stage_id": "finish",
                "dst_port": "exec_in",
            },
        ],
    }


def _provider(factory):
    def invoke(request: dict) -> ConstrainedGoalModelProviderResult:
        return ConstrainedGoalModelProviderResult(
            ok=True,
            provider_id=request["provider_id"],
            model_id=request["model_id"],
            request_id=request["request_id"],
            candidate=deepcopy(factory(request)),
            candidate_count=1,
            finish_reason="schema_complete",
            schema_constrained=True,
            tool_call_count=0,
            direct_execution=False,
            side_effect_performed=False,
        )

    return invoke


def _request(tmp_path: Path, **kwargs) -> GeneralizedMultiStageSelfAuthoringProductRequest:
    payload = {
        "raw_goal_text": "依次执行三个现有的诊断阶段并完成。",
        "locale": "zh-CN",
        "project_name": "Phase16D Product Gate",
        "target_blueprint_path": tmp_path / "phase16d.blueprint_v2.json",
        "provider_id": PROVIDER_ID,
        "model_id": MODEL_ID,
        "skip_wait": True,
    }
    payload.update(kwargs)
    return GeneralizedMultiStageSelfAuthoringProductRequest(**payload)


def test_phase16d_complex_goal_materializes_normal_blueprint_and_runs_only_via_canonical_application(tmp_path: Path) -> None:
    request = _request(tmp_path)
    service = CanonicalApplicationRunService()
    result = run_generalized_multi_stage_self_authoring_product(
        request,
        default_registry(),
        decomposition_provider=_provider(lambda req: _candidate(req)),
        application_service=service,
    )

    assert result.ok is True, result.to_dict()
    assert result.phase == "COMPLETE"
    assert result.terminal_reason == "COMPLETE"
    assert result.authoring is not None
    assert result.authoring.draft.standard_validation_ok is True
    assert result.authoring.draft.standard_compile_preview_ok is True
    assert result.canonical_outcome is not None
    receipt = result.canonical_outcome.receipt
    assert receipt.ok is True
    assert receipt.standard_compiler is True
    assert receipt.unique_runner is True
    assert receipt.second_runner is False
    assert receipt.identity_match is True
    assert receipt.runner_started is True
    assert result.canonical_outcome.direct_runner_fallback is False
    assert service.active_run_ids() == ()

    saved = load_blueprint_v2(request.target_path())
    assert [node.spec for node in saved.nodes] == ["core.start", "core.log", "core.log"]
    meta = saved.meta["generalized_multi_stage_self_authoring_product"]
    assert meta["raw_goal_text_persisted"] is False
    assert meta["provider_direct_execution"] is False
    assert meta["planner_runtime_plan_generation"] is False
    assert saved.meta["generalized_multi_stage_authoring"]["natural_language_decomposition_performed"] is True


def test_phase16d_capability_gap_is_boundedly_replanned_then_materialized_and_executed(tmp_path: Path) -> None:
    request = _request(tmp_path)

    decomposition_provider = _provider(lambda req: _candidate(req, middle="capability.not_present"))

    def revision_factory(req: dict) -> dict:
        candidate = deepcopy(req["current"]["candidate"])
        candidate["stages"][1]["capability_id"] = "core.log"
        return candidate

    result = run_generalized_multi_stage_self_authoring_product(
        request,
        default_registry(),
        decomposition_provider=decomposition_provider,
        replanning_provider=_provider(revision_factory),
    )
    assert result.ok is True, result.to_dict()
    assert result.replanning is not None
    assert result.replanning.resolved is True
    assert result.replanning.revisions_used == 1
    assert result.replanning.terminal_reason == "READY"
    saved = load_blueprint_v2(request.target_path())
    meta = saved.meta["generalized_multi_stage_self_authoring_product"]
    assert meta["replanning_revisions_used"] == 1
    assert meta["replanning_revision_ids"] == [result.replanning.revisions[0].revision_id]
    assert saved.meta["generalized_multi_stage_authoring"]["bounded_replanning_performed"] is True


def test_phase16d_unresolved_gap_never_materializes_or_reserves_canonical_run(tmp_path: Path) -> None:
    request = _request(tmp_path, max_revisions=2)
    service = CanonicalApplicationRunService()
    decomposition_provider = _provider(lambda req: _candidate(req, middle="capability.not_present"))

    def no_progress(req: dict) -> dict:
        return deepcopy(req["current"]["candidate"])

    result = run_generalized_multi_stage_self_authoring_product(
        request,
        default_registry(),
        decomposition_provider=decomposition_provider,
        replanning_provider=_provider(no_progress),
        application_service=service,
    )
    assert result.ok is False
    assert result.phase == "REPLANNING"
    assert result.terminal_reason == "REPLANNING_UNRESOLVED"
    assert result.replanning is not None and result.replanning.terminal_reason == "NO_PROGRESS"
    assert request.target_path().exists() is False
    assert service.active_run_ids() == ()
    assert service.snapshot("anything") is None


def test_phase16d_invalid_decomposition_stops_before_blueprint_or_execution(tmp_path: Path) -> None:
    request = _request(tmp_path)
    service = CanonicalApplicationRunService()

    def invalid_provider(req: dict) -> ConstrainedGoalModelProviderResult:
        return ConstrainedGoalModelProviderResult(
            ok=True,
            provider_id=req["provider_id"],
            model_id=req["model_id"],
            request_id=req["request_id"],
            candidate={"schema": "wrong"},
            candidate_count=1,
            finish_reason="schema_complete",
            schema_constrained=True,
        )

    result = run_generalized_multi_stage_self_authoring_product(
        request,
        default_registry(),
        decomposition_provider=invalid_provider,
        application_service=service,
    )
    assert result.ok is False
    assert result.phase == "DECOMPOSITION"
    assert request.target_path().exists() is False
    assert service.active_run_ids() == ()


def test_phase16d_existing_target_fails_closed_before_provider_is_invoked(tmp_path: Path) -> None:
    request = _request(tmp_path)
    request.target_path().write_text("sentinel", encoding="utf-8")
    calls = 0

    def factory(req: dict) -> dict:
        nonlocal calls
        calls += 1
        return _candidate(req)

    result = run_generalized_multi_stage_self_authoring_product(
        request,
        default_registry(),
        decomposition_provider=_provider(factory),
    )
    assert result.ok is False
    assert result.error_code == "PHASE16D_TARGET_ALREADY_EXISTS"
    assert calls == 0
    assert request.target_path().read_text(encoding="utf-8") == "sentinel"


def test_phase16d_host_owned_independent_postcondition_can_fail_after_successful_canonical_run(tmp_path: Path) -> None:
    request = _request(tmp_path)

    def external_verifier(outcome) -> GeneralizedMultiStageProductVerification:
        assert outcome.receipt.ok is True
        return GeneralizedMultiStageProductVerification(
            ok=False,
            code="EXTERNAL_GROUND_TRUTH_NOT_REACHED",
            detail="independent surface disagreed",
            diagnostics={"surface_ok": False},
            independent_external_ground_truth=True,
        )

    result = run_generalized_multi_stage_self_authoring_product(
        request,
        default_registry(),
        decomposition_provider=_provider(lambda req: _candidate(req)),
        postcondition_verifier=external_verifier,
    )
    assert result.ok is False
    assert result.phase == "POSTCONDITION"
    assert result.terminal_reason == "POSTCONDITION_FAILED"
    assert result.canonical_outcome is not None and result.canonical_outcome.receipt.ok is True
    assert result.verification is not None
    assert result.verification.independent_external_ground_truth is True


def test_phase16d_quarantined_canonical_application_rejects_only_after_normal_blueprint_is_materialized(tmp_path: Path) -> None:
    request = _request(tmp_path)
    service = CanonicalApplicationRunService()
    service.quarantine_application(reason="test_quarantine")
    result = run_generalized_multi_stage_self_authoring_product(
        request,
        default_registry(),
        decomposition_provider=_provider(lambda req: _candidate(req)),
        application_service=service,
    )
    assert result.ok is False
    assert result.phase == "CANONICAL_EXECUTION"
    assert result.terminal_reason == "CANONICAL_ADMISSION_FAILED"
    assert result.error_code == "APPLICATION_SAFETY_QUARANTINED"
    assert request.target_path().is_file()
    assert service.application_safety_snapshot()["quarantined"] is True


def test_phase16d_persisted_provenance_contains_hashes_and_revision_ids_but_not_raw_goal_text(tmp_path: Path) -> None:
    goal = "这是一个绝对不应该原样写入蓝图元数据的复杂自然语言目标。"
    request = _request(tmp_path, raw_goal_text=goal)
    result = run_generalized_multi_stage_self_authoring_product(
        request,
        default_registry(),
        decomposition_provider=_provider(lambda req: _candidate(req)),
    )
    assert result.ok is True
    text = request.target_path().read_text(encoding="utf-8")
    assert goal not in text
    meta = load_blueprint_v2(request.target_path()).meta["generalized_multi_stage_self_authoring_product"]
    assert len(meta["goal_text_sha256"]) == 64
    assert meta["decomposition_request_sha256"] == result.decomposition.request_sha256
    assert meta["decomposition_response_sha256"] == result.decomposition.response_sha256


def test_phase16d_module_has_no_direct_runner_runtimeplan_input_or_shell_authority() -> None:
    source_path = Path(__file__).resolve().parents[1] / "automation_studio" / "generalized_multi_stage_self_authoring_product.py"
    text = source_path.read_text(encoding="utf-8")
    tree = ast.parse(text)
    imported = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.append(node.module or "")
    forbidden = (
        "automation_studio.runtime_plan.runner",
        "automation_studio.runtime_plan.contract",
        "automation_studio.blueprint_runtime_product",
        "automation_studio.generic_input_product",
        "automation_studio.supervised_desktop_io",
        "subprocess",
    )
    assert not any(name.startswith(prefix) for name in imported for prefix in forbidden)
    assert "run_canonical_product" not in text
    assert "compile_saved_blueprint_product" not in text
    assert "RuntimePlan" not in text.replace("no RuntimePlan", "").replace("RuntimePlan construction", "")
    assert "CanonicalApplicationRunService" in text
