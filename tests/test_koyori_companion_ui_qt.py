from dataclasses import replace
from hashlib import sha256
from struct import pack, unpack
from threading import Event, Thread
from time import monotonic, sleep
import json
import wave
from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtCore import QPoint, QSettings, Qt, QThread, QTimer
from PySide6.QtGui import QColor, QImage
from PySide6.QtMultimedia import QAudioFormat, QtAudio
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QInputDialog, QMenu, QMessageBox, QPushButton, QSystemTrayIcon

from automation_studio import koyori_desktop_shell
from automation_studio.blueprint_live_patch import canonical_blueprint_sha256
from automation_studio.blueprint_v2 import BlueprintV2Edge, BlueprintV2Node, BlueprintV2Project, save_blueprint_v2
from automation_studio.koyori_companion_service import CompanionAsrResult, CompanionChatResult, KoyoriCompanionService
from automation_studio.koyori_companion_settings import (
    KoyoriCompanionSettings, VTS_MOTION_PRESETS, consume_companion_events, publish_companion_event,
)
from automation_studio.koyori_mcp_gateway import KoyoriMcpGateway
from automation_studio.persona_profile import DEFAULT_PERSONA_ID
from automation_studio.project_editing_identity import materialize_project_editing_identity
from automation_studio.ui_qt import koyori_mic_recorder, main_window, runtime_worker, vts_spout_receiver
from automation_studio.ui_qt.global_hotkeys import GlobalRuntimeHotkeyManager
from automation_studio.ui_qt.koyori_companion_host import KoyoriCompanionHost
from automation_studio.ui_qt.widgets import koyori_pet_window
from tests.qt_workspace_cleanup import clean_close_window
from tests.test_blueprint_debug_navigation import app, isolated
from tests.test_koyori_companion_foundation import _bound_frame_artifact, _http_server, _ollama_chunk, _vts_server, _wav
from tests.test_s3_physical_text_blueprint import _owner


REGRESSION_META = {
    "tiers": ("focused",), "area": "desktop_companion_workbench", "serial": True, "parallel_safe": False,
    "writes": ("tmp_path",), "source_chain": True, "materializes_shared_artifact": False,
}


def test_mic_recorder_uses_preferred_float_stereo_and_discards_short_recording(app, tmp_path, monkeypatch):
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    fmt = QAudioFormat()
    fmt.setSampleRate(48_000)
    fmt.setChannelCount(2)
    fmt.setSampleFormat(QAudioFormat.SampleFormat.Float)
    checked = []
    state = {"frames": 12_000}
    stopped = []
    deleted = []

    def supports(requested):
        checked.append((requested.sampleRate(), requested.channelCount(), requested.sampleFormat()))
        return False

    device = SimpleNamespace(description=lambda: "USB Audio", isNull=lambda: False,
                             isFormatSupported=supports, preferredFormat=lambda: fmt)
    monkeypatch.setattr(koyori_mic_recorder, "QMediaDevices",
                        SimpleNamespace(audioInputs=lambda: [device], defaultAudioInput=lambda: device))

    class AudioSource:
        def __init__(self, current, audio_format, _parent):
            assert current is device and audio_format == fmt

        def start(self, output):
            output.write(pack("=ff", -.5, .25) * state["frames"])

        def error(self):
            return QtAudio.Error.NoError

        def stop(self):
            stopped.append(True)

        def deleteLater(self):
            deleted.append(True)

    monkeypatch.setattr(koyori_mic_recorder, "QAudioSource", AudioSource)
    recorder = koyori_mic_recorder.KoyoriMicRecorder()
    assert koyori_mic_recorder.available_input_devices() == ["USB Audio"]
    recorder.start("USB Audio")
    path = recorder.stop()
    assert checked[0] == (16_000, 1, QAudioFormat.SampleFormat.Int16)
    with wave.open(str(path), "rb") as wav:
        assert (wav.getframerate(), wav.getnchannels(), wav.getsampwidth(), wav.getnframes()) == (48_000, 2, 2, 12_000)
        assert unpack("<hh", wav.readframes(1)) == (-16384, 8192)
    path.unlink()
    state["frames"] = 100
    recorder.start("Missing device")
    assert recorder.stop() is None
    recorder.start()
    recorder.cancel()
    assert len(stopped) == len(deleted) == 3 and not list(tmp_path.iterdir())


def test_global_ptt_hotkey_holds_until_vk_release_and_cleans_up(app, monkeypatch):
    parent = QPushButton()
    key_down = {"held": True}
    events = []
    registered = []

    class FakeManager:
        def __init__(self, _app, _parent, *, bindings, prefer_system_wide):
            self.bindings = bindings
            self._cbs = []
            self.triggered = SimpleNamespace(connect=self._cbs.append)

        def register(self):
            registered.append(("register", self.bindings[0].sequence, self.bindings[0].native_virtual_key))

        def unregister(self):
            registered.append(("unregister", self.bindings[0].sequence))

        def deleteLater(self):
            pass

        def status_snapshot(self):
            return {"bindings": [{"registered": True, "system_wide": True, "error": ""}]}

    monkeypatch.setattr(koyori_mic_recorder, "GlobalRuntimeHotkeyManager", FakeManager)
    hotkey = koyori_mic_recorder.GlobalPttHotkey(parent, is_key_down=lambda _vk: key_down["held"])
    hotkey.pressed.connect(lambda: events.append("pressed"))
    hotkey.released.connect(lambda: events.append("released"))
    try:
        assert "已启用全局按住说话：F8" in hotkey.configure(True, "F8")
        assert registered == [("register", "F8", 0x77)]
        hotkey._on_triggered("companion.ptt")
        assert events == ["pressed"]
        hotkey._check_released()
        assert events == ["pressed"]
        key_down["held"] = False
        hotkey._check_released()
        assert events == ["pressed", "released"]
        assert hotkey.configure(False, "F8") == "未启用"
        assert registered[-1] == ("unregister", "F8")
        assert "格式无效" in hotkey.configure(True, "NotAKey+???")
    finally:
        hotkey.close()
        parent.deleteLater()


def test_spout_crop_preserves_premultiplied_alpha_and_wide_model():
    width, height = 160, 90
    buffer = bytearray(width * height * 4)
    pixels = np.frombuffer(buffer, dtype=np.uint8).reshape(height, width, 4)
    pixels[:48, 60:100] = (0, 64, 128, 128)
    pixels[-1, 78:82] = (255, 0, 0, 255)
    image, crop = vts_spout_receiver._frame_image(buffer, width, height, height, None)
    assert crop == (35, 90) and image.width() == image.height() == 90
    assert image.format() == QImage.Format_RGBA8888_Premultiplied
    assert image.pixelColor(0, 0).alpha() == 0
    assert image.pixelColor(25, 0).getRgb() == (0, 128, 255, 128)
    for left in (32, 92, 40, 96, 52, 85):
        pixels[:48] = 0
        pixels[:48, left:left + 40] = (0, 64, 128, 128)
        moved, same_crop = vts_spout_receiver._frame_image(buffer, width, height, height, crop)
        assert same_crop == crop and moved.width() == 90
        assert [x for x in range(90) if moved.pixelColor(x, 89).red() == 255] == [43, 44, 45, 46]
    pixels[:, 10:149] = (0, 64, 128, 128)
    wide, reset_crop = vts_spout_receiver._frame_image(buffer, width, height, height, None)
    assert reset_crop == (0, 160) and wide.width() == 160
    assert sum(wide.pixelColor(x, 0).alpha() > 8 for x in range(wide.width())) == 139


