"""Shared read-only Windows system-audio perception and media-session owner.

This module is the single read-only owner for system output audio features
(WASAPI loopback RMS, spectral bands, transient onset, beat pulse) and Windows
System Media Transport Controls (SMTC) now-playing metadata.

It serves both:
- Companion music listening (VTS / desktop pet rhythm motion & track context), and
- Future Blueprint / SceneState audio-cue nodes via ``AudioFeatureFrame``,
  ``AudioCueRule``, ``evaluate_audio_cue()``, and ``wait_for_cue()``.

Read-only perception only: this module owns no Runner, RuntimePlan, input
authority, model execution, or audio recording to disk.
"""
from __future__ import annotations

import base64
from collections import deque
import ctypes
from dataclasses import dataclass
import json
import math
import os
import subprocess
from threading import Condition, Event, Lock, Thread
import time
from typing import Any, Callable, Mapping
import uuid

import numpy as np

SYSTEM_AUDIO_PERCEPTION_SCHEMA = "system_audio_feature_frame_v0_1"
AUDIO_CUE_RULE_SCHEMA = "system_audio_cue_rule_v0_1"
NOW_PLAYING_MEDIA_SCHEMA = "system_now_playing_media_v0_1"
SYSTEM_AUDIO_PERCEPTION_CONTRACT = (
    "read_only_shared_wasapi_loopback_spectral_beat_and_smtc_now_playing_owner_"
    "no_disk_recording_no_runner_no_runtimeplan_no_input_v0_1"
)

_AUDCLNT_SHAREMODE_SHARED = 0
_AUDCLNT_STREAMFLAGS_LOOPBACK = 0x00020000
_AUDCLNT_BUFFERFLAGS_SILENT = 0x00000002
_COINIT_MULTITHREADED = 0x0
_CLSCTX_ALL = 23

