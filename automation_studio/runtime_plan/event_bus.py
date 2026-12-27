from __future__ import annotations

from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from typing import Any
import time
import uuid

from .run_history import RunHistory

DETECTION_EVENT_SCHEMA_VERSION = "detection_event_v1"
EVENT_BUS_SCHEMA_VERSION = "event_bus_v1"
EVENT_CONSUMER_GUARD_SCHEMA_VERSION = "event_consumer_guard_v0_1"


def utc_timestamp_ms() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except Exception:
        return default


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y", "on", "hit", "matched", "success"}
    return bool(value)


def _jsonable_dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, dict) else {}


def _point_from_recognition(recognition: dict[str, Any]) -> dict[str, Any]:
    center = recognition.get("center") if isinstance(recognition.get("center"), dict) else None
    if center:
        return {"x": center.get("x"), "y": center.get("y")}
    point = recognition.get("point") if isinstance(recognition.get("point"), dict) else None
    if point:
        return {"x": point.get("x"), "y": point.get("y")}
    box = recognition.get("box") if isinstance(recognition.get("box"), dict) else None
    if box:
        return {"x": box.get("center_x"), "y": box.get("center_y")}
    return {}


def _box_from_recognition(recognition: dict[str, Any]) -> dict[str, Any]:
    box = recognition.get("box")
    return dict(box) if isinstance(box, dict) else {}


def _has_point(event: "DetectionEvent") -> bool:
    point = event.point if isinstance(event.point, dict) else {}
    return point.get("x") is not None and point.get("y") is not None


def _normalize_scope_list(scope: str | None = None, scopes: list[str] | tuple[str, ...] | set[str] | None = None) -> set[str] | None:
    """Normalize one-or-many scope filters.

    ``None`` means no scope filter.  An empty set is also treated as no filter so
    callers can build lists conditionally without accidentally rejecting every
    event.
    """
    values: list[str] = []
    if scope is not None and str(scope).strip():
        values.append(str(scope).strip())
    if scopes is not None:
        for item in scopes:
            text = str(item or "").strip()
            if text:
                values.append(text)
    normalized = {item for item in values if item}
    return normalized or None


@dataclass
class DetectionEvent:
    """Runtime-side detection event.

    V4.16.1 keeps this as a lifecycle/data contract.  ActionTarget, YOLO/OCR,
    and StateMachine consumption still stay opt-in future work.  The goal is to
    make every recognition-like result queryable and safely guardable by
    run/frame/time/source/scope metadata before consumers are allowed to use it.
    """

    event_id: str
    run_id: str
    frame_id: str
    timestamp: str
    timestamp_monotonic: float
    ttl_ms: int
    max_age_ms: int
    source: str
    source_node: str
    source_port: str = "result"
    source_type: str = "recognition"
    scope: str = "inline"
    result_type: str = ""
    matched: bool = False
    score: float = 0.0
    threshold: float = 0.0
    coordinate_space: str = "screen"
    point: dict[str, Any] = field(default_factory=dict)
    box: dict[str, Any] = field(default_factory=dict)
    payload: dict[str, Any] = field(default_factory=dict)

    def is_expired(self, *, now_monotonic: float | None = None) -> bool:
        now = time.monotonic() if now_monotonic is None else float(now_monotonic)
        age_ms = max(0.0, (now - float(self.timestamp_monotonic or now)) * 1000.0)
        ttl = int(self.ttl_ms or 0)
        max_age = int(self.max_age_ms or 0)
        if ttl > 0 and age_ms > ttl:
            return True
        if max_age > 0 and age_ms > max_age:
            return True
        return False

    def age_ms(self, *, now_monotonic: float | None = None) -> int:
        now = time.monotonic() if now_monotonic is None else float(now_monotonic)
        return int(max(0.0, (now - float(self.timestamp_monotonic or now)) * 1000.0))

    def to_dict(self, *, now_monotonic: float | None = None) -> dict[str, Any]:
        data = asdict(self)
        data["schema_version"] = DETECTION_EVENT_SCHEMA_VERSION
        data["age_ms"] = self.age_ms(now_monotonic=now_monotonic)
        data["expired"] = self.is_expired(now_monotonic=now_monotonic)
        return data


