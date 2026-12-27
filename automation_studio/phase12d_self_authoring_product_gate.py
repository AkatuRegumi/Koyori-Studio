from __future__ import annotations

"""Phase 12D real self-authoring product gate helper.

The helper prepares one normal Saved Blueprint from an admitted natural-language
GoalRequest, and later verifies independent external ground truth plus canonical
runtime diagnostics.  It never executes the generated behavior itself: the
normal Qt product entry and unique Runner do that.
"""

import argparse
from copy import deepcopy
import json
import os
from pathlib import Path
import time
from typing import Any

from automation_studio.app_version import APP_VERSION
from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.blueprint_v2.validator import validate_blueprint_v2
from automation_studio.goal_model_provider_host import (
    GOAL_MODEL_PROVIDER_REGISTRY_ENV,
    create_default_bounded_goal_model_provider_host,
)
from automation_studio.natural_language_goal_adapter import (
    ConstrainedLLMNaturalLanguageGoalAdapter,
    USER_GOAL_TEXT_SCHEMA,
    admit_adapted_goal,
)
from automation_studio.nodes.builtin import default_registry
from automation_studio.phase11c_live_local_qwen_goal_model_gate import (
    DEFAULT_OLLAMA_BASE_URL,
    MODEL_ID,
    PROVIDER_ID,
    _ollama_tags,
)
from automation_studio.phase12d_self_authoring_surface import (
    EXPECTED_TEXT,
    SCHEMA as SURFACE_SCHEMA,
    TITLE,
)
from automation_studio.self_authoring_behavior import compose_self_authored_behavior

PREPARATION_SCHEMA = "phase12d_self_authoring_product_gate_preparation_v0_1"
VERIFICATION_SCHEMA = "phase12d_self_authoring_product_gate_verification_v0_1"
CONTRACT = (
    "real_local_qwen_natural_language_to_typed_goal_admission_then_readonly_capability_discovery_"
    "composition_proposal_normal_saved_blueprintv2_draft_standard_validator_compiler_normal_qt_"
    "canonical_product_entry_unique_runner_real_wgc_real_keyboard_post_action_scene_verification_"
    "external_ground_truth_no_fixture_behavior_no_runtimeplan_planner_no_direct_dispatch_v0_1"
)
PROFILE_ID = "goal.adapter.phase12d.self_authoring.type_text_window"
RAW_GOAL_TEXT = (
    f'请在标题包含“{TITLE}”的窗口中输入且只输入文本 {EXPECTED_TEXT}。'
)


def _root() -> Path:
    return Path(__file__).resolve().parents[1]


def seed_path(root: Path | None = None) -> Path:
    base = root or _root()
    return base / "examples" / "phase12d_self_authoring_product_gate" / "environment_seed.blueprint_v2.json"


def generated_path(root: Path | None = None) -> Path:
    base = root or _root()
    return base / "runs" / "latest" / "phase12d_self_authored_goal.blueprint_v2.json"


def preparation_path(root: Path | None = None) -> Path:
    base = root or _root()
    return base / "runs" / "latest" / "phase12d_self_authoring_preparation.json"


def surface_report_path(root: Path | None = None) -> Path:
    base = root or _root()
    return base / "runs" / "latest" / "phase12d_self_authoring_surface_report.json"


def verification_path(root: Path | None = None) -> Path:
    base = root or _root()
    return base / "runs" / "latest" / "phase12d_self_authoring_product_gate_verification.json"


def _profile() -> dict[str, Any]:
    return {
        "schema": "goal_adapter_profile_v0_1",
        "profile_id": PROFILE_ID,
        "adapter_mode": "schema_constrained_llm",
        "model_provider_id": PROVIDER_ID,
        "model_id": MODEL_ID,
        "response_schema_id": "goal_model_candidate_v0_1",
        "provider_timeout_ms": 90_000,
        "max_candidate_count": 1,
        "require_schema_constrained_output": True,
        "allow_provider_fallback": False,
        "preferred_strategy_allowlist": ["typed_keyboard_input"],
        "allowed_locales": ["zh-CN", "en-US"],
        "intent_allowlist": ["type_text"],
        "target_kind_allowlist": ["window"],
        "side_effect_allowlist": ["SEND_INPUT"],
        "minimum_confidence": 0.60,
        "max_text_length": 512,
        "require_exact_phrase_match": False,
        "phrase_mappings": [],
    }


