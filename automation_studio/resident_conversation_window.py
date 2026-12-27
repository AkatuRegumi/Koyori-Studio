from __future__ import annotations

"""Koyori Resident bounded conversation window.

The normal mode uses the existing typed CA1 ``koyori_chat`` identity path, so
PersonaProfile, SelfKnowledge and admitted UserMemory are consumed by the
already-product-owned conversation activation service. Visual consultation is an
explicit secondary read-only tool mode with separate ephemeral history.
GTP3 adds an explicit teaching mode that sends one user message to the typed
Resident teaching-conversation boundary, where it may become at most one GTP2
admission. GTP4 adds an explicit process-local actuation-context binder for a
normal resource-only Blueprint seed and the already-selected product WindowTarget.
GTP5 may submit that exact admitted turn to the typed one-turn dispatch bridge;
action turns still use the existing GT5/canonical product path and require fresh
per-attempt real-input confirmation.  The Qt surface owns no Runner, RuntimePlan,
direct Input, Shell or backend selection authority. Conversation history is
bounded and process-local.
"""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import threading
import time
import uuid
from typing import Any, Mapping

from automation_studio.guided_teaching_action_contract import guided_teaching_action_label
from automation_studio.guided_teaching_operation_contract import (
    OP_HUMAN_REVIEW_HANDOFF,
    OP_START,
    guided_teaching_operation_label,
)
from automation_studio.desktop_shell_navigation_request import (
    LEARNING_REVIEW_INSPECTOR_ROUTES,
    publish_learning_review_navigation_request,
)
from automation_studio.guided_teaching_actuation_context import (
    SUPPORTED_TEACHING_EXECUTION_MODES,
    teaching_execution_mode_profile,
)
from automation_studio.resident_local_control import (
    CONTROL_CONSULT,
    CONTROL_CONSULTATION_CANCEL,
    CONTROL_CONSULTATION_HEALTH,
    CONTROL_CONSULTATION_MODEL_CATALOG,
    CONTROL_INVALID_PAYLOAD,
    CONTROL_KOYORI_CHAT,
    CONTROL_KOYORI_CHAT_HEALTH,
    CONTROL_KOYORI_CHAT_CANCEL,
    CONTROL_KOYORI_CHAT_MODEL_CATALOG,
    CONTROL_KOYORI_CHAT_MODEL_SELECT,
    CONTROL_KOYORI_CHAT_RESIDENT_MODELS,
    CONTROL_KOYORI_CHAT_RELEASE_MODEL,
    CONTROL_KOYORI_CHAT_SESSION_OPEN,
    CONTROL_KOYORI_CHAT_SESSION_RESET,
    CONTROL_KOYORI_CHAT_SESSION_HISTORY,
    CONTROL_KOYORI_CHAT_SESSION_DECIDE,
    CONTROL_KOYORI_CHAT_OBSERVE,
    CONTROL_INSTALLED_SKILL_PREVIEW,
    CONTROL_INSTALLED_SKILL_INVOKE,
    CONTROL_RESIDENT_BRAIN_INTERACTION_SNAPSHOT,
    CONTROL_RESIDENT_BRAIN_USER_REPLY,
    CONTROL_RESIDENT_BRAIN_MEMORY_REVIEW,
    CONTROL_STATE_PROJECTION,
    CONTROL_RUN_SNAPSHOT,
    CONTROL_REQUEST_SNAPSHOT,
    CONTROL_TEACHING_CONVERSATION_TURN,
    CONTROL_TEACHING_CONVERSATION_CANCEL,
    CONTROL_TEACHING_CLASSROOM_PROJECTION,
    CONTROL_TEACHING_ACTUATION_CONTEXT_SNAPSHOT,
    CONTROL_TEACHING_ACTUATION_CONTEXT_BIND,
    CONTROL_TEACHING_ACTUATION_CONTEXT_CLEAR,
    CONTROL_TEACHING_TURN_DISPATCH,
    CONTROL_WINDOW_TARGET_SNAPSHOT,
    CONTROL_REGISTER_AUX_SURFACE,
    CONTROL_UNREGISTER_AUX_SURFACE,
    ResidentLocalControlClient,
    request_active_resident_run_command,
)
from automation_studio.resident_product_process import default_resident_state_dir
from automation_studio.resident_conversational_activation import MAX_USER_TEXT_CHARS, conversation_skill_search_text, conversation_observation_requested
from automation_studio.product_run_viewmodel import PRODUCT_RUN_VIEWMODEL_SCHEMA
from automation_studio.expression_output import (
    ExpressionDispatcher,
    ExpressionKind,
    FrontendTextExpressionChannel,
    KoyoriExpression,
    expression_diagnostics,
)
from automation_studio.expression_arbitration import ExpressionArbitrator
from automation_studio.local_tts import (
    SPEECH_TTS_CHANNEL_ID,
    SpeechLifecycleManager,
    SpeechTTSExpressionChannel,
    WindowsPowerShellSapiTTSProvider,
)

RESIDENT_CONVERSATION_SCHEMA = "resident_conversation_window_v0_9"
RESIDENT_CONVERSATION_CONTRACT = (
    "qt_conversation_surface_defaults_to_existing_ca1_koyori_identity_chat_with_persona_selfknowledge_admitted_"
    "usermemory_context_plus_explicit_readonly_visual_consultation_or_gtp3_teaching_turn_admission_plus_"
    "explicit_gtp4_process_local_actuation_context_binding_to_normal_seed_blueprint_and_product_windowtarget_"
    "plus_gtp5_exact_admitted_turn_typed_dispatch_request_with_per_attempt_real_input_confirmation_"
    "plus_oc4_explicit_user_click_ephemeral_exact_lwx_subject_navigation_request_to_existing_desktop_shell_"
    "learning_control_center_plus_ca1_model_first_semantic_candidate_oc6_retrieval_human_confirmation_and_existing_"
    "sa1_sa2_sc4_canonical_submission_reuse_plus_bounded_resident_brain_response_user_query_and_oc3_human_memory_review_"
    "with_separate_usermemory_task_experience_and_readonly_strategy_experience_projection_bounded_process_local_"
    "history_no_direct_runner_no_runtimeplan_no_direct_input_no_shell_authority_no_backend_selection_"
    "no_memory_authority_no_review_authority_no_skill_registry_or_planner_authority_v0_9"
)
CONVERSATION_LOCK_FILENAME = "koyori_resident_conversation.lock"
CONVERSATION_STATUS_FILENAME = "koyori_resident_conversation_status.json"
CONVERSATION_STOP_FILENAME = "koyori_resident_conversation_shutdown.request"
CONVERSATION_PREFERENCES_FILENAME = "koyori_resident_conversation_preferences.json"
MAX_UI_HISTORY_TURNS = 10
MAX_UI_TRANSCRIPT_BLOCKS = 240
TEACHING_TURN_CONTROL_TIMEOUT_S = 25.0


_TEACHING_PRESENTATION_INTERNAL_TOKENS = (
    "gtp",
    "runtimeplan",
    "runtime plan",
    "runner",
    "lwx",
    "ls1",
    "ls3",
    "hd2",
    "hd3",
    "dr2",
    "workflow_subject",
    "workflow subject",
    "admission_id",
    "operation_id",
    "source_set",
    "sha256:",
    "reasoning:",
    ".json",
    "automation_studio",
    "desktop shell",
    "grounding review",
    "admission",
    "windowtarget",
    "outputtransport",
    "blueprint",
    "蓝图",
    "运行计划",
    "source set",
)


def _teaching_user_safe_product_message(value: Any) -> str:
    message = str(value or "").strip()
    if not message or len(message) > 1800:
        return ""
    lowered = message.lower()
    if any(token in lowered for token in _TEACHING_PRESENTATION_INTERNAL_TOKENS):
        return ""
    return message


def _teaching_dispatch_assistant_message(
    operation: str,
    operation_result: Mapping[str, Any],
) -> str:
    message = _teaching_user_safe_product_message(
        operation_result.get("assistant_message", "")
    )
    if message:
        return message
    if str(operation or "") == OP_START:
        return (
            "教学已经开始。你可以直接告诉我接下来要开始演示、继续说明，或询问当前进度；"
            "我会结合现在的教学状态理解你的意思，不会自动替你操作电脑。"
        )
    return "这一轮已经按当前教学状态处理完成。我不会自动继续，等你告诉我接下来要做什么。"


def _teaching_dispatch_failure_message(
    dispatch_result: Mapping[str, Any],
) -> tuple[str, str]:
    if bool(dispatch_result.get("operation_invoked", False)):
        return (
            "EXECUTION",
            "我理解了你的意思，但这一步实际处理没有成功。我没有自动重试，也没有继续下一步。",
        )
    return (
        "ADMISSION",
        "我理解了你的意思，但开始处理前的状态确认没有通过，所以这一步没有执行。我没有自动重试。",
    )


def _compose_teaching_reply(acknowledgement: str, factual_message: str) -> str:
    acknowledgement = str(acknowledgement or "").strip()
    factual_message = str(factual_message or "").strip()
    lowered_ack = acknowledgement.lower()
    if acknowledgement and (
        any(token in lowered_ack for token in _TEACHING_PRESENTATION_INTERNAL_TOKENS)
        or any(
            marker in acknowledgement
            for marker in (
                "已经替你",
                "已经帮你",
                "已经打开",
                "已经点击",
                "已执行",
                "已提交",
                "已保存",
                "已记录",
                "学会了",
                "记住了",
                "成功",
                "完成了",
                "看到了",
                "观察到了",
                "识别到了",
                "验证通过",
            )
        )
    ):
        acknowledgement = ""
    if not acknowledgement:
        return factual_message
    if not factual_message:
        return acknowledgement
    if acknowledgement in factual_message or factual_message in acknowledgement:
        return factual_message if len(factual_message) >= len(acknowledgement) else acknowledgement
    return acknowledgement + "\n" + factual_message


