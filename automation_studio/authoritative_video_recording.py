from __future__ import annotations

"""Bounded encoder consumer of Resident's single authorized shared frame plane.

These workers poll/encode existing frames, never capture or infer SceneState.
The Resident owner admits and renews demand. The existing Dataset owner alone
publishes a successful asset. Closed MP4 segments/journals survive interruption.
"""

from collections import Counter
from copy import deepcopy
from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import queue
import shutil
import tempfile
import threading
import time
import uuid

from automation_studio.authoritative_visual_live_client import (
    AuthoritativeVisualLiveClient, LIVE_CANVAS_UNCHANGED, LIVE_CANVAS_STALE_FRAME, window_target_visual_identity,
)
from automation_studio.authoritative_visual_data_plane import SharedFrameReadContention
from automation_studio.authoritative_visual_recording import (
    RecordingLocation, _source_identity, _validate_frame, inspect_recording_location,
)
from automation_studio.gameplay_video import (
    TIME_BASE, VIDEO_SCHEMA, MAX_VIDEO_FRAMES, file_hash, video_dependency, validate_video,
)
from automation_studio.training_dataset_project import AnnotationProjectStore, TrainingDatasetProjectError

VIDEO_NO_PROGRESS_TIMEOUT_S = 3.0


def _projection_lineage(projection):
    """Compare existing owner/source facts even when a read has no pixels."""
    p = dict(projection or {})
    d = dict(p.get("frame") or {})
    return {"owner": {k: p.get(k) for k in (
        "authority_epoch", "owner_kind", "owner_id", "source_session_id")},
        "source": {k: d.get(k) for k in ("source_session_id", "backend_id", "backend_generation",
            "source_generation", "device_generation", "materialization_id", "coordinate_space",
            "capture_region", "content_size", "pixel_format")}}


def video_recording_reason_message(reason):
    """Presentation only; exact terminal diagnostics remain unchanged."""
    if not reason: return ""
    if "VIDEO_CODEC_DEPENDENCY_MISSING" in reason:
        return "连续录像需要可选视频组件。可改用「逐帧录制」，或按安装说明添加视频组件。"
    for code, message in (
        ("VIDEO_NO_FRESH_PROGRESS", "连续画面超过 3 秒没有新的合格帧，录像已停止。"),
        ("VIDEO_RENEWAL_REJECTED", "连续录像授权续期失败，录像已停止。"),
        ("DATA_PLANE_SLOT_INVALID", "共享帧结构或尺寸异常，录像已停止。"),
        ("DATA_PLANE_REF", "共享帧通路或引用失效，录像已停止。"),
        ("VIDEO_TARGET_CHANGED", "当前窗口授权已变化，录像已停止。"),
        ("LIVE_CANVAS_TARGET_MISMATCH", "当前窗口授权与画面来源不符，录像已停止。"),
        ("VIDEO_SOURCE_CHANGED", "采集来源或代际已变化，录像已停止。"),
        ("CONTINUOUS_VISUAL_NO_FRESH_PROGRESS", "正式采集超过 3 秒没有可信新帧，录像已停止。"),
        ("CONTINUOUS_VISUAL_TIMESTAMP_REGRESSED", "原始采集时间发生回退，录像已安全停止。"),
        ("CONTINUOUS_VISUAL_TIMESTAMP", "采集时间来源无效或时钟事实不一致，录像已安全停止。"),
        ("CONTINUOUS_VISUAL_SOURCE_SEQUENCE", "原始来源帧序号异常，录像已安全停止。"),
        ("CONTINUOUS_VISUAL", "正式连续采集授权已过期、被撤销或不可用，录像已停止。"),
        ("VIDEO_ENCODING_OR_SAVE_FAILED", "视频编码或保存失败。"),
    ):
        if code in reason: return message + " 已关闭片段可在确认后恢复；详情见诊断。"
    return "录像已中止，已关闭片段保留供显式恢复；详情见诊断。"


@dataclass(frozen=True)
class VideoRecordingOptions:
    duration_s: int = 1800
    bitrate_mbps: int = 16
    max_bytes: int = 16 * 1024**3
    min_free_bytes: int = 1024**3
    prefer_nvenc: bool = True
    segment_s: int = 30
    queue_frames: int = 3

    def validate(self):
        for key, low, high in (("duration_s", 1, 3600), ("bitrate_mbps", 4, 40),
                ("max_bytes", 1024**2, 64 * 1024**3), ("min_free_bytes", 0, 64 * 1024**3),
                ("segment_s", 1, 60), ("queue_frames", 1, 4)):
            if type(getattr(self, key)) is not int or not low <= getattr(self, key) <= high:
                raise TrainingDatasetProjectError("VIDEO_RECORDING_BUDGET_INVALID", key)
        if type(self.prefer_nvenc) is not bool:
            raise TrainingDatasetProjectError("VIDEO_ENCODER_PREFERENCE_INVALID")


