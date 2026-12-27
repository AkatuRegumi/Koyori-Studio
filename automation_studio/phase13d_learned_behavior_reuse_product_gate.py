from __future__ import annotations

"""Phase 13D real learned-Behavior reuse product gate helper.

The helper never executes a generated behavior.  It prepares one self-authored
training Blueprint, later consumes terminal evidence from the host-owned durable
learning repository, explicitly promotes the eligible exact revision, composes a
new parent that imports the learned ProjectCapability, and finally verifies the
normal Qt/canonical unique-Runner execution through independent surface ground
truth and canonical service diagnostics.
"""

import argparse
import json
import os
from pathlib import Path
import time
from typing import Any

from automation_studio.app_version import APP_VERSION
from automation_studio.behavior_learning import BehaviorLearningEvidenceStore, VERIFIED_SUCCESS
from automation_studio.behavior_learning_repository import create_default_durable_behavior_learning_repository
from automation_studio.behavior_promotion import BehaviorPromotionRequest, BehaviorPromotionService
from automation_studio.behavior_reliability import RELIABILITY_ELIGIBLE, BehaviorReliabilityEvaluator
from automation_studio.behavior_reuse import REUSE_MODE_LEARNED, compose_reused_or_self_authored_behavior
from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.blueprint_v2.validator import validate_blueprint_v2
from automation_studio.capability_discovery import build_capability_catalog_snapshot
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
from automation_studio.phase13d_learning_surface import EXPECTED_TEXT, SCHEMA as SURFACE_SCHEMA, TITLE
from automation_studio.self_authoring_behavior import compose_self_authored_behavior

TRAINING_PREPARATION_SCHEMA = "phase13d_training_preparation_v0_1"
REUSE_PREPARATION_SCHEMA = "phase13d_learned_reuse_preparation_v0_1"
VERIFICATION_SCHEMA = "phase13d_learned_reuse_product_gate_verification_v0_1"
CONTRACT = (
    "real_self_authored_behavior_terminal_evidence_default_promotion_policy_explicit_promotion_"
    "project_capability_discovery_learned_reuse_normal_blueprint_parent_standard_compiler_normal_"
    "qt_canonical_product_entry_unique_runner_real_input_external_ground_truth_no_direct_dispatch_v0_1"
)
PROFILE_ID = "goal.adapter.phase13d.learned_reuse.type_text_window"
RAW_GOAL_TEXT = f'请在标题包含“{TITLE}”的窗口中输入且只输入文本 {EXPECTED_TEXT}。'


def _root() -> Path:
    return Path(__file__).resolve().parents[1]


def seed_path(root: Path | None = None) -> Path:
    return (root or _root()) / "examples" / "phase13d_learned_behavior_reuse_product_gate" / "environment_seed.blueprint_v2.json"


def training_path(root: Path | None = None) -> Path:
    return (root or _root()) / "runs" / "latest" / "phase13d_training_self_authored.blueprint_v2.json"


def promoted_path(root: Path | None = None) -> Path:
    return (root or _root()) / "runs" / "latest" / "phase13d_promoted_learned_behavior.blueprint_v2.json"


def reuse_path(root: Path | None = None) -> Path:
    return (root or _root()) / "runs" / "latest" / "phase13d_reused_learned_behavior_parent.blueprint_v2.json"


def training_preparation_path(root: Path | None = None) -> Path:
    return (root or _root()) / "runs" / "latest" / "phase13d_training_preparation.json"


def reuse_preparation_path(root: Path | None = None) -> Path:
    return (root or _root()) / "runs" / "latest" / "phase13d_reuse_preparation.json"


def surface_report_path(root: Path | None = None) -> Path:
    return (root or _root()) / "runs" / "latest" / "phase13d_learning_surface_report.json"


