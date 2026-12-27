"""Offline, bounded A0/A1 experiment; not a product Tracker or authority.

Uses the original Replay decoder, human seed and PT1 report contracts. Never
persists proposals/reviews to Dataset, never registers a runtime backend. A1
keeps seed feature lineage and stops on loss; it cannot prove player identity.
"""
from dataclasses import dataclass
import argparse
import hashlib
import json
import math
from pathlib import Path
import time

from automation_studio.training_dataset_project import BoundingBox, TrainingDatasetProjectError
from automation_studio.track_assisted_annotation import OpenCvTemplateTracker, TrackProposal, TrackerParameters


@dataclass(frozen=True)
class FlowParameters:
    max_points: int = 80
    min_points: int = 6
    fb_error_px: float = 1.5
    min_consensus: float = 0.6
    wall_budget_s: float = 20.0
    max_pixels: int = 4096 * 2160

    def validate(self):
        if (type(self.max_points) is not int or type(self.min_points) is not int
                or not 6 <= self.min_points <= self.max_points <= 160
                or type(self.max_pixels) is not int or not 1 <= self.max_pixels <= 4096*2160
                or any(not math.isfinite(v) for v in (self.fb_error_px, self.min_consensus, self.wall_budget_s))
                or not 0 < self.fb_error_px <= 4 or not 0.5 <= self.min_consensus <= 1
                or not 0 < self.wall_budget_s <= 60):
            raise ValueError("FLOW_PARAMETERS_INVALID")
        return self


