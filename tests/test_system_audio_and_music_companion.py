from __future__ import annotations

import math
import time
from pathlib import Path

import numpy as np
import pytest

from automation_studio.koyori_companion_service import CompanionState, KoyoriCompanionService
from automation_studio.koyori_companion_settings import KoyoriCompanionSettings
from automation_studio.system_audio_perception import (
    AudioCueRule,
    AudioFeatureAnalyzer,
    NowPlayingMedia,
    SystemAudioPerceptionService,
    evaluate_audio_cue,
)
from automation_studio.vts_autonomous_motion import VtsAutonomousMotion


def _sine_wave(freq_hz: float, *, amp: float = 0.5, sample_rate: int = 48000, n: int = 2048) -> np.ndarray:
    t = np.arange(n, dtype=np.float32) / float(sample_rate)
    return (amp * np.sin(2.0 * math.pi * freq_hz * t)).astype(np.float32)


class _FakePcmStream:
    sample_rate = 48000
    channels = 2
    source = "synthetic"

    def __init__(self, chunks: list[np.ndarray]) -> None:
        self._chunks = list(chunks)
        self._idx = 0
        self.closed = False

    def read_mono(self) -> np.ndarray:
        if not self._chunks:
            return np.zeros(2048, dtype=np.float32)
        chunk = self._chunks[min(self._idx, len(self._chunks) - 1)]
        self._idx += 1
        return chunk

    def close(self) -> None:
        self.closed = True


def test_audio_analyzer_separates_bass_beats_and_high_frequency_game_cues() -> None:
    analyzer = AudioFeatureAnalyzer(sample_rate=48000, channels=2, source="synthetic")

    # 1. Silence
    quiet = analyzer.analyze(np.zeros(2048, dtype=np.float32), now_monotonic=1.0)
    assert quiet.silent is True
    assert quiet.rms == 0.0

    low_rule = AudioCueRule(rule_id="kick_beat", band="low", min_rms=0.1, min_band_energy=0.15)
    chime_rule = AudioCueRule(rule_id="epic_chime", band="high", min_rms=0.1, min_band_energy=0.15, freq_min_hz=3200.0, freq_max_hz=4800.0)
    assert evaluate_audio_cue(quiet, low_rule)["matched"] is False
    assert evaluate_audio_cue(quiet, chime_rule)["matched"] is False

    # 2. 80Hz bass kick -> hits low band + beat pulse, does not hit high chime rule
    bass = analyzer.analyze(_sine_wave(80.0, amp=0.45), now_monotonic=1.05)
    assert bass.silent is False
    assert bass.low_band_energy > bass.high_band_energy
    assert 60.0 <= bass.dominant_freq_hz <= 110.0
    assert bass.beat_pulse > 0.2
    assert evaluate_audio_cue(bass, low_rule)["matched"] is True
    assert evaluate_audio_cue(bass, chime_rule)["matched"] is False

    # 3. 4000Hz high chime (e.g. game notification / fishing / drop cue)
    chime = analyzer.analyze(_sine_wave(4000.0, amp=0.45), now_monotonic=1.10)
    assert chime.high_band_energy > chime.low_band_energy
    assert 3800.0 <= chime.dominant_freq_hz <= 4200.0
    verdict = evaluate_audio_cue(chime, chime_rule)
    assert verdict["matched"] is True
    assert verdict["score"] > 0.1
    assert verdict["frame_id"] == chime.frame_id


