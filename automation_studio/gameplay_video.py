from __future__ import annotations

"""Video evidence types and codecs, without capture or persistence authority.

AnnotationProjectStore owns assets; ReplayReviewSession owns the cursor. Video
positions are offline human evidence, never fresh SceneState or input facts.
"""

from collections.abc import Sequence
from collections import OrderedDict, deque
from copy import deepcopy
from dataclasses import dataclass
from bisect import bisect_left
from fractions import Fraction
import hashlib
import json
import math
import os
from pathlib import Path
import re
import threading
import time
from typing import Any

from automation_studio.training_dataset_project import FrameRecord, TrainingDatasetProjectError

VIDEO_KEY = "gameplay_video_recordings"
VIDEO_SCHEMA = "gameplay_video_recording_v1"
TIME_BASE = Fraction(1, 1_000_000)
MAX_VIDEO_FRAMES = 108_001  # one hour at the authorized maximum 30 unique FPS


def video_dependency():
    try:
        import av
        return av
    except ImportError as exc:
        raise TrainingDatasetProjectError("VIDEO_CODEC_DEPENDENCY_MISSING",
            "Install requirements_video_optional.txt in the selected Python environment") from exc


def decode_video_preview(path: Path, index: int, *, pts: int | None = None):
    """Open one standalone recording and decode only up to the requested frame."""
    av = video_dependency()
    try:
        with av.open(str(path)) as container:
            if pts is None:
                for ordinal, frame in enumerate(container.decode(video=0)):
                    if ordinal == index:
                        return frame.to_image()
            else:
                container.seek(pts, stream=container.streams.video[0], backward=True)
                for frame in container.decode(video=0):
                    if frame.pts == pts:
                        return frame.to_image()
    except av.FFmpegError as exc:
        raise TrainingDatasetProjectError("VIDEO_PREVIEW_DECODE_FAILED", str(exc)) from exc
    raise TrainingDatasetProjectError("VIDEO_PREVIEW_FRAME_NOT_FOUND", str(index))


def file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return "sha256:" + digest.hexdigest()


def media_path(root: Path, relative: str) -> Path:
    if not isinstance(relative, str) or not relative or "\\" in relative:
        raise TrainingDatasetProjectError("VIDEO_PATH_INVALID")
    path = (root / relative).resolve()
    if Path(relative).is_absolute() or path == root or not path.is_relative_to(root):
        raise TrainingDatasetProjectError("VIDEO_PATH_ESCAPES_DATASET")
    return path


def video_assets(project) -> tuple[dict[str, Any], ...]:
    assets = project.extras.get(VIDEO_KEY, [])
    fields = {"schema", "sequence_id", "width", "height", "frame_count", "duration_us",
        "media_path", "media_sha256", "index_path", "index_sha256", "source", "encoder", "stats"}
    if not isinstance(assets, list) or len(assets) > 100:
        raise TrainingDatasetProjectError("VIDEO_ASSET_COLLECTION_INVALID")
    for asset in assets:
        if (not isinstance(asset, dict) or set(asset) != fields or asset["schema"] != VIDEO_SCHEMA
                or not re.fullmatch(r"video\.[0-9a-f]{32}", str(asset["sequence_id"]))):
            raise TrainingDatasetProjectError("VIDEO_ASSET_INVALID")
        for key, maximum in (("width", 8192), ("height", 8192),
                ("frame_count", MAX_VIDEO_FRAMES), ("duration_us", 3_600_000_000)):
            if type(asset[key]) is not int or not 0 < asset[key] <= maximum:
                raise TrainingDatasetProjectError("VIDEO_ASSET_BUDGET_INVALID", key)
        for key in ("media_sha256", "index_sha256"):
            if not re.fullmatch(r"sha256:[0-9a-f]{64}", str(asset[key])):
                raise TrainingDatasetProjectError("VIDEO_HASH_INVALID")
        for key in ("media_path", "index_path"):
            media_path(Path.cwd().resolve(), asset[key])  # syntax/containment only
        if not isinstance(asset["source"], dict) or not asset["source"] or not isinstance(asset["stats"], dict):
            raise TrainingDatasetProjectError("VIDEO_SOURCE_INVALID")
        if asset["encoder"] not in {"h264_nvenc", "libx264"}:
            raise TrainingDatasetProjectError("VIDEO_CODEC_INVALID")
    if len({a["sequence_id"] for a in assets}) != len(assets):
        raise TrainingDatasetProjectError("VIDEO_ID_DUPLICATE")
    return tuple(assets)


