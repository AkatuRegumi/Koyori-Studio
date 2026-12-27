from __future__ import annotations

"""Phase 14E normal-UI self-learning product gate.

This gate prepares and verifies a manual product workflow.  It deliberately does
not author, promote, reuse, execute, or dispatch anything itself.  All behavior
creation and promotion must happen in the normal Qt Self-Authoring / Learning
panel, and all execution must happen through the normal canonical product path.
"""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import time
from typing import Any

from automation_studio.app_version import APP_VERSION
from automation_studio.behavior_learning import BehaviorLearningEvidenceStore, VERIFIED_SUCCESS
from automation_studio.behavior_learning_repository import create_default_durable_behavior_learning_repository
from automation_studio.behavior_reliability import BehaviorReliabilityEvaluator, RELIABILITY_ELIGIBLE
from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.blueprint_v2.validator import validate_blueprint_v2
from automation_studio.capability_discovery import build_capability_catalog_snapshot
from automation_studio.goal_model_provider_host import (
    GOAL_MODEL_PROVIDER_REGISTRY_ENV,
    create_default_bounded_goal_model_provider_host,
)
from automation_studio.learned_behavior_library import create_default_learned_behavior_library_repository
from automation_studio.natural_language_goal_adapter import validate_goal_adapter_profile_for_authoring
from automation_studio.nodes.builtin import default_registry
from automation_studio.phase11c_live_local_qwen_goal_model_gate import (
    DEFAULT_OLLAMA_BASE_URL,
    MODEL_ID,
    PROVIDER_ID,
    _ollama_tags,
)
from automation_studio.phase14e_self_learning_surface import EXPECTED_TEXT, SCHEMA as SURFACE_SCHEMA, TITLE
from automation_studio.project_editing_identity import has_explicit_project_editing_identity
from automation_studio.self_authoring_ui_readiness import inspect_self_authoring_ui_readiness, single_goal_adapter_profile

PREPARATION_SCHEMA = "phase14e_normal_ui_self_learning_product_gate_preparation_v0_1"
VERIFICATION_SCHEMA = "phase14e_normal_ui_self_learning_product_gate_verification_v0_1"
CONTRACT = (
    "normal_qt_environment_seed_goal_authoring_self_authored_saved_blueprint_three_terminal_verified_"
    "runs_ui_reliability_projection_explicit_ui_promotion_indexed_learned_library_second_goal_reuse_"
    "normal_saved_parent_standard_compiler_unique_runner_real_input_external_ground_truth_bounded_"
    "verification_artifact_discovery_no_gate_authoring_no_gate_promotion_no_gate_dispatch_v0_2"
)
RAW_GOAL_TEXT = f'请在标题包含“{TITLE}”的窗口中输入且只输入文本 {EXPECTED_TEXT}。'


def _root() -> Path:
    return Path(__file__).resolve().parents[1]


def fixture_seed_path(root: Path | None = None) -> Path:
    return (root or _root()) / "examples" / "phase14e_normal_ui_self_learning_product_gate" / "environment_seed.blueprint_v2.json"


def working_seed_path(root: Path | None = None) -> Path:
    return (root or _root()) / "runs" / "latest" / "phase14e_ui_environment_seed.blueprint_v2.json"


def training_path(root: Path | None = None) -> Path:
    return (root or _root()) / "runs" / "latest" / "phase14e_ui_self_authored_training.blueprint_v2.json"


def reuse_path(root: Path | None = None) -> Path:
    return (root or _root()) / "runs" / "latest" / "phase14e_ui_learned_reuse_parent.blueprint_v2.json"


def surface_report_path(root: Path | None = None) -> Path:
    return (root or _root()) / "runs" / "latest" / "phase14e_self_learning_surface_report.json"


def preparation_path(root: Path | None = None) -> Path:
    return (root or _root()) / "runs" / "latest" / "phase14e_normal_ui_self_learning_preparation.json"


def verification_path(root: Path | None = None) -> Path:
    return (root or _root()) / "runs" / "latest" / "phase14e_normal_ui_self_learning_verification.json"


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def _load_json(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"JSON root must be object: {path}")
    return payload


