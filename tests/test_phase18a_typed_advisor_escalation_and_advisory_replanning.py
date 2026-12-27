from __future__ import annotations

import ast
from copy import deepcopy
from pathlib import Path

from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.capability_discovery import CapabilityGap, build_capability_catalog_snapshot
from automation_studio.canonical_application_run_service import CanonicalApplicationRunService
from automation_studio.generalized_multi_stage_self_authoring_product import (
    GeneralizedMultiStageSelfAuthoringProductRequest,
    run_generalized_multi_stage_self_authoring_product,
)
from automation_studio.natural_language_goal_adapter import ConstrainedGoalModelProviderResult
from automation_studio.nodes.builtin import default_registry
from automation_studio.typed_advisor_escalation import (
    AdvisorConsultationBudget,
    TYPED_ADVISOR_CONTEXT_SCHEMA,
    TYPED_ADVISOR_RESPONSE_SCHEMA,
    TRIGGER_CAPABILITY_GAP,
    consult_typed_advisor,
)

ROOT = Path(__file__).resolve().parents[1]
PLANNER_PROVIDER_ID = "phase18a.test.planner"
PLANNER_MODEL_ID = "phase18a.test.planner.model"
ADVISOR_PROVIDER_ID = "phase18a.test.advisor"
ADVISOR_MODEL_ID = "phase18a.test.advisor.model"


def _candidate(request: dict, *, middle: str = "capability.not_present") -> dict:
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
                "src_port": "success",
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


def _provider(provider_id: str, model_id: str, factory, *, tool_calls: int = 0):
    def invoke(request: dict) -> ConstrainedGoalModelProviderResult:
        return ConstrainedGoalModelProviderResult(
            ok=True,
            provider_id=provider_id,
            model_id=model_id,
            request_id=request["request_id"],
            candidate=deepcopy(factory(request)),
            candidate_count=1,
            finish_reason="schema_complete",
            schema_constrained=True,
            tool_call_count=tool_calls,
            direct_execution=False,
            side_effect_performed=False,
        )
    return invoke


def _advisor_response(*, clarify: bool = False, suggested: str = "core.log") -> dict:
    return {
        "schema": TYPED_ADVISOR_RESPONSE_SCHEMA,
        "summary": "Use an already registered logging capability as the missing middle stage.",
        "recommendations": ["Replace only the unresolved stage with an existing capability."],
        "suggested_capability_ids": [suggested],
        "risks": ["Treat this as advisory context and revalidate against the catalog."],
        "confidence": 0.93,
        "needs_clarification": clarify,
    }


def _request(tmp_path: Path, **kwargs) -> GeneralizedMultiStageSelfAuthoringProductRequest:
    payload = {
        "raw_goal_text": "依次执行三个已有诊断阶段；如果能力缺失先咨询，再由自己重新规划。",
        "locale": "zh-CN",
        "project_name": "Phase18A Typed Advisor Product Gate",
        "target_blueprint_path": tmp_path / "phase18a.blueprint_v2.json",
        "provider_id": PLANNER_PROVIDER_ID,
        "model_id": PLANNER_MODEL_ID,
        "enable_advisor_escalation": True,
        "advisor_provider_id": ADVISOR_PROVIDER_ID,
        "advisor_model_id": ADVISOR_MODEL_ID,
        "max_revisions": 2,
        "max_consultations": 1,
        "skip_wait": True,
    }
    payload.update(kwargs)
    return GeneralizedMultiStageSelfAuthoringProductRequest(**payload)