def test_spout_receiver_pet_and_settings_lifecycle(make_host, app, tmp_path, monkeypatch):
    names = ["OtherSender", "vTubeSecondary", "VTubeStudioSpout"]
    dimensions = 160, 90
    frames = Event()
    frames.set()
    lifecycle = []

    class Receiver:
        updated = True

        def createOpenGL(self):
            lifecycle.append(("open", QThread.currentThread() != app.thread()))
            return True

        def isGLDXReady(self):
            return True

        def getSenderList(self):
            return names

        def setReceiverName(self, name):
            lifecycle.append(("bind", name))

        def getSenderName(self):
            # Reproduce SpoutGL 0.1.2 returning sender width from getSenderName().
            return dimensions[0]

        def getActiveSender(self):
            return "VTubeStudioSpout"

        def receiveImage(self, buffer, fmt, invert, fbo):
            assert (fmt, invert, fbo) == (1, False, 0)
            if self.updated:
                assert buffer is None
                return True
            assert len(buffer) == dimensions[0] * dimensions[1] * 4
            if not frames.is_set():
                return False
            pixels = np.frombuffer(buffer, dtype=np.uint8).reshape(dimensions[1], dimensions[0], 4)
            pixels[:, 60:100] = (8, 88, 54, 192)
            return True

        def isUpdated(self):
            updated, self.updated = self.updated, False
            return updated

        def getSenderWidth(self):
            return dimensions[0]

        def getSenderHeight(self):
            return dimensions[1]

        def isFrameNew(self):
            return True

        def releaseReceiver(self):
            lifecycle.append(("release", QThread.currentThread() != app.thread()))

        def closeOpenGL(self):
            lifecycle.append(("close", QThread.currentThread() != app.thread()))

    monkeypatch.setattr(vts_spout_receiver, "_spout_module", lambda: SimpleNamespace(
        SpoutReceiver=Receiver, enums=SimpleNamespace(GL_RGBA=1),
        helpers=SimpleNamespace(isBufferEmpty=lambda buffer: not any(buffer)),
    ))
    with _vts_server() as (url, _, _):
        service = KoyoriCompanionService(KoyoriCompanionSettings(
            pet_enabled=True, vts_enabled=True, vts_ws_url=url,
            tts_enabled=True, tts_backend="managed_gpt_sovits", asr_enabled=True,
        ), base_dir=tmp_path)
        speech, asr, vts = service.speech, service.asr, service.vts
        host = make_host(service)
        panel, pet = host.panel, host.pet_window
        host.attach_tray_menu(tray := QMenu())
        click = next(action for action in tray.actions() if action.text() == "桌宠鼠标穿透")
        anchor = pet.frameGeometry().bottom()
        panel.click_through_button.click()
        assert pet.click_through and click.isChecked() and panel.click_through_button.text() == "解除穿透"
        click.trigger()
        assert not pet.click_through and not service.settings.pet_click_through
        pet.click_through_requested.emit(True)
        assert click.isChecked() and KoyoriCompanionSettings.load(tmp_path).pet_click_through
        panel.click_through_button.click()
        assert not pet.click_through and not click.isChecked()

        _wait(app, lambda: service.vts_status().state == "connected")
        panel._refresh_spout_senders()
        _wait(app, lambda: panel.vts_spout_sender.findData("VTubeStudioSpout") >= 0)
        panel.vts_spout_enabled.setChecked(True)
        panel.vts_spout_height.setValue(350)
        panel.vts_autonomous_motion.setChecked(False)
        panel.vts_cursor_gaze.setChecked(False)
        panel.vts_lip_sync.setChecked(False)
        panel._apply_settings()
        _wait(app, lambda: not panel.settings_busy and pet.avatar.width() == 350)
        receiver = host._spout
        thread = receiver._thread
        assert ("bind", "VTubeStudioSpout") in lifecycle
        assert pet.frameGeometry().bottom() == anchor
        assert pet.avatar.spout_frame.toImage().pixelColor(0, 0).alpha() == 0
        assert pet.avatar.spout_frame.toImage().pixelColor(175, 175).alpha() == 192
        assert panel.spout_status.text() == "接收中 · VTubeStudioSpout (160×90)"
        pet.toggle_chat()
        assert pet.frameGeometry().bottom() == anchor
        pet.toggle_chat()
        pet.spout_height_previewed.emit(440)
        _wait(app, lambda: pet.avatar.height() == 440)
        assert panel.vts_spout_height.value() == 440
        pet.spout_height_requested.emit(280)
        _wait(app, lambda: pet.avatar.width() == 280)
        assert pet.frameGeometry().bottom() == anchor
        assert host._spout is receiver and service.vts is vts and service.speech is speech and service.asr is asr
        saved = KoyoriCompanionSettings.load(tmp_path)
        assert saved.vts_spout_enabled and saved.vts_spout_height == 280 and saved.vts_spout_sender_name == ""
        assert not (saved.vts_autonomous_motion_enabled or saved.vts_cursor_gaze_enabled or saved.vts_lip_sync_enabled)
        panel._load_settings()
        assert panel.vts_spout_height.value() == 280 and panel.vts_spout_enabled.isChecked()

        frames.clear()
        _wait(app, lambda: "已断流" in panel.spout_status.text())
        assert pet.avatar.spout_frame.isNull() and (pet.avatar.width(), pet.avatar.height()) == (156, 144)
        assert pet.frameGeometry().bottom() == anchor
        host.set_pet_enabled(False)
        assert host._spout is None and not thread.is_alive()
        host.close()
        assert lifecycle == [("open", True), ("bind", "VTubeStudioSpout"), ("release", True), ("close", True)]


def test_press_to_talk_routes_transcript_cleans_wav_and_preserves_consent(make_host, app, tmp_path, monkeypatch):
    service = KoyoriCompanionService(KoyoriCompanionSettings(pet_enabled=True, chat_backend="local_openai_http"),
                                     base_dir=tmp_path / "companion")
    host = make_host(service)
    panel = host.panel
    pet = host.pet_window
    pet.toggle_chat()
    assert panel.ptt_button.isHidden() and pet.ptt_button.isHidden()
    panel.tabs.setCurrentIndex(2)
    panel.asr_enabled.setChecked(True)
    panel.asr_model_dir.setText(str(tmp_path / "model"))
    monkeypatch.setattr("automation_studio.ui_qt.panels.koyori_companion_panel.available_input_devices",
                        lambda: ["USB Audio"])
    panel.refresh_input_devices.click()
    panel.asr_input_device.setCurrentIndex(panel.asr_input_device.findData("USB Audio"))
    _button(panel, "保存并生效").click()
    _wait(app, lambda: not panel.settings_busy)
    panel.tabs.setCurrentIndex(0)
    assert panel.ptt_button.isVisible() and pet.ptt_button.isVisible()
    assert panel.asr_badge.text() == "耳朵 · 待机"
    assert KoyoriCompanionSettings.load(service.data_dir).asr_input_device == "USB Audio"

    wav = tmp_path / "ptt.wav"
    entered, release = Event(), Event()
    actions, received = [], []
    monkeypatch.setattr(panel._mic, "start", lambda device: actions.append(("start", device)))
    monkeypatch.setattr(panel._mic, "stop", lambda: actions.append("stop") or wav)
    monkeypatch.setattr(panel._mic, "cancel", lambda: actions.append("cancel"))

    def transcribe(path):
        assert path == wav and path.exists()
        service._update(asr_status="transcribing")
        entered.set()
        assert release.wait(3)
        service._update(asr_status="ready")
        return CompanionAsrResult(True, "听到了", "happy")

    def chat(text, *, attach_bound_window, **_options):
        received.append((text, attach_bound_window))
        return CompanionChatResult(True, "收到")

    monkeypatch.setattr(service, "transcribe_audio", transcribe)
    monkeypatch.setattr(service, "chat", chat)
    panel.include_bound_window.setChecked(True)
    wav.write_bytes(_wav(.4))
    panel.ptt_button.pressed.emit()
    assert panel.ptt_button.text() == "松开识别…" and not pet.ptt_button.isEnabled()
    panel.ptt_button.released.emit()
    try:
        _wait(app, lambda: entered.is_set() and panel.asr_badge.text() == "耳朵 · 识别中…")
        assert not panel.ptt_button.isEnabled() and wav.exists()
    finally:
        release.set()
    _wait(app, lambda: not panel.ptt_busy and not panel.chat_busy)
    assert received == [("听到了", True)] and not wav.exists()
    assert panel.asr_status_label.text() == "耳朵状态 · 已就绪"

    pet.attach_window.setChecked(True)
    wav.write_bytes(_wav(.4))
    pet.ptt_button.pressed.emit()
    pet.ptt_button.released.emit()
    _wait(app, lambda: not panel.ptt_busy and not panel.chat_busy)
    assert received == [("听到了", True)] * 2 and not wav.exists()

    service.apply_settings(replace(service.settings, asr_auto_send=False), save=False)
    wav.write_bytes(_wav(.4))
    pet.ptt_button.pressed.emit()
    pet.ptt_button.released.emit()
    _wait(app, lambda: not panel.ptt_busy)
    assert pet.chat_input.text() == "听到了" and len(received) == 2 and not wav.exists()

    service.apply_settings(replace(service.settings, asr_auto_send=True), save=False)
    monkeypatch.setattr(service, "chat_requires_cloud_consent", lambda: True)
    panel.cloud_consent.setChecked(True)
    wav.write_bytes(_wav(.4))
    panel.ptt_button.pressed.emit()
    panel.ptt_button.released.emit()
    _wait(app, lambda: not panel.ptt_busy)
    assert panel.chat_input.text() == "听到了" and not panel.cloud_consent.isChecked()
    assert len(received) == 2 and not wav.exists()

    panel.ptt_button.pressed.emit()
    panel.tabs.setCurrentIndex(2)
    assert not panel.ptt_busy and actions[-1] == "cancel"


