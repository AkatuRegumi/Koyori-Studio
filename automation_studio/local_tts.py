from __future__ import annotations

"""Local TTS presentation adapter and bounded audio lifecycle for EOI2.

This module is deliberately a presentation resource.  It owns one bounded
speech queue and one worker used only to serialize local audio playback.  It
has no Runner, RuntimePlan, input, model, shell-command authority, or general
scheduler semantics.
"""

from collections import deque
from dataclasses import dataclass
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
from typing import Callable, Protocol

from automation_studio.expression_output import (
    ExpressionChannelResult,
    ExpressionKind,
    ExpressionLifecycleState,
    KoyoriExpression,
)

SPEECH_TTS_CHANNEL_ID = "speech.tts"
SPEECH_LIFECYCLE_SCHEMA = "speech_tts_lifecycle_v0_1"
SPEECH_TTS_CONTRACT = (
    "local_tts_single_active_bounded_queue_cancel_interrupt_supersede_expiry_terminal_cleanup_"
    "presentation_only_no_runner_no_runtimeplan_no_input_no_model_no_general_scheduler_v0_1"
)
DEFAULT_MAX_SPEECH_QUEUE = 8
DEFAULT_MAX_SPEECH_HISTORY = 128
DEFAULT_SPEECH_POLL_INTERVAL_S = 0.05

_TERMINAL_STATES = {
    ExpressionLifecycleState.COMPLETED,
    ExpressionLifecycleState.CANCELLED,
    ExpressionLifecycleState.INTERRUPTED,
    ExpressionLifecycleState.EXPIRED,
    ExpressionLifecycleState.SUPERSEDED,
    ExpressionLifecycleState.FAILED,
}


class LocalTTSPlayback(Protocol):
    playback_id: str
    provider_id: str

    def wait(self, timeout_s: float) -> bool:
        ...

    def cancel(self) -> None:
        ...

    def succeeded(self) -> bool:
        ...

    def detail(self) -> str:
        ...


class LocalTTSProvider(Protocol):
    provider_id: str

    def is_available(self) -> bool:
        ...

    def start(self, expression: KoyoriExpression) -> LocalTTSPlayback:
        ...


@dataclass(frozen=True)
class SpeechLifecycleReceipt:
    expression_id: str
    state: ExpressionLifecycleState
    reason: str
    provider_id: str
    queue_position: int
    queued_at_ms: int
    started_at_ms: int
    finished_at_ms: int
    superseded_by: str = ""
    schema: str = SPEECH_LIFECYCLE_SCHEMA
    contract: str = SPEECH_TTS_CONTRACT

    @property
    def terminal(self) -> bool:
        return self.state in _TERMINAL_STATES

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "channel_id": SPEECH_TTS_CHANNEL_ID,
            "expression_id": self.expression_id,
            "state": self.state.value,
            "reason": self.reason,
            "provider_id": self.provider_id,
            "queue_position": self.queue_position,
            "queued_at_ms": self.queued_at_ms,
            "started_at_ms": self.started_at_ms,
            "finished_at_ms": self.finished_at_ms,
            "superseded_by": self.superseded_by,
            "terminal": self.terminal,
            "queue_enabled": True,
            "bounded_queue": True,
            "single_active_speech": True,
            "general_scheduler_enabled": False,
            "direct_runner_authority": False,
            "runtime_plan_authority": False,
            "input_authority": False,
            "model_authority": False,
        }


@dataclass
class _SpeechEntry:
    expression: KoyoriExpression
    state: ExpressionLifecycleState
    reason: str
    queued_at_ms: int
    started_at_ms: int = 0
    finished_at_ms: int = 0
    superseded_by: str = ""
    continues_sentence_queue: bool = False


class _PowerShellPlayback:
    def __init__(self, process: subprocess.Popen[bytes], text_path: Path, *, provider_id: str, playback_id: str) -> None:
        self.process = process
        self.text_path = text_path
        self.provider_id = provider_id
        self.playback_id = playback_id
        self._cleaned = False

    def wait(self, timeout_s: float) -> bool:
        try:
            self.process.wait(timeout=max(0.0, float(timeout_s)))
            self._cleanup_text()
            return True
        except subprocess.TimeoutExpired:
            return False

    def cancel(self) -> None:
        if self.process.poll() is None:
            try:
                self.process.terminate()
                self.process.wait(timeout=1.0)
            except Exception:
                try:
                    self.process.kill()
                    self.process.wait(timeout=1.0)
                except Exception:
                    pass
        self._cleanup_text()

    def succeeded(self) -> bool:
        return self.process.poll() == 0

    def detail(self) -> str:
        if self.process.poll() is None:
            return "powershell_tts_running"
        if self.process.returncode == 0:
            return "powershell_tts_completed"
        try:
            data = self.process.stderr.read() if self.process.stderr is not None else b""
        except Exception:
            data = b""
        text = data.decode("utf-8", errors="replace").strip()
        return text[-800:] if text else f"powershell_tts_exit_{self.process.returncode}"

    def _cleanup_text(self) -> None:
        if self._cleaned:
            return
        self._cleaned = True
        try:
            self.text_path.unlink()
        except OSError:
            pass


