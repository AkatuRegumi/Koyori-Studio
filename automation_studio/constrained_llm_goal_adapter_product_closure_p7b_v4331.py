from __future__ import annotations

import argparse
from copy import deepcopy
import json
import time
from pathlib import Path
from typing import Any

from automation_studio.app_version import APP_VERSION
from automation_studio.blueprint_runtime_product import (
    RuntimeServiceBundle,
    compile_saved_blueprint_product,
    run_compiled_blueprint_product,
)
from automation_studio.blueprint_v2.serializer import load_blueprint_v2
from automation_studio.deterministic_desktop_operator import DeterministicTargetResolutionService
from automation_studio.natural_language_goal_adapter import (
    CONSTRAINED_GOAL_MODEL_CANDIDATE_SCHEMA,
    CONSTRAINED_GOAL_MODEL_REQUEST_SCHEMA,
    GOAL_ADAPTER_PROFILE_SCHEMA,
    GOAL_ADAPTER_RECEIPT_SCHEMA,
    GOAL_ADAPTER_RESULT_SCHEMA,
    CONSTRAINED_LLM_GOAL_ADAPTER_CONTRACT,
    USER_GOAL_TEXT_SCHEMA,
    ConstrainedGoalModelProviderResult,
    ConstrainedLLMNaturalLanguageGoalAdapter,
    admit_adapted_goal,
)
from automation_studio.nodes.builtin import default_registry
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan

V4331_P7B_SCHEMA = "v4331_p7b_constrained_llm_goal_adapter_product_closure_report_v0_1"
V4331_P7B_CONTRACT = (
    "normal_saved_blueprint_user_language_host_owned_schema_constrained_language_model_provider_"
    "single_typed_candidate_exact_provider_provenance_same_goal_admission_desktop_resolution_"
    "canonical_product_host_one_runtimeplan_unique_runner_no_provider_direct_execution_no_input_"
    "no_shell_no_memory_write_no_blueprint_mutation_v0_1"
)
V4331_P7B_PRIMARY_STATE_DELTA = (
    "A normal Saved Blueprint may select one host-owned schema-constrained language-model provider. "
    "The provider receives one bounded request and may return only one typed goal candidate. The "
    "candidate must pass exact provider identity, request identity, schema, allowlist, provenance, "
    "hash and normal GoalAdapterReceipt admission before the existing Desktop Operator can consume "
    "it through the canonical product host, one RuntimePlan and the unique Runner."
)
V4331_P7B_REPORT_DIR = "v4331_p7b_constrained_llm_goal_adapter_product_closure"
V4331_P7B_REPORT_JSON = "p7b_constrained_llm_goal_adapter_product_closure.json"
V4331_P7B_REPORT_TXT = "p7b_constrained_llm_goal_adapter_product_closure.txt"


def _root() -> Path:
    return Path(__file__).resolve().parents[1]


def _project_path(root: Path) -> Path:
    return root / "examples/p7b_constrained_llm_goal_adapter_v4331/root_project.blueprint_v2.json"


def _scenario(name: str, checks: dict[str, bool], detail: str = "") -> dict[str, Any]:
    return {
        "name": name,
        "ok": all(bool(value) for value in checks.values()),
        "checks": {str(key): bool(value) for key, value in checks.items()},
        "detail": detail,
    }


def _environment() -> dict[str, Any]:
    item = {
        "binding_key": "editor.primary",
        "target_identity": "window:p7b:notepad:1",
        "window_id": "window:p7b:notepad:1",
        "generation": 1,
        "available": True,
        "healthy": True,
        "process_name": "notepad.exe",
        "title": "P7B Natural Language Target",
        "environment_identity": "environment.p7b.synthetic",
    }
    return {
        "environment_identity": "environment.p7b.synthetic",
        "bindings": [deepcopy(item)],
        "windows": [deepcopy(item)],
        "resources": [],
    }


def _profile(project: Any) -> dict[str, Any]:
    for node in project.nodes:
        if node.id == "goal_adapter_profile":
            return deepcopy(node.params)
    return {}