def _wait(app, predicate, *, timeout=8):
    end = monotonic() + timeout
    while monotonic() < end:
        app.processEvents()
        if predicate():
            return
        sleep(.012)
    assert predicate()


def _button(widget, label):
    return next(button for button in widget.findChildren(QPushButton) if button.text() == label)


@pytest.fixture
def make_window(app, isolated, tmp_path, monkeypatch):
    monkeypatch.setattr(main_window, "QSettings", lambda *_args: QSettings(
        str(tmp_path / "settings.ini"), QSettings.IniFormat))
    monkeypatch.setattr(main_window.ModularShellWindow, "_setup_global_runtime_hotkeys", lambda _self: None)
    monkeypatch.setattr(main_window.ModularShellWindow, "_restore_workspace_layout", lambda _self: None)
    monkeypatch.setattr(main_window.ModularShellWindow, "_save_workspace_layout", lambda _self: None)
    windows = []

    def make():
        window = main_window.ModularShellWindow(companion_data_dir=tmp_path / "companion")
        windows.append(window)
        window.show()
        app.processEvents()
        return window

    yield make
    for window in reversed(windows):
        if window.isVisible():
            clean_close_window(window, app)


@pytest.fixture
def make_host(app, tmp_path):
    hosts = []

    def make(service=None, *, visible=True):
        host = KoyoriCompanionHost(base_dir=tmp_path / "companion", service=service)
        hosts.append(host)
        if visible:
            host.panel.show()
        app.processEvents()
        return host

    yield make
    for host in reversed(hosts):
        _wait(app, host.can_close)
        host.close()
        host.panel.close()
        app.processEvents()


def test_companion_tabs_persona_and_partner_persist_across_reopen(make_host, tmp_path):
    host = make_host()
    hub = host.panel
    assert hub.isVisible() and hub.tabs.currentIndex() == 0
    assert [hub.tabs.tabText(i) for i in range(hub.tabs.count())] == [
        "陪伴与对话", "人设与记忆", "语音与 VTube Studio",
    ]
    assert host.pet_window is None and host.service.speech is None
    assert host.service.vts is None

    hub.tabs.setCurrentIndex(1)
    hub.persona_name.setText("小夜")
    hub.persona_address.setText("队长")
    hub.persona_traits.setText("好奇，坦率")
    hub.persona_tone.setText("formal")
    hub.persona_summary.setPlainText("喜欢聊开发日志。")
    _button(hub, "保存人设").click()
    hub.memory_text.setPlainText("## 偏好\n\n- 每天整理测试结果")
    _button(hub, "保存记忆").click()
    assert host.service.personas.get(DEFAULT_PERSONA_ID)["display_name"] == "小夜"
    host.close()
    assert not host.inbox_timer.isActive() and not host.reminder_timer.isActive()

    reopened = make_host()
    reloaded = reopened.panel
    reloaded.tabs.setCurrentIndex(1)
    assert reloaded.persona_address.text() == "队长"
    assert reloaded.persona_summary.toPlainText() == "喜欢聊开发日志。"
    assert reloaded.memory_text.toPlainText().endswith("每天整理测试结果")
    assert (tmp_path / "companion" / "PARTNER.md").is_file()
    _button(reloaded, "恢复默认").click()
    assert reopened.service.personas.get(DEFAULT_PERSONA_ID)["status"] == "reset_to_default"
    assert reloaded.persona_name.text() == "コヨリ"


def test_companion_settings_subpages_switch_and_save_all_sections(make_host, app):
    host = make_host()
    hub = host.panel
    hub.tabs.setCurrentIndex(2)
    assert list(hub.settings_nav_buttons) == ["tts", "asr", "chat", "vts", "pet"]
    assert hub.settings_nav_buttons["tts"].isChecked() and hub.settings_stack.currentIndex() == 0
    assert hub.tts_backend.isVisible() and not hub.asr_ptt_hotkey.isVisible()

    hub.settings_nav_buttons["asr"].click()
    assert hub.settings_stack.currentIndex() == 1
    assert hub.asr_ptt_hotkey.isVisible() and not hub.tts_backend.isVisible()
    hub.asr_ptt_hotkey.setText("F9")

    hub.settings_nav_buttons["chat"].click()
    assert hub.settings_stack.currentIndex() == 2
    assert hub.local_model.isVisible() and not hub.vts_url.isVisible()
    assert not hub.local_chat_disable_thinking.isEnabled()
    hub.chat_backend.setCurrentIndex(hub.chat_backend.findData("local_openai_http"))
    assert hub.local_chat_disable_thinking.isEnabled() and hub.proactive_checkin_watch_window.isEnabled()
    hub.local_chat_disable_thinking.setChecked(True)
    hub.auto_warmup_on_start.setChecked(True)
    hub.proactive_checkin_enabled.setChecked(True)
    hub.proactive_checkin_interval.setValue(25)
    hub.proactive_checkin_watch_window.setChecked(True)

    hub.settings_nav_buttons["vts"].click()
    assert hub.settings_stack.currentIndex() == 3
    assert hub.vts_url.isVisible() and not hub.vts_spout_height.isVisible()

    hub.settings_nav_buttons["pet"].click()
    assert hub.settings_stack.currentIndex() == 4
    assert hub.vts_spout_height.isVisible() and hub.avatar_directory.isVisible()
    hub.vts_spout_height.setValue(420)

    _button(hub, "保存并生效").click()
    _wait(app, lambda: not hub.settings_busy)
    saved = KoyoriCompanionSettings.load(host.service.data_dir)
    assert saved.asr_ptt_hotkey == "F9" and saved.vts_spout_height == 420
    assert saved.auto_warmup_on_start and saved.local_chat_disable_thinking
    assert saved.proactive_checkin_enabled and saved.proactive_checkin_watch_window
    assert saved.proactive_checkin_interval_min == 25


def test_companion_warmup_auto_and_tray_share_background_singleflight(make_host, app, tmp_path, monkeypatch):
    service = KoyoriCompanionService(KoyoriCompanionSettings(
        auto_warmup_on_start=True, chat_backend="local_openai_http", local_chat_model="gemma4",
    ), base_dir=tmp_path / "companion")
    entered, release = Event(), Event()
    runs = []

    def warmup():
        runs.append(QThread.currentThread() != app.thread())
        entered.set()
        assert release.wait(5)
        return {"llm": (True, "gemma4"), "asr": (False, "未配置权重")}

    monkeypatch.setattr(service, "warmup_models", warmup)
    host = make_host(service)
    panel = host.panel
    host.attach_tray_menu(menu := QMenu())
    action = next(action for action in menu.actions() if action.text() == "一键唤醒模型")
    try:
        _wait(app, entered.is_set)
        assert panel.llm_badge.isVisible() and not panel.warmup_button.isEnabled() and not action.isEnabled()
        panel.warmup_models()
        assert runs == [True]
        release.set()
        _wait(app, lambda: not panel.warmup_busy)
        assert panel.warmup_button.isEnabled() and action.isEnabled()
        assert "Ollama 就绪" in panel.chat_status.text() and "语音识别 失败" in panel.chat_status.text()
        action.trigger()
        _wait(app, lambda: len(runs) == 2 and not panel.warmup_busy)
        assert runs == [True, True]
    finally:
        release.set()


def test_companion_checkin_timer_skips_busy_states_and_does_not_replace_history(make_host, app, monkeypatch):
    host = make_host()
    panel, service = host.panel, host.service
    panel.chat_history.setPlainText("原有对话")
    calls = []
    monkeypatch.setattr(service, "proactive_checkin_due", lambda: not calls)

    def checkin(**_kwargs):
        calls.append(QThread.currentThread() != app.thread())
        return CompanionChatResult(True, "记得活动手腕呀。")

    monkeypatch.setattr(service, "proactive_checkin", checkin)
    for name, busy in (("chat_busy", True), ("_ptt_source", panel), ("settings_busy", True), ("warmup_busy", True)):
        with monkeypatch.context() as patch:
            patch.setattr(panel, name, busy)
            host.tick_reminders()
            assert not panel._chat_checkin
    service._on_speaking_changed(True)
    host.tick_reminders()
    assert not panel._chat_checkin
    service._on_speaking_changed(False)
    host.tick_reminders()
    _wait(app, lambda: panel.chat_status.text() == "记得活动手腕呀。")
    assert calls == [True] and panel.chat_history.toPlainText() == "原有对话"
    host.close()
    assert not host.reminder_timer.isActive()


