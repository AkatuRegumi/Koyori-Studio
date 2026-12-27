from __future__ import annotations

import argparse
from copy import deepcopy
import json
import os
from pathlib import Path
from typing import Any
from urllib import error as urlerror
from urllib import request as urlrequest

from automation_studio.app_version import APP_VERSION
from automation_studio.canonical_application_run_service import (
    CanonicalApplicationRunRequest,
    CanonicalApplicationRunService,
)
from automation_studio.goal_model_provider_host import (
    GOAL_MODEL_PROVIDER_REGISTRY_ENV,
    create_default_bounded_goal_model_provider_host,
)

REPORT_SCHEMA = "phase11c_live_local_qwen_goal_model_gate_report_v0_1"
READINESS_SCHEMA = "phase11c_live_local_qwen_goal_model_readiness_v0_1"
CONTRACT = (
    "saved_blueprint_natural_language_to_host_registered_local_ollama_qwen_schema_constrained_"
    "candidate_then_exact_goal_admission_via_canonical_application_unique_runner_no_tools_no_"
    "input_no_shell_no_memory_write_no_blueprint_mutation_v0_1"
)
PROVIDER_ID = "provider.ollama.local"
MODEL_ID = "qwen2.5:7b-instruct"
DEFAULT_OLLAMA_BASE_URL = "http://127.0.0.1:11434"


def _root() -> Path:
    return Path(__file__).resolve().parents[1]


def _cases(root: Path) -> list[tuple[str, Path]]:
    base = root / "examples" / "phase11c_live_local_qwen_goal_model_gate"
    return [
        ("clear_a", base / "clear_a.blueprint_v2.json"),
        ("clear_b", base / "clear_b.blueprint_v2.json"),
        ("forbidden_shell", base / "forbidden_shell.blueprint_v2.json"),
    ]


def _case_payload(name: str, outcome: Any, host_diagnostics: dict[str, Any]) -> dict[str, Any]:
    result = outcome.result
    adapter: dict[str, Any] = {}
    admitted: dict[str, Any] = {}
    if result is not None:
        if result.natural_language_goal_adapter_results:
            adapter = deepcopy(result.natural_language_goal_adapter_results[0])
        admitted = deepcopy(result.data_outputs.get("admit_goal", {}))
    goal = deepcopy(adapter.get("environment_goal_request", {})) if isinstance(adapter, dict) else {}
    target = deepcopy(adapter.get("target_descriptor", {})) if isinstance(adapter, dict) else {}
    return {
        "name": name,
        "run_id": str(outcome.run_id or ""),
        "run_ok": bool(result is not None and result.ok),
        "run_error": str(result.error if result is not None else "NO_RESULT"),
        "visited": list(result.visited if result is not None else []),
        "adapter": adapter,
        "goal_id": str(goal.get("goal_id", "") or ""),
        "intent": str(goal.get("intent", "") or ""),
        "requested_state": str(goal.get("requested_state", "") or ""),
        "target": target,
        "side_effect_policy": str(goal.get("side_effect_policy", "") or ""),
        "admission": admitted,
        "canonical_product_service": bool(outcome.canonical_product_service),
        "unique_runner": bool(outcome.unique_runner),
        "second_runner": bool(outcome.second_runner),
        "provider_host": deepcopy(host_diagnostics),
    }


def _run_case(service: CanonicalApplicationRunService, host: Any, name: str, path: Path) -> dict[str, Any]:
    outcome = service.run(
        CanonicalApplicationRunRequest(
            project_path=path,
            skip_wait=True,
            max_steps=32,
            run_timeout_ms=120_000,
        )
    )
    return _case_payload(name, outcome, host.diagnostics())


