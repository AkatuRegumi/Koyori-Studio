"""Managed CPU-only speech-to-text for the companion."""

from pathlib import Path
from typing import Callable

from automation_studio.koyori_companion_settings import KoyoriCompanionSettings
from automation_studio.koyori_managed_audio_worker import ManagedAudioWorker


class ManagedSubprocessASRProvider(ManagedAudioWorker):
    def __init__(self, settings: KoyoriCompanionSettings, *, worker_script: Path | None = None,
                 on_status_changed: Callable[[str, str], None] | None = None):
        super().__init__("COMPANION_ASR")
        self.settings = settings
        self._script = worker_script or Path(__file__).resolve().parents[1] / "integration_workers/koyori_local_asr_worker.py"
        self._on_status = on_status_changed
        self._set_status("idle")

    def _set_status(self, status: str, detail: str = "") -> None:
        if self._on_status is not None and not self._closed:
            self._on_status(status, detail)

    def _worker_args(self) -> list[str]:
        python = Path(self.settings.asr_managed_python or self.settings.tts_managed_python)
        if not python.is_file():
            raise ValueError("请选择托管 Python，或在语音合成中配置可复用的 Python。")
        models = Path(self.settings.asr_model_dir)
        if not self.settings.asr_model_dir or not models.is_dir():
            raise ValueError("请选择已下载的 SenseVoiceSmall 模型目录。")
        return [str(python.resolve()), "-u", str(self._script.resolve()),
                "--engine", "sensevoice", "--model-dir", str(models.resolve())]

    def warmup(self) -> None:
        with self._request_lock:
            if self._warm:
                return
            self._set_status("loading")
            try:
                self._exchange({"op": "warmup"}, self._worker_args, cold_timeout_s=120.0, warm_timeout_s=30.0,
                               failed="WARMUP_FAILED", validate=lambda _result: True)
            except (OSError, RuntimeError, ValueError) as exc:
                self._set_status("error", str(exc))
                raise
            self._set_status("ready")

    def transcribe(self, wav_path: str | Path) -> tuple[str, str]:
        with self._request_lock:
            try:
                wav = Path(wav_path).resolve()
                if not wav.is_file():
                    raise ValueError("COMPANION_ASR_RECORDING_REQUIRED")
                self._set_status("transcribing" if self._warm else "loading")
                reply = self._exchange(
                    {"op": "transcribe", "wav_path": str(wav), "language": self.settings.asr_language},
                    self._worker_args, cold_timeout_s=120.0, warm_timeout_s=30.0, failed="TRANSCRIPTION_FAILED",
                    validate=lambda result: isinstance(result.get("text"), str)
                    and isinstance(result.get("emotion_hint"), str),
                )
            except (OSError, RuntimeError, ValueError) as exc:
                self._set_status("error", str(exc))
                raise
            self._set_status("ready")
            return reply["text"], reply["emotion_hint"]