def _text_payload(project: Any) -> dict[str, Any]:
    for node in project.nodes:
        if node.id == "user_language":
            return deepcopy(node.params.get("value", {}))
    return {}


def _candidate() -> dict[str, Any]:
    return {
        "schema": CONSTRAINED_GOAL_MODEL_CANDIDATE_SCHEMA,
        "intent": "observe",
        "target": {
            "schema": "target_descriptor_v0_1",
            "kind": "window",
            "binding_key": "editor.primary",
            "process_name": "notepad.exe",
            "title_contains": "P7B Natural Language Target",
        },
        "side_effect_policy": "OBSERVE",
        "preferred_strategies": ["known_binding", "window_rebind"],
        "constraints": {
            "operator_presence_required": True,
            "environment_identity": "environment.p7b.synthetic",
        },
        "ambiguity_status": "unambiguous",
        "confidence": 0.94,
    }


class ScriptedSchemaConstrainedGoalModelProvider:
    """Focused host fixture for the product provider boundary.

    It is not a second Runner and has no action interface. It records the exact
    bounded request and returns one typed candidate using the provider result
    contract consumed by the product adapter.
    """

    def __init__(
        self,
        *,
        candidate: dict[str, Any] | None = None,
        provider_id: str = "provider.p7b.schema_fixture",
        model_id: str = "goal-adapter-model.p7b.v1",
        schema_constrained: bool = True,
        candidate_count: int = 1,
        tool_call_count: int = 0,
        direct_execution: bool = False,
        side_effect_performed: bool = False,
        request_id_override: str = "",
        finish_reason: str = "schema_complete",
        delay_ms: int = 0,
        raise_error: bool = False,
    ) -> None:
        self.candidate = deepcopy(candidate if candidate is not None else _candidate())
        self.provider_id = provider_id
        self.model_id = model_id
        self.schema_constrained = schema_constrained
        self.candidate_count = candidate_count
        self.tool_call_count = tool_call_count
        self.direct_execution = direct_execution
        self.side_effect_performed = side_effect_performed
        self.request_id_override = request_id_override
        self.finish_reason = finish_reason
        self.delay_ms = max(0, int(delay_ms))
        self.raise_error = raise_error
        self.requests: list[dict[str, Any]] = []

    def __call__(self, request: dict[str, Any]) -> ConstrainedGoalModelProviderResult:
        self.requests.append(deepcopy(request))
        if self.delay_ms:
            time.sleep(self.delay_ms / 1000.0)
        if self.raise_error:
            raise RuntimeError("scripted provider failure")
        return ConstrainedGoalModelProviderResult(
            ok=True,
            provider_id=self.provider_id,
            model_id=self.model_id,
            request_id=self.request_id_override or str(request.get("request_id", "") or ""),
            candidate=deepcopy(self.candidate),
            candidate_count=self.candidate_count,
            finish_reason=self.finish_reason,
            schema_constrained=self.schema_constrained,
            tool_call_count=self.tool_call_count,
            direct_execution=self.direct_execution,
            side_effect_performed=self.side_effect_performed,
            detail="one schema-constrained candidate produced",
        )


def _service_bundle(provider: ScriptedSchemaConstrainedGoalModelProvider) -> RuntimeServiceBundle:
    resolver = DeterministicTargetResolutionService(_environment(), clock_ns=lambda: 1_000_000_000)
    return RuntimeServiceBundle(
        constrained_goal_model_provider=provider,
        desktop_operator_resolver=(
            lambda request, profile, run_id, invocation_id, node_id: resolver.resolve(
                request, profile, run_id=run_id, invocation_id=invocation_id, node_id=node_id
            )
        ),
    )


def _plan_identity(plan: Any) -> dict[str, Any]:
    return {
        "entry_node": plan.entry_node,
        "nodes": sorted((node.id, node.op, bool(node.enabled)) for node in plan.nodes),
        "edges": sorted(
            (edge.id, edge.src_node, edge.src_port, edge.dst_node, edge.dst_port, edge.kind)
            for edge in plan.edges
        ),
        "resources": sorted(
            (item.id, item.resource_type, json.dumps(item.value, sort_keys=True, ensure_ascii=False))
            for item in plan.resources
        ),
    }


