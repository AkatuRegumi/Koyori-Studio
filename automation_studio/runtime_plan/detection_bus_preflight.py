from __future__ import annotations

import heapq
import json
import time
import uuid
from contextlib import contextmanager
from functools import wraps
from threading import RLock
from collections import deque
from copy import deepcopy
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DETECTION_BUS_PREFLIGHT_SCHEMA = "detection_bus_event_envelope_ttl_source_ack_preflight_report_v0_1"
DETECTION_BUS_ENVELOPE_SCHEMA = "detection_bus_event_envelope_v0_1"
DETECTION_BUS_CONTRACT = "detection_bus_event_envelope_ttl_source_ack_contract_v0_1"
DETECTION_BUS_CLAIM_CONTRACT = "detection_bus_single_claim_ack_no_duplicate_consumption_v0_1"
DETECTION_BUS_CLAIM_LEASE_CONTRACT = "detection_bus_claim_lease_release_abandon_contract_v0_1"
DETECTION_BUS_JSON = "detection_bus_preflight.json"
DETECTION_BUS_TXT = "detection_bus_preflight.txt"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


@dataclass(frozen=True)
class DetectionBusEnvelope:
    event_id: str
    run_id: str
    frame_id: str
    source: str
    source_node: str
    source_op: str
    source_port: str
    source_type: str
    scope: str
    state: str
    timestamp_utc: str
    timestamp_monotonic: float
    ttl_ms: int
    expires_at_monotonic: float
    coordinate_space: str = "screen"
    payload: dict[str, Any] = field(default_factory=dict)
    target_provenance: dict[str, Any] = field(default_factory=dict)
    observation_id: str = ""

    def age_ms(self, now_monotonic: float) -> int:
        return int(max(0.0, (float(now_monotonic) - float(self.timestamp_monotonic)) * 1000.0))

    def is_expired(self, now_monotonic: float) -> bool:
        return float(now_monotonic) > float(self.expires_at_monotonic)

    def to_dict(self, now_monotonic: float) -> dict[str, Any]:
        data: dict[str, Any] = {
            "event_id": self.event_id,
            "run_id": self.run_id,
            "frame_id": self.frame_id,
            "source": self.source,
            "source_node": self.source_node,
            "source_op": self.source_op,
            "source_port": self.source_port,
            "source_type": self.source_type,
            "scope": self.scope,
            "state": self.state,
            "timestamp_utc": self.timestamp_utc,
            "timestamp_monotonic": self.timestamp_monotonic,
            "ttl_ms": self.ttl_ms,
            "expires_at_monotonic": self.expires_at_monotonic,
            "coordinate_space": self.coordinate_space,
            "payload": dict(self.payload),
            "target_provenance": dict(self.target_provenance),
            "schema_version": DETECTION_BUS_ENVELOPE_SCHEMA,
            "age_ms": self.age_ms(now_monotonic),
            "expired": self.is_expired(now_monotonic),
        }
        if self.observation_id:
            data["observation_id"] = self.observation_id
        return data


def _serialized(method):
    @wraps(method)
    def call(self, *args, **kwargs):
        with self._publication_lock:
            return method(self, *args, **kwargs)
    return call