class WindowsPowerShellSapiTTSProvider:
    """Windows-local System.Speech provider with no third-party Python package.

    Untrusted expression text is written to a temporary UTF-8 file and never
    interpolated into PowerShell source.  The PowerShell script itself is fixed.
    """

    provider_id = "windows.system_speech.powershell.v0_1"

    def __init__(self, *, voice_name: str = "", rate: int = 0, volume: int = 100, executable: str = "") -> None:
        self.voice_name = str(voice_name or "")
        self.rate = max(-10, min(10, int(rate)))
        self.volume = max(0, min(100, int(volume)))
        self.executable = str(executable or self._resolve_executable())

    @staticmethod
    def _resolve_executable() -> str:
        if os.name != "nt":
            return ""
        system_root = Path(os.environ.get("SystemRoot", r"C:\\Windows"))
        canonical = system_root / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
        if canonical.is_file():
            return str(canonical)
        return str(shutil.which("powershell.exe") or shutil.which("powershell") or "")

    def is_available(self) -> bool:
        return bool(os.name == "nt" and self.executable and Path(self.executable).is_file())

    def start(self, expression: KoyoriExpression) -> LocalTTSPlayback:
        return self._start_speech(expression)

    def _start_speech(self, expression: KoyoriExpression, *, wav_path: Path | None = None) -> LocalTTSPlayback:
        if not self.is_available():
            raise RuntimeError("LOCAL_TTS_WINDOWS_POWERSHELL_UNAVAILABLE")
        fd, raw_path = tempfile.mkstemp(prefix="koyori_tts_", suffix=".txt")
        os.close(fd)
        text_path = Path(raw_path)
        text_path.write_text(expression.text, encoding="utf-8")
        env = os.environ.copy()
        env["KOYORI_TTS_TEXT_PATH"] = str(text_path)
        env["KOYORI_TTS_RATE"] = str(self.rate)
        env["KOYORI_TTS_VOLUME"] = str(self.volume)
        env["KOYORI_TTS_VOICE"] = self.voice_name
        env["KOYORI_TTS_WAV_PATH"] = str(wav_path) if wav_path is not None else ""
        script = (
            "Add-Type -AssemblyName System.Speech; "
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            "try { "
            "$s.Rate = [int]$env:KOYORI_TTS_RATE; "
            "$s.Volume = [int]$env:KOYORI_TTS_VOLUME; "
            "if ($env:KOYORI_TTS_VOICE) { $s.SelectVoice($env:KOYORI_TTS_VOICE) }; "
            "if ($env:KOYORI_TTS_WAV_PATH) { $s.SetOutputToWaveFile($env:KOYORI_TTS_WAV_PATH) }; "
            "$t = [System.IO.File]::ReadAllText($env:KOYORI_TTS_TEXT_PATH, [System.Text.Encoding]::UTF8); "
            "$s.Speak($t) "
            "} finally { $s.Dispose() }"
        )
        creationflags = int(getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            process = subprocess.Popen(
                [
                    self.executable,
                    "-NoLogo",
                    "-NoProfile",
                    "-NonInteractive",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-Command",
                    script,
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                env=env,
                shell=False,
                creationflags=creationflags,
            )
        except Exception:
            try:
                text_path.unlink()
            except OSError:
                pass
            raise
        return _PowerShellPlayback(
            process,
            text_path,
            provider_id=self.provider_id,
            playback_id=f"speech.playback.{expression.expression_id}",
        )


class SpeechLifecycleManager:
    """Bounded single-active speech lifecycle manager.

    This is not a general scheduler.  It accepts only KoyoriExpression speech
    presentations, serializes them through one local TTS provider, and exposes
    explicit cancellation/interruption/supersede/expiry terminals.
    """

    def __init__(
        self,
        provider: LocalTTSProvider,
        *,
        max_queue: int = DEFAULT_MAX_SPEECH_QUEUE,
        max_history: int = DEFAULT_MAX_SPEECH_HISTORY,
        poll_interval_s: float = DEFAULT_SPEECH_POLL_INTERVAL_S,
        now_ms: Callable[[], int] | None = None,
        sentence_pause_ms: int = 0,
    ) -> None:
        if int(max_queue) < 1:
            raise ValueError("max_queue must be >= 1")
        if int(max_history) < int(max_queue) + 1:
            raise ValueError("max_history must be >= max_queue + 1")
        self.provider = provider
        self.max_queue = int(max_queue)
        self.max_history = int(max_history)
        self.poll_interval_s = max(0.01, float(poll_interval_s))
        self.sentence_pause_ms = sentence_pause_ms
        self._now_ms = now_ms or (lambda: int(time.time() * 1000))
        self._condition = threading.Condition()
        self._queue: deque[str] = deque()
        self._entries: dict[str, _SpeechEntry] = {}
        self._active_id = ""
        self._active_playback: LocalTTSPlayback | None = None
        self._closed = False
        self._worker = threading.Thread(target=self._worker_main, name="koyori-speech-tts", daemon=True)
        self._worker.start()

    def configure_sentence_pause(self, pause_ms: int) -> None:
        with self._condition:
            self.sentence_pause_ms = pause_ms
            self._condition.notify_all()

    def submit(
        self, expression: KoyoriExpression, *, continues_sentence_queue: bool = False,
    ) -> SpeechLifecycleReceipt:
        now = int(self._now_ms())
        playback_to_cancel: LocalTTSPlayback | None = None
        with self._condition:
            self._trim_history_locked()
            if self._closed:
                return SpeechLifecycleReceipt(expression.expression_id, ExpressionLifecycleState.FAILED, "speech_manager_closed", self.provider.provider_id, 0, now, 0, now)
            if expression.expression_id in self._entries:
                return self._snapshot_locked(expression.expression_id)
            if expression.expires_at_ms and now >= expression.expires_at_ms:
                self._entries[expression.expression_id] = _SpeechEntry(expression, ExpressionLifecycleState.EXPIRED, "expression_expired_before_speech_queue", now, finished_at_ms=now)
                return self._snapshot_locked(expression.expression_id)

            # Progress/ambient speech is coalescing presentation content.  Newer
            # same-kind queued content supersedes older queued content only.
            if expression.kind in (ExpressionKind.PROGRESS, ExpressionKind.AMBIENT):
                for queued_id in tuple(self._queue):
                    entry = self._entries.get(queued_id)
                    if entry is None or entry.state is not ExpressionLifecycleState.QUEUED:
                        continue
                    if entry.expression.kind is expression.kind and entry.expression.audience == expression.audience:
                        entry.state = ExpressionLifecycleState.SUPERSEDED
                        entry.reason = "superseded_by_newer_same_kind_speech"
                        entry.superseded_by = expression.expression_id
                        entry.finished_at_ms = now

            queue_count = sum(1 for item_id in self._queue if self._entries[item_id].state is ExpressionLifecycleState.QUEUED)
            if queue_count >= self.max_queue:
                self._entries[expression.expression_id] = _SpeechEntry(expression, ExpressionLifecycleState.FAILED, "speech_queue_full", now, finished_at_ms=now)
                return self._snapshot_locked(expression.expression_id)

            active = self._entries.get(self._active_id) if self._active_id else None
            if (
                active is not None
                and active.state is ExpressionLifecycleState.PRESENTING
                and active.expression.interruptible
                and expression.priority > active.expression.priority
            ):
                active.state = ExpressionLifecycleState.INTERRUPTED
                active.reason = f"interrupted_by_higher_priority:{expression.expression_id}"
                active.finished_at_ms = now
                playback_to_cancel = self._active_playback
                self._queue.appendleft(expression.expression_id)
            else:
                self._queue.append(expression.expression_id)
            self._entries[expression.expression_id] = _SpeechEntry(
                expression, ExpressionLifecycleState.QUEUED, "queued_for_local_tts", now,
                continues_sentence_queue=continues_sentence_queue,
            )
            self._condition.notify_all()
            receipt = self._snapshot_locked(expression.expression_id)
        if playback_to_cancel is not None:
            playback_to_cancel.cancel()
        return receipt

    def cancel(self, expression_id: str, *, reason: str = "cancelled_by_user") -> SpeechLifecycleReceipt | None:
        playback: LocalTTSPlayback | None = None
        now = int(self._now_ms())
        with self._condition:
            entry = self._entries.get(str(expression_id))
            if entry is None:
                return None
            if entry.state in _TERMINAL_STATES:
                return self._snapshot_locked(entry.expression.expression_id)
            entry.state = ExpressionLifecycleState.CANCELLED
            entry.reason = str(reason or "cancelled")
            entry.finished_at_ms = now
            if self._active_id == entry.expression.expression_id:
                playback = self._active_playback
            self._condition.notify_all()
            receipt = self._snapshot_locked(entry.expression.expression_id)
        if playback is not None:
            playback.cancel()
        return receipt

    def cancel_all(self, *, reason: str = "speech_cancel_all") -> tuple[SpeechLifecycleReceipt, ...]:
        with self._condition:
            entries = [entry for entry in self._entries.values() if entry.state not in _TERMINAL_STATES]
            now = int(self._now_ms())
            for entry in entries:
                entry.state = ExpressionLifecycleState.CANCELLED
                entry.reason = reason
                entry.finished_at_ms = now
            playback = self._active_playback
            self._condition.notify_all()
            receipts = tuple(self._snapshot_locked(entry.expression.expression_id) for entry in entries)
        if playback is not None:
            playback.cancel()
        return receipts

    def interrupt(self, expression_id: str, *, interrupted_by: str) -> SpeechLifecycleReceipt | None:
        playback: LocalTTSPlayback | None = None
        now = int(self._now_ms())
        with self._condition:
            entry = self._entries.get(str(expression_id))
            if entry is None:
                return None
            if entry.state in _TERMINAL_STATES:
                return self._snapshot_locked(entry.expression.expression_id)
            if not entry.expression.interruptible:
                return self._snapshot_locked(entry.expression.expression_id)
            entry.state = ExpressionLifecycleState.INTERRUPTED
            entry.reason = f"interrupted_by_expression:{str(interrupted_by)}"
            entry.finished_at_ms = now
            if self._active_id == entry.expression.expression_id:
                playback = self._active_playback
            self._condition.notify_all()
            receipt = self._snapshot_locked(entry.expression.expression_id)
        if playback is not None:
            playback.cancel()
        return receipt

    def supersede(self, expression_id: str, *, superseded_by: str) -> SpeechLifecycleReceipt | None:
        playback: LocalTTSPlayback | None = None
        now = int(self._now_ms())
        with self._condition:
            entry = self._entries.get(str(expression_id))
            if entry is None:
                return None
            if entry.state in _TERMINAL_STATES:
                return self._snapshot_locked(entry.expression.expression_id)
            entry.state = ExpressionLifecycleState.SUPERSEDED
            entry.reason = "explicitly_superseded"
            entry.superseded_by = str(superseded_by)
            entry.finished_at_ms = now
            if self._active_id == entry.expression.expression_id:
                playback = self._active_playback
            self._condition.notify_all()
            receipt = self._snapshot_locked(entry.expression.expression_id)
        if playback is not None:
            playback.cancel()
        return receipt

    def snapshot(self, expression_id: str) -> SpeechLifecycleReceipt | None:
        with self._condition:
            if str(expression_id) not in self._entries:
                return None
            return self._snapshot_locked(str(expression_id))

    def wait_for_terminal(self, expression_id: str, *, timeout_s: float = 5.0) -> SpeechLifecycleReceipt:
        deadline = time.monotonic() + max(0.01, float(timeout_s))
        with self._condition:
            while True:
                if str(expression_id) not in self._entries:
                    raise KeyError(expression_id)
                receipt = self._snapshot_locked(str(expression_id))
                if receipt.terminal:
                    return receipt
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(f"SPEECH_TERMINAL_TIMEOUT:{expression_id}:{receipt.state.value}")
                self._condition.wait(timeout=min(remaining, self.poll_interval_s))

    def diagnostics(self) -> dict[str, object]:
        with self._condition:
            queued = [item for item in self._queue if self._entries[item].state is ExpressionLifecycleState.QUEUED]
            return {
                "schema": SPEECH_LIFECYCLE_SCHEMA,
                "contract": SPEECH_TTS_CONTRACT,
                "provider_id": self.provider.provider_id,
                "provider_available": bool(self.provider.is_available()),
                "active_expression_id": self._active_id,
                "queued_expression_ids": queued,
                "queue_depth": len(queued),
                "max_queue": self.max_queue,
                "max_history": self.max_history,
                "retained_record_count": len(self._entries),
                "worker_alive": self._worker.is_alive(),
                "closed": self._closed,
                "single_active_speech": True,
                "general_scheduler_enabled": False,
                "execution_authority": False,
            }

    def close(self, *, timeout_s: float = 2.0) -> None:
        playback: LocalTTSPlayback | None = None
        now = int(self._now_ms())
        with self._condition:
            if not self._closed:
                self._closed = True
                for entry in self._entries.values():
                    if entry.state not in _TERMINAL_STATES:
                        entry.state = ExpressionLifecycleState.CANCELLED
                        entry.reason = "speech_manager_closed"
                        entry.finished_at_ms = now
                playback = self._active_playback
                self._condition.notify_all()
        if playback is not None:
            playback.cancel()
        self._worker.join(timeout=max(0.0, float(timeout_s)))


    def _trim_history_locked(self) -> None:
        if len(self._entries) < self.max_history:
            return
        protected = set(self._queue)
        if self._active_id:
            protected.add(self._active_id)
        removable = [
            key
            for key, value in self._entries.items()
            if key not in protected and value.state in _TERMINAL_STATES
        ]
        while len(self._entries) >= self.max_history and removable:
            self._entries.pop(removable.pop(0), None)

    def _snapshot_locked(self, expression_id: str) -> SpeechLifecycleReceipt:
        entry = self._entries[expression_id]
        queued = [item for item in self._queue if self._entries[item].state is ExpressionLifecycleState.QUEUED]
        position = queued.index(expression_id) + 1 if expression_id in queued else 0
        return SpeechLifecycleReceipt(
            expression_id=entry.expression.expression_id,
            state=entry.state,
            reason=entry.reason,
            provider_id=self.provider.provider_id,
            queue_position=position,
            queued_at_ms=entry.queued_at_ms,
            started_at_ms=entry.started_at_ms,
            finished_at_ms=entry.finished_at_ms,
            superseded_by=entry.superseded_by,
        )

    def _worker_main(self) -> None:
        last_playback_finished_at = 0.0
        last_clause = False
        while True:
            expression: KoyoriExpression | None = None
            with self._condition:
                while not self._closed and not self._queue:
                    self._condition.wait()
                if self._closed and not self._queue:
                    return
                while self._queue:
                    expression_id = self._queue[0]
                    entry = self._entries[expression_id]
                    if entry.continues_sentence_queue:
                        while entry.state is ExpressionLifecycleState.QUEUED:
                            pause = self.sentence_pause_ms / (2000 if last_clause else 1000)
                            remaining = last_playback_finished_at + pause - time.monotonic()
                            if remaining <= 0:
                                break
                            self._condition.wait(timeout=remaining)
                    self._queue.popleft()
                    if entry.state is not ExpressionLifecycleState.QUEUED:
                        continue
                    now = int(self._now_ms())
                    if entry.expression.expires_at_ms and now >= entry.expression.expires_at_ms:
                        entry.state = ExpressionLifecycleState.EXPIRED
                        entry.reason = "expression_expired_while_queued"
                        entry.finished_at_ms = now
                        self._condition.notify_all()
                        continue
                    expression = entry.expression
                    self._active_id = expression_id
                    entry.state = ExpressionLifecycleState.PRESENTING
                    entry.reason = "local_tts_presenting"
                    entry.started_at_ms = now
                    self._condition.notify_all()
                    break
                if expression is None:
                    if self._closed:
                        return
                    continue

            try:
                playback = self.provider.start(expression)
            except Exception as exc:
                with self._condition:
                    entry = self._entries[expression.expression_id]
                    if entry.state is ExpressionLifecycleState.PRESENTING:
                        entry.state = ExpressionLifecycleState.FAILED
                        entry.reason = f"{type(exc).__name__}: {exc}"
                        entry.finished_at_ms = int(self._now_ms())
                    self._active_id = ""
                    self._active_playback = None
                    self._condition.notify_all()
                continue

            with self._condition:
                self._active_playback = playback
                entry = self._entries[expression.expression_id]
                already_terminal = entry.state in _TERMINAL_STATES
            if already_terminal:
                playback.cancel()

            while True:
                if playback.wait(self.poll_interval_s):
                    break
                cancel_due_to_expiry = False
                with self._condition:
                    entry = self._entries[expression.expression_id]
                    now = int(self._now_ms())
                    if entry.state in _TERMINAL_STATES:
                        pass
                    elif expression.expires_at_ms and now >= expression.expires_at_ms:
                        entry.state = ExpressionLifecycleState.EXPIRED
                        entry.reason = "expression_expired_during_speech"
                        entry.finished_at_ms = now
                        cancel_due_to_expiry = True
                    elif self._closed:
                        entry.state = ExpressionLifecycleState.CANCELLED
                        entry.reason = "speech_manager_closed"
                        entry.finished_at_ms = now
                    terminal_now = entry.state in _TERMINAL_STATES
                if terminal_now:
                    playback.cancel()
                    if cancel_due_to_expiry:
                        pass
                    break

            with self._condition:
                entry = self._entries[expression.expression_id]
                last_playback_finished_at = 0.0
                if entry.state not in _TERMINAL_STATES:
                    if playback.succeeded():
                        last_playback_finished_at = time.monotonic()
                        last_clause = expression.text.rstrip().endswith(("，", "、", ","))
                        entry.state = ExpressionLifecycleState.COMPLETED
                        entry.reason = "local_tts_completed"
                    else:
                        entry.state = ExpressionLifecycleState.FAILED
                        entry.reason = playback.detail()
                    entry.finished_at_ms = int(self._now_ms())
                self._active_id = ""
                self._active_playback = None
                self._condition.notify_all()


class SpeechTTSExpressionChannel:
    channel_id = SPEECH_TTS_CHANNEL_ID

    def __init__(self, manager: SpeechLifecycleManager) -> None:
        self.manager = manager

    @staticmethod
    def _channel_result(receipt: SpeechLifecycleReceipt | None, *, missing_detail: str) -> ExpressionChannelResult:
        if receipt is None:
            now = int(time.time() * 1000)
            return ExpressionChannelResult(
                channel_id=SPEECH_TTS_CHANNEL_ID,
                state=ExpressionLifecycleState.FAILED,
                presented=False,
                detail=missing_detail,
                started_at_ms=now,
                finished_at_ms=now,
                queue_enabled=True,
                asynchronous=True,
            )
        return ExpressionChannelResult(
            channel_id=SPEECH_TTS_CHANNEL_ID,
            state=receipt.state,
            presented=receipt.state not in (ExpressionLifecycleState.FAILED, ExpressionLifecycleState.EXPIRED),
            detail=receipt.reason,
            started_at_ms=receipt.started_at_ms or receipt.queued_at_ms,
            finished_at_ms=receipt.finished_at_ms,
            queue_enabled=True,
            asynchronous=True,
            provider_id=receipt.provider_id,
        )

    def present(self, expression: KoyoriExpression) -> ExpressionChannelResult:
        return self._channel_result(
            self.manager.submit(expression),
            missing_detail="speech_submit_missing",
        )

    def snapshot(self, expression_id: str) -> ExpressionChannelResult | None:
        receipt = self.manager.snapshot(expression_id)
        if receipt is None:
            return None
        return self._channel_result(receipt, missing_detail="speech_snapshot_missing")

    def cancel(self, expression_id: str, *, reason: str = "expression_cancelled") -> ExpressionChannelResult:
        return self._channel_result(
            self.manager.cancel(expression_id, reason=reason),
            missing_detail="speech_expression_not_found",
        )

    def interrupt(self, expression_id: str, *, interrupted_by: str) -> ExpressionChannelResult:
        return self._channel_result(
            self.manager.interrupt(expression_id, interrupted_by=interrupted_by),
            missing_detail="speech_expression_not_found",
        )

    def supersede(self, expression_id: str, *, superseded_by: str) -> ExpressionChannelResult:
        return self._channel_result(
            self.manager.supersede(expression_id, superseded_by=superseded_by),
            missing_detail="speech_expression_not_found",
        )


__all__ = [
    "DEFAULT_MAX_SPEECH_HISTORY",
    "DEFAULT_MAX_SPEECH_QUEUE",
    "LocalTTSPlayback",
    "LocalTTSProvider",
    "SPEECH_LIFECYCLE_SCHEMA",
    "SPEECH_TTS_CHANNEL_ID",
    "SPEECH_TTS_CONTRACT",
    "SpeechLifecycleManager",
    "SpeechLifecycleReceipt",
    "SpeechTTSExpressionChannel",
    "WindowsPowerShellSapiTTSProvider",
]