def test_companion_profiles_share_model_picker_toolbar_tray_and_pet_menu(make_host, app, tmp_path, monkeypatch):
    service = KoyoriCompanionService(
        KoyoriCompanionSettings(chat_backend="local_openai_http", local_chat_model="daily", pet_enabled=True),
        base_dir=tmp_path / "companion",
    )
    host = make_host(service)
    panel = host.panel
    assert not panel.local_chat_profile.model().item(1).isEnabled()
    monkeypatch.setattr("automation_studio.ui_qt.panels.koyori_companion_panel.list_local_chat_models",
                        lambda _: ["daily", "small"])
    panel.refresh_local_models.click()
    _wait(app, lambda: panel.local_light_model.findText("small") >= 0)
    panel.local_light_model.setCurrentText("small")
    panel._apply_settings()
    _wait(app, lambda: not panel.settings_busy and panel.local_chat_profile.model().item(1).isEnabled())

    for name in ("_start_speech", "_start_vts", "_start_asr"):
        monkeypatch.setattr(service, name, lambda: pytest.fail("model switch restarted a companion provider"))
    panel.local_chat_profile.setCurrentIndex(1)
    assert service.settings.active_local_chat_model() == "small"
    assert KoyoriCompanionSettings.load(service.data_dir).local_chat_profile == "light"

    tray = QMenu()
    host.attach_tray_menu(tray)
    submenu, = tray.findChildren(QMenu)
    submenu.aboutToShow.emit()
    assert submenu.actions()[1].isChecked()
    submenu.actions()[0].trigger()
    assert service.settings.active_local_chat_model() == "daily" and panel.local_chat_profile.currentData() == "primary"

    pet_state = []

    def use_pet_menu():
        menu = app.activePopupWidget()
        try:
            submenu = next(child for child in menu.findChildren(QMenu) if child.title() == "本机模型档位")
            pet_state.append(submenu.actions()[0].isChecked())
            submenu.actions()[1].trigger()
        finally:
            menu.close()

    QTimer.singleShot(0, use_pet_menu)
    host.pet_window._show_menu(QPoint(10, 10))
    assert pet_state == [True]
    assert panel.local_chat_profile.currentData() == "light"
    assert service.settings.active_local_chat_model() == "small"


def test_companion_motion_presets_pet_menu_and_live_voice_controls(make_host, app, tmp_path):
    with _vts_server() as (url, calls, _state):
        service = KoyoriCompanionService(KoyoriCompanionSettings(
            vts_enabled=True, vts_ws_url=url, tts_enabled=True, pet_enabled=True,
        ), base_dir=tmp_path / "companion")
        host = make_host(service)
        panel = host.panel
        bridge, speech = service.vts, service.speech
        try:
            _wait(app, lambda: service.vts_status().state == "connected")
            for key, (amplitude, frequency) in VTS_MOTION_PRESETS.items():
                panel.vts_motion_buttons[key].click()
                assert panel.vts_motion_buttons[key].isChecked()
                assert panel.vts_motion_amplitude.value() == round(amplitude * 100)
                assert panel.vts_motion_frequency.value() == round(frequency * 100)
            panel.vts_motion_amplitude.setSliderDown(True)
            panel.vts_motion_amplitude.setValue(30)
            assert service.settings.vts_motion_preset == "custom"
            assert bridge._motion_amplitude == .3
            assert KoyoriCompanionSettings.load(service.data_dir).vts_motion_preset == "lively"
            panel.vts_motion_amplitude.setSliderDown(False)
            panel.vts_motion_frequency.setValue(200)
            saved = KoyoriCompanionSettings.load(service.data_dir)
            assert (saved.vts_motion_preset, saved.vts_motion_amplitude, saved.vts_motion_frequency) == (
                "custom", .3, 2.0,
            )
            assert bridge._motion_frequency == 2

            def use_motion_menu():
                popup = app.activePopupWidget()
                try:
                    menu = next(child for child in popup.findChildren(QMenu) if child.title() == "活体动作")
                    next(action for action in menu.actions() if action.text() == "安静陪画").trigger()
                finally:
                    popup.close()

            QTimer.singleShot(0, use_motion_menu)
            host.pet_window._show_menu(QPoint(10, 10))
            assert panel.vts_motion_buttons["calm"].isChecked()
            assert (bridge._motion_amplitude, bridge._motion_frequency) == VTS_MOTION_PRESETS["calm"]
            panel.tts_speed.setValue(1.30)
            panel.tts_sentence_pause.setValue(240)
            assert service.speech is speech and service.vts is bridge
            assert speech.provider.settings.tts_speed == 1.30 and speech.sentence_pause_ms == 240
            assert sum(kind == "AuthenticationRequest" for kind, _ in calls) == 1
        finally:
            host.close()


@pytest.mark.parametrize("cloud", [False, True])
def test_pet_visual_shortcut_reuses_bound_frame_and_explicit_consent(make_host, app, tmp_path, cloud):
    diagnostic = _bound_frame_artifact(tmp_path / "visual_context", size=(96, 72))
    fetches, invocations = [], []

    def fetch():
        fetches.append(1)
        return diagnostic

    def invoke(_projection, request, *, sensory_attachment_repository, cloud_consent, **_):
        attachment, = request.sensory_attachments
        picture = sensory_attachment_repository.materialize(attachment)
        invocations.append((attachment.kind, sha256(picture.data).hexdigest(), cloud_consent))
        return SimpleNamespace(response=SimpleNamespace(intent=SimpleNamespace(
            intent_kind="RESPOND", capability_handle="", summary="看到了。",
        )), error_code="")

    provider = SimpleNamespace(
        invoke=invoke,
        resolve=lambda *_: SimpleNamespace(
            network_scope="OFFICIAL_HTTPS" if cloud else "LOOPBACK_ONLY", supported_sensory_kinds=("IMAGE_FRAME",),
        ),
    )
    service = KoyoriCompanionService(
        KoyoriCompanionSettings(pet_enabled=True, chat_provider_id="test", chat_model_id="vision"),
        base_dir=tmp_path, provider_host=provider, visual_fetcher=fetch, visual_state_dir=tmp_path,
    )
    host = make_host(service)
    pet = host.pet_window

    def select_visual_chat():
        menu = app.activePopupWidget()
        try:
            next(action for action in menu.actions() if action.text() == "看一眼当前画面并聊聊").trigger()
        finally:
            menu.close()

    QTimer.singleShot(0, select_visual_chat)
    pet._show_menu(QPoint(10, 10))
    if cloud:
        assert pet.chat_area.isVisible() and pet.attach_window.isChecked() and pet.chat_input.text()
        assert not pet.cloud_consent.isHidden() and not pet.cloud_consent.isChecked()
        assert not fetches and not invocations and not host.panel.chat_busy
        pet.cloud_consent.setChecked(True)
        pet.send_button.click()
    _wait(app, lambda: not host.panel.chat_busy and bool(service.chat_history()))
    assert fetches == [1]
    assert invocations == [("IMAGE_FRAME", diagnostic["artifact"]["sha256"], cloud)]
    assert not pet.cloud_consent.isChecked()


def test_companion_persona_page_edits_or_removes_only_selected_note(make_host, app, tmp_path, monkeypatch):
    host = make_host()
    panel = host.panel
    original = "# PARTNER.md\n手写说明\n\n## 偏好\n- 柠檬\n\n## 项目\n- 剧本\n"
    host.service.partner_memory.write_text(original)
    panel.tabs.setCurrentIndex(1)
    assert panel.memory_entries.count() == 2
    panel.memory_entries.setCurrentRow(0)
    monkeypatch.setattr(QInputDialog, "getMultiLineText", lambda *_args: ("乌龙茶", True))
    panel.memory_edit_entry.click()
    updated = original.replace("- 柠檬", "- 乌龙茶")
    assert host.service.partner_memory.read_text() == updated
    panel.memory_entries.setCurrentRow(1)
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.Cancel)
    panel.memory_delete_entry.click()
    assert host.service.partner_memory.read_text() == updated
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.Yes)
    panel.memory_delete_entry.click()
    assert panel.memory_entries.count() == 1
    assert host.service.partner_memory.read_text() == updated.replace("- 剧本\n", "")
    assert "## 项目" in panel.memory_text.toPlainText()


