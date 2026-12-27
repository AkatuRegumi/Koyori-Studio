from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Iterable
import time

from automation_studio.runtime_plan.run_history import RunHistory

GLOBAL_WATCHER_SCHEDULER_CONTRACT = "global_watcher_scheduler_production_v0_1"
GLOBAL_WATCHER_SHARED_FRAME_CONTRACT = "global_watcher_shared_frame_cycle_v0_1"
GLOBAL_WATCHER_RUNTIME_SCOPE = "global"
GLOBAL_WATCHER_HANDOFF_ACTION = "handoff"
GLOBAL_WATCHER_ALLOWED_OPS = frozenset({
    "watcher_template_match",
    "watcher_multi_template_match",
    "watcher_color_match",
    "watcher_multi_color_match",
    "watcher_ocr_text",
    "watcher_yolo_detect",
})
GLOBAL_WATCHER_HANDOFF_OPS = GLOBAL_WATCHER_ALLOWED_OPS - {"watcher_ocr_text", "watcher_yolo_detect"}


@dataclass(frozen=True)
class GlobalWatcherObservation:
    ok: bool
    matched: bool
    recognition: dict[str, Any] = field(default_factory=dict)
    detail: str = ""


@dataclass(frozen=True)
class GlobalWatcherTrigger:
    watcher_id: str
    watcher_name: str
    watch_node: str
    action: str
    target_node: str
    priority: int
    frame_id: str
    recognition: dict[str, Any]
    detail: str = ""
    phase_epoch: int = 0

    def fresh(self, now: float, phase_epoch: int) -> bool:
        captured_at = self.recognition.get("captured_at_monotonic", 0)
        return (
            self.phase_epoch == phase_epoch
            and isinstance(captured_at, (int, float))
            and 0 < captured_at <= now
            and (now - captured_at) * 1000 <= self.recognition.get("max_age_ms", 0)
        )


@dataclass
class _WatcherState:
    next_due_monotonic: float = 0.0
    stable_hits_current: int = 0
    armed: bool = True
    last_seen: bool = False
    last_triggered_monotonic: float = 0.0
    polls: int = 0
    triggers: int = 0
    suppressed_cooldown: int = 0
    suppressed_disarmed: int = 0
    probe_errors: int = 0
    last_outcome: str = "idle"
    last_detail: str = ""
    last_frame_id: str = ""
    latest_capture_at: float = 0.0
    capture_lineage: tuple[Any, ...] = ()
    phase_epoch: int = -1


ProbeCallback = Callable[[Any, str], GlobalWatcherObservation]