def verification_path(root: Path | None = None) -> Path:
    return (root or _root()) / "runs" / "latest" / "phase13d_learned_reuse_product_gate_verification.json"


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


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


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
    checks = {
        "environment_seed_present": seed_path(base).is_file(),
        "learning_surface_module_present": (base / "automation_studio" / "phase13d_learning_surface.py").is_file(),
        "behavior_reuse_service_present": (base / "automation_studio" / "behavior_reuse.py").is_file(),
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
            checks.update(
                {
                    "environment_seed_standard_valid": validation.ok,
                    "environment_seed_standard_compiles": compiled.plan.meta.get("compiler") == "blueprint_v2_to_runtime_plan",
                    "environment_seed_unique_product_path": compiled.plan.meta.get("product_path") == "saved_blueprint_v2_to_runtime_plan_to_unique_runner",
                    "environment_seed_contains_no_goal_behavior": project.meta.get("contains_goal_behavior") is False,
                }
            )
        except Exception as exc:
            checks["environment_seed_standard_valid"] = False
            checks["environment_seed_standard_compiles"] = False
            checks["environment_seed_unique_product_path"] = False
            checks["environment_seed_contains_no_goal_behavior"] = False
            details["seed_error"] = f"{type(exc).__name__}: {exc}"
    return {
        "schema": "phase13d_learned_reuse_readiness_v0_1",
        "contract": CONTRACT,
        "app_version": APP_VERSION,
        "ok": all(checks.values()),
        "checks": checks,
        "details": details,
    }


def prepare_training(root: Path | None = None) -> dict[str, Any]:
    base = root or _root()
    target = training_path(base)
    if target.exists():
        raise RuntimeError(f"training Blueprint already exists; preparation is one-shot: {target}")
    host = create_default_bounded_goal_model_provider_host(project_root=base)
    provider = host.resolve(PROVIDER_ID, MODEL_ID)
    if provider is None:
        raise RuntimeError(f"required registered provider unavailable: {PROVIDER_ID}/{MODEL_ID}")
    profile = _profile()
    token = f"phase13d-training-{time.time_ns()}"
    adapted = ConstrainedLLMNaturalLanguageGoalAdapter(provider).adapt(
        {"schema": USER_GOAL_TEXT_SCHEMA, "text": RAW_GOAL_TEXT, "locale": "zh-CN"},
        profile,
        run_id=token,
        invocation_id=f"{token}:goal",
        node_id="phase13d_goal_adapter",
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
    semantic_checks = {
        "intent_exact": str(admitted.get("intent", "") or "") == "type_text",
        "requested_state_exact": str(admitted.get("requested_state", "") or "") == EXPECTED_TEXT,
        "side_effect_exact": str(admitted.get("side_effect_policy", "") or "") == "SEND_INPUT",
        "target_kind_exact": str(target_descriptor.get("kind", "") or "") == "window",
        "target_title_exact": str(target_descriptor.get("title_contains", "") or "") == TITLE,
    }
    if not all(semantic_checks.values()):
        raise RuntimeError(f"admitted semantic goal mismatch: {semantic_checks}")
    authored = compose_self_authored_behavior(
        admitted,
        default_registry(),
        seed_blueprint_path=seed_path(base),
        target_path=target,
    )
    payload = {
        "schema": TRAINING_PREPARATION_SCHEMA,
        "contract": CONTRACT,
        "app_version": APP_VERSION,
        "prepared_at_epoch_ms": int(time.time() * 1000),
        "raw_goal_text": RAW_GOAL_TEXT,
        "adapter": adapted.to_dict(),
        "admission": admission.to_dict(),
        "semantic_checks": semantic_checks,
        "self_authoring": authored.to_dict(),
        "training_blueprint_path": str(target),
        "required_verified_successes": 3,
        "authority": {
            "model_direct_dispatch": False,
            "model_blueprint_mutation": False,
            "planner_runtime_plan_generation": False,
            "planner_runner_creation": False,
            "planner_input_authority": False,
            "normal_qt_canonical_runs_required": True,
        },
    }
    _write_json(training_preparation_path(base), payload)
    return payload


def _admitted_from_training(base: Path) -> dict[str, Any]:
    prep = _load_json(training_preparation_path(base))
    admission = prep.get("admission", {})
    admitted = admission.get("admitted_goal_request", {}) if isinstance(admission, dict) else {}
    if not isinstance(admitted, dict) or not admitted:
        raise RuntimeError("training preparation has no admitted_goal_request")
    return admitted


def prepare_reuse(root: Path | None = None) -> dict[str, Any]:
    base = root or _root()
    if promoted_path(base).exists() or reuse_path(base).exists():
        raise RuntimeError("Phase 13D reuse preparation is one-shot; remove focused gate artifacts before retrying")
    surface = _load_json(surface_report_path(base))
    if surface.get("schema") != SURFACE_SCHEMA or surface.get("title") != TITLE:
        raise RuntimeError("Phase 13D surface report identity mismatch")
    success_count = int(surface.get("success_count", 0) or 0)
    if success_count < 3:
        raise RuntimeError(f"need at least 3 independent surface successes before promotion; observed={success_count}")

    training_prep = _load_json(training_preparation_path(base))
    admitted = _admitted_from_training(base)
    goal_id = str(admitted.get("goal_id", "") or "")
    training_prepared_at_ms = int(training_prep.get("prepared_at_epoch_ms", 0) or 0)
    seed = load_blueprint_v2(seed_path(base))
    env = dict(seed.meta.get("self_authoring_environment_contract", {}) or {})
    environment_contract_id = str(env.get("contract_id", "") or "")

    repository = create_default_durable_behavior_learning_repository()
    store = BehaviorLearningEvidenceStore(durable_repository=repository)
    if store.snapshot().get("repository", {}).get("blocked") is True:
        raise RuntimeError("durable behavior-learning repository is blocked/corrupt")

    # Phase 13D candidate builds before the durable source archive fix may have
    # recorded exact evidence from Qt's temporary canonical-run snapshot. Qt then
    # correctly deletes that snapshot after the run, leaving otherwise-valid
    # evidence unable to pass the later source-integrity check. Backfill only when
    # the stable training Blueprint has the exact SHA-256 of already-recorded
    # evidence; no evidence is invented and no relaxed hash comparison is allowed.
    source_archive_backfill = store.ensure_durable_source_archive(training_path(base))
    if source_archive_backfill.get("matched") is True and source_archive_backfill.get("ok") is not True:
        raise RuntimeError(
            "failed to preserve exact verified training Blueprint in durable learning source archive: "
            f"{source_archive_backfill}"
        )

    candidates = [
        item
        for item in store.evidence()
        if item.goal_id == goal_id
        and item.environment_contract_id == environment_contract_id
        and item.outcome == VERIFIED_SUCCESS
        and int(item.recorded_at_ms) + 2000 >= training_prepared_at_ms
    ]
    revision_ids = sorted({item.behavior_revision_id for item in candidates})
    evaluator = BehaviorReliabilityEvaluator(store)
    current_catalog_revision = build_capability_catalog_snapshot(default_registry()).catalog_revision
    eligible = []
    assessments: list[dict[str, Any]] = []
    for revision_id in revision_ids:
        assessment = evaluator.assess_revision(
            revision_id,
            current_catalog_revision=current_catalog_revision,
            verify_source_integrity=True,
        )
        assessments.append(assessment.to_dict())
        if assessment.status == RELIABILITY_ELIGIBLE and assessment.promotion_eligible:
            eligible.append(assessment)
    if len(eligible) != 1:
        concise = {
            str(item.get("behavior_revision_id", "")): {
                "status": item.get("status"),
                "reasons": item.get("reasons", []),
                "source_integrity_ok": item.get("source_integrity_ok"),
                "catalog_compatible": item.get("catalog_compatible"),
                "verified_success_count": item.get("verified_success_count"),
            }
            for item in assessments
        }
        raise RuntimeError(
            f"expected exactly one ELIGIBLE learned revision for this goal/environment, got {len(eligible)}; "
            f"revision_ids={revision_ids}; assessments={concise}; source_archive_backfill={source_archive_backfill}"
        )
    assessment = eligible[0]

    promotion = BehaviorPromotionService(evaluator, default_registry()).promote(
        BehaviorPromotionRequest(
            behavior_revision_id=assessment.behavior_revision_id,
            destination_path=promoted_path(base),
            explicit_promotion_requested=True,
            request_id=f"phase13d.promotion.{int(time.time()*1000)}",
        ),
        current_catalog_revision=current_catalog_revision,
    )
    reuse = compose_reused_or_self_authored_behavior(
        admitted,
        default_registry(),
        seed_blueprint_path=seed_path(base),
        learned_behavior_paths=[promoted_path(base)],
        target_path=reuse_path(base),
    )
    if reuse.mode != REUSE_MODE_LEARNED:
        raise RuntimeError(f"expected learned reuse, got {reuse.mode}: {reuse.decision.reason}")
    payload = {
        "schema": REUSE_PREPARATION_SCHEMA,
        "contract": CONTRACT,
        "app_version": APP_VERSION,
        "prepared_at_epoch_ms": int(time.time() * 1000),
        "surface_success_count_before_reuse": success_count,
        "behavior_learning_repository": store.snapshot().get("repository", {}),
        "source_archive_backfill": source_archive_backfill,
        "matching_evidence_count": len(candidates),
        "revision_assessments": assessments,
        "selected_assessment": assessment.to_dict(),
        "promotion": promotion.to_dict(),
        "reuse": reuse.to_dict(),
        "promoted_asset_path": str(promoted_path(base)),
        "reuse_blueprint_path": str(reuse_path(base)),
        "authority": {
            "promotion_explicitly_requested_by_gate_command": True,
            "reuse_authoring_only": True,
            "runtime_plan_generation": False,
            "runner_creation": False,
            "direct_input": False,
            "normal_qt_canonical_run_required": True,
        },
    }
    _write_json(reuse_preparation_path(base), payload)
    return payload


def _unwrap_service_diagnostics(payload: dict[str, Any]) -> dict[str, Any]:
    nested = payload.get("service_diagnostics")
    return nested if isinstance(nested, dict) else payload


def _runtime_diagnostics_match(diagnostics: dict[str, Any]) -> bool:
    supervised = diagnostics.get("supervised_desktop_io")
    if not isinstance(supervised, dict) or int(supervised.get("action_count", 0) or 0) != 1:
        return False
    receipts = list(supervised.get("receipts", []) or [])
    if len(receipts) != 1 or not isinstance(receipts[0], dict):
        return False
    receipt = receipts[0]
    input_result = receipt.get("input_result")
    if receipt.get("ok") is not True or str(receipt.get("action", "") or "") != "type_text" or not isinstance(input_result, dict):
        return False
    metadata = input_result.get("metadata")
    return (
        input_result.get("ok") is True
        and str(input_result.get("window_title", "") or "") == TITLE
        and isinstance(metadata, dict)
        and str(metadata.get("text", "") or "") == EXPECTED_TEXT
        and metadata.get("real_input_confirmed") is True
    )


def _latest_matching_diagnostics(base: Path, after_ms: int) -> tuple[Path | None, dict[str, Any]]:
    folder = base / "runs" / "latest" / "live_control_timing"
    if not folder.is_dir():
        return None, {}
    candidates = []
    for path in folder.glob("*_service_diagnostics.json"):
        try:
            mtime = int(path.stat().st_mtime * 1000)
        except OSError:
            continue
        if mtime + 1500 >= after_ms:
            candidates.append((mtime, path))
    for _mtime, path in sorted(candidates, reverse=True):
        try:
            diagnostics = _unwrap_service_diagnostics(_load_json(path))
        except Exception:
            continue
        if _runtime_diagnostics_match(diagnostics):
            return path, diagnostics
    return None, {}


def verify(root: Path | None = None) -> dict[str, Any]:
    base = root or _root()
    training_prep = _load_json(training_preparation_path(base))
    reuse_prep = _load_json(reuse_preparation_path(base))
    surface = _load_json(surface_report_path(base))
    promoted = load_blueprint_v2(promoted_path(base))
    reuse_project = load_blueprint_v2(reuse_path(base))
    registry = default_registry()
    promoted_validation = validate_blueprint_v2(promoted, registry, source_path=promoted_path(base))
    reuse_validation = validate_blueprint_v2(reuse_project, registry, source_path=reuse_path(base))
    compiled = compile_saved_blueprint_product(reuse_path(base))
    diag_path, diagnostics = _latest_matching_diagnostics(
        base, int(reuse_prep.get("prepared_at_epoch_ms", 0) or 0)
    )
    supervised = diagnostics.get("supervised_desktop_io", {}) if isinstance(diagnostics, dict) else {}
    capture = diagnostics.get("capture_backend_product", {}) if isinstance(diagnostics, dict) else {}
    reuse_meta = dict(reuse_project.meta.get("behavior_reuse", {}) or {})
    imports = list(reuse_project.project_capability_imports)
    child_specs = {node.spec for node in reuse_project.nodes}

    repository = create_default_durable_behavior_learning_repository()
    store = BehaviorLearningEvidenceStore(durable_repository=repository)
    selected_assessment = dict(reuse_prep.get("selected_assessment", {}) or {})
    selected_revision = str(selected_assessment.get("behavior_revision_id", "") or "")
    selected_evidence = [item for item in store.evidence() if item.behavior_revision_id == selected_revision]

    checks = {
        "training_preparation_schema_exact": training_prep.get("schema") == TRAINING_PREPARATION_SCHEMA,
        "training_model_and_goal_admission_passed": bool(training_prep.get("adapter", {}).get("ok")) and bool(training_prep.get("admission", {}).get("ok")),
        "training_exact_semantic_checks_passed": all(bool(v) for v in dict(training_prep.get("semantic_checks", {}) or {}).values()),
        "surface_schema_exact": surface.get("schema") == SURFACE_SCHEMA,
        "surface_title_exact": surface.get("title") == TITLE,
        "surface_last_success_text_exact": surface.get("last_success_text") == EXPECTED_TEXT,
        "surface_at_least_three_training_successes_plus_reuse": int(surface.get("success_count", 0) or 0) >= 4,
        "reuse_preparation_schema_exact": reuse_prep.get("schema") == REUSE_PREPARATION_SCHEMA,
        "default_policy_selected_revision_eligible": selected_assessment.get("status") == RELIABILITY_ELIGIBLE and selected_assessment.get("promotion_eligible") is True,
        "selected_revision_has_at_least_three_verified_evidence": len(selected_evidence) >= 3 and all(item.outcome == VERIFIED_SUCCESS for item in selected_evidence),
        "promotion_materialized_normal_asset": promoted_path(base).is_file() and promoted_validation.ok,
        "reuse_mode_is_learned_not_fallback": reuse_prep.get("reuse", {}).get("mode") == REUSE_MODE_LEARNED,
        "reuse_parent_standard_validator_pass": reuse_validation.ok,
        "reuse_parent_standard_compiler_pass": compiled.plan.meta.get("compiler") == "blueprint_v2_to_runtime_plan",
        "reuse_parent_unique_product_path": compiled.plan.meta.get("product_path") == "saved_blueprint_v2_to_runtime_plan_to_unique_runner",
        "reuse_parent_has_one_project_capability_import": len(imports) == 1,
        "reuse_parent_has_subblueprint_instance": len(reuse_project.subblueprint_instances) == 1,
        "reuse_parent_does_not_copy_atomic_type_text_node": "input.type_text" not in child_specs,
        "reuse_parent_meta_confirms_no_fallback": reuse_meta.get("self_authoring_fallback_used") is False,
        "canonical_runtime_diagnostics_found": diag_path is not None,
        "real_input_exactly_one_action": int(supervised.get("action_count", 0) or 0) == 1,
        "input_receipt_present": int(supervised.get("receipt_count", len(supervised.get("receipts", []) or [])) or 0) == 1,
        "input_terminal_clean": supervised.get("input_clean") is True,
        "no_held_keys": list(supervised.get("held_keys", []) or []) == [],
        "no_held_mouse_buttons": list(supervised.get("held_mouse_buttons", []) or []) == [],
        "input_service_closed": supervised.get("closed") is True,
        "capture_service_closed": capture.get("closed") is True,
        "authoring_never_received_runtime_authority": reuse_prep.get("authority", {}).get("runtime_plan_generation") is False and reuse_prep.get("authority", {}).get("runner_creation") is False,
        "authoring_never_received_input_authority": reuse_prep.get("authority", {}).get("direct_input") is False,
    }
    payload = {
        "schema": VERIFICATION_SCHEMA,
        "contract": CONTRACT,
        "app_version": APP_VERSION,
        "ok": all(checks.values()),
        "checks": checks,
        "service_diagnostics_path": str(diag_path or ""),
        "surface_success_count": int(surface.get("success_count", 0) or 0),
        "selected_behavior_revision_id": selected_revision,
        "selected_evidence_count": len(selected_evidence),
        "reuse_blueprint_path": str(reuse_path(base)),
        "promoted_asset_path": str(promoted_path(base)),
    }
    _write_json(verification_path(base), payload)
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Phase 13D learned Behavior reuse product gate")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--prepare-training", action="store_true")
    parser.add_argument("--prepare-reuse", action="store_true")
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args(argv)
    root = _root()
    try:
        if args.check:
            payload = readiness(root)
            print("Automation Studio Phase 13D - Learned Behavior Reuse Readiness")
            print("================================================================")
            for key, value in payload["checks"].items():
                print(f"{key}: {'PASS' if value else 'FAIL'}")
            print(f"READY: {payload['ok']}")
            return 0 if payload["ok"] else 1
        if args.prepare_training:
            payload = prepare_training(root)
            print("Automation Studio Phase 13D - Self-Authored Training Preparation")
            print("====================================================================")
            print("training_blueprint:", payload["training_blueprint_path"])
            print("required_verified_successes:", payload["required_verified_successes"])
            print("PREPARED: PASS")
            return 0
        if args.prepare_reuse:
            payload = prepare_reuse(root)
            print("Automation Studio Phase 13D - Promotion + Learned Reuse Preparation")
            print("======================================================================")
            print("matching_evidence_count:", payload["matching_evidence_count"])
            print("selected_revision:", payload["selected_assessment"].get("behavior_revision_id", ""))
            print("promoted_asset:", payload["promoted_asset_path"])
            print("reuse_blueprint:", payload["reuse_blueprint_path"])
            print("reuse_mode:", payload["reuse"].get("mode", ""))
            print("PREPARED: PASS")
            return 0
        if args.verify:
            payload = verify(root)
            print("Automation Studio Phase 13D - Learned Behavior Reuse Product Gate Verification")
            print("============================================================================")
            for key, value in payload["checks"].items():
                print(f"{key}: {'PASS' if value else 'FAIL'}")
            print(f"OVERALL: {'PASS' if payload['ok'] else 'FAIL'}")
            print("Verification:", verification_path(root))
            return 0 if payload["ok"] else 1
    except Exception as exc:
        print(f"[FAIL] {type(exc).__name__}: {exc}")
        return 1
    parser.error("choose exactly one mode")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