class DetectionBusPrototype:
    """Detection envelope/TTL/claim Owner used by canonical perception."""

    def __init__(
        self,
        *,
        run_id: str,
        default_ttl_ms: int = 1000,
        default_claim_lease_ms: int = 250,
        expired_retention_ms: int = 5000,
        diagnostic_history_limit: int = 256,
    ) -> None:
        self.run_id = str(run_id or "")
        self.default_ttl_ms = int(default_ttl_ms or 0)
        self.default_claim_lease_ms = int(default_claim_lease_ms or 0)
        self.expired_retention_ms = max(0, int(expired_retention_ms or 0))
        self.diagnostic_history_limit = max(0, int(diagnostic_history_limit or 0))
        self._events: dict[str, DetectionBusEnvelope] = {}
        self._order: deque[str] = deque()
        self._frame_event_ids: dict[str, list[str]] = {}
        self._observation_event_ids: dict[str, list[str]] = {}
        self._retirement_heap: list[tuple[float, int, str]] = []
        self._publish_sequence = 0
        self._seen_event_ids: set[str] = set()
        self._claims: dict[str, dict[str, Any]] = {}
        self._acks: dict[str, dict[str, Any]] = {}
        self._claim_releases: list[dict[str, Any]] = []
        self._rejections: list[dict[str, Any]] = []
        self._published_event_count = 0
        self._retired_event_count = 0
        self._retired_expired_event_count = 0
        self._acked_event_count = 0
        self._claim_release_count = 0
        self._rejection_count = 0
        self._publication_lock = RLock()
        self._transaction_event_ids: list[str] | None = None

    @contextmanager
    def publication_transaction(self):
        """Hide one cycle until final admission and SceneState commit succeed.

        The existing resolver can claim/ack reentrantly on the producer thread.
        Other publishers and consumers cannot see intermediate evidence. Failure
        restores the Bus before releasing readers. Inference stays outside.
        """
        with self._publication_lock:
            if self._transaction_event_ids is not None:
                raise RuntimeError("DETECTION_BUS_NESTED_PUBLICATION_TRANSACTION")
            # Immutable envelopes/public views are copies. Avoid cloning their
            # payloads and the run-long duplicate-ID set on every frame.
            saved = {"_events": self._events.copy(), "_order": self._order.copy(),
                "_frame_event_ids": {k: list(v) for k, v in self._frame_event_ids.items()},
                "_observation_event_ids": {k: list(v) for k, v in self._observation_event_ids.items()},
                "_retirement_heap": self._retirement_heap.copy()}
            for name in ("_publish_sequence", "_claims", "_acks", "_claim_releases",
                    "_rejections", "_published_event_count", "_retired_event_count",
                    "_retired_expired_event_count", "_acked_event_count",
                    "_claim_release_count", "_rejection_count"):
                saved[name] = deepcopy(getattr(self, name))
            self._transaction_event_ids = []
            try:
                yield
            except BaseException:
                self._seen_event_ids.difference_update(self._transaction_event_ids)
                for name, value in saved.items():
                    setattr(self, name, value)
                raise
            finally:
                self._transaction_event_ids = None

    @staticmethod
    def _reject(operation: str, reason: str, *, event_id: str = "", consumer_id: str = "") -> dict[str, Any]:
        return {
            "ok": False,
            "operation": operation,
            "reason": reason,
            "event_id": str(event_id or ""),
            "consumer_id": str(consumer_id or ""),
        }

    def _append_bounded_history(self, target: list[dict[str, Any]], item: dict[str, Any]) -> None:
        if self.diagnostic_history_limit <= 0:
            return
        target.append(deepcopy(item))
        overflow = len(target) - self.diagnostic_history_limit
        if overflow > 0:
            del target[:overflow]

    def _record_rejection(self, result: dict[str, Any]) -> dict[str, Any]:
        self._rejection_count += 1
        self._append_bounded_history(self._rejections, result)
        return result

    def _retire_event(self, event_id: str, *, now_monotonic: float) -> bool:
        eid = str(event_id or "")
        event = self._events.pop(eid, None)
        if event is None:
            return False
        self._claims.pop(eid, None)
        self._acks.pop(eid, None)
        frame_ids = self._frame_event_ids.get(event.frame_id)
        if frame_ids is not None:
            self._frame_event_ids[event.frame_id] = [item for item in frame_ids if item != eid]
            if not self._frame_event_ids[event.frame_id]:
                self._frame_event_ids.pop(event.frame_id, None)
        if event.observation_id:
            obs_ids = self._observation_event_ids.get(event.observation_id)
            if obs_ids is not None:
                self._observation_event_ids[event.observation_id] = [item for item in obs_ids if item != eid]
                if not self._observation_event_ids[event.observation_id]:
                    self._observation_event_ids.pop(event.observation_id, None)
        self._retired_event_count += 1
        if event.is_expired(now_monotonic):
            self._retired_expired_event_count += 1
        return True

    def _retire_expired_events(self, now_monotonic: float) -> None:
        now = float(now_monotonic)
        self._expire_claim_leases(now)
        retired_any = False
        while self._retirement_heap and float(self._retirement_heap[0][0]) <= now:
            retire_at, sequence, eid = heapq.heappop(self._retirement_heap)
            event = self._events.get(eid)
            if event is None:
                continue
            if eid in self._claims:
                heapq.heappush(self._retirement_heap, (max(float(retire_at), now + 0.05), int(sequence), eid))
                continue
            expected_retire_at = float(event.expires_at_monotonic) + (self.expired_retention_ms / 1000.0)
            if now < expected_retire_at:
                heapq.heappush(self._retirement_heap, (expected_retire_at, int(sequence), eid))
                continue
            retired_any = self._retire_event(eid, now_monotonic=now) or retired_any
        if retired_any:
            self._order = deque(eid for eid in self._order if eid in self._events)

    @_serialized
    def publish(
        self,
        *,
        event_id: str = "",
        run_id: str | None = None,
        frame_id: str,
        source: str,
        source_node: str,
        source_op: str,
        source_port: str = "result",
        source_type: str = "watcher",
        scope: str = "inline",
        state: str = "default",
        ttl_ms: int | None = None,
        timestamp_monotonic: float | None = None,
        timestamp_utc: str = "",
        coordinate_space: str = "screen",
        payload: dict[str, Any] | None = None,
        target_provenance: dict[str, Any] | None = None,
        observation_id: str = "",
    ) -> dict[str, Any]:
        operation = "publish"
        event_run_id = str(run_id if run_id is not None else self.run_id)
        eid = str(event_id or f"dbus_{uuid.uuid4().hex[:12]}")
        fid = str(frame_id or "")
        src = str(source or "")
        src_node = str(source_node or "")
        src_op = str(source_op or "")
        effective_ttl = int(self.default_ttl_ms if ttl_ms is None else ttl_ms)
        now = time.monotonic() if timestamp_monotonic is None else float(timestamp_monotonic)

        checks = (
            (bool(self.run_id), "bus_run_id_missing"),
            (bool(event_run_id), "event_run_id_missing"),
            (event_run_id == self.run_id, "run_id_mismatch"),
            (bool(fid or observation_id), "frame_or_observation_id_missing"),
            (bool(src), "source_missing"),
            (bool(src_node), "source_node_missing"),
            (bool(src_op), "source_op_missing"),
            (effective_ttl > 0, "ttl_invalid"),
            (eid not in self._seen_event_ids, "duplicate_event_id"),
        )
        for passed, reason in checks:
            if not passed:
                return self._record_rejection(self._reject(operation, reason, event_id=eid))

        self._retire_expired_events(now)
        envelope = DetectionBusEnvelope(
            event_id=eid,
            run_id=event_run_id,
            frame_id=fid,
            observation_id=str(observation_id),
            source=src,
            source_node=src_node,
            source_op=src_op,
            source_port=str(source_port or "result"),
            source_type=str(source_type or "watcher"),
            scope=str(scope or "inline"),
            state=str(state or "default"),
            timestamp_utc=str(timestamp_utc or _utc_now()),
            timestamp_monotonic=now,
            ttl_ms=effective_ttl,
            expires_at_monotonic=now + (effective_ttl / 1000.0),
            coordinate_space=str(coordinate_space or "screen"),
            payload=deepcopy(payload or {}),
            target_provenance=deepcopy(target_provenance or {}),
        )
        self._events[eid] = envelope
        self._order.append(eid)
        self._frame_event_ids.setdefault(envelope.frame_id, []).append(eid)
        if envelope.observation_id:
            self._observation_event_ids.setdefault(envelope.observation_id, []).append(eid)
        self._seen_event_ids.add(eid)
        if self._transaction_event_ids is not None:
            self._transaction_event_ids.append(eid)
        self._publish_sequence += 1
        self._published_event_count += 1
        heapq.heappush(
            self._retirement_heap,
            (
                float(envelope.expires_at_monotonic) + (self.expired_retention_ms / 1000.0),
                self._publish_sequence,
                eid,
            ),
        )
        return {
            "ok": True,
            "operation": operation,
            "reason": "published",
            "event_id": eid,
            "envelope": envelope.to_dict(now),
        }

    def _release_active_claim(
        self,
        event_id: str,
        *,
        now_monotonic: float,
        reason: str,
        disposition: str,
    ) -> dict[str, Any]:
        eid = str(event_id or "")
        claim = self._claims.pop(eid, None)
        if claim is None:
            return {}
        release = {
            "schema_version": "detection_bus_claim_release_v0_1",
            "release_id": f"release_{uuid.uuid4().hex[:12]}",
            "claim_id": str(claim.get("claim_id", "")),
            "event_id": eid,
            "consumer_id": str(claim.get("consumer_id", "")),
            "run_id": str(claim.get("run_id", "")),
            "scope": str(claim.get("scope", "")),
            "reason": str(reason or "released"),
            "disposition": str(disposition or "released"),
            "released_monotonic": float(now_monotonic),
        }
        self._claim_release_count += 1
        self._append_bounded_history(self._claim_releases, release)
        return release

    def _expire_claim_leases(self, now_monotonic: float) -> None:
        expired: list[str] = []
        for eid, claim in self._claims.items():
            lease_expires = float(claim.get("lease_expires_at_monotonic", 0.0) or 0.0)
            if lease_expires > 0.0 and float(now_monotonic) > lease_expires:
                expired.append(eid)
        for eid in expired:
            self._release_active_claim(
                eid,
                now_monotonic=float(now_monotonic),
                reason="claim_lease_expired",
                disposition="expired",
            )

    @_serialized
    def query(
        self,
        *,
        run_id: str,
        scope: str | None = None,
        state: str | None = None,
        source: str | None = None,
        source_node: str | None = None,
        source_op: str | None = None,
        source_type: str | None = None,
        frame_id: str | None = None,
        observation_id: str | None = None,
        matched: bool | None = None,
        min_score: float | None = None,
        require_point: bool = False,
        active_only: bool = True,
        unclaimed_only: bool = False,
        now_monotonic: float | None = None,
    ) -> dict[str, Any]:
        now = time.monotonic() if now_monotonic is None else float(now_monotonic)
        self._expire_claim_leases(now)
        expected_run = str(run_id or "")
        accepted: list[dict[str, Any]] = []
        rejected: list[dict[str, Any]] = []
        frame_index_used = frame_id is not None
        observation_index_used = not frame_index_used and observation_id is not None
        if frame_index_used:
            candidate_event_ids = list(self._frame_event_ids.get(str(frame_id), []))
        elif observation_index_used:
            candidate_event_ids = list(self._observation_event_ids.get(str(observation_id), []))
        else:
            candidate_event_ids = list(self._order)
        scanned_event_count = 0
        for eid in candidate_event_ids:
            event = self._events.get(eid)
            if event is None:
                continue
            scanned_event_count += 1
            reasons: list[str] = []
            if observation_id is not None and event.observation_id != observation_id:
                reasons.append("observation_id_mismatch")
            if event.run_id != expected_run:
                reasons.append("run_id_mismatch")
            if active_only and event.is_expired(now):
                reasons.append("event_expired")
            if scope is not None and event.scope != str(scope):
                reasons.append("scope_mismatch")
            if state is not None and event.state != str(state):
                reasons.append("state_mismatch")
            if source is not None and event.source != str(source):
                reasons.append("source_mismatch")
            if source_node is not None and event.source_node != str(source_node):
                reasons.append("source_node_mismatch")
            if source_op is not None and event.source_op != str(source_op):
                reasons.append("source_op_mismatch")
            if source_type is not None and event.source_type != str(source_type):
                reasons.append("source_type_mismatch")
            if frame_id is not None and event.frame_id != str(frame_id):
                reasons.append("frame_id_mismatch")
            payload = event.payload if isinstance(event.payload, dict) else {}
            if matched is not None and bool(payload.get("matched", False)) is not bool(matched):
                reasons.append("matched_mismatch")
            if min_score is not None and float(payload.get("score", 0.0) or 0.0) < float(min_score):
                reasons.append("score_below_min")
            point = payload.get("point") if isinstance(payload.get("point"), dict) else {}
            if require_point and (point.get("x") is None or point.get("y") is None):
                reasons.append("point_missing")
            if unclaimed_only and eid in self._claims:
                reasons.append("event_already_claimed")
            if reasons:
                rejected.append({"event_id": eid, "reasons": reasons})
            else:
                accepted.append(event.to_dict(now))
        return {
            "ok": True,
            "operation": "query",
            "run_id": expected_run,
            "candidate_count": len(accepted),
            "rejected_count": len(rejected),
            "latest_candidate_event_id": accepted[-1]["event_id"] if accepted else "",
            "candidates": accepted,
            "rejections": rejected,
            "frame_index_used": frame_index_used,
            "scanned_event_count": scanned_event_count,
            "retained_event_count": len(self._events),
        }

    @_serialized
    def claim(
        self,
        event_id: str,
        *,
        consumer_id: str,
        run_id: str,
        scope: str,
        now_monotonic: float | None = None,
        lease_ms: int | None = None,
    ) -> dict[str, Any]:
        operation = "claim"
        eid = str(event_id or "")
        consumer = str(consumer_id or "")
        now = time.monotonic() if now_monotonic is None else float(now_monotonic)
        self._expire_claim_leases(now)
        event = self._events.get(eid)
        if event is None:
            return self._record_rejection(self._reject(operation, "event_not_found", event_id=eid, consumer_id=consumer))
        if str(run_id or "") != event.run_id:
            return self._record_rejection(self._reject(operation, "run_id_mismatch", event_id=eid, consumer_id=consumer))
        if event.is_expired(now):
            return self._record_rejection(self._reject(operation, "event_expired", event_id=eid, consumer_id=consumer))
        if str(scope or "") != event.scope:
            return self._record_rejection(self._reject(operation, "scope_mismatch", event_id=eid, consumer_id=consumer))
        if not consumer:
            return self._record_rejection(self._reject(operation, "consumer_id_missing", event_id=eid, consumer_id=consumer))
        if eid in self._acks:
            return self._record_rejection(self._reject(operation, "event_already_acked", event_id=eid, consumer_id=consumer))
        if eid in self._claims:
            return self._record_rejection(self._reject(operation, "event_already_claimed", event_id=eid, consumer_id=consumer))

        claim_id = f"claim_{uuid.uuid4().hex[:12]}"
        requested_lease_ms = self.default_claim_lease_ms if lease_ms is None else int(lease_ms or 0)
        remaining_event_ms = max(1, int((float(event.expires_at_monotonic) - now) * 1000.0))
        effective_lease_ms = max(1, min(requested_lease_ms if requested_lease_ms > 0 else remaining_event_ms, remaining_event_ms))
        claim = {
            "schema_version": "detection_bus_claim_v0_2",
            "lease_contract": DETECTION_BUS_CLAIM_LEASE_CONTRACT,
            "claim_id": claim_id,
            "event_id": eid,
            "consumer_id": consumer,
            "run_id": event.run_id,
            "scope": event.scope,
            "claimed_monotonic": now,
            "lease_ms": effective_lease_ms,
            "lease_expires_at_monotonic": now + (effective_lease_ms / 1000.0),
        }
        self._claims[eid] = claim
        return {"ok": True, "operation": operation, "reason": "claimed", **deepcopy(claim)}

    @_serialized
    def ack(
        self,
        event_id: str,
        *,
        claim_id: str,
        consumer_id: str,
        run_id: str,
        now_monotonic: float | None = None,
        status: str = "consumed",
    ) -> dict[str, Any]:
        operation = "ack"
        eid = str(event_id or "")
        consumer = str(consumer_id or "")
        now = time.monotonic() if now_monotonic is None else float(now_monotonic)
        event = self._events.get(eid)
        if event is None:
            return self._record_rejection(self._reject(operation, "event_not_found", event_id=eid, consumer_id=consumer))
        if str(run_id or "") != event.run_id:
            return self._record_rejection(self._reject(operation, "run_id_mismatch", event_id=eid, consumer_id=consumer))
        if eid in self._acks:
            return self._record_rejection(self._reject(operation, "event_already_acked", event_id=eid, consumer_id=consumer))
        if event.is_expired(now):
            return self._record_rejection(self._reject(operation, "event_expired_before_ack", event_id=eid, consumer_id=consumer))
        self._expire_claim_leases(now)
        claim = self._claims.get(eid)
        if claim is None:
            return self._record_rejection(self._reject(operation, "event_not_claimed", event_id=eid, consumer_id=consumer))
        if str(claim_id or "") != str(claim.get("claim_id", "")):
            return self._record_rejection(self._reject(operation, "claim_id_mismatch", event_id=eid, consumer_id=consumer))
        if consumer != str(claim.get("consumer_id", "")):
            return self._record_rejection(self._reject(operation, "consumer_id_mismatch", event_id=eid, consumer_id=consumer))
        ack = {
            "schema_version": "detection_bus_ack_v0_1",
            "ack_id": f"ack_{uuid.uuid4().hex[:12]}",
            "claim_id": str(claim_id),
            "event_id": eid,
            "consumer_id": consumer,
            "run_id": event.run_id,
            "status": str(status or "consumed"),
            "acked_monotonic": now,
        }
        self._acks[eid] = ack
        self._acked_event_count += 1
        return {"ok": True, "operation": operation, "reason": "acked", **deepcopy(ack)}

    @_serialized
    def release(
        self,
        event_id: str,
        *,
        claim_id: str,
        consumer_id: str,
        run_id: str,
        now_monotonic: float | None = None,
        reason: str = "consumer_released",
        disposition: str = "released",
    ) -> dict[str, Any]:
        operation = "release"
        eid = str(event_id or "")
        consumer = str(consumer_id or "")
        now = time.monotonic() if now_monotonic is None else float(now_monotonic)
        self._expire_claim_leases(now)
        event = self._events.get(eid)
        if event is None:
            return self._record_rejection(self._reject(operation, "event_not_found", event_id=eid, consumer_id=consumer))
        if str(run_id or "") != event.run_id:
            return self._record_rejection(self._reject(operation, "run_id_mismatch", event_id=eid, consumer_id=consumer))
        if eid in self._acks:
            return self._record_rejection(self._reject(operation, "event_already_acked", event_id=eid, consumer_id=consumer))
        claim = self._claims.get(eid)
        if claim is None:
            return self._record_rejection(self._reject(operation, "event_not_claimed", event_id=eid, consumer_id=consumer))
        if str(claim_id or "") != str(claim.get("claim_id", "")):
            return self._record_rejection(self._reject(operation, "claim_id_mismatch", event_id=eid, consumer_id=consumer))
        if consumer != str(claim.get("consumer_id", "")):
            return self._record_rejection(self._reject(operation, "consumer_id_mismatch", event_id=eid, consumer_id=consumer))
        release = self._release_active_claim(
            eid,
            now_monotonic=now,
            reason=str(reason or "consumer_released"),
            disposition=str(disposition or "released"),
        )
        return {"ok": True, "operation": operation, "reason": "claim_released", **deepcopy(release)}

    @_serialized
    def abandon(
        self,
        event_id: str,
        *,
        claim_id: str,
        consumer_id: str,
        run_id: str,
        now_monotonic: float | None = None,
        reason: str = "consumer_abandoned",
    ) -> dict[str, Any]:
        result = self.release(
            event_id,
            claim_id=claim_id,
            consumer_id=consumer_id,
            run_id=run_id,
            now_monotonic=now_monotonic,
            reason=reason,
            disposition="abandoned",
        )
        if result.get("ok"):
            result["operation"] = "abandon"
            result["reason"] = "claim_abandoned"
        return result

    @_serialized
    def snapshot(self, *, now_monotonic: float | None = None) -> dict[str, Any]:
        now = time.monotonic() if now_monotonic is None else float(now_monotonic)
        self._retire_expired_events(now)
        events = [self._events[eid].to_dict(now) for eid in self._order if eid in self._events]
        active = [item for item in events if not item.get("expired")]
        expired = [item for item in events if item.get("expired")]
        return {
            "schema_version": "detection_bus_snapshot_v0_1",
            "contract": DETECTION_BUS_CONTRACT,
            "run_id": self.run_id,
            "event_count": len(events),
            "retained_event_count": len(events),
            "total_published_event_count": int(self._published_event_count),
            "retired_event_count": int(self._retired_event_count),
            "retired_expired_event_count": int(self._retired_expired_event_count),
            "expired_retention_ms": int(self.expired_retention_ms),
            "active_event_count": len(active),
            "expired_event_count": len(expired),
            "claimed_event_count": len(self._claims),
            "acked_event_count": int(self._acked_event_count),
            "retained_ack_record_count": len(self._acks),
            "released_claim_count": int(self._claim_release_count),
            "retained_claim_release_record_count": len(self._claim_releases),
            "rejection_count": int(self._rejection_count),
            "retained_rejection_record_count": len(self._rejections),
            "frame_index_size": len(self._frame_event_ids),
            "events": events,
            "claims": [deepcopy(self._claims[eid]) for eid in self._order if eid in self._claims],
            "acks": [deepcopy(self._acks[eid]) for eid in self._order if eid in self._acks],
            "claim_releases": deepcopy(self._claim_releases),
            "rejections": deepcopy(self._rejections),
        }


