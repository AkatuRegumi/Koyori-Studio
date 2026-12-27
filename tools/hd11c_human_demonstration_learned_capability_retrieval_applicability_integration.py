from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import time
from typing import Any, Mapping

if __package__ in (None, ""):
    _ROOT = Path(__file__).resolve().parents[1]
    if str(_ROOT) not in sys.path:
        sys.path.insert(0, str(_ROOT))

from automation_studio.human_demonstration_learned_capability_registry_synchronization import (
    HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_REGISTRY_SYNCHRONIZATION_SCHEMA,
    validate_human_demonstration_learned_capability_registry_synchronization,
)
from automation_studio.human_demonstration_learned_capability_retrieval_applicability_integration import (
    HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_RETRIEVAL_APPLICABILITY_INTEGRATION_CONTRACT,
    HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_RETRIEVAL_APPLICABILITY_INTEGRATION_SCHEMA,
    integrate_human_demonstration_learned_capability_retrieval_applicability,
    validate_human_demonstration_learned_capability_retrieval_applicability_integration,
)


HD11C_HARNESS_SCHEMA = "hd11c_human_demonstration_learned_capability_retrieval_applicability_integration_harness_v0_1"
HD11C_HARNESS_CONTRACT = (
    "hd11c_cli_hd11b_lineage_existing_sc1_sc2_semantic_stack_normal_sa1_product_retrieval_"
    "compatibility_no_materialization_no_execution_authority_v0_1"
)


def _mapping(value: Any, *, code: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise RuntimeError(code)
    return dict(value)


def _resolve(project_root: Path, path: Path) -> Path:
    return path.resolve(strict=False) if path.is_absolute() else (project_root / path).resolve(strict=False)


def _load_hd11b(project_root: Path, path: Path) -> tuple[Path, str, dict[str, Any]]:
    resolved = _resolve(project_root, path)
    if not resolved.is_file():
        raise RuntimeError(f"HD11C_HD11B_REPORT_NOT_FOUND:{resolved}")
    payload = _mapping(json.loads(resolved.read_text(encoding="utf-8")), code="HD11C_HD11B_REPORT_OBJECT_REQUIRED")
    library_root = str(payload.get("library_root") or "").strip()
    if payload.get("schema") == HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_REGISTRY_SYNCHRONIZATION_SCHEMA:
        projection = payload
        if not library_root:
            raise RuntimeError("HD11C_RAW_HD11B_PROJECTION_REQUIRES_LIBRARY_ROOT_OVERRIDE")
    elif payload.get("ok") is True and isinstance(payload.get("projection"), Mapping):
        projection = dict(payload["projection"])
        if not library_root:
            raise RuntimeError(f"HD11C_HD11B_HARNESS_LIBRARY_ROOT_MISSING:{resolved}")
    else:
        raise RuntimeError(f"HD11C_HD11B_REPORT_OR_PROJECTION_REQUIRED:{resolved}")
    return resolved, library_root, validate_human_demonstration_learned_capability_registry_synchronization(projection)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Koyori HD11C: project committed HD11B Registry lineage into the existing SC1/SC2 semantic index "
            "used by the normal SA1 product retrieval/applicability surface."
        )
    )
    parser.add_argument("--project-root", default=".")
    parser.add_argument(
        "--report",
        action="append",
        default=[],
        help="Committed HD11B harness report. May be repeated when all reports use the same Library root.",
    )
    parser.add_argument(
        "--library-root",
        default="",
        help="Explicit Library root override. Required only for raw HD11B projection files.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    project_root = Path(args.project_root).expanduser().resolve(strict=False)
    if not args.report:
        print("[FAIL] HD11C_AT_LEAST_ONE_HD11B_SOURCE_REQUIRED", file=sys.stderr)
        return 1
    try:
        source_paths: list[str] = []
        sources: list[dict[str, Any]] = []
        roots: set[Path] = set()
        override = str(args.library_root or "").strip()
        override_root = _resolve(project_root, Path(override).expanduser()) if override else None
        for value in args.report:
            resolved, reported_root, projection = _load_hd11b(project_root, Path(value).expanduser())
            source_paths.append(str(resolved))
            sources.append(projection)
            root = override_root or Path(reported_root).expanduser().resolve(strict=False)
            roots.add(root)
        if len(roots) != 1:
            raise RuntimeError("HD11C_HD11B_SOURCES_MUST_SHARE_ONE_LIBRARY_ROOT")
        library_root = next(iter(roots))

        timestamp = time.strftime("%Y%m%d-%H%M%S")
        run_root = project_root / "runs" / "latest" / "hd11c_learned_capability_retrieval_applicability_integration"
        run_dir = run_root / timestamp
        run_dir.mkdir(parents=True, exist_ok=True)

        projection = integrate_human_demonstration_learned_capability_retrieval_applicability(
            sources,
            library_root=library_root,
        )
        validate_human_demonstration_learned_capability_retrieval_applicability_integration(projection)
        report = {
            "schema": HD11C_HARNESS_SCHEMA,
            "contract": HD11C_HARNESS_CONTRACT,
            "ok": True,
            "source_hd11b_reports": source_paths,
            "library_root": str(library_root),
            "hd11c_schema": HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_RETRIEVAL_APPLICABILITY_INTEGRATION_SCHEMA,
            "hd11c_contract": HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_RETRIEVAL_APPLICABILITY_INTEGRATION_CONTRACT,
            "projection": projection,
            "summary": {
                "source_count": int(projection["source_hd11b_projection_count"]),
                "source_registry_entry_projected_count": int(projection["source_registry_entry_projected_count"]),
                "semantic_index_entry_count": int(projection["semantic_index_entry_count"]),
                "planning_eligible_entry_count": int(projection["planning_eligible_entry_count"]),
                "normal_product_retrieval_candidate_eligible_count": int(
                    projection["normal_product_retrieval_candidate_eligible_count"]
                ),
                "residual_count": int(projection["retrieval_applicability_residual_count"]),
            },
        }
        output = run_dir / "hd11c_learned_capability_retrieval_applicability_integration_report.json"
        latest = run_root / "latest_report.json"
        text = json.dumps(report, ensure_ascii=False, indent=2)
        output.write_text(text, encoding="utf-8")
        latest.write_text(text, encoding="utf-8")

        summary = report["summary"]
        print("Automation Studio / Koyori HD11C Normal Learned-Capability Retrieval + Applicability Integration")
        print("=" * 120)
        print(
            f"[OK] sources={summary['source_count']} projected={summary['source_registry_entry_projected_count']} "
            f"semantic_entries={summary['semantic_index_entry_count']} planning_eligible={summary['planning_eligible_entry_count']} "
            f"normal_product_candidates={summary['normal_product_retrieval_candidate_eligible_count']} residuals={summary['residual_count']}"
        )
        print(
            "[BOUNDARY] existing SC1/SC2 semantic knowledge + normal SA1 product retrieval surface are reused; "
            "no Human-Demonstration-specific retriever is created"
        )
        print(
            "[BOUNDARY] LibraryMutation=False RegistryMutation=False BlueprintMaterialized=False RuntimePlan=False "
            "Runner=False Capture=False input=False model=False"
        )
        print(f"[INFO] Library/Semantic root: {library_root}")
        print(f"[INFO] Report: {output}")
        print("[OK] HD11C normal learned-capability retrieval/applicability integration passed")
        return 0
    except Exception as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
