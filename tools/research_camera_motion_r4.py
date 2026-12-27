"""R4 read-only, once-nominated motion-envelope association from an R3 JSON report.

This is an OFFLINE GEOMETRIC HEURISTIC, not player detection or identity proof.
R3 has no input receipts, frame pixels, calibrated confidence, or identity ground truth.
It cannot use motion direction as an input-consistency signal without actual input data.

Example:
  python tools/research_camera_motion_r4.py --report runs/camera_motion_research/report_r3.json \
    --seed-frame 155 --seed-candidate 0 --output runs/camera_motion_research/report_r4.json

The chosen R3 candidate is a manual nomination. It is never automatically promoted
into SceneState/ResolvedEvidence or interpreted as a verified controlled actor.
Optional truth JSONL rows: {"frame":156,"bbox":[x,y,w,h]} (independent labels).
"""
from __future__ import annotations

import argparse
import json
import math
from collections import Counter
from pathlib import Path


def _iou(a, b):
    x0 = max(a[0], b[0])
    y0 = max(a[1], b[1])
    x1 = min(a[0] + a[2], b[0] + b[2])
    y1 = min(a[1] + a[3], b[1] + b[3])
    overlap = max(0, x1 - x0) * max(0, y1 - y0)
    union = a[2] * a[3] + b[2] * b[3] - overlap
    return overlap / union if union else 0.0


def _center(bbox):
    return bbox[0] + bbox[2] / 2, bbox[1] + bbox[3] / 2


def rank_envelopes(reference, envelopes, shift=(0.0, 0.0)):
    """Rank R3 envelopes by continuity only; score is NOT an identity probability."""
    predicted = [reference[0] + shift[0], reference[1] + shift[1],
                 reference[2], reference[3]]
    px, py = _center(predicted)
    ref_area = reference[2] * reference[3]
    ref_diagonal = math.hypot(reference[2], reference[3])
    search_limit = max(64.0, 1.15 * ref_diagonal)
    ranked = []
    for index, envelope in enumerate(envelopes):
        bbox = envelope["bbox"]
        area = bbox[2] * bbox[3]
        if area <= 0:
            continue
        ratio = area / ref_area
        cx, cy = _center(bbox)
        distance = math.hypot(cx - px, cy - py)
        # A single oversized background or tiny particle is not a continuation.
        if distance > search_limit or not .16 <= ratio <= 6.25:
            continue
        location_score = math.exp(-distance / max(24.0, .48 * ref_diagonal))
        scale_score = math.exp(-abs(math.log(ratio)))
        overlap_score = _iou(predicted, bbox)
        score = .50 * location_score + .27 * scale_score + .23 * overlap_score
        ranked.append({
            "candidate_index": index, "bbox": list(bbox),
            "association_score": round(score, 6),
            "distance_px": round(distance, 3),
            "area_ratio": round(ratio, 5),
            "overlap_iou": round(overlap_score, 5),
            "basis": "GEOMETRY_CONTINUITY_ONLY",
        })
    ranked.sort(key=lambda x: (-x["association_score"], x["candidate_index"]))
    return ranked


def _read_truth(path):
    if path is None:
        return None
    rows = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        record = json.loads(line)
        index = int(record["frame"])
        if index in rows:
            raise ValueError(f"Duplicate truth for frame {index}")
        rows[index] = list(record["bbox"])
    return rows


