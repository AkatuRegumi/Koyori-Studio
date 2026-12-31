"""Koyori Home companion controls and presentation snapshots."""

from dataclasses import replace
from pathlib import Path
import re
from time import monotonic, time
from datetime import datetime
from typing import Callable

from PySide6.QtCore import QEvent, QSignalBlocker, Qt, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices, QTextCursor
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout, QFrame, QGridLayout, QGroupBox, QHBoxLayout,
    QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton,
    QScrollArea, QSlider, QSpinBox, QStackedWidget, QTabWidget, QVBoxLayout, QWidget,
)

from automation_studio.koyori_companion_service import (
    CompanionAsrResult, CompanionBlueprintDraftResult, CompanionChatResult, CompanionState, KoyoriCompanionService,
    summarize_blueprint_for_human,
)
from automation_studio.koyori_companion_settings import EMOTIONS, VTS_MOTION_PRESETS, list_local_chat_models
from automation_studio.persona_profile import DEFAULT_PERSONA_ID
from ..koyori_mic_recorder import KoyoriMicRecorder, available_input_devices
from ..single_flight_read import SingleFlightRead
from ..vts_spout_receiver import list_spout_senders


_EMOTION_LABELS = {"idle": "平静", "happy": "开心", "working": "工作中", "alert": "提醒", "thinking": "思考中"}
_CHAT_PROFILES = (("primary", "日常高智"), ("light", "游戏轻量"))
_MOTION_LABELS = {"calm": "安静陪画", "balanced": "日常平衡", "lively": "活泼互动", "custom": "自定义"}
_VTS_LABELS = {"disconnected": "未连接", "connecting": "连接中", "auth_pending": "等待 VTS 授权",
               "connected": "已连接", "error": "连接出错"}
_TTS_LABELS = {
    "off": "未启用", "idle": "待机", "loading": "加载模型中…", "synthesizing": "合成中…",
    "ready": "已就绪", "speaking": "说话中", "error": "出错",
}
_TTS_COLORS = {
    "off": "#8fa3bd", "idle": "#9cb0c9", "loading": "#60a5fa", "synthesizing": "#60a5fa",
    "ready": "#3ee8a8", "speaking": "#3ee8a8", "error": "#f87171",
}
_ASR_LABELS = {
    "off": "未启用", "idle": "待机", "recording": "录音中", "loading": "加载模型中…",
    "transcribing": "识别中…", "ready": "已就绪", "error": "出错",
}
_ASR_LANGUAGES = (("自动识别（中日英）", "auto"), ("中文", "zh"), ("日文", "ja"),
                  ("英文", "en"), ("粤语", "yue"), ("韩文", "ko"))
_LANGUAGE_OPTIONS = (
    ("多语种混合（中日英自动）", "auto"),
    ("中英混合", "zh_en"),
    ("日英混合", "ja_en"),
    ("中文", "zh"),
    ("日文", "ja"),
    ("英文", "en"),
    ("韩文", "ko"),
    ("粤语", "yue"),
)
_PERSONA_PROVENANCE = {"source_kind": "user_approved", "source_id": "companion.workbench", "evidence_refs": []}
_COMPANION_STYLE = """
    QWidget#KoyoriCompanionHub { background: #121823; color: #e6edf7; }
    QLabel { background: transparent; color: #dce6f4; }
    QFrame#CompanionStatus { background: #17202e; border: 1px solid #29374c; border-radius: 10px; }
    QFrame#CompanionSettingsNav { background: #0e141f; border-bottom: 1px solid #243146; }
    QLabel#CompanionEmotion { color: #f472b6; font-weight: 700; }
    QScrollArea, QWidget#qt_scrollarea_viewport, QWidget#CompanionScrollBody { background: #121823; border: 0; }
    QTabWidget::pane { background: #121823; border: 1px solid #29374c; border-radius: 8px; }
    QTabBar::tab {
        background: #0b0f16; color: #aebfd4; border: 1px solid #29374c;
        border-top-left-radius: 7px; border-top-right-radius: 7px; padding: 8px 14px; margin-right: 4px;
    }
    QTabBar::tab:hover { background: #17202e; color: #e6edf7; }
    QTabBar::tab:selected { background: #17202e; color: #f9b5d7; border-bottom: 2px solid #f472b6; }
    QGroupBox {
        background: #121823; color: #dce6f4; border: 1px solid #29374c;
        border-radius: 9px; margin-top: 12px; padding: 8px; font-weight: 600;
    }
    QGroupBox::title { subcontrol-origin: margin; subcontrol-position: top left; left: 10px; padding: 0 4px; }
    QPushButton {
        background: #17202e; color: #edf3fc; border: 1px solid #354762;
        border-radius: 7px; padding: 6px 12px; min-height: 17px;
    }
    QPushButton:hover { background: #233247; border-color: #607b9c; }
    QPushButton:pressed, QPushButton:focus { border-color: #f472b6; }
    QPushButton[companionMotionPreset="true"]:checked { background: #34223b; color: #fbcfe8; border-color: #a05282; }
    QPushButton:disabled { background: #111722; color: #8293aa; border-color: #29374c; }
    QPushButton[companionPrimary="true"] { background: #b52d72; border-color: #f472b6; color: #fff6fb; font-weight: 700; }
    QPushButton[companionPrimary="true"]:hover { background: #cb3f86; }
    QPushButton[settingsNav="true"] {
        background: transparent; color: #9cb0c9; border: 1px solid transparent;
        border-radius: 8px; padding: 6px 13px; font-weight: 600;
    }
    QPushButton[settingsNav="true"]:hover { background: #172130; color: #e8f0fa; border-color: #29374c; }
    QPushButton[settingsNav="true"]:checked { background: #221a28; color: #fbcfe8; border: 1px solid #83385d; }
    QLineEdit, QPlainTextEdit, QSpinBox, QDoubleSpinBox, QListWidget, QComboBox {
        background: #0b0f16; color: #e6edf7; border: 1px solid #34455f; border-radius: 6px;
        selection-background-color: #344c69; selection-color: #ffffff; padding: 5px 7px;
    }
    QLineEdit:focus, QPlainTextEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QListWidget:focus, QComboBox:focus {
        border-color: #f472b6;
    }
    QLineEdit:disabled, QComboBox:disabled { background: #111722; color: #8293aa; border-color: #29374c; }
    QComboBox { padding-right: 25px; min-height: 17px; }
    QComboBox::drop-down {
        subcontrol-origin: padding; subcontrol-position: top right; width: 22px;
        background: #17202e; border-left: 1px solid #29374c;
        border-top-right-radius: 6px; border-bottom-right-radius: 6px;
    }
    QComboBox::drop-down:hover { background: #233247; }
    QComboBox::down-arrow { image: url("@asset_dir@/companion_chevron.svg"); width: 12px; height: 8px; }
    QComboBox QLineEdit { border: 0; padding: 0; }
    QComboBox QAbstractItemView {
        background: #121823; color: #e6edf7; border: 1px solid #4b6080;
        selection-background-color: #344c69; selection-color: #ffffff; outline: 0; padding: 3px;
    }
    QSpinBox, QDoubleSpinBox { padding-right: 22px; min-height: 17px; }
    QSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {
        subcontrol-origin: border; width: 20px; background: #17202e;
        border-left: 1px solid #29374c; border-right: 0; border-top: 0; border-bottom: 0;
    }
    QSpinBox::up-button, QDoubleSpinBox::up-button { subcontrol-position: top right; border-top-right-radius: 5px; }
    QSpinBox::down-button, QDoubleSpinBox::down-button {
        subcontrol-position: bottom right; border-bottom-right-radius: 5px; border-top: 1px solid #29374c;
    }
    QSpinBox::up-button:hover, QSpinBox::down-button:hover,
    QDoubleSpinBox::up-button:hover, QDoubleSpinBox::down-button:hover { background: #233247; }
    QSpinBox::up-button:pressed, QSpinBox::down-button:pressed,
    QDoubleSpinBox::up-button:pressed, QDoubleSpinBox::down-button:pressed { background: #344c69; }
    QSpinBox::up-arrow, QDoubleSpinBox::up-arrow { image: url("@asset_dir@/companion_chevron_up.svg"); width: 10px; height: 6px; }
    QSpinBox::down-arrow, QDoubleSpinBox::down-arrow { image: url("@asset_dir@/companion_chevron.svg"); width: 10px; height: 6px; }
    QCheckBox { color: #dce6f4; spacing: 8px; padding: 2px 0; }
    QCheckBox::indicator {
        width: 15px; height: 15px; background: #0b0f16; border: 1px solid #4b6080; border-radius: 3px;
    }
    QCheckBox::indicator:hover { border-color: #94b2d5; }
    QCheckBox::indicator:checked {
        background: #3ee8a8; border: 1px solid #83f5ca; image: url("@asset_dir@/companion_check.svg");
    }
    QCheckBox::indicator:checked:hover { background: #69f0bc; }
    QCheckBox:disabled { color: #8293aa; }
    QProgressBar { background: #0b0f16; border: 0; border-radius: 3px; }
    QProgressBar::chunk { background: #3ee8a8; border-radius: 3px; }
""".replace("@asset_dir@", Path(__file__).resolve().parent.as_posix())


def _button(label, slot):
    button = QPushButton(label)
    button.clicked.connect(slot)
    return button


def _scroll(body):
    if not body.objectName():
        body.setObjectName("CompanionScrollBody")
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.NoFrame)
    scroll.setWidget(body)
    return scroll


def _line_with_picker(line, slot):
    row = QHBoxLayout()
    row.addWidget(line, 1)
    row.addWidget(_button("浏览…", slot))
    return row


def _hotkey_value(combo):
    text = combo.currentText().strip()
    if combo.currentIndex() >= 0 and combo.itemText(combo.currentIndex()) == text:
        data = combo.currentData()
        return data if data is not None else text
    return text


def _language_combo():
    combo = QComboBox()
    combo.setEditable(True)
    combo.setInsertPolicy(QComboBox.NoInsert)
    for label, code in _LANGUAGE_OPTIONS:
        combo.addItem(label, code)
    return combo


def _find_combo_data(combo, target):
    for index in range(combo.count()):
        if combo.itemData(index) == target:
            return index
    return -1


def _set_combo_value(combo, value):
    index = combo.findData(value)
    if index >= 0:
        combo.setCurrentIndex(index)
        return
    match = combo.findText(value)
    if match >= 0:
        combo.setCurrentIndex(match)
        return
    combo.setEditText(value)