def test_phase18a_typed_request_is_minimal_private_and_advisory_only() -> None:
    catalog = build_capability_catalog_snapshot(default_registry())
    seen: dict = {}
    def factory(request: dict):
        seen.update(deepcopy(request))
        return _advisor_response()
    result = consult_typed_advisor(
        root_goal_id="goal.phase18a",
        goal_text="repair the unresolved stage",
        locale="en-US",
        trigger=TRIGGER_CAPABILITY_GAP,
        current_plan_id="plan.current",
        current_candidate={
            "entry_stage_id": "middle",
            "stages": [{"stage_id": "middle", "object_id": "n", "capability_id": "missing"}],
            "connections": [],
        },
        gaps=(CapabilityGap("middle", "CAPABILITY_NOT_FOUND", "missing"),),
        catalog=catalog,
        provider=_provider(ADVISOR_PROVIDER_ID, ADVISOR_MODEL_ID, factory),
        provider_id=ADVISOR_PROVIDER_ID,
        model_id=ADVISOR_MODEL_ID,
    )
    assert result.ok is True, result.to_dict()
    assert seen["authority"] == {
        "advisory_only": True,
        "blueprint_mutation": False,
        "runtime_plan": False,
        "runner": False,
        "dispatch": False,
        "real_input": False,
        "shell": False,
        "memory_write": False,
        "direct_execution": False,
        "tool_calls": False,
    }
    assert all(value is False for value in seen["privacy"].values())
    assert seen["catalog"]["source_paths_included"] is False
    assert all("source_path" not in item for item in seen["catalog"]["capabilities"])
    assert "source_blueprint_paths" not in seen["catalog"]
    assert seen["problem"]["current_candidate"]["runtime_state_included"] is False


def test_phase18a_advisor_response_and_provider_authority_fail_closed() -> None:
    catalog = build_capability_catalog_snapshot(default_registry())
    kwargs = dict(
        root_goal_id="goal.phase18a.strict",
        goal_text="repair missing capability",
        locale="en-US",
        trigger=TRIGGER_CAPABILITY_GAP,
        current_plan_id="plan",
        current_candidate={"entry_stage_id": "x", "stages": [], "connections": []},
        gaps=(CapabilityGap("x", "CAPABILITY_NOT_FOUND", "missing"),),
        catalog=catalog,
        provider_id=ADVISOR_PROVIDER_ID,
        model_id=ADVISOR_MODEL_ID,
    )
    extra = _advisor_response(); extra["shell"] = "do not allow"
    bad_schema = consult_typed_advisor(
        **kwargs,
        provider=_provider(ADVISOR_PROVIDER_ID, ADVISOR_MODEL_ID, lambda _: extra),
    )
    assert bad_schema.ok is False
    assert bad_schema.error_code == "ADVISOR_RESPONSE_ADDITIONAL_FIELD"

    bad_authority = consult_typed_advisor(
        **{**kwargs, "root_goal_id": "goal.phase18a.authority"},
        provider=_provider(ADVISOR_PROVIDER_ID, ADVISOR_MODEL_ID, lambda _: _advisor_response(), tool_calls=1),
    )
    assert bad_authority.ok is False
    assert bad_authority.error_code == "ADVISOR_PROVIDER_AUTHORITY_VIOLATION"


def test_phase18a_shared_root_goal_consultation_budget_stops_loops() -> None:
    catalog = build_capability_catalog_snapshot(default_registry())
    budget = AdvisorConsultationBudget(max_per_root_goal=1)
    kwargs = dict(
        root_goal_id="goal.phase18a.budget",
        goal_text="repair missing capability",
        locale="en-US",
        trigger=TRIGGER_CAPABILITY_GAP,
        current_plan_id="plan",
        current_candidate={"entry_stage_id": "x", "stages": [], "connections": []},
        gaps=(CapabilityGap("x", "CAPABILITY_NOT_FOUND", "missing"),),
        catalog=catalog,
        provider=_provider(ADVISOR_PROVIDER_ID, ADVISOR_MODEL_ID, lambda _: _advisor_response()),
        provider_id=ADVISOR_PROVIDER_ID,
        model_id=ADVISOR_MODEL_ID,
        consultation_budget=budget,
        max_consultations=1,
    )
    first = consult_typed_advisor(**kwargs)
    second = consult_typed_advisor(**kwargs)
    assert first.ok is True and first.consultation_index == 1
    assert second.ok is False and second.error_code == "ADVISOR_CONSULTATION_BUDGET_EXHAUSTED"
    assert budget.used("goal.phase18a.budget") == 1
    assert budget.health()["hidden_queue"] is False