def _write_json(path: Path, payload: dict[str, Any]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)
    return path


def _load_json(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"JSON root must be an object: {path}")
    return payload


def readiness(root: Path | None = None) -> dict[str, Any]:
    base = root or _root()
    registry_env = str(os.environ.get(GOAL_MODEL_PROVIDER_REGISTRY_ENV, "") or "").strip()
    host = create_default_bounded_goal_model_provider_host(project_root=base)
    provider = host.resolve(PROVIDER_ID, MODEL_ID)
    models, ollama_error = _ollama_tags(DEFAULT_OLLAMA_BASE_URL)
    registry = default_registry()
    checks: dict[str, bool] = {
        "environment_seed_present": seed_path(base).is_file(),
        "surface_module_present": (base / "automation_studio" / "phase12d_self_authoring_surface.py").is_file(),
        "self_authoring_service_present": (base / "automation_studio" / "self_authoring_behavior.py").is_file(),
        "native_wgc_host_present": (base / "native" / "capture_host_wgc_gpu" / "bin" / "Release" / "automation_capture_host_wgc_gpu.exe").is_file(),
        "provider_registry_env_present": bool(registry_env),
        "provider_registry_not_blocked": host.diagnostics().get("registry_blocked") is False,
        "exact_local_qwen_provider_registered": provider is not None,
        "ollama_api_reachable": not ollama_error,
        "qwen_model_present": MODEL_ID in set(models),
    }
    details: dict[str, Any] = {}
    if checks["environment_seed_present"]:
        try:
            project = load_blueprint_v2(seed_path(base))
            validation = validate_blueprint_v2(project, registry, source_path=seed_path(base))
            compiled = compile_saved_blueprint_product(seed_path(base))
            checks.update({
                "environment_seed_standard_valid": validation.ok,
                "environment_seed_standard_compiles": compiled.plan.meta.get("compiler") == "blueprint_v2_to_runtime_plan",
                "environment_seed_unique_product_path": compiled.plan.meta.get("product_path") == "saved_blueprint_v2_to_runtime_plan_to_unique_runner",
                "environment_seed_contains_no_goal_behavior": bool(project.meta.get("contains_goal_behavior") is False),
            })
            details["seed_runtime_node_count"] = len(compiled.plan.nodes)
        except Exception as exc:
            checks["environment_seed_standard_valid"] = False
            checks["environment_seed_standard_compiles"] = False
            details["seed_error"] = f"{type(exc).__name__}: {exc}"
    return {
        "schema": "phase12d_self_authoring_product_gate_readiness_v0_1",
        "contract": CONTRACT,
        "app_version": APP_VERSION,
        "ok": all(checks.values()),
        "checks": checks,
        "details": details,
        "provider": {"provider_id": PROVIDER_ID, "model_id": MODEL_ID, "ollama_base_url": DEFAULT_OLLAMA_BASE_URL},
        "seed_path": str(seed_path(base)),
        "generated_path": str(generated_path(base)),
    }


