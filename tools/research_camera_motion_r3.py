"""R3 offline grouping and optional one-time appearance nomination.

Research-only consumer of R2 exported-video routines; never product identity,
Observer, SceneState, Runner or input authority. Visual match != player identity.
Run: python tools/research_camera_motion_r3.py --input <video> --output <json>
Optional: --seed-roi x,y,w,h (first-frame pixels) --preview-frames 0,97,155,210
"""
from __future__ import annotations

import argparse
import importlib.util
import json
from pathlib import Path

import cv2
import numpy as np

R2_PATH = Path(__file__).with_name("research_camera_motion_offline.py")
R2_SPEC = importlib.util.spec_from_file_location("research_camera_motion_r2_owner", R2_PATH)
r2 = importlib.util.module_from_spec(R2_SPEC)
R2_SPEC.loader.exec_module(r2)


def union_motion_envelopes(candidates, width, height, gap=12, max_box_fraction=.12):
    """Group near changed-pixel fragments; overlap may join different entities."""
    parents = list(range(len(candidates)))
    bounds = [[x, y, x + w, y + h] for c in candidates
              for x, y, w, h in [c["bbox"]]]

    def root(i):
        while parents[i] != i:
            i = parents[i]
        return i

    for i in range(len(candidates)):
        for j in range(i):
            ri, rj = root(i), root(j)
            if ri == rj:
                continue
            x, y, right, bottom = bounds[ri]
            X, Y, RIGHT, BOTTOM = bounds[rj]
            gap_x = max(0, max(x, X) - min(right, RIGHT))
            gap_y = max(0, max(y, Y) - min(bottom, BOTTOM))
            left, top = min(x, X), min(y, Y)
            end_x, end_y = max(right, RIGHT), max(bottom, BOTTOM)
            if (gap_x <= gap and gap_y <= gap
                    and (end_x - left) * (end_y - top) <= width * height * max_box_fraction):
                parents[ri] = rj
                bounds[rj] = [left, top, end_x, end_y]

    groups = {}
    for i, item in enumerate(candidates):
        groups.setdefault(root(i), []).append(item)
    merged = []
    for items in groups.values():
        x = min(c["bbox"][0] for c in items)
        y = min(c["bbox"][1] for c in items)
        right = max(c["bbox"][0] + c["bbox"][2] for c in items)
        bottom = max(c["bbox"][1] + c["bbox"][3] for c in items)
        merged.append({"bbox": [x, y, right - x, bottom - y],
                       "fragment_count": len(items),
                       "changed_pixels": sum(c["changed_pixels"] for c in items),
                       "semantic_role": "UNKNOWN_MOTION_ENVELOPE"})
    merged.sort(key=lambda item: item["changed_pixels"], reverse=True)
    return merged


