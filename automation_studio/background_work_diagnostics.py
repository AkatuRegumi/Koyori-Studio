"""Bounded, opt-in observations of existing work; never invokes a producer.

Enable before product startup with KOYORI_BACKGROUND_DIAGNOSTICS=1. Durations
are inclusive wall time (including waits). Thread CPU excludes child processes
and driver/GPU work. Uninstrumented work is unknown. An explicit audit session
may request a bounded JSON snapshot; normal startup has no diagnostic file I/O.
"""
from __future__ import annotations

from functools import wraps
from collections import deque
from contextlib import contextmanager
import json
import os
from pathlib import Path
import threading
import time
import sys


class BackgroundWorkDiagnostics:
    def __init__(self, *, enabled: bool = False, max_sources: int = 256,
                 max_events: int = 2048, duration_s: float | None = None,
                 session_dir: str = "", max_inflight: int = 128,
                 max_slow_events: int = 128, slow_threshold_ms: float = 50.0) -> None:
        self.enabled = enabled
        self._max_sources = max(1, int(max_sources))
        self._lock = threading.Lock()
        self._records: dict[str, dict] = {}
        self._dropped = 0
        self._events = deque(maxlen=max(1, min(8192, int(max_events))))
        self._event_count = 0
        self._inflight = {}
        self._span_sequence = 0
        self._max_inflight = max(1, min(256, int(max_inflight)))
        self._dropped_inflight = 0
        self._slow_events = deque(maxlen=max(1, min(512, int(max_slow_events))))
        self._slow_count = 0
        self._slow_threshold_ms = max(1.0, float(slow_threshold_ms))
        self._export_errors = 0
        self._last_export_ms = 0.0
        self._max_export_ms = 0.0
        self._facts = deque(maxlen=4096)
        self._fact_count = 0
        self._fact_contention_drops = 0
        self._deadline = (time.monotonic() + max(1, min(900, duration_s))
                          if duration_s is not None else None)
        self._session_dir = Path(session_dir) if session_dir else None
        self._next_request_check = 0.0
        self._last_request = ""
        self._export_lock = threading.Lock()

    def active(self) -> bool:
        if self.enabled and self._deadline is not None and time.monotonic() >= self._deadline:
            self.enabled = False
        return self.enabled

    def record_interval(self, source: str, interval_ms: float, expected_ms: float) -> None:
        """Only diagnostic scheduling intervals; no user/event payloads."""
        if self.active():
            self._record(source, time.time(), time.monotonic() * 1000,
                         0.0, 0.0, False, "", interval_ms=interval_ms,
                         late_ms=max(0.0, interval_ms - expected_ms))

    def record_fact(self, category: str, fields: dict, *, nonblocking: bool = False) -> None:
        """Caller supplies an allowlisted projection, never raw product payloads."""
        if not self.active():
            return
        if not self._lock.acquire(blocking=not nonblocking):
            self._fact_contention_drops += 1
            return
        try:
            self._fact_count += 1
            self._facts.append(dict(sequence=self._fact_count, category=category,
                at=time.time(), monotonic=time.monotonic(), thread_id=threading.get_ident(),
                **fields))
        finally:
            self._lock.release()


    def record_elapsed(self, source: str, started_monotonic: float) -> None:
        """Record a handoff wait; zero attributed CPU, no extra sampler/thread."""
        if self.active():
            elapsed = max(0.0, (time.monotonic() - started_monotonic) * 1000)
            self._record(source, time.time() - elapsed / 1000, started_monotonic * 1000,
                elapsed, 0.0, False, "")

    def _record(self, source, wake, started_ms, elapsed, cpu_ms, failed, counter, **metrics):
        thread = threading.current_thread()
        with self._lock:
            record = self._records.get(source)
            if record is None and len(self._records) < self._max_sources:
                record = dict(source=source, wake_count=0, total_elapsed_ms=0.0,
                              max_elapsed_ms=0.0, total_thread_cpu_ms=0.0, error_count=0,
                              main_thread_wake_count=0, counters={})
                self._records[source] = record
            if record is None:
                self._dropped += 1
                return
            event = dict(source=source, wake=wake, started_monotonic_ms=started_ms,
                         ended_monotonic_ms=time.monotonic() * 1000,
                         completed_at=time.time(), process_id=os.getpid(),
                         elapsed_ms=elapsed, thread_cpu_ms=cpu_ms, failed=failed,
                         thread_id=thread.ident, native_thread_id=threading.get_native_id(),
                         thread_name=thread.name[:96], main_thread=thread is threading.main_thread(),
                         **metrics)
            if record.get("thread_id") == thread.ident:
                interval = started_ms - record.get("last_started_monotonic_ms", started_ms)
                if interval >= 0:
                    event["start_interval_ms"] = interval
            self._events.append(event)
            self._event_count += 1
            if elapsed >= self._slow_threshold_ms:
                self._slow_count += 1
                self._slow_events.append(dict(event))
            record["wake_count"] += 1
            record["last_wake"] = wake
            record["last_started_monotonic_ms"] = started_ms
            record["total_elapsed_ms"] += elapsed
            record["total_thread_cpu_ms"] += cpu_ms
            if elapsed >= record["max_elapsed_ms"]:
                record["max_wake"] = wake
            record["max_elapsed_ms"] = max(record["max_elapsed_ms"], elapsed)
            record["last_elapsed_ms"] = elapsed
            record["thread_id"] = thread.ident
            record["native_thread_id"] = threading.get_native_id()
            record["thread_name"] = thread.name[:96]
            record["main_thread"] = event["main_thread"]
            record["main_thread_wake_count"] += int(event["main_thread"])
            record["error_count"] += int(failed)
            if counter:
                record["counters"][counter] = record["counters"].get(counter, 0) + 1

    def service_snapshot_request(self) -> None:
        """Opt-in, <=1Hz request check on existing work; no background thread."""
        if self._session_dir is None or not self.active():
            return
        now = time.monotonic()
        if now < self._next_request_check or not self._export_lock.acquire(blocking=False):
            return
        export_started = None
        try:
            self._next_request_check = now + 1.0
            request_path = self._session_dir / "request.json"
            with request_path.open("rb") as stream:
                raw = stream.read(1025)
            if len(raw) > 1024:
                return
            request = json.loads(raw)
            nonce, phase = request.get("nonce", ""), request.get("phase", "")
            if (not isinstance(nonce, str) or not nonce.isalnum() or len(nonce) > 64
                    or phase not in ("A", "B", "C", "D", "RUN", "STOP") or nonce == self._last_request
                    or request.get('projection') not in (None, 'timing_only')):
                return
            self._last_request = nonce
            export_started = time.perf_counter_ns()
            if phase == "STOP":
                self.enabled = False
            snapshot = self.snapshot()
            if request.get('projection') == 'timing_only':
                # Older local experiments may add arbitrary diagnostic facts.
                # This opt-in export never copies them; their original API and
                # legacy export behavior remain unchanged.
                allowed = ('schema', 'enabled', 'diagnostic_implementation', 'diagnostic_session_id',
                    'process_id', 'sampled_at', 'read_only', 'execution_authority', 'scheduler_present',
                    'duration_kind', 'counters_kind', 'thread_identity_kind', 'uninstrumented_work',
                    'max_sources', 'cpu_kind', 'recent_events', 'dropped_events', 'recent_slow_events',
                    'dropped_slow_events', 'in_flight', 'dropped_inflight', 'in_flight_stacks',
                    'export_errors', 'diagnostic_export_last_ms', 'diagnostic_export_max_ms',
                    'diagnostic_lease_remaining_s', 'dropped_records', 'sources')
                snapshot = {key: snapshot[key] for key in allowed if key in snapshot}
            payload = dict(nonce=nonce, phase=phase, diagnostics=snapshot)
            destination = self._session_dir / f"{os.getpid()}.json"
            temporary = destination.with_suffix(".tmp")
            temporary.write_text(json.dumps(payload, ensure_ascii=True), encoding="utf-8")
            temporary.replace(destination)
        except FileNotFoundError:
            pass  # No explicit request is normal.
        except Exception:
            self._export_errors += 1
        finally:
            if export_started is not None:
                self._last_export_ms = (time.perf_counter_ns()-export_started)/1e6
                self._max_export_ms = max(self._max_export_ms, self._last_export_ms)
            self._export_lock.release()

    def observe(self, source: str, *, counter: str = ""):
        def decorate(function):
            @wraps(function)
            def measured(*args, **kwargs):
                if not self.active():
                    return function(*args, **kwargs)
                with self.span(source, counter=counter):
                    return function(*args, **kwargs)
            return measured
        return decorate

    @contextmanager
    def span(self, source: str, *, counter: str = ""):
        """Measure existing work only; no sampling thread, locals or arguments."""
        if not self.active():
            yield
            return
        started_ms = time.monotonic() * 1000
        started = time.perf_counter_ns()
        cpu_started = time.thread_time_ns()
        wake = time.time()
        span_id = None
        try:
            with self._lock:
                if len(self._inflight) < self._max_inflight:
                    self._span_sequence += 1
                    span_id = self._span_sequence
                    thread = threading.current_thread()
                    self._inflight[span_id] = dict(span_id=span_id, source=str(source)[:160],
                        wake=wake, started_monotonic_ms=started_ms, process_id=os.getpid(),
                        thread_id=thread.ident, native_thread_id=threading.get_native_id(),
                        thread_name=thread.name[:96], main_thread=thread is threading.main_thread())
                else:
                    self._dropped_inflight += 1
        except Exception:
            pass
        failed = False
        try:
            yield
        except BaseException:
            failed = True
            raise
        finally:
            try:
                with self._lock:
                    self._inflight.pop(span_id, None)
                self._record(source, wake, started_ms, (time.perf_counter_ns()-started)/1e6,
                    (time.thread_time_ns()-cpu_started)/1e6, failed, counter, span_id=span_id)
                self.service_snapshot_request()
            except Exception:
                pass  # Diagnostics cannot replace work results or errors.

    def snapshot(self) -> dict:
        # An explicit typed read can service STOP even while the poll thread is
        # blocked. The existing nonblocking export lock prevents recursion.
        self.service_snapshot_request()
        now_ms = time.monotonic() * 1000
        with self._lock:
            records = [dict(record, counters=dict(record["counters"]))
                       for record in self._records.values()]
            dropped = self._dropped
            events = [dict(event) for event in self._events]
            dropped_events = max(0, self._event_count - len(events))
            inflight = [dict(row, elapsed_ms=max(0, now_ms-row['started_monotonic_ms']))
                        for row in self._inflight.values()]
            slow_events = [dict(row) for row in self._slow_events]
            dropped_slow = max(0, self._slow_count-len(slow_events))
            facts = [dict(fact) for fact in self._facts]
            dropped_facts = max(0, self._fact_count - len(facts))
        # Bounded stack locations for at most four blocked own-process threads;
        # never locals, source lines, arguments or absolute source paths.
        slow_threads = (list(dict.fromkeys(row['thread_id'] for row in inflight
                            if row['elapsed_ms'] >= 200))[:4] if self.active() else [])
        frames = sys._current_frames() if slow_threads else {}
        stacks = []
        try:
            for thread_id in slow_threads:
                frame = frames.get(thread_id)
                locations = []
                while frame is not None and len(locations) < 12:
                    locations.append(dict(file=Path(frame.f_code.co_filename).name,
                                          function=frame.f_code.co_name, line=frame.f_lineno))
                    frame = frame.f_back
                stacks.append(dict(thread_id=thread_id, locations=locations))
        finally:
            frames.clear()
        return dict(schema="background_work_diagnostics_v1", enabled=self.active(),
                    diagnostic_implementation="bounded_spans_v2",
                    diagnostic_session_id=self._session_dir.name if self._session_dir is not None else "",
                    process_id=os.getpid(), sampled_at=time.time(), read_only=True,
                    execution_authority=False, scheduler_present=False,
                    duration_kind="inclusive_wall_time", counters_kind="instrumented_boundary_calls",
                    thread_identity_kind="last_completed_call; main_thread is process main, not necessarily Qt",
                    uninstrumented_work="unknown", max_sources=self._max_sources,
                    cpu_kind="inclusive calling thread; excludes child/driver/GPU work",
                    recent_events=events, dropped_events=dropped_events,
                    recent_slow_events=slow_events, dropped_slow_events=dropped_slow,
                    in_flight=inflight, dropped_inflight=self._dropped_inflight,
                    in_flight_stacks=stacks, export_errors=self._export_errors,
                    diagnostic_export_last_ms=self._last_export_ms,
                    diagnostic_export_max_ms=self._max_export_ms,
                    slow_threshold_ms=self._slow_threshold_ms,
                    diagnostic_lease_remaining_s=(max(0, self._deadline-time.monotonic())
                        if self._deadline is not None else None),
                    recent_facts=facts, dropped_facts=dropped_facts,
                    fact_contention_drops=self._fact_contention_drops,
                    dropped_records=dropped,
                    sources=sorted(records, key=lambda row: row["max_elapsed_ms"], reverse=True))


background_work = BackgroundWorkDiagnostics(
    enabled=os.environ.get("KOYORI_BACKGROUND_DIAGNOSTICS", "") == "1",
    duration_s=600,
    session_dir=os.environ.get("KOYORI_BACKGROUND_DIAGNOSTICS_DIR", "")
        if os.environ.get("KOYORI_BACKGROUND_DIAGNOSTICS", "") == "1" else "",
)
observe_background_work = background_work.observe