def test_phase18a_unresolved_self_authoring_escalates_once_then_same_replanner_materializes_and_canonical_runs(tmp_path: Path) -> None:
    calls = {"decomposition": 0, "pre": 0, "post": 0, "advisor": 0}
    advisory_seen: dict = {}

    def planner_factory(request: dict):
        if "current" not in request:
            calls["decomposition"] += 1
            return _candidate(request)
        if request.get("advisory") is None:
            calls["pre"] += 1
            return deepcopy(request["current"]["candidate"])  # deliberate NO_PROGRESS
        calls["post"] += 1
        advisory_seen.update(deepcopy(request["advisory"]))
        candidate = deepcopy(request["current"]["candidate"])
        candidate["stages"][1]["capability_id"] = request["advisory"]["suggested_capability_ids"][0]
        return candidate

    def advisor_factory(request: dict):
        calls["advisor"] += 1
        return _advisor_response(suggested="core.log")

    service = CanonicalApplicationRunService()
    result = run_generalized_multi_stage_self_authoring_product(
        _request(tmp_path),
        default_registry(),
        decomposition_provider=_provider(PLANNER_PROVIDER_ID, PLANNER_MODEL_ID, planner_factory),
        replanning_provider=_provider(PLANNER_PROVIDER_ID, PLANNER_MODEL_ID, planner_factory),
        advisor_provider=_provider(ADVISOR_PROVIDER_ID, ADVISOR_MODEL_ID, advisor_factory),
        application_service=service,
    )
    assert result.ok is True, result.to_dict()
    assert calls == {"decomposition": 1, "pre": 1, "post": 1, "advisor": 1}
    assert result.pre_advisor_replanning is not None
    assert result.pre_advisor_replanning.terminal_reason == "NO_PROGRESS"
    assert result.advisor_escalation is not None and result.advisor_escalation.ok is True
    assert result.advisor_escalation.consultation_index == 1
    assert result.replanning is not None and result.replanning.terminal_reason == "READY"
    assert advisory_seen["schema"] == TYPED_ADVISOR_CONTEXT_SCHEMA
    assert advisory_seen["authority"]["advisory_only"] is True
    assert result.canonical_outcome is not None
    receipt = result.canonical_outcome.receipt
    assert receipt.ok is True and receipt.standard_compiler is True
    assert receipt.unique_runner is True and receipt.second_runner is False
    assert result.canonical_outcome.direct_runner_fallback is False
    assert service.active_run_ids() == ()

    saved = load_blueprint_v2(_request(tmp_path).target_path())
    assert [n.spec for n in saved.nodes] == ["core.start", "core.log", "core.log"]
    meta = saved.meta["generalized_multi_stage_self_authoring_product"]
    assert meta["advisor_escalation_performed"] is True
    assert meta["advisor_consultation_index"] == 1
    assert meta["advisor_request_sha256"]
    assert meta["advisor_response_sha256"]
    assert meta["advisor_advice_persisted"] is False
    serialized = saved.to_dict() if hasattr(saved, "to_dict") else saved.meta
    persisted = repr(serialized)
    assert "Use an already registered logging capability" not in persisted
    assert "Replace only the unresolved stage" not in persisted
    assert "如果能力缺失先咨询" not in persisted


def test_phase18a_advisor_clarification_or_bad_suggestion_never_materializes(tmp_path: Path) -> None:
    def planner(request: dict):
        if "current" not in request:
            return _candidate(request)
        if request.get("advisory"):
            candidate = deepcopy(request["current"]["candidate"])
            candidate["stages"][1]["capability_id"] = "still.not.present"
            return candidate
        return deepcopy(request["current"]["candidate"])

    clarify_path = tmp_path / "clarify.blueprint_v2.json"
    clarify = run_generalized_multi_stage_self_authoring_product(
        _request(tmp_path, target_blueprint_path=clarify_path),
        default_registry(),
        decomposition_provider=_provider(PLANNER_PROVIDER_ID, PLANNER_MODEL_ID, planner),
        replanning_provider=_provider(PLANNER_PROVIDER_ID, PLANNER_MODEL_ID, planner),
        advisor_provider=_provider(ADVISOR_PROVIDER_ID, ADVISOR_MODEL_ID, lambda _: _advisor_response(clarify=True)),
    )
    assert clarify.ok is False
    assert clarify.error_code == "PHASE18A_ADVISOR_CLARIFICATION_REQUIRED"
    assert clarify_path.exists() is False

    bad_path = tmp_path / "bad-suggestion.blueprint_v2.json"
    bad = run_generalized_multi_stage_self_authoring_product(
        _request(tmp_path, target_blueprint_path=bad_path),
        default_registry(),
        decomposition_provider=_provider(PLANNER_PROVIDER_ID, PLANNER_MODEL_ID, planner),
        replanning_provider=_provider(PLANNER_PROVIDER_ID, PLANNER_MODEL_ID, planner),
        advisor_provider=_provider(ADVISOR_PROVIDER_ID, ADVISOR_MODEL_ID, lambda _: _advisor_response(suggested="still.not.present")),
    )
    assert bad.ok is False
    assert bad.error_code == "PHASE18A_ADVISORY_REPLANNING_UNRESOLVED"
    assert bad_path.exists() is False