def test_companion_memory_draft_requires_click_and_refreshes_editor(make_host, app, tmp_path, monkeypatch):
    service = KoyoriCompanionService(KoyoriCompanionSettings(
        chat_backend="local_openai_http", local_chat_model="gemma4",
    ), base_dir=tmp_path / "companion")
    monkeypatch.setattr(service, "_local_reply", lambda *_args: "好的。\n\n[remember：喜欢水彩]\n\n")
    panel = make_host(service).panel
    before = service.partner_memory.read_text()
    assert panel.memory_draft_bar.isHidden()
    for text in ("我喜欢水彩", "请记住"):
        assert panel.submit_chat(text, cloud_consent=False)
        _wait(app, lambda: panel.memory_draft_bar.isVisible())
        assert "喜欢水彩" in panel.memory_draft_text.text()
        assert "[remember:" not in panel.chat_history.toPlainText() and service.partner_memory.read_text() == before
        if text == "我喜欢水彩":
            panel.memory_draft_ignore.click()
            assert panel.memory_draft_bar.isHidden() and service.partner_memory.read_text() == before
    panel.memory_draft_save.click()
    assert panel.memory_draft_bar.isHidden()
    assert "- 喜欢水彩" in service.partner_memory.read_text()
    assert panel.memory_text.toPlainText() == service.partner_memory.read_text()


def test_companion_stream_ui_updates_then_can_cancel_and_draft_manually(make_host, app, tmp_path, monkeypatch):
    finish_first, finish_second = Event(), Event()

    def reply(_path, payload):
        user = payload["messages"][-1]["content"]

        def chunks():
            if user == "我通常画水彩":
                yield _ollama_chunk("[happy] 水彩很适合你。")
                assert finish_first.wait(6)
                yield _ollama_chunk("一起画吧！", done=True)
            else:
                yield _ollama_chunk("这段随后会取消。")
                assert finish_second.wait(6)

        return 200, {}, chunks()

    with _http_server(reply) as (url, _):
        service = KoyoriCompanionService(KoyoriCompanionSettings(
            pet_enabled=True, asr_enabled=True, chat_backend="local_openai_http",
            local_chat_endpoint=url + "/api/chat", local_chat_model="gemma4",
        ), base_dir=tmp_path / "companion")
        host = make_host(service)
        panel = host.panel
        pet = host.pet_window
        actions = []
        stop = service.stop_speaking
        monkeypatch.setattr(service, "stop_speaking", lambda: (actions.append("stop"), stop()))
        monkeypatch.setattr(panel._mic, "start", lambda _device: actions.append("record"))
        monkeypatch.setattr(panel._mic, "stop", lambda: None)
        before = service.partner_memory.read_text()
        try:
            assert not panel.memory_draft_manual.isEnabled()
            assert panel.submit_chat("我通常画水彩", cloud_consent=False)
            _wait(app, lambda: "水彩很适合你。" in panel.chat_history.toPlainText()
                  and "水彩很适合你。" in host.pet_window.bubble_text.text())
            assert panel.chat_busy and panel.chat_cancel_button.isVisible()
            assert "[happy]" not in panel.chat_history.toPlainText()
            assert not panel.clear_chat_button.isEnabled()
            pet.toggle_chat()
            for press, release in (
                (panel.ptt_button.pressed.emit, panel.ptt_button.released.emit),
                (pet.ptt_button.pressed.emit, pet.ptt_button.released.emit),
                (host._start_global_ptt, host._finish_global_ptt),
            ):
                service._on_speaking_changed(True)
                actions.clear()
                press()
                assert actions == ["stop", "record"]
                assert not service.snapshot().speaking and service._stream.speech_stopped
                release()
                assert not panel.ptt_busy and panel.chat_busy
            finish_first.set()
            _wait(app, lambda: not panel.chat_busy)
            original = panel.chat_history.toPlainText()
            assert "水彩很适合你。一起画吧！" in original and not panel.chat_cancel_button.isVisible()
            assert panel.submit_chat("接着聊", cloud_consent=False)
            _wait(app, lambda: "这段随后会取消。" in panel.chat_history.toPlainText())
            panel.chat_cancel_button.click()
            _wait(app, lambda: not panel.chat_busy)
            assert not finish_second.is_set() and panel.chat_history.toPlainText() == original
            assert panel.chat_status.text() == "已停止生成。"
            panel.memory_draft_manual.click()
            assert panel.memory_draft_bar.isVisible() and "我通常画水彩" in panel.memory_draft_text.text()
            assert service.partner_memory.read_text() == before
            panel.memory_draft_save.click()
            assert not panel.memory_draft_bar.isVisible()
            assert "- 我通常画水彩" in service.partner_memory.read_text()
        finally:
            finish_first.set()
            finish_second.set()
            host.close()


def test_companion_reopens_text_history_and_clears_it_only_on_confirmation(make_host, tmp_path, monkeypatch):
    from automation_studio import koyori_companion_service as companion

    directory = tmp_path / "companion"
    settings = KoyoriCompanionSettings(
        chat_backend="local_openai_http", local_chat_endpoint="http://localhost:8080/chat",
        local_chat_model="local",
    )
    monkeypatch.setattr(companion, "post_local_companion_json",
                        lambda *_a, **_kw: '{"choices":[{"message":{"content":"欢迎回来"}}]}'.encode())
    service = KoyoriCompanionService(settings, base_dir=directory)
    service.append_partner_memory("喜欢水彩")
    partner_bytes = (directory / "PARTNER.md").read_bytes()
    try:
        assert service.chat("来画画啦").ok
    finally:
        service.close()
    history_path = directory / "chat_history.json"
    original = history_path.read_bytes()

    restored = KoyoriCompanionService(settings, base_dir=directory)
    panel = make_host(restored).panel
    assert "来画画啦" in panel.chat_history.toPlainText()
    assert "欢迎回来" in panel.chat_history.toPlainText()
    monkeypatch.setattr(QMessageBox, "question", lambda *_a: QMessageBox.StandardButton.No)
    panel.clear_chat_button.click()
    assert history_path.read_bytes() == original and len(restored.chat_history()) == 1
    monkeypatch.setattr(QMessageBox, "question", lambda *_a: QMessageBox.StandardButton.Yes)
    panel.clear_chat_button.click()
    assert not panel.chat_history.toPlainText()
    assert not panel.memory_draft_manual.isEnabled()
    assert restored.chat_history() == () and json.loads(history_path.read_bytes()) == []
    assert (directory / "PARTNER.md").read_bytes() == partner_bytes


def test_companion_reminder_presets_cancel_and_tick(make_host, monkeypatch):
    monkeypatch.setattr("automation_studio.ui_qt.panels.koyori_companion_panel.time", lambda: 10_000.0)
    host = make_host()
    panel = host.panel
    panel.tabs.setCurrentIndex(1)
    _button(panel, "25 分钟后休息手腕").click()
    _button(panel, "1 小时后喝水").click()
    rows = host.service.reminders.list_reminders()
    assert [(row.message, row.trigger_at_ts) for row in rows] == [("休息手腕", 11_500), ("喝水", 13_600)]
    panel.reminder_list.setCurrentRow(0)
    panel.reminder_cancel.click()
    assert host.service.reminders.list_reminders() == (rows[1],)
    assert panel.reminder_list.count() == 1
    assert [row.message for row in host.service.tick_reminders(13_600)] == ["喝水"]
    assert host.service.reminders.list_reminders() == ()


