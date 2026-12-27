"""Loopback-only VTube Studio plugin for expression and tracking parameters."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace
import json
from pathlib import Path
from threading import Lock, Thread, current_thread
from time import monotonic
from typing import TYPE_CHECKING, Callable, Mapping
from uuid import uuid4

from automation_studio.koyori_companion_settings import require_loopback_url, resolve_companion_data_dir, write_companion_json
from automation_studio.koyori_voice_adapters import LIP_SYNC_HZ
from automation_studio.vts_autonomous_motion import VtsAutonomousMotion

if TYPE_CHECKING:
    from websockets.asyncio.client import ClientConnection


_PLUGIN = {"pluginName": "Koyori Companion", "pluginDeveloper": "Koyori"}
_ANIMATION_HOTKEYS = {"TriggerAnimation", "ChangeIdleAnimation"}


@dataclass(frozen=True)
class VTubeStudioHotkey:
    hotkey_id: str
    name: str
    kind: str
    expression_file: str = ""


@dataclass(frozen=True)
class VTubeStudioExpression:
    name: str
    file: str
    active: bool


@dataclass(frozen=True)
class VTubeStudioStatus:
    state: str = "disconnected"
    model_name: str = ""
    hotkeys: tuple[VTubeStudioHotkey, ...] = ()
    error: str = ""
    expressions: tuple[VTubeStudioExpression, ...] = ()


def _load_websockets():
    from websockets.asyncio.client import connect
    from websockets.exceptions import ConnectionClosed, WebSocketException

    class _LocalWebSocket(connect):
        def process_redirect(self, exc: Exception) -> Exception:
            return exc

    return _LocalWebSocket, ConnectionClosed, WebSocketException


class _VTubeStudioAPIError(RuntimeError):
    pass


class VTubeStudioBridge:
    """One background connection. Mouth samples are coalesced rather than queued."""

    def __init__(
        self,
        ws_url: str = "ws://127.0.0.1:8001",
        *,
        base_dir: str | Path | None = None,
        emotion_hotkeys: Mapping[str, str] | None = None,
        on_status_changed: Callable[[VTubeStudioStatus], None] | None = None,
        autonomous_motion: bool = False,
        cursor_gaze_provider: Callable[[], tuple[float, float] | None] | None = None,
        cursor_gaze_enabled: bool = False,
        motion_amplitude: float = 1.0,
        motion_frequency: float = 1.0,
    ) -> None:
        require_loopback_url(ws_url, scheme="ws")
        self.ws_url = ws_url
        self.token_path = resolve_companion_data_dir(base_dir) / "vts_auth_token.json"
        self.emotion_hotkeys = dict(emotion_hotkeys or {})
        self._on_status_changed = on_status_changed
        self._lock = Lock()
        self._status = VTubeStudioStatus()
        self._thread: Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._task: asyncio.Task | None = None
        self._wake: asyncio.Event | None = None
        self._disconnect_requested = False
        self._mouth: dict[str, float] | None = None
        self._emotion = "idle"
        self._speaking = False
        self._expression_pending = False
        self._pending_cue: tuple[str, str] | None = None
        self._active_expression_file = ""
        self._autonomous_motion = autonomous_motion
        self._cursor_gaze_enabled = cursor_gaze_enabled
        self._motion_amplitude = motion_amplitude
        self._motion_frequency = motion_frequency
        self._cursor_gaze_provider = cursor_gaze_provider
        self._refresh = False
        self._music_energy = 0.0
        self._music_beat = 0.0
        self._music_updated_at = 0.0

    def status(self) -> VTubeStudioStatus:
        with self._lock:
            return self._status

    def _set_status(self, status: VTubeStudioStatus) -> None:
        with self._lock:
            if self._status == status:
                return
            self._status = status
        if self._on_status_changed is not None:
            self._on_status_changed(status)

    def connect(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._disconnect_requested = False
            self._status = VTubeStudioStatus("connecting")
            self._thread = Thread(target=self._run, name="koyori-vtube-studio", daemon=True)
            self._thread.start()

    def disconnect(self, *, timeout_s: float = 2.5) -> None:
        with self._lock:
            self._disconnect_requested = True
            thread = self._thread
            if self._loop is not None and self._task is not None:
                try:
                    self._loop.call_soon_threadsafe(self._task.cancel)
                except RuntimeError:
                    pass
        if thread is not None and thread is not current_thread():
            thread.join(timeout=max(0.1, float(timeout_s)))
        self._set_status(VTubeStudioStatus())

    def _notify_locked(self) -> None:
        self._loop.call_soon_threadsafe(self._wake.set)

    def refresh_hotkeys(self) -> None:
        with self._lock:
            if self._status.state == "connected" and self._loop is not None:
                self._refresh = True
                self._notify_locked()

    def set_mouth_open(self, value: float, *, pose: Mapping[str, float] | None = None) -> None:
        with self._lock:
            if self._status.state != "connected" or self._loop is None:
                return
            params = dict(pose or {})
            params["MouthOpen"] = min(1.0, max(0.0, float(value)))
            self._mouth = params
            self._notify_locked()

    def set_music_rhythm(self, energy: float, beat: float) -> None:
        with self._lock:
            self._music_energy = min(1.0, max(0.0, float(energy)))
            self._music_beat = min(1.0, max(0.0, float(beat)))
            self._music_updated_at = monotonic()

    def trigger_emotion(self, emotion: str) -> None:
        with self._lock:
            self._emotion = emotion
            if self._loop is not None:
                self._pending_cue = None
                self._expression_pending = True
                self._notify_locked()

    def cue_names(self) -> tuple[str, ...]:
        status = self.status()
        if status.state != "connected":
            return ()
        return (
            *(item.name or item.file for item in status.expressions),
            *(item.name or item.hotkey_id for item in status.hotkeys
              if item.expression_file or item.kind in _ANIMATION_HOTKEYS),
        )

    def trigger_cue(self, cue: str) -> bool:
        cue = cue.strip().casefold()
        with self._lock:
            if not cue or self._status.state != "connected" or self._loop is None:
                return False
            if cue in {"none", "clear"}:
                action = "", ""
            else:
                expression = next((item for item in self._status.expressions
                                   if cue in {item.file.casefold(), item.name.casefold()}), None)
                hotkey = next((item for item in self._status.hotkeys
                               if (item.expression_file or item.kind in _ANIMATION_HOTKEYS)
                               and cue in {item.hotkey_id.casefold(), item.name.casefold()}), None)
                if expression is not None:
                    action = expression.file, ""
                elif hotkey is not None:
                    action = (hotkey.expression_file, "" if hotkey.expression_file else hotkey.hotkey_id)
                else:
                    return False
            self._pending_cue = action
            self._expression_pending = False
            self._notify_locked()
            return True

    def set_emotion_state(self, emotion: str | None = None, *, speaking: bool | None = None) -> None:
        with self._lock:
            if emotion is not None:
                self._emotion = emotion
            if speaking is not None:
                self._speaking = speaking

    def configure_motion(
        self, autonomous_motion: bool, cursor_gaze_enabled: bool, *, amplitude: float = 1.0, frequency: float = 1.0,
    ) -> None:
        with self._lock:
            self._autonomous_motion = autonomous_motion
            self._cursor_gaze_enabled = cursor_gaze_enabled
            self._motion_amplitude = amplitude
            self._motion_frequency = frequency
            if self._loop is not None:
                self._notify_locked()

    async def _request(
        self, socket: ClientConnection, message: str, data: dict, *, timeout: float = 5.0,
    ) -> dict:
        request_id = uuid4().hex
        await socket.send(json.dumps({
            "apiName": "VTubeStudioPublicAPI", "apiVersion": "1.0",
            "requestID": request_id, "messageType": message + "Request", "data": data,
        }))
        response = json.loads(await asyncio.wait_for(socket.recv(), timeout))
        if not isinstance(response, dict) or not isinstance(response.get("data"), dict):
            raise ValueError("VTS_RESPONSE_INVALID")
        if response.get("requestID") != request_id:
            raise ValueError("VTS_RESPONSE_ID_MISMATCH")
        if response.get("messageType") == "APIError":
            raise _VTubeStudioAPIError(f'VTS_API_ERROR:{response["data"]["errorID"]}')
        if response.get("messageType") != message + "Response":
            raise ValueError("VTS_RESPONSE_TYPE_MISMATCH")
        return response["data"]

    async def _authenticate(self, socket: ClientConnection) -> None:
        if self.token_path.exists():
            token = json.loads(self.token_path.read_text(encoding="utf-8"))["token"]
            result = await self._request(socket, "Authentication", {**_PLUGIN, "authenticationToken": token})
            if result["authenticated"]:
                return
        self._set_status(VTubeStudioStatus("auth_pending"))
        token = (await self._request(socket, "AuthenticationToken", _PLUGIN, timeout=120.0))["authenticationToken"]
        result = await self._request(socket, "Authentication", {**_PLUGIN, "authenticationToken": token})
        if not result["authenticated"]:
            raise _VTubeStudioAPIError("VTS_AUTHENTICATION_DENIED")
        write_companion_json(self.token_path, {"token": token})

    async def _discover(self, socket: ClientConnection) -> None:
        data = await self._request(socket, "HotkeysInCurrentModel", {})
        rows = (await self._request(socket, "ExpressionState", {"details": True}))["expressions"]
        files_by_hotkey = {key["id"]: row["file"] for row in rows for key in row["usedInHotkeys"]}
        expressions = tuple(VTubeStudioExpression(row["name"], row["file"], row["active"]) for row in rows)
        hotkeys = tuple(VTubeStudioHotkey(
            row["hotkeyID"], row["name"], row["type"],
            files_by_hotkey.get(row["hotkeyID"], row.get("file", "")) if row["type"] == "ToggleExpression" else "",
        ) for row in data["availableHotkeys"])
        if not any(entry.file == self._active_expression_file and entry.active for entry in expressions):
            self._active_expression_file = ""
        self._set_status(VTubeStudioStatus("connected", data["modelName"], hotkeys, expressions=expressions))

    async def _activate_expression(self, socket: ClientConnection, file: str, active: bool) -> None:
        await self._request(socket, "ExpressionActivation", {
            "expressionFile": file, "active": active, "fadeTime": .25,
        })
        self._active_expression_file = file if active else ""
        status = self.status()
        self._set_status(replace(status, expressions=tuple(
            replace(entry, active=active) if entry.file == file else entry for entry in status.expressions
        )))

    async def _apply_emotion(self, socket: ClientConnection, emotion: str) -> None:
        value = self.emotion_hotkeys.get(emotion, "")
        hotkey = next((item for item in self.status().hotkeys
                       if value and (item.hotkey_id == value or item.name.casefold() == value.casefold())), None)
        file = value if value.lower().endswith(".exp3.json") else (hotkey.expression_file if hotkey else "")
        await self._apply_expression_action(socket, file, hotkey.hotkey_id if hotkey else value)

    async def _apply_expression_action(self, socket: ClientConnection, file: str, hotkey_id: str) -> None:
        if self._active_expression_file and self._active_expression_file != file:
            await self._activate_expression(socket, self._active_expression_file, False)
        if file:
            if self._active_expression_file != file:
                await self._activate_expression(socket, file, True)
        elif hotkey_id:
            await self._request(socket, "HotkeyTrigger", {"hotkeyID": hotkey_id})

    async def _connected(self, socket: ClientConnection, wake: asyncio.Event) -> None:
        closed = asyncio.create_task(socket.wait_closed())
        last_mouth_at = next_motion_at = mouth_open = 0.0
        motion = None
        loop = asyncio.get_running_loop()
        try:
            while not closed.done():
                with self._lock:
                    autonomous = self._autonomous_motion
                pending = asyncio.create_task(wake.wait())
                try:
                    await asyncio.wait(
                        (closed, pending), return_when=asyncio.FIRST_COMPLETED,
                        timeout=max(0.0, next_motion_at - loop.time()) if autonomous else None,
                    )
                finally:
                    pending.cancel()
                    await asyncio.gather(pending, return_exceptions=True)
                if closed.done():
                    break
                wake.clear()
                with self._lock:
                    autonomous, cursor_enabled = self._autonomous_motion, self._cursor_gaze_enabled
                    amplitude, frequency = self._motion_amplitude, self._motion_frequency
                    emotion, speaking = self._emotion, self._speaking
                    expression_pending, refresh = self._expression_pending, self._refresh
                    cue, self._pending_cue = self._pending_cue, None
                    mouth_pending = self._mouth is not None
                    self._expression_pending = self._refresh = False
                    if self._music_updated_at and (monotonic() - self._music_updated_at) <= 0.45:
                        music_energy, music_beat = self._music_energy, self._music_beat
                    else:
                        music_energy = music_beat = 0.0
                if not autonomous:
                    motion = None
                    next_motion_at = 0.0
                try:
                    if refresh:
                        await self._discover(socket)
                    if cue is not None:
                        await self._apply_expression_action(socket, *cue)
                    elif expression_pending:
                        await self._apply_emotion(socket, emotion)
                except _VTubeStudioAPIError as exc:
                    self._set_status(replace(self.status(), error=str(exc)))
                try:
                    mouth = {}
                    if mouth_pending:
                        await asyncio.sleep(max(0.0, last_mouth_at + 1 / LIP_SYNC_HZ - loop.time()))
                        with self._lock:
                            mouth, self._mouth = self._mouth, None
                        last_mouth_at = loop.time()
                        mouth_open = mouth["MouthOpen"]
                    now = loop.time()
                    if autonomous and (mouth or now >= next_motion_at):
                        if motion is None:
                            motion = VtsAutonomousMotion(now)
                        cursor = self._cursor_gaze_provider() if cursor_enabled and self._cursor_gaze_provider else None
                        mouth = {
                            **motion.parameters(now, emotion=emotion, speaking=speaking,
                                                mouth_open=mouth_open, cursor=cursor,
                                                amplitude=amplitude, frequency=frequency,
                                                music_energy=music_energy, music_beat=music_beat),
                            "MouthOpen": mouth_open, **mouth,
                        }
                        next_motion_at = now + 1 / 60
                    if mouth:
                        await self._request(socket, "InjectParameterData", {
                            "faceFound": autonomous, "mode": "set",
                            "parameterValues": [{"id": name, "value": value} for name, value in mouth.items()],
                        })
                except _VTubeStudioAPIError as exc:
                    self._set_status(replace(self.status(), error=str(exc)))
        finally:
            closed.cancel()
            await asyncio.gather(closed, return_exceptions=True)

    async def _serve(self, local_ws) -> VTubeStudioStatus | None:
        wake = asyncio.Event()
        with self._lock:
            if self._disconnect_requested:
                return
            self._loop, self._task, self._wake = asyncio.get_running_loop(), asyncio.current_task(), wake
        try:
            try:
                socket = await local_ws(self.ws_url, proxy=None, open_timeout=3, close_timeout=1)
            except (OSError, TimeoutError):
                return VTubeStudioStatus(error="无法连接本机 VTS（请确认 VTube Studio 已启动并在设置中开启插件 API）")
            try:
                await self._authenticate(socket)
                await self._discover(socket)
                await self._connected(socket, wake)
            finally:
                await socket.close()
        finally:
            with self._lock:
                self._loop = self._task = self._wake = None
                self._mouth = None
                self._pending_cue = None
                self._active_expression_file = ""
                self._expression_pending = self._refresh = False

    def _run(self) -> None:
        status = VTubeStudioStatus()
        try:
            local_ws, connection_closed, ws_exception = _load_websockets()
        except ModuleNotFoundError:
            self._set_status(VTubeStudioStatus("error", error="缺少 websockets 依赖，请先安装 websockets 后再连接 VTube Studio"))
            return
        try:
            status = asyncio.run(self._serve(local_ws)) or status
        except (asyncio.CancelledError, connection_closed):
            pass
        except (OSError, ws_exception, TimeoutError, ValueError, TypeError, KeyError, _VTubeStudioAPIError) as exc:
            # A token is never included in projection or diagnostics.
            code = str(exc) if isinstance(exc, _VTubeStudioAPIError) else type(exc).__name__
            status = VTubeStudioStatus("error", error=code)
        self._set_status(status)
