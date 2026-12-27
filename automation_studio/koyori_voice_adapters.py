"""Synthesis adapters for the existing single-active speech queue."""

from __future__ import annotations

from array import array
from io import BytesIO
from math import ceil, sqrt
from pathlib import Path
from sys import byteorder
from tempfile import NamedTemporaryFile, TemporaryDirectory
from threading import Condition
from time import monotonic
from typing import Callable
from urllib.parse import urlsplit
import wave

from automation_studio.expression_output import KoyoriExpression
from automation_studio.koyori_companion_settings import KoyoriCompanionSettings, post_local_companion_json
from automation_studio.local_tts import LocalTTSPlayback, LocalTTSProvider, WindowsPowerShellSapiTTSProvider
from automation_studio.koyori_managed_audio_worker import ManagedAudioWorker


LIP_SYNC_HZ = 30


def _wav_envelope(wav: bytes) -> tuple[float, tuple[float, ...]]:
    try:
        with wave.open(BytesIO(wav), "rb") as source:
            width, channels, rate, frame_count = (
                source.getsampwidth(), source.getnchannels(), source.getframerate(), source.getnframes()
            )
            if width not in (1, 2) or not frame_count:
                raise ValueError("COMPANION_WAV_PCM_8_OR_16_BIT_REQUIRED")
            pcm = source.readframes(frame_count)
    except (wave.Error, EOFError) as exc:
        raise ValueError("COMPANION_WAV_INVALID") from exc
    if len(pcm) != frame_count * channels * width:
        raise ValueError("COMPANION_WAV_TRUNCATED")

    samples = array("h", pcm) if width == 2 else bytes(pcm)
    if width == 2 and byteorder == "big":
        samples.byteswap()
    center, scale = (128, 128) if width == 1 else (0, 32768)
    levels = []
    for idx in range(ceil(frame_count * LIP_SYNC_HZ / rate)):
        first = idx * rate // LIP_SYNC_HZ * channels
        last = (idx + 1) * rate // LIP_SYNC_HZ * channels
        chunk = samples[first:last]
        levels.append(sqrt(sum((sample - center) ** 2 for sample in chunk) / len(chunk)) / scale if chunk else 0.0)
    return frame_count / rate, tuple(levels)


def _play_windows_wav(path: Path | None) -> None:
    import winsound

    if path is None:
        # PlaySound(NULL, 0) is supported on modern Windows. SND_PURGE isn't.
        winsound.PlaySound(None, 0)
    else:
        winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)


class WavLipSyncPlayback:
    """The speech worker drives wait() and the 30 Hz clock; cancel() can wake it immediately."""

    def __init__(
        self,
        wav: bytes,
        *,
        provider_id: str,
        playback_id: str,
        on_mouth_open: Callable[[float], None] | None = None,
        on_speaking_changed: Callable[[bool], None] | None = None,
        player: Callable[[Path | None], None] = _play_windows_wav,
    ) -> None:
        self._duration, self._levels = _wav_envelope(wav)
        self.provider_id = provider_id
        self.playback_id = playback_id
        self._mouth = on_mouth_open
        self._speaking = on_speaking_changed
        self._player = player
        self._condition = Condition()
        self._started_at: float | None = None
        self._frame = -1
        self._detail = ""
        with NamedTemporaryFile(prefix="koyori_voice_", suffix=".wav", delete=False) as stream:
            self.wav_path = Path(stream.name)
            stream.write(wav)

    def _finish(self, detail: str) -> None:
        self._detail = detail
        try:
            if self._started_at is not None:
                self._player(None)
        except (OSError, RuntimeError) as exc:
            self._detail = f"COMPANION_WAV_STOP_FAILED:{exc}"
        finally:
            self.wav_path.unlink(missing_ok=True)
            self._condition.notify_all()
            if self._mouth is not None:
                self._mouth(0.0)
            if self._speaking is not None and self._started_at is not None:
                self._speaking(False)

    def wait(self, timeout_s: float) -> bool:
        deadline = monotonic() + max(0.0, timeout_s)
        with self._condition:
            if not self._detail and self._started_at is None:
                try:
                    self._player(self.wav_path)
                except (ImportError, OSError, RuntimeError) as exc:
                    self._finish(f"COMPANION_WAV_PLAY_FAILED:{exc}")
                else:
                    self._started_at = monotonic()
                    if self._speaking is not None:
                        self._speaking(True)
            while not self._detail:
                now = monotonic()
                elapsed = now - self._started_at
                if elapsed >= self._duration:
                    self._finish("completed")
                    break
                index = min(int(elapsed * LIP_SYNC_HZ), len(self._levels) - 1)
                if index != self._frame:
                    self._frame = index
                    if self._mouth is not None:
                        self._mouth(self._levels[index])
                next_tick = self._started_at + min(self._duration, (index + 1) / LIP_SYNC_HZ)
                remaining = min(next_tick, deadline) - monotonic()
                if monotonic() >= deadline or self._detail:
                    break
                if remaining > 0:
                    self._condition.wait(remaining)
            return bool(self._detail)

    def cancel(self) -> None:
        with self._condition:
            if not self._detail:
                self._finish("cancelled")

    def succeeded(self) -> bool:
        return self._detail == "completed"

    def detail(self) -> str:
        return self._detail or "playing"