def read_index(path: Path, *, frame_count: int, expected_sha256: str | None = None) -> list[list[Any]]:
    if not path.is_file() or path.stat().st_size > 32 * 1024 * 1024:
        raise TrainingDatasetProjectError("VIDEO_INDEX_BUDGET_OR_FILE_INVALID")
    with path.open("rb") as handle: encoded = handle.read(32 * 1024 * 1024 + 1)
    if len(encoded) > 32 * 1024 * 1024:
        raise TrainingDatasetProjectError("VIDEO_INDEX_BUDGET_OR_FILE_INVALID")
    if expected_sha256 is not None and "sha256:" + hashlib.sha256(encoded).hexdigest() != expected_sha256:
        raise TrainingDatasetProjectError("VIDEO_CONTENT_CHANGED")
    payload = json.loads(encoded.decode("utf-8"))
    if (not isinstance(payload, dict) or set(payload) != {"schema", "frames"}
            or payload["schema"] != VIDEO_SCHEMA or not isinstance(payload["frames"], list)
            or len(payload["frames"]) != frame_count or not 0 < frame_count <= MAX_VIDEO_FRAMES):
        raise TrainingDatasetProjectError("VIDEO_INDEX_INVALID")
    rows = payload["frames"]
    ids = set()
    prior_pts, prior_time, prior_sequence = -1, -math.inf, -1
    for row in rows:
        if (not isinstance(row, list) or len(row) != 4 or type(row[0]) is not int
                or not prior_pts < row[0] <= 3_600_000_000
                or type(row[1]) not in (float, int) or not math.isfinite(row[1]) or row[1] <= prior_time
                or not isinstance(row[2], str) or not row[2] or row[2] in ids
                or type(row[3]) is not int or row[3] <= prior_sequence):
            raise TrainingDatasetProjectError("VIDEO_INDEX_ORDER_OR_IDENTITY_INVALID")
        ids.add(row[2]); prior_pts, prior_time, prior_sequence = row[0], row[1], row[3]
    if rows[0][0] != 0:
        raise TrainingDatasetProjectError("VIDEO_PTS_ORIGIN_INVALID")
    for pts, timestamp, _id, _seq in rows:
        if abs(pts - round((timestamp - rows[0][1]) * 1_000_000)) > 1:
            raise TrainingDatasetProjectError("VIDEO_PTS_CAPTURE_TIME_MISMATCH")
    return rows


def validate_video(path: Path, asset: dict, rows: list) -> None:
    av = video_dependency()
    with av.open(str(path)) as container:
        if len(container.streams.video) != 1 or container.streams.video[0].codec_context.name != "h264":
            raise TrainingDatasetProjectError("VIDEO_H264_STREAM_REQUIRED")
        stream = container.streams.video[0]
        if (stream.width, stream.height) != (asset["width"], asset["height"]):
            raise TrainingDatasetProjectError("VIDEO_DIMENSIONS_MISMATCH")
        count = 0
        for packet in container.demux(stream):
            if not packet.size:
                continue
            if count >= len(rows) or packet.pts is None or abs(round(packet.pts * packet.time_base * 1_000_000) - rows[count][0]) > 2:
                raise TrainingDatasetProjectError("VIDEO_ENCODED_PTS_MISMATCH")
            count += 1
        if count != len(rows):
            raise TrainingDatasetProjectError("VIDEO_ENCODED_FRAME_COUNT_MISMATCH")
    # Decode a real frame rather than treating successful muxing as decodability.
    with av.open(str(path)) as container:
        frame = next(container.decode(video=0), None)
        if frame is None or (frame.width, frame.height) != (asset["width"], asset["height"]):
            raise TrainingDatasetProjectError("VIDEO_DECODE_FAILED")


class VideoFrames(Sequence):
    """Lazy frame addresses for teaching; no extracted images or new store."""
    def __init__(self, asset: dict):
        self.asset = asset

    def __len__(self):
        return self.asset["frame_count"]

    def frame_position(self, frame_id: str) -> int:
        prefix = self.asset["sequence_id"] + ".frame."
        suffix = frame_id.removeprefix(prefix)
        if frame_id.startswith(prefix) and suffix.isdigit() and str(int(suffix)) == suffix and int(suffix) < len(self):
            return int(suffix)
        raise TrainingDatasetProjectError("GAMEPLAY_TEACHING_FRAME_NOT_IN_RECORDING")

    def __getitem__(self, index):
        if isinstance(index, slice):
            return tuple(self[i] for i in range(*index.indices(len(self))))
        if index < 0:
            index += len(self)
        if not 0 <= index < len(self):
            raise IndexError(index)
        a = self.asset
        return FrameRecord(f"{a['sequence_id']}.frame.{index}", a["media_path"], a["width"], a["height"],
            a["media_sha256"], "recorded_video", "H.264 video",
            {"capture_sequence": {"sequence_id": a["sequence_id"], "sequence_index": index},
             "video_position": {"frame_index": index, "index_sha256": a["index_sha256"]}})