def test_phase18a_worker_schema_and_architecture_remain_advisory_only() -> None:
    from provider_workers import ollama_goal_model_worker as worker

    schema = worker._candidate_json_schema({"schema_id": TYPED_ADVISOR_RESPONSE_SCHEMA})
    assert schema["properties"]["schema"]["enum"] == [TYPED_ADVISOR_RESPONSE_SCHEMA]
    assert schema["additionalProperties"] is False
    instructions = worker._system_instructions({"schema_id": TYPED_ADVISOR_RESPONSE_SCHEMA}, schema).lower()
    assert "advisor" in instructions
    assert "runtimeplan" in instructions or "runtime plan" in instructions
    assert "do not" in instructions

    for rel in (
        "automation_studio/typed_advisor_escalation.py",
        "automation_studio/generalized_multi_stage_self_authoring_product.py",
    ):
        tree = ast.parse((ROOT / rel).read_text(encoding="utf-8"))
        imports = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports.update(item.name for item in node.names)
            elif isinstance(node, ast.ImportFrom):
                imports.add(node.module or "")
        assert "automation_studio.runtime_plan.runner" not in imports
        assert all(not item.endswith("semantic_action_executor") for item in imports)


def test_phase18a_resident_inbox_opt_in_resolves_separate_advisor_then_existing_host(tmp_path: Path) -> None:
    import time
    from automation_studio.resident_application_host import HOST_STATE_IDLE, ResidentApplicationHost
    from automation_studio.resident_request_inbox import (
        AUTHORING_MODE_GENERALIZED_MULTI_STAGE,
        REQUEST_RUN_ACCEPTED,
        ResidentNaturalLanguageGoalRequest,
        ResidentRequestInbox,
        ResidentRunOptions,
    )

    seed = ROOT / "examples" / "phase13d_learned_behavior_reuse_product_gate" / "environment_seed.blueprint_v2.json"

    def planner(request: dict):
        if "current" not in request:
            candidate = _candidate(request)
            candidate["stages"][0]["capability_id"] = "core.log"
            return candidate
        if request.get("advisory"):
            candidate = deepcopy(request["current"]["candidate"])
            candidate["stages"][1]["capability_id"] = request["advisory"]["suggested_capability_ids"][0]
            return candidate
        return deepcopy(request["current"]["candidate"])

    planner_provider = _provider(PLANNER_PROVIDER_ID, PLANNER_MODEL_ID, planner)
    advisor_provider = _provider(
        ADVISOR_PROVIDER_ID, ADVISOR_MODEL_ID, lambda _: _advisor_response(suggested="core.log")
    )

    class Providers:
        def diagnostics(self):
            return {"registry_blocked": False}
        def resolve(self, provider_id: str, model_id: str):
            if (provider_id, model_id) == (PLANNER_PROVIDER_ID, PLANNER_MODEL_ID):
                return planner_provider
            if (provider_id, model_id) == (ADVISOR_PROVIDER_ID, ADVISOR_MODEL_ID):
                return advisor_provider
            return None

    host = ResidentApplicationHost(journal_path=tmp_path / "resident.json")
    inbox = ResidentRequestInbox(host, registry=default_registry(), provider_host=Providers())  # type: ignore[arg-type]
    result = inbox.submit(
        ResidentNaturalLanguageGoalRequest(
            seed_blueprint_path=seed,
            target_blueprint_path=tmp_path / "resident_phase18a.blueprint_v2.json",
            raw_goal_text="依次执行三个已有诊断阶段；能力缺失时咨询后重新规划。",
            locale="zh-CN",
            authoring_mode=AUTHORING_MODE_GENERALIZED_MULTI_STAGE,
            provider_id=PLANNER_PROVIDER_ID,
            model_id=PLANNER_MODEL_ID,
            enable_advisor_escalation=True,
            advisor_provider_id=ADVISOR_PROVIDER_ID,
            advisor_model_id=ADVISOR_MODEL_ID,
            max_consultations=1,
            request_id="request.phase18a.resident",
            run=ResidentRunOptions(
                execution_mode="dry_run",
                skip_wait=True,
                max_steps=64,
                requested_run_id="run.phase18a.resident",
                source_surface="phase18a_test",
            ),
        )
    )
    assert result.accepted is True, result.to_dict()
    assert result.reason == REQUEST_RUN_ACCEPTED
    assert result.advisor_escalation_performed is True
    assert result.advisor_consultations_used == 1
    assert result.advisor_trigger == "REPLANNING_NO_PROGRESS"
    assert result.to_dict()["advisor_response_persisted"] is False

    deadline = time.monotonic() + 4.0
    while time.monotonic() < deadline:
        health = host.health()
        if health.state == HOST_STATE_IDLE and not health.run_thread_alive:
            break
        time.sleep(0.005)
    snapshot = host.snapshot("run.phase18a.resident")
    assert snapshot is not None and snapshot.terminal is True
    assert dict(snapshot.receipt_summary).get("unique_runner") is True
    host.shutdown()


