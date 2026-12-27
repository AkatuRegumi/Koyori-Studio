from __future__ import annotations

"""HD6 latest-real-HD5 read-only segment visual-transition evidence harness."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import time
from typing import Any, Mapping

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import automation_studio.human_demonstration_episode_segmentation as hd3  # noqa: E402
import automation_studio.human_demonstration_segment_transition_evidence as hd4  # noqa: E402
from automation_studio.human_demonstration_episode_evidence import (  # noqa: E402
    default_human_demonstration_root,
)
from automation_studio.human_demonstration_segment_visual_transition_evidence import (  # noqa: E402
    HUMAN_DEMONSTRATION_SEGMENT_VISUAL_TRANSITION_CONTRACT,
    HUMAN_DEMONSTRATION_SEGMENT_VISUAL_TRANSITION_SCHEMA,
    project_human_demonstration_segment_visual_transitions,
    validate_human_demonstration_segment_visual_transition_projection,
)
from automation_studio.human_demonstration_visual_anchor_evidence import (  # noqa: E402
    validate_visual_anchor_record,
)


HD6_HARNESS_SCHEMA = "hd6_real_episode_segment_visual_transition_evidence_harness_v0_1"
HD6_HARNESS_CONTRACT = (
    "latest_successful_real_hd5_episode_reproject_hd3_hd4_then_compare_exact_durable_visual_anchor_brackets_"
    "bounded_spatial_support_no_semantics_no_causality_no_induction_no_registry_runtime_capture_or_input_authority_v0_1"
)
DEFAULT_HD5_REPORT = Path("runs/latest/hd5_real_visual_anchor_evidence_smoke/latest_report.json")


def _mapping(value: Any, *, code: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise RuntimeError(code)
    return dict(value)


def _file_sha256(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return "sha256:" + digest.hexdigest()


def _visual_root_works(root: Path, record: Mapping[str, Any]) -> bool:
    try:
        base = root.expanduser().resolve(strict=False)
        for item in record["anchor_evidence"]:
            path = (base / str(item["artifact_relative_path"])).resolve(strict=False)
            path.relative_to(base)
            if not path.is_file() or _file_sha256(path) != str(item["artifact_sha256"]):
                return False
        return True
    except Exception:
        return False


def _resolve_visual_root(
    *,
    report_path: Path,
    report: Mapping[str, Any],
    record: Mapping[str, Any],
    explicit_root: Path | None,
) -> Path:
    candidates: list[Path] = []
    if explicit_root is not None:
        candidates.append(explicit_root)
    # Temporary HD5 resident stores evidence next to the timestamped smoke report.
    if str(report.get("resident_mode", "")) == "temporary_isolated_resident":
        candidates.append(report_path.parent / "evidence")
    # Also try the run-root evidence path unconditionally for resilient replay.
    candidates.append(report_path.parent / "evidence")
    # ``latest_report.json`` is a copy in the run root, while an isolated Resident
    # stores its evidence inside the timestamped child run directory.  Discover
    # only immediate child evidence roots and verify every artifact hash before use.
    try:
        child_dirs = sorted(
            (item for item in report_path.parent.iterdir() if item.is_dir()),
            key=lambda item: item.name,
            reverse=True,
        )[:64]
    except OSError:
        child_dirs = []
    candidates.extend(item / "evidence" for item in child_dirs)
    # Reused/default Resident uses the canonical relocatable human-demonstration root.
    candidates.append(default_human_demonstration_root())

    env_root = str(os.environ.get("AUTOMATION_STUDIO_HUMAN_DEMONSTRATION_ROOT", "") or "").strip()
    if env_root:
        candidates.insert(0, Path(env_root))

    seen: set[str] = set()
    for raw in candidates:
        root = raw.expanduser().resolve(strict=False)
        key = str(root).lower() if os.name == "nt" else str(root)
        if key in seen:
            continue
        seen.add(key)
        if _visual_root_works(root, record):
            return root
    raise RuntimeError(
        "HD6_VISUAL_ARTIFACT_ROOT_NOT_FOUND: pass --visual-root if the HD5 evidence repository was relocated"
    )


def _load(project_root: Path, report_path: Path, visual_root: Path | None) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], Path]:
    resolved = report_path if report_path.is_absolute() else project_root / report_path
    resolved = resolved.resolve(strict=False)
    if not resolved.is_file():
        raise RuntimeError(f"HD6_HD5_REPORT_NOT_FOUND:{resolved}")
    report = _mapping(json.loads(resolved.read_text(encoding="utf-8")), code="HD6_HD5_REPORT_OBJECT_REQUIRED")
    if report.get("ok") is not True:
        raise RuntimeError("HD6_HD5_REPORT_NOT_SUCCESSFUL")
    episode = _mapping(report.get("episode"), code="HD6_HD5_EPISODE_REQUIRED")
    visual_append = _mapping(report.get("visual_evidence"), code="HD6_HD5_VISUAL_APPEND_RESULT_REQUIRED")
    record = validate_visual_anchor_record(_mapping(visual_append.get("record"), code="HD6_HD5_VISUAL_RECORD_REQUIRED"))
    root = _resolve_visual_root(report_path=resolved, report=report, record=record, explicit_root=visual_root)
    return report, episode, record, root


def _run(project_root: Path, report_path: Path, visual_root: Path | None) -> int:
    source_report, episode, visual_record, artifact_root = _load(project_root, report_path, visual_root)
    segmentation = hd3.project_human_demonstration_segments(episode)
    transition = hd4.project_human_demonstration_segment_transitions(episode, segmentation)
    projection = project_human_demonstration_segment_visual_transitions(
        episode,
        segmentation,
        transition,
        visual_record,
        visual_artifact_root=artifact_root,
    )
    validate_human_demonstration_segment_visual_transition_projection(projection)

    timestamp = time.strftime("%Y%m%d-%H%M%S")
    run_root = project_root / "runs" / "latest" / "hd6_human_demonstration_segment_visual_transition_evidence"
    run_dir = run_root / timestamp
    run_dir.mkdir(parents=True, exist_ok=True)

    by_kind: dict[str, int] = {}
    total_changed_tiles = 0
    max_changed_ratio = 0.0
    changed_edge_count = 0
    for item in projection["segment_visual_transition_evidence"]:
        kind = str(item["segment_candidate_kind"])
        by_kind[kind] = by_kind.get(kind, 0) + 1
        total_changed_tiles += int(item["changed_support_tile_count"])
        max_changed_ratio = max(max_changed_ratio, float(item["changed_pixel_ratio"]))
        changed_edge_count += int(item["supporting_visual_edges_with_change"])

    report = {
        "schema": HD6_HARNESS_SCHEMA,
        "contract": HD6_HARNESS_CONTRACT,
        "ok": True,
        "source_hd5_report": str((report_path if report_path.is_absolute() else project_root / report_path).resolve(strict=False)),
        "source_hd5_episode_id": str(episode.get("episode_id", "")),
        "source_hd5_visual_record_hash": str(visual_record.get("content_hash", "")),
        "visual_artifact_root": str(artifact_root),
        "hd6_schema": HUMAN_DEMONSTRATION_SEGMENT_VISUAL_TRANSITION_SCHEMA,
        "hd6_contract": HUMAN_DEMONSTRATION_SEGMENT_VISUAL_TRANSITION_CONTRACT,
        "segmentation_projection": segmentation,
        "structural_transition_projection": transition,
        "projection": projection,
        "summary": {
            "segment_count": projection["segment_visual_transition_evidence_count"],
            "segments_with_visual_change": projection["segments_with_visual_change"],
            "segments_without_visual_change": projection["segments_without_visual_change"],
            "segments_with_pixel_change": projection["segments_with_pixel_change"],
            "segments_with_geometry_change": projection["segments_with_geometry_change"],
            "segment_kinds": by_kind,
            "total_segment_changed_support_tiles": total_changed_tiles,
            "max_segment_changed_pixel_ratio": round(max_changed_ratio, 9),
            "supporting_visual_edges_with_change_total": changed_edge_count,
            "source_scene_anchor_count": len(episode.get("scene_anchors", []) or []),
            "source_visual_anchor_count": len(visual_record.get("anchor_evidence", []) or []),
            "source_distinct_visual_hash_count": len({item["artifact_sha256"] for item in visual_record["anchor_evidence"]}),
            "source_resident_mode": str(source_report.get("resident_mode", "")),
        },
        "authority": {
            "visual_transition_evidence_only": True,
            "visual_pixels_are_semantic_state": False,
            "visual_region_is_object_identity": False,
            "causal_attribution_claimed": False,
            "semantic_effect_inferred": False,
            "capability_candidate_formed": False,
            "capability_induction_performed": False,
            "registry_mutated": False,
            "blueprint_materialized": False,
            "runtime_plan_constructed": False,
            "runner_invoked": False,
            "capture_owned": False,
            "second_capture_producer": False,
            "input_observed": False,
            "input_dispatched": False,
        },
    }
    output = run_dir / "hd6_segment_visual_transition_evidence_report.json"
    latest = run_root / "latest_report.json"
    text = json.dumps(report, ensure_ascii=False, indent=2)
    output.write_text(text, encoding="utf-8")
    latest.write_text(text, encoding="utf-8")

    summary = report["summary"]
    print("Automation Studio / Koyori HD6 Segment Visual-Transition Evidence Foundation")
    print("=" * 86)
    print(f"[OK] source_episode={report['source_hd5_episode_id']}")
    print(
        "[INFO] visual_anchors={0} distinct_visual_hashes={1} segments={2} visual_change={3} "
        "no_visual_change={4} pixel_change={5} geometry_change={6} by_kind={7}".format(
            summary["source_visual_anchor_count"], summary["source_distinct_visual_hash_count"],
            summary["segment_count"], summary["segments_with_visual_change"],
            summary["segments_without_visual_change"], summary["segments_with_pixel_change"],
            summary["segments_with_geometry_change"], summary["segment_kinds"],
        )
    )
    print(
        f"[SUPPORT] total_changed_tiles={summary['total_segment_changed_support_tiles']} "
        f"max_changed_pixel_ratio={summary['max_segment_changed_pixel_ratio']} "
        f"changed_adjacent_edges={summary['supporting_visual_edges_with_change_total']}"
    )
    for index, item in enumerate(projection["segment_visual_transition_evidence"]):
        atom = ",".join(item.get("segment_atom_kinds", []))
        bbox = item.get("changed_bbox")
        bbox_text = "none" if bbox is None else f"{bbox['left']},{bbox['top']},{bbox['right']},{bbox['bottom']}"
        print(
            "[VISUAL {0}] kind={1} atom={2} events={3} anchors={4}->{5} qualification={6} "
            "changed_ratio={7} tiles={8} bbox={9} adjacent_changed_edges={10} overlap={11}".format(
                index, item["segment_candidate_kind"], atom, len(item["raw_event_sequences"]),
                item["before_anchor_sequence"], item["after_anchor_sequence"], item["visual_change_qualification"],
                item["changed_pixel_ratio"], item["changed_support_tile_count"], bbox_text,
                item["supporting_visual_edges_with_change"], len(item["overlapping_segment_candidate_ids"]),
            )
        )
    print("[BOUNDARY] exact_hd1_hd3_hd4_hd5_provenance=True bounded_visual_support=True")
    print("[BOUNDARY] visual_pixels_are_semantic_state=False visual_region_is_object_identity=False causal_attribution=False semantic_effect=False induction=False")
    print("[BOUNDARY] registry=False blueprint=False runtime_plan=False runner=False capture=False second_capture=False input=False")
    print(f"[INFO] Report: {output}")
    print("[OK] HD6 read-only segment visual-transition evidence projection passed")
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Koyori HD6 segment visual-transition evidence foundation")
    parser.add_argument("--project-root", default=".")
    parser.add_argument("--report", default=str(DEFAULT_HD5_REPORT))
    parser.add_argument("--visual-root", default="")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    project_root = Path(args.project_root).expanduser().resolve(strict=False)
    report_path = Path(args.report).expanduser()
    visual_root = Path(args.visual_root).expanduser() if str(args.visual_root).strip() else None
    try:
        return _run(project_root, report_path, visual_root)
    except Exception as exc:
        print(f"[FAIL] HD6 visual-transition evidence projection failed: {type(exc).__name__}: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
