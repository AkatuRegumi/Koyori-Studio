from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Protocol

from automation_studio.controller_contracts import ControllerEvent, ControllerResult, ControllerStatus
from automation_studio.game_control_profile import (
    GameControlProfile,
    SemanticControlAction,
    default_wasd_game_control_profile,
)
from automation_studio.services.input_service import InputRequest, InputResult, InputService
from automation_studio.services.window_service import WindowInfo, WindowService
from automation_studio.toy_input_ownership import ToyInputOwnership
from automation_studio.toy_scene_state import (
    ToyObservationEvent,
    ToySceneStateBuilder,
    ToySceneStateConfig,
    ToySceneStateSnapshot,
)


V4209_SCHEMA = "semantic_real_toy_moveto_v4209_report_v0_1"
V4209_CONTRACT = "semantic_control_profile_real_toy_moveto_vertical_slice_v0_1"
V4209_REPORT_JSON = "semantic_real_toy_moveto_v4209.json"
V4209_REPORT_TXT = "semantic_real_toy_moveto_v4209.txt"
V4209_TOY_WINDOW_TITLE = "Automation Studio V4.209 Self-owned MoveTo Toy"

PLAYER_RGB = (0, 220, 255)
TARGET_RGB = (255, 210, 0)

_DIRECTION_OWNERSHIP_KEYS = {
    SemanticControlAction.MOVE_LEFT: "left",
    SemanticControlAction.MOVE_RIGHT: "right",
    SemanticControlAction.MOVE_UP: "up",
    SemanticControlAction.MOVE_DOWN: "down",
}


class SceneSourceIdentityChangedError(RuntimeError):
    """The bound scene source identity changed during a controller task."""


class SceneStateSource(Protocol):
    def observe(self) -> ToySceneStateSnapshot:
        ...


class SemanticPulseSink(Protocol):
    real_input: bool

    def pulse(self, action: SemanticControlAction, duration_ms: int) -> bool:
        ...

    def release_all(self, reason: str) -> bool:
        ...

    @property
    def input_clean(self) -> bool:
        ...

    @property
    def receipts(self) -> list[dict[str, Any]]:
        ...


@dataclass(frozen=True)
class RealToyMoveToConfig:
    stop_radius: float = 34.0
    pulse_ms: int = 90
    adaptive_pulse_enabled: bool = False
    medium_pulse_ms: int = 48
    near_pulse_ms: int = 20
    medium_distance_multiplier: float = 4.0
    near_distance_multiplier: float = 2.0
    arrival_confirmation_frames: int = 1
    max_direction_changes: int = 12
    max_ticks: int = 40
    max_duration_ms: int = 8000
    max_scene_age_ms: int = 600
    stuck_tick_limit: int = 4
    minimum_progress: float = 1.0
    max_recovery_attempts: int = 0
    recovery_pulse_ms: int = 60
    owner: str = "v4209_moveto_controller"
    controller_id: str = "v4209_semantic_real_toy_moveto"


@dataclass(frozen=True)
class CapturedToyFrame:
    frame_id: int
    captured_ms: int
    width: int
    height: int
    rgb_bytes: bytes
    backend_id: str
    hwnd: int
    window_title: str
    client_rect: tuple[int, int, int, int]
    window_generation: int


def select_moveto_pulse_ms(config: RealToyMoveToConfig, distance: float) -> int:
    """Choose a bounded pulse length from the remaining distance.

    V4.211 hotfix1 keeps the fail-closed pulse model, but no longer uses the
    same long pulse beside the target.  The function is intentionally pure so
    the convergence policy can be tested without Windows input.
    """

    default_ms = max(1, int(config.pulse_ms))
    if not config.adaptive_pulse_enabled:
        return default_ms

    radius = max(1.0, float(config.stop_radius))
    remaining = max(0.0, float(distance) - radius)
    near_limit = radius * max(1.0, float(config.near_distance_multiplier))
    medium_limit = radius * max(
        float(config.near_distance_multiplier),
        float(config.medium_distance_multiplier),
    )
    if remaining <= near_limit:
        return max(1, min(default_ms, int(config.near_pulse_ms)))
    if remaining <= medium_limit:
        return max(1, min(default_ms, int(config.medium_pulse_ms)))
    return default_ms