def test_managed_voice_settings_and_local_model_refresh(make_host, app, tmp_path):
    host = make_host()
    hub = host.panel
    hub.tabs.setCurrentIndex(2)
    fields = (hub.tts_managed_python, hub.tts_managed_repo_dir, hub.tts_managed_model_dir)
    assert not any(field.isEnabled() for field in fields)
    assert not hub.refresh_local_models.isEnabled()
    for backend in ("managed_gpt_sovits", "managed_cosyvoice"):
        hub.tts_backend.setCurrentIndex(hub.tts_backend.findData(backend))
        assert all(field.isEnabled() for field in (*fields, hub.tts_reference))
        assert not hub.tts_endpoint.isEnabled()
    paths = [str(tmp_path / name) for name in ("python.exe", "voice_repo", "weights")]
    for field, path in zip(fields, paths):
        field.setText(path)

    entered, release = Event(), Event()

    def reply(_path, _payload):
        entered.set()
        assert release.wait(3)
        return 200, {}, json.dumps({"data": [{"id": "qwen3:8b"}, {"id": "gemma3:4b"}]}).encode("utf-8")

    with _http_server(reply) as (endpoint, calls):
        hub.chat_backend.setCurrentIndex(hub.chat_backend.findData("local_openai_http"))
        hub.local_endpoint.setText(endpoint + "/v1/chat/completions")
        hub.local_model.setEditText("manually-entered:latest")
        hub.local_vision_model.setEditText("vision-draft")
        hub.refresh_local_models.click()
        try:
            _wait(app, entered.is_set)
            assert not hub.refresh_local_models.isEnabled()
            assert hub.local_model.currentText() == "manually-entered:latest"
        finally:
            release.set()
        _wait(app, hub.refresh_local_models.isEnabled)
        assert calls == [("/v1/models", None)]
        assert [hub.local_model.itemText(i) for i in range(hub.local_model.count())] == ["qwen3:8b", "gemma3:4b"]
        assert [hub.local_vision_model.itemText(i) for i in range(hub.local_vision_model.count())] == ["qwen3:8b", "gemma3:4b"]
        assert hub.local_model.currentText() == "manually-entered:latest"
        assert hub.local_vision_model.currentText() == "vision-draft"
        hub.local_model.setCurrentIndex(hub.local_model.findText("qwen3:8b"))
        hub.local_vision_model.setCurrentIndex(hub.local_vision_model.findText("gemma3:4b"))
        hub.local_chat_keep_alive.setCurrentIndex(hub.local_chat_keep_alive.findData("0"))
        _button(hub, "保存并生效").click()
        _wait(app, lambda: not hub.settings_busy)
    saved = KoyoriCompanionSettings.load(host.service.data_dir)
    assert saved.tts_backend == "managed_cosyvoice" and saved.local_chat_model == "qwen3:8b"
    assert saved.local_vision_model == "gemma3:4b" and saved.local_chat_keep_alive == "0"
    assert [saved.tts_managed_python, saved.tts_managed_repo_dir, saved.tts_managed_model_dir] == paths
    host.close()
    reopened = make_host().panel
    assert reopened.tts_backend.currentData() == "managed_cosyvoice"
    assert [reopened.tts_managed_python.text(), reopened.tts_managed_repo_dir.text(),
            reopened.tts_managed_model_dir.text()] == paths
    assert reopened.local_model.currentText() == "qwen3:8b"
    assert reopened.local_vision_model.currentText() == "gemma3:4b"


def test_voice_wardrobe_saves_updates_refills_and_deletes_without_restarting(make_host, app, tmp_path, monkeypatch):
    service = KoyoriCompanionService(KoyoriCompanionSettings(tts_enabled=True, tts_backend="managed_gpt_sovits"),
                                     base_dir=tmp_path / "companion")
    host = make_host(service)
    hub = host.panel
    hub.tabs.setCurrentIndex(2)
    speech = service.speech
    names = iter(("轻声", "清亮", "轻声"))
    monkeypatch.setattr(QInputDialog, "getText", lambda *_args, **_kwargs: (next(names), True))
    for ref, text, lang in (("a.wav", "第一段", "zh"), ("b.wav", "第二段", "ja"), ("new-a.wav", "更新稿", "en")):
        hub.tts_reference.setText(ref)
        hub.tts_prompt.setText(text)
        hub.tts_text_lang.setCurrentIndex(hub.tts_text_lang.findData(lang))
        hub.tts_prompt_lang.setCurrentIndex(hub.tts_prompt_lang.findData("zh"))
        _button(hub, "保存预设…").click()
        _wait(app, lambda: not hub.settings_busy)
        assert service.speech is speech and speech.provider.settings.tts_ref_audio_path == ref
    saved = KoyoriCompanionSettings.load(service.data_dir)
    assert [row["name"] for row in saved.voice_presets] == ["轻声", "清亮"]
    assert saved.voice_presets[0]["ref_audio_path"] == "new-a.wav"
    host.close()

    reopened_host = make_host()
    panel = reopened_host.panel
    panel.voice_preset.setCurrentIndex(panel.voice_preset.findData("清亮"))
    assert panel.tts_reference.text() == "b.wav" and panel.tts_prompt.text() == "第二段"
    assert panel.tts_text_lang.currentData() == "ja" and panel.tts_prompt_lang.currentData() == "zh"
    reopened_speech = reopened_host.service.speech
    panel.delete_voice_preset.click()
    _wait(app, lambda: not panel.settings_busy)
    assert [row["name"] for row in KoyoriCompanionSettings.load(service.data_dir).voice_presets] == ["轻声"]
    assert reopened_host.service.speech is reopened_speech


def test_companion_and_pet_send_opt_in_frame_once(make_host, app, tmp_path, monkeypatch):
    service = KoyoriCompanionService(KoyoriCompanionSettings(pet_enabled=True, chat_backend="local_openai_http"),
                                     base_dir=tmp_path)
    sent = []

    def chat(text, *, attach_bound_window, **_):
        sent.append((text, attach_bound_window))
        return CompanionChatResult(True, "收到")

    monkeypatch.setattr(service, "chat", chat)
    host = make_host(service)
    panel = host.panel
    pet = host.pet_window
    pet.toggle_chat()
    for widget, flag in ((panel, panel.include_bound_window), (pet, pet.attach_window)):
        flag.setChecked(True)
        widget.chat_input.setText("看看")
        widget._send_chat()
        assert flag.isChecked()  # Local companion watching stays sticky until toggled off.
        _wait(app, lambda: not panel.chat_busy)
        widget.chat_input.setText("继续聊")
        widget._send_chat()
        _wait(app, lambda: not panel.chat_busy)
        flag.setChecked(False)
        widget.chat_input.setText("不看了")
        widget._send_chat()
        _wait(app, lambda: not panel.chat_busy)
    assert sent == [("看看", True), ("继续聊", True), ("不看了", False)] * 2