def test_shared_system_audio_service_serves_companion_and_blueprint_cue_wait() -> None:
    stream = _FakePcmStream([np.zeros(2048, dtype=np.float32), _sine_wave(4000.0, amp=0.5)])
    media = NowPlayingMedia(title="一次就好", artist="杨宗纬", album="夏洛特烦恼", playback_status="Playing")
    service = SystemAudioPerceptionService(
        stream_factory=lambda: stream,
        media_reader=lambda: media,
        poll_interval_s=0.015,
        media_poll_interval_s=0.5,
    )
    seen_frames = []
    seen_media = []
    service.subscribe_audio(seen_frames.append)
    service.subscribe_media(seen_media.append)
    service.start(enable_media=True)
    try:
        rule = AudioCueRule(rule_id="game_chime", band="high", min_rms=0.1, freq_min_hz=3500.0, freq_max_hz=4500.0)
        verdict = service.wait_for_cue(rule, timeout_s=1.5)
        assert verdict["matched"] is True
        assert len(seen_frames) >= 1
        deadline = time.monotonic() + 1.0
        while not seen_media and time.monotonic() < deadline:
            time.sleep(0.02)
        assert seen_media and seen_media[-1].display_label == "一次就好 - 杨宗纬"
    finally:
        service.close()
    assert stream.closed is True


def test_vts_autonomous_motion_grooves_to_music_and_suppresses_when_speaking() -> None:
    calm = VtsAutonomousMotion(10.0, seed=42)
    grooving = VtsAutonomousMotion(10.0, seed=42)
    speaking_calm = VtsAutonomousMotion(10.0, seed=42)
    speaking_music = VtsAutonomousMotion(10.0, seed=42)

    p_calm = calm.parameters(10.5, emotion="idle", speaking=False, music_energy=0.0, music_beat=0.0)
    p_music = grooving.parameters(10.5, emotion="idle", speaking=False, music_energy=0.75, music_beat=0.85)
    assert p_music["FacePositionX"] == 0.0
    assert p_music["FaceAngleZ"] != p_calm["FaceAngleZ"]
    assert p_music["FaceAngleY"] < p_calm["FaceAngleY"]
    assert p_music["MouthSmile"] > p_calm["MouthSmile"]

    # Anti-echo: speaking suppresses music rhythm completely
    p_sp_calm = speaking_calm.parameters(10.5, emotion="idle", speaking=True, mouth_open=0.5, music_energy=0.0, music_beat=0.0)
    p_sp_music = speaking_music.parameters(10.5, emotion="idle", speaking=True, mouth_open=0.5, music_energy=0.9, music_beat=0.95)
    assert p_sp_music == p_sp_calm

    # Smoothness check at 60fps: sudden 0 -> 1 beat spikes must never snap angles abruptly
    smooth_motion = VtsAutonomousMotion(20.0, seed=7)
    prev = smooth_motion.parameters(20.0, emotion="idle", speaking=False, music_energy=0.5, music_beat=0.0, amplitude=1.5)
    max_dz_step = 0.0
    max_dy_step = 0.0
    for i in range(1, 90):
        t = 20.0 + i / 60.0
        beat = 1.0 if (i % 20 == 0) else 0.05
        cur = smooth_motion.parameters(t, emotion="idle", speaking=False, music_energy=0.65, music_beat=beat, amplitude=1.5)
        max_dz_step = max(max_dz_step, abs(cur["FaceAngleZ"] - prev["FaceAngleZ"]))
        max_dy_step = max(max_dy_step, abs(cur["FaceAngleY"] - prev["FaceAngleY"]))
        prev = cur
    assert max_dz_step < 0.75
    assert max_dy_step < 0.75


