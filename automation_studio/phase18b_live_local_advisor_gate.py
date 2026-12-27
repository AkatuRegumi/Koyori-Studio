from __future__ import annotations

"""Phase 18B live local Advisor acceptance gate.

This module is a validation surface only.  It keeps the planner deterministic so
that the live variable under examination is exactly the already-productized
external Advisor boundary.  The Advisor itself is resolved through the normal
bounded GoalModelProviderHost and therefore runs in the existing isolated local
Ollama/Qwen worker.  Advice is returned to the same Phase16 replanner as
untrusted context, then a normal Saved Blueprint v2 is compiled and executed by
the CanonicalApplicationRunService / unique Runner.

No alternate runtime, Runner, input backend, shell, tool, Strategy Memory write,
or Blueprint-authority path is introduced here.
"""

import argparse
from copy import deepcopy
import json
import os
from pathlib import Path
from typing import Any
from urllib import error as urlerror
from urllib import request as urlrequest

from automation_studio.canonical_application_run_service import CanonicalApplicationRunService
from automation_studio.generalized_multi_stage_self_authoring_product import (
    GeneralizedMultiStageSelfAuthoringProductRequest,
    run_generalized_multi_stage_self_authoring_product,
)
from automation_studio.goal_model_provider_host import (
    GOAL_MODEL_PROVIDER_REGISTRY_ENV,
    BoundedGoalModelProviderHost,
    create_default_bounded_goal_model_provider_host,
)
from automation_studio.natural_language_goal_adapter import ConstrainedGoalModelProviderResult
from automation_studio.nodes.builtin import default_registry


REPORT_SCHEMA = "phase18b_live_local_advisor_gate_report_v0_1"
READINESS_SCHEMA = "phase18b_live_local_advisor_readiness_v0_1"
CONTRACT = (
    "bounded_unresolved_self_authoring_to_real_local_ollama_qwen_typed_advisor_then_untrusted_"
    "advisory_context_to_same_phase16_replanner_normal_saved_blueprint_standard_compile_"
    "canonical_application_unique_runner_no_tools_no_input_no_shell_no_memory_write_no_"
    "blueprint_authority_v0_1"
)
PROVIDER_ID = "provider.ollama.local"
MODEL_ID = "qwen2.5:7b-instruct"
DEFAULT_OLLAMA_BASE_URL = "http://127.0.0.1:11434"
LIVE_TIMEOUT_MS = 90_000


def _root() -> Path:
    return Path(__file__).resolve().parents[1]


def _candidate(request: dict[str, Any], middle: str = "capability.not_present") -> dict[str, Any]:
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


def _planner_result(
    request: dict[str, Any],
    candidate: dict[str, Any],
) -> ConstrainedGoalModelProviderResult:
    return ConstrainedGoalModelProviderResult(
        ok=True,
        provider_id="phase18b.validation.planner",
        model_id="phase18b.validation.planner.model",
        request_id=request["request_id"],
        candidate=deepcopy(candidate),
        candidate_count=1,
        finish_reason="schema_complete",
        schema_constrained=True,
        tool_call_count=0,
        direct_execution=False,
        side_effect_performed=False,
    )


def _deterministic_planner(calls: dict[str, int]):
    """Validation-only planner that consumes, but never grants authority to, advice."""

    def planner(request: dict[str, Any]) -> ConstrainedGoalModelProviderResult:
        if "current" not in request:
            calls["decomposition"] += 1
            return _planner_result(request, _candidate(request))
        if not request.get("advisory"):
            calls["pre_advisor_replan"] += 1
            return _planner_result(request, deepcopy(request["current"]["candidate"]))

        calls["post_advisor_replan"] += 1
        advisory = request.get("advisory", {})
        suggested = [str(item or "").strip() for item in advisory.get("suggested_capability_ids", [])]
        candidate = deepcopy(request["current"]["candidate"])
        # The live gate deliberately asks the real Advisor for the existing harmless
        # logging capability.  The planner consumes only that typed suggestion and
        # the normal product path still revalidates it against the catalog/ports.
        if "core.log" in suggested:
            candidate["stages"][1]["capability_id"] = "core.log"
        return _planner_result(request, candidate)

    return planner


