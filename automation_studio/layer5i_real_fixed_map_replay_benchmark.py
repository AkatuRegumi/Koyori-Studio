from __future__ import annotations

"""Layer 5I real fixed-map replay benchmark CLI.

Resolves the latest completed Layer 5H DRAFT ModelResource by default, then runs
one read-only benchmark pass over a fixed AnnotationProject corpus and compares
multiple confidence thresholds without rerunning inference for each threshold.
"""

import argparse
import json
from pathlib import Path
from typing import Any

from .fixed_map_replay_benchmark import BenchmarkParameters, FixedMapReplayBenchmark
from .layer5h_real_model_roundtrip import resolve_latest_training_model
from .model_resource_registry import ModelResourceRegistry
from .blueprint_v2.serializer import load_blueprint_v2

REPORT_DEFAULT = "runs/latest/layer5i_fixed_map_replay_benchmark/report.json"


def _first_model_resource_id(blueprint_path: Path) -> str:
    project = load_blueprint_v2(blueprint_path)
    registry = ModelResourceRegistry.from_project(project)
    ids = [
        str(item.value.get("model_resource_id", "") or "").strip()
        for item in project.resources
        if item.resource_type == "model_resource"
    ]
    ids = [item for item in ids if item]
    if not ids:
        raise RuntimeError("LAYER5I_MODELRESOURCE_MISSING")
    registry.resolve(ids[0])
    return ids[0]


def run_real_benchmark(
    project_root: str | Path,
    *,
    model_blueprint: str | Path | None = None,
    model_resource_id: str = "",
    training_root: str | Path = "runs/latest/layer5h_real_training",
    confidence_thresholds: tuple[float, ...] = (0.01, 0.25),
    match_iou_threshold: float = 0.50,
    backend_nms_iou_threshold: float = 0.45,
    max_frames: int = 0,
    max_detections: int = 100,
    output: str | Path = REPORT_DEFAULT,
) -> dict[str, Any]:
    if model_blueprint is None:
        blueprint_path, resolved_id, _training_record = resolve_latest_training_model(training_root)
        model_resource_id = model_resource_id or resolved_id
    else:
        blueprint_path = Path(model_blueprint).expanduser().resolve(strict=False)
        model_resource_id = model_resource_id or _first_model_resource_id(blueprint_path)
    benchmark = FixedMapReplayBenchmark(project_root, blueprint_path, model_resource_id)
    report = benchmark.run(
        parameters=BenchmarkParameters(
            confidence_thresholds=confidence_thresholds,
            match_iou_threshold=match_iou_threshold,
            backend_nms_iou_threshold=backend_nms_iou_threshold,
            max_detections_per_frame=max_detections,
            max_frames=max_frames,
        ),
        output_path=output,
    )
    return report


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Automation Studio Layer 5I Fixed Map Replay Benchmark")
    parser.add_argument("project_root", help="AnnotationProject root")
    parser.add_argument("--model-blueprint", default="")
    parser.add_argument("--model-resource-id", default="")
    parser.add_argument("--training-root", default="runs/latest/layer5h_real_training")
    parser.add_argument("--confidence", action="append", type=float, default=[])
    parser.add_argument("--match-iou", type=float, default=0.50)
    parser.add_argument("--nms-iou", type=float, default=0.45)
    parser.add_argument("--max-frames", type=int, default=0, help="0 means all frames")
    parser.add_argument("--max-detections", type=int, default=100)
    parser.add_argument("--output", default=REPORT_DEFAULT)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    thresholds = tuple(args.confidence) if args.confidence else (0.01, 0.25)
    try:
        report = run_real_benchmark(
            args.project_root,
            model_blueprint=args.model_blueprint or None,
            model_resource_id=args.model_resource_id,
            training_root=args.training_root,
            confidence_thresholds=thresholds,
            match_iou_threshold=args.match_iou,
            backend_nms_iou_threshold=args.nms_iou,
            max_frames=args.max_frames,
            max_detections=args.max_detections,
            output=args.output,
        )
    except Exception as exc:
        print(f"[FAILED] {type(exc).__name__}: {exc}")
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    if report.get("ok"):
        print("\n[OK] Layer 5I fixed-map replay benchmark completed without mutating annotation truth.")
        print("Model approval/promotion remains an explicit user decision.")
        return 0
    print("\n[FAILED] Layer 5I benchmark contract did not pass.")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
