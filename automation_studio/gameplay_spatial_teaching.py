from __future__ import annotations

"""Offline screen-space teaching, not detector labels or live ActionTargets.

The existing Dataset Store owns persistence. The existing template tracker only
proposes regions over lazily decoded evidence; human review is per real frame.
Interpolation is disposable presentation and is never a saved observation.
"""

from dataclasses import dataclass, replace
import hashlib
import json
import math
import time
from pathlib import Path
from typing import Mapping

from automation_studio.training_dataset_project import BoundingBox, TrainingDatasetProjectError

MAX_SPATIAL_KEYFRAMES = 1000
SPATIAL_ROLES = ("danger", "player")
SPATIAL_SHAPES = ("rectangle", "ellipse")


@dataclass(frozen=True)
class SpatialTeachingKeyframe:
    frame_id: str
    pts_us: int | None
    role: str
    shape: str
    region: BoundingBox
    origin: str = "manual"
    review: str = "pending"
    seed_frame_id: str = ""
    confidence: float | None = None
    seed_fingerprint: str = ""

    def to_dict(self):
        return {"frame_id": self.frame_id, "pts_us": self.pts_us, "role": self.role,
            "shape": self.shape, "region": self.region.to_dict(), "origin": self.origin,
            "review": self.review, "seed_frame_id": self.seed_frame_id, "confidence": self.confidence,
            "seed_fingerprint": self.seed_fingerprint}

    @classmethod
    def from_dict(cls, data):
        if not isinstance(data, Mapping) or set(data) != set(cls.__dataclass_fields__):
            raise TrainingDatasetProjectError("GAMEPLAY_SPATIAL_FIELDS_INVALID")
        if (not isinstance(data["frame_id"], str) or not data["frame_id"] or len(data["frame_id"]) > 2000
                or data["role"] not in SPATIAL_ROLES or data["shape"] not in SPATIAL_SHAPES
                or data["origin"] not in {"manual", "tracker"}
                or data["review"] not in {"pending", "human_reviewed", "rejected"}):
            raise TrainingDatasetProjectError("GAMEPLAY_SPATIAL_CATEGORY_INVALID")
        if data["pts_us"] is not None and (type(data["pts_us"]) is not int or data["pts_us"] < 0):
            raise TrainingDatasetProjectError("GAMEPLAY_SPATIAL_PTS_INVALID")
        if not isinstance(data["region"], Mapping) or set(data["region"]) != {"x", "y", "width", "height"}:
            raise TrainingDatasetProjectError("GAMEPLAY_SPATIAL_GEOMETRY_INVALID")
        if not isinstance(data["seed_frame_id"], str) or len(data["seed_frame_id"]) > 2000:
            raise TrainingDatasetProjectError("GAMEPLAY_SPATIAL_SEED_INVALID")
        confidence = data["confidence"]
        if data["origin"] == "manual":
            if data["seed_frame_id"] or data["seed_fingerprint"] or confidence is not None:
                raise TrainingDatasetProjectError("GAMEPLAY_SPATIAL_MANUAL_PROVENANCE_INVALID")
        elif (not data["seed_frame_id"] or not isinstance(data["seed_fingerprint"], str)
                or len(data["seed_fingerprint"]) != 71 or not data["seed_fingerprint"].startswith("sha256:")
                or type(confidence) not in (int, float)
                or not math.isfinite(confidence) or not 0 <= confidence <= 1):
            raise TrainingDatasetProjectError("GAMEPLAY_SPATIAL_TRACKER_PROVENANCE_INVALID")
        return cls(**{**data, "region": BoundingBox.from_dict(data["region"])})