_SMTC_POWERSHELL_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime | Out-Null
[void][Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager, Windows.Media.Control, ContentType=WindowsRuntime]
$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]
function Await-WinRt($task, $resultType) {
    $netTask = $asTaskGeneric.MakeGenericMethod($resultType).Invoke($null, @($task))
    if (-not $netTask.Wait(1500)) { return $null }
    return $netTask.Result
}
$mgr = Await-WinRt ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager]::RequestAsync()) ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager])
$sess = if ($mgr) { $mgr.GetCurrentSession() } else { $null }
if (-not $sess) {
    Write-Output '{}'
    exit 0
}
$info = $sess.GetPlaybackInfo()
$props = Await-WinRt ($sess.TryGetMediaPropertiesAsync()) ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionMediaProperties])
$obj = @{
    app_id = [string]$sess.SourceAppUserModelId
    playback_status = if ($info) { [string]$info.PlaybackStatus } else { '' }
    title = if ($props) { [string]$props.Title } else { '' }
    artist = if ($props) { [string]$props.Artist } else { '' }
    album = if ($props) { [string]$props.AlbumTitle } else { '' }
}
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Write-Output ($obj | ConvertTo-Json -Compress)
"""


@dataclass(frozen=True, slots=True)
class AudioFeatureFrame:
    """Immutable read-only audio feature snapshot (audio sibling of FrameSnapshot)."""

    frame_id: int
    captured_at_monotonic: float
    sample_rate: int
    channels: int
    rms: float
    peak: float
    low_band_energy: float
    mid_band_energy: float
    high_band_energy: float
    onset_strength: float
    beat_pulse: float
    dominant_freq_hz: float
    silent: bool
    source: str = "wasapi_loopback"

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": SYSTEM_AUDIO_PERCEPTION_SCHEMA,
            "frame_id": int(self.frame_id),
            "captured_at_monotonic": float(self.captured_at_monotonic),
            "sample_rate": int(self.sample_rate),
            "channels": int(self.channels),
            "rms": float(self.rms),
            "peak": float(self.peak),
            "low_band_energy": float(self.low_band_energy),
            "mid_band_energy": float(self.mid_band_energy),
            "high_band_energy": float(self.high_band_energy),
            "onset_strength": float(self.onset_strength),
            "beat_pulse": float(self.beat_pulse),
            "dominant_freq_hz": float(self.dominant_freq_hz),
            "silent": bool(self.silent),
            "source": str(self.source),
        }


@dataclass(frozen=True, slots=True)
class AudioCueRule:
    """Generic, game-agnostic audio cue matcher for Blueprint/SceneState consumers."""

    rule_id: str = "audio_cue"
    band: str = "any"  # "any" | "low" | "mid" | "high"
    min_rms: float = 0.05
    min_onset: float = 0.0
    min_band_energy: float = 0.0
    freq_min_hz: float = 0.0
    freq_max_hz: float = 0.0

    def __post_init__(self) -> None:
        if self.band not in {"any", "low", "mid", "high"}:
            raise ValueError("AUDIO_CUE_RULE_BAND_INVALID")
        if self.min_rms < 0 or self.min_onset < 0 or self.min_band_energy < 0:
            raise ValueError("AUDIO_CUE_RULE_THRESHOLD_INVALID")
        if self.freq_min_hz < 0 or self.freq_max_hz < 0:
            raise ValueError("AUDIO_CUE_RULE_FREQ_INVALID")
        if self.freq_max_hz > 0 and self.freq_min_hz > self.freq_max_hz:
            raise ValueError("AUDIO_CUE_RULE_FREQ_RANGE_INVALID")


def evaluate_audio_cue(frame: AudioFeatureFrame, rule: AudioCueRule) -> dict[str, Any]:
    """Deterministically evaluate one AudioFeatureFrame against a generic AudioCueRule."""
    band_value = {
        "any": max(frame.low_band_energy, frame.mid_band_energy, frame.high_band_energy),
        "low": frame.low_band_energy,
        "mid": frame.mid_band_energy,
        "high": frame.high_band_energy,
    }[rule.band]
    freq_ok = True
    if rule.freq_min_hz > 0 and frame.dominant_freq_hz < rule.freq_min_hz:
        freq_ok = False
    if rule.freq_max_hz > 0 and frame.dominant_freq_hz > rule.freq_max_hz:
        freq_ok = False
    matched = (
        not frame.silent
        and frame.rms >= rule.min_rms
        and frame.onset_strength >= rule.min_onset
        and band_value >= rule.min_band_energy
        and freq_ok
    )
    score_parts = [frame.rms]
    if rule.min_band_energy > 0:
        score_parts.append(band_value)
    if rule.min_onset > 0:
        score_parts.append(frame.onset_strength)
    score = min(1.0, max(0.0, sum(score_parts) / len(score_parts))) if matched else 0.0
    return {
        "schema": AUDIO_CUE_RULE_SCHEMA,
        "rule_id": rule.rule_id,
        "matched": bool(matched),
        "score": float(score),
        "band": rule.band,
        "band_energy": float(band_value),
        "rms": float(frame.rms),
        "onset_strength": float(frame.onset_strength),
        "dominant_freq_hz": float(frame.dominant_freq_hz),
        "frame_id": int(frame.frame_id),
        "captured_at_monotonic": float(frame.captured_at_monotonic),
    }


@dataclass(frozen=True, slots=True)
class NowPlayingMedia:
    """Read-only Windows SMTC currently playing media snapshot."""

    title: str = ""
    artist: str = ""
    album: str = ""
    app_id: str = ""
    playback_status: str = ""
    captured_at_monotonic: float = 0.0

    @property
    def is_playing(self) -> bool:
        return self.playback_status.casefold() == "playing"

    @property
    def display_label(self) -> str:
        title = self.title.strip()
        artist = self.artist.strip()
        if title and artist:
            return f"{title} - {artist}"
        return title or artist

    @property
    def track_key(self) -> tuple[str, str]:
        return (self.title.strip(), self.artist.strip())

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": NOW_PLAYING_MEDIA_SCHEMA,
            "title": self.title,
            "artist": self.artist,
            "album": self.album,
            "app_id": self.app_id,
            "playback_status": self.playback_status,
            "display_label": self.display_label,
            "is_playing": self.is_playing,
            "captured_at_monotonic": float(self.captured_at_monotonic),
        }


def read_windows_now_playing(*, timeout_s: float = 2.5, stop_event: Event | None = None) -> NowPlayingMedia:
    """Read current Windows SMTC media metadata without popping a console window."""
    if os.name != "nt":
        return NowPlayingMedia(captured_at_monotonic=time.monotonic())
    if stop_event is not None and stop_event.is_set():
        return NowPlayingMedia(captured_at_monotonic=time.monotonic())
    encoded = base64.b64encode(_SMTC_POWERSHELL_SCRIPT.encode("utf-16le")).decode("ascii")
    flags = int(getattr(subprocess, "CREATE_NO_WINDOW", 0))
    cmd = ["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded]
    timeout = max(0.5, float(timeout_s))
    try:
        if stop_event is None:
            completed = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                creationflags=flags,
            )
            returncode = completed.returncode
            stdout_text = completed.stdout or ""
        else:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                creationflags=flags,
            )
            deadline = time.monotonic() + timeout
            try:
                while True:
                    if stop_event.is_set():
                        proc.kill()
                        proc.wait(timeout=0.5)
                        return NowPlayingMedia(captured_at_monotonic=time.monotonic())
                    remaining = deadline - time.monotonic()
                    if remaining <= 0.0:
                        proc.kill()
                        proc.wait(timeout=0.5)
                        return NowPlayingMedia(captured_at_monotonic=time.monotonic())
                    try:
                        proc.wait(timeout=min(0.02, remaining))
                        break
                    except subprocess.TimeoutExpired:
                        continue
                raw_bytes = proc.stdout.read() if proc.stdout is not None else b""
                returncode = int(proc.returncode or 0)
                stdout_text = raw_bytes.decode("utf-8", errors="replace")
            finally:
                if proc.stdout is not None:
                    try:
                        proc.stdout.close()
                    except OSError:
                        pass
                if proc.poll() is None:
                    try:
                        proc.kill()
                        proc.wait(timeout=0.5)
                    except (OSError, subprocess.SubprocessError):
                        pass
    except (OSError, subprocess.SubprocessError):
        return NowPlayingMedia(captured_at_monotonic=time.monotonic())
    if returncode != 0:
        return NowPlayingMedia(captured_at_monotonic=time.monotonic())
    raw = stdout_text.strip()
    if not raw or raw == "{}":
        return NowPlayingMedia(captured_at_monotonic=time.monotonic())
    try:
        payload = json.loads(raw.splitlines()[-1])
    except (json.JSONDecodeError, IndexError, ValueError):
        return NowPlayingMedia(captured_at_monotonic=time.monotonic())
    if not isinstance(payload, Mapping):
        return NowPlayingMedia(captured_at_monotonic=time.monotonic())
    return NowPlayingMedia(
        title=str(payload.get("title", "") or "").strip()[:120],
        artist=str(payload.get("artist", "") or "").strip()[:120],
        album=str(payload.get("album", "") or "").strip()[:120],
        app_id=str(payload.get("app_id", "") or "").strip()[:120],
        playback_status=str(payload.get("playback_status", "") or "").strip()[:32],
        captured_at_monotonic=time.monotonic(),
    )


class AudioFeatureAnalyzer:
    """Deterministic spectral-band, onset, and smooth beat-pulse analyzer."""

    def __init__(self, *, sample_rate: int = 48000, channels: int = 2, source: str = "wasapi_loopback") -> None:
        self.sample_rate = max(8000, int(sample_rate))
        self.channels = max(1, int(channels))
        self.source = str(source or "wasapi_loopback")
        self._frame_id = 0
        self._window = deque(maxlen=2048)
        self._baseline_low = 0.002
        self._baseline_total = 0.002
        self._beat_pulse = 0.0
        self._last_mono = 0.0

    def analyze(self, mono_samples: np.ndarray, *, now_monotonic: float | None = None) -> AudioFeatureFrame:
        now = time.monotonic() if now_monotonic is None else float(now_monotonic)
        dt = max(0.005, min(0.25, now - self._last_mono)) if self._last_mono > 0 else 0.033
        self._last_mono = now
        self._frame_id += 1

        samples = np.asarray(mono_samples, dtype=np.float32).reshape(-1)
        if samples.size == 0:
            self._beat_pulse *= math.exp(-dt / 0.16)
            return AudioFeatureFrame(
                frame_id=self._frame_id, captured_at_monotonic=now,
                sample_rate=self.sample_rate, channels=self.channels,
                rms=0.0, peak=0.0, low_band_energy=0.0, mid_band_energy=0.0, high_band_energy=0.0,
                onset_strength=0.0, beat_pulse=float(self._beat_pulse), dominant_freq_hz=0.0,
                silent=True, source=self.source,
            )

        rms = float(min(1.0, math.sqrt(float(np.mean(samples * samples)))))
        peak = float(min(1.0, float(np.max(np.abs(samples)))))
        silent = rms < 1e-4

        if samples.size >= 2048:
            buf = samples[-2048:]
            self._window.clear()
            self._window.extend(buf.tolist())
        else:
            self._window.extend(samples.tolist())
            buf = np.asarray(self._window, dtype=np.float32)

        n = buf.size
        if silent or n < 64:
            self._baseline_low = max(0.0012, self._baseline_low * 0.94)
            self._baseline_total = max(0.0012, self._baseline_total * 0.94)
            self._beat_pulse *= math.exp(-dt / 0.15)
            return AudioFeatureFrame(
                frame_id=self._frame_id, captured_at_monotonic=now,
                sample_rate=self.sample_rate, channels=self.channels,
                rms=rms, peak=peak, low_band_energy=0.0, mid_band_energy=0.0, high_band_energy=0.0,
                onset_strength=0.0, beat_pulse=float(self._beat_pulse), dominant_freq_hz=0.0,
                silent=silent, source=self.source,
            )

        windowed = buf * np.hanning(n).astype(np.float32)
        # Normalize FFT bins so Parseval sum of squared magnitudes matches signal energy
        # regardless of band width (a narrowband 4kHz game chime vs a wide low band).
        norm = max(1.0, float(np.sqrt(np.sum(np.hanning(n).astype(np.float32) ** 2) * n)))
        spectrum = np.abs(np.fft.rfft(windowed)) / norm
        freqs = np.fft.rfftfreq(n, d=1.0 / self.sample_rate)

        def _band(lo: float, hi: float) -> float:
            mask = (freqs >= lo) & (freqs < hi)
            if not np.any(mask):
                return 0.0
            val = float(math.sqrt(2.0 * float(np.sum(spectrum[mask] ** 2)))) * 2.0
            return min(1.0, max(0.0, val))

        low = _band(20.0, 250.0)
        mid = _band(250.0, 2000.0)
        high = _band(2000.0, 8000.0)

        # Dominant frequency above DC
        if spectrum.size > 2:
            dom_idx = int(np.argmax(spectrum[1:])) + 1
            dominant_freq = float(freqs[dom_idx])
        else:
            dominant_freq = 0.0

        # Adaptive onset: compare current low/total energy to running baseline
        # with a low floor so quiet evening playback still produces musical beats.
        drive = 0.65 * low + 0.35 * mid
        ratio = drive / max(0.0012, self._baseline_low)
        total_ratio = rms / max(0.0012, self._baseline_total)
        onset = min(1.0, max(0.0, max(ratio - 1.15, total_ratio - 1.22) * 0.95))

        # Decay baseline slower than transients so beats stand out cleanly
        alpha = min(0.25, dt * 1.8)
        self._baseline_low = (1.0 - alpha) * self._baseline_low + alpha * max(0.001, drive)
        self._baseline_total = (1.0 - alpha) * self._baseline_total + alpha * max(0.001, rms)

        # Smooth decaying beat envelope for fluid motion
        self._beat_pulse = max(self._beat_pulse * math.exp(-dt / 0.16), onset)

        return AudioFeatureFrame(
            frame_id=self._frame_id,
            captured_at_monotonic=now,
            sample_rate=self.sample_rate,
            channels=self.channels,
            rms=rms,
            peak=peak,
            low_band_energy=low,
            mid_band_energy=mid,
            high_band_energy=high,
            onset_strength=float(onset),
            beat_pulse=float(min(1.0, self._beat_pulse)),
            dominant_freq_hz=dominant_freq,
            silent=False,
            source=self.source,
        )


def _make_guid(text: str):
    from ctypes import wintypes

    class _GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", wintypes.DWORD),
            ("Data2", wintypes.WORD),
            ("Data3", wintypes.WORD),
            ("Data4", ctypes.c_ubyte * 8),
        ]

    g = _GUID()
    ctypes.memmove(ctypes.byref(g), uuid.UUID(text).bytes_le, 16)
    return g


class _WAVEFORMATEX(ctypes.Structure):
    _fields_ = [
        ("wFormatTag", ctypes.c_uint16),
        ("nChannels", ctypes.c_uint16),
        ("nSamplesPerSec", ctypes.c_uint32),
        ("nAvgBytesPerSec", ctypes.c_uint32),
        ("nBlockAlign", ctypes.c_uint16),
        ("wBitsPerSample", ctypes.c_uint16),
        ("cbSize", ctypes.c_uint16),
    ]


def _vtable_call(ptr: ctypes.c_void_p, index: int, restype, *argtypes):
    vtbl = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    fn = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vtbl[index])
    return lambda *args: fn(ptr, *args)


class _WasapiLoopbackStream:
    """Zero-dependency Win32 WASAPI shared loopback reader via ctypes COM."""

    def __init__(self) -> None:
        if os.name != "nt":
            raise RuntimeError("WASAPI_WINDOWS_ONLY")
        from ctypes import wintypes

        self._ole32 = ctypes.windll.ole32
        self._com_init = False
        self._enum_ptr = ctypes.c_void_p()
        self._dev_ptr = ctypes.c_void_p()
        self._ac_ptr = ctypes.c_void_p()
        self._cap_ptr = ctypes.c_void_p()
        self._wfx_ptr = ctypes.POINTER(_WAVEFORMATEX)()
        self._started = False
        self.sample_rate = 48000
        self.channels = 2
        self.bits_per_sample = 32
        self.block_align = 8

        try:
            hr = self._ole32.CoInitializeEx(None, _COINIT_MULTITHREADED)
            # S_OK (0) or S_FALSE (1) both require matching CoUninitialize.
            if hr in (0, 1):
                self._com_init = True
            clsid_enum = _make_guid("{BCDE0395-E52F-467C-8E3D-C4579291692E}")
            iid_enum = _make_guid("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
            iid_ac = _make_guid("{1CB9AD4C-DBFA-4c32-B178-C2F568A703B2}")
            iid_cap = _make_guid("{C8ADBD64-E71E-48a0-A4DE-185C395CD317}")

            hr = self._ole32.CoCreateInstance(
                ctypes.byref(clsid_enum), None, _CLSCTX_ALL, ctypes.byref(iid_enum), ctypes.byref(self._enum_ptr)
            )
            if hr != 0:
                raise RuntimeError(f"WASAPI_ENUMERATOR_FAILED:{hr:#x}")
            hr = _vtable_call(
                self._enum_ptr, 4, ctypes.c_long, ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)
            )(0, 0, ctypes.byref(self._dev_ptr))
            if hr != 0:
                raise RuntimeError(f"WASAPI_DEFAULT_ENDPOINT_FAILED:{hr:#x}")
            hr = _vtable_call(
                self._dev_ptr, 3, ctypes.c_long, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)
            )(ctypes.byref(iid_ac), _CLSCTX_ALL, None, ctypes.byref(self._ac_ptr))
            if hr != 0:
                raise RuntimeError(f"WASAPI_ACTIVATE_FAILED:{hr:#x}")
            hr = _vtable_call(
                self._ac_ptr, 8, ctypes.c_long, ctypes.POINTER(ctypes.POINTER(_WAVEFORMATEX))
            )(ctypes.byref(self._wfx_ptr))
            if hr != 0 or not self._wfx_ptr:
                raise RuntimeError(f"WASAPI_MIX_FORMAT_FAILED:{hr:#x}")
            wfx = self._wfx_ptr.contents
            self.sample_rate = int(wfx.nSamplesPerSec or 48000)
            self.channels = max(1, int(wfx.nChannels or 2))
            self.bits_per_sample = int(wfx.wBitsPerSample or 32)
            self.block_align = max(1, int(wfx.nBlockAlign or (self.channels * self.bits_per_sample // 8)))

            hr = _vtable_call(
                self._ac_ptr, 3, ctypes.c_long, ctypes.c_int, wintypes.DWORD, ctypes.c_longlong,
                ctypes.c_longlong, ctypes.c_void_p, ctypes.c_void_p
            )(_AUDCLNT_SHAREMODE_SHARED, _AUDCLNT_STREAMFLAGS_LOOPBACK, 1_000_000, 0, self._wfx_ptr, None)
            if hr != 0:
                raise RuntimeError(f"WASAPI_INITIALIZE_FAILED:{hr:#x}")
            hr = _vtable_call(
                self._ac_ptr, 14, ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)
            )(ctypes.byref(iid_cap), ctypes.byref(self._cap_ptr))
            if hr != 0:
                raise RuntimeError(f"WASAPI_CAPTURE_SERVICE_FAILED:{hr:#x}")
            hr = _vtable_call(self._ac_ptr, 10, ctypes.c_long)()
            if hr != 0:
                raise RuntimeError(f"WASAPI_START_FAILED:{hr:#x}")
            self._started = True
        except Exception:
            self.close()
            raise

    def read_mono(self) -> np.ndarray:
        from ctypes import wintypes

        chunks: list[np.ndarray] = []
        pkt = wintypes.UINT(0)
        hr = _vtable_call(self._cap_ptr, 5, ctypes.c_long, ctypes.POINTER(wintypes.UINT))(ctypes.byref(pkt))
        if hr != 0:
            raise RuntimeError(f"WASAPI_PACKET_SIZE_FAILED:{hr:#x}")
        while pkt.value > 0:
            data_ptr = ctypes.c_void_p()
            nframes = wintypes.UINT(0)
            flags = wintypes.DWORD(0)
            hr = _vtable_call(
                self._cap_ptr, 3, ctypes.c_long, ctypes.POINTER(ctypes.c_void_p),
                ctypes.POINTER(wintypes.UINT), ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p, ctypes.c_void_p
            )(ctypes.byref(data_ptr), ctypes.byref(nframes), ctypes.byref(flags), None, None)
            if hr != 0:
                raise RuntimeError(f"WASAPI_GET_BUFFER_FAILED:{hr:#x}")
            try:
                count = int(nframes.value)
                if count > 0:
                    if flags.value & _AUDCLNT_BUFFERFLAGS_SILENT or not data_ptr.value:
                        chunks.append(np.zeros(count, dtype=np.float32))
                    else:
                        nbytes = count * self.block_align
                        raw = (ctypes.c_char * nbytes).from_address(data_ptr.value)
                        if self.bits_per_sample == 32:
                            arr = np.frombuffer(raw, dtype=np.float32)
                        elif self.bits_per_sample == 16:
                            arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
                        else:
                            arr = np.zeros(count * self.channels, dtype=np.float32)
                        if self.channels > 1 and arr.size >= count * self.channels:
                            arr = arr[: count * self.channels].reshape(count, self.channels).mean(axis=1)
                        else:
                            arr = arr[:count].copy()
                        chunks.append(arr.astype(np.float32, copy=False))
            finally:
                _vtable_call(self._cap_ptr, 4, ctypes.c_long, wintypes.UINT)(nframes.value)
            pkt.value = 0
            hr = _vtable_call(self._cap_ptr, 5, ctypes.c_long, ctypes.POINTER(wintypes.UINT))(ctypes.byref(pkt))
            if hr != 0:
                break
        if not chunks:
            return np.zeros(0, dtype=np.float32)
        return chunks[0] if len(chunks) == 1 else np.concatenate(chunks)

    def close(self) -> None:
        if self._started and self._ac_ptr.value:
            try:
                _vtable_call(self._ac_ptr, 11, ctypes.c_long)()
            except Exception:
                pass
            self._started = False
        for ptr_name in ("_cap_ptr", "_ac_ptr", "_dev_ptr", "_enum_ptr"):
            ptr = getattr(self, ptr_name)
            if ptr.value:
                try:
                    _vtable_call(ptr, 2, ctypes.c_ulong)()
                except Exception:
                    pass
                ptr.value = None
        if self._wfx_ptr:
            try:
                self._ole32.CoTaskMemFree(self._wfx_ptr)
            except Exception:
                pass
            self._wfx_ptr = ctypes.POINTER(_WAVEFORMATEX)()
        if self._com_init:
            try:
                self._ole32.CoUninitialize()
            except Exception:
                pass
            self._com_init = False


class SystemAudioPerceptionService:
    """Shared read-only audio + SMTC service for Companion and Blueprint observers."""

    def __init__(
        self,
        *,
        stream_factory: Callable[[], Any] | None = None,
        media_reader: Callable[[], NowPlayingMedia] | None = None,
        poll_interval_s: float = 0.033,
        media_poll_interval_s: float = 4.0,
    ) -> None:
        self._stream_factory = stream_factory or _WasapiLoopbackStream
        self._media_reader = media_reader or read_windows_now_playing
        self._poll_interval_s = max(0.01, float(poll_interval_s))
        self._media_poll_interval_s = max(0.5, float(media_poll_interval_s))
        self._lock = Lock()
        self._cond = Condition(self._lock)
        self._stop = Event()
        self._audio_thread: Thread | None = None
        self._media_thread: Thread | None = None
        self._audio_subs: dict[int, Callable[[AudioFeatureFrame], None]] = {}
        self._media_subs: dict[int, Callable[[NowPlayingMedia], None]] = {}
        self._next_token = 0
        self._latest_frame: AudioFeatureFrame | None = None
        self._latest_media = NowPlayingMedia()
        self._error = ""
        self._running = False

    def subscribe_audio(self, callback: Callable[[AudioFeatureFrame], None]) -> int:
        with self._lock:
            self._next_token += 1
            token = self._next_token
            self._audio_subs[token] = callback
            return token

    def unsubscribe_audio(self, token: int) -> None:
        with self._lock:
            self._audio_subs.pop(token, None)

    def subscribe_media(self, callback: Callable[[NowPlayingMedia], None]) -> int:
        with self._lock:
            self._next_token += 1
            token = self._next_token
            self._media_subs[token] = callback
            return token

    def unsubscribe_media(self, token: int) -> None:
        with self._lock:
            self._media_subs.pop(token, None)

    def latest_frame(self) -> AudioFeatureFrame | None:
        with self._lock:
            return self._latest_frame

    def latest_media(self) -> NowPlayingMedia:
        with self._lock:
            return self._latest_media

    def last_error(self) -> str:
        with self._lock:
            return self._error

    def start(self, *, enable_media: bool = True) -> None:
        with self._lock:
            if self._running:
                return
            self._stop.clear()
            self._error = ""
            self._running = True
            self._audio_thread = Thread(target=self._audio_loop, name="koyori-system-audio", daemon=True)
            self._audio_thread.start()
            if enable_media:
                self._media_thread = Thread(target=self._media_loop, name="koyori-system-media", daemon=True)
                self._media_thread.start()

    def stop(self) -> None:
        with self._lock:
            self._stop.set()
            self._running = False
            audio_t, media_t = self._audio_thread, self._media_thread
            self._audio_thread = self._media_thread = None
            self._cond.notify_all()
        deadline = time.monotonic() + 2.0
        for worker in (audio_t, media_t):
            if worker is not None and worker.is_alive():
                remaining = deadline - time.monotonic()
                if remaining > 0.0:
                    worker.join(timeout=remaining)

    def close(self) -> None:
        self.stop()
        with self._lock:
            self._audio_subs.clear()
            self._media_subs.clear()

    def wait_for_cue(self, rule: AudioCueRule, *, timeout_s: float = 5.0) -> dict[str, Any]:
        """Read-only cue wait primitive ready for future Blueprint audio.wait_cue nodes."""
        deadline = time.monotonic() + max(0.05, float(timeout_s))
        seen_id = 0
        with self._cond:
            while True:
                frame = self._latest_frame
                if frame is not None and frame.frame_id != seen_id:
                    seen_id = frame.frame_id
                    verdict = evaluate_audio_cue(frame, rule)
                    if verdict["matched"]:
                        return verdict
                remaining = deadline - time.monotonic()
                if remaining <= 0 or self._stop.is_set():
                    if frame is not None:
                        return evaluate_audio_cue(frame, rule)
                    return {
                        "schema": AUDIO_CUE_RULE_SCHEMA,
                        "rule_id": rule.rule_id,
                        "matched": False,
                        "score": 0.0,
                        "band": rule.band,
                        "band_energy": 0.0,
                        "rms": 0.0,
                        "onset_strength": 0.0,
                        "dominant_freq_hz": 0.0,
                        "frame_id": 0,
                        "captured_at_monotonic": time.monotonic(),
                    }
                self._cond.wait(timeout=min(0.1, remaining))

    def _publish_frame(self, frame: AudioFeatureFrame) -> None:
        with self._cond:
            self._latest_frame = frame
            subs = tuple(self._audio_subs.values())
            self._cond.notify_all()
        for callback in subs:
            try:
                callback(frame)
            except Exception:
                pass

    def _audio_loop(self) -> None:
        stream = None
        try:
            stream = self._stream_factory()
            analyzer = AudioFeatureAnalyzer(
                sample_rate=int(getattr(stream, "sample_rate", 48000)),
                channels=int(getattr(stream, "channels", 2)),
                source=str(getattr(stream, "source", "wasapi_loopback")),
            )
            while not self._stop.is_set():
                samples = stream.read_mono()
                frame = analyzer.analyze(samples)
                self._publish_frame(frame)
                self._stop.wait(self._poll_interval_s)
        except Exception as exc:
            with self._lock:
                self._error = f"{type(exc).__name__}: {exc}"
        finally:
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass

    def _media_loop(self) -> None:
        last_key = None
        while not self._stop.is_set():
            if self._media_reader is read_windows_now_playing:
                media = read_windows_now_playing(stop_event=self._stop)
            else:
                media = self._media_reader()
            if self._stop.is_set():
                break
            key = (media.title, media.artist, media.album, media.playback_status)
            with self._lock:
                self._latest_media = media
                subs = tuple(self._media_subs.values())
            if key != last_key:
                last_key = key
                for callback in subs:
                    try:
                        callback(media)
                    except Exception:
                        pass
            self._stop.wait(self._media_poll_interval_s)


_SHARED_LOCK = Lock()
_SHARED_SERVICE: SystemAudioPerceptionService | None = None


def get_shared_system_audio_service() -> SystemAudioPerceptionService:
    """Process-local shared read-only audio owner for Companion and Blueprint consumers."""
    global _SHARED_SERVICE
    with _SHARED_LOCK:
        if _SHARED_SERVICE is None:
            _SHARED_SERVICE = SystemAudioPerceptionService()
        return _SHARED_SERVICE


__all__ = [
    "AUDIO_CUE_RULE_SCHEMA",
    "AudioCueRule",
    "AudioFeatureAnalyzer",
    "AudioFeatureFrame",
    "NOW_PLAYING_MEDIA_SCHEMA",
    "NowPlayingMedia",
    "SYSTEM_AUDIO_PERCEPTION_CONTRACT",
    "SYSTEM_AUDIO_PERCEPTION_SCHEMA",
    "SystemAudioPerceptionService",
    "evaluate_audio_cue",
    "get_shared_system_audio_service",
    "read_windows_now_playing",
]