def prepare(root: Path | None = None) -> dict[str, Any]:
    base = root or _root()
    target = generated_path(base)
    if target.exists():
        raise RuntimeError(f"generated Blueprint already exists; gate preparation is one-shot: {target}")

    host = create_default_bounded_goal_model_provider_host(project_root=base)
    provider = host.resolve(PROVIDER_ID, MODEL_ID)
    if provider is None:
        raise RuntimeError(f"required registered provider unavailable: {PROVIDER_ID}/{MODEL_ID}")

    profile = _profile()
    run_token = f"phase12d-authoring-{time.time_ns()}"
    adapted = ConstrainedLLMNaturalLanguageGoalAdapter(provider).adapt(
        {"schema": USER_GOAL_TEXT_SCHEMA, "text": RAW_GOAL_TEXT, "locale": "zh-CN"},
        profile,
        run_id=run_token,
        invocation_id=f"{run_token}:goal",
        node_id="phase12d_goal_adapter",
    )
    if not adapted.ok:
        raise RuntimeError(f"natural-language adaptation failed: {adapted.error_code}: {adapted.detail}")
    admission = admit_adapted_goal(
        adapted.environment_goal_request,
        adapted.target_descriptor,
        adapted.adapter_receipt,
        profile,
    )
    if not admission.ok:
        raise RuntimeError(f"goal admission failed: {admission.error_code}: {admission.detail}")

    admitted = admission.admitted_goal_request
    target_descriptor = dict(admitted.get("target", {}) or {})
    semantic_actual = {
        "intent": str(admitted.get("intent", "") or ""),
        "requested_state": str(admitted.get("requested_state", "") or ""),
        "side_effect_policy": str(admitted.get("side_effect_policy", "") or ""),
        "target_kind": str(target_descriptor.get("kind", "") or ""),
        "target_title_contains": str(target_descriptor.get("title_contains", "") or ""),
    }
    semantic_checks = {
        "intent_exact": semantic_actual["intent"] == "type_text",
        "requested_state_exact": semantic_actual["requested_state"] == EXPECTED_TEXT,
        "side_effect_exact": semantic_actual["side_effect_policy"] == "SEND_INPUT",
        "target_kind_exact": semantic_actual["target_kind"] == "window",
        "target_title_exact": semantic_actual["target_title_contains"] == TITLE,
    }
    if not all(semantic_checks.values()):
        raise RuntimeError(
            "admitted model interpretation does not match the exact gate goal: "
            f"checks={semantic_checks}; actual={semantic_actual}; "
            f"expected_requested_state={EXPECTED_TEXT!r}"
        )

    authored = compose_self_authored_behavior(
        admitted,
        default_registry(),
        seed_blueprint_path=seed_path(base),
        target_path=target,
    )
    host_diag = host.diagnostics()
    payload = {
        "schema": PREPARATION_SCHEMA,
        "contract": CONTRACT,
        "app_version": APP_VERSION,
        "prepared_at_epoch_ms": int(time.time() * 1000),
        "raw_goal_text": RAW_GOAL_TEXT,
        "adapter": adapted.to_dict(),
        "admission": admission.to_dict(),
        "semantic_checks": semantic_checks,
        "self_authoring": authored.to_dict(),
        "generated_blueprint_path": str(target),
        "provider_host": host_diag,
        "authority": {
            "model_direct_dispatch": False,
            "model_blueprint_mutation": False,
            "planner_runtime_plan_generation": False,
            "planner_runner_creation": False,
            "planner_input_authority": False,
            "generated_saved_blueprint_required": True,
            "normal_qt_canonical_run_required": True,
        },
    }
    _write_json(preparation_path(base), payload)
    return payload