def _stream(container, codec, width, height, bitrate):
    stream = container.add_stream(codec, rate=30)  # encoder hint, not frame duplication or measured FPS
    stream.width, stream.height = width, height
    stream.pix_fmt = "yuv420p"
    stream.time_base = stream.codec_context.time_base = TIME_BASE
    stream.codec_context.max_b_frames = 0
    stream.codec_context.thread_count = 2
    stream.codec_context.gop_size = 30
    stream.bit_rate = bitrate * 1_000_000
    stream.options = ({"preset": "p4", "tune": "ll", "rc": "vbr", "cq": "19"}
        if codec == "h264_nvenc" else {"preset": "veryfast", "tune": "zerolatency", "crf": "20"})
    return stream


def _rgb_frame(payload, width, height):
    av = video_dependency()
    frame = av.VideoFrame(width, height, "rgb24")
    plane = frame.planes[0]
    stride = width * 3
    if plane.line_size == stride:
        plane.update(payload)
    else:
        padded = bytearray(plane.buffer_size)
        for row in range(height):
            padded[row * plane.line_size:row * plane.line_size + stride] = payload[row * stride:(row + 1) * stride]
        plane.update(padded)
    return frame


def choose_encoder(scratch: Path, width: int, height: int, options: VideoRecordingOptions):
    """Open, encode AND decode before requesting capture; fallback is visible."""
    if width % 2 or height % 2:
        raise TrainingDatasetProjectError("VIDEO_H264_EVEN_DIMENSIONS_REQUIRED",
            "Choose an even-sized authorized capture region; pixels are not silently resized")
    av = video_dependency()
    failures = []
    for codec in (("h264_nvenc", "libx264") if options.prefer_nvenc else ("libx264",)):
        path = scratch / "codec-probe.mp4"
        try:
            with av.open(str(path), "w", format="mp4", options={"video_track_timescale": "1000000"}) as container:
                stream = _stream(container, codec, width, height, options.bitrate_mbps)
                frame = _rgb_frame(bytes(width * height * 3), width, height)
                frame.pts, frame.time_base = 0, TIME_BASE
                for packet in stream.encode(frame): container.mux(packet)
                for packet in stream.encode(): container.mux(packet)
            with av.open(str(path)) as container:
                decoded = next(container.decode(video=0), None)
                if decoded is None or (decoded.width, decoded.height) != (width, height):
                    raise RuntimeError("probe decode failed")
            return codec, "; ".join(failures)
        except Exception as exc:
            failures.append(f"{codec} unavailable: {type(exc).__name__}: {exc}")
        finally:
            path.unlink(missing_ok=True)
    raise TrainingDatasetProjectError("VIDEO_H264_ENCODERS_UNAVAILABLE", "; ".join(failures))