def test_hot_change_devices_and_pet_chat_reminders_and_thread_projection(make_host, app, tmp_path, monkeypatch):
    model_entered, release_model = Event(), Event()
    played = []

    def http_reply(path, _payload):
        if path == "/chat":
            model_entered.set()
            assert release_model.wait(5)
            result = {"choices": [{"message": {"content": "[happy] 要一起看录像吗？"}}]}
            return 200, {}, json.dumps(result, ensure_ascii=False).encode("utf-8")
        return 200, {}, _wav(.65)

    with _vts_server() as (vts_url, vts_calls, _), _http_server(http_reply) as (http_url, http_calls):
        service = KoyoriCompanionService(base_dir=tmp_path / "companion", tts_player=played.append)
        host = make_host(service)
        hub = host.panel
        tray = QMenu(hub)
        host.attach_tray_menu(tray)
        actions = {action.text(): action for action in tray.actions()}
        mute = actions["恢复语音"]
        try:
            hub.tabs.setCurrentIndex(2)
            hub.tts_backend.setCurrentIndex(hub.tts_backend.findData("gpt_sovits_http"))
            hub.tts_enabled.setChecked(True)
            hub.tts_endpoint.setText(http_url + "/tts")
            hub.tts_reference.setText("ref.wav")
            hub.tts_prompt.setText("测试参考文本")
            hub.chat_backend.setCurrentIndex(hub.chat_backend.findData("local_openai_http"))
            hub.local_endpoint.setText(http_url + "/chat")
            hub.local_model.setEditText("test-model")
            hub.vts_enabled.setChecked(True)
            hub.vts_url.setText(vts_url)
            hub.hotkey_combos["happy"].setEditText("Smile")
            _button(hub, "保存并生效").click()
            _wait(app, lambda: not hub.settings_busy and service.vts_status().state == "connected")
            assert service.speech.provider.provider_id == "local.gpt_sovits.http"
            assert KoyoriCompanionSettings.load(service.data_dir) == service.settings
            assert hub.vts_details.text() == "模型一" and hub.hotkey_combos["happy"].findData("smile.exp3.json") >= 0
            assert not hub.cloud_consent.isVisibleTo(hub)

            actions["显示/隐藏 Koyori 桌宠"].trigger()
            pet = host.pet_window
            assert actions["显示/隐藏 Koyori 桌宠"].isChecked()
            assert pet.isVisible() and pet.avatar.sprites == {}
            assert pet.avatar.grab().toImage().pixelColor(78, 70).alpha() > 0
            assert pet.frameGeometry().bottom() <= app.primaryScreen().availableGeometry().bottom()
            avatar_position = pet.avatar.mapToGlobal(pet.avatar.rect().center())

            render_threads = []
            original = pet.render_state

            def render(state):
                render_threads.append((QThread.currentThread(), state))
                original(state)

            monkeypatch.setattr(pet, "render_state", render)
            thread = Thread(target=lambda: service.express("来自后台的消息", emotion="working", speak=False))
            thread.start()
            thread.join()
            assert pet.bubble_text.text() != "来自后台的消息"
            _wait(app, lambda: pet.bubble_text.text() == "来自后台的消息")
            assert render_threads[-1][0] is app.thread()
            assert (pet.avatar.mapToGlobal(pet.avatar.rect().center()) - avatar_position).manhattanLength() <= 1

            sprites = tmp_path / "avatars"
            sprites.mkdir()
            for name, color in (("idle", "#1978BC"), ("working", "#8A338E"), ("talking", "#33C861")):
                image = QImage(90, 90, QImage.Format_ARGB32)
                image.fill(QColor(color))
                assert image.save(str(sprites / f"{name}.png"))
            hub.avatar_directory.setText(str(sprites))
            _button(hub, "保存并生效").click()
            _wait(app, lambda: not hub.settings_busy and "working" in pet.avatar.sprites)
            assert pet.avatar.grab().toImage().pixelColor(76, 76) == QColor("#8A338E")

            center_before = pet.frameGeometry().left() + pet.frameGeometry().width() // 2
            QTest.mouseClick(pet.avatar, Qt.LeftButton)
            assert pet.chat_input.isVisible()
            center_after = pet.frameGeometry().left() + pet.frameGeometry().width() // 2
            assert abs(center_after - center_before) <= 1
            publish_companion_event("run_completed", {"health_summary": "耗时 42ms"}, base_dir=service.data_dir)
            host.poll_inbox()
            service.stop_speaking()
            played.clear()
            hub.include_run_summary.setChecked(True)
            pet.chat_input.setText("看看我的录像")
            QTest.keyClick(pet.chat_input, Qt.Key_Return)
            _wait(app, lambda: model_entered.is_set() and hub.chat_busy)
            assert not pet.chat_input.isEnabled()
            release_model.set()
            _wait(app, lambda: "要一起看录像吗？" in hub.chat_history.toPlainText())
            _wait(app, lambda: hub.mouth_meter.value() > 18)
            assert pet.bubble_text.text() == "要一起看录像吗？"
            assert pet.avatar.grab().toImage().pixelColor(76, 76) == QColor("#33C861")
            assert all(thread is app.thread() for thread, _ in render_threads)
            chat_payload = next(payload for path, payload in http_calls if path == "/chat")
            assert "42ms" in chat_payload["messages"][1]["content"]
            assert next(payload for path, payload in http_calls if path == "/tts")["ref_audio_path"] == "ref.wav"
            _wait(app, lambda: ("ExpressionActivationRequest",
                               {"expressionFile": "smile.exp3.json", "active": True, "fadeTime": .25}) in vts_calls)

            assert mute.text() == "静音"
            mute.trigger()
            _wait(app, lambda: hub.mouth_meter.value() == 0)
            assert service.snapshot().tts_muted and played[-1] is None
            assert mute.text() == "恢复语音"
            mute.trigger()
            _wait(app, lambda: not service.snapshot().tts_muted)
            chosen = "打断闭嘴"

            class PetMenu(QMenu):
                def exec(self, _point):
                    labels = {action.text(): action for action in self.actions()}
                    assert {"打断闭嘴", "打开人设与记忆", "语音与 VTS 设置", "唤起主窗口", "隐藏桌宠"} <= labels.keys()
                    labels[chosen].trigger()

            monkeypatch.setattr(koyori_pet_window, "QMenu", PetMenu)
            service.express("这句应该被打断。")
            _wait(app, lambda: service.snapshot().speaking)
            pet.avatar.menu_requested.emit(QPoint(20, 20))
            assert not service.snapshot().speaking and service.snapshot().mouth_open == 0
            service.express("托盘也可以打断。")
            _wait(app, lambda: service.snapshot().speaking)
            actions["打断闭嘴"].trigger()
            assert not service.snapshot().speaking
            hub.reminder_input.setText("整理录像")
            _button(hub, "添加提醒").click()
            reminder, = service.reminders.list_reminders()
            tick = service.tick_reminders
            monkeypatch.setattr(service, "tick_reminders", lambda: tick(reminder.trigger_at_ts))
            hub.hide()
            assert host.inbox_timer.isActive() and host.reminder_timer.isActive()
            host.reminder_timer.timeout.emit()
            _wait(app, lambda: "整理录像" in pet.bubble_text.text())
            assert hub.reminder_list.count() == 0
            host.close()
            assert not pet.isVisible() and not host.reminder_timer.isActive() and not host.inbox_timer.isActive()
            assert not service.speech.diagnostics()["worker_alive"] and service.vts_status().state == "disconnected"
        finally:
            release_model.set()
            _wait(app, host.can_close)
            host.close()


def test_apply_settings_replaces_speech_queue_and_disconnects_vts(tmp_path):
    with _vts_server() as (url, _, _):
        service = KoyoriCompanionService(
            KoyoriCompanionSettings(tts_enabled=True, vts_enabled=True, vts_ws_url=url),
            base_dir=tmp_path, tts_player=lambda _path: None,
        )
        old_speech, old_vts = service.speech, service.vts
        try:
            service.apply_settings(replace(service.settings, tts_backend="http_wav", vts_enabled=False), save=False)
            assert old_speech.diagnostics()["closed"] and not old_speech.diagnostics()["worker_alive"]
            assert service.speech is not old_speech and service.speech.provider.provider_id == "local.http.wav"
            assert old_vts.status().state == "disconnected" and service.vts is None
            assert not (tmp_path / "companion_settings.json").exists()
        finally:
            service.close()


def test_single_use_cloud_consent_is_shared_by_both_chat_surfaces(make_host, app, tmp_path):
    sent = []

    class Host:
        def resolve(self, *_args):
            return SimpleNamespace(network_scope="OFFICIAL_HTTPS")

        def invoke(self, _projection, _request, **kwargs):
            sent.append(kwargs["cloud_consent"])
            return SimpleNamespace(response=SimpleNamespace(intent=SimpleNamespace(
                intent_kind="RESPOND", summary="[happy] 收到。", capability_handle="")), error_code="")

    service = KoyoriCompanionService(
        KoyoriCompanionSettings(chat_provider_id="test-cloud", chat_model_id="test-model"),
        base_dir=tmp_path, provider_host=Host(),
    )
    host = make_host(service)
    hub = host.panel
    assert hub.cloud_consent.isVisible()
    hub.chat_input.setText("你好")
    hub.chat_button.click()
    assert "授权" in hub.chat_status.text() and not sent
    hub.cloud_consent.setChecked(True)
    hub.chat_button.click()
    _wait(app, lambda: "收到。" in hub.chat_history.toPlainText())
    assert sent == [True] and not hub.cloud_consent.isChecked()
    host.set_pet_enabled(True)
    pet = host.pet_window
    pet.toggle_chat()
    assert pet.cloud_consent.isVisible()
    pet.chat_input.setText("继续")
    pet.send_button.click()
    assert sent == [True] and "授权" in pet.bubble_text.text()
    pet.cloud_consent.setChecked(True)
    pet.chat_input.setText("继续")
    pet.send_button.click()
    _wait(app, lambda: not hub.chat_busy and len(sent) == 2)
    assert not pet.cloud_consent.isChecked()