def test_phase18a_resident_cli_exposes_explicit_opt_in_advisor_budget() -> None:
    from automation_studio.resident_local_control_cli import _parser
    args = _parser().parse_args([
        "submit-goal", "seed.json", "target.json", "goal",
        "--authoring-mode", "GENERALIZED_MULTI_STAGE",
        "--provider-id", PLANNER_PROVIDER_ID,
        "--model-id", PLANNER_MODEL_ID,
        "--enable-advisor-escalation",
        "--advisor-provider-id", ADVISOR_PROVIDER_ID,
        "--advisor-model-id", ADVISOR_MODEL_ID,
        "--advisor-timeout-ms", "7000",
        "--max-consultations", "2",
    ])
    assert args.enable_advisor_escalation is True
    assert args.advisor_provider_id == ADVISOR_PROVIDER_ID
    assert args.advisor_model_id == ADVISOR_MODEL_ID
    assert args.advisor_timeout_ms == 7000
    assert args.max_consultations == 2


def test_phase18a_failed_live_provider_preserves_request_provenance_elapsed_and_detail() -> None:
    catalog = build_capability_catalog_snapshot(default_registry())

    class _FailingBoundedProvider:
        def invoke_bounded(self, request: dict, timeout_ms: int):
            return (
                ConstrainedGoalModelProviderResult(
                    ok=False,
                    provider_id=ADVISOR_PROVIDER_ID,
                    model_id=ADVISOR_MODEL_ID,
                    request_id=request["request_id"],
                    candidate={},
                    candidate_count=0,
                    finish_reason="provider_error",
                    schema_constrained=True,
                    error_code="OLLAMA_GOAL_MODEL_PROVIDER_ERROR",
                    detail="HTTP Error 500: grammar conversion failed",
                ),
                432,
                False,
                None,
            )

    result = consult_typed_advisor(
        root_goal_id="goal.phase18a.provider-diagnostics",
        goal_text="repair missing capability",
        locale="en-US",
        trigger=TRIGGER_CAPABILITY_GAP,
        current_plan_id="plan",
        current_candidate={"entry_stage_id": "x", "stages": [], "connections": []},
        gaps=(CapabilityGap("x", "CAPABILITY_NOT_FOUND", "missing"),),
        catalog=catalog,
        provider=_FailingBoundedProvider(),
        provider_id=ADVISOR_PROVIDER_ID,
        model_id=ADVISOR_MODEL_ID,
        timeout_ms=1000,
    )
    assert result.ok is False
    assert result.error_code == "OLLAMA_GOAL_MODEL_PROVIDER_ERROR"
    assert result.provider_elapsed_ms == 432
    assert result.request_id.startswith("typed_advisor_consultation.")
    assert len(result.request_sha256) == 64
    assert "grammar conversion failed" in result.detail
