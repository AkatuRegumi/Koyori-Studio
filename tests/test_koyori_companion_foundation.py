from contextlib import contextmanager
from base64 import b64decode
from dataclasses import replace
from hashlib import sha256
from importlib import import_module
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO, StringIO
import json
from pathlib import Path
from random import Random
import socket
import struct
import sys
from textwrap import dedent
from threading import Event, Thread
from time import monotonic, sleep, time
from types import SimpleNamespace
import wave

import pytest
from PIL import Image
from websockets.sync.server import serve

from automation_studio.expression_output import ExpressionKind, ExpressionLifecycleState, KoyoriExpression
from automation_studio import koyori_companion_service
from automation_studio.koyori_asr_adapters import ManagedSubprocessASRProvider
from automation_studio.koyori_companion_service import KoyoriCompanionService
from automation_studio.koyori_companion_settings import (
    CompanionReminderStore, KoyoriCompanionSettings, PARTNER_MAX_BYTES, PartnerMemoryStore, VTS_MOTION_PRESETS,
    list_local_chat_models, resolve_companion_data_dir,
)
from automation_studio.koyori_voice_adapters import (
    LIP_SYNC_HZ, ManagedSubprocessWavTTSProvider, WavLipSyncPlayback, create_companion_tts_provider,
)
from automation_studio.local_tts import SpeechLifecycleManager
from automation_studio.persona_profile import DEFAULT_PERSONA_ID, PersonaProfileStore
from automation_studio.vts_autonomous_motion import VtsAutonomousMotion
from automation_studio.vtube_studio_bridge import VTubeStudioBridge
from integration_workers.koyori_local_asr_worker import _parse_sensevoice_output
from integration_workers import koyori_local_asr_worker, koyori_local_voice_worker
from integration_workers.koyori_local_voice_worker import (
    _cosyvoice_call, _language, _prepare_gpt_sovits_reference, _pronounce_text,
)


REGRESSION_META = {
    "tiers": ("focused",),
    "area": "desktop_companion",
    "serial": True,
    "parallel_safe": False,
    "writes": ("tmp_path",),
    "source_chain": True,
    "materializes_shared_artifact": False,
}


def _wav(duration=0.22, *, width=2):
    stream = BytesIO()
    with wave.open(stream, "wb") as output:
        output.setparams((1, width, 12_000, 0, "NONE", "not compressed"))
        signal = struct.pack("<h", 16384) if width == 2 else bytes([192])
        output.writeframes(signal * int(12_000 * duration))
    return stream.getvalue()


def _until(predicate, *, timeout=4):
    deadline = monotonic() + timeout
    while not predicate() and monotonic() < deadline:
        sleep(0.01)
    assert predicate()


@contextmanager
def _http_server(reply):
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            self._respond(body)

        def do_GET(self):
            self._respond(None)

        def _respond(self, body):
            calls.append((self.path, body))
            status, headers, content = reply(self.path, body)
            self.send_response(status)
            for key, value in headers.items():
                self.send_header(key, value)
            self.end_headers()
            if isinstance(content, bytes):
                self.wfile.write(content)
            else:
                chunked = headers.get("Transfer-Encoding") == "chunked"
                for chunk in content:
                    self.wfile.write(f"{len(chunk):x}\r\n".encode() + chunk + b"\r\n" if chunked else chunk)
                    self.wfile.flush()
                if chunked:
                    self.wfile.write(b"0\r\n\r\n")

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = Thread(target=server.serve_forever, kwargs={"poll_interval": .02}, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}", calls
        finally:
            server.shutdown()
            worker.join()


@contextmanager
def _vts_server(*, permit_auth=None):
    calls = []
    state = {"token": "test-token", "model": "模型一", "approve": True, "expressions": set()}

    def handle(connection):
        for raw in connection:
            request = json.loads(raw)
            kind, data = request["messageType"], request["data"]
            assert request["apiName"] == "VTubeStudioPublicAPI" and request["apiVersion"] == "1.0"
            calls.append((kind, data))
            match kind:
                case "AuthenticationTokenRequest":
                    if permit_auth is not None:
                        assert permit_auth.wait(3)
                    response = {"authenticationToken": state["token"]}
                case "AuthenticationRequest":
                    response = {"authenticated": state["approve"] and data["authenticationToken"] == state["token"]}
                case "HotkeysInCurrentModelRequest":
                    response = {
                        "modelName": state["model"], "modelLoaded": True,
                        "availableHotkeys": [
                            {"name": "Smile", "hotkeyID": "smile-id", "type": "ToggleExpression"},
                            {"name": "Bounce", "hotkeyID": "bounce-id", "type": "TriggerAnimation", "file": "bounce.motion3.json"},
                            {"name": "Change Model", "hotkeyID": "model-id", "type": "ChangeVTSModel"},
                        ],
                    }
                case "ExpressionStateRequest":
                    assert data == {"details": True}
                    response = {"expressions": [
                        {"name": "Smile", "file": "smile.exp3.json", "active": "smile.exp3.json" in state["expressions"],
                         "usedInHotkeys": [{"name": "Smile", "id": "smile-id"}]},
                        {"name": "Think", "file": "think.exp3.json", "active": "think.exp3.json" in state["expressions"],
                         "usedInHotkeys": []},
                    ]}
                case "ExpressionActivationRequest":
                    (state["expressions"].add if data["active"] else state["expressions"].discard)(data["expressionFile"])
                    response = {}
                case "InjectParameterDataRequest" | "HotkeyTriggerRequest":
                    response = {}
                case _:
                    pytest.fail(f"Unexpected VTS request {kind}")
            connection.send(json.dumps({
                "messageType": kind.removesuffix("Request") + "Response",
                "requestID": request["requestID"], "data": response,
            }))

    with serve(handle, "127.0.0.1", 0) as server:
        port = server.socket.getsockname()[1]
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"ws://127.0.0.1:{port}", calls, state
        finally:
            server.shutdown()
            worker.join()


def _persona_store(directory):
    store = PersonaProfileStore(directory)
    store.put_profile(
        persona_id=DEFAULT_PERSONA_ID, display_name="小夜", summary="喜欢简短自然的交流。",
        traits=["warm"], interaction_style={"tone": "formal", "user_address": "队长"}, values=["honesty"],
        provenance={"source_kind": "user_approved", "source_id": "test.manual", "evidence_refs": []},
        expected_repository_revision=0, expected_profile_revision=0,
    )
    return store