class OneTimeAppearanceCandidate:
    """Fixed seed patch; no adaptive identity model or automatic promotion."""

    def __init__(self, frame, bbox, *, radius=96, min_score=.78, min_margin=.025):
        x, y, w, h = bbox
        height, width = frame.shape[:2]
        if w < 8 or h < 8 or x < 0 or y < 0 or x + w > width or y + h > height:
            raise ValueError("Seed bbox outside first-frame pixels or too small")
        self.template = frame[y:y + h, x:x + w].copy()
        self.last_bbox = [x, y, w, h]
        self.radius = radius
        self.min_score = min_score
        self.min_margin = min_margin
        self.lost = False

    def evaluate(self, frame, shift=(0, 0)):
        x, y, w, h = self.last_bbox
        height, width = frame.shape[:2]
        cx, cy = x + round(shift[0]), y + round(shift[1])
        left, top = max(0, cx - self.radius), max(0, cy - self.radius)
        right, bottom = min(width, cx + w + self.radius), min(height, cy + h + self.radius)
        window = frame[top:bottom, left:right]
        if window.shape[0] < h or window.shape[1] < w:
            return {"status": "NO_SEARCH_WINDOW", "bbox": None}
        scores = cv2.matchTemplate(window, self.template, cv2.TM_CCOEFF_NORMED)
        _, best, _, (bx, by) = cv2.minMaxLoc(scores)
        competition = scores.copy()
        exclusion_x, exclusion_y = max(2, w // 2), max(2, h // 2)
        competition[max(0, by - exclusion_y):min(scores.shape[0], by + exclusion_y + 1),
                    max(0, bx - exclusion_x):min(scores.shape[1], bx + exclusion_x + 1)] = -1
        second = float(competition.max())
        margin = float(best - second)
        candidate_bbox = [left + bx, top + by, w, h]
        if best < self.min_score:
            status = "APPEARANCE_LOST"
        elif margin < self.min_margin:
            status = "APPEARANCE_AMBIGUOUS"
        else:
            status = ("APPEARANCE_REMATCH_UNVERIFIED" if self.lost
                      else "APPEARANCE_MATCHED_UNVERIFIED")
            self.last_bbox = candidate_bbox
        self.lost = status in ("APPEARANCE_LOST", "APPEARANCE_AMBIGUOUS")
        return {"status": status, "bbox": candidate_bbox,
                "best_score": float(best), "second_score": second,
                "score_margin": margin, "identity_proven": False}


def draw_preview(frame, envelopes, appearance, index, output):
    canvas = frame.copy()
    for group in envelopes:
        x, y, w, h = group["bbox"]
        cv2.rectangle(canvas, (x, y), (x + w, y + h), (0, 255, 255), 1)
    if appearance and appearance.get("bbox"):
        x, y, w, h = appearance["bbox"]
        cv2.rectangle(canvas, (x, y), (x + w, y + h), (255, 255, 0), 2)
    label = f"R3 frame={index} motion envelopes={len(envelopes)}"
    if appearance:
        label += " " + appearance["status"]
    cv2.putText(canvas, label, (10, 26), cv2.FONT_HERSHEY_SIMPLEX, .58, (0, 255, 255), 2)
    output.mkdir(parents=True, exist_ok=True)
    filename = output / f"frame_{index:04d}.png"
    if not cv2.imwrite(str(filename), canvas):
        raise OSError(f"Preview write failed: {filename}")
    return str(filename)


def analyze(input_path, output_path, *, seed_roi=None, max_frames=240, merge_gap=12,
            preview_frames=(), search_radius=96):
    sequence = r2.frames_from(Path(input_path), max_frames)
    previous = None
    tracker = None
    rows, previews = [], []
    preview_dir = Path(output_path).parent / "r3_previews"
    for index, (name, image) in enumerate(sequence):
        if previous is None:
            if seed_roi is not None:
                tracker = OneTimeAppearanceCandidate(image, seed_roi, radius=search_radius)
            appearance = ({"status": "USER_SEEDED_NOT_OBSERVED", "bbox": list(seed_roi),
                           "identity_proven": False} if tracker else None)
            envelopes = []
            row = {"frame": name, "index": index, "status": "INITIAL_FRAME",
                   "appearance": appearance}
        else:
            old_name, old_image = previous
            row = {"frame": name, "previous_frame": old_name, "index": index}
            if image.shape != old_image.shape:
                row["status"] = "GEOMETRY_CHANGED"
                tracker = None
                envelopes, appearance = [], None
            else:
                shift, response, phase_timing = r2.phase_shift(old_image, image)
                motion, _ = r2.changed_regions(old_image, image, shift, candidate_limit=None)
                envelopes = union_motion_envelopes(motion["candidates"], image.shape[1],
                                                    image.shape[0], gap=merge_gap)
                appearance = (tracker.evaluate(image, motion["applied_shift_px"])
                              if tracker else None)
                row.update(status="ANALYZED", estimated_shift_px=shift,
                           phase_response=response,
                           compensation_applied=motion["compensation_applied"],
                           raw_fragment_count=len(motion["candidates"]),
                           envelope_count=len(envelopes), envelopes=envelopes[:64],
                           truncated_envelopes=len(envelopes) > 64,
                           appearance=appearance)
        previous = name, image
        if index in preview_frames:
            previews.append(draw_preview(image, envelopes, appearance, index, preview_dir))
        rows.append(row)
    compared = [row for row in rows if row["status"] == "ANALYZED"]
    statuses = sorted({row["appearance"]["status"] for row in rows if row.get("appearance")})
    report = {
        "contract": "OFFLINE_R3_RESEARCH_ONLY_NOT_IDENTITY_OR_PRODUCT_AUTHORITY",
        "input": str(input_path), "frame_count": len(rows),
        "mean_fragments_before": (float(np.mean([r["raw_fragment_count"] for r in compared]))
                                  if compared else None),
        "mean_motion_envelopes": (float(np.mean([r["envelope_count"] for r in compared]))
                                  if compared else None),
        "appearance_validation": "NO_GROUND_TRUTH_IDENTITY_OR_INPUT_TIMING",
        "selected_actor_identity_proven": False,
        "appearance_status_counts": {
            status: sum(1 for row in rows if row.get("appearance")
                        and row["appearance"]["status"] == status)
            for status in statuses},
        "preview_files": previews, "frames": rows}
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    Path(output_path).write_text(json.dumps(report, indent=2, ensure_ascii=False),
                                 encoding="utf-8")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--seed-roi", help="first frame x,y,w,h; nominated, not identity proof")
    parser.add_argument("--preview-frames", default="0,97,155,156,176,210")
    parser.add_argument("--max-frames", type=int, default=240)
    parser.add_argument("--merge-gap", type=int, default=12)
    parser.add_argument("--search-radius", type=int, default=96)
    args = parser.parse_args()
    seed = tuple(map(int, args.seed_roi.split(","))) if args.seed_roi else None
    if seed is not None and len(seed) != 4:
        parser.error("seed-roi needs x,y,w,h")
    frames = tuple(map(int, args.preview_frames.split(","))) if args.preview_frames else ()
    result = analyze(args.input, args.output, seed_roi=seed, max_frames=args.max_frames,
                     merge_gap=args.merge_gap, preview_frames=frames,
                     search_radius=args.search_radius)
    print(f"[R3] frames={result['frame_count']}, mean fragments={result['mean_fragments_before']}, "
          f"mean envelopes={result['mean_motion_envelopes']}")
    print(f"[R3] appearance (not identity): {result['appearance_status_counts']}")
    print(f"[REPORT] {args.output}")


if __name__ == "__main__":
    main()
