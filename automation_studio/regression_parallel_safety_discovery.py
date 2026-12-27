"""Conservative pytest parallel-safety discovery and execution planning.

Only test files that explicitly declare ``REGRESSION_META.parallel_safe=True``
and pass the static-risk screen may enter the xdist bucket. Every unclassified,
explicitly serial, or statically risky file remains fully executed in the
serial bucket. This module is validation infrastructure only; it never skips,
xfails, or weakens a test and does not change product Runtime semantics.
"""
from __future__ import annotations

import argparse
import ast
import fnmatch
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from automation_studio.app_version import APP_NAME, APP_VERSION

DEFAULT_SERIAL_ONLY_PATTERNS: tuple[str, ...] = (
    "tests/test_v*_release_contract.py",
    "tests/test_first_readonly_real_smoke_*.py",
    "tests/test_detection_bus_monitor_wait_event_*.py",
    "tests/test_v*_action_request_*_dryrun.py",
    "tests/test_*marker*.py",
    "tests/test_*living_doc*.py",
    "tests/test_*regression_hotfix.py",
    "tests/test_problem_resolution_policy_guard.py",
    "tests/test_release_metadata_api.py",
    "tests/test_v4534_hotfix*_overlay_workbench_invalid_layout_contract.py",
    "tests/test_v4233_unified_perception_product.py",
    "tests/test_v4234_generic_observer_profile.py",
    "tests/test_v4235_generic_patch_observer.py",
    "tests/test_v4236_generic_scalar_measurement_observer.py",
    "tests/test_v4237_resolved_evidence_provenance_gate.py",
    "tests/test_v4238_declarative_multi_source_fusion.py",
    "tests/test_v4239_resolved_evidence_scene_state_closure.py",
    "tests/test_v4240_bounded_correlated_perception_telemetry.py",
    "tests/test_v4241_current_product_readonly_profiler.py",
    "tests/test_v4242_explicit_wgc_readonly_product_bridge.py",
    "tests/test_v4243_same_product_capture_ab_profiler.py",
)

REPORT_SCHEMA = "regression_parallel_safety_discovery_v0_2"
REPORT_CONTRACT = "explicit_parallel_safe_allowlist_serial_by_default_v0_1"


@dataclass(frozen=True)
class RegressionMeta:
    tiers: tuple[str, ...] = ()
    area: str | None = None
    serial: bool | None = None
    parallel_safe: bool | None = None
    writes: tuple[str, ...] = ()
    source_chain: bool | None = None
    materializes_shared_artifact: bool | None = None


def split_patterns(value: str | None) -> list[str]:
    if not value:
        return list(DEFAULT_SERIAL_ONLY_PATTERNS)
    patterns: list[str] = []
    for raw in value.replace(",", ";").split(";"):
        item = raw.strip().replace("\\", "/")
        if item:
            patterns.append(item)
    return patterns


def _literal(value: ast.AST) -> Any:
    try:
        return ast.literal_eval(value)
    except Exception:
        return None


def read_regression_meta(path: Path) -> RegressionMeta:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except Exception:
        return RegressionMeta()
    data: dict[str, Any] | None = None
    for node in tree.body:
        if isinstance(node, ast.Assign):
            names = [target.id for target in node.targets if isinstance(target, ast.Name)]
            if "REGRESSION_META" in names:
                value = _literal(node.value)
                if isinstance(value, dict):
                    data = value
                    break
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == "REGRESSION_META":
            value = _literal(node.value) if node.value is not None else None
            if isinstance(value, dict):
                data = value
                break
    if not data:
        return RegressionMeta()
    tiers = data.get("tiers")
    writes = data.get("writes")
    return RegressionMeta(
        tiers=tuple(str(item) for item in tiers) if isinstance(tiers, (list, tuple, set)) else (),
        area=str(data["area"]) if isinstance(data.get("area"), str) else None,
        serial=data.get("serial") if isinstance(data.get("serial"), bool) else None,
        parallel_safe=data.get("parallel_safe") if isinstance(data.get("parallel_safe"), bool) else None,
        writes=tuple(str(item) for item in writes) if isinstance(writes, (list, tuple, set)) else (),
        source_chain=data.get("source_chain") if isinstance(data.get("source_chain"), bool) else None,
        materializes_shared_artifact=data.get("materializes_shared_artifact") if isinstance(data.get("materializes_shared_artifact"), bool) else None,
    )


