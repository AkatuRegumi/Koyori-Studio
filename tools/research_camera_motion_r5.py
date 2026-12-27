"""R5 offline image/geometry evidence comparison over the SAME R3 source video.

No product observer, identity authority, input or new inference model is introduced.
R4 motion association stays unchanged. R3's existing fixed template matcher is
reused, never taught from an unverified match or promoted to a controlled actor.
In particular, a pet moving when the player does not is NOT evidence of player loss.

PowerShell:
 python tools/research_camera_motion_r5.py --report runs/camera_motion_research/report_r3.json ^
   --video "F:\...\recording.mp4" --seed-frame 155 --seed-candidate 0 ^
   --output runs/camera_motion_research/report_r5.json
Optionally add --seed-roi x,y,w,h for the sprite BODY (not a nameplate/background).
Default crop = R3 manually nominated envelope; may be unsuitable for appearance!
"""
from __future__ import annotations

import argparse
from collections import Counter
import importlib.util
import json
from pathlib import Path

import cv2

_ROOT = Path(__file__).resolve().parent


def _research_module(filename, module_name):
    spec = importlib.util.spec_from_file_location(module_name, _ROOT / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


r3 = _research_module("research_camera_motion_r3.py", "r5_r3")
r4 = _research_module("research_camera_motion_r4.py", "r5_r4")

_CONFIDENT_APPEARANCE = {"APPEARANCE_MATCHED_UNVERIFIED",
                         "APPEARANCE_REMATCH_UNVERIFIED"}
_GEOMETRY_POSITION = {"ASSOCIATED_UNVERIFIED", "MANUALLY_NOMINATED_UNVERIFIED"}


def _compatible_motion_and_appearance(geometry_bbox, appearance_bbox):
    # The appearance ROI can be smaller than the R3 motion envelope.
    gx, gy, gw, gh = geometry_bbox
    ax, ay, aw, ah = appearance_bbox
    cx, cy = ax + aw / 2, ay + ah / 2
    inside = gx <= cx <= gx + gw and gy <= cy <= gy + gh
    return inside and r4._iou(geometry_bbox, appearance_bbox) > .02


def _preview(frame, index, geometry, appearance, decision, output_dir):
    canvas = frame.copy()
    if geometry:
        x, y, w, h = geometry
        cv2.rectangle(canvas, (x, y), (x + w, y + h), (0, 255, 255), 2)
    if appearance and appearance.get("bbox"):
        x, y, w, h = appearance["bbox"]
        cv2.rectangle(canvas, (x, y), (x + w, y + h), (255, 255, 0), 2)
    cv2.putText(canvas, f"R5 frame {index}: {decision}", (12, 30),
                cv2.FONT_HERSHEY_SIMPLEX, .66, (0, 255, 255), 2)
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / f"frame_{index:04d}.png"
    if not cv2.imwrite(str(path), canvas):
        raise OSError(f"Cannot save {path}")
    return str(path)


def analyze(report, frames, *, seed_frame, seed_candidate,
            seed_roi=None, search_radius=96, preview_frames=(),
            preview_dir=None, min_score=.78, min_margin=.025):
    """Read R3 envelopes and corresponding original video frames in lockstep."""
    baseline = r4.evaluate_r4(report, seed_frame=seed_frame,
                              seed_candidate=seed_candidate)
    expected = report["frames"]
    roi = list(seed_roi) if seed_roi is not None else baseline["seed_bbox"]
    appearance_tracker = None
    rows, saved_previews = [], []
    source_status = "UNVERIFIED_VIDEO_TO_R3_PIXEL_PROVENANCE"
    for index, (frame_name, frame) in enumerate(frames):
        if index >= len(expected):
            raise ValueError("Video has more frames than the R3 report")
        if frame_name != str(expected[index]["frame"]):
            raise ValueError(f"Frame name mismatch at index {index}")
        motion = baseline["frames"][index]
        geometry = motion["selected_bbox"]
        observation = None
        if index < seed_frame:
            status = "BEFORE_SEED"
        elif index == seed_frame:
            appearance_tracker = r3.OneTimeAppearanceCandidate(
                frame, roi, radius=search_radius, min_score=min_score,
                min_margin=min_margin)
            status = "MANUAL_SEED_UNVERIFIED"
        else:
            assert appearance_tracker is not None
            if frame.shape != initial_shape:
                raise ValueError("Video geometry changed without an R3 materialization proof")
            prior_bbox = list(appearance_tracker.last_bbox)
            prior_lost = appearance_tracker.lost
            record = expected[index]
            shift = (record["estimated_shift_px"] if record.get("compensation_applied")
                     else (0, 0))
            observation = appearance_tracker.evaluate(frame, shift)
            has_appearance = observation["status"] in _CONFIDENT_APPEARANCE
            has_motion = motion["status"] in _GEOMETRY_POSITION
            if has_appearance and has_motion:
                if _compatible_motion_and_appearance(geometry, observation["bbox"]):
                    status = "CONCORDANT_UNVERIFIED"
                else:
                    status = "EVIDENCE_CONFLICT_ABSTAIN"
                    # Do not let a conflicting detection modify appearance history.
                    appearance_tracker.last_bbox = prior_bbox
                    appearance_tracker.lost = prior_lost
            elif has_appearance:
                status = "APPEARANCE_ONLY_UNVERIFIED"
            elif has_motion:
                status = "MOTION_ONLY_UNVERIFIED"
            else:
                status = ("APPEARANCE_AMBIGUOUS" if observation["status"] ==
                          "APPEARANCE_AMBIGUOUS" else "NO_RELIABLE_POSITION")
        if index == seed_frame:
            initial_shape = frame.shape
        row = {
            "frame": index, "status": status,
            "r4_status": motion["status"], "r4_selected_bbox": geometry,
            "appearance": observation, "appearance_seed_bbox": roi if index == seed_frame else None,
            "selected_actor_identity_proven": False,
            "candidate_pixel_position_not_authorized": True,
        }
        if index in preview_frames and preview_dir is not None:
            path = _preview(frame, index, geometry, observation, status, Path(preview_dir))
            saved_previews.append(path)
            row["preview_path"] = path
        rows.append(row)

    if len(rows) != len(expected):
        raise ValueError(f"Video frames {len(rows)} != R3 frames {len(expected)}")

    counters = Counter(row["status"] for row in rows)
    # This is not an identity-based accuracy number.
    compared = [
        row for row in rows if row["frame"] > seed_frame
    ]
    return {
        "contract": "OFFLINE_R5_VISUAL_COMPLEMENT_NOT_IDENTITY_OR_PRODUCT_AUTHORITY",
        "source_r3_contract": report["contract"],
        "source_r4_contract": baseline["contract"],
        "source_video_provenance": source_status,
        "seed_frame": seed_frame, "seed_candidate": seed_candidate,
        "seed_roi": roi, "seed_roi_is_derived_from_envelope": seed_roi is None,
        "r4_baseline_status_counts": baseline["status_counts"],
        "status_counts": dict(counters), "analyzed_after_seed": len(compared),
        "identity_ground_truth": "UNKNOWN",
        "camera_motion_ground_truth": "UNKNOWN",
        "controlled_actor_proven": False, "input_consistency_tested": False,
        "appearance_is_not_independent_identity_proof": True,
        "preview_files": saved_previews, "frames": rows,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--report", type=Path, required=True, help="R3 report JSON")
    parser.add_argument("--video", type=Path, required=True, help="The original R3 source video")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seed-frame", type=int, required=True)
    parser.add_argument("--seed-candidate", type=int, required=True)
    parser.add_argument("--seed-roi", help="Optional explicitly nominated BODY ROI: x,y,w,h")
    parser.add_argument("--search-radius", type=int, default=96)
    parser.add_argument("--min-score", type=float, default=.78)
    parser.add_argument("--min-margin", type=float, default=.025)
    parser.add_argument("--preview-frames", default="155,156,163,164,165,166,167,168,169,176,210")
    args = parser.parse_args(argv)
    report = json.loads(args.report.read_text(encoding="utf-8"))
    seed_roi = tuple(int(x) for x in args.seed_roi.split(",")) if args.seed_roi else None
    if seed_roi is not None and len(seed_roi) != 4:
        parser.error("--seed-roi must be x,y,w,h")
    preview_frames = tuple(int(x) for x in args.preview_frames.split(",")) if args.preview_frames else ()
    output = analyze(
        report, r3.r2.frames_from(args.video, len(report["frames"])),
        seed_frame=args.seed_frame, seed_candidate=args.seed_candidate,
        seed_roi=seed_roi, search_radius=args.search_radius,
        min_score=args.min_score, min_margin=args.min_margin,
        preview_frames=preview_frames, preview_dir=args.output.parent / "r5_previews")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
    print("[R5] offline visual/geometry complement, NOT player identity")
    print("[R5] R4 statuses:", output["r4_baseline_status_counts"])
    print("[R5] evidence comparison:", output["status_counts"])
    print("[R5] source video provenance:", output["source_video_provenance"])
    print("[REPORT]", args.output)


if __name__ == "__main__":
    main()