def spatial_seed_fingerprint(seed):
    # Integrity link to an inspected seed, not a trust signature.
    normalized = SpatialTeachingKeyframe.from_dict(seed.to_dict()).to_dict()
    return "sha256:" + hashlib.sha256(json.dumps(normalized, sort_keys=True,
        separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def validate_spatial_references(project, record, frames, start, end, *, root=None):
    from automation_studio.gameplay_strategy_teaching import frame_position
    from automation_studio.gameplay_video import video_assets, read_index, media_path
    asset = next((a for a in video_assets(project) if a["sequence_id"] == record.sequence_id), None)
    rows = (read_index(media_path(Path(root), asset["index_path"]), frame_count=asset["frame_count"],
        expected_sha256=asset["index_sha256"]) if asset and root is not None and record.spatial_keyframes else None)
    prior = -1
    for key in record.spatial_keyframes:
        index = frame_position(frames, key.frame_id)
        if not start <= index <= end or index < prior:
            raise TrainingDatasetProjectError("GAMEPLAY_SPATIAL_RANGE_OR_ORDER_INVALID")
        prior = index
        b, frame = key.region, frames[index]
        if b.x + b.width > frame.width + 1e-9 or b.y + b.height > frame.height + 1e-9:
            raise TrainingDatasetProjectError("GAMEPLAY_SPATIAL_OUT_OF_BOUNDS")
        if (asset is None and key.pts_us is not None or asset is not None and key.pts_us is None
                or rows is not None and key.pts_us != rows[index][0]):
            raise TrainingDatasetProjectError("GAMEPLAY_SPATIAL_PTS_MISMATCH")
        if key.origin == "tracker":
            seed = next((s for s in record.spatial_keyframes if s.frame_id == key.seed_frame_id
                and s.role == key.role and s.shape == key.shape and s.origin == "manual"), None)
            if (seed is None or seed.review != "human_reviewed" or frame_position(frames, seed.frame_id) >= index
                    or key.seed_fingerprint != spatial_seed_fingerprint(seed)):
                raise TrainingDatasetProjectError("GAMEPLAY_SPATIAL_SEED_MISMATCH")


def regions_at_frame(record, frames, frame_id, *, pts_us=None):
    """Exact keyframes plus optional dashed interpolation, with explicit origin.

Rejected/pending keys break interpolation. Never extrapolate into occlusion or
beyond the last inspected keyframe. No claim about game-world coordinates.
"""
    from automation_studio.gameplay_strategy_teaching import frame_position
    index = frame_position(frames, frame_id)
    result = []
    for role in SPATIAL_ROLES:
        keys = sorted((k for k in record.spatial_keyframes if k.role == role),
            key=lambda k: frame_position(frames, k.frame_id))
        exact = next((k for k in keys if k.frame_id == frame_id), None)
        if exact:
            if exact.review != "rejected": result.append((exact, exact.origin))
            continue
        before = next((k for k in reversed(keys) if frame_position(frames, k.frame_id) < index), None)
        after = next((k for k in keys if frame_position(frames, k.frame_id) > index), None)
        if (before is None or after is None or before.shape != after.shape
                or before.review != "human_reviewed" or after.review != "human_reviewed"):
            continue
        lo, hi = frame_position(frames, before.frame_id), frame_position(frames, after.frame_id)
        # Actual PTS when available; image sequences have only ordinal evidence.
        ratio = (index - lo) / (hi - lo)
        if pts_us is not None and before.pts_us is not None and after.pts_us is not None:
            ratio = (pts_us - before.pts_us) / (after.pts_us - before.pts_us)
            if not 0 < ratio < 1: continue
        a, b = before.region, after.region
        box = BoundingBox(*(getattr(a, name) + ratio * (getattr(b, name) - getattr(a, name))
            for name in ("x", "y", "width", "height")))
        result.append((SpatialTeachingKeyframe(frame_id, pts_us, role, before.shape, box), "interpolation"))
    return tuple(result)


def _polygon(key):
    b = key.region
    if key.shape == "rectangle":
        return [(b.x, b.y), (b.x + b.width, b.y), (b.x + b.width, b.y + b.height), (b.x, b.y + b.height)]
    return [(b.x + b.width / 2 * (1 + math.cos(i * math.tau / 128)),
        b.y + b.height / 2 * (1 + math.sin(i * math.tau / 128))) for i in range(128)]


def _intersection(subject, clip):
    for a, b in zip(clip, clip[1:] + clip[:1]):
        output, subject = [], subject
        if not subject: break
        def side(p): return (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])
        prev = subject[-1]
        for p in subject:
            u, v = side(prev), side(p)
            if (u >= 0) != (v >= 0):
                t = u / (u - v)
                output.append((prev[0] + t * (p[0] - prev[0]), prev[1] + t * (p[1] - prev[1])))
            if v >= 0: output.append(p)
            prev = p
        subject = output
    return subject


def relative_geometry(keys):
    """Same-frame human-reviewed geometry; no automatic success conclusion."""
    by_role = {k.role: k for k in keys if k.review == "human_reviewed"}
    if set(by_role) != set(SPATIAL_ROLES): return None
    danger, player = by_role["danger"], by_role["player"]
    if danger.frame_id != player.frame_id or danger.pts_us != player.pts_us: return None
    d, p = danger.region, player.region
    dx, dy = p.x + p.width / 2 - d.x - d.width / 2, p.y + p.height / 2 - d.y - d.height / 2
    center_inside = ((dx / (d.width / 2)) ** 2 + (dy / (d.height / 2)) ** 2 <= 1
        if danger.shape == "ellipse" else abs(dx) <= d.width / 2 and abs(dy) <= d.height / 2)
    poly = _intersection(_polygon(player), _polygon(danger))
    area = abs(sum(a[0] * b[1] - a[1] * b[0] for a, b in zip(poly, poly[1:] + poly[:1]))) / 2
    exact = player.shape == danger.shape == "rectangle"
    bounds_disjoint = (p.x + p.width <= d.x or d.x + d.width <= p.x
        or p.y + p.height <= d.y or d.y + d.height <= p.y)
    return {"frame_id": player.frame_id, "pts_us": player.pts_us, "coordinate_space": "screen_pixels",
        "center_delta": (dx, dy), "player_center_inside_danger": center_inside,
        "intersection_area_px2": area, "area_method": "exact_rectangle" if exact else "inscribed_128_vertex_approximation",
        "overlap": "YES" if area > 1e-9 else "NO" if exact or bounds_disjoint else "UNKNOWN"}


def spatial_authoring_limits(record):
    """Explicit GTW3 gaps, independent of its supported targetless bindings."""
    keys = record.get("spatial_keyframes", [])
    limits = []
    if record.get("region") is not None and not keys:
        limits.append("历史单帧框只证明该帧的屏幕区域；缺少跨帧空间关键帧与跟踪能力。")
    if keys:
        limits.append("空间关键帧是历史屏幕证据；尚无将教学轨迹绑定到实时 Observer／ActionTarget 的正式节点契约。")
        if any(k["review"] != "human_reviewed" for k in keys):
            limits.append("存在未复核或已拒绝区域；不能作为成功后验或实时动作目标。")
    if limits:
        limits.append("当前只能另行绑定正式观察条件和无坐标语义动作；不能据此推断玩家已离开危险区。")
    return tuple(limits)


def propose_spatial_keyframes(root, record, seed, *, max_frames=30, cancelled=None, reader=None, diagnostics=None):
    """Reuse Layer5D tracker and Replay decoder; no label promotion or new store."""
    if diagnostics is not None: diagnostics.clear()
    from automation_studio.gameplay_strategy_teaching import sequence_frames, frame_position, validate_teaching_reference
    from automation_studio.replay_review_workbench import ReplayReviewSession
    from automation_studio.track_assisted_annotation import OpenCvTemplateTracker, TrackerParameters
    import cv2
    import numpy as np
    if seed.origin != "manual" or seed.review != "human_reviewed" or seed not in record.spatial_keyframes:
        raise TrainingDatasetProjectError("GAMEPLAY_SPATIAL_REVIEW_SEED_FIRST")
    params = TrackerParameters(max_frames=max_frames).validate()
    if cancelled is not None and cancelled(): return (), "CANCELLED", ""
    owns_reader = reader is None
    session = reader or ReplayReviewSession(root)
    snapshot_hash = session.project.project_hash
    started, cpu_started = time.perf_counter(), time.thread_time()
    loaded_ids, load_ms = [], 0.0
    try:
        _, end = validate_teaching_reference(session.project, record, root=session.store.root)
        frames = sequence_frames(session.project, record.sequence_id)
        start = frame_position(frames, seed.frame_id)
        # Bounded metadata slice, sequential on-demand video decode, two gray
        # images at most. This independent reader never moves the UI cursor.
        subset = tuple(frames[i] for i in range(start, min(end + 1, start + 1 + params.max_frames)))
        pts = {}
        def load(frame):
            nonlocal load_ms
            decode_started = time.perf_counter()
            if frame.source_kind == "recorded_video":
                decoded = session.video_frame_for_id(frame.frame_id, expected_project_hash=snapshot_hash, cancelled=cancelled)
                rgb = np.frombuffer(decoded.rgb, dtype=np.uint8).reshape(decoded.height, decoded.width, 3)
                image = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
                pts[frame.frame_id] = decoded.pts_us
            else:
                encoded = session.store.read_frame_bytes(frame.frame_id, expected_project_hash=snapshot_hash)
                image = cv2.imdecode(np.frombuffer(encoded, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
                pts[frame.frame_id] = None
            if image is None or image.shape != (frame.height, frame.width):
                raise TrainingDatasetProjectError("GAMEPLAY_SPATIAL_DECODE_INVALID")
            loaded_ids.append(frame.frame_id)
            load_ms += (time.perf_counter() - decode_started) * 1000
            return image
        tracker_started = time.perf_counter()
        proposals, reason, stop_frame = OpenCvTemplateTracker().propose_forward(
            project_root=session.store.root, frames=subset, keyframe_index=0,
            keyframe_bbox=seed.region, class_id=0, batch_id=record.record_id,
            parameters=params, frame_loader=load, stop_on_anomaly=True, cancelled=cancelled)
        tracker_ms = (time.perf_counter() - tracker_started) * 1000
        revalidation_started = time.perf_counter()
        # Revalidate the exact evidence after decoding before returning proposals.
        current = session.store.load(verify_frame_files=True)
        if current.project_hash != snapshot_hash or session.project.project_hash != snapshot_hash:
            raise TrainingDatasetProjectError("GAMEPLAY_SPATIAL_SOURCE_CHANGED")
        validate_teaching_reference(current, record, root=session.store.root)
        keys = tuple(SpatialTeachingKeyframe(p.frame_id, pts[p.frame_id], seed.role, seed.shape,
            p.bbox, "tracker", "pending", seed.frame_id, p.confidence, spatial_seed_fingerprint(seed)) for p in proposals)
        if diagnostics is not None:
            # Disposable evidence for review/export, never AnnotationProject truth.
            elapsed = (time.perf_counter() - started) * 1000
            diagnostics.update(project_id=session.project.project_id, project_hash=snapshot_hash,
                record=record.to_dict(), seed=seed.to_dict(), proposals=[k.to_dict() for k in keys],
                parameters=params.to_dict(), stopped_reason=reason, stopped_frame_id=stop_frame,
                frames=[{"frame_id": f.frame_id, "pts_us": session.video_pts_for_frame(f.frame_id)} for f in subset],
                loaded_frame_ids=loaded_ids,
                performance={"wall_ms": elapsed, "frame_load_convert_wall_ms": load_ms,
                    "tracking_compute_wall_ms": max(0, tracker_ms - load_ms),
                    "source_revalidation_wall_ms": (time.perf_counter() - revalidation_started) * 1000,
                    "non_load_wall_ms": max(0, elapsed - load_ms),
                    "thread_cpu_ms": (time.thread_time() - cpu_started) * 1000,
                    "loaded_frames": len(loaded_ids), "proposed_frames": len(keys), "codec_only_ms": None,
                    "scope": "Replay read/cache plus grayscale, tracking and revalidation; load time is not codec-only"})
        return keys, reason, stop_frame
    finally:
        if owns_reader: session.close()


TRACKING_REVIEW_LABELS = {
    "unknown": "未审核 / UNKNOWN",
    "correct": "可见：身份和位置正确",
    "incorrect": "可见：候选错误（原因未细分）",
    "wrong_position": "可见：身份正确，位置漂移",
    "wrong_identity": "可见：误跟了其他实例",
    "visible_missed": "可见：Tracker 未输出",
    "not_visible": "不可见 / 离开 / 完全遮挡",
}


def tracking_baseline_fingerprint(baseline):
    """Integrity of an offline trial, never an instance/input authorization."""
    fields = ("project_id", "project_hash", "record", "seed", "proposals", "parameters",
        "stopped_reason", "stopped_frame_id", "frames", "loaded_frame_ids")
    return "sha256:" + hashlib.sha256(json.dumps({k: baseline[k] for k in fields},
        sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def tracking_candidate_fingerprint(baseline_fingerprint, proposal):
    return "sha256:" + hashlib.sha256(json.dumps([baseline_fingerprint, proposal],
        sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def review_tracking_baseline_range(session, baseline, reviews, *, start_frame_id, end_frame_id,
        verdict, inspected_candidates, inspection_confirmed, expected_fingerprint, verify_files=True):
    """One bounded, all-or-nothing review projection over the existing trial.

    Like training candidate batch selection, filter first and apply once. Here
    scores never confer acceptance: rendered candidate identities plus explicit
    human range confirmation are required. Nothing is persisted to Dataset.
    """
    from copy import deepcopy
    if inspection_confirmed is not True:
        raise TrainingDatasetProjectError("TRACKING_RANGE_INSPECTION_NOT_CONFIRMED", "请先确认已目视检查所选区间。")
    if verdict not in {"correct", "incorrect", "wrong_position", "wrong_identity", "unknown"}:
        raise TrainingDatasetProjectError("TRACKING_RANGE_VERDICT_INVALID")
    fingerprint = tracking_baseline_fingerprint(baseline)
    if expected_fingerprint != fingerprint:
        raise TrainingDatasetProjectError("TRACKING_BASELINE_IDENTITY_CHANGED")
    tracking_baseline_report(session, baseline, reviews, verify_files=verify_files)
    frames = baseline["frames"]
    positions = {f["frame_id"]: i for i, f in enumerate(frames)}
    if (start_frame_id not in positions or end_frame_id not in positions
            or positions[start_frame_id] > positions[end_frame_id]):
        raise TrainingDatasetProjectError("TRACKING_RANGE_INVALID", "请选择本批次内的有效起止帧。")
    candidates = {p["frame_id"]: p for p in baseline["proposals"]}
    proposed = deepcopy(reviews)
    skipped = dict(no_candidate=0, stop_frame=0, not_viewed=0, identity_changed=0, corrected_reference=0)
    changed = []
    for frame in frames[positions[start_frame_id]:positions[end_frame_id] + 1]:
        fid = frame["frame_id"]
        candidate = candidates.get(fid)
        reason = None
        if fid == baseline["stopped_frame_id"]: reason = "stop_frame"
        elif candidate is None: reason = "no_candidate"
        elif fid not in inspected_candidates: reason = "not_viewed"
        elif inspected_candidates[fid] != tracking_candidate_fingerprint(fingerprint, candidate): reason = "identity_changed"
        elif reviews.get(fid, {}).get("reference_bbox") is not None: reason = "corrected_reference"
        if reason:
            skipped[reason] += 1
            continue
        value = {"verdict": verdict, "basis": {"method": "human_inspected_range",
            "start_frame_id": start_frame_id, "end_frame_id": end_frame_id,
            "baseline_fingerprint": fingerprint,
            "candidate_fingerprint": inspected_candidates[fid], "explicit_confirmation": True}}
        if proposed.get(fid) != value:
            proposed[fid] = value
            changed.append(fid)
    tracking_baseline_report(session, baseline, proposed, verify_files=False)
    return proposed, {"changed_frame_ids": changed, "skipped": skipped}


def tracking_baseline_report(session, baseline, reviews=None, *, verify_files=True):
    """Read-only, one seed/recording report. Explicit human judgements, not truth.

    Raw proposals survive corrections in the teaching editor. Absence of a
    proposal/low score says nothing about visibility or controlled identity.
    No guessed PTS, interpolated location, or cross-recording aggregate.
    """
    from automation_studio.gameplay_strategy_teaching import GameplayTeachingRecord, validate_teaching_reference, sequence_frames, frame_position
    from automation_studio.track_assisted_annotation import TrackerParameters
    reviews = reviews or {}
    # Interactive judging already requires the host's validated displayed frame.
    # Rehash all original media once for export, not on every verdict click.
    current = session.store.load(verify_frame_files=verify_files)
    if (current.project_id != baseline["project_id"] or current.project_hash != baseline["project_hash"]
            or session.project.project_hash != current.project_hash):
        raise TrainingDatasetProjectError("TRACKING_BASELINE_SOURCE_CHANGED")
    record = GameplayTeachingRecord.from_dict(baseline["record"])
    seed = SpatialTeachingKeyframe.from_dict(baseline["seed"])
    proposals = tuple(SpatialTeachingKeyframe.from_dict(p) for p in baseline["proposals"])
    _, end = validate_teaching_reference(current, record, root=session.store.root)
    frames = sequence_frames(current, record.sequence_id)
    start = frame_position(frames, seed.frame_id)
    params = TrackerParameters(**baseline["parameters"]).validate()
    expected_frames = [{"frame_id": frames[i].frame_id, "pts_us": session.video_pts_for_frame(frames[i].frame_id)}
        for i in range(start, min(end + 1, start + 1 + params.max_frames))]
    if baseline["frames"] != expected_frames:
        raise TrainingDatasetProjectError("TRACKING_BASELINE_FRAME_OR_PTS_CHANGED")
    validate_teaching_reference(current, replace(record,
        spatial_keyframes=tuple(sorted((seed,) + proposals,
            key=lambda k: next(i for i, f in enumerate(baseline["frames"]) if f["frame_id"] == k.frame_id)))),
        root=session.store.root)
    if seed.origin != "manual" or seed.review != "human_reviewed" or seed not in record.spatial_keyframes:
        raise TrainingDatasetProjectError("GAMEPLAY_SPATIAL_REVIEW_SEED_FIRST")
    if (len({p.frame_id for p in proposals}) != len(proposals)
            or any(p.role != seed.role or p.shape != seed.shape or p.origin != "tracker" for p in proposals)):
        raise TrainingDatasetProjectError("TRACKING_BASELINE_CANDIDATE_IDENTITY_INVALID")
    by_id = {p.frame_id: p for p in proposals}
    raw_by_id = {p["frame_id"]: p for p in baseline["proposals"]}
    fingerprint = tracking_baseline_fingerprint(baseline)
    frame_ids = {f["frame_id"] for f in baseline["frames"][1:]}
    if set(reviews) - frame_ids:
        raise TrainingDatasetProjectError("TRACKING_BASELINE_REVIEW_FRAME_INVALID")
    rows, prefix, prefix_open = [], 0, True
    switches, previous = 0, None
    for frame in baseline["frames"][1:]:
        fid = frame["frame_id"]
        proposal = by_id.get(fid)
        review = reviews.get(fid, {"verdict": "unknown"})
        verdict = review.get("verdict")
        if (verdict not in TRACKING_REVIEW_LABELS
                or verdict in {"correct", "incorrect", "wrong_position", "wrong_identity"} and proposal is None
                or verdict == "visible_missed" and proposal is not None):
            raise TrainingDatasetProjectError("TRACKING_BASELINE_VERDICT_INVALID",
                "有原候选时判断身份/位置；无候选时请选择可见但未输出、不可见或UNKNOWN。")
        reference, error = review.get("reference_bbox"), None
        basis = review.get("basis")
        if basis is not None:
            positions = {f["frame_id"]: i for i, f in enumerate(baseline["frames"])}
            if (proposal is None or basis.get("method") != "human_inspected_range"
                    or basis.get("explicit_confirmation") is not True or basis.get("baseline_fingerprint") != fingerprint
                    or basis.get("candidate_fingerprint") != tracking_candidate_fingerprint(fingerprint, raw_by_id[fid])
                    or fid == baseline["stopped_frame_id"]
                    or not positions.get(basis.get("start_frame_id"), len(positions)) <= positions[fid]
                        <= positions.get(basis.get("end_frame_id"), -1)):
                raise TrainingDatasetProjectError("TRACKING_RANGE_REVIEW_IDENTITY_INVALID")
        if reference is not None:
            box = BoundingBox.from_dict(reference)
            actual = frames[frame_position(frames, fid)]
            if (verdict in {"unknown", "not_visible"} or box.x + box.width > actual.width
                    or box.y + box.height > actual.height):
                raise TrainingDatasetProjectError("TRACKING_BASELINE_REFERENCE_INVALID")
            if proposal:
                b = proposal.region
                error = math.hypot(box.x + box.width / 2 - b.x - b.width / 2,
                    box.y + box.height / 2 - b.y - b.height / 2)
        if prefix_open and verdict == "correct": prefix += 1
        else: prefix_open = False
        # Count only transitions proven by adjacent reviewed frames. A gap or
        # an initial wrong target is not proof of an identity switch event.
        if verdict == "wrong_identity" and previous in {"correct", "wrong_position"}: switches += 1
        previous = verdict
        rows.append({**frame, "proposal": proposal.to_dict() if proposal else None,
            "human_verdict": verdict, "reference_bbox": reference, "bbox_center_error_px": error,
            "review_basis": basis,
            "tracker_processed": fid in baseline["loaded_frame_ids"]})
    counts = {v: sum(r["human_verdict"] == v for r in rows) for v in TRACKING_REVIEW_LABELS}
    visible = sum(counts[v] for v in ("correct", "incorrect", "wrong_position", "wrong_identity", "visible_missed"))
    rejected_invisible = sum(r["human_verdict"] == "not_visible" and r["proposal"] is None
        and r["tracker_processed"] for r in rows)
    output_invisible = sum(r["human_verdict"] == "not_visible" and r["proposal"] is not None for r in rows)
    visible_failures = [r for r in rows if r["human_verdict"] in {"incorrect", "wrong_position", "wrong_identity", "visible_missed"}]
    prefix_end_pts = rows[prefix - 1]["pts_us"] if prefix else seed.pts_us
    return {"schema": "spatial_tracking_baseline_report_v1", "authority": "OFFLINE_HUMAN_REVIEW_ONLY",
        "source": {"dataset_project_id": current.project_id, "project_hash": current.project_hash,
            "sequence_id": record.sequence_id, "sequence_fingerprint": record.sequence_fingerprint},
        "seed": seed.to_dict(), "parameters": baseline["parameters"], "frames": rows,
        "stop": {"reason": baseline["stopped_reason"], "frame_id": baseline["stopped_frame_id"]},
        "performance": baseline["performance"], "source_files_verified_for_export": verify_files,
        "metrics": {"reviewed_visible_frames": visible, "correct_frames": counts["correct"],
            "correct_coverage_reviewed_visible": counts["correct"] / visible if visible else None,
            "unknown_frames": counts["unknown"], "invisible_frames": counts["not_visible"],
            "correct_rejection_invisible_frames": rejected_invisible,
            "output_on_invisible_frames": output_invisible,
            "invisible_not_processed_frames": counts["not_visible"] - rejected_invisible - output_invisible,
            "wrong_position_proposals": counts["wrong_position"], "wrong_identity_proposals": counts["wrong_identity"],
            "unclassified_incorrect_proposals": counts["incorrect"],
            "confirmed_identity_switches_lower_bound": switches,
            "consecutive_confirmed_correct_frames_after_seed": prefix,
            "confirmed_prefix_duration_us": (prefix_end_pts - seed.pts_us
                if seed.pts_us is not None and prefix_end_pts is not None else None),
            "first_reviewed_visible_failure_frame": visible_failures[0]["frame_id"] if visible_failures else None,
            "first_reviewed_invisible_frame": next((r["frame_id"] for r in rows if r["human_verdict"] == "not_visible"), None),
            "first_no_output_frame": next((r["frame_id"] for r in rows if r["proposal"] is None), None),
            "automatic_reacquisition": "NOT_SUPPORTED_AFTER_STOP",
            "incorrect_truth_accepted_frames": None},
        "limitations": ["Unreviewed frames are UNKNOWN; partial review is not a full-clip accuracy claim.",
            "Similarity is not identity probability. Screen bbox center is not feet/world position.",
            "No automatic reacquisition; manual reseeding is a separate trial, not tracker recovery.",
            "Truth acceptance is not measured by this read-only report. No Dataset/SceneState/input authority.",
            "Compare independent recordings separately; no inferred timing for image-only sequences."]}


# Bounded offline SAM2 proposal producer, shared with the comparison harness.
# This is not an Observer, tracker identity proof, annotation or input authority.
import csv
import os
import subprocess

CONFIG = "configs/sam2.1/sam2.1_hiera_t.yaml"
MAX_FRAMES = 60
MAX_INPUT_BYTES = 64 * 1024**2
LONG_MAX_FRAMES = 150
LONG_MAX_INPUT_BYTES = 256 * 1024**2
MAX_HOST_RSS_BYTES = 6 * 1024**3


def experiment_limits(frame_budget=MAX_FRAMES, *, allow_unreviewed_tail=False, continue_after_empty=False):
    if type(frame_budget) is not int or frame_budget not in (MAX_FRAMES,LONG_MAX_FRAMES):
        raise ValueError("A2_FRAME_BUDGET_PROFILE_INVALID")
    if type(allow_unreviewed_tail) is not bool or type(continue_after_empty) is not bool:
        raise ValueError("A2_EXPERIMENT_SCOPE_INVALID")
    return {"max_frames":frame_budget,
        "max_input_bytes":MAX_INPUT_BYTES if frame_budget==MAX_FRAMES else LONG_MAX_INPUT_BYTES,
        "max_host_rss_bytes":MAX_HOST_RSS_BYTES,"allow_unreviewed_tail":allow_unreviewed_tail,
        "continue_after_empty":continue_after_empty}


def digest(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for block in iter(lambda: f.read(1024*1024), b""): h.update(block)
    return h.hexdigest()


def write_json(path, data):
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")


def prepare_window(dataset, *, record_id, first_frame, last_frame, output, reference_baseline=None,
        frame_budget=MAX_FRAMES, allow_unreviewed_tail=False, continue_after_empty=False, cancelled=lambda:False):
    from automation_studio.replay_review_workbench import ReplayReviewSession
    from automation_studio.gameplay_strategy_teaching import teaching_records, sequence_frames, validate_teaching_reference
    from automation_studio.gameplay_spatial_teaching import spatial_seed_fingerprint
    from PIL import Image
    dataset, output = Path(dataset).resolve(), Path(output).resolve()
    limits=experiment_limits(frame_budget,allow_unreviewed_tail=allow_unreviewed_tail,continue_after_empty=continue_after_empty)
    if type(first_frame) is not int or type(last_frame) is not int or not 1 <= first_frame < last_frame < first_frame+frame_budget:
        raise ValueError("A2_WINDOW_BUDGET")
    if output.exists() or output.is_relative_to(dataset): raise ValueError("A2_NEW_OUTPUT_OUTSIDE_DATASET_REQUIRED")
    reference = json.loads(Path(reference_baseline).read_text(encoding="utf-8")) if reference_baseline else None
    session = ReplayReviewSession(dataset, cache_budget_bytes=8*1024**2,read_only=True)
    try:
        record = next((r for r in teaching_records(session.project) if r.record_id == record_id), None)
        if record is None: raise ValueError("A2_SAVED_TEACHING_REQUIRED")
        frames = sequence_frames(session.project, record.sequence_id)
        start, end = first_frame-1, last_frame-1
        valid_start, valid_end = validate_teaching_reference(session.project, record, root=dataset)
        if not valid_start <= start <= valid_end or not start < end < len(frames):
            raise ValueError("A2_WINDOW_OR_SEED_OUTSIDE_SOURCE")
        if end > valid_end and not allow_unreviewed_tail: raise ValueError("A2_WINDOW_OUTSIDE_TEACHING")
        seeds = [s for s in record.spatial_keyframes if s.frame_id == frames[start].frame_id
            and s.role == "player" and s.origin == "manual" and s.review == "human_reviewed"]
        if len(seeds) != 1: raise ValueError("A2_EXACT_REVIEWED_PLAYER_SEED_REQUIRED")
        seed = seeds[0]
        if reference is not None and (reference["project_hash"] != session.project.project_hash or reference["project_id"] != session.project.project_id
                or reference["record"] != record.to_dict() or reference["seed"] != seed.to_dict()):
            raise ValueError("A2_A0_REFERENCE_OR_SEED_CHANGED")
        if frames[start].width*frames[start].height > 4096*2160: raise ValueError("A2_PIXEL_BUDGET")
        output.mkdir(parents=True, exist_ok=False)
        images = output/"input"; images.mkdir()
        snapshot = session.project.project_hash; mapping = []; size = 0
        for local, i in enumerate(range(start, end+1)):
            if cancelled(): raise InterruptedError("VIDEO_MASK_PREPARATION_CANCELLED")
            frame = frames[i]
            if frame.source_kind != "recorded_video": raise ValueError("A2_RECORDED_VIDEO_REQUIRED")
            rgb = session.video_frame_for_id(frame.frame_id, expected_project_hash=snapshot)
            if rgb.pts_us != session.video_pts_for_frame(frame.frame_id): raise ValueError("A2_PTS_CHANGED")
            path = images/f"{local:06d}.jpg"
            Image.frombytes("RGB", (rgb.width,rgb.height), rgb.rgb).save(path, quality=100, subsampling=0)
            size += path.stat().st_size
            if size > limits["max_input_bytes"]: raise ValueError("A2_INPUT_DISK_BUDGET")
            mapping.append({"local_index":local,"frame_id":frame.frame_id,"frame_one_based":i+1,
                "pts_us":rgb.pts_us,"width":rgb.width,"height":rgb.height,
                "within_teaching_range":valid_start <= i <= valid_end,
                "jpeg":path.name,"jpeg_sha256":digest(path),"decoded_rgb_sha256":hashlib.sha256(rgb.rgb).hexdigest()})
        if session.store.load().project_hash != snapshot: raise ValueError("A2_SOURCE_CHANGED_DURING_PREPARE")
        b = seed.region
        manifest = {"schema":"offline_sam2_window_v1","authority":"OFFLINE_UNVERIFIED_CANDIDATE_ONLY",
            "dataset_root":str(dataset),"project_id":session.project.project_id,"project_hash":snapshot,
            "record_id":record_id,"record_revision":record.revision,"sequence_id":record.sequence_id,
            "sequence_fingerprint":record.sequence_fingerprint,"seed":seed.to_dict(),
            "seed_fingerprint":spatial_seed_fingerprint(seed),"prompt_local_index":0,
            "prompt_bbox_xyxy":[b.x,b.y,b.x+b.width,b.y+b.height],"frames":mapping,
            "experiment_limits":limits,"teaching_range_one_based":[valid_start+1,valid_end+1],
            "tail_semantics":"UNREVIEWED_EXPERIMENT_ONLY_NOT_A_TEACHING_RANGE_EXTENSION",
            "preprocessing":{"input":"Replay verified RGB -> JPEG quality100, subsampling0",
                "original_resolution":[mapping[0]["width"],mapping[0]["height"]],
                "model_resize":"official PIL square resize to model image_size; no custom crop/letterbox",
                "bbox_mapping":"original pixel coordinates; official predictor normalizes by original width/height"}}
        write_json(output/"window.json", manifest)
        return manifest
    finally: session.close()


def validate_prepared(manifest, directory, *, source_root=None):
    from automation_studio.gameplay_spatial_teaching import SpatialTeachingKeyframe, spatial_seed_fingerprint
    from automation_studio.training_dataset_project import AnnotationProject
    from automation_studio.gameplay_strategy_teaching import teaching_records, validate_teaching_reference
    from automation_studio.gameplay_video import video_assets, read_index, media_path
    directory = Path(directory).resolve()
    if manifest.get("schema") != "offline_sam2_window_v1" or manifest.get("prompt_local_index") != 0:
        raise ValueError("A2_MANIFEST_OR_LOCAL_SEED_INVALID")
    frames = manifest["frames"]
    supplied=manifest.get("experiment_limits",experiment_limits())
    limits=experiment_limits(supplied["max_frames"],allow_unreviewed_tail=supplied["allow_unreviewed_tail"],
        continue_after_empty=supplied["continue_after_empty"])
    if limits!=supplied or not 2 <= len(frames) <= limits["max_frames"]: raise ValueError("A2_FRAME_BUDGET")
    seed = SpatialTeachingKeyframe.from_dict(manifest["seed"])
    if (seed.role != "player" or seed.origin != "manual" or seed.review != "human_reviewed"
            or seed.frame_id != frames[0]["frame_id"] or seed.pts_us != frames[0]["pts_us"]
            or spatial_seed_fingerprint(seed) != manifest["seed_fingerprint"]):
        raise ValueError("A2_SEED_NOT_VERIFIED")
    b = seed.region
    if manifest["prompt_bbox_xyxy"] != [b.x,b.y,b.x+b.width,b.y+b.height]: raise ValueError("A2_PROMPT_CHANGED")
    root = Path(source_root) if source_root is not None else Path(manifest["dataset_root"])
    # Metadata read without creating a Store lock or running deletion recovery.
    p = AnnotationProject.from_dict(json.loads((root/"annotation_project.json").read_text(encoding="utf-8")))
    record = next((r for r in teaching_records(p) if r.record_id == manifest["record_id"]), None)
    if (p.project_id != manifest["project_id"] or p.project_hash != manifest["project_hash"] or record is None
            or record.revision != manifest["record_revision"] or seed not in record.spatial_keyframes
            or record.sequence_id != manifest["sequence_id"] or record.sequence_fingerprint != manifest["sequence_fingerprint"]):
        raise ValueError("A2_FORMAL_SOURCE_CHANGED")
    start,end = validate_teaching_reference(p, record, root=root)
    if manifest.get("teaching_range_one_based",[start+1,end+1]) != [start+1,end+1]:
        raise ValueError("A2_TEACHING_SCOPE_CHANGED")
    if not start <= frames[0]["frame_one_based"]-1 <= end: raise ValueError("A2_SEED_OUTSIDE_TEACHING")
    asset = next(a for a in video_assets(p) if a["sequence_id"] == record.sequence_id)
    if "sha256:"+digest(media_path(root,asset["media_path"])) != asset["media_sha256"]:
        raise ValueError("A2_SOURCE_VIDEO_CONTENT_CHANGED")
    pts = read_index(media_path(root, asset["index_path"]),frame_count=asset["frame_count"],expected_sha256=asset["index_sha256"])
    input_bytes=0
    for i,f in enumerate(frames):
        pos = f["frame_one_based"]-1
        if not 0 <= pos < len(pts): raise ValueError("A2_FRAME_OUTSIDE_VIDEO")
        if pos > end and not limits["allow_unreviewed_tail"]: raise ValueError("A2_UNREVIEWED_TAIL_NOT_ENABLED")
        if (f["local_index"] != i or pos != frames[0]["frame_one_based"]-1+i
                or f["frame_id"] != record.sequence_id+f".frame.{pos}" or f["pts_us"] != pts[pos][0]
                or (f["width"],f["height"]) != (asset["width"],asset["height"])
                or f.get("within_teaching_range",start <= pos <= end)!=(start <= pos <= end)
                or f["jpeg"] != f"{i:06d}.jpg" or digest(directory/"input"/f["jpeg"]) != f["jpeg_sha256"]):
            raise ValueError("A2_FRAME_MAPPING_CHANGED")
        input_bytes+=(directory/"input"/f["jpeg"]).stat().st_size
    if input_bytes>limits["max_input_bytes"]: raise ValueError("A2_INPUT_DISK_BUDGET")
    return True


def health_guard():
    from automation_studio.device_health_admission import require_device_health_admission
    from automation_studio.resident_local_control import ResidentLocalControlClient, CONTROL_BODY_PROPRIOCEPTION
    from automation_studio.resident_product_process import default_resident_state_dir
    decision = require_device_health_admission(workload="model_materialization",device="cuda:0")
    response = ResidentLocalControlClient(default_resident_state_dir(),timeout_s=1).request(CONTROL_BODY_PROPRIOCEPTION,{})
    facts = response.get("result",{}).get("capabilities",{}).get("device_health",{}).get("facts",{})
    if response.get("ok") is not True or facts.get("fresh") is not True: raise RuntimeError("A2_HEALTH_TELEMETRY_UNAVAILABLE")
    gpus = []
    for c in facts.get("components",[]):
        if c.get("component_kind") != "GPU": continue
        values = {m["metric_id"]:m.get("value") for m in c.get("metrics",[]) if m.get("support")=="SUPPORTED"}
        temp, used = values.get("temperature_core_c"), values.get("vram_used_pct")
        if temp is None or used is None: raise RuntimeError("A2_REQUIRED_GPU_TELEMETRY_MISSING")
        if temp >= 80 or used >= 75: raise RuntimeError("A2_EXPERIMENT_THERMAL_OR_VRAM_LIMIT")
        gpus.append({"identity":c.get("identity",{}),"metrics":values})
    if not gpus: raise RuntimeError("A2_GPU_TELEMETRY_MISSING")
    return {"decision":decision,"gpus":gpus,"coverage":facts.get("risk_coverage"),"at_monotonic":time.monotonic()}


def check_compute_exclusivity():
    """One bounded read before loading; never unload/change another process."""
    response = subprocess.run(["nvidia-smi", "--query-compute-apps=pid,process_name,used_memory",
        "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=5, check=True)
    lines = response.stdout.splitlines()
    if len(lines) > 256: raise RuntimeError("A2_COMPUTE_PROCESS_BUDGET")
    conflicts = []
    for fields in csv.reader(lines):
        if len(fields) != 3: raise RuntimeError("A2_COMPUTE_PROCESS_TELEMETRY_INVALID")
        pid, name, memory = (v.strip() for v in fields)
        name = name.replace("\\", "/").split("/")[-1].lower()
        if int(pid) != os.getpid() and any(part in name for part in ("python", "ollama", "llama", "vllm", "pytorch")):
            conflicts.append({"pid":int(pid), "process":name, "memory_mib":memory})
    if conflicts: raise RuntimeError("A2_CONCURRENT_COMPUTE_REJECTED: " + json.dumps(conflicts))
    return {"known_model_process_conflicts":0,"scope":"nvidia-smi compute process names; unknown workloads remain unproven"}


def collect_masks(predictor, manifest, directory, *, check, synchronize=lambda:None, resource=lambda:{}, wall_s=150):
    """Protocol-only loop, testable without downloading/loading a model."""
    import numpy as np
    from PIL import Image
    directory = Path(directory); masks = directory/"masks"; masks.mkdir(exist_ok=False)
    started = time.perf_counter(); rows = []; iterator = None; state = None
    limits=manifest.get("experiment_limits",experiment_limits())
    stages=sorted({min(n,len(manifest["frames"])) for n in (30,60,100,150)})
    active_stage=0;checkpoints=[]
    def checked_resource():
        snapshot=resource();rss=snapshot.get("host",{}).get("rss_bytes")
        if resource is not None and "host" in snapshot and rss is None: raise RuntimeError("A2_HOST_RESOURCE_UNKNOWN")
        if rss is not None and rss>limits["max_host_rss_bytes"]: raise RuntimeError("A2_HOST_RSS_BUDGET")
        return snapshot
    try:
        check(); tick = time.perf_counter()
        state = predictor.init_state(str(directory/"input"),offload_video_to_cpu=True,
            offload_state_to_cpu=True,async_loading_frames=False)
        synchronize(); init_ms=(time.perf_counter()-tick)*1000
        after_init=checked_resource()
        if state["num_frames"] != len(manifest["frames"]): raise RuntimeError("A2_PREDICTOR_FRAME_COUNT_CHANGED")
        check();tick=time.perf_counter()
        predictor.add_new_points_or_box(state,frame_idx=0,obj_id=1,
            box=np.asarray(manifest["prompt_bbox_xyxy"],dtype=np.float32))
        synchronize();prompt_ms=(time.perf_counter()-tick)*1000
        iterator = iter(predictor.propagate_in_video(state,start_frame_idx=0,
            max_frame_num_to_track=len(manifest["frames"])-1,reverse=False))
        reason = "WINDOW_END"
        with (directory/"A2.frames.jsonl").open("w",encoding="utf-8") as log:
            for expected, frame in enumerate(manifest["frames"]):
                if time.perf_counter()-started > wall_s: raise RuntimeError("A2_WALL_BUDGET")
                if expected>=stages[active_stage]: raise RuntimeError("A2_STAGE_NOT_ADMITTED")
                check();tick=time.perf_counter()
                try: index,objects,logits=next(iterator)
                except StopIteration: reason="PREDICTOR_ENDED_EARLY";break
                synchronize(); inference_ms=(time.perf_counter()-tick)*1000
                if index != expected or list(objects) != [1]: raise RuntimeError("A2_PROPAGATION_ORDER_OR_OBJECT_CHANGED")
                scores = logits[0,0].detach().float().cpu().numpy()
                if scores.shape != (frame["height"],frame["width"]) or not np.isfinite(scores).all():
                    raise RuntimeError("A2_MASK_COORDINATES_OR_VALUES_INVALID")
                mask = scores > 0; ys,xs=np.nonzero(mask); area=int(mask.sum())
                bbox = ([int(xs.min()),int(ys.min()),int(xs.max())+1,int(ys.max())+1] if area else None)
                path=masks/f"{index:06d}.png";Image.fromarray(mask.astype(np.uint8)*255).save(path)
                row={**frame,"mask":path.relative_to(directory).as_posix(),"mask_sha256":digest(path),
                    "mask_area_px":area,"bbox_xyxy":bbox,"inference_wall_ms":inference_ms,
                    "identity":"UNKNOWN","semantic_part":"UNKNOWN","footpoint":"UNKNOWN",
                    "mask_threshold":0,"mask_score_is_identity_probability":False,"resources":checked_resource()}
                rows.append(row);log.write(json.dumps(row,ensure_ascii=False,allow_nan=False)+"\n");log.flush()
                if len(rows)==stages[active_stage]:
                    check();checkpoints.append({"completed_frames":len(rows),"resources":checked_resource(),
                        "elapsed_wall_ms":(time.perf_counter()-started)*1000,"single_state":True,"prompt_calls":1})
                    if active_stage+1<len(stages):active_stage+=1
                if area == 0 and not limits["continue_after_empty"]: reason="EMPTY_MASK";break
        result={"authority":"OFFLINE_UNVERIFIED_CANDIDATE_ONLY","init_ms":init_ms,"prompt_ms":prompt_ms,
            "wall_ms":(time.perf_counter()-started)*1000,"frames":len(rows),"stop_reason":reason,
            "first_prompt_local_index":0,"prompt_calls":1,"reverse":False,"offload_video_to_cpu":True,
            "offload_state_to_cpu":True,"async_loading_frames":False,"records":rows}
        result.update(stage_checkpoints=checkpoints,resources_after_video_init=after_init,
            continue_after_empty=limits["continue_after_empty"],mask_nonempty_frames=sum(r["mask_area_px"]>0 for r in rows),
            identity_confirmed_frames_after_seed=0,identity_accuracy="UNKNOWN")
        write_json(directory/"A2.result.json",result)
        return result
    finally:
        if iterator is not None and hasattr(iterator,"close"): iterator.close()
        if state is not None: predictor.reset_state(state)


def _offline_process_resources():
    """Bounded current-process read; no resident census or monitoring loop."""
    from automation_studio.device_health_body import SystemDeviceTelemetryProvider
    memory=SystemDeviceTelemetryProvider(roots=())._process_memory()
    if memory is None and os.name=='nt':
        # The legacy read may have an untyped HANDLE on 64-bit Windows.
        # Use explicit signatures for this one current-process counter only.
        import ctypes
        from ctypes import wintypes
        class Counters(ctypes.Structure):
            _fields_=[('cb',wintypes.DWORD),('faults',wintypes.DWORD)]+[(name,ctypes.c_size_t) for name in (
                'peak','rss','pool_peak','pool','nonpaged_peak','nonpaged','pagefile','pagefile_peak','private')]
        kernel=ctypes.WinDLL('kernel32',use_last_error=True);psapi=ctypes.WinDLL('psapi',use_last_error=True)
        kernel.GetCurrentProcess.argtypes=[];kernel.GetCurrentProcess.restype=wintypes.HANDLE
        psapi.GetProcessMemoryInfo.argtypes=[wintypes.HANDLE,ctypes.POINTER(Counters),wintypes.DWORD]
        psapi.GetProcessMemoryInfo.restype=wintypes.BOOL
        counters=Counters();counters.cb=ctypes.sizeof(counters)
        if psapi.GetProcessMemoryInfo(kernel.GetCurrentProcess(),ctypes.byref(counters),counters.cb):
            memory=(int(counters.rss),int(counters.private))
    return {'rss_bytes':memory[0] if memory else None,'private_bytes':memory[1] if memory else None}


def read_sam2_assets(assets_path):
    """Resolve descriptor-relative paths; no import, inference or resource approval."""
    path=Path(assets_path).expanduser().resolve(strict=True)
    if path.stat().st_size>64*1024:raise ValueError('SAM2_ENVIRONMENT_DESCRIPTOR_TOO_LARGE')
    assets=json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(assets,dict) or not all(isinstance(assets.get(k),str) and assets[k].strip()
            for k in ('python','checkpoint','config','checkpoint_sha256','config_sha256','predictor_sha256')):
        raise ValueError('SAM2_ENVIRONMENT_DESCRIPTOR_INVALID：需要解释器、权重、配置及校验值；候选清单不是模型环境描述。')
    for key in ('python','checkpoint'):
        value=Path(assets[key]).expanduser()
        assets[key]=str((path.parent/value).resolve(strict=True) if not value.is_absolute() else value.resolve(strict=True))
        if not Path(assets[key]).is_file():raise ValueError('SAM2_ENVIRONMENT_FILE_REQUIRED:'+key)
    return assets


def require_persistent_offline_path(path):
    temporary=[]
    if os.environ.get('LOCALAPPDATA'):temporary.append(Path(os.environ['LOCALAPPDATA'])/'Temp')
    if os.environ.get('SystemRoot'):temporary.append(Path(os.environ['SystemRoot'])/'Temp')
    for name in ('TEMP','TMP','TMPDIR'):
        if os.environ.get(name):temporary.append(Path(os.environ[name]))
    p=Path(path).resolve()
    if any(p.is_relative_to(t.resolve()) for t in temporary):
        raise ValueError('OFFLINE_RESOURCE_TEMPORARY_DEPENDENCY: '+str(p)+
            '；请在持久目录重新安装/登记同版本环境。不能只移动 venv 或修改失效路径。')


def inspect_sam2_environment(assets_path, *, persistent=True):
    """Read-only preflight over the existing offline worker's exact dependencies.

    This does not load torch/SAM2, grant Health admission or relocate a venv.
    A moved environment must work in its selected interpreter before registration.
    """
    import hashlib
    path=Path(assets_path).expanduser().resolve(strict=True);assets=read_sam2_assets(path)
    def require_persistent(p):
        if persistent:require_persistent_offline_path(p)
    for p in (path,Path(assets['python']),Path(assets['checkpoint'])):require_persistent(p)
    if assets.get('config')!=CONFIG or digest(Path(assets['checkpoint']))!=assets['checkpoint_sha256']:
        raise ValueError('A2_CHECKPOINT_IDENTITY_INVALID')
    script=("import importlib.util,json,sys; s=importlib.util.find_spec('sam2'); "
        "print(json.dumps({'package':s.origin if s else '', 'base':sys.base_prefix, 'prefix':sys.prefix, 'paths':sys.path}))")
    from .process_containment import hidden_worker_creationflags
    probe=subprocess.run([assets['python'],'-I','-B','-c',script],capture_output=True,timeout=10,
        env={**os.environ,'PYTHONDONTWRITEBYTECODE':'1','PYTHONIOENCODING':'utf-8'},
        creationflags=hidden_worker_creationflags())
    if probe.returncode or len(probe.stdout)>8192:
        raise ValueError('SAM2_ENVIRONMENT_PYTHON_PROBE_FAILED: '+probe.stderr.decode('utf-8','replace')[-500:])
    info=json.loads(probe.stdout.decode('utf-8'));package=Path(info['package']).resolve(strict=True).parent
    require_persistent(package);require_persistent(Path(info['base']));require_persistent(Path(info['prefix']))
    for value in info['paths']:
        if value:require_persistent(Path(value))
    if digest(package/CONFIG)!=assets['config_sha256'] or digest(package/'sam2_video_predictor.py')!=assets['predictor_sha256']:
        raise ValueError('A2_OFFICIAL_CODE_IDENTITY_INVALID')
    code=hashlib.sha256();count=0;size=0
    for p in sorted(package.rglob('*')):
        if p.is_file() and p.suffix in ('.py','.yaml','.yml'):
            count+=1
            size+=p.stat().st_size;require_persistent(p)
            if count>1000 or size>64*1024**2 or p.stat().st_size>8*1024**2:raise ValueError('SAM2_ENVIRONMENT_CODE_BUDGET')
            code.update(p.relative_to(package).as_posix().encode('utf-8'));code.update(bytes.fromhex(digest(p)))
    config=Path(info['prefix'])/'pyvenv.cfg'
    return {'descriptor_sha256':digest(path),'python_sha256':digest(Path(assets['python'])),
        'checkpoint_sha256':assets['checkpoint_sha256'],'config_sha256':assets['config_sha256'],
        'predictor_sha256':assets['predictor_sha256'],'package_sha256':code.hexdigest(),
        'pyvenv_sha256':digest(config) if config.is_file() else '',
        'official_commit':assets.get('official_commit',''),'package':str(package),'base':info['base']}


def worker(directory, assets_path):
    directory=Path(directory).resolve(); assets=read_sam2_assets(assets_path)
    manifest=json.loads((directory/"window.json").read_text(encoding="utf-8"))
    validate_prepared(manifest,directory)
    checkpoint=Path(assets["checkpoint"])
    if assets["config"] != CONFIG or digest(checkpoint) != assets["checkpoint_sha256"]:
        raise ValueError("A2_CHECKPOINT_IDENTITY_INVALID")
    telemetry=[];predictor=None
    def gate():
        row=health_guard();telemetry.append(row)
        if len(telemetry)>200: raise RuntimeError("A2_HEALTH_EVENT_BUDGET")
        return row
    gate()
    exclusivity=check_compute_exclusivity()
    import torch
    import sam2
    package=Path(sam2.__file__).parent
    if (digest(package/CONFIG)!=assets["config_sha256"]
            or digest(package/"sam2_video_predictor.py")!=assets["predictor_sha256"]):
        raise ValueError("A2_OFFICIAL_CODE_IDENTITY_INVALID")
    if not torch.cuda.is_available(): raise RuntimeError("A2_CUDA_UNAVAILABLE")
    torch.set_num_threads(2)
    total=torch.cuda.get_device_properties(0).total_memory
    if total < 16*1024**3: raise RuntimeError("A2_DEVICE_BUDGET_UNSUPPORTED")
    torch.cuda.set_per_process_memory_fraction(8*1024**3/total,0)
    torch.cuda.reset_peak_memory_stats()
    def resource():
        return {"allocated_bytes":torch.cuda.memory_allocated(),"reserved_bytes":torch.cuda.memory_reserved(),
            "peak_allocated_bytes":torch.cuda.max_memory_allocated(),"peak_reserved_bytes":torch.cuda.max_memory_reserved(),
            "host":_offline_process_resources()}
    try:
        from sam2.build_sam import build_sam2_video_predictor
        before=resource();tick=time.perf_counter()
        predictor=build_sam2_video_predictor(CONFIG,str(checkpoint),device="cuda:0",vos_optimized=False)
        torch.cuda.synchronize();load_ms=(time.perf_counter()-tick)*1000
        after_load=resource();gate()
        with torch.inference_mode(),torch.autocast("cuda",dtype=torch.bfloat16):
            result=collect_masks(predictor,manifest,directory,check=gate,synchronize=torch.cuda.synchronize,resource=resource)
        gate();validate_prepared(manifest,directory)
        result.update(model_load_ms=load_ms,resources_before_load=before,resources_after_load=after_load,
            resources_final=resource(),model_assets=assets,torch_version=torch.__version__,cuda_version=torch.version.cuda,
            model_image_size=predictor.image_size,compute_dtype="bfloat16 autocast",full_model_compile=False,
            compute_exclusivity=exclusivity)
        write_json(directory/"A2.result.json",result)
    finally:
        predictor=None
        import gc
        gc.collect();torch.cuda.empty_cache()
        write_json(directory/"health-events.json",telemetry)
        write_json(directory/"release.json",resource())


def analyse_masks(directory):
    import cv2
    import numpy as np
    from PIL import Image
    directory=Path(directory);result=json.loads((directory/"A2.result.json").read_text(encoding="utf-8"))
    previous=None;prior=None;empty_run=0
    for row in result["records"]:
        path=directory/row["mask"]
        if digest(path)!=row["mask_sha256"]: raise ValueError("A2_SAVED_MASK_CHANGED")
        mask=np.asarray(Image.open(path))>0;area=int(mask.sum());flags=[]
        count,labels,stats,centroids=cv2.connectedComponentsWithStats(mask.astype(np.uint8),connectivity=8)
        largest=int(stats[1:,cv2.CC_STAT_AREA].max()) if count>1 else 0
        row["component_count"]=count-1;row["largest_component_fraction"]=largest/area if area else None
        if area==0: flags.append("EMPTY_MASK")
        if area and largest/area<0.5: flags.append("FRAGMENTED_MASK")
        if area and empty_run:
            flags.append("MASK_RETURN_AFTER_GAP");row["preceding_empty_frames"]=empty_run
        if prior is not None and prior["mask_area_px"]:
            ratio=area/prior["mask_area_px"];row["area_ratio_previous"]=ratio
            if ratio<0.25:flags.append("AREA_COLLAPSE")
            if ratio>4:flags.append("AREA_EXPANSION")
            union=int((mask|previous).sum());row["mask_iou_previous"]=int((mask&previous).sum())/union if union else None
            a,b=row["bbox_xyxy"],prior["bbox_xyxy"]
            if a and b:
                shift=math.hypot((a[0]+a[2]-b[0]-b[2])/2,(a[1]+a[3]-b[1]-b[3])/2)
                row["bbox_center_shift_px"]=shift
                if shift>math.hypot(b[2]-b[0],b[3]-b[1])*0.5:flags.append("MASK_CENTER_JUMP")
        row["diagnostic_flags"]=flags;row["other_entity_switch"]="UNKNOWN";row["weapon_pet_or_effect_only"]="UNKNOWN"
        row["geometry_review_recommendation"]="WITHHOLD" if flags else "UNVERIFIED_CANDIDATE"
        row["scene_state_or_input_authority"]=False
        empty_run=empty_run+1 if not area else 0
        row["consecutive_empty_frames"]=empty_run
        previous=mask;prior=row
    write_json(directory/"A2.analysed.json",result)
    return result


def run_window(dataset, *, record_id, first_frame, last_frame, output, reference_baseline=None, assets_path,
        frame_budget=MAX_FRAMES,allow_unreviewed_tail=False,continue_after_empty=False, cancelled=lambda:False):
    manifest=prepare_window(dataset,record_id=record_id,first_frame=first_frame,last_frame=last_frame,
        output=output,reference_baseline=reference_baseline,frame_budget=frame_budget,
        allow_unreviewed_tail=allow_unreviewed_tail,continue_after_empty=continue_after_empty,cancelled=cancelled)
    output=Path(output).resolve();assets=json.loads(Path(assets_path).read_text(encoding='utf-8'))
    try: health_guard()
    except Exception as exc:
        write_json(output/"A2.error.json",{"phase":"pre_worker_admission","type":type(exc).__name__,"reason":str(exc)})
        raise
    if cancelled(): raise InterruptedError("VIDEO_MASK_RUN_CANCELLED")
    python=Path(assets['python']).expanduser()
    if not python.is_absolute():assets['python']=str((Path(assets_path).resolve().parent/python).resolve())
    command=[assets["python"],"-B","-m","automation_studio.gameplay_spatial_teaching","--worker",str(output),"--assets",str(assets_path)]
    environment={**os.environ,"PYTHONDONTWRITEBYTECODE":"1","PYTHONIOENCODING":"utf-8","HF_HUB_OFFLINE":"1"}
    with (output/"worker.log").open("wb") as log:
        from automation_studio.process_containment import hidden_worker_creationflags
        process=subprocess.Popen(command,cwd=Path(__file__).resolve().parents[1],env=environment,
            stdout=log,stderr=subprocess.STDOUT,creationflags=hidden_worker_creationflags())
        try:
            deadline=time.monotonic()+180
            while True:
                if cancelled(): raise InterruptedError("VIDEO_MASK_RUN_CANCELLED")
                if time.monotonic() >= deadline: raise RuntimeError("A2_WORKER_TIME_BUDGET")
                try: code=process.wait(timeout=.2);break
                except subprocess.TimeoutExpired: pass
        except BaseException:
            stop_worker(process)
            raise
    if code: raise RuntimeError(f"A2_WORKER_FAILED exit={code}; see {output/'worker.log'}")
    validate_prepared(manifest,output)
    return analyse_masks(output)


def stop_worker(process):
    if process.poll() is None:
        process.terminate()
        try: process.wait(timeout=5)
        except subprocess.TimeoutExpired: process.kill(); process.wait(timeout=5)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Bounded offline video-mask proposals; no training or live authority")
    parser.add_argument("--worker", required=True)
    parser.add_argument("--assets", required=True)
    args = parser.parse_args()
    try:
        worker(args.worker,args.assets)
    except Exception as exc:
        write_json(Path(args.worker)/"A2.error.json",{"type":type(exc).__name__,"reason":str(exc)})
        raise