def _file_sha256(path: Path) -> str:
    return "sha256:" + sha256(path.read_bytes()).hexdigest()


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
    metadata = input_result.get("metadata") if isinstance(input_result, dict) else None
    return (
        receipt.get("ok") is True
        and str(receipt.get("action", "") or "") == "type_text"
        and isinstance(input_result, dict)
        and input_result.get("ok") is True
        and str(input_result.get("window_title", "") or "") == TITLE
        and isinstance(metadata, dict)
        and str(metadata.get("text", "") or "") == EXPECTED_TEXT
        and metadata.get("real_input_confirmed") is True
    )


def _latest_matching_diagnostics(base: Path, after_ms: int) -> tuple[Path | None, dict[str, Any]]:
    folder = base / "runs" / "latest" / "live_control_timing"
    if not folder.is_dir():
        return None, {}
    candidates: list[tuple[int, Path]] = []
    for path in folder.glob("*_service_diagnostics.json"):
        try:
            mtime = int(path.stat().st_mtime * 1000)
        except OSError:
            continue
        if mtime + 1500 >= int(after_ms):
            candidates.append((mtime, path))
    for _mtime, path in sorted(candidates, reverse=True):
        try:
            diagnostics = _unwrap_service_diagnostics(_load_json(path))
        except Exception:
            continue
        if _runtime_diagnostics_match(diagnostics):
            return path, diagnostics
    return None, {}




def _blueprint_sha256(path: Path) -> str:
    return _file_sha256(path)


def _current_gate_blueprint_candidates(base: Path, prepared_at_ms: int) -> tuple[Path, ...]:
    """Return bounded current-gate Saved Blueprint candidates from runs/latest only.

    This is verifier-only artifact discovery.  It never feeds the Learned Behavior
    Library or product authoring path, and it deliberately does not crawl arbitrary
    project/user directories.
    """
    folder = base / "runs" / "latest"
    if not folder.is_dir():
        return ()
    candidates: list[Path] = []
    for path in folder.glob("*.blueprint_v2.json"):
        try:
            mtime_ms = int(path.stat().st_mtime * 1000)
        except OSError:
            continue
        if mtime_ms + 2500 < int(prepared_at_ms):
            continue
        candidates.append(path.resolve(strict=False))
    return tuple(sorted(candidates, key=lambda item: item.name.lower()))


def _is_training_blueprint(project: Any) -> bool:
    specs = {str(node.spec or "") for node in project.nodes}
    return (
        project.meta.get("contains_goal_behavior") is True
        and isinstance(project.meta.get("self_authoring_draft"), dict)
        and "input.type_text" in specs
    )


def _is_learned_reuse_blueprint(project: Any, *, selected_revision: str = "") -> bool:
    meta = dict(project.meta.get("behavior_reuse", {}) or {})
    specs = {str(node.spec or "") for node in project.nodes}
    if str(meta.get("mode", "") or "") != "learned_behavior_reuse":
        return False
    if meta.get("self_authoring_fallback_used") is not False:
        return False
    if selected_revision and str(meta.get("selected_behavior_revision_id", "") or "") != selected_revision:
        return False
    return (
        len(project.project_capability_imports) == 1
        and len(project.subblueprint_instances) == 1
        and "input.type_text" not in specs
    )