def test_settings_partner_memory_and_reminders_use_user_directory(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    directory = tmp_path / "AutomationStudio" / "companion"
    assert resolve_companion_data_dir() == directory
    settings = KoyoriCompanionSettings(tts_enabled=True, vts_emotion_hotkeys={"alert": "Bell"})
    settings.save()
    assert KoyoriCompanionSettings.load() == settings

    partner = PartnerMemoryStore()
    assert "## 作息与习惯" in partner.read_text()
    partner.append_note("称呼", "叫我队长")
    partner.append_note("称呼", "用中文")
    partner.append_note("项目备忘", "周末校对录像")
    text = partner.read_text()
    assert text.count("## 称呼") == 1
    assert text.index("- 叫我队长") < text.index("- 用中文") < text.index("## 偏好")
    assert "## 项目备忘\n\n- 周末校对录像" in text
    with pytest.raises(ValueError, match="PARTNER_MEMORY_TOO_LARGE"):
        partner.write_text("x" * (PARTNER_MAX_BYTES + 1))
    assert partner.read_text() == text
    partner.write_text("## 偏好\n\n- 徒步\n")
    assert partner.path.read_text(encoding="utf-8") == partner.read_text()

    reminders = CompanionReminderStore()
    removed = reminders.add_reminder("撤销这条", trigger_at_ts=10)
    due = reminders.add_reminder("看录像", trigger_at_ts=20)
    later = reminders.add_reminder("散步", trigger_at_ts=30)
    assert reminders.cancel_reminder(removed.reminder_id)
    assert not reminders.pop_due_reminders(19)
    fired, = reminders.pop_due_reminders(20)
    assert fired.reminder_id == due.reminder_id and fired.fired_at_ts == 20
    reopened = CompanionReminderStore()
    assert not reopened.pop_due_reminders(20)
    assert reopened.list_reminders() == (later,)
    assert reopened.list_reminders(include_fired=True) == (fired, later)
    assert set(p.name for p in directory.iterdir()) == {"companion_settings.json", "reminders.json", "PARTNER.md"}


@pytest.mark.parametrize(("backend", "path", "request_fields", "width"), [
    ("gpt_sovits_http", "/tts", {
        "text": "你好", "text_lang": "zh", "ref_audio_path": "sample.wav",
        "prompt_text": "参考文本", "prompt_lang": "zh", "media_type": "wav", "speed_factor": 1.25,
    }, 2),
    ("http_wav", "/v1/audio/speech", {
        "input": "你好", "model": "cosyvoice", "voice": "test-voice", "response_format": "wav",
    }, 1),
    ("http_wav", "/synthesize", {"text": "你好", "media_type": "wav"}, 2),
])
def test_http_tts_pcm_and_natural_audio_lifecycle(tmp_path, monkeypatch, backend, path, request_fields, width):
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("NO_PROXY", "")
    levels, plays, speaking = [], [], []
    with _http_server(lambda *_args: (200, {"Content-Type": "audio/wav"}, _wav(width=width))) as (base, calls):
        settings = KoyoriCompanionSettings(tts_backend=backend, tts_endpoint=base + path,
                                          tts_ref_audio_path="sample.wav", tts_prompt_text="参考文本",
                                          tts_model="cosyvoice", tts_voice="test-voice", tts_speed=1.25)
        provider = create_companion_tts_provider(settings,
                                                  on_mouth_open=lambda level: levels.append((monotonic(), level)),
                                                  on_speaking_changed=speaking.append, player=plays.append)
        speech = SpeechLifecycleManager(provider)
        try:
            expression = KoyoriExpression.create(kind=ExpressionKind.REPLY, text="你好")
            speech.submit(expression)
            receipt = speech.wait_for_terminal(expression.expression_id)
            assert receipt.state == ExpressionLifecycleState.COMPLETED
        finally:
            speech.close()
    assert calls == [(path, request_fields)]
    assert speaking == [True, False]
    assert plays[-1] is None and not plays[0].exists()
    assert len(levels) >= 5 and all(level == 0.5 for _, level in levels[:-1]) and levels[-1][1] == 0.0
    assert levels[-1][0] - levels[0][0] >= .18


def test_local_http_rejects_remote_redirect_and_invalid_pcm():
    with pytest.raises(ValueError, match="COMPANION_LOOPBACK_URL_REQUIRED"):
        KoyoriCompanionSettings(tts_endpoint="http://example.invalid/audio")
    with pytest.raises(ValueError, match="COMPANION_LOOPBACK_URL_REQUIRED"):
        KoyoriCompanionSettings(local_chat_endpoint="http://localhost@example.invalid/chat")

    def reply(path, _body):
        if path == "/redirect":
            return 307, {"Location": "/invalid"}, b""
        return 200, {}, b"not a WAV"

    expression = KoyoriExpression.create(kind=ExpressionKind.REPLY, text="测试")
    with _http_server(reply) as (base, calls):
        settings = KoyoriCompanionSettings(tts_backend="http_wav", tts_endpoint=base + "/redirect")
        with pytest.raises(RuntimeError, match="COMPANION_LOCAL_HTTP_STATUS:307"):
            create_companion_tts_provider(settings).start(expression)
        assert [path for path, _ in calls] == ["/redirect"]
        with pytest.raises(ValueError, match="COMPANION_WAV_INVALID"):
            create_companion_tts_provider(replace(settings, tts_endpoint=base + "/invalid")).start(expression)


def test_local_model_list_same_origin_no_proxies_or_redirects(monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("NO_PROXY", "")
    models = {"data": [{"id": "gemma3:4b"}, {"id": "qwen3:8b"}, {"id": "gemma3:4b"}]}
    with _http_server(lambda *_: (200, {}, json.dumps(models).encode())) as (base, calls):
        assert list_local_chat_models(base + "/v1/chat/completions?unused=1") == ["gemma3:4b", "qwen3:8b"]
        assert calls == [("/v1/models", None)]
    with _http_server(lambda *_: (302, {"Location": "/somewhere-else"}, b"")) as (base, calls):
        with pytest.raises(RuntimeError, match="COMPANION_LOCAL_HTTP_STATUS:302"):
            list_local_chat_models(base)
        assert calls == [("/v1/models", None)]
    with pytest.raises(ValueError, match="COMPANION_LOOPBACK_URL_REQUIRED"):
        list_local_chat_models("http://example.invalid/v1/chat/completions")


def test_managed_voice_worker_reuses_process_and_closes_on_switch_disable_and_exit(tmp_path, monkeypatch):
    reference = tmp_path / "参考.wav"
    reference.write_bytes(_wav(.25))
    worker = tmp_path / "worker.py"
    worker.write_text(dedent("""
        import json
        from pathlib import Path
        import shutil
        import sys
        import time

        for line in sys.stdin:
            request = json.loads(line)
            if request["op"] == "shutdown":
                Path(__file__).with_suffix(".shutdown").touch()
                break
            if request["text"] == "阻塞合成":
                Path(__file__).with_suffix(".entered").touch()
                time.sleep(60)
            if request["text"] == "提前退出":
                sys.exit(17)
            output = request["output_wav_path"]
            Path(__file__).with_suffix(".speed").write_text(str(request["speed"]))
            shutil.copyfile(request["ref_audio_path"], output)
            print(json.dumps({"ok": True, "wav_path": output}), flush=True)
    """), encoding="utf-8")
    settings = KoyoriCompanionSettings(
        tts_enabled=True, tts_backend="managed_gpt_sovits", tts_managed_python=sys.executable,
        tts_managed_repo_dir=str(tmp_path), tts_managed_model_dir=str(tmp_path),
        tts_ref_audio_path=str(reference),
    )
    levels, plays = [], []

    def provider_for(config, **options):
        if not config.tts_backend.startswith("managed_"):
            return create_companion_tts_provider(config, **options)
        options.update(on_mouth_open=levels.append)
        return ManagedSubprocessWavTTSProvider(config, worker_script=worker, **options)

    monkeypatch.setattr("automation_studio.koyori_companion_service.create_companion_tts_provider", provider_for)
    service = KoyoriCompanionService(base_dir=tmp_path, settings=settings, tts_player=plays.append)
    try:
        speech = service.speech
        provider = speech.provider
        assert provider.is_available() and provider._process is None
        for message in ("第一句", "第二句"):
            expression = KoyoriExpression.create(kind=ExpressionKind.REPLY, text=message)
            speech.submit(expression)
            assert speech.wait_for_terminal(expression.expression_id).state is ExpressionLifecycleState.COMPLETED
            if message == "第一句":
                process = provider._process
            assert provider._process is process and process.poll() is None
            assert plays[-1] is None and not plays[-2].exists()
        assert len(levels) >= 2 * (LIP_SYNC_HZ // 5) and levels[0] == 0.5 and levels[-1] == 0
        assert worker.with_suffix(".speed").read_text() == "1.0"
        service.apply_settings(replace(
            settings, tts_prompt_text="不同声线", tts_text_lang="ja", local_vision_model="vision", tts_speed=1.25,
            local_chat_keep_alive="0", voice_presets=[{
                "name": "声线", "ref_audio_path": str(reference), "prompt_text": "不同声线",
                "text_lang": "ja", "prompt_lang": "zh",
            }],
        ))
        assert service.speech is speech and provider._process is process and process.poll() is None
        assert provider.settings.tts_prompt_text == "不同声线"
        expression = KoyoriExpression.create(kind=ExpressionKind.REPLY, text="切换语速")
        speech.submit(expression)
        assert speech.wait_for_terminal(expression.expression_id).state is ExpressionLifecycleState.COMPLETED
        assert provider._process is process and worker.with_suffix(".speed").read_text() == "1.25"
        played_before_switch = len(plays)
        service.apply_settings(replace(settings, tts_backend="sapi"))
        assert service.speech.provider.provider_id == "windows.system_speech.wav"
        assert process.poll() == 0 and worker.with_suffix(".shutdown").exists()
        assert not provider._reader.is_alive() and not speech.diagnostics()["worker_alive"]

        service.apply_settings(replace(settings, tts_backend="managed_cosyvoice"))
        speech = service.speech
        provider = speech.provider
        assert provider.provider_id == "local.cosyvoice.managed"
        expression = KoyoriExpression.create(kind=ExpressionKind.REPLY, text="提前退出")
        speech.submit(expression)
        receipt = speech.wait_for_terminal(expression.expression_id)
        assert receipt.state is ExpressionLifecycleState.FAILED
        assert "COMPANION_MANAGED_VOICE_WORKER_EXITED:17" in receipt.reason
        assert provider._process is None and not provider._reader.is_alive()

        expression = KoyoriExpression.create(kind=ExpressionKind.REPLY, text="阻塞合成")
        speech.submit(expression)
        _until(worker.with_suffix(".entered").exists)
        process = provider._process
        service.apply_settings(replace(settings, tts_enabled=False))
        assert service.speech is None and process.poll() is not None
        assert not provider._reader.is_alive() and not speech.diagnostics()["worker_alive"]
        assert speech.wait_for_terminal(expression.expression_id).state is ExpressionLifecycleState.CANCELLED
        assert len(plays) == played_before_switch

        service.apply_settings(settings)
        speech = service.speech
        provider = speech.provider
        expression = KoyoriExpression.create(kind=ExpressionKind.REPLY, text="退出前合成")
        speech.submit(expression)
        assert speech.wait_for_terminal(expression.expression_id).state is ExpressionLifecycleState.COMPLETED
        process = provider._process
        service.close()
        assert process.poll() == 0 and not provider._reader.is_alive()
        assert not speech.diagnostics()["worker_alive"]
    finally:
        service.close()


def test_voice_worker_languages_and_cosyvoice_prompt_modes():
    assert [_language(lang) for lang in ("auto", "zh_en", "ja_en", "zh", "ja", "en", "ko", "yue", "中文")] == [
        "多语种混合", "中英混合", "日英混合", "中文", "日文", "英文", "韩文", "粤语", "中文",
    ]
    assert _pronounce_text("你好，我是 Koyori！", "auto") == "你好，我是 コヨリ！"
    assert _pronounce_text("你好，我是 koyori！", "zh") == "你好，我是 koyori！"
    same = dict(text="你好", prompt_text="参考", ref_audio_path="reference.wav", text_lang="zh", prompt_lang="中文")
    assert _cosyvoice_call(same) == (
        "inference_zero_shot", ("你好", "You are a helpful assistant.<|endofprompt|>参考", "reference.wav"),
    )
    existing = "Speak softly.<|endofprompt|>参考"
    assert _cosyvoice_call(dict(same, prompt_text=existing))[1][1] == existing
    assert _cosyvoice_call(dict(same, text="こんにちは", text_lang="ja")) == (
        "inference_cross_lingual", ("<|endofprompt|>こんにちは", "reference.wav"),
    )
    assert _cosyvoice_call(dict(same, text="<|endofprompt|>你好", prompt_text=""))[1][0] == "<|endofprompt|>你好"


def test_gpt_sovits_reference_trimmer_removes_trailing_silence_and_caches(tmp_path):
    from pathlib import Path
    import numpy as np

    class FakeSoundfile:
        def __init__(self, samples, rate):
            self._samples = samples
            self._rate = rate
            self.written = []

        def read(self, _path, dtype="float32"):
            return self._samples.astype(dtype), self._rate

        def write(self, path, data, rate, subtype=None):
            self.written.append((path, data.copy(), rate, subtype))
            Path(path).write_bytes(b"wav")

    rate = 1000
    voice = np.full(3500, 0.2, dtype=np.float32)
    samples = np.concatenate([np.zeros(500, dtype=np.float32), voice, np.zeros(3000, dtype=np.float32)])
    source = tmp_path / "ref.mp3"
    source.write_bytes(b"mp3")
    sf = FakeSoundfile(samples, rate)
    cache = {}
    try:
        first = _prepare_gpt_sovits_reference(str(source), sf, cache)
        second = _prepare_gpt_sovits_reference(str(source), sf, cache)
        assert first == second and len(sf.written) == 1
        _, trimmed, out_rate, subtype = sf.written[0]
        assert out_rate == rate and subtype == "PCM_16"
        assert 3400 <= len(trimmed) <= 4000
        assert abs(float(abs(trimmed).max()) - 0.85) < 0.02
    finally:
        for temp in cache.values():
            Path(temp).unlink(missing_ok=True)


def test_sapi_wav_adapter_uses_the_existing_synthesis_owner(tmp_path, monkeypatch):
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    plays = []
    provider = create_companion_tts_provider(KoyoriCompanionSettings(), player=plays.append)

    def synthesize(expression, *, wav_path):
        assert expression.text == "合成语音"
        assert provider.rate == 3
        wav_path.write_bytes(_wav())
        return SimpleNamespace(wait=lambda _: True, succeeded=lambda: True)

    monkeypatch.setattr(provider, "_start_speech", synthesize)
    provider.settings = replace(provider.settings, tts_speed=1.30)
    playback = provider.start(KoyoriExpression.create(kind=ExpressionKind.REPLY, text="合成语音"))
    assert isinstance(playback, WavLipSyncPlayback)
    playback.wait(.01)
    playback.cancel()
    assert playback.wait(0) and not playback.succeeded()
    assert plays == [playback.wav_path, None] and not list(tmp_path.iterdir())


def test_cancel_all_during_synthesis_drops_pending_and_late_audio(tmp_path, monkeypatch):
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    entered, release = Event(), Event()
    plays = []

    def reply(*_args):
        entered.set()
        assert release.wait(3)
        return 200, {}, _wav()

    with _http_server(reply) as (base, calls):
        settings = KoyoriCompanionSettings(tts_backend="http_wav", tts_endpoint=base + "/speech")
        speech = SpeechLifecycleManager(create_companion_tts_provider(settings, player=plays.append))
        try:
            speech.submit(KoyoriExpression.create(kind=ExpressionKind.REPLY, text="当前合成"))
            assert entered.wait(3)
            speech.submit(KoyoriExpression.create(kind=ExpressionKind.REPLY, text="等待播放"))
            cancelled = speech.cancel_all()
            assert len(cancelled) == 2 and all(row.state == ExpressionLifecycleState.CANCELLED for row in cancelled)
            release.set()
            _until(lambda: not speech.diagnostics()["active_expression_id"])
            assert plays == []
            assert len(calls) == 1 and not list(tmp_path.iterdir())
        finally:
            release.set()
            speech.close()


def test_vts_auth_refresh_lip_sync_emotion_and_reuse(tmp_path, monkeypatch):
    monkeypatch.setenv("WS_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("NO_PROXY", "")
    permit = Event()
    with _vts_server(permit_auth=permit) as (url, calls, server_state):
        bridge = VTubeStudioBridge(url, base_dir=tmp_path, emotion_hotkeys={"happy": "Smile"})
        try:
            bridge.connect()
            _until(lambda: bridge.status().state == "auth_pending")
            assert not bridge.token_path.exists()
            permit.set()
            _until(lambda: bridge.status().state == "connected")
            assert json.loads(bridge.token_path.read_text()) == {"token": "test-token"}
            assert bridge.status().hotkeys[0].hotkey_id == "smile-id"
            server_state["model"] = "模型二"
            bridge.refresh_hotkeys()
            _until(lambda: bridge.status().model_name == "模型二")
            bridge.trigger_emotion("happy")
            bridge.set_mouth_open(2, pose={"FaceAngleX": 1.5})
            _until(lambda: any(kind == "InjectParameterDataRequest" for kind, _ in calls))
            assert ("ExpressionActivationRequest",
                    {"expressionFile": "smile.exp3.json", "active": True, "fadeTime": .25}) in calls
            assert next(data for kind, data in calls if kind == "InjectParameterDataRequest")["parameterValues"] == [
                {"id": "FaceAngleX", "value": 1.5}, {"id": "MouthOpen", "value": 1},
            ]
            bridge.set_mouth_open(0)
            _until(lambda: ("InjectParameterDataRequest", {
                "faceFound": False, "mode": "set", "parameterValues": [{"id": "MouthOpen", "value": 0}],
            }) in calls)
            bridge.disconnect()
            assert bridge.status().state == "disconnected"
            bridge.connect()
            _until(lambda: bridge.status().state == "connected")
            assert sum(kind == "AuthenticationTokenRequest" for kind, _ in calls) == 1
            bridge.disconnect()
            server_state["token"] = "replacement-token"
            bridge.connect()
            _until(lambda: bridge.status().state == "connected")
            assert sum(kind == "AuthenticationTokenRequest" for kind, _ in calls) == 2
            assert json.loads(bridge.token_path.read_text())["token"] == "replacement-token"
        finally:
            permit.set()
            bridge.disconnect()


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost"])
def test_vts_offline_and_non_loopback(tmp_path, host):
    with pytest.raises(ValueError, match="COMPANION_LOOPBACK_URL_REQUIRED"):
        VTubeStudioBridge("ws://example.invalid:8001", base_dir=tmp_path)
    with socket.socket() as unlistened:
        unlistened.bind(("127.0.0.1", 0))
        bridge = VTubeStudioBridge(f"ws://{host}:{unlistened.getsockname()[1]}", base_dir=tmp_path)
        try:
            bridge.connect()
            _until(lambda: bridge.status().state == "disconnected", timeout=6)
            assert "无法连接本机 VTS" in bridge.status().error
            assert not bridge.token_path.exists()
        finally:
            bridge.disconnect()
        assert not bridge.status().error


def test_autonomous_motion_blinks_saccades_and_emotion():
    seed = 12
    motion = VtsAutonomousMotion(0, seed=seed)
    blink_at = Random(seed).uniform(2.2, 4.8)
    assert motion.parameters(0)["EyeOpenLeft"] == 1
    assert motion.parameters(blink_at + .0425)["EyeOpenRight"] == pytest.approx(.5)
    assert motion.parameters(blink_at + .085)["EyeOpenLeft"] == pytest.approx(0)
    assert motion.parameters(blink_at + .1525)["EyeOpenLeft"] == pytest.approx(.5)
    assert motion.parameters(blink_at + .22)["EyeOpenLeft"] == pytest.approx(1)
    rng = Random(seed)
    rng.uniform(2.2, 4.8)
    saccade_at = rng.uniform(1.1, 2.8)
    motion = VtsAutonomousMotion(0, seed=seed)
    assert motion.parameters(saccade_at)["EyeLeftX"] == 0
    middle = motion.parameters(saccade_at + .12)
    settled = motion.parameters(saccade_at + .24)
    assert settled["EyeLeftX"] != 0
    assert middle["EyeLeftX"] == pytest.approx(.5 * settled["EyeLeftX"])
    assert middle["EyeLeftY"] == middle["EyeRightY"]

    def pose(**kwargs):
        return VtsAutonomousMotion(0, seed=seed).parameters(1, **kwargs)

    happy, thinking, alert = (pose(emotion=name) for name in ("happy", "thinking", "alert"))
    assert (happy["EyeOpenLeft"], thinking["EyeOpenLeft"], alert["EyeOpenLeft"]) == (.80, .90, 1)
    assert thinking["EyeLeftY"] > happy["EyeLeftY"] and thinking["FaceAngleZ"] > happy["FaceAngleZ"]
    assert alert["Brows"] > thinking["Brows"] and happy["MouthSmile"] > alert["MouthSmile"]
    follow, talking, nod = pose(cursor=(1, 1)), pose(cursor=(1, 1), speaking=True), pose(
        cursor=(1, 1), speaking=True, mouth_open=.8,
    )
    assert 0 < talking["EyeLeftX"] < follow["EyeLeftX"] <= .85
    assert 0 < talking["FaceAngleX"] < follow["FaceAngleX"] <= 26 and follow["FaceAngleY"] <= 20
    assert nod["FaceAngleY"] < talking["FaceAngleY"] and nod["MouthSmile"] > talking["MouthSmile"]
    assert nod["FacePositionZ"] > talking["FacePositionZ"] and nod["Brows"] > talking["Brows"]

    # Over a 30s idle window, lively motion exercises head/angle micro-gestures while keeping position anchored.
    samples = [motion.parameters(step * .1) for step in range(300)]
    assert max(abs(s["FaceAngleZ"]) for s in samples) >= 10.0
    assert max(abs(s["FaceAngleX"]) for s in samples) >= 5.0
    assert all(s["FacePositionX"] == 0.0 for s in samples)
    assert max(abs(s["FacePositionY"]) for s in samples) <= .020


def test_live_motion_amplitude_and_frequency_preserve_phase():
    normal = VtsAutonomousMotion(0, seed=12)
    adjusted = VtsAutonomousMotion(0, seed=12)
    baseline = normal.parameters(1.1, speaking=True, mouth_open=.3, cursor=(.2, .1))
    adjusted.parameters(.7, speaking=True, mouth_open=.3, cursor=(.2, .1))
    scaled = adjusted.parameters(.9, speaking=True, mouth_open=.3, cursor=(.2, .1), amplitude=.5, frequency=2)
    for key in ("FaceAngleX", "FaceAngleY", "FaceAngleZ", "FacePositionY", "EyeLeftX"):
        assert abs(baseline[key]) > 0
        assert scaled[key] == pytest.approx(baseline[key] * .5)
    assert adjusted.parameters(.9, frequency=.5)["EyeOpenLeft"] == scaled["EyeOpenLeft"]
    blink_mid = Random(12).uniform(2.2, 4.8) + .0425
    assert VtsAutonomousMotion(0, seed=12).parameters(blink_mid / 2, frequency=2)["EyeOpenLeft"] == pytest.approx(.5)


def test_vts_explicit_expression_ownership_and_live_motion(tmp_path, monkeypatch):
    scales = []
    parameters = VtsAutonomousMotion.parameters

    def track_motion(motion, now, *, amplitude, frequency, **kwargs):
        scales.append((motion, amplitude, frequency))
        return parameters(motion, now, amplitude=amplitude, frequency=frequency, **kwargs)

    monkeypatch.setattr(VtsAutonomousMotion, "parameters", track_motion)
    with _vts_server() as (url, calls, state):
        bridge = VTubeStudioBridge(
            url, base_dir=tmp_path, autonomous_motion=True, cursor_gaze_enabled=True,
            cursor_gaze_provider=lambda: (.6, .2),
            emotion_hotkeys={"happy": "smile-id", "thinking": "think.exp3.json", "alert": "Bounce"},
        )
        try:
            bridge.connect()
            _until(lambda: bridge.status().state == "connected")
            bridge.trigger_emotion("happy")
            _until(lambda: state["expressions"] == {"smile.exp3.json"})
            bridge.trigger_emotion("happy")
            bridge.set_mouth_open(.44)
            _until(lambda: any(
                kind == "InjectParameterDataRequest" and data["faceFound"]
                and {"id": "MouthOpen", "value": .44} in data["parameterValues"]
                for kind, data in calls
            ))
            bridge.trigger_emotion("thinking")
            _until(lambda: state["expressions"] == {"think.exp3.json"})
            bridge.trigger_emotion("alert")
            _until(lambda: ("HotkeyTriggerRequest", {"hotkeyID": "bounce-id"}) in calls)
            assert not state["expressions"]
            bridge.trigger_emotion("happy")
            _until(lambda: state["expressions"] == {"smile.exp3.json"})
            bridge.trigger_emotion("idle")
            _until(lambda: not state["expressions"])
            assert [(data["expressionFile"], data["active"]) for kind, data in calls
                    if kind == "ExpressionActivationRequest"] == [
                ("smile.exp3.json", True), ("smile.exp3.json", False),
                ("think.exp3.json", True), ("think.exp3.json", False),
                ("smile.exp3.json", True), ("smile.exp3.json", False),
            ]
            autonomous = [data for kind, data in calls if kind == "InjectParameterDataRequest" and data["faceFound"]]
            assert len(autonomous) >= 2
            assert {"EyeOpenLeft", "EyeLeftX", "FacePositionY", "MouthOpen"} <= {
                param["id"] for param in autonomous[-1]["parameterValues"]
            }
            bridge.configure_motion(True, True, amplitude=.65, frequency=.70)
            _until(lambda: scales[-1][1:] == (.65, .70))
            assert scales[-1][0] is scales[0][0]
            bridge.configure_motion(False, False)
            bridge.set_mouth_open(.3)
            _until(lambda: ("InjectParameterDataRequest", {
                "faceFound": False, "mode": "set", "parameterValues": [{"id": "MouthOpen", "value": .3}],
            }) in calls)
            assert sum(kind == "AuthenticationRequest" for kind, _ in calls) == 1
        finally:
            bridge.disconnect()


def test_vts_settings_defaults_and_validation(tmp_path):
    (tmp_path / "companion_settings.json").write_text('{"vts_enabled":false}', encoding="utf-8")
    settings = KoyoriCompanionSettings.load(tmp_path)
    assert settings.vts_autonomous_motion_enabled and settings.vts_cursor_gaze_enabled
    assert not settings.vts_spout_enabled and settings.vts_spout_sender_name == ""
    assert settings.vts_spout_height == 380 and not settings.pet_click_through
    assert (settings.vts_motion_preset, settings.vts_motion_amplitude, settings.vts_motion_frequency) == (
        "balanced", 1.0, 1.0,
    )
    assert (settings.tts_speed, settings.tts_sentence_pause_ms) == (1.0, 120)
    for key, (amplitude, frequency) in VTS_MOTION_PRESETS.items():
        preset = replace(settings, vts_motion_preset=key)
        assert (preset.vts_motion_amplitude, preset.vts_motion_frequency) == (amplitude, frequency)
    tuned = replace(settings, vts_motion_preset="custom", vts_motion_amplitude=.3, vts_motion_frequency=2,
                    tts_speed=.75, tts_sentence_pause_ms=800)
    tuned.save(tmp_path)
    assert KoyoriCompanionSettings.load(tmp_path) == tuned
    for name, bad in (("vts_autonomous_motion_enabled", 1), ("vts_cursor_gaze_enabled", "true"),
                      ("vts_spout_enabled", 0), ("vts_spout_sender_name", None), ("vts_spout_height", 380.0),
                      ("vts_spout_height", 961), ("vts_spout_height", 159), ("pet_click_through", "false"),
                      ("vts_motion_preset", "unknown"), ("vts_motion_amplitude", .29),
                      ("vts_motion_amplitude", 2.01), ("vts_motion_frequency", .49),
                      ("vts_motion_frequency", 2.01), ("tts_speed", 1.36), ("tts_speed", float("nan")),
                      ("tts_sentence_pause_ms", -1), ("tts_sentence_pause_ms", 801), ("tts_sentence_pause_ms", 1.5)):
        with pytest.raises(ValueError):
            replace(settings, **{name: bad})


def test_stream_sentence_pause_is_hot_and_stop_cancels_before_synthesis(tmp_path, monkeypatch):
    service = KoyoriCompanionService(KoyoriCompanionSettings(tts_enabled=True), base_dir=tmp_path)
    speech = service.speech
    started = []

    def expression(text):
        return KoyoriExpression.create(kind=ExpressionKind.REPLY, text=text)

    def start(item):
        started.append((item.text, monotonic()))
        return SimpleNamespace(wait=lambda _: True, succeeded=lambda: True)

    monkeypatch.setattr(speech.provider, "start", start)
    try:
        service.apply_settings(replace(service.settings, tts_sentence_pause_ms=160))
        assert service.speech is speech
        first, second = expression("第一句。"), expression("第二句。")
        speech.submit(first)
        speech.submit(second, continues_sentence_queue=True)
        assert speech.wait_for_terminal(second.expression_id).state == ExpressionLifecycleState.COMPLETED
        assert [text for text, _ in started] == [first.text, second.text]
        assert started[1][1] - started[0][1] >= .16

        pausing = Event()
        original_wait = speech._condition.wait

        def wait(timeout=None):
            if timeout is not None and timeout > .2:
                pausing.set()
            return original_wait(timeout)

        monkeypatch.setattr(speech._condition, "wait", wait)
        service.apply_settings(replace(service.settings, tts_sentence_pause_ms=800))
        third = expression("这句跳过剩余停顿。")
        speech.submit(third, continues_sentence_queue=True)
        assert pausing.wait(2)
        service.apply_settings(replace(service.settings, tts_sentence_pause_ms=0))
        assert speech.wait_for_terminal(third.expression_id, timeout_s=.5).state is ExpressionLifecycleState.COMPLETED

        pausing.clear()
        service.apply_settings(replace(service.settings, tts_sentence_pause_ms=800))
        fourth = expression("这句被打断。")
        speech.submit(fourth, continues_sentence_queue=True)
        assert pausing.wait(2)
        service.stop_speaking()
        assert speech.wait_for_terminal(fourth.expression_id).state == ExpressionLifecycleState.CANCELLED
        _until(lambda: not speech._queue)
        assert [text for text, _ in started] == [first.text, second.text, third.text]
    finally:
        service.close()


def test_chat_projects_thinking_and_recovers_on_failure(tmp_path, monkeypatch):
    service = KoyoriCompanionService(KoyoriCompanionSettings(chat_backend="local_openai_http"), base_dir=tmp_path)
    try:
        service.express("上一条气泡", emotion="happy", speak=False)
        seen = []

        def reply(*_args):
            state = service.snapshot()
            seen.append((state.emotion, state.bubble_text, state.speaking))
            if len(seen) == 2:
                raise RuntimeError("MODEL_FAILED")
            return "[working] 新回复"

        monkeypatch.setattr(service, "_local_reply", reply)
        assert service.chat("好的").emotion == "working"
        assert service.snapshot().bubble_text == "新回复"
        assert service.chat("再来").error == "MODEL_FAILED"
        assert seen == [("thinking", "上一条气泡", False), ("thinking", "新回复", False)]
        assert service.snapshot().emotion == "idle" and service.snapshot().bubble_text == "新回复"
    finally:
        service.close()


def test_managed_worker_warmup_loads_once_without_synthesis_or_transcription(tmp_path, monkeypatch):
    reference = tmp_path / "reference.wav"
    reference.write_bytes(_wav())
    asr_loads, tts_loads, references = [], [], []

    def no_inference(*_args, **_kwargs):
        pytest.fail("Warmup must not synthesize or transcribe")

    def load_voice(*args):
        tts_loads.append(args)
        return no_inference, "cuda"

    def load_asr(**kwargs):
        asr_loads.append(kwargs)
        return SimpleNamespace(generate=no_inference)

    monkeypatch.setattr(koyori_local_voice_worker, "_load_engine", load_voice)
    monkeypatch.setattr(koyori_local_voice_worker, "_prepare_gpt_sovits_reference",
                        lambda path, _audio, _cache: references.append(path))
    monkeypatch.setattr(koyori_local_asr_worker, "_install_soundfile_audio", lambda *_args: None)
    for name in ("soundfile", "torch", "torchaudio"):
        monkeypatch.setitem(sys.modules, name, SimpleNamespace())
    monkeypatch.setitem(sys.modules, "funasr", SimpleNamespace(AutoModel=load_asr))
    monkeypatch.setitem(sys.modules, "funasr.utils.postprocess_utils",
                        SimpleNamespace(rich_transcription_postprocess=lambda text: text))
    warmup = {"op": "warmup", "ref_audio_path": str(reference)}
    protocol = ["\n".join(map(json.dumps, messages)) for messages in (
        (warmup, {"op": "warmup"}, {"op": "shutdown"}),
        ({"op": "warmup"}, {"op": "warmup"}, {"op": "shutdown"}),
    )]
    monkeypatch.setattr(sys, "stdin", StringIO(protocol[0]))
    output = StringIO()
    koyori_local_voice_worker._serve(SimpleNamespace(engine="gpt_sovits", repo_dir=tmp_path,
                                                    model_dir=None, device="auto"), output)
    assert [json.loads(row) for row in output.getvalue().splitlines()] == [{"ok": True, "device": "cuda"}] * 2
    assert len(tts_loads) == 1 and references == [str(reference)]

    monkeypatch.setattr(sys, "stdin", StringIO(protocol[1]))
    output = StringIO()
    koyori_local_asr_worker._serve(tmp_path, output)
    assert [json.loads(row) for row in output.getvalue().splitlines()] == [{"ok": True}] * 2
    assert asr_loads == [{"model": str(tmp_path), "device": "cpu", "disable_update": True}]


def test_warmup_models_runs_three_lanes_and_isolates_one_failure(tmp_path, monkeypatch):
    worker = tmp_path / "warmup.py"
    worker.write_text(dedent("""
        import json
        import sys
        import time
        from pathlib import Path

        root = Path(__file__).parent
        kind = "asr" if "sensevoice" in sys.argv else "tts"
        for line in sys.stdin:
            request = json.loads(line)
            if request["op"] == "shutdown":
                break
            assert request["op"] == "warmup"
            with (root / kind).open("a") as marker:
                marker.write("1")
            deadline = time.monotonic() + 6
            while not all((root / item).is_file() for item in ("asr", "tts", "llm")):
                assert time.monotonic() < deadline
                time.sleep(.02)
            reply = {"ok": False, "error": "ASR missing weights"} if kind == "asr" else {"ok": True, "device": "cuda"}
            print(json.dumps(reply), flush=True)
    """), encoding="utf-8")
    monkeypatch.setattr(koyori_companion_service, "ManagedSubprocessASRProvider",
                        lambda settings, **opts: ManagedSubprocessASRProvider(settings, worker_script=worker, **opts))
    monkeypatch.setattr(koyori_companion_service, "create_companion_tts_provider",
                        lambda settings, **opts: ManagedSubprocessWavTTSProvider(settings, worker_script=worker, **opts))
    post = koyori_companion_service.post_local_companion_json
    timeouts = []

    def record_timeout(endpoint, payload, *, timeout_s):
        timeouts.append(timeout_s)
        return post(endpoint, payload, timeout_s=timeout_s)

    monkeypatch.setattr(koyori_companion_service, "post_local_companion_json", record_timeout)

    def reply(path, payload):
        assert path == "/api/chat"
        assert payload == {"model": "gemma4", "messages": [], "keep_alive": "5m", "stream": False}
        (tmp_path / "llm").touch()
        _until(lambda: (tmp_path / "asr").is_file() and (tmp_path / "tts").is_file())
        return 200, {}, b'{"done":true,"done_reason":"load"}'

    with _http_server(reply) as (url, calls):
        settings = KoyoriCompanionSettings(
            tts_enabled=True, tts_backend="managed_gpt_sovits", tts_managed_python=sys.executable,
            tts_managed_repo_dir=str(tmp_path), asr_enabled=True, asr_model_dir=str(tmp_path),
            chat_backend="local_openai_http", local_chat_endpoint=url + "/api/chat",
            local_chat_model="gemma4", local_chat_keep_alive="5m",
        )
        service = KoyoriCompanionService(settings, base_dir=tmp_path)
        try:
            assert not calls and service.snapshot().llm_status == "idle"
            result = service.warmup_models()
            assert timeouts == [90]
            assert result["llm"] == (True, "gemma4")
            assert result["tts"][0] and "（GPU）" in result["tts"][1]
            assert not result["asr"][0] and "ASR missing weights" in result["asr"][1]
            assert (service.snapshot().tts_status, service.snapshot().asr_status,
                    service.snapshot().llm_status) == ("ready", "error", "ready")
            tts = service.speech.provider
            process = tts._process
            tts.warmup()
            assert tts._process is process and (tmp_path / "tts").read_text() == "1"
        finally:
            service.close()
        assert process.poll() == 0 and not tts._reader.is_alive()


def test_ollama_think_switch_and_chat_vts_cue_and_memory_draft(tmp_path):
    def reply(path, payload):
        assert path == "/api/chat" and payload["think"] is False and payload["stream"] is True
        assert "vts_cues" in payload["messages"][1]["content"] and "Think" in payload["messages"][1]["content"]
        assert "[remember:" in payload["messages"][0]["content"]
        return 200, {}, _ollama_chunk("[happy][vts:tHiNk] 记住啦。\n\n[remember： 希望被叫作   队长 ]\n\n", done=True)

    with _vts_server() as (vts_url, vts_calls, vts_state), _http_server(reply) as (url, _):
        settings = KoyoriCompanionSettings(
            chat_backend="local_openai_http", local_chat_endpoint=url + "/api/chat", local_chat_model="gemma4",
            local_chat_disable_thinking=True, vts_enabled=True, vts_ws_url=vts_url, vts_emotion_hotkeys={"happy": "Smile"},
        )
        service = KoyoriCompanionService(settings, base_dir=tmp_path)
        try:
            _until(lambda: service.vts_status().state == "connected")
            before = service.partner_memory.read_text()
            result = service.chat("以后叫我队长吧")
            assert result.ok and result.text == result.history[-1].assistant == service.snapshot().bubble_text == "记住啦。"
            assert result.memory_suggestion == "希望被叫作 队长" and service.partner_memory.read_text() == before
            assert service.snapshot().llm_status == "ready"
            _until(lambda: vts_state["expressions"] == {"think.exp3.json"})
            assert service.vts.trigger_cue("smile.exp3.json")
            _until(lambda: vts_state["expressions"] == {"smile.exp3.json"})
            assert not service.vts.trigger_cue("Change Model") and not service.vts.trigger_cue("unknown")
            assert service.vts.trigger_cue("none")
            _until(lambda: not vts_state["expressions"])
            assert service.vts.trigger_cue("bounce-id")
            _until(lambda: ("HotkeyTriggerRequest", {"hotkeyID": "bounce-id"}) in vts_calls)
            text = service.append_partner_memory(result.memory_suggestion)
            assert "- 希望被叫作 队长" in text == service.partner_memory.read_text()
        finally:
            service.close()


def test_switch_local_chat_profile_updates_active_chat_checkin_and_warmup(tmp_path, monkeypatch):
    now = [0.0]
    monkeypatch.setattr(koyori_companion_service, "monotonic", lambda: now[0])

    def reply(path, payload):
        if path == "/api/chat":
            if not payload["messages"]:
                return 200, {}, b'{"done": true}'
            return 200, {}, _ollama_chunk("[happy] 好。", done=True)
        return 200, {}, json.dumps({"choices": [{"message": {"content": "[happy] 好。"}}]}).encode("utf-8")

    with _http_server(reply) as (url, calls):
        settings = KoyoriCompanionSettings(
            chat_backend="local_openai_http", local_chat_endpoint=url + "/api/chat",
            local_chat_model="daily", local_chat_light_model="  light-game  ",
            proactive_checkin_enabled=True, proactive_checkin_interval_min=5,
        )
        service = KoyoriCompanionService(settings, base_dir=tmp_path)
        changed = []
        service.add_state_listener(changed.append)
        try:
            assert service.chat("日常").ok and calls[-1][1]["model"] == "daily"
            original_memory = service.partner_memory.read_text()
            before = len(changed)
            service.set_local_chat_profile("light")
            assert len(changed) == before + 1
            assert KoyoriCompanionSettings.load(tmp_path).active_local_chat_model() == "light-game"
            result = service.chat("游戏中")
            assert result.ok and calls[-1][1]["model"] == "light-game" and calls[-1][1]["stream"]
            assert service.warmup_models()["llm"][0] and calls[-1][1]["model"] == "light-game"
            assert calls[-1][1]["messages"] == []
            now[0] = 301.0
            assert service.proactive_checkin().ok and calls[-1][1]["model"] == "light-game"
            assert service.partner_memory.read_text() == original_memory
            service.set_local_chat_profile("primary")
            assert service.chat("回来").ok and calls[-1][1]["model"] == "daily"
            service.apply_settings(replace(service.settings, local_chat_endpoint=url + "/other/chat/completions"))
            service.set_local_chat_profile("light")
            assert service.chat("兼容端点").ok and calls[-1][1]["model"] == "light-game"
        finally:
            service.close()
    assert KoyoriCompanionSettings(local_chat_profile="light", local_chat_model="default").active_local_chat_model() == "default"
    with pytest.raises(ValueError, match="COMPANION_LOCAL_CHAT_PROFILE_INVALID"):
        KoyoriCompanionSettings(local_chat_profile="other")


def test_partner_memory_edits_only_one_markdown_entry_and_rejects_stale_selection(tmp_path):
    store = PartnerMemoryStore(tmp_path)
    source = ("# PARTNER.md\r\n手写说明\r\n\r\n## 偏好\r\n- 茶\r\n  不加糖\r\n"
              "段落原样保留。\r\n\r\n## 常玩项目\r\n- 独立游戏\r\n"
              "```text\r\n- 示例不是记忆\r\n```")
    store.write_text(source)
    original, (tea, game) = store.read_entries()
    assert original == source and (tea.section, tea.text) == ("偏好", "茶\n不加糖")
    assert game.section == "常玩项目"
    store.update_entry(tea, "乌龙茶\n无糖")
    updated = source.replace("- 茶\r\n  不加糖\r\n", "- 乌龙茶\r\n  无糖\r\n")
    assert store.path.read_bytes() == updated.encode("utf-8")
    with pytest.raises(ValueError, match="记忆条目已变化"):
        store.update_entry(tea, None)
    store.update_entry(game, None)
    assert store.read_text() == updated.replace("- 独立游戏\r\n", "")


def test_proactive_checkin_interval_visual_scope_and_cloud_rejection(tmp_path, monkeypatch):
    now = [0.0]
    monkeypatch.setattr(koyori_companion_service, "monotonic", lambda: now[0])
    visual_root = tmp_path / "visual_context"
    frame = _bound_frame_artifact(visual_root, size=(96, 72))

    def reply(_path, _payload):
        return 200, {}, _ollama_chunk("[happy] 歇一下手腕吧。\n[remember:不能自动写入]", done=True)

    with _http_server(reply) as (url, calls):
        settings = KoyoriCompanionSettings(chat_backend="local_openai_http", local_chat_model="model",
                                           local_chat_endpoint=url + "/api/chat", proactive_checkin_interval_min=5)
        service = KoyoriCompanionService(settings, base_dir=tmp_path, visual_state_dir=tmp_path,
                                         visual_fetcher=lambda: frame)
        try:
            assert not service.proactive_checkin().ok and not calls
            service.apply_settings(replace(settings, proactive_checkin_enabled=True,
                                           proactive_checkin_watch_window=True), save=False)
            now[0] = 299
            assert not service.proactive_checkin_due() and not service.proactive_checkin().ok
            now[0] = 300
            assert service.proactive_checkin_due()
            result = service.proactive_checkin()
            assert result.ok and result.text == "歇一下手腕吧。" and not result.memory_suggestion and not result.history
            assert calls[0][1]["messages"][-1]["images"]
            assert "[remember:" not in calls[0][1]["messages"][0]["content"]
            assert not service.proactive_checkin_due() and not service._history

            service.apply_settings(replace(service.settings, chat_backend="brain_provider",
                                           chat_provider_id="cloud", chat_model_id="model"), save=False)
            monkeypatch.setattr(service, "provider_host", lambda: SimpleNamespace(
                resolve=lambda *_: SimpleNamespace(network_scope="OFFICIAL_HTTPS"),
                invoke=lambda *_args, **_kw: pytest.fail("check-in must never invoke a cloud model"),
            ))
            now[0] = 700
            assert not service.proactive_checkin_due() and "本机模型" in service.proactive_checkin().error
            assert len(calls) == 1
        finally:
            service.close()


def _ollama_chunk(text="", *, done=False):
    return (json.dumps({"message": {"content": text}, "done": done}, ensure_ascii=False) + "\n").encode()


def test_chat_history_keeps_sixty_text_turns_and_restores_context(tmp_path, monkeypatch):
    from automation_studio import koyori_companion_service as companion

    messages = []

    def reply(_endpoint, payload, **_kwargs):
        messages[:] = payload["messages"]
        return b'{"choices":[{"message":{"content":"[happy] OK"}}]}'

    monkeypatch.setattr(companion, "post_local_companion_json", reply)
    settings = KoyoriCompanionSettings(
        chat_backend="local_openai_http", local_chat_endpoint="http://localhost:8080/chat",
        local_chat_model="local",
    )
    service = KoyoriCompanionService(settings, base_dir=tmp_path)
    try:
        for index in range(63):
            assert service.chat(f"第 {index} 轮").ok
        rows = json.loads((tmp_path / "chat_history.json").read_text(encoding="utf-8"))
        assert len(rows) == 60
        assert rows[0] == {"user": "第 3 轮", "assistant": "OK", "emotion": "happy"}
        assert rows[-1]["user"] == "第 62 轮"
    finally:
        service.close()

    restored = KoyoriCompanionService(settings, base_dir=tmp_path)
    try:
        assert len(restored.chat_history()) == 60
        assert restored.chat("重开后继续").ok
        assert [row["content"] for row in messages if row["role"] == "user"][-7:] == [
            *(f"第 {index} 轮" for index in range(57, 63)), "重开后继续",
        ]
    finally:
        restored.close()


def test_ollama_stream_speaks_first_sentence_before_done_and_hides_split_tags(tmp_path):
    begin_body, finish_stream = Event(), Event()
    progress, results = [], []

    def chunks():
        partial = _ollama_chunk("[hap")
        yield partial[:20]
        sleep(.25)  # A read poll expires before the rest of this NDJSON line arrives.
        yield partial[20:]
        for part in ("py][vt", "s:Think]"):
            yield _ollama_chunk(part)
        assert begin_body.wait(6)
        for part in ("第一", "句。", "第二句！", "\n\n[rem", "ember：", "喜欢水彩", "]\n\n"):
            yield _ollama_chunk(part)
        assert finish_stream.wait(6)
        yield _ollama_chunk(done=True)

    def reply(path, payload):
        if path == "/tts":
            return 200, {}, _wav()
        assert payload["stream"] is True and payload["keep_alive"] == "3m"
        return 200, {"Content-Type": "application/x-ndjson", "Transfer-Encoding": "chunked"}, chunks()

    with _vts_server() as (vts_url, vts_calls, vts_state), _http_server(reply) as (url, calls):
        service = KoyoriCompanionService(KoyoriCompanionSettings(
            chat_backend="local_openai_http", local_chat_endpoint=url + "/api/chat", local_chat_model="gemma4",
            tts_enabled=True, tts_backend="http_wav", tts_endpoint=url + "/tts", vts_enabled=True, vts_ws_url=vts_url,
        ), base_dir=tmp_path, tts_player=lambda _path: None)
        before = service.partner_memory.read_text()
        worker = Thread(target=lambda: results.append(service.chat("我喜欢水彩", on_progress=progress.append)))
        try:
            _until(lambda: service.vts_status().state == "connected")
            worker.start()
            _until(lambda: vts_state["expressions"] == {"think.exp3.json"})
            assert service.snapshot().emotion == "happy" and progress == [""]
            begin_body.set()
            _until(lambda: any(path == "/tts" and data["text"] == "第一句。" for path, data in calls))
            assert worker.is_alive() and not results
            _until(lambda: service.snapshot().bubble_text == "第一句。第二句！")
            assert progress == ["", "第一", "第一句。", "第一句。第二句！"]
            finish_stream.set()
            worker.join(5)
            assert not worker.is_alive()
            result, = results
            assert result.ok and result.text == result.history[-1].assistant == "第一句。第二句！"
            assert result.memory_suggestion == "喜欢水彩" and service.partner_memory.read_text() == before
            _until(lambda: len([1 for path, _ in calls if path == "/tts"]) == 2)
            assert [data["text"] for path, data in calls if path == "/tts"] == ["第一句。", "第二句！"]
            assert sum(kind == "ExpressionActivationRequest" for kind, _ in vts_calls) == 1
        finally:
            begin_body.set()
            finish_stream.set()
            service.close()
            if worker.ident is not None:
                worker.join(5)


@pytest.mark.parametrize("close", [False, True])
def test_cancelling_ollama_stream_interrupts_blocked_read_and_speech(tmp_path, close):
    allow_server_to_finish, playing, stopped = Event(), Event(), Event()
    results = []

    def chunks():
        yield _ollama_chunk("这一句正在朗读。")
        assert allow_server_to_finish.wait(6)

    def reply(path, _payload):
        if path == "/tts":
            return 200, {}, _wav(3)
        return 200, {"Connection": "close"}, chunks()

    def play(file):
        if file is not None:
            playing.set()
        elif playing.is_set():
            stopped.set()

    with _http_server(reply) as (url, _):
        service = KoyoriCompanionService(KoyoriCompanionSettings(
            chat_backend="local_openai_http", local_chat_endpoint=url + "/api/chat", local_chat_model="gemma4",
            tts_enabled=True, tts_backend="http_wav", tts_endpoint=url + "/tts",
        ), base_dir=tmp_path, tts_player=play)
        service.express("旧气泡", speak=False)
        worker = Thread(target=lambda: results.append(service.chat("开始")))
        worker.start()
        try:
            assert playing.wait(4)
            if close:
                service.close()
            else:
                assert service.cancel_chat()
            worker.join(2)
            assert not worker.is_alive() and not allow_server_to_finish.is_set()
            result, = results
            assert result.error == ("COMPANION_CLOSED" if close else "COMPANION_CHAT_CANCELLED")
            assert not result.history and service.snapshot().bubble_text == "旧气泡"
            assert stopped.is_set() and not service.snapshot().speaking
        finally:
            allow_server_to_finish.set()
            service.close()
            worker.join(5)


def test_companion_narration_reminder_chat_and_immediate_cancel(tmp_path):
    def reply(path, _body):
        if path == "/chat":
            content = {"choices": [{"message": {"content": "[happy] 一起看录像吧。"}}]}
            return 200, {}, json.dumps(content, ensure_ascii=False).encode("utf-8")
        return 200, {}, _wav(1.5)

    messages, plays = [], []
    with _vts_server() as (vts_url, vts_calls, _), _http_server(reply) as (base, calls):
        settings = KoyoriCompanionSettings(
            tts_enabled=True, tts_backend="http_wav", tts_endpoint=base + "/speech",
            vts_enabled=True, vts_ws_url=vts_url, vts_emotion_hotkeys={"happy": "Smile"},
            chat_backend="local_openai_http", local_chat_endpoint=base + "/chat", local_chat_model="local-model",
        )
        service = KoyoriCompanionService(settings, base_dir=tmp_path, persona_store=_persona_store(tmp_path / "persona"),
                                         tts_player=plays.append)
        try:
            service.add_state_listener(messages.append)
            service.partner_memory.append_note("偏好", "喜欢桌面宠物")
            _until(lambda: service.snapshot().vts_status == "connected")
            for event, emotion in (
                ("run_started", "working"), ("run_completed", "happy"), ("run_failed", "alert"),
                ("run_stopped", "idle"), ("patch_received", "thinking"),
            ):
                receipt = service.notify_workbench_event(event, {"blueprint_name": "录像检查"})
                assert receipt is not None
                state = service.snapshot()
                assert state.emotion == emotion and state.bubble_text.startswith("队长，录像检查")
            assert all(path != "/chat" for path, _ in calls)
            service.stop_speaking()
            service.reminders.add_reminder("休息", trigger_at_ts=5)
            assert len(service.tick_reminders(5)) == 1 and not service.tick_reminders(5)
            assert "休息" in service.snapshot().bubble_text
            service.stop_speaking()

            result = service.chat("今天做什么？", recent_run_summary={"status": "完成"})
            assert result.ok and result.emotion == "happy" and result.text == "一起看录像吧。"
            assert result.history[-1].user == "今天做什么？"
            request, = [body for path, body in calls if path == "/chat"]
            assert request["model"] == "local-model"
            context = request["messages"][1]["content"]
            assert all(value in context for value in ("小夜", "喜欢桌面宠物", "完成"))
            _until(lambda: service.snapshot().speaking and service.snapshot().mouth_open > 0.0)
            _until(lambda: any(
                kind == "InjectParameterDataRequest"
                and any(param["id"] == "MouthOpen" and param["value"] > 0 for param in data["parameterValues"])
                for kind, data in vts_calls
            ))
            assert service.snapshot().bubble_text == result.text
            assert any(state.speaking and state.mouth_open > 0 for state in messages)
            assert ("ExpressionActivationRequest",
                    {"expressionFile": "smile.exp3.json", "active": True, "fadeTime": .25}) in vts_calls
            active_path = next(path for path in reversed(plays) if path is not None)
            service.stop_speaking()
            assert not service.snapshot().speaking and service.snapshot().mouth_open == 0.0
            assert plays[-1] is None and not active_path.exists()
        finally:
            service.close()
        assert not service.speech.diagnostics()["worker_alive"]
        assert service.snapshot().vts_status == "disconnected"


def test_brain_chat_cloud_consent_and_only_text_intent(tmp_path):
    class Host:
        def __init__(self):
            self.calls = []
            self.intent_kind = "RESPOND"

        def resolve(self, provider_id, model_id):
            assert (provider_id, model_id) == ("test-cloud", "model")
            return SimpleNamespace(network_scope="OFFICIAL_HTTPS")

        def invoke(self, projection, request, **kwargs):
            self.calls.append((projection, request, kwargs))
            return SimpleNamespace(
                response=SimpleNamespace(intent=SimpleNamespace(
                    intent_kind=self.intent_kind, capability_handle="", summary="[thinking] 想一想。",
                )),
                error_code="",
            )

    host = Host()
    settings = KoyoriCompanionSettings(chat_provider_id="test-cloud", chat_model_id="model")
    service = KoyoriCompanionService(settings, base_dir=tmp_path, provider_host=host)
    try:
        denied = service.chat("你好")
        assert not denied.ok and denied.error == "BE2_CLOUD_PROJECTION_NOT_AUTHORIZED"
        assert not host.calls
        approved = service.chat("你好", recent_run_summary="任务完成", cloud_consent=True)
        assert approved.ok, approved.error
        assert approved.text == "想一想。" and approved.emotion == "thinking"
        projection, _, options = host.calls[0]
        assert options["cloud_consent"] is True
        assert any(fact.source.to_dict()["payload"].get("trust") == "UNTRUSTED_OBSERVATION"
                   for fact in projection.selected)
        host.intent_kind = "ACT"
        denied = service.chat("不要执行", cloud_consent=True)
        assert not denied.ok and service.snapshot().bubble_text == "想一想。"
    finally:
        service.close()


def _bound_frame_artifact(directory, *, size=(1600, 800)):
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "resident.visual.camera.png"
    Image.new("RGB", size, "#b52d72").save(path)
    png = path.read_bytes()
    return {
        "ok": True,
        "artifact": {
            "path": str(path), "byte_size": len(png), "sha256": sha256(png).hexdigest(),
            "expires_at_ms": int(time() * 1000) + 60_000,
            # CONTROL_VISUAL_CURRENT uses the whole capture surface; here that
            # surface is the authority-backed window client, not the desktop.
            "role": "desktop_full",
            "source_frame_manifest": {"coordinate_space": "window_client", "capture_provenance": {
                "source_metadata": {"product_window_target_authority_consumed": "True",
                                    "product_window_target_lease_id": "bound-window-lease"},
            }},
        },
    }


def test_asr_settings_defaults_and_roundtrip(tmp_path):
    (tmp_path / "companion_settings.json").write_text('{"tts_managed_python":"python.exe"}', encoding="utf-8")
    legacy = KoyoriCompanionSettings.load(tmp_path)
    assert not legacy.asr_enabled and legacy.asr_auto_send and legacy.asr_language == "auto"
    assert not legacy.asr_managed_python and not legacy.asr_model_dir and not legacy.asr_input_device
    configured = replace(legacy, asr_enabled=True, asr_managed_python="asr.exe", asr_model_dir="models",
                         asr_language="yue", asr_input_device="USB 麦克风", asr_auto_send=False)
    configured.save(tmp_path)
    assert KoyoriCompanionSettings.load(tmp_path) == configured
    with pytest.raises(ValueError, match="COMPANION_ASR_BACKEND_INVALID"):
        replace(legacy, asr_backend="other")
    with pytest.raises(ValueError, match="COMPANION_SETTINGS_FLAG_INVALID"):
        replace(legacy, asr_auto_send="yes")


def test_sensevoice_separates_emotion_and_event_markers_from_transcript():
    assert _parse_sensevoice_output("<|zh|><|HAPPY|><|Speech|>你好。", lambda _: "你好。😊") == ("你好。", "happy")
    assert _parse_sensevoice_output("<|nospeech|><|Event_UNK|>", lambda _: "❓") == ("", "")
    assert _parse_sensevoice_output("<|ja|>こんにちは", lambda text: text) == ("こんにちは", "")


def test_managed_asr_reuses_pid_and_releases_on_disable_or_close(tmp_path, monkeypatch):
    worker = tmp_path / "worker.py"
    worker.write_text(dedent("""
        import json
        import os
        import sys
        import time
        from pathlib import Path
        for line in sys.stdin:
            request = json.loads(line)
            if request["op"] == "shutdown":
                break
            assert request["op"] == "transcribe" and Path(request["wav_path"]).is_file()
            if request["language"] == "block":
                Path(__file__).with_suffix(".entered").touch()
                time.sleep(60)
            print(json.dumps({"ok": True, "text": request["language"] + ":" + str(os.getpid()),
                              "emotion_hint": "happy"}), flush=True)
    """), encoding="utf-8")
    wav = tmp_path / "语音.wav"
    wav.write_bytes(_wav(.4))
    model_dir = tmp_path / "weights"
    settings = KoyoriCompanionSettings(asr_enabled=True, tts_managed_python=sys.executable,
                                      asr_model_dir=str(model_dir))
    monkeypatch.setattr("automation_studio.koyori_companion_service.ManagedSubprocessASRProvider",
                        lambda config, **options: ManagedSubprocessASRProvider(config, worker_script=worker, **options))
    service = KoyoriCompanionService(settings, base_dir=tmp_path)
    statuses = []
    service.add_state_listener(lambda state: statuses.append(state.asr_status))
    try:
        provider = service.asr
        assert provider._process is None and service.snapshot().asr_status == "idle"
        failed = service.transcribe_audio(wav)
        assert not failed.ok and "SenseVoiceSmall" in failed.error
        assert service.snapshot().asr_status == "error" and provider._process is None
        model_dir.mkdir()
        statuses.clear()
        first = service.transcribe_audio(wav)
        process = provider._process
        language, worker_pid = first.text.split(":")
        assert first.ok and language == "auto" and worker_pid.isdecimal() and first.emotion_hint == "happy"
        service.apply_settings(replace(settings, asr_language="ja", asr_input_device="USB", asr_auto_send=False))
        assert service.asr is provider and provider._process is process
        second = service.transcribe_audio(wav)
        assert second.ok and second.text == f"ja:{worker_pid}" and provider._process is process
        assert list(dict.fromkeys(statuses)) == ["loading", "ready", "transcribing"]
        assert statuses[-1] == "ready"
        service.apply_settings(replace(settings, asr_enabled=False))
        assert service.asr is None and service.snapshot().asr_status == "off"
        assert process.poll() == 0 and not provider._reader.is_alive()
        service.apply_settings(settings)
        assert service.transcribe_audio(wav).ok
        provider = service.asr
        process = provider._process
        service.apply_settings(replace(settings, asr_language="block"), save=False)
        results = []
        active = Thread(target=lambda: results.append(service.transcribe_audio(wav)), daemon=True)
        active.start()
        try:
            _until(worker.with_suffix(".entered").exists)
            service.close()
        finally:
            active.join(5)
        assert not active.is_alive() and not results[0].ok
        assert process.poll() is not None and not provider._reader.is_alive()
    finally:
        service.close()


def test_legacy_settings_and_voice_preset_validation(tmp_path):
    (tmp_path / "companion_settings.json").write_text(
        json.dumps({"tts_enabled": True, "unknown_old_option": "keep loading"}), encoding="utf-8",
    )
    legacy = KoyoriCompanionSettings.load(tmp_path)
    assert legacy.tts_enabled and legacy.voice_presets == []
    assert legacy.local_chat_keep_alive == "3m" and legacy.local_vision_model == ""
    preset = dict(name="声线 A", ref_audio_path="a.wav", prompt_text="参考", text_lang="ja", prompt_lang="zh")
    settings = replace(legacy, voice_presets=[preset])
    settings.save(tmp_path)
    assert KoyoriCompanionSettings.load(tmp_path) == settings
    with pytest.raises(ValueError, match="COMPANION_VOICE_PRESET_NAME_INVALID"):
        replace(legacy, voice_presets=[preset, preset])
    with pytest.raises(ValueError, match="COMPANION_VOICE_PRESET_FIELDS_INVALID"):
        replace(legacy, voice_presets=[dict(preset, prompt_lang=False)])


@pytest.mark.parametrize("ollama", [False, True])
def test_single_bound_frame_scaled_to_jpeg_and_kept_out_of_history(tmp_path, ollama):
    diagnostic = _bound_frame_artifact(tmp_path / "visual_context")
    frames = []

    def read_frame():
        frames.append(1)
        return diagnostic

    def reply(path, _body):
        if path == "/api/version":
            return (200, {}, b'{"version":"0.34.0"}') if ollama else (404, {}, b"")
        message = {"content": "[happy] 看到了。"}
        if ollama:
            return 200, {}, _ollama_chunk(message["content"], done=True)
        body = {"choices": [{"message": message}]}
        return 200, {}, json.dumps(body).encode()

    with _http_server(reply) as (base, calls):
        settings = KoyoriCompanionSettings(
            chat_backend="local_openai_http", local_chat_endpoint=base + "/v1/chat/completions",
            local_chat_model="chat", local_vision_model="vision", local_chat_keep_alive="0",
        )
        service = KoyoriCompanionService(settings, base_dir=tmp_path,
                                         visual_fetcher=read_frame, visual_state_dir=tmp_path)
        try:
            result = service.chat("看一眼", attach_bound_window=True)
            assert result.ok, result.error
            endpoint, payload = calls[-1]
            assert endpoint == ("/api/chat" if ollama else "/v1/chat/completions")
            assert payload["model"] == "vision"
            message = payload["messages"][-1]
            if ollama:
                assert payload["keep_alive"] == "0" and message["content"] == "看一眼"
                encoded, = message["images"]
            else:
                assert "keep_alive" not in payload
                text, image_url = message["content"]
                assert text == {"type": "text", "text": "看一眼"}
                prefix, encoded = image_url["image_url"]["url"].split(",", 1)
                assert prefix == "data:image/jpeg;base64"
            with Image.open(BytesIO(b64decode(encoded))) as image:
                assert image.format == "JPEG" and image.size == (1440, 720)
            assert result.history[0].user == "看一眼" and encoded not in repr(result.history)
            ordinary = service.chat("再聊一句")
            assert ordinary.ok and len(frames) == 1
            assert calls[-1][1]["model"] == "chat"
            assert "images" not in calls[-1][1]["messages"][-1] and encoded not in repr(calls[-1])
            service.apply_settings(replace(settings, local_vision_model="", local_chat_keep_alive=""), save=False)
            second = service.chat("再看一眼", attach_bound_window=True)
            assert second.ok and len(frames) == 2
            assert calls[-1][1]["model"] == "chat" and "keep_alive" not in calls[-1][1]
        finally:
            service.close()


@pytest.mark.parametrize("scenario,code", [
    ("unbound", "COMPANION_BOUND_WINDOW_REQUIRED"),
    ("outside", "COMPANION_VISUAL_PATH_REJECTED"),
    ("expired", "COMPANION_VISUAL_EXPIRED"),
    ("tampered", "COMPANION_VISUAL_IMAGE_MISMATCH"),
    ("desktop", "COMPANION_BOUND_WINDOW_REQUIRED"),
])
def test_bound_frame_rejected_before_model_dispatch(tmp_path, scenario, code):
    directory = tmp_path / ("outside" if scenario == "outside" else "visual_context")
    diagnostic = _bound_frame_artifact(directory)
    artifact = diagnostic["artifact"]
    if scenario == "unbound":
        diagnostic = {"ok": False, "reason": "NO_BOUND_WINDOW"}
    elif scenario == "expired":
        artifact["expires_at_ms"] = 1
    elif scenario == "tampered":
        artifact["sha256"] = "0" * 64
    elif scenario == "desktop":
        artifact["source_frame_manifest"]["coordinate_space"] = "screen"
    with _http_server(lambda *_: (500, {}, b"")) as (base, calls):
        service = KoyoriCompanionService(KoyoriCompanionSettings(
            chat_backend="local_openai_http", local_chat_endpoint=base + "/chat", local_chat_model="model",
        ), base_dir=tmp_path, visual_fetcher=lambda: diagnostic, visual_state_dir=tmp_path)
        try:
            result = service.chat("看一眼", attach_bound_window=True)
            assert not result.ok and result.error.startswith(code)
            assert not calls and not result.history
        finally:
            service.close()


def test_brain_vision_uses_verified_attachment_only_after_consent(tmp_path):
    diagnostic = _bound_frame_artifact(tmp_path / "visual_context")
    fetches = []

    class Host:
        supported = ()

        def resolve(self, *_):
            return SimpleNamespace(network_scope="OFFICIAL_HTTPS", supported_sensory_kinds=self.supported)

        def invoke(self, _projection, request, *, sensory_attachment_repository, cloud_consent, **_):
            assert cloud_consent is True
            attachment, = request.sensory_attachments
            assert attachment.kind == "IMAGE_FRAME"
            materialized = sensory_attachment_repository.materialize(attachment)
            assert sha256(materialized.data).hexdigest() == diagnostic["artifact"]["sha256"]
            return SimpleNamespace(response=SimpleNamespace(intent=SimpleNamespace(
                intent_kind="RESPOND", capability_handle="", summary="看到了。",
            )), error_code="")

    def fetch():
        fetches.append(1)
        return diagnostic

    host = Host()
    settings = KoyoriCompanionSettings(chat_provider_id="cloud", chat_model_id="vision")
    service = KoyoriCompanionService(settings, base_dir=tmp_path, provider_host=host,
                                     visual_fetcher=fetch, visual_state_dir=tmp_path)
    try:
        assert service.chat("看看", attach_bound_window=True).error == "BE2_CLOUD_PROJECTION_NOT_AUTHORIZED"
        unsupported = service.chat("看看", attach_bound_window=True, cloud_consent=True)
        assert unsupported.error.startswith("COMPANION_VISION_PROVIDER_UNSUPPORTED")
        assert not fetches
        host.supported = ("IMAGE_FRAME",)
        approved = service.chat("看看", attach_bound_window=True, cloud_consent=True)
        assert approved.ok and fetches == [1] and approved.history[0].user == "看看"
    finally:
        service.close()


@pytest.mark.parametrize("identity", [("gemini", "gemini-3.5-flash-lite"), ("provider.deepseek.api", "deepseek-flash")])
def test_companion_vision_reaches_official_worker_as_an_image(tmp_path, monkeypatch, capsys, identity):
    from automation_studio.brain_provider_host import BrainProviderHost
    from automation_studio.brain_embodiment_contract import validate_brain_provider_candidate
    from provider_workers import openai_brain_provider_worker as openai

    provider_id, model_id = identity
    host = BrainProviderHost.from_registry_file("config/resident_brain_provider_registry.json")
    spec = host.resolve(*identity)
    diagnostic = _bound_frame_artifact(tmp_path / "visual_context")
    outbound = []
    candidate = {"disposition": "CANDIDATE", "summary": "看到了", "error_code": "", "intent": {
        "intent_kind": "RESPOND", "summary": "看到了", "capability_handle": "", "confidence": 0.9, "arguments": {},
    }}

    def response(payload):
        outbound.append(payload)
        return {"model": model_id, "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(candidate)}}]}

    if provider_id == "provider.deepseek.api":
        monkeypatch.syspath_prepend(str(Path("provider_workers").resolve()))
        deepseek = import_module("deepseek_brain_provider_worker")
        monkeypatch.setenv("DEEPSEEK_API_KEY", "fixture-credential")
        monkeypatch.setattr(deepseek, "_http", lambda _path, _key, _timeout, payload: response(payload))
        run_worker = deepseek.handle
    else:
        monkeypatch.setenv("GEMINI_API_KEY", "fixture-credential")
        monkeypatch.setenv("AUTOMATION_STUDIO_BRAIN_PROVIDER_NETWORK_SCOPE", "OFFICIAL_HTTPS")
        monkeypatch.setattr(openai, "request_completion", lambda _url, payload, **_kw: response(payload))

        def run_worker(envelope):
            monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=BytesIO(json.dumps(envelope).encode())))
            openai.main()
            return json.loads(capsys.readouterr().out)

    def invoke(projection, request, *, sensory_attachment_repository, **_options):
        attachments = host._materialize_sensory_attachments(
            spec=spec, request=request, now_ms=int(time() * 1000), repository=sensory_attachment_repository,
        )
        turn = host._provider_turn_input(projection, request, attachments)
        result = run_worker({
            "schema": openai.WORKER_REQUEST_SCHEMA, "provider_id": provider_id, "model_id": model_id,
            "network_scope": "OFFICIAL_HTTPS", "settings": dict(spec.settings), "turn": turn,
            "provider_capabilities": {"supported_sensory_kinds": ["IMAGE_FRAME"]},
        })
        assert result["ok"], result
        validated = validate_brain_provider_candidate(request, result["candidate"],
                                                       provider_id=provider_id, model_id=model_id)
        return SimpleNamespace(response=validated, error_code="")

    monkeypatch.setattr(host, "invoke", invoke)
    service = KoyoriCompanionService(KoyoriCompanionSettings(chat_provider_id=provider_id, chat_model_id=model_id),
                                     base_dir=tmp_path, provider_host=host, visual_fetcher=lambda: diagnostic,
                                     visual_state_dir=tmp_path)
    try:
        result = service.chat("看一眼", attach_bound_window=True, cloud_consent=True)
        assert result.ok, result.error
        parts = outbound[0]["messages"][-1]["content"]
        data_url = parts[1]["image_url"]["url"]
        assert data_url.startswith("data:image/png;base64,")
        assert sha256(b64decode(data_url.split(",", 1)[1])).hexdigest() == diagnostic["artifact"]["sha256"]
        assert diagnostic["artifact"]["path"] not in repr(outbound)
    finally:
        service.close()


def test_tts_status_reports_loading_ready_and_error_detail(tmp_path):
    settings = KoyoriCompanionSettings(
        tts_enabled=True,
        tts_backend="managed_gpt_sovits",
        tts_managed_python=str(tmp_path / "missing-python.exe"),
        tts_managed_repo_dir=str(tmp_path),
    )
    service = KoyoriCompanionService(settings, base_dir=tmp_path, tts_player=lambda _path: None)
    try:
        assert service.snapshot().tts_status == "idle"
        assert "首次" in service.snapshot().tts_detail
        old_speech = service.speech
        service.apply_settings(replace(settings, tts_text_lang="auto"), save=False)
        assert service.speech is old_speech and service.speech.provider.settings.tts_text_lang == "auto"
        service.express("测试缺失路径")
        _until(lambda: service.snapshot().tts_status == "error")
        assert "COMPANION_MANAGED_VOICE_PYTHON_REQUIRED" in service.snapshot().tts_detail
        service.apply_settings(replace(settings, tts_enabled=False), save=False)
        assert service.snapshot().tts_status == "off" and service.snapshot().tts_detail == ""
    finally:
        service.close()


def test_managed_voice_device_mode_and_sentence_chunked_reply(tmp_path, monkeypatch):
    from automation_studio.koyori_companion_service import _split_speech_chunks

    with pytest.raises(ValueError, match="COMPANION_TTS_DEVICE_INVALID"):
        KoyoriCompanionSettings(tts_managed_device="mps")

    assert _split_speech_chunks("你好，我是 コヨリ。") == ("你好，我是 コヨリ。",)
    chunks = _split_speech_chunks(
        "哇，这幅画的配色好通透！头发的高光和眼神画得很有灵气。画完这一层记得稍微活动一下手腕哦！"
    )
    assert len(chunks) == 3
    assert chunks[0] == "哇，这幅画的配色好通透！" and chunks[-1].endswith("手腕哦！")

    reference = tmp_path / "ref.wav"
    reference.write_bytes(_wav(.08))
    worker = tmp_path / "worker_device.py"
    worker.write_text(dedent("""
        import argparse, json, shutil, sys
        parser = argparse.ArgumentParser()
        parser.add_argument("--engine")
        parser.add_argument("--repo-dir")
        parser.add_argument("--model-dir")
        parser.add_argument("--device")
        args = parser.parse_args()
        for line in sys.stdin:
            req = json.loads(line)
            if req["op"] == "shutdown":
                break
            shutil.copyfile(req["ref_audio_path"], req["output_wav_path"])
            device = "cuda" if args.device == "auto" else "cpu"
            print(json.dumps({"ok": True, "wav_path": req["output_wav_path"], "device": device}), flush=True)
    """), encoding="utf-8")

    spoken = []
    settings = KoyoriCompanionSettings(
        tts_enabled=True, tts_backend="managed_gpt_sovits", tts_managed_python=sys.executable,
        tts_managed_repo_dir=str(tmp_path), tts_managed_device="auto", tts_ref_audio_path=str(reference),
    )
    service = KoyoriCompanionService(settings, base_dir=tmp_path / "c", tts_player=lambda _p: None)
    try:
        service.speech.provider._script = worker
        orig_start = service.speech.provider.start

        def record_start(expr):
            spoken.append(expr.text)
            return orig_start(expr)

        monkeypatch.setattr(service.speech.provider, "start", record_start)
        long_reply = "第一句先立刻开口说出来！第二句紧接着排队播报出来。第三句收尾提醒你喝口水呀！"
        service.express(long_reply, emotion="happy")
        _until(lambda: len(spoken) == 3 and not service.snapshot().speaking and service.snapshot().tts_status == "ready")
        assert service.snapshot().bubble_text == long_reply
        assert spoken == list(_split_speech_chunks(long_reply))
        assert "（GPU）" in service.snapshot().tts_detail

        old_speech = service.speech
        service.apply_settings(replace(settings, tts_managed_device="cpu"), save=False)
        assert service.speech is not old_speech
        service.speech.provider._script = worker
        service.express("切回 CPU 省显存。")
        _until(lambda: "（CPU）" in service.snapshot().tts_detail and not service.snapshot().speaking)
    finally:
        service.close()