def _unwrap_service_diagnostics_artifact(payload: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Return (run_id, service_diagnostics) for canonical artifact and legacy shapes.

    Qt persists terminal diagnostics through ``live_control_diagnostics_artifact``,
    whose top-level object is an artifact envelope containing a
    ``service_diagnostics`` mapping.  Older focused fixtures wrote that mapping
    directly.  The verifier accepts both representations but never treats the
    envelope itself as service diagnostics.
    """

    nested = payload.get("service_diagnostics")
    if isinstance(nested, dict):
        return str(payload.get("run_id", "") or ""), nested
    return str(payload.get("run_id", "") or ""), payload


def _phase12d_runtime_diagnostics_match(diagnostics: dict[str, Any]) -> bool:
    supervised = diagnostics.get("supervised_desktop_io")
    if not isinstance(supervised, dict):
        return False
    if int(supervised.get("action_count", 0) or 0) != 1:
        return False
    receipts = list(supervised.get("receipts", []) or [])
    if len(receipts) != 1 or not isinstance(receipts[0], dict):
        return False
    receipt = receipts[0]
    if receipt.get("ok") is not True or str(receipt.get("action", "") or "") != "type_text":
        return False
    input_result = receipt.get("input_result")
    if not isinstance(input_result, dict) or input_result.get("ok") is not True:
        return False
    if str(input_result.get("window_title", "") or "") != TITLE:
        return False
    metadata = input_result.get("metadata")
    if not isinstance(metadata, dict):
        return False
    if str(metadata.get("text", "") or "") != EXPECTED_TEXT:
        return False
    return metadata.get("real_input_confirmed") is True


def _latest_service_diagnostics(root: Path, prepared_at_ms: int) -> tuple[Path | None, dict[str, Any]]:
    folder = root / "runs" / "latest" / "live_control_timing"
    if not folder.is_dir():
        return None, {}
    candidates: list[tuple[int, Path]] = []
    for path in folder.glob("*_service_diagnostics.json"):
        try:
            mtime_ms = int(path.stat().st_mtime * 1000)
        except OSError:
            continue
        if mtime_ms + 1500 >= prepared_at_ms:
            candidates.append((mtime_ms, path))
    for _mtime, path in sorted(candidates, reverse=True):
        try:
            payload = _load_json(path)
        except Exception:
            continue
        _run_id, diagnostics = _unwrap_service_diagnostics_artifact(payload)
        if _phase12d_runtime_diagnostics_match(diagnostics):
            return path, diagnostics
    return None, {}


def verify(root: Path | None = None) -> dict[str, Any]:
    base = root or _root()
    prep = _load_json(preparation_path(base))
    surface = _load_json(surface_report_path(base))
    generated = generated_path(base)
    registry = default_registry()
    project = load_blueprint_v2(generated)
    validation = validate_blueprint_v2(project, registry, source_path=generated)
    compiled = compile_saved_blueprint_product(generated)
    prepared_at_ms = int(prep.get("prepared_at_epoch_ms", 0) or 0)
    diag_path, diagnostics = _latest_service_diagnostics(base, prepared_at_ms)
    supervised = diagnostics.get("supervised_desktop_io", {}) if isinstance(diagnostics, dict) else {}
    capture = diagnostics.get("capture_backend_product", {}) if isinstance(diagnostics, dict) else {}

    node_specs = [str(getattr(node, "spec", "") or "") for node in project.nodes]
    draft_meta = dict(project.meta.get("self_authoring_draft", {}) or {})
    checks = {
        "preparation_schema_exact": prep.get("schema") == PREPARATION_SCHEMA,
        "model_adaptation_and_goal_admission_passed": bool(prep.get("adapter", {}).get("ok")) and bool(prep.get("admission", {}).get("ok")),
        "all_exact_semantic_checks_passed": all(bool(v) for v in dict(prep.get("semantic_checks", {}) or {}).values()),
        "surface_schema_exact": surface.get("schema") == SURFACE_SCHEMA,
        "surface_title_exact": surface.get("title") == TITLE,
        "surface_expected_text_exact": surface.get("expected_text") == EXPECTED_TEXT,
        "surface_observed_exact_requested_text": surface.get("observed_text") == EXPECTED_TEXT,
        "surface_ground_truth_success": surface.get("success") is True,
        "generated_normal_blueprint_exists": generated.is_file(),
        "generated_standard_validator_pass": validation.ok,
        "generated_standard_compiler_pass": compiled.plan.meta.get("compiler") == "blueprint_v2_to_runtime_plan",
        "generated_unique_product_path": compiled.plan.meta.get("product_path") == "saved_blueprint_v2_to_runtime_plan_to_unique_runner",
        "generated_contains_discovered_type_text_action": "input.type_text" in node_specs,
        "generated_draft_has_seed_provenance": bool(draft_meta.get("seed_source_sha256")),
        "generated_contains_machine_authored_goal_behavior": bool(project.meta.get("contains_goal_behavior") is True),
        "generated_is_not_environment_seed": bool(project.meta.get("self_authoring_environment_seed_only") is False),
        "canonical_runtime_diagnostics_found": diag_path is not None,
        "real_input_exactly_one_action": int(supervised.get("action_count", 0) or 0) == 1,
        "input_receipt_present": int(supervised.get("receipt_count", len(supervised.get("receipts", []) or [])) or 0) == 1,
        "input_terminal_clean": supervised.get("input_clean") is True,
        "no_held_keys": list(supervised.get("held_keys", []) or []) == [],
        "no_held_mouse_buttons": list(supervised.get("held_mouse_buttons", []) or []) == [],
        "input_service_closed": supervised.get("closed") is True,
        "capture_service_closed": capture.get("closed") is True,
        "planner_never_received_runtime_authority": prep.get("authority", {}).get("planner_runtime_plan_generation") is False,
        "planner_never_received_input_authority": prep.get("authority", {}).get("planner_input_authority") is False,
    }
    payload = {
        "schema": VERIFICATION_SCHEMA,
        "contract": CONTRACT,
        "app_version": APP_VERSION,
        "ok": all(checks.values()),
        "checks": checks,
        "generated_blueprint_path": str(generated),
        "service_diagnostics_path": str(diag_path or ""),
        "observed": {
            "surface_text": str(surface.get("observed_text", "") or ""),
            "runtime_node_count": len(compiled.plan.nodes),
            "saved_node_count": len(project.nodes),
            "input_action_count": int(supervised.get("action_count", 0) or 0),
            "receipt_count": int(supervised.get("receipt_count", len(supervised.get("receipts", []) or [])) or 0),
        },
    }
    _write_json(verification_path(base), payload)
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Phase 12D real self-authoring product gate helper")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--prepare", action="store_true")
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args(argv)
    root = _root()

    try:
        if args.check:
            payload = readiness(root)
            print("Automation Studio Phase 12D - Self-Authoring Product Gate Readiness")
            print("====================================================================")
            for key, value in payload["checks"].items():
                print(f"{key}: {'PASS' if value else 'FAIL'}")
            if payload["details"].get("seed_error"):
                print("seed_error:", payload["details"]["seed_error"])
            print(f"READY: {payload['ok']}")
            return 0 if payload["ok"] else 1
        if args.prepare:
            payload = prepare(root)
            print("Automation Studio Phase 12D - Natural-language Self-Authoring Preparation")
            print("========================================================================")
            print("goal_id:", payload["admission"].get("goal_id", ""))
            print("selected_action:", payload["self_authoring"].get("selected_action_capability_id", ""))
            print("generated_blueprint:", payload["generated_blueprint_path"])
            print("standard_validation:", payload["self_authoring"].get("draft", {}).get("standard_validation_ok"))
            print("standard_compile_preview:", payload["self_authoring"].get("draft", {}).get("standard_compile_preview_ok"))
            print("PREPARED: PASS")
            return 0
        if args.verify:
            payload = verify(root)
            print("Automation Studio Phase 12D - Real Self-Authoring Product Gate Verification")
            print("===========================================================================")
            for key, value in payload["checks"].items():
                print(f"{key}: {'PASS' if value else 'FAIL'}")
            print(f"OVERALL: {'PASS' if payload['ok'] else 'FAIL'}")
            print("Verification:", verification_path(root))
            return 0 if payload["ok"] else 1
    except Exception as exc:
        print(f"[FAIL] {type(exc).__name__}: {exc}")
        return 1

    parser.error("choose exactly one of --check, --prepare or --verify")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