class SemanticInputDriver:
    """Translate semantic actions through GameControlProfile into InputService.

    This is an input service adapter, not a Runtime or business-aware Provider.
    It knows semantic controls and a bound self-owned window, but it does not
    observe the world, choose directions, or execute a Blueprint.
    """

    def __init__(
        self,
        *,
        profile: GameControlProfile,
        owner: str,
        real_input: bool,
        hwnd: int | None = None,
        window_title: str = "",
        input_service: InputService | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        after_pulse: Callable[[SemanticControlAction, int], None] | None = None,
    ) -> None:
        self.profile = profile
        self.owner = str(owner)
        self.real_input = bool(real_input)
        self.hwnd = int(hwnd or 0) or None
        self.window_title = str(window_title or "")
        self.input_service = input_service or InputService()
        self.sleep_fn = sleep_fn
        self.after_pulse = after_pulse
        self.ownership = ToyInputOwnership()
        self._receipts: list[dict[str, Any]] = []
        self._physical_keys_down: dict[SemanticControlAction, str] = {}

    @property
    def receipts(self) -> list[dict[str, Any]]:
        return list(self._receipts)

    @property
    def receipt_count(self) -> int:
        return len(self._receipts)

    def receipts_since(self, checkpoint: int) -> list[dict[str, Any]]:
        start = max(0, min(len(self._receipts), int(checkpoint or 0)))
        return [dict(item) for item in self._receipts[start:]]

    @property
    def latest_receipt(self) -> dict[str, Any]:
        return dict(self._receipts[-1]) if self._receipts else {}

    @property
    def input_clean(self) -> bool:
        return self.ownership.clean and not self._physical_keys_down

    def _request(self, action: str, key: str, *, semantic: SemanticControlAction, reason: str) -> InputResult:
        backend = "activate_foreground_pyautogui" if self.real_input else "dry_run"
        request = InputRequest(
            action=action,
            backend=backend,
            key=key,
            hwnd=self.hwnd,
            window_title=self.window_title,
            metadata={
                "semantic_action": semantic.value,
                "game_control_profile_id": self.profile.profile_id,
                "controller_owner": self.owner,
                "reason": reason,
                "self_owned_toy_only": True,
                "real_input_confirmed": bool(self.real_input),
                "require_foreground_activation": bool(self.real_input),
            },
        )
        return self.input_service.execute(request)

    def pulse(self, action: SemanticControlAction, duration_ms: int) -> bool:
        semantic = SemanticControlAction.parse(action)
        binding = self.profile.resolve(semantic)
        logical_key = _DIRECTION_OWNERSHIP_KEYS.get(semantic, semantic.value)
        if not self.ownership.key_down(self.owner, logical_key):
            self._receipts.append(
                {
                    "semantic_action": semantic.value,
                    "physical_key": binding.binding,
                    "phase": "key_down",
                    "ok": False,
                    "reason": "input_ownership_rejected",
                    "real_input": self.real_input,
                }
            )
            return False

        down = self._request("key_down", binding.binding, semantic=semantic, reason="semantic_pulse_begin")
        self._receipts.append(
            {
                "semantic_action": semantic.value,
                "physical_key": binding.binding,
                "phase": "key_down",
                "ok": bool(down.ok),
                "real_input": bool(not down.dry_run and down.ok),
                "input_result": down.to_dict(),
            }
        )
        if not down.ok:
            self.ownership.key_up(self.owner, logical_key, "physical_key_down_failed")
            return False

        self._physical_keys_down[semantic] = binding.binding
        try:
            self.sleep_fn(max(0, int(duration_ms)) / 1000.0)
            if self.after_pulse is not None:
                self.after_pulse(semantic, max(0, int(duration_ms)))
        finally:
            up = self._request("key_up", binding.binding, semantic=semantic, reason="semantic_pulse_end")
            self._receipts.append(
                {
                    "semantic_action": semantic.value,
                    "physical_key": binding.binding,
                    "phase": "key_up",
                    "ok": bool(up.ok),
                    "real_input": bool(not up.dry_run and up.ok),
                    "input_result": up.to_dict(),
                }
            )
            self._physical_keys_down.pop(semantic, None)
            self.ownership.key_up(self.owner, logical_key, "semantic_pulse_completed")
        return bool(up.ok)

    def release_all(self, reason: str) -> bool:
        release_ok = True
        # Send physical key-up for every known held direction. The explicit
        # key-up is attempted even if logical ownership bookkeeping is stale.
        actions = list(dict.fromkeys([*self._physical_keys_down.keys(), *list(_DIRECTION_OWNERSHIP_KEYS.keys())]))
        for semantic in actions:
            try:
                binding = self.profile.resolve(semantic)
            except KeyError:
                continue
            result = self._request("key_up", binding.binding, semantic=semantic, reason=reason)
            release_ok = bool(result.ok) and release_ok
            self._receipts.append(
                {
                    "semantic_action": semantic.value,
                    "physical_key": binding.binding,
                    "phase": "terminal_release",
                    "ok": bool(result.ok),
                    "real_input": bool(not result.dry_run and result.ok),
                    "reason": reason,
                    "input_result": result.to_dict(),
                }
            )
        self._physical_keys_down.clear()
        self.ownership.release_all(reason)
        return release_ok and self.input_clean


class SimulatedToyWorld(SceneStateSource):
    """Focused-test world that uses the same SceneState contract.

    It exists only to validate controller semantics on non-Windows CI. Real
    input is never claimed by this fixture.
    """

    def __init__(
        self,
        *,
        player_x: float,
        target_x: float | None,
        movement_per_pulse: float = 18.0,
        stale_after_frame: int | None = None,
        lose_target_after_frame: int | None = None,
        freeze_motion: bool = False,
    ) -> None:
        self.player_x = float(player_x)
        self.target_x = float(target_x) if target_x is not None else None
        self.movement_per_pulse = float(movement_per_pulse)
        self.stale_after_frame = stale_after_frame
        self.lose_target_after_frame = lose_target_after_frame
        self.freeze_motion = bool(freeze_motion)
        self.frame_id = 0
        self.current_ms = 0
        self.builder = ToySceneStateBuilder(ToySceneStateConfig(state_ttl_ms=500, event_ttl_ms=500, target_loss_tolerance_frames=0))

    def on_pulse(self, action: SemanticControlAction, duration_ms: int) -> None:
        if self.freeze_motion:
            return
        scale = max(0.25, float(duration_ms) / 90.0)
        delta = self.movement_per_pulse * scale
        if action == SemanticControlAction.MOVE_LEFT:
            self.player_x -= delta
        elif action == SemanticControlAction.MOVE_RIGHT:
            self.player_x += delta

    def observe(self) -> ToySceneStateSnapshot:
        self.frame_id += 1
        now_ms = self.frame_id * 50
        self.current_ms = now_ms
        target_x = self.target_x
        if self.lose_target_after_frame is not None and self.frame_id >= self.lose_target_after_frame:
            target_x = None
        event_now_ms = now_ms
        expires_ms = now_ms + 500
        if self.stale_after_frame is not None and self.frame_id >= self.stale_after_frame:
            event_now_ms = 0
            expires_ms = 1
        events = [
            ToyObservationEvent(
                event_id=f"sim_player_{self.frame_id}",
                frame_id=self.frame_id,
                observed_ms=event_now_ms,
                expires_ms=expires_ms,
                label="player",
                entity_id="player",
                x=float(self.player_x),
                confidence=0.99,
            )
        ]
        if target_x is not None:
            events.append(
                ToyObservationEvent(
                    event_id=f"sim_target_{self.frame_id}",
                    frame_id=self.frame_id,
                    observed_ms=event_now_ms,
                    expires_ms=expires_ms,
                    label="target",
                    entity_id="target_alpha",
                    x=float(target_x),
                    confidence=0.99,
                )
            )
        snapshot = self.builder.update(events, frame_id=self.frame_id, now_ms=now_ms)
        if self.stale_after_frame is not None and self.frame_id >= self.stale_after_frame:
            # Preserve the shape but force freshness failure at controller time.
            object.__setattr__(snapshot, "expires_ms", 1)
        return snapshot