class GlobalWatcherScheduler:
    """Bounded, run-owned Global Watcher scheduler.

    The scheduler has no thread and owns no capture/input backend.  The Runner
    advances it at cooperative checkpoints and during RunControl sleep pumps.
    All due watcher definitions in one tick share one logical frame id.  A
    caller-provided probe callback may use that id to reuse a physical frame.
    """

    def __init__(
        self,
        watchers: Iterable[Any],
        *,
        run_id: str,
        enabled: bool,
        max_watchers: int = 64,
        max_jump_requests: int = 32,
        now_monotonic: float | None = None,
        history_limit: int | None = None,
    ) -> None:
        self.run_id = str(run_id or "")
        self.enabled = bool(enabled)
        self.max_watchers = max(1, int(max_watchers or 64))
        self.max_jump_requests = max(0, int(max_jump_requests or 0))
        self.started_monotonic = float(now_monotonic if now_monotonic is not None else time.monotonic())
        self.finished_monotonic = 0.0
        self.active = False
        self.stop_reason = ""
        self.tick_count = 0
        self.frame_count = 0
        self.jump_requests = 0
        self.probe_count = 0
        self.trigger_count = 0
        self._watchers = tuple(
            sorted(
                [item for item in watchers if bool(getattr(item, "enabled", True))],
                key=lambda item: (-int(getattr(item, "priority", 50) or 0), str(getattr(item, "id", "") or "")),
            )[: self.max_watchers]
        )
        self._states = {str(item.id): _WatcherState(next_due_monotonic=self.started_monotonic) for item in self._watchers}
        self._last_trigger_prev_state: dict[str, tuple[bool, float]] = {}
        self._events = RunHistory[dict[str, Any]](history_limit)

    @property
    def watcher_count(self) -> int:
        return len(self._watchers)

    def start(self) -> None:
        if self.enabled and self._watchers:
            self.active = True
            self._record("scheduler_started", watcher_count=self.watcher_count)
        elif self.enabled:
            self.stop_reason = "no_enabled_watchers"
            self._record("scheduler_not_started", reason=self.stop_reason)

    def stop(self, reason: str) -> None:
        if self.finished_monotonic <= 0.0:
            self.finished_monotonic = time.monotonic()
        self.active = False
        self.stop_reason = str(reason or "stopped")
        self._record("scheduler_stopped", reason=self.stop_reason)

    def _record(self, event: str, **payload: Any) -> None:
        self._events.append({
            "index": self._events.total + 1,
            "event": str(event),
            "run_id": self.run_id,
            "tick": self.tick_count,
            "frame_count": self.frame_count,
            **payload,
        })

    def _frame_id(self) -> str:
        self.frame_count += 1
        return f"{self.run_id or 'run'}:global_watcher_frame:{self.frame_count}"

    def tick(
        self, probe: ProbeCallback, *, now_monotonic: float | None = None,
        active_scope: str = "", phase_epoch: int = 0, phase_entered_at: float = 0.0,
        handoff_targets: frozenset[str] = frozenset(),
        rearm_handoff_target: str = "",
    ) -> list[GlobalWatcherTrigger]:
        if not self.active:
            return []
        now = float(now_monotonic if now_monotonic is not None else time.monotonic())
        due = []
        for item in self._watchers:
            if str(getattr(item, "startup_policy", "with_run") or "with_run") != "with_run":
                continue
            state = self._states[str(item.id)]
            if getattr(item, "action", "publish_event") == GLOBAL_WATCHER_HANDOFF_ACTION:
                if item.scope not in {GLOBAL_WATCHER_RUNTIME_SCOPE, active_scope}:
                    continue
                if item.target_node not in handoff_targets and not (
                    item.target_node == rearm_handoff_target
                    and bool(getattr(item, "rearm_on_disappear", True)) and not state.armed
                ):
                    continue
                if state.phase_epoch != phase_epoch:
                    state.phase_epoch = phase_epoch
                    state.stable_hits_current = 0
            if now >= state.next_due_monotonic:
                due.append(item)
        if not due:
            return []

        self.tick_count += 1
        frame_id = self._frame_id()
        self._record("shared_frame_cycle", frame_id=frame_id, due_watchers=[str(item.id) for item in due])
        triggers: list[GlobalWatcherTrigger] = []
        for watcher in due:
            watcher_id = str(watcher.id)
            state = self._states[watcher_id]
            interval_ms = max(50, int(getattr(watcher, "interval_ms", 300) or 300))
            state.next_due_monotonic = now + interval_ms / 1000.0
            state.polls += 1
            self.probe_count += 1
            try:
                observation = probe(watcher, frame_id)
            except Exception as exc:  # scheduler must not tear down Runner on one probe error
                state.probe_errors += 1
                state.stable_hits_current = 0
                state.last_outcome = "probe_error"
                state.last_detail = f"{type(exc).__name__}: {exc}"
                self._record("watcher_probe_error", watcher_id=watcher_id, frame_id=frame_id, detail=state.last_detail)
                continue

            present = bool(observation.ok and observation.matched)
            recognition = dict(observation.recognition or {})
            action = str(getattr(watcher, "action", "publish_event") or "publish_event")
            scope = watcher.scope if action == GLOBAL_WATCHER_HANDOFF_ACTION else GLOBAL_WATCHER_RUNTIME_SCOPE
            if action == GLOBAL_WATCHER_HANDOFF_ACTION:
                capture_at = recognition.get("captured_at_monotonic", 0)
                observed_now = now if now_monotonic is not None else time.monotonic()
                if (not observation.ok or not recognition.get("frame_id")
                        or not isinstance(capture_at, (int, float))
                        or not 0 < capture_at <= observed_now
                        or capture_at <= phase_entered_at
                        or (observed_now - capture_at) * 1000 > watcher.max_event_age_ms):
                    state.stable_hits_current = 0
                    state.last_outcome = "unqualified_observation"
                    continue
                manifest = (recognition.get("metadata") or {}).get("frame_manifest") or {}
                source = manifest.get("metadata") or {}
                lineage = (
                    manifest.get("provider_id"), source.get("source_generation"),
                    source.get("backend_generation"), source.get("window_generation"),
                    source.get("product_window_target_lease_id"),
                )
                if lineage != state.capture_lineage:
                    state.capture_lineage = lineage
                    state.latest_capture_at = 0.0
                    state.last_frame_id = ""
                    state.stable_hits_current = 0
                if capture_at <= state.latest_capture_at or str(recognition["frame_id"]) == state.last_frame_id:
                    state.last_outcome = "no_new_observation"
                    continue
                state.latest_capture_at = capture_at
            # A scheduling cycle is not a producer's captured frame identity.
            # Keep legacy probes without a frame compatible; never overwrite a
            # real provider's frame_id with this scheduler's synthetic counter.
            observed_frame_id = str(recognition.get("frame_id") or frame_id)
            state.last_frame_id = observed_frame_id
            recognition.update({
                "frame_id": observed_frame_id,
                "global_watcher_cycle_id": frame_id,
                "scope": scope,
                "source_node": str(watcher.watch_node or ""),
                "source_port": "result",
                "global_watcher_id": watcher_id,
                "global_watcher_name": str(watcher.name or watcher_id),
                "global_watcher_scheduler_contract": GLOBAL_WATCHER_SCHEDULER_CONTRACT,
                "global_watcher_shared_frame_contract": GLOBAL_WATCHER_SHARED_FRAME_CONTRACT,
                "max_age_ms": max(0, int(getattr(watcher, "max_event_age_ms", 1000) or 0)),
                "ttl_ms": max(0, int(getattr(watcher, "max_event_age_ms", 1000) or 0)),
            })
            metadata = recognition.get("metadata") if isinstance(recognition.get("metadata"), dict) else {}
            metadata.update({
                "global_watcher_id": watcher_id,
                "global_watcher_name": str(watcher.name or watcher_id),
                "priority": int(getattr(watcher, "priority", 50) or 0),
                "frame_id": observed_frame_id,
                "global_watcher_cycle_id": frame_id,
                "scope": scope,
                "scheduler_contract": GLOBAL_WATCHER_SCHEDULER_CONTRACT,
                "shared_frame_contract": GLOBAL_WATCHER_SHARED_FRAME_CONTRACT,
            })
            recognition["metadata"] = metadata

            cooldown_ms = max(0, int(getattr(watcher, "cooldown_ms", 0) or 0))
            in_cooldown = bool(
                state.last_triggered_monotonic > 0.0
                and cooldown_ms > 0
                and (now - state.last_triggered_monotonic) * 1000.0 < cooldown_ms
            )
            rearm = bool(getattr(watcher, "rearm_on_disappear", True))
            if rearm and not state.armed:
                if present:
                    state.suppressed_disarmed += 1
                    state.last_outcome = "disarmed_waiting_disappear"
                    state.last_seen = True
                    continue
                state.armed = True
                state.stable_hits_current = 0
                state.last_outcome = "rearmed_by_disappear"
                state.last_seen = False
                self._record("watcher_rearmed", watcher_id=watcher_id, frame_id=frame_id)
                continue

            if in_cooldown:
                state.suppressed_cooldown += 1
                state.stable_hits_current = 0
                state.last_outcome = "cooldown"
                state.last_seen = present
                continue

            state.stable_hits_current = state.stable_hits_current + 1 if present else 0
            state.last_seen = present
            stable_required = max(1, int(getattr(watcher, "stable_hits", 1) or 1))
            if not present:
                state.last_outcome = "not_matched"
                state.last_detail = observation.detail
                continue
            if state.stable_hits_current < stable_required:
                state.last_outcome = "unstable"
                state.last_detail = observation.detail
                continue

            if action == "jump" and self.jump_requests >= self.max_jump_requests:
                state.last_outcome = "jump_budget_exhausted"
                self._record("watcher_trigger_suppressed", watcher_id=watcher_id, frame_id=frame_id, reason=state.last_outcome)
                continue

            self._last_trigger_prev_state[watcher_id] = (state.armed, state.last_triggered_monotonic)
            state.triggers += 1
            self.trigger_count += 1
            state.last_triggered_monotonic = now
            state.stable_hits_current = 0
            state.last_outcome = "triggered"
            state.last_detail = observation.detail
            if rearm:
                state.armed = False
            if action == "jump":
                self.jump_requests += 1
            trigger = GlobalWatcherTrigger(
                watcher_id=watcher_id,
                watcher_name=str(watcher.name or watcher_id),
                watch_node=str(watcher.watch_node or ""),
                action=action,
                target_node=str(getattr(watcher, "target_node", "") or ""),
                priority=int(getattr(watcher, "priority", 50) or 0),
                frame_id=observed_frame_id,
                recognition=recognition,
                detail=observation.detail,
                phase_epoch=phase_epoch,
            )
            triggers.append(trigger)
            self._record(
                "watcher_triggered",
                watcher_id=watcher_id,
                action=action,
                target_node=trigger.target_node,
                frame_id=frame_id,
                priority=trigger.priority,
            )
        return triggers

    def release_unselected_handoff(self, watcher_id: str, *, reason: str = "competing_condition") -> None:
        """Restore armed/cooldown state when a lower-priority or stale handoff candidate was not executed."""
        state = self._states.get(str(watcher_id))
        prev = self._last_trigger_prev_state.pop(str(watcher_id), None)
        if state is None or prev is None:
            return
        prev_armed, prev_last_triggered = prev
        state.armed = prev_armed
        state.last_triggered_monotonic = prev_last_triggered
        state.last_outcome = str(reason or "competing_condition")

    def is_armed(self, watcher_id: str) -> bool:
        """Return whether a watcher is currently armed to accept a new trigger."""
        state = self._states.get(str(watcher_id))
        return True if state is None else bool(state.armed)

    def snapshot(self) -> dict[str, Any]:
        now = time.monotonic()
        return {
            "schema_version": GLOBAL_WATCHER_SCHEDULER_CONTRACT,
            "contract": GLOBAL_WATCHER_SCHEDULER_CONTRACT,
            "shared_frame_contract": GLOBAL_WATCHER_SHARED_FRAME_CONTRACT,
            "enabled": self.enabled,
            "active": self.active,
            "run_id": self.run_id,
            "watcher_count": self.watcher_count,
            "tick_count": self.tick_count,
            "frame_count": self.frame_count,
            "probe_count": self.probe_count,
            "trigger_count": self.trigger_count,
            "jump_requests": self.jump_requests,
            "max_jump_requests": self.max_jump_requests,
            "stop_reason": self.stop_reason,
            "elapsed_ms": int(max(0.0, ((self.finished_monotonic or now) - self.started_monotonic) * 1000.0)),
            "temporary_state_empty": not self.active,
            "background_thread_created": False,
            "states": {
                key: {
                    "polls": value.polls,
                    "triggers": value.triggers,
                    "stable_hits_current": value.stable_hits_current,
                    "armed": value.armed,
                    "last_seen": value.last_seen,
                    "suppressed_cooldown": value.suppressed_cooldown,
                    "suppressed_disarmed": value.suppressed_disarmed,
                    "probe_errors": value.probe_errors,
                    "last_outcome": value.last_outcome,
                    "last_detail": value.last_detail,
                    "last_frame_id": value.last_frame_id,
                }
                for key, value in self._states.items()
            },
            "events": list(self._events),
            **({"history_retention": self._events.retention()} if self._events.maxlen is not None else {}),
        }


__all__ = [
    "GLOBAL_WATCHER_SCHEDULER_CONTRACT",
    "GLOBAL_WATCHER_SHARED_FRAME_CONTRACT",
    "GLOBAL_WATCHER_RUNTIME_SCOPE",
    "GLOBAL_WATCHER_ALLOWED_OPS",
    "GlobalWatcherObservation",
    "GlobalWatcherTrigger",
    "GlobalWatcherScheduler",
]