def _rel(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


def _matches(rel: str, patterns: list[str]) -> list[str]:
    return [pattern for pattern in patterns if fnmatch.fnmatch(rel, pattern)]


def _static_flags(text: str) -> dict[str, bool]:
    normalized = text.replace("\\", "/").lower()
    return {
        "uses_tmp_path": "tmp_path" in text,
        "mentions_runs_latest": "runs/latest" in normalized,
        "mentions_materialize": "materialize_" in normalized or "--materialize" in normalized,
        "mentions_source_chain": any(
            token in normalized
            for token in ("source_chain", "source_resolution", "require_clean_source", "source_root", "selftest_source_root")
        ),
        "mentions_living_docs_or_markers": any(
            token in normalized for token in ("current release markers", "living docs", "app_version", "project_status", "ui_surface")
        ),
        "mentions_shared_artifact": any(
            token in normalized for token in ("runs/latest", "framebus_shadow", "sidecar", "materialize_", "write_")
        ),
    }


def _has_static_risk(meta: RegressionMeta, flags: dict[str, bool]) -> bool:
    return bool(
        flags["mentions_runs_latest"]
        or flags["mentions_materialize"]
        or flags["mentions_source_chain"]
        or flags["mentions_living_docs_or_markers"]
        or flags["mentions_shared_artifact"]
        or meta.source_chain is True
        or meta.materializes_shared_artifact is True
        or meta.writes
    )


def classify_test(path: Path, *, root: Path, serial_patterns: list[str]) -> dict[str, Any]:
    rel = _rel(path, root)
    text = path.read_text(encoding="utf-8", errors="replace")
    meta = read_regression_meta(path)
    flags = _static_flags(text)
    matched = _matches(rel, serial_patterns)
    risky = _has_static_risk(meta, flags)
    reasons: list[str] = []
    bucket = "serial_default_conservative"
    parallel_safe_candidate = False

    if matched:
        bucket = "serial_explicit_pattern"
        reasons.extend(f"matched_serial_pattern:{pattern}" for pattern in matched)
    elif meta.serial is True:
        bucket = "serial_explicit_regression_meta"
        reasons.append("REGRESSION_META.serial=True")
    elif meta.parallel_safe is False:
        bucket = "serial_explicit_regression_meta"
        reasons.append("REGRESSION_META.parallel_safe=False")
    elif meta.parallel_safe is True:
        if risky:
            bucket = "serial_declared_parallel_blocked_by_static_risk"
            reasons.append("REGRESSION_META.parallel_safe=True_but_static_risk_detected")
        else:
            bucket = "parallel_safe_declared_candidate"
            parallel_safe_candidate = True
            reasons.append("REGRESSION_META.parallel_safe=True")
    else:
        reasons.append("unclassified_defaults_to_serial")

    return {
        "path": rel,
        "bucket": bucket,
        "parallel_safe_candidate": parallel_safe_candidate,
        "serial_only": not parallel_safe_candidate,
        "reasons": reasons,
        "matched_serial_patterns": matched,
        "regression_meta": {
            "tiers": list(meta.tiers),
            "area": meta.area,
            "serial": meta.serial,
            "parallel_safe": meta.parallel_safe,
            "writes": list(meta.writes),
            "source_chain": meta.source_chain,
            "materializes_shared_artifact": meta.materializes_shared_artifact,
        },
        "static_flags": flags,
        "static_risk_detected": risky,
    }


def discover(*, root: Path, serial_patterns: list[str]) -> dict[str, Any]:
    tests_root = root / "tests"
    files = sorted(tests_root.glob("test_*.py")) if tests_root.exists() else []
    records = [classify_test(path, root=root, serial_patterns=serial_patterns) for path in files]
    by_bucket: dict[str, int] = {}
    for record in records:
        by_bucket[record["bucket"]] = by_bucket.get(record["bucket"], 0) + 1
    parallel_records = [record for record in records if record["parallel_safe_candidate"]]
    serial_records = [record for record in records if record["serial_only"]]
    serial_default_records = [record for record in records if record["bucket"] == "serial_default_conservative"]
    parallel_files = [str(record["path"]) for record in parallel_records]
    serial_files = [str(record["path"]) for record in serial_records]
    return {
        "schema_version": REPORT_SCHEMA,
        "contract": REPORT_CONTRACT,
        "app_name": APP_NAME,
        "app_version": APP_VERSION,
        "ok": True,
        "mode": "conservative_execution_plan_explicit_parallel_safe_only",
        "root": root.resolve().as_posix(),
        "serial_only_patterns": serial_patterns,
        "total_test_files": len(records),
        "serial_only_file_count": len(serial_records),
        "serial_default_file_count": len(serial_default_records),
        # Retained for consumers of the older report field. It now means the
        # actual eligible xdist bucket, never the unclassified bucket.
        "current_parallel_bucket_file_count": len(parallel_records),
        "parallel_safe_candidate_count": len(parallel_records),
        "bucket_counts": by_bucket,
        "policy": {
            "default_conservative": True,
            "xdist_requires_explicit_parallel_safe": True,
            "unclassified_defaults_to_serial": True,
            "parallel_safe_does_not_override_static_risk": True,
            "execution_plan_active": True,
            "does_not_skip_or_xfail_tests": True,
            "does_not_weaken_assertions": True,
        },
        "required_parallel_safe_conditions": [
            "REGRESSION_META.parallel_safe=True",
            "uses_only_tmp_path_or_other_isolated_temp_dirs",
            "does_not_read_or_write_runs_latest",
            "does_not_materialize_shared_artifact",
            "does_not_touch_living_docs_current_marker",
            "does_not_depend_on_source_chain_order",
        ],
        "parallel_execution_files": parallel_files,
        "serial_execution_files": serial_files,
        "records": records,
    }


def render_report(plan: dict[str, Any]) -> str:
    lines = [
        "Regression Parallel Safety Discovery",
        "====================================",
        f"Schema: {plan.get('schema_version')}",
        f"Contract: {plan.get('contract')}",
        f"APP_VERSION: {plan.get('app_version')}",
        f"OK: {plan.get('ok')}",
        f"Mode: {plan.get('mode')}",
        f"Total test files: {plan.get('total_test_files')}",
        f"Serial execution files: {plan.get('serial_only_file_count')}",
        f"Unclassified default-serial files: {plan.get('serial_default_file_count')}",
        f"Eligible xdist files: {plan.get('parallel_safe_candidate_count')}",
        "",
        "Serial-only patterns",
    ]
    lines.extend(f"  · {item}" for item in plan.get("serial_only_patterns") or [])
    lines.append("")
    lines.append("Bucket counts")
    for bucket, count in sorted((plan.get("bucket_counts") or {}).items()):
        lines.append(f"  · {bucket}: {count}")
    lines.append("")
    lines.append("Policy")
    for key, value in (plan.get("policy") or {}).items():
        lines.append(f"  · {key}={value}")
    return "\n".join(lines) + "\n"


def _write_manifest(path: Path, files: list[str]) -> None:
    path.write_text("".join(f"{item}\n" for item in files), encoding="utf-8")


def write_report(plan: dict[str, Any], output_dir: str | Path) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / "regression_plan.json"
    txt_path = out / "regression_parallel_safety_discovery.txt"
    parallel_manifest = out / "parallel_execution_files.txt"
    serial_manifest = out / "serial_execution_files.txt"
    json_path.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
    txt_path.write_text(render_report(plan), encoding="utf-8")
    _write_manifest(parallel_manifest, list(plan.get("parallel_execution_files") or []))
    _write_manifest(serial_manifest, list(plan.get("serial_execution_files") or []))
    return json_path, txt_path


def validate_report(plan: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if plan.get("schema_version") != REPORT_SCHEMA:
        errors.append("schema_version_mismatch")
    if plan.get("contract") != REPORT_CONTRACT:
        errors.append("contract_mismatch")
    if plan.get("ok") is not True:
        errors.append("payload_not_ok")
    policy = plan.get("policy") if isinstance(plan.get("policy"), dict) else {}
    if policy.get("xdist_requires_explicit_parallel_safe") is not True:
        errors.append("xdist_must_require_explicit_parallel_safe")
    if policy.get("unclassified_defaults_to_serial") is not True:
        errors.append("unclassified_must_default_to_serial")
    if policy.get("execution_plan_active") is not True:
        errors.append("execution_plan_must_be_active")
    if policy.get("does_not_skip_or_xfail_tests") is not True:
        errors.append("must_not_skip_or_xfail")
    if "tests/test_v*_action_request_*_dryrun.py" not in (plan.get("serial_only_patterns") or []):
        errors.append("action_request_dryrun_pattern_missing")

    records = plan.get("records") if isinstance(plan.get("records"), list) else []
    indexed = {record.get("path"): record for record in records if isinstance(record, dict)}
    for record in records:
        if not isinstance(record, dict) or not record.get("parallel_safe_candidate"):
            continue
        meta = record.get("regression_meta") if isinstance(record.get("regression_meta"), dict) else {}
        if meta.get("parallel_safe") is not True:
            errors.append(f"parallel_file_without_explicit_declaration:{record.get('path')}")
        if record.get("static_risk_detected") is True:
            errors.append(f"parallel_file_with_static_risk:{record.get('path')}")

    serial_files = list(plan.get("serial_execution_files") or [])
    parallel_files = list(plan.get("parallel_execution_files") or [])
    if len(serial_files) + len(parallel_files) != int(plan.get("total_test_files") or 0):
        errors.append("execution_manifest_does_not_cover_all_test_files")
    if set(serial_files).intersection(parallel_files):
        errors.append("execution_manifests_overlap")

    target = indexed.get("tests/test_v43713_action_request_runtime_admission_stub_dryrun.py")
    if not target:
        errors.append("v43713_regression_file_missing_from_discovery")
    elif target.get("serial_only") is not True:
        errors.append("v43713_regression_file_must_be_serial_only")
    return (not errors), errors


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Build a conservative pytest execution plan.")
    parser.add_argument("--root", default=".", help="project root containing tests/")
    parser.add_argument("--patterns", default=";".join(DEFAULT_SERIAL_ONLY_PATTERNS), help="semicolon-separated explicit serial patterns")
    parser.add_argument("--output-dir", default="runs/latest/regression_parallel_safety_discovery", help="directory for plan and manifests")
    parser.add_argument("--check", action="store_true", help="return non-zero if the execution-plan contract is invalid")
    parser.add_argument("--print", action="store_true", help="print the human-readable report")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    patterns = split_patterns(args.patterns)
    plan = discover(root=Path(args.root), serial_patterns=patterns)
    json_path, txt_path = write_report(plan, args.output_dir)
    valid, errors = validate_report(plan)
    if args.print:
        print(render_report(plan), end="")
        print(f"JSON: {json_path.as_posix()}")
        print(f"Text: {txt_path.as_posix()}")
    if args.check and not valid:
        for error in errors:
            print(f"[ERROR] {error}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