class ToyWindowCaptureSceneSource(SceneStateSource):
    def __init__(
        self,
        *,
        window_title: str,
        max_scene_age_ms: int,
        color_tolerance: int = 12,
        window_service: WindowService | None = None,
    ) -> None:
        self.window_title = str(window_title)
        self.max_scene_age_ms = max(50, int(max_scene_age_ms))
        self.color_tolerance = max(0, int(color_tolerance))
        self.window_service = window_service or WindowService()
        self.builder = ToySceneStateBuilder(
            ToySceneStateConfig(
                state_ttl_ms=self.max_scene_age_ms,
                event_ttl_ms=self.max_scene_age_ms,
                target_loss_tolerance_frames=0,
            )
        )
        self.frame_id = 0
        self.window_generation = 1
        self._identity: tuple[int, tuple[int, int, int, int]] | None = None
        self.last_frame: CapturedToyFrame | None = None

    def resolve_window(self) -> WindowInfo:
        candidates = [item for item in self.window_service.list_windows(include_noise=True) if item.title == self.window_title]
        if not candidates:
            raise RuntimeError(f"self-owned Toy window not found: {self.window_title}")
        return candidates[0]

    def _capture(self, info: WindowInfo) -> CapturedToyFrame:
        if info.client_rect is None or info.client_rect.width <= 0 or info.client_rect.height <= 0:
            raise RuntimeError("self-owned Toy window client rect unavailable")
        rect = info.client_rect
        identity = (info.hwnd, rect.to_tuple())
        if self._identity is None:
            self._identity = identity
        elif identity != self._identity:
            self.window_generation += 1
            raise SceneSourceIdentityChangedError("self-owned Toy window identity/client rect changed")

        backend_id = "mss_window_client"
        rgb_bytes = b""
        try:
            import mss  # type: ignore

            with mss.mss() as sct:
                shot = sct.grab({"left": rect.left, "top": rect.top, "width": rect.width, "height": rect.height})
                rgb_bytes = bytes(shot.rgb)
                width = int(shot.width)
                height = int(shot.height)
        except Exception as mss_exc:
            backend_id = "pillow_imagegrab_window_client"
            try:
                from PIL import ImageGrab  # type: ignore

                image = ImageGrab.grab(bbox=(rect.left, rect.top, rect.right, rect.bottom)).convert("RGB")
                rgb_bytes = image.tobytes()
                width, height = map(int, image.size)
            except Exception as pil_exc:
                raise RuntimeError(f"Toy capture failed: mss={mss_exc}; pillow={pil_exc}") from pil_exc

        self.frame_id += 1
        frame = CapturedToyFrame(
            frame_id=self.frame_id,
            captured_ms=int(time.monotonic() * 1000),
            width=width,
            height=height,
            rgb_bytes=rgb_bytes,
            backend_id=backend_id,
            hwnd=info.hwnd,
            window_title=info.title,
            client_rect=rect.to_tuple(),
            window_generation=self.window_generation,
        )
        self.last_frame = frame
        return frame

    def capture_frame(self) -> CapturedToyFrame:
        """Capture one immutable raw Toy frame without performing observation semantics."""
        return self._capture(self.resolve_window())

    def observe(self) -> ToySceneStateSnapshot:
        frame = self.capture_frame()
        player = _color_center(frame.rgb_bytes, frame.width, frame.height, PLAYER_RGB, self.color_tolerance)
        target = _color_center(frame.rgb_bytes, frame.width, frame.height, TARGET_RGB, self.color_tolerance)
        events: list[ToyObservationEvent] = []
        ttl = self.max_scene_age_ms
        if player is not None:
            events.append(
                ToyObservationEvent(
                    event_id=f"v4209_player_frame_{frame.frame_id}",
                    frame_id=frame.frame_id,
                    observed_ms=frame.captured_ms,
                    expires_ms=frame.captured_ms + ttl,
                    label="player",
                    entity_id="player",
                    x=float(player[0]),
                    confidence=1.0,
                )
            )
        if target is not None:
            events.append(
                ToyObservationEvent(
                    event_id=f"v4209_target_frame_{frame.frame_id}",
                    frame_id=frame.frame_id,
                    observed_ms=frame.captured_ms,
                    expires_ms=frame.captured_ms + ttl,
                    label="target",
                    entity_id="target_alpha",
                    x=float(target[0]),
                    confidence=1.0,
                )
            )
        return self.builder.update(events, frame_id=frame.frame_id, now_ms=frame.captured_ms)


def _color_center(
    rgb_bytes: bytes,
    width: int,
    height: int,
    target_rgb: tuple[int, int, int],
    tolerance: int,
) -> tuple[float, float, int] | None:
    if width <= 0 or height <= 0 or len(rgb_bytes) < width * height * 3:
        return None
    try:
        import numpy as np  # type: ignore

        image = np.frombuffer(rgb_bytes, dtype=np.uint8).reshape((height, width, 3))
        target = np.asarray(target_rgb, dtype=np.int16)
        delta = np.abs(image.astype(np.int16) - target)
        mask = np.all(delta <= int(tolerance), axis=2)
        ys, xs = np.nonzero(mask)
        if xs.size == 0:
            return None
        return float(xs.mean()), float(ys.mean()), int(xs.size)
    except Exception:
        tr, tg, tb = target_rgb
        count = 0
        sx = 0
        sy = 0
        view = memoryview(rgb_bytes)
        for y in range(height):
            row = y * width * 3
            for x in range(width):
                index = row + x * 3
                r, g, b = int(view[index]), int(view[index + 1]), int(view[index + 2])
                if abs(r - tr) <= tolerance and abs(g - tg) <= tolerance and abs(b - tb) <= tolerance:
                    count += 1
                    sx += x
                    sy += y
        if count == 0:
            return None
        return sx / count, sy / count, count


def _distance(snapshot: ToySceneStateSnapshot) -> float | None:
    if snapshot.player is None or snapshot.current_target is None:
        return None
    return abs(float(snapshot.current_target.x) - float(snapshot.player.x))