def _base_publish(bus: DetectionBusPrototype, *, event_id: str, now: float, ttl_ms: int = 500) -> dict[str, Any]:
    return bus.publish(
        event_id=event_id,
        run_id="run_detection_bus_preflight",
        frame_id="frame_0001",
        source="watcher.template_match",
        source_node="watch_template",
        source_op="watcher_template_match",
        source_port="result",
        source_type="watcher",
        scope="battle",
        state="battle",
        ttl_ms=ttl_ms,
        timestamp_monotonic=now,
        coordinate_space="screen",
        payload={"matched": True, "score": 0.97, "point": {"x": 370, "y": 272}},
        target_provenance={
            "anchor": "box.center",
            "frame_id": "frame_0001",
            "capture_provider": "bound_mss_headless",
            "coordinate_space": "screen",
        },
    )


def build_detection_bus_preflight() -> dict[str, Any]:
    t0 = 1000.0
    run_id = "run_detection_bus_preflight"
    cases: list[dict[str, Any]] = []

    bus = DetectionBusPrototype(run_id=run_id, default_ttl_ms=500)
    published = _base_publish(bus, event_id="evt_primary", now=t0)
    cases.append({"case": "publish_valid_envelope", "result": published})

    query_fresh = bus.query(run_id=run_id, scope="battle", source_node="watch_template", active_only=True, now_monotonic=t0 + 0.1)
    cases.append({"case": "query_fresh_accept", "result": query_fresh})

    query_expired = bus.query(run_id=run_id, scope="battle", active_only=True, now_monotonic=t0 + 0.6)
    cases.append({"case": "query_expired_reject", "result": query_expired})

    query_run = bus.query(run_id="run_other", scope="battle", active_only=True, now_monotonic=t0 + 0.1)
    cases.append({"case": "query_run_mismatch_reject", "result": query_run})

    query_scope = bus.query(run_id=run_id, scope="menu", active_only=True, now_monotonic=t0 + 0.1)
    cases.append({"case": "query_scope_mismatch_reject", "result": query_scope})

    query_source = bus.query(run_id=run_id, scope="battle", source_node="other_watcher", active_only=True, now_monotonic=t0 + 0.1)
    cases.append({"case": "query_source_mismatch_reject", "result": query_source})

    claim = bus.claim("evt_primary", consumer_id="monitor_battle", run_id=run_id, scope="battle", now_monotonic=t0 + 0.2)
    cases.append({"case": "claim_success", "result": claim})

    duplicate_claim = bus.claim("evt_primary", consumer_id="monitor_battle", run_id=run_id, scope="battle", now_monotonic=t0 + 0.21)
    cases.append({"case": "duplicate_claim_reject", "result": duplicate_claim})

    competing_claim = bus.claim("evt_primary", consumer_id="monitor_other", run_id=run_id, scope="battle", now_monotonic=t0 + 0.22)
    cases.append({"case": "competing_consumer_claim_reject", "result": competing_claim})

    ack_wrong_claim = bus.ack("evt_primary", claim_id="claim_wrong", consumer_id="monitor_battle", run_id=run_id, now_monotonic=t0 + 0.25)
    cases.append({"case": "ack_claim_id_mismatch_reject", "result": ack_wrong_claim})

    ack_wrong_consumer = bus.ack("evt_primary", claim_id=str(claim.get("claim_id", "")), consumer_id="monitor_other", run_id=run_id, now_monotonic=t0 + 0.25)
    cases.append({"case": "ack_consumer_mismatch_reject", "result": ack_wrong_consumer})

    ack = bus.ack("evt_primary", claim_id=str(claim.get("claim_id", "")), consumer_id="monitor_battle", run_id=run_id, now_monotonic=t0 + 0.3)
    cases.append({"case": "ack_success", "result": ack})

    duplicate_ack = bus.ack("evt_primary", claim_id=str(claim.get("claim_id", "")), consumer_id="monitor_battle", run_id=run_id, now_monotonic=t0 + 0.31)
    cases.append({"case": "duplicate_ack_reject", "result": duplicate_ack})

    duplicate_publish = _base_publish(bus, event_id="evt_primary", now=t0 + 1.0)
    cases.append({"case": "duplicate_event_id_reject", "result": duplicate_publish})

    expiry_bus = DetectionBusPrototype(run_id=run_id, default_ttl_ms=100)
    _base_publish(expiry_bus, event_id="evt_expiring", now=t0, ttl_ms=100)
    expiring_claim = expiry_bus.claim("evt_expiring", consumer_id="monitor_battle", run_id=run_id, scope="battle", now_monotonic=t0 + 0.05)
    ack_after_expiry = expiry_bus.ack(
        "evt_expiring",
        claim_id=str(expiring_claim.get("claim_id", "")),
        consumer_id="monitor_battle",
        run_id=run_id,
        now_monotonic=t0 + 0.2,
    )
    cases.append({"case": "ack_after_expiry_reject", "result": ack_after_expiry})

    invalid_bus = DetectionBusPrototype(run_id=run_id, default_ttl_ms=500)
    missing_frame = invalid_bus.publish(
        event_id="evt_missing_frame",
        run_id=run_id,
        frame_id="",
        source="watcher.template_match",
        source_node="watch_template",
        source_op="watcher_template_match",
        ttl_ms=500,
        timestamp_monotonic=t0,
    )
    cases.append({"case": "missing_frame_id_reject", "result": missing_frame})

    snapshot = bus.snapshot(now_monotonic=t0 + 0.3)
    envelope = published.get("envelope") if isinstance(published.get("envelope"), dict) else {}
    payload = {
        "schema_version": DETECTION_BUS_PREFLIGHT_SCHEMA,
        "contract": DETECTION_BUS_CONTRACT,
        "claim_ack_contract": DETECTION_BUS_CLAIM_CONTRACT,
        "runtime_integration_enabled": False,
        "watcher_monitor_migrated": False,
        "runtime_plan_schema_changed": False,
        "real_input": False,
        "case_count": len(cases),
        "cases": cases,
        "event_envelope": envelope,
        "snapshot": snapshot,
        "expected": {
            "event_id": "evt_primary",
            "run_id": run_id,
            "frame_id": "frame_0001",
            "scope": "battle",
            "source_node": "watch_template",
            "source_op": "watcher_template_match",
            "target_x": 370,
            "target_y": 272,
            "claim_count": 1,
            "ack_count": 1,
        },
    }
    payload["errors"] = check_detection_bus_preflight(payload)
    payload["ok"] = not payload["errors"]
    return payload