def test_companion_service_music_mode_context_bubbles_and_anti_echo(tmp_path: Path) -> None:
    stream = _FakePcmStream([_sine_wave(90.0, amp=0.55)])
    current_track = [NowPlayingMedia(title="一次就好", artist="杨宗纬", playback_status="Playing")]
    audio_service = SystemAudioPerceptionService(
        stream_factory=lambda: stream,
        media_reader=lambda: current_track[0],
        poll_interval_s=0.015,
        media_poll_interval_s=0.5,
    )
    settings = KoyoriCompanionSettings(music_companion_enabled=False, bubble_enabled=True)
    svc = KoyoriCompanionService(settings=settings, base_dir=tmp_path, audio_service=audio_service)
    try:
        # Off by default: no audio running
        assert svc.snapshot().music_status == "off"
        assert "now_playing" not in svc._chat_context(None)

        # Turn on music companion
        svc.apply_settings(KoyoriCompanionSettings(music_companion_enabled=True, bubble_enabled=True))
        deadline = time.monotonic() + 1.5
        while time.monotonic() < deadline:
            snap = svc.snapshot()
            if snap.music_status == "playing" and snap.music_beat > 0.0:
                break
            time.sleep(0.02)
        snap = svc.snapshot()
        assert snap.music_status == "playing"
        assert snap.music_track == "一次就好 - 杨宗纬"
        assert snap.bubble_text == "♪ 正在听：一次就好 - 杨宗纬"
        assert snap.music_beat > 0.0

        # Chat context exposes read-only now_playing metadata
        ctx = svc._chat_context(None)
        assert ctx["now_playing"]["title"] == "一次就好"
        assert ctx["now_playing"]["artist"] == "杨宗纬"

        # Speaking suppresses music beat immediately (anti-echo)
        svc._on_speaking_changed(True)
        assert svc.snapshot().music_beat == 0.0
        svc._on_speaking_changed(False)

        # Turn off resets cleanly
        svc.apply_settings(KoyoriCompanionSettings(music_companion_enabled=False, bubble_enabled=True))
        assert svc.snapshot().music_status == "off"
        assert svc.snapshot().music_track == ""
        assert svc.snapshot().music_beat == 0.0
    finally:
        svc.close()
        audio_service.close()


def test_companion_ui_and_pet_render_music_toggle_and_beat(tmp_path: Path) -> None:
    from PySide6.QtWidgets import QApplication
    from automation_studio.ui_qt.panels.koyori_companion_panel import KoyoriCompanionHubPanel
    from automation_studio.ui_qt.widgets.koyori_pet_window import KoyoriPetWindow

    app = QApplication.instance() or QApplication([])
    stream = _FakePcmStream([_sine_wave(95.0, amp=0.5)])
    audio_service = SystemAudioPerceptionService(
        stream_factory=lambda: stream,
        media_reader=lambda: NowPlayingMedia(title="Lemon", artist="米津玄师", playback_status="Playing"),
        poll_interval_s=0.02,
        media_poll_interval_s=0.5,
    )
    svc = KoyoriCompanionService(settings=KoyoriCompanionSettings(), base_dir=tmp_path, audio_service=audio_service)
    panel = KoyoriCompanionHubPanel(svc, recent_run_summary=lambda: "")
    pet = KoyoriPetWindow()
    try:
        assert panel.music_companion.isChecked() is False
        assert panel.music_now_playing.isHidden() is True
        panel.set_music_companion(True)
        assert svc.settings.music_companion_enabled is True
        panel.render_state(CompanionState(music_status="playing", music_track="Lemon - 米津玄师", music_beat=0.7))
        assert not panel.music_now_playing.isHidden()
        assert "Lemon" in panel.music_now_playing.text()
        pet.render_state(CompanionState(emotion="happy", music_status="playing", music_track="Lemon - 米津玄师", music_beat=0.75))
        pet.repaint()
    finally:
        pet.close()
        panel.close()
        svc.close()
        audio_service.close()
        app.processEvents()


def test_spout_and_vts_shutdown_joins_are_bounded() -> None:
    from threading import Event, Thread
    from automation_studio.ui_qt.vts_spout_receiver import VtsSpoutReceiver
    from automation_studio.vtube_studio_bridge import VTubeStudioBridge

    gate = Event()
    stalled_spout = Thread(target=gate.wait, daemon=True)
    stalled_spout.start()
    receiver = VtsSpoutReceiver("", 320)
    receiver._thread = stalled_spout
    t0 = time.monotonic()
    receiver.stop(timeout_s=0.12)
    assert time.monotonic() - t0 < 1.0
    assert receiver._thread is None

    stalled_vts = Thread(target=gate.wait, daemon=True)
    stalled_vts.start()
    bridge = VTubeStudioBridge()
    bridge._thread = stalled_vts
    t1 = time.monotonic()
    bridge.disconnect(timeout_s=0.12)
    assert time.monotonic() - t1 < 1.0
    gate.set()