class SparseFlowCandidate:
    """Seed-only sparse LK + forward/backward and robust motion consensus.

    Optional background translation is estimated outside an expanded target.
    Local consensus is computed in that compensated coordinate system; camera
    motion alone never supplies missing foreground support. No reacquisition,
    point replenishment, identity recognition or object-specific heuristics.
    """
    backend_id = "experiment_sparse_lk_fb_background_translation_v1"

    def __init__(self, config=FlowParameters()):
        self.config = config.validate()
        self.diagnostics = []

    def _flow(self, previous, current, points):
        import cv2
        import numpy as np
        if points is None or len(points) == 0:
            return np.empty((0, 2), np.float32), np.zeros(0, bool)
        options = dict(winSize=(21, 21), maxLevel=3,
            criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 30, 0.01))
        forward, ok, _ = cv2.calcOpticalFlowPyrLK(previous, current, points, None, **options)
        if forward is None: return np.empty((0, 2), np.float32), np.zeros(len(points), bool)
        reverse, back_ok, _ = cv2.calcOpticalFlowPyrLK(current, previous, forward, None, **options)
        if reverse is None: return forward.reshape(-1, 2), np.zeros(len(points), bool)
        valid = (ok.reshape(-1).astype(bool) & back_ok.reshape(-1).astype(bool)
            & np.isfinite(forward).all(axis=(1, 2)) & np.isfinite(reverse).all(axis=(1, 2))
            & (np.linalg.norm(reverse.reshape(-1, 2)-points.reshape(-1, 2), axis=1) <= self.config.fb_error_px))
        return forward.reshape(-1, 2), valid

    def _background(self, previous, current, box):
        import cv2
        import numpy as np
        small_previous = cv2.resize(previous, None, fx=0.5, fy=0.5)
        small_current = cv2.resize(current, (small_previous.shape[1], small_previous.shape[0]))
        mask = np.full(small_previous.shape, 255, np.uint8)
        x, y, w, h = box
        x0, y0 = max(0, int((x-w/4)/2)), max(0, int((y-h/4)/2))
        x1, y1 = min(mask.shape[1], math.ceil((x+w*1.25)/2)), min(mask.shape[0], math.ceil((y+h*1.25)/2))
        mask[y0:y1, x0:x1] = 0
        points = cv2.goodFeaturesToTrack(small_previous, maxCorners=self.config.max_points,
            qualityLevel=0.02, minDistance=5, mask=mask)
        moved, valid = self._flow(small_previous, small_current, points)
        if points is None or valid.sum() < 12: return np.zeros(2), 0
        shifts = (moved[valid]-points.reshape(-1, 2)[valid])*2
        median = np.median(shifts, axis=0)
        inliers = np.linalg.norm(shifts-median, axis=1) <= 2.5
        if inliers.sum() < 12 or inliers.mean() < self.config.min_consensus: return np.zeros(2), 0
        return np.median(shifts[inliers], axis=0), int(inliers.sum())

    def propose_forward(self, *, project_root, frames, keyframe_index, keyframe_bbox, class_id,
            batch_id, parameters, frame_loader, stop_on_anomaly=True, cancelled=None):
        import cv2
        import numpy as np
        self.diagnostics = []
        params = parameters.validate()
        if not 0 <= keyframe_index < len(frames): raise ValueError("FLOW_SEED_INDEX_INVALID")
        started = time.perf_counter()
        if cancelled and cancelled(): return (), "CANCELLED", ""
        previous = frame_loader(frames[keyframe_index])
        if previous.ndim != 2 or previous.size > self.config.max_pixels: raise ValueError("FLOW_FRAME_BUDGET")
        x, y, w, h = OpenCvTemplateTracker._int_bbox(keyframe_bbox, previous.shape[1], previous.shape[0])
        original_patch = previous[y:y+h, x:x+w].copy()
        mask = np.zeros(previous.shape, np.uint8)
        # Prefer interior points; boundaries frequently contain background.
        inset = max(1, int(min(w, h)*0.1))
        mask[y+inset:y+h-inset, x+inset:x+w-inset] = 255
        points = cv2.goodFeaturesToTrack(previous, maxCorners=self.config.max_points,
            qualityLevel=0.02, minDistance=4, mask=mask)
        if points is None or len(points) < self.config.min_points:
            return (), "INSUFFICIENT_SEED_FEATURES", frames[keyframe_index].frame_id
        seed_count = len(points)
        sid = frames[keyframe_index].extras.get("capture_sequence", {}).get("sequence_id")
        proposals = []
        end = min(len(frames), keyframe_index+params.max_frames+1)
        for i in range(keyframe_index+1, end):
            frame = frames[i]
            if cancelled and cancelled(): return tuple(proposals), "CANCELLED", frame.frame_id
            if time.perf_counter()-started >= self.config.wall_budget_s:
                return tuple(proposals), "WALL_BUDGET_REACHED", frame.frame_id
            if sid and frame.extras.get("capture_sequence", {}).get("sequence_id") != sid:
                return tuple(proposals), "SEQUENCE_BOUNDARY_REACHED", frame.frame_id
            current = frame_loader(frame)
            if current.shape != previous.shape:
                return tuple(proposals), "FRAME_DIMENSIONS_CHANGED", frame.frame_id
            moved, valid = self._flow(previous, current, points)
            if valid.sum() < self.config.min_points:
                return tuple(proposals), "FOREGROUND_FEATURES_LOST", frame.frame_id
            old = points.reshape(-1, 2)[valid]; new = moved[valid]
            background, background_count = self._background(previous, current, (x, y, w, h))
            residual = new-old-background
            center = np.median(residual, axis=0)
            errors = np.linalg.norm(residual-center, axis=1)
            threshold = max(1.5, 3*float(np.median(errors)))
            keep = errors <= threshold
            consensus = float(keep.mean())
            if keep.sum() < self.config.min_points or consensus < self.config.min_consensus:
                return tuple(proposals), "FOREGROUND_MOTION_INCONSISTENT", frame.frame_id
            shift = np.median(residual[keep], axis=0)+background
            jump = float(np.linalg.norm(shift) / max(1, math.hypot(w, h)))
            if jump > params.max_center_jump_ratio:
                return tuple(proposals), "CENTER_JUMP", frame.frame_id
            nx, ny = x+float(shift[0]), y+float(shift[1])
            if nx <= 0 or ny <= 0 or nx+w >= current.shape[1] or ny+h >= current.shape[0]:
                return tuple(proposals), "TOUCHES_FRAME_EDGE", frame.frame_id
            points = new[keep].astype(np.float32).reshape(-1, 1, 2)
            span = np.ptp(points.reshape(-1, 2), axis=0)
            if span[0]*span[1] < w*h*0.025:
                return tuple(proposals), "FOREGROUND_SUPPORT_COLLAPSED", frame.frame_id
            flags = []
            bx, by = round(nx), round(ny)
            patch = current[by:by+h, bx:bx+w]
            similarity = (float(cv2.matchTemplate(patch, original_patch, cv2.TM_CCOEFF_NORMED)[0, 0])
                if patch.shape == original_patch.shape and original_patch.std() > 2 else None)
            if similarity is None or similarity < 0.4: flags.append("APPEARANCE_CHANGE_OR_DRIFT")
            if background_count == 0: flags.append("BACKGROUND_MOTION_UNPROVEN")
            elif np.linalg.norm(background) > 1 and np.linalg.norm(shift-background) < 0.5:
                flags.append("BACKGROUND_LOCK_OR_COHERENT_MOTION")
            diagnostic = {"frame_id":frame.frame_id, "retained_seed_points":len(points),
                "seed_points":seed_count, "local_consensus":consensus,
                "background_inliers":background_count, "background_shift_px":background.tolist(),
                "seed_patch_similarity":similarity, "flags":flags}
            self.diagnostics.append(diagnostic)
            proposal_id = "proposal."+hashlib.sha256(f"{batch_id}:{self.backend_id}:{frame.frame_id}".encode()).hexdigest()[:32]
            proposals.append(TrackProposal(proposal_id, frame.frame_id, i, class_id,
                BoundingBox(nx, ny, float(w), float(h)), min(1, len(points)/seed_count), "needs_review",
                anomaly_codes=tuple(flags), center_jump_ratio=jump,
                extras={"experiment_backend":self.backend_id, "score_semantics":"seed_feature_retention_not_identity_probability"}))
            previous, x, y = current, nx, ny
        return tuple(proposals), "MAX_FRAMES_REACHED" if end < len(frames) else "END_OF_SEQUENCE", ""