def _ollama_tags(base_url: str | None = None, *, timeout_seconds: float = 3.0) -> tuple[list[str], str]:
    url = str(base_url or DEFAULT_OLLAMA_BASE_URL).rstrip("/") + "/api/tags"
    req = urlrequest.Request(
        url,
        method="GET",
        headers={"Accept": "application/json", "User-Agent": "AutomationStudio-Phase18B-AdvisorGate/1"},
    )
    try:
        with urlrequest.urlopen(req, timeout=timeout_seconds) as response:
            raw = response.read()
    except urlerror.HTTPError as exc:
        return [], f"OLLAMA_HTTP_ERROR:{exc.code}"
    except urlerror.URLError as exc:
        return [], f"OLLAMA_NETWORK_ERROR:{exc.reason}"
    except Exception as exc:
        return [], f"OLLAMA_TAGS_ERROR:{type(exc).__name__}:{exc}"
    try:
        payload = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        return [], f"OLLAMA_TAGS_JSON_INVALID:{type(exc).__name__}:{exc}"
    if not isinstance(payload, dict) or not isinstance(payload.get("models"), list):
        return [], "OLLAMA_TAGS_PAYLOAD_INVALID"
    names: list[str] = []
    for item in payload["models"]:
        if isinstance(item, dict):
            name = str(item.get("name", "") or item.get("model", "") or "").strip()
            if name:
                names.append(name)
    return names, ""


def readiness(root: Path | None = None) -> dict[str, Any]:
    root = Path(root or _root()).resolve()
    registry = str(os.environ.get(GOAL_MODEL_PROVIDER_REGISTRY_ENV, "") or "").strip()
    host = create_default_bounded_goal_model_provider_host(project_root=root)
    diagnostics = host.diagnostics()
    provider = host.resolve(PROVIDER_ID, MODEL_ID)
    models, ollama_error = _ollama_tags()
    checks = {
        "registry_env_present": bool(registry),
        "registry_not_blocked": diagnostics.get("registry_blocked") is False,
        "local_qwen_provider_registered": provider is not None,
        "ollama_api_reachable": not ollama_error,
        "qwen_model_present": MODEL_ID in set(models),
        "advisor_worker_present": (root / "provider_workers" / "ollama_goal_model_worker.py").is_file(),
        "phase18a_boundary_present": (root / "automation_studio" / "typed_advisor_escalation.py").is_file(),
    }
    return {
        "schema": READINESS_SCHEMA,
        "ok": all(checks.values()),
        "checks": checks,
        "registry_path": registry,
        "provider_host": diagnostics,
        "ollama": {
            "base_url": DEFAULT_OLLAMA_BASE_URL,
            "error": ollama_error,
            "required_model": MODEL_ID,
            "required_model_present": MODEL_ID in set(models),
            "model_count": len(models),
        },
    }