class SapiWavTTSProvider(WindowsPowerShellSapiTTSProvider):
    provider_id = "windows.system_speech.wav"

    def __init__(self, settings: KoyoriCompanionSettings, *,
                 on_status_changed: Callable[[str, str], None] | None = None, **playback_options) -> None:
        super().__init__()
        self.settings = settings
        self.timeout_s = settings.tts_timeout_s
        self._on_status = on_status_changed
        self.playback_options = playback_options

    def _set_status(self, status: str, detail: str = "") -> None:
        if self._on_status is not None:
            self._on_status(status, detail)

    def start(self, expression: KoyoriExpression) -> LocalTTSPlayback:
        self._set_status("synthesizing", "Windows SAPI 合成中…")
        try:
            with TemporaryDirectory(prefix="koyori_sapi_") as directory:
                wav_path = Path(directory) / "speech.wav"
                self.rate = round((self.settings.tts_speed - 1.0) * 10)
                export = self._start_speech(expression, wav_path=wav_path)
                if not export.wait(self.timeout_s):
                    export.cancel()
                    raise TimeoutError("COMPANION_SAPI_SYNTHESIS_TIMEOUT")
                if not export.succeeded():
                    raise RuntimeError(f"COMPANION_SAPI_SYNTHESIS_FAILED:{export.detail()}")
                self._set_status("ready", "Windows SAPI 已就绪")
                return WavLipSyncPlayback(
                    wav_path.read_bytes(), provider_id=self.provider_id,
                    playback_id=f"speech.playback.{expression.expression_id}", **self.playback_options,
                )
        except Exception as exc:
            self._set_status("error", str(exc))
            raise


class GenericLocalHttpWavTTSProvider:
    provider_id = "local.http.wav"

    def __init__(self, settings: KoyoriCompanionSettings, *,
                 on_status_changed: Callable[[str, str], None] | None = None, **playback_options) -> None:
        self.settings = settings
        self._on_status = on_status_changed
        self.playback_options = playback_options

    def _set_status(self, status: str, detail: str = "") -> None:
        if self._on_status is not None:
            self._on_status(status, detail)

    def is_available(self) -> bool:
        return True  # Actual server availability is established by synthesis.

    def _payload(self, text: str) -> dict:
        if urlsplit(self.settings.tts_endpoint).path.rstrip("/").endswith("/v1/audio/speech"):
            return {"input": text, "model": self.settings.tts_model,
                    "voice": self.settings.tts_voice, "response_format": "wav"}
        return {"text": text, "media_type": "wav"}

    def start(self, expression: KoyoriExpression) -> LocalTTSPlayback:
        self._set_status("synthesizing", "正在请求本地语音服务…")
        try:
            wav = post_local_companion_json(self.settings.tts_endpoint, self._payload(expression.text),
                                            timeout_s=self.settings.tts_timeout_s)
            self._set_status("ready", "本地语音服务已就绪")
            return WavLipSyncPlayback(wav, provider_id=self.provider_id,
                                      playback_id=f"speech.playback.{expression.expression_id}", **self.playback_options)
        except Exception as exc:
            self._set_status("error", str(exc))
            raise


class GptSovitsHttpTTSProvider(GenericLocalHttpWavTTSProvider):
    provider_id = "local.gpt_sovits.http"

    def _payload(self, text: str) -> dict:
        return {
            "text": text,
            "text_lang": self.settings.tts_text_lang,
            "ref_audio_path": self.settings.tts_ref_audio_path,
            "prompt_text": self.settings.tts_prompt_text,
            "prompt_lang": self.settings.tts_prompt_lang,
            "speed_factor": self.settings.tts_speed,
            "media_type": "wav",
        }