def _resolve_training_blueprint_for_verification(
    base: Path,
    prep: dict[str, Any],
    store: BehaviorLearningEvidenceStore,
) -> tuple[Path, str]:
    preferred = training_path(base)
    if preferred.is_file():
        return preferred.resolve(strict=False), "exact_requested_path"

    prepared_at_ms = int(prep.get("prepared_at_epoch_ms", 0) or 0)
    semantic_candidates: list[tuple[Path, str, int, int]] = []
    for path in _current_gate_blueprint_candidates(base, prepared_at_ms):
        try:
            project = load_blueprint_v2(path)
        except Exception:
            continue
        if not _is_training_blueprint(project):
            continue
        sha = _blueprint_sha256(path)
        evidence = tuple(item for item in store.evidence() if item.blueprint_sha256 == sha and item.outcome == VERIFIED_SUCCESS)
        semantic_candidates.append((path, sha, len(evidence), len({item.behavior_revision_id for item in evidence})))

    strong = [item for item in semantic_candidates if item[2] >= 3 and item[3] == 1]
    if len(strong) == 1:
        return strong[0][0], "bounded_runs_latest_semantics_plus_verified_evidence"
    if len(strong) > 1:
        raise RuntimeError(
            "manual UI training Blueprint path is ambiguous; current-gate evidence-backed candidates="
            + repr([str(item[0]) for item in strong])
        )

    # Final fail-closed recovery: exact terminal evidence may point to a user-chosen
    # path outside runs/latest, or to the durable exact-source archive.  Because the
    # gate uses an isolated evidence repository, require exactly one SHA with >=3
    # verified successes and exactly one revision before accepting it.
    by_sha: dict[str, list[Any]] = {}
    for item in store.evidence():
        if item.outcome == VERIFIED_SUCCESS:
            by_sha.setdefault(item.blueprint_sha256, []).append(item)
    evidence_sources: list[Path] = []
    for _sha, items in by_sha.items():
        if len(items) < 3 or len({item.behavior_revision_id for item in items}) != 1:
            continue
        resolved = store.resolve_integrity_source_path(items[0])
        if not resolved.is_file():
            continue
        try:
            project = load_blueprint_v2(resolved)
        except Exception:
            continue
        if _is_training_blueprint(project):
            evidence_sources.append(resolved.resolve(strict=False))
    unique = tuple(dict.fromkeys(evidence_sources))
    if len(unique) == 1:
        return unique[0], "isolated_verified_evidence_exact_source"
    raise RuntimeError(
        f"manual UI training Blueprint not found at requested path {preferred}; "
        f"bounded_candidates={[str(item[0]) for item in semantic_candidates]}; "
        f"evidence_sources={[str(item) for item in unique]}"
    )


def _resolve_reuse_blueprint_for_verification(
    base: Path,
    prep: dict[str, Any],
    *,
    selected_revision: str,
) -> tuple[Path, str]:
    preferred = reuse_path(base)
    if preferred.is_file():
        return preferred.resolve(strict=False), "exact_requested_path"

    prepared_at_ms = int(prep.get("prepared_at_epoch_ms", 0) or 0)
    matches: list[Path] = []
    for path in _current_gate_blueprint_candidates(base, prepared_at_ms):
        try:
            project = load_blueprint_v2(path)
        except Exception:
            continue
        if _is_learned_reuse_blueprint(project, selected_revision=selected_revision):
            matches.append(path)
    unique = tuple(dict.fromkeys(matches))
    if len(unique) == 1:
        return unique[0], "bounded_runs_latest_learned_reuse_semantics"
    if len(unique) > 1:
        raise RuntimeError(
            "manual UI learned-reuse Blueprint path is ambiguous; current-gate candidates="
            + repr([str(item) for item in unique])
        )
    raise RuntimeError(
        f"manual UI learned-reuse Blueprint not found at requested path {preferred}; "
        "no unique current-gate learned_behavior_reuse parent was found under runs/latest"
    )