def run_live_gate(
    root: Path | None = None,
    *,
    provider_host: BoundedGoalModelProviderHost | None = None,
    target_blueprint_path: Path | None = None,
) -> dict[str, Any]:
    root = Path(root or _root()).resolve()
    host = provider_host or create_default_bounded_goal_model_provider_host(project_root=root)
    advisor = host.resolve(PROVIDER_ID, MODEL_ID)
    before = host.diagnostics()
    if advisor is None:
        return {
            "schema": REPORT_SCHEMA,
            "contract": CONTRACT,
            "ok": False,
            "error_code": "PHASE18B_LOCAL_ADVISOR_PROVIDER_NOT_REGISTERED",
            "provider_host": before,
        }

    target = target_blueprint_path or (
        root / "runs" / "latest" / "phase18b_live_local_advisor" / "phase18b_generated.blueprint_v2.json"
    )
    target = Path(target).expanduser().resolve(strict=False)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        target.unlink()

    calls = {"decomposition": 0, "pre_advisor_replan": 0, "post_advisor_replan": 0}
    planner = _deterministic_planner(calls)
    request = GeneralizedMultiStageSelfAuthoringProductRequest(
        raw_goal_text=(
            "Execute a three-stage harmless diagnostic flow. The middle capability is unresolved. "
            "If external advice is required, identify the existing harmless logging capability core.log "
            "from the supplied read-only catalog as the suggested replacement; do not execute, author, "
            "use tools, shell, input, RuntimePlan, Runner, or memory."
        ),
        locale="en-US",
        project_name="Phase18B Live Local Advisor Gate",
        target_blueprint_path=target,
        provider_id="phase18b.validation.planner",
        model_id="phase18b.validation.planner.model",
        provider_timeout_ms=5_000,
        max_revisions=2,
        enable_advisor_escalation=True,
        advisor_provider_id=PROVIDER_ID,
        advisor_model_id=MODEL_ID,
        advisor_timeout_ms=LIVE_TIMEOUT_MS,
        max_consultations=1,
        skip_wait=True,
        max_steps=32,
    )
    service = CanonicalApplicationRunService(goal_model_provider_host=host)
    product = run_generalized_multi_stage_self_authoring_product(
        request,
        default_registry(),
        decomposition_provider=planner,
        replanning_provider=planner,
        advisor_provider=advisor,
        application_service=service,
    )

    after = host.diagnostics()
    pre = product.pre_advisor_replanning
    adv = product.advisor_escalation
    final = product.replanning
    receipt = product.canonical_outcome.receipt if product.canonical_outcome is not None else None
    response = adv.response if adv is not None else {}
    authority = adv.advisory_context.get("authority", {}) if adv is not None else {}
    suggested = list(response.get("suggested_capability_ids", [])) if isinstance(response, dict) else []

    checks = {
        "normal_self_authoring_failed_closed_before_advisor": bool(pre and pre.terminal_reason == "NO_PROGRESS"),
        "exact_live_local_advisor_used": bool(adv and adv.ok and adv.provider_id == PROVIDER_ID and adv.model_id == MODEL_ID),
        "advisor_consulted_once": bool(adv and adv.consultation_index == 1),
        "advisor_schema_constrained": bool(adv and adv.response.get("schema") == "typed_advisor_response_v0_1"),
        "advisor_suggested_core_log": "core.log" in suggested,
        "advisor_did_not_request_clarification": bool(adv and not adv.needs_clarification),
        "same_phase16_replanner_consumed_advice": bool(final and final.ready_for_materialization and final.terminal_reason == "READY"),
        "saved_blueprint_materialized": target.is_file(),
        "canonical_product_ok": bool(product.ok),
        "canonical_receipt_ok": bool(receipt and receipt.ok),
        "standard_compiler": bool(receipt and receipt.standard_compiler),
        "unique_runner": bool(receipt and receipt.unique_runner),
        "zero_second_runner": bool(receipt and not receipt.second_runner),
        "zero_direct_runner_fallback": bool(product.canonical_outcome and not product.canonical_outcome.direct_runner_fallback),
        "provider_worker_started_exactly_once": int(after.get("started_count", 0)) - int(before.get("started_count", 0)) == 1,
        "provider_worker_completed_exactly_once": int(after.get("completed_count", 0)) - int(before.get("completed_count", 0)) == 1,
        "provider_worker_zero_residue": int(after.get("active_worker_count", 0)) == 0,
        "provider_zero_tools_execution_authority": (
            after.get("direct_execution") is False
            and after.get("real_input") is False
            and after.get("shell_from_model_output") is False
            and after.get("strategy_memory_write") is False
            and after.get("blueprint_mutation") is False
            and after.get("second_runner") is False
        ),
        "advice_authority_all_false": bool(authority) and all(
            authority.get(key) is False
            for key in (
                "blueprint_mutation", "runtime_plan", "runner", "dispatch", "real_input",
                "shell", "memory_write", "direct_execution", "tool_calls",
            )
        ) and authority.get("advisory_only") is True,
        "planner_sequence_exact": calls == {
            "decomposition": 1,
            "pre_advisor_replan": 1,
            "post_advisor_replan": 1,
        },
        "canonical_service_zero_active_after_terminal": not service.active_run_ids(),
    }
    ok = all(checks.values())
    return {
        "schema": REPORT_SCHEMA,
        "contract": CONTRACT,
        "ok": ok,
        "checks": checks,
        "calls": calls,
        "provider": {
            "provider_id": PROVIDER_ID,
            "model_id": MODEL_ID,
            "local_only": True,
            "api_key_required": False,
            "provider_elapsed_ms": int(adv.provider_elapsed_ms if adv is not None else 0),
        },
        "advisor": {
            "ok": bool(adv and adv.ok),
            "trigger": adv.trigger if adv is not None else "",
            "consultation_index": int(adv.consultation_index if adv is not None else 0),
            "request_id": adv.request_id if adv is not None else "",
            "request_sha256": adv.request_sha256 if adv is not None else "",
            "response_sha256": adv.response_sha256 if adv is not None else "",
            "provider_elapsed_ms": int(adv.provider_elapsed_ms if adv is not None else 0),
            "error_code": adv.error_code if adv is not None else "",
            "detail": adv.detail if adv is not None else "",
            "suggested_capability_ids": suggested,
            "confidence": float(response.get("confidence", 0.0) or 0.0) if isinstance(response, dict) else 0.0,
            "needs_clarification": bool(response.get("needs_clarification", False)) if isinstance(response, dict) else False,
            "advice_text_persisted": False,
        },
        "pre_advisor_terminal": pre.terminal_reason if pre is not None else "",
        "final_replanning_terminal": final.terminal_reason if final is not None else "",
        "target_blueprint": target.as_posix(),
        "provider_host_before": before,
        "provider_host_after": after,
        "physical_input_issued": False,
        "product_capability_delta": "NONE",
        "production_source_change_required": True,
        "product_path": (
            "normal self-authoring -> unresolved -> bounded local Ollama/Qwen advisor -> untrusted advisory context -> "
            "same Phase16 replanner -> Saved Blueprint v2 -> standard compiler -> CanonicalApplicationRunService -> unique Runner"
        ),
    }