def test_studio_real_dry_run_and_patch_notify_home(make_window, make_host, app, tmp_path, monkeypatch):
    owner = _owner(tmp_path)
    monkeypatch.setattr(main_window, "reserve_canonical_application_run", owner.reserve)
    monkeypatch.setattr(main_window, "get_canonical_application_run_service", lambda: owner)
    monkeypatch.setattr(main_window, "request_canonical_application_command", owner.command)
    monkeypatch.setattr(runtime_worker, "execute_canonical_application_run", owner.execute)
    window = make_window()
    window._run_output_dir = tmp_path / "reports"
    assert window.final_workbench_shell.panel("self_authoring") is window.self_authoring_panel
    assert not hasattr(window, "companion_service") and not hasattr(window, "koyori_pet_window")
    host = make_host(visible=False)
    host.inbox_timer.stop()  # Explicitly drain after reading the published files.
    inbox = host.service.data_dir / "inbox"
    service = host.service
    notifications = []
    notify = service.notify_workbench_event
    monkeypatch.setattr(service, "notify_workbench_event",
                        lambda kind, payload: (notifications.append((kind, payload)), notify(kind, payload))[1])
    try:
        for node_spec, params, terminal_kind in (
            ("core.log", {"message": "正常完成"}, "run_completed"),
            ("core.fail", {"reason": "COMPANION_TEST_FAILED"}, "run_failed"),
            ("core.wait", {"seconds": 4}, "run_stopped"),
        ):
            project = BlueprintV2Project(
                name="伴侣测试蓝图", entry_node="start",
                nodes=[BlueprintV2Node("start", "core.start"), BlueprintV2Node("step", node_spec, params=params)],
                edges=[BlueprintV2Edge("next", "exec", "start", "success", "step", "exec_in")],
            )
            materialize_project_editing_identity(project)
            path = tmp_path / "examples" / f"{terminal_kind}.blueprint_v2.json"
            save_blueprint_v2(project, path)
            window.load_project(path)
            notifications.clear()
            window.run_runtime_plan()
            _wait(app, lambda: any(json.loads(path.read_text(encoding="utf-8"))["event_kind"] == "run_started"
                                   for path in inbox.glob("*.json")))
            if terminal_kind == "run_stopped":
                window.request_runtime_worker_stop()
            _wait(app, lambda: window._runtime_worker_thread is None)
            queued = [json.loads(path.read_text(encoding="utf-8")) for path in sorted(inbox.glob("*.json"))]
            assert [record["event_kind"] for record in queued] == ["run_started", terminal_kind]
            host.poll_inbox()
            assert [kind for kind, _ in notifications] == ["run_started", terminal_kind]
            assert notifications[-1][1]["blueprint_name"] == "伴侣测试蓝图"
            assert notifications[-1][1]["effect_state"] == "UNVERIFIED"
            assert "运行体检" in notifications[-1][1]["health_summary"]
            assert notifications[-1][1]["health_summary"] in service.snapshot().bubble_text
            assert host.panel._recent_run_summary() == "效果未证实\n" + notifications[-1][1]["health_summary"]
            if terminal_kind == "run_completed":
                assert "运行结束" in service.snapshot().bubble_text and "完成啦" not in service.snapshot().bubble_text
            assert not list(inbox.glob("*.json"))

        gateway = KoyoriMcpGateway(tmp_path)
        proposal = gateway.koyori_propose_blueprint_patch(
            str(path), canonical_blueprint_sha256(project),
            [{"op": "update_node_params", "node_id": "step", "params": {"seconds": 2}}],
            title="待审伴侣验证",
        )
        assert proposal["ok"], proposal
        window._blueprint_patch_timer.timeout.emit()
        window._check_external_blueprint_changes(check_disk=True, refresh=True)
        opened = []
        host.open_companion_requested.connect(opened.append)
        window._open_companion_action.trigger()
        assert "已请求打开 Koyori Home" in window.status.currentMessage()
        host.set_pet_enabled(True)
        assert window.close()
        assert host.pet_window.isVisible()
        host.poll_inbox()
        assert opened == [0]
        assert [row[1]["proposal_id"] for row in notifications if row[0] == "patch_received"] == [proposal["proposal_id"]]
        assert "等你审阅" in service.snapshot().bubble_text
    finally:
        if window._runtime_worker_is_running():
            window.request_runtime_worker_cancel()
            _wait(app, lambda: window._runtime_worker_thread is None)
        owner.close_task_journal()


def test_inbox_discards_stale_corrupt_and_partial_events(tmp_path):
    with pytest.raises(ValueError, match="COMPANION_INBOX_EVENT_UNSUPPORTED"):
        publish_companion_event("send_input", base_dir=tmp_path)
    stale = publish_companion_event("run_started", base_dir=tmp_path)
    record = json.loads(stale.read_text(encoding="utf-8"))
    now = record["created_at_ts"] + 90
    normal = publish_companion_event("run_stopped", {"health_summary": "已停止"}, base_dir=tmp_path)
    current = json.loads(normal.read_text(encoding="utf-8"))
    current["created_at_ts"] = now - 1
    normal.write_text(json.dumps(current), encoding="utf-8")
    (stale.parent / "damaged.json").write_bytes(b"\xff")
    (stale.parent / "unknown.json").write_text(
        json.dumps({"event_kind": "send_input", "created_at_ts": now, "payload": {}}), encoding="utf-8",
    )
    partial = stale.parent / "temporary"
    partial.write_bytes(b'{"event_kind":')
    assert consume_companion_events(base_dir=tmp_path, now_ts=now) == [current]
    assert list(stale.parent.iterdir()) == [partial]
    assert consume_companion_events(base_dir=tmp_path) == []


def test_home_tray_keeps_companion_alive_and_real_exit_closes_it(app, isolated, tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setattr(GlobalRuntimeHotkeyManager, "register", lambda _self: {})
    monkeypatch.setattr(QTimer, "singleShot", lambda *_args: None)
    messages = []
    monkeypatch.setattr(QMessageBox, "information", lambda *_args: messages.append(_args[-1]))
    monkeypatch.setattr(QSystemTrayIcon, "showMessage", lambda *_args: None)
    before = set(app.findChildren(QSystemTrayIcon))
    previous = app.applicationName(), app.applicationVersion(), app.quitOnLastWindowClosed(), app.styleSheet(), app.palette()
    homes = []

    def application_exec(_app):
        home = next(widget for widget in app.topLevelWidgets()
                    if type(widget).__name__ == "ShellWindow" and widget.isVisible())
        homes.append(home)
        host = home.companion_host
        assert list(home.home_nav_buttons) == ["home", "companion", "target", "system"]
        assert home.home_nav_buttons["home"].isChecked()
        assert host.inbox_timer.interval() == 1000 and host.reminder_timer.interval() == 10_000
        tray, = set(app.findChildren(QSystemTrayIcon)) - before
        actions = tray.contextMenu().actions()
        studio = next(i for i, action in enumerate(actions) if action.text() == "蓝图工作台")
        pet_action = actions[studio + 1]
        assert pet_action.text() == "显示/隐藏 Koyori 桌宠"
        pet_action.trigger()
        assert host.pet_window.isVisible()
        assert not home.close()  # Normal close hides Home in the tray.
        assert not home.isVisible() and host.pet_window.isVisible()
        assert host.inbox_timer.isActive() and host.reminder_timer.isActive()

        publish_companion_event("open_companion", {"tab": 2}, base_dir=host.service.data_dir)
        host.inbox_timer.timeout.emit()
        assert home.isVisible() and home.home_nav_buttons["companion"].isChecked()
        assert host.panel.isVisible() and host.panel.tabs.currentIndex() == 2
        assert "语音 · 未启用" == host.panel.tts_badge.text()
        assert "语音状态 · 未启用" in host.panel.tts_status_label.text()
        assert host.panel.tts_managed_device.currentData() == "auto"
        host.panel.tts_backend.setCurrentIndex(host.panel.tts_backend.findData("managed_gpt_sovits"))
        assert host.panel.tts_managed_device.isEnabled()
        host.panel.tts_managed_device.setCurrentIndex(host.panel.tts_managed_device.findData("cpu"))
        assert host.panel.tts_managed_device.currentData() == "cpu"

        host.panel.settings_busy = True
        assert not home.request_real_close()
        assert messages == ["伴侣设置正在生效，请等待当前操作完成。"]
        host.panel.settings_busy = False
        tray.hide()
        assert home.close()  # The no-tray branch is a real exit.
        assert not host.pet_window.isVisible()
        assert not host.inbox_timer.isActive() and not host.reminder_timer.isActive()
        return 0

    monkeypatch.setattr(QApplication, "exec", application_exec)
    args = koyori_desktop_shell.build_parser().parse_args([
        "--project-root", str(tmp_path), "--state-dir", str(tmp_path / "resident"), "--no-autostart-resident",
    ])
    try:
        assert koyori_desktop_shell.run_desktop_shell(args) == 0
    finally:
        for home in homes:
            home.companion_host.close()
            home._status_refresh_lifetime.close()
            home.deleteLater()
        for tray in set(app.findChildren(QSystemTrayIcon)) - before:
            tray.hide()
            tray.deleteLater()
        app.processEvents()
        app.setApplicationName(previous[0])
        app.setApplicationVersion(previous[1])
        app.setQuitOnLastWindowClosed(previous[2])
        app.setStyleSheet(previous[3])
        app.setPalette(previous[4])