def readiness(root: Path | None = None) -> dict[str, Any]:
    base = root or _root()
    seed = fixture_seed_path(base)
    registry = default_registry()
    checks: dict[str, bool] = {
        "fixture_seed_present": seed.is_file(),
        "surface_module_present": (base / "automation_studio" / "phase14e_self_learning_surface.py").is_file(),
        "normal_ui_goal_service_present": (base / "automation_studio" / "self_authoring_ui_goal.py").is_file(),
        "normal_ui_learning_service_present": (base / "automation_studio" / "self_authoring_ui_learning.py").is_file(),
        "learned_library_present": (base / "automation_studio" / "learned_behavior_library.py").is_file(),
        "native_wgc_host_present": (base / "native" / "capture_host_wgc_gpu" / "bin" / "Release" / "automation_capture_host_wgc_gpu.exe").is_file(),
    }
    details: dict[str, Any] = {}
    if seed.is_file():
        try:
            project = load_blueprint_v2(seed)
            validation = validate_blueprint_v2(project, registry, source_path=seed)
            compiled = compile_saved_blueprint_product(seed)
            ready = inspect_self_authoring_ui_readiness(project, registry, project_path=seed, dirty=False)
            profile = single_goal_adapter_profile(project)
            profile_validation = validate_goal_adapter_profile_for_authoring(profile)
            checks.update(
                {
                    "fixture_seed_standard_valid": validation.ok,
                    "fixture_seed_standard_compiles": compiled.plan.meta.get("compiler") == "blueprint_v2_to_runtime_plan",
                    "fixture_seed_unique_product_path": compiled.plan.meta.get("product_path") == "saved_blueprint_v2_to_runtime_plan_to_unique_runner",
                    "fixture_seed_readiness_ready": ready.ready,
                    "fixture_seed_has_explicit_project_editing_identity": has_explicit_project_editing_identity(project),
                    "fixture_seed_requires_capture_transport": "capture_transport" in ready.required_resource_types,
                    "fixture_seed_has_no_goal_behavior": project.meta.get("contains_goal_behavior") is False,
                    "fixture_seed_goal_profile_valid": not profile_validation,
                    "fixture_seed_goal_profile_uses_bounded_local_qwen": str(profile.get("adapter_mode", "") or "") == "schema_constrained_llm"
                    and str(profile.get("model_provider_id", "") or "") == PROVIDER_ID
                    and str(profile.get("model_id", "") or "") == MODEL_ID,
                }
            )
        except Exception as exc:
            checks["fixture_seed_standard_valid"] = False
            checks["fixture_seed_standard_compiles"] = False
            checks["fixture_seed_unique_product_path"] = False
            checks["fixture_seed_readiness_ready"] = False
            checks["fixture_seed_has_explicit_project_editing_identity"] = False
            checks["fixture_seed_requires_capture_transport"] = False
            checks["fixture_seed_has_no_goal_behavior"] = False
            checks["fixture_seed_goal_profile_valid"] = False
            checks["fixture_seed_goal_profile_uses_bounded_local_qwen"] = False
            details["seed_error"] = f"{type(exc).__name__}: {exc}"

    registry_env = str(os.environ.get(GOAL_MODEL_PROVIDER_REGISTRY_ENV, "") or "").strip()
    host = create_default_bounded_goal_model_provider_host(project_root=base)
    provider = host.resolve(PROVIDER_ID, MODEL_ID)
    models, ollama_error = _ollama_tags(DEFAULT_OLLAMA_BASE_URL)
    checks.update(
        {
            "provider_registry_env_present": bool(registry_env),
            "provider_registry_not_blocked": host.diagnostics().get("registry_blocked") is False,
            "exact_local_qwen_provider_registered": provider is not None,
            "ollama_api_reachable": not ollama_error,
            "qwen_model_present": MODEL_ID in set(models),
        }
    )
    return {
        "schema": "phase14e_normal_ui_self_learning_readiness_v0_1",
        "contract": CONTRACT,
        "app_version": APP_VERSION,
        "ok": all(checks.values()),
        "checks": checks,
        "details": details,
    }