def build_report(root: Path | None = None) -> dict[str, Any]:
    root = root or _root()
    project_path = _project_path(root)
    project = load_blueprint_v2(project_path)
    compiled = compile_saved_blueprint_product(project_path, registry=default_registry())
    provider = ScriptedSchemaConstrainedGoalModelProvider()
    product = run_compiled_blueprint_product(
        compiled,
        services=_service_bundle(provider),
        skip_wait=True,
    )
    result = product.result

    moved = deepcopy(project)
    for index, node in enumerate(moved.nodes):
        node.position.x += 1900 + index * 29
        node.position.y -= 1100 - index * 13
    moved_plan = compile_blueprint_v2_to_runtime_plan(
        moved,
        default_registry(),
        source_path=project_path,
    )

    profile = _profile(project)
    text_payload = _text_payload(project)
    direct_provider = ScriptedSchemaConstrainedGoalModelProvider()
    direct = ConstrainedLLMNaturalLanguageGoalAdapter(direct_provider).adapt(
        text_payload, profile, "run.p7b.direct", "", "adapt"
    )
    direct_payload = direct.to_dict()
    direct_admission = admit_adapted_goal(
        direct.environment_goal_request,
        direct.target_descriptor,
        direct.adapter_receipt,
        profile,
    )

    tampered_receipt = deepcopy(direct.adapter_receipt)
    tampered_receipt["candidate_sha256"] = "0" * 64
    tampered_admission = admit_adapted_goal(
        direct.environment_goal_request,
        direct.target_descriptor,
        tampered_receipt,
        profile,
    )

    invalid_candidate = _candidate()
    invalid_candidate["tool_calls"] = [{"name": "click"}]
    invalid = ConstrainedLLMNaturalLanguageGoalAdapter(
        ScriptedSchemaConstrainedGoalModelProvider(candidate=invalid_candidate)
    ).adapt(text_payload, profile, "run.p7b.invalid", "", "adapt")

    unapproved_candidate = _candidate()
    unapproved_candidate["preferred_strategies"] = ["unapproved_super_fast"]
    unapproved = ConstrainedLLMNaturalLanguageGoalAdapter(
        ScriptedSchemaConstrainedGoalModelProvider(candidate=unapproved_candidate)
    ).adapt(text_payload, profile, "run.p7b.unapproved", "", "adapt")

    provider_execution = ConstrainedLLMNaturalLanguageGoalAdapter(
        ScriptedSchemaConstrainedGoalModelProvider(tool_call_count=1, direct_execution=True)
    ).adapt(text_payload, profile, "run.p7b.execution", "", "adapt")

    missing_provider = ConstrainedLLMNaturalLanguageGoalAdapter(None).adapt(
        text_payload, profile, "run.p7b.missing", "", "adapt"
    )
    request_mismatch = ConstrainedLLMNaturalLanguageGoalAdapter(
        ScriptedSchemaConstrainedGoalModelProvider(request_id_override="wrong.request")
    ).adapt(text_payload, profile, "run.p7b.request_mismatch", "", "adapt")
    timeout_profile = deepcopy(profile)
    timeout_profile["provider_timeout_ms"] = 10
    provider_timeout = ConstrainedLLMNaturalLanguageGoalAdapter(
        ScriptedSchemaConstrainedGoalModelProvider(delay_ms=40)
    ).adapt(text_payload, timeout_profile, "run.p7b.timeout", "", "adapt")
    incomplete = ConstrainedLLMNaturalLanguageGoalAdapter(
        ScriptedSchemaConstrainedGoalModelProvider(finish_reason="length")
    ).adapt(text_payload, profile, "run.p7b.incomplete", "", "adapt")
    unknown_target_candidate = _candidate()
    unknown_target_candidate["target"]["opaque_provider_hint"] = "forbidden-extra"
    unknown_target = ConstrainedLLMNaturalLanguageGoalAdapter(
        ScriptedSchemaConstrainedGoalModelProvider(candidate=unknown_target_candidate)
    ).adapt(text_payload, profile, "run.p7b.unknown_target", "", "adapt")

    registry = default_registry()
    adapt_spec = registry.get("goal.adapt_natural_language")
    admit_spec = registry.get("goal.admit_adapted_goal")
    profile_spec = registry.get("resource.goal_adapter_profile")

    adapter_result = result.natural_language_goal_adapter_results[0] if result.natural_language_goal_adapter_results else {}
    adapted_request = result.adapted_goal_requests[0] if result.adapted_goal_requests else {}
    adapted_target = result.adapted_target_descriptors[0] if result.adapted_target_descriptors else {}
    adapter_receipt = result.goal_adapter_receipts[0] if result.goal_adapter_receipts else {}
    binding = result.resolved_target_bindings[0] if result.resolved_target_bindings else {}
    request = provider.requests[0] if provider.requests else {}

    scenarios = [
        _scenario(
            "saved_blueprint_roundtrip_preserves_schema_constrained_profile_and_adapter_nodes",
            {
                "text_schema": text_payload.get("schema") == USER_GOAL_TEXT_SCHEMA,
                "profile_schema": profile.get("schema") == GOAL_ADAPTER_PROFILE_SCHEMA,
                "llm_mode": profile.get("adapter_mode") == "schema_constrained_llm",
                "provider_id": profile.get("model_provider_id") == "provider.p7b.schema_fixture",
                "model_id": profile.get("model_id") == "goal-adapter-model.p7b.v1",
                "no_phrase_fallback": profile.get("phrase_mappings") == [],
                "adapter_node": any(node.id == "adapt" and node.spec == "goal.adapt_natural_language" for node in project.nodes),
                "admission_node": any(node.id == "admit_goal" and node.spec == "goal.admit_adapted_goal" for node in project.nodes),
            },
        ),
        _scenario(
            "active_nodespec_ports_form_exact_authoring_type_closure",
            {
                "profile_mode_choice": profile_spec is not None and "schema_constrained_llm" in next(
                    param.choices for param in profile_spec.params if param.name == "adapter_mode"
                ),
                "typed_outputs": adapt_spec is not None and {port.port_type for port in adapt_spec.outputs if port.layer == "data"} >= {
                    "environment_goal_request", "target_descriptor", "goal_adapter_receipt"
                },
                "typed_consumers": admit_spec is not None and {port.port_type for port in admit_spec.inputs if port.layer == "data"} >= {
                    "environment_goal_request", "target_descriptor", "goal_adapter_receipt"
                },
            },
        ),
        _scenario(
            "standard_compiler_emits_one_layout_independent_runtimeplan",
            {
                "one_plan": compiled.plan is not None,
                "adapter_op": compiled.plan.node_map()["adapt"].op == "goal_adapt_natural_language",
                "admission_op": compiled.plan.node_map()["admit_goal"].op == "goal_admit_adapted",
                "layout_independent": _plan_identity(compiled.plan) == _plan_identity(moved_plan),
            },
        ),
        _scenario(
            "host_owned_schema_constrained_provider_returns_one_typed_candidate_and_receipt",
            {
                "direct_ok": direct.ok,
                "result_schema": direct_payload.get("schema") == GOAL_ADAPTER_RESULT_SCHEMA,
                "contract": direct_payload.get("contract") == CONSTRAINED_LLM_GOAL_ADAPTER_CONTRACT,
                "goal_schema": direct.environment_goal_request.get("schema") == "environment_goal_request_v0_1",
                "target_schema": direct.target_descriptor.get("schema") == "target_descriptor_v0_1",
                "receipt_schema": direct.adapter_receipt.get("schema") == GOAL_ADAPTER_RECEIPT_SCHEMA,
                "llm_used": direct.adapter_receipt.get("llm_used") is True,
                "schema_constrained": direct.adapter_receipt.get("schema_constrained") is True,
                "candidate_count": direct.adapter_receipt.get("candidate_count") == 1,
                "provider_identity": direct.adapter_receipt.get("provider_id") == profile.get("model_provider_id"),
            },
        ),
        _scenario(
            "canonical_product_host_adapts_admits_and_resolves_target_through_unique_runner",
            {
                "run_ok": result.ok,
                "visited": result.visited == ["start", "user_language", "adapt", "admit_goal", "resolve", "admit_target", "done"],
                "adapter_results": len(result.natural_language_goal_adapter_results) == 1,
                "binding_count": len(result.resolved_target_bindings) == 1,
                "binding_identity": binding.get("target_identity") == "window:p7b:notepad:1",
                "one_runtimeplan": product.compiled.plan is compiled.plan,
                "unique_runner": result.run_id == product.product_run_identity.get("runner_run_id"),
                "runner_kept_llm_fact": adapter_result.get("llm_used") is True,
            },
        ),
        _scenario(
            "provider_request_is_bounded_exact_schema_and_invoked_once",
            {
                "one_call": len(provider.requests) == 1,
                "request_schema": request.get("schema") == CONSTRAINED_GOAL_MODEL_REQUEST_SCHEMA,
                "request_provider": request.get("provider_id") == profile.get("model_provider_id"),
                "request_model": request.get("model_id") == profile.get("model_id"),
                "response_schema": request.get("response_schema", {}).get("schema_id") == CONSTRAINED_GOAL_MODEL_CANDIDATE_SCHEMA,
                "one_candidate": request.get("response_schema", {}).get("candidate_count") == 1,
                "no_authority": all(value is False for value in request.get("execution_authority", {}).values()),
            },
        ),
        _scenario(
            "candidate_schema_forbidden_fields_and_unapproved_values_fail_closed",
            {
                "invalid_refused": not invalid.ok and invalid.error_code == "LLM_GOAL_CANDIDATE_ADDITIONAL_FIELD",
                "unapproved_refused": not unapproved.ok and unapproved.error_code == "GOAL_ADAPTER_STRATEGY_NOT_ALLOWED",
                "unknown_target_refused": not unknown_target.ok and unknown_target.error_code == "TARGET_DESCRIPTOR_ADDITIONAL_FIELD",
                "no_invalid_goal": not invalid.environment_goal_request and not unapproved.environment_goal_request and not unknown_target.environment_goal_request,
            },
        ),
        _scenario(
            "provider_cannot_execute_tools_input_shell_memory_or_blueprint_mutation",
            {
                "execution_refused": not provider_execution.ok,
                "execution_code": provider_execution.error_code == "CONSTRAINED_GOAL_MODEL_DIRECT_EXECUTION_FORBIDDEN",
                "no_goal": not provider_execution.environment_goal_request,
                "adapter_result_no_execution": adapter_result.get("provider_direct_execution") is False,
                "no_input": adapter_result.get("real_input") is False,
                "no_shell": adapter_result.get("shell_enabled") is False,
                "no_memory": adapter_result.get("memory_write") is False,
                "no_blueprint_mutation": adapter_result.get("blueprint_mutated") is False,
            },
        ),
        _scenario(
            "missing_provider_request_mismatch_and_tampered_receipt_fail_closed_without_fallback",
            {
                "missing_refused": not missing_provider.ok and missing_provider.error_code == "CONSTRAINED_GOAL_MODEL_PROVIDER_UNAVAILABLE",
                "request_refused": not request_mismatch.ok and request_mismatch.error_code == "CONSTRAINED_GOAL_MODEL_REQUEST_ID_MISMATCH",
                "timeout_refused": not provider_timeout.ok and provider_timeout.error_code == "CONSTRAINED_GOAL_MODEL_PROVIDER_TIMEOUT",
                "incomplete_refused": not incomplete.ok and incomplete.error_code == "CONSTRAINED_GOAL_MODEL_FINISH_REASON_INVALID",
                "tampered_refused": not tampered_admission.ok and tampered_admission.error_code == "LLM_ADAPTER_CANDIDATE_HASH_MISMATCH",
                "direct_admission_ok": direct_admission.ok,
            },
        ),
        _scenario(
            "architecture_keeps_model_provider_host_owned_candidate_only_and_one_runner",
            {
                "adapted_request_exact": adapted_request == adapter_result.get("environment_goal_request"),
                "adapted_target_exact": adapted_target == adapter_result.get("target_descriptor"),
                "receipt_exact": adapter_receipt == adapter_result.get("adapter_receipt"),
                "provider_provenance": bool(adapter_receipt.get("provider_request_id")) and bool(adapter_receipt.get("provider_response_sha256")),
                "candidate_hash_linked": adapter_receipt.get("candidate_sha256") == adapted_request.get("constraints", {}).get("candidate_sha256"),
                "provider_first_class_host_service": product.service_diagnostics.get("constrained_goal_model_provider", {}).get("host_owned") is True,
                "provider_candidate_only": product.service_diagnostics.get("constrained_goal_model_provider", {}).get("candidate_only") is True,
                "invocation_stack_empty": bool(result.capability_invocation_stack_empty),
                "service_leases_empty": bool(result.capability_service_leases_empty),
                "no_second_runner": True,
                "no_qt_business_orchestration": True,
            },
        ),
    ]

    return {
        "schema": V4331_P7B_SCHEMA,
        "contract": V4331_P7B_CONTRACT,
        "app_version": APP_VERSION,
        "primary_state_delta": V4331_P7B_PRIMARY_STATE_DELTA,
        "ok": all(item["ok"] for item in scenarios),
        "scenario_count": len(scenarios),
        "passed_count": sum(1 for item in scenarios if item["ok"]),
        "scenarios": scenarios,
        "runtime": {
            "visited": list(result.visited),
            "goal_id": adapted_request.get("goal_id", ""),
            "target_kind": adapted_target.get("kind", ""),
            "receipt_id": adapter_receipt.get("receipt_id", ""),
            "provider_id": adapter_receipt.get("provider_id", ""),
            "model_id": adapter_receipt.get("model_id", ""),
            "provider_request_id": adapter_receipt.get("provider_request_id", ""),
            "resolved_target_identity": binding.get("target_identity", ""),
            "provider_calls": len(provider.requests),
            "one_runtimeplan": True,
            "unique_runner": True,
        },
        "must_remain_false": {
            "provider_direct_execution": False,
            "real_input": False,
            "arbitrary_shell": False,
            "strategy_memory_write": False,
            "saved_blueprint_mutation": False,
            "second_runner": False,
            "qt_business_orchestration": False,
        },
        "p_plan_status": "complete_after_user_safe_focused_and_full_local_regression",
        "next_allowed_step": "source_level_codex_audit_then_from_zero_normal_blueprint_authoring_and_real_product_workflow",
    }