class ManagedSubprocessWavTTSProvider(ManagedAudioWorker):
    def __init__(self, settings: KoyoriCompanionSettings, *, worker_script: Path | None = None,
                 on_status_changed: Callable[[str, str], None] | None = None, **playback_options) -> None:
        super().__init__("COMPANION_MANAGED_VOICE")
        self.settings = settings
        self._engine = settings.tts_backend.removeprefix("managed_")
        self._label = "GPT-SoVITS v5" if self._engine == "gpt_sovits" else "CosyVoice 3"
        self.provider_id = f"local.{self._engine}.managed"
        self._script = worker_script or Path(__file__).resolve().parents[1] / "integration_workers/koyori_local_voice_worker.py"
        self._on_status = on_status_changed
        self.playback_options = playback_options

    def _set_status(self, status: str, detail: str = "") -> None:
        if self._on_status is not None:
            self._on_status(status, detail)

    def _check_paths(self, settings: KoyoriCompanionSettings, *, require_reference: bool = True) -> None:
        if not Path(settings.tts_managed_python).is_file():
            raise ValueError("COMPANION_MANAGED_VOICE_PYTHON_REQUIRED")
        if not settings.tts_managed_repo_dir or not Path(settings.tts_managed_repo_dir).is_dir():
            raise ValueError("COMPANION_MANAGED_VOICE_REPO_REQUIRED")
        if (self._engine == "cosyvoice" or settings.tts_managed_model_dir) and (
            not settings.tts_managed_model_dir or not Path(settings.tts_managed_model_dir).is_dir()
        ):
            raise ValueError("COMPANION_MANAGED_VOICE_MODEL_DIR_REQUIRED")
        if require_reference and not Path(settings.tts_ref_audio_path).is_file():
            raise ValueError("COMPANION_MANAGED_VOICE_REFERENCE_REQUIRED")

    def is_available(self) -> bool:
        if self._closed:
            return False
        try:
            self._check_paths(self.settings)
        except ValueError as exc:
            self._set_status("error", str(exc))
            return False
        return True

    def _worker_args(self, settings: KoyoriCompanionSettings, *, require_reference: bool = True) -> list[str]:
        self._check_paths(settings, require_reference=require_reference)
        args = [str(Path(settings.tts_managed_python).resolve()), "-u", str(self._script.resolve()),
                "--engine", self._engine, "--repo-dir", str(Path(settings.tts_managed_repo_dir).resolve()),
                "--device", settings.tts_managed_device]
        if settings.tts_managed_model_dir:
            args.extend(("--model-dir", str(Path(settings.tts_managed_model_dir).resolve())))
        return args

    def _synthesize(self, text: str, wav_path: Path) -> dict:
        settings = self.settings
        if self._warm and not Path(settings.tts_ref_audio_path).is_file():
            raise ValueError("COMPANION_MANAGED_VOICE_REFERENCE_REQUIRED")
        request = {"op": "synthesize", "text": text, "output_wav_path": str(wav_path),
                   "ref_audio_path": str(Path(settings.tts_ref_audio_path).resolve()),
                   "prompt_text": settings.tts_prompt_text, "text_lang": settings.tts_text_lang,
                   "prompt_lang": settings.tts_prompt_lang, "speed": settings.tts_speed}
        return self._exchange(request, lambda: self._worker_args(settings),
                              cold_timeout_s=max(settings.tts_timeout_s, 120.0),
                              warm_timeout_s=max(settings.tts_timeout_s, 60.0),
                              failed="SYNTHESIS_FAILED", validate=lambda reply: reply.get("wav_path") == str(wav_path))

    def _model_ready(self, reply: dict) -> None:
        device = {"cuda": "（GPU）", "cpu": "（CPU）"}.get(str(reply.get("device") or "").lower(), "")
        self._set_status("ready", f"{self._label} 模型已就绪{device}")

    def warmup(self) -> None:
        with self._request_lock:
            if self._warm:
                return
            settings = self.settings
            request = {"op": "warmup"}
            if settings.tts_ref_audio_path:
                request["ref_audio_path"] = str(Path(settings.tts_ref_audio_path).resolve())
            self._set_status("loading", f"正在加载 {self._label} 模型（首次加载中）…")
            try:
                reply = self._exchange(request, lambda: self._worker_args(settings, require_reference=False),
                                       cold_timeout_s=max(settings.tts_timeout_s, 120.0),
                                       warm_timeout_s=max(settings.tts_timeout_s, 60.0),
                                       failed="WARMUP_FAILED", validate=lambda result: result.get("device") in {"cuda", "cpu"})
            except (OSError, RuntimeError, ValueError) as exc:
                self._set_status("error", str(exc))
                raise
            self._model_ready(reply)

    def start(self, expression: KoyoriExpression) -> LocalTTSPlayback:
        with self._request_lock, TemporaryDirectory(prefix="koyori_managed_voice_") as directory:
            if self._warm:
                self._set_status("synthesizing", f"正在用 {self._label} 合成语音…")
            else:
                self._set_status("loading", f"正在加载 {self._label} 模型（首次加载中）…")
            wav_path = Path(directory) / "speech.wav"
            try:
                reply = self._synthesize(expression.text, wav_path)
                wav = wav_path.read_bytes()
            except Exception as exc:
                self._set_status("error", str(exc))
                raise
            self._model_ready(reply)
            return WavLipSyncPlayback(wav, provider_id=self.provider_id,
                                      playback_id=f"speech.playback.{expression.expression_id}", **self.playback_options)


def create_companion_tts_provider(
    settings: KoyoriCompanionSettings,
    *,
    on_mouth_open: Callable[[float], None] | None = None,
    on_speaking_changed: Callable[[bool], None] | None = None,
    on_status_changed: Callable[[str, str], None] | None = None,
    player: Callable[[Path | None], None] = _play_windows_wav,
) -> LocalTTSProvider:
    provider = {"sapi": SapiWavTTSProvider, "gpt_sovits_http": GptSovitsHttpTTSProvider,
                "http_wav": GenericLocalHttpWavTTSProvider, "managed_gpt_sovits": ManagedSubprocessWavTTSProvider,
                "managed_cosyvoice": ManagedSubprocessWavTTSProvider}[settings.tts_backend]
    return provider(settings, on_mouth_open=on_mouth_open,
                    on_speaking_changed=on_speaking_changed, on_status_changed=on_status_changed, player=player)