class RealToyMoveToController:
    def __init__(
        self,
        *,
        scene_source: SceneStateSource,
        input_sink: SemanticPulseSink,
        config: RealToyMoveToConfig | None = None,
        now_ms: Callable[[], int] | None = None,
        event_callback: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.scene_source = scene_source
        self.input_sink = input_sink
        self.config = config or RealToyMoveToConfig()
        self.now_ms = now_ms or (lambda: int(time.monotonic() * 1000))
        self.status = ControllerStatus.CREATED
        self._events: list[ControllerEvent] = []
        self._sequence = 0
        self._stop_requested = False
        self._cancel_requested = False
        self._paused = False
        self._event_callback = event_callback

    def request_stop(self) -> None:
        self._stop_requested = True

    def cancel(self) -> None:
        self._cancel_requested = True

    def pause(self) -> None:
        if self.status == ControllerStatus.RUNNING:
            self._paused = True
            self.status = ControllerStatus.PAUSED
            self._emit("paused", "pause_requested")

    def resume(self) -> None:
        if self.status == ControllerStatus.PAUSED:
            self._paused = False
            self.status = ControllerStatus.RUNNING
            self._emit("resumed", "resume_requested")

    def _emit(self, event_type: str, reason: str, *, frame_id: int | None = None, **data: Any) -> None:
        self._sequence += 1
        event = ControllerEvent(
            sequence=self._sequence,
            event_type=event_type,
            status=self.status,
            reason=reason,
            frame_id=frame_id,
            data=data,
        )
        self._events.append(event)
        if self._event_callback is not None:
            try:
                self._event_callback(event.to_dict())
            except Exception:
                # Runtime observability callbacks must never alter controller semantics.
                pass

    def _terminal(
        self,
        *,
        status: ControllerStatus,
        ok: bool,
        outcome: str,
        reason: str,
        ticks: int,
        start_distance: float | None,
        final_distance: float | None,
        diagnostics: dict[str, Any] | None = None,
    ) -> ControllerResult:
        self.status = status
        release_ok = self.input_sink.release_all(reason)
        self._emit("terminal", reason, ticks=ticks, release_ok=release_ok)
        return ControllerResult(
            controller_id=self.config.controller_id,
            status=status,
            ok=bool(ok and release_ok and self.input_sink.input_clean),
            outcome=outcome,
            reason=reason,
            ticks=ticks,
            start_distance=start_distance,
            final_distance=final_distance,
            input_clean=self.input_sink.input_clean,
            real_input=bool(self.input_sink.real_input),
            receipts=self.input_sink.receipts,
            events=list(self._events),
            diagnostics=dict(diagnostics or {}),
        )

    def run(self) -> ControllerResult:
        self.status = ControllerStatus.STARTING
        self._emit("starting", "controller_start")
        started_ms = self.now_ms()
        ticks = 0
        start_distance: float | None = None
        previous_distance: float | None = None
        stuck_ticks = 0
        recovery_attempts = 0
        arrival_confirmations = 0
        previous_semantic: SemanticControlAction | None = None
        direction_changes = 0

        try:
            self.status = ControllerStatus.RUNNING
            self._emit("running", "controller_started")
            while ticks < self.config.max_ticks:
                if self._cancel_requested:
                    return self._terminal(
                        status=ControllerStatus.CANCELLED,
                        ok=True,
                        outcome="cancelled",
                        reason="cancel_requested_releases_input",
                        ticks=ticks,
                        start_distance=start_distance,
                        final_distance=previous_distance,
                    )
                if self._stop_requested:
                    return self._terminal(
                        status=ControllerStatus.COMPLETED,
                        ok=True,
                        outcome="stopped",
                        reason="stop_requested_releases_input",
                        ticks=ticks,
                        start_distance=start_distance,
                        final_distance=previous_distance,
                    )
                if self._paused:
                    self.input_sink.release_all("pause_releases_input")
                    time.sleep(0.01)
                    continue
                if self.config.max_duration_ms > 0 and self.now_ms() - started_ms > self.config.max_duration_ms:
                    return self._terminal(
                        status=ControllerStatus.FAILED,
                        ok=False,
                        outcome="timeout",
                        reason="controller_timeout_releases_input",
                        ticks=ticks,
                        start_distance=start_distance,
                        final_distance=previous_distance,
                    )

                snapshot = self.scene_source.observe()
                observation_ms = self.now_ms()
                if not snapshot.is_fresh(observation_ms):
                    return self._terminal(
                        status=ControllerStatus.FAILED,
                        ok=False,
                        outcome="stale_state",
                        reason="stale_scene_state_releases_input",
                        ticks=ticks,
                        start_distance=start_distance,
                        final_distance=previous_distance,
                    )
                if snapshot.player is None:
                    return self._terminal(
                        status=ControllerStatus.FAILED,
                        ok=False,
                        outcome="player_missing",
                        reason="player_missing_releases_input",
                        ticks=ticks,
                        start_distance=start_distance,
                        final_distance=previous_distance,
                    )
                if snapshot.current_target is None:
                    return self._terminal(
                        status=ControllerStatus.FAILED,
                        ok=False,
                        outcome="target_lost",
                        reason="target_lost_releases_input",
                        ticks=ticks,
                        start_distance=start_distance,
                        final_distance=previous_distance,
                    )

                distance = _distance(snapshot)
                if distance is None:
                    return self._terminal(
                        status=ControllerStatus.FAILED,
                        ok=False,
                        outcome="invalid_scene",
                        reason="scene_distance_unavailable_releases_input",
                        ticks=ticks,
                        start_distance=start_distance,
                        final_distance=previous_distance,
                    )
                if start_distance is None:
                    start_distance = distance
                self._emit(
                    "observation",
                    "fresh_scene_state_observed",
                    frame_id=snapshot.frame_id,
                    player_x=snapshot.player.x,
                    target_x=snapshot.current_target.x,
                    distance=distance,
                    source_evidence_ids=list(snapshot.source_evidence_ids),
                )

                if distance <= self.config.stop_radius:
                    arrival_confirmations += 1
                    required_confirmations = max(1, int(self.config.arrival_confirmation_frames))
                    self.input_sink.release_all("arrival_confirmation_releases_input")
                    self._emit(
                        "arrival_confirmation",
                        "within_stop_radius_confirmation",
                        frame_id=snapshot.frame_id,
                        distance=distance,
                        confirmation=arrival_confirmations,
                        required=required_confirmations,
                    )
                    if arrival_confirmations >= required_confirmations:
                        return self._terminal(
                            status=ControllerStatus.COMPLETED,
                            ok=True,
                            outcome="arrived",
                            reason="arrived_within_stop_radius",
                            ticks=ticks,
                            start_distance=start_distance,
                            final_distance=distance,
                            diagnostics={
                                "distance_reduced": start_distance is None or distance <= start_distance,
                                "arrival_confirmations": arrival_confirmations,
                                "direction_changes": direction_changes,
                                "adaptive_pulse_enabled": bool(self.config.adaptive_pulse_enabled),
                            },
                        )
                    previous_distance = distance
                    ticks += 1
                    continue
                arrival_confirmations = 0

                semantic = (
                    SemanticControlAction.MOVE_RIGHT
                    if snapshot.current_target.x > snapshot.player.x
                    else SemanticControlAction.MOVE_LEFT
                )
                if previous_semantic is not None and semantic != previous_semantic:
                    direction_changes += 1
                    self._emit(
                        "direction_change",
                        "moveto_direction_reversed_for_correction",
                        frame_id=snapshot.frame_id,
                        previous_semantic_action=previous_semantic.value,
                        semantic_action=semantic.value,
                        distance=distance,
                        direction_changes=direction_changes,
                    )
                    if direction_changes > max(1, int(self.config.max_direction_changes)):
                        return self._terminal(
                            status=ControllerStatus.FAILED,
                            ok=False,
                            outcome="oscillation",
                            reason="direction_oscillation_limit_releases_input",
                            ticks=ticks,
                            start_distance=start_distance,
                            final_distance=distance,
                            diagnostics={
                                "direction_changes": direction_changes,
                                "max_direction_changes": int(self.config.max_direction_changes),
                            },
                        )
                previous_semantic = semantic

                if previous_distance is not None:
                    progress = previous_distance - distance
                    stuck_ticks = 0 if progress >= self.config.minimum_progress else stuck_ticks + 1
                    if stuck_ticks >= self.config.stuck_tick_limit:
                        if recovery_attempts < max(0, int(self.config.max_recovery_attempts)):
                            recovery_attempts += 1
                            recovery_semantic = (
                                SemanticControlAction.MOVE_LEFT
                                if semantic == SemanticControlAction.MOVE_RIGHT
                                else SemanticControlAction.MOVE_RIGHT
                            )
                            self._emit(
                                "recovery",
                                "stuck_recovery_pulse",
                                frame_id=snapshot.frame_id,
                                recovery_attempt=recovery_attempts,
                                semantic_action=recovery_semantic.value,
                                distance=distance,
                            )
                            if not self.input_sink.pulse(recovery_semantic, self.config.recovery_pulse_ms):
                                return self._terminal(
                                    status=ControllerStatus.FAILED,
                                    ok=False,
                                    outcome="recovery_input_failed",
                                    reason="stuck_recovery_input_failed_releases_input",
                                    ticks=ticks,
                                    start_distance=start_distance,
                                    final_distance=distance,
                                    diagnostics={"recovery_attempts": recovery_attempts},
                                )
                            stuck_ticks = 0
                            previous_distance = None
                            ticks += 1
                            continue
                        return self._terminal(
                            status=ControllerStatus.FAILED,
                            ok=False,
                            outcome="stuck",
                            reason="stuck_without_progress_releases_input",
                            ticks=ticks,
                            start_distance=start_distance,
                            final_distance=distance,
                            diagnostics={
                                "stuck_ticks": stuck_ticks,
                                "minimum_progress": self.config.minimum_progress,
                                "recovery_attempts": recovery_attempts,
                            },
                        )

                selected_pulse_ms = select_moveto_pulse_ms(self.config, distance)
                self._emit(
                    "semantic_action",
                    "moveto_direction_selected",
                    frame_id=snapshot.frame_id,
                    semantic_action=semantic.value,
                    distance=distance,
                    pulse_ms=selected_pulse_ms,
                    adaptive_pulse=bool(self.config.adaptive_pulse_enabled),
                )
                if not self.input_sink.pulse(semantic, selected_pulse_ms):
                    return self._terminal(
                        status=ControllerStatus.FAILED,
                        ok=False,
                        outcome="input_failed",
                        reason="semantic_input_failed_releases_input",
                        ticks=ticks,
                        start_distance=start_distance,
                        final_distance=distance,
                    )
                previous_distance = distance
                ticks += 1

            return self._terminal(
                status=ControllerStatus.FAILED,
                ok=False,
                outcome="tick_budget_exhausted",
                reason="tick_budget_exhausted_releases_input",
                ticks=ticks,
                start_distance=start_distance,
                final_distance=previous_distance,
            )
        except SceneSourceIdentityChangedError as exc:
            return self._terminal(
                status=ControllerStatus.FAILED,
                ok=False,
                outcome="scene_source_changed",
                reason="scene_source_identity_changed_releases_input",
                ticks=ticks,
                start_distance=start_distance,
                final_distance=previous_distance,
                diagnostics={"exception_type": type(exc).__name__, "exception": str(exc)},
            )
        except Exception as exc:
            return self._terminal(
                status=ControllerStatus.FAILED,
                ok=False,
                outcome="exception",
                reason="controller_exception_releases_input",
                ticks=ticks,
                start_distance=start_distance,
                final_distance=previous_distance,
                diagnostics={"exception_type": type(exc).__name__, "exception": str(exc)},
            )


def _run_simulated_scenario(
    name: str,
    world: SimulatedToyWorld,
    *,
    config: RealToyMoveToConfig | None = None,
    before_run: Callable[[RealToyMoveToController], None] | None = None,
    fail_input: bool = False,
) -> dict[str, Any]:
    profile = default_wasd_game_control_profile()
    service = InputService()
    if fail_input:
        class FailingInputService(InputService):
            def execute(self, request: InputRequest) -> InputResult:  # type: ignore[override]
                result = super().execute(request)
                if request.action == "key_down":
                    result.ok = False
                    result.error = "focused_test_forced_input_failure"
                return result

        service = FailingInputService()
    driver = SemanticInputDriver(
        profile=profile,
        owner=(config or RealToyMoveToConfig()).owner,
        real_input=False,
        input_service=service,
        sleep_fn=lambda _seconds: None,
        after_pulse=world.on_pulse,
    )
    controller = RealToyMoveToController(scene_source=world, input_sink=driver, config=config, now_ms=lambda: world.current_ms)
    if before_run is not None:
        before_run(controller)
    result = controller.run()
    return {"name": name, **result.to_dict()}


def run_v4209_focused_matrix() -> dict[str, Any]:
    profile = default_wasd_game_control_profile()
    required_ok, missing = profile.validate_required(
        (
            SemanticControlAction.MOVE_UP,
            SemanticControlAction.MOVE_DOWN,
            SemanticControlAction.MOVE_LEFT,
            SemanticControlAction.MOVE_RIGHT,
        )
    )
    scenarios = [
        _run_simulated_scenario("approach_from_left", SimulatedToyWorld(player_x=20, target_x=220)),
        _run_simulated_scenario("approach_from_right", SimulatedToyWorld(player_x=240, target_x=40)),
        _run_simulated_scenario(
            "stop_releases_input",
            SimulatedToyWorld(player_x=20, target_x=220),
            before_run=lambda controller: controller.request_stop(),
        ),
        _run_simulated_scenario(
            "cancel_releases_input",
            SimulatedToyWorld(player_x=20, target_x=220),
            before_run=lambda controller: controller.cancel(),
        ),
        _run_simulated_scenario(
            "stale_scene_releases_input",
            SimulatedToyWorld(player_x=20, target_x=220, stale_after_frame=1),
        ),
        _run_simulated_scenario(
            "target_lost_releases_input",
            SimulatedToyWorld(player_x=20, target_x=220, lose_target_after_frame=1),
        ),
        _run_simulated_scenario(
            "stuck_releases_input",
            SimulatedToyWorld(player_x=20, target_x=220, freeze_motion=True),
            config=RealToyMoveToConfig(stuck_tick_limit=2, max_ticks=5),
        ),
        _run_simulated_scenario(
            "input_failure_releases_input",
            SimulatedToyWorld(player_x=20, target_x=220),
            fail_input=True,
        ),
    ]
    passed = sum(1 for item in scenarios if item.get("input_clean") is True and item.get("status") in {"COMPLETED", "FAILED", "CANCELLED"})
    approach = [item for item in scenarios if item["name"].startswith("approach_")]
    approach_ok = all(item.get("ok") is True and item.get("outcome") == "arrived" for item in approach)
    release_ok = all(item.get("input_clean") is True for item in scenarios)
    failure_reasons = {item.get("reason") for item in scenarios}
    expected_failure_reasons = {
        "stale_scene_state_releases_input",
        "target_lost_releases_input",
        "stuck_without_progress_releases_input",
        "semantic_input_failed_releases_input",
    }
    ok = bool(
        required_ok
        and not missing
        and profile.resolve(SemanticControlAction.MOVE_LEFT).binding == "a"
        and profile.resolve(SemanticControlAction.MOVE_RIGHT).binding == "d"
        and approach_ok
        and release_ok
        and expected_failure_reasons.issubset(failure_reasons)
        and passed == len(scenarios)
    )
    return {
        "schema_version": V4209_SCHEMA,
        "contract": V4209_CONTRACT,
        "ok": ok,
        "primary_state_delta": "existing_toy_moveto_promoted_through_game_control_profile_and_existing_input_service_ownership_into_self_owned_toy_real_input_feedback_slice",
        "app_runtime_path": "Blueprint_v2_to_RuntimePlan_to_single_Runner_remains_unchanged",
        "runner_integration": False,
        "runtime_session_created": False,
        "qt_changed": False,
        "provider_business_orchestration": False,
        "game_control_profile": profile.to_dict(),
        "semantic_controls_resolve_without_controller_key_hardcoding": required_ok and not missing,
        "real_input_default": False,
        "real_input_switch": "--real-input",
        "self_owned_toy_only": True,
        "focused_matrix_uses_simulated_world": True,
        "focused_matrix_claims_real_capture": False,
        "focused_matrix_claims_real_input": False,
        "approach_feedback_loop_passed": approach_ok,
        "stop_cancel_stale_targetlost_stuck_failure_release_passed": release_ok and expected_failure_reasons.issubset(failure_reasons),
        "all_inputs_released": release_ok,
        "scenario_count": len(scenarios),
        "passed_scenario_count": passed,
        "scenarios": scenarios,
        "next_allowed_step": "V4.210.0 Runner-managed ControllerTask after user real Toy smoke and focused validation",
        "terminal_reason": "v4209_semantic_real_toy_moveto_focused_matrix_passed" if ok else "v4209_semantic_real_toy_moveto_focused_matrix_failed",
    }


def wait_for_toy_window(title: str, timeout_seconds: float = 8.0) -> WindowInfo:
    service = WindowService()
    deadline = time.monotonic() + max(0.1, float(timeout_seconds))
    while time.monotonic() < deadline:
        matches = [item for item in service.list_windows(include_noise=True) if item.title == title]
        if matches:
            return matches[0]
        time.sleep(0.05)
    raise RuntimeError(f"timed out waiting for self-owned Toy window: {title}")


def wait_for_toy_window_ready(
    title: str,
    *,
    scene_source: SceneStateSource,
    host_process: Any | None = None,
    timeout_seconds: float = 8.0,
    consecutive_scene_frames: int = 2,
    consecutive_rect_frames: int = 2,
    minimum_ready_ms: int = 180,
    poll_interval_seconds: float = 0.05,
) -> tuple[WindowInfo, dict[str, Any]]:
    """Wait for a self-owned Toy window to be observable, not merely listed.

    A titled HWND can appear before Tk has painted the cyan player/yellow
    target or completed its initial focus request.  Starting the Controller at
    that point caused intermittent player_missing/target_lost terminal paths
    and the host was then immediately cleaned up.  Readiness therefore needs
    stable client geometry plus consecutive observable SceneState frames.
    """

    service = getattr(scene_source, "window_service", None) or WindowService()
    deadline = time.monotonic() + max(0.2, float(timeout_seconds))
    started = time.monotonic()
    stable_rect_count = 0
    stable_scene_count = 0
    last_rect: tuple[int, int, int, int] | None = None
    last_error = ""
    attempts = 0
    latest_window: WindowInfo | None = None

    while time.monotonic() < deadline:
        attempts += 1
        if host_process is not None:
            poll = getattr(host_process, "poll", None)
            if callable(poll):
                exit_code = poll()
                if exit_code is not None:
                    raise RuntimeError(
                        f"self-owned Toy host exited before readiness: exit_code={exit_code}; last_error={last_error or '-'}"
                    )

        matches = [item for item in service.list_windows(include_noise=True) if item.title == title]
        if not matches:
            last_error = "window_not_listed_yet"
            time.sleep(max(0.001, float(poll_interval_seconds)))
            continue

        latest_window = matches[0]
        rect = latest_window.client_rect
        if rect is None or rect.width <= 0 or rect.height <= 0:
            stable_rect_count = 0
            last_rect = None
            last_error = "client_rect_unavailable"
            time.sleep(max(0.001, float(poll_interval_seconds)))
            continue

        rect_tuple = rect.to_tuple()
        if rect_tuple == last_rect:
            stable_rect_count += 1
        else:
            last_rect = rect_tuple
            stable_rect_count = 1
            stable_scene_count = 0

        elapsed_ms = int((time.monotonic() - started) * 1000)
        if stable_rect_count < max(1, int(consecutive_rect_frames)) or elapsed_ms < max(0, int(minimum_ready_ms)):
            last_error = "waiting_for_stable_client_rect_and_initial_paint_grace"
            time.sleep(max(0.001, float(poll_interval_seconds)))
            continue

        try:
            snapshot = scene_source.observe()
            if snapshot.player is not None and snapshot.current_target is not None:
                stable_scene_count += 1
                last_error = ""
            else:
                stable_scene_count = 0
                last_error = "player_or_target_not_observable_yet"
        except Exception as exc:
            stable_scene_count = 0
            last_error = f"{type(exc).__name__}: {exc}"

        if stable_scene_count >= max(1, int(consecutive_scene_frames)):
            return latest_window, {
                "ready": True,
                "attempts": attempts,
                "elapsed_ms": elapsed_ms,
                "stable_rect_frames": stable_rect_count,
                "stable_scene_frames": stable_scene_count,
                "client_rect": rect_tuple,
                "last_error": "",
            }
        time.sleep(max(0.001, float(poll_interval_seconds)))

    raise RuntimeError(
        "timed out waiting for self-owned Toy readiness: "
        f"title={title}; attempts={attempts}; stable_rect_frames={stable_rect_count}; "
        f"stable_scene_frames={stable_scene_count}; last_error={last_error or '-'}"
    )


def run_v4209_real_toy_moveto(
    *,
    real_input: bool,
    spawn_host: bool = True,
    window_title: str = V4209_TOY_WINDOW_TITLE,
    output_dir: str | Path = "runs/latest/v4209_semantic_real_toy_moveto",
) -> dict[str, Any]:
    if not sys.platform.startswith("win"):
        payload = run_v4209_focused_matrix()
        payload["real_smoke_attempted"] = False
        payload["real_smoke_reason"] = "Windows is required for the self-owned Toy real-input smoke"
        payload["requested_real_input"] = bool(real_input)
        write_v4209_report(payload, output_dir)
        return payload

    host: subprocess.Popen[Any] | None = None
    try:
        if spawn_host:
            command = [
                sys.executable,
                str(Path(__file__).resolve().parents[1] / "main.py"),
                "v4209-toy-moveto-host",
                "--title",
                window_title,
            ]
            host = subprocess.Popen(command, cwd=str(Path(__file__).resolve().parents[1]))
        window = wait_for_toy_window(window_title)
        profile = default_wasd_game_control_profile()
        source = ToyWindowCaptureSceneSource(window_title=window_title, max_scene_age_ms=600)
        driver = SemanticInputDriver(
            profile=profile,
            owner="v4209_moveto_controller",
            real_input=real_input,
            hwnd=window.hwnd,
            window_title=window.title,
        )
        controller = RealToyMoveToController(scene_source=source, input_sink=driver)
        result = controller.run()
        payload = {
            "schema_version": V4209_SCHEMA,
            "contract": V4209_CONTRACT,
            "ok": bool(result.ok),
            "primary_state_delta": "self_owned_toy_window_real_observation_semantic_control_real_input_feedback_moveto",
            "requested_real_input": bool(real_input),
            "real_smoke_attempted": True,
            "real_capture": source.last_frame is not None,
            "real_input": bool(result.real_input),
            "self_owned_toy_only": True,
            "window": {
                "hwnd": window.hwnd,
                "title": window.title,
                "client_rect": window.client_rect.to_tuple() if window.client_rect else None,
            },
            "game_control_profile": profile.to_dict(),
            "controller_result": result.to_dict(),
            "all_inputs_released": result.input_clean,
            "runner_integration": False,
            "runtime_session_created": False,
            "qt_changed": False,
            "provider_business_orchestration": False,
            "terminal_reason": result.reason,
            "next_allowed_step": "V4.210.0 Runner-managed ControllerTask after this real Toy smoke and focused tests pass",
        }
        write_v4209_report(payload, output_dir)
        return payload
    finally:
        if host is not None:
            try:
                host.terminate()
                host.wait(timeout=3)
            except Exception:
                try:
                    host.kill()
                except Exception:
                    pass


def run_v4209_toy_host(*, title: str = V4209_TOY_WINDOW_TITLE) -> int:
    import tkinter as tk

    width = 760
    height = 260
    root = tk.Tk()
    root.title(title)
    root.geometry(f"{width}x{height}+80+80")
    root.resizable(False, False)
    canvas = tk.Canvas(root, width=width, height=height, bg="#101820", highlightthickness=0)
    canvas.pack(fill="both", expand=True)

    player_x = 72.0
    player_y = 150.0
    target_x = 670.0
    held: set[str] = set()
    speed_per_tick = 7.0

    canvas.create_text(
        width // 2,
        22,
        text="Automation Studio V4.209 — Self-owned MoveTo Toy",
        fill="#f2f2f2",
        font=("Segoe UI", 14, "bold"),
    )
    canvas.create_text(
        width // 2,
        48,
        text="A / D move the cyan player toward the yellow target. This window is owned by the project.",
        fill="#b8c8d8",
        font=("Segoe UI", 9),
    )
    canvas.create_line(30, 190, width - 30, 190, fill="#5b6770", width=2)
    target = canvas.create_rectangle(target_x - 18, 105, target_x + 18, 188, fill="#ffd200", outline="")
    player = canvas.create_rectangle(player_x - 15, player_y - 15, player_x + 15, player_y + 15, fill="#00dcff", outline="")
    status = canvas.create_text(width // 2, 225, text="player_x=72 target_x=670", fill="#ffffff", font=("Consolas", 10))

    def normalize(keysym: str) -> str:
        value = str(keysym or "").lower()
        return {"left": "a", "right": "d"}.get(value, value)

    def on_key_down(event: Any) -> None:
        key = normalize(event.keysym)
        if key in {"a", "d"}:
            held.add(key)

    def on_key_up(event: Any) -> None:
        held.discard(normalize(event.keysym))

    def tick() -> None:
        nonlocal player_x
        if "a" in held and "d" not in held:
            player_x -= speed_per_tick
        elif "d" in held and "a" not in held:
            player_x += speed_per_tick
        player_x = max(38.0, min(width - 38.0, player_x))
        canvas.coords(player, player_x - 15, player_y - 15, player_x + 15, player_y + 15)
        canvas.coords(target, target_x - 18, 105, target_x + 18, 188)
        canvas.itemconfigure(status, text=f"player_x={player_x:.1f} target_x={target_x:.1f} held={','.join(sorted(held)) or '-'}")
        root.after(16, tick)

    root.bind_all("<KeyPress>", on_key_down)
    root.bind_all("<KeyRelease>", on_key_up)
    root.protocol("WM_DELETE_WINDOW", root.destroy)
    root.after(100, lambda: root.focus_force())
    root.after(16, tick)
    root.mainloop()
    return 0


def validate_v4209_report(payload: dict[str, Any], *, require_real_input: bool = False) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema_version") != V4209_SCHEMA:
        errors.append("schema_version_mismatch")
    if payload.get("contract") != V4209_CONTRACT:
        errors.append("contract_mismatch")
    if payload.get("runtime_session_created") is not False:
        errors.append("runtime_session_must_not_be_created")
    if payload.get("qt_changed") is not False:
        errors.append("qt_must_remain_unchanged")
    if payload.get("provider_business_orchestration") is not False:
        errors.append("provider_business_orchestration_forbidden")
    if payload.get("all_inputs_released") is not True:
        errors.append("all_inputs_must_be_released")
    if require_real_input and payload.get("real_input") is not True:
        errors.append("real_input_required_but_not_performed")
    if payload.get("ok") is not True:
        errors.append("report_not_ok")
    return not errors, errors


def render_v4209_report(payload: dict[str, Any]) -> str:
    controller = payload.get("controller_result") if isinstance(payload.get("controller_result"), dict) else {}
    return "\n".join(
        [
            "Automation Studio V4.209 Semantic Control + Real Toy MoveTo",
            "===========================================================",
            f"Schema: {payload.get('schema_version')}",
            f"Contract: {payload.get('contract')}",
            f"OK: {payload.get('ok')}",
            f"Primary State Delta: {payload.get('primary_state_delta')}",
            f"Requested real input: {payload.get('requested_real_input', False)}",
            f"Real smoke attempted: {payload.get('real_smoke_attempted', False)}",
            f"Real capture: {payload.get('real_capture', False)}",
            f"Real input: {payload.get('real_input', False)}",
            f"Controller status: {controller.get('status', '')}",
            f"Controller outcome: {controller.get('outcome', '')}",
            f"Controller reason: {controller.get('reason', payload.get('terminal_reason', ''))}",
            f"All inputs released: {payload.get('all_inputs_released')}",
            f"Runner integration: {payload.get('runner_integration')}",
            f"RuntimeSession created: {payload.get('runtime_session_created')}",
            f"Qt changed: {payload.get('qt_changed')}",
            f"Provider business orchestration: {payload.get('provider_business_orchestration')}",
            f"Scenarios: {payload.get('passed_scenario_count', '-')}/{payload.get('scenario_count', '-')}",
            f"Terminal reason: {payload.get('terminal_reason')}",
            f"Next allowed step: {payload.get('next_allowed_step')}",
        ]
    ) + "\n"


def write_v4209_report(payload: dict[str, Any], output_dir: str | Path) -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / V4209_REPORT_JSON
    text_path = out / V4209_REPORT_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    text_path.write_text(render_v4209_report(payload), encoding="utf-8")
    return json_path, text_path


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Automation Studio V4.209 semantic control + self-owned Toy MoveTo")
    parser.add_argument("--real-input", action="store_true")
    parser.add_argument("--no-spawn-host", action="store_true")
    parser.add_argument("--window-title", default=V4209_TOY_WINDOW_TITLE)
    parser.add_argument("--output-dir", default="runs/latest/v4209_semantic_real_toy_moveto")
    parser.add_argument("--check", action="store_true")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    if bool(args.real_input):
        payload = run_v4209_real_toy_moveto(
            real_input=True,
            spawn_host=not bool(args.no_spawn_host),
            window_title=str(args.window_title),
            output_dir=args.output_dir,
        )
    else:
        payload = run_v4209_focused_matrix()
        payload["requested_real_input"] = False
        payload["real_smoke_attempted"] = False
        payload["real_capture"] = False
        payload["real_input"] = False
        write_v4209_report(payload, args.output_dir)
    print(render_v4209_report(payload), end="")
    if args.check:
        valid, errors = validate_v4209_report(payload, require_real_input=bool(args.real_input))
        if not valid:
            print("Validation errors: " + ", ".join(errors))
            return 1
    return 0 if payload.get("ok") else 1


__all__ = [
    "V4209_CONTRACT",
    "V4209_SCHEMA",
    "V4209_TOY_WINDOW_TITLE",
    "RealToyMoveToConfig",
    "RealToyMoveToController",
    "SemanticInputDriver",
    "SimulatedToyWorld",
    "ToyWindowCaptureSceneSource",
    "render_v4209_report",
    "run_v4209_focused_matrix",
    "run_v4209_real_toy_moveto",
    "run_v4209_toy_host",
    "validate_v4209_report",
    "write_v4209_report",
]


if __name__ == "__main__":
    raise SystemExit(main())