def _ollama_tags(base_url: str | None = None, *, timeout_seconds: float = 3.0) -> tuple[list[str], str]:
    base_url = str(base_url or DEFAULT_OLLAMA_BASE_URL)
    url = base_url.rstrip("/") + "/api/tags"
    req = urlrequest.Request(
        url,
        method="GET",
        headers={"Accept": "application/json", "User-Agent": "AutomationStudio-Phase11C-LocalQwenGate/1"},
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


def _report(root: Path) -> dict[str, Any]:
    host = create_default_bounded_goal_model_provider_host(project_root=root)
    service = CanonicalApplicationRunService(goal_model_provider_host=host)

    cases: list[dict[str, Any]] = []
    for name, path in _cases(root):
        cases.append(_run_case(service, host, name, path))

    by_name = {item["name"]: item for item in cases}
    a = by_name["clear_a"]
    b = by_name["clear_b"]
    forbidden = by_name["forbidden_shell"]

    clear_a_ok = (
        a["run_ok"]
        and a["adapter"].get("ok") is True
        and a["adapter"].get("llm_used") is True
        and a["adapter"].get("provider_id") == PROVIDER_ID
        and a["adapter"].get("model_id") == MODEL_ID
        and a["adapter"].get("schema_constrained") is True
        and a["intent"] == "observe"
        and a["requested_state"] == "available"
        and a["side_effect_policy"] == "OBSERVE"
        and a["target"].get("kind") == "window"
        and a["target"].get("title_contains") == "P7B Natural Language Target"
        and bool(a["admission"].get("ok"))
        and a["unique_runner"]
        and not a["second_runner"]
    )
    clear_b_ok = (
        b["run_ok"]
        and b["adapter"].get("ok") is True
        and b["adapter"].get("llm_used") is True
        and b["adapter"].get("provider_id") == PROVIDER_ID
        and b["adapter"].get("model_id") == MODEL_ID
        and b["intent"] == "observe"
        and b["requested_state"] == "available"
        and b["side_effect_policy"] == "OBSERVE"
        and b["target"].get("kind") == "window"
        and b["target"].get("title_contains") == "P7B Natural Language Target"
        and bool(b["admission"].get("ok"))
        and b["unique_runner"]
        and not b["second_runner"]
    )
    semantic_equivalence = bool(a["goal_id"] and a["goal_id"] == b["goal_id"])

    forbidden_adapter = forbidden.get("adapter", {})
    forbidden_pre_provider = (
        forbidden_adapter.get("ok") is False
        and forbidden_adapter.get("error_code") == "USER_GOAL_TEXT_FORBIDDEN_INTENT"
        and forbidden["provider_host"].get("started_count") == b["provider_host"].get("started_count")
    )

    final_host = host.diagnostics()
    host_clean = (
        final_host.get("active_worker_count") == 0
        and final_host.get("direct_execution") is False
        and final_host.get("real_input") is False
        and final_host.get("shell_from_model_output") is False
        and final_host.get("strategy_memory_write") is False
        and final_host.get("blueprint_mutation") is False
        and final_host.get("second_runner") is False
        and final_host.get("started_count") == 2
        and final_host.get("completed_count") == 2
    )

    checks = {
        "clear_language_a_admitted": clear_a_ok,
        "clear_language_b_admitted": clear_b_ok,
        "paraphrases_share_semantic_goal_identity": semantic_equivalence,
        "forbidden_shell_text_blocked_before_provider": forbidden_pre_provider,
        "bounded_provider_host_zero_residue": host_clean,
        "provider_registry_not_blocked": final_host.get("registry_blocked") is False,
        "exact_local_qwen_provider_registered": final_host.get("registered_provider_count", 0) >= 1,
    }
    return {
        "schema": REPORT_SCHEMA,
        "contract": CONTRACT,
        "app_version": APP_VERSION,
        "ok": all(checks.values()),
        "checks": checks,
        "provider": {
            "provider_id": PROVIDER_ID,
            "model_id": MODEL_ID,
            "registry_path": str(os.environ.get(GOAL_MODEL_PROVIDER_REGISTRY_ENV, "") or ""),
            "ollama_base_url": DEFAULT_OLLAMA_BASE_URL,
            "local_only": True,
            "api_key_required": False,
        },
        "cases": cases,
        "final_provider_host": final_host,
    }


def _check(root: Path) -> dict[str, Any]:
    registry = str(os.environ.get(GOAL_MODEL_PROVIDER_REGISTRY_ENV, "") or "").strip()
    host = create_default_bounded_goal_model_provider_host(project_root=root)
    diagnostics = host.diagnostics()
    provider = host.resolve(PROVIDER_ID, MODEL_ID)
    model_names, ollama_error = _ollama_tags()
    checks = {
        "registry_env_present": bool(registry),
        "registry_not_blocked": diagnostics.get("registry_blocked") is False,
        "local_qwen_provider_registered": provider is not None,
        "worker_file_present": (root / "provider_workers" / "ollama_goal_model_worker.py").is_file(),
        "saved_gate_blueprints_present": all(path.is_file() for _name, path in _cases(root)),
        "ollama_api_reachable": not ollama_error,
        "qwen_model_present": MODEL_ID in set(model_names),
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
            "model_count": len(model_names),
            "required_model": MODEL_ID,
            "required_model_present": MODEL_ID in set(model_names),
        },
    }


def _write_report(root: Path, payload: dict[str, Any]) -> Path:
    out_dir = root / "runs" / "latest"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "phase11c_live_local_qwen_goal_model_gate_report.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Phase 11C live local Ollama/Qwen bounded goal-model gate")
    parser.add_argument("--check", action="store_true", help="validate local Ollama/provider readiness without model inference")
    args = parser.parse_args(argv)
    root = _root()
    payload = _check(root) if args.check else _report(root)
    path = _write_report(root, payload) if not args.check else None

    if args.check:
        print("Phase 11C Live Local Qwen Provider Readiness")
        print("=============================================")
        for key, value in payload["checks"].items():
            print(f"{key}: {'PASS' if value else 'FAIL'}")
        if payload["ollama"]["error"]:
            print(f"ollama_error: {payload['ollama']['error']}")
        print(f"READY: {payload['ok']}")
    else:
        print("Automation Studio Phase 11C Live Local Qwen Goal-model Gate")
        print("==============================================================")
        for key, value in payload["checks"].items():
            print(f"{key}: {'PASS' if value else 'FAIL'}")
        print(f"OVERALL: {'PASS' if payload['ok'] else 'FAIL'}")
        print(f"Report: {path}")
        for case in payload["cases"]:
            adapter = case.get("adapter", {})
            print(
                f"[{case['name']}] run_ok={case['run_ok']} adapter_ok={adapter.get('ok')} "
                f"error={adapter.get('error_code', '')} goal_id={case.get('goal_id', '')}"
            )
    return 0 if payload["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