def _process_resources():
    import os
    from automation_studio.device_health_body import SystemDeviceTelemetryProvider
    # Reuse the current-process-only OS read, not sample(), GPU queries or a
    # monitoring loop. Missing counters remain UNKNOWN; no extra dependency.
    memory = SystemDeviceTelemetryProvider(roots=())._process_memory()
    if memory is None and os.name == "nt":
        # Existing Windows diagnostic counter has explicit HANDLE signatures;
        # read this process once, with no Resident/child/thread census or GPU.
        from tools.background_responsiveness_audit import resident_process_facts
        facts = resident_process_facts(os.getpid())
        if "working_set_bytes" in facts and "private_bytes" in facts:
            memory = (facts["working_set_bytes"], facts["private_bytes"])
    return {"rss_bytes":memory[0] if memory else None, "private_bytes":memory[1] if memory else None,
        "process_peak_rss_bytes":None, "process_cpu_s":time.process_time(), "process_threads":None,
        "scope":"boundary snapshots, not peak-memory or whole-system telemetry"}


def compare_window(dataset, *, record_id, first_frame, last_frame, output, cancelled=None):
    """Existing saved human seeds only. CLI cannot synthesize reviewed identity."""
    import cv2
    import numpy as np
    from dataclasses import asdict
    from automation_studio.replay_review_workbench import ReplayReviewSession
    from automation_studio.gameplay_strategy_teaching import teaching_records, sequence_frames, validate_teaching_reference
    from automation_studio.gameplay_spatial_teaching import (propose_spatial_keyframes, tracking_baseline_report,
        SpatialTeachingKeyframe, spatial_seed_fingerprint)
    if type(first_frame) is not int or type(last_frame) is not int or not 1 <= first_frame < last_frame <= first_frame+59:
        raise ValueError("COMPARISON_WINDOW_BUDGET: 2..60 frames, one-based recording positions")
    dataset, output = Path(dataset).resolve(), Path(output).resolve()
    if output.exists() or output.is_relative_to(dataset): raise ValueError("COMPARISON_OUTPUT_MUST_BE_NEW_OUTSIDE_DATASET")
    session = ReplayReviewSession(dataset, cache_budget_bytes=8*1024*1024)
    old_threads, old_opencl = cv2.getNumThreads(), cv2.ocl.useOpenCL()
    cv2.setNumThreads(1); cv2.ocl.setUseOpenCL(False)
    try:
        record = next((r for r in teaching_records(session.project) if r.record_id == record_id), None)
        if record is None: raise ValueError("COMPARISON_SAVED_TEACHING_REQUIRED")
        frames = sequence_frames(session.project, record.sequence_id)
        start, end = first_frame-1, last_frame-1
        if end >= len(frames): raise ValueError("COMPARISON_WINDOW_OUT_OF_RANGE")
        record_start, record_end = validate_teaching_reference(session.project, record, root=dataset)
        if not record_start <= start < end <= record_end: raise ValueError("COMPARISON_WINDOW_OUTSIDE_TEACHING")
        seeds = [s for s in record.spatial_keyframes if s.frame_id == frames[start].frame_id and s.role == "player"
            and s.origin == "manual" and s.review == "human_reviewed"]
        if len(seeds) != 1: raise ValueError("COMPARISON_EXACT_HUMAN_PLAYER_SEED_REQUIRED")
        seed = seeds[0]
        if frames[start].width*frames[start].height > FlowParameters().max_pixels: raise ValueError("COMPARISON_PIXEL_BUDGET")
        params = TrackerParameters(max_frames=end-start)
        a0 = {}; before0 = _process_resources()
        a0_deadline = time.perf_counter()+20
        if cancelled and cancelled(): raise ValueError("COMPARISON_CANCELLED_BEFORE_START")
        propose_spatial_keyframes(dataset, record, seed, max_frames=end-start, reader=session,
            diagnostics=a0, cancelled=lambda: bool(cancelled and cancelled()) or time.perf_counter() >= a0_deadline)
        report0 = tracking_baseline_report(session, a0)
        resources0 = _process_resources()
        session.close()  # same cold decoder/cache start, no A0 warm-cache advantage to A1
        subset = tuple(frames[i] for i in range(start, end+1))
        loaded, load_ms = [], 0.0
        snapshot = session.project.project_hash
        started, cpu = time.perf_counter(), time.thread_time()
        before1 = _process_resources()
        def load(frame):
            nonlocal load_ms
            tick = time.perf_counter()
            if frame.source_kind == "recorded_video":
                rgb = session.video_frame_for_id(frame.frame_id, expected_project_hash=snapshot, cancelled=cancelled)
                gray = cv2.cvtColor(np.frombuffer(rgb.rgb, np.uint8).reshape(rgb.height, rgb.width, 3), cv2.COLOR_RGB2GRAY)
            else:
                gray = cv2.imdecode(np.frombuffer(session.store.read_frame_bytes(frame.frame_id,
                    expected_project_hash=snapshot),np.uint8),cv2.IMREAD_GRAYSCALE)
            loaded.append(frame.frame_id); load_ms += (time.perf_counter()-tick)*1000
            return gray
        candidate = SparseFlowCandidate()
        raw, reason, stopped = candidate.propose_forward(project_root=dataset, frames=subset, keyframe_index=0,
            keyframe_bbox=seed.region, class_id=0, batch_id=record.record_id, parameters=params,
            frame_loader=load, cancelled=cancelled)
        keys = [SpatialTeachingKeyframe(p.frame_id, session.video_pts_for_frame(p.frame_id), seed.role, seed.shape,
            p.bbox, "tracker", "pending", seed.frame_id, p.confidence, spatial_seed_fingerprint(seed)).to_dict() for p in raw]
        elapsed = (time.perf_counter()-started)*1000
        a1 = {"project_id":session.project.project_id, "project_hash":snapshot, "record":record.to_dict(),
            "seed":seed.to_dict(), "proposals":keys, "parameters":params.to_dict(),
            "stopped_reason":reason,"stopped_frame_id":stopped,
            "frames":[{"frame_id":f.frame_id,"pts_us":session.video_pts_for_frame(f.frame_id)} for f in subset],
            "loaded_frame_ids":loaded, "performance":{"wall_ms":elapsed,"thread_cpu_ms":(time.thread_time()-cpu)*1000,
                "frame_load_convert_wall_ms":load_ms,"tracking_compute_wall_ms":max(0,elapsed-load_ms)}}
        report1 = tracking_baseline_report(session, a1)
        resources1 = _process_resources()
        output.mkdir(parents=True, exist_ok=False)
        summary = {"authority":"OFFLINE_CANDIDATE_EXPERIMENT_ONLY", "source":report0["source"],
            "window_one_based":[first_frame,last_frame], "human_seed":seed.to_dict(),
            "identity_accuracy":"UNKNOWN", "algorithms":{},
            "limits":{"decode_cache_bytes":8*1024*1024,"cv_threads":1,"gpu_models":False,
                "A1":asdict(candidate.config)},
            "limitations":["No human verdicts imported; both candidates remain UNKNOWN after seed.",
                "Survival/scores are not correctness; shape/occlusion/reacquisition are not solved.",
                "A1 uses the PT1 common report/window contract; template thresholds in parameters do not govern A1."]}
        for name, baseline, report, before, after in [("A0",a0,report0,before0,resources0),("A1",a1,report1,before1,resources1)]:
            (output/f"{name}.baseline.json").write_text(json.dumps(baseline,ensure_ascii=False,indent=2),encoding="utf-8")
            (output/f"{name}.report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
            with (output/f"{name}.frames.jsonl").open("w",encoding="utf-8") as f:
                for row in report["frames"]: f.write(json.dumps(row,ensure_ascii=False)+"\n")
            summary["algorithms"][name] = {"candidate_frames_after_seed":len(baseline["proposals"]),
                "stop":report["stop"],"reviewed_identity_frames_after_seed":0,"unknown_frames":report["metrics"]["unknown_frames"],
                "last_candidate_frame_one_based":next((i+1 for i,f in enumerate(frames)
                    if baseline["proposals"] and f.frame_id==baseline["proposals"][-1]["frame_id"]),None),
                "stop_frame_one_based":next((i+1 for i,f in enumerate(frames) if f.frame_id==baseline["stopped_frame_id"]),None),
                "performance":baseline["performance"],"resources_before":before,"resources_after":after}
        (output/"A1.flow-diagnostics.json").write_text(json.dumps(candidate.diagnostics,indent=2),encoding="utf-8")
        (output/"A1.raw-proposals.json").write_text(json.dumps([p.to_dict() for p in raw],indent=2),encoding="utf-8")
        summary["algorithms"]["A1"]["suspicious_frames"] = sum(bool(d["flags"]) for d in candidate.diagnostics)
        _contact_sheet(session, subset, a0, a1, output/"review.jpg", maximum=6)
        # Revalidate once more before publishing a usable summary.
        if session.store.load().project_hash != snapshot: raise ValueError("COMPARISON_SOURCE_CHANGED")
        (output/"summary.json").write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf-8")
        return summary
    finally:
        session.close(); cv2.setNumThreads(old_threads); cv2.ocl.setUseOpenCL(old_opencl)


def _contact_sheet(session, frames, a0, a1, path, *, maximum):
    from PIL import Image, ImageDraw
    import io
    selected = {0, len(frames)//2, len(frames)-1}
    for data in (a0,a1):
        if data["proposals"]:
            selected.add(next(i for i,f in enumerate(frames) if f.frame_id==data["proposals"][-1]["frame_id"]))
        if data["stopped_frame_id"]:
            selected.update(i for i,f in enumerate(frames) if f.frame_id==data["stopped_frame_id"])
    selected = sorted(selected)[:maximum]
    sheet = Image.new("RGB",(960,320*math.ceil(len(selected)/2)),"#202020")
    predictions = [{p["frame_id"]:p["region"] for p in data["proposals"]} for data in (a0,a1)]
    for cell,index in enumerate(selected):
        frame = frames[index]
        if frame.source_kind == "recorded_video":
            rgb=session.video_frame_for_id(frame.frame_id,expected_project_hash=session.project.project_hash)
            image=Image.frombytes("RGB",(rgb.width,rgb.height),rgb.rgb)
        else: image=Image.open(io.BytesIO(session.store.read_frame_bytes(frame.frame_id,expected_project_hash=session.project.project_hash))).convert("RGB")
        draw=ImageDraw.Draw(image)
        for positions,color in zip(predictions,("#66ff66","#ffaa33")):
            b=positions.get(frame.frame_id,a0["seed"]["region"] if index==0 else None)
            if b: draw.rectangle((b["x"],b["y"],b["x"]+b["width"],b["y"]+b["height"]),outline=color,width=3)
        image.thumbnail((480,288)); x,y=(cell%2)*480,(cell//2)*320
        sheet.paste(image,(x,y+30)); ImageDraw.Draw(sheet).text((x+5,y+5),
            f"Frame {frame.extras['capture_sequence']['sequence_index']+1} | A0 green / A1 orange | "
                + ("HUMAN SEED" if index==0 else "UNKNOWN"),fill="white")
    sheet.save(path)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset",required=True); parser.add_argument("--record-id",required=True)
    parser.add_argument("--first",required=True,type=int); parser.add_argument("--last",required=True,type=int)
    parser.add_argument("--output",required=True)
    parser.add_argument("--a2-assets",help="Opt-in isolated official SAM2 worker asset manifest; leaves A0/A1 unchanged")
    parser.add_argument("--a2-reference",help="Existing A0 baseline with identical saved source and manual seed")
    parser.add_argument("--a2-frame-budget",type=int,choices=(60,150),default=60)
    parser.add_argument("--a2-unreviewed-tail",action="store_true",help="Offline propagation beyond saved teaching range; never new reviewed truth")
    parser.add_argument("--a2-continue-empty",action="store_true",help="Keep propagating one state after an empty mask; no bbox/reseed on absent frames")
    args=parser.parse_args()
    if args.a2_assets:
        if not args.a2_reference: parser.error("--a2-reference is required with --a2-assets")
        from dev_harness.sam2_tracking_comparison import run_window
        result=run_window(args.dataset,record_id=args.record_id,first_frame=args.first,last_frame=args.last,
            output=args.output,reference_baseline=args.a2_reference,assets_path=args.a2_assets,
            frame_budget=args.a2_frame_budget,allow_unreviewed_tail=args.a2_unreviewed_tail,
            continue_after_empty=args.a2_continue_empty)
        print(json.dumps({k:result[k] for k in ("authority","frames","stop_reason","wall_ms","model_load_ms")},ensure_ascii=False))
        return
    if args.a2_reference or args.a2_frame_budget!=60 or args.a2_unreviewed_tail or args.a2_continue_empty:
        parser.error("A2 options require --a2-assets")
    summary=compare_window(args.dataset,record_id=args.record_id,first_frame=args.first,last_frame=args.last,output=args.output)
    print(json.dumps({k:summary[k] for k in ("authority","window_one_based","identity_accuracy","algorithms")},ensure_ascii=False))


if __name__=="__main__": main()