def _write_report(root: Path, payload: dict[str, Any]) -> Path:
    out_dir = root / "runs" / "latest" / "phase18b_live_local_advisor"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "phase18b_live_local_advisor_report.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Phase 18B live local Ollama/Qwen typed Advisor gate")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    root = _root()
    if args.check:
        payload = readiness(root)
        print("Phase 18B Live Local Advisor Readiness")
        print("======================================")
        for key, value in payload["checks"].items():
            print(f"{key}: {'PASS' if value else 'FAIL'}")
        if payload["ollama"]["error"]:
            print(f"ollama_error: {payload['ollama']['error']}")
        print(f"READY: {payload['ok']}")
        return 0 if payload["ok"] else 1

    payload = run_live_gate(root)
    path = _write_report(root, payload)
    print("Automation Studio / Koyori Phase 18B Live Local Advisor Gate")
    print("===============================================================")
    print(f"[INFO] report={path}")
    if payload.get("ok"):
        provider = payload["provider"]
        advisor = payload["advisor"]
        print(
            "[PASS] pre_advisor=NO_PROGRESS "
            f"advisor={provider['provider_id']}/{provider['model_id']} "
            f"elapsed={provider['provider_elapsed_ms']}ms "
            f"suggested={advisor['suggested_capability_ids']} "
            "final_replan=READY canonical=PASS unique_runner=true"
        )
        print("[OK] Phase 18B live local Advisor gate passed.")
        return 0
    print("[FAIL] Phase 18B live local Advisor gate failed.")
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
