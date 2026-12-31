"""Koyori Home owns the companion independently of Blueprint Studio."""

from dataclasses import replace
from pathlib import Path
from typing import Callable, Mapping

from PySide6.QtCore import QObject, QRect, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QCursor, QImage, QScreen
from PySide6.QtWidgets import QApplication, QMenu

from automation_studio.koyori_companion_service import CompanionState, KoyoriCompanionService
from automation_studio.koyori_companion_settings import consume_companion_events
from automation_studio.companion_task_awareness import companion_run_event_facts
from automation_studio.run_health_summary import task_progress_headline
from .koyori_mic_recorder import GlobalPttHotkey
from .panels.koyori_companion_panel import KoyoriCompanionHubPanel
from .vts_spout_receiver import VtsSpoutReceiver
from .widgets.koyori_pet_window import KoyoriPetWindow


class KoyoriCompanionHost(QObject):
    open_companion_requested = Signal(int)
    show_main_window_requested = Signal()
    _state_changed = Signal(object)

    def __init__(self, parent=None, *, base_dir: str | Path | None = None,
                 service: KoyoriCompanionService | None = None,
                 visual_fetcher: Callable[[], Mapping[str, object]] | None = None,
                 visual_state_dir: str | Path | None = None, capability_submit=None, capability_run_snapshot=None,
                 task_context_provider: Callable[[], str] | None = None,
                 proposal_store=None, draft_target_dir: Callable[[], Path] | None = None,
                 open_blueprint_studio: Callable[[Path], None] | None = None,
                 review_run_for_library: Callable[[str], None] | None = None,
                 proposals_changed: Callable[[], None] | None = None):
        super().__init__(parent)
        app = QApplication.instance()
        self._cursor_screen_changed(app.primaryScreen())
        app.primaryScreenChanged.connect(self._cursor_screen_changed)
        self.service = service if service is not None else KoyoriCompanionService(
            base_dir=base_dir, visual_fetcher=visual_fetcher, visual_state_dir=visual_state_dir,
            cursor_gaze_provider=self._cursor_gaze, task_context_provider=task_context_provider,
        )
        self._recent_run_health = ""
        self._closed = False
        self._tray_actions = None
        self.pet_window: KoyoriPetWindow | None = None
        self._spout: VtsSpoutReceiver | None = None
        self.panel = KoyoriCompanionHubPanel(
            self.service,
            recent_run_summary=lambda: self._recent_run_health,
            capability_submit=capability_submit,
            proposal_store=proposal_store,
            draft_target_dir=draft_target_dir,
            open_blueprint_studio=open_blueprint_studio,
            review_run_for_library=review_run_for_library,
            proposals_changed=proposals_changed,
        )
        self._capability_run_snapshot = capability_run_snapshot
        self._capability_runs = {}
        self.panel.capability_run_submitted.connect(self._observe_capability_run)
        self._ptt_global_source = None
        self._ptt_hotkey = GlobalPttHotkey(self.panel, self)
        self._ptt_hotkey.pressed.connect(self._start_global_ptt)
        self._ptt_hotkey.released.connect(self._finish_global_ptt)
        self.panel.pet_toggled.connect(self.set_pet_enabled)
        self.panel.click_through_toggled.connect(self.set_click_through)
        self.panel.settings_applied.connect(self.sync_settings)
        self.panel.ptt_state_changed.connect(self._sync_pet_ptt)
        self._state_changed.connect(self._render_state, Qt.QueuedConnection)
        self._listener = self._state_changed.emit
        self.service.add_state_listener(self._listener)
        self.inbox_timer = QTimer(self)
        self.inbox_timer.timeout.connect(self.poll_inbox)
        self.inbox_timer.start(1000)
        self.reminder_timer = QTimer(self)
        self.reminder_timer.timeout.connect(self.tick_reminders)
        self.reminder_timer.start(10_000)
        self.sync_settings()
        if self.service.settings.auto_warmup_on_start:
            QTimer.singleShot(0, self, self.panel.warmup_models)

    @Slot(QScreen)
    def _cursor_screen_changed(self, screen: QScreen) -> None:
        self._set_cursor_rect(screen.virtualGeometry())
        screen.virtualGeometryChanged.connect(self._set_cursor_rect, Qt.UniqueConnection)

    @Slot(QRect)
    def _set_cursor_rect(self, rect: QRect) -> None:
        # Keep QScreen access on the GUI thread. The bridge reads this immutable snapshot.
        self._cursor_rect = rect.x(), rect.y(), rect.width(), rect.height()

    def _cursor_gaze(self) -> tuple[float, float]:
        x, y, width, height = self._cursor_rect
        point = QCursor.pos()
        return (
            max(-1.0, min(1.0, 2 * (point.x() - x) / width - 1)),
            max(-1.0, min(1.0, 1 - 2 * (point.y() - y) / height)),
        )

    def attach_tray_menu(self, menu: QMenu) -> None:
        pet = menu.addAction("显示/隐藏 Koyori 桌宠")
        pet.setCheckable(True)
        pet.triggered.connect(self.set_pet_enabled)
        click_through = menu.addAction("桌宠鼠标穿透")
        click_through.setCheckable(True)
        click_through.triggered.connect(self.set_click_through)
        mute = menu.addAction("静音 / 恢复语音",
                              lambda: self.service.set_tts_muted(not self.service.snapshot().tts_muted))
        stop = menu.addAction("打断闭嘴", self.service.stop_speaking)
        warmup = menu.addAction("一键唤醒模型", self.panel.warmup_models)
        warmup.setDisabled(self.panel.warmup_busy)
        self.panel.warmup_busy_changed.connect(warmup.setDisabled)
        profiles = QMenu("本机模型档位", menu)
        menu.addMenu(profiles)
        profiles.aboutToShow.connect(lambda: self.panel.populate_chat_profile_menu(profiles))
        self.panel.populate_chat_profile_menu(profiles)
        menu.addAction("打开陪伴与设置", lambda: self.open_companion_requested.emit(0))
        self._add_focus_action(menu)
        self._tray_actions = (pet, mute, stop, click_through)
        menu.destroyed.connect(self._detach_tray)
        self._sync_tray(self.service.snapshot())

    def _detach_tray(self):
        self._tray_actions = None

    def _add_focus_action(self, menu):
        focus = menu.addAction("专注陪画（安静模式）")
        focus.setCheckable(True)
        focus.setChecked(self.service.settings.focus_mode)
        menu.aboutToShow.connect(lambda: focus.setChecked(self.service.settings.focus_mode))
        focus.triggered.connect(self.panel.set_focus_mode)
        music = menu.addAction("♪ 陪听歌（跟拍与识歌）")
        music.setCheckable(True)
        music.setChecked(self.service.settings.music_companion_enabled)
        menu.aboutToShow.connect(lambda: music.setChecked(self.service.settings.music_companion_enabled))
        music.triggered.connect(self.panel.set_music_companion)

    def _sync_tray(self, state: CompanionState) -> None:
        if self._tray_actions is not None:
            pet, mute, stop, click_through = self._tray_actions
            pet.setChecked(self.service.settings.pet_enabled)
            pet.setEnabled(not self.panel.settings_busy)
            mute.setText("恢复语音" if state.tts_muted else "静音")
            mute.setEnabled(self.service.settings.tts_enabled)
            stop.setEnabled(self.service.settings.tts_enabled)
            click_through.setChecked(self.service.settings.pet_click_through)
            click_through.setEnabled(not self.panel.settings_busy)

    @Slot(object)
    def _render_state(self, state: CompanionState) -> None:
        if self._closed:
            return
        self.panel.render_state(state)
        if self.pet_window is not None:
            self.pet_window.render_state(state)
        self._sync_tray(state)

    def sync_settings(self) -> None:
        settings = self.service.settings
        if settings.pet_enabled and self.pet_window is None:
            pet = self.pet_window = KoyoriPetWindow()
            pet.stop_speaking_requested.connect(self.service.stop_speaking)
            pet.mute_toggled.connect(self.service.set_tts_muted)
            pet.open_settings_requested.connect(self.open_companion_requested)
            pet.show_main_window_requested.connect(self.show_main_window_requested)
            pet.hide_pet_requested.connect(lambda: self.set_pet_enabled(False))
            pet.click_through_requested.connect(self.set_click_through)
            pet.chat_profile_menu_requested.connect(self.panel.populate_chat_profile_menu)
            pet.motion_preset_menu_requested.connect(self.panel.populate_motion_preset_menu)
            pet.focus_menu_requested.connect(self._add_focus_action)
            pet.visual_chat_requested.connect(self._start_pet_visual_chat)
            pet.spout_height_previewed.connect(self._preview_spout_height)
            pet.spout_height_requested.connect(self._set_spout_height)
            pet.chat_submitted.connect(self._submit_pet_chat)
            pet.ptt_pressed.connect(lambda: self.panel.start_push_to_talk(pet))
            pet.ptt_released.connect(lambda: self.panel.finish_push_to_talk(pet))
            self.panel.chat_error.connect(pet.show_chat_error)
        if self.pet_window is not None:
            self.pet_window.set_avatar_pack(settings.avatar_pack_dir)
            self.pet_window.set_cloud_consent_required(self.service.chat_requires_cloud_consent())
            self.pet_window.setVisible(settings.pet_enabled)
            self.pet_window.set_click_through(settings.pet_click_through)
            self.pet_window.spout_enabled = settings.vts_spout_enabled
        self._sync_spout()
        hotkey_status = self._ptt_hotkey.configure(settings.asr_enabled, settings.asr_ptt_hotkey)
        self.panel.asr_hotkey_status.setText(hotkey_status)
        self.panel.sync_settings()
        self._render_state(self.service.snapshot())

    def _submit_pet_chat(self, text: str) -> None:
        pet = self.pet_window
        attach = pet.take_attach_window(reset=self.service.chat_requires_cloud_consent())
        consent = pet.take_cloud_consent() or self.panel.session_cloud_consent_active(attach_bound_window=attach)
        self.panel.submit_chat(text, cloud_consent=consent, attach_bound_window=attach)

    def _start_pet_visual_chat(self) -> None:
        prompt = "看看我当前的画面，和我聊聊吧。"
        if self.service.chat_requires_cloud_consent():
            self.pet_window.prepare_visual_chat(prompt)
        else:
            self.panel.submit_chat(prompt, cloud_consent=False, attach_bound_window=True)

    def _start_global_ptt(self) -> None:
        source = self.pet_window if (self.pet_window is not None and self.pet_window.isVisible()) else self.panel
        self._ptt_global_source = source
        self.panel.start_push_to_talk(source, global_trigger=True)

    def _finish_global_ptt(self) -> None:
        source, self._ptt_global_source = self._ptt_global_source, None
        if source is not None:
            self.panel.finish_push_to_talk(source)

    def _sync_pet_ptt(self) -> None:
        pet = self.pet_window
        if pet is not None:
            pet.set_chat_busy(self.panel.chat_busy or self.panel.ptt_busy)
            pet.set_ptt_state(*self.panel.ptt_button_state(pet))

    @Slot(bool)
    def set_pet_enabled(self, enabled: bool) -> None:
        self._apply_pet_settings(pet_enabled=enabled)

    @Slot(bool)
    def set_click_through(self, enabled: bool) -> None:
        self._apply_pet_settings(pet_click_through=enabled)

    @Slot(int)
    def _preview_spout_height(self, height: int) -> None:
        if self._spout is not None:
            self._spout.target_height = height
        self.panel.vts_spout_height.setValue(height)

    @Slot(int)
    def _set_spout_height(self, height: int) -> None:
        self._apply_pet_settings(vts_spout_height=height)
        self.panel.vts_spout_height.setValue(self.service.settings.vts_spout_height)

    def _apply_pet_settings(self, **changes) -> None:
        if self.panel.settings_busy:
            self._sync_tray(self.service.snapshot())
            return
        try:
            settings = self.service.settings
            if any(getattr(settings, key) != value for key, value in changes.items()):
                self.service.apply_settings(replace(settings, **changes))
        except (OSError, ValueError, RuntimeError) as exc:
            self.panel.chat_status.setText(f"Koyori 桌宠设置失败 · {exc}")
        self.sync_settings()

    def _sync_spout(self) -> None:
        settings = self.service.settings
        if not (settings.pet_enabled and settings.vts_spout_enabled):
            self._stop_spout()
            self.panel.render_spout_status("off", "请先显示桌宠" if settings.vts_spout_enabled else "未启用")
            return
        if self._spout is None or self._spout.sender_name != settings.vts_spout_sender_name:
            self._stop_spout()
            receiver = self._spout = VtsSpoutReceiver(
                settings.vts_spout_sender_name, settings.vts_spout_height, self,
            )
            receiver.frame_ready.connect(self._spout_frame, Qt.QueuedConnection)
            receiver.status_changed.connect(self._spout_status, Qt.QueuedConnection)
            self.panel.render_spout_status("waiting", "等待 Spout2 发送端")
            receiver.start()
        else:
            self._spout.target_height = settings.vts_spout_height

    def _stop_spout(self) -> None:
        receiver, self._spout = self._spout, None
        if receiver is not None:
            receiver.stop()
            receiver.deleteLater()
            self.pet_window.set_spout_frame(QImage())

    @Slot(QImage)
    def _spout_frame(self, image: QImage) -> None:
        if self.sender() is self._spout:
            self.pet_window.set_spout_frame(image)

    @Slot(str, str)
    def _spout_status(self, status: str, detail: str) -> None:
        if self.sender() is self._spout:
            self.panel.render_spout_status(status, detail)
            if status != "receiving":
                self.pet_window.set_spout_frame(QImage())

    def poll_inbox(self) -> None:
        try:
            events = consume_companion_events(base_dir=self.service.data_dir)
        except OSError as exc:
            self.panel.chat_status.setText(f"伴侣信箱读取失败 · {exc}")
            events = []
        events.extend(self._poll_capability_runs())
        for event in events:
            kind, payload = event["event_kind"], event["payload"]
            if kind == "open_companion":
                tab = payload.get("tab", 0)
                self.open_companion_requested.emit(tab if type(tab) is int and 0 <= tab < self.panel.tabs.count() else 0)
                continue
            if kind in {"run_completed", "run_failed", "run_stopped"}:
                progress = task_progress_headline(payload.get("task_progress"), payload.get("effect_state", ""))
                self._recent_run_health = "\n".join(filter(None, (progress, str(payload.get("health_summary") or ""))))
            try:
                self.service.notify_workbench_event(kind, payload)
                if kind == "run_completed":
                    self.panel.refresh_reminders()
            except (OSError, ValueError, RuntimeError) as exc:
                self.panel.chat_status.setText(f"伴侣播报失败 · {exc}")

    def _observe_capability_run(self, run_id, name):
        self._capability_runs[run_id] = (name, False)

    def _poll_capability_runs(self):
        from automation_studio.product_run_viewmodel import (
            LIFECYCLE_CANCELLED, LIFECYCLE_SUCCEEDED, TERMINAL_LIFECYCLE_STATES,
        )

        for run_id, (name, started) in tuple(self._capability_runs.items()):
            try:
                snapshot = self._capability_run_snapshot(run_id=run_id)
            except (OSError, RuntimeError, ValueError) as exc:
                self.panel.show_capability_status(f"{name} · 暂无法读取 Run {run_id} · {exc}")
                continue
            run = snapshot.get("run") or {}
            state = run.get("lifecycle_state")
            if not started and run.get("started_at"):
                self._capability_runs[run_id] = (name, True)
                yield {"event_kind": "run_started", "payload": {"blueprint_name": name}}
            if state in TERMINAL_LIFECYCLE_STATES or not snapshot.get("found"):
                self._capability_runs.pop(run_id)
                if state is None:
                    self.panel.show_capability_status(f"{name} · Resident 未找到 Run {run_id}")
                    continue
                kind, status = {
                    LIFECYCLE_SUCCEEDED: ("run_completed", "运行完成"),
                    LIFECYCLE_CANCELLED: ("run_stopped", "运行已停止"),
                }.get(state, ("run_failed", "运行失败"))
                receipt = dict(run.get("receipt_summary") or ())
                result = dict(run.get("result_summary") or ())
                facts = companion_run_event_facts(receipt, result.get("recognition_health"))
                detail = task_progress_headline(facts["task_progress"], facts["effect_state"]) or run.get("terminal_reason", "")
                self.panel.show_capability_status(f"{name} · {status} · {run_id} · {detail}")
                self.panel.on_capability_run_terminal(run_id, name, status, facts, detail)
                yield {"event_kind": kind, "payload": {"blueprint_name": name, **facts}}

    def tick_reminders(self) -> None:
        try:
            if self.service.tick_reminders():
                self.panel.refresh_reminders()
                return
        except (OSError, ValueError) as exc:
            self.panel.chat_status.setText(f"读取提醒失败 · {exc}")
        self.panel.start_proactive_checkin()

    def can_close(self) -> bool:
        return not self.panel.settings_busy

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self.inbox_timer.stop()
        self.reminder_timer.stop()
        self._ptt_hotkey.close()
        self.panel.close_background_jobs()
        self.service.remove_state_listener(self._listener)
        if self.pet_window is not None:
            self.pet_window.close()
        # Signal Spout stop first so its OpenGL/DX teardown overlaps with
        # companion service shutdown, then finalize Qt cleanup on the UI thread.
        if self._spout is not None:
            self._spout._stop.set()
        try:
            self.service.close()
        finally:
            self._stop_spout()