def prepare(root: Path | None = None) -> dict[str, Any]:
    base = root or _root()
    source = fixture_seed_path(base)
    target = working_seed_path(base)
    if not source.is_file():
        raise RuntimeError(f"fixture seed missing: {source}")
    if target.exists():
        raise RuntimeError(f"working seed already exists; gate preparation is one-shot: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)
    payload = {
        "schema": PREPARATION_SCHEMA,
        "contract": CONTRACT,
        "app_version": APP_VERSION,
        "prepared_at_epoch_ms": int(time.time() * 1000),
        "fixture_seed_path": source.as_posix(),
        "working_seed_path": target.as_posix(),
        "working_seed_sha256": _file_sha256(target),
        "training_blueprint_path": training_path(base).as_posix(),
        "reuse_blueprint_path": reuse_path(base).as_posix(),
        "surface_report_path": surface_report_path(base).as_posix(),
        "raw_goal_text": RAW_GOAL_TEXT,
        "expected_text": EXPECTED_TEXT,
        "target_title": TITLE,
        "manual_product_ui_required": True,
        "authority": {
            "gate_authors_goal_behavior": False,
            "gate_promotes_behavior": False,
            "gate_composes_reuse_parent": False,
            "gate_executes_runtime_plan": False,
            "gate_creates_runner": False,
            "gate_dispatches_input": False,
        },
    }
    _write_json(preparation_path(base), payload)
    return payload


def verify(root: Path | None = None) -> dict[str, Any]:
    base = root or _root()
    prep = _load_json(preparation_path(base))
    surface = _load_json(surface_report_path(base))

    registry = default_registry()
    repository = create_default_durable_behavior_learning_repository()
    store = BehaviorLearningEvidenceStore(durable_repository=repository)

    train_path, training_resolution = _resolve_training_blueprint_for_verification(base, prep, store)
    training = load_blueprint_v2(train_path)
    train_validation = validate_blueprint_v2(training, registry, source_path=train_path)
    train_compile = compile_saved_blueprint_product(train_path)
    training_sha = _file_sha256(train_path)

    evidence = tuple(
        item
        for item in store.evidence()
        if item.blueprint_sha256 == training_sha and item.outcome == VERIFIED_SUCCESS
    )
    revision_ids = sorted({item.behavior_revision_id for item in evidence})
    current_catalog_revision = build_capability_catalog_snapshot(registry).catalog_revision
    assessments = []
    evaluator = BehaviorReliabilityEvaluator(store)
    for revision_id in revision_ids:
        assessments.append(
            evaluator.assess_revision(
                revision_id,
                current_catalog_revision=current_catalog_revision,
                verify_source_integrity=True,
            )
        )
    eligible = [item for item in assessments if item.status == RELIABILITY_ELIGIBLE and item.promotion_eligible]

    library = create_default_learned_behavior_library_repository()
    library_snapshot = library.snapshot(validate_assets=True)
    entries = list(library_snapshot.get("entries", []) or [])
    selected_revision = eligible[0].behavior_revision_id if len(eligible) == 1 else ""
    selected_entries = [
        item for item in entries
        if str(item.get("behavior_revision_id", "") or "") == selected_revision and item.get("integrity_ok") is True
    ]
    promoted_path = Path(selected_entries[0].get("asset_path", "")).resolve(strict=False) if len(selected_entries) == 1 else None
    promoted_ok = False
    promoted_meta: dict[str, Any] = {}
    if promoted_path is not None and promoted_path.is_file():
        promoted = load_blueprint_v2(promoted_path)
        promoted_meta = dict(promoted.meta.get("behavior_promotion", {}) or {})
        promoted_ok = validate_blueprint_v2(promoted, registry, source_path=promoted_path).ok

    learned_reuse_path, reuse_resolution = _resolve_reuse_blueprint_for_verification(
        base, prep, selected_revision=selected_revision
    )
    reuse_project = load_blueprint_v2(learned_reuse_path)
    reuse_validation = validate_blueprint_v2(reuse_project, registry, source_path=learned_reuse_path)
    reuse_compile = compile_saved_blueprint_product(learned_reuse_path)

    reuse_meta = dict(reuse_project.meta.get("behavior_reuse", {}) or {})
    diag_path, diagnostics = _latest_matching_diagnostics(
        base,
        int(prep.get("prepared_at_epoch_ms", 0) or 0),
    )
    supervised = diagnostics.get("supervised_desktop_io", {}) if isinstance(diagnostics, dict) else {}
    capture = diagnostics.get("capture_backend_product", {}) if isinstance(diagnostics, dict) else {}

    training_specs = {str(node.spec or "") for node in training.nodes}
    reuse_specs = {str(node.spec or "") for node in reuse_project.nodes}
    checks = {
        "preparation_schema_exact": prep.get("schema") == PREPARATION_SCHEMA,
        "gate_never_authored_promoted_or_dispatched": all(value is False for value in dict(prep.get("authority", {}) or {}).values()),
        "surface_schema_exact": surface.get("schema") == SURFACE_SCHEMA,
        "surface_title_exact": surface.get("title") == TITLE,
        "surface_last_success_text_exact": surface.get("last_success_text") == EXPECTED_TEXT,
        "surface_three_training_plus_one_reuse_successes": int(surface.get("success_count", 0) or 0) >= 4,
        "training_blueprint_resolved_fail_closed": train_path.is_file(),
        "training_blueprint_standard_validator_pass": train_validation.ok,
        "training_blueprint_standard_compiler_pass": train_compile.plan.meta.get("compiler") == "blueprint_v2_to_runtime_plan",
        "training_blueprint_unique_product_path": train_compile.plan.meta.get("product_path") == "saved_blueprint_v2_to_runtime_plan_to_unique_runner",
        "training_blueprint_is_self_authored_goal_behavior": training.meta.get("contains_goal_behavior") is True and isinstance(training.meta.get("self_authoring_draft"), dict),
        "training_blueprint_contains_atomic_type_text": "input.type_text" in training_specs,
        "exact_training_revision_has_three_verified_successes": len(evidence) >= 3 and len(revision_ids) == 1,
        "exact_training_revision_default_policy_eligible": len(eligible) == 1 and eligible[0].verified_success_count >= 3,
        "ui_learned_library_has_one_matching_usable_entry": len(selected_entries) == 1,
        "promoted_asset_is_normal_valid_blueprint": promoted_ok,
        "promoted_asset_provenance_matches_training_revision": bool(promoted_meta)
        and str(promoted_meta.get("behavior_revision_id", "") or "") == selected_revision
        and str(promoted_meta.get("source_blueprint_sha256", "") or "") == training_sha,
        "reuse_blueprint_resolved_fail_closed": learned_reuse_path.is_file(),
        "reuse_parent_standard_validator_pass": reuse_validation.ok,
        "reuse_parent_standard_compiler_pass": reuse_compile.plan.meta.get("compiler") == "blueprint_v2_to_runtime_plan",
        "reuse_parent_unique_product_path": reuse_compile.plan.meta.get("product_path") == "saved_blueprint_v2_to_runtime_plan_to_unique_runner",
        "reuse_mode_is_learned_not_fallback": str(reuse_meta.get("mode", "") or "") == "learned_behavior_reuse" and reuse_meta.get("self_authoring_fallback_used") is False,
        "reuse_parent_has_one_project_capability_import": len(reuse_project.project_capability_imports) == 1,
        "reuse_parent_has_one_subblueprint_instance": len(reuse_project.subblueprint_instances) == 1,
        "reuse_parent_does_not_copy_atomic_type_text_node": "input.type_text" not in reuse_specs,
        "reuse_selected_revision_matches_promoted_revision": str(reuse_meta.get("selected_behavior_revision_id", "") or "") == selected_revision,
        "canonical_runtime_diagnostics_found": diag_path is not None,
        "real_input_exactly_one_action": int(supervised.get("action_count", 0) or 0) == 1,
        "input_receipt_present": int(supervised.get("receipt_count", len(supervised.get("receipts", []) or [])) or 0) == 1,
        "input_terminal_clean": supervised.get("input_clean") is True,
        "no_held_keys": list(supervised.get("held_keys", []) or []) == [],
        "no_held_mouse_buttons": list(supervised.get("held_mouse_buttons", []) or []) == [],
        "input_service_closed": supervised.get("closed") is True,
        "capture_service_closed": capture.get("closed") is True,
    }
    payload = {
        "schema": VERIFICATION_SCHEMA,
        "contract": CONTRACT,
        "app_version": APP_VERSION,
        "ok": all(checks.values()),
        "checks": checks,
        "requested_training_blueprint_path": training_path(base).as_posix(),
        "training_blueprint_path": train_path.as_posix(),
        "training_blueprint_resolution": training_resolution,
        "training_blueprint_sha256": training_sha,
        "selected_behavior_revision_id": selected_revision,
        "matching_verified_evidence_count": len(evidence),
        "library_snapshot": library_snapshot,
        "promoted_asset_path": promoted_path.as_posix() if promoted_path is not None else "",
        "requested_reuse_blueprint_path": reuse_path(base).as_posix(),
        "reuse_blueprint_path": learned_reuse_path.as_posix(),
        "reuse_blueprint_resolution": reuse_resolution,
        "surface_success_count": int(surface.get("success_count", 0) or 0),
        "service_diagnostics_path": str(diag_path or ""),
        "verification_artifact_discovery": {
            "bounded_to_runs_latest": True,
            "arbitrary_directory_crawl": False,
            "product_library_authority": False,
            "runtime_authority": False,
            "promotion_authority": False,
        },
    }
    _write_json(verification_path(base), payload)
    return payload


def manual_instructions(root: Path | None = None) -> str:
    base = root or _root()
    return "\n".join(
        (
            "[OK] Phase 14E real normal-UI gate is ready.",
            "",
            "[MANUAL PRODUCT GATE]",
            "",
            "A. FIRST GOAL - SELF-AUTHORING",
            '  1. In the opened Environment Seed tab, open "コヨリ · 自写 / 学习" and confirm READINESS = READY.',
            "  2. Goal text (paste exactly):",
            f"     {RAW_GOAL_TEXT}",
            '  3. Locale: zh-CN. Click "生成新的 Blueprint…".',
            "  4. Recommended gate artifact path (the verifier also accepts one unique current-gate evidence-backed Saved Blueprint if you keep the UI-suggested filename):",
            f"     {training_path(base)}",
            "  5. Wait for the new normal Blueprint tab to open. Do not edit or re-save it.",
            "",
            "B. LEARN FROM THREE REAL RUNS",
            "  6. Turn live-test ON and Run once. EXPECT target VERIFIED #1.",
            "  7. Wait for READY, Run again; wait for READY, Run a third time.",
            '  8. After VERIFIED #3, return to "コヨリ · 自写 / 学习". Refresh Learning if needed.',
            '  9. EXPECT the current exact revision = ELIGIBLE, then click "显式晋升到 Learned Library".',
            " 10. EXPECT PROMOTION OK / PROMOTED. Do not use any BAT promotion helper.",
            "",
            "C. SECOND GOAL - REUSE WHAT WAS LEARNED",
            f" 11. Switch back to the original Environment Seed tab: {working_seed_path(base).name}",
            " 12. Enter the SAME Goal text and generate another Blueprint.",
            " 13. Recommended gate artifact path (the verifier also accepts one unique current-gate learned-reuse Saved Blueprint under runs/latest):",
            f"     {reuse_path(base)}",
            " 14. In the new tab, the behavior should be a learned SubBlueprint / ProjectCapability import, not a copied input.type_text node.",
            " 15. Turn live-test ON and Run exactly once. EXPECT the target reaches VERIFIED #4 or higher.",
            "",
            "D. FINAL VERIFICATION",
            " 16. Run:",
            "     .\\scripts\\verify_phase14e_normal_ui_self_learning_product_gate_keep_open.bat",
            "",
            "[IMPORTANT] All authoring, Promotion and Run actions above must happen in the normal Qt UI.",
            "            This gate script only prepared the external surface + Environment Seed and will not do them for you.",
        )
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Phase 14E normal UI self-learning product gate")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--prepare", action="store_true")
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--manual", action="store_true")
    args = parser.parse_args(argv)
    root = _root()
    try:
        if args.check:
            payload = readiness(root)
            print("Automation Studio Phase 14E - Normal UI Self-Learning Readiness")
            print("=================================================================")
            for key, value in payload["checks"].items():
                print(f"{key}: {'PASS' if value else 'FAIL'}")
            print(f"READY: {payload['ok']}")
            return 0 if payload["ok"] else 1
        if args.prepare:
            payload = prepare(root)
            print("Automation Studio Phase 14E - Normal UI Self-Learning Preparation")
            print("===================================================================")
            print("working_seed:", payload["working_seed_path"])
            print("training_blueprint:", payload["training_blueprint_path"])
            print("reuse_blueprint:", payload["reuse_blueprint_path"])
            print("goal:", payload["raw_goal_text"])
            print("PREPARED: PASS")
            return 0
        if args.manual:
            print(manual_instructions(root))
            return 0
        if args.verify:
            payload = verify(root)
            print("Automation Studio Phase 14E - Normal UI Self-Learning Product Gate Verification")
            print("==============================================================================")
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