class EventBus:
    """Small in-process event bus for RuntimePlan runs.

    One bus belongs to one RuntimePlan run.  It is append-only and deterministic,
    but now has a small query/guard surface so future consumers can be built
    without falling back to scattered ``last_found`` style state.
    """

    def __init__(self, *, run_id: str = "", default_ttl_ms: int = 0, default_max_age_ms: int = 0,
                 history_limit: int | None = None) -> None:
        self.run_id = str(run_id or "")
        self.default_ttl_ms = int(default_ttl_ms or 0)
        self.default_max_age_ms = int(default_max_age_ms or 0)
        self._events = RunHistory[DetectionEvent](history_limit)
        self._sequence = 0
        self._matched_total = 0

    def publish_detection(
        self,
        recognition: dict[str, Any],
        *,
        run_id: str | None = None,
        frame_id: str = "",
        source: str = "recognition",
        source_node: str = "",
        source_port: str = "result",
        source_type: str = "recognition",
        scope: str = "inline",
        ttl_ms: int | None = None,
        max_age_ms: int | None = None,
    ) -> DetectionEvent:
        rec = dict(recognition or {})
        # Prefer recognition-origin monotonic time when it already exists; fall
        # back to publication time.  This keeps old-coordinate guards meaningful
        # once probes begin to expose their own monotonic timestamps.
        now_mono = _as_float(rec.get("timestamp_monotonic", rec.get("created_monotonic", 0.0)), 0.0) or time.monotonic()
        timestamp = str(rec.get("event_timestamp", rec.get("timestamp", rec.get("created_at", ""))) or utc_timestamp_ms())
        run = str(run_id or rec.get("run_id", self.run_id) or self.run_id or "")
        self._sequence += 1
        src_node = str(source_node or rec.get("source_node", "") or "")
        src_port = str(source_port or rec.get("source_port", "result") or "result")
        fid = str(frame_id or rec.get("frame_id", "") or f"{run or 'run'}:frame:{self._sequence}")
        metadata = rec.get("metadata") if isinstance(rec.get("metadata"), dict) else {}
        effective_scope = str(scope or "")
        if (not effective_scope or effective_scope == "inline") and (rec.get("scope") or metadata.get("scope")):
            effective_scope = str(rec.get("scope", metadata.get("scope", "inline")) or "inline")

        event = DetectionEvent(
            event_id=str(rec.get("event_id", "") or f"evt_{uuid.uuid4().hex[:12]}"),
            run_id=run,
            frame_id=fid,
            timestamp=timestamp,
            timestamp_monotonic=now_mono,
            ttl_ms=int(ttl_ms if ttl_ms is not None else rec.get("ttl_ms", metadata.get("ttl_ms", self.default_ttl_ms)) or 0),
            max_age_ms=int(max_age_ms if max_age_ms is not None else rec.get("max_age_ms", metadata.get("max_age_ms", self.default_max_age_ms)) or 0),
            source=str(source or rec.get("source", rec.get("op", "recognition")) or "recognition"),
            source_node=src_node,
            source_port=src_port,
            source_type=str(source_type or rec.get("source_type", "recognition") or "recognition"),
            scope=effective_scope or "inline",
            result_type=str(rec.get("result_type", rec.get("op", "")) or ""),
            matched=_as_bool(rec.get("matched", rec.get("hit", False))),
            score=_as_float(rec.get("score", 0.0)),
            threshold=_as_float(rec.get("threshold", rec.get("min_score", 0.0))),
            coordinate_space=str(rec.get("coordinate_space", "screen") or "screen"),
            point=_point_from_recognition(rec),
            box=_box_from_recognition(rec),
            payload=rec,
        )
        self._events.append(event)
        self._matched_total += int(event.matched)
        return event

    def events(self, *, include_expired: bool = True, now_monotonic: float | None = None) -> list[DetectionEvent]:
        if include_expired:
            return list(self._events)
        now = time.monotonic() if now_monotonic is None else float(now_monotonic)
        return [event for event in self._events if not event.is_expired(now_monotonic=now)]

    def query_events(
        self,
        *,
        active_only: bool = True,
        matched: bool | None = None,
        source_node: str | None = None,
        source_type: str | None = None,
        source: str | None = None,
        scope: str | None = None,
        scopes: list[str] | tuple[str, ...] | set[str] | None = None,
        coordinate_space: str | None = None,
        run_id: str | None = None,
        min_score: float | None = None,
        max_age_ms: int | None = None,
        require_point: bool = False,
        now_monotonic: float | None = None,
    ) -> list[DetectionEvent]:
        """Return events matching deterministic consumer filters.

        The returned list preserves publish order.  Use ``latest_event`` when a
        consumer needs the newest match.
        """

        now = time.monotonic() if now_monotonic is None else float(now_monotonic)
        expected_run = str(run_id) if run_id is not None else None
        accepted_scopes = _normalize_scope_list(scope, scopes)
        result: list[DetectionEvent] = []
        for event in self._events:
            if active_only and event.is_expired(now_monotonic=now):
                continue
            if matched is not None and bool(event.matched) is not bool(matched):
                continue
            if source_node is not None and str(event.source_node) != str(source_node):
                continue
            if source_type is not None and str(event.source_type) != str(source_type):
                continue
            if source is not None and str(event.source) != str(source):
                continue
            if accepted_scopes is not None and str(event.scope) not in accepted_scopes:
                continue
            if coordinate_space is not None and str(event.coordinate_space) != str(coordinate_space):
                continue
            if expected_run is not None and str(event.run_id) != expected_run:
                continue
            if min_score is not None and float(event.score or 0.0) < float(min_score):
                continue
            if max_age_ms is not None and int(max_age_ms or 0) > 0 and event.age_ms(now_monotonic=now) > int(max_age_ms or 0):
                continue
            if require_point and not _has_point(event):
                continue
            result.append(event)
        return result

    def latest_event(self, **filters: Any) -> DetectionEvent | None:
        matches = self.query_events(**filters)
        return matches[-1] if matches else None

    def consumer_guard(
        self,
        *,
        active_only: bool = True,
        matched_only: bool = True,
        require_point: bool = True,
        run_id: str | None = None,
        source_node: str | None = None,
        source_type: str | None = None,
        source: str | None = None,
        scope: str | None = None,
        scopes: list[str] | tuple[str, ...] | set[str] | None = None,
        coordinate_space: str | None = None,
        min_score: float | None = None,
        max_age_ms: int | None = None,
        now_monotonic: float | None = None,
        max_items: int = 12,
    ) -> dict[str, Any]:
        """Return a read-only consumer guard view.

        V4.16.1 deliberately does not make ActionTarget consume EventBus by
        default.  This view tells future consumers which events would be safe and
        why other events are rejected.
        """

        now = time.monotonic() if now_monotonic is None else float(now_monotonic)
        expected_run = str(run_id if run_id is not None else self.run_id)
        accepted_scopes = _normalize_scope_list(scope, scopes)
        candidates: list[dict[str, Any]] = []
        rejections: list[dict[str, Any]] = []

        for event in self._events:
            reasons: list[str] = []
            if expected_run and str(event.run_id) != expected_run:
                reasons.append("run_id_mismatch")
            if active_only and event.is_expired(now_monotonic=now):
                reasons.append("expired")
            if matched_only and not bool(event.matched):
                reasons.append("not_matched")
            if require_point and not _has_point(event):
                reasons.append("missing_point")
            if source_node is not None and str(event.source_node) != str(source_node):
                reasons.append("source_node_mismatch")
            if source_type is not None and str(event.source_type) != str(source_type):
                reasons.append("source_type_mismatch")
            if source is not None and str(event.source) != str(source):
                reasons.append("source_mismatch")
            if accepted_scopes is not None and str(event.scope) not in accepted_scopes:
                reasons.append("scope_mismatch")
            if coordinate_space is not None and str(event.coordinate_space) != str(coordinate_space):
                reasons.append("coordinate_space_mismatch")
            if min_score is not None and float(event.score or 0.0) < float(min_score):
                reasons.append("score_below_min")
            if max_age_ms is not None and int(max_age_ms or 0) > 0 and event.age_ms(now_monotonic=now) > int(max_age_ms or 0):
                reasons.append("consumer_max_age_exceeded")

            event_dict = event.to_dict(now_monotonic=now)
            if reasons:
                rejections.append({
                    "event_id": event.event_id,
                    "source_node": event.source_node,
                    "run_id": event.run_id,
                    "age_ms": event_dict.get("age_ms", 0),
                    "reasons": reasons,
                })
            else:
                candidates.append(event_dict)

        latest = candidates[-1] if candidates else {}
        return {
            "schema_version": EVENT_CONSUMER_GUARD_SCHEMA_VERSION,
            "run_id": expected_run,
            "candidate_count": len(candidates),
            "rejected_count": len(rejections),
            "active_only": bool(active_only),
            "matched_only": bool(matched_only),
            "require_point": bool(require_point),
            "filters": {
                "source_node": source_node,
                "source_type": source_type,
                "source": source,
                "scope": scope,
                "scopes": sorted(accepted_scopes) if accepted_scopes is not None else None,
                "coordinate_space": coordinate_space,
                "min_score": min_score,
                "max_age_ms": max_age_ms,
            },
            "latest_candidate_event_id": latest.get("event_id", "") if isinstance(latest, dict) else "",
            "latest_candidate": latest,
            "candidates": candidates[-max_items:],
            "rejections": rejections[-max_items:],
        }

    def snapshot(self) -> dict[str, Any]:
        now = time.monotonic()
        items = [event.to_dict(now_monotonic=now) for event in self._events]
        active = [item for item in items if not item.get("expired")]
        matched = [item for item in items if bool(item.get("matched", False))]
        latest_event = items[-1] if items else {}
        latest_active = active[-1] if active else {}
        latest_matched = matched[-1] if matched else {}
        return {
            "schema_version": EVENT_BUS_SCHEMA_VERSION,
            "run_id": self.run_id,
            "event_count": len(items),
            "active_event_count": len(active),
            "expired_event_count": len(items) - len(active),
            "matched_event_count": len(matched),
            "default_ttl_ms": self.default_ttl_ms,
            "default_max_age_ms": self.default_max_age_ms,
            "latest_event": latest_event,
            "latest_active_event": latest_active,
            "latest_matched_event": latest_matched,
            "consumer_guard": self.consumer_guard(now_monotonic=now),
            "events": items,
            **({"history_retention": self._events.retention(), "matched_event_total": self._matched_total}
               if self._events.maxlen is not None else {}),
        }


def build_detection_events_from_recognition_results(
    recognition_results: dict[str, dict[str, Any]],
    *,
    run_id: str,
    default_ttl_ms: int = 0,
    default_max_age_ms: int = 0,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    bus = EventBus(run_id=run_id, default_ttl_ms=default_ttl_ms, default_max_age_ms=default_max_age_ms)
    for node_id, recognition in recognition_results.items():
        if not isinstance(recognition, dict):
            continue
        source_node = str(recognition.get("source_node", "") or node_id)
        source_port = str(recognition.get("source_port", "result") or "result")
        source = str(recognition.get("op", recognition.get("result_type", "recognition")) or "recognition")
        source_type = "watcher" if str(recognition.get("result_type", "")).startswith("watcher_") else "recognition"
        bus.publish_detection(
            recognition,
            run_id=run_id,
            source=source,
            source_node=source_node,
            source_port=source_port,
            source_type=source_type,
            scope=str(recognition.get("scope", "inline") or "inline"),
        )
    snapshot = bus.snapshot()
    return list(snapshot.get("events", [])), snapshot
