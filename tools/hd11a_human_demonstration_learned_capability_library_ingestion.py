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

from automation_studio.human_demonstration_capability_candidate_admission_materialization import (
    HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_MATERIALIZATION_PROJECTION_SCHEMA,
    validate_human_demonstration_capability_candidate_admission_materialization,
)
from automation_studio.human_demonstration_learned_capability_library_ingestion import (
    HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_LIBRARY_INGESTION_CONTRACT,
    HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_LIBRARY_INGESTION_SCHEMA,
    ingest_human_demonstration_learned_capability_library_membership,
    validate_human_demonstration_learned_capability_library_ingestion,
)
from automation_studio.learned_behavior_library import resolve_learned_behavior_library_root


HD11A_HARNESS_SCHEMA = "hd11a_human_demonstration_learned_capability_library_ingestion_harness_v0_1"
HD11A_HARNESS_CONTRACT = (
    "hd11a_cli_committed_hd10e_exact_approved_asset_staging_existing_library_membership_"
    "no_registry_runtime_input_authority_v0_1"
)


def _mapping(value: Any, *, code: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise RuntimeError(code)
    return dict(value)


def _resolve(project_root: Path, path: Path) -> Path:
    return path.resolve(strict=False) if path.is_absolute() else (project_root / path).resolve(strict=False)


def _load_hd10e(project_root: Path, path: Path) -> tuple[Path, Path, dict[str, Any]]:
    resolved = _resolve(project_root, path)
    if not resolved.is_file():
        raise RuntimeError(f"HD11A_HD10E_REPORT_NOT_FOUND:{resolved}")
    payload = _mapping(json.loads(resolved.read_text(encoding="utf-8")), code="HD11A_HD10E_REPORT_OBJECT_REQUIRED")
    if payload.get("schema") == HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_MATERIALIZATION_PROJECTION_SCHEMA:
        projection = payload
    elif payload.get("ok") is True and isinstance(payload.get("projection"), Mapping):
        projection = dict(payload["projection"])
    else:
        raise RuntimeError(f"HD11A_HD10E_REPORT_OR_PROJECTION_REQUIRED:{resolved}")
    return resolved, resolved.parent, validate_human_demonstration_capability_candidate_admission_materialization(projection)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Koyori HD11A approved HD10E LC1 Manifest -> existing LearnedBehaviorLibrary membership ingestion"
    )
    parser.add_argument("--project-root", default=".")
    parser.add_argument(
        "--report",
        action="append",
        default=[],
        help="Committed HD10E harness report or raw projection file. May be repeated.",
    )
    parser.add_argument(
        "--library-root",
        default="",
        help="Explicit LearnedBehaviorLibrary root. Defaults to normal product repository resolution.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    project_root = Path(args.project_root).expanduser().resolve(strict=False)
    if not args.report:
        print("[FAIL] HD11A_AT_LEAST_ONE_HD10E_SOURCE_REQUIRED", file=sys.stderr)
        return 1
    try:
        source_paths: list[str] = []
        artifact_roots: list[Path] = []
        sources: list[dict[str, Any]] = []
        for value in args.report:
            path, artifact_root, projection = _load_hd10e(project_root, Path(value).expanduser())
            source_paths.append(str(path))
            artifact_roots.append(artifact_root)
            sources.append(projection)

        library_root = (
            _resolve(project_root, Path(args.library_root).expanduser())
            if str(args.library_root or "").strip()
            else resolve_learned_behavior_library_root()
        )
        timestamp = time.strftime("%Y%m%d-%H%M%S")
        run_root = project_root / "runs" / "latest" / "hd11a_learned_capability_library_ingestion"
        run_dir = run_root / timestamp
        run_dir.mkdir(parents=True, exist_ok=True)

        projection = ingest_human_demonstration_learned_capability_library_membership(
            sources,
            project_root=project_root,
            artifact_roots=artifact_roots,
            library_root=library_root,
        )
        validate_human_demonstration_learned_capability_library_ingestion(projection)

        report = {
            "schema": HD11A_HARNESS_SCHEMA,
            "contract": HD11A_HARNESS_CONTRACT,
            "ok": True,
            "source_hd10e_reports": source_paths,
            "library_root": str(library_root),
            "hd11a_schema": HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_LIBRARY_INGESTION_SCHEMA,
            "hd11a_contract": HUMAN_DEMONSTRATION_LEARNED_CAPABILITY_LIBRARY_INGESTION_CONTRACT,
            "projection": projection,
            "summary": {
                "source_count": int(projection["source_hd10e_projection_count"]),
                "record_count": int(projection["library_membership_record_count"]),
                "registered_membership_count": int(projection["registered_membership_count"]),
                "non_ingested_source_record_count": int(projection["non_ingested_source_record_count"]),
                "residual_count": int(projection["library_ingestion_residual_count"]),
                "library_revision_before": int(projection["library_revision_before"]),
                "library_revision_after": int(projection["library_revision_after"]),
                "library_membership_mutated": bool(projection["library_membership_mutated"]),
                "registry_mutated": bool(projection["registry_mutated"]),
            },
        }
        output = run_dir / "hd11a_learned_capability_library_ingestion_report.json"
        latest = run_root / "latest_report.json"
        text = json.dumps(report, ensure_ascii=False, indent=2)
        output.write_text(text, encoding="utf-8")
        latest.write_text(text, encoding="utf-8")

        summary = report["summary"]
        print("Automation Studio / Koyori HD11A Learned Capability Library Membership Ingestion")
        print("=" * 120)
        print(
            f"[OK] sources={summary['source_count']} records={summary['record_count']} "
            f"registered={summary['registered_membership_count']} "
            f"non_ingested={summary['non_ingested_source_record_count']} residuals={summary['residual_count']} "
            f"library_revision={summary['library_revision_before']}->{summary['library_revision_after']}"
        )
        print(
            "[BOUNDARY] only exact already-approved HD10E LC1 Manifest + verified Blueprint bytes may enter the existing LearnedBehaviorLibrary; no promotion truth is invented"
        )
        print(
            "[BOUNDARY] RegistrySync=False RegistryMutation=False BlueprintAuthored=False RuntimePlan=False Runner=False Capture=False input=False model=False"
        )
        print(f"[INFO] Library root: {library_root}")
        print(f"[INFO] Report: {output}")
        print("[OK] HD11A learned capability Library membership ingestion passed")
        return 0
    except Exception as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
