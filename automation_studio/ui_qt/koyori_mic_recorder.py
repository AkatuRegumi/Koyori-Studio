"""Single-utterance microphone capture using Qt's native audio devices."""

from array import array
import ctypes
from pathlib import Path
import sys
from sys import byteorder
from tempfile import NamedTemporaryFile
from typing import Callable
import wave

from PySide6.QtCore import QBuffer, QIODevice, QObject, Qt, QTimer, Signal
from PySide6.QtMultimedia import QAudioFormat, QAudioSource, QMediaDevices, QtAudio
from PySide6.QtWidgets import QApplication, QWidget

from automation_studio.ui_qt.global_hotkeys import (
    GlobalHotkeyBinding,
    GlobalRuntimeHotkeyManager,
    _windows_native_hotkey,
    display_runtime_hotkey_sequence,
)


_MAX_SECONDS = 60


def available_input_devices() -> list[str]:
    return list(dict.fromkeys(device.description() for device in QMediaDevices.audioInputs()))


def _recording_wav(data: bytes, audio_format: QAudioFormat) -> Path | None:
    rate = audio_format.sampleRate()
    frame_size = audio_format.bytesPerFrame()
    frames = min(len(data) // frame_size, rate * _MAX_SECONDS)
    if frames * 4 < rate:
        return None
    data = data[:frames * frame_size]
    sample_format = audio_format.sampleFormat()
    formats = QAudioFormat.SampleFormat
    if sample_format == formats.UInt8:
        samples = array("h", ((value - 128) << 8 for value in data))
    elif sample_format == formats.Int32:
        samples = array("h", (value >> 16 for value in array("i", data)))
    elif sample_format == formats.Float:
        samples = array("h", (round(max(-32768, min(32767, value * 32768))) for value in array("f", data)))
    elif sample_format == formats.Int16:
        samples = array("h", data)
    else:
        raise ValueError("麦克风采样格式不受支持。")
    if byteorder != "little":
        samples.byteswap()
    with NamedTemporaryFile(prefix="koyori_ptt_", suffix=".wav", delete=False) as file:
        path = Path(file.name)
        try:
            with wave.open(file, "wb") as wav:
                wav.setparams((audio_format.channelCount(), 2, rate, 0, "NONE", "not compressed"))
                wav.writeframes(samples.tobytes())
        except (OSError, wave.Error):
            file.close()
            path.unlink(missing_ok=True)
            raise
    return path


class KoyoriMicRecorder(QObject):
    limit_reached = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._source = None
        self._buffer = None
        self._format = None
        self._error = QtAudio.Error.NoError
        self._limit = QTimer(self, singleShot=True, interval=_MAX_SECONDS * 1000)
        self._limit.setTimerType(Qt.TimerType.PreciseTimer)
        self._limit.timeout.connect(self._finish_at_limit)

    def start(self, device_name: str = "") -> None:
        self.cancel()
        device = next((item for item in QMediaDevices.audioInputs() if device_name and
                       item.description() == device_name), None)
        if device is None:
            device = QMediaDevices.defaultAudioInput()
        if device.isNull():
            raise RuntimeError("找不到可用麦克风。")
        audio_format = QAudioFormat()
        audio_format.setSampleRate(16_000)
        audio_format.setChannelCount(1)
        audio_format.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        if not device.isFormatSupported(audio_format):
            audio_format = device.preferredFormat()
        if not audio_format.isValid():
            raise RuntimeError("麦克风没有可用的录音格式。")
        self._format = audio_format
        self._buffer = QBuffer(self)
        self._buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        self._source = QAudioSource(device, audio_format, self)
        self._source.start(self._buffer)
        if self._source.error() != QtAudio.Error.NoError:
            error = self._source.error().name
            self.cancel()
            raise RuntimeError(f"无法开始录音（{error}）。")
        self._limit.start()

    def _stop_source(self) -> None:
        self._limit.stop()
        if self._source is not None:
            self._error = self._source.error()
            self._source.stop()
            self._source.deleteLater()
            self._source = None

    def _finish_at_limit(self) -> None:
        self._stop_source()
        self.limit_reached.emit()

    def stop(self) -> Path | None:
        self._stop_source()
        if self._buffer is None:
            return None
        data, audio_format, error = bytes(self._buffer.data()), self._format, self._error
        self.cancel()
        if error != QtAudio.Error.NoError:
            raise RuntimeError(f"录音失败（{error.name}）。")
        return _recording_wav(data, audio_format)

    def cancel(self) -> None:
        self._stop_source()
        if self._buffer is not None:
            self._buffer.close()
            self._buffer.deleteLater()
            self._buffer = None
        self._error = QtAudio.Error.NoError


_PTT_HOTKEY_NATIVE_ID = 0xA920


def _windows_vk_pressed(vk: int) -> bool:
    if sys.platform != "win32" or not vk:
        return False
    return bool(ctypes.windll.user32.GetAsyncKeyState(int(vk)) & 0x8000)


class GlobalPttHotkey(QObject):
    """System-wide hold-to-talk hotkey built on the existing Win32 RegisterHotKey owner."""

    pressed = Signal()
    released = Signal()

    def __init__(
        self,
        shortcut_parent: QWidget,
        parent=None,
        *,
        is_key_down: Callable[[int], bool] = _windows_vk_pressed,
    ) -> None:
        super().__init__(parent)
        self._shortcut_parent = shortcut_parent
        self._is_key_down = is_key_down
        self._manager: GlobalRuntimeHotkeyManager | None = None
        self._vk = 0
        self._held = False
        self._active_key = (False, "")
        self._release_poll = QTimer(self, interval=35)
        self._release_poll.timeout.connect(self._check_released)

    def configure(self, enabled: bool, sequence: str) -> str:
        seq = str(sequence or "").strip()
        key = (bool(enabled), seq)
        if key == self._active_key and (not enabled or not seq or self._manager is not None):
            return self._status_text(seq)
        self.close()
        self._active_key = key
        if not enabled or not seq:
            return "未启用"
        native = _windows_native_hotkey(seq)
        if native is None:
            return f"快捷键格式无效：{seq}"
        app = QApplication.instance()
        if app is None:
            return "未启用"
        binding = GlobalHotkeyBinding(
            action_id="companion.ptt", label="按住说话", sequence=seq,
            native_id=_PTT_HOTKEY_NATIVE_ID, native_modifiers=native[0], native_virtual_key=native[1],
            enabled=True,
        )
        self._vk = native[1]
        self._manager = GlobalRuntimeHotkeyManager(
            app, self._shortcut_parent, bindings=(binding,), prefer_system_wide=True,
        )
        self._manager.triggered.connect(self._on_triggered)
        self._manager.register()
        return self._status_text(seq)

    def _status_text(self, sequence: str) -> str:
        if self._manager is None:
            return "未启用"
        rows = self._manager.status_snapshot().get("bindings", ())
        if not rows:
            return "未启用"
        row = rows[0]
        label = display_runtime_hotkey_sequence(sequence) or sequence
        if not row.get("registered"):
            return f"全局热键 {label} 注册失败（{row.get('error') or '可能被其他程序占用'}）"
        if row.get("system_wide"):
            return f"已启用全局按住说话：{label}（画画/穿透时可直接按住说话）"
        return f"已启用应用内热键：{label}"

    def _on_triggered(self, action_id: str) -> None:
        if action_id != "companion.ptt" or self._held:
            return
        self._held = True
        self.pressed.emit()
        self._release_poll.start()

    def _check_released(self) -> None:
        if not self._held:
            self._release_poll.stop()
            return
        if not self._is_key_down(self._vk):
            self._release_poll.stop()
            self._held = False
            self.released.emit()

    def close(self) -> None:
        self._release_poll.stop()
        was_held = self._held
        self._held = False
        self._vk = 0
        self._active_key = (False, "")
        if self._manager is not None:
            self._manager.unregister()
            self._manager.deleteLater()
            self._manager = None
        if was_held:
            self.released.emit()
