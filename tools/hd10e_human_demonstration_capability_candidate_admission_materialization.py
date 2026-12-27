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
    HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_DECISION_SCHEMA,
    HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_MATERIALIZATION_CONTRACT,
    HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_MATERIALIZATION_PROJECTION_SCHEMA,
    admit_and_materialize_human_demonstration_capability_candidates,
    validate_human_demonstration_capability_candidate_admission_decision,
    validate_human_demonstration_capability_candidate_admission_materialization,
)
from automation_studio.human_demonstration_capability_candidate_evidence_binding import (
    HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_EVIDENCE_BINDING_PROJECTION_SCHEMA,
    validate_human_demonstration_capability_candidate_verified_evidence_binding,
)


HD10E_HARNESS_SCHEMA = "hd10e_capability_candidate_admission_manifest_materialization_harness_v0_1"
HD10E_HARNESS_CONTRACT = (
    "hd10e_cli_committed_hd10d_source_explicit_decision_existing_lc1_manifest_artifact_"
    "materialization_no_library_registry_runtime_input_authority_v0_1"
)


def _mapping(value: Any, *, code: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise RuntimeError(code)
    return dict(value)


def _resolve(project_root: Path, path: Path) -> Path:
    return path.resolve(strict=False) if path.is_absolute() else (project_root / path).resolve(strict=False)


def _load_hd10d(project_root: Path, path: Path) -> tuple[Path, dict[str, Any]]:
    resolved = _resolve(project_root, path)
    if not resolved.is_file():
        raise RuntimeError(f"HD10E_HD10D_REPORT_NOT_FOUND:{resolved}")
    payload = _mapping(json.loads(resolved.read_text(encoding="utf-8")), code="HD10E_HD10D_REPORT_OBJECT_REQUIRED")
    if payload.get("schema") == HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_EVIDENCE_BINDING_PROJECTION_SCHEMA:
        projection = payload
    elif payload.get("ok") is True and isinstance(payload.get("projection"), Mapping):
        projection = dict(payload["projection"])
    else:
        raise RuntimeError(f"HD10E_HD10D_REPORT_OR_PROJECTION_REQUIRED:{resolved}")
    return resolved, validate_human_demonstration_capability_candidate_verified_evidence_binding(projection)


def _load_decision(project_root: Path, path: Path) -> tuple[Path, dict[str, Any]]:
    resolved = _resolve(project_root, path)
    if not resolved.is_file():
        raise RuntimeError(f"HD10E_ADMISSION_DECISION_NOT_FOUND:{resolved}")
    payload = _mapping(json.loads(resolved.read_text(encoding="utf-8")), code="HD10E_ADMISSION_DECISION_OBJECT_REQUIRED")
    if payload.get("schema") == HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_DECISION_SCHEMA:
        decision = payload
    elif payload.get("ok") is True and isinstance(payload.get("admission_decision"), Mapping):
        decision = dict(payload["admission_decision"])
    else:
        raise RuntimeError(f"HD10E_ADMISSION_DECISION_PACKET_REQUIRED:{resolved}")
    validate_human_demonstration_capability_candidate_admission_decision(decision)
    return resolved, decision


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Koyori HD10E explicit CapabilityCandidate admission + LC1 manifest materialization"
    )
    parser.add_argument("--project-root", default=".")
    parser.add_argument(
        "--report",
        action="append",
        default=[],
        help="Committed HD10D harness report or raw projection. May be repeated.",
    )
    parser.add_argument(
        "--decision",
        action="append",
        default=[],
        help=(
            "Explicit source-bound HD10E admission decision packet. Optional and may be repeated. "
            "Readiness alone never admits a candidate."
        ),
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    project_root = Path(args.project_root).expanduser().resolve(strict=False)
    if not args.report:
        print("[FAIL] HD10E_AT_LEAST_ONE_HD10D_SOURCE_REQUIRED", file=sys.stderr)
        return 1
    try:
        source_paths: list[str] = []
        sources: list[dict[str, Any]] = []
        for value in args.report:
            path, projection = _load_hd10d(project_root, Path(value).expanduser())
            source_paths.append(str(path))
            sources.append(projection)

        decision_paths: list[str] = []
        decisions: list[dict[str, Any]] = []
        for value in args.decision:
            path, decision = _load_decision(project_root, Path(value).expanduser())
            decision_paths.append(str(path))
            decisions.append(decision)

        timestamp = time.strftime("%Y%m%d-%H%M%S")
        run_root = project_root / "runs" / "latest" / "hd10e_capability_candidate_admission_materialization"
        run_dir = run_root / timestamp
        run_dir.mkdir(parents=True, exist_ok=True)

        projection = admit_and_materialize_human_demonstration_capability_candidates(
            sources,
            decisions,
            project_root=project_root,
            artifact_root=run_dir,
        )
        validate_human_demonstration_capability_candidate_admission_materialization(projection)

        report = {
            "schema": HD10E_HARNESS_SCHEMA,
            "contract": HD10E_HARNESS_CONTRACT,
            "ok": True,
            "source_hd10d_reports": source_paths,
            "source_admission_decisions": decision_paths,
            "hd10e_schema": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_MATERIALIZATION_PROJECTION_SCHEMA,
            "hd10e_contract": HUMAN_DEMONSTRATION_CAPABILITY_CANDIDATE_ADMISSION_MATERIALIZATION_CONTRACT,
            "projection": projection,
            "summary": {
                "source_count": int(projection["source_hd10d_projection_count"]),
                "decision_packet_count": int(projection["admission_decision_packet_count"]),
                "admission_record_count": int(projection["capability_candidate_admission_record_count"]),
                "admitted_candidate_count": int(projection["admitted_candidate_count"]),
                "materialized_manifest_count": int(projection["materialized_manifest_count"]),
                "rejected_candidate_count": int(projection["rejected_candidate_count"]),
                "pending_decision_count": int(projection["pending_decision_count"]),
                "residual_count": int(projection["capability_candidate_admission_manifest_residual_count"]),
                "registry_mutated": bool(projection["registry_mutated"]),
            },
        }
        output = run_dir / "hd10e_capability_candidate_admission_manifest_materialization_report.json"
        latest = run_root / "latest_report.json"
        text = json.dumps(report, ensure_ascii=False, indent=2)
        output.write_text(text, encoding="utf-8")
        latest.write_text(text, encoding="utf-8")

        summary = report["summary"]
        print("Automation Studio / Koyori HD10E Explicit Candidate Admission + LC1 Manifest Materialization")
        print("=" * 120)
        print(
            f"[OK] sources={summary['source_count']} decisions={summary['decision_packet_count']} "
            f"records={summary['admission_record_count']} admitted={summary['admitted_candidate_count']} "
            f"manifests={summary['materialized_manifest_count']} rejected={summary['rejected_candidate_count']} "
            f"pending={summary['pending_decision_count']} residuals={summary['residual_count']}"
        )
        print(
            "[BOUNDARY] admission_ready is never self-promoting; only an explicit source-bound human or approved-project-policy decision may admit a candidate"
        )
        print(
            "[BOUNDARY] approved candidates materialize only the existing LC1 LearnedCapabilityManifest artifact; LibraryMembership=False Registry=False BlueprintMaterialized=False RuntimePlan=False Runner=False Capture=False input=False model=False"
        )
        print(f"[INFO] Report: {output}")
        print("[OK] HD10E explicit candidate admission / manifest materialization passed")
        return 0
    except Exception as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