class KoyoriCompanionHubPanel(QWidget):
    pet_toggled = Signal(bool)
    click_through_toggled = Signal(bool)
    settings_applied = Signal()
    chat_busy_changed = Signal(bool)
    chat_error = Signal(str)
    ptt_state_changed = Signal()
    warmup_busy_changed = Signal(bool)
    capability_run_submitted = Signal(str, str)
    plan_review_requested = Signal(object)
    agenda_requested = Signal()
    _chat_progress = Signal(str)

    def __init__(self, service: KoyoriCompanionService, self_authoring_panel: QWidget | None = None, *,
                 recent_run_summary: Callable[[], str], capability_submit=None,
                 proposal_store=None, draft_target_dir: Callable[[], Path] | None = None,
                 open_blueprint_studio: Callable[[Path], None] | None = None,
                 review_run_for_library: Callable[[str], None] | None = None,
                 proposals_changed: Callable[[], None] | None = None,
                 parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("KoyoriCompanionHub")
        self.setStyleSheet(_COMPANION_STYLE)
        self.service = service
        self._recent_run_summary = recent_run_summary
        self._capability_submit = capability_submit
        self._proposal_store = proposal_store
        self._draft_target_dir = draft_target_dir
        self._open_blueprint_studio = open_blueprint_studio
        self._review_run_for_library = review_run_for_library
        self._proposals_changed = proposals_changed
        self._capability_entry = None
        self._plan = None
        self._draft_proposal = None
        self._draft_instruction = ""
        self._saved_draft_path: Path | None = None
        self._saved_draft_title = ""
        self._saved_draft_has_input = False
        self._last_trial_run_id = ""
        self._last_trial_failure = ""
        self._tracked_draft_runs: dict[str, dict[str, object]] = {}
        self._capability_registry = None
        if capability_submit is not None:
            from automation_studio.learned_capability_registry import create_default_learned_capability_registry_repository
            self._capability_registry = create_default_learned_capability_registry_repository()
        self._chat_reader = SingleFlightRead(self)
        self._chat_reader.ready.connect(self._chat_ready)
        self._chat_reader.failed.connect(lambda exc: self._chat_ready(CompanionChatResult(False, error=str(exc))))
        self._draft_reader = SingleFlightRead(self)
        self._task_reader = SingleFlightRead(self)
        self._task_reader.ready.connect(self._task_ready)
        self._task_reader.failed.connect(self._task_failed)
        self._agenda_reader = SingleFlightRead(self)
        self._agenda_reader.ready.connect(self._agenda_ready)
        self._project_path = None
        self._proposal = None
        self._draft_reader.ready.connect(self._draft_blueprint_ready)
        self._draft_reader.failed.connect(
            lambda exc: self._draft_blueprint_ready(CompanionBlueprintDraftResult(False, mode="error", error=str(exc)))
        )
        self.draft_busy = False
        self._chat_progress.connect(self._show_chat_progress, Qt.QueuedConnection)
        self._chat_checkin = False
        self._stream_history: str | None = None
        self._stream_text = ""
        self._chat_user_text = ""
        self._warmup_reader = SingleFlightRead(self)
        self._warmup_reader.ready.connect(self._warmup_ready)
        self._warmup_reader.failed.connect(self._warmup_failed)
        self.warmup_busy = False
        self._mic = KoyoriMicRecorder(self)
        self._mic.limit_reached.connect(lambda: self.finish_push_to_talk(self._ptt_source))
        self._ptt_source = None
        self._ptt_recording = False
        self._asr_reader = SingleFlightRead(self)
        self._asr_reader.ready.connect(self._asr_ready)
        self._asr_reader.failed.connect(lambda exc: self._asr_ready(CompanionAsrResult(False, error=str(exc))))
        self._settings_reader = SingleFlightRead(self)
        self._settings_reader.ready.connect(self._settings_ready)
        self._settings_reader.failed.connect(self._settings_failed)
        self._local_models_reader = SingleFlightRead(self)
        self._local_models_reader.ready.connect(self._local_models_ready)
        self._local_models_reader.failed.connect(self._local_models_failed)
        self._local_models_loading = False
        self._spout_senders_reader = SingleFlightRead(self)
        self._spout_senders_reader.ready.connect(self._spout_senders_ready)
        self._spout_senders_reader.failed.connect(lambda exc: self.spout_sources_status.setText(str(exc)))
        self._persona_loaded = False
        self._provider_options_loaded = False
        self._vts_choices = None
        self.chat_busy = False
        self.settings_busy = False
        self.tabs = QTabWidget(self)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.tabs)
        self.tabs.addTab(self._build_chat_page(), "陪伴与对话")
        self.tabs.addTab(self._build_persona_page(), "人设与记忆")
        self.tabs.addTab(self._build_settings_page(), "语音与 VTube Studio")
        if self_authoring_panel is not None:
            self.tabs.addTab(_scroll(self_authoring_panel), "自研创作")
        self.tabs.currentChanged.connect(self._tab_changed)
        self._load_settings()
        self._render_chat_history(self.service.chat_history())
        self.render_state(self.service.snapshot())

    @property
    def capability_registry(self):
        return self._capability_registry

    def _build_chat_page(self):
        body = QWidget()
        root = QVBoxLayout(body)
        root.setContentsMargins(12, 12, 12, 12)
        status = QFrame()
        status.setObjectName("CompanionStatus")
        card = QVBoxLayout(status)
        readout = QHBoxLayout()
        self.emotion_label = QLabel()
        self.emotion_label.setObjectName("CompanionEmotion")
        self.tts_badge = QLabel()
        self.asr_badge = QLabel()
        self.vision_badge = QLabel()
        self.llm_badge = QLabel()
        self.local_chat_profile = QComboBox()
        for key, label in _CHAT_PROFILES:
            self.local_chat_profile.addItem(label, key)
        self.local_chat_profile.currentIndexChanged.connect(
            lambda: self.switch_local_chat_profile(self.local_chat_profile.currentData()),
        )
        self.vts_label = QLabel()
        self.mouth_meter = QProgressBar()
        self.mouth_meter.setRange(0, 100)
        self.mouth_meter.setTextVisible(False)
        self.mouth_meter.setFixedSize(72, 8)
        self.mouth_meter.setAccessibleName("当前嘴型电平")
        readout.addWidget(self.emotion_label)
        readout.addStretch()
        readout.addWidget(self.tts_badge)
        readout.addWidget(self.asr_badge)
        readout.addWidget(self.vision_badge)
        readout.addWidget(self.llm_badge)
        readout.addWidget(self.local_chat_profile)
        readout.addWidget(self.vts_label)
        readout.addWidget(QLabel("口型"))
        readout.addWidget(self.mouth_meter)
        card.addLayout(readout)
        usage_row = QHBoxLayout()
        self.token_usage_label = QLabel()
        self.token_usage_label.setObjectName("CompanionTokenUsageLabel")
        self.token_usage_label.setTextFormat(Qt.PlainText)
        self.token_usage_label.setStyleSheet("color: #9cb0c9;")
        self.cloud_budget_label = QLabel("云端熔断上限")
        self.cloud_budget_label.setStyleSheet("color: #8fa3bd;")
        self.cloud_budget_spin = QSpinBox()
        self.cloud_budget_spin.setObjectName("CompanionCloudBudgetSpin")
        self.cloud_budget_spin.setRange(0, 10000)
        self.cloud_budget_spin.setSingleStep(10)
        self.cloud_budget_spin.setSuffix(" k")
        self.cloud_budget_spin.setSpecialValueText("不限")
        self.cloud_budget_spin.setFixedWidth(88)
        self.cloud_budget_spin.setValue(max(0, self.service.usage_snapshot().cloud_token_budget // 1000))
        self.cloud_budget_spin.setToolTip("本会话云端 Token 熔断上限（单位：千 token）。达到后自动停发云端请求并撤销连续授权，防止刷爆额度；设为 0 表示不限。")
        self.cloud_budget_spin.valueChanged.connect(lambda k: self.service.set_cloud_token_budget(int(k) * 1000))
        self.reset_usage_button = _button("清零", self.service.reset_usage_counters)
        self.reset_usage_button.setToolTip("清零本会话 Token 统计并解除熔断状态。")
        usage_row.addWidget(self.token_usage_label, 1)
        usage_row.addWidget(self.cloud_budget_label)
        usage_row.addWidget(self.cloud_budget_spin)
        usage_row.addWidget(self.reset_usage_button)
        card.addLayout(usage_row)
        controls = QHBoxLayout()
        self.pet_button = _button("显示底边桌宠", lambda: self.pet_toggled.emit(not self.service.settings.pet_enabled))
        self.click_through_button = _button(
            "鼠标穿透", lambda: self.click_through_toggled.emit(not self.service.settings.pet_click_through),
        )
        self.click_through_button.setToolTip("开启后仍可在这里或系统托盘解除穿透。")
        self.mute_button = _button("静音", lambda: self.service.set_tts_muted(not self.service.snapshot().tts_muted))
        controls.addWidget(self.pet_button)
        controls.addWidget(self.click_through_button)
        controls.addWidget(self.mute_button)
        controls.addWidget(_button("打断闭嘴", self.service.stop_speaking))
        self.warmup_button = _button("一键唤醒模型", self.warmup_models)
        controls.addWidget(self.warmup_button)
        card.addLayout(controls)
        root.addWidget(status)

        self.agenda_bar = QFrame()
        row = QHBoxLayout(self.agenda_bar)
        self.agenda_text = QLabel(wordWrap=True, textFormat=Qt.PlainText)
        row.addWidget(self.agenda_text, 1)
        self.fill_step = _button("✨ 为此步骤编蓝图", self._fill_step)
        row.addWidget(self.fill_step)
        row.addWidget(_button("打开任务计划…", lambda: self._review_task(None)))
        row.addWidget(_button("查看任务议程…", lambda: self.agenda_requested.emit()))
        root.addWidget(self.agenda_bar)
        self.agenda_bar.hide()
        self.task_card = QFrame()
        box = QVBoxLayout(self.task_card)
        self.task_text = QPlainTextEdit(readOnly=True)
        self.task_text.setMaximumHeight(150)
        box.addWidget(self.task_text)
        row = QHBoxLayout()
        box.addLayout(row)
        self.task_edit = _button("在计划编辑器中审阅…", lambda: self._review_task(self._proposal))
        self.task_force = _button("仍让大模型起草新计划", lambda: self._request_task(True))
        self.task_select = QCheckBox("设为当前计划")
        self.task_save = _button("确认保存为项目计划", lambda: self._save_task(
            self._proposal, self.task_select.isChecked()))
        self.task_discard = _button("放弃提案", self.dismiss_task)
        for widget in (self.task_edit, self.task_force, self.task_select, self.task_save, self.task_discard):
            row.addWidget(widget)
        root.addWidget(self.task_card)
        self.task_card.hide()
        self.chat_history = QPlainTextEdit(readOnly=True, placeholderText="聊聊今天的事，或让 Koyori 陪你回顾刚才的运行。")
        self.chat_history.setMinimumHeight(130)
        root.addWidget(self.chat_history, 1)
        self.capability_card = QFrame()
        self.capability_card.setObjectName("CompanionStatus")
        card = QVBoxLayout(self.capability_card)
        self.capability_details = QLabel(wordWrap=True, textFormat=Qt.PlainText)
        card.addWidget(self.capability_details)
        actions = QHBoxLayout()
        self.capability_trial = _button("干跑试验", lambda: self._submit_chat_capability(False))
        self.capability_live = _button("确认真实运行…", lambda: self._submit_chat_capability(True))
        self.draft_force_llm = _button("仍让大模型重编蓝图", lambda: self._draft_blueprint_from_chat(force_llm=True))
        self.draft_diff_button = _button("查看蓝图差异…", self._inspect_draft_proposal)
        self.draft_retarget_button = _button("修改保存位置…", self._retarget_draft_proposal)
        self.draft_retarget_button.setToolTip("在批准保存前自定义该蓝图的保存目录和文件名。")
        self.draft_approve_button = _button("批准并保存蓝图", self._approve_draft_proposal)
        self.draft_approve_button.setProperty("companionPrimary", True)
        self.draft_reject_button = _button("拒绝提案", self._reject_draft_proposal)
        self.saved_trial_button = _button("干跑试跑一次", lambda: self._submit_saved_draft(False))
        self.saved_live_button = _button("受控真实试跑…", lambda: self._submit_saved_draft(True))
        self.saved_open_studio_button = _button("在蓝图工作台打开", self._open_saved_draft_in_studio)
        self.remember_skill_button = _button("记住这项技能（下次 0 Token）…", self._remember_last_trial_skill)
        self.remember_skill_button.setProperty("companionPrimary", True)
        self.repair_draft_button = _button("按报错让大模型修正蓝图", self._repair_draft_from_last_failure)
        self.capability_ignore = _button("忽略", self._dismiss_chat_capability)
        self.plan_review = _button("送交 Home 待审…", lambda: self.plan_review_requested.emit(self._plan))
        self.plan_review.hide()
        self._draft_card_buttons = (
            self.draft_force_llm, self.draft_diff_button, self.draft_retarget_button,
            self.draft_approve_button, self.draft_reject_button,
            self.saved_trial_button, self.saved_live_button, self.saved_open_studio_button,
            self.remember_skill_button, self.repair_draft_button,
        )
        for button in self._draft_card_buttons:
            button.hide()
        for button in (self.capability_trial, self.capability_live, self.draft_force_llm,
                       self.draft_approve_button, self.draft_retarget_button, self.draft_diff_button, self.draft_reject_button,
                       self.saved_trial_button, self.saved_live_button, self.saved_open_studio_button,
                       self.remember_skill_button, self.repair_draft_button, self.capability_ignore):
            actions.addWidget(button)
        actions.addStretch(1)
        card.addLayout(actions)
        card.addWidget(self.plan_review)
        root.addWidget(self.capability_card)
        self.capability_card.hide()
        self.capability_status = QLabel(wordWrap=True, textFormat=Qt.PlainText)
        root.addWidget(self.capability_status)
        self.capability_status.hide()
        self.memory_draft_manual = _button("把刚聊到的记为草稿", self._draft_from_recent_chat)
        self.clear_chat_button = _button("清空对话记录…", self._clear_chat_history)
        history_actions = QHBoxLayout()
        history_actions.addWidget(self.clear_chat_button)
        history_actions.addStretch()
        history_actions.addWidget(self.memory_draft_manual)
        root.addLayout(history_actions)
        self.memory_draft_bar = QFrame()
        self.memory_draft_bar.setObjectName("CompanionStatus")
        draft_row = QHBoxLayout(self.memory_draft_bar)
        self.memory_draft_text = QLabel(wordWrap=True, textFormat=Qt.PlainText)
        self.memory_draft_save = _button("写入记忆", self._write_memory_draft)
        self.memory_draft_ignore = _button("忽略", self._dismiss_memory_draft)
        draft_row.addWidget(self.memory_draft_text, 1)
        draft_row.addWidget(self.memory_draft_save)
        draft_row.addWidget(self.memory_draft_ignore)
        root.addWidget(self.memory_draft_bar)
        self._dismiss_memory_draft()
        compose = QHBoxLayout()
        self.chat_input = QLineEdit(placeholderText="输入消息，按回车发送")
        self.chat_input.setMaxLength(4000)
        self.chat_input.returnPressed.connect(self._send_chat)
        self.chat_button = _button("发送", self._send_chat)
        self.chat_cancel_button = _button("停止生成", self.service.cancel_chat)
        self.chat_cancel_button.hide()
        self.ptt_button = QPushButton("🎙️ 按住说话")
        self.ptt_button.pressed.connect(lambda: self.start_push_to_talk(self))
        self.ptt_button.released.connect(lambda: self.finish_push_to_talk(self))
        compose.addWidget(self.chat_input, 1)
        compose.addWidget(self.chat_button)
        self.draft_blueprint_button = _button("✨ 编蓝图", lambda: self._draft_blueprint_from_chat(force_llm=False))
        self.draft_blueprint_button.setObjectName("CompanionDraftBlueprintButton")
        self.draft_blueprint_button.setToolTip(
            "先查已学能力库（已学会则 0 Token 本地直跑）；未学过则读取自身工具并请大模型草拟标准蓝图提案，经你批准后才保存与试跑。"
        )
        self.draft_blueprint_button.setVisible(self._proposal_store is not None)
        compose.addWidget(self.draft_blueprint_button)
        self.plan_preview = _button("预览计划", self._preview_plan)
        self.plan_preview.setToolTip("仅本地匹配已学能力，例如：先整理两次，然后归档。标量写作 count=2")
        self.plan_preview.setVisible(self._capability_registry is not None)
        compose.addWidget(self.plan_preview)
        self.task_button = _button("编任务计划", lambda: self._request_task(False))
        self.task_button.setToolTip("按目标查找项目多阶段计划，留空查看当前计划。未命中时仅起草文字提案。")
        self.task_button.hide()
        compose.addWidget(self.task_button)
        self.chat_input.textChanged.connect(self._invalidate_plan)
        compose.addWidget(self.chat_cancel_button)
        compose.addWidget(self.ptt_button)
        root.addLayout(compose)
        self.cloud_consent = QCheckBox("同意本次向云端模型发送对话、上下文及勾选的画面")
        self.cloud_session_consent = QCheckBox("本会话保持云端文字授权（达上限自动熔断；传画面仍需勾左侧）")
        self.cloud_session_consent.setObjectName("CompanionCloudSessionConsent")
        self.cloud_session_consent.setToolTip(
            "仅在本次打开软件期间生效（重启自动复位）：勾选后普通文字对话与「✨ 编蓝图」无需每次重复确认；"
            "若勾选「陪看绑定窗口」发送截图仍需左侧单次授权；达到上方云端 Token 上限会自动取消勾选并熔断。"
        )
        self._last_cloud_identity: tuple[str, str, str] | None = None
        cloud_consent_row = QHBoxLayout()
        cloud_consent_row.addWidget(self.cloud_consent)
        cloud_consent_row.addWidget(self.cloud_session_consent)
        cloud_consent_row.addStretch(1)
        self.include_run_summary = QCheckBox("附带最近一次运行体检")
        self.include_bound_window = QCheckBox("📷 陪看绑定窗口")
        context_row = QHBoxLayout()
        context_row.addWidget(self.include_run_summary)
        context_row.addWidget(self.include_bound_window)
        self.focus_mode = QCheckBox("专注陪画", checked=self.service.settings.focus_mode)
        self.focus_mode.setToolTip("暂停定时闲聊与常规播报，保留重要异常和到期提醒")
        self.focus_mode.clicked.connect(self.set_focus_mode)
        context_row.addWidget(self.focus_mode)
        self.music_companion = QCheckBox("♪ 陪听歌", checked=self.service.settings.music_companion_enabled)
        self.music_companion.setToolTip("只读监听本机播放节奏带动 VTS / 桌宠轻律动，并读取当前歌名供陪聊")
        self.music_companion.clicked.connect(self.set_music_companion)
        context_row.addWidget(self.music_companion)
        self.music_now_playing = QLabel()
        self.music_now_playing.setTextFormat(Qt.PlainText)
        self.music_now_playing.setStyleSheet("color: #7dd3fc; font-weight: 600;")
        self.music_now_playing.hide()
        context_row.addWidget(self.music_now_playing)
        context_row.addStretch(1)
        root.addLayout(cloud_consent_row)
        root.addLayout(context_row)
        self.chat_status = QLabel()
        self.chat_status.setWordWrap(True)
        self.chat_status.setTextFormat(Qt.PlainText)
        root.addWidget(self.chat_status)

        reminders = QGroupBox("提醒")
        reminder_layout = QVBoxLayout(reminders)
        row = QHBoxLayout()
        self.reminder_minutes = QSpinBox()
        self.reminder_minutes.setRange(1, 10080)
        self.reminder_minutes.setValue(10)
        self.reminder_minutes.setSuffix(" 分钟后")
        self.reminder_input = QLineEdit(placeholderText="提醒内容")
        self.reminder_input.returnPressed.connect(self._add_reminder)
        row.addWidget(self.reminder_minutes)
        row.addWidget(self.reminder_input, 1)
        row.addWidget(_button("添加提醒", self._add_reminder))
        reminder_layout.addLayout(row)
        presets = QHBoxLayout()
        presets.addWidget(_button("25 分钟后休息手腕", lambda: self._schedule_reminder("休息手腕", 25)))
        presets.addWidget(_button("1 小时后喝水", lambda: self._schedule_reminder("喝水", 60)))
        presets.addStretch()
        reminder_layout.addLayout(presets)
        self.reminder_list = QListWidget()
        self.reminder_list.setMinimumHeight(100)
        reminder_layout.addWidget(self.reminder_list)
        self.reminder_cancel = _button("取消选中提醒", self._cancel_reminder)
        self.reminder_cancel.setEnabled(False)
        self.reminder_list.currentItemChanged.connect(lambda current, _old: self.reminder_cancel.setEnabled(current is not None))
        reminder_layout.addWidget(self.reminder_cancel, 0, Qt.AlignRight)
        root.addWidget(reminders)
        self.refresh_reminders()
        return _scroll(body)

    def _build_persona_page(self):
        body = QWidget()
        root = QVBoxLayout(body)
        profile = QGroupBox("人设")
        form = QFormLayout(profile)
        self.persona_name = QLineEdit()
        self.persona_address = QLineEdit()
        self.persona_traits = QLineEdit(placeholderText="用逗号分隔")
        self.persona_tone = QLineEdit()
        self.persona_summary = QPlainTextEdit()
        self.persona_summary.setFixedHeight(78)
        form.addRow("角色名称", self.persona_name)
        form.addRow("对你的称呼", self.persona_address)
        form.addRow("性格", self.persona_traits)
        form.addRow("语气", self.persona_tone)
        form.addRow("人设描述", self.persona_summary)
        profile_actions = QHBoxLayout()
        profile_actions.addWidget(_button("保存人设", lambda: self._save_persona(reset=False)))
        profile_actions.addWidget(_button("恢复默认", lambda: self._save_persona(reset=True)))
        form.addRow(profile_actions)
        root.addWidget(profile)
        memory = QGroupBox("透明记忆 · PARTNER.md")
        notes = QVBoxLayout(memory)
        self.memory_entries = QListWidget()
        self.memory_entries.setMaximumHeight(112)
        notes.addWidget(self.memory_entries)
        entry_actions = QHBoxLayout()
        self.memory_edit_entry = _button("编辑选中条目…", lambda: self._update_memory_entry(delete=False))
        self.memory_delete_entry = _button("删除选中条目…", lambda: self._update_memory_entry(delete=True))
        entry_actions.addWidget(_button("刷新条目", self._refresh_memory_entries))
        self.review_notes = _button("检查重复/冲突记忆…", self._review_memory)
        entry_actions.addWidget(self.review_notes)
        entry_actions.addStretch()
        entry_actions.addWidget(self.memory_edit_entry)
        entry_actions.addWidget(self.memory_delete_entry)
        notes.addLayout(entry_actions)
        self.memory_text = QPlainTextEdit()
        self.memory_text.setPlaceholderText("完整 PARTNER.md · 可直接编辑 Markdown")
        self.memory_text.setMinimumHeight(175)
        notes.addWidget(self.memory_text, 1)
        self.memory_entries.currentItemChanged.connect(self._sync_memory_actions)
        self.memory_text.document().modificationChanged.connect(self._sync_memory_actions)
        self._sync_memory_actions()
        memory_actions = QHBoxLayout()
        memory_actions.addWidget(_button("保存记忆", self._save_memory))
        memory_actions.addWidget(_button("打开所在目录", self._open_memory_folder))
        notes.addLayout(memory_actions)
        root.addWidget(memory, 1)
        self.persona_status = QLabel()
        self.persona_status.setWordWrap(True)
        self.persona_status.setTextFormat(Qt.PlainText)
        root.addWidget(self.persona_status)
        return _scroll(body)

    def _build_settings_page(self):
        page = self.settings_body = QWidget()
        page_layout = QVBoxLayout(page)
        page_layout.setContentsMargins(0, 0, 0, 0)
        page_layout.setSpacing(0)

        speech = QGroupBox("语音合成")
        form = QFormLayout(speech)
        form.setVerticalSpacing(6)
        self.tts_enabled = QCheckBox("启用语音")
        self.run_narration = QCheckBox("主动播报运行状态和待审提案")
        self.tts_backend = QComboBox()
        self.tts_backend.addItem("Windows SAPI", "sapi")
        self.tts_backend.addItem("本地 GPT-SoVITS v5 (api_v2)", "gpt_sovits_http")
        self.tts_backend.addItem("本地通用 HTTP WAV (CosyVoice 等)", "http_wav")
        self.tts_backend.addItem("自动托管 GPT-SoVITS v5（免开终端）", "managed_gpt_sovits")
        self.tts_backend.addItem("自动托管 CosyVoice 3（免开终端）", "managed_cosyvoice")
        self.tts_endpoint = QLineEdit()
        self.tts_reference = QLineEdit()
        self.tts_prompt = QLineEdit()
        self.tts_text_lang = _language_combo()
        self.tts_prompt_lang = _language_combo()
        self.tts_model = QLineEdit()
        self.tts_voice = QLineEdit()
        self.tts_managed_python = QLineEdit()
        self.tts_managed_repo_dir = QLineEdit()
        self.tts_managed_repo_dir.setPlaceholderText("选择仓库根目录（例如 D:/AI/voice/GPT-SoVITS 或 CosyVoice）")
        self.tts_managed_model_dir = QLineEdit()
        self.tts_managed_device = QComboBox()
        self.tts_managed_device.addItem("自动（优先 GPU 加速）", "auto")
        self.tts_managed_device.addItem("纯 CPU（零显存占用）", "cpu")
        tts_toggles = QHBoxLayout()
        tts_toggles.setSpacing(16)
        tts_toggles.addWidget(self.tts_enabled)
        tts_toggles.addWidget(self.run_narration)
        tts_toggles.addStretch(1)
        form.addRow(tts_toggles)
        form.addRow("语音后端", self.tts_backend)
        self.tts_speed = QDoubleSpinBox()
        self.tts_speed.setRange(0.75, 1.35)
        self.tts_speed.setSingleStep(0.05)
        self.tts_speed.setSuffix(" ×")
        self.tts_speed.setKeyboardTracking(False)
        self.tts_speed.setToolTip("通用 HTTP WAV 后端使用其原有语速。")
        self.tts_speed.valueChanged.connect(lambda speed: self._apply_live_settings(tts_speed=speed))
        self.tts_sentence_pause = QSpinBox()
        self.tts_sentence_pause.setRange(0, 800)
        self.tts_sentence_pause.setSingleStep(20)
        self.tts_sentence_pause.setSuffix(" ms")
        self.tts_sentence_pause.setKeyboardTracking(False)
        self.tts_sentence_pause.valueChanged.connect(
            lambda pause: self._apply_live_settings(tts_sentence_pause_ms=pause)
        )
        form.addRow("朗读语速", self.tts_speed)
        form.addRow("流式朗读句间停顿", self.tts_sentence_pause)
        form.addRow("本地端点", self.tts_endpoint)
        self.tts_managed_rows = []
        for label, field, picker in (
            ("托管 Python", self.tts_managed_python, self._pick_managed_python),
            ("语音仓库目录", self.tts_managed_repo_dir, lambda: self._pick_managed_directory(self.tts_managed_repo_dir)),
            ("模型权重目录", self.tts_managed_model_dir, lambda: self._pick_managed_directory(self.tts_managed_model_dir)),
        ):
            row = QWidget()
            layout = _line_with_picker(field, picker)
            layout.setContentsMargins(0, 0, 0, 0)
            row.setLayout(layout)
            self.tts_managed_rows.append(row)
            form.addRow(label, row)
        self.tts_managed_rows.append(self.tts_managed_device)
        form.addRow("托管推理设备", self.tts_managed_device)
        self.voice_preset_row = QWidget()
        preset_layout = QHBoxLayout(self.voice_preset_row)
        preset_layout.setContentsMargins(0, 0, 0, 0)
        self.voice_preset = QComboBox()
        self.voice_preset.currentIndexChanged.connect(self._select_voice_preset)
        self.delete_voice_preset = _button("删除预设", self._delete_voice_preset)
        preset_layout.addWidget(self.voice_preset, 1)
        preset_layout.addWidget(_button("保存预设…", self._save_voice_preset))
        preset_layout.addWidget(self.delete_voice_preset)
        form.addRow("声线预设", self.voice_preset_row)
        self.tts_reference_row = QWidget()
        reference_layout = _line_with_picker(self.tts_reference, self._pick_reference)
        reference_layout.setContentsMargins(0, 0, 0, 0)
        self.tts_reference_row.setLayout(reference_layout)
        form.addRow("参考音频", self.tts_reference_row)
        form.addRow("参考音频文本", self.tts_prompt)
        lang_row = QHBoxLayout()
        lang_row.setSpacing(10)
        lang_row.addWidget(self.tts_text_lang, 1)
        lang_row.addWidget(QLabel("参考语种"))
        lang_row.addWidget(self.tts_prompt_lang, 1)
        form.addRow("目标语种", lang_row)
        http_row = QHBoxLayout()
        http_row.setSpacing(10)
        http_row.addWidget(self.tts_model, 1)
        http_row.addWidget(QLabel("HTTP 声线"))
        http_row.addWidget(self.tts_voice, 1)
        form.addRow("HTTP 模型", http_row)
        preview_row = QHBoxLayout()
        preview_row.addWidget(_button("试听一句", self._preview_speech))
        self.tts_status_label = QLabel()
        self.tts_status_label.setTextFormat(Qt.PlainText)
        self.tts_status_label.setWordWrap(True)
        preview_row.addWidget(self.tts_status_label, 1)
        form.addRow(preview_row)
        self.tts_backend.currentIndexChanged.connect(self._tts_fields)

        microphone = QGroupBox("语音输入（按住说话 · 离线耳朵）")
        mic_form = QFormLayout(microphone)
        self.asr_enabled = QCheckBox("启用按住说话")
        self.asr_managed_python = QLineEdit(placeholderText="留空复用「语音发声」中的托管 Python")
        self.asr_model_dir = QLineEdit(placeholderText="选择本地已下载的 SenseVoiceSmall 目录")
        self.asr_language = QComboBox()
        for label, code in _ASR_LANGUAGES:
            self.asr_language.addItem(label, code)
        self.asr_input_device = QComboBox()
        self.refresh_input_devices = _button("刷新设备", self._refresh_input_devices)
        device_row = QHBoxLayout()
        device_row.addWidget(self.asr_input_device, 1)
        device_row.addWidget(self.refresh_input_devices)
        self.asr_auto_send = QCheckBox("转写后自动发送")
        self.asr_ptt_hotkey = QLineEdit(placeholderText="例如 F8 或 Ctrl+Alt+Space（留空关闭全局热键）")
        self.asr_hotkey_status = QLabel(textFormat=Qt.PlainText, wordWrap=True)
        self.asr_status_label = QLabel(textFormat=Qt.PlainText, wordWrap=True)
        mic_toggles = QHBoxLayout()
        mic_toggles.setSpacing(16)
        mic_toggles.addWidget(self.asr_enabled)
        mic_toggles.addWidget(self.asr_auto_send)
        mic_toggles.addStretch(1)
        mic_form.addRow(mic_toggles)
        mic_form.addRow("托管 Python", _line_with_picker(self.asr_managed_python,
                                                        lambda: self._pick_python(self.asr_managed_python)))
        mic_form.addRow("SenseVoice 模型目录", _line_with_picker(self.asr_model_dir,
                                                                lambda: self._pick_managed_directory(self.asr_model_dir)))
        mic_form.addRow("识别语种", self.asr_language)
        mic_form.addRow("麦克风设备", device_row)
        mic_form.addRow("全局按住说话键", self.asr_ptt_hotkey)
        mic_form.addRow("热键状态", self.asr_hotkey_status)
        mic_form.addRow("当前状态", self.asr_status_label)

        conversation = QGroupBox("对话模型")
        form = QFormLayout(conversation)
        self.chat_backend = QComboBox()
        self.chat_backend.addItem("本地 Ollama / OpenAI 兼容 HTTP", "local_openai_http")
        self.chat_backend.addItem("内置 BrainProvider", "brain_provider")
        self.local_endpoint = QLineEdit()
        self.local_model = QComboBox()
        self.local_model.setEditable(True)
        self.local_model.setInsertPolicy(QComboBox.NoInsert)
        self.local_light_model = QComboBox(editable=True, insertPolicy=QComboBox.NoInsert)
        self.local_light_model.lineEdit().setPlaceholderText("留空时无法切换游戏轻量档")
        self.local_vision_model = QComboBox()
        self.local_vision_model.setEditable(True)
        self.local_vision_model.setInsertPolicy(QComboBox.NoInsert)
        self.local_vision_model.lineEdit().setPlaceholderText("留空则复用上方对话模型（如 gemma4:26b）")
        self.local_chat_keep_alive = QComboBox()
        self.local_chat_keep_alive.setEditable(True)
        self.local_chat_keep_alive.setInsertPolicy(QComboBox.NoInsert)
        for label, value in (
            ("立即释放 (0)", "0"), ("2 分钟", "2m"), ("3 分钟", "3m"),
            ("5 分钟", "5m"), ("10 分钟", "10m"), ("默认不指定", ""),
        ):
            self.local_chat_keep_alive.addItem(label, value)
        self.local_chat_keep_alive.setToolTip("本机 Ollama 的模型驻留时间，例如 3m。留空使用服务默认值。")
        self.refresh_local_models = _button("刷新本地模型", self._refresh_local_models)
        local_model_row = QHBoxLayout()
        local_model_row.addWidget(self.local_model, 1)
        local_model_row.addWidget(self.refresh_local_models)
        self.provider_model = QComboBox()
        self.configure_cloud_provider_button = _button("配置云端模型与 API Key…", self._open_cloud_provider_dialog)
        self.configure_cloud_provider_button.setObjectName("CompanionCloudProviderSetupButton")
        self.configure_cloud_provider_button.setToolTip(
            "可视化配置 DeepSeek / OpenAI / Gemini / 通义千问的 API Key 与连接测试；"
            "密钥安全保存在 Windows 凭据管理器，无需手改 JSON 或环境变量。"
        )
        provider_row = QHBoxLayout()
        provider_row.addWidget(self.provider_model, 1)
        provider_row.addWidget(self.configure_cloud_provider_button)
        self.provider_config_status = QLabel()
        self.provider_config_status.setTextFormat(Qt.PlainText)
        self.provider_config_status.setWordWrap(True)
        self.provider_config_status.setStyleSheet("color: #9cb0c9;")
        self.blueprint_draft_dir = QLineEdit()
        self.blueprint_draft_dir.setPlaceholderText("留空则自动保存到当前项目的 blueprints/ 目录")
        self.blueprint_draft_dir.setToolTip(
            "设置「✨ 编蓝图」默认保存的新蓝图目录；留空时跟随当前打开的项目。"
            "批准保存前仍可随时在卡片上点「修改保存位置…」单独调整。"
        )
        self.auto_warmup_on_start = QCheckBox("打开 Home 时自动预热陪伴模型")
        self.local_chat_disable_thinking = QCheckBox("关闭模型深度思考（聊天提速，适配 gemma4 / qwen3）")
        self.local_chat_disable_thinking.setToolTip("适用于本机 Ollama 原生接口。")
        self.chat_backend.currentIndexChanged.connect(self._provider_fields)
        form.addRow("对话后端", self.chat_backend)
        form.addRow("本地端点", self.local_endpoint)
        form.addRow("日常高智档本机模型", local_model_row)
        form.addRow("游戏轻量档本机模型", self.local_light_model)
        form.addRow("本地视觉模型", self.local_vision_model)
        form.addRow("本地显存驻留", self.local_chat_keep_alive)
        form.addRow("已配置模型", provider_row)
        form.addRow("当前模型状态", self.provider_config_status)
        form.addRow("蓝图默认保存目录", _line_with_picker(
            self.blueprint_draft_dir, lambda: self._pick_managed_directory(self.blueprint_draft_dir),
        ))
        form.addRow(self.local_chat_disable_thinking)
        form.addRow(self.auto_warmup_on_start)

        checkin = QGroupBox("陪画主动搭话")
        checkin_form = QFormLayout(checkin)
        self.proactive_checkin_enabled = QCheckBox("启用主动搭话（仅本机模型）")
        self.proactive_checkin_interval = QSpinBox()
        self.proactive_checkin_interval.setRange(5, 180)
        self.proactive_checkin_interval.setSuffix(" 分钟")
        self.proactive_checkin_watch_window = QCheckBox("搭话时顺便看绑定窗口")
        checkin_form.addRow(self.proactive_checkin_enabled)
        checkin_form.addRow("对话空闲间隔", self.proactive_checkin_interval)
        checkin_form.addRow(self.proactive_checkin_watch_window)
        self.provider_model.currentIndexChanged.connect(self._provider_fields)

        vts_group = QGroupBox("VTube Studio")
        form = QFormLayout(vts_group)
        self.vts_enabled = QCheckBox("启用本机 VTube Studio 桥")
        self.vts_url = QLineEdit()
        self.vts_lip_sync = QCheckBox("同步语音口型")
        self.vts_autonomous_motion = QCheckBox("启用自主活体动作（眨眼、扫视、呼吸与说话点头）")
        self.vts_cursor_gaze = QCheckBox("视线轻跟鼠标光标")
        vts_motion_row = QHBoxLayout()
        vts_motion_row.setSpacing(16)
        vts_motion_row.addWidget(self.vts_lip_sync)
        vts_motion_row.addWidget(self.vts_cursor_gaze)
        vts_motion_row.addStretch(1)
        form.addRow(self.vts_enabled)
        form.addRow("本机地址", self.vts_url)
        form.addRow(vts_motion_row)
        form.addRow(self.vts_autonomous_motion)
        presets = QHBoxLayout()
        self.vts_motion_buttons = {}
        for key in VTS_MOTION_PRESETS:
            button = _button(_MOTION_LABELS[key], lambda checked=False, preset=key: self._set_motion_preset(preset))
            button.setCheckable(True)
            button.setProperty("companionMotionPreset", True)
            self.vts_motion_buttons[key] = button
            presets.addWidget(button)
        presets.addStretch(1)
        self.vts_motion_mode = QLabel()
        presets.addWidget(self.vts_motion_mode)
        form.addRow("活体预设", presets)
        self.vts_motion_amplitude = QSlider(Qt.Horizontal)
        self.vts_motion_frequency = QSlider(Qt.Horizontal)
        self.vts_motion_amplitude.setRange(30, 200)
        self.vts_motion_frequency.setRange(50, 200)
        self.vts_motion_amplitude_value = QLabel()
        self.vts_motion_frequency_value = QLabel()
        for label, slider, value in (
            ("动作幅度", self.vts_motion_amplitude, self.vts_motion_amplitude_value),
            ("动作频率", self.vts_motion_frequency, self.vts_motion_frequency_value),
        ):
            row = QHBoxLayout()
            row.addWidget(slider, 1)
            row.addWidget(value)
            form.addRow(label, row)
            slider.valueChanged.connect(lambda _, control=slider: self._preview_motion(control))
            slider.sliderReleased.connect(self._apply_live_settings)
        controls = QHBoxLayout()
        controls.addWidget(_button("连接 VTS", self._connect_vts))
        controls.addWidget(_button("断开", self._disconnect_vts))
        controls.addWidget(_button("刷新表情与热键", self._refresh_vts))
        form.addRow(controls)
        self.vts_details = QLabel()
        self.vts_details.setTextFormat(Qt.PlainText)
        self.vts_details.setWordWrap(True)
        form.addRow("连接状态", self.vts_details)
        self.hotkey_combos = {}
        emotion_grid = QGridLayout()
        emotion_grid.setContentsMargins(0, 4, 0, 0)
        emotion_grid.setHorizontalSpacing(12)
        emotion_grid.setVerticalSpacing(6)
        emotion_grid.setColumnStretch(1, 1)
        emotion_grid.setColumnStretch(3, 1)
        for index, emotion in enumerate(EMOTIONS):
            combo = QComboBox()
            combo.setEditable(True)
            combo.setInsertPolicy(QComboBox.NoInsert)
            self.hotkey_combos[emotion] = combo
            row_idx, col_pair = divmod(index, 2)
            emotion_grid.addWidget(QLabel(_EMOTION_LABELS[emotion]), row_idx, col_pair * 2)
            emotion_grid.addWidget(combo, row_idx, col_pair * 2 + 1)
        form.addRow("情绪表情", emotion_grid)

        spout = QGroupBox("Spout2 透明桌宠")
        spout_form = QFormLayout(spout)
        self.vts_spout_enabled = QCheckBox("在桌宠中显示 VTS 透明人物（Spout2）")
        self.vts_spout_sender = QComboBox()
        self.vts_spout_sender.setEditable(True)
        self.vts_spout_sender.setInsertPolicy(QComboBox.NoInsert)
        self.vts_spout_sender.addItem("自动识别 VTubeStudioSpout", "")
        self.vts_spout_height = QSpinBox()
        self.vts_spout_height.setRange(160, 960)
        self.vts_spout_height.setSuffix(" px")
        self.spout_status = QLabel("未启用")
        self.spout_status.setWordWrap(True)
        self.spout_status.setTextFormat(Qt.PlainText)
        self.spout_sources_status = QLabel()
        self.spout_sources_status.setWordWrap(True)
        self.spout_sources_status.setTextFormat(Qt.PlainText)
        hint = QLabel("在 VTS 中将 ColorPicker 背景设为透明黑色并开启「采集时透明」，"
                      "在设置 → 相机打开「激活 Spout2」。VTS 可放在后台，请保持窗口未最小化。")
        hint.setWordWrap(True)
        sources = QHBoxLayout()
        sources.addWidget(self.vts_spout_sender, 1)
        sources.addWidget(_button("刷新 Spout 源", self._refresh_spout_senders))
        spout_form.addRow(self.vts_spout_enabled)
        spout_form.addRow("发送端", sources)
        spout_form.addRow("VTS 桌宠高度", self.vts_spout_height)
        spout_form.addRow("Spout 状态", self.spout_status)
        spout_form.addRow(self.spout_sources_status)
        spout_form.addRow(hint)

        avatar = QGroupBox("桌宠立绘")
        form = QFormLayout(avatar)
        self.avatar_directory = QLineEdit()
        self.bubble_enabled = QCheckBox("显示桌宠气泡")
        hint = QLabel("PNG 文件名使用 idle / talking / happy / working / alert / thinking。")
        hint.setWordWrap(True)
        form.addRow("立绘目录", _line_with_picker(self.avatar_directory, self._pick_avatar))
        form.addRow(hint)
        form.addRow(self.bubble_enabled)

        def subpage(*widgets):
            container = QWidget()
            layout = QVBoxLayout(container)
            layout.setContentsMargins(12, 8, 12, 12)
            layout.setSpacing(10)
            for widget in widgets:
                layout.addWidget(widget)
            layout.addStretch(1)
            return _scroll(container)

        nav = QFrame()
        nav.setObjectName("CompanionSettingsNav")
        nav_row = QHBoxLayout(nav)
        nav_row.setContentsMargins(12, 8, 12, 8)
        nav_row.setSpacing(6)
        self._settings_nav_group = QButtonGroup(page)
        self._settings_nav_group.setExclusive(True)
        self.settings_nav_buttons = {}
        self.settings_stack = QStackedWidget()
        sections = (
            ("tts", "语音发声", subpage(speech)),
            ("asr", "语音输入", subpage(microphone)),
            ("chat", "对话模型", subpage(conversation, checkin)),
            ("vts", "VTube Studio", subpage(vts_group)),
            ("pet", "桌宠与 Spout2", subpage(spout, avatar)),
        )
        for index, (key, title, section_widget) in enumerate(sections):
            button = QPushButton(title)
            button.setCheckable(True)
            button.setProperty("settingsNav", True)
            button.clicked.connect(lambda _checked=False, target=index: self.settings_stack.setCurrentIndex(target))
            self._settings_nav_group.addButton(button, index)
            self.settings_nav_buttons[key] = button
            nav_row.addWidget(button)
            self.settings_stack.addWidget(section_widget)
        nav_row.addStretch(1)
        self.settings_nav_buttons["tts"].setChecked(True)
        page_layout.addWidget(nav)
        page_layout.addWidget(self.settings_stack, 1)

        footer = QFrame()
        footer.setStyleSheet("QFrame { background: #121823; border-top: 1px solid #243146; }")
        footer_row = QHBoxLayout(footer)
        footer_row.setContentsMargins(12, 8, 12, 8)
        self.settings_status = QLabel()
        self.settings_status.setTextFormat(Qt.PlainText)
        self.settings_status.setWordWrap(True)
        footer_row.addWidget(self.settings_status, 1)
        apply = _button("保存并生效", self._apply_settings)
        apply.setProperty("companionPrimary", True)
        footer_row.addWidget(apply, 0, Qt.AlignRight)
        page_layout.addWidget(footer)
        return page

    def select_settings_section(self, key: str):
        button = self.settings_nav_buttons[key]
        button.setChecked(True)
        self.settings_stack.setCurrentIndex(self._settings_nav_group.id(button))

    def _tab_changed(self, index):
        if index == 1 and not self._persona_loaded:
            self._load_persona()
            self._refresh_memory_entries()
            self._persona_loaded = True
        elif index == 2:
            if not self._provider_options_loaded:
                self._load_models()
            self._refresh_input_devices()

    def _load_persona(self):
        snapshot = self.service.personas.snapshot()
        record = next((row for row in snapshot.profiles if row["persona_id"] == DEFAULT_PERSONA_ID), None)
        self._persona_revision = (snapshot.repository_revision, int(record["revision"]) if record else 0)
        profile = record if record and record["status"] == "active" else self.service.persona_profile()
        self._persona_original = profile
        style = profile["interaction_style"]
        self.persona_name.setText(profile["display_name"])
        self.persona_address.setText(str(style.get("user_address") or style.get("address_user_as") or ""))
        self.persona_traits.setText("，".join(profile["traits"]))
        self.persona_tone.setText(str(style.get("tone") or ""))
        self.persona_summary.setPlainText(profile["summary"])

    def _save_persona(self, *, reset):
        revision, record_revision = self._persona_revision
        identity = dict(persona_id=DEFAULT_PERSONA_ID, provenance=_PERSONA_PROVENANCE,
                        expected_repository_revision=revision, expected_profile_revision=record_revision)
        try:
            if reset:
                self.service.personas.reset_to_default(**identity)
            else:
                profile = self._persona_original
                style = dict(profile["interaction_style"])
                style.pop("address_user_as", None)
                style.update(user_address=self.persona_address.text().strip(), tone=self.persona_tone.text().strip())
                self.service.personas.put_profile(
                    **identity, display_name=self.persona_name.text().strip(), summary=self.persona_summary.toPlainText().strip(),
                    traits=[part.strip() for part in re.split("[,，]", self.persona_traits.text()) if part.strip()],
                    interaction_style=style, values=list(profile["values"]),
                    privacy_class=profile.get("privacy_class", "internal"),
                    retention_policy=profile.get("retention_policy", "long_term"),
                )
        except (ValueError, OSError, RuntimeError) as exc:
            self.persona_status.setText(str(exc))
            return
        self._load_persona()
        self.persona_status.setText("已恢复默认人设" if reset else "人设已保存")

    def _save_memory(self):
        try:
            self.service.partner_memory.write_text(self.memory_text.toPlainText())
        except (OSError, ValueError) as exc:
            self.persona_status.setText(str(exc))
        else:
            self.memory_text.document().setModified(False)
            self._refresh_memory_entries()
            self.persona_status.setText("记忆已保存")

    def _sync_memory_actions(self):
        self.review_notes.setEnabled(not self.memory_text.document().isModified())
        enabled = self.memory_entries.currentItem() is not None and not self.memory_text.document().isModified()
        self.memory_edit_entry.setEnabled(enabled)
        self.memory_delete_entry.setEnabled(enabled)

    def _refresh_memory_entries(self):
        if self.memory_text.document().isModified():
            self.persona_status.setText("请先保存正在编辑的 Markdown，再刷新条目。")
            return
        try:
            text, entries = self.service.partner_memory.read_entries()
        except (OSError, ValueError) as exc:
            self.persona_status.setText(str(exc))
            return
        self.memory_text.setPlainText(text)
        self.memory_entries.clear()
        for entry in entries:
            label = entry.text.splitlines()[0]
            item = QListWidgetItem(f"{entry.section} · {label}" if entry.section else label)
            item.setToolTip(entry.text)
            item.setData(Qt.UserRole, entry)
            self.memory_entries.addItem(item)
        self._sync_memory_actions()

    def _review_memory(self):
        store = self.service.partner_memory
        try:
            drafts = store.review_drafts()
            if not drafts:
                self.persona_status.setText("未发现明显重复、冲突或已标记过时的条目。")
                return
            labels = [f"{entry.line + 1} · {reason} · {entry.section} · {entry.text[:54]}"
                      for reason, entry, other in drafts]
            label, ok = QInputDialog.getItem(self, "整理草稿 · 尚未修改", "选择一条检查", labels, 0, False)
            if not ok:
                return
            reason, entry, other = drafts[labels.index(label)]
            note = f"第 {entry.line + 1} 行 · {entry.section}\n{entry.text}"
            if other:
                note += f"\n\n对照第 {other.line + 1} 行 · {other.section}\n{other.text}"
            choices = ["保留原文", "删除选中条目"] + (["合并到对照条目"] if other else [])
            action, ok = QInputDialog.getItem(self, reason, note, choices, 0, False)
            if not ok or action == choices[0]:
                return
            if action == choices[1]:
                store.update_entry(entry, None)
            else:
                merged, ok = QInputDialog.getMultiLineText(
                    self, "确认合并", "保留在对照条目位置，移除选中条目", other.text)
                if not ok:
                    return
                store.update_entry(other, merged, merge_from=entry)
        except (OSError, ValueError) as exc:
            self.persona_status.setText(str(exc))
            return
        self._refresh_memory_entries()
        self.persona_status.setText("已处理所选记忆草稿。")

    def _update_memory_entry(self, *, delete: bool):
        entry = self.memory_entries.currentItem().data(Qt.UserRole)
        if delete:
            result = QMessageBox.question(self, "删除记忆条目", f"删除选中的记忆条目？\n\n{entry.text}",
                                          QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel)
            if result != QMessageBox.Yes:
                return
            text = None
        else:
            text, accepted = QInputDialog.getMultiLineText(self, "编辑记忆条目", "条目内容", entry.text)
            if not accepted:
                return
        try:
            self.service.partner_memory.update_entry(entry, text)
        except (OSError, ValueError) as exc:
            self.persona_status.setText(str(exc))
        else:
            self._refresh_memory_entries()
            self.persona_status.setText("已删除选中条目" if delete else "已更新选中条目")

    def _open_memory_folder(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.service.partner_memory.path.parent)))

    def _load_settings(self):
        settings = self.service.settings
        for combo, value in (
            (self.tts_backend, settings.tts_backend),
            (self.tts_managed_device, settings.tts_managed_device),
            (self.chat_backend, settings.chat_backend),
        ):
            combo.setCurrentIndex(combo.findData(value))
        for widget, value in (
            (self.tts_endpoint, settings.tts_endpoint), (self.tts_reference, settings.tts_ref_audio_path),
            (self.tts_prompt, settings.tts_prompt_text), (self.tts_model, settings.tts_model),
            (self.tts_voice, settings.tts_voice), (self.local_endpoint, settings.local_chat_endpoint),
            (self.tts_managed_python, settings.tts_managed_python),
            (self.tts_managed_repo_dir, settings.tts_managed_repo_dir),
            (self.tts_managed_model_dir, settings.tts_managed_model_dir), (self.vts_url, settings.vts_ws_url),
            (self.avatar_directory, settings.avatar_pack_dir),
            (self.blueprint_draft_dir, settings.blueprint_draft_dir),
            (self.asr_managed_python, settings.asr_managed_python), (self.asr_model_dir, settings.asr_model_dir),
            (self.asr_ptt_hotkey, settings.asr_ptt_hotkey),
        ):
            widget.setText(value)
        _set_combo_value(self.tts_text_lang, settings.tts_text_lang)
        _set_combo_value(self.tts_prompt_lang, settings.tts_prompt_lang)
        self.local_model.setEditText(settings.local_chat_model)
        self.local_light_model.setEditText(settings.local_chat_light_model)
        self.local_vision_model.setEditText(settings.local_vision_model)
        _set_combo_value(self.local_chat_keep_alive, settings.local_chat_keep_alive)
        self.auto_warmup_on_start.setChecked(settings.auto_warmup_on_start)
        self.local_chat_disable_thinking.setChecked(settings.local_chat_disable_thinking)
        self.proactive_checkin_enabled.setChecked(settings.proactive_checkin_enabled)
        self.proactive_checkin_interval.setValue(settings.proactive_checkin_interval_min)
        self.proactive_checkin_watch_window.setChecked(settings.proactive_checkin_watch_window)
        self._refresh_voice_presets()
        self.asr_language.setCurrentIndex(self.asr_language.findData(settings.asr_language))
        if self.asr_language.currentIndex() < 0:
            self.asr_language.addItem(settings.asr_language, settings.asr_language)
            self.asr_language.setCurrentIndex(self.asr_language.count() - 1)
        self._populate_input_devices([], settings.asr_input_device)
        for checkbox, checked in (
            (self.tts_enabled, settings.tts_enabled), (self.run_narration, settings.proactive_run_narration),
            (self.vts_enabled, settings.vts_enabled), (self.vts_lip_sync, settings.vts_lip_sync_enabled),
            (self.vts_autonomous_motion, settings.vts_autonomous_motion_enabled),
            (self.vts_cursor_gaze, settings.vts_cursor_gaze_enabled),
            (self.vts_spout_enabled, settings.vts_spout_enabled),
            (self.bubble_enabled, settings.bubble_enabled),
            (self.asr_enabled, settings.asr_enabled), (self.asr_auto_send, settings.asr_auto_send),
        ):
            checkbox.setChecked(checked)
        for emotion, combo in self.hotkey_combos.items():
            combo.setEditText(settings.vts_emotion_hotkeys.get(emotion, ""))
        _set_combo_value(self.vts_spout_sender, settings.vts_spout_sender_name)
        self.vts_spout_height.setValue(settings.vts_spout_height)
        self.sync_settings()

    def set_focus_mode(self, enabled):
        self._apply_live_settings(focus_mode=enabled)
        self.focus_mode.setChecked(self.service.settings.focus_mode)
        if self.service.settings.focus_mode and self._chat_checkin:
            self.service.cancel_chat()

    def set_music_companion(self, enabled):
        self._apply_live_settings(music_companion_enabled=bool(enabled))
        self.music_companion.setChecked(self.service.settings.music_companion_enabled)

    def session_cloud_consent_active(self, *, attach_bound_window: bool = False) -> bool:
        return (
            self.service.chat_requires_cloud_consent()
            and self.cloud_session_consent.isChecked()
            and not attach_bound_window
            and not self.service.usage_snapshot().budget_exceeded
        )

    def sync_settings(self):
        settings = self.service.settings
        self.focus_mode.setChecked(settings.focus_mode)
        self.music_companion.setChecked(settings.music_companion_enabled)
        self.pet_button.setText("隐藏底边桌宠" if settings.pet_enabled else "显示底边桌宠")
        self.click_through_button.setText("解除穿透" if settings.pet_click_through else "鼠标穿透")
        needs_cloud = self.service.chat_requires_cloud_consent()
        cloud_identity = (settings.chat_backend, settings.chat_provider_id, settings.chat_model_id)
        if not needs_cloud or (self._last_cloud_identity is not None and self._last_cloud_identity != cloud_identity):
            self.cloud_session_consent.setChecked(False)
        self._last_cloud_identity = cloud_identity
        self.cloud_consent.setChecked(False)
        self.cloud_consent.setVisible(needs_cloud)
        self.cloud_session_consent.setVisible(needs_cloud)
        self._provider_fields()
        self._tts_fields()
        if not settings.asr_enabled:
            self.cancel_push_to_talk()
        self._sync_ptt_controls()
        self._render_asr_status(self.service.snapshot())
        self._sync_chat_profiles()
        self._sync_voice_motion_controls()
        self._render_usage_and_vision(self.service.snapshot())

    def _sync_voice_motion_controls(self):
        settings = self.service.settings
        for control, value in (
            (self.tts_speed, settings.tts_speed),
            (self.tts_sentence_pause, settings.tts_sentence_pause_ms),
            (self.vts_motion_amplitude, round(settings.vts_motion_amplitude * 100)),
            (self.vts_motion_frequency, round(settings.vts_motion_frequency * 100)),
        ):
            with QSignalBlocker(control):
                control.setValue(value)
        for key, button in self.vts_motion_buttons.items():
            button.setChecked(key == settings.vts_motion_preset)
        self.vts_motion_mode.setText(_MOTION_LABELS[settings.vts_motion_preset])
        self.vts_motion_amplitude_value.setText(f"{settings.vts_motion_amplitude:.2f} ×")
        self.vts_motion_frequency_value.setText(f"{settings.vts_motion_frequency:.2f} ×")

    def _apply_live_settings(self, *, save=True, **changes):
        if self.settings_busy:
            return
        try:
            self.service.apply_settings(replace(self.service.settings, **changes), save=save)
        except (OSError, ValueError, RuntimeError) as exc:
            self.settings_status.setText(str(exc))
        self._sync_voice_motion_controls()

    def _set_motion_preset(self, preset):
        self._apply_live_settings(vts_motion_preset=preset)

    def _preview_motion(self, slider):
        self._apply_live_settings(
            save=not slider.isSliderDown(), vts_motion_preset="custom",
            vts_motion_amplitude=self.vts_motion_amplitude.value() / 100,
            vts_motion_frequency=self.vts_motion_frequency.value() / 100,
        )

    def populate_motion_preset_menu(self, menu):
        for key in VTS_MOTION_PRESETS:
            action = menu.addAction(_MOTION_LABELS[key])
            action.setCheckable(True)
            action.setChecked(self.service.settings.vts_motion_preset == key)
            action.setEnabled(not self.settings_busy)
            action.triggered.connect(lambda checked=False, preset=key: self._set_motion_preset(preset))

    def _chat_profile_choices(self):
        settings = self.service.settings
        local = settings.chat_backend == "local_openai_http"
        light = bool(settings.local_chat_light_model.strip())
        current = settings.local_chat_profile if light else "primary"
        return [
            (key, label, key == current and local, local and not self.settings_busy and (key == "primary" or light))
            for key, label in _CHAT_PROFILES
        ]

    def _sync_chat_profiles(self):
        choices = self._chat_profile_choices()
        with QSignalBlocker(self.local_chat_profile):
            for index, (_, label, checked, enabled) in enumerate(choices):
                self.local_chat_profile.model().item(index).setEnabled(enabled)
                if checked:
                    self.local_chat_profile.setCurrentIndex(index)
            self.local_chat_profile.setEnabled(choices[0][3])
            self.local_chat_profile.setToolTip(
                f"当前本机模型：{self.service.settings.active_local_chat_model()}" if choices[1][3]
                else "请在「模型与服务」配置本机对话与游戏轻量档模型。"
            )

    def populate_chat_profile_menu(self, menu):
        menu.clear()
        for key, label, checked, enabled in self._chat_profile_choices():
            if key == "light" and not self.service.settings.local_chat_light_model.strip():
                label += "（未配置）"
            action = menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(checked)
            action.setEnabled(enabled)
            action.triggered.connect(lambda _=False, profile=key: self.switch_local_chat_profile(profile))

    def switch_local_chat_profile(self, profile):
        if self.settings_busy:
            return
        try:
            self.service.set_local_chat_profile(profile)
        except (OSError, RuntimeError, ValueError) as exc:
            self.chat_status.setText(str(exc))
        self._sync_chat_profiles()

    def _populate_input_devices(self, names, selected):
        self.asr_input_device.clear()
        self.asr_input_device.addItem("系统默认麦克风", "")
        for name in names:
            self.asr_input_device.addItem(name, name)
        if selected and selected not in names:
            self.asr_input_device.addItem(selected, selected)
        self.asr_input_device.setCurrentIndex(self.asr_input_device.findData(selected))

    def _refresh_input_devices(self):
        self._populate_input_devices(available_input_devices(), self.asr_input_device.currentData())

    def _tts_fields(self):
        backend = self.tts_backend.currentData()
        managed = backend in {"managed_gpt_sovits", "managed_cosyvoice"}
        clone = managed or backend == "gpt_sovits_http"
        self.tts_endpoint.setEnabled(backend in {"gpt_sovits_http", "http_wav"})
        for row in self.tts_managed_rows:
            row.setEnabled(managed)
        self.tts_managed_model_dir.setPlaceholderText(
            "选择已下载的 CosyVoice 3 模型目录" if backend == "managed_cosyvoice" else "留空使用仓库的 pretrained_models"
        )
        for widget in (self.voice_preset_row, self.tts_reference_row, self.tts_prompt,
                       self.tts_text_lang, self.tts_prompt_lang):
            widget.setEnabled(clone)
        for widget in (self.tts_model, self.tts_voice):
            widget.setEnabled(backend == "http_wav")

    def _provider_fields(self):
        local = self.chat_backend.currentData() == "local_openai_http"
        self.local_endpoint.setEnabled(local)
        self.local_model.setEnabled(local)
        self.local_light_model.setEnabled(local)
        self.local_vision_model.setEnabled(local)
        self.local_chat_keep_alive.setEnabled(local)
        self.refresh_local_models.setEnabled(local and not self._local_models_loading)
        self.provider_model.setEnabled(not local)
        self.configure_cloud_provider_button.setEnabled(not self.settings_busy)
        self.provider_config_status.setText(self.service.model_configuration_summary())
        self.local_chat_disable_thinking.setEnabled(local)
        self.proactive_checkin_watch_window.setEnabled(local or self.service.is_local_chat_provider(
            *(self.provider_model.currentData() or ("", "")),
        ))

    def _refresh_local_models(self):
        endpoint = self.local_endpoint.text().strip()
        if self._local_models_reader.request(lambda: (endpoint, list_local_chat_models(endpoint))):
            self._local_models_loading = True
            self._provider_fields()
            self.settings_status.setText("正在读取本地模型列表…")

    def _local_models_ready(self, result):
        self._local_models_loading = False
        self._provider_fields()
        endpoint, models = result
        if endpoint != self.local_endpoint.text().strip():
            self.settings_status.setText("本地端点已变更，请刷新模型列表。")
            return
        for combo in (self.local_model, self.local_light_model, self.local_vision_model):
            current = combo.currentText()
            combo.clear()
            combo.addItems(models)
            combo.setCurrentIndex(combo.findText(current))
            combo.setEditText(current)
        self.settings_status.setText(f"已读取 {len(models)} 个本地模型。" if models else "此端点没有已安装的模型。")

    def _local_models_failed(self, error):
        self._local_models_loading = False
        self._provider_fields()
        self.settings_status.setText(f"本地模型列表读取失败（{error}）")

    def _load_models(self):
        settings = self.service.settings
        host = self.service.provider_host()
        self.provider_model.clear()
        self.provider_model.addItem("选择模型", ("", ""))
        current = (settings.chat_provider_id, settings.chat_model_id)
        for row in host.diagnostics()["registered_identities"]:
            identity = (row["provider_id"], row["model_id"])
            config = host.provider_configuration(*identity)
            if not config["requires_key"]:
                tag = "本地"
            elif config["credential_saved"]:
                tag = "已配 Key"
            elif config["environment_configured"]:
                tag = "环境变量"
            else:
                tag = "未配 Key"
            label = f"{identity[0]} / {identity[1]} · {tag}"
            self.provider_model.addItem(label, identity)
        if all(current) and _find_combo_data(self.provider_model, current) < 0:
            self.provider_model.addItem(" / ".join(current), current)
        self.provider_model.setCurrentIndex(max(0, _find_combo_data(self.provider_model, current)))
        self.provider_config_status.setText(self.service.model_configuration_summary())
        self._provider_options_loaded = True

    def _open_cloud_provider_dialog(self):
        from automation_studio.ui_qt.widgets.brain_provider_dialog import BrainProviderDialog

        host = self.service.provider_host()
        current = self.provider_model.currentData()
        if not (isinstance(current, tuple) and all(current)):
            current = (self.service.settings.chat_provider_id, self.service.settings.chat_model_id)
        if not all(current):
            current = None
        dialog = BrainProviderDialog(host, identity=current, parent=self)
        accepted = dialog.exec() == dialog.DialogCode.Accepted
        selected = dialog.identity() if accepted else None
        dialog.deleteLater()
        self._load_models()
        if selected and all(selected):
            backend_idx = self.chat_backend.findData("brain_provider")
            if backend_idx >= 0:
                self.chat_backend.setCurrentIndex(backend_idx)
            model_idx = _find_combo_data(self.provider_model, selected)
            if model_idx >= 0:
                self.provider_model.setCurrentIndex(model_idx)
            self._provider_fields()
            self._apply_settings()
        else:
            self._provider_fields()

    def _send_chat(self):
        text = self.chat_input.text().strip()
        attach = bool(text) and self.include_bound_window.isChecked()
        consent = self.cloud_consent.isChecked() or self.session_cloud_consent_active(attach_bound_window=attach)
        if self.submit_chat(text, cloud_consent=consent, attach_bound_window=attach):
            self.chat_input.clear()
        if text and self.service.chat_requires_cloud_consent():
            self.include_bound_window.setChecked(False)
        self.cloud_consent.setChecked(False)

    def submit_chat(self, text: str, *, cloud_consent: bool, attach_bound_window: bool = False) -> bool:
        if not text.strip() or self.chat_busy or self.ptt_busy or self.draft_busy:
            return False
        if self.service.chat_requires_cloud_consent() and not cloud_consent:
            if attach_bound_window and self.cloud_session_consent.isChecked():
                self._show_chat_error("本次勾选了「陪看绑定窗口」将发送截图，仍需勾选左侧「同意本次向云端模型发送…」后再发送。")
            else:
                self._show_chat_error("请勾选本次云端对话授权（或开启本会话文字授权）后再发送。")
            return False
        recent = self._recent_run_summary() if self.include_run_summary.isChecked() else ""
        authorized_settings = self.service.settings
        started = self._start_chat(
            lambda: self.service.chat(text, recent_run_summary=recent,
                                      cloud_consent=cloud_consent and self.service.settings is authorized_settings,
                                      attach_bound_window=attach_bound_window, on_progress=self._chat_progress.emit),
            user_text=text,
        )
        if started and self._capability_registry is not None:
            self._suggest_chat_capability(text)
        return started

    def _invalidate_plan(self):
        if self._plan is not None:
            self._dismiss_chat_capability()

    def configure_project_plans(self, state_dir, current_id, review, save):
        self._state_dir, self._project_id = state_dir, current_id
        self._review_task, self._save_task = review, save

    def refresh_agenda(self, path, summary=None):
        if path != self._project_path:
            self._project_path = path
            self.dismiss_task()
            self.agenda_bar.hide()
            self.task_button.setVisible(bool(path))
        self._next_agenda_read = monotonic() + 5
        if path and summary:
            self._agenda_ready((path, summary))

    def poll_agenda(self):
        from automation_studio.project_task_agenda import read_active_project_task_summary

        path = self._project_path
        if path and monotonic() >= self._next_agenda_read:
            self._next_agenda_read = monotonic() + 5
            self._agenda_reader.request(lambda: (path, read_active_project_task_summary(
                self._state_dir, registry=self._capability_registry)))

    def _agenda_ready(self, result):
        from automation_studio.companion_task_awareness import missing_task_step, task_agenda_text

        path, summary = result
        if path != self._project_path:
            return
        self.agenda_bar.setVisible(bool(summary.get("available")))
        if summary.get("available"):
            self.agenda_text.setText(task_agenda_text(summary))
            self._missing_step = missing_task_step(summary)
            self.fill_step.setVisible(bool(self._missing_step))

    def _fill_step(self):
        self.chat_input.setText(self._missing_step)
        self.chat_input.setFocus()

    def dismiss_task(self):
        self.task_card.hide()
        self.task_text.clear()
        self._proposal = None
        self.task_select.setChecked(False)

    def _request_task(self, force):
        from automation_studio.project_task_plan import ProjectTaskPlanService
        from automation_studio.project_task_plan_proposal import ProjectTaskPlanProposalService

        path = self._project_path
        instruction = self.chat_input.text()
        if force and not instruction.strip():
            instruction = self._proposal[1]["draft"]["goal"]["title"]
        consent = self.cloud_consent.isChecked() or self.cloud_session_consent.isChecked()
        settings = self.service.settings

        def draft():
            owner = ProjectTaskPlanProposalService(ProjectTaskPlanService(path), None,
                current_project_id=self._project_id, registry=self._capability_registry)
            return path, owner, self.service.draft_project_plan(instruction, owner,
                cloud_consent=consent and settings is self.service.settings, force_llm=force)

        if self._task_reader.request(draft):
            self.dismiss_task()
            self.cloud_consent.setChecked(False)
            self.draft_busy = True
            self._sync_ptt_controls()
            self.chat_status.setText("正在查询项目计划与草拟步骤…")

    def _task_failed(self, error):
        self.draft_busy = False
        self._sync_ptt_controls()
        if str(error) == "BE2_CLOUD_PROJECTION_NOT_AUTHORIZED":
            error = "请先勾选本次或本会话的云端文字授权，任务计划不会发送画面。"
        self._show_chat_error(f"任务计划未生成 · {error}")

    def _task_ready(self, response):
        from automation_studio.ui_qt.dialogs.task_plan_dialog import COMPLETIONS

        self.draft_busy = False
        self._sync_ptt_controls()
        self.chat_status.clear()
        path, owner, result = response
        if path != self._project_path:
            return
        self._proposal = owner, result
        draft, saved = result["draft"], result["saved"]
        goal = draft["goal"]
        titles = {item["item_id"]: item["title"] for item in draft["items"]}
        count = sum(i["kind"] == "SUBTASK" for i in draft["items"])
        mode = "本地复用" if saved else "待审草稿"
        cost = ("约 " if result.get("estimated") else "") + str(result["tokens"])
        lines = [f"{mode} · {goal['title']} · {count} 步 · {cost} Token · 不会自动执行",
                 goal["description"], "目标判定 · " + COMPLETIONS[goal["completion"]["kind"]]]
        for item in draft["items"]:
            name = titles.get(item["parent_id"], "阶段") + " / " + item["title"]
            deps = "、".join(titles[d] for d in item["dependencies"])
            kind = item["completion"]["kind"]
            line = name + (" · 依赖 " + deps if deps else "") + " · " + COMPLETIONS[kind]
            if binding := item.get("skill_binding"):
                line += f" · 已绑定 {binding['capability_id']}@{binding['revision']}"
            elif kind in {"ACTION_VERIFIED", "ACTION_THEN_SCENE"}:
                line += " · 缺少技能"
            lines.append(line + " " + item["description"])
        if not saved:
            lines.extend([result["explanation"], "风险与不确定项 · " + ("、".join(result["uncertainties"]) or "未提供")])
        self.task_text.setPlainText("\n".join(lines))
        self.task_edit.setText("打开任务计划…" if saved else "在计划编辑器中审阅…")
        self.task_discard.setText("关闭" if saved else "放弃提案")
        self.task_force.setVisible(saved)
        self.task_save.setVisible(not saved)
        self.task_select.setVisible(not saved)
        self.task_card.show()

    def _preview_plan(self):
        from automation_studio.learned_capability_composition import draft_capability_plan

        self._dismiss_chat_capability()
        try:
            self._plan = draft_capability_plan(self.chat_input.text(), self._capability_registry)
        except (OSError, ValueError) as exc:
            self.show_capability_status(str(exc))
            return
        lines = ["本地计划草稿 · 仅预览，送审后仍须人工保存"]
        for n, step in enumerate(self._plan["steps"], 1):
            label = step.get("display_name", step["request"])
            line = f"{n}. {label} × {step['repeat_count']} · {step.get('revision', '')}"
            if step["wait_ms"]:
                line += f" · 间隔 {step['wait_ms']} ms"
            if ports := step.get("typed_inputs"):
                line += " · 可填 " + "、".join(p["port_id"] for p in ports)
            if step["inputs"]:
                line += f" · {step['inputs']}"
            if step["missing"]:
                line += " · 待补 " + "、".join(step["missing"])
            lines.append(line)
        self.capability_details.setText("\n".join(lines))
        self.capability_trial.hide()
        self.capability_live.hide()
        self.plan_review.setVisible(self._plan["ready"])
        self.capability_card.show()

    def _suggest_chat_capability(self, text):
        from automation_studio.ui_qt.widgets.capability_run_confirmation import capability_run_details

        self._dismiss_chat_capability()
        try:
            entry = self._capability_registry.match_approved_chat_trigger(text)
        except (OSError, ValueError) as exc:
            self.show_capability_status(f"能力库暂不可读 · {exc}")
            return
        if entry is not None:
            self._capability_entry = entry
            self.capability_details.setText("已学能力执行确认\n" + capability_run_details(entry))
            self.capability_card.show()

    def _reset_capability_card_buttons(self):
        for button in (self.capability_trial, self.capability_live, self.plan_review, *self._draft_card_buttons):
            button.hide()

    def _dismiss_chat_capability(self):
        self._capability_entry = None
        self._plan = None
        self._draft_proposal = None
        self._reset_capability_card_buttons()
        self.capability_trial.show()
        self.capability_live.show()
        self.capability_card.hide()

    def _effective_draft_target_dir(self) -> Path:
        custom = self.service.settings.blueprint_draft_dir.strip()
        if custom:
            return Path(custom).expanduser().resolve()
        if self._draft_target_dir is not None:
            return Path(self._draft_target_dir()).expanduser().resolve()
        return (self.service.data_dir / "draft_blueprints").resolve()

    def _draft_extra_search_dirs(self) -> tuple[Path, ...]:
        extras: list[Path] = []
        primary = self._effective_draft_target_dir()
        if self._draft_target_dir is not None:
            project_dir = Path(self._draft_target_dir()).expanduser().resolve()
            if project_dir != primary:
                extras.append(project_dir)
        fallback_dir = (self.service.data_dir / "draft_blueprints").resolve()
        if fallback_dir != primary and fallback_dir not in extras:
            extras.append(fallback_dir)
        return tuple(extras)

    def _draft_blueprint_from_chat(self, *, force_llm: bool = False, failure_feedback: str = ""):
        if self._proposal_store is None or self.draft_busy or self.chat_busy or self.ptt_busy:
            return
        instruction = (self.chat_input.text().strip() if not failure_feedback else self._draft_instruction)
        if not instruction:
            instruction = self._draft_instruction.strip()
        if not instruction:
            self._show_chat_error("请先在输入框用一句话描述想让 コヨリ 做的任务。")
            return
        self._draft_instruction = instruction
        target_dir = self._effective_draft_target_dir()
        extra_dirs = self._draft_extra_search_dirs()
        if not force_llm:
            local = self.service.lookup_local_draft(
                instruction, target_dir=target_dir, proposal_store=self._proposal_store,
                capability_registry=self._capability_registry, extra_search_dirs=extra_dirs,
            )
            if local is not None:
                self.cloud_consent.setChecked(False)
                self._draft_blueprint_ready(local)
                return
        attach = self.include_bound_window.isChecked()
        consent = self.cloud_consent.isChecked() or self.session_cloud_consent_active(attach_bound_window=attach)
        if self.service.chat_requires_cloud_consent() and not consent:
            if attach and self.cloud_session_consent.isChecked():
                self._show_chat_error("本次勾选了「陪看绑定窗口」将发送截图，仍需单次勾选左侧「同意本次向云端模型发送…」后再点「✨ 编蓝图」。")
            else:
                self._show_chat_error("本次将调用云端模型草拟标准蓝图提案，请先勾选下方云端授权（单次或本会话保持）后再点「✨ 编蓝图」。")
            return
        authorized_settings = self.service.settings
        started = self._draft_reader.request(
            lambda: self.service.draft_blueprint_proposal(
                instruction,
                target_dir=target_dir,
                proposal_store=self._proposal_store,
                capability_registry=self._capability_registry,
                extra_search_dirs=extra_dirs,
                cloud_consent=consent and self.service.settings is authorized_settings,
                attach_bound_window=attach,
                failure_feedback=failure_feedback,
                force_llm=True,
            )
        )
        if not started:
            return
        self.draft_busy = True
        self._sync_ptt_controls()
        self.chat_status.setText("コヨリ 正在查看自身工具清单并草拟标准蓝图提案…")
        if self.service.chat_requires_cloud_consent():
            self.include_bound_window.setChecked(False)
        self.cloud_consent.setChecked(False)

    def _show_matched_learned_skill(self, entry, *, allow_redraft: bool = False):
        from automation_studio.ui_qt.widgets.capability_run_confirmation import capability_run_details

        self._dismiss_chat_capability()
        self._capability_entry = entry
        self._reset_capability_card_buttons()
        self.capability_details.setText("⚡ 已学会这项技能（本地 0 Token 直跑）\n" + capability_run_details(entry))
        self.capability_trial.show()
        self.capability_live.show()
        self.draft_force_llm.setVisible(allow_redraft and self._proposal_store is not None)
        self.capability_card.show()

    def _show_matched_saved_blueprint(self, saved_match: dict):
        self._dismiss_chat_capability()
        self._saved_draft_path = Path(saved_match["path"])
        self._saved_draft_title = str(saved_match.get("title") or self._saved_draft_path.stem)
        self._saved_draft_has_input = bool(saved_match.get("has_input", False))
        self._reset_capability_card_buttons()
        side_note = "含键鼠输入节点" if self._saved_draft_has_input else "当前层未见键鼠节点（默认干跑）"
        self.saved_trial_button.setText("干跑试跑一次" if self._saved_draft_has_input else "运行测试一次")
        self.capability_details.setText(
            f"📁 已找到本地现成蓝图（0 Token 直接复用）· {self._saved_draft_title}\n"
            f"文件：{self._saved_draft_path}\n"
            f"结构：{saved_match.get('node_count', 0)} 个节点 · {saved_match.get('edge_count', 0)} 条连线 · {side_note}\n"
            "无需再花云端额度重新编图；如需让大模型重编一个新版本，点右侧「仍让大模型重编蓝图」。"
        )
        can_run = self._capability_submit is not None
        self.saved_trial_button.setVisible(can_run)
        self.saved_live_button.setVisible(can_run and self._saved_draft_has_input)
        self.saved_open_studio_button.setVisible(self._open_blueprint_studio is not None)
        self.draft_force_llm.setVisible(self._proposal_store is not None)
        self.capability_card.show()

    def _show_pending_draft_proposal(self, record: dict, *, human_summary: str = "", repaired: bool = False, reused: bool = False):
        self._dismiss_chat_capability()
        self._draft_proposal = dict(record)
        self._reset_capability_card_buttons()
        if not human_summary and isinstance(record.get("blueprint_payload"), dict):
            from automation_studio.blueprint_v2.serializer import parse_blueprint_v2
            try:
                human_summary = summarize_blueprint_for_human(
                    parse_blueprint_v2(record["blueprint_payload"]), instruction=self._draft_instruction,
                )
            except ValueError:
                human_summary = str(record.get("title") or "")
        if reused:
            header = "📝 已找到待审队列中的同类蓝图提案（0 Token 复用）· 尚未保存或执行"
        else:
            repaired_note = "（已自动修复编译问题）" if repaired else ""
            header = f"📝 已草拟标准蓝图提案{repaired_note} · 尚未保存或执行"
        target_line = f"目标文件：{record['blueprint_path']}"
        self.capability_details.setText(f"{header}\n{human_summary}\n{target_line}")
        self.draft_approve_button.show()
        self.draft_retarget_button.show()
        self.draft_diff_button.show()
        self.draft_reject_button.show()
        self.draft_force_llm.setVisible(reused and self._proposal_store is not None)
        self.capability_card.show()

    def _retarget_draft_proposal(self):
        if self._draft_proposal is None or self._proposal_store is None:
            return
        record = self._draft_proposal
        current = str(record.get("blueprint_path") or "")
        chosen, _ = QFileDialog.getSaveFileName(
            self,
            "选择蓝图保存位置（批准后才会写入磁盘）",
            current,
            "Saved Blueprint v2 (*.blueprint_v2.json)",
        )
        if not chosen:
            return
        if record is not self._draft_proposal:
            return
        if not chosen.lower().endswith(".blueprint_v2.json"):
            chosen = chosen.removesuffix(".json") + ".blueprint_v2.json"
        try:
            updated = self._proposal_store.retarget_pending_new_blueprint(
                record["proposal_id"], chosen,
            )
        except (ValueError, OSError) as exc:
            self._show_chat_error(f"保存位置未修改 · {exc}")
            return
        self._show_pending_draft_proposal(updated, reused=False)
        self.show_capability_status(f"已更新目标保存路径 · {updated['blueprint_path']}（尚未写入，点「批准并保存蓝图」生效）")
        if self._proposals_changed is not None:
            self._proposals_changed()

    @Slot(object)
    def _draft_blueprint_ready(self, result: CompanionBlueprintDraftResult):
        self.draft_busy = False
        self._sync_ptt_controls()
        if not result.ok:
            self._show_chat_error(f"蓝图草拟未完成 · {result.error}")
            return
        self.chat_status.clear()
        if result.mode == "matched_learned_skill" and result.matched_entry is not None:
            self._show_matched_learned_skill(result.matched_entry, allow_redraft=True)
            self.show_capability_status("⚡ 已命中已学能力库（0 Token 本地直跑）。")
            return
        if result.mode == "matched_saved_blueprint" and result.matched_saved_blueprint is not None:
            self._show_matched_saved_blueprint(dict(result.matched_saved_blueprint))
            self.show_capability_status("📁 已命中本地已保存蓝图（0 Token 直接复用）。")
            return
        if result.mode == "matched_pending_proposal" and result.proposal is not None:
            self._show_pending_draft_proposal(dict(result.proposal), human_summary=result.human_summary, reused=True)
            self.show_capability_status("📝 已打开待审队列中的同类蓝图提案（0 Token 复用）。")
            return
        if result.mode == "matched_local_plan" and result.local_plan is not None:
            self._dismiss_chat_capability()
            self._plan = result.local_plan
            self._reset_capability_card_buttons()
            self.capability_details.setText(f"⚡ {result.human_summary}\n仅预览，送审后仍须人工保存。")
            self.plan_review.setVisible(bool(result.local_plan.get("ready")))
            self.capability_card.show()
            self.show_capability_status("⚡ 已用本地已学技能组合完成规划（0 Token）。")
            return
        if result.mode == "drafted_proposal" and result.proposal is not None:
            self._show_pending_draft_proposal(dict(result.proposal), human_summary=result.human_summary,
                                              repaired=result.repaired, reused=False)
            self.show_capability_status("提案已进入待审队列：请核对步骤后点击「批准并保存蓝图」，或打开差异查看细节。")
            if self._proposals_changed is not None:
                self._proposals_changed()

    def _inspect_draft_proposal(self):
        if self._draft_proposal is None:
            return
        from automation_studio.ui_qt.widgets.blueprint_patch_review import show_blueprint_patch_diff

        record = self._draft_proposal
        show_blueprint_patch_diff(
            self,
            record,
            apply=lambda: self._draft_proposal is record and self._approve_draft_proposal(),
            reject=lambda: self._draft_proposal is record and self._reject_draft_proposal(),
        )

    def _approve_draft_proposal(self) -> bool:
        if self._draft_proposal is None or self._proposal_store is None:
            return False
        record = self._draft_proposal
        try:
            self._proposal_store.mark_status(
                record["proposal_id"], "applied", note="approved_in_companion",
                reviewed_path=record["blueprint_path"],
            )
        except (ValueError, OSError) as exc:
            self._show_chat_error(f"蓝图未能保存 · {exc}")
            return False
        self._draft_proposal = None
        self._saved_draft_path = Path(record["blueprint_path"])
        self._saved_draft_title = str(record.get("title") or self._saved_draft_path.stem)
        payload = record.get("blueprint_payload") or {}
        nodes = payload.get("nodes") if isinstance(payload, dict) else ()
        self._saved_draft_has_input = any(
            isinstance(node, dict) and str(node.get("spec") or "").startswith(("input.", "controller."))
            for node in (nodes or ())
        )
        self._reset_capability_card_buttons()
        if self._saved_draft_has_input:
            self.saved_trial_button.setText("干跑试跑一次")
            hint = "先干跑检查逻辑；如需真实键鼠试跑，可在蓝图工作台绑定窗口与输入安全策略后执行。"
        else:
            self.saved_trial_button.setText("运行测试一次")
            hint = "此蓝图不含键鼠输入节点，点击「运行测试一次」即可通过唯一 Runner 完整跑通。"
        self.capability_details.setText(
            f"✅ 蓝图已保存：{self._saved_draft_title}\n文件：{self._saved_draft_path}\n{hint}"
        )
        can_run = self._capability_submit is not None
        self.saved_trial_button.setVisible(can_run)
        self.saved_live_button.setVisible(can_run and self._saved_draft_has_input)
        self.saved_open_studio_button.setVisible(self._open_blueprint_studio is not None)
        self.capability_card.show()
        self.show_capability_status(f"已批准并保存蓝图 · {self._saved_draft_path.name}（尚未执行）")
        if self._proposals_changed is not None:
            self._proposals_changed()
        return True

    def _reject_draft_proposal(self) -> bool:
        if self._draft_proposal is None or self._proposal_store is None:
            return False
        record = self._draft_proposal
        try:
            self._proposal_store.mark_status(record["proposal_id"], "rejected", note="rejected_in_companion")
        except (ValueError, OSError) as exc:
            self._show_chat_error(f"未能拒绝提案 · {exc}")
            return False
        self._dismiss_chat_capability()
        self.show_capability_status("已拒绝该蓝图提案，未写入磁盘。")
        if self._proposals_changed is not None:
            self._proposals_changed()
        return True

    def _submit_saved_draft(self, real_input: bool):
        if self._saved_draft_path is None or self._capability_submit is None:
            return
        path = self._saved_draft_path
        if real_input:
            answer = QMessageBox.warning(
                self,
                "受控真实试跑确认",
                f"即将通过唯一 Runner 对新保存的蓝图「{self._saved_draft_title}」执行一次受控真实运行。\n"
                f"文件：{self._saved_draft_path}\n\n"
                "若蓝图包含键鼠节点，Resident 将发送真实输入；随时可用急停热键或手动接管中断。",
                QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            )
            if answer != QMessageBox.StandardButton.Ok or self._saved_draft_path != path:
                return
        mode = "受控真实试跑" if real_input else ("干跑试跑" if self._saved_draft_has_input else "运行测试")
        try:
            result = self._capability_submit(project_path=path, approved_real_input=real_input)
        except (OSError, RuntimeError, ValueError) as exc:
            err = str(exc)
            if "LIVE_EXECUTION_POLICY_REQUIRED" in err:
                err = ("该蓝图尚未绑定「目标窗口与输入安全策略」，暂不能直接真实键鼠运行。"
                       "请先干跑核对逻辑，或点「在蓝图工作台打开」绑定策略后再试。")
            self.show_capability_status(f"{mode}未提交 · {err}")
            return
        if result.get("accepted"):
            run_id = result["run_id"]
            self._tracked_draft_runs[run_id] = {
                "title": self._saved_draft_title,
                "path": self._saved_draft_path,
                "instruction": self._draft_instruction,
                "real_input": real_input,
                "has_input": self._saved_draft_has_input,
            }
            self.show_capability_status(f"{self._saved_draft_title} · 已提交{mode} · {run_id}")
            self.capability_run_submitted.emit(run_id, self._saved_draft_title)
        else:
            reason = str(result.get("reason", ""))
            if "LIVE_EXECUTION_POLICY_REQUIRED" in reason:
                reason = ("该蓝图尚未绑定「目标窗口与输入安全策略」，暂不能直接真实键鼠运行。"
                          "请先干跑核对逻辑，或点「在蓝图工作台打开」绑定策略后再试。")
            self.show_capability_status(f"{mode}未提交 · {reason}")

    def _open_saved_draft_in_studio(self):
        if self._saved_draft_path is not None and self._open_blueprint_studio is not None:
            self._open_blueprint_studio(self._saved_draft_path)

    def on_capability_run_terminal(self, run_id: str, name: str, status_label: str, facts: dict, detail: str):
        tracked = self._tracked_draft_runs.pop(run_id, None)
        if tracked is None:
            return
        self._last_trial_run_id = run_id
        self._saved_draft_path = tracked["path"]
        self._saved_draft_title = str(tracked["title"])
        self._saved_draft_has_input = bool(tracked.get("has_input", self._saved_draft_has_input))
        self._draft_instruction = str(tracked["instruction"] or self._draft_instruction)
        effect_state = str(facts.get("effect_state") or "UNKNOWN")
        cleanup_ok = facts.get("cleanup_complete") is True
        release_ok = facts.get("terminal_input_release_confirmed") is True
        verified_clean = status_label == "运行完成" and effect_state == "VERIFIED" and cleanup_ok and release_ok
        self._reset_capability_card_buttons()
        if verified_clean:
            self._last_trial_failure = ""
            self.capability_details.setText(
                f"🎉 试跑验证通过 · {name}\nRun：{run_id} · 效果：VERIFIED · 清理与释键已确认\n"
                "现在可以打开正式审阅窗口，把这项技能记住到能力库；下次说同样的话将 0 Token 本地直跑！"
            )
            self.remember_skill_button.setVisible(self._review_run_for_library is not None)
            self.saved_open_studio_button.setVisible(self._open_blueprint_studio is not None)
        elif status_label == "运行完成" and not self._saved_draft_has_input and effect_state == "UNVERIFIED":
            self._last_trial_failure = f"终态={status_label}; 效果={effect_state}; 详情={detail}"
            self.capability_details.setText(
                f"✅ 流程已完整跑通 · {name}（无键鼠副作用）\n"
                f"Run：{run_id} · 文件：{self._saved_draft_path}\n"
                "效果证据：UNVERIFIED（本蓝图未声明外部画面验效节点，因此不会自动晋升为已验证技能；"
                "你可以在蓝图工作台打开复用，或补充验效节点后实跑记住）。"
            )
            can_run = self._capability_submit is not None
            self.saved_trial_button.setText("再运行一次")
            self.saved_trial_button.setVisible(can_run)
            self.saved_open_studio_button.setVisible(self._open_blueprint_studio is not None)
            self.repair_draft_button.setVisible(self._proposal_store is not None)
        else:
            self._last_trial_failure = f"终态={status_label}; 效果={effect_state}; 详情={detail}"
            self.capability_details.setText(
                f"📋 试跑结束 · {name}（{status_label}）\nRun：{run_id} · 效果证据：{effect_state}\n"
                f"详情：{detail or '无额外报错'}\n"
                "只有真实效果为 VERIFIED 且确认释键的实跑才可记住到能力库；你可以继续试跑、在工作台调整，或让大模型按报错修正。"
            )
            can_run = self._capability_submit is not None
            self.saved_trial_button.setText("干跑试跑一次" if self._saved_draft_has_input else "运行测试一次")
            self.saved_trial_button.setVisible(can_run)
            self.saved_live_button.setVisible(can_run and self._saved_draft_has_input)
            self.saved_open_studio_button.setVisible(self._open_blueprint_studio is not None)
            self.repair_draft_button.setVisible(self._proposal_store is not None)
        self.capability_card.show()

    def _remember_last_trial_skill(self):
        if self._last_trial_run_id and self._review_run_for_library is not None:
            self._review_run_for_library(self._last_trial_run_id)

    def _repair_draft_from_last_failure(self):
        if self._last_trial_failure:
            self._draft_blueprint_from_chat(force_llm=True, failure_feedback=self._last_trial_failure)

    def show_capability_status(self, text):
        self.capability_status.setText(text)
        self.capability_status.show()

    def _submit_chat_capability(self, real_input):
        from automation_studio.ui_qt.widgets.capability_run_confirmation import confirm_live_capability

        entry = self._capability_entry
        if real_input and not confirm_live_capability(self, entry):
            return
        self._dismiss_chat_capability()
        mode = "真实输入" if real_input else "干跑"
        try:
            path = self._capability_registry.resolve_blueprint_path(entry)
            result = self._capability_submit(project_path=path, approved_real_input=real_input)
        except (OSError, RuntimeError, ValueError) as exc:
            self.show_capability_status(f"{mode}未提交 · {exc}")
            return
        if result.get("accepted"):
            run_id = result["run_id"]
            self.show_capability_status(f"{entry.display_name} · 已提交{mode} · {run_id}")
            self.capability_run_submitted.emit(run_id, entry.display_name)
        else:
            self.show_capability_status(f"{mode}未提交 · {result.get('reason', '')}")

    def start_proactive_checkin(self) -> None:
        if (self.chat_busy or self.ptt_busy or self.settings_busy or self.warmup_busy
                or self.service.snapshot().speaking or not self.service.proactive_checkin_due()):
            return
        self._start_chat(lambda: self.service.proactive_checkin(on_progress=self._chat_progress.emit), checkin=True)

    def _start_chat(self, request, *, checkin: bool = False, user_text: str = "") -> bool:
        if not self._chat_reader.request(request):
            return False
        self._chat_checkin = checkin
        self._chat_user_text = user_text
        self.chat_busy = True
        self.clear_chat_button.setEnabled(False)
        self._sync_ptt_controls()
        self.chat_status.setText("Koyori 正在思考…")
        self.chat_busy_changed.emit(True)
        return True

    @Slot(str)
    def _show_chat_progress(self, text: str) -> None:
        if not self.chat_busy:
            return
        if self.chat_cancel_button.isHidden():
            self.chat_cancel_button.show()
            self._sync_ptt_controls()
        if not text:
            return
        if self._chat_checkin:
            self.chat_status.setText(text)
            return
        if self._stream_history is None:
            self._stream_history = self.chat_history.toPlainText()
            name = self.service.persona_profile()["display_name"]
            self.chat_history.appendPlainText(f"\n你  {self._chat_user_text}\n{name}  ")
            self.chat_status.setText("Koyori 正在回复…")
        self.chat_history.moveCursor(QTextCursor.End)
        self.chat_history.insertPlainText(text[len(self._stream_text):])
        self._stream_text = text

    @Slot(object)
    def _chat_ready(self, result: CompanionChatResult):
        checkin, self._chat_checkin = self._chat_checkin, False
        previous, self._stream_history = self._stream_history, None
        self._stream_text = ""
        self.chat_cancel_button.hide()
        self.chat_busy = False
        self._sync_ptt_controls()
        self.chat_busy_changed.emit(False)
        self.clear_chat_button.setEnabled(bool(self.service.chat_history()))
        if not result.ok:
            if previous is not None:
                self.chat_history.setPlainText(previous)
            if result.error == "COMPANION_CHAT_CANCELLED":
                self.chat_status.setText("已停止生成。")
                return
            label = "主动搭话失败" if checkin else "对话失败"
            self._show_chat_error(f"{label} · {result.error}")
            return
        if checkin:
            self.chat_status.setText(result.text)
            return
        self.chat_status.clear()
        self._render_chat_history(result.history)
        if result.memory_suggestion:
            self._show_memory_draft(result.memory_suggestion)

    def _render_chat_history(self, history):
        name = self.service.persona_profile()["display_name"]
        self.chat_history.setPlainText("\n\n".join(f"你  {turn.user}\n{name}  {turn.assistant}" for turn in history))
        self.chat_history.verticalScrollBar().setValue(self.chat_history.verticalScrollBar().maximum())
        self.memory_draft_manual.setEnabled(bool(history))
        self.clear_chat_button.setEnabled(bool(history))

    def _clear_chat_history(self):
        if QMessageBox.question(
            self, "清空对话记录", "清空本机保存的全部对话记录？PARTNER.md 中的伙伴记忆会保留。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No,
        ) != QMessageBox.StandardButton.Yes:
            return
        try:
            self.service.clear_chat_history()
        except OSError as exc:
            self._show_chat_error(f"对话记录未清空 · {exc}")
            return
        self._render_chat_history(())
        self._dismiss_memory_draft()
        self.chat_status.setText("已清空对话记录。")

    def _draft_from_recent_chat(self):
        if draft := self.service.draft_from_recent_chat():
            self._show_memory_draft(draft)

    def _show_memory_draft(self, draft: str):
        self._memory_draft = draft
        self.memory_draft_text.setText(f"记忆草稿 · {draft}")
        self.memory_draft_bar.show()

    def _dismiss_memory_draft(self):
        self._memory_draft = ""
        self.memory_draft_text.clear()
        self.memory_draft_bar.hide()

    def _write_memory_draft(self):
        if not self._memory_draft:
            return
        if self.memory_text.document().isModified():
            self.chat_status.setText("请先保存人设与记忆页中正在编辑的 Markdown。")
            return
        try:
            self.service.append_partner_memory(self._memory_draft)
            self._refresh_memory_entries()
        except (OSError, ValueError) as exc:
            self.chat_status.setText(f"记忆未写入 · {exc}")
            return
        self._dismiss_memory_draft()
        self.chat_status.setText("已写入伙伴记忆。")

    def warmup_models(self):
        if self._warmup_reader.request(self.service.warmup_models):
            self._set_warmup_busy(True)
            self.chat_status.setText("正在并发唤醒陪伴模型…")

    def _set_warmup_busy(self, busy: bool):
        self.warmup_busy = busy
        self.warmup_button.setEnabled(not busy)
        self.warmup_busy_changed.emit(busy)

    @Slot(object)
    def _warmup_ready(self, results):
        self._set_warmup_busy(False)
        labels = {"tts": "语音合成", "asr": "语音识别", "llm": "Ollama"}
        summary = " · ".join(f"{labels[kind]} {'就绪' if ok else '失败'}（{detail}）"
                             for kind, (ok, detail) in results.items())
        self.chat_status.setText(summary or "没有启用可预热的托管语音或本机 Ollama 模型。")

    @Slot(object)
    def _warmup_failed(self, exc):
        self._set_warmup_busy(False)
        self.chat_status.setText(f"模型预热失败 · {exc}")

    @property
    def ptt_busy(self):
        return self._ptt_source is not None

    def ptt_button_state(self, source):
        held = self._ptt_recording and self._ptt_source is source
        waiting_for_stream = self.chat_busy and self.chat_cancel_button.isHidden()
        available = not (self.ptt_busy or waiting_for_stream or self.settings_busy)
        return self.service.settings.asr_enabled, available or held, held

    def _sync_ptt_controls(self):
        visible, enabled, held = self.ptt_button_state(self)
        self.ptt_button.setVisible(visible)
        self.ptt_button.setEnabled(enabled)
        self.ptt_button.setText("松开识别…" if held else "🎙️ 按住说话")
        self.chat_button.setEnabled(not (self.chat_busy or self.ptt_busy or self.draft_busy))
        self.draft_blueprint_button.setEnabled(not (self.chat_busy or self.ptt_busy or self.draft_busy))
        self.task_button.setEnabled(self.draft_blueprint_button.isEnabled())
        self.task_force.setEnabled(self.draft_blueprint_button.isEnabled())
        self.ptt_state_changed.emit()

    def start_push_to_talk(self, source, *, global_trigger: bool = False):
        visible, enabled, _ = self.ptt_button_state(source)
        if not visible or not enabled or self.ptt_busy:
            return
        try:
            self.service.stop_speaking()
            self._mic.start(self.service.settings.asr_input_device)
        except (OSError, RuntimeError, ValueError) as exc:
            self._show_chat_error(str(exc))
            return
        self._ptt_source = source
        self._ptt_recording = True
        self._ptt_global = bool(global_trigger)
        if not self._ptt_global:
            source.ptt_button.installEventFilter(self)
            source.window().installEventFilter(self)
        else:
            self.chat_status.setText("🎙️ 正在聆听（松开快捷键识别）…")
            if source is not self:
                source.show_chat_error("🎙️ 正在聆听…")
        self._sync_ptt_controls()
        self._render_asr_status(self.service.snapshot())

    def _end_ptt_hold(self):
        source = self._ptt_source
        if not getattr(self, "_ptt_global", False):
            source.ptt_button.removeEventFilter(self)
            source.window().removeEventFilter(self)
        self._ptt_recording = False
        self._ptt_global = False

    def finish_push_to_talk(self, source):
        if not self._ptt_recording or self._ptt_source is not source:
            return
        self._end_ptt_hold()
        try:
            wav = self._mic.stop()
        except (OSError, RuntimeError, ValueError) as exc:
            self._asr_ready(CompanionAsrResult(False, error=str(exc)))
            return
        if wav is None:
            self._asr_ready(CompanionAsrResult(True))
            return

        def transcribe():
            try:
                return self.service.transcribe_audio(wav)
            finally:
                wav.unlink(missing_ok=True)

        if not self._asr_reader.request(transcribe):
            wav.unlink(missing_ok=True)
            self._asr_ready(CompanionAsrResult(False, error="语音输入不可用。"))
            return
        self._sync_ptt_controls()
        self._render_asr_status(self.service.snapshot())

    def cancel_push_to_talk(self, source=None):
        if self._ptt_recording and (source is None or self._ptt_source is source):
            self._end_ptt_hold()
            self._mic.cancel()
            self._ptt_source = None
            self._sync_ptt_controls()
            self._render_asr_status(self.service.snapshot())

    def eventFilter(self, watched, event):  # noqa: N802
        if self._ptt_recording and event.type() in {QEvent.Type.Hide, QEvent.Type.WindowDeactivate}:
            self.cancel_push_to_talk()
        return super().eventFilter(watched, event)

    @Slot(object)
    def _asr_ready(self, result: CompanionAsrResult):
        source, self._ptt_source = self._ptt_source, None
        self._sync_ptt_controls()
        self._render_asr_status(self.service.snapshot())
        if not self.service.settings.asr_enabled:
            return
        if not result.ok:
            self._show_chat_error(f"语音输入失败 · {result.error}")
            return
        if not result.text.strip():
            self.chat_status.setText("没有识别到语音。")
            return
        source.chat_input.setText(result.text)
        if (self.service.settings.asr_auto_send and not self.chat_busy
                and not self.service.chat_requires_cloud_consent()):
            source._send_chat()
        else:
            source.cloud_consent.setChecked(False)
            source.chat_input.setFocus()
            self.chat_status.setText("语音已转写，可核对后发送。")

    def _show_chat_error(self, text):
        self.chat_status.setText(text)
        self.chat_error.emit(text)

    def refresh_reminders(self):
        self.reminder_list.clear()
        for reminder in self.service.reminders.list_reminders():
            at = datetime.fromtimestamp(reminder.trigger_at_ts).strftime("%m-%d %H:%M")
            item = QListWidgetItem(f"{at}  {reminder.message}")
            item.setData(Qt.UserRole, reminder.reminder_id)
            self.reminder_list.addItem(item)

    def _add_reminder(self):
        message = self.reminder_input.text().strip()
        if message:
            self._schedule_reminder(message, self.reminder_minutes.value())
            self.reminder_input.clear()

    def _schedule_reminder(self, message, minutes):
        self.service.reminders.add_reminder(message, trigger_at_ts=time() + minutes * 60)
        self.refresh_reminders()

    def _cancel_reminder(self):
        item = self.reminder_list.currentItem()
        if item is not None:
            self.service.reminders.cancel_reminder(item.data(Qt.UserRole))
            self.refresh_reminders()

    def _pick_reference(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择参考音频", self.tts_reference.text(), "音频 (*.wav *.mp3 *.flac)")
        if path:
            self.tts_reference.setText(path)

    def _refresh_voice_presets(self, selected=None):
        if selected is None:
            selected = self.voice_preset.currentData()
        with QSignalBlocker(self.voice_preset):
            self.voice_preset.clear()
            self.voice_preset.addItem("选择声线预设", "")
            for preset in self.service.settings.voice_presets:
                self.voice_preset.addItem(preset["name"], preset["name"])
            self.voice_preset.setCurrentIndex(max(0, self.voice_preset.findData(selected)))
        self.delete_voice_preset.setEnabled(bool(self.voice_preset.currentData()))

    def _select_voice_preset(self):
        name = self.voice_preset.currentData()
        self.delete_voice_preset.setEnabled(bool(name))
        if not name:
            return
        preset = next(preset for preset in self.service.settings.voice_presets if preset["name"] == name)
        self.tts_reference.setText(preset["ref_audio_path"])
        self.tts_prompt.setText(preset["prompt_text"])
        _set_combo_value(self.tts_text_lang, preset["text_lang"])
        _set_combo_value(self.tts_prompt_lang, preset["prompt_lang"])

    def _voice_fields(self):
        return dict(ref_audio_path=self.tts_reference.text().strip(), prompt_text=self.tts_prompt.text(),
                    text_lang=_hotkey_value(self.tts_text_lang), prompt_lang=_hotkey_value(self.tts_prompt_lang))

    def _save_voice_preset(self):
        name, accepted = QInputDialog.getText(self, "保存声线预设", "名称（同名更新）",
                                             text=self.voice_preset.currentData() or "")
        if not accepted:
            return
        name = name.strip()
        voice = self._voice_fields()
        by_name = {preset["name"]: preset for preset in self.service.settings.voice_presets}
        by_name[name] = {"name": name, **voice}
        try:
            settings = replace(self.service.settings, voice_presets=list(by_name.values()),
                               **{f"tts_{field}": value for field, value in voice.items()})
        except ValueError as exc:
            self.settings_status.setText(str(exc))
            return
        self._settings_job(lambda: self.service.apply_settings(settings), "声线预设已保存并生效", voice_preset=name)

    def _delete_voice_preset(self):
        name = self.voice_preset.currentData()
        settings = replace(self.service.settings, voice_presets=[
            preset for preset in self.service.settings.voice_presets if preset["name"] != name
        ])
        self._settings_job(lambda: self.service.apply_settings(settings), "声线预设已删除", voice_preset="")

    def _pick_managed_python(self):
        self._pick_python(self.tts_managed_python)

    def _pick_python(self, field):
        path, _ = QFileDialog.getOpenFileName(self, "选择独立语音环境的 Python",
                                              field.text(), "Python (python.exe)")
        if path:
            field.setText(path)

    def _pick_managed_directory(self, field):
        path = QFileDialog.getExistingDirectory(self, "选择目录", field.text())
        if path:
            field.setText(path)

    def _pick_avatar(self):
        path = QFileDialog.getExistingDirectory(self, "选择桌宠立绘目录", self.avatar_directory.text())
        if path:
            self.avatar_directory.setText(path)

    def _preview_speech(self):
        if self.service.snapshot().tts_muted:
            self.settings_status.setText("请先启用语音、保存设置并恢复语音。")
        else:
            self.service.express("你好，我是 コヨリ。今天也请多关照。", emotion="happy", interrupt_current=True)
            self.settings_status.setText("已提交试听。可在陪伴页查看口型电平。")

    def _vts_fields(self):
        return dict(vts_ws_url=self.vts_url.text().strip(), vts_lip_sync_enabled=self.vts_lip_sync.isChecked(),
                    vts_autonomous_motion_enabled=self.vts_autonomous_motion.isChecked(),
                    vts_cursor_gaze_enabled=self.vts_cursor_gaze.isChecked(),
                    vts_spout_enabled=self.vts_spout_enabled.isChecked(),
                    vts_spout_sender_name=_hotkey_value(self.vts_spout_sender),
                    vts_spout_height=self.vts_spout_height.value(),
                    vts_emotion_hotkeys={key: _hotkey_value(combo)
                                         for key, combo in self.hotkey_combos.items() if combo.currentText().strip()})

    def _apply_settings(self):
        provider, model = self.provider_model.currentData() or ("", "")
        light_model = self.local_light_model.currentText().strip()
        keep_alive = self.local_chat_keep_alive.currentText().strip()
        keep_alive_index = self.local_chat_keep_alive.findText(keep_alive)
        if keep_alive_index >= 0:
            keep_alive = self.local_chat_keep_alive.itemData(keep_alive_index)
        try:
            settings = replace(
                self.service.settings, bubble_enabled=self.bubble_enabled.isChecked(),
                tts_enabled=self.tts_enabled.isChecked(), proactive_run_narration=self.run_narration.isChecked(),
                tts_backend=self.tts_backend.currentData(), tts_endpoint=self.tts_endpoint.text().strip(),
                **{f"tts_{field}": value for field, value in self._voice_fields().items()},
                tts_model=self.tts_model.text().strip(), tts_voice=self.tts_voice.text().strip(),
                tts_managed_python=self.tts_managed_python.text().strip(),
                tts_managed_repo_dir=self.tts_managed_repo_dir.text().strip(),
                tts_managed_model_dir=self.tts_managed_model_dir.text().strip(),
                tts_managed_device=self.tts_managed_device.currentData(),
                chat_backend=self.chat_backend.currentData(), local_chat_endpoint=self.local_endpoint.text().strip(),
                local_chat_model=self.local_model.currentText().strip(), chat_provider_id=provider, chat_model_id=model,
                local_chat_light_model=light_model,
                local_chat_profile=self.service.settings.local_chat_profile if light_model else "primary",
                local_vision_model=self.local_vision_model.currentText().strip(), local_chat_keep_alive=keep_alive,
                auto_warmup_on_start=self.auto_warmup_on_start.isChecked(),
                local_chat_disable_thinking=self.local_chat_disable_thinking.isChecked(),
                proactive_checkin_enabled=self.proactive_checkin_enabled.isChecked(),
                proactive_checkin_interval_min=self.proactive_checkin_interval.value(),
                proactive_checkin_watch_window=self.proactive_checkin_watch_window.isChecked(),
                asr_enabled=self.asr_enabled.isChecked(), asr_managed_python=self.asr_managed_python.text().strip(),
                asr_model_dir=self.asr_model_dir.text().strip(), asr_language=self.asr_language.currentData(),
                asr_input_device=self.asr_input_device.currentData(), asr_auto_send=self.asr_auto_send.isChecked(),
                asr_ptt_hotkey=self.asr_ptt_hotkey.text().strip(),
                vts_enabled=self.vts_enabled.isChecked(), avatar_pack_dir=self.avatar_directory.text().strip(),
                blueprint_draft_dir=self.blueprint_draft_dir.text().strip(),
                **self._vts_fields(),
            )
        except ValueError as exc:
            self.settings_status.setText(str(exc))
            return
        self._settings_job(lambda: self.service.apply_settings(settings), "设置已保存并生效")

    def _connect_vts(self):
        try:
            settings = replace(self.service.settings, vts_enabled=True, **self._vts_fields())
        except ValueError as exc:
            self.settings_status.setText(str(exc))
            return

        def connect():
            self.service.apply_settings(settings, save=False)
            self.service.vts.connect()

        self.vts_enabled.setChecked(True)
        self._settings_job(connect, "已发起 VTS 连接。首次使用请在 VTube Studio 中允许插件访问。")

    def _disconnect_vts(self):
        if self.service.vts is not None:
            self._settings_job(self.service.vts.disconnect, "VTS 已断开")

    def _refresh_vts(self):
        if self.service.vts is not None:
            self.service.vts.refresh_hotkeys()

    def _refresh_spout_senders(self):
        if self._spout_senders_reader.request(list_spout_senders):
            self.spout_sources_status.setText("正在查找发送端…")

    @Slot(object)
    def _spout_senders_ready(self, names):
        combo = self.vts_spout_sender
        selected = _hotkey_value(combo)
        combo.clear()
        combo.addItem("自动识别 VTubeStudioSpout", "")
        for name in names:
            combo.addItem(name, name)
        _set_combo_value(combo, selected)
        self.spout_sources_status.setText("" if names else "尚未发现 Spout2 发送端。")

    def render_spout_status(self, status: str, detail: str):
        color = {"off": "#8fa3bd", "waiting": "#9cb0c9", "receiving": "#3ee8a8", "error": "#f87171"}[status]
        self.spout_status.setText(detail)
        self.spout_status.setStyleSheet(f"color: {color}")

    def _settings_job(self, action, message, *, voice_preset=None):
        def apply():
            action()
            return message, voice_preset

        if self._settings_reader.request(apply):
            self.settings_busy = True
            self._sync_chat_profiles()
            self._sync_ptt_controls()
            self.settings_body.setEnabled(False)
            self.pet_button.setEnabled(False)
            self.click_through_button.setEnabled(False)
            self.settings_status.setText("正在应用…")

    @Slot(object)
    def _settings_ready(self, result):
        message, voice_preset = result
        self._settings_failed(message)
        if voice_preset is not None:
            self._refresh_voice_presets(voice_preset)
        self.sync_settings()
        self.settings_applied.emit()

    @Slot(object)
    def _settings_failed(self, message):
        self.settings_busy = False
        self._sync_chat_profiles()
        self._sync_ptt_controls()
        self.settings_body.setEnabled(True)
        self.pet_button.setEnabled(True)
        self.click_through_button.setEnabled(True)
        self.settings_status.setText(str(message))

    @Slot(object)
    def render_state(self, state: CompanionState):
        self._sync_chat_profiles()
        self.emotion_label.setText(_EMOTION_LABELS[state.emotion])
        self.mouth_meter.setValue(round(state.mouth_open * 100))
        self.mute_button.setEnabled(self.service.settings.tts_enabled)
        self.mute_button.setText("恢复语音" if state.tts_muted else "静音")
        tts_label = _TTS_LABELS.get(state.tts_status, state.tts_status)
        tts_color = _TTS_COLORS.get(state.tts_status, "#9cb0c9")
        self.tts_badge.setText(f"语音 · {tts_label}")
        self.tts_badge.setToolTip(state.tts_detail)
        self.tts_badge.setStyleSheet(f"color: {tts_color}; font-weight: 600;")
        tts_text = f"语音状态 · {tts_label}" + (f" · {state.tts_detail}" if state.tts_detail else "")
        self.tts_status_label.setText(tts_text)
        self.tts_status_label.setStyleSheet(f"color: {tts_color};")
        self._render_asr_status(state)
        self._render_usage_and_vision(state)
        if state.music_status == "off":
            self.music_now_playing.hide()
        else:
            if state.music_track:
                label = f"♪ {state.music_track}" if state.music_status == "playing" else f"♪ 已暂停 · {state.music_track}"
            else:
                label = "♪ 等待播放…"
            if len(label) > 34:
                label = label[:33] + "…"
            self.music_now_playing.setText(label)
            self.music_now_playing.setToolTip(state.music_track or "正在等待电脑播放音乐")
            self.music_now_playing.show()
        self.vts_label.setText(f"VTS · {_VTS_LABELS[state.vts_status]}")
        status = self.service.vts_status()
        detail = status.model_name or _VTS_LABELS[status.state]
        if status.state == "auth_pending":
            detail += " · 请在 VTube Studio 中确认插件授权"
        elif status.error:
            detail += f" · {status.error}"
        self.vts_details.setText(detail)
        expressions = tuple((entry.name, entry.file) for entry in status.expressions)
        choices = (status.hotkeys, expressions)
        if self._vts_choices != choices:
            self._vts_choices = choices
            for combo in self.hotkey_combos.values():
                saved = _hotkey_value(combo)
                combo.clear()
                combo.addItem("", "")
                for name, file in expressions:
                    combo.addItem(f"表情 · {name}", file)
                for hotkey in status.hotkeys:
                    kind = {"ToggleExpression": "表情热键", "TriggerAnimation": "动画热键"}.get(hotkey.kind, "热键")
                    combo.addItem(f"{kind} · {hotkey.name or hotkey.hotkey_id}", hotkey.hotkey_id)
                hotkey = next((item for item in status.hotkeys if saved and saved.casefold() == item.name.casefold()), None)
                _set_combo_value(combo, hotkey.hotkey_id if hotkey else saved)

    def _render_asr_status(self, state: CompanionState):
        status = "recording" if self._ptt_recording else state.asr_status
        label = _ASR_LABELS[status]
        color = _TTS_COLORS.get(status, "#60a5fa")
        self.asr_badge.setVisible(self.service.settings.asr_enabled)
        self.asr_badge.setText(f"耳朵 · {label}")
        self.asr_badge.setStyleSheet(f"color: {color}; font-weight: 600;")
        self.asr_status_label.setText(f"耳朵状态 · {label}" + (f" · {state.asr_detail}" if state.asr_detail else ""))
        self.asr_status_label.setStyleSheet(f"color: {color};")

    def _render_usage_and_vision(self, state: CompanionState):
        settings = self.service.settings
        is_local = settings.chat_backend == "local_openai_http"
        self.local_chat_profile.setVisible(is_local)
        if is_local:
            self.llm_badge.setVisible(state.llm_status != "off")
            self.llm_badge.setText(f"本地模型 · {_TTS_LABELS[state.llm_status]}")
            self.llm_badge.setToolTip(state.llm_detail)
            self.llm_badge.setStyleSheet(f"color: {_TTS_COLORS[state.llm_status]}; font-weight: 600;")
        else:
            model = settings.chat_model_id or "未选模型"
            self.llm_badge.setVisible(True)
            self.llm_badge.setText(f"云端 · {model}")
            self.llm_badge.setToolTip(self.service.model_configuration_summary())
            self.llm_badge.setStyleSheet("color: #7dd3fc; font-weight: 600;")

        v_state, v_detail = self.service.vision_capability_status()
        v_labels = {"ready": ("可陪看", "#3ee8a8"), "idle": ("待机", "#9cb0c9"),
                    "text_only": ("纯文字", "#fbbf24"), "off": ("未接入", "#8fa3bd")}
        v_text, v_color = v_labels.get(v_state, (v_state, "#9cb0c9"))
        self.vision_badge.setText(f"眼睛 · {v_text}")
        self.vision_badge.setToolTip(v_detail)
        self.vision_badge.setStyleSheet(f"color: {v_color}; font-weight: 600;")

        usage = self.service.usage_snapshot()
        with QSignalBlocker(self.cloud_budget_spin):
            self.cloud_budget_spin.setValue(max(0, usage.cloud_token_budget // 1000))
        if usage.budget_exceeded and self.cloud_session_consent.isChecked():
            self.cloud_session_consent.setChecked(False)
        est_mark = "估" if usage.last_estimated else ""
        last_part = f"上轮 {'~' if est_mark else ''}{usage.last_total_tokens:,} tok{est_mark}" if usage.last_total_tokens else "上轮 —"
        if self.service.chat_requires_cloud_consent() or usage.cloud_calls > 0:
            cap_text = f"{usage.cloud_token_budget:,}" if usage.cloud_token_budget > 0 else "不限"
            fuse_text = " · 已达上限已熔断" if usage.budget_exceeded else ""
            self.token_usage_label.setText(
                f"云端用量：{usage.cloud_total_tokens:,} / {cap_text} tok · {usage.cloud_calls} 次（{last_part}）{fuse_text}"
            )
            if usage.budget_exceeded:
                color = "#f87171"
            elif usage.cloud_token_budget > 0 and usage.cloud_total_tokens >= usage.cloud_token_budget * 0.75:
                color = "#fbbf24"
            else:
                color = "#9cb0c9"
            self.token_usage_label.setStyleSheet(f"color: {color}; font-weight: {'700' if usage.budget_exceeded else '500'};")
        else:
            self.token_usage_label.setText(
                f"本机免费 · 本会话云端 0 tok · 本地 {usage.local_calls} 次（{last_part}）"
            )
            self.token_usage_label.setStyleSheet("color: #3ee8a8;")
        self.token_usage_label.setToolTip(
            f"云端累计：输入 {usage.cloud_prompt_tokens:,} + 输出 {usage.cloud_completion_tokens:,} = {usage.cloud_total_tokens:,} tok（{usage.cloud_calls} 次）\n"
            f"本地累计：{usage.local_total_tokens:,} tok（{usage.local_calls} 次）\n"
            f"最近模型：{usage.last_model or '—'}（{'估算' if usage.last_estimated else 'API 精确计数'}）"
        )

    def close_background_jobs(self):
        self.chat_busy = False  # Ignore progress queued before the host closes the stream.
        self.draft_busy = False
        self.cancel_push_to_talk()
        self._asr_reader.close()
        self._chat_reader.close()
        self._draft_reader.close()
        self._task_reader.close()
        self._agenda_reader.close()
        self._warmup_reader.close()
        self._settings_reader.close()
        self._local_models_reader.close()
        self._spout_senders_reader.close()
