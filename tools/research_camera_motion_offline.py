"""Read-only R2 camera-motion and motion-candidate feasibility over EXPORTED frames.

No Koyori imports, capture, input, SceneState writes, identity claims or authority.
Run:
  python tools/research_camera_motion_offline.py --input <frames_directory_or_video> --output <report.json>
Optional --manifest frames.jsonl and --truth-csv world_truth.csv.
Manifest JSONL: {"file":"000001.png", "frame_id":1, "captured_at_monotonic":...,
 "materialization_id":"...", "source_generation":1, "backend_generation":1,
 "device_generation":1, "window_generation":1, "backend_id":"wgc_window",
 "coordinate_space":"window_client", "content_size":[w,h], "pixel_format":"RGB"}
Truth CSV: from,to,dx,dy (signed STATIC-WORLD displacement, before compensation).
Without independent truth, accumulated shift is an ESTIMATE, drift is UNKNOWN.
Phase correlation estimates dominant texture motion, not independently validated camera pose.
Compensation is applied to motion candidates only when residual pixels improve.
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
import time

import cv2
import numpy as np

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".bmp"}
SOURCE_KEYS = ("materialization_id", "source_generation", "backend_generation",
               "device_generation", "window_generation", "backend_id",
               "coordinate_space", "content_size", "pixel_format")


def frames_from(source: Path, limit: int):
    if source.is_dir():
        files = sorted(p for p in source.iterdir() if p.suffix.lower() in IMAGE_EXTENSIONS)
        for path in files[:limit]:
            bgr = cv2.imread(str(path), cv2.IMREAD_COLOR)
            if bgr is None:
                raise ValueError(f"Unreadable frame: {path}")
            yield path.name, bgr
        return
    video = cv2.VideoCapture(str(source))
    if not video.isOpened():
        raise ValueError(f"Cannot read video: {source}")
    try:
        for index in range(limit):
            ok, bgr = video.read()
            if not ok:
                break
            yield str(index), bgr
    finally:
        video.release()


def load_manifest(path: Path | None):
    if path is None:
        return {}
    records = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            record = json.loads(line)
            name = str(record.pop("file"))
            if name in records:
                raise ValueError(f"Duplicate frame manifest record: {name}")
            records[name] = record
    return records


def load_truth(path: Path | None):
    if path is None:
        return {}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return {(row["from"], row["to"]): (float(row["dx"]), float(row["dy"]))
                for row in csv.DictReader(stream)}


def same_source(left, right):
    if not left or not right:
        return "SOURCE_METADATA_MISSING"
    for key in SOURCE_KEYS:
        if key not in left or key not in right or left[key] != right[key]:
            return "SOURCE_MISMATCH_OR_INCOMPLETE:" + key
    if not all(k in left and k in right for k in ("frame_id", "captured_at_monotonic")):
        return "FRAME_ID_OR_CAPTURE_TIME_MISSING"
    if float(right["captured_at_monotonic"]) <= float(left["captured_at_monotonic"]):
        return "NON_INCREASING_CAPTURE_TIME"
    return ""



def phase_shift(previous, current, phase_width=960):
    """Estimate dominant screen displacement prev -> current; return stage timings."""
    h, w = previous.shape[:2]
    scale = min(1.0, phase_width / w)
    size = (max(1, round(w * scale)), max(1, round(h * scale)))
    started = time.perf_counter()

    def gray(image):
        if scale != 1.0:
            image = cv2.resize(image, size, interpolation=cv2.INTER_AREA)
        return cv2.cvtColor(image, cv2.COLOR_BGR2GRAY).astype(np.float32)

    before, after = gray(previous), gray(current)
    hann = cv2.createHanningWindow(size, cv2.CV_32F)
    preprocess_ms = (time.perf_counter() - started) * 1000
    started = time.perf_counter()
    (dx, dy), response = cv2.phaseCorrelate(before, after, hann)
    correlate_ms = (time.perf_counter() - started) * 1000
    return [float(dx / scale), float(dy / scale)], float(response), {
        "preprocess_ms": preprocess_ms, "correlate_ms": correlate_ms,
    }


def changed_regions(previous, current, shift, *, threshold=24, min_area=120,
                    max_area_ratio=.25, include_preview=False, candidate_limit=64):
    """Compare raw/aligned changes on identical overlap; return unknown-role blobs."""
    h, w = previous.shape[:2]
    dx, dy = shift
    matrix = np.float32([[1, 0, -dx], [0, 1, -dy]])
    timings = {}
    started = time.perf_counter()
    aligned = cv2.warpAffine(current, matrix, (w, h), flags=cv2.INTER_LINEAR)
    overlap = cv2.warpAffine(np.ones((h, w), np.uint8), matrix, (w, h),
                            flags=cv2.INTER_NEAREST).astype(bool)
    timings["warp_ms"] = (time.perf_counter() - started) * 1000
    denom = int(overlap.sum())
    if not denom:
        return dict(status="NO_SHARED_PIXELS"), None

    started = time.perf_counter()
    raw_full = np.max(cv2.absdiff(previous, current), axis=2) > threshold
    raw = raw_full & overlap
    delta = (np.max(cv2.absdiff(previous, aligned), axis=2) > threshold) & overlap
    raw_ratio = float(raw.sum()) / denom
    aligned_ratio = float(delta.sum()) / denom
    # Compare on the SAME overlap. Do not interpret response as a probability.
    use_compensation = aligned_ratio < raw_ratio
    # Rejected compensation must retain the FULL original candidate mask,
    # including pixels excluded only for the unbiased residual comparison.
    chosen_mask = delta if use_compensation else raw_full
    timings["difference_ms"] = (time.perf_counter() - started) * 1000

    started = time.perf_counter()
    mask = cv2.morphologyEx(chosen_mask.astype(np.uint8), cv2.MORPH_OPEN,
                            np.ones((3, 3), np.uint8))
    timings["morphology_ms"] = (time.perf_counter() - started) * 1000

    started = time.perf_counter()
    count, _, stats, centroids = cv2.connectedComponentsWithStats(mask, 8)
    timings["components_ms"] = (time.perf_counter() - started) * 1000
    candidates = []
    # Component coordinates are in the previous-frame space after compensation.
    # Consumers and the preview use current-frame pixels; convert once here.
    offset_x = int(round(dx)) if use_compensation else 0
    offset_y = int(round(dy)) if use_compensation else 0
    for i in range(1, count):
        x, y, bw, bh, area = map(int, stats[i])
        if min_area <= area <= w * h * max_area_ratio:
            left = max(0, min(w, x + offset_x))
            top = max(0, min(h, y + offset_y))
            right = max(0, min(w, x + bw + offset_x))
            bottom = max(0, min(h, y + bh + offset_y))
            if right <= left or bottom <= top:
                continue
            candidates.append(dict(bbox=[left, top, right-left, bottom-top],
                                   changed_pixels=area,
                                   centroid=[float(centroids[i][0]) + offset_x,
                                             float(centroids[i][1]) + offset_y]))
    candidates.sort(key=lambda item: item["changed_pixels"], reverse=True)
    result = dict(status="MEASURED", raw_change_ratio=raw_ratio,
                  compensated_change_ratio=aligned_ratio,
                  effective_change_ratio=aligned_ratio if use_compensation else raw_ratio,
                  effective_candidate_change_ratio=float(chosen_mask.sum()) / (w * h),
                  compensation_applied=use_compensation,
                  candidate_coordinate_frame="current_frame",
                  compensation_decision=("REDUCED_PIXEL_RESIDUAL" if use_compensation
                                         else "RAW_RESIDUAL_NOT_WORSE"),
                  applied_shift_px=[float(dx), float(dy)] if use_compensation else [0., 0.],
                  valid_overlap_ratio=denom / (w * h),
                  candidate_count=len(candidates),
                  candidates=candidates if candidate_limit is None else candidates[:candidate_limit],
                  truncated_candidates=False if candidate_limit is None else len(candidates) > candidate_limit,
                  timing_ms=timings)
    preview = (chosen_mask, raw_full, delta) if include_preview else None
    return result, preview


def write_preview(directory: Path, pair_name: str, current: np.ndarray, motion, masks):
    """Draw optional 2x2 research sheet; candidates are not identities."""
    selected, raw, aligned = masks
    h, w = current.shape[:2]
    if motion["compensation_applied"]:
        dx, dy = motion["applied_shift_px"]
        selected = cv2.warpAffine(
            selected.astype(np.uint8),
            np.float32([[1, 0, dx], [0, 1, dy]]),
            (w, h), flags=cv2.INTER_NEAREST).astype(bool)
    candidate_panel = current.copy()
    for item in motion["candidates"]:
        x, y, bw, bh = item["bbox"]
        cv2.rectangle(candidate_panel, (x, y), (x+bw, y+bh), (0, 255, 255), 2)

    def mask_panel(array, name):
        panel = cv2.cvtColor((array.astype(np.uint8) * 255), cv2.COLOR_GRAY2BGR)
        cv2.putText(panel, name, (12, 30), cv2.FONT_HERSHEY_SIMPLEX, .7, (0, 255, 255), 2)
        return panel

    cv2.putText(candidate_panel, f"motion candidates (unknown): {motion['candidate_count']}",
                (12, 30), cv2.FONT_HERSHEY_SIMPLEX, .7, (0, 255, 255), 2)
    panel_width = min(w, 640)
    panel_height = max(1, round(h * panel_width / w))
    panels = [candidate_panel, mask_panel(raw, "raw"), mask_panel(aligned, "aligned"),
              mask_panel(selected, "selected (current frame)")]
    sheet = cv2.vconcat([cv2.hconcat([cv2.resize(p, (panel_width, panel_height)) for p in panels[:2]]),
                         cv2.hconcat([cv2.resize(p, (panel_width, panel_height)) for p in panels[2:]])])
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"pair_{pair_name}.png"
    if not cv2.imwrite(str(path), sheet):
        raise OSError(f"Cannot save preview: {path}")
    return str(path)



def analyze(source, *, manifest=None, truth_csv=None, limit=240, phase_width=960,
            threshold=24, min_area=120, max_area_ratio=.25, preview_pairs=(),
            preview_dir=None):
    source, manifest = Path(source), Path(manifest) if manifest else None
    metadata, truth = load_manifest(manifest), load_truth(Path(truth_csv) if truth_csv else None)
    previous = None
    pairs = []
    total = np.zeros(2, np.float64)
    applied_total = np.zeros(2, np.float64)
    known = np.zeros(2, np.float64)
    known_pairs = 0
    frames_seen = 0
    for name, image in frames_from(source, limit):
        frames_seen += 1
        if previous is None:
            previous = name, image
            continue
        old_name, old_image = previous
        previous = name, image
        row = dict(frame_from=old_name, frame_to=name, status="MEASURED")
        if image.shape != old_image.shape:
            row["status"] = "GEOMETRY_CHANGED"
        elif manifest and (problem := same_source(metadata.get(old_name), metadata.get(name))):
            row["status"] = problem
        else:
            shift, response, phase_timing = phase_shift(old_image, image, phase_width)
            row.update(shift_px=shift, response=response,
                       phase_ms=phase_timing["preprocess_ms"] + phase_timing["correlate_ms"],
                       phase_stage_ms=phase_timing)
            want_preview = (old_name, name) in preview_pairs
            started = time.perf_counter()
            motion, masks = changed_regions(old_image, image, shift, threshold=threshold,
                                            min_area=min_area, max_area_ratio=max_area_ratio,
                                            include_preview=want_preview)
            row.update(motion)
            row["motion_ms"] = 1000 * (time.perf_counter() - started)
            if row["status"] == "MEASURED":
                total += shift
                applied_total += row["applied_shift_px"]
                row["cumulative_estimated_background_shift_px"] = total.tolist()
                row["cumulative_applied_compensation_shift_px"] = applied_total.tolist()
                actual = truth.get((old_name, name))
                row["independent_truth_px"] = list(actual) if actual is not None else None
                row["step_error_px"] = (float(np.linalg.norm(np.array(actual) - shift))
                                        if actual is not None else None)
                if actual is not None:
                    known += actual
                    known_pairs += 1
                if want_preview:
                    if preview_dir is None:
                        raise ValueError("--preview-pairs requires a preview output directory")
                    row["preview_path"] = write_preview(
                        Path(preview_dir), f"{old_name}_{name}", image, motion, masks)
        pairs.append(row)
    measured = [row for row in pairs if row["status"] == "MEASURED"]
    complete = bool(measured) and len(measured) == len(pairs)
    fully_truthed = complete and known_pairs == len(measured)
    applied = sum(bool(row["compensation_applied"]) for row in measured)
    report = dict(contract="OFFLINE_RESEARCH_ONLY_NO_PRODUCT_AUTHORITY",
                  research_iteration="R2_RESIDUAL_VALIDATION_AND_PREVIEWS",
                  input=str(source), frame_count=frames_seen, pair_count=len(pairs),
                  measured_pair_count=len(measured),
                  qualification=("INDEPENDENT_BACKGROUND_TRUTH" if fully_truthed else
                                 ("SOURCE_MANIFEST_ONLY" if complete else "SOURCE_MANIFEST_PARTIAL_OR_INVALID")
                                 if manifest else "UNQUALIFIED_EXPORTED_PIXELS"),
                  cumulative_estimated_background_shift_px=total.tolist(),
                  cumulative_applied_compensation_shift_px=applied_total.tolist(),
                  cumulative_drift_px=(float(np.linalg.norm(total - known)) if fully_truthed else None),
                  independent_truth_steps=known_pairs,
                  compensation_applied_pairs=applied,
                  compensation_rejected_pairs=len(measured) - applied,
                  candidate_quality="UNVERIFIED_WITHOUT_OBJECT_GROUND_TRUTH",
                  phase_response_is_correctness_probability=False,
                  capture_sequence_contiguous="UNKNOWN_WITHOUT_INDEPENDENT_CAPTURE_PROOF",
                  pairs=pairs)
    def mean(field):
        return float(np.mean([row[field] for row in measured])) if measured else None
    for field in ("phase_ms", "motion_ms", "raw_change_ratio", "compensated_change_ratio",
                  "effective_change_ratio", "candidate_count"):
        report[field + "_mean"] = mean(field)
    for field in ("preprocess_ms", "correlate_ms"):
        report["phase_" + field + "_mean"] = (
            float(np.mean([row["phase_stage_ms"][field] for row in measured])) if measured else None)
    for field in ("warp_ms", "difference_ms", "morphology_ms", "components_ms"):
        report[field + "_mean"] = (
            float(np.mean([row["timing_ms"][field] for row in measured])) if measured else None)
    return report



def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--input", type=Path, required=True,
                        help="Existing ordered frame directory or video file; no live capture")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, help="Optional frame identity and timestamp JSONL")
    parser.add_argument("--truth-csv", type=Path, help="Independent world-background displacement truth")
    parser.add_argument("--max-frames", type=int, default=240)
    parser.add_argument("--phase-width", type=int, default=960)
    parser.add_argument("--threshold", type=int, default=24)
    parser.add_argument("--min-area", type=int, default=120)
    parser.add_argument("--max-area-ratio", type=float, default=.25)
    parser.add_argument("--preview-pairs", default="",
                        help="Comma-separated from:to indices, e.g. 155:156,210:211")
    parser.add_argument("--preview-dir", type=Path, help="Where to save optional comparison PNGs")
    a = parser.parse_args(argv)
    if (a.max_frames < 2 or a.phase_width < 64 or not 0 <= a.threshold <= 255
            or a.min_area < 1 or not 0 < a.max_area_ratio <= 1):
        parser.error("Invalid bounds")
    preview_pairs = [tuple(pair.strip().split(":")) for pair in a.preview_pairs.split(",") if pair.strip()]
    if any(len(pair) != 2 or not all(part.isdigit() for part in pair) for pair in preview_pairs):
        parser.error("Preview pairs must be from:to frame indices")
    result = analyze(a.input, manifest=a.manifest, truth_csv=a.truth_csv,
                     limit=a.max_frames, phase_width=a.phase_width,
                     threshold=a.threshold, min_area=a.min_area,
                     max_area_ratio=a.max_area_ratio,
                     preview_pairs=preview_pairs,
                     preview_dir=a.preview_dir or (a.output.parent / "previews" if preview_pairs else None))
    a.output.parent.mkdir(parents=True, exist_ok=True)
    a.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[OFFLINE R2] measured {result['measured_pair_count']}/{result['pair_count']} pairs")
    print(f"[OFFLINE R2] applied/rejected: {result['compensation_applied_pairs']}/{result['compensation_rejected_pairs']}")
    print(f"[OFFLINE R2] mean effective change ratio: {result['effective_change_ratio_mean']}")
    print(f"[OFFLINE R2] phase+motion ms: {result['phase_ms_mean']} + {result['motion_ms_mean']}")
    print(f"[OFFLINE R2] cumulative shift estimate: {result['cumulative_estimated_background_shift_px']}; verified drift: {result['cumulative_drift_px']}")
    print(f"[REPORT] {a.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
