"""Bounded, observation-only recognition evidence for one Runner invocation."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from math import isfinite
from typing import TYPE_CHECKING

from .diagnostics import bounded_failure_summary_text

if TYPE_CHECKING:
    from .capture_contract import FrameSnapshot

MAX_SAMPLES_PER_NODE = 3
MAX_SAMPLES_PER_RUN = 20
MAX_SNAPSHOT_EDGE = 480
MAX_SNAPSHOT_BYTES = 128 * 1024

_SAMPLE_NUMBERS = ("step_index", "score", "threshold", "baseline_avg", "margin",
                   "second_best_score", "score_margin", "ambiguous_candidate_count",
                   "probe_attempts", "wait_first_score")
_SAMPLE_TEXT = ("node_id", "node_op", "kind", "timestamp_utc", "label", "detail", "reason", "probe_outcome")

@dataclass(slots=True)
class _NodeStats:
    hit_count: int = 0
    miss_count: int = 0
    near_miss_count: int = 0
    min_score: float = float("inf")
    max_score: float = float("-inf")
    avg_score: float = 0.0
    last_score: float = 0.0
    threshold: float = 0.0
    worst_step_index: int = 0
    hit_avg: float = 0.0


def _score_number(value):
    return type(value) in (int, float) and isfinite(value)


def template_candidates_ambiguous(result):
    return (result.get("ambiguous_candidate_count", 0) > 1
            or (_score_number(result.get("score_margin")) and result["score_margin"] <= .03
                and _score_number(result.get("second_best_score"))
                and result["second_best_score"] >= result["threshold"] - .03))


def _snapshot_jpeg(frame: FrameSnapshot) -> bytes:
    from .headless_template_probe import _frame_to_bgr, _imports

    cv2, np, _ = _imports()
    if cv2 is None:
        return b""
    try:
        image, _ = _frame_to_bgr(frame, np, cv2)
        if image is None:
            return b""
        scale = MAX_SNAPSHOT_EDGE / max(frame.width, frame.height)
        if scale < 1:
            image = cv2.resize(image, (max(1, round(frame.width * scale)), max(1, round(frame.height * scale))),
                               interpolation=cv2.INTER_AREA)
        ok, encoded = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 75])
        return encoded.tobytes() if ok and encoded.nbytes <= MAX_SNAPSHOT_BYTES else b""
    except cv2.error:
        return b""


@dataclass(slots=True)
class _Sample:
    metadata: dict
    jpeg: bytes

    @property
    def rank(self):
        return self.metadata["kind"] != "miss", self.metadata["score"], self.metadata["step_index"]


class RecognitionFlightRecorder:
    def __init__(self):
        self._stats: dict[str, _NodeStats] = {}
        self._samples: list[_Sample] = []
        self.latest = {}

    def record(self, node_id, node_op, step_index, recognition, detail="", frame: FrameSnapshot | None = None):
        score = recognition.get("score")
        threshold = recognition.get("threshold")
        matched = recognition.get("matched")
        if type(matched) is not bool or not (_score_number(score) and _score_number(threshold)):
            return
        self.latest = {"node_id": node_id, "score": score, "matched": matched}
        if matched:
            self._emit_hud_hit(node_id, recognition, frame)
        stats = self._stats.get(node_id)
        if stats is None:
            stats = self._stats[node_id] = _NodeStats()
        baseline = stats.hit_avg if stats.hit_count else None
        margin = score - threshold
        edge_margin = min(0.08, max(0.0, (1.0 - threshold) * 0.4))
        near_miss = matched and (
            (threshold > 0 and score < 0.995 and round(margin, 12) <= round(edge_margin, 12))
            or (stats.hit_count >= 2 and round(baseline - score, 12) >= 0.12)
        )
        stats.hit_count += matched
        stats.miss_count += not matched
        stats.near_miss_count += near_miss
        stats.avg_score += (score - stats.avg_score) / (stats.hit_count + stats.miss_count)
        if matched:
            stats.hit_avg += (score - stats.hit_avg) / stats.hit_count
        if score < stats.min_score:
            stats.min_score = score
            stats.worst_step_index = step_index
        stats.max_score = max(score, stats.max_score)
        stats.last_score = score
        stats.threshold = threshold
        ambiguous = template_candidates_ambiguous(recognition)
        if matched and not (near_miss or ambiguous):
            return

        same_node = [index for index, sample in enumerate(self._samples) if sample.metadata["node_id"] == node_id]
        if len(same_node) == MAX_SAMPLES_PER_NODE:
            slot = max(same_node, key=lambda index: self._samples[index].rank)
        elif len(self._samples) == MAX_SAMPLES_PER_RUN:
            slot = max(range(len(self._samples)), key=lambda index: self._samples[index].rank)
        else:
            slot = len(self._samples)
        rank = matched, score, step_index
        if slot < len(self._samples) and rank >= self._samples[slot].rank:
            return
        box = recognition.get("box")
        box = {key: box[key] for key in ("x", "y", "width", "height")
               if key in box and _score_number(box[key])} if isinstance(box, dict) else {}
        wait = recognition.get("wait_attempt_summaries")
        probe_outcome = recognition.get("probe_outcome") or recognition.get("wait_outcome")
        diagnostics = {key: recognition[key] for key in ("second_best_score", "score_margin", "ambiguous_candidate_count")
                       if _score_number(recognition.get(key))}
        if probe_outcome:
            diagnostics.update(probe_outcome=probe_outcome,
                               probe_attempts=recognition.get("probe_attempts", recognition.get("wait_attempts", 1)),
                               wait_first_score=wait[0]["score"] if wait else recognition.get("wait_first_score"))
        sample = _Sample(
            {
                "node_id": node_id, "node_op": node_op,
                "kind": "miss" if not matched else "near_miss" if near_miss else "ambiguous",
                "step_index": step_index, "timestamp_utc": datetime.now(timezone.utc).isoformat(),
                "score": score, "threshold": threshold, "baseline_avg": baseline, "margin": margin,
                "label": bounded_failure_summary_text(recognition.get("label")),
                "box": box, "detail": bounded_failure_summary_text(detail),
                "reason": bounded_failure_summary_text(recognition.get("reason")),
                **diagnostics,
            },
            _snapshot_jpeg(frame) if frame is not None and frame.data else b"",
        )
        if slot == len(self._samples):
            self._samples.append(sample)
        else:
            self._samples[slot] = sample

    def _emit_hud_hit(self, node_id, recognition, frame: FrameSnapshot | None) -> None:
        from automation_studio.hud_live_activity import record_hud_recognition_hit

        screen_box = None
        box = recognition.get("box")
        if isinstance(box, dict) and all(_score_number(box.get(k)) for k in ("x", "y", "width", "height")):
            bx, by, bw, bh = int(round(box["x"])), int(round(box["y"])), int(round(box["width"])), int(round(box["height"]))
            space = str(recognition.get("coordinate_space") or (frame.coordinate_space if frame is not None else "") or "")
            if space == "screen" and bw > 0 and bh > 0:
                screen_box = (bx, by, bw, bh)
            elif space == "window_client" and frame is not None and bw > 0 and bh > 0:
                meta = frame.metadata if isinstance(frame.metadata, dict) else {}
                origin = meta.get("client_rect") or meta.get("window_client_rect") or meta.get("window_rect")
                if isinstance(origin, dict) and "left" in origin and "top" in origin:
                    screen_box = (bx + int(origin["left"]), by + int(origin["top"]), bw, bh)
                elif isinstance(origin, (list, tuple)) and len(origin) >= 2:
                    screen_box = (bx + int(origin[0]), by + int(origin[1]), bw, bh)
        label = str(recognition.get("label") or recognition.get("selected_template") or "").strip()
        record_hud_recognition_hit(
            node_id=str(node_id or ""),
            label=label,
            score=float(recognition.get("score") or 0.0),
            screen_box=screen_box,
        )

    def finish(self) -> tuple[dict, tuple[bytes, ...]]:
        samples = sorted(self._samples, key=lambda sample: sample.rank)
        health = {
            "node_stats": {
                node_id: {key: getattr(stats, key) for key in _NodeStats.__slots__ if key != "hit_avg"}
                for node_id, stats in self._stats.items()
            },
            "anomalies": [sample.metadata for sample in samples],
        }
        return health, tuple(sample.jpeg for sample in samples)


def public_recognition_health(health: dict) -> dict:
    """Small path-free projection used by MCP and copied troubleshooting context."""
    nodes = dict(health.get("node_stats", ()))
    ordered = sorted(((node_id, dict(stats)) for node_id, stats in nodes.items()), key=lambda item: (
        not (item[1]["miss_count"] or item[1]["near_miss_count"]), item[1]["min_score"], item[0],
    ))
    anomalies = []
    for raw_sample in health.get("anomalies", ())[:MAX_SAMPLES_PER_RUN]:
        sample = dict(raw_sample)
        row = {key: value for key, value in sample.items() if key in _SAMPLE_NUMBERS and _score_number(value)}
        row.update({key: bounded_failure_summary_text(sample[key]) for key in _SAMPLE_TEXT if key in sample})
        box = dict(sample.get("box", ()))
        row["box"] = {key: box[key] for key in ("x", "y", "width", "height")
                      if key in box and _score_number(box[key])}
        anomalies.append(row)
    return {
        "node_count": len(nodes),
        "node_stats": {
            bounded_failure_summary_text(node_id): {
                key: value for key, value in stats.items()
                if key in _NodeStats.__slots__ and key != "hit_avg" and _score_number(value)
            }
            for node_id, stats in ordered[:MAX_SAMPLES_PER_RUN]
        },
        "anomalies": anomalies,
    }