def evaluate_r4(report, *, seed_frame, seed_candidate, min_score=.54,
                min_margin=.075, max_gaps=2, truth=None):
    """Associate only AFTER explicit nomination; abstain on loss or ambiguity."""
    frames = report["frames"]
    assert report["contract"] == "OFFLINE_R3_RESEARCH_ONLY_NOT_IDENTITY_OR_PRODUCT_AUTHORITY"
    if not 0 <= seed_frame < len(frames):
        raise ValueError("Seed frame is outside R3 report")
    seed_record = frames[seed_frame]
    if seed_record["status"] != "ANALYZED":
        raise ValueError("Seed must refer to an analyzed R3 frame")
    candidates = seed_record["envelopes"]
    if seed_record.get("truncated_envelopes"):
        raise ValueError("Seed frame has truncated envelopes")
    if not 0 <= seed_candidate < len(candidates):
        raise ValueError("Seed candidate index is outside stored envelopes")

    seed_bbox = list(candidates[seed_candidate]["bbox"])
    last_bbox = seed_bbox
    gaps = 0
    stopped = False
    results = []
    for index, frame in enumerate(frames):
        row = {"frame": index, "r3_frame": frame["frame"], "selected_candidate_index": None,
               "selected_bbox": None, "ranking": [],
               "identity_proven": False, "input_consistency_verified": False}
        if index < seed_frame:
            row["status"] = "BEFORE_NOMINATION"
        elif index == seed_frame:
            row.update(status="MANUALLY_NOMINATED_UNVERIFIED",
                       selected_candidate_index=seed_candidate,
                       selected_bbox=seed_bbox)
        elif stopped:
            row["status"] = "RESEED_REQUIRED"
        elif frame["status"] != "ANALYZED" or frame.get("truncated_envelopes"):
            row["status"] = "SOURCE_OR_CANDIDATE_GAP"
            stopped = True
        else:
            # A compensated R3 motion estimate is a WEAK position prior, not truth.
            shift = frame["estimated_shift_px"] if frame["compensation_applied"] else (0, 0)
            ranked = rank_envelopes(last_bbox, frame["envelopes"], shift)
            row["ranking"] = ranked[:8]
            if not ranked or ranked[0]["association_score"] < min_score:
                row["status"] = "ASSOCIATION_LOST"
                gaps += 1
            elif len(ranked) > 1 and ranked[0]["association_score"] - ranked[1]["association_score"] < min_margin:
                row["status"] = "ASSOCIATION_AMBIGUOUS"
                gaps += 1
            else:
                top = ranked[0]
                row.update(status="ASSOCIATED_UNVERIFIED",
                           selected_candidate_index=top["candidate_index"],
                           selected_bbox=top["bbox"], association_score=top["association_score"],
                           score_margin=(round(top["association_score"] - ranked[1]["association_score"], 6)
                                         if len(ranked) > 1 else None))
                last_bbox = top["bbox"]
                gaps = 0
            if gaps > max_gaps:
                stopped = True
        results.append(row)

    assessment = None
    if truth is not None:
        # Ground truth is supplied independently by a person; no labels are inferred.
        checked = []
        for index, bbox in sorted(truth.items()):
            if index < seed_frame or index >= len(results):
                continue
            selected = results[index]["selected_bbox"]
            overlap = _iou(selected, bbox) if selected else 0.0
            checked.append({"frame": index, "status": results[index]["status"],
                            "selected_iou": round(overlap, 5) if selected else None,
                            "matched_iou_0_3": bool(selected and overlap >= .3)})
        selected = [x for x in checked if x["selected_iou"] is not None]
        assessment = {
            "truth_frame_count": len(checked),
            "selected_frame_count": len(selected),
            "matched_truth_count_iou_0_3": sum(x["matched_iou_0_3"] for x in checked),
            "selection_precision_iou_0_3": (
                sum(x["matched_iou_0_3"] for x in selected) / len(selected) if selected else None),
            "truth_coverage_iou_0_3": (
                sum(x["matched_iou_0_3"] for x in checked) / len(checked) if checked else None),
            "per_truth_frame": checked,
        }

    return {
        "contract": "OFFLINE_R4_HEURISTIC_NOT_IDENTITY_OR_PRODUCT_AUTHORITY",
        "source_r3_contract": report["contract"],
        "seed_frame": seed_frame, "seed_candidate": seed_candidate,
        "seed_bbox": seed_bbox, "nominated_role": "USER_SELECTED_CANDIDATE_UNVERIFIED",
        "position_measurement_proven": False,
        "selected_actor_identity_proven": False,
        "input_consistency_tested": False,
        "association_score_is_probability": False,
        "status_counts": dict(Counter(row["status"] for row in results)),
        "independent_truth_assessment": assessment,
        "frames": results,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--report", type=Path, required=True, help="Existing R3 JSON")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seed-frame", type=int, required=True)
    parser.add_argument("--seed-candidate", type=int, required=True,
                        help="0-based index within R3 frame envelopes; manually identified")
    parser.add_argument("--truth-jsonl", type=Path, help="Optional independently labeled frames")
    parser.add_argument("--min-score", type=float, default=.54)
    parser.add_argument("--min-margin", type=float, default=.075)
    parser.add_argument("--max-gaps", type=int, default=2)
    args = parser.parse_args(argv)
    if not 0 <= args.min_score <= 1 or not 0 <= args.min_margin <= 1 or args.max_gaps < 0:
        parser.error("Invalid association thresholds")
    source = json.loads(args.report.read_text(encoding="utf-8"))
    output = evaluate_r4(source, seed_frame=args.seed_frame, seed_candidate=args.seed_candidate,
                         min_score=args.min_score, min_margin=args.min_margin,
                         max_gaps=args.max_gaps, truth=_read_truth(args.truth_jsonl))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
    print("[R4] offline nominated association (not verified player identity)")
    print("[R4] statuses:", output["status_counts"])
    if output["independent_truth_assessment"] is not None:
        print("[R4] independent truth:", output["independent_truth_assessment"]
              ["matched_truth_count_iou_0_3"], "/", output["independent_truth_assessment"]
              ["truth_frame_count"])
    else:
        print("[R4] independent player truth: UNKNOWN")
    print("[REPORT]", args.output)


if __name__ == "__main__":
    main()