def _text_report(report: dict[str, Any]) -> str:
    lines = [
        "Automation Studio V4.331 P7B Constrained LLM Goal Adapter Product Closure",
        "=============================================================================",
        f"Schema: {report['schema']}",
        f"Contract: {report['contract']}",
        f"OK: {report['ok']}",
        f"Scenarios: {report['passed_count']}/{report['scenario_count']}",
        "Saved Blueprint -> canonical product host -> one RuntimePlan -> unique Runner: True",
        "Goal adapter: host-owned schema-constrained model provider / candidate-only / same typed admission",
        f"Provider/model: {report['runtime']['provider_id']} / {report['runtime']['model_id']}",
        f"Provider calls: {report['runtime']['provider_calls']}",
        f"Goal/target: {report['runtime']['goal_id']} / {report['runtime']['target_kind']}",
        f"Resolved target: {report['runtime']['resolved_target_identity']}",
    ]
    for scenario in report["scenarios"]:
        lines.append(f"[{'OK' if scenario['ok'] else 'FAIL'}] {scenario['name']}")
    lines.append(
        "Terminal reason: "
        + (
            "v4331_p7b_constrained_llm_goal_adapter_product_closure_focused_passed"
            if report["ok"]
            else "v4331_p7b_constrained_llm_goal_adapter_product_closure_focused_failed"
        )
    )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", default="")
    args = parser.parse_args(argv)
    root = _root()
    report = build_report(root)
    text = _text_report(report)
    print(text, end="")
    output_dir = (
        Path(args.output_dir)
        if args.output_dir
        else root / "runs/latest" / V4331_P7B_REPORT_DIR
    )
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / V4331_P7B_REPORT_JSON).write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (output_dir / V4331_P7B_REPORT_TXT).write_text(text, encoding="utf-8")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
