"""User-local settings and explicitly authored companion data."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass, field, fields
from http.client import HTTPConnection, HTTPException, HTTPResponse
from io import BufferedReader, RawIOBase
import json
import math
import os
from pathlib import Path
import re
from tempfile import mkstemp
from threading import Lock, local as thread_local
from time import monotonic, time, time_ns
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import uuid4


EMOTIONS = ("idle", "happy", "working", "alert", "thinking")
COMPANION_INBOX_EVENTS = frozenset({
    "run_started", "run_completed", "run_failed", "run_stopped", "patch_received", "open_companion",
})
PARTNER_MAX_BYTES = 64 * 1024
VOICE_PRESET_FIELDS = frozenset({"name", "ref_audio_path", "prompt_text", "text_lang", "prompt_lang"})
PARTNER_TEMPLATE = """# PARTNER.md

这份记忆由你维护。对话会读取其中的摘要；你可以随时编辑或清空内容。

## 称呼

## 偏好

## 常玩项目

## 作息与习惯
"""


def resolve_companion_data_dir(base_dir: str | Path | None = None) -> Path:
    if base_dir is not None:
        return Path(base_dir).expanduser().resolve()
    default = Path.home() / ("AppData/Local" if os.name == "nt" else ".local/share")
    local = Path(os.environ.get("LOCALAPPDATA") or default)
    return local / "AutomationStudio" / "companion"


def atomic_write_companion_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, filename = mkstemp(dir=path.parent)
    temporary = Path(filename)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(text.encode("utf-8"))
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def write_companion_json(path: Path, payload: object) -> None:
    atomic_write_companion_text(path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def publish_companion_event(
    event_kind: str, payload: Mapping[str, object] | None = None, *, base_dir: str | Path | None = None,
) -> Path:
    if event_kind not in COMPANION_INBOX_EVENTS:
        raise ValueError("COMPANION_INBOX_EVENT_UNSUPPORTED")
    timestamp = time_ns()
    path = resolve_companion_data_dir(base_dir) / "inbox" / f"{timestamp:020d}-{uuid4().hex}.json"
    write_companion_json(path, {"event_kind": event_kind, "payload": dict(payload or {}),
                                "created_at_ts": timestamp / 1_000_000_000})
    return path


def consume_companion_events(
    *, base_dir: str | Path | None = None, max_age_s: float = 60.0, now_ts: float | None = None,
) -> list[dict]:
    """The single Home instance drains completed inbox files in publication order."""
    inbox = resolve_companion_data_dir(base_dir) / "inbox"
    now = time() if now_ts is None else now_ts
    events = []
    for path in sorted(inbox.glob("*.json")):
        try:
            event = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            event = None
        path.unlink()
        if not isinstance(event, dict):
            continue
        kind, created_at = event.get("event_kind"), event.get("created_at_ts")
        if (isinstance(kind, str) and kind in COMPANION_INBOX_EVENTS and isinstance(event.get("payload"), dict)
                and type(created_at) in (int, float) and math.isfinite(created_at) and now - created_at <= max_age_s):
            events.append(event)
    return events


def require_loopback_url(url: str, *, scheme: str) -> None:
    parts = urlsplit(url)
    if (parts.scheme != scheme or parts.hostname not in {"127.0.0.1", "localhost"}
            or parts.username is not None or parts.password is not None or parts.fragment):
        raise ValueError(f"COMPANION_LOOPBACK_URL_REQUIRED:{scheme}")
    if parts.port == 0 or (scheme == "ws" and parts.port is None):
        raise ValueError("COMPANION_ENDPOINT_PORT_INVALID")


class _NoLocalRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_HTTP_CANCEL_STATE = thread_local()


@contextmanager
def cancellable_local_companion_http(cancelled: Callable[[], bool]) -> Iterator[None]:
    previous = getattr(_HTTP_CANCEL_STATE, "cancelled", None)
    _HTTP_CANCEL_STATE.cancelled = cancelled
    try:
        yield
    finally:
        _HTTP_CANCEL_STATE.cancelled = previous


def post_local_companion_json(endpoint: str, payload: dict, *, timeout_s: float) -> bytes:
    require_loopback_url(endpoint, scheme="http")
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    cancelled = getattr(_HTTP_CANCEL_STATE, "cancelled", None)
    if cancelled is None:
        request = Request(endpoint, data=body, headers={"Content-Type": "application/json"}, method="POST")
        return _read_local_companion_http(request, timeout_s=timeout_s)
    url = urlsplit(endpoint)
    target = url.path or "/"
    if url.query:
        target += "?" + url.query

    def open_response(sock, **kwargs) -> HTTPResponse:
        response = HTTPResponse(sock, **kwargs)
        response.fp = BufferedReader(_LocalStreamRead(sock, response.fp, timeout_s, cancelled))
        return response

    try:
        with closing(HTTPConnection(url.hostname, url.port, timeout=min(1.0, max(0.15, float(timeout_s))))) as connection:
            connection.response_class = open_response
            if cancelled():
                raise InterruptedError("COMPANION_CHAT_CANCELLED")
            connection.request("POST", target, body=body, headers={"Content-Type": "application/json"})
            with connection.getresponse() as response:
                if not 200 <= response.status < 300:
                    raise RuntimeError(f"COMPANION_LOCAL_HTTP_STATUS:{response.status}")
                return response.read()
    except InterruptedError:
        raise
    except (OSError, HTTPException) as exc:
        raise RuntimeError(f"COMPANION_LOCAL_HTTP_UNAVAILABLE:{exc}") from exc


class _LocalStreamRead(RawIOBase):
    def __init__(self, sock, response_file, timeout_s: float, cancelled: Callable[[], bool]) -> None:
        self._sock = sock
        self._response_file = response_file
        self._timeout_s = timeout_s
        self._cancelled = cancelled
        sock.settimeout(min(.15, timeout_s))

    def readable(self) -> bool:
        return True

    def readinto(self, buffer) -> int:
        # Windows can keep a blocking recv pending after shutdown. Poll below
        # HTTP's buffered reader so a read timeout preserves partial HTTP data.
        deadline = monotonic() + self._timeout_s
        while not self._cancelled():
            try:
                return self._sock.recv_into(buffer)
            except TimeoutError:
                if monotonic() >= deadline:
                    raise
        raise InterruptedError("COMPANION_CHAT_CANCELLED")

    def close(self) -> None:
        # The response file keeps the socket alive for Connection: close.
        self._response_file.close()
        super().close()


def stream_local_companion_json(
    endpoint: str, payload: dict, *, timeout_s: float, cancelled: Callable[[], bool],
) -> Iterator[dict]:
    """Read NDJSON over a cancellable direct loopback connection."""
    require_loopback_url(endpoint, scheme="http")
    url = urlsplit(endpoint)
    target = url.path or "/"
    if url.query:
        target += "?" + url.query
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    def open_response(sock, **kwargs) -> HTTPResponse:
        response = HTTPResponse(sock, **kwargs)
        response.fp = BufferedReader(_LocalStreamRead(sock, response.fp, timeout_s, cancelled))
        return response

    # A direct HTTPConnection uses no proxies and never follows redirects.
    try:
        with closing(HTTPConnection(url.hostname, url.port, timeout=timeout_s)) as connection:
            connection.response_class = open_response
            if cancelled():
                raise InterruptedError("COMPANION_CHAT_CANCELLED")
            connection.request("POST", target, body=body, headers={"Content-Type": "application/json"})
            with connection.getresponse() as response:
                if not 200 <= response.status < 300:
                    raise RuntimeError(f"COMPANION_LOCAL_HTTP_STATUS:{response.status}")
                for line in response:
                    if line.strip():
                        yield json.loads(line)
    except (OSError, HTTPException) as exc:
        raise RuntimeError(f"COMPANION_LOCAL_HTTP_UNAVAILABLE:{exc}") from exc


def list_local_chat_models(endpoint: str, *, timeout_s: float = 4.0) -> list[str]:
    require_loopback_url(endpoint, scheme="http")
    url = urlsplit(endpoint)._replace(path="/v1/models", query="").geturl()
    payload = json.loads(_read_local_companion_http(Request(url), timeout_s=timeout_s))
    models = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(models, list):
        raise ValueError("COMPANION_LOCAL_MODEL_LIST_INVALID")
    return list(dict.fromkeys(
        row["id"] for row in models if isinstance(row, dict) and isinstance(row.get("id"), str) and row["id"]
    ))


def local_ollama_chat_endpoint(endpoint: str) -> str | None:
    """Use native chat for Ollama residency controls on the configured loopback origin."""
    require_loopback_url(endpoint, scheme="http")
    parts = urlsplit(endpoint)
    if parts.path.rstrip("/") == "/api/chat":
        return endpoint
    if parts.path.rstrip("/") != "/v1/chat/completions":
        return None
    version_url = parts._replace(path="/api/version", query="").geturl()
    try:
        version = json.loads(_read_local_companion_http(Request(version_url), timeout_s=1.0))
    except (ValueError, RuntimeError):
        return None
    if isinstance(version, dict) and re.fullmatch(r"\d+\.\d+\.\d+(?:[-+][\w.-]+)?", str(version.get("version", ""))):
        return parts._replace(path="/api/chat", query="").geturl()
    return None


def _read_local_companion_http(request: Request, *, timeout_s: float) -> bytes:
    opener = build_opener(ProxyHandler({}), _NoLocalRedirect())
    try:
        with opener.open(request, timeout=timeout_s) as response:
            return response.read()
    except HTTPError as exc:
        exc.close()
        raise RuntimeError(f"COMPANION_LOCAL_HTTP_STATUS:{exc.code}") from exc
    except (URLError, TimeoutError) as exc:
        raise RuntimeError(f"COMPANION_LOCAL_HTTP_UNAVAILABLE:{exc.reason if isinstance(exc, URLError) else exc}") from exc


VTS_MOTION_PRESETS = {
    "calm": (0.65, 0.70),
    "balanced": (1.0, 1.0),
    "lively": (1.50, 1.35),
}


@dataclass
class KoyoriCompanionSettings:
    pet_enabled: bool = False
    avatar_pack_dir: str = ""
    bubble_enabled: bool = True
    proactive_run_narration: bool = True
    tts_enabled: bool = False
    tts_backend: str = "sapi"
    tts_endpoint: str = "http://127.0.0.1:9880/tts"
    tts_ref_audio_path: str = ""
    tts_prompt_text: str = ""
    tts_text_lang: str = "zh"
    tts_prompt_lang: str = "zh"
    tts_timeout_s: float = 20.0
    tts_model: str = "tts-1"
    tts_voice: str = "alloy"
    tts_speed: float = 1.0
    tts_sentence_pause_ms: int = 120
    tts_managed_python: str = ""
    tts_managed_repo_dir: str = ""
    tts_managed_model_dir: str = ""
    tts_managed_device: str = "auto"
    vts_enabled: bool = False
    vts_ws_url: str = "ws://127.0.0.1:8001"
    vts_emotion_hotkeys: dict[str, str] = field(default_factory=dict)
    vts_lip_sync_enabled: bool = True
    vts_autonomous_motion_enabled: bool = True
    vts_cursor_gaze_enabled: bool = True
    vts_motion_preset: str = "balanced"
    vts_motion_amplitude: float = 1.0
    vts_motion_frequency: float = 1.0
    vts_spout_enabled: bool = False
    vts_spout_sender_name: str = ""
    vts_spout_height: int = 380
    pet_click_through: bool = False
    chat_backend: str = "brain_provider"
    chat_provider_id: str = ""
    chat_model_id: str = ""
    local_chat_endpoint: str = "http://127.0.0.1:11434/v1/chat/completions"
    local_chat_model: str = ""
    local_chat_light_model: str = ""
    local_chat_profile: str = "primary"
    voice_presets: list[dict[str, str]] = field(default_factory=list)
    local_vision_model: str = ""
    local_chat_keep_alive: str = "3m"
    auto_warmup_on_start: bool = False
    local_chat_disable_thinking: bool = False
    proactive_checkin_enabled: bool = False
    focus_mode: bool = False
    music_companion_enabled: bool = False
    music_track_bubble_enabled: bool = True
    proactive_checkin_interval_min: int = 20
    proactive_checkin_watch_window: bool = False
    asr_enabled: bool = False
    asr_backend: str = "managed_sensevoice"
    asr_managed_python: str = ""
    asr_model_dir: str = ""
    asr_language: str = "auto"
    asr_input_device: str = ""
    asr_auto_send: bool = True
    asr_ptt_hotkey: str = "F8"
    blueprint_draft_dir: str = ""
    pinned_capabilities: list[dict[str, str]] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not isinstance(self.pinned_capabilities, list) or len(self.pinned_capabilities) > 12:
            raise ValueError("COMPANION_PINNED_CAPABILITY_LIMIT")
        pins = {}
        for pin in self.pinned_capabilities:
            if (not isinstance(pin, dict) or pin.keys() != {"capability_id", "revision"}
                    or any(not isinstance(value, str) or not value.strip() for value in pin.values())):
                raise ValueError("COMPANION_PINNED_CAPABILITY_INVALID")
            identity = pin["capability_id"].strip(), pin["revision"].strip()
            pins[identity] = {"capability_id": identity[0], "revision": identity[1]}
        self.pinned_capabilities = list(pins.values())
        flags = (self.pet_enabled, self.bubble_enabled, self.proactive_run_narration,
                 self.tts_enabled, self.vts_enabled, self.vts_lip_sync_enabled,
                 self.vts_autonomous_motion_enabled, self.vts_cursor_gaze_enabled,
                 self.vts_spout_enabled, self.pet_click_through,
                 self.asr_enabled, self.asr_auto_send, self.auto_warmup_on_start,
                 self.local_chat_disable_thinking, self.proactive_checkin_enabled,
                 self.proactive_checkin_watch_window, self.focus_mode,
                 self.music_companion_enabled, self.music_track_bubble_enabled)
        if any(type(flag) is not bool for flag in flags):
            raise ValueError("COMPANION_SETTINGS_FLAG_INVALID")
        if self.tts_backend not in {"sapi", "gpt_sovits_http", "http_wav", "managed_gpt_sovits", "managed_cosyvoice"}:
            raise ValueError("COMPANION_TTS_BACKEND_INVALID")
        if type(self.tts_speed) not in (int, float) or not 0.75 <= self.tts_speed <= 1.35:
            raise ValueError("COMPANION_TTS_SPEED_INVALID")
        if type(self.tts_sentence_pause_ms) is not int or not 0 <= self.tts_sentence_pause_ms <= 800:
            raise ValueError("COMPANION_TTS_SENTENCE_PAUSE_INVALID")
        if self.vts_motion_preset not in (*VTS_MOTION_PRESETS, "custom"):
            raise ValueError("COMPANION_VTS_MOTION_PRESET_INVALID")
        if (type(self.vts_motion_amplitude) not in (int, float) or not 0.3 <= self.vts_motion_amplitude <= 2.0
                or type(self.vts_motion_frequency) not in (int, float) or not 0.5 <= self.vts_motion_frequency <= 2.0):
            raise ValueError("COMPANION_VTS_MOTION_SCALE_INVALID")
        if self.vts_motion_preset != "custom":
            self.vts_motion_amplitude, self.vts_motion_frequency = VTS_MOTION_PRESETS[self.vts_motion_preset]
        if self.tts_managed_device not in {"auto", "cpu"}:
            raise ValueError("COMPANION_TTS_DEVICE_INVALID")
        if self.chat_backend not in {"brain_provider", "local_openai_http"}:
            raise ValueError("COMPANION_CHAT_BACKEND_INVALID")
        if self.local_chat_profile not in ("primary", "light") or not isinstance(self.local_chat_light_model, str):
            raise ValueError("COMPANION_LOCAL_CHAT_PROFILE_INVALID")
        if self.asr_backend != "managed_sensevoice":
            raise ValueError("COMPANION_ASR_BACKEND_INVALID")
        if any(not isinstance(value, str) for value in
               (self.asr_managed_python, self.asr_model_dir, self.asr_language,
                self.asr_input_device, self.asr_ptt_hotkey)):
            raise ValueError("COMPANION_ASR_SETTINGS_INVALID")
        if not math.isfinite(self.tts_timeout_s) or self.tts_timeout_s <= 0:
            raise ValueError("COMPANION_TTS_TIMEOUT_INVALID")
        if not isinstance(self.local_vision_model, str) or not isinstance(self.local_chat_keep_alive, str):
            raise ValueError("COMPANION_LOCAL_VISION_SETTINGS_INVALID")
        if not isinstance(self.voice_presets, list) or len(self.voice_presets) > 32:
            raise ValueError("COMPANION_VOICE_PRESET_LIMIT")
        names = set()
        for preset in self.voice_presets:
            if (not isinstance(preset, dict) or preset.keys() != VOICE_PRESET_FIELDS
                    or any(not isinstance(value, str) for value in preset.values())):
                raise ValueError("COMPANION_VOICE_PRESET_FIELDS_INVALID")
            name = preset["name"].strip()
            if not name or name in names:
                raise ValueError("COMPANION_VOICE_PRESET_NAME_INVALID")
            names.add(name)
        require_loopback_url(self.tts_endpoint, scheme="http")
        require_loopback_url(self.local_chat_endpoint, scheme="http")
        require_loopback_url(self.vts_ws_url, scheme="ws")
        if not isinstance(self.vts_spout_sender_name, str):
            raise ValueError("COMPANION_SPOUT_SENDER_INVALID")
        if not isinstance(self.blueprint_draft_dir, str):
            raise ValueError("COMPANION_BLUEPRINT_DRAFT_DIR_INVALID")
        if type(self.vts_spout_height) is not int or not 160 <= self.vts_spout_height <= 960:
            raise ValueError("COMPANION_SPOUT_HEIGHT_INVALID")
        if type(self.proactive_checkin_interval_min) is not int or not 5 <= self.proactive_checkin_interval_min <= 180:
            raise ValueError("COMPANION_CHECKIN_INTERVAL_INVALID")

    @classmethod
    def load(cls, base_dir: str | Path | None = None) -> KoyoriCompanionSettings:
        path = resolve_companion_data_dir(base_dir) / "companion_settings.json"
        if not path.exists():
            return cls()
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("COMPANION_SETTINGS_OBJECT_REQUIRED")
        return cls(**{item.name: payload[item.name] for item in fields(cls) if item.name in payload})

    def save(self, base_dir: str | Path | None = None) -> None:
        self.__post_init__()
        write_companion_json(resolve_companion_data_dir(base_dir) / "companion_settings.json", asdict(self))

    def active_local_chat_model(self) -> str:
        if self.local_chat_profile == "light" and self.local_chat_light_model.strip():
            return self.local_chat_light_model.strip()
        return self.local_chat_model


@dataclass(frozen=True)
class PartnerMemoryEntry:
    line: int
    section: str
    text: str


class PartnerMemoryStore:
    def __init__(self, base_dir: str | Path | None = None) -> None:
        self.path = resolve_companion_data_dir(base_dir) / "PARTNER.md"
        self._lock = Lock()

    def _read_unlocked(self) -> str:
        if not self.path.exists():
            self._write_unlocked(PARTNER_TEMPLATE)
        with self.path.open("rb") as stream:
            data = stream.read(PARTNER_MAX_BYTES + 1)
        if len(data) > PARTNER_MAX_BYTES:
            raise ValueError("COMPANION_PARTNER_MEMORY_TOO_LARGE")
        return data.decode("utf-8-sig")

    def read_text(self) -> str:
        with self._lock:
            return self._read_unlocked()

    def _write_unlocked(self, content: str) -> None:
        if len(content.encode("utf-8")) > PARTNER_MAX_BYTES:
            raise ValueError("COMPANION_PARTNER_MEMORY_TOO_LARGE")
        atomic_write_companion_text(self.path, content)

    def write_text(self, content: str) -> None:
        with self._lock:
            self._write_unlocked(content)

    @staticmethod
    def _entry_spans(lines):
        section, fence = "", ""
        for index, line in enumerate(lines):
            stripped = line.lstrip()
            if stripped.startswith(("```", "~~~")):
                if not fence:
                    fence = stripped[:3]
                elif stripped.startswith(fence) and not stripped.strip(fence[0] + " \t\r\n"):
                    fence = ""
                continue
            if fence:
                continue
            if re.match(r"#{1,6}\s", line):
                section = line.lstrip("#").strip()
            if line.startswith("- ") and line[2:].strip():
                end = index + 1
                while end < len(lines) and lines[end].startswith("  ") and lines[end].strip():
                    end += 1
                parts = [line[2:].rstrip("\r\n"), *(item[2:].rstrip("\r\n") for item in lines[index + 1:end])]
                yield PartnerMemoryEntry(index, section, "\n".join(parts)), end

    def read_entries(self) -> tuple[str, tuple[PartnerMemoryEntry, ...]]:
        with self._lock:
            content = self._read_unlocked()
            return content, tuple(entry for entry, _ in self._entry_spans(content.splitlines(keepends=True)))

    def review_drafts(self):
        """Suggest exact duplicates, opposing preferences and explicitly stale notes."""
        if not self.path.exists():
            return []
        _, entries = self.read_entries()
        drafts, seen = [], {}
        for entry in entries:
            text = " ".join(entry.text.casefold().split()).rstrip("。.")
            opposite = re.match(r"^(.*?)(不?)(喜欢|希望|想要|习惯)(.+)$", text)
            if text in seen:
                drafts.append(("重复", entry, seen[text]))
            elif opposite and (other := seen.get(
                opposite[1] + ("" if opposite[2] else "不") + opposite[3] + opposite[4]
            )):
                drafts.append(("偏好可能冲突", entry, other))
            elif re.search(r"已过期|已作废|不再适用|已失效", text):
                drafts.append(("可能已过时", entry, None))
            seen[text] = entry
        return drafts

    def update_entry(self, entry: PartnerMemoryEntry, text: str | None, *, merge_from: PartnerMemoryEntry | None = None) -> None:
        """Edit one exact Markdown item, or delete that item when text is None."""
        if text is not None and not text.strip():
            raise ValueError("记忆条目不能为空")
        with self._lock:
            lines = self._read_unlocked().splitlines(keepends=True)
            spans = dict(self._entry_spans(lines))
            if entry not in spans or (merge_from and merge_from not in spans):
                raise ValueError("记忆条目已变化，请刷新后再编辑")
            end = spans[entry]
            if merge_from:
                if merge_from.line < end or text is None:
                    raise ValueError("请选择前一条作为合并目标并确认合并内容")
                del lines[merge_from.line:spans[merge_from]]
            if text is None:
                del lines[entry.line:end]
            else:
                first, last = lines[entry.line], lines[end - 1]
                separator = first[len(first.rstrip("\r\n")):] or "\n"
                ending = last[len(last.rstrip("\r\n")):]
                lines[entry.line:end] = ["- " + (separator + "  ").join(text.strip().splitlines()) + ending]
            self._write_unlocked("".join(lines))

    def append_note(self, section: str, note: str) -> None:
        section, note = section.strip(), note.strip()
        if not section or len(section.splitlines()) != 1 or not note:
            raise ValueError("COMPANION_PARTNER_NOTE_INVALID")
        heading = f"## {section}"
        bullet = "- " + note.replace("\n", "\n  ")
        with self._lock:
            lines = self._read_unlocked().splitlines()
            if heading in lines:
                start = lines.index(heading) + 1
                end = next((idx for idx in range(start, len(lines))
                            if lines[idx].startswith(("# ", "## "))), len(lines))
                while end > start and not lines[end - 1].strip():
                    end -= 1
                lines.insert(end, bullet)
            else:
                lines.extend(("", heading, "", bullet))
            self._write_unlocked("\n".join(lines).rstrip() + "\n")


@dataclass(frozen=True)
class CompanionReminder:
    reminder_id: str
    message: str
    trigger_at_ts: float
    fired_at_ts: float | None = None


class CompanionReminderStore:
    def __init__(self, base_dir: str | Path | None = None) -> None:
        self.path = resolve_companion_data_dir(base_dir) / "reminders.json"
        self._lock = Lock()

    def _read(self) -> list[CompanionReminder]:
        if not self.path.exists():
            return []
        return [CompanionReminder(**row) for row in json.loads(self.path.read_text(encoding="utf-8"))]

    def _write(self, reminders: list[CompanionReminder]) -> None:
        write_companion_json(self.path, [asdict(reminder) for reminder in reminders])

    def add_reminder(self, message: str, *, trigger_at_ts: float) -> CompanionReminder:
        if not message.strip() or not math.isfinite(trigger_at_ts):
            raise ValueError("COMPANION_REMINDER_INVALID")
        reminder = CompanionReminder(uuid4().hex, message.strip(), trigger_at_ts)
        with self._lock:
            self._write([*self._read(), reminder])
        return reminder

    def list_reminders(self, include_fired: bool = False) -> tuple[CompanionReminder, ...]:
        with self._lock:
            reminders = self._read()
        return tuple(reminder for reminder in sorted(reminders, key=lambda row: row.trigger_at_ts)
                     if include_fired or reminder.fired_at_ts is None)

    def cancel_reminder(self, reminder_id: str) -> bool:
        with self._lock:
            reminders = self._read()
            keep = [row for row in reminders if row.reminder_id != reminder_id or row.fired_at_ts is not None]
            if len(keep) == len(reminders):
                return False
            self._write(keep)
        return True

    def pop_due_reminders(self, now_ts: float | None = None) -> tuple[CompanionReminder, ...]:
        now = time() if now_ts is None else now_ts
        with self._lock:
            reminders = self._read()
            due = {}
            for idx, row in enumerate(reminders):
                if row.fired_at_ts is None and row.trigger_at_ts <= now:
                    due[idx] = CompanionReminder(row.reminder_id, row.message, row.trigger_at_ts, now)
            if due:
                self._write([due.get(idx, row) for idx, row in enumerate(reminders)])
        return tuple(sorted(due.values(), key=lambda row: row.trigger_at_ts))