class CompressedVideoWriter:
    """Segmented H.264 file writer, no acquisition/control/persistence authority."""
    def __init__(self, root: Path, *, sequence_id: str, width: int, height: int,
                 source: dict, options: VideoRecordingOptions, diagnostic_callback=None):
        options.validate()
        self.root, self.sequence_id = root, sequence_id
        self.width, self.height, self.source, self.options = width, height, source, options
        self.codec, self.fallback_reason = choose_encoder(root, width, height, options)
        self.rows = []
        self.segments = []
        self._container = self._stream = None
        self._segment_rows = []
        self._origin = self._segment_origin = None
        self._path = None
        self.encode_ms = 0.0
        self._closed_bytes = 0
        self._diagnostic_callback = diagnostic_callback
        self._segment_timings = []

    def _timing(self, operation, started, **facts):
        # Timings are presentation only; they cannot revoke capture demands.
        row = {"operation": operation, "at_monotonic": time.monotonic(),
            "elapsed_ms": (time.perf_counter() - started) * 1000, **facts}
        self._segment_timings.append(row)
        self._segment_timings = self._segment_timings[-32:]
        callback = getattr(self, "_diagnostic_callback", None)
        if callable(callback):
            try: callback(deepcopy(self._segment_timings))
            except Exception: pass  # presentation cannot change media/capture admission

    def budget(self):
        total = self._closed_bytes + sum(p.stat().st_size for p in (
            self._path, self.root / "recording.mp4", self.root / "frames.json", self.root / "recovery.json")
            if p is not None and p.is_file())
        encoded_size = self._closed_bytes + (self._path.stat().st_size
            if self._path is not None and self._path.is_file() else 0)
        # The configured disk budget includes the segmented staging, final
        # remux AND Dataset publication copy, not just the eventual video file.
        planned_peak = max(total, 3 * encoded_size)
        # Reserve a remux and Dataset transaction copy; a Save never consumes the
        # user's minimum free-space margin merely because capture has stopped.
        if planned_peak >= self.options.max_bytes:
            raise TrainingDatasetProjectError("VIDEO_DISK_BYTE_BUDGET_REACHED")
        if shutil.disk_usage(self.root).free < self.options.min_free_bytes + 2 * total + 16 * 1024**2:
            raise TrainingDatasetProjectError("VIDEO_DISK_FREE_SPACE_LOW")
        return total

    def write(self, payload: bytes, captured: float, frame_id: str, sequence: int):
        started = time.perf_counter()
        self.budget()
        if self._origin is None: self._origin = captured
        pts = round((captured - self._origin) * 1_000_000)
        if (len(self.rows) >= MAX_VIDEO_FRAMES or pts > self.options.duration_s * 1_000_000
                or self.rows and (pts <= self.rows[-1][0] or frame_id == self.rows[-1][2] or sequence <= self.rows[-1][3])):
            raise TrainingDatasetProjectError("VIDEO_FRAME_ORDER_OR_BUDGET_INVALID")
        if self._container is not None and pts - self._segment_origin >= self.options.segment_s * 1_000_000:
            self.close_segment()
        if self._container is None:
            opened_at = time.perf_counter()
            self._path = self.root / f"segment-{len(self.segments):05d}.mp4.partial"
            self._container = video_dependency().open(str(self._path), "w", format="mp4",
                options={"movflags": "frag_keyframe+empty_moov+default_base_moof", "video_track_timescale": "1000000"})
            self._stream = _stream(self._container, self.codec, self.width, self.height, self.options.bitrate_mbps)
            self._segment_origin = pts
            self._segment_rows = []
            self._timing("segment_open", opened_at, file=self._path.name)
        frame = _rgb_frame(payload, self.width, self.height)
        frame.pts, frame.time_base = pts - self._segment_origin, TIME_BASE
        for packet in self._stream.encode(frame): self._container.mux(packet)
        row = [pts, captured, frame_id, sequence]
        self.rows.append(row); self._segment_rows.append(row)
        self.encode_ms += (time.perf_counter() - started) * 1000

    def close_segment(self):
        if self._container is None: return
        started = stage = time.perf_counter()
        self._timing("segment_close_started", started, file=self._path.name)
        try:
            for packet in self._stream.encode(): self._container.mux(packet)
        finally:
            self._container.close()
            self._container = self._stream = None
        self._timing("encode_flush_and_container_close", stage)
        path = self._path.with_suffix("")
        if path.exists():
            raise TrainingDatasetProjectError("VIDEO_SEGMENT_DESTINATION_OCCUPIED")
        os.replace(self._path, path)
        stage = time.perf_counter()
        with path.open("r+b") as handle: os.fsync(handle.fileno())
        self._timing("segment_fsync", stage)
        stage = time.perf_counter()
        local_rows = [[row[0] - self._segment_origin, *row[1:]] for row in self._segment_rows]
        validate_video(path, {"width": self.width, "height": self.height}, local_rows)
        self._timing("segment_validate", stage)
        stage = time.perf_counter()
        entry = {"file": path.name, "origin_us": self._segment_origin, "frames": self._segment_rows,
            "sha256": file_hash(path)}
        self._timing("segment_hash", stage)
        self.segments.append(entry)
        self._closed_bytes += path.stat().st_size
        # Sidecars make each CLOSED segment independently recoverable even if the
        # process dies before final Save. No AnnotationProject is published here.
        journal = self.root / "recovery.json"
        temp = self.root / "recovery.json.tmp"
        stage = time.perf_counter()
        with temp.open("w", encoding="utf-8") as handle:
            json.dump({"schema": VIDEO_SCHEMA, "sequence_id": self.sequence_id,
                "source": self.source, "encoder": self.codec, "segments": self.segments}, handle, allow_nan=False)
            handle.flush(); os.fsync(handle.fileno())
        os.replace(temp, journal)
        self._timing("journal_fsync_and_commit", stage)
        self._timing("segment_close_completed", started, file=path.name, frame_count=len(local_rows))

    def finalize(self):
        self.close_segment()
        if not self.rows:
            raise TrainingDatasetProjectError("VIDEO_NO_ENCODED_FRAMES")
        self.budget()
        av = video_dependency()
        media = self.root / "recording.mp4"
        with av.open(str(media), "w", format="mp4", options={"movflags": "+faststart", "video_track_timescale": "1000000"}) as output:
            stream = None
            for segment in self.segments:
                with av.open(str(self.root / segment["file"])) as container:
                    original = container.streams.video[0]
                    if stream is None: stream = output.add_stream_from_template(original)
                    for packet in container.demux(original):
                        if not packet.size: continue
                        offset = int(segment["origin_us"] * TIME_BASE / packet.time_base)
                        packet.pts += offset; packet.dts += offset
                        packet.stream = stream
                        output.mux(packet)
                self.budget()
        with media.open("r+b") as handle: os.fsync(handle.fileno())
        index = self.root / "frames.json"
        with index.open("w", encoding="utf-8") as handle:
            json.dump({"schema": VIDEO_SCHEMA, "frames": self.rows}, handle, allow_nan=False)
            handle.flush(); os.fsync(handle.fileno())
        duration = max(1, self.rows[-1][0])
        asset = {"schema": VIDEO_SCHEMA, "sequence_id": self.sequence_id, "width": self.width,
            "height": self.height, "frame_count": len(self.rows), "duration_us": duration,
            "media_path": "recording.mp4", "media_sha256": file_hash(media), "index_path": "frames.json",
            "index_sha256": file_hash(index), "source": self.source, "encoder": self.codec,
            "stats": {"capture_timestamp_fps": ((len(self.rows) - 1) * 1_000_000 / duration if len(self.rows) > 1 else None),
                "encode_total_ms": self.encode_ms, "fallback_reason": self.fallback_reason,
                "segment_count": len(self.segments)}}
        asset["stats"]["segment_timings"] = deepcopy(self._segment_timings)
        validate_video(media, asset, self.rows)
        return media, index, asset