def _case_result(payload: dict[str, Any], case_name: str) -> dict[str, Any]:
    for item in payload.get("cases", []):
        if item.get("case") == case_name:
            result = item.get("result")
            return result if isinstance(result, dict) else {}
    return {}


def check_detection_bus_preflight(payload: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if payload.get("schema_version") != DETECTION_BUS_PREFLIGHT_SCHEMA:
        errors.append("preflight schema mismatch")
    if payload.get("contract") != DETECTION_BUS_CONTRACT:
        errors.append("DetectionBus contract mismatch")
    if payload.get("claim_ack_contract") != DETECTION_BUS_CLAIM_CONTRACT:
        errors.append("claim/ack contract mismatch")
    if bool(payload.get("runtime_integration_enabled")):
        errors.append("V4.30.0 must remain preflight-only")
    if bool(payload.get("watcher_monitor_migrated")):
        errors.append("V4.30.0 must not migrate Watcher/Monitor")
    if bool(payload.get("runtime_plan_schema_changed")):
        errors.append("V4.30.0 must not change RuntimePlan schema")
    if bool(payload.get("real_input")):
        errors.append("DetectionBus preflight must not dispatch real input")

    expected_outcomes = {
        "publish_valid_envelope": (True, "published"),
        "query_fresh_accept": (True, None),
        "query_expired_reject": (True, None),
        "query_run_mismatch_reject": (True, None),
        "query_scope_mismatch_reject": (True, None),
        "query_source_mismatch_reject": (True, None),
        "claim_success": (True, "claimed"),
        "duplicate_claim_reject": (False, "event_already_claimed"),
        "competing_consumer_claim_reject": (False, "event_already_claimed"),
        "ack_claim_id_mismatch_reject": (False, "claim_id_mismatch"),
        "ack_consumer_mismatch_reject": (False, "consumer_id_mismatch"),
        "ack_success": (True, "acked"),
        "duplicate_ack_reject": (False, "event_already_acked"),
        "duplicate_event_id_reject": (False, "duplicate_event_id"),
        "ack_after_expiry_reject": (False, "event_expired_before_ack"),
        "missing_frame_id_reject": (False, "frame_or_observation_id_missing"),
    }
    for name, (expected_ok, expected_reason) in expected_outcomes.items():
        result = _case_result(payload, name)
        if bool(result.get("ok")) != expected_ok:
            errors.append(f"{name}: ok={result.get('ok')} expected={expected_ok}")
        if expected_reason is not None and result.get("reason") != expected_reason:
            errors.append(f"{name}: reason={result.get('reason')} expected={expected_reason}")

    if int(_case_result(payload, "query_fresh_accept").get("candidate_count", 0) or 0) != 1:
        errors.append("query_fresh_accept: expected exactly one candidate")
    for name, expected_reason in (
        ("query_expired_reject", "event_expired"),
        ("query_run_mismatch_reject", "run_id_mismatch"),
        ("query_scope_mismatch_reject", "scope_mismatch"),
        ("query_source_mismatch_reject", "source_node_mismatch"),
    ):
        result = _case_result(payload, name)
        if int(result.get("candidate_count", 0) or 0) != 0:
            errors.append(f"{name}: rejected query returned candidates")
        rejections = result.get("rejections") if isinstance(result.get("rejections"), list) else []
        reasons = rejections[0].get("reasons", []) if rejections and isinstance(rejections[0], dict) else []
        if expected_reason not in reasons:
            errors.append(f"{name}: missing rejection reason {expected_reason}")

    envelope = payload.get("event_envelope") if isinstance(payload.get("event_envelope"), dict) else {}
    expected = payload.get("expected") if isinstance(payload.get("expected"), dict) else {}
    for key in ("event_id", "run_id", "frame_id", "scope", "source_node", "source_op"):
        if envelope.get(key) != expected.get(key):
            errors.append(f"event envelope {key} mismatch")
    provenance = envelope.get("target_provenance") if isinstance(envelope.get("target_provenance"), dict) else {}
    if provenance.get("frame_id") != expected.get("frame_id"):
        errors.append("target provenance frame_id missing")
    point = envelope.get("payload", {}).get("point", {}) if isinstance(envelope.get("payload"), dict) else {}
    if point.get("x") != expected.get("target_x") or point.get("y") != expected.get("target_y"):
        errors.append("event payload target point mismatch")

    snapshot = payload.get("snapshot") if isinstance(payload.get("snapshot"), dict) else {}
    if int(snapshot.get("event_count", 0) or 0) != 1:
        errors.append("snapshot event_count must be 1")
    if int(snapshot.get("claimed_event_count", 0) or 0) != int(expected.get("claim_count", 0) or 0):
        errors.append("snapshot claim count mismatch")
    if int(snapshot.get("acked_event_count", 0) or 0) != int(expected.get("ack_count", 0) or 0):
        errors.append("snapshot ack count mismatch")
    return errors


def render_detection_bus_preflight(payload: dict[str, Any]) -> str:
    envelope = payload.get("event_envelope") if isinstance(payload.get("event_envelope"), dict) else {}
    snapshot = payload.get("snapshot") if isinstance(payload.get("snapshot"), dict) else {}
    lines = [
        "DetectionBus Event Envelope / TTL / Source / Ack Preflight",
        "==========================================================",
        f"Schema: {payload.get('schema_version')}",
        f"Contract: {payload.get('contract')}",
        f"Claim/Ack: {payload.get('claim_ack_contract')}",
        f"OK: {payload.get('ok')}",
        f"Cases: {payload.get('case_count')}",
        f"Runtime integration enabled: {payload.get('runtime_integration_enabled')}",
        f"Watcher/Monitor migrated: {payload.get('watcher_monitor_migrated')}",
        f"RuntimePlan schema changed: {payload.get('runtime_plan_schema_changed')}",
        f"Real input: {payload.get('real_input')}",
        "",
        "Envelope:",
        f"  event_id={envelope.get('event_id')} run_id={envelope.get('run_id')} frame_id={envelope.get('frame_id')}",
        f"  source={envelope.get('source')} node={envelope.get('source_node')} op={envelope.get('source_op')}",
        f"  scope={envelope.get('scope')} state={envelope.get('state')} ttl_ms={envelope.get('ttl_ms')}",
        f"  coordinate_space={envelope.get('coordinate_space')} provenance={envelope.get('target_provenance')}",
        "",
        "Ledger:",
        f"  events={snapshot.get('event_count')} active={snapshot.get('active_event_count')} expired={snapshot.get('expired_event_count')}",
        f"  claimed={snapshot.get('claimed_event_count')} acked={snapshot.get('acked_event_count')} rejections={snapshot.get('rejection_count')}",
        "",
        "Cases:",
    ]
    for item in payload.get("cases", []):
        result = item.get("result") if isinstance(item.get("result"), dict) else {}
        extra = ""
        if result.get("operation") == "query":
            extra = f" candidates={result.get('candidate_count')} rejected={result.get('rejected_count')}"
        lines.append(f"  - {item.get('case')}: ok={result.get('ok')} reason={result.get('reason', '-')}{extra}")
    if payload.get("errors"):
        lines.extend(["", "Errors:"])
        lines.extend(f"  - {error}" for error in payload.get("errors", []))
    return "\n".join(lines) + "\n"


def write_detection_bus_preflight(payload: dict[str, Any], *, output_dir: str | Path = "runs/latest") -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / DETECTION_BUS_JSON
    txt_path = out / DETECTION_BUS_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    txt_path.write_text(render_detection_bus_preflight(payload), encoding="utf-8")
    return json_path, txt_path