@dataclass(frozen=True)
class DecodedVideoFrame:
    index: int
    pts_us: int
    capture_frame_id: str
    publication_sequence: int
    width: int
    height: int
    rgb: bytes


class VideoReadCancelled(RuntimeError):
    pass


class VideoDecoder:
    """One bounded on-demand decoder attached to the existing Replay cursor."""
    def __init__(self, root: Path, asset: dict, *, cache_budget_bytes=128 * 1024 * 1024):
        self._lock = threading.RLock()
        self._cache = OrderedDict()
        self._cache_bytes = 0
        self._closed = False
        self._stats = dict(hits=0, misses=0, decoded_frames=0, seeks=0, rgb_conversions=0,
            evictions=0, peak_bytes=0, last_decode_ms=0.0)
        self.set_cache_budget(cache_budget_bytes)
        self.root, self.asset = root, deepcopy(asset)
        self.last_stats = {}
        self.path = media_path(root, asset["media_path"])
        index = media_path(root, asset["index_path"])
        self._media_handle = self.path.open("rb")
        try:
            # Hash and decode the same open file, rather than reopening a path
            # which could have been replaced between verification and decoding.
            self._stat = (os.fstat(self._media_handle.fileno()), index.stat())
            digest = hashlib.sha256()
            for block in iter(lambda: self._media_handle.read(1024 * 1024), b""): digest.update(block)
            if "sha256:" + digest.hexdigest() != asset["media_sha256"]:
                raise TrainingDatasetProjectError("VIDEO_CONTENT_CHANGED")
            self._media_handle.seek(0)
            self.rows = read_index(index, frame_count=asset["frame_count"], expected_sha256=asset["index_sha256"])
            self._index_path = index
            self._container = video_dependency().open(self._media_handle, format="mov")
        except Exception:
            self._media_handle.close()
            raise
        self._stream = self._container.streams.video[0]
        self._stream.codec_context.thread_count = 2
        self._iterator = iter(())
        self._last = -1
        self._pts = [row[0] for row in self.rows]
        source_hash = "sha256:" + hashlib.sha256(json.dumps({"source": asset["source"],
            "width": asset["width"], "height": asset["height"]}, sort_keys=True, separators=(",", ":"),
            allow_nan=False).encode()).hexdigest()
        self.source_identity = (str(root.resolve()), asset["sequence_id"], asset["media_sha256"], asset["index_sha256"], source_hash)

    def close(self):
        with self._lock:
            if self._closed: return
            self._closed = True
            self._cache.clear(); self._cache_bytes = 0
            try: self._container.close()
            finally: self._media_handle.close()

    def set_cache_budget(self, byte_budget):
        if type(byte_budget) is not int or not 0 <= byte_budget <= 256 * 1024 * 1024:
            raise TrainingDatasetProjectError("VIDEO_CACHE_BUDGET_INVALID")
        with self._lock:
            self.cache_budget_bytes = byte_budget
            while self._cache and self._cache_bytes > byte_budget:
                _, removed = self._cache.popitem(last=False)
                self._cache_bytes -= len(removed.rgb); self._stats["evictions"] += 1

    def stats(self):
        with self._lock:
            return dict(self._stats, bytes=self._cache_bytes, budget_bytes=self.cache_budget_bytes,
                entries=len(self._cache), source_identity=self.source_identity)

    def _validate_source(self):
        if self._closed: raise TrainingDatasetProjectError("VIDEO_DECODER_CLOSED")
        for path, old in zip((self.path, self._index_path), self._stat):
            current = path.stat()
            if (current.st_size, current.st_mtime_ns, current.st_ctime_ns, current.st_ino) != (
                    old.st_size, old.st_mtime_ns, old.st_ctime_ns, old.st_ino):
                self._cache.clear(); self._cache_bytes = 0
                raise TrainingDatasetProjectError("VIDEO_CONTENT_CHANGED")

    def validate_source_identity(self):
        # Nonblocking presentation fence; teardown/decoder lock clears cache.
        if self._closed: raise TrainingDatasetProjectError("VIDEO_DECODER_CLOSED")
        for path, old in zip((self.path, self._index_path), self._stat):
            current = path.stat()
            if (current.st_size, current.st_mtime_ns, current.st_ctime_ns, current.st_ino) != (
                    old.st_size, old.st_mtime_ns, old.st_ctime_ns, old.st_ino):
                raise TrainingDatasetProjectError("VIDEO_CONTENT_CHANGED")

    def cached(self, index):
        # Qt may check the cache without ever waiting for an in-flight seek.
        if not self._lock.acquire(blocking=False): return None
        try:
            self._validate_source()
            result = self._cache.get(index)
            if result is not None:
                self._cache.move_to_end(index); self._stats["hits"] += 1
                self.last_stats = dict(self._stats, bytes=self._cache_bytes, budget_bytes=self.cache_budget_bytes,
                    entries=len(self._cache))
            return result
        finally: self._lock.release()

    def _remember(self, index, frame):
        if (frame.width, frame.height) != (self.asset["width"], self.asset["height"]):
            raise TrainingDatasetProjectError("VIDEO_DECODE_DIMENSIONS_CHANGED")
        rgb = frame.to_ndarray(format="rgb24").tobytes()
        self._stats["rgb_conversions"] += 1
        row = self.rows[index]
        result = DecodedVideoFrame(index, row[0], row[2], row[3], frame.width, frame.height, rgb)
        if len(rgb) <= self.cache_budget_bytes:
            previous = self._cache.pop(index, None)
            if previous: self._cache_bytes -= len(previous.rgb)
            self._cache[index] = result; self._cache_bytes += len(rgb)
            while self._cache_bytes > self.cache_budget_bytes:
                _, removed = self._cache.popitem(last=False)
                self._cache_bytes -= len(removed.rgb); self._stats["evictions"] += 1
            self._stats["peak_bytes"] = max(self._stats["peak_bytes"], self._cache_bytes)
        return result

    def decode_rgb(self, index, *, cancelled=None):
        with self._lock:
            return self._decode_rgb_owned(index, cancelled=cancelled)

    def _decode_rgb_owned(self, index, *, cancelled=None):
        started = time.perf_counter()
        if type(index) is not int or not 0 <= index < len(self.rows):
            raise TrainingDatasetProjectError("VIDEO_INDEX_OUT_OF_RANGE")
        self._validate_source()
        if cancelled is not None and cancelled(): raise VideoReadCancelled()
        result = self._cache.get(index)
        if result is not None:
            self._cache.move_to_end(index); self._stats["hits"] += 1
            self._stats["last_decode_ms"] = (time.perf_counter() - started) * 1000
            return result
        self._stats["misses"] += 1
        pts = self.rows[index][0]
        if index != self._last + 1:
            self._stats["seeks"] += 1
            self._container.seek(int(Fraction(pts, 1_000_000) / self._stream.time_base),
                stream=self._stream, backward=True, any_frame=False)
            self._iterator = self._container.decode(self._stream)
        elif self._last < 0:
            self._iterator = self._container.decode(self._stream)
        frame_bytes = self.asset["width"] * self.asset["height"] * 3
        neighbors = deque(maxlen=min(3, max(1, self.cache_budget_bytes // frame_bytes)))
        for frame in self._iterator:
            self._stats["decoded_frames"] += 1
            if cancelled is not None and cancelled():
                self._last = -1
                raise VideoReadCancelled()
            actual = round(frame.pts * frame.time_base * 1_000_000)
            candidate = bisect_left(self._pts, actual - 2)
            if candidate < len(self.rows) and abs(self._pts[candidate] - actual) <= 2:
                neighbors.append((candidate, frame))
            if abs(actual - pts) <= 2:
                if (frame.width, frame.height) != (self.asset["width"], self.asset["height"]):
                    raise TrainingDatasetProjectError("VIDEO_DECODE_DIMENSIONS_CHANGED")
                self._validate_source()
                for neighbor, decoded in neighbors:
                    result = self._remember(neighbor, decoded)
                self._last = index
                self._stats["last_decode_ms"] = (time.perf_counter() - started) * 1000
                return result
            if actual > pts + 2: break
        self._last = -1
        raise TrainingDatasetProjectError("VIDEO_FRAME_NOT_DECODABLE")

    def decode(self, index: int) -> bytes:
        result = self.decode_rgb(index)
        # Compatibility for existing byte consumers; Qt/video tracking use RGB.
        from automation_studio.replay_review_workbench import _encode_rgb24_bmp
        return _encode_rgb24_bmp(result.rgb, width=result.width, height=result.height,
            stride=result.width * 3, pixel_format="RGB")