class AuthoritativeVideoRecording:
    def __init__(self, dataset_root, *, controller, target: dict, anchor,
                 location: RecordingLocation, options: VideoRecordingOptions | None = None):
        self.options = options or VideoRecordingOptions()
        self.options.validate()
        _validate_frame(anchor, target, 2000)
        self.store = AnnotationProjectStore(dataset_root)
        if location.root != self.store.root or location != inspect_recording_location(dataset_root):
            raise TrainingDatasetProjectError("VIDEO_RECORDING_LOCATION_CHANGED")
        if location.kind not in {"NEW", "EXISTING"}:
            raise TrainingDatasetProjectError("VIDEO_RECORDING_EXPLICIT_LOCATION_REQUIRED")
        self._location = location
        self.sequence_id = "video." + uuid.uuid4().hex
        self.controller, self.target = controller, deepcopy(target)
        self.target_identity = window_target_visual_identity(target)
        self._source = _source_identity(anchor)
        self._lineage = deepcopy(_projection_lineage(anchor.projection))
        descriptor = dict(anchor.projection or {}).get("frame", {})
        self._provenance = {"window_target": self.target, "visual_identity": list(self._source),
            "authority_epoch": anchor.authority_epoch, "capture_source": {key: descriptor.get(key)
                for key in ("source_session_id", "backend_id", "backend_generation", "source_generation",
                    "device_generation", "materialization_id", "coordinate_space", "capture_region")}}
        self._provenance = json.loads(json.dumps(self._provenance, allow_nan=False))
        self._width, self._height = anchor.width, anchor.height
        self._queue = queue.Queue(maxsize=self.options.queue_frames)
        self._lock = threading.RLock()
        self._stop = threading.Event(); self._input_done = threading.Event(); self._done = threading.Event()
        self._save = False
        self._state, self._reason = "STARTING", ""
        self._saved = None
        self._scratch = None
        self._started_at = time.monotonic()
        self._next_renewal_at = self._started_at + 60
        self._stats = {"accepted_frames": 0, "written_frames": 0, "dropped_frames": 0,
            "publication_gaps": 0, "copy_total_ms": 0., "copy_bytes": 0, "renewals": 0,
            "bytes": 0, "actual_fps": None, "codec": "", "fallback_reason": "", "poll_reasons": Counter()}
        self._stats.update(successful_reads=0, shared_slot_contentions=0, shared_slot_overwrites=0,
            shared_read_contention_counts=Counter(), queue_dropped_frames=0, discarded_on_abort_frames=0,
            no_progress_s=0., capture_owner_counter_scope="capture_session_lifetime")
        self._cpu_started = time.process_time()
        self._reader = threading.Thread(target=self._consume, name="authorized-video-frame-consumer", daemon=False)
        self._worker = threading.Thread(target=self._encode, name="authorized-video-encoder", daemon=False)
        self._worker.start()

    def snapshot(self):
        with self._lock:
            return {**self._stats, "poll_reasons": dict(self._stats["poll_reasons"]), "state": self._state,
                "shared_read_contention_counts": dict(self._stats["shared_read_contention_counts"]),
                "reason": self._reason, "reason_message": video_recording_reason_message(self._reason),
                "elapsed_s": time.monotonic() - self._started_at,
                "done": self._done.is_set(), "saved": self._saved, "sequence_id": self.sequence_id,
                "location": self._location, "recovery_directory": str(self._scratch or ""),
                "queue_depth": self._queue.qsize(), "max_queue_bytes": self.options.queue_frames * 16 * 1024**2,
                "process_cpu_s": time.process_time() - self._cpu_started,
                "cpu_scope": "shell_process_not_resident_or_gpu", "completion": self._stats.get("completion", "")}

    def offer(self, *_args, **_kwargs):
        # Gameplay's legacy discrete-frame UI callback is not a second video
        # input. This recorder consumes the formally subscribed plane itself.
        return False

    def validate_target(self, target):
        if window_target_visual_identity(target) != self.target_identity:
            self.abort("VIDEO_TARGET_CHANGED")
            return False
        return True

    def abort(self, reason):
        with self._lock:
            if self._done.is_set() or self._state in {"COMMITTING", "SAVED", "FAILED", "ABORTED"}: return
            if not self._stats.get("recorder_first_terminal"):
                self._stats["recorder_first_terminal"] = {"operation": "abort", "reason": str(reason),
                    "at_monotonic": time.monotonic()}
            self._reason, self._save, self._state = self._reason or str(reason), False, "STOPPING"
            self._stop.set()

    def stop_and_save(self, *, target):
        if not self.validate_target(target):
            raise TrainingDatasetProjectError("VIDEO_TARGET_CHANGED")
        with self._lock:
            if self._state != "RECORDING":
                raise TrainingDatasetProjectError("VIDEO_NOT_RECORDING")
            self._save, self._state = True, "SAVING"
            self._stop.set()

    def _fail(self, reason):
        with self._lock:
            if not self._stats.get("recorder_first_terminal"):
                self._stats["recorder_first_terminal"] = {"operation": "failure", "reason": reason,
                    "at_monotonic": time.monotonic()}
            self._reason = self._reason + ";" + reason if self._reason else reason
            self._save = False
            self._stop.set()

    def _wait_for_fresh_frame(self, last_progress, cause):
        # Neither an unsuccessful copy nor stale/non-continuous pixels reset
        # progress. Back off and fetch the NEXT authoritative projection.
        elapsed = time.monotonic() - last_progress
        with self._lock: self._stats["no_progress_s"] = elapsed
        if elapsed >= VIDEO_NO_PROGRESS_TIMEOUT_S:
            raise RuntimeError("VIDEO_NO_FRESH_PROGRESS:" + cause)
        self._stop.wait(.005)

    def _record_capture_diagnostics(self, snapshot):
        demand = deepcopy(snapshot.get("continuous_visual", {}))
        cause = demand.get("first_terminal_cause", {})
        if self.sequence_id not in cause.get("demands", {}):
            previous = demand.get("last_closed_session", {}).get("capture", {})
            previous_cause = previous.get("first_terminal_cause", {})
            if self.sequence_id in previous_cause.get("demands", {}):
                cause = previous_cause
        with self._lock:
            self._stats["capture_owner_snapshot"] = demand
            if self.sequence_id in cause.get("demands", {}) and not self._stats.get("capture_owner_first_terminal"):
                self._stats["capture_owner_first_terminal"] = deepcopy(cause)

    def _record_segment_timings(self, rows):
        with self._lock: self._stats["segment_timings"] = rows

    def _consume(self):
        client = AuthoritativeVisualLiveClient(self.controller, consumer_id=self.sequence_id)
        last_sequence, last_timestamp, last_id = 0, 0., ""
        last_progress = last_health = time.monotonic()
        try:
            if self._stop.is_set(): return
            capabilities = self.controller.authoritative_visual_demand_snapshot().get("continuous_visual", {})
            if capabilities.get("renewal_supported") is not True:
                raise RuntimeError("VIDEO_RESIDENT_RESTART_REQUIRED: load the VF2 Resident owner from this checkout")
            client.start(continuous_fps=30, duration_s=min(120, self.options.duration_s),
                session_duration_s=self.options.duration_s)
            with self._lock: self._state = "RECORDING" if not self._stop.is_set() else self._state
            while not self._stop.is_set():
                now = time.monotonic()
                if now - self._started_at >= self.options.duration_s:
                    with self._lock: self._save, self._state = True, "SAVING"
                    break
                if now >= self._next_renewal_at:
                    try:
                        self.controller.authoritative_visual_renew(consumer_id=self.sequence_id, duration_s=120)
                    except Exception as exc:
                        raise RuntimeError("VIDEO_RENEWAL_REJECTED:" + str(exc)) from exc
                    self._next_renewal_at = now + 60
                    with self._lock: self._stats["renewals"] += 1
                if now - last_health >= .5:
                    health_snapshot = self.controller.authoritative_visual_demand_snapshot()
                    demand = health_snapshot["continuous_visual"]
                    self._record_capture_diagnostics(health_snapshot)
                    if not demand.get("active") or self.sequence_id not in demand.get("demands", {}):
                        raise RuntimeError(demand.get("reason", "VIDEO_DEMAND_REVOKED"))
                    try:
                        facts = dict(self.controller.body_proprioception().get("capabilities", {})
                            .get("device_health", {}).get("facts", {}))
                        if not facts: facts = {"available": False, "reason": "DEVICE_HEALTH_DIAGNOSTICS_NOT_EXPOSED"}
                    except Exception as exc:
                        # Optional presentation, never an alternative to the
                        # Capture Owner's mandatory health admission guard.
                        facts = {"available": False, "reason": f"{type(exc).__name__}:{exc}"}
                    with self._lock:
                        self._stats["device_health_facts"] = facts
                        self._stats["capture_owner_counters"] = {key: demand.get(key) for key in (
                            "unique_frames", "framebus_published", "shared_published", "shared_dropped",
                            "cadence_overruns", "capture_timestamp_fps", "active_frame_leases")}
                        self._stats["scene_state_observation_count"] = health_snapshot.get("environment", {}).get("observation_count")
                    last_health = now
                target = dict(self.controller.window_target_status() or {})
                if not self.validate_target(target): break
                frame = client.poll_latest(window_target=target)
                with self._lock: self._stats["poll_reasons"][frame.reason] += 1
                if frame.projection and _projection_lineage(frame.projection) != self._lineage:
                    raise RuntimeError("VIDEO_SOURCE_CHANGED")
                if not frame.updated:
                    if frame.transient_read:
                        with self._lock:
                            self._stats["shared_slot_contentions"] += 1
                            self._stats["shared_read_contention_counts"][frame.read_contention.value] += 1
                            if frame.read_contention == SharedFrameReadContention.OVERWRITTEN:
                                self._stats["shared_slot_overwrites"] += 1
                    elif frame.reason not in (LIVE_CANVAS_UNCHANGED, LIVE_CANVAS_STALE_FRAME):
                        raise RuntimeError(frame.reason)
                    self._wait_for_fresh_frame(last_progress, frame.reason)
                    continue
                descriptor = dict(frame.projection or {}).get("frame", {})
                if (descriptor.get("continuous_visual") is not True
                        or dict(descriptor.get("metadata", {})).get("continuous_visual") is not True):
                    self._wait_for_fresh_frame(last_progress, "VIDEO_CONTINUOUS_PROVENANCE_MISSING")
                    continue
                captured = _validate_frame(frame, target, 2000)
                if _source_identity(frame) != self._source:
                    raise RuntimeError("VIDEO_SOURCE_CHANGED")
                if captured < self._started_at:
                    self._wait_for_fresh_frame(last_progress, "VIDEO_PRE_SESSION_FRAME")
                    continue
                if (captured <= last_timestamp or frame.publication_sequence <= last_sequence or frame.frame_id == last_id):
                    raise RuntimeError("VIDEO_FRAME_ORDER_INVALID")
                copied_at = time.perf_counter()
                payload = bytes(memoryview(frame.buffer)[:frame.payload_byte_size])
                with self._lock:
                    self._stats["successful_reads"] += 1
                    self._stats["copy_total_ms"] += (time.perf_counter() - copied_at) * 1000
                    self._stats["copy_bytes"] += len(payload)
                    if last_sequence: self._stats["publication_gaps"] += max(0, frame.publication_sequence - last_sequence - 1)
                try:
                    self._queue.put_nowait((payload, captured, frame.frame_id, frame.publication_sequence))
                    with self._lock: self._stats["accepted_frames"] += 1
                except queue.Full:
                    with self._lock:
                        self._stats["dropped_frames"] += 1
                        self._stats["queue_dropped_frames"] += 1
                last_timestamp, last_sequence, last_id = captured, frame.publication_sequence, frame.frame_id
                last_progress = time.monotonic()
                with self._lock: self._stats["no_progress_s"] = 0.
        except Exception as exc:
            try: self._record_capture_diagnostics(self.controller.authoritative_visual_demand_snapshot())
            except Exception as diagnostic_error:
                with self._lock: self._stats["capture_terminal_read_error"] = f"{type(diagnostic_error).__name__}:{diagnostic_error}"
            self._fail(f"VIDEO_SOURCE_STOPPED:{type(exc).__name__}:{exc}")
        finally:
            try: client.stop()
            except Exception as exc: self._fail(f"VIDEO_SUBSCRIPTION_RELEASE_FAILED:{exc}")
            try: self._record_capture_diagnostics(self.controller.authoritative_visual_demand_snapshot())
            except Exception: pass  # transport loss was already retained above
            self._input_done.set()

    def _encode(self):
        writer = None
        try:
            preflight = self.controller.authoritative_visual_demand_snapshot()
            capability = preflight.get("continuous_visual", {})
            if capability.get("renewal_supported") is not True:
                raise RuntimeError("VIDEO_RESIDENT_RESTART_REQUIRED: load the VF2 Resident owner from this checkout")
            admission = capability.get("admission", {})
            if admission.get("admitted") is not True:
                raise RuntimeError("VIDEO_ENCODER_HEALTH_REJECTED:" + str(admission.get("reason", "UNKNOWN")))
            if preflight.get("active_run_id") or preflight.get("environment", {}).get("effective_mode") != "LOW_FREQUENCY":
                raise RuntimeError("VIDEO_RESIDENT_CAPTURE_NOT_AVAILABLE")
            if not self.validate_target(self.controller.window_target_status()):
                raise RuntimeError("VIDEO_TARGET_CHANGED")
            # Same-volume staging, outside the selected Dataset. This unique
            # directory is declared recovery evidence, never an admitted asset.
            self.store.root.parent.mkdir(parents=True, exist_ok=True)
            self._scratch = Path(tempfile.mkdtemp(prefix=".koyori-video-", dir=self.store.root.parent))
            source = self._provenance
            writer = CompressedVideoWriter(self._scratch, sequence_id=self.sequence_id,
                width=self._width, height=self._height, source=source, options=self.options,
                diagnostic_callback=self._record_segment_timings)
            with self._lock:
                self._stats.update(codec=writer.codec, fallback_reason=writer.fallback_reason)
            self._reader.start()
            while not self._input_done.is_set() or not self._queue.empty():
                if self._stop.is_set() and not self._save:
                    # Revoked health/source is not permission to encode the
                    # remaining queue. Retain/close only already-encoded evidence.
                    while not self._queue.empty():
                        try: self._queue.get_nowait()
                        except queue.Empty: break
                        with self._lock:
                            self._stats["dropped_frames"] += 1
                            self._stats["discarded_on_abort_frames"] += 1
                    break
                try: sample = self._queue.get(timeout=.1)
                except queue.Empty: continue
                writer.write(*sample)
                with self._lock:
                    self._stats["written_frames"] = len(writer.rows)
                    self._stats["bytes"] = writer.budget()
                    elapsed = writer.rows[-1][0]
                    self._stats["actual_fps"] = ((len(writer.rows) - 1) * 1_000_000 / elapsed if elapsed else None)
            writer.close_segment()
            if not self._save:
                with self._lock: self._state = "ABORTED"
                return
            media, index, asset = writer.finalize()
            with self._lock: asset["stats"].update({k: dict(v) if isinstance(v, Counter) else deepcopy(v)
                for k, v in self._stats.items()})
            # Revalidate Save intent/source once more after potentially slow
            # finalization. Interrupted/changed sources cannot become success.
            target = dict(self.controller.window_target_status() or {})
            if not self.validate_target(target):
                with self._lock: self._state = "ABORTED"
                return
            with self._lock:
                if not self._save:
                    self._state = "ABORTED"
                    return
                self._state = "COMMITTING"
            new_project = ({"project_id": "annotation." + uuid.uuid4().hex,
                "display_name": self.store.root.name, "classes": []} if self._location.kind == "NEW" else None)
            asset["stats"]["completion"] = "user_stopped_or_duration_limit"
            committed = self.store.import_video_recording(media, index, asset, new_project=new_project,
                expected_revision=self._location.revision if new_project is None else None,
                expected_project_hash=self._location.project_hash if new_project is None else None)
            self._location = inspect_recording_location(self.store.root)
            with self._lock:
                from automation_studio.gameplay_video import video_assets
                self._saved = next(a for a in video_assets(committed) if a["sequence_id"] == self.sequence_id)
                self._state = "SAVED"
                self._stats["bytes"] = media.stat().st_size
                self._stats["completion"] = "user_stopped_or_duration_limit"
            # Only this worker's known files; no recursive user-directory cleanup.
            self._cleanup_saved_scratch(writer)
        except Exception as exc:
            self._fail(f"VIDEO_ENCODING_OR_SAVE_FAILED:{type(exc).__name__}:{exc}")
            with self._lock: self._state = "FAILED"
        finally:
            self._stop.set()
            if self._reader.is_alive():
                self._reader.join(timeout=5)
                if self._reader.is_alive():
                    with self._lock: self._reason += ";VIDEO_CONSUMER_CLEANUP_PENDING"
            if writer is not None:
                try: writer.close_segment()
                except Exception as exc:
                    with self._lock: self._reason += f";VIDEO_SEGMENT_CLOSE_FAILED:{exc}"
                with self._lock:
                    self._stats["recoverable_segments"] = (len(writer.segments) if self._state != "SAVED" else 0)
            if self._scratch is not None and self._scratch.is_dir() and not any(self._scratch.iterdir()):
                self._scratch.rmdir()
            if self._scratch is not None and (self._scratch / "recovery.json").is_file():
                # Persist diagnostics alongside this writer's existing recovery
                # journal. These observations grant no Save/recovery authority.
                try:
                    journal_path = self._scratch / "recovery.json"
                    journal = json.loads(journal_path.read_text(encoding="utf-8"))
                    with self._lock:
                        journal["diagnostics"] = {"reason": self._reason,
                            "recorder_first_terminal": deepcopy(self._stats.get("recorder_first_terminal", {})),
                            "capture_owner_first_terminal": deepcopy(self._stats.get("capture_owner_first_terminal", {})),
                            "capture_owner_snapshot": deepcopy(self._stats.get("capture_owner_snapshot", {})),
                            "segment_timings": deepcopy(self._stats.get("segment_timings", []))}
                    temp = self._scratch / "recovery.json.tmp"
                    with temp.open("w", encoding="utf-8") as handle:
                        json.dump(journal, handle, allow_nan=False); handle.flush(); os.fsync(handle.fileno())
                    os.replace(temp, journal_path)
                except Exception as exc:
                    with self._lock: self._stats["recovery_diagnostics_write_error"] = f"{type(exc).__name__}:{exc}"
            self._done.set()

    def recover_confirmed_segments(self):
        """Explicit OFFLINE Save of closed evidence; never restarts acquisition.

        Recovery remains a partial recording with its original failure reason.
        The same Store performs publication, CAS and media revalidation.
        """
        with self._lock:
            if not self._done.is_set() or self._state not in {"FAILED", "ABORTED"} or self._scratch is None:
                raise TrainingDatasetProjectError("VIDEO_RECOVERY_UNAVAILABLE")
            self._done.clear(); self._state = "SAVING"
            self._stop.clear()
            self._worker = threading.Thread(target=self._recover, name="authorized-video-recovery-save", daemon=False)
            self._worker.start()

    def _recover(self):
        try:
            journal_path = self._scratch / "recovery.json"
            if journal_path.stat().st_size > 32 * 1024**2:
                raise TrainingDatasetProjectError("VIDEO_RECOVERY_BUDGET_INVALID")
            journal = json.loads(journal_path.read_text(encoding="utf-8"))
            if journal.get("schema") != VIDEO_SCHEMA or journal.get("sequence_id") != self.sequence_id:
                raise TrainingDatasetProjectError("VIDEO_RECOVERY_IDENTITY_CHANGED")
            segments = journal["segments"]
            if not isinstance(segments, list) or not 1 <= len(segments) <= 3600:
                raise TrainingDatasetProjectError("VIDEO_RECOVERY_SEGMENTS_INVALID")
            writer = object.__new__(CompressedVideoWriter)
            writer.root, writer.sequence_id, writer.options = self._scratch, self.sequence_id, self.options
            writer.width, writer.height = self._width, self._height
            writer.source = self._provenance
            if journal["source"] != writer.source:
                raise TrainingDatasetProjectError("VIDEO_RECOVERY_SOURCE_CHANGED")
            writer.codec, writer.fallback_reason, writer.encode_ms = journal["encoder"], self._stats["fallback_reason"], 0
            writer._diagnostic_callback = self._record_segment_timings
            writer._segment_timings = deepcopy(journal.get("diagnostics", {}).get("segment_timings", []))
            writer._container = writer._stream = writer._path = None
            writer.segments, writer.rows, writer._closed_bytes = [], [], 0
            for ordinal, entry in enumerate(segments):
                if set(entry) != {"file", "origin_us", "frames", "sha256"} or entry["file"] != f"segment-{ordinal:05d}.mp4":
                    raise TrainingDatasetProjectError("VIDEO_RECOVERY_SEGMENT_IDENTITY_INVALID")
                path = self._scratch / entry["file"]
                if file_hash(path) != entry["sha256"]:
                    raise TrainingDatasetProjectError("VIDEO_RECOVERY_SEGMENT_CHANGED")
                validate_video(path, {"width": writer.width, "height": writer.height},
                    [[r[0] - entry["origin_us"], *r[1:]] for r in entry["frames"]])
                writer.segments.append(entry); writer.rows.extend(entry["frames"])
                writer._closed_bytes += path.stat().st_size
            if not writer.rows or len(writer.rows) > MAX_VIDEO_FRAMES:
                raise TrainingDatasetProjectError("VIDEO_RECOVERY_FRAME_BUDGET_INVALID")
            media, index, asset = writer.finalize()
            from automation_studio.gameplay_video import read_index
            read_index(index, frame_count=asset["frame_count"])
            asset["stats"].update(completion="recovered_partial", interruption_reason=self._reason)
            asset["stats"]["capture_owner_first_terminal"] = deepcopy(
                journal.get("diagnostics", {}).get("capture_owner_first_terminal", {}))
            with self._lock:
                if self._stop.is_set():
                    self._state = "ABORTED"
                    return
                self._state = "COMMITTING"
            new = ({"project_id": "annotation." + uuid.uuid4().hex, "display_name": self.store.root.name, "classes": []}
                if self._location.kind == "NEW" else None)
            committed = self.store.import_video_recording(media, index, asset, new_project=new,
                expected_revision=self._location.revision if new is None else None,
                expected_project_hash=self._location.project_hash if new is None else None)
            self._location = inspect_recording_location(self.store.root)
            with self._lock:
                from automation_studio.gameplay_video import video_assets
                self._saved = next(a for a in video_assets(committed) if a["sequence_id"] == self.sequence_id)
                self._state = "SAVED"
                self._stats["completion"] = "recovered_partial"
                self._stats.update(written_frames=asset["frame_count"], bytes=media.stat().st_size,
                    actual_fps=asset["stats"]["capture_timestamp_fps"])
            self._cleanup_saved_scratch(writer)
        except Exception as exc:
            with self._lock: self._state, self._reason = "FAILED", self._reason + f";VIDEO_RECOVERY_SAVE_FAILED:{exc}"
        finally: self._done.set()

    def _cleanup_saved_scratch(self, writer):
        # Even a private staging directory can contain an unrelated file added
        # by the user. Remove only names this writer actually owns.
        names = {"recording.mp4", "frames.json", "recovery.json", "recovery.json.tmp", "codec-probe.mp4"}
        names.update(segment["file"] for segment in writer.segments)
        if writer._path is not None: names.add(writer._path.name)
        for name in names:
            try: (self._scratch / name).unlink(missing_ok=True)
            except OSError as exc: self._reason += f";VIDEO_TEMP_CLEANUP_PENDING:{exc}"
        try: self._scratch.rmdir()
        except OSError: pass  # retain unrelated user files; the durable Save remains true