def _atomic_write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temp.write_text(json.dumps(dict(payload), ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(temp, path)


def _read_preferences(state_dir: Path) -> dict[str, str]:
    path = state_dir / CONVERSATION_PREFERENCES_FILENAME
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(payload, Mapping):
        return {}
    provider_id = str(payload.get("provider_id", "") or "").strip()[:256]
    model_id = str(payload.get("model_id", "") or "").strip()[:256]
    return {"provider_id": provider_id, "model_id": model_id}


def _write_preferences(state_dir: Path, *, provider_id: str, model_id: str) -> None:
    _atomic_write_json(
        state_dir / CONVERSATION_PREFERENCES_FILENAME,
        {
            "schema": "resident_conversation_preferences_v0_1",
            "provider_id": str(provider_id or "").strip()[:256],
            "model_id": str(model_id or "").strip()[:256],
            "conversation_history_durable": False,
        },
    )


def _write_status(
    state_dir: Path,
    *,
    process_state: str,
    connected: bool,
    busy: bool = False,
    reason: str = "",
    expression_receipt: Mapping[str, Any] | None = None,
    conversation_diagnostics: Mapping[str, Any] | None = None,
    session_status: Mapping[str, Any] | None = None,
) -> None:
    _atomic_write_json(
        state_dir / CONVERSATION_STATUS_FILENAME,
        {
            "schema": RESIDENT_CONVERSATION_SCHEMA,
            "contract": RESIDENT_CONVERSATION_CONTRACT,
            "process_id": os.getpid(),
            "process_state": process_state,
            "connected": bool(connected),
            "busy": bool(busy),
            "reason": str(reason),
            "updated_at_ms": int(time.time() * 1000),
            "conversation_history_durable": bool(session_status and session_status.get("supported")),
            **({"conversation_session": {key: session_status.get(key) for key in
                ("supported", "available", "ready", "session_id", "revision")}} if session_status else {}),
            "direct_runner_authority": False,
            "direct_input_authority": False,
            "runtime_plan_generation_authority": False,
            "shell_authority": False,
            "execution_authority": False,
            "identity_chat_default": True,
            "identity_context_owner": "existing_ca1_koyori_chat",
            "visual_consultation_is_explicit_secondary_mode": True,
            "identity_memory_write_authority": False,
            "teaching_mode_available": True,
            "teaching_actuation_context_binding_available": True,
            "teaching_actuation_context_grants_operator_confirmation": False,
            "teaching_operation_dispatch_request_available": True,
            "teaching_operation_dispatch_authority": False,
            "teaching_exact_review_navigation_available": True,
            "teaching_exact_review_navigation_explicit_user_click_required": True,
            "teaching_exact_review_navigation_review_authority": False,
            "last_expression": expression_diagnostics(expression_receipt),
            **({"conversation_diagnostics": dict(conversation_diagnostics)} if conversation_diagnostics else {}),
        },
    )


def wait_for_conversation_state(state_dir: Path, expected: str, *, timeout_s: float = 8.0) -> dict[str, Any]:
    deadline = time.monotonic() + max(0.1, float(timeout_s))
    path = state_dir / CONVERSATION_STATUS_FILENAME
    last: dict[str, Any] = {}
    while time.monotonic() < deadline:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(payload, Mapping):
                last = dict(payload)
                if str(last.get("process_state", "") or "") == expected:
                    return last
        except (OSError, json.JSONDecodeError):
            pass
        time.sleep(0.05)
    raise TimeoutError(f"KOYORI_CONVERSATION_WAIT_TIMEOUT:{expected}:{last!r}")


def request_conversation_stop(state_dir: Path) -> int:
    state_dir.mkdir(parents=True, exist_ok=True)
    path = state_dir / CONVERSATION_STOP_FILENAME
    path.write_text(f"requested_at_ms={int(time.time() * 1000)}\n", encoding="utf-8")
    print(f"[OK] Koyori Resident conversation stop requested: {path}")
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Koyori identity chat + explicit visual consultation + Guided Teaching conversation window")
    parser.add_argument("--state-dir", default=None)
    parser.add_argument("--locale", default="zh-CN")
    parser.add_argument("--provider-id", default="")
    parser.add_argument("--model-id", default="")
    parser.add_argument("--timeout-ms", type=int, default=90000)
    parser.add_argument("--request-stop", action="store_true")
    parser.add_argument("--wait-running", action="store_true")
    parser.add_argument("--wait-stopped", action="store_true")
    parser.add_argument("--wait-timeout-s", type=float, default=8.0)
    return parser


def conversation_run_fact(run: Mapping[str, Any], run_id: str) -> str:
    """Read-only wording of the existing canonical ViewModel, never model text."""
    if run.get("schema") != PRODUCT_RUN_VIEWMODEL_SCHEMA or run.get("run_id") != run_id:
        return "最近提交的技能：正式运行结果身份不一致，完成情况未知。"
    state = str(run.get("lifecycle_state", ""))
    try:
        result = dict(run.get("result_summary", {}) or {})
    except (TypeError, ValueError):
        result = {}
    if state == "SUCCEEDED":
        if result.get("ok") is True and result.get("run_id") == run_id and result.get("run_finished_at"):
            return f"最近提交的技能：正式运行已成功结束（Result · {run_id}）。"
        return "最近提交的技能：收到终态，但缺少对应 Result；尚不能确认成功。"
    if state in {"FAILED", "CANCELLED"}:
        label = "失败" if state == "FAILED" else "已取消"
        return f"最近提交的技能：正式运行{label}（{run.get('terminal_reason', '')}）；未确认成功。"
    if state in {"RUNNING", "PAUSED", "STOPPING"}:
        return f"最近提交的技能：正式运行状态 {state}；尚无成功结果。"
    return "最近提交的技能：正式流程正在准备；尚不能确认已经开始执行。"


def _capture_evidence_label(value: Mapping[str, Any]) -> str:
    backend = str(value.get("backend_id", value.get("provider_id", "UNKNOWN")) or "UNKNOWN")
    kind = value.get("pixel_source", "UNKNOWN")
    if kind == "WINDOW_SURFACE":
        scope = "窗口级表面；不保证最小化、受保护内容或所有应用都可读取。"
    elif kind == "SCREEN_COMPOSITE":
        scope = "屏幕合成区域；可能包含遮挡窗口，遮挡状态 UNKNOWN，不保证无遮挡。"
    else:
        scope = "捕获能力 UNKNOWN；不保证取得无遮挡窗口内容。"
    text = "捕获后端：" + backend + " · " + str(value.get("coordinate_space", "UNKNOWN")) + "\n" + scope
    if "backend_generation" in value:
        text += "\n代次：后端 " + str(value["backend_generation"]) + " · 源 " + str(value.get("source_generation", "UNKNOWN"))
        text += " · 窗口 " + str(value.get("window_generation", "UNKNOWN")) + " · 设备 " + str(value.get("device_generation", "UNKNOWN"))
    return text


def _read_visual_diagnostic_png(state_dir: Path, diagnostic: Mapping[str, Any]) -> bytes:
    """Read only this opted-in bound artifact, never a desktop/history export."""
    artifact = diagnostic.get("artifact", {})
    worker = diagnostic.get("worker", {})
    if not isinstance(artifact, Mapping) or not isinstance(worker, Mapping):
        raise ValueError("C3_VISUAL_DIAGNOSTIC_EXPIRED_OR_INVALID")
    images = worker.get("images", [])
    if (worker.get("verified") is not True or worker.get("image_count") != 1
            or not isinstance(images,list) or len(images) != 1 or not isinstance(images[0],Mapping)
            or artifact.get("role") != "bound_window"
            or str(artifact.get("source_frame_manifest", {}).get("frame_id")) != str(diagnostic.get("source_frame_id"))
            or int(artifact.get("expires_at_ms", 0)) <= int(time.time() * 1000)):
        raise ValueError("C3_VISUAL_DIAGNOSTIC_EXPIRED_OR_INVALID")
    path = Path(str(artifact.get("path", ""))).resolve(strict=True)
    if path.parent != (state_dir / "visual_context").resolve() or not path.name.startswith("resident.visual."):
        raise ValueError("C3_VISUAL_DIAGNOSTIC_PATH_REJECTED")
    if not 0 < path.stat().st_size <= 32 * 1024 * 1024:
        raise ValueError("C3_VISUAL_DIAGNOSTIC_SIZE_REJECTED")
    data = path.read_bytes()
    digest = sha256(data).hexdigest()
    if (len(data) != artifact.get("byte_size") or digest != artifact.get("sha256")
            or digest != images[0].get("png_sha256") or digest != images[0].get("sent_png_sha256")):
        raise ValueError("C3_VISUAL_DIAGNOSTIC_IMAGE_MISMATCH")
    return data


def run_window(args: argparse.Namespace, state_dir: Path) -> int:
    try:
        from PySide6.QtCore import QObject, QLockFile, QTimer, Qt, Signal
        from PySide6.QtGui import QFont, QImage, QPixmap
        from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QMainWindow, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QTextBrowser, QVBoxLayout, QWidget
        from automation_studio.ui_qt.global_hotkeys import (
            GlobalRuntimeHotkeyManager,
            RuntimeHotkeyPreferenceStore,
            display_runtime_hotkey_sequence,
            runtime_hotkey_binding_status,
            runtime_hotkey_bindings_from_configuration,
        )
    except Exception as exc:
        print(f"[FAIL] PySide6 is required for Resident conversation: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 4

    class Bridge(QObject):
        completed = Signal(object)
        cancel_completed = Signal(object)
        models_completed = Signal(object)
        chat_models_completed = Signal(object)
        session_completed = Signal(object)
        actuation_completed = Signal(object)
        skills_completed = Signal(object)
        runtime_control_completed = Signal(object)

    state_dir.mkdir(parents=True, exist_ok=True)
    stop_path = state_dir / CONVERSATION_STOP_FILENAME
    try:
        stop_path.unlink()
    except FileNotFoundError:
        pass

    app = QApplication.instance() or QApplication(sys.argv[:1])
    lock = QLockFile(str(state_dir / CONVERSATION_LOCK_FILENAME))
    lock.setStaleLockTime(0)
    if not lock.tryLock(50):
        print("[FAIL] KOYORI_RESIDENT_CONVERSATION_ALREADY_RUNNING", file=sys.stderr)
        return 5

    window = QMainWindow()
    window.setWindowTitle("コヨリ · 常驻对话")
    window.resize(720, 680)
    central = QWidget(window)
    window.setCentralWidget(central)
    layout = QVBoxLayout(central)
    layout.setContentsMargins(16, 16, 16, 16)
    layout.setSpacing(10)

    header = QFrame(central)
    header_layout = QVBoxLayout(header)
    title = QLabel("コヨリ  ●  常驻对话", header)
    brain_proposal = QPushButton("高层建议 / 技能执行", header)
    def show_brain_proposal():
        from automation_studio.ui_qt.widgets.brain_proposal_dialog import BrainProposalDialog
        dialog = BrainProposalDialog(state_dir, window)
        dialog.exec()
    brain_proposal.clicked.connect(show_brain_proposal)
    header_layout.addWidget(brain_proposal)
    title_font = QFont()
    title_font.setPointSize(13)
    title_font.setBold(True)
    title.setFont(title_font)
    status = QLabel("正在连接 Resident…", header)
    status.setWordWrap(True)
    identity_status = QLabel("Koyori 身份上下文：正在连接…", header)
    identity_status.setWordWrap(True)
    identity_status.setStyleSheet("color: #9fb5cc;")
    header_layout.addWidget(title)
    header_layout.addWidget(status)
    header_layout.addWidget(identity_status)

    chat_model_current = QLabel("普通聊天模型：正在连接…", header)
    chat_model_current.setWordWrap(True)
    header_layout.addWidget(chat_model_current)
    chat_model_row = QHBoxLayout()
    chat_model_select = QComboBox(header)
    chat_model_select.setObjectName("conversation_model_select")
    chat_model_select.setMinimumWidth(220)
    chat_models_refresh = QPushButton("读取聊天模型", header)
    chat_model_switch = QPushButton("确认切换", header)
    chat_model_manage = QPushButton("管理驻留模型", header)
    chat_model_manage.setObjectName("conversation_manage_resident_models")
    chat_model_switch.setEnabled(False)
    chat_model_row.addWidget(chat_model_select, 1)
    chat_model_row.addWidget(chat_models_refresh)
    chat_model_row.addWidget(chat_model_switch)
    chat_model_row.addWidget(chat_model_manage)
    header_layout.addLayout(chat_model_row)
    chat_model_select.setToolTip("只列出已注册本地 Provider 的已安装文本模型。切换保留历史，仅本次 Resident 有效。")
    chat_model_feedback = QLabel("选择仅在本次 Resident 生效；聊天历史会保留。", header)
    chat_model_feedback.setWordWrap(True)
    header_layout.addWidget(chat_model_feedback)
    chat_model_residency = QLabel("已选模型实际驻留：尚未读取", header)
    chat_model_residency.setObjectName("conversation_selected_model_residency")
    chat_model_residency.setWordWrap(True)
    header_layout.addWidget(chat_model_residency)
    resident_models_frame = QFrame(header)
    resident_models_layout = QVBoxLayout(resident_models_frame)
    resident_models_warning = QLabel("仅检查 Koyori 已知占用。无法确认其他 Ollama 程序是否正在使用模型；释放可能影响它们。", resident_models_frame)
    resident_models_warning.setWordWrap(True)
    resident_models_layout.addWidget(resident_models_warning)
    resident_models_row = QHBoxLayout()
    resident_model_select = QComboBox(resident_models_frame)
    resident_model_select.setObjectName("conversation_resident_model_select")
    resident_models_refresh = QPushButton("刷新驻留情况", resident_models_frame)
    resident_model_release = QPushButton("释放所选模型…", resident_models_frame)
    resident_model_release.setObjectName("conversation_release_resident_model")
    resident_models_row.addWidget(resident_model_select, 1)
    resident_models_row.addWidget(resident_models_refresh)
    resident_models_row.addWidget(resident_model_release)
    resident_models_layout.addLayout(resident_models_row)
    resident_models_feedback = QLabel("尚未读取 /api/ps。", resident_models_frame)
    resident_models_feedback.setWordWrap(True)
    resident_models_feedback.setTextFormat(Qt.PlainText)
    resident_models_layout.addWidget(resident_models_feedback)
    resident_models_frame.hide()
    header_layout.addWidget(resident_models_frame)
    session_row = QHBoxLayout()
    session_label = QLabel("当前为临时会话；正在核对持久会话支持。", header)
    session_label.setWordWrap(True)
    session_refresh = QPushButton("恢复 / 刷新会话", header)
    session_new = QPushButton("新会话", header)
    session_clear = QPushButton("清除此会话", header)
    item_capture = QCheckBox("单轮语义诊断", header)
    item_capture.setObjectName("conversation_item_capture")
    item_capture.setToolTip("仅下一轮记录意图类别、脱敏语义操作、目标别名、请求与回复哈希及观察分流，不记录聊天原文。默认关闭。")
    for widget, name in ((session_refresh, "conversation_session_refresh"), (session_new, "conversation_session_new"), (session_clear, "conversation_session_clear")):
        widget.setObjectName(name)
    session_row.addWidget(session_label, 1)
    for widget in (session_refresh, session_new, session_clear):
        session_row.addWidget(widget)
    session_row.addWidget(item_capture)
    header_layout.addLayout(session_row)
    history_row = QHBoxLayout()
    history_older = QPushButton("较早记录", header)
    history_newer = QPushButton("较新记录", header)
    history_latest = QPushButton("最新记录", header)
    history_retry = QPushButton("恢复失败草稿", header)
    history_retention = QLabel("历史按页显示；模型只读取有界近期消息与持续语义。", header)
    history_retention.setWordWrap(True)
    for widget, name in ((history_older, "conversation_history_older"), (history_newer, "conversation_history_newer"), (history_latest, "conversation_history_latest"), (history_retry, "conversation_history_retry")):
        widget.setObjectName(name)
        widget.setEnabled(False)
        history_row.addWidget(widget)
    history_row.addWidget(history_retention, 1)
    header_layout.addLayout(history_row)
    observation_row = QHBoxLayout()
    observe_bound_window = QPushButton("查看当前绑定窗口", header)
    observe_bound_window.setEnabled(False)
    observe_bound_window.setObjectName("conversation_observe_bound_window")
    observe_bound_window.setToolTip("用户主动请求一次只读观察；先核对目标，再单独确认。无需勾选“看屏幕 / 指定模型”。")
    observation_row.addWidget(observe_bound_window)
    observation_hint = QLabel("只读预览后单独确认；不保存会话语义，不授予输入权限。", header)
    observation_hint.setWordWrap(True)
    observation_row.addWidget(observation_hint, 1)
    header_layout.addLayout(observation_row)
    visual_diagnostic = QCheckBox("单轮图像诊断（仅无敏感测试窗口）", header)
    visual_diagnostic.setObjectName("conversation_visual_diagnostic")
    visual_diagnostic.setToolTip("仅下一次主动观察：核对模型收到的同一张窗口 PNG 和图像哈希。本地临时显示，不导出桌面或历史图像。")
    header_layout.addWidget(visual_diagnostic)
    session_facts = QPlainTextEdit(header)
    session_facts.setObjectName("conversation_formal_inventory")
    session_facts.setReadOnly(True)
    session_facts.setMaximumHeight(100)
    session_facts.setPlaceholderText("已保存的有效安排会显示在这里；模型回答不等于正式变更。")
    header_layout.addWidget(session_facts)
    semantic_review = QFrame(header)
    semantic_review.setObjectName("conversation_semantic_review")
    review_layout = QVBoxLayout(semantic_review)
    review_text = QPlainTextEdit(semantic_review)
    review_text.setObjectName("conversation_semantic_preview")
    review_text.setReadOnly(True)
    review_text.setMaximumHeight(160)
    review_layout.addWidget(review_text)
    review_buttons = QHBoxLayout()
    semantic_accept = QPushButton("确认保存这项会话变更", semantic_review)
    semantic_decline = QPushButton("不采纳，保持原样", semantic_review)
    semantic_accept.setObjectName("conversation_semantic_accept")
    semantic_decline.setObjectName("conversation_semantic_decline")
    review_buttons.addWidget(semantic_accept)
    review_buttons.addWidget(semantic_decline)
    review_layout.addLayout(review_buttons)
    semantic_review.hide()
    header_layout.addWidget(semantic_review)
    execution_fact = QLabel("本轮状态：尚无行动请求。", header)
    execution_fact.setWordWrap(True)
    header_layout.addWidget(execution_fact)
    submitted_run_fact = QLabel("", header)
    submitted_run_fact.setWordWrap(True)
    header_layout.addWidget(submitted_run_fact)

    preferences = _read_preferences(state_dir)
    model_row = QHBoxLayout()
    provider_label = QLabel("模型服务商", header)
    provider_select = QComboBox(header)
    provider_select.setMinimumWidth(150)
    model_label = QLabel("模型", header)
    model_select = QComboBox(header)
    model_select.setEditable(False)
    model_select.setMinimumWidth(220)
    model_select.setEnabled(False)
    refresh_models = QPushButton("刷新模型", header)
    refresh_models.setMinimumWidth(88)
    initial_provider = str(args.provider_id or preferences.get("provider_id", "") or "").strip()
    initial_model = str(args.model_id or preferences.get("model_id", "") or "").strip()
    if initial_provider:
        provider_select.addItem(initial_provider)
    if initial_model:
        model_select.addItem(initial_model, initial_model)
        model_select.setCurrentIndex(0)
    model_row.addWidget(provider_label)
    model_row.addWidget(provider_select)
    model_row.addSpacing(8)
    model_row.addWidget(model_label)
    model_row.addWidget(model_select, 1)
    model_row.addWidget(refresh_models)
    header_layout.addLayout(model_row)
    for _widget in (provider_label, provider_select, model_label, model_select, refresh_models):
        _widget.setVisible(False)
    layout.addWidget(header)

    memory_frame = QFrame(central)
    memory_layout = QVBoxLayout(memory_frame)
    memory_row = QHBoxLayout()
    memory_title = QLabel("记忆", memory_frame)
    memory_title_font = QFont()
    memory_title_font.setBold(True)
    memory_title.setFont(memory_title_font)
    memory_summary = QLabel("关于我的长期记忆 0 · Koyori 的任务经历 0 · 策略经验 0", memory_frame)
    memory_summary.setWordWrap(True)
    memory_details = QPushButton("查看", memory_frame)
    memory_details.setMinimumWidth(70)
    memory_row.addWidget(memory_title)
    memory_row.addWidget(memory_summary, 1)
    memory_row.addWidget(memory_details)
    memory_layout.addLayout(memory_row)

    memory_review_frame = QFrame(memory_frame)
    memory_review_layout = QVBoxLayout(memory_review_frame)
    memory_review_label = QLabel("Koyori 有一条待审核记忆候选。", memory_review_frame)
    memory_review_label.setWordWrap(True)
    memory_review_layout.addWidget(memory_review_label)
    memory_review_text = QPlainTextEdit(memory_review_frame)
    memory_review_text.setPlaceholderText("确认或修改要记住的内容…")
    memory_review_text.setMaximumHeight(72)
    memory_review_layout.addWidget(memory_review_text)
    memory_review_hint = QLabel(
        "选择“关于我的长期记忆”会写入现有 UserMemory；选择“Koyori 的任务经历”会写入现有 EC4 经历。"
        "策略经验只来自既有已验证/已审核策略链，聊天提议不会直接写入。",
        memory_review_frame,
    )
    memory_review_hint.setWordWrap(True)
    memory_review_hint.setStyleSheet("color: #9fb5cc;")
    memory_review_layout.addWidget(memory_review_hint)
    memory_review_buttons = QHBoxLayout()
    remember_user = QPushButton("记为关于我的长期记忆", memory_review_frame)
    remember_task = QPushButton("记为 Koyori 的任务经历", memory_review_frame)
    reject_memory = QPushButton("这次不记", memory_review_frame)
    memory_review_buttons.addWidget(remember_user)
    memory_review_buttons.addWidget(remember_task)
    memory_review_buttons.addWidget(reject_memory)
    memory_review_layout.addLayout(memory_review_buttons)
    memory_review_frame.setVisible(False)
    memory_layout.addWidget(memory_review_frame)
    layout.addWidget(memory_frame)

    skills_frame = QFrame(central)
    skills_layout = QVBoxLayout(skills_frame)
    skills_row = QHBoxLayout()
    skills_title = QLabel("我会做什么", skills_frame)
    skills_title_font = QFont()
    skills_title_font.setBold(True)
    skills_title.setFont(skills_title_font)
    skills_summary = QLabel("已学技能：点击查看；普通聊天会先只读检查是否已经学会。", skills_frame)
    skills_summary.setWordWrap(True)
    skills_details = QPushButton("查看", skills_frame)
    skills_details.setMinimumWidth(70)
    skills_row.addWidget(skills_title)
    skills_row.addWidget(skills_summary, 1)
    skills_row.addWidget(skills_details)
    skills_layout.addLayout(skills_row)

    installed_skill_action_frame = QFrame(skills_frame)
    installed_skill_action_layout = QVBoxLayout(installed_skill_action_frame)
    installed_skill_action_label = QLabel("", installed_skill_action_frame)
    installed_skill_action_label.setWordWrap(True)
    installed_skill_action_layout.addWidget(installed_skill_action_label)
    installed_skill_action_buttons = QHBoxLayout()
    installed_skill_execute = QPushButton("执行已学技能", installed_skill_action_frame)
    installed_skill_continue_chat = QPushButton("继续当普通聊天", installed_skill_action_frame)
    installed_skill_dismiss = QPushButton("这次不做", installed_skill_action_frame)
    installed_skill_action_buttons.addWidget(installed_skill_execute)
    installed_skill_action_buttons.addWidget(installed_skill_continue_chat)
    installed_skill_action_buttons.addWidget(installed_skill_dismiss)
    installed_skill_action_layout.addLayout(installed_skill_action_buttons)
    installed_skill_action_frame.setVisible(False)
    skills_layout.addWidget(installed_skill_action_frame)
    layout.addWidget(skills_frame)

    actuation_frame = QFrame(central)
    actuation_layout = QVBoxLayout(actuation_frame)
    actuation_title = QLabel("教学执行环境（只绑定，不会自动执行）", actuation_frame)
    actuation_title_font = QFont()
    actuation_title_font.setBold(True)
    actuation_title.setFont(actuation_title_font)
    actuation_layout.addWidget(actuation_title)
    actuation_row = QHBoxLayout()
    seed_path_edit = QLineEdit(actuation_frame)
    seed_path_edit.setPlaceholderText("选择一个已保存的教学执行环境…")
    seed_path_edit.setReadOnly(True)
    choose_seed = QPushButton("选择执行环境", actuation_frame)
    execution_mode_select = QComboBox(actuation_frame)
    for _execution_mode in sorted(
        SUPPORTED_TEACHING_EXECUTION_MODES,
        key=lambda item: (
            bool(teaching_execution_mode_profile(item).get("real_input_confirmation_required", False)),
            item,
        ),
    ):
        _mode_profile = teaching_execution_mode_profile(_execution_mode)
        execution_mode_select.addItem(
            str(_mode_profile.get("display_label", _execution_mode) or _execution_mode),
            _execution_mode,
        )
    bind_actuation = QPushButton("绑定上下文", actuation_frame)
    clear_actuation = QPushButton("清除", actuation_frame)
    actuation_row.addWidget(seed_path_edit, 1)
    actuation_row.addWidget(choose_seed)
    actuation_row.addWidget(execution_mode_select)
    actuation_row.addWidget(bind_actuation)
    actuation_row.addWidget(clear_actuation)
    actuation_layout.addLayout(actuation_row)
    actuation_status = QLabel("未绑定。真实输入模式只选择执行上下文，不代表本轮已授权输入。", actuation_frame)
    actuation_status.setWordWrap(True)
    actuation_layout.addWidget(actuation_status)
    choose_seed.setEnabled(False)
    execution_mode_select.setEnabled(False)
    bind_actuation.setEnabled(False)
    clear_actuation.setEnabled(False)
    layout.addWidget(actuation_frame)

    learning_handoff_frame = QFrame(central)
    learning_handoff_layout = QHBoxLayout(learning_handoff_frame)
    learning_handoff_label = QLabel(
        "当前教学已经有一个可精确定位的人工审核步骤。",
        learning_handoff_frame,
    )
    learning_handoff_label.setWordWrap(True)
    learning_handoff_button = QPushButton("前往当前审核", learning_handoff_frame)
    learning_handoff_button.setMinimumWidth(150)
    learning_handoff_layout.addWidget(learning_handoff_label, 1)
    learning_handoff_layout.addWidget(learning_handoff_button)
    learning_handoff_frame.setVisible(False)
    layout.addWidget(learning_handoff_frame)

    transcript = QTextBrowser(central)
    transcript.setOpenExternalLinks(False)
    transcript.document().setMaximumBlockCount(MAX_UI_TRANSCRIPT_BLOCKS)
    transcript.setPlaceholderText("直接聊天时会使用コヨリ自己的 Persona、自我信息与已批准用户记忆；不会因为切到教学就换成另一个‘角色’。\n需要看屏幕或临时指定模型时再勾选“看屏幕 / 指定模型”；教学时会结合当前进度理解你的话，真实电脑输入仍逐次确认。")
    layout.addWidget(transcript, 1)

    input_box = QPlainTextEdit(central)
    input_box.setPlaceholderText("跟コヨリ说点什么…")
    input_box.setMaximumHeight(110)
    layout.addWidget(input_box)

    row = QHBoxLayout()
    teaching_mode = QCheckBox("教学模式", central)
    teaching_mode.setChecked(False)
    teaching_mode.setToolTip("还是同一个 Koyori；我会结合当前教学状态理解你这一句话。需要真实电脑输入时仍会逐次向你确认。")
    consultation_mode = QCheckBox("看屏幕 / 指定模型", central)
    consultation_mode.setChecked(False)
    consultation_mode.setToolTip("临时进入现有只读视觉咨询；仅这一模式显示 Provider / 模型选择，不改变 Koyori 的身份或长期记忆。")
    safety = QLabel("聊天 · Koyori 身份上下文 · 不会自动操作电脑", central)
    read_aloud = QCheckBox("朗读回复（本地 TTS）", central)
    read_aloud.setChecked(False)
    stop_reply = QPushButton("停止回复", central)
    stop_reply.setMinimumWidth(88)
    stop_reply.setEnabled(False)
    send = QPushButton("发送", central)
    send.setMinimumWidth(110)
    send.setEnabled(False)
    row.addWidget(teaching_mode)
    row.addWidget(consultation_mode)
    row.addWidget(safety, 1)
    row.addWidget(read_aloud)
    row.addWidget(stop_reply)
    row.addWidget(send)
    layout.addLayout(row)

    runtime_safety_row = QHBoxLayout()
    runtime_safety_label = QLabel(
        "运行安全 · 当前没有 Resident 运行中的任务",
        central,
    )
    runtime_safety_label.setWordWrap(True)
    runtime_stop = QPushButton("停止当前运行", central)
    runtime_stop.setMinimumWidth(110)
    runtime_stop.setEnabled(False)
    runtime_cancel = QPushButton("取消当前运行", central)
    runtime_cancel.setMinimumWidth(110)
    runtime_cancel.setEnabled(False)
    runtime_safety_row.addWidget(runtime_safety_label, 1)
    runtime_safety_row.addWidget(runtime_stop)
    runtime_safety_row.addWidget(runtime_cancel)
    layout.addLayout(runtime_safety_row)

    bridge = Bridge()
    history: list[dict[str, str]] = []
    consultation_history: list[dict[str, str]] = []
    busy = {"value": False}
    catalog_state = {"loading": False, "provider": "", "generation": 0, "entries": {}}
    identity_state = {"available": False, "provider_id": "", "model_id": "", "persona_revision": 0, "self_fact_count": 0, "admitted_user_fact_count": 0}
    residency_state = {"open":False, "models":None, "blocked":False}
    conversation_trace: dict[str, Any] = {}
    diagnostic_windows: list[Any] = []
    session_state = {"supported": False, "available": True, "ready": True, "loading": False,
                     "session_id": "", "revision": 0, "generation": 0, "owner_epoch": "", "clear_token": ""}
    brain_interaction_state = {
        "cursor": 0,
        "pending_user_query": {},
        "pending_memory_review": {},
        "review_editor_event_id": "",
    }
    memory_product_state: dict[str, Any] = {}
    installed_skill_state: dict[str, Any] = {"catalog": {}, "pending": {}}
    learning_review_handoff_state: dict[str, Any] = {}
    current_request = {"generation": 0, "cancel_requested": False, "mode": "koyori_chat", "teaching_ack": ""}
    actuation_binding_state = {"busy": False, "session_id": "", "context_revision": 0, "context_ref": ""}
    runtime_safety_state = {
        "active_run_id": "",
        "run_thread_alive": False,
        "command_busy": False,
    }
    last_expression_receipt: dict[str, Any] = {}
    auxiliary_surface_id = f"resident.conversation.surface.{os.getpid()}"
    expression_dispatcher = ExpressionDispatcher()
    expression_arbitrator = ExpressionArbitrator(expression_dispatcher)
    expression_dispatcher.register_channel(
        FrontendTextExpressionChannel(lambda expression: append_message("assistant", expression.text))
    )
    tts_provider = WindowsPowerShellSapiTTSProvider()
    speech_manager = SpeechLifecycleManager(tts_provider) if tts_provider.is_available() else None
    if speech_manager is not None:
        expression_dispatcher.register_channel(SpeechTTSExpressionChannel(speech_manager))
        read_aloud.setToolTip("使用 Windows 本地 System.Speech；同一时间只朗读一条，可随时关闭以取消。")
    else:
        read_aloud.setEnabled(False)
        read_aloud.setToolTip("当前系统没有可用的 Windows 本地 TTS provider。")

    def selected_model_id() -> str:
        data = model_select.currentData()
        return str(data if data not in (None, "") else model_select.currentText()).strip()

    def find_model_index(model_id: str) -> int:
        target = str(model_id or "").strip()
        for index in range(model_select.count()):
            data = model_select.itemData(index)
            if str(data if data not in (None, "") else model_select.itemText(index)).strip() == target:
                return index
        return -1

    def model_entry_label(entry: Mapping[str, Any]) -> str:
        model_id = str(entry.get("model_id", "") or "").strip()
        known = bool(entry.get("capabilities_known", False))
        if not known:
            return f"{model_id}  · 能力未知"
        labels: list[str] = []
        if bool(entry.get("supports_text", False)):
            labels.append("文本")
        if bool(entry.get("supports_vision", False)):
            labels.append("视觉")
        if bool(entry.get("supports_thinking", False)):
            labels.append("思考")
        if bool(entry.get("supports_tools", False)):
            labels.append("工具")
        if not labels:
            labels.append("非对话")
        return f"{model_id}  · {' · '.join(labels)}"

    def selected_model_capability_text() -> str:
        model_id = selected_model_id()
        entry = dict(catalog_state.get("entries", {}).get(model_id, {}) or {})
        if not entry:
            return "能力未知"
        if not bool(entry.get("capabilities_known", False)):
            return "能力未知"
        return "视觉可用" if bool(entry.get("supports_vision", False)) else "仅文本"

    def present_koyori_expression(
        text: str,
        *,
        kind: ExpressionKind = ExpressionKind.REPLY,
        priority: int = 20,
        source_refs: tuple[str, ...] = (),
    ) -> dict[str, Any]:
        preferred_channels = ["frontend.text"]
        if read_aloud.isChecked() and speech_manager is not None:
            preferred_channels.append(SPEECH_TTS_CHANNEL_ID)
        expression = KoyoriExpression.create(
            kind=kind,
            text=text,
            priority=priority,
            preferred_channels=tuple(preferred_channels),
            source_refs=source_refs,
        )
        receipt = expression_arbitrator.submit(expression).to_dict()
        last_expression_receipt.clear()
        last_expression_receipt.update(receipt)
        return receipt

    def set_busy(value: bool, message: str = "") -> None:
        busy["value"] = bool(value)
        model_ready = (
            str(catalog_state.get("provider", "") or "") == provider_select.currentText().strip()
            and model_select.count() > 0
        )
        teaching_enabled = teaching_mode.isChecked()
        consultation_enabled = consultation_mode.isChecked()
        identity_ready = bool(identity_state.get("available", False))
        normal_mode = (not consultation_enabled) and (not teaching_enabled)
        session_facts.setVisible(normal_mode and session_state["supported"])
        semantic_review.setVisible(normal_mode and bool(session_state.get("semantic_proposal")))
        review_ready = not value and session_state["ready"] and bool(session_state.get("semantic_proposal"))
        semantic_accept.setEnabled(review_ready)
        semantic_decline.setEnabled(review_ready)
        for widget in (chat_model_current, chat_model_select, chat_models_refresh, chat_model_switch, chat_model_manage, chat_model_residency,
                       chat_model_feedback, execution_fact, submitted_run_fact, session_label, session_refresh, session_new, session_clear, item_capture,
                       history_older, history_newer, history_latest, history_retry, history_retention):
            widget.setVisible(normal_mode)
        chat_model_select.setEnabled((not value) and normal_mode)
        chat_models_refresh.setEnabled((not value) and normal_mode)
        chat_model_switch.setEnabled((not value) and normal_mode and chat_model_select.count() > 0)
        management_supported = bool(identity_state.get("residency_management_supported"))
        chat_model_manage.setEnabled((not value) and normal_mode and management_supported)
        resident_models_frame.setVisible(normal_mode and residency_state["open"])
        resident_models_refresh.setEnabled((not value) and normal_mode and management_supported)
        resident_model_select.setEnabled(not value)
        resident_model_release.setEnabled((not value) and normal_mode and management_supported
            and residency_state["models"] is not None and not residency_state["blocked"] and resident_model_select.count() > 0)
        session_refresh.setEnabled((not value) and normal_mode)
        item_capture.setEnabled((not value) and normal_mode and session_state["supported"])
        session_new.setEnabled((not value) and normal_mode and session_state["supported"] and session_state["ready"])
        session_clear.setEnabled((not value) and normal_mode and session_state["supported"] and (session_state["ready"] or bool(session_state.get("clear_token"))))
        history_retry.setEnabled((not value) and normal_mode and bool(session_state.get("retry_turn")))
        observe_bound_window.setEnabled((not value) and normal_mode and identity_ready and session_state["ready"]
            and bool(identity_state.get("explicit_observation_supported")))
        visual_diagnostic.setEnabled(observe_bound_window.isEnabled() and bool(identity_state.get("visual_diagnostic_supported")))
        send.setEnabled(
            (not value)
            and (
                teaching_enabled
                or (consultation_enabled and model_ready)
                or normal_mode
            )
        )
        stop_reply.setEnabled(
            bool(value)
            and str(current_request.get("mode", "koyori_chat")) in {"consult", "koyori_chat", "chat_model_select", "observation_result"}
        )
        input_box.setEnabled(not value)
        if normal_mode and session_state["supported"] and (not session_state["ready"] or not identity_state.get("semantic_review_supported")):
            send.setEnabled(False)
        teaching_mode.setEnabled(not value)
        consultation_mode.setEnabled(not value)
        provider_select.setEnabled((not value) and consultation_enabled)
        model_select.setEnabled((not value) and consultation_enabled and model_ready)
        refresh_models.setEnabled(
            (not value)
            and consultation_enabled
            and (not bool(catalog_state.get("loading", False)))
        )
        pending_memory = bool(brain_interaction_state.get("pending_memory_review", {}))
        memory_details.setEnabled(not value)
        memory_review_text.setEnabled((not value) and pending_memory)
        remember_user.setEnabled((not value) and pending_memory)
        remember_task.setEnabled((not value) and pending_memory)
        reject_memory.setEnabled((not value) and pending_memory)
        pending_skill = bool(installed_skill_state.get("pending", {}))
        selected_skill = (
            dict(installed_skill_state.get("pending", {}).get("skill", {}) or {})
            if pending_skill
            else {}
        )
        skills_details.setEnabled(not value)
        installed_skill_execute.setEnabled(
            (not value)
            and pending_skill
            and (bool(selected_skill.get("currently_reusable_candidate", False)) or
                 (installed_skill_state.get("pending",{}).get("kind") == "observation"
                  and bool(installed_skill_state["pending"].get("window_lease"))))
        )
        installed_skill_continue_chat.setEnabled((not value) and pending_skill)
        installed_skill_dismiss.setEnabled((not value) and pending_skill)
        if message:
            status.setText(message)
        _write_status(
            state_dir,
            process_state="RUNNING",
            connected=True,
            busy=value,
            expression_receipt=last_expression_receipt,
            conversation_diagnostics=conversation_trace,
            session_status=session_state,
        )

    def apply_runtime_safety_projection(active_run_id: str, run_thread_alive: bool) -> None:
        active = str(active_run_id or "").strip()
        runtime_safety_state["active_run_id"] = active
        runtime_safety_state["run_thread_alive"] = bool(run_thread_alive)
        command_busy = bool(runtime_safety_state.get("command_busy", False))
        enabled = bool(active) and not command_busy
        runtime_stop.setEnabled(enabled)
        runtime_cancel.setEnabled(enabled)
        if command_busy:
            runtime_safety_label.setText("运行安全 · 正在向现有 Resident 请求停止/取消当前运行…")
        elif active:
            runtime_safety_label.setText(
                "运行安全 · Resident 当前有运行中的任务；可随时停止或取消，"
                "不会依赖 Automation Studio 主窗口。"
            )
        else:
            runtime_safety_label.setText("运行安全 · 当前没有 Resident 运行中的任务")

    def runtime_safety_worker(command: str, source: str) -> None:
        try:
            result = request_active_resident_run_command(
                state_dir,
                command=command,
                reason=f"resident conversation runtime safety control:{source}",
                timeout_s=2.0,
            )
            bridge.runtime_control_completed.emit(
                {"ok": True, "command": command, "source": source, "result": result}
            )
        except Exception as exc:
            bridge.runtime_control_completed.emit(
                {
                    "ok": False,
                    "command": command,
                    "source": source,
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )

    def request_runtime_safety_command(command: str, source: str = "button") -> None:
        normalized = str(command or "").strip().lower()
        if normalized not in {"stop", "cancel"}:
            return
        if bool(runtime_safety_state.get("command_busy", False)):
            return
        runtime_safety_state["command_busy"] = True
        apply_runtime_safety_projection(
            str(runtime_safety_state.get("active_run_id", "") or ""),
            bool(runtime_safety_state.get("run_thread_alive", False)),
        )
        threading.Thread(
            target=runtime_safety_worker,
            args=(normalized, source),
            name=f"koyori-conversation-runtime-{normalized}",
            daemon=True,
        ).start()

    def runtime_control_completed(payload: Mapping[str, Any]) -> None:
        runtime_safety_state["command_busy"] = False
        result = payload.get("result", {})
        result = dict(result) if isinstance(result, Mapping) else {}
        if payload.get("ok") is not True:
            has_active = bool(runtime_safety_state.get("active_run_id"))
            runtime_stop.setEnabled(has_active)
            runtime_cancel.setEnabled(has_active)
            runtime_safety_label.setText(
                "运行安全 · 无法联系 Resident："
                + str(payload.get("error", "unknown error") or "unknown error")
            )
            return
        if result.get("ok") is not True:
            runtime_safety_label.setText(
                "运行安全 · 停止/取消请求没有被 Resident 接受："
                + str(result.get("reason", "RUN_COMMAND_FAILED") or "RUN_COMMAND_FAILED")
            )
            runtime_stop.setEnabled(bool(runtime_safety_state.get("active_run_id")))
            runtime_cancel.setEnabled(bool(runtime_safety_state.get("active_run_id")))
            return
        if result.get("active_run_found") is not True:
            apply_runtime_safety_projection("", False)
            return
        command = str(payload.get("command", "") or "")
        action = "取消" if command == "cancel" else "停止"
        runtime_safety_label.setText(
            f"运行安全 · 已向现有 Resident 请求{action}当前运行；正在等待终态清理。"
        )
        runtime_stop.setEnabled(False)
        runtime_cancel.setEnabled(False)

    def append_message(role: str, text: str) -> None:
        label = "你" if role == "user" else ("屏幕咨询" if role == "consultation" else "コヨリ")
        safe = str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\n", "<br>")
        transcript.append(f"<p><b>{label}</b><br>{safe}</p>")

    def identity_chat_worker(
        text: str,
        history_snapshot: list[dict[str, str]],
        generation: int,
    ) -> None:
        try:
            client = ResidentLocalControlClient(
                state_dir,
                timeout_s=max(5.0, int(args.timeout_ms) / 1000.0 + 5.0),
            )
            response = client.request(
                CONTROL_KOYORI_CHAT,
                {
                    "user_text": text,
                    "conversation_history": history_snapshot[-MAX_UI_HISTORY_TURNS:],
                    "user_scope_id": "local_owner",
                    **({"capture_item_diagnostics": True}
                       if current_request.get("capture_item_diagnostics") else {}),
                    **({"session_id": current_request.get("session_id"), "expected_revision": current_request.get("session_revision"),
                        "client_turn_id": current_request.get("client_turn_id", ""), "retry_request_id": current_request.get("retry_request_id", "")}
                       if session_state["supported"] else {}),
                },
            )
            bridge.completed.emit({
                "ok": True,
                "response": response,
                "user_text": text,
                "generation": generation,
                "mode": "koyori_chat",
            })
        except Exception as exc:
            bridge.completed.emit({
                "ok": False,
                "error": f"{type(exc).__name__}: {exc}",
                "user_text": text,
                "generation": generation,
                "mode": "koyori_chat",
            })

    def chat_model_worker(operation: str, body: dict[str, Any]) -> None:
        try:
            response = ResidentLocalControlClient(state_dir, timeout_s=max(40.0, int(args.timeout_ms) / 1000.0 + 15)).request(operation, body)
            bridge.chat_models_completed.emit({"operation": operation, "response": response})
        except Exception as exc:
            bridge.chat_models_completed.emit({"operation": operation, "error": f"{type(exc).__name__}: {exc}"})

    history_view = {"cursor": None, "next": None, "stack": []}

    def render_history(page: Mapping[str, Any]) -> None:
        transcript.document().setMaximumBlockCount(0)  # Bounded by 16 persisted turns, not text blocks.
        transcript.clear()
        for message in page.get("messages", []):
            stamp = time.strftime("%m-%d %H:%M", time.localtime(message.get("at_ms", 0) / 1000))
            suffix = "\n（仅本轮回复；语义更新未保存，没有行动提议）" if message["role"] == "assistant" and message.get("status") != "SUCCEEDED" else ""
            if message["role"] == "user" and message.get("status") not in {"SUCCEEDED", "PENDING"}:
                suffix = f"\n（{message.get('status')} · {message.get('failure_code') or '旧记录未保留细分原因'}）"
            if message["role"] == "assistant" and message.get("semantic_pending"):
                suffix += "\n（模型理解/提议；等待确认，尚未成为有效变更）"
            elif message["role"] == "assistant" and message.get("semantic_reason") in {"C2_SEMANTIC_PROPOSAL_DECLINED","C2_SEMANTIC_PROPOSAL_SUPERSEDED"}:
                suffix += "\n（模型提议未采纳；正式状态保持原样）"
            elif message["role"] == "assistant":
                suffix += "\n（自然回复；当前有效安排以正式保存清单为准）"
            append_message(message["role"], f"[{stamp} · 第 {message['sequence']} 轮]\n" + message["content"] + suffix)
        history_view.update(cursor=page.get("before_sequence"), next=page.get("next_before_sequence"))
        history_older.setEnabled(history_view["next"] is not None)
        history_newer.setEnabled(bool(history_view["stack"]))
        history_latest.setEnabled(True)
        history_retention.setText(f"保留 {page.get('retained_turns', 0)} 轮，每页最多 16 轮。超过 128 轮仅淘汰最早原文；"
            f"已淘汰 {page.get('trimmed_turns', 0)} 轮，已保存的有效语义约束继续保留。分页不扩大模型上下文。")

    def page_history(direction: str) -> None:
        if busy["value"] or not session_state["ready"]:
            return
        if direction == "older":
            cursor = history_view["next"]
            if cursor is None:
                return
            stack = [*history_view["stack"], history_view["cursor"]]
        elif direction == "newer":
            if not history_view["stack"]:
                return
            stack = history_view["stack"][:-1]
            cursor = history_view["stack"][-1]
        else:
            cursor, stack = None, []
        request_session(history_only=True, cursor=cursor, stack=stack)

    def request_session(*, reset: bool = False, clear: bool = False, history_only: bool = False,
                        cursor: int | None = None, stack: list | None = None) -> None:
        if busy["value"]:
            return
        if session_state["supported"] and not identity_state.get("semantic_review_supported"):
            status.setText("请正常重启现有 Resident 以启用会话变更确认；不会发送模型请求。")
            return
        if reset and QMessageBox.question(window, "清除会话" if clear else "开始新会话",
                "将替换当前会话的持久上下文和保留历史，之后不会再恢复它。长期用户记忆与任务记录不受影响。继续？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        session_state["generation"] += 1
        generation = session_state["generation"]
        operation = CONTROL_KOYORI_CHAT_SESSION_RESET if reset else CONTROL_KOYORI_CHAT_SESSION_OPEN
        body = {"user_scope_id": "local_owner"}
        if history_only:
            operation = CONTROL_KOYORI_CHAT_SESSION_HISTORY
            body.update(session_id=session_state["session_id"], before_sequence=cursor)
        if reset:
            current_request["generation"] += 1
            current_request["semantic_candidate"] = {}
            installed_skill_state["pending"] = {}
            installed_skill_action_frame.setVisible(False)
            body.update(session_id=session_state["session_id"], expected_revision=session_state["revision"],
                        confirmed=True, clear_token=session_state.get("clear_token", ""))
        session_state["loading"] = True
        set_busy(True, "正在清除当前会话…" if reset else "正在恢复当前会话…")
        def work():
            try:
                response = ResidentLocalControlClient(state_dir, timeout_s=5).request(operation, body)
                bridge.session_completed.emit({"generation": generation, "reset": reset, "response": response,
                                               "history_only": history_only, "stack": stack or []})
            except Exception:
                bridge.session_completed.emit({"generation": generation, "error": "C2_SESSION_CONNECTION_UNAVAILABLE"})
        threading.Thread(target=work, name="koyori-conversation-session", daemon=True).start()

    def session_completed(payload: object) -> None:
        data = dict(payload) if isinstance(payload, Mapping) else {}
        if data.get("generation") != session_state["generation"]:
            return
        session_state["loading"] = False
        response = dict(data.get("response", {}) or {})
        result = dict(response.get("result", {}) or {})
        if data.get("history_only"):
            if response.get("ok") is True and result.get("session_id") == session_state["session_id"]:
                history_view["stack"] = data.get("stack", [])
                render_history(result)
            else:
                status.setText("历史读取失败或会话已变化，请刷新；已有记录未被删除。")
            set_busy(False)
            return
        if data.get("error") or response.get("ok") is not True:
            session_state.update(ready=False, available=False)
            from automation_studio.conversation_session import failure_code
            code = failure_code(response.get("reason") or data.get("error") or "C2_SESSION_CONNECTION_UNAVAILABLE")
            if data.get("decision") and code == CONTROL_INVALID_PAYLOAD:
                # Transport wraps Owner ValueErrors; show only its bounded machine code.
                owner_code = failure_code(result.get("detail"))
                if owner_code.startswith("C2_"):
                    code = owner_code
            session_label.setText(("会话决定未提交" if data.get("decision") else "会话未恢复")
                + f" · {code}；已有有效内容保留，请刷新后继续；没有执行。")
        elif result.get("supported") is not True:
            session_state.update(supported=False, ready=True, available=True)
            session_label.setText("当前服务仅支持临时会话，关闭后不会恢复；没有写入长期记忆。")
        elif result.get("available") is not True:
            session_state.update(supported=True, ready=False, available=False, clear_token=result.get("clear_token", ""))
            session_label.setText("持久会话读取失败；已停止本轮聊天。可重试刷新，或明确清除损坏会话。")
        else:
            session_state.update(supported=True, ready=True, available=True, session_id=result["session_id"], revision=result["revision"], clear_token="")
            session_state["retry_turn"] = result.get("retry_turn")
            session_state["storage_path"] = str(result.get("storage_path", ""))
            history[:] = [dict(m) for m in result.get("recent_messages", [])][-MAX_UI_HISTORY_TURNS:]
            if "history_page" in result:
                history_view["stack"] = []
                render_history(result["history_page"])
            else:
                transcript.clear()
                for message in history:
                    append_message(message["role"], message["content"])
            label = "已开始新会话 / 已清除原上下文" if data.get("reset") else ("已恢复上次会话" if result.get("restored") else "新会话已准备好")
            if data.get("reset"):
                session_state.pop("notice", None)
                current_request.pop("retry_text", None)
            elif session_state.get("notice"):
                label = session_state["notice"]
            session_label.setText(label + f" · 修订 {result['revision']} · 仅会话上下文，不是长期记忆。")
            session_label.setText(session_label.text() + f" · 有效语义 {result.get('semantic_state', {}).get('active_items', 0)} 项")
            show_session_budget(result)
            if session_state.get("unsaved_reply"):
                unsaved = session_state.pop("unsaved_reply")
                if unsaved["session_id"] == session_state["session_id"]:
                    append_message("assistant", "（仅本窗口回复 · 持久保存失败，语义未保存）\n" + unsaved["text"])
            current_request["semantic_candidate"] = {}
            installed_skill_state["pending"] = {}
            installed_skill_action_frame.setVisible(False)
        set_busy(False)

    def show_session_budget(receipt: Mapping[str, Any]) -> None:
        def inventory_text(rows):
            kinds = {"PLAN":"计划","CONSTRAINT":"条件","PROHIBITION":"限制","CONTEXT":"上下文"}
            return "\n".join(f"安排 {i['topic_number']} · {i['topic_title']} · {kinds[i['kind']]} · {i['content']}" +
                ("（Assistant 暂定建议）" if i["source_role"]=="assistant" else "") for i in rows) or "（无有效安排）"
        session_facts.setPlainText("正式保存的有效清单（不是执行授权）：\n" + inventory_text(receipt.get("active_inventory", [])))
        proposal = receipt.get("semantic_proposal")
        session_state["semantic_proposal"] = proposal
        semantic_review.setVisible(bool(proposal))
        if proposal:
            operations = {"ADD":"新增","REMOVE":"撤回","REPLACE":"修改"}
            effects = "\n".join(f"{operations[e['operation']]} · 安排 {e['topic_number']} · {e['topic_title']}：{e['before']} → {e['after'] or '（退出有效清单）'}"
                                for e in proposal["effects"])
            topics = "\n".join(f"安排 {t['topic_number']} · {t['title']} → {'有效' if t['status']=='OPEN' else '退出有效清单'}" for t in proposal["topic_changes"])
            review_text.setPlainText("待确认的模型提议；请核对目标、时间与数量。继续聊天会放弃此提议。\n" + effects + "\n" + topics + "\n\n当前：\n" +
                inventory_text(proposal["before"]) + "\n\n确认后：\n" + inventory_text(proposal["after"]))
        budget = dict(receipt.get("model_context_budget", receipt.get("budget", {})) or {})
        timing = "最近一次回复读取" if "model_context_budget" in receipt else "恢复后可用近期消息"
        session_label.setToolTip("当前会话保存位置：" + session_state.get("storage_path", "")
            + "\n保留最近 128 轮原始对话及有来源的持续上下文；新建或清除会替换当前会话，不写入长期记忆。"
            + f"\n{timing} {budget.get('recent_messages', 0)} 条；{budget.get('older_messages_not_in_raw_context', 0)} 条较早消息不以全文输入。"
            + f"\n每轮至多 8 条近期消息 / 8000 字符，加 8000 字符持续语义上下文；已裁剪 {budget.get('earlier_raw_events_trimmed', 0)} 轮早期原文。")
        semantic = dict(receipt.get("semantic_state", {}) or {})
        proof = dict(semantic.get("last_receipt", {}) or {})
        if proof:
            brief = {"C2_SEMANTIC_CHANGES_APPLIED":"语义已提交", "C2_NO_SEMANTIC_CHANGES":"本轮无语义变更",
                     "C2_CLARIFICATION_REQUIRED":"需澄清，既有事实已保留",
                     "C2_SEMANTIC_CONFIRMATION_REQUIRED":"等待确认，尚未写入有效安排",
                     "C2_SEMANTIC_PROPOSAL_DECLINED":"未采纳，原样保留"}.get(proof.get("reason"), "语义未提交")
            session_label.setText(session_label.text() + f" · {proof.get('status')} · {brief}")
        items = [i for i in semantic.get("items", []) if i.get("status") != "WITHDRAWN"]
        session_label.setToolTip(session_label.toolTip()
            + f"\n正式语义状态：有效 {semantic.get('active_items', 0)} 项，撤回 {semantic.get('withdrawn_items', 0)} 项；"
            + f"上次实际语义提交修订 {semantic.get('last_semantic_commit_revision') or '尚无'}。"
            + f"\n本轮回执 {proof.get('status', '旧记录无回执')}；原文/回执修订 {proof.get('committed_revision', '无')}；"
            + f"原因 {proof.get('reason', '旧记录未保存原因')}；"
            + f"用户来源 {proof.get('user_source_ref', '无')}。"
            + "\n已保存的模型解释（仅会话上下文，不是执行授权；至多展示8项）：\n"
            + "\n".join(f"{i['kind']} · {i['content'][:120]}" for i in items[:8]))

    def recover_failed_chat(user_text: str, *, reason: str = "", detail: str = "", reply: str = "") -> None:
        if session_state["supported"]:
            if not reply and not input_box.toPlainText().strip():
                input_box.setPlainText(user_text)
            current_request["retry_text"] = "" if reply else user_text
            problem = "会话上下文容量不足" if "BUDGET" in reason or "BUDGET" in detail else (
                "模型已回复，但语义更新未保存" if reply else "模型没有有效回复")
            session_state["notice"] = f"{problem} · {reason} · {detail}。已保留既有会话；没有行动提议或执行。"
            session_label.setText(session_state["notice"])
            request_session()

    def update_selected_residency() -> None:
        models = residency_state["models"]
        if models is None:
            text = "尚未读取或状态已变化，请刷新驻留情况"
        elif identity_state.get("model_id") in {m["model_id"] for m in models}:
            text = "已驻留（最近一次 /api/ps 读取）"
        else:
            text = "当前未驻留（最近读取）；模型仍已选择，下次聊天将按正常准入加载"
        chat_model_residency.setText("已选模型实际驻留：" + text)

    def request_resident_models() -> None:
        if busy["value"]:
            return
        residency_state["open"] = True
        current_request["mode"] = "resident_models"
        set_busy(True, "正在读取本地 Ollama 实际驻留模型…")
        threading.Thread(target=chat_model_worker, args=(CONTROL_KOYORI_CHAT_RESIDENT_MODELS, {}),
            name="koyori-resident-models", daemon=True).start()

    def release_resident_model() -> None:
        model = resident_model_select.currentData()
        if busy["value"] or not isinstance(model, str) or residency_state["models"] is None or residency_state["blocked"]:
            return
        if QMessageBox.question(window, "确认释放 Ollama 驻留模型",
                f"释放 {model} 的驻留内存？\n\n无法确认其他 Ollama 程序是否正在使用它，释放可能影响这些程序。"
                "\n提交前会再次检查 Koyori 已知的在途推理和占用，忙碌时拒绝释放。"
                "\n模型文件、当前模型选择和聊天会话均保留。确认继续？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        current_request["mode"] = "release_resident_model"
        set_busy(True, "正在释放所选驻留模型并回读实际状态…")
        threading.Thread(target=chat_model_worker, args=(CONTROL_KOYORI_CHAT_RELEASE_MODEL,
            {"model_id":model, "confirmed":True}), name="koyori-release-resident-model", daemon=True).start()

    def resident_models_completed(data: Mapping[str, Any], response: Mapping[str, Any]) -> None:
        result = dict(response.get("result", {}) or {})
        if data.get("error") or response.get("ok") is not True:
            detail = str(data.get("error") or result.get("detail") or response.get("reason", "未知错误"))
            message = "Koyori 正在使用模型或处理请求，已拒绝释放。" if "BUSY" in detail else (
                "无法核实 Koyori 占用，已拒绝释放。" if "USAGE_UNKNOWN" in detail else "驻留模型操作失败。")
            residency_state.update(models=None, blocked=True)
            resident_model_select.clear()
            resident_models_feedback.setText(message + " " + detail)
        else:
            models = result.get("models")
            residency_state["models"] = models if isinstance(models, list) else None
            occupancy = result.get("product_occupancy", {})
            residency_state["blocked"] = bool(result.get("known_host_busy") or result.get("known_conversation_busy") or occupancy.get("blocked"))
            resident_model_select.clear()
            for item in models or []:
                size = item.get("size_vram")
                vram = f"显存 {size / 1024**3:.2f} GiB" if isinstance(size, int) else "显存用量未知"
                resident_model_select.addItem(f"{item['model_id']} · 已驻留 · {vram}", item["model_id"])
            status_code = result.get("status", "")
            if status_code == "RELEASED":
                message = "回读确认所选模型已不驻留；模型选择和会话已保留。"
            elif status_code == "NOT_RESIDENT":
                message = "所选模型已不驻留，未发送释放请求。"
            elif status_code:
                message = "释放未确认成功：" + status_code + " · " + str(result.get("error", "")) + " · " + str(result.get("readback_error", ""))
                if result.get("readback_verified"):
                    message += "；回读已不驻留。" if result.get("released") else "；回读仍驻留，可能被其他程序重新加载。"
            else:
                message = f"/api/ps 实际驻留 {len(models or [])} 个模型。"
            if residency_state["blocked"]:
                message += " Koyori 存在占用或状态不可用，暂不能释放：" + str(occupancy.get("reason") or "OLLAMA_RELEASE_KOYORI_INFERENCE_BUSY")
            resident_models_feedback.setText(message)
        update_selected_residency()
        set_busy(False, resident_models_feedback.text())

    def request_chat_models() -> None:
        if busy["value"]:
            return
        current_request["mode"] = "chat_model_catalog"
        set_busy(True, "正在读取已注册本地 Provider 的文本模型；不会加载模型…")
        threading.Thread(target=chat_model_worker, args=(CONTROL_KOYORI_CHAT_MODEL_CATALOG, {}),
                         name="koyori-chat-model-catalog", daemon=True).start()

    def switch_chat_model() -> None:
        item = chat_model_select.currentData()
        if busy["value"] or not isinstance(item, Mapping):
            return
        provider, model = str(item["provider_id"]), str(item["model_id"])
        if QMessageBox.question(window, "切换普通聊天模型",
                f"切换到 {provider}/{model}？\n\n保留当前聊天历史；仅影响普通聊天，本次 Resident 有效。"
                "\n确认后会进行设备健康检查和一次短模型验证；其他模型仍驻留时会拒绝切换。"
                "\nTeaching 和看屏幕咨询的模型选择保持各自设置。",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        current_request["generation"] += 1
        current_request["semantic_candidate"] = {}
        installed_skill_state["pending"] = {}
        installed_skill_action_frame.setVisible(False)
        current_request["mode"] = "chat_model_select"
        execution_fact.setText("本轮状态：切换模型，之前的技能候选已失效；没有执行。")
        current_request["cancel_requested"] = False
        chat_model_feedback.setText("正在验证所选模型；生效模型暂不改变。")
        set_busy(True, f"正在验证 {provider}/{model}；验证成功后才生效…")
        threading.Thread(target=chat_model_worker, args=(CONTROL_KOYORI_CHAT_MODEL_SELECT,
            {"provider_id": provider, "model_id": model, "confirmed": True}),
            name="koyori-chat-model-select", daemon=True).start()

    def chat_models_completed(payload: object) -> None:
        data = dict(payload) if isinstance(payload, Mapping) else {}
        raw_response = data.get("response", {})
        response = dict(raw_response) if isinstance(raw_response, Mapping) else {}
        if data.get("operation") in {CONTROL_KOYORI_CHAT_RESIDENT_MODELS, CONTROL_KOYORI_CHAT_RELEASE_MODEL}:
            resident_models_completed(data, response)
            return
        if data.get("error") or not isinstance(response, Mapping) or response.get("ok") is not True:
            detail = str(data.get("error") or response.get("result", {}).get("detail") or response.get("reason", "未知错误"))
            if "OLLAMA_OTHER_MODEL_RESIDENT:" in detail:
                message = "另一个模型仍驻留，请点击“管理驻留模型”核对并手动释放后重试。"
            elif "HEALTH" in detail or "DeviceHealth" in detail:
                message = "设备健康准入未通过，暂不加载所选模型。"
            elif "NOT_INSTALLED_OR_TEXT_CAPABLE" in detail:
                message = "所选模型已不存在或不支持文本对话，请刷新列表。"
            elif "BUSY" in detail:
                message = "已有模型请求正在进行，请结束后重试。"
            elif "CANCELLED" in detail:
                message = "这次模型切换已取消。"
            elif "TIMEOUT" in detail or "timed out" in detail:
                message = "模型验证超时，请稍后重试。"
            else:
                message = "本地模型连接、目录或加载验证失败，请检查 Provider 后重试。"
            chat_model_feedback.setText("模型操作失败，生效模型未改变：" + message)
            chat_model_feedback.setToolTip(detail)
            current_request["cancel_requested"] = False
            set_busy(False, "聊天模型操作失败，生效模型未改变：" + message)
            return
        result = dict(response.get("result", {}) or {})
        if data.get("operation") == CONTROL_KOYORI_CHAT_MODEL_CATALOG:
            chat_model_select.clear()
            for item in result.get("models", []):
                if isinstance(item, Mapping):
                    chat_model_select.addItem(f"{item['provider_id']}/{item['model_id']}", dict(item))
                    if item.get("model_id") == identity_state.get("model_id"):
                        chat_model_select.setCurrentIndex(chat_model_select.count() - 1)
            set_busy(False, f"找到 {chat_model_select.count()} 个本地文本模型；选择后点击确认切换。")
        elif result.get("selected") is True:
            identity_state.update(provider_id=str(result["provider_id"]), model_id=str(result["model_id"]))
            chat_model_current.setText(f"普通聊天生效模型：{result['provider_id']}/{result['model_id']} · 已验证")
            residency_state["models"] = None
            update_selected_residency()
            chat_model_feedback.setText("切换已验证，历史已保留；仅本次 Resident 生效。")
            current_request["cancel_requested"] = False
            set_busy(False, "聊天模型已验证并切换；历史已保留。Teaching 和咨询设置未改变。")
        else:
            chat_model_feedback.setText("模型未验证成功，生效模型未改变。")
            set_busy(False, "聊天模型未验证成功，生效模型未改变。")

    def observation_worker(pending: Mapping[str, Any], generation: int, confirmed: bool, cancelled: bool = False) -> None:
        if pending.get("source") == "EXPLICIT_USER":
            key = "observation_guard" if pending.get("observation_guard") else "user_observation_request"
            body = {key:dict(pending.get("observation_guard") or pending["session"]), "confirmed":confirmed}
        else:
            semantic = pending["semantic_result"]
            receipt = semantic["session"]
            body = {"conversation_session_guard":{"session_id":receipt["session_id"],"revision":receipt["revision"],
                    "request_id":semantic["request_id"],"user_scope_id":"local_owner"},"confirmed":confirmed}
        if cancelled:
            body["cancelled"] = True
        if confirmed:
            body["window_lease"] = pending["window_lease"]
        try:
            response = ResidentLocalControlClient(state_dir,timeout_s=125).request(CONTROL_KOYORI_CHAT_OBSERVE,body)
            if cancelled:
                return
            bridge.completed.emit({"ok":True,"response":response,"generation":generation,
                                   "mode":"observation_result" if confirmed else "observation_preview"})
        except Exception:
            if cancelled:
                return
            bridge.completed.emit({"ok":False,"generation":generation,"mode":"observation_result" if confirmed else "observation_preview"})

    def request_bound_window_observation() -> None:
        if (busy["value"] or teaching_mode.isChecked() or consultation_mode.isChecked()
                or not identity_state.get("available") or not session_state["ready"]
                or not identity_state.get("explicit_observation_supported")):
            return
        current_request["generation"] += 1
        generation = current_request["generation"]
        current_request.update(mode="observation_preview", cancel_requested=False)
        installed_skill_state["pending"] = {"kind":"observation", "source":"EXPLICIT_USER", "generation":generation,
            "session":{"session_id":session_state["session_id"],"revision":session_state["revision"],"user_scope_id":"local_owner"}}
        if visual_diagnostic.isEnabled() and visual_diagnostic.isChecked():
            installed_skill_state["pending"]["session"]["diagnose_visual_input"] = True
        visual_diagnostic.setChecked(False)
        installed_skill_action_frame.setVisible(False)
        set_busy(True,"正在核对绑定窗口；尚未读取画面，未修改会话语义…")
        threading.Thread(target=observation_worker,args=(dict(installed_skill_state["pending"]),generation,False),
                         name="koyori-conversation-user-observation-preview",daemon=True).start()

    def show_visual_diagnostic(diagnostic: Mapping[str, Any]) -> None:
        conversation_trace["visual_input_diagnostic"] = {k:v for k,v in diagnostic.items() if k != "artifact"}
        try:
            image = QImage.fromData(_read_visual_diagnostic_png(state_dir, diagnostic), "PNG")
            artifact = diagnostic["artifact"]
            if image.isNull() or (image.width(), image.height()) != (artifact["width"], artifact["height"]):
                raise ValueError("C3_VISUAL_DIAGNOSTIC_PNG_DECODE_FAILED")
            for old in list(diagnostic_windows):old.close()
            dialog = QDialog(window)
            dialog.setObjectName("conversation_visual_diagnostic_dialog")
            dialog.setAttribute(Qt.WA_DeleteOnClose)
            dialog.setWindowTitle("本轮实际模型输入图像（仅测试窗口）")
            layout = QVBoxLayout(dialog)
            label = QLabel("本地临时显示发送给模型的同一张 PNG；不代表模型理解正确。\n帧 "
                + str(diagnostic["source_frame_id"]) + " · 图像哈希 " + artifact["sha256"]
                + "\n" + _capture_evidence_label(artifact.get("source_frame_manifest", {}).get("capture_provenance", {}))
                + "\n可滚动查看原始像素；关闭即释放预览。", dialog)
            label.setWordWrap(True);layout.addWidget(label)
            scroll = QScrollArea(dialog);picture = QLabel(scroll)
            picture.setPixmap(QPixmap.fromImage(image));scroll.setWidget(picture);layout.addWidget(scroll)
            close = QDialogButtonBox(QDialogButtonBox.Close, dialog);close.rejected.connect(dialog.reject);layout.addWidget(close)
            diagnostic_windows.append(dialog)
            dialog.finished.connect(lambda _:diagnostic_windows.remove(dialog) if dialog in diagnostic_windows else None)
            dialog.resize(min(1100,image.width()+60), min(850,image.height()+160));dialog.show()
        except (ValueError, OSError):
            append_message("assistant", "图像诊断不可显示：临时图像已过期或一致性校验未通过；不会补抓画面。")

    def installed_skill_preview_worker(text: str, generation: int, search_text: str) -> None:
        try:
            client = ResidentLocalControlClient(state_dir, timeout_s=8.0)
            response = client.request(
                CONTROL_INSTALLED_SKILL_PREVIEW,
                {"text": search_text, "limit": 256},
            )
            bridge.completed.emit({
                "ok": True,
                "response": response,
                "user_text": text,
                "generation": generation,
                "mode": "installed_skill_preview",
            })
        except Exception as exc:
            bridge.completed.emit({
                "ok": False,
                "error": f"{type(exc).__name__}: {exc}",
                "user_text": text,
                "generation": generation,
                "mode": "installed_skill_preview",
            })

    def installed_skill_invoke_worker(
        pending: Mapping[str, Any],
        generation: int,
        *,
        real_input_confirmed: bool,
    ) -> None:
        try:
            skill = dict(pending.get("skill", {}) or {})
            user_text = str(pending.get("user_text", "") or "")
            semantic_result = dict(pending.get("semantic_result", {}) or {})
            session_receipt = semantic_result.get("session")
            client = ResidentLocalControlClient(
                state_dir,
                timeout_s=max(35.0, float(args.timeout_ms) / 1000.0 + 15.0),
            )
            response = client.request(
                CONTROL_INSTALLED_SKILL_INVOKE,
                {
                    "text": str(pending.get("search_text", "") or ""),
                    "expected_entry_key": str(skill.get("entry_key", "") or ""),
                    "expected_skill": dict(skill.get("confirmation", {}) or {}),
                    "request_id": f"resident.conversation.skill.{os.getpid()}.{generation}",
                    **({"conversation_session_guard": {"session_id": session_receipt["session_id"],
                        "revision": session_receipt["revision"], "request_id": semantic_result["request_id"], "user_scope_id": "local_owner"}}
                       if isinstance(session_receipt, Mapping) else {}),
                    "run": {
                        "execution_mode": "live_auto",
                        "operator_confirmed_real_input": bool(real_input_confirmed),
                        "operator_confirmed_target_preparation": True,
                        "emergency_stop_armed": True,
                        "human_takeover_priority": True,
                        "source_surface": "resident_conversation_installed_skill",
                        "requested_run_id": f"koyori-skill-{uuid.uuid4().hex[:16]}",
                    },
                },
            )
            bridge.completed.emit({
                "ok": True,
                "response": response,
                "user_text": user_text,
                "generation": generation,
                "mode": "installed_skill_invoke",
            })
        except Exception as exc:
            bridge.completed.emit({
                "ok": False,
                "error": f"{type(exc).__name__}: {exc}",
                "generation": generation,
                "mode": "installed_skill_invoke",
            })

    def installed_skill_catalog_worker() -> None:
        try:
            client = ResidentLocalControlClient(state_dir, timeout_s=8.0)
            response = client.request(
                CONTROL_INSTALLED_SKILL_PREVIEW,
                {"text": "", "limit": 256},
            )
            bridge.skills_completed.emit({"ok": True, "response": response})
        except Exception as exc:
            bridge.skills_completed.emit({
                "ok": False,
                "error": f"{type(exc).__name__}: {exc}",
            })

    def brain_user_reply_worker(
        text: str,
        pending_query: Mapping[str, Any],
        generation: int,
    ) -> None:
        try:
            client = ResidentLocalControlClient(state_dir, timeout_s=5.0)
            response = client.request(
                CONTROL_RESIDENT_BRAIN_USER_REPLY,
                {
                    "session_id": str(pending_query.get("session_id", "") or ""),
                    "work_ref": str(pending_query.get("work_ref", "") or ""),
                    "event_id": str(pending_query.get("event_id", "") or ""),
                    "reply_text": text,
                },
            )
            bridge.completed.emit({
                "ok": True,
                "response": response,
                "user_text": text,
                "generation": generation,
                "mode": "brain_user_reply",
            })
        except Exception as exc:
            bridge.completed.emit({
                "ok": False,
                "error": f"{type(exc).__name__}: {exc}",
                "user_text": text,
                "generation": generation,
                "mode": "brain_user_reply",
            })

    def worker(text: str, history_snapshot: list[dict[str, str]], provider_id: str, model_id: str, generation: int) -> None:
        try:
            client = ResidentLocalControlClient(state_dir, timeout_s=max(5.0, int(args.timeout_ms) / 1000.0 + 5.0))
            response = client.request(
                CONTROL_CONSULT,
                {
                    "user_text": text,
                    "locale": str(args.locale),
                    "provider_id": provider_id,
                    "model_id": model_id,
                    "timeout_ms": int(args.timeout_ms),
                    "recent_limit": 6,
                    "conversation_history": history_snapshot[-MAX_UI_HISTORY_TURNS:],
                },
            )
            bridge.completed.emit({"ok": True, "response": response, "user_text": text, "generation": generation, "mode": "consult"})
        except Exception as exc:
            bridge.completed.emit({"ok": False, "error": f"{type(exc).__name__}: {exc}", "user_text": text, "generation": generation, "mode": "consult"})

    def teaching_worker(text: str, turn_id: str, generation: int) -> None:
        try:
            client = ResidentLocalControlClient(state_dir, timeout_s=TEACHING_TURN_CONTROL_TIMEOUT_S)
            response = client.request(
                CONTROL_TEACHING_CONVERSATION_TURN,
                {
                    "turn_id": turn_id,
                    "user_text": text,
                    "session_id": "",
                    "context_refs": [],
                },
            )
            context_response = None
            if isinstance(response, Mapping) and response.get("ok") is True:
                result = response.get("result", {})
                if (
                    isinstance(result, Mapping)
                    and bool(result.get("admitted", False))
                    and bool(result.get("actuation_context_required", False))
                ):
                    context_response = client.request(
                        CONTROL_TEACHING_ACTUATION_CONTEXT_SNAPSHOT,
                        {"session_id": str(result.get("session_id", "") or "")},
                    )
            bridge.completed.emit({"ok": True, "response": response, "context_response": context_response, "user_text": text, "generation": generation, "mode": "teaching_admission", "turn_id": turn_id})
        except Exception as exc:
            bridge.completed.emit({"ok": False, "error": f"{type(exc).__name__}: {exc}", "user_text": text, "generation": generation, "mode": "teaching"})

    def teaching_dispatch_worker(
        turn_id: str,
        admission_id: str,
        admission_content_hash: str,
        context_revision: int | None,
        execution_mode: str,
        generation: int,
        real_input_confirmed_this_turn: bool,
    ) -> None:
        try:
            client = ResidentLocalControlClient(state_dir, timeout_s=max(35.0, float(args.timeout_ms) / 1000.0 + 10.0))
            mode_profile = teaching_execution_mode_profile(execution_mode) if execution_mode else {
                "target_prepared_flag_on_confirmation": False,
                "emergency_stop_armed_flag_on_confirmation": False,
                "human_takeover_priority_flag_on_confirmation": False,
            }
            response = client.request(
                CONTROL_TEACHING_TURN_DISPATCH,
                {
                    "turn_id": turn_id,
                    "expected_admission_id": admission_id,
                    "expected_admission_content_hash": admission_content_hash,
                    "operation_payload": {},
                    "expected_context_revision": context_revision,
                    "per_attempt_confirmation": {
                        "real_input": bool(real_input_confirmed_this_turn),
                        "target_prepared": bool(
                            real_input_confirmed_this_turn
                            and mode_profile.get("target_prepared_flag_on_confirmation", False)
                        ),
                        "emergency_stop_armed": bool(
                            real_input_confirmed_this_turn
                            and mode_profile.get("emergency_stop_armed_flag_on_confirmation", False)
                        ),
                        "human_takeover_priority": bool(
                            real_input_confirmed_this_turn
                            and mode_profile.get("human_takeover_priority_flag_on_confirmation", False)
                        ),
                    },
                },
            )
            bridge.completed.emit({"ok": True, "response": response, "generation": generation, "mode": "teaching_dispatch", "turn_id": turn_id})
        except Exception as exc:
            bridge.completed.emit({"ok": False, "error": f"{type(exc).__name__}: {exc}", "generation": generation, "mode": "teaching_dispatch", "turn_id": turn_id})

    def choose_seed_blueprint() -> None:
        path, _selected_filter = QFileDialog.getOpenFileName(
            window,
            "选择教学执行环境",
            str(Path.cwd()),
            "Koyori 教学环境文件 (*)",
        )
        if path:
            seed_path_edit.setText(str(Path(path).resolve()))
            actuation_status.setText("已选择执行环境；点击“绑定上下文”后才会用于后续明确确认的教学动作。")

    def actuation_bind_worker(seed_path: str, execution_mode: str) -> None:
        try:
            client = ResidentLocalControlClient(state_dir, timeout_s=8.0)
            classroom_response = client.request(CONTROL_TEACHING_CLASSROOM_PROJECTION, {})
            if classroom_response.get("ok") is not True:
                raise RuntimeError(str(classroom_response.get("reason", "CLASSROOM_PROJECTION_FAILED")))
            classroom = classroom_response.get("result", {})
            classroom = dict(classroom) if isinstance(classroom, Mapping) else {}
            session_id = str(classroom.get("session_id", "") or "").strip()
            if not session_id:
                raise RuntimeError("GTP4_ACTIVE_TEACHING_SESSION_REQUIRED")

            window_response = client.request(CONTROL_WINDOW_TARGET_SNAPSHOT, {})
            window_result = window_response.get("result", {}) if isinstance(window_response, Mapping) else {}
            window_result = dict(window_result) if isinstance(window_result, Mapping) else {}
            expected_profile = str(window_result.get("active_profile_id", "") or "").strip()

            response = client.request(
                CONTROL_TEACHING_ACTUATION_CONTEXT_BIND,
                {
                    "session_id": session_id,
                    "seed_blueprint_path": seed_path,
                    "execution_mode": execution_mode,
                    "expected_window_profile_id": expected_profile,
                },
            )
            bridge.actuation_completed.emit({"ok": True, "response": response, "action": "bind"})
        except Exception as exc:
            bridge.actuation_completed.emit({"ok": False, "error": f"{type(exc).__name__}: {exc}", "action": "bind"})

    def actuation_clear_worker() -> None:
        try:
            client = ResidentLocalControlClient(state_dir, timeout_s=5.0)
            snap_response = client.request(CONTROL_TEACHING_ACTUATION_CONTEXT_SNAPSHOT, {})
            snap = snap_response.get("result", {}) if isinstance(snap_response, Mapping) else {}
            snap = dict(snap) if isinstance(snap, Mapping) else {}
            session_id = str(snap.get("session_id", "") or "").strip()
            if not session_id:
                bridge.actuation_completed.emit({"ok": True, "response": snap_response, "action": "clear"})
                return
            response = client.request(
                CONTROL_TEACHING_ACTUATION_CONTEXT_CLEAR,
                {"session_id": session_id, "expected_context_revision": int(snap.get("context_revision", 0) or 0)},
            )
            bridge.actuation_completed.emit({"ok": True, "response": response, "action": "clear"})
        except Exception as exc:
            bridge.actuation_completed.emit({"ok": False, "error": f"{type(exc).__name__}: {exc}", "action": "clear"})

    def bind_actuation_context() -> None:
        if bool(actuation_binding_state.get("busy", False)):
            return
        seed_path = seed_path_edit.text().strip()
        if not seed_path:
            actuation_status.setText("请先选择一个教学执行环境。")
            return
        mode = str(execution_mode_select.currentData() or "")
        actuation_binding_state["busy"] = True
        bind_actuation.setEnabled(False)
        clear_actuation.setEnabled(False)
        actuation_status.setText("正在校验执行环境与当前目标窗口…")
        threading.Thread(
            target=actuation_bind_worker,
            args=(seed_path, mode),
            name="koyori-conversation-actuation-context-bind",
            daemon=True,
        ).start()

    def clear_actuation_context() -> None:
        if bool(actuation_binding_state.get("busy", False)):
            return
        actuation_binding_state["busy"] = True
        bind_actuation.setEnabled(False)
        clear_actuation.setEnabled(False)
        actuation_status.setText("正在清除教学执行上下文…")
        threading.Thread(
            target=actuation_clear_worker,
            name="koyori-conversation-actuation-context-clear",
            daemon=True,
        ).start()

    def actuation_completed(payload: object) -> None:
        data = dict(payload) if isinstance(payload, Mapping) else {}
        actuation_binding_state["busy"] = False
        bind_actuation.setEnabled(teaching_mode.isChecked())
        clear_actuation.setEnabled(teaching_mode.isChecked())
        if data.get("ok") is not True:
            actuation_status.setText("执行环境操作没有成功；没有发送任何输入。")
            return
        response = data.get("response", {})
        if not isinstance(response, Mapping) or response.get("ok") is not True:
            reason = str(response.get("reason", "CONTROL_FAILED") if isinstance(response, Mapping) else "CONTROL_FAILED")
            detail = ""
            if isinstance(response, Mapping) and isinstance(response.get("result"), Mapping):
                detail = str(response["result"].get("detail", "") or response["result"].get("reason", "") or "")
            actuation_status.setText("当前执行环境还不能使用；没有发送任何输入。")
            return
        result = response.get("result", {})
        result = dict(result) if isinstance(result, Mapping) else {}
        if bool(result.get("found", False)) and bool(result.get("ready", False)):
            actuation_binding_state["session_id"] = str(result.get("session_id", "") or "")
            actuation_binding_state["context_revision"] = int(result.get("context_revision", 0) or 0)
            actuation_binding_state["context_ref"] = str(result.get("context_ref", "") or "")
            mode = str(result.get("execution_mode", "") or "")
            try:
                mode_label = str(teaching_execution_mode_profile(mode).get("display_label", "") or "教学执行环境")
            except Exception:
                mode_label = "教学执行环境"
            actuation_status.setText(
                f"已绑定 · {mode_label} · 只准备执行环境，尚未授权或发送任何输入"
            )
        else:
            actuation_binding_state.update(session_id="", context_revision=0, context_ref="")
            actuation_status.setText("未绑定教学执行上下文。")

    def model_catalog_worker(provider_id: str, generation: int, force_refresh: bool) -> None:
        try:
            client = ResidentLocalControlClient(state_dir, timeout_s=20.0)
            response = client.request(
                CONTROL_CONSULTATION_MODEL_CATALOG,
                {"provider_id": provider_id, "force_refresh": bool(force_refresh)},
            )
            bridge.models_completed.emit({"ok": True, "response": response, "provider_id": provider_id, "generation": generation})
        except Exception as exc:
            bridge.models_completed.emit({"ok": False, "error": f"{type(exc).__name__}: {exc}", "provider_id": provider_id, "generation": generation})

    def brain_memory_review_worker(
        pending_memory: Mapping[str, Any],
        *,
        decision: str,
        target_kind: str,
        review_text: str,
        generation: int,
    ) -> None:
        try:
            client = ResidentLocalControlClient(state_dir, timeout_s=5.0)
            response = client.request(
                CONTROL_RESIDENT_BRAIN_MEMORY_REVIEW,
                {
                    "session_id": str(pending_memory.get("session_id", "") or ""),
                    "work_ref": str(pending_memory.get("work_ref", "") or ""),
                    "event_id": str(pending_memory.get("event_id", "") or ""),
                    "decision": decision,
                    "target_kind": target_kind,
                    "review_text": review_text,
                    "user_scope_id": "local_owner",
                },
            )
            bridge.completed.emit({
                "ok": True,
                "response": response,
                "user_text": "",
                "generation": generation,
                "mode": "brain_memory_review",
            })
        except Exception as exc:
            bridge.completed.emit({
                "ok": False,
                "error": f"{type(exc).__name__}: {exc}",
                "user_text": "",
                "generation": generation,
                "mode": "brain_memory_review",
            })

    def request_model_catalog(*, force_refresh: bool = False) -> None:
        if busy["value"] or bool(catalog_state.get("loading", False)):
            return
        provider_id = provider_select.currentText().strip()
        if not provider_id:
            return
        catalog_state["loading"] = True
        catalog_state["provider"] = ""
        model_select.setEnabled(False)
        send.setEnabled(False)
        catalog_state["generation"] = int(catalog_state.get("generation", 0)) + 1
        generation = int(catalog_state["generation"])
        refresh_models.setEnabled(False)
        status.setText(f"正在读取 {provider_id} 已安装模型…")
        threading.Thread(
            target=model_catalog_worker,
            args=(provider_id, generation, bool(force_refresh)),
            name="koyori-conversation-model-catalog",
            daemon=True,
        ).start()

    def cancel_worker() -> None:
        mode = str(current_request.get("mode", "koyori_chat"))
        try:
            client = ResidentLocalControlClient(state_dir, timeout_s=2.0)
            if mode == "observation_result":
                client.request(CONTROL_KOYORI_CHAT_CANCEL,{"reason":"resident_conversation_user_stop"})
            if mode == "teaching_admission":
                operation = CONTROL_TEACHING_CONVERSATION_CANCEL
            elif mode in {"koyori_chat", "chat_model_select"}:
                operation = CONTROL_KOYORI_CHAT_CANCEL
            else:
                operation = CONTROL_CONSULTATION_CANCEL
            response = client.request(
                operation,
                {"reason": "resident_conversation_user_stop"},
            )
            bridge.cancel_completed.emit({"ok": True, "response": response, "mode": mode})
        except Exception as exc:
            bridge.cancel_completed.emit({
                "ok": False,
                "error": f"{type(exc).__name__}: {exc}",
                "mode": mode,
            })

    def submit() -> None:
        if busy["value"]:
            return
        text = input_box.toPlainText().strip()
        if not text:
            return
        input_box.clear()
        append_message("user", text)
        current_request["generation"] += 1
        current_request["cancel_requested"] = False
        generation = int(current_request["generation"])
        # A new utterance always revokes the previous proposal, even on model failure.
        installed_skill_state["pending"] = {}
        installed_skill_action_frame.setVisible(False)
        current_request["semantic_candidate"] = {}
        if not teaching_mode.isChecked() and not consultation_mode.isChecked():
            execution_fact.setText("本轮状态：正在理解；没有提交或执行行动。")
        if teaching_mode.isChecked():
            current_request["mode"] = "teaching_admission"
            turn_id = f"resident.conversation.teaching.{os.getpid()}.{generation}"
            set_busy(True, "正在提交这一轮教学意图…")
            threading.Thread(
                target=teaching_worker,
                args=(text, turn_id, generation),
                name="koyori-conversation-teaching-turn",
                daemon=True,
            ).start()
            return

        if consultation_mode.isChecked():
            provider_id = provider_select.currentText().strip()
            model_id = selected_model_id()
            if not provider_id or not model_id:
                status.setText("看屏幕 / 指定模型模式需要先选择一个可用模型。")
                return
            _write_preferences(state_dir, provider_id=provider_id, model_id=model_id)
            consultation_snapshot = [
                dict(item) for item in consultation_history[-MAX_UI_HISTORY_TURNS:]
            ]
            current_request["mode"] = "consult"
            set_busy(True, f"正在临时咨询 {provider_id}/{model_id}…")
            threading.Thread(
                target=worker,
                args=(text, consultation_snapshot, provider_id, model_id, generation),
                name="koyori-conversation-consult",
                daemon=True,
            ).start()
            return

        pending_query = dict(brain_interaction_state.get("pending_user_query", {}) or {})
        if pending_query:
            current_request["mode"] = "brain_user_reply"
            set_busy(True, "正在把你的回答交还给 Resident Brain 的同一任务…")
            threading.Thread(
                target=brain_user_reply_worker,
                args=(text, pending_query, generation),
                name="koyori-conversation-brain-user-reply",
                daemon=True,
            ).start()
            return

        start_identity_chat(text, generation)

    def start_identity_chat(
        user_text: str,
        generation: int,
    ) -> None:
        if session_state["supported"] and (not session_state["ready"] or not identity_state.get("semantic_review_supported")):
            input_box.setPlainText(user_text)
            status.setText("请先恢复 / 刷新会话，或明确清除损坏上下文；没有调用模型或执行。")
            return
        current_request["session_id"] = session_state["session_id"]
        current_request["session_revision"] = session_state["revision"]
        current_request["capture_item_diagnostics"] = item_capture.isChecked()
        item_capture.setChecked(False)
        recovered_retry = session_state.get("retry_turn") or {}
        if recovered_retry.get("user_text") == user_text:
            current_request["client_turn_id"] = recovered_retry.get("client_turn_id", "") or "turn." + uuid.uuid4().hex
            current_request["retry_request_id"] = recovered_retry["request_id"]
        elif current_request.get("retry_text") != user_text:
            current_request["client_turn_id"] = "turn." + uuid.uuid4().hex
            current_request["retry_request_id"] = ""
        current_request["retry_text"] = ""
        if len(user_text) > MAX_USER_TEXT_CHARS:
            status.setText(f"每条聊天消息最多 {MAX_USER_TEXT_CHARS} 字符；请缩短后再发送。这轮没有调用模型或执行。")
            set_busy(False)
            return
        identity_snapshot = [dict(item) for item in history[-MAX_UI_HISTORY_TURNS:]]
        reused_user = (session_state["supported"] and bool(current_request.get("retry_request_id"))
            and recovered_retry.get("request_id") == current_request["retry_request_id"]
            and history and history[-1] == {"role":"user", "content":user_text})
        if reused_user:
            identity_snapshot = identity_snapshot[:-1]
        else:
            history.append({"role": "user", "content": user_text})
        if len(history) > MAX_UI_HISTORY_TURNS:
            del history[:-MAX_UI_HISTORY_TURNS]
        if not bool(identity_state.get("available", False)):
            answer = "Koyori 身份聊天当前不可用；这轮没有生成行动提议，也没有执行。"
            present_koyori_expression(
                answer,
                kind=ExpressionKind.WARNING,
                priority=55,
                source_refs=("resident.koyori_chat.unavailable",),
            )
            status.setText(answer)
            set_busy(False)
            return
        current_request["mode"] = "koyori_chat"
        set_busy(
            True,
            "コヨリ正在理解你的话…",
        )
        threading.Thread(
            target=identity_chat_worker,
            args=(user_text, identity_snapshot, generation),
            name="koyori-conversation-identity-chat",
            daemon=True,
        ).start()

    def completed(payload: object) -> None:
        data = dict(payload) if isinstance(payload, Mapping) else {}
        generation = int(data.get("generation", 0) or 0)
        if generation != int(current_request["generation"]):
            return
        user_text = str(data.get("user_text", "") or "")
        if bool(current_request.get("cancel_requested", False)):
            status.setText("已停止本轮回复。")
            if data.get("mode") == "koyori_chat":
                execution_fact.setText("本轮状态：已停止模型回复，没有行动提议或执行。")
            elif data.get("mode") in {"observation_preview", "observation_result"}:
                installed_skill_state["pending"] = {}
                installed_skill_action_frame.setVisible(False)
                execution_fact.setText("本轮状态：已停止只读观察，后续结果未被采用；没有输入或技能执行。")
            current_request["cancel_requested"] = False
            set_busy(False)
            if data.get("mode") == "koyori_chat":
                recover_failed_chat(user_text, reason="CA1_CONVERSATION_CANCELLED")
            return
        if data.get("mode") in {"observation_preview","observation_result"}:
            response = dict(data.get("response",{}) or {})
            result = dict(response.get("result",{}) or {})
            success = data.get("ok") is True and response.get("ok") is True
            pending = installed_skill_state.get("pending", {})
            semantic = pending.get("semantic_result", {})
            explicit = pending.get("source") == "EXPLICIT_USER"
            expected = pending.get("session", {}) if explicit else semantic.get("session", {})
            expected_request = pending.get("observation_guard",{}).get("request_id") if explicit else semantic.get("request_id")
            issued_guard = result.get("observation_guard", {})
            if explicit and success and (not isinstance(issued_guard, Mapping)
                    or issued_guard.get("source") != "EXPLICIT_USER"
                    or issued_guard.get("owner_id") != session_state.get("owner_epoch")
                    or issued_guard.get("request_id") != result.get("conversation_request_id")
                    or issued_guard.get("session_id") != expected.get("session_id")
                    or issued_guard.get("revision") != expected.get("revision")):
                success = False
                result = {"reason":"CONVERSATION_OBSERVATION_REQUEST_MISMATCH"}
            if success and ((expected_request is not None and result.get("conversation_request_id") != expected_request)
                    or result.get("conversation_session_id") != expected.get("session_id")
                    or result.get("conversation_revision") != expected.get("revision")
                    or result.get("observation_source") != ("EXPLICIT_USER" if explicit else "MODEL")):
                success = False
                result = {"reason":"CONVERSATION_OBSERVATION_REQUEST_MISMATCH"}
            if data["mode"] == "observation_preview" and success and result.get("ready") is True:
                installed_skill_state["pending"].update(window_lease=result["window_lease"],title=result.get("title",""),
                    capture_policy=result.get("capture_policy", {}))
                if explicit:
                    installed_skill_state["pending"]["observation_guard"] = dict(issued_guard)
                installed_skill_action_label.setText("只读观察已绑定窗口：" + str(result.get("title", ""))
                    + "\n" + ("来源：你主动点击查看。" if explicit else "来源：模型提出观察候选。")
                    + "确认后获取一次新画面；只发送目标客户区范围，不授予输入权限。预览两分钟内有效。\n"
                    + _capture_evidence_label(result.get("capture_policy", {})) + "\n按现有显式配置捕获，不会自动切换或降级后端。")
                installed_skill_execute.setText("确认只读观察…")
                installed_skill_execute.setEnabled(True)
                installed_skill_action_frame.setVisible(True)
                execution_fact.setText("本轮状态：等待只读观察授权，尚未读取新画面；没有输入。")
                status.setText("已核对目标窗口；等待本次只读观察确认。")
            else:
                installed_skill_state["pending"] = {}
                installed_skill_action_frame.setVisible(False)
                if (success and result.get("ok") is True and result.get("visual_context_used") is True
                        and str(result.get("answer","")).strip() and result.get("source_frame_id")
                        and type(result.get("evidence_created_at_ms")) is int and result["evidence_created_at_ms"] > 0
                        and result.get("visual_evidence_roles") == ["bound_window"]):
                    stamp = time.strftime("%H:%M:%S",time.localtime(int(result.get("evidence_created_at_ms",0))/1000))
                    append_message("assistant","（仅本次只读观察回执，非实时追踪或执行结果；证据 " + stamp + " · 帧 "
                                   + str(result["source_frame_id"]) + "）\n"
                                   + _capture_evidence_label(result.get("capture_provenance", {}))
                                   + "\n模型视觉解读：\n" + str(result["answer"])
                                   + ("\n模型推断（非捕获事实）：" + "；".join(map(str,result.get("inferences",[])))
                                      if result.get("inferences") else ""))
                    execution_fact.setText("本轮状态：只读观察已返回；没有输入或技能执行。再次观察需新的请求与确认。")
                    status.setText("本次只读观察已返回；不会持续观察或执行。")
                else:
                    from automation_studio.conversation_session import failure_code
                    code = failure_code(result.get("detail") or result.get("reason") or response.get("reason") or "CONVERSATION_OBSERVATION_UNAVAILABLE")
                    append_message("assistant","本次只读观察未完成 · " + code + "；没有输入，也不会使用旧画面代替。")
                    execution_fact.setText("本轮状态：观察结果不可用；没有输入或技能执行。")
                    status.setText("本次只读观察未完成 · " + code)
                if (explicit and pending.get("observation_guard",{}).get("diagnose_visual_input") is True
                        and success and isinstance(result.get("visual_input_diagnostic"), Mapping)):
                    show_visual_diagnostic(result["visual_input_diagnostic"])
            set_busy(False)
            return
        if data.get("ok") is not True:
            failed_mode = str(data.get("mode", "koyori_chat"))
            if failed_mode == "koyori_chat":
                execution_fact.setText("本轮状态：模型调用失败，没有行动提议或执行。")
            elif failed_mode == "installed_skill_invoke":
                execution_fact.setText("本轮状态：提交结果未知，请查看正式运行结果；不会自动重试。")
            if failed_mode == "installed_skill_preview":
                finish_skill_preview("已学技能检查暂不可用；没有执行任何技能；自然回复已保留。")
                return
            if failed_mode.startswith("teaching_"):
                current_request["teaching_ack"] = ""
                answer = "这轮教学处理没有正常返回；我没有继续执行，也没有自动重试。"
                source_ref = "resident.guided_teaching.failure"
            elif failed_mode == "brain_user_reply":
                prefix = "回答 Resident Brain 失败："
                source_ref = "resident.brain.user_reply.failure"
            elif failed_mode == "brain_memory_review":
                prefix = "审核记忆候选失败："
                source_ref = "resident.brain.memory_review.failure"
            elif failed_mode == "koyori_chat":
                prefix = "聊天失败："
                source_ref = "resident.koyori_chat.failure"
            elif failed_mode == "installed_skill_invoke":
                prefix = "已学技能复用失败："
                source_ref = "resident.installed_skill.invoke.failure"
            else:
                prefix = "临时咨询失败："
                source_ref = "resident.consultation.failure"
            if not failed_mode.startswith("teaching_"):
                answer = prefix + str(data.get("error", "未知错误"))
            present_koyori_expression(
                answer,
                kind=ExpressionKind.WARNING,
                priority=70,
                source_refs=(source_ref,),
            )
            status.setText(answer)
            set_busy(False)
            if failed_mode == "koyori_chat":
                recover_failed_chat(user_text, reason="C2_CONTROL_CONNECTION_UNAVAILABLE")
            return
        response = data.get("response", {})
        if not isinstance(response, Mapping) or response.get("ok") is not True:
            reason = str(response.get("reason", "CONTROL_FAILED") if isinstance(response, Mapping) else "CONTROL_FAILED")
            detail = ""
            if isinstance(response, Mapping) and isinstance(response.get("result"), Mapping):
                detail = str(response["result"].get("detail", "") or "")
            failed_mode = str(data.get("mode", "koyori_chat"))
            if failed_mode == "koyori_chat":
                execution_fact.setText("本轮状态：模型调用失败，没有行动提议或执行。")
            elif failed_mode == "installed_skill_invoke":
                execution_fact.setText("本轮状态：提交结果未知，请查看正式运行结果；不会自动重试。")
            if failed_mode == "installed_skill_preview":
                finish_skill_preview("已学技能检查失败；没有执行任何技能；自然回复已保留。")
                return
            if failed_mode == "brain_user_reply":
                label = "回答 Resident Brain"
                source_ref = "resident.brain.user_reply.failure"
            elif failed_mode == "brain_memory_review":
                label = "审核记忆候选"
                source_ref = "resident.brain.memory_review.failure"
            elif failed_mode == "koyori_chat":
                label = "聊天"
                source_ref = "resident.koyori_chat.failure"
            elif failed_mode == "installed_skill_invoke":
                label = "已学技能复用"
                source_ref = "resident.installed_skill.invoke.failure"
            elif failed_mode.startswith("teaching_"):
                current_request["teaching_ack"] = ""
                label = "教学"
                source_ref = "resident.guided_teaching.failure"
            else:
                label = "临时咨询"
                source_ref = "resident.consultation.failure"
            if failed_mode.startswith("teaching_"):
                answer = "当前教学服务没有正常完成这一轮；没有继续执行，也没有自动重试。"
            else:
                answer = f"{label}失败：{reason}{(' · ' + detail) if detail else ''}"
            present_koyori_expression(
                answer,
                kind=ExpressionKind.WARNING,
                priority=70,
                source_refs=(source_ref,),
            )
            status.setText(answer)
            set_busy(False)
            if failed_mode == "koyori_chat":
                recover_failed_chat(user_text, reason=reason, detail=detail)
            return
        result = response.get("result", {})
        result = dict(result) if isinstance(result, Mapping) else {}
        mode_name = str(data.get("mode", "koyori_chat"))
        if mode_name == "installed_skill_preview":
            installed_skill_execute.setText("执行已学技能")
            catalog = dict(result.get("catalog", {}) or {})
            installed_skill_state["catalog"] = catalog
            total = int(catalog.get("count", 0) or 0)
            reusable = int(catalog.get("reusable_candidate_count", 0) or 0)
            skills_summary.setText(
                f"已学技能 {total} 个 · 当前可尝试复用 {reusable} 个 · 行动请求明确后才检索"
            )

            skill_match = dict(result.get("match", {}) or {})
            match_status = str(skill_match.get("status", "NO_MATCH") or "NO_MATCH")
            if match_status == "NO_MATCH":
                installed_skill_state["pending"] = {}
                installed_skill_action_frame.setVisible(False)
                finish_skill_preview("没有匹配到已学技能；自然回复已保留，没有执行。")
                return

            if match_status == "AMBIGUOUS":
                execution_fact.setText("本轮状态：技能匹配有歧义，等待你澄清；没有执行。")
                installed_skill_state["pending"] = {}
                installed_skill_action_frame.setVisible(False)
                names: list[str] = []
                for row in list(skill_match.get("candidates", []) or [])[:4]:
                    if not isinstance(row, Mapping):
                        continue
                    skill = row.get("skill", {})
                    if isinstance(skill, Mapping):
                        label = str(skill.get("display_name", "") or "").strip()
                        if label:
                            names.append(label)
                answer = (
                    "我发现这句话同时像是在叫多个已经学会的技能："
                    + ("、".join(names) if names else "多个候选")
                    + "。为了不替你猜，我这次不会执行；请把想做的动作说得更具体一点。"
                )
                present_koyori_expression(
                    answer,
                    kind=ExpressionKind.WARNING,
                    priority=55,
                    source_refs=("resident.installed_skill.ambiguous",),
                )
                status.setText("已学技能匹配有歧义 · 没有执行，也没有静默 fallback")
                history.append({"role": "assistant", "content": answer})
                del history[:-MAX_UI_HISTORY_TURNS]
                set_busy(False)
                return

            selected = dict(skill_match.get("selected", {}) or {})
            if not selected:
                finish_skill_preview("未返回有效技能；自然回复已保留，没有执行。")
                return
            semantic_result = dict(current_request.get("semantic_candidate", {}) or {})
            search_text = conversation_skill_search_text(semantic_result)
            if not search_text:
                finish_skill_preview("行动候选已失效；没有执行。")
                return
            installed_skill_state["pending"] = {
                "user_text": user_text,
                "search_text": search_text,
                "semantic_result": semantic_result,
                "generation": generation,
                "skill": selected,
            }
            label = str(selected.get("display_name", "") or "这个技能")
            description = str(selected.get("description", "") or "").strip()
            reusable_now = bool(selected.get("currently_reusable_candidate", False))
            if reusable_now:
                message = (
                    f"这个我已经学会了：{label}。"
                    + (f" {description}" if description else "")
                    + "\n如果你点“执行已学技能”，我会先重新检查当前状态、适用条件和本次权限；不会直接拿以前的结果重放。"
                )
                installed_skill_execute.setEnabled(True)
            else:
                human_reason = str(
                    selected.get("blocking_summary", "")
                    or "这个技能现在不满足安全复用条件。"
                )
                message = (
                    f"这个我已经学会了：{label}，但现在不能安全执行。{human_reason}"
                    "\n我不会换另一个技能或绕过现有适用性检查。"
                )
                installed_skill_execute.setEnabled(False)
            installed_skill_action_label.setText(message)
            execution_fact.setText("本轮状态：已找到技能候选，等待人工确认；尚未提交或执行。"
                                   if reusable_now else "本轮状态：技能当前不可用；没有执行。")
            installed_skill_continue_chat.setEnabled(True)
            installed_skill_dismiss.setEnabled(True)
            installed_skill_action_frame.setVisible(True)
            history.append({"role": "assistant", "content": f"已找到技能候选“{label}”；尚未确认或执行。"})
            del history[:-MAX_UI_HISTORY_TURNS]
            present_koyori_expression(
                message,
                kind=ExpressionKind.REPLY if reusable_now else ExpressionKind.WARNING,
                priority=30 if reusable_now else 55,
                source_refs=("resident.installed_skill.preview",),
            )
            status.setText(
                "命中一个已学技能 · 等待你的明确执行确认"
                if reusable_now
                else "命中已学技能，但当前适用性检查不通过 · 未执行"
            )
            set_busy(False)
            return

        if mode_name == "installed_skill_invoke":
            installed_skill_action_frame.setVisible(False)
            pending = dict(installed_skill_state.get("pending", {}) or {})
            skill = dict(pending.get("skill", {}) or {})
            label = str(skill.get("display_name", "") or "已学技能")
            installed_skill_state["pending"] = {}
            if result.get("submitted") is True:
                execution_fact.setText("本轮状态：已提交正式执行流程；完成情况以正式运行结果和证据为准。")
                installed_skill_state["submission"] = dict(result.get("submission", {}) or {})
                submitted_run_fact.setText("最近提交的技能：等待正式运行结果。")
                answer = (
                    f"已经重新检查当前状态、适用条件和本次权限，并提交了“{label}”。"
                    "接下来仍会按 Koyori 的正式执行与结果验证流程处理。"
                )
                present_koyori_expression(
                    answer,
                    kind=ExpressionKind.REPLY,
                    priority=30,
                    source_refs=("resident.installed_skill.submitted",),
                )
                status.setText(f"已提交已学技能：{label}")
            else:
                execution_fact.setText("本轮状态：正式执行请求未提交；没有执行。")
                reason = str(result.get("human_reason", "") or result.get("reason", "INSTALLED_SKILL_NOT_SUBMITTED"))
                answer = (
                    f"“{label}”这次没有执行：{reason}。"
                    "没有自动重试，也没有改走另一条隐藏执行路径。"
                )
                present_koyori_expression(
                    answer,
                    kind=ExpressionKind.WARNING,
                    priority=60,
                    source_refs=("resident.installed_skill.not_submitted",),
                )
                status.setText(f"已学技能未提交 · {reason}")
            history.append({"role": "assistant", "content": answer})
            del history[:-MAX_UI_HISTORY_TURNS]
            set_busy(False)
            return

        if mode_name == "brain_user_reply":
            if result.get("ok") is not True:
                reason = str(result.get("reason", "RESIDENT_BRAIN_USER_REPLY_FAILED") or "RESIDENT_BRAIN_USER_REPLY_FAILED")
                answer = f"回答 Resident Brain 失败：{reason}"
                present_koyori_expression(
                    answer,
                    kind=ExpressionKind.WARNING,
                    priority=70,
                    source_refs=("resident.brain.user_reply.failure",),
                )
                status.setText(answer)
                set_busy(False)
                return
            brain_interaction_state["pending_user_query"] = {}
            status.setText("你的回答已经交回同一个 Resident Brain 任务；コヨリ正在继续思考。")
            set_busy(False)
            return
        if mode_name == "brain_memory_review":
            if result.get("ok") is not True:
                reason = str(result.get("reason", "RESIDENT_BRAIN_MEMORY_REVIEW_FAILED") or "RESIDENT_BRAIN_MEMORY_REVIEW_FAILED")
                answer = f"审核记忆候选失败：{reason}"
                present_koyori_expression(
                    answer,
                    kind=ExpressionKind.WARNING,
                    priority=70,
                    source_refs=("resident.brain.memory_review.failure",),
                )
                status.setText(answer)
                set_busy(False)
                return
            decision = str(result.get("decision", "") or "")
            target = str(result.get("target_kind", "") or "")
            brain_interaction_state["pending_memory_review"] = {}
            brain_interaction_state["review_editor_event_id"] = ""
            memory_review_frame.setVisible(False)
            memory_review_text.clear()
            if decision == "REJECT":
                status.setText("这条候选已拒绝；没有写入任何长期记忆。Resident Brain 正在继续。")
            elif target == "USER_MEMORY":
                status.setText("已由你批准写入“关于我的长期记忆”；Resident Brain 正在继续。")
            else:
                status.setText("已由你批准写入“Koyori 的任务经历”；Resident Brain 正在继续。")
            set_busy(False)
            return
        if mode_name == "koyori_chat":
            receipt = result.get("session")
            digest = result.get("current_user_sha256")
            result_receipt = (receipt or {}).get("semantic_state", {}).get("last_receipt", {})
            if ((digest and digest != sha256(user_text.strip().encode()).hexdigest())
                    or (result_receipt and result_receipt.get("request_id") != result.get("request_id"))):
                set_busy(False, "回复请求标识不匹配，已丢弃；请刷新会话。")
                return
            # Keep opt-in failure diagnostics correlated too. A retained natural
            # reply and a rejected semantic candidate are separate outcomes.
            conversation_trace.clear()
            raw_answer = str(result.get("answer", "") or "")
            diagnostic = result.get("diagnostics")
            if isinstance(diagnostic, Mapping) and diagnostic.get("request_id") == result.get("request_id"):
                conversation_trace.update(request_id=result["request_id"], provider_id=result.get("provider_id"),
                    model_id=result.get("model_id"), ui_raw_answer_sha256=sha256(raw_answer.encode()).hexdigest(),
                    ui_raw_matches_ca1=sha256(raw_answer.encode()).hexdigest() == diagnostic.get("ca1_answer_sha256"),
                    observation_preview_admitted=result.get("observation_preview_admitted") is True)
            independent_observation = conversation_observation_requested(result)
            if result.get("ok") is not True and not independent_observation:
                reason = str(result.get("reason", "CA1_CHAT_FAILED") or "CA1_CHAT_FAILED")
                detail = str(result.get("detail", "") or "")
                reply = str(result.get("answer", "") or "")
                if reply and dict(result.get("session", {}) or {}).get("write_saved") is False:
                    session_state["unsaved_reply"] = {"session_id": session_state["session_id"], "text": reply}
                execution_fact.setText("本轮状态：模型已回复，语义更新未保存；没有准入的观察或行动，未读取新画面。" if reply
                                       else "本轮状态：模型回复不可用（没有有效回复），没有行动提议或执行。")
                if reply:
                    present_koyori_expression("（仅本轮回复 · 语义更新未保存）\n" + reply,
                        kind=ExpressionKind.REPLY, priority=20, source_refs=("resident.koyori_chat.reply_only",))
                current_request["retry_request_id"] = str(result.get("request_id", ""))
                answer = f"聊天失败：{reason}{(' · ' + detail) if detail else ''}"
                present_koyori_expression(
                    answer,
                    kind=ExpressionKind.WARNING,
                    priority=70,
                    source_refs=("resident.koyori_chat.failure",),
                )
                status.setText(answer)
                set_busy(False)
                recover_failed_chat(user_text, reason=reason, detail=detail, reply=reply)
                return
            answer = str(result.get("answer", "") or "（コヨリ没有返回文本）")
            if session_state["supported"]:
                if (not isinstance(receipt, Mapping) or receipt.get("session_id") != session_state["session_id"] or receipt.get("revision", 0) <= session_state["revision"]):
                    set_busy(False, "回复属于旧会话或旧修订，已丢弃；请刷新会话。")
                    request_session()
                    return
                session_state["revision"] = receipt["revision"]
                session_state["retry_turn"] = ({"request_id": result["request_id"], "user_text": user_text,
                    "client_turn_id": current_request.get("client_turn_id", "")}
                    if result.get("ok") is not True else None)
                session_state.pop("notice", None)
                session_label.setText(("回复已保留，语义更新被拒绝 · " + str(result.get("reason", "")) if result.get("ok") is not True
                    else ("回复已保存，语义提议待确认" if receipt.get("semantic_proposal") else "会话已保存"))
                    + f" · 修订 {receipt['revision']} · 不会自动写入长期记忆。")
                session_label.setText(session_label.text() + f" · 有效语义 {receipt.get('semantic_state', {}).get('active_items', 0)} 项")
                show_session_budget(receipt)
            raw_answer = answer
            if result.get("ok") is not True:
                answer = "（语义更新被拒绝，已有事实保留；只读观察须另行确认）\n" + answer
            intent = dict(result.get("conversation_intent", {}) or {})
            action_reply = intent.get("intent") == "ACTION_REQUEST"
            if action_reply:
                # The model spoke before OC6. Scope the whole utterance instead
                # of stripping action words or treating its claims as facts.
                answer = "（请求回应 · 仅理解，尚未执行）\n" + answer
            if intent.get("intent") == "OBSERVATION_REQUEST":
                answer = "（观察请求回应 · 尚未取得新画面）\n" + answer
            execution_fact.setText("本轮状态：正在检查行动候选；尚未确认、提交或执行。"
                                   if conversation_skill_search_text(result)
                                   else "本轮状态：仅交流或等待澄清；没有提交或执行行动。")
            present_koyori_expression(
                answer,
                kind=ExpressionKind.REPLY,
                priority=20,
                source_refs=("resident.koyori_chat.answer",),
            )
            if session_state["supported"] and "history_page" in dict(receipt or {}):
                history_view["stack"] = []
                render_history(receipt["history_page"])
            if conversation_trace:
                conversation_trace.update(ui_answer_sha256=sha256(answer.encode()).hexdigest(), ui_scoped_for_action=action_reply)
            history.append({"role": "assistant", "content": answer})
            if len(history) > MAX_UI_HISTORY_TURNS:
                del history[:-MAX_UI_HISTORY_TURNS]
            identity_state.update(
                available=True,
                provider_id=str(result.get("provider_id", "") or ""),
                model_id=str(result.get("model_id", "") or ""),
                persona_revision=int(result.get("persona_revision", 0) or 0),
                self_fact_count=int(result.get("self_fact_count", 0) or 0),
                admitted_user_fact_count=int(result.get("admitted_user_fact_count", 0) or 0),
            )
            chat_model_current.setText(f"普通聊天生效模型：{identity_state['provider_id']}/{identity_state['model_id']}")
            residency_state["models"] = None
            update_selected_residency()
            identity_status.setText(
                "Koyori 身份上下文已连接 · 自我信息 "
                f"{identity_state['self_fact_count']} 条 · 已批准用户记忆 "
                f"{identity_state['admitted_user_fact_count']} 条"
            )
            provider = str(result.get("provider_id", "") or "")
            model = str(result.get("model_id", "") or "")
            elapsed = int(result.get("elapsed_ms", 0) or 0)
            status.setText(
                f"已连接 · Koyori 身份聊天 · {provider}/{model} · {elapsed} ms · "
                "身份/记忆只读，本轮不会自动写入长期记忆"
            )
            search_text = conversation_skill_search_text(result)
            if conversation_observation_requested(result) and isinstance(result.get("session"),Mapping):
                installed_skill_state["pending"] = {"kind":"observation","semantic_result":dict(result),"generation":generation}
                current_request["mode"] = "observation_preview"
                set_busy(True,"正在核对已绑定的观察窗口；尚未读取新画面…")
                threading.Thread(target=observation_worker,args=(dict(installed_skill_state["pending"]),generation,False),
                                 name="koyori-conversation-observation",daemon=True).start()
            elif search_text:
                current_request["semantic_candidate"] = dict(result)
                current_request["mode"] = "installed_skill_preview"
                set_busy(True, "正在查找能完成这件事的已学技能；执行仍需你确认…")
                threading.Thread(
                    target=installed_skill_preview_worker,
                    args=(user_text, generation, search_text),
                    name="koyori-conversation-installed-skill-preview",
                    daemon=True,
                ).start()
            else:
                set_busy(False)
                if intent.get("intent") == "OBSERVATION_REQUEST":
                    status.setText("只读观察未准入：当前约束禁止或模型需要澄清；未读取新画面。语义保存确认不授予观察权限。")
                    execution_fact.setText("本轮没有新鲜观察证据，也没有输入或技能执行。")
            return
        if mode_name == "teaching_admission":
            answer = str(result.get("assistant_message", "") or "教学轮次没有返回说明。")
            acknowledgement = str(result.get("user_facing_acknowledgement", "") or "").strip()
            current_request["teaching_ack"] = acknowledgement
            admitted = bool(result.get("admitted", False))
            operation = str(result.get("admitted_operation", result.get("proposed_operation", "")) or "")
            operation_label = guided_teaching_operation_label(operation) or "当前教学步骤"
            if not admitted:
                current_request["teaching_ack"] = ""
                present_koyori_expression(answer, kind=ExpressionKind.WARNING, priority=55, source_refs=("resident.guided_teaching.turn.not_admitted",))
                category = str(result.get("user_failure_category", "") or "")
                category_text = {
                    "MODEL_AVAILABILITY": "教学模型暂时不可用",
                    "ADMISSION": "当前教学状态不允许这一步",
                    "CANCELLED": "本轮已停止",
                    "UNDERSTANDING": "还没能唯一理解这句话",
                }.get(category, "本轮没有推进")
                status.setText(f"教学模式 · {category_text}")
                set_busy(False)
                return
            operation_payload_ready = bool(result.get("operation_payload_ready", False))
            required_fields = [
                str(item)
                for item in list(result.get("operation_payload_required_fields", []) or [])
                if str(item or "").strip()
            ]
            direct_dispatch = bool(result.get("conversation_direct_dispatch", False))
            actuation_required = bool(result.get("actuation_context_required", False))
            if not operation_payload_ready or not direct_dispatch:
                present_koyori_expression(
                    _compose_teaching_reply(acknowledgement, answer),
                    kind=ExpressionKind.REPLY,
                    priority=20,
                    source_refs=("resident.guided_teaching.turn.admitted",),
                )
                requirement_text = ", ".join(required_fields) if required_fields else "对应产品输入"
                status.setText(
                    f"教学模式 · 已理解为“{operation_label}” · 还需要 {requirement_text}"
                )
                set_busy(False)
                return

            context_result: dict[str, Any] = {}
            execution_mode = ""
            context_revision: int | None = None
            real_input = False
            action_payload = (
                result.get("operation_payload_proposal", {})
                if isinstance(result.get("operation_payload_proposal"), Mapping)
                else {}
            )
            action_kind = str(action_payload.get("action_kind", "") or "")
            if actuation_required:
                context_response = data.get("context_response", {})
                context_result = context_response.get("result", {}) if isinstance(context_response, Mapping) else {}
                context_result = dict(context_result) if isinstance(context_result, Mapping) else {}
                if not bool(context_result.get("ready", False)):
                    current_request["teaching_ack"] = ""
                    present_koyori_expression(
                        "我理解了你想做的动作，但当前还没有可用的教学执行环境。请先选择并绑定执行环境蓝图；我没有执行任何电脑操作。",
                        kind=ExpressionKind.WARNING,
                        priority=55,
                        source_refs=("resident.guided_teaching.actuation_context.not_ready",),
                    )
                    status.setText("教学模式 · 当前还缺少可用的执行环境")
                    set_busy(False)
                    return
                execution_mode = str(context_result.get("execution_mode", "") or "")
                context_revision = int(context_result.get("context_revision", 0) or 0)
                mode_profile = teaching_execution_mode_profile(execution_mode)
                real_input = bool(mode_profile.get("real_input_confirmation_required", False))
                if real_input:
                    label = guided_teaching_action_label(action_kind) or (operation or "教学动作")
                    confirmation = QMessageBox.question(
                        window,
                        "确认本轮真实输入",
                        f"我理解你这一轮想让我“{label}”。\n\n"
                        f"执行方式：{str(mode_profile.get('display_label', '') or '当前教学执行方式')}\n"
                        "这一步会向当前绑定的目标窗口发送一次真实输入。\n"
                        "请确认目标窗口已经准备好；这次确认只对当前这一轮有效，也不会自动继续下一步。\n\n确认执行？",
                        QMessageBox.Yes | QMessageBox.No,
                        QMessageBox.No,
                    )
                    if confirmation != QMessageBox.Yes:
                        current_request["teaching_ack"] = ""
                        present_koyori_expression(
                            "这一步已取消；我没有向目标窗口发送输入。",
                            kind=ExpressionKind.WARNING,
                            priority=55,
                            source_refs=("resident.guided_teaching.dispatch.cancelled_by_user",),
                        )
                        status.setText("教学模式 · 这一步已取消 · 等待你下一句话")
                        set_busy(False)
                        return

            current_request["mode"] = "teaching_dispatch"
            status.setText(f"教学模式 · 已理解为“{operation_label}” · 正在处理这一轮…")
            threading.Thread(
                target=teaching_dispatch_worker,
                args=(
                    str(data.get("turn_id", "") or result.get("turn_id", "") or ""),
                    str(result.get("admission_id", "") or ""),
                    str((result.get("admission") or {}).get("admission_content_hash", "") or "")
                    if isinstance(result.get("admission"), Mapping)
                    else "",
                    context_revision,
                    execution_mode,
                    generation,
                    real_input,
                ),
                name="koyori-conversation-teaching-dispatch",
                daemon=True,
            ).start()
            return
        if mode_name == "teaching_dispatch":
            dispatch_ok = bool(result.get("dispatch_ok", False))
            operation = str(result.get("admitted_operation", "") or "")
            operation_result = result.get("operation_result", {}) if isinstance(result.get("operation_result"), Mapping) else {}
            operation_reason = str(operation_result.get("reason", "") or result.get("reason", "") or "")
            learning_review_handoff_state.clear()
            learning_handoff_frame.setVisible(False)
            if dispatch_ok:
                factual_answer = _teaching_dispatch_assistant_message(
                    operation,
                    operation_result,
                )
                acknowledgement = str(current_request.pop("teaching_ack", "") or "").strip()
                answer = _compose_teaching_reply(acknowledgement, factual_answer)
                present_koyori_expression(answer, kind=ExpressionKind.REPLY, priority=25, source_refs=("resident.guided_teaching.turn.dispatched",))
                if operation == OP_HUMAN_REVIEW_HANDOFF:
                    subject_id = str(operation_result.get("workflow_subject_id", "") or "").strip()
                    inspector_route = str(operation_result.get("recommended_inspector_route", "") or "").strip()
                    if (
                        operation_result.get("handoff_available") is True
                        and subject_id
                        and inspector_route in LEARNING_REVIEW_INSPECTOR_ROUTES
                    ):
                        learning_review_handoff_state.update(
                            workflow_subject_id=subject_id,
                            recommended_inspector_route=inspector_route,
                        )
                        route_label = {
                            "grounding_review": "语义确认",
                            "candidate_review": "动作草稿审核",
                            "verification_admission": "验证与收录",
                        }.get(inspector_route, "当前人工审核")
                        learning_handoff_label.setText(
                            f"已定位到：{route_label}。点击后会按最新学习状态重新定位；"
                            "这里只负责打开对应页面，不会替你提交审核或授权执行。"
                        )
                        learning_handoff_button.setText(f"前往 {route_label}")
                        learning_handoff_button.setEnabled(True)
                        learning_handoff_frame.setVisible(True)
                status.setText(
                    f"教学模式 · “{guided_teaching_operation_label(operation) or '当前教学步骤'}”已完成 · 等待你下一句话"
                )
            else:
                acknowledgement = str(current_request.pop("teaching_ack", "") or "").strip()
                failure_category, factual_answer = _teaching_dispatch_failure_message(result)
                answer = _compose_teaching_reply(acknowledgement, factual_answer)
                present_koyori_expression(answer, kind=ExpressionKind.WARNING, priority=65, source_refs=("resident.guided_teaching.turn.dispatch_failed",))
                status.setText(
                    "教学模式 · 实际处理失败 · 等待你决定下一步"
                    if failure_category == "EXECUTION"
                    else "教学模式 · 当前状态确认未通过 · 这一步没有执行"
                )
            set_busy(False)
            return
        if result.get("ok") is not True:
            reason = str(result.get("reason", "CONSULTATION_FAILED") or "CONSULTATION_FAILED")
            detail = str(result.get("detail", "") or "")
            if reason == "CONSULTATION_VISUAL_MODEL_CAPABILITY_REQUIRED":
                answer = "当前模型不支持视觉输入（或视觉能力无法确认）。请选择标有“视觉”的模型后重试。"
            else:
                answer = f"咨询失败：{reason}{(' · ' + detail) if detail else ''}"
            present_koyori_expression(answer, kind=ExpressionKind.WARNING, priority=70, source_refs=("resident.consultation.failure",))
            status.setText(answer)
            set_busy(False)
            return
        answer = str(result.get("answer", "") or "（咨询模型没有返回文本）")
        append_message("consultation", answer)
        consultation_history.append({"role": "user", "content": user_text})
        consultation_history.append({"role": "assistant", "content": answer})
        if len(consultation_history) > MAX_UI_HISTORY_TURNS:
            del consultation_history[:-MAX_UI_HISTORY_TURNS]
        provider = str(result.get("provider_id", "") or "")
        model = str(result.get("model_id", "") or "")
        elapsed = int(result.get("elapsed_ms", 0) or 0)
        target = result.get("foreground_target", {}) if isinstance(result.get("foreground_target"), Mapping) else {}
        target_title = str(target.get("title", "") or "")[:80]
        roles = [str(item) for item in list(result.get("visual_evidence_roles", []) or [])[:3]]
        evidence_text = "+".join(roles) if roles else "visual"
        target_text = f" · 目标：{target_title}" if target_title else ""
        status.setText(f"已连接 · {provider}/{model} · {elapsed} ms · 依据：{evidence_text}{target_text} · 咨询只读")
        set_busy(False)

    def request_stop_reply() -> None:
        if not busy["value"]:
            if speech_manager is not None:
                speech_manager.cancel_all(reason="resident_user_stop_idle")
            return
        current_request["cancel_requested"] = True
        status.setText("正在停止本轮回复…")
        stop_reply.setEnabled(False)
        if speech_manager is not None:
            speech_manager.cancel_all(reason="resident_user_stop")
        threading.Thread(target=cancel_worker, name="koyori-conversation-cancel", daemon=True).start()

    def cancel_completed(payload: object) -> None:
        data = dict(payload) if isinstance(payload, Mapping) else {}
        if data.get("ok") is not True:
            status.setText("停止请求发送失败；仍会等待本轮超时。")
            stop_reply.setEnabled(bool(busy["value"]))
            return
        response = data.get("response", {})
        if not isinstance(response, Mapping) or response.get("ok") is not True:
            status.setText("停止请求发送失败；仍会等待本轮超时。")
            stop_reply.setEnabled(bool(busy["value"]))
            return
        if str(data.get("mode", "")) == "teaching_admission":
            current_request["teaching_ack"] = ""
            # Make any already-queued completion from the cancelled teaching
            # generation stale before the UI becomes idle again.
            current_request["generation"] = int(current_request["generation"]) + 1
            current_request["cancel_requested"] = False
            status.setText("已停止本轮教学理解。")
            set_busy(False)

    def models_completed(payload: object) -> None:
        data = dict(payload) if isinstance(payload, Mapping) else {}
        generation = int(data.get("generation", 0) or 0)
        if generation != int(catalog_state.get("generation", 0)):
            return
        catalog_state["loading"] = False
        refresh_models.setEnabled(not busy["value"])
        provider_id = str(data.get("provider_id", "") or "")
        if provider_id != provider_select.currentText().strip():
            return
        if data.get("ok") is not True:
            status.setText("模型目录读取失败：" + str(data.get("error", "未知错误")))
            return
        response = data.get("response", {})
        if not isinstance(response, Mapping) or response.get("ok") is not True:
            status.setText("模型目录读取失败：" + str(response.get("reason", "CONTROL_FAILED") if isinstance(response, Mapping) else "CONTROL_FAILED"))
            return
        result = response.get("result", {})
        result = dict(result) if isinstance(result, Mapping) else {}
        models = [str(item) for item in list(result.get("models", []) or []) if str(item or "").strip()]
        raw_entries = result.get("model_entries", [])
        entries: list[dict[str, Any]] = []
        if isinstance(raw_entries, list):
            entries = [dict(item) for item in raw_entries if isinstance(item, Mapping) and str(item.get("model_id", "") or "").strip()]
        by_model = {str(item.get("model_id", "") or "").strip(): item for item in entries}
        for model_id in models:
            by_model.setdefault(model_id, {"model_id": model_id, "capabilities_known": False, "supports_vision": False})
        catalog_state["entries"] = by_model
        default_model = str(result.get("default_model_id", "") or "").strip()
        preferred_model = str(preferences.get("model_id", "") or "").strip()
        current_model = selected_model_id()
        model_select.blockSignals(True)
        model_select.clear()
        for model_id in models:
            entry = by_model.get(model_id, {"model_id": model_id})
            model_select.addItem(model_entry_label(entry), model_id)
            index = model_select.count() - 1
            if bool(entry.get("capabilities_known", False)):
                caps = ", ".join(str(item) for item in list(entry.get("capabilities", []) or [])) or "none"
                model_select.setItemData(index, f"Ollama capabilities: {caps}", Qt.ToolTipRole)
            else:
                error = str(entry.get("capability_error", "") or "")
                model_select.setItemData(index, f"能力读取失败/未知{(': ' + error) if error else ''}", Qt.ToolTipRole)
        chosen = ""
        chosen_index = -1
        for candidate in (preferred_model, current_model, default_model):
            index = find_model_index(candidate)
            if candidate and index >= 0:
                chosen = candidate
                chosen_index = index
                break
        if chosen_index < 0 and model_select.count() > 0:
            chosen_index = 0
            chosen = str(model_select.itemData(0) or model_select.itemText(0)).strip()
        if chosen_index >= 0:
            model_select.setCurrentIndex(chosen_index)
        model_select.blockSignals(False)
        catalog_state["provider"] = provider_id
        model_select.setEnabled(
            bool(models)
            and consultation_mode.isChecked()
            and not busy["value"]
        )
        if consultation_mode.isChecked() and not busy["value"]:
            send.setEnabled(bool(models))
        capability_text = selected_model_capability_text() if chosen else "-"
        if result.get("ok") is True:
            status.setText(f"已连接 · {provider_id}/{chosen or '-'} · {capability_text} · 已发现 {len(models)} 个模型 · 等待提问")
        else:
            detail = str(result.get("error", "") or "")
            status.setText(f"已连接 · {provider_id}/{chosen or '-'} · 能力未知 · 模型目录读取失败，使用注册回退{(' · ' + detail) if detail else ''}")

    def skills_completed(payload: object) -> None:
        data = dict(payload) if isinstance(payload, Mapping) else {}
        if data.get("ok") is not True:
            QMessageBox.warning(
                window,
                "我会做什么",
                "已学技能目录读取失败：" + str(data.get("error", "未知错误")),
            )
            return
        response = data.get("response", {})
        if not isinstance(response, Mapping) or response.get("ok") is not True:
            QMessageBox.warning(
                window,
                "我会做什么",
                "已学技能目录读取失败："
                + str(
                    response.get("reason", "CONTROL_FAILED")
                    if isinstance(response, Mapping)
                    else "CONTROL_FAILED"
                ),
            )
            return
        result = response.get("result", {})
        result = dict(result) if isinstance(result, Mapping) else {}
        catalog = dict(result.get("catalog", {}) or {})
        installed_skill_state["catalog"] = catalog
        total = int(catalog.get("count", 0) or 0)
        reusable = int(catalog.get("reusable_candidate_count", 0) or 0)
        skills_summary.setText(
            f"已学技能 {total} 个 · 当前可尝试复用 {reusable} 个 · 行动请求明确后才检索"
        )
        lines = [
            "Koyori 已经学会的能力",
            "这里来自既有 LearnedBehaviorLibrary / Registry；不是聊天模型临时编出来的技能。",
            "",
        ]
        items = [
            dict(item)
            for item in list(catalog.get("items", []) or [])
            if isinstance(item, Mapping)
        ]
        if not items:
            lines.append("  · 目前还没有已安装的学习能力。")
        for item in items[:20]:
            label = str(item.get("display_name", "") or "已学技能")
            description = str(item.get("description", "") or "").strip()
            if item.get("currently_reusable_candidate") is True:
                state_text = "当前可尝试"
            else:
                state_text = str(
                    item.get("blocking_summary", "")
                    or "当前条件不满足"
                )
            lines.append(
                f"  · {label}"
                + (f" — {description}" if description else "")
                + f" [{state_text}]"
            )
        if len(items) > 20:
            lines.append(f"  … 还有 {len(items) - 20} 个")
        lines += [
            "",
            "真正执行时仍会重新检查当前 SceneState、适用环境、权限与正式执行链。",
        ]
        QMessageBox.information(window, "我会做什么", "\n".join(lines))

    bridge.completed.connect(completed)
    bridge.cancel_completed.connect(cancel_completed)
    bridge.models_completed.connect(models_completed)
    bridge.chat_models_completed.connect(chat_models_completed)
    bridge.session_completed.connect(session_completed)
    session_refresh.clicked.connect(lambda: request_session())
    history_older.clicked.connect(lambda: page_history("older"))
    history_newer.clicked.connect(lambda: page_history("newer"))
    history_latest.clicked.connect(lambda: page_history("latest"))
    def restore_retry_draft() -> None:
        retry = session_state.get("retry_turn") or {}
        if not retry or busy["value"]:
            return
        if input_box.toPlainText().strip() and input_box.toPlainText().strip() != retry["user_text"]:
            status.setText("输入框已有新草稿；请先保留或处理，再恢复失败草稿。")
            return
        input_box.setPlainText(retry["user_text"])
        status.setText("失败草稿已恢复；点击发送将重试原轮次，不重复保存用户消息。")
    history_retry.clicked.connect(restore_retry_draft)
    def decide_semantic(confirmed: bool) -> None:
        proposal = session_state.get("semantic_proposal")
        if busy["value"] or not proposal: return
        session_state["generation"] += 1
        generation = session_state["generation"]
        body = {"session_id":session_state["session_id"], "expected_revision":session_state["revision"],
                "request_id":proposal["request_id"], "proposal_ref":proposal["ref"], "confirmed":confirmed}
        set_busy(True,"正在保存会话决定…")
        def work():
            try:
                response = ResidentLocalControlClient(state_dir,timeout_s=5).request(CONTROL_KOYORI_CHAT_SESSION_DECIDE,body)
                bridge.session_completed.emit({"generation":generation,"response":response,"decision":True})
            except Exception:
                bridge.session_completed.emit({"generation":generation,"error":"C2_SEMANTIC_DECISION_UNAVAILABLE","decision":True})
        threading.Thread(target=work,name="koyori-conversation-semantic-decision",daemon=True).start()
    semantic_accept.clicked.connect(lambda: decide_semantic(True))
    semantic_decline.clicked.connect(lambda: decide_semantic(False))
    session_new.clicked.connect(lambda: request_session(reset=True))
    session_clear.clicked.connect(lambda: request_session(reset=True, clear=True))
    bridge.actuation_completed.connect(actuation_completed)
    bridge.skills_completed.connect(skills_completed)
    bridge.runtime_control_completed.connect(runtime_control_completed)
    runtime_stop.clicked.connect(lambda: request_runtime_safety_command("stop", "button"))
    runtime_cancel.clicked.connect(lambda: request_runtime_safety_command("cancel", "button"))
    choose_seed.clicked.connect(choose_seed_blueprint)
    bind_actuation.clicked.connect(bind_actuation_context)
    clear_actuation.clicked.connect(clear_actuation_context)
    send.clicked.connect(submit)
    stop_reply.clicked.connect(request_stop_reply)
    refresh_models.clicked.connect(lambda: request_model_catalog(force_refresh=True))
    chat_models_refresh.clicked.connect(request_chat_models)
    chat_model_switch.clicked.connect(switch_chat_model)
    chat_model_manage.clicked.connect(request_resident_models)
    resident_models_refresh.clicked.connect(request_resident_models)
    resident_model_release.clicked.connect(release_resident_model)
    provider_select.currentTextChanged.connect(
        lambda _text: request_model_catalog(force_refresh=True)
        if consultation_mode.isChecked()
        else None
    )

    def show_memory_details() -> None:
        about_user = dict(memory_product_state.get("about_user", {}) or {})
        task_experience = dict(memory_product_state.get("koyori_task_experience", {}) or {})
        strategy_experience = dict(memory_product_state.get("strategy_experience", {}) or {})
        lines = [
            "关于我的长期记忆",
            "  由 UserMemory 保存；只有明确审核/用户操作才能写入。",
        ]
        for item in list(about_user.get("recent", []) or [])[-5:]:
            if isinstance(item, Mapping):
                lines.append("  · " + str(item.get("text", "") or "（无可显示文本）"))
        lines += [
            "",
            "Koyori 的任务经历",
            "  由 EC4 任务经历保存；记录 Koyori 做过什么、结果怎样。",
        ]
        for item in list(task_experience.get("recent", []) or [])[-5:]:
            if isinstance(item, Mapping):
                outcome = str(item.get("outcome", "") or "")
                summary_text = str(item.get("summary", "") or "")
                lines.append(f"  · {summary_text}{(' [' + outcome + ']') if outcome else ''}")
        lines += [
            "",
            "策略经验",
            "  来自既有已验证/已审核 Strategy Memory；聊天里的“记住这个”不会直接写这里。",
        ]
        for item in list(strategy_experience.get("recent", []) or [])[-5:]:
            if isinstance(item, Mapping):
                label = str(item.get("label", "策略经验") or "策略经验")
                reliability = float(item.get("reliability", 0.0) or 0.0)
                episodes = int(item.get("verified_episode_count", 0) or 0)
                lines.append(f"  · {label} · 可靠度 {reliability:.2f} · 已验证 {episodes} 次")
        QMessageBox.information(window, "Koyori 的记忆", "\n".join(lines))

    def submit_memory_review(decision: str, target_kind: str = "") -> None:
        pending = dict(brain_interaction_state.get("pending_memory_review", {}) or {})
        if busy["value"] or not pending:
            return
        text = memory_review_text.toPlainText().strip()
        if decision == "APPROVE" and not text:
            QMessageBox.warning(window, "记忆审核", "请先确认要记住的内容。")
            return
        current_request["generation"] += 1
        generation = int(current_request["generation"])
        current_request["cancel_requested"] = False
        current_request["mode"] = "brain_memory_review"
        set_busy(True, "正在通过现有记忆权限保存你的审核决定…")
        threading.Thread(
            target=brain_memory_review_worker,
            kwargs={
                "pending_memory": pending,
                "decision": decision,
                "target_kind": target_kind,
                "review_text": text,
                "generation": generation,
            },
            name="koyori-conversation-brain-memory-review",
            daemon=True,
        ).start()

    memory_details.clicked.connect(show_memory_details)
    remember_user.clicked.connect(lambda: submit_memory_review("APPROVE", "USER_MEMORY"))
    remember_task.clicked.connect(lambda: submit_memory_review("APPROVE", "TASK_EXPERIENCE"))
    reject_memory.clicked.connect(lambda: submit_memory_review("REJECT", ""))

    def request_installed_skill_catalog() -> None:
        if busy["value"]:
            return
        skills_summary.setText("正在读取现有 LearnedBehaviorLibrary / Registry…")
        threading.Thread(
            target=installed_skill_catalog_worker,
            name="koyori-conversation-installed-skill-catalog",
            daemon=True,
        ).start()

    def finish_skill_preview(message: str) -> None:
        execution_fact.setText("本轮状态：" + message)
        installed_skill_state["pending"] = {}
        installed_skill_action_frame.setVisible(False)
        present_koyori_expression(
            message, kind=ExpressionKind.WARNING, priority=50,
            source_refs=("resident.installed_skill.preview_unavailable",),
        )
        history.append({"role": "assistant", "content": message})
        del history[:-MAX_UI_HISTORY_TURNS]
        status.setText(message)
        set_busy(False)

    def dismiss_installed_skill() -> None:
        pending = dict(installed_skill_state.get("pending",{}) or {})
        if pending.get("kind") == "observation":
            threading.Thread(target=observation_worker,args=(pending,current_request["generation"],False,True),
                             name="koyori-conversation-observation-decline",daemon=True).start()
            installed_skill_state["pending"] = {}
            installed_skill_action_frame.setVisible(False)
            execution_fact.setText("本轮状态：已放弃只读观察；没有读取新画面或输入。")
            status.setText("已放弃只读观察。")
            return
        execution_fact.setText("本轮状态：已撤回技能候选；没有执行。")
        installed_skill_state["pending"] = {}
        installed_skill_action_frame.setVisible(False)
        status.setText("这次不执行已学技能。")
        history.append({"role": "user", "content": "这次不执行已学技能。"})
        del history[:-MAX_UI_HISTORY_TURNS]

    def continue_installed_skill_as_chat() -> None:
        if installed_skill_state.get("pending",{}).get("kind") == "observation":
            dismiss_installed_skill()
            return
        execution_fact.setText("本轮状态：已转为仅聊天；没有执行。")
        installed_skill_state["pending"] = {}
        installed_skill_action_frame.setVisible(False)
        history.append({"role": "user", "content": "这次只聊天，不执行已学技能。"})
        del history[:-MAX_UI_HISTORY_TURNS]
        status.setText("自然回复已保留；继续聊天，没有重新调用模型或提交技能。")

    def execute_installed_skill() -> None:
        pending = dict(installed_skill_state.get("pending", {}) or {})
        skill = dict(pending.get("skill", {}) or {})
        if not busy["value"] and pending.get("kind") == "observation":
            admitted_source = (bool(pending.get("observation_guard")) if pending.get("source") == "EXPLICIT_USER"
                               else conversation_observation_requested(pending.get("semantic_result", {})))
            if pending.get("generation") != current_request["generation"] or not admitted_source:
                dismiss_installed_skill(); return
            if QMessageBox.question(window,"确认只读观察", "只读观察已绑定窗口“" + str(pending.get("title",""))
                + "”的可见客户区，并将新画面交给当前聊天模型解释。不会发送按键或鼠标；遮挡或不可用可能导致 UNKNOWN。"
                + "\n" + _capture_evidence_label(pending.get("capture_policy", {}))
                + ("\n已开启单轮图像诊断：请确认目标是你准备的无敏感测试窗口；将临时显示实际送入模型的同一张 PNG。"
                   if pending.get("observation_guard",{}).get("diagnose_visual_input") is True else "") + "继续？",
                QMessageBox.Yes | QMessageBox.No,QMessageBox.No) != QMessageBox.Yes:
                dismiss_installed_skill(); return
            current_request["generation"] += 1
            generation = current_request["generation"]
            current_request["mode"] = "observation_result"
            set_busy(True,"正在通过正式 Owner 获取新观察并解释；没有输入…")
            threading.Thread(target=observation_worker,args=(pending,generation,True),
                             name="koyori-conversation-observation",daemon=True).start()
            return
        if busy["value"] or not pending or not skill:
            return
        if (
            pending.get("generation") != current_request["generation"]
            or not conversation_skill_search_text(dict(pending.get("semantic_result", {}) or {}))
        ):
            dismiss_installed_skill()
            return
        if skill.get("currently_reusable_candidate") is not True:
            QMessageBox.warning(
                window,
                "执行已学技能",
                str(
                    skill.get("blocking_summary", "")
                    or "这个技能当前不能安全复用。"
                ),
            )
            return
        label = str(skill.get("display_name", "") or "已学技能")
        side_effect = str(skill.get("side_effect_policy", "") or "").strip()
        real_input = side_effect != "OBSERVE"
        confirmation_text = (
            f"准备使用已经学会的“{label}”。\n\n"
            "Koyori 会先重新读取当前状态，并重新检查这个技能现在是否适用、当前权限是否允许，以及完成后应如何验证结果。\n"
            "不会直接重放以前的执行结果，也不会跳过这些检查。\n"
        )
        if real_input:
            confirmation_text += (
                "\n这个技能需要真实电脑输入。本次确认只授权这一次请求；"
                "目标准备、紧急停止和你随时接管的优先级仍然有效。\n"
            )
        else:
            confirmation_text += "\n这个技能声明为只读观察，不需要真实输入确认。\n"
        confirmation_text += "\n确认继续？"
        confirmation = QMessageBox.question(
            window,
            "确认复用已学技能",
            confirmation_text,
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if confirmation != QMessageBox.Yes:
            status.setText("已取消这次技能复用；没有提交运行。")
            dismiss_installed_skill()
            return

        execution_fact.setText("本轮状态：确认已收到；正在交给正式准入流程，尚无执行结果。")
        current_request["generation"] += 1
        generation = int(current_request["generation"])
        current_request["cancel_requested"] = False
        current_request["mode"] = "installed_skill_invoke"
        set_busy(True, f"正在重新校验并准备已学技能：{label}…")
        threading.Thread(
            target=installed_skill_invoke_worker,
            args=(pending, generation),
            kwargs={"real_input_confirmed": real_input},
            name="koyori-conversation-installed-skill-invoke",
            daemon=True,
        ).start()

    skills_details.clicked.connect(request_installed_skill_catalog)
    installed_skill_execute.clicked.connect(execute_installed_skill)
    observe_bound_window.clicked.connect(request_bound_window_observation)
    installed_skill_continue_chat.clicked.connect(continue_installed_skill_as_chat)
    installed_skill_dismiss.clicked.connect(dismiss_installed_skill)

    def request_exact_learning_review_navigation() -> None:
        handoff = dict(learning_review_handoff_state)
        subject_id = str(handoff.get("workflow_subject_id", "") or "").strip()
        inspector_route = str(handoff.get("recommended_inspector_route", "") or "").strip()
        if not subject_id or inspector_route not in LEARNING_REVIEW_INSPECTOR_ROUTES:
            QMessageBox.warning(
                window,
                "前往当前审核",
                "当前没有可安全定位的学习审核项；请重新问 Koyori“带我去审核”。",
            )
            learning_handoff_frame.setVisible(False)
            return
        try:
            request = publish_learning_review_navigation_request(
                state_dir=state_dir,
                workflow_subject_id=subject_id,
                recommended_inspector_route=inspector_route,
            )
        except Exception as exc:
            QMessageBox.warning(
                window,
                "前往当前审核",
                "暂时无法打开对应审核页面；没有提交任何审核或执行操作。",
            )
            return
        learning_handoff_button.setText("已请求打开")
        learning_handoff_button.setEnabled(False)
        status.setText(
            "已请求打开对应学习审核页面；只做页面定位，不会替你提交审核或执行操作。"
        )
        learning_review_handoff_state["navigation_request_id"] = str(
            request.get("request_id", "") or ""
        )

    learning_handoff_button.clicked.connect(request_exact_learning_review_navigation)

    def _set_consultation_widgets_visible(visible: bool) -> None:
        for widget in (provider_label, provider_select, model_label, model_select, refresh_models):
            widget.setVisible(bool(visible))

    def on_teaching_mode_toggled(enabled: bool) -> None:
        if enabled and consultation_mode.isChecked():
            consultation_mode.setChecked(False)
        choose_seed.setEnabled(bool(enabled) and not bool(actuation_binding_state.get("busy", False)))
        execution_mode_select.setEnabled(bool(enabled) and not bool(actuation_binding_state.get("busy", False)))
        bind_actuation.setEnabled(bool(enabled) and not bool(actuation_binding_state.get("busy", False)))
        clear_actuation.setEnabled(bool(enabled) and not bool(actuation_binding_state.get("busy", False)))
        if enabled:
            safety.setText("教学 · 还是同一个 Koyori · 结合当前进度理解 · 真实输入逐次确认")
        elif consultation_mode.isChecked():
            safety.setText("看屏幕 / 指定模型 · 临时只读咨询 · 不改变身份或长期记忆")
        else:
            safety.setText("聊天 · Koyori 身份上下文 · 不会自动操作电脑")
        if not busy["value"]:
            set_busy(
                False,
                "教学模式已开启 · 还是同一个 Koyori · 可以自然地告诉我接下来想怎么教"
                if enabled
                else "Koyori 身份聊天 · 等待你说话",
            )

    def on_consultation_mode_toggled(enabled: bool) -> None:
        if enabled and teaching_mode.isChecked():
            teaching_mode.setChecked(False)
        _set_consultation_widgets_visible(enabled)
        if enabled:
            safety.setText("看屏幕 / 指定模型 · 临时只读咨询 · 不改变身份或长期记忆")
            if not bool(catalog_state.get("loading", False)):
                request_model_catalog(force_refresh=False)
        else:
            safety.setText("聊天 · Koyori 身份上下文 · 不会自动操作电脑")
        if not busy["value"]:
            set_busy(
                False,
                "临时视觉咨询 · 请选择模型后提问"
                if enabled
                else "Koyori 身份聊天 · 等待你说话",
            )

    teaching_mode.toggled.connect(on_teaching_mode_toggled)
    consultation_mode.toggled.connect(on_consultation_mode_toggled)

    def on_read_aloud_toggled(enabled: bool) -> None:
        if not enabled and speech_manager is not None:
            speech_manager.cancel_all(reason="resident_user_disabled_read_aloud")

    read_aloud.toggled.connect(on_read_aloud_toggled)

    def poll_resident_brain_interactions(client: ResidentLocalControlClient) -> None:
        response = client.request(
            CONTROL_RESIDENT_BRAIN_INTERACTION_SNAPSHOT,
            {"after_sequence": int(brain_interaction_state.get("cursor", 0) or 0)},
        )
        if response.get("ok") is not True:
            return
        result = response.get("result", {})
        result = dict(result) if isinstance(result, Mapping) else {}

        memory_product = result.get("memory_product", {})
        if isinstance(memory_product, Mapping):
            memory_product_state.clear()
            memory_product_state.update(dict(memory_product))
            about_user = dict(memory_product.get("about_user", {}) or {})
            task_experience = dict(memory_product.get("koyori_task_experience", {}) or {})
            strategy_experience = dict(memory_product.get("strategy_experience", {}) or {})
            memory_summary.setText(
                f"关于我的长期记忆 {int(about_user.get('count', 0) or 0)} · "
                f"Koyori 的任务经历 {int(task_experience.get('count', 0) or 0)} · "
                f"策略经验 {int(strategy_experience.get('count', 0) or 0)}"
            )

        if result.get("available") is not True:
            memory_review_frame.setVisible(False)
            return
        for raw_event in list(result.get("events", []) or []):
            if not isinstance(raw_event, Mapping):
                continue
            event = dict(raw_event)
            kind = str(event.get("event_kind", "") or "")
            text = str(event.get("text", "") or "").strip()
            if not text:
                continue
            if kind == "RESPOND":
                present_koyori_expression(
                    text,
                    kind=ExpressionKind.REPLY,
                    priority=25,
                    source_refs=("resident.brain.respond", str(event.get("event_id", "") or "")),
                )
            elif kind == "ASK_USER":
                present_koyori_expression(
                    text,
                    kind=ExpressionKind.REPLY,
                    priority=30,
                    source_refs=("resident.brain.ask_user", str(event.get("event_id", "") or "")),
                )
            elif kind == "PROPOSE_MEMORY":
                present_koyori_expression(
                    text + "\n（这只是待审核的记忆候选，尚未写入长期记忆。）",
                    kind=ExpressionKind.REPLY,
                    priority=30,
                    source_refs=("resident.brain.propose_memory", str(event.get("event_id", "") or "")),
                )
        brain_interaction_state["cursor"] = int(
            result.get("latest_sequence", brain_interaction_state.get("cursor", 0)) or 0
        )
        pending_query = result.get("pending_user_query", {})
        brain_interaction_state["pending_user_query"] = (
            dict(pending_query) if isinstance(pending_query, Mapping) else {}
        )
        pending_memory = result.get("pending_memory_review", {})
        brain_interaction_state["pending_memory_review"] = (
            dict(pending_memory) if isinstance(pending_memory, Mapping) else {}
        )

        current_pending = dict(brain_interaction_state.get("pending_memory_review", {}) or {})
        memory_review_frame.setVisible(bool(current_pending))
        if current_pending:
            event_id = str(current_pending.get("event_id", "") or "")
            candidate = dict(current_pending.get("memory_review_candidate", {}) or {})
            summary_text = str(candidate.get("summary", current_pending.get("text", "")) or "").strip()
            memory_review_label.setText(
                "Koyori 提议记住这件事：\n" + (summary_text or "（候选内容为空）")
            )
            if event_id != str(brain_interaction_state.get("review_editor_event_id", "") or ""):
                brain_interaction_state["review_editor_event_id"] = event_id
                memory_review_text.setPlainText(summary_text)

    def health_poll() -> None:
        if stop_path.exists():
            try:
                stop_path.unlink()
            except OSError:
                pass
            app.quit()
            return
        if busy["value"]:
            return
        try:
            client = ResidentLocalControlClient(state_dir, timeout_s=0.5)

            submission = dict(installed_skill_state.get("submission", {}) or {})
            if submission:
                try:
                    if not submission.get("run_id") and submission.get("request_id"):
                        reply = client.request(CONTROL_REQUEST_SNAPSHOT, {"request_id": submission["request_id"]})
                        if reply.get("ok") is True and reply.get("result", {}).get("found") is True:
                            submission = dict(reply["result"].get("submission", {}) or {})
                            installed_skill_state["submission"] = submission
                    run_id = str(submission.get("run_id", "") or "")
                    if run_id:
                        reply = client.request(CONTROL_RUN_SNAPSHOT, {"run_id": run_id})
                        raw_run = dict(reply.get("result", {}).get("run", {}) or {})
                        if reply.get("ok") is True and reply.get("result", {}).get("found") is True:
                            submitted_run_fact.setText(conversation_run_fact(raw_run, run_id))
                except Exception:
                    submitted_run_fact.setText("最近提交的技能：暂时无法读取正式运行结果，完成情况未知。")

            projection_response = client.request(CONTROL_STATE_PROJECTION)
            if projection_response.get("ok") is True:
                raw_projection = projection_response.get("result", {})
                projection = (
                    dict(raw_projection)
                    if isinstance(raw_projection, Mapping)
                    else {}
                )
                apply_runtime_safety_projection(
                    str(projection.get("active_run_id", "") or ""),
                    bool(
                        dict(projection.get("facts", {}) or {}).get("run_thread_alive", False)
                        if isinstance(projection.get("facts"), Mapping)
                        else False
                    ),
                )

            identity_response = client.request(CONTROL_KOYORI_CHAT_HEALTH)
            if identity_response.get("ok") is not True:
                raise RuntimeError(
                    str(identity_response.get("reason", "KOYORI_CHAT_HEALTH_FAILED"))
                )
            identity_result = identity_response.get("result", {})
            identity_result = (
                dict(identity_result) if isinstance(identity_result, Mapping) else {}
            )
            identity_state.update(
                available=bool(identity_result.get("available", False)),
                residency_management_supported=bool(identity_result.get("conversation_residency_management_supported", False)),
                semantic_review_supported=identity_result.get("conversation_semantic_admission")=="explicit_review_v1",
                explicit_observation_supported=identity_result.get("conversation_explicit_observation_supported") is True,
                visual_diagnostic_supported=identity_result.get("conversation_visual_diagnostic_supported") is True,
                item_target_contract=str(identity_result.get("conversation_item_target_contract", "")),
                provider_id=str(identity_result.get("provider_id", "") or ""),
                model_id=str(identity_result.get("model_id", "") or ""),
                persona_revision=int(identity_result.get("persona_revision", 0) or 0),
                self_fact_count=int(identity_result.get("self_fact_count", 0) or 0),
                admitted_user_fact_count=int(
                    identity_result.get("admitted_user_fact_count", 0) or 0
                ),
            )
            chat_model_current.setText(f"普通聊天生效模型：{identity_state['provider_id']}/{identity_state['model_id']}")
            if bool(identity_result.get("product_identity_seed_pending", False)):
                identity_status.setText(
                    "Koyori 身份上下文：首次身份聊天时会初始化正式 Persona / SelfKnowledge；"
                    f"当前已批准用户记忆 {identity_state['admitted_user_fact_count']} 条"
                )
            elif bool(identity_state.get("available", False)):
                identity_status.setText(
                    "Koyori 身份上下文已连接 · 自我信息 "
                    f"{identity_state['self_fact_count']} 条 · 已批准用户记忆 "
                    f"{identity_state['admitted_user_fact_count']} 条"
                )
            else:
                identity_status.setText(
                    "Koyori 身份上下文当前不可用；不会退回到另一个聊天身份。"
                )

            poll_resident_brain_interactions(client)

            if teaching_mode.isChecked():
                status.setText(
                    "已连接 · 教学模式 · 仍由同一个 Koyori 承接 · "
                    "结合当前教学进度理解 · 真实输入逐次确认"
                )
                send.setEnabled(True)
            elif consultation_mode.isChecked():
                response = client.request(CONTROL_CONSULTATION_HEALTH)
                if response.get("ok") is not True:
                    raise RuntimeError(str(response.get("reason", "CONTROL_FAILED")))
                result = response.get("result", {})
                provider_host = (
                    result.get("provider_host", {}) if isinstance(result, Mapping) else {}
                )
                ready = (
                    bool(provider_host.get("registry_ready", False))
                    if isinstance(provider_host, Mapping)
                    else False
                )
                provider = (
                    str(provider_host.get("default_provider_id", "") or "")
                    if isinstance(provider_host, Mapping)
                    else ""
                )
                if ready:
                    profiles = (
                        provider_host.get("providers", [])
                        if isinstance(provider_host, Mapping)
                        else []
                    )
                    known_providers = [
                        str(item.get("provider_id", "") or "")
                        for item in profiles
                        if isinstance(item, Mapping)
                        and str(item.get("provider_id", "") or "")
                    ]
                    if provider and provider not in known_providers:
                        known_providers.append(provider)
                    current_provider = provider_select.currentText().strip()
                    for item in known_providers:
                        if provider_select.findText(item) < 0:
                            provider_select.addItem(item)
                    if not current_provider and provider:
                        provider_select.setCurrentText(provider)
                    selected_provider = provider_select.currentText().strip() or provider
                    selected_model = selected_model_id()
                    if (
                        str(catalog_state.get("provider", "") or "") != selected_provider
                        and not bool(catalog_state.get("loading", False))
                    ):
                        request_model_catalog(force_refresh=False)
                    elif not bool(catalog_state.get("loading", False)):
                        status.setText(
                            f"已连接 · 临时视觉咨询 · {selected_provider}/"
                            f"{selected_model or '-'} · {selected_model_capability_text()} · "
                            "不改变 Koyori 身份或长期记忆"
                        )
                        send.setEnabled(bool(selected_model))
                else:
                    status.setText(
                        "Resident 已连接，但临时视觉咨询 provider registry 未就绪；"
                        "普通 Koyori 身份聊天仍保持独立。"
                    )
                    send.setEnabled(False)
            else:
                provider = str(identity_state.get("provider_id", "") or "")
                model = str(identity_state.get("model_id", "") or "")
                pending_query = dict(brain_interaction_state.get("pending_user_query", {}) or {})
                pending_memory = dict(brain_interaction_state.get("pending_memory_review", {}) or {})
                if pending_query:
                    status.setText(
                        "Resident Brain 正在等你的回答 · 你的下一条普通消息会回到同一个 Brain 任务"
                    )
                    send.setEnabled(True)
                elif pending_memory:
                    status.setText(
                        "Resident Brain 有一条待审核记忆候选 · 请在上方选择保存为“关于我的长期记忆”或“Koyori 的任务经历”，也可以拒绝"
                    )
                    send.setEnabled(bool(identity_state.get("available", False)))
                elif bool(identity_state.get("available", False)):
                    status.setText(
                        f"已连接 · Koyori 身份聊天 · {provider}/{model} · 等待你说话"
                    )
                    send.setEnabled(True)
                else:
                    status.setText(
                        "Resident 已连接；Koyori 身份聊天服务暂未就绪。"
                        "这轮无法理解你的意图，因此不会提供执行提议。"
                    )
                    send.setEnabled(True)

            _write_status(
                state_dir,
                process_state="RUNNING",
                connected=True,
                busy=False,
                expression_receipt=last_expression_receipt,
                conversation_diagnostics=conversation_trace,
                session_status=session_state,
            )
            owner_epoch = str(identity_result.get("conversation_owner_epoch", ""))
            if identity_result.get("conversation_session_supported") is True and not identity_state["semantic_review_supported"]:
                session_state.update(supported=True,ready=False)
                send.setEnabled(False)
                session_label.setText("Resident 尚未启用变更确认；请正常退出并重启现有 Resident 与 Conversation。")
            elif identity_result.get("conversation_session_supported") is True and session_state["owner_epoch"] != owner_epoch:
                session_state.update(supported=True, ready=False, owner_epoch=owner_epoch)
                request_session()
        except Exception as exc:
            identity_state["available"] = False
            chat_model_current.setText("普通聊天模型：未连接；上次读取 "
                                       f"{identity_state.get('provider_id', '')}/{identity_state.get('model_id', '')}")
            send.setEnabled(False)
            status.setText(f"Resident 未连接：{type(exc).__name__}: {exc}")
            identity_status.setText("Koyori 身份上下文：暂时无法读取。")
            _write_status(
                state_dir,
                process_state="RUNNING",
                connected=False,
                busy=False,
                reason=str(exc),
                expression_receipt=last_expression_receipt,
                conversation_diagnostics=conversation_trace,
                session_status=session_state,
            )

    runtime_hotkey_manager = None
    try:
        runtime_hotkey_configuration = RuntimeHotkeyPreferenceStore().load()
        configured_bindings = runtime_hotkey_bindings_from_configuration(
            runtime_hotkey_configuration
        )
        runtime_safety_bindings = tuple(
            binding
            for binding in configured_bindings
            if binding.action_id in {"runtime.stop", "runtime.cancel"}
        )
        runtime_hotkey_manager = GlobalRuntimeHotkeyManager(
            app,
            window,
            bindings=runtime_safety_bindings,
            prefer_system_wide=runtime_hotkey_configuration.prefer_system_wide,
        )
        runtime_hotkey_manager.triggered.connect(
            lambda action_id: request_runtime_safety_command(
                "cancel" if str(action_id) == "runtime.cancel" else "stop",
                f"hotkey:{action_id}",
            )
        )
        hotkey_status = runtime_hotkey_manager.register()
        by_action = {
            str(row.get("action_id", "") or ""): row
            for row in list(hotkey_status.get("bindings", []) or [])
            if isinstance(row, Mapping)
        }
        stop_row = dict(by_action.get("runtime.stop", {}) or {})
        cancel_row = dict(by_action.get("runtime.cancel", {}) or {})
        def show_runtime_hotkeys(snapshot):
            rows = {r["action_id"]:r for r in snapshot.get("bindings", [])}
            for action,button in (("runtime.stop",runtime_stop),("runtime.cancel",runtime_cancel)):
                if action in rows:
                    button.setToolTip("通过现有 Resident run_command 请求控制；以正式终态回执为准。\n"
                                      + runtime_hotkey_binding_status(rows[action]))
        runtime_hotkey_manager.status_changed.connect(show_runtime_hotkeys)
        show_runtime_hotkeys(hotkey_status)
    except Exception as exc:
        runtime_safety_label.setToolTip(
            f"运行热键注册失败，但按钮仍可使用：{type(exc).__name__}: {exc}"
        )

    timer = QTimer(window)
    timer.setInterval(1500)
    timer.timeout.connect(health_poll)

    _write_status(state_dir, process_state="STARTING", connected=False)
    health_poll()
    window.show()
    try:
        client = ResidentLocalControlClient(state_dir, timeout_s=1.0)
        client.request(
            CONTROL_REGISTER_AUX_SURFACE,
            {
                "surface_id": auxiliary_surface_id,
                "hwnd": int(window.winId()),
                "process_id": int(os.getpid()),
                "role": "conversation",
            },
        )
    except Exception:
        pass
    timer.start()
    try:
        return int(app.exec())
    finally:
        timer.stop()
        if (installed_skill_state.get("pending", {}).get("kind") == "observation"
                or busy["value"] and current_request.get("mode") in {"observation_preview", "observation_result"}):
            # Invalidate the Owner request and use the existing consultation
            # cancellation/containment path when this surface closes mid-turn.
            for operation in (CONTROL_KOYORI_CHAT_CANCEL, CONTROL_CONSULTATION_CANCEL):
                try:
                    ResidentLocalControlClient(state_dir,timeout_s=1).request(operation,{"reason":"conversation_observation_window_closed"})
                except Exception:
                    pass
        if runtime_hotkey_manager is not None:
            runtime_hotkey_manager.close()
        expression_arbitrator.close(reason="resident_conversation_exit")
        if speech_manager is not None:
            speech_manager.close(timeout_s=2.0)
        try:
            client = ResidentLocalControlClient(state_dir, timeout_s=0.5)
            client.request(CONTROL_UNREGISTER_AUX_SURFACE, {"surface_id": auxiliary_surface_id})
        except Exception:
            pass
        _write_status(
            state_dir,
            process_state="STOPPED",
            connected=False,
            busy=False,
            reason="conversation_exit",
            expression_receipt=last_expression_receipt,
            conversation_diagnostics=conversation_trace,
            session_status=session_state,
        )
        try:
            stop_path.unlink()
        except FileNotFoundError:
            pass
        lock.unlock()


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    state_dir = Path(args.state_dir).expanduser().resolve(strict=False) if args.state_dir else default_resident_state_dir()
    if args.request_stop:
        return request_conversation_stop(state_dir)
    if args.wait_running:
        print(json.dumps(wait_for_conversation_state(state_dir, "RUNNING", timeout_s=args.wait_timeout_s), ensure_ascii=False, indent=2))
        return 0
    if args.wait_stopped:
        print(json.dumps(wait_for_conversation_state(state_dir, "STOPPED", timeout_s=args.wait_timeout_s), ensure_ascii=False, indent=2))
        return 0
    return run_window(args, state_dir)


if __name__ == "__main__":
    raise SystemExit(main())
