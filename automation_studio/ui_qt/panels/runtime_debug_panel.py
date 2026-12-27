from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any
import json

from PySide6.QtCore import Qt, Signal, QUrl
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QPlainTextEdit,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QTabWidget,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from automation_studio.runtime_plan.models import RuntimePlan
from automation_studio.input_diagnostic_projection import canonical_input_summary, project_input_diagnostics
from automation_studio.action_effect_verification import terminal_receipt_truth
from automation_studio.run_reports import (
    recognition_anomaly_line, recognition_health_lines,
    read_run_battle_detail, read_run_battle_report, resolve_canonical_run_evidence_path,
)
from automation_studio.run_health_summary import format_run_health
from automation_studio.run_storage_settings import resolve_canonical_run_output_dir
from automation_studio.ui_qt.single_flight_read import SingleFlightRead


class RuntimeDebugPanel(QWidget):
    """Operational Debug Center for live runtime analysis.

    V4.34.2 keeps the existing artifact readers and rendering methods but
    presents them through seven stable top-level concepts. Project-level
    validation, compile, RuntimePlan and resource audits are reparented into
    ProjectDiagnosticsPanel without changing RuntimePlan or Runner semantics.
    """

    validate_requested = Signal()
    compile_requested = Signal()
    run_requested = Signal()
    self_check_requested = Signal()
    worker_self_check_requested = Signal()
    worker_dry_run_requested = Signal()
    worker_stop_requested = Signal()
    worker_cancel_requested = Signal()
    worker_pause_requested = Signal()
    worker_resume_requested = Signal()
    vision_run_requested = Signal()
    debug_surface_refresh_requested = Signal()
    task_continuity_requested = Signal()
    task_continuity_query_requested = Signal(dict)
    task_continuity_step_detail_requested = Signal(dict)
    resource_audit_requested = Signal()
    project_bundle_self_test_requested = Signal()
    project_bundle_export_requested = Signal()
    resource_audit_open_requested = Signal()
    project_bundle_manifest_open_requested = Signal()
    project_bundle_folder_open_requested = Signal()
    focus_requested = Signal()
    subblueprint_debug_jump_requested = Signal(str, str)
    critical_failure_focus_requested = Signal()
    ocr_environment_requested = Signal()
    safety_recovery_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("RuntimeDebugPanel")
        self.setMinimumSize(460, 360)
        self._project_diagnostics = None
        self._latest_capture_pixmap: QPixmap | None = None
        self._yolo_runtime_node_count = 0
        self._yolo_watcher_node_count = 0
        self._history_query_state: dict[str, Any] = {
            "source_owner": "",
            "run_id": "",
            "page": 1,
            "page_size": 50,
            "step_filter": "all",
            "node_query": "",
        }
        self._history_total_pages = 0

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(6)

        header = QHBoxLayout()
        title = QLabel("调试中心")
        title.setToolTip("当前 canonical run 的 Trace、识别、输入、Result、Receipt 与失败事实。历史实验开关不再作为产品入口。")
        header.addWidget(title)

        self.worker_state_label = QLabel("未运行")
        self.worker_state_label.setObjectName("RuntimeWorkerStateLabel")
        self.worker_state_label.setToolTip("Runtime Worker State / Busy Guard：显示后台自检 / 后台Dry-run 是否正在运行、停止/取消/暂停请求状态。")
        self.worker_state_label.setMaximumWidth(150)
        self.worker_state_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        header.addWidget(self.worker_state_label, 1)

        self.worker_stop_button = QPushButton("停止后台")
        self.worker_stop_button.setObjectName("RuntimeWorkerStopButton")
        self.worker_stop_button.setToolTip("请求停止当前 Runtime Worker。使用 RunControl.request_stop；不强杀线程。")
        self.worker_stop_button.setEnabled(False)
        self.worker_stop_button.clicked.connect(self.worker_stop_requested.emit)
        header.addWidget(self.worker_stop_button)

        self.worker_cancel_button = QPushButton("取消后台")
        self.worker_cancel_button.setObjectName("RuntimeWorkerCancelButton")
        self.worker_cancel_button.setToolTip("请求取消当前 Runtime Worker。使用 RunControl.request_cancel；不强杀线程。")
        self.worker_cancel_button.setEnabled(False)
        self.worker_cancel_button.clicked.connect(self.worker_cancel_requested.emit)
        header.addWidget(self.worker_cancel_button)

        self.worker_pause_button = QPushButton("暂停后台")
        self.worker_pause_button.setObjectName("RuntimeWorkerPauseButton")
        self.worker_pause_button.setToolTip("请求暂停当前 Runtime Worker。使用 RunControl.request_pause；不挂起线程。")
        self.worker_pause_button.setEnabled(False)
        self.worker_pause_button.clicked.connect(self.worker_pause_requested.emit)
        header.addWidget(self.worker_pause_button)

        self.worker_resume_button = QPushButton("继续后台")
        self.worker_resume_button.setObjectName("RuntimeWorkerResumeButton")
        self.worker_resume_button.setToolTip("继续已暂停的 Runtime Worker。使用 RunControl.resume；保持同一个 run_id。")
        self.worker_resume_button.setEnabled(False)
        self.worker_resume_button.clicked.connect(self.worker_resume_requested.emit)
        header.addWidget(self.worker_resume_button)

        self.safety_recovery_button = QPushButton("安全恢复…")
        self.safety_recovery_button.setObjectName("RuntimeSafetyRecoveryButton")
        self.safety_recovery_button.setToolTip(
            "当宿主重启或终态释放未确认触发安全阻断时，核验物理安全条件并执行人工确认恢复。"
        )
        self.safety_recovery_button.setVisible(False)
        self.safety_recovery_button.setEnabled(False)
        self.safety_recovery_button.setStyleSheet(
            "QPushButton#RuntimeSafetyRecoveryButton { background: #7f1d1d; color: #fecaca; border: 1px solid #ef4444; font-weight: 700; padding: 4px 10px; border-radius: 5px; }"
        )
        self.safety_recovery_button.clicked.connect(self.safety_recovery_requested.emit)
        header.addWidget(self.safety_recovery_button)

        # V4.19.2 Runtime Worker Stop / Busy Guard v0.1.
        # Runtime Worker State / Busy Guard v0.1.
        # runtime_worker_stop_busy_guard_v0_1
        # V4.19.3 Runtime Worker Pause / Resume Cooperative Controls v0.1.
        # runtime_worker_pause_resume_v0_1
        # Runtime Worker Pause / Resume v0.1: pause/resume requests are surfaced in the UI,
        # stop/cancel/busy guard remains active, and controls recover when the worker finishes/fails.
        # V4.19.4 Safe UI Run Path Migration v0.1 / safe_ui_run_migration_v0_1.
        # V4.19.5 Worker Run Report / Lifecycle Trace Polish v0.1.
        # V4.20.0 Capture / Vision Worker Boundary Contract v0.1.
        # runtime_service_requirement_audit_v0_1 / worker_eligibility_analysis_v0_1 / capture_vision_worker_boundary_contract_v0_1.
        # capture_provider_audit_v0_1 / capture_provider_split_headless_frame_contract_v0_1 / headless_frame_snapshot_v0_1.
        # TemplateMatch Headless Node Adapter v0.1 / template_match_headless_node_adapter_v0_1 / headless_template_probe_request_v0_1.
        # Headless TemplateMatch Coordinate / Parity Guard v0.1 / headless_template_coordinate_parity_guard_v0_1 / headless_template_parity.txt / headless_template_parity.json.
        # Headless TemplateMatch ActionTarget Dry-run Integration v0.1 / headless_template_action_target_dry_run_integration_v0_1 / headless_template_action_target_focus.
        # capture_provider_focus / last_capture_provider_focus expose Qt/QPixmap vs future FrameSnapshot/headless capture boundary.
        # worker_eligibility_focus / last_worker_eligibility_focus expose why a plan can enter Worker or must fallback.
        # worker_run_lifecycle_trace_v0_1 / runtime_worker_focus / last_runtime_worker_focus are rendered in run_summary and debug_surface_summary tabs.
        # Normal main dry-run can enter Runtime Worker only when no Qt vision/input services are required;
        # unsafe paths automatically fall back to the synchronous UI run path.
        # V4.19.1 Runtime Toolbar Layout Pass v1 / Debug Dock Button Groups v1.
        # Top Runtime Toolbar compact mode is mirrored in MainWindow; this panel provides grouped dock actions.
        # Keep every existing action, but expose secondary actions through compact menu buttons.
        # Markers for ui-debug-surface --check: 运行组 / 测试组 / 报告组 / 停止后台 / 取消后台 / 暂停后台 / 继续后台.
        header.addWidget(self._make_action_menu_button(
            "运行组",
            "主运行与 Runtime Worker Thread v0.1 协作式控制。验证、编译、自检已迁移到 Project Diagnostics。",
            [
                ("运行", "主运行：安全 dry_run 路径自动进入 Runtime Worker；需要 Qt 识别 probe 或真实输入时回退同步 UI 路径。", self.run_requested.emit),
                ("后台Dry-run", "在线程中运行最小 RuntimePlan dry-run；不执行真实截图/QPixmap/真实输入。", self.worker_dry_run_requested.emit),
                ("暂停后台", "协作式暂停当前后台任务；不硬挂起线程。", self.worker_pause_requested.emit),
                ("继续后台", "继续已暂停后台任务，保持同一个 run_id。", self.worker_resume_requested.emit),
            ],
        ))
        header.addWidget(self._make_action_menu_button(
            "测试组",
            "识别调试入口。真实截图/识别由 Saved Blueprint 的 CaptureTransport 资源控制；顶部“输入实测：关闭/开启”只控制真实鼠标/键盘输入。",
            [
                ("识别调试", "只调试真实截图识别与控制流；输入动作仍为 dry_run，并会尊重 wait / RunControl。", self.vision_run_requested.emit),
                ("OCR 环境", "查看现有 OCR 环境与语言配置。", self.ocr_environment_requested.emit),
            ],
        ))
        header.addWidget(self._make_action_menu_button(
            "报告组",
            "刷新报告、清理当前 tab 或清空所有调试输出。",
            [
                ("刷新报告", "从 runs/latest 读取 run_summary / failure_report / preview_index，并显示到调试面板。", self.debug_surface_refresh_requested.emit),
                ("清空当前", "清空当前调试 tab 文本。", self.clear_current_tab),
                ("清空全部", "清空所有调试 tab 文本。", self.clear_all_tabs),
            ],
        ))
        # Resource Audit / Project Bundle actions moved to ProjectDiagnosticsPanel in V4.34.2.

        header.addSpacing(10)

        self.ocr_runtime_enable_check = QCheckBox("OCR 旧版运行开关（已退休）")
        self.ocr_runtime_enable_check.setObjectName("OCRRuntimeReadOnlyEnableCheck")
        self.ocr_runtime_enable_check.setChecked(False)
        self.ocr_runtime_enable_check.setEnabled(False)
        self.ocr_runtime_enable_check.setVisible(False)
        self.ocr_runtime_enable_check.setProperty("canonicalProductRuntimeRole", "preview_only_legacy_gate_retired")
        self.ocr_runtime_enable_check.setStyleSheet(
            "QCheckBox#OCRRuntimeReadOnlyEnableCheck { border: 1px solid palette(mid); border-radius: 5px; padding: 4px 8px; font-weight: 600; }"
            "QCheckBox#OCRRuntimeReadOnlyEnableCheck:checked { border-color: #38bdf8; background: #0c4a6e; }"
        )
        self.ocr_runtime_enable_check.setToolTip(
            "旧版 Qt Runtime 注入已退休。正式蓝图运行只走 Canonical Application Entry；OCR 仅保留节点级手动预览/环境诊断。"
        )
        self.ocr_watcher_monitor_enable_check = QCheckBox("OCR Watcher 旧版运行开关（已退休）")
        self.ocr_watcher_monitor_enable_check.setObjectName("OCRWatcherMonitorLimitedEnableCheck")
        self.ocr_watcher_monitor_enable_check.setChecked(False)
        self.ocr_watcher_monitor_enable_check.setEnabled(False)
        self.ocr_watcher_monitor_enable_check.setVisible(False)
        self.ocr_watcher_monitor_enable_check.setProperty("canonicalProductRuntimeRole", "preview_only_legacy_gate_retired")
        self.ocr_watcher_monitor_enable_check.setStyleSheet(
            "QCheckBox#OCRWatcherMonitorLimitedEnableCheck { border: 1px solid palette(mid); border-radius: 5px; padding: 4px 8px; font-weight: 600; }"
            "QCheckBox#OCRWatcherMonitorLimitedEnableCheck:checked { border-color: #a78bfa; background: #4c1d95; }"
        )
        self.ocr_watcher_monitor_enable_check.setToolTip(
            "旧版 Qt Watcher executor 注入已退休。手动诊断能力保留；正式产品运行等待 Saved Blueprint 资源与 canonical materialization。"
        )
        self.ocr_backend_status_label = QLabel("OCR: 未探测")
        self.ocr_backend_status_label.setObjectName("OCRBackendStatusLabel")
        self.ocr_backend_status_label.setToolTip("OCR backend adapter registry 的可用性摘要。节点级手动预览不依赖此 Runtime gate。")
        self.ocr_environment_button = QPushButton("OCR 环境")
        self.ocr_environment_button.setObjectName("OCREnvironmentReadinessButton")
        self.ocr_environment_button.setToolTip("查看 RapidOCR / Tesseract、已安装语言包和中英环境准备方式。")
        self.ocr_environment_button.clicked.connect(self.ocr_environment_requested.emit)

        self.yolo_runtime_enable_check = QCheckBox("YOLO 旧版运行开关（已退休）")
        self.yolo_runtime_enable_check.setObjectName("YOLORuntimeReadOnlyEnableCheck")
        self.yolo_runtime_enable_check.setChecked(False)
        self.yolo_runtime_enable_check.setEnabled(False)
        self.yolo_runtime_enable_check.setVisible(False)
        self.yolo_runtime_enable_check.setProperty("canonicalProductRuntimeRole", "preview_only_legacy_gate_retired")
        self.yolo_runtime_enable_check.setStyleSheet(
            "QCheckBox#YOLORuntimeReadOnlyEnableCheck { border: 1px solid palette(mid); border-radius: 5px; padding: 4px 8px; font-weight: 600; }"
            "QCheckBox#YOLORuntimeReadOnlyEnableCheck:checked { border-color: #f59e0b; background: #78350f; }"
        )
        self.yolo_runtime_enable_check.setToolTip(
            "正式蓝图运行由 Canonical Application Entry 接通 YOLO 后端。"
        )
        self.yolo_watcher_monitor_enable_check = QCheckBox("YOLO Watcher 旧版运行开关（已退休）")
        self.yolo_watcher_monitor_enable_check.setObjectName("YOLOWatcherMonitorLimitedEnableCheck")
        self.yolo_watcher_monitor_enable_check.setChecked(False)
        self.yolo_watcher_monitor_enable_check.setEnabled(False)
        self.yolo_watcher_monitor_enable_check.setVisible(False)
        self.yolo_watcher_monitor_enable_check.setProperty("canonicalProductRuntimeRole", "preview_only_legacy_gate_retired")
        self.yolo_watcher_monitor_enable_check.setStyleSheet(
            "QCheckBox#YOLOWatcherMonitorLimitedEnableCheck { border: 1px solid palette(mid); border-radius: 5px; padding: 4px 8px; font-weight: 600; }"
            "QCheckBox#YOLOWatcherMonitorLimitedEnableCheck:checked { border-color: #fb7185; background: #881337; }"
        )
        self.yolo_watcher_monitor_enable_check.setToolTip(
            "正式蓝图中的 YOLO Watcher 由本次运行的观察与调度契约控制。"
        )
        self.yolo_gate_context_label = QLabel("YOLO：当前蓝图无相关节点")
        self.yolo_gate_context_label.setObjectName("YOLOGateContextLabel")
        self.yolo_gate_context_label.setStyleSheet(
            "QLabel#YOLOGateContextLabel { border: 1px solid palette(mid); border-radius: 5px; padding: 4px 8px; }"
        )
        self.yolo_gate_context_label.setToolTip(
            "展示当前蓝图使用的独立 YOLO 检测与观察节点。"
        )
        self.yolo_backend_status_label = QLabel("YOLO: 未探测")
        self.yolo_backend_status_label.setObjectName("YOLOBackendStatusLabel")
        self.yolo_backend_status_label.setToolTip("YOLO backend adapter registry 的可用性摘要。节点级手动预览不依赖此 Runtime gate。")
        self.set_yolo_project_requirements(runtime_node_count=0, watcher_node_count=0)

        layout.addLayout(header)
        self._critical_failure_source_status = ""
        self._critical_failure_view = None
        # Final UI closure: the top Runtime Command Island owns operational
        # controls. The debug center is a read-only runtime-information surface.
        for legacy_control in (
            self.worker_stop_button,
            self.worker_cancel_button,
            self.worker_pause_button,
            self.worker_resume_button,
        ):
            legacy_control.setVisible(False)
        self.worker_state_label.setToolTip(
            "只读显示当前 canonical worker/run 生命周期；控制入口位于顶部运行区。"
        )

        self.run_health_card = QWidget(self)
        health_layout = QVBoxLayout(self.run_health_card)
        self.run_health_label = QLabel(textFormat=Qt.TextFormat.PlainText)
        self.run_health_label.setWordWrap(True)
        self.open_l2_health_button = QPushButton("打开 L2 回放定位未命中帧")
        health_layout.addWidget(self.run_health_label)
        health_layout.addWidget(self.open_l2_health_button, alignment=Qt.AlignmentFlag.AlignLeft)
        self.run_health_card.hide()
        layout.addWidget(self.run_health_card)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)

        self.log_text = self._make_text_edit("运行日志、工具输出、后续 Runner 日志。")
        self.validation_text = self._make_text_edit("验证结果会显示在这里。")
        self.compile_text = self._make_text_edit("编译预览摘要会显示在这里。")
        self.run_result_text = self._make_text_edit("主运行结果、路径、脚本日志和 trace 会显示在这里。")
        self.self_check_text = self._make_text_edit("自检结果会显示在这里。")
        self.runtime_plan_text = self._make_text_edit("RuntimePlan 原始结构会显示在这里。")
        self.capture_window_widget, self.capture_window_text = self._make_capture_window_tab()
        self.recognition_text = self._make_text_edit("模板匹配、颜色识别、OCR、YOLO 等识别测试结果会显示在这里。")
        self.recognition_json_text = self._make_text_edit("统一 RecognitionResult v0 原始 JSON 会显示在这里。")
        self.ocr_diagnostics_text = self._make_text_edit(
            "OCR Watcher / Monitor 后端调用、耗时、识别文本、命中原因与事件来源会显示在这里。"
        )
        self.ocr_diagnostics_text.setObjectName("OCRWatcherMonitorDiagnosticsText")
        self.yolo_diagnostics_text = self._make_text_edit(
            "YOLO Watcher / Monitor 后端调用、模型、类别、置信度、检测框与事件来源会显示在这里。"
        )
        self.yolo_diagnostics_text.setObjectName("YOLOWatcherMonitorDiagnosticsText")
        self.input_text = self._make_text_edit("OutputBackend / InputService v2 输出运行结果会显示在这里。")
        self.input_page = QWidget()
        input_layout = QVBoxLayout(self.input_page)
        input_layout.setContentsMargins(0, 0, 0, 0)
        self.input_details_button = QToolButton()
        self.input_details_button.setText("技术详情（JSON）")
        self.input_details_button.setCheckable(True)
        self.input_details_button.setEnabled(False)
        self.input_copy_button = QPushButton("复制显示的 JSON")
        self.input_copy_button.clicked.connect(lambda: QApplication.clipboard().setText(self.input_json_text.toPlainText()))
        self.input_evidence_button = QPushButton("打开运行原件")
        self.input_evidence_button.clicked.connect(self._open_input_evidence)
        self.input_json_text = self._make_text_edit("展开后显示缩进 JSON。")
        self._input_payload = None
        self._input_evidence_path = None
        for edit in (self.input_text, self.input_json_text):
            edit.setLineWrapMode(QPlainTextEdit.WidgetWidth)
            edit.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        details_controls = QHBoxLayout()
        for button in (self.input_details_button, self.input_copy_button, self.input_evidence_button):
            details_controls.addWidget(button)
        details_controls.addStretch(1)
        input_layout.addWidget(self.input_text, 2)
        input_layout.addLayout(details_controls)
        input_layout.addWidget(self.input_json_text, 3)
        self.input_details_button.toggled.connect(self._toggle_input_details)
        self._toggle_input_details(False)
        self.error_text = self._make_text_edit("错误报告、异常信息和后续 failure artifacts 摘要会显示在这里。")
        self.run_summary_text = self._make_text_edit("runs/latest/run_summary.txt 会显示在这里。")
        self.failure_report_text = self._make_text_edit("runs/latest/failure_report.txt 会显示在这里。")
        self.preview_index_text = self._make_text_edit("runs/latest/preview_index.txt 会显示在这里。")
        self.debug_surface_text = self._make_text_edit("V4.14.12 UI Debug Surface 索引、文件路径和 JSON 摘要会显示在这里。V4.15.6.2 会显示 connected_templates / resource_binding / templates [多输入]。")
        self.scope_text = self._make_text_edit("V4.15.6 Watcher / Monitor Scope 接管范围、owner monitor 和消费关系会显示在这里。")
        self.state_machine_text = self._make_text_edit("V4.17.2 StateMachine / MonitorScope 当前状态、active_scope、转移历史和 state.assert 结果会显示在这里。")
        self.watcher_monitor_text = self._make_text_edit("V4.15.1 Watcher / Monitor 事件日志、命中摘要和等待结果会显示在这里。")
        self.resource_audit_text = self._make_text_edit("V4.18.2 Resource Audit Action Surface：resource_audit.txt/json、缺失资源、重复路径、未使用资源和修复建议会显示在这里。")
        self.project_bundle_text = self._make_text_edit("V4.18.2 Project Bundle Action Surface：project_bundle_manifest.json、复制文件、缺失文件、输出目录和可打开入口会显示在这里。")
        self.worker_eligibility_text = self._make_text_edit("V4.20.0 Capture / Vision Worker Boundary Contract：runtime_service_requirement_audit_v0_1、worker_eligibility_analysis_v0_1、阻止 Worker 的节点和服务需求会显示在这里。")
        self.subblueprint_trace_widget = self._make_subblueprint_trace_tab()

        # V4.34.2 Runtime / Debug Information Architecture.
        # The Debug Center has seven stable top-level concepts instead of a
        # flat 20+ tab wall. Project-level validation/compile/audit widgets are
        # adopted by ProjectDiagnosticsPanel after construction.
        self.overview_text = self._make_text_edit(
            "当前运行状态、项目、最近路径与关键结果会显示在这里。"
        )
        self.overview_text.setObjectName("DebugCenterOverviewText")
        self.overview_text.setLineWrapMode(QPlainTextEdit.WidgetWidth)
        self.log_text.setObjectName("DebugCenterTimelineText")
        self.log_text.document().setMaximumBlockCount(4000)

        recognition_tabs = QTabWidget()
        recognition_tabs.setObjectName("DebugCenterRecognitionTabs")
        recognition_tabs.addTab(self.capture_window_widget, "截图 / 窗口")
        recognition_tabs.addTab(self.recognition_text, "识别结果")
        recognition_tabs.addTab(self.ocr_diagnostics_text, "OCR 诊断")
        recognition_tabs.addTab(self.yolo_diagnostics_text, "YOLO 诊断")
        recognition_tabs.addTab(self.recognition_json_text, "Recognition JSON")

        recognition_environment = QWidget()
        environment_layout = QVBoxLayout(recognition_environment)
        for label in (self.ocr_backend_status_label, self.yolo_gate_context_label, self.yolo_backend_status_label):
            label.setWordWrap(True)
            label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            environment_layout.addWidget(label)
        environment_layout.addWidget(self.ocr_environment_button, alignment=Qt.AlignLeft)
        environment_layout.addStretch(1)
        recognition_tabs.addTab(self._scrollable_page(recognition_environment), "识别环境")

        event_state_tabs = QTabWidget()
        event_state_tabs.setObjectName("DebugCenterEventStateTabs")
        event_state_tabs.addTab(self.watcher_monitor_text, "Watcher / Monitor")
        event_state_tabs.addTab(self.scope_text, "Scope / 范围")
        event_state_tabs.addTab(self.state_machine_text, "状态机")

        routing_tabs = QTabWidget()
        routing_tabs.setObjectName("DebugCenterRoutingTabs")
        routing_tabs.addTab(self.run_result_text, "运行结果")
        routing_tabs.addTab(self.run_summary_text, "运行报告")
        routing_tabs.addTab(self._scrollable_page(self.subblueprint_trace_widget), "子蓝图调用")
        history = QWidget()
        history_layout = QVBoxLayout(history)
        history_toolbar = QHBoxLayout()
        self.history_run_combo = QComboBox()
        self.history_run_combo.setObjectName("TaskHistoryRunCombo")
        self.history_run_combo.setToolTip("选择历史 Run（仅切换页头，不加载全量步骤）。")
        self.history_run_combo.currentIndexChanged.connect(lambda _idx: self._emit_continuity_query(reset_page=True))
        self.history_filter_combo = QComboBox()
        self.history_filter_combo.setObjectName("TaskHistoryFilterCombo")
        for label, value in (
            ("全部步骤", "all"),
            ("仅异常 (失败/拒绝/Unknown)", "anomalies"),
            ("仅失败 (Failed)", "failed"),
            ("仅拒绝 (Rejected)", "rejected"),
            ("仅 Unknown", "unknown"),
        ):
            self.history_filter_combo.addItem(label, value)
        self.history_filter_combo.currentIndexChanged.connect(lambda _idx: self._emit_continuity_query(reset_page=True))
        self.history_node_search = QLineEdit()
        self.history_node_search.setObjectName("TaskHistoryNodeSearch")
        self.history_node_search.setPlaceholderText("按节点 ID 筛选...")
        self.history_node_search.returnPressed.connect(lambda: self._emit_continuity_query(reset_page=True))
        history_refresh = QPushButton("刷新任务历史（只读）")
        history_refresh.setObjectName("TaskHistoryRefreshButton")
        history_refresh.clicked.connect(self._on_history_refresh_clicked)
        history_toolbar.addWidget(self.history_run_combo, 2)
        history_toolbar.addWidget(self.history_filter_combo, 1)
        history_toolbar.addWidget(self.history_node_search, 1)
        history_toolbar.addWidget(history_refresh)
        history_layout.addLayout(history_toolbar)

        history_pager = QHBoxLayout()
        self.history_prev_button = QPushButton("上一页")
        self.history_prev_button.setObjectName("TaskHistoryPrevButton")
        self.history_prev_button.clicked.connect(lambda: self._step_continuity_page(-1))
        self.history_next_button = QPushButton("下一页")
        self.history_next_button.setObjectName("TaskHistoryNextButton")
        self.history_next_button.clicked.connect(lambda: self._step_continuity_page(1))
        self.history_page_label = QLabel("第 1/1 页 · 0 步")
        self.history_page_label.setObjectName("TaskHistoryPageLabel")
        self.history_step_combo = QComboBox()
        self.history_step_combo.setObjectName("TaskHistoryStepCombo")
        self.history_step_detail_button = QPushButton("查看选中步骤原始回执")
        self.history_step_detail_button.setObjectName("TaskHistoryStepDetailButton")
        self.history_step_detail_button.clicked.connect(self._request_selected_step_detail)
        history_pager.addWidget(self.history_prev_button)
        history_pager.addWidget(self.history_next_button)
        history_pager.addWidget(self.history_page_label)
        history_pager.addWidget(self.history_step_combo, 2)
        history_pager.addWidget(self.history_step_detail_button)
        history_layout.addLayout(history_pager)

        self.task_continuity_text = self._make_text_edit("重新打开原 Blueprint 后刷新，可查看跨进程任务历史。")
        self.history_step_detail_text = self._make_text_edit("选择上方某一步后点击“查看选中步骤原始回执”，按需加载单步 Canonical 回执。")
        history_splitter = QSplitter(Qt.Vertical)
        history_splitter.addWidget(self.task_continuity_text)
        history_splitter.addWidget(self.history_step_detail_text)
        history_splitter.setStretchFactor(0, 3)
        history_splitter.setStretchFactor(1, 2)
        history_layout.addWidget(history_splitter, 1)
        routing_tabs.addTab(self._scrollable_page(history), "任务历史")
        from automation_studio.ui_qt.widgets.task_agenda_panel import TaskAgendaPanel
        self.task_agenda = TaskAgendaPanel()
        routing_tabs.addTab(self._scrollable_page(self.task_agenda), "计划任务推进")
        from automation_studio.ui_qt.widgets.authored_skill_review_panel import AuthoredSkillReviewPanel
        self.skill_review = AuthoredSkillReviewPanel()
        routing_tabs.addTab(self._scrollable_page(self.skill_review), "技能审阅 / Library")

        error_tabs = QTabWidget()
        error_tabs.setObjectName("DebugCenterErrorTabs")
        self.diagnostic_detail_text = self._make_text_edit("点击快捷跳转或单个诊断条目时在此显示只读明细，不覆盖运行报告。")
        self.diagnostic_detail_text.setObjectName("DebugCenterDiagnosticDetailText")
        self.run_failure_page = QWidget()
        failure_layout = QVBoxLayout(self.run_failure_page)
        failure_layout.setContentsMargins(4, 4, 4, 4)
        self.critical_failure_button = QPushButton("定位关键故障")
        self.critical_failure_button.setObjectName("LocateCriticalFailure")
        self.critical_failure_button.clicked.connect(self.critical_failure_focus_requested.emit)
        self.critical_failure_button.hide()
        self.critical_failure_label = QLabel()
        self.critical_failure_label.setTextFormat(Qt.PlainText)
        self.critical_failure_label.setWordWrap(True)
        self.critical_failure_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.critical_failure_label.hide()
        failure_layout.addWidget(self.critical_failure_button, alignment=Qt.AlignLeft)
        failure_layout.addWidget(self.critical_failure_label)
        self.critical_failure_details = self._make_text_edit("尚无本次运行的故障详情。")
        self.critical_failure_details.setObjectName("DebugFailureTechnicalDetails")
        failure_layout.addWidget(self.critical_failure_details, 1)
        self._failure_details_pending = False

        error_tabs.addTab(self.error_text, "错误报告")
        error_tabs.addTab(self.failure_report_text, "失败报告")
        error_tabs.addTab(self.failure_repair if False else self.diagnostic_detail_text, "单条诊断详情")
        from automation_studio.ui_qt.widgets.failure_repair_panel import FailureRepairPanel
        self.failure_repair = FailureRepairPanel()
        error_tabs.insertTab(2, self._scrollable_page(self.failure_repair), "失败修订")

        error_tabs.addTab(self.run_failure_page, "本次运行故障")
        error_tabs.currentChanged.connect(self._render_failure_details_if_visible)
        self.tabs.currentChanged.connect(self._render_failure_details_if_visible)

        for tabs in (self.tabs, error_tabs, recognition_tabs, event_state_tabs, routing_tabs):
            tabs.setUsesScrollButtons(True)
            tabs.tabBar().setExpanding(False)
            tabs.setElideMode(Qt.ElideRight)
        self.tabs.setObjectName("DebugCenterTabs")
        self.tabs.addTab(self._make_run_battle_page(), "运行战报")
        self.tabs.addTab(self.overview_text, "概览")
        self.tabs.addTab(error_tabs, "错误")
        self.tabs.addTab(self.log_text, "时间线")
        self.tabs.addTab(recognition_tabs, "识别")
        self.tabs.addTab(self.input_page, "输入")
        self.tabs.addTab(event_state_tabs, "事件 / 状态")
        self.tabs.addTab(routing_tabs, "运行闭环")

        self.append_log("调试中心已就绪。项目级验证与编译位于项目诊断。")

    def _make_run_battle_page(self) -> QWidget:
        self._battle_current: dict[str, Any] = {}
        self._battle_display: dict[str, Any] = {}
        self._battle_history_path = ""
        self._battle_reader = SingleFlightRead(self)
        self._battle_reader.ready.connect(self._show_battle_read)
        self._battle_reader.failed.connect(lambda exc: self.battle_status.setText(f"证据读取失败：{exc}"))

        self.battle_page = QWidget()
        layout = QVBoxLayout(self.battle_page)
        toolbar = QHBoxLayout()
        current = QPushButton("当前 Run")
        current.clicked.connect(self.show_current_battle_report)
        archive = QPushButton("打开历史 Run…")
        archive.clicked.connect(self._choose_battle_archive)
        self.battle_raw = QPushButton("原始归档")
        self.battle_raw.clicked.connect(self._open_battle_raw)
        self.battle_locate = QPushButton("定位当前故障")
        self.battle_locate.clicked.connect(self.critical_failure_focus_requested.emit)
        for button in (current, archive, self.battle_raw, self.battle_locate):
            toolbar.addWidget(button)
        toolbar.addStretch()
        layout.addLayout(toolbar)
        self.battle_status = QLabel("尚无运行记录")
        self.battle_status.setWordWrap(True)
        layout.addWidget(self.battle_status)
        self.battle_summary = self._make_text_edit("运行开始或打开历史归档后显示战报。")
        self.battle_summary.setLineWrapMode(QPlainTextEdit.WidgetWidth)
        self.battle_events = QTreeWidget()
        self.battle_events.setRootIsDecorated(False)
        self.battle_events.setHeaderLabels(["时间", "关键事件", "节点 / 结果"])
        self.battle_events.itemActivated.connect(lambda *_: self._read_selected_battle_event())
        self.battle_detail = QPushButton("查看选中事件的证据")
        self.battle_detail.clicked.connect(self._read_selected_battle_event)
        split = QSplitter(Qt.Vertical)
        split.addWidget(self.battle_summary)
        split.addWidget(self.battle_events)
        layout.addWidget(split, 1)
        layout.addWidget(self.battle_detail)
        self.show_current_battle_report()
        return self.battle_page

    def _choose_battle_archive(self) -> None:
        directory = str(resolve_canonical_run_output_dir() / "canonical_runs")
        path, _ = QFileDialog.getOpenFileName(self, "选择 Canonical 运行归档", directory, "运行归档 (*.json *.json.gz)")
        if path:
            self.open_battle_archive(path)

    def open_battle_archive(self, path: str) -> None:
        if self._battle_reader.request(lambda: ("archive", path, read_run_battle_report(path))):
            self._battle_history_path = path
            self._render_battle_report({})
            self.battle_status.setText("正在读取历史 Run…")
        else:
            self.battle_status.setText("证据读取正在进行，请稍候")

    def _show_battle_read(self, reply: tuple) -> None:
        kind, identity, payload = reply
        if kind == "archive" and identity == self._battle_history_path:
            self._render_battle_report(payload)
        elif kind == "detail" and identity == (self._battle_display.get("run_id"), self._battle_display.get("evidence_path")):
            self.battle_status.setText(f"Run {identity[0]}")
            self.diagnostic_detail_text.setPlainText(payload)
            self.focus_diagnostic_detail()

    def _open_battle_raw(self) -> None:
        path = self._battle_display.get("evidence_path")
        if path:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(path).resolve())))

    def _read_selected_battle_event(self) -> None:
        item = self.battle_events.currentItem()
        path = self._battle_display.get("evidence_path")
        run_id = self._battle_display.get("run_id")
        if item is not None and path:
            reference = item.data(0, Qt.UserRole)
            if self._battle_reader.request(lambda: (
                    "detail", (run_id, path), read_run_battle_detail(path, run_id, reference))):
                self.battle_status.setText("正在读取选中事件的证据…")

    def show_current_battle_report(self) -> None:
        self._battle_history_path = ""
        self._render_battle_report(self._battle_current)

    def current_battle_report(self, run_id: str) -> dict[str, Any] | None:
        if self._battle_current.get("run_id") == run_id:
            return self._battle_current
        return None

    def show_live_battle_progress(self, view) -> None:
        if view.run_id == self._battle_current.get("run_id") and self._battle_current.get("evidence_path"):
            return
        report = {
            "run_id": view.run_id, "blueprint": view.project_name or Path(view.source_blueprint_path).stem,
            "state": view.lifecycle_state, "started_at": view.started_at,
            "terminal_reason": view.terminal_reason,
        }
        if view.terminal:
            from automation_studio.product_run_viewmodel import thaw_value

            result = {key: thaw_value(value) for key, value in view.result_summary}
            receipt = {key: thaw_value(value) for key, value in view.receipt_summary}
            cleanup = receipt.get("terminal_cleanup_receipt") or {}
            report.update(state=receipt.get("run_state") or view.lifecycle_state,
                          budget_mode=(result.get("run_budget") or {}).get("mode", ""),
                          steps=result.get("visited_count"), elapsed_ms=result.get("run_elapsed_ms"),
                          input_release=cleanup.get("terminal_input_release_confirmed"),
                          cleanup_complete=cleanup.get("cleanup_complete"),
                          terminal_reason=receipt.get("terminal_reason") or view.terminal_reason,
                          error=receipt.get("error"), execution_ok=receipt.get("ok"),
                          effect_state=(receipt.get("semantic_verification") or {}).get("state"))
        self.show_current_run_battle_report(report)

    def show_current_run_battle_report(self, report: dict[str, Any]) -> None:
        if report == self._battle_current:
            return
        self._battle_current = report
        if not self._battle_history_path:
            self._render_battle_report(report)

    def _render_battle_report(self, report: dict[str, Any]) -> None:
        self._battle_display = report
        run_id = report.get("run_id")
        path = report.get("evidence_path")
        self.battle_raw.setEnabled(bool(path))
        self._refresh_battle_locator()
        self.battle_events.clear()
        rows = report.get("timeline", ())
        self.battle_detail.setEnabled(bool(rows and path))
        self.battle_status.setText(f"Run {run_id}" if run_id else "尚无运行记录")
        if not run_id:
            self.battle_summary.clear()
            return
        state = report.get("state", "")
        state_label = {"completed": "自然完成", "stopped": "已停止", "cancelled": "已取消",
                       "failed": "运行失败", "timeout": "运行超时", "ACCEPTED": "已接收",
                       "COMPILING": "正在编译", "MATERIALIZING": "正在准备", "RUNNING": "运行中",
                       "PAUSED": "已暂停", "STOPPING": "正在停止"}.get(state, state)
        released = report.get("input_release")
        elapsed = report.get("elapsed_ms")
        duration = "待终态统计"
        if elapsed is not None:
            minutes, seconds = divmod(elapsed / 1000, 60)
            duration = f"{int(minutes)} 分 {seconds:.3f} 秒"
        steps = report.get("steps")
        lines = [report.get("blueprint") or "蓝图名称未记录",
                 f"{state_label} · {duration} · {steps if steps is not None else '—'} 步",
                 f"开始 {report.get('started_at') or '—'}",
                 f"运行模式 { {'finite': '有限', 'continuous': '持续'}.get(report.get('budget_mode'), '—') }"]
        if path or "execution_ok" in report:
            from automation_studio.run_battle_report import format_terminal_reason

            effect = report.get("effect_state")
            effect_label = {"VERIFIED": "VERIFIED", "REJECTED": "FAILED（因果拒绝）"}.get(effect, "UNVERIFIED")
            release_label = {True: "已确认", False: "未确认"}.get(released, "未记录")
            reason_code = str(report.get("terminal_reason") or "")
            reason_text = report.get("terminal_reason_label") or format_terminal_reason(reason_code)
            lines.extend([f"输入释放 {release_label} · 业务效果 {effect_label}",
                          f"终止原因 {reason_text}"])
            budget_detail = report.get("budget_termination")
            if isinstance(budget_detail, dict) and budget_detail.get("gate_id"):
                gate_elapsed = budget_detail.get("elapsed_ms", 0)
                gate_limit = budget_detail.get("max_elapsed_ms", 0)
                gate_cycles = budget_detail.get("started_cycles", 0)
                gate_max_cycles = budget_detail.get("max_cycles", 0)
                lines.append(
                    f"触发闸门 {budget_detail['gate_id']} · 耗时 {gate_elapsed / 1000:.3f}s"
                    + (f" / 上限 {gate_limit / 1000:.3f}s" if gate_limit else "")
                    + f" · 周期 {gate_cycles}/{gate_max_cycles}"
                )
            if report.get("execution_ok") and state == "completed" and released is True:
                banner = {
                    "bounded_elapsed_budget_completed": "本次运行因循环时间预算达到而结束，输入已释放",
                    "bounded_cycle_budget_completed": "本次运行因循环周期预算达到而结束，输入已释放",
                    "bounded_dispatch_budget_completed": "本次运行因循环派发预算达到而结束，输入已释放",
                }.get(reason_code, "本次运行正常结束，输入已释放")
                lines.insert(0, banner)
            if report.get("error"):
                lines.append(str(report["error"][:600]))
                lines.append(f"故障节点 {report.get('failure_node') or '未确认'}")
            if report.get("cleanup_complete") is False:
                lines.append("需要关注：终态清理未完成")
            if not path:
                lines.append("本次结果已返回，归档尚未就绪")
            handoffs = report.get("handoffs") or {}
            lines.append("条件任务交接 " + ("、".join(f"{name} × {count}" for name, count in handoffs.items()) or "暂无可确认次数"))
            skills = report.get("skill_dispatch_receipts") or {}
            lines.append("技能派发回执 " + ("、".join(
                f"{name} " + " / ".join(f"{status} × {count}" for status, count in counts.items())
                for name, counts in skills.items()) or "暂无可确认次数"))
            if path:
                drop = report.get("dropped_trace_entries")
                omitted_visits = report.get("omitted_visits")
                lines.append(f"步数来源 {report.get('step_source')} · 已淘汰访问记录 "
                             f"{omitted_visits if omitted_visits is not None else '未记录'}")
                lines.append(f"时间线 {report.get('timeline_source')} · 展示 {len(rows)} 项 · Trace 淘汰 "
                             f"{drop if drop is not None else '未知'} · 关键事件窗口省略 {report.get('omitted_key_events', 0)} 项")
        self._set_plain_text_preserving_scroll(self.battle_summary, "\n".join(lines))
        for row in rows:
            stamp = row["timestamp"] or "未记录"
            display_time = stamp.partition("T")[2].removesuffix("Z") if "T" in stamp else stamp
            if row["timestamp_source"] == "observed":
                display_time += "（观测）"
            identity = " / ".join(filter(None, (row["node_id"], row["watcher_id"], row["executor_ref"])))
            effect = row["effect_state"].replace("REJECTED", "FAILED（因果拒绝）")
            detail = " · ".join(filter(None, (identity, row["outcome"], effect, row["detail"])))
            item = QTreeWidgetItem([display_time, row["label"], detail])
            item.setToolTip(0, stamp)
            item.setToolTip(2, detail)
            item.setData(0, Qt.UserRole, row["evidence_ref"])
            self.battle_events.addTopLevelItem(item)
        if rows:
            self.battle_events.setCurrentItem(self.battle_events.topLevelItem(0))

    def _refresh_battle_locator(self) -> None:
        failure = self._critical_failure_view
        self.battle_locate.setVisible(
            not self._battle_history_path and bool(self._battle_display.get("failure_node"))
            and failure is not None and failure.run_id == self._battle_display.get("run_id")
            and self.critical_failure_button.isEnabled()
        )

    def continuity_query_params(self) -> dict[str, Any]:
        run_data = self.history_run_combo.currentData() if hasattr(self, "history_run_combo") else None
        source_owner = ""
        run_id = ""
        if isinstance(run_data, dict):
            source_owner = str(run_data.get("owner", "") or "")
            run_id = str(run_data.get("run_id", "") or "")
        elif isinstance(run_data, str):
            run_id = run_data
        return {
            "source_owner": source_owner or str(self._history_query_state.get("source_owner", "") or ""),
            "run_id": run_id or str(self._history_query_state.get("run_id", "") or ""),
            "page": int(self._history_query_state.get("page", 1) or 1),
            "page_size": int(self._history_query_state.get("page_size", 50) or 50),
            "step_filter": str(
                self.history_filter_combo.currentData()
                if hasattr(self, "history_filter_combo") and self.history_filter_combo.currentData()
                else self._history_query_state.get("step_filter", "all")
            ),
            "node_query": str(
                self.history_node_search.text().strip()
                if hasattr(self, "history_node_search")
                else self._history_query_state.get("node_query", "")
            ),
        }

    def _on_history_refresh_clicked(self) -> None:
        self.task_continuity_requested.emit()

    def _emit_continuity_query(self, *, reset_page: bool = False) -> None:
        run_data = self.history_run_combo.currentData()
        if isinstance(run_data, dict):
            self._history_query_state["source_owner"] = str(run_data.get("owner", "") or "")
            self._history_query_state["run_id"] = str(run_data.get("run_id", "") or "")
        if reset_page:
            self._history_query_state["page"] = 1
        self._history_query_state["step_filter"] = str(self.history_filter_combo.currentData() or "all")
        self._history_query_state["node_query"] = self.history_node_search.text().strip()
        self.task_continuity_query_requested.emit(self.continuity_query_params())

    def _step_continuity_page(self, delta: int) -> None:
        current_page = int(self._history_query_state.get("page", 1) or 1)
        max_page = max(1, int(self._history_total_pages or 1))
        next_page = max(1, min(max_page, current_page + int(delta)))
        if next_page != current_page:
            self._history_query_state["page"] = next_page
            self.task_continuity_query_requested.emit(self.continuity_query_params())

    def _request_selected_step_detail(self) -> None:
        data = self.history_step_combo.currentData()
        if isinstance(data, dict) and data.get("run_id"):
            self.task_continuity_step_detail_requested.emit(dict(data))

    def show_task_continuity_step_detail(self, detail: dict[str, Any] | None) -> None:
        if not detail:
            self.history_step_detail_text.setPlainText("未找到选中步骤的持久回执记录。")
            return
        try:
            body = json.dumps(detail, ensure_ascii=False, indent=2)
        except Exception:
            body = str(detail)
        self.history_step_detail_text.setPlainText(body)

    def show_task_continuity(self, snapshot: dict[str, Any]) -> None:
        lines = ["任务历史 · 只读", "历史事实不恢复 Runner、输入授权、InputOwnership 或 FrameLease。",
            "继续前需要新请求、新鲜观察、版本审查及必要的新授权。", ""]
        current = snapshot.get("current_document", {})
        if current and not current.get("task_source", {}).get("document_path"):
            lines.append("当前为未保存文档：仅有本次编辑会话身份；下列历史不可自动投影到新文档。")
        if not snapshot.get("qt_writer_owned"):
            lines.append("本 Qt 实例未持有写入权；其他实例可能仍在运行，只能查阅历史。")
        if snapshot.get("admission_block"):
            lines.append("当前新运行被阻断：" + snapshot["admission_block"])

        sources = list(snapshot.get("sources", []) or [])
        is_paginated = any(
            isinstance(src, dict)
            and (src.get("schema") == "resident_task_continuity_page_v0_1" or "selected_run" in src)
            for src in sources
        )
        if is_paginated:
            run_choices: list[tuple[str, dict[str, str]]] = []
            primary_source: dict[str, Any] | None = None
            target_owner = str(self._history_query_state.get("source_owner", "") or "")
            target_run_id = str(self._history_query_state.get("run_id", "") or "")
            for src in sources:
                owner = str(src.get("owner", "") or "")
                for header in src.get("runs", []) or []:
                    if not isinstance(header, dict):
                        continue
                    rid = str(header.get("run_id", "") or "")
                    step_cnt = int(header.get("step_count", 0) or 0)
                    reason = str(header.get("terminal_reason", "") or ("ACTIVE" if header.get("is_active") else "-"))
                    label = f"[{owner}] {rid} · {step_cnt} 步 · {reason}"
                    run_choices.append((label, {"owner": owner, "run_id": rid}))
                    if primary_source is None and (not target_owner or target_owner == owner):
                        if not target_run_id or rid == target_run_id or src.get("selected_run"):
                            primary_source = src
            if primary_source is None and sources:
                primary_source = sources[0]

            selected_run_obj = (primary_source or {}).get("selected_run") if isinstance(primary_source, dict) else None
            selected_owner = str((primary_source or {}).get("owner", "") or "")
            selected_rid = str((selected_run_obj or {}).get("run_id", "") or "")

            self.history_run_combo.blockSignals(True)
            self.history_run_combo.clear()
            selected_combo_index = 0
            for idx, (label, meta) in enumerate(run_choices):
                self.history_run_combo.addItem(label, meta)
                if meta["owner"] == selected_owner and meta["run_id"] == selected_rid:
                    selected_combo_index = idx
            if run_choices:
                self.history_run_combo.setCurrentIndex(selected_combo_index)
            self.history_run_combo.blockSignals(False)

            page = int((primary_source or {}).get("page", 1) or 1)
            total_pages = int((primary_source or {}).get("total_pages", 0) or 0)
            total_steps = int((primary_source or {}).get("total_steps", 0) or 0)
            total_matching = int((primary_source or {}).get("total_matching_steps", 0) or 0)
            self._history_query_state["page"] = page
            self._history_total_pages = total_pages
            self.history_page_label.setText(
                f"第 {page}/{max(1, total_pages)} 页 · 匹配 {total_matching} / 共 {total_steps} 步"
            )
            self.history_prev_button.setEnabled(page > 1)
            self.history_next_button.setEnabled(total_pages > 0 and page < total_pages)

            self.history_step_combo.blockSignals(True)
            self.history_step_combo.clear()

            for source in sources:
                lines.extend([
                    f"来源：{source.get('owner', '')} | {source.get('journal_path', '')}",
                    f"当前 epoch：{source.get('current_host_epoch', '')} | previous：{source.get('previous_host_epoch', '')} | 记录数：{len(source.get('runs', []) or [])}",
                ])
                if source is not primary_source:
                    continue
                sel = source.get("selected_run")
                if not isinstance(sel, dict):
                    lines.append("此来源尚无当前 Task 的持久记录。")
                    continue
                blockers = list(sel.get("identity_blockers", []) or [])
                lines.extend([
                    "",
                    f"Task：{sel.get('task_id', '')} | Mode：{sel.get('execution_mode', '') or '-'}",
                    f"Run：{sel.get('run_id', '')} | epoch：{sel.get('host_epoch', '')} | Active：{sel.get('is_active', False)}",
                    f"执行文件：{sel.get('source_blueprint_path', '')}",
                    f"终态：{sel.get('terminal_reason') or '尚未终态'} | 错误：{sel.get('execution_error') or '-'}",
                    f"Input release：{sel.get('terminal_input_release_confirmed', False)} | 安全不确定：{sel.get('input_safety_uncertain', False)}",
                    f"当前版本阻断：{', '.join(blockers) or '无已发现漂移；执行仍须重新准入'}",
                    f"下一步：{sel.get('next_action', '')}",
                    f"当前筛选：{source.get('step_filter', 'all')} | 关键词：{source.get('node_query') or '-'} | 本页：{len(source.get('steps', []) or [])} 步",
                ])
                steps_list = list(source.get("steps", []) or [])
                if not steps_list:
                    lines.append("  （当前页/筛选条件下无匹配步骤）")
                for item in steps_list:
                    ordinal = item.get("ordinal", 0)
                    tick = item.get("tick_index")
                    nid = item.get("node_id", "")
                    op = item.get("node_op", "")
                    cat = str(item.get("category", "complete") or "complete")
                    ukind = str(item.get("unknown_kind", "") or "")
                    if cat == "verified":
                        verdict = "VERIFIED"
                    elif cat == "rejected":
                        verdict = "REJECTED"
                    elif cat == "unknown":
                        if ukind == "incomplete_non_effect":
                            verdict = "UNKNOWN（执行未返回；非外部效果节点）"
                        elif ukind == "not_dispatched":
                            verdict = "UNKNOWN（输入未派发；无效果结论）"
                        else:
                            verdict = "UNKNOWN"
                    else:
                        verdict = "已返回；无效果验证" if item.get("execution_returned") else "UNKNOWN"
                    err = f" · err={item['error']}" if item.get("error") else ""
                    lines.append(
                        f"  [{ordinal}] #{tick} {nid} · {op} · {verdict} · input_ok={item.get('input_ok')} · effect={item.get('effect_outcome') or '-'}{err}"
                    )
                    self.history_step_combo.addItem(
                        f"[{ordinal}] #{tick} {nid} ({verdict})",
                        {"owner": selected_owner, "run_id": selected_rid, "ordinal": int(ordinal)},
                    )
            self.history_step_combo.blockSignals(False)
            self._set_plain_text_preserving_scroll(self.task_continuity_text, "\n".join(lines))
            return

        for source in sources:
            lines.extend([f"来源：{source['owner']} | {source['journal_path']}",
                f"当前 epoch：{source['current_host_epoch']} | previous：{source['previous_host_epoch']}"])
            for item in reversed(source["runs"]):
                run = item["run"]
                origin = run.get("task_source", {})
                lines.extend(["", f"Task：{run.get('task_id', '')} | {origin.get('document_name', '')}",
                    f"Run：{run['run_id']} | PID：{run.get('process_id', 'UNKNOWN')} | epoch：{run['host_epoch']}",
                    f"原文档：{origin.get('document_path') or '未保存/来源未声明'} | dirty：{origin.get('dirty', 'UNKNOWN')}",
                    f"执行文件（历史路径，临时快照可能已删除）：{run.get('source_blueprint_path', '')}",
                    f"执行 SHA：{run.get('source_blueprint_sha256', '尚未编译')}",
                    f"Goal：{run.get('goal_ref') or '未声明'} | revision：{run.get('goal_revision') or '未声明'}",
                    f"终态：{run.get('terminal_reason') or '尚未终态'} | {run.get('execution_error') or run.get('canonical_receipt', {}).get('error', '')}",
                    f"Cleanup：{run.get('cleanup_complete', False)} | Input release：{run.get('terminal_input_release_confirmed', False)}",
                    f"当前版本阻断：{', '.join(item['identity_blockers']) or '无已发现漂移；执行仍须重新准入'}",
                    f"下一步：{item['next_action']}"])
                verdicts = {(ref["tick_index"], ref["node_id"]): verdict for key, verdict in (
                    ("verified_steps", "VERIFIED"), ("rejected_steps", "REJECTED"), ("unknown_steps", "UNKNOWN"))
                    for ref in item[key]}
                for ref in item.get("incomplete_non_effect_steps", []):
                    verdicts[(ref["tick_index"], ref["node_id"])] = "UNKNOWN（执行未返回；非外部效果节点）"
                for ref in item.get("not_dispatched_steps", []):
                    verdicts[(ref["tick_index"], ref["node_id"])] = "UNKNOWN（输入未派发；无效果结论）"
                run_steps = list(run.get("steps", []) or [])
                display_steps = run_steps if len(run_steps) <= 500 else run_steps[-500:]
                if len(run_steps) > 500:
                    lines.append(f"  ... 共 {len(run_steps)} 步，以下仅显示最后 500 步（完整历史请用分页视图）")
                for step in display_steps:
                    key = (step["tick_index"], step["node_id"])
                    status = verdicts.get(key, "已返回；无效果验证" if step.get("execution_returned") else "UNKNOWN")
                    lines.append(f"  #{key[0]} {key[1]} · {step.get('node_op', '')} · {step.get('outcome', '未返回')} · {status}")
                entered = {step["node_id"] for step in run_steps}
                unentered = [step["node_id"] for step in run.get("step_definitions", []) if step["node_id"] not in entered]
                if unentered:
                    lines.append("定义中未进入（含未选分支，不作完成声明）：" + ", ".join(unentered))
            if not source["runs"]:
                lines.append("此来源尚无当前 Task 的持久记录。")
        self._set_plain_text_preserving_scroll(self.task_continuity_text, "\n".join(lines))

    def focus_failure_detail(self) -> None:
        self._focus_in_tabs(self.tabs, self.failure_report_text)

    def focus_diagnostic_detail(self) -> None:
        self._focus_in_tabs(self.tabs, self.diagnostic_detail_text)

    def focus_task_agenda(self) -> None:
        self._focus_in_tabs(self.tabs, self.task_agenda)

    def focus_skill_review(self) -> None:
        self._focus_in_tabs(self.tabs, self.skill_review)

    def set_project_diagnostics_panel(self, panel: QWidget | None) -> None:
        self._project_diagnostics = panel

    def _focus_in_tabs(self, tabs: QTabWidget, target: QWidget) -> bool:
        proxy = self.capture_window_widget if target is self.capture_window_text else (
            self.input_page if target is self.input_text else target
        )
        for index in range(tabs.count()):
            child = tabs.widget(index)
            if child is proxy:
                tabs.setCurrentIndex(index)
                return True
            if isinstance(child, QScrollArea) and (child.widget() is proxy or child.widget().isAncestorOf(proxy)):
                tabs.setCurrentIndex(index)
                child.ensureWidgetVisible(proxy)
                return True
            if isinstance(child, QTabWidget) and self._focus_in_tabs(child, proxy):
                tabs.setCurrentIndex(index)
                return True
        return False

    def _current_leaf_widget(self, tabs: QTabWidget) -> QWidget:
        widget = tabs.currentWidget()
        if widget is self.run_failure_page:
            return self.critical_failure_details
        if widget is self.input_page:
            return self.input_text
        if isinstance(widget, QScrollArea):
            widget = widget.widget()
        if isinstance(widget, QTabWidget):
            return self._current_leaf_widget(widget)
        return widget

    def show_overview(self, title: str, lines: list[str] | tuple[str, ...], *, raise_tab: bool = False) -> None:
        body = "\n".join([str(title or "运行概览"), "", *(str(item) for item in lines)])
        self._set_tab_text(self.overview_text, body, raise_tab=raise_tab)

    def show_run_health(self, summary):
        self.run_health_label.setText("\n".join(format_run_health(summary)))
        self.run_health_card.show()

    def _make_action_menu_button(self, label: str, tooltip: str, actions: list[tuple[str, str, object]]) -> QToolButton:
        button = QToolButton(self)
        button.setText(label)
        button.setToolTip(tooltip)
        button.setPopupMode(QToolButton.InstantPopup)
        menu = QMenu(button)
        for text, action_tooltip, callback in actions:
            action = menu.addAction(text)
            action.setToolTip(action_tooltip)
            action.triggered.connect(lambda _checked=False, cb=callback: cb())
        button.setMenu(menu)
        return button

    def _make_text_edit(self, placeholder: str) -> QPlainTextEdit:
        edit = QPlainTextEdit()
        edit.setReadOnly(True)
        edit.setLineWrapMode(QPlainTextEdit.NoWrap)
        edit.setPlaceholderText(placeholder)
        return edit


    def _make_subblueprint_trace_tab(self) -> QWidget:
        widget = QWidget()
        widget.setObjectName("SubBlueprintCrossDocumentTraceWidget")
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        self.subblueprint_trace_summary = QLabel("尚无跨文档子蓝图运行记录。")
        self.subblueprint_trace_summary.setObjectName("SubBlueprintCrossDocumentTraceSummary")
        self.subblueprint_trace_summary.setWordWrap(True)
        layout.addWidget(self.subblueprint_trace_summary)

        self.subblueprint_trace_tree = QTreeWidget()
        self.subblueprint_trace_tree.setObjectName("SubBlueprintCrossDocumentTraceTree")
        self.subblueprint_trace_tree.setColumnCount(6)
        self.subblueprint_trace_tree.setHeaderLabels(["状态", "深度", "项目", "节点", "调用", "错误"])
        self.subblueprint_trace_tree.setRootIsDecorated(True)
        self.subblueprint_trace_tree.setAlternatingRowColors(True)
        self.subblueprint_trace_tree.itemDoubleClicked.connect(self._jump_selected_subblueprint_trace_item)
        layout.addWidget(self.subblueprint_trace_tree, 1)

        controls = QHBoxLayout()
        self.subblueprint_trace_jump_button = QPushButton("跳转到选中位置")
        self.subblueprint_trace_jump_button.setObjectName("SubBlueprintCrossDocumentJumpButton")
        self.subblueprint_trace_deepest_button = QPushButton("跳转到最深失败")
        self.subblueprint_trace_deepest_button.setObjectName("SubBlueprintDeepestFailureJumpButton")
        self.subblueprint_trace_jump_button.clicked.connect(self._jump_selected_subblueprint_trace_item)
        self.subblueprint_trace_deepest_button.clicked.connect(self._jump_deepest_subblueprint_failure)
        controls.addWidget(self.subblueprint_trace_jump_button)
        controls.addWidget(self.subblueprint_trace_deepest_button)
        controls.addStretch(1)
        layout.addLayout(controls)
        self._subblueprint_trace_payload: dict[str, Any] = {}
        self._subblueprint_deepest_failure_target: dict[str, Any] = {}
        return widget

    def _emit_subblueprint_jump(self, target: dict[str, Any] | None) -> None:
        payload = dict(target or {})
        project_path = str(payload.get("project_path", "") or "")
        node_id = str(payload.get("node_id", "") or "")
        if project_path and node_id:
            self.subblueprint_debug_jump_requested.emit(project_path, node_id)

    def _jump_selected_subblueprint_trace_item(self, *_args) -> None:
        item = self.subblueprint_trace_tree.currentItem()
        target = item.data(0, Qt.UserRole) if item is not None else None
        self._emit_subblueprint_jump(target if isinstance(target, dict) else {})

    def _jump_deepest_subblueprint_failure(self) -> None:
        self._emit_subblueprint_jump(self._subblueprint_deepest_failure_target)

    def show_subblueprint_cross_document_trace(self, payload: dict[str, Any] | None, *, raise_tab: bool = False) -> None:
        data = dict(payload or {})
        # The CLI report contains a run matrix; a Any attachment is
        # already one run payload. Prefer the deep-failure run for diagnostics,
        # otherwise display the first available run.
        run_payload: dict[str, Any] = data
        runs = data.get("runs", [])
        if isinstance(runs, list) and runs:
            candidates = [item for item in runs if isinstance(item, dict)]
            run_payload = next((item for item in candidates if item.get("failure_trace")), candidates[0] if candidates else {})
        self._subblueprint_trace_payload = dict(run_payload or {})
        self._subblueprint_deepest_failure_target = dict(run_payload.get("deepest_failure_target", {}) or {})
        self.subblueprint_trace_tree.clear()

        frames = run_payload.get("frames", []) if isinstance(run_payload.get("frames", []), list) else []
        targets = {
            str(item.get("target_id", "") or ""): dict(item)
            for item in run_payload.get("jump_targets", [])
            if isinstance(item, dict) and item.get("target_id")
        }
        item_by_frame: dict[str, QTreeWidgetItem] = {}
        for frame in frames:
            if not isinstance(frame, dict):
                continue
            outcome = str(frame.get("outcome", "") or "-")
            state = str(frame.get("state", "") or "-")
            project_path = str(frame.get("parent_project", "") or "")
            node_id = str(frame.get("call_id", "") or "")
            target = targets.get(str(frame.get("call_jump_target_id", "") or ""), {
                "project_path": project_path,
                "node_id": node_id,
            })
            values = [
                f"{outcome} / {state}",
                str(frame.get("depth", 0) or 0),
                Path(project_path).name or project_path or "-",
                node_id or "-",
                f"→ {Path(str(frame.get('child_project', '') or '')).name or '-'}",
                str(frame.get("child_error", "") or ""),
            ]
            parent_item = item_by_frame.get(str(frame.get("parent_frame_id", "") or ""))
            item = QTreeWidgetItem(parent_item if parent_item is not None else self.subblueprint_trace_tree, values)
            item.setData(0, Qt.UserRole, target)
            item.setToolTip(2, project_path)
            child_path = str(frame.get("child_project", "") or "")
            item.setToolTip(4, child_path)
            frame_id = str(frame.get("frame_id", "") or "")
            if frame_id:
                item_by_frame[frame_id] = item

        failure_trace = run_payload.get("failure_trace", []) if isinstance(run_payload.get("failure_trace", []), list) else []
        if failure_trace:
            failure_root = QTreeWidgetItem(self.subblueprint_trace_tree, ["FAILURE TRACE", "", "", "", "", str(run_payload.get("run_error", "") or "")])
            for row in failure_trace:
                if not isinstance(row, dict):
                    continue
                item = QTreeWidgetItem(failure_root, [
                    str(row.get("outcome", "failure") or "failure"),
                    str(row.get("depth", 0) or 0),
                    Path(str(row.get("project_path", "") or "")).name or "-",
                    str(row.get("node_id", "") or "-"),
                    str(row.get("kind", "") or "-"),
                    str(row.get("error", "") or ""),
                ])
                item.setData(0, Qt.UserRole, dict(row))
                item.setToolTip(2, str(row.get("project_path", "") or ""))
            failure_root.setExpanded(True)

        self.subblueprint_trace_tree.expandAll()
        summary = (
            f"跨文档调用：projects={run_payload.get('project_count', 0)} "
            f"frames={run_payload.get('frame_count', len(frames))} "
            f"max_depth={run_payload.get('max_depth', 0)} "
            f"failures={run_payload.get('failure_count', len(failure_trace))} "
            f"stack_empty={run_payload.get('stack_empty', True)}"
        )
        self.subblueprint_trace_summary.setText(summary)
        self.subblueprint_trace_deepest_button.setEnabled(bool(self._subblueprint_deepest_failure_target))
        if raise_tab and self._focus_in_tabs(self.tabs, self.subblueprint_trace_widget):
            self.focus_requested.emit()

    def _make_capture_window_tab(self) -> tuple[QWidget, QPlainTextEdit]:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        info = self._make_text_edit("窗口绑定、截图测试结果和后续 CaptureService 状态会显示在这里。")
        layout.addWidget(info, 1)

        # Keep this tab text-only. Visual capture previews live in the movable
        # canvas overlay so this diagnostics area keeps maximum reading space.
        return widget, info

    def _stamp(self) -> str:
        return datetime.now().strftime("%H:%M:%S")

    @staticmethod
    def _set_plain_text_preserving_scroll(widget: QPlainTextEdit, text: str) -> None:
        if widget.toPlainText() == text:
            return
        vbar = widget.verticalScrollBar()
        hbar = widget.horizontalScrollBar()
        if vbar.isSliderDown() or hbar.isSliderDown() or widget.textCursor().hasSelection():
            return
        old_v = int(vbar.value())
        old_h = int(hbar.value())
        widget.setUpdatesEnabled(False)
        try:
            widget.setPlainText(text)
            vbar.setValue(min(old_v, int(vbar.maximum())))
            hbar.setValue(min(old_h, int(hbar.maximum())))
        finally:
            widget.setUpdatesEnabled(True)

    def _set_tab_text(self, widget: QPlainTextEdit, text: str, *, raise_tab: bool = True) -> None:
        self._set_plain_text_preserving_scroll(widget, text)
        if not raise_tab:
            return
        if self._focus_in_tabs(self.tabs, widget):
            self.focus_requested.emit()
            return
        diagnostics = self._project_diagnostics
        if diagnostics is not None and hasattr(diagnostics, "focus_widget"):
            diagnostics.focus_widget(widget)



    def set_runtime_worker_state(self, *, running: bool, label: str = "", state: str = "", stop_requested: bool = False, cancel_requested: bool = False, pause_requested: bool = False) -> None:
        """Update the read-only Runtime Worker busy/control surface.

        V4.19.3 keeps this as UI state only.  It never kills, suspends or
        resumes a thread directly; MainWindow bridges button signals into
        thread-safe RunControl requests.
        """
        label = str(label or "-")
        state = str(state or ("paused" if pause_requested else ("running" if running else "idle")))
        suffix = []
        if stop_requested:
            suffix.append("stop_requested")
        if cancel_requested:
            suffix.append("cancel_requested")
        if pause_requested:
            suffix.append("pause_requested")
        suffix_text = f" ({', '.join(suffix)})" if suffix else ""
        finalizing = state.startswith("finalizing")
        finalizing_labels = {
            "finalizing": "执行结束，正在收尾",
            "finalizing_succeeded": "执行成功，正在收尾",
            "finalizing_failed": "执行失败，正在收尾",
            "finalizing_cancelled": "已取消，正在收尾",
            "finalizing_stopped": "已停止，正在收尾",
        }
        if hasattr(self, "worker_state_label"):
            self.worker_state_label.setText(
                finalizing_labels.get(state, "收尾中")
                if finalizing
                else ("已暂停" if state == "paused" or pause_requested else ("运行中" if running else "后台空闲"))
            )
            self.worker_state_label.setToolTip(f"Worker: {state} / {label}{suffix_text}")
        if hasattr(self, "worker_stop_button"):
            self.worker_stop_button.setEnabled(bool(running and not finalizing and not stop_requested and not cancel_requested))
        if hasattr(self, "worker_cancel_button"):
            self.worker_cancel_button.setEnabled(bool(running and not finalizing and not cancel_requested))
        if hasattr(self, "worker_pause_button"):
            self.worker_pause_button.setEnabled(bool(running and not finalizing and not pause_requested and not stop_requested and not cancel_requested))
        if hasattr(self, "worker_resume_button"):
            self.worker_resume_button.setEnabled(bool(running and not finalizing and pause_requested and not stop_requested and not cancel_requested))
        if running:
            self.append_log(f"[WORKER_UI] busy label={label} state={state}{suffix_text}")
        else:
            self.append_log(f"[WORKER_UI] idle label={label} state={state}{suffix_text}")

    def ocr_runtime_enabled(self) -> bool:
        return bool(getattr(self, "ocr_runtime_enable_check", None) and self.ocr_runtime_enable_check.isChecked())

    def set_yolo_project_requirements(self, *, runtime_node_count: int, watcher_node_count: int) -> None:
        """Show canonical YOLO usage for the current Blueprint."""
        self._yolo_runtime_node_count = max(0, int(runtime_node_count or 0))
        self._yolo_watcher_node_count = max(0, int(watcher_node_count or 0))
        self._refresh_yolo_gate_context_text()

    def _refresh_yolo_gate_context_text(self, *_args: object) -> None:
        normal = int(getattr(self, "_yolo_runtime_node_count", 0) or 0)
        watchers = int(getattr(self, "_yolo_watcher_node_count", 0) or 0)
        self.yolo_gate_context_label.setText(
            f"YOLO：检测 {normal}｜Watcher {watchers}｜由正式运行连接后端"
            if normal or watchers else "YOLO：当前蓝图无相关节点"
        )

    def yolo_runtime_enabled(self) -> bool:
        return bool(getattr(self, "yolo_runtime_enable_check", None) and self.yolo_runtime_enable_check.isChecked())

    def ocr_watcher_monitor_enabled(self) -> bool:
        return bool(
            getattr(self, "ocr_watcher_monitor_enable_check", None)
            and self.ocr_watcher_monitor_enable_check.isChecked()
        )

    def yolo_watcher_monitor_enabled(self) -> bool:
        return bool(
            getattr(self, "yolo_watcher_monitor_enable_check", None)
            and self.yolo_watcher_monitor_enable_check.isChecked()
        )

    def set_ocr_backend_status(self, manifest: dict[str, Any] | None) -> None:
        payload = dict(manifest or {})
        available_labels: list[str] = []
        details: list[str] = []
        for item in payload.get("backends", []) or []:
            if not isinstance(item, dict):
                continue
            backend_id = str(item.get("backend_id", "-") or "-")
            languages = [str(value) for value in item.get("languages", []) or [] if str(value)]
            if bool(item.get("available")):
                suffix = f"[{'+'.join(languages)}]" if languages else ""
                available_labels.append(f"{backend_id}{suffix}")
            details.append(
                f"{backend_id}: available={item.get('available')} languages={','.join(languages) or '-'} {item.get('detail', '')}"
            )
        text = "OCR: " + (", ".join(available_labels) if available_labels else "无可用后端")
        if hasattr(self, "ocr_backend_status_label"):
            self.ocr_backend_status_label.setText(text)
            readiness = (
                f"中英环境 ready={bool(payload.get('english_simplified_chinese_ready', False))}; "
                f"setup={payload.get('setup_script', 'setup_ocr_environment.bat')}"
            )
            self.ocr_backend_status_label.setToolTip("\n".join(details + [readiness]) or "OCR backend registry 未返回状态。")

    def set_yolo_backend_status(self, manifest: dict[str, Any] | None) -> None:
        payload = dict(manifest or {})
        available_labels: list[str] = []
        details: list[str] = []
        for item in payload.get("backends", []) or []:
            if not isinstance(item, dict):
                continue
            backend_id = str(item.get("backend_id", "-") or "-")
            if bool(item.get("available")):
                available_labels.append(backend_id)
            details.append(f"{backend_id}: available={item.get('available')} {item.get('detail', '')}")
        text = "YOLO: " + (", ".join(available_labels) if available_labels else "无可用后端")
        if hasattr(self, "yolo_backend_status_label"):
            self.yolo_backend_status_label.setText(text)
            boundaries = (
                f"local_model_required={bool(payload.get('local_model_required', True))}; "
                f"auto_download={bool(payload.get('auto_download', False))}; "
                f"cache={payload.get('model_cache_scope', 'ui_session_bounded_lru')}"
            )
            self.yolo_backend_status_label.setToolTip("\n".join(details + [boundaries]) or "YOLO backend registry 未返回状态。")

    def clear_current_tab(self) -> None:
        widget = self._current_leaf_widget(self.tabs)
        if widget is self.input_text:
            self._clear_input_details()
        if isinstance(widget, QPlainTextEdit):
            widget.clear()
        elif widget is self.capture_window_widget:
            self.capture_window_text.clear()
            self._latest_capture_pixmap = None
        elif widget is self.subblueprint_trace_widget:
            self.subblueprint_trace_tree.clear()
            self.subblueprint_trace_summary.setText("尚无跨文档子蓝图运行记录。")
            self._subblueprint_trace_payload = {}
            self._subblueprint_deepest_failure_target = {}

    def _clear_input_details(self) -> None:
        self._input_payload = None
        self._input_evidence_path = None
        self.input_details_button.setChecked(False)
        self.input_details_button.setEnabled(False)
        self.input_json_text.clear()

    def clear_all_tabs(self) -> None:
        self._clear_input_details()
        for widget in (
            self.overview_text,
            self.log_text,
            self.validation_text,
            self.compile_text,
            self.run_result_text,
            self.self_check_text,
            self.runtime_plan_text,
            self.capture_window_text,
            self.recognition_text,
            self.ocr_diagnostics_text,
            self.recognition_json_text,
            self.input_text,
            self.error_text,
            self.critical_failure_details,
            self.run_summary_text,
            self.failure_report_text,
            self.preview_index_text,
            self.debug_surface_text,
            self.scope_text,
            self.state_machine_text,
            self.watcher_monitor_text,
            self.resource_audit_text,
            self.project_bundle_text,
            self.worker_eligibility_text,
        ):
            widget.clear()
        self.subblueprint_trace_tree.clear()
        self.subblueprint_trace_summary.setText("尚无跨文档子蓝图运行记录。")
        self._subblueprint_trace_payload = {}
        self._subblueprint_deepest_failure_target = {}
        self._latest_capture_pixmap = None

    def append_log(self, message: str) -> None:
        self.log_text.appendPlainText(f"[{self._stamp()}] {message}")

    def append_log_lines(self, messages: list[str] | tuple[str, ...]) -> None:
        items = [str(item) for item in (messages or ()) if str(item)]
        if not items:
            return
        stamp = self._stamp()
        self.log_text.appendPlainText("\n".join(f"[{stamp}] {item}" for item in items))

    def show_validation(self, result: Any) -> None:
        lines = [
            "验证结果",
            "",
            f"通过: {getattr(result, 'ok', False)}",
            "",
        ]
        errors = list(getattr(result, "errors", []) or [])
        warnings = list(getattr(result, "warnings", []) or [])
        if errors:
            lines.append("错误")
            lines.extend(f"  · {x}" for x in errors)
            lines.append("")
        if warnings:
            lines.append("警告")
            lines.extend(f"  · {x}" for x in warnings)
            lines.append("")
        if not errors and not warnings:
            lines.append("没有错误或警告。")
        text = "\n".join(lines)
        self._set_tab_text(self.validation_text, text)
        self.append_log("验证通过。" if getattr(result, "ok", False) else f"验证失败：错误 {len(errors)} 个，警告 {len(warnings)} 个。")

    def show_runtime_plan_summary(self, plan: RuntimePlan) -> None:
        summary_text = self._build_runtime_plan_summary(plan)
        self._set_tab_text(self.compile_text, summary_text)
        try:
            raw_text = _to_pretty_text(plan.to_dict())
        except Exception:
            raw_text = str(plan)
        self._set_tab_text(self.runtime_plan_text, raw_text, raise_tab=False)
        self.append_log(
            f"编译 RuntimePlan 完成：节点={len(plan.nodes)} 连线={len(plan.edges)} 运行资源={len(plan.resources)} 监视器={len(plan.watchers)}。"
        )

    def _scrollable_page(self, widget: QWidget) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(widget)
        scroll.setMinimumSize(0, 0)
        scroll.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        return scroll

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._render_failure_details_if_visible()

    def focus_run_error(self) -> None:
        page = self.run_failure_page if self._critical_failure_view is not None else self.error_text
        self._focus_in_tabs(self.tabs, page)
        self._render_failure_details_if_visible()

    def _render_failure_details_if_visible(self) -> None:
        if self._failure_details_pending and self.run_failure_page.isVisible():
            self._render_failure_details()

    def _render_failure_details(self) -> None:
        from automation_studio.same_canvas_runtime_projection import project_critical_failure, format_critical_failure, _thaw
        view = self._critical_failure_view
        receipt = {k: _thaw(v) for k, v in view.receipt_summary}
        info = project_critical_failure(view)
        self.critical_failure_details.setPlainText(format_critical_failure(info, self._critical_failure_source_status) +
            "\n\n" + json.dumps({"receipt": receipt, "run_trace": view.run_trace.to_dict()}, ensure_ascii=False, indent=2, default=str))
        self._failure_details_pending = False

    def show_critical_failure(self, view, *, source_status: str, navigation_message: str = "",
                              navigation_allowed: bool = True) -> dict[str, str]:
        from automation_studio.same_canvas_runtime_projection import describe_debug_outcome, project_critical_failure
        self._critical_failure_view = view
        self._critical_failure_source_status = source_status
        info = project_critical_failure(view)
        summary = describe_debug_outcome(view)
        lines = [summary['conclusion'], summary['effect'], summary['title']]
        for key, label in (("location", "位置"), ("reason", "原因"), ("dispatch", "执行情况"), ("suggestion", "建议")):
            if summary[key]:
                lines.append(f"{label}：{summary[key]}")
        self.show_overview("本次运行", lines, raise_tab=False)
        self.critical_failure_label.setText(navigation_message)
        self.critical_failure_label.setVisible(bool(navigation_message))
        can_locate = info['status'] == 'CONFIRMED' and navigation_allowed
        self.critical_failure_button.setEnabled(can_locate)
        self.critical_failure_button.setVisible(can_locate)
        self._refresh_battle_locator()
        self.critical_failure_details.clear()
        self._failure_details_pending = view.lifecycle_state == "FAILED"
        self._render_failure_details_if_visible()
        return summary

    def clear_critical_failure(self) -> None:
        self._critical_failure_view = None
        self._critical_failure_source_status = ""
        self._failure_details_pending = False
        self.critical_failure_details.clear()
        self.critical_failure_button.setEnabled(False)
        self.critical_failure_button.hide()
        self._refresh_battle_locator()
        self.critical_failure_label.clear()
        self.critical_failure_label.hide()

    def show_run_result(self, result: Any, *, raise_tab: bool = True) -> None:
        metadata = getattr(result, "metadata", {}) or {}
        if not isinstance(metadata, dict):
            metadata = {}
        receipt = dict(metadata.get("canonical_application_receipt", {}) or {})
        truth = terminal_receipt_truth(receipt)
        visited = list(getattr(result, "visited", []) or [])
        log_lines = list(getattr(result, "log_lines", []) or [])
        trace = list(getattr(result, "trace", []) or [])
        input_results = getattr(result, "input_results", {}) or {}
        if not isinstance(input_results, dict):
            input_results = {}
        run_control = getattr(result, "run_control", {}) or {}
        if not isinstance(run_control, dict):
            run_control = {}
        event_bus = getattr(result, "event_bus", {}) or {}
        if not isinstance(event_bus, dict):
            event_bus = {}
        consumer_guard = event_bus.get("consumer_guard", {}) or {}
        if not isinstance(consumer_guard, dict):
            consumer_guard = {}
        state_machine = getattr(result, "state_machine", {}) or {}
        if not isinstance(state_machine, dict):
            state_machine = {}
        monitor_scope = getattr(result, "monitor_scope", {}) or {}
        if not isinstance(monitor_scope, dict):
            monitor_scope = {}

        if len(visited) <= 24:
            path_preview = " -> ".join(str(x) for x in visited) if visited else "-"
        else:
            head_v = " -> ".join(str(x) for x in visited[:8])
            tail_v = " -> ".join(str(x) for x in visited[-8:])
            path_preview = f"{head_v} -> ... (共 {len(visited)} 步) -> {tail_v}"

        abnormal_traces = [
            ev
            for ev in trace
            if str(getattr(ev, "outcome", "") or "").lower() in {"failure", "timeout", "false", "error", "rejected", "cancelled"}
        ]
        from automation_studio.same_canvas_runtime_projection import project_critical_failure
        view = self._critical_failure_view
        if view is not None and view.run_id != getattr(result, 'run_id', ''):
            self.clear_critical_failure()
            view = None
        critical = project_critical_failure(view) if view is not None and view.run_id == getattr(result, 'run_id', '') else {}
        failure_node = critical.get('hierarchical_id') or '未能确认故障节点'
        terminal_cleanup = dict(receipt.get("terminal_cleanup_receipt", {}) or {}) if receipt else {}
        input_release_str = (
            f"cleanup={terminal_cleanup.get('cleanup_complete')} / release={terminal_cleanup.get('terminal_input_release_confirmed')}"
            if terminal_cleanup
            else (str(truth.get("input_state", "")) or f"inputs={len(input_results)}")
        )
        run_id_str = str(getattr(result, "run_id", "") or "-")
        elapsed_ms = int(getattr(result, "run_elapsed_ms", 0) or 0)
        retained = getattr(result, "history_retention", {})
        visit_total = retained.get("visited", {}).get("total", len(visited))
        trace_total = retained.get("trace", {}).get("total", len(trace))
        omitted_logs = retained.get("log_lines", {}).get("omitted", 0)
        runner_state_str = "SUCCEEDED" if getattr(result, "ok", False) else "FAILED"
        effect_note = (
            "EFFECT_UNKNOWN（流程执行完成不等于业务/场景效果已验证；普通 log/wait/branch/key_press 不声明 EFFECT_VERIFIED）"
            if truth["effect_state"] == "EFFECT_UNKNOWN"
            else str(truth["effect_state"])
        )

        title = "自检运行结果" if result.mode == "self_check" else "RuntimePlan 运行结果"
        brief_lines = [
            f"Runner 状态：{runner_state_str}（流程通过={result.ok} / RunState={getattr(result, 'run_state', '') or '-'}）",
            f"效果验证  ：{effect_note}",
            f"Run ID    ：{run_id_str} | 模式={result.mode} | 耗时={elapsed_ms}ms",
            f"节点/异常 ：访问 {visit_total} 步 | Trace 保留 {len(trace)}/{trace_total} 条 | 窗口内异常/关注事件 {len(abnormal_traces)} 条 | 关键节点={failure_node}",
            f"输入/释放 ：输入结果 {len(input_results)} 条 | 终态清理与输入释放={input_release_str}",
            f"路径摘要  ：{path_preview}",
            f"当前状态  ：{state_machine.get('current_state', '-') or '-'} | 作用域：{monitor_scope.get('active_scope', '-') or '-'}",
            f"关键错误  ：{result.error or '-'}",
            f"诊断入口  ：详情见「错误 -> 失败报告」、「运行闭环 -> 任务历史（分页/筛选）」及 canonical_runs/{run_id_str}/",
        ]
        if view is not None and raise_tab:
            from automation_studio.same_canvas_runtime_projection import describe_debug_outcome
            summary = describe_debug_outcome(view)
            brief_lines = [summary['conclusion'], summary['effect'], summary['title'],
                *(key + "：" + summary[value] for key, value in (("位置", "location"), ("原因", "reason"), ("建议", "suggestion")) if summary[value])]
        health = getattr(result, "recognition_health", {})
        health_lines = recognition_health_lines(health)
        if health_lines:
            health_lines.extend(recognition_anomaly_line(sample) for sample in health["anomalies"])
            brief_lines.extend(health_lines)
        from automation_studio.visual_aim import visual_aim_lines, visual_aim_summary
        aim_lines = visual_aim_lines(visual_aim_summary(result.data_outputs))
        brief_lines.extend(aim_lines)
        lines = [
            title,
            "",
            f"流程通过  : {result.ok}",
            f"效果验证  : {truth['effect_state']}",
            f"模式      : {result.mode}",
            f"Run ID    : {run_id_str}",
            f"Run State : {getattr(result, 'run_state', '') or '-'}",
            f"耗时ms    : {elapsed_ms}",
            f"超时ms    : {run_control.get('run_timeout_ms', 0)}",
            f"访问节点  : {visit_total} 步（保留 {len(visited)}）",
            f"路径      : {path_preview}",
            f"识别结果  : {len(getattr(result, 'recognition_results', {}) or {})}",
            f"检测事件  : {len(getattr(result, 'detection_events', []) or [])}",
            f"事件有效  : {event_bus.get('active_event_count', 0)} active / {event_bus.get('expired_event_count', 0)} expired",
            f"候选事件  : {consumer_guard.get('candidate_count', 0)} candidates / {consumer_guard.get('rejected_count', 0)} rejected",
            f"当前状态  : {state_machine.get('current_state', '-') or '-'}",
            f"当前作用域: {monitor_scope.get('active_scope', '-') or '-'}",
            f"状态转移  : {state_machine.get('transition_count', 0)}",
            f"状态断言  : {self._latest_state_assert_brief(result)}",
            f"输入结果  : {len(input_results)}",
            f"终态释放  : {input_release_str}",
            f"错误      : {result.error or '-'}",
            "",
            *health_lines,
            *aim_lines,
            "日志",
        ]
        if omitted_logs:
            lines.append(f"  · 持续运行已省略 {omitted_logs} 条较早诊断日志，归档保留当前窗口。")
        if log_lines:
            if len(log_lines) <= 60:
                lines.extend(f"  · {x}" for x in log_lines)
            else:
                lines.extend(f"  · {x}" for x in log_lines[:25])
                lines.append(f"  ... 界面省略窗口中间 {len(log_lines) - 50} 条日志（完整记录见运行归档） ...")
                lines.extend(f"  · {x}" for x in log_lines[-25:])
        else:
            lines.append("  · 无")
        lines.extend(["", "Trace"])
        if trace:
            if len(trace) <= 80:
                for event in trace:
                    detail = f" {event.detail}" if event.detail else ""
                    lines.append(f"  · {event.node_id} op={event.op} outcome={event.outcome}{detail}")
            else:
                if abnormal_traces:
                    lines.append(f"  [异常/关注事件 {len(abnormal_traces)} 条，展示前 20 条]")
                    for event in abnormal_traces[:20]:
                        detail = f" {event.detail}" if event.detail else ""
                        lines.append(f"  ! {event.node_id} op={event.op} outcome={event.outcome}{detail}")
                lines.append(f"  [当前保留窗口 · {len(trace)}/{trace_total} 条]")
                for event in trace[:20]:
                    detail = f" {event.detail}" if event.detail else ""
                    lines.append(f"  · {event.node_id} op={event.op} outcome={event.outcome}{detail}")
                lines.append(f"  ... 已省略中间 {len(trace) - 40} 条 Trace（请使用任务历史分页/筛选按需浏览） ...")
                for event in trace[-20:]:
                    detail = f" {event.detail}" if event.detail else ""
                    lines.append(f"  · {event.node_id} op={event.op} outcome={event.outcome}{detail}")
        else:
            lines.append("  · 无")
        target_widget = self.self_check_text if result.mode == "self_check" else self.run_result_text
        self._set_tab_text(target_widget, "\n".join(lines), raise_tab=raise_tab)
        cross_document = getattr(result, "subblueprint_cross_document_debug", {})
        if isinstance(cross_document, dict) and cross_document:
            self.show_subblueprint_cross_document_trace(cross_document, raise_tab=raise_tab and not result.ok)
        if view is None or raise_tab:
            self.show_overview(
                "本次运行" if result.mode != "self_check" else title,
                brief_lines,
                raise_tab=raise_tab and result.mode != "self_check",
            )
        self.show_ocr_watcher_monitor_diagnostics(result, raise_tab=False)
        self.show_yolo_watcher_monitor_diagnostics(result, raise_tab=False)
        label = "自检" if result.mode == "self_check" else "主运行"
        state = getattr(result, "run_state", "") or ("completed" if result.ok else "failed")
        self.append_log(
            f"[RUN] {label} {'流程完成' if result.ok else '结束/失败'}：run_id={run_id_str} state={state} "
            f"effect={truth['effect_state']} visited={visit_total} events={len(getattr(result, 'detection_events', []) or [])} "
            f"elapsed_ms={elapsed_ms} path={path_preview}"
        )
        batch_lines: list[str] = []
        for item in (log_lines[:15] if len(log_lines) > 30 else log_lines):
            text = str(item)
            prefix = "[RUNNER]" if text.startswith("[") else "[SCRIPT]"
            batch_lines.append(f"{prefix} {text}")
        if len(log_lines) > 30:
            batch_lines.append(f"[LOG_TRUNCATED] 省略 {len(log_lines) - 25} 条运行日志（见 run_result / canonical_runs）")
            for item in log_lines[-10:]:
                text = str(item)
                prefix = "[RUNNER]" if text.startswith("[") else "[SCRIPT]"
                batch_lines.append(f"{prefix} {text}")
        trace_sample = abnormal_traces[-15:] if len(trace) > 40 else trace
        for event in trace_sample:
            detail = f" {event.detail}" if event.detail else ""
            batch_lines.append(f"[TRACE] {event.node_id} op={event.op} outcome={event.outcome}{detail}")
        if len(trace) > 40:
            batch_lines.append(f"[TRACE_SUMMARY] 共 {len(trace)} 条 Trace（异常 {len(abnormal_traces)} 条）；已仅写入摘要与异常样本")
        if batch_lines:
            log_widget = getattr(self, "log_text", None)
            if log_widget is not None and hasattr(log_widget, "appendPlainText"):
                log_widget.appendPlainText("\n".join(batch_lines))
            else:
                self.append_log("\n".join(batch_lines))
        if not result.ok:
            self.show_error_report(("自检失败" if result.mode == "self_check" else "运行结束/失败"), result.error or "未知错误", raise_tab=False)

    @staticmethod
    def _ocr_reason_text(reason: str) -> str:
        return {
            "contains": "识别文本包含期望文本",
            "not_contains": "识别文本不包含期望文本",
            "equals": "识别文本与期望文本相等",
            "not_equals": "识别文本与期望文本不相等",
            "text_non_empty": "识别到非空文本",
            "text_empty": "未识别到文本",
            "confidence_below_min": "置信度低于节点阈值",
            "backend_failed": "OCR 后端执行失败",
            "expected_text_empty": "期望文本为空",
            "regex_match": "正则表达式匹配",
            "regex_no_match": "正则表达式未匹配",
            "always": "节点设置为始终命中",
        }.get(str(reason or ""), str(reason or "-") or "-")

    def show_ocr_watcher_monitor_diagnostics(self, result: Any, *, raise_tab: bool = False) -> None:
        payload = getattr(result, "ocr_runtime", {}) or {}
        if not isinstance(payload, dict) or not payload.get("node_count"):
            self.ocr_diagnostics_text.setPlainText("本次运行没有 OCR 节点。")
            return
        calls = payload.get("backend_call_records", []) if isinstance(payload.get("backend_call_records"), list) else []
        watchers = payload.get("watcher_diagnostics", []) if isinstance(payload.get("watcher_diagnostics"), list) else []
        lines = [
            "OCR Watcher / Monitor 运行诊断",
            "",
            f"契约      : {payload.get('diagnostics_contract', '-')}",
            f"Schema    : {payload.get('diagnostics_schema', '-')}",
            f"Runtime门 : {payload.get('runner_gate_enabled', False)} / active={payload.get('runtime_enabled', False)}",
            f"Watcher门 : {payload.get('watcher_monitor_limited_gate_enabled', False)} / active={payload.get('watcher_monitor_limited_runtime_enabled', False)}",
            f"OCR节点   : {payload.get('node_count', 0)}（Watcher {payload.get('watcher_node_count', 0)}）",
            f"后端调用  : {payload.get('backend_calls', 0)}，失败 {payload.get('backend_failures', 0)}",
            f"后端耗时  : total={payload.get('backend_elapsed_total_ms', 0)}ms / avg={payload.get('backend_elapsed_average_ms', 0)}ms / max={payload.get('backend_elapsed_max_ms', 0)}ms",
            f"识别结果  : {payload.get('recognition_count', 0)}（Watcher {payload.get('watcher_recognition_count', 0)}）",
            f"DetectionBus: OCR={payload.get('detection_bus_event_count', 0)} / Watcher={payload.get('watcher_detection_bus_event_count', 0)}",
            f"临时状态  : {'已清空' if payload.get('temporary_state_empty', True) else '存在残留'}",
            f"真实输入  : {payload.get('real_input_enabled', False)}",
        ]
        if payload.get("error"):
            lines.extend(["", f"运行前阻断：{payload.get('error')}"])
        lines.extend(["", "Watcher 结果"])
        if not watchers:
            lines.append("  · 无 OCR Watcher 结果")
        for row in watchers:
            if not isinstance(row, dict):
                continue
            reason = str(row.get("predicate_reason", "") or "")
            preview = str(row.get("text_preview", "") or "<empty>")
            lines.extend([
                f"  · {row.get('watcher_name') or row.get('node_id') or '-'}",
                f"      backend={row.get('backend') or '-'} ok={row.get('backend_ok')} engine={row.get('backend_engine_state') or '-'} elapsed={row.get('elapsed_ms', 0)}ms",
                f"      matched={row.get('matched')} confidence={float(row.get('confidence', 0.0) or 0.0):.3f} reason={reason or '-'}（{self._ocr_reason_text(reason)}）",
                f"      text[{row.get('text_length', 0)}]={preview}",
                f"      lines/words/boxes={row.get('line_count', 0)}/{row.get('word_count', 0)}/{row.get('box_count', 0)} frame={row.get('frame_id') or '-'}",
                f"      event={row.get('event_id') or '-'} dbus={row.get('detection_bus_v2_event_id') or '-'}",
            ])
        lines.extend(["", "后端调用记录（最近 30 条）"])
        if not calls:
            lines.append("  · 无后端调用")
        for row in calls[-30:]:
            if not isinstance(row, dict):
                continue
            lines.append(
                "  · #{index} node={node} backend={backend} ok={ok} matched={matched} "
                "reason={reason} conf={confidence:.3f} elapsed={elapsed}ms text={text}".format(
                    index=row.get("call_index", "-"),
                    node=row.get("node_id", "-"),
                    backend=row.get("backend", "-"),
                    ok=row.get("backend_ok", False),
                    matched=row.get("matched", False),
                    reason=row.get("predicate_reason", "-") or "-",
                    confidence=float(row.get("confidence", 0.0) or 0.0),
                    elapsed=row.get("elapsed_ms", 0),
                    text=row.get("text_preview", "") or "<empty>",
                )
            )
        lines.extend([
            "",
            "边界",
            "  · 诊断为只读，不会触发鼠标或键盘输入。",
            "  · OCR Host Backend 由 UI 会话持有并复用；Runner 不创建持久 OCR 后台任务。",
            "  · SubBlueprint OCR 与 YOLO 仍未开放。",
        ])
        self._set_tab_text(self.ocr_diagnostics_text, "\n".join(lines), raise_tab=raise_tab)

    @staticmethod
    def _yolo_stage_text(stage: str) -> str:
        return {
            "not_applicable": "当前蓝图无 YOLO 节点",
            "permission_gate": "权限门检查",
            "backend_preflight": "宿主后端预检",
            "resource_preflight": "模型 / 区域资源预检",
            "ready": "预检通过，等待执行",
            "backend_execution": "YOLO 后端执行",
        }.get(str(stage or ""), str(stage or "-") or "-")

    def show_yolo_watcher_monitor_diagnostics(self, result: Any, *, raise_tab: bool = False) -> None:
        payload = getattr(result, "yolo_runtime", {}) or {}
        if not isinstance(payload, dict) or not payload.get("node_count"):
            self.yolo_diagnostics_text.setPlainText(
                "本次运行没有 YOLO 节点。\n\n"
                "YOLO Runtime 与 YOLO Watcher / Monitor 两个开关均与本次运行无关。"
            )
            return
        calls = payload.get("backend_call_records", []) if isinstance(payload.get("backend_call_records"), list) else []
        watchers = payload.get("watcher_diagnostics", []) if isinstance(payload.get("watcher_diagnostics"), list) else []
        runtime_nodes = int(payload.get("runtime_node_count", 0) or 0)
        watcher_nodes = int(payload.get("watcher_node_count", 0) or 0)
        runtime_gate = bool(payload.get("runner_gate_enabled", False))
        watcher_gate = bool(payload.get("watcher_monitor_limited_gate_enabled", False))
        required = "YOLO Runtime"
        if watcher_nodes:
            required += " + YOLO Watcher / Monitor"
        lines = [
            "YOLO 运行与 Watcher / Monitor 诊断",
            "",
            f"当前蓝图  : 普通 YOLO {runtime_nodes} 个 / YOLO Watcher {watcher_nodes} 个",
            f"所需权限  : {required}",
            f"当前阶段  : {self._yolo_stage_text(str(payload.get('preflight_stage', '') or ''))}",
            f"状态说明  : {payload.get('user_message', '-') or '-'}",
            f"阻断类别  : {payload.get('blocking_category', 'none') or 'none'}",
            "",
            f"诊断契约  : {payload.get('diagnostics_contract', payload.get('watcher_monitor_contract', payload.get('contract', '-')))}",
            f"Schema    : {payload.get('diagnostics_schema', payload.get('schema_version', '-'))}",
            f"Runtime门 : {'已勾选' if runtime_gate else '未勾选'} / active={payload.get('runtime_enabled', False)}",
            f"Watcher门 : {'已勾选' if watcher_gate else '未勾选'} / required={bool(watcher_nodes)} / active={payload.get('watcher_monitor_limited_runtime_enabled', False)}",
            f"后端调用  : {payload.get('backend_calls', 0)}，失败 {payload.get('backend_failures', 0)}，恢复 {payload.get('backend_recoveries', 0)}",
            f"后端耗时  : total={payload.get('backend_elapsed_total_ms', 0)}ms / avg={payload.get('backend_elapsed_average_ms', 0)}ms / max={payload.get('backend_elapsed_max_ms', 0)}ms",
            f"识别结果  : {payload.get('recognition_count', 0)}（Watcher {payload.get('watcher_recognition_count', 0)}）",
            f"DetectionBus: YOLO={payload.get('detection_bus_event_count', 0)} / Watcher={payload.get('watcher_detection_bus_event_count', 0)}",
            f"临时状态  : {'已清空' if payload.get('temporary_state_empty', True) else '存在残留'}",
            f"真实输入  : {payload.get('real_input_enabled', False)}",
        ]
        if watcher_nodes <= 0:
            lines.extend([
                "",
                "开关提示",
                "  · 当前蓝图没有 watcher.yolo_detect。",
                "  · 因此“YOLO Watcher / Monitor”开关与本次运行无关，只看 YOLO Runtime 开关。",
            ])
        elif not runtime_gate or not watcher_gate:
            lines.extend([
                "",
                "开关提示",
                "  · 当前蓝图含 watcher.yolo_detect，必须同时开启两道权限门。",
            ])
        if payload.get("error"):
            lines.extend(["", f"运行阻断代码：{payload.get('error')}"])
        lines.extend(["", "Watcher 结果"])
        if watcher_nodes <= 0:
            lines.append("  · 当前蓝图无 YOLO Watcher，本区无数据属于正常。")
        elif not watchers:
            lines.append("  · 本次没有产生 YOLO Watcher 结果。")
        for row in watchers:
            if not isinstance(row, dict):
                continue
            box = row.get("box", {}) if isinstance(row.get("box"), dict) else {}
            lines.extend([
                f"  · {row.get('watcher_name') or row.get('node_id') or '-'}",
                f"      backend={row.get('backend') or '-'} ok={row.get('backend_ok')} elapsed={row.get('elapsed_ms', 0)}ms model={row.get('model_path') or '-'}",
                f"      matched={row.get('matched')} label={row.get('label') or '-'} class_id={row.get('class_id', -1)} confidence={float(row.get('confidence', 0.0) or 0.0):.3f}",
                f"      detections={row.get('detection_count', 0)} box=({box.get('x', '-')},{box.get('y', '-')},{box.get('width', '-')}x{box.get('height', '-')}) frame={row.get('frame_id') or '-'}",
                f"      event={row.get('event_id') or '-'} dbus={row.get('detection_bus_v2_event_id') or '-'}",
            ])
        lines.extend(["", "后端调用记录（最近 30 条）"])
        if not calls:
            lines.append("  · 尚未进入 YOLO 后端执行。请先看上方“当前阶段”和“状态说明”。")
        for row in calls[-30:]:
            if not isinstance(row, dict):
                continue
            box = row.get("box", {}) if isinstance(row.get("box"), dict) else {}
            lines.append(
                "  · #{index} node={node} op={op} backend={backend} ok={ok} matched={matched} "
                "label={label} class={class_id} conf={confidence:.3f} count={count} elapsed={elapsed}ms "
                "box=({x},{y},{w}x{h}) model={model} error={error} detail={detail}".format(
                    index=row.get("call_index", "-"), node=row.get("node_id", "-"), op=row.get("node_op", "-"),
                    backend=row.get("backend", "-"), ok=row.get("backend_ok", False), matched=row.get("matched", False),
                    label=row.get("label", "-") or "-", class_id=row.get("class_id", -1),
                    confidence=float(row.get("confidence", 0.0) or 0.0), count=row.get("detection_count", 0),
                    elapsed=row.get("elapsed_ms", 0), x=box.get("x", "-"), y=box.get("y", "-"),
                    w=box.get("width", "-"), h=box.get("height", "-"), model=row.get("model_path", "-") or "-",
                    error=row.get("backend_error_code", "-") or "-", detail=row.get("backend_detail", "-") or "-",
                )
            )
        lines.extend([
            "",
            "边界",
            "  · 诊断为只读，不会触发鼠标或键盘输入。",
            "  · YOLO Host Backend 由 UI 会话持有并复用；Runner 不创建持久 YOLO 后台任务。",
            "  · SubBlueprint YOLO、自动模型下载与硬超时线程终止仍未开放。",
        ])
        self._set_tab_text(self.yolo_diagnostics_text, "\n".join(lines), raise_tab=raise_tab)

    def show_error_report(self, title: str, text: str, *, raise_tab: bool = True) -> None:
        body = f"{title}\n\n{text}"
        self._set_tab_text(self.error_text, body, raise_tab=raise_tab)
        self.append_log(f"错误报告：{title}")

    def show_text(self, tab_name: str, title: str, text: str) -> None:
        target = {
            "日志": self.log_text,
            "验证": self.validation_text,
            "编译预览": self.compile_text,
            "运行结果": self.run_result_text,
            "自检": self.self_check_text,
            "自检运行": self.self_check_text,
            "RuntimePlan": self.runtime_plan_text,
            "截图 / 窗口": self.capture_window_text,
            "识别结果": self.recognition_text,
            "识别 JSON": self.recognition_json_text,
            "OCR 诊断": self.ocr_diagnostics_text,
            "YOLO 诊断": self.yolo_diagnostics_text,
            "输入": self.input_text,
            "错误报告": self.error_text,
            "运行报告": self.run_summary_text,
            "失败报告": self.failure_report_text,
            "预览索引": self.preview_index_text,
            "调试产物": self.debug_surface_text,
            "单条诊断详情": self.diagnostic_detail_text,
            "Scope / 范围": self.scope_text,
            "状态机": self.state_machine_text,
            "StateMachine": self.state_machine_text,
            "Watcher / Monitor": self.watcher_monitor_text,
        }.get(tab_name, self.log_text)
        self._set_tab_text(target, f"{title}\n\n{text}")
        self.append_log(f"更新调试页：{tab_name} / {title}")

    @staticmethod
    def _format_json_preview(
        payload: Any,
        *,
        path: Path | None = None,
        max_items: int = 80,
        compact: bool = False,
    ) -> str:
        """Bound nested GUI previews, leaving complete evidence and reports untouched."""
        from itertools import islice

        remaining = 2000
        truncated = False

        def preview(value: Any, depth: int = 0) -> Any:
            nonlocal remaining, truncated
            if remaining <= 0 or depth > 10:
                truncated = True
                return {"__truncated__": "预览预算已用完；完整内容见运行原件"}
            remaining -= 1
            if isinstance(value, str) and len(value) > 512:
                truncated = True
                return value[:512] + f"…（共 {len(value)} 字符）"
            if isinstance(value, dict):
                # Keep the compact Canonical receipt available before sampling
                # nested input histories and service diagnostics.
                keys = list(islice(value, max_items))
                if depth == 0 and "receipt" in value:
                    keys = ["receipt", *[key for key in keys if key != "receipt"]]
                result = {}
                for key in keys:
                    if remaining <= 0:
                        break
                    result[key] = preview(value[key], depth + 1)
                if len(result) < len(value):
                    truncated = True
                    result["__truncated__"] = f"共 {len(value)} 项；完整内容见运行原件"
                return result
            if isinstance(value, (list, tuple)):
                half = max(1, max_items // 2)
                items = value if len(value) <= max_items else (*value[:half], *value[-half:])
                result = []
                for item in items:
                    if remaining <= 0:
                        break
                    result.append(preview(item, depth + 1))
                if len(result) < len(value):
                    truncated = True
                    result.insert(min(half, len(result)), {"__truncated__": f"共 {len(value)} 项；完整内容见运行原件"})
                return result
            return value

        target = preview(payload)
        if truncated and isinstance(target, dict):
            target["_preview_notice"] = {"truncated": True, "source_path": str(path or ""),
                "complete_evidence": str(path or "canonical_runs/<Run ID>/")}
        try:
            if compact:
                return json.dumps(target, ensure_ascii=False)
            return json.dumps(target, ensure_ascii=False, indent=2)
        except Exception:
            return json.dumps({"preview": str(target)}, ensure_ascii=False)

    def show_recognition_result_json(self, title: str, payload: dict[str, Any], *, raise_tab: bool = False) -> None:
        body = self._format_json_preview(payload)
        self._set_tab_text(self.recognition_json_text, f"{title}\n\n{body}", raise_tab=raise_tab)
        self.append_log(f"更新识别 JSON：{title}")

    def _toggle_input_details(self, expanded: bool) -> None:
        self.input_json_text.setVisible(expanded)
        self.input_copy_button.setVisible(expanded)
        self.input_evidence_button.setVisible(expanded and self._input_evidence_path is not None)
        if expanded and self._input_payload is not None and self.input_json_text.document().isEmpty():
            self.input_json_text.setPlainText(self._format_json_preview(
                self._input_payload, path=self._input_evidence_path, max_items=60))

    def _open_input_evidence(self) -> None:
        if self._input_evidence_path is not None:
            path = resolve_canonical_run_evidence_path(self._input_evidence_path)
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.resolve())))

    def show_input_result_json(self, title: str, payload: dict[str, Any], *, raise_tab: bool = True,
                               evidence_path: Path | None = None) -> None:
        self.input_details_button.setChecked(False)
        self.input_json_text.clear()
        self._input_payload = payload
        self._input_evidence_path = evidence_path
        self.input_details_button.setEnabled(True)
        self.input_evidence_button.setToolTip(str(evidence_path or ""))
        summary = "\n".join(canonical_input_summary(payload)) if "receipt" in payload else self._build_input_summary(payload)
        self._set_tab_text(self.input_text, f"{title}\n\n{summary}", raise_tab=raise_tab)
        self.append_log(f"更新输入结果：{title}")
        failure_report = self._build_input_failure_report(payload)
        if failure_report:
            self.show_error_report("输入运行失败", failure_report, raise_tab=False)

    def _build_input_summary(self, payload: dict[str, Any]) -> str:
        if not isinstance(payload, dict):
            return "输入运行摘要\n  · payload 无法解析"
        input_diagnostics = project_input_diagnostics(payload)
        backend = str(input_diagnostics.get("backend", "-") or "-")
        real_enabled = bool(input_diagnostics.get("real_input_enabled", False))
        real_confirmed = bool(input_diagnostics.get("real_input_confirmed", False))
        ok = bool(payload.get("ok", False))
        run_control = payload.get("run_control") if isinstance(payload.get("run_control"), dict) else {}
        lines = [
            "输入运行摘要",
            f"  · 状态：{'通过' if ok else '失败'}",
            f"  · Run ID：{payload.get('run_id') or '-'}",
            f"  · Run State：{payload.get('run_state') or '-'}",
            f"  · 耗时ms：{payload.get('run_elapsed_ms', 0) or 0}",
            f"  · 超时ms：{run_control.get('run_timeout_ms', 0) if isinstance(run_control, dict) else 0}",
            f"  · 当前状态：{((payload.get('state_machine') or {}) if isinstance(payload.get('state_machine'), dict) else {}).get('current_state', '-') or '-'}",
            f"  · 当前作用域：{((payload.get('monitor_scope') or {}) if isinstance(payload.get('monitor_scope'), dict) else {}).get('active_scope', '-') or '-'}",
            f"  · 后端：{backend}",
            f"  · 真实输入：{'已启用并确认' if real_enabled and real_confirmed else '未启用'}",
        ]
        input_results = payload.get("input_results")
        if isinstance(input_results, dict) and input_results:
            total_inputs = len(input_results)
            entries = list(input_results.items())
            if total_inputs > 80:
                failed_entries = [
                    (node_id, result)
                    for node_id, result in entries
                    if isinstance(result, dict) and not result.get("ok")
                ][:30]
                seen_ids = {node_id for node_id, _ in failed_entries}
                sample_entries = [
                    *failed_entries,
                    *[(node_id, result) for node_id, result in entries[:25] if node_id not in seen_ids],
                    *[(node_id, result) for node_id, result in entries[-25:] if node_id not in seen_ids],
                ]
                lines.append(f"  · 输入结果共 {total_inputs} 项，展示失败项及首尾样本（共 {len(sample_entries)} 项）：")
                entries_to_render = sample_entries
            else:
                entries_to_render = entries
            for node_id, result in entries_to_render:
                if not isinstance(result, dict):
                    continue
                status = "通过" if result.get("ok") else "失败"
                action = str(result.get("action", "") or "-")
                xy = result.get("resolved_xy") or result.get("requested_xy")
                xy_text = "-"
                if isinstance(xy, dict):
                    xy_text = f"({xy.get('x')},{xy.get('y')})"
                key = str(result.get("key", "") or "")
                source = ""
                metadata = result.get("metadata")
                keyboard_note = ""
                if isinstance(metadata, dict):
                    action_target = metadata.get("action_target")
                    if isinstance(action_target, dict):
                        source = str(action_target.get("source", "") or "")
                    keyboard_action = metadata.get("keyboard_action")
                    if isinstance(keyboard_action, dict):
                        normalized = str(keyboard_action.get("normalized_key", "") or "")
                        duration = keyboard_action.get("duration")
                        if normalized:
                            keyboard_note = f" key={normalized}"
                        try:
                            if duration is not None and float(duration) > 0:
                                keyboard_note += f" hold={float(duration):.2f}s"
                        except Exception:
                            pass
                if key and not keyboard_note:
                    keyboard_note = f" key={key}"
                err = str(result.get("error", "") or "")
                suffix = f"；error={err}" if err else ""
                source_text = f"；source={source}" if source else ""
                if action in {"key_press", "key_down", "key_up"}:
                    lines.append(f"  · {node_id}: {status} {action}{keyboard_note}{suffix}")
                else:
                    lines.append(f"  · {node_id}: {status} {action} xy={xy_text}{source_text}{suffix}")
        return "\n".join(lines)

    def _build_input_failure_report(self, payload: dict[str, Any]) -> str:
        if not isinstance(payload, dict):
            return ""
        input_results = payload.get("input_results")
        if not isinstance(input_results, dict):
            return ""
        failed_items: list[tuple[str, dict[str, Any]]] = [
            (str(node_id), result)
            for node_id, result in input_results.items()
            if isinstance(result, dict) and not bool(result.get("ok", False))
        ]
        if not failed_items:
            return ""
        lines = [
            "输入运行失败报告",
            "",
            f"项目：{payload.get('project', '-')}",
            f"入口：{payload.get('entry_node', '-')}",
            f"模式：{payload.get('mode', '-')}",
            f"后端：{payload.get('input_backend_default', '-')}",
            "",
        ]
        for node_id, result in failed_items:
            action = str(result.get("action", "") or "-")
            backend = str(result.get("backend", "") or "-")
            error = str(result.get("error", "") or "未知错误")
            lines.extend([
                f"节点：{node_id}",
                f"动作：{action}",
                f"后端：{backend}",
                f"原因：{error}",
            ])
            metadata = result.get("metadata")
            dependency_failure = None
            action_target = None
            safety_gate = None
            if isinstance(metadata, dict):
                raw_dep = metadata.get("dependency_failure")
                if isinstance(raw_dep, dict):
                    dependency_failure = raw_dep
                raw_target = metadata.get("action_target")
                if isinstance(raw_target, dict):
                    action_target = raw_target
                raw_gate = metadata.get("input_safety_gate")
                if isinstance(raw_gate, dict):
                    safety_gate = raw_gate
            if dependency_failure is None and backend == "foreground_pyautogui" and "No module named 'pyautogui'" in error:
                dependency_failure = {"dependency": "pyautogui", "reason": error}
            if action_target:
                age = action_target.get("recognition_age_ms")
                max_age = action_target.get("max_age_ms")
                expired = action_target.get("expired")
                if age is not None or max_age is not None:
                    lines.append(f"坐标有效期：age={age}ms / max_age={max_age}ms / expired={expired}")
            if safety_gate:
                lines.append(
                    "安全门："
                    f"backend={safety_gate.get('backend')} "
                    f"checkbox={safety_gate.get('ui_checkbox_confirmed')} "
                    f"dialog={safety_gate.get('messagebox_confirmed')}"
                )
            keyboard_validation = None
            keyboard_action = None
            if isinstance(metadata, dict):
                raw_keyboard_validation = metadata.get("keyboard_validation")
                if isinstance(raw_keyboard_validation, dict):
                    keyboard_validation = raw_keyboard_validation
                raw_keyboard_action = metadata.get("keyboard_action")
                if isinstance(raw_keyboard_action, dict):
                    keyboard_action = raw_keyboard_action
            if keyboard_action:
                lines.append(
                    "键盘输入："
                    f"key={keyboard_action.get('normalized_key')} "
                    f"original={keyboard_action.get('original_key')} "
                    f"duration={keyboard_action.get('duration')}"
                )
            if keyboard_validation:
                examples = keyboard_validation.get("allowed_examples")
                if isinstance(examples, list):
                    examples_text = ", ".join(str(x) for x in examples)
                else:
                    examples_text = "a, f, enter, space, esc, tab, up, down, left, right, f1"
                lines.extend([
                    "",
                    "按键名校验失败",
                    f"原始按键：{keyboard_validation.get('original_key')}",
                    f"标准化按键：{keyboard_validation.get('normalized_key')}",
                    f"可用示例：{examples_text}",
                    "说明：请使用 PyAutoGUI 风格按键名；中文别名如“空格 / 回车”会自动转换。",
                ])
            if dependency_failure:
                dep = str(dependency_failure.get("dependency", "") or "pyautogui")
                if dep == "pyautogui":
                    lines.extend([
                        "",
                        "依赖缺失：pyautogui",
                        "说明：foreground_pyautogui 真实前台输入后端需要 pyautogui。",
                        "安装命令：",
                        r"  .venv\Scripts\python -m pip install pyautogui",
                        "使用方法：",
                        "  1. 在 Automation Studio 项目根目录执行上面的命令；",
                        "  2. 安装完成后重启 Qt Shell；",
                        "  3. 再选择 foreground_pyautogui + 勾选确认真实输入；",
                        "  4. 通过二次确认后重新输入运行。",
                    ])
            warnings = result.get("warnings")
            if isinstance(warnings, list) and warnings:
                lines.extend(["", "警告：", *[f"  · {w}" for w in warnings]])
            lines.append("")
        return "\n".join(lines).rstrip()

    def show_capture_window_status(self, title: str, text: str, pixmap: QPixmap | None = None) -> None:
        body = f"{title}\n\n{text}"
        self.capture_window_text.setPlainText(body)
        self._latest_capture_pixmap = pixmap if pixmap is not None and not pixmap.isNull() else None
        self._focus_in_tabs(self.tabs, self.capture_window_widget)
        self.focus_requested.emit()
        self.append_log(f"截图 / 窗口：{title}")


    def load_debug_surface_from_dir(
        self,
        base_dir: str | Path | None = None,
        *,
        raise_tab: bool = True,
        preloaded: dict[str, Any] | None = None,
    ) -> None:
        """Load V4.14.12 human-readable debug surfaces into dedicated tabs.

        This is intentionally a UI surface only. It reads artifacts already
        produced by the runner/CLI layer and does not change RuntimePlan,
        NodeSpec, or execution semantics.
        """
        base = Path(base_dir) if base_dir is not None else resolve_canonical_run_output_dir()
        cache = dict(preloaded or {})
        def _text_for(name: str) -> str:
            if name in cache and isinstance(cache[name], str):
                return str(cache[name])
            return self._read_optional_text(base / name)

        def _json_for(name: str) -> dict[str, Any] | list[Any] | None:
            if name in cache:
                val = cache[name]
                return val if isinstance(val, (dict, list)) else None
            return self._read_optional_json(base / name)

        run_summary = _text_for("run_summary.txt")
        failure_report = _text_for("failure_report.txt")
        preview_index = _text_for("preview_index.txt")
        debug_surface_summary = _text_for("debug_surface_summary.txt")
        manifest = _json_for("debug_preview_manifest.json")
        annotated = _json_for("annotated_metadata.json")
        recognition = _json_for("recognition_results.json")
        targets = _json_for("action_targets.json")
        transforms = _json_for("coordinate_transforms.json")
        node_results = _json_for("runtime_node_results.json")
        watcher_summary_text = _text_for("watcher_monitor_summary.txt")
        watcher_events = _json_for("watcher_events.json")
        monitor_events = _json_for("monitor_events.json")
        watcher_summary_json = _json_for("watcher_monitor_summary.json")
        debug_surface_summary_json = _json_for("debug_surface_summary.json")
        state_machine_json = _json_for("state_machine.json")
        monitor_scope_json = _json_for("monitor_scope.json")
        resource_audit_text = self._read_optional_text(base / "resource_audit.txt")
        resource_audit_json = self._read_optional_json(base / "resource_audit.json")
        bundle_manifest_path = (
            next(
                (
                    p
                    for p in (
                        base / "project_bundle_manifest.json",
                        base / "project_bundle_self_test" / "project_bundle_manifest.json",
                        base / "ui_project_bundle" / "project_bundle_manifest.json",
                        base / "project_bundle" / "project_bundle_manifest.json",
                    )
                    if p.exists()
                ),
                None,
            )
            if cache
            else self._find_project_bundle_manifest_path(base)
        )
        project_bundle_manifest = self._read_optional_json(bundle_manifest_path) if bundle_manifest_path is not None else None
        cross_document_debug_json = self._read_optional_json(base / "subblueprint_cross_document_debug" / "subblueprint_cross_document_debug.json")
        if cross_document_debug_json is None:
            cross_document_debug_json = self._read_optional_json(base / "subblueprint_cross_document_debug.json")
        runtime_service_requirements_text = self._read_optional_text(base / "runtime_service_requirements.txt")
        runtime_service_requirements_json = self._read_optional_json(base / "runtime_service_requirements.json")
        capture_provider_audit_text = self._read_optional_text(base / "capture_provider_audit.txt")
        capture_provider_audit_json = self._read_optional_json(base / "capture_provider_audit.json")
        headless_template_candidates_text = self._read_optional_text(base / "headless_template_candidates.txt")
        headless_template_candidates_json = self._read_optional_json(base / "headless_template_candidates.json")
        screen_headless_capture_text = self._read_optional_text(base / "screen_headless_capture_smoke.txt")
        screen_headless_capture_json = self._read_optional_json(base / "screen_headless_capture_smoke.json")
        headless_template_parity_text = self._read_optional_text(base / "headless_template_parity.txt")
        headless_template_parity_json = self._read_optional_json(base / "headless_template_parity.json")
        headless_template_action_target_text = self._read_optional_text(base / "headless_template_action_target_dry_run.txt")
        headless_template_action_target_json = self._read_optional_json(base / "headless_template_action_target_dry_run.json")

        self.run_summary_text.setPlainText(run_summary or self._missing_artifact_text(base / "run_summary.txt"))
        if isinstance(cross_document_debug_json, dict):
            self.show_subblueprint_cross_document_trace(cross_document_debug_json, raise_tab=False)
        self.failure_report_text.setPlainText(failure_report or self._missing_artifact_text(base / "failure_report.txt"))
        self.preview_index_text.setPlainText(preview_index or self._missing_artifact_text(base / "preview_index.txt"))
        if isinstance(recognition, dict):
            self.recognition_json_text.setPlainText(
                "Canonical Runtime Recognition Results\n\n"
                + self._format_json_preview(
                    recognition,
                    path=base / "recognition_results.json",
                    max_items=80,
                )
                + "\n"
            )
            self.recognition_text.setPlainText(
                self._build_runtime_recognition_surface_text(
                    recognition,
                    targets,
                    node_results,
                )
            )
        else:
            self.recognition_json_text.setPlainText(
                self._missing_artifact_text(base / "recognition_results.json")
            )
        self.watcher_monitor_text.setPlainText(
            watcher_summary_text
            or self._build_watcher_monitor_surface_text(base, watcher_events, monitor_events, watcher_summary_json)
            or self._missing_artifact_text(base / "watcher_monitor_summary.txt")
        )
        self.scope_text.setPlainText(
            self._build_scope_surface_text(base, debug_surface_summary_json)
            or self._missing_artifact_text(base / "debug_surface_summary.json")
        )
        self.state_machine_text.setPlainText(
            self._build_state_machine_surface_text(base, debug_surface_summary_json, state_machine_json, monitor_scope_json)
            or self._missing_artifact_text(base / "state_machine.json")
        )
        self.resource_audit_text.setPlainText(
            self._build_resource_audit_surface_text(base, resource_audit_text, resource_audit_json)
            or self._missing_artifact_text(base / "resource_audit.txt")
        )
        self.project_bundle_text.setPlainText(
            self._build_project_bundle_surface_text(base, bundle_manifest_path, project_bundle_manifest)
            or self._missing_artifact_text(base / "project_bundle_manifest.json")
        )
        self.worker_eligibility_text.setPlainText(
            self._safe_build_surface_text(
                "Worker Eligibility",
                lambda: self._build_worker_eligibility_surface_text(
                    base,
                    runtime_service_requirements_text,
                    runtime_service_requirements_json,
                    debug_surface_summary_json,
                    capture_provider_audit_text,
                    capture_provider_audit_json,
                    headless_template_candidates_text,
                    headless_template_candidates_json,
                    screen_headless_capture_text,
                    screen_headless_capture_json,
                    headless_template_parity_text,
                    headless_template_parity_json,
                    headless_template_action_target_text,
                    headless_template_action_target_json,
                ),
                self._missing_artifact_text(base / "runtime_service_requirements.txt"),
            )
        )

        lines = [
            "UI Debug Surface v1",
            "===================",
            f"base_dir: {base}",
            "",
            "Human-readable tabs:",
            f"  - run_summary.txt: {'OK' if run_summary else 'missing'}",
            f"  - failure_report.txt: {'OK' if failure_report else 'missing'}",
            f"  - preview_index.txt: {'OK' if preview_index else 'missing'}",
            f"  - debug_surface_summary.txt: {'OK' if debug_surface_summary else 'missing'}",
            f"  - resource_audit.txt: {'OK' if resource_audit_text else 'missing'}",
            f"  - project_bundle_manifest.json: {'OK' if project_bundle_manifest else 'missing'}",
            f"  - runtime_service_requirements.txt: {'OK' if runtime_service_requirements_text else 'missing'}",
            f"  - capture_provider_audit.txt: {'OK' if capture_provider_audit_text else 'missing'}",
            f"  - headless_template_candidates.txt: {'OK' if headless_template_candidates_text else 'missing'}",
            f"  - screen_headless_capture_smoke.txt: {'OK' if screen_headless_capture_text else 'missing'}",
            f"  - headless_template_parity.txt: {'OK' if headless_template_parity_text else 'missing'}",
            "",
            "Debug Surface Summary v1 (matched_template / candidates / connected_templates / resource_binding / templates [多输入] / consumed target / final_target / watcher_scope):",
            debug_surface_summary.strip() if debug_surface_summary else self._missing_artifact_text(base / "debug_surface_summary.txt").strip(),
            "",
            "Structured artifacts:",
            self._json_summary_line("debug_surface_summary.json", debug_surface_summary_json),
            self._json_summary_line("debug_preview_manifest.json", manifest),
            self._json_summary_line("annotated_metadata.json", annotated),
            self._json_summary_line("recognition_results.json", recognition),
            self._json_summary_line("action_targets.json", targets),
            self._json_summary_line("coordinate_transforms.json", transforms),
            self._json_summary_line("runtime_node_results.json", node_results),
            self._json_summary_line("watcher_events.json", watcher_events),
            self._json_summary_line("monitor_events.json", monitor_events),
            self._json_summary_line("watcher_monitor_summary.json", watcher_summary_json),
            self._json_summary_line("state_machine.json", state_machine_json),
            self._json_summary_line("monitor_scope.json", monitor_scope_json),
            self._json_summary_line("resource_audit.json", resource_audit_json),
            self._json_summary_line("project_bundle_manifest.json", project_bundle_manifest),
            self._json_summary_line("runtime_service_requirements.json", runtime_service_requirements_json),
            self._json_summary_line("capture_provider_audit.json", capture_provider_audit_json),
            self._json_summary_line("headless_template_candidates.json", headless_template_candidates_json),
            self._json_summary_line("screen_headless_capture_smoke.json", screen_headless_capture_json),
            self._json_summary_line("headless_template_parity.json", headless_template_parity_json),
            "",
            "StateMachine / MonitorScope:",
            self._state_machine_summary_line(debug_surface_summary_json, state_machine_json, monitor_scope_json),
            "",
            "Scope / 接管范围:",
            self._scope_summary_line(debug_surface_summary_json),
            "",
            "Tip:",
            "  Run 自检运行 / 识别运行 / 输入运行后会自动刷新这些 tab。",
            "  也可以点击顶部“刷新报告”从 runs/latest 重新读取。",
            "  V4.18.2 Resource Manager Action Surface 可一键审计、导出 Bundle、打开报告和输出目录。",
        ]
        self.debug_surface_text.setPlainText("\n".join(lines).rstrip() + "\n")
        if raise_tab:
            self._focus_in_tabs(self.tabs, self.run_summary_text)
            self.focus_requested.emit()
        self.append_log(f"UI Debug Surface 已刷新：{base}")

    def _find_project_bundle_manifest_path(self, base: Path) -> Path | None:
        """Find the most useful Project Bundle manifest for the read-only UI surface.

        V4.18.0 writes `project_bundle_manifest.json` inside export/import
        directories. The deterministic self-test lives under
        `runs/latest/project_bundle_self_test`, so V4.18.1 checks both the base
        directory and the common self-test/export directories without changing
        bundle semantics.
        """
        candidates = [
            base / "project_bundle_manifest.json",
            base / "project_bundle_self_test" / "project_bundle_manifest.json",
            base / "ui_project_bundle" / "project_bundle_manifest.json",
            base / "project_bundle" / "project_bundle_manifest.json",
        ]
        for path in candidates:
            if path.exists():
                return path
        try:
            matches = sorted(base.glob("**/project_bundle_manifest.json"), key=lambda item: str(item))
        except Exception:
            matches = []
        return matches[0] if matches else None

    def _build_resource_audit_surface_text(
        self,
        base: Path,
        audit_text: str,
        audit_json: dict[str, Any] | list[Any] | None,
    ) -> str:
        """Build the V4.18.2 Resource Manager action audit tab."""
        lines = [
            "Resource Manager UI Surface v1",
            "Resource Manager Action Surface v1",
            "==============================",
            f"base_dir: {base}",
            "surface: resource_audit.txt / resource_audit.json",
            "mode: action_surface_read_only_payload",
            "runtime_semantics_changed: False",
            "",
        ]
        if isinstance(audit_json, dict):
            summary = audit_json.get("summary") if isinstance(audit_json.get("summary"), dict) else {}
            lines.extend([
                "Audit summary",
                f"  · resources={summary.get('resources', 0)}",
                f"  · resource_nodes={summary.get('resource_nodes', 0)}",
                f"  · path_references={summary.get('path_references', 0)}",
                f"  · resource_id_references={summary.get('resource_id_references', 0)}",
                f"  · copied_files={summary.get('copied_files', 0)}",
                f"  · errors={summary.get('errors', 0)} warnings={summary.get('warnings', 0)}",
                "",
            ])
            references = audit_json.get("references") if isinstance(audit_json.get("references"), list) else []
            issues = audit_json.get("issues") if isinstance(audit_json.get("issues"), list) else []
            lines.append("References")
            if not references:
                lines.append("  · none")
            for ref in references[:40]:
                if not isinstance(ref, dict):
                    continue
                lines.append(
                    "  · "
                    f"{ref.get('reference_kind', '-')} "
                    f"{ref.get('owner_kind', '-')}:{ref.get('owner_id', '-')} "
                    f"{ref.get('field_path', '-')} value={ref.get('value', '-')} "
                    f"exists={ref.get('exists', '-') }"
                )
            lines.extend(["", "Issues"])
            if not issues:
                lines.append("  · none")
            for issue in issues[:40]:
                if not isinstance(issue, dict):
                    continue
                lines.append(
                    "  · "
                    f"[{issue.get('severity', '-')}] {issue.get('code', '-')} "
                    f"{issue.get('location', '')}: {issue.get('message', '')}".rstrip()
                )
            missing = [issue for issue in issues if isinstance(issue, dict) and issue.get("code") == "RESOURCE_PATH_MISSING"]
            lines.extend(["", "Repair suggestions"])
            if not missing:
                lines.append("  · none")
            for issue in missing[:12]:
                msg = str(issue.get("message", ""))
                value = msg.split(":", 1)[-1].strip() if ":" in msg else msg
                lines.append(f"  · restore or rebind missing resource path: {value}")
                lines.append("    - put the file back under the project-relative path, or edit the resource/node path in Inspector")
                lines.append("    - rerun 资源审计, then 导出Bundle and confirm missing_files=0")
        else:
            lines.append("resource_audit.json missing. Run: python main.py resource-audit --check")
        if audit_text:
            lines.extend(["", "Raw resource_audit.txt", "----------------------", audit_text.strip()])
        return "\n".join(lines).rstrip() + "\n"

    def _build_worker_eligibility_surface_text(
        self,
        base: Path,
        audit_text: str,
        audit_json: dict[str, Any] | list[Any] | None,
        debug_surface_summary: dict[str, Any] | list[Any] | None,
        capture_provider_audit_text: str = "",
        capture_provider_audit_json: dict[str, Any] | list[Any] | None = None,
        headless_template_candidates_text: str = "",
        headless_template_candidates_json: dict[str, Any] | list[Any] | None = None,
        screen_headless_capture_text: str = "",
        screen_headless_capture_json: dict[str, Any] | list[Any] | None = None,
        headless_template_parity_text: str = "",
        headless_template_parity_json: dict[str, Any] | list[Any] | None = None,
        headless_template_action_target_text: str = "",
        headless_template_action_target_json: dict[str, Any] | list[Any] | None = None,
    ) -> str:
        """Build the V4.20.7 Worker eligibility + Capture Provider + Headless Capture + ActionTarget surface."""
        worker_focus = []
        if isinstance(debug_surface_summary, dict) and isinstance(debug_surface_summary.get("worker_eligibility_focus"), list):
            worker_focus = [item for item in debug_surface_summary.get("worker_eligibility_focus", []) if isinstance(item, dict)]
        capture_focus = []
        if isinstance(debug_surface_summary, dict) and isinstance(debug_surface_summary.get("capture_provider_focus"), list):
            capture_focus = [item for item in debug_surface_summary.get("capture_provider_focus", []) if isinstance(item, dict)]
        lines = [
            "Capture / Vision Worker Boundary Contract v0.1",
            "Capture Provider Split / Headless Frame Contract v0.1",
            "TemplateMatch Headless Probe Prototype v0.1",
            "TemplateMatch Headless Node Adapter v0.1",
            "Screen MSS Headless Capture Smoke v0.1",
            "screen_mss_headless_capture_smoke_v0_1",
            "screen_mss_headless_capture_contract_v0_1",
            "screen_headless_capture_smoke.txt",
            "screen_headless_capture_smoke.json",
            "headless_template_coordinate_parity_guard_v0_1",
            "headless_template_parity.txt",
            "headless_template_parity.json",
            "Headless TemplateMatch ActionTarget Dry-run Integration v0.1",
            "headless_template_action_target_dry_run_integration_v0_1",
            "headless_template_action_target_focus",
            "last_headless_template_action_target_focus",
            "headless_template_action_target_dry_run.txt",
            "headless_template_action_target_dry_run.json",
            "template_match_headless_probe_prototype_v0_1",
            "template_match_headless_node_adapter_v0_1",
            "headless_template_probe_v0_1",
            "headless_template_probe_request_v0_1",
            "headless_template_probe.txt",
            "headless_template_probe.json",
            "headless_template_candidates.txt",
            "headless_template_candidates.json",
            "Worker Eligibility Surface v0.1",
            "========================================",
            f"base_dir: {base}",
            "surface: runtime_service_requirements.txt/json + capture_provider_audit.txt/json + headless_template_candidates.txt/json + screen_headless_capture_smoke.txt/json + headless_template_parity.txt/json + headless_template_action_target_dry_run.txt/json + debug_surface_summary.worker_eligibility_focus + capture_provider_focus + headless_template_coordinate_focus + headless_template_action_target_focus",
            "runtime_semantics_changed: False",
            "real_capture_workerized: False",
            "real_input_workerized: False",
            "",
        ]
        if isinstance(audit_json, dict):
            lines.extend([
                "Requirement audit",
                f"  · schema_version={audit_json.get('schema_version', '-')}",
                f"  · worker_boundary_contract={audit_json.get('worker_boundary_contract', '-')}",
                f"  · worker_eligible={audit_json.get('worker_eligible', False)}",
                f"  · fallback_reason={audit_json.get('fallback_reason') or '-'}",
                f"  · required_services={','.join(str(x) for x in audit_json.get('required_services', []) or []) or '-'}",
                f"  · blocking_nodes={','.join(str(x) for x in audit_json.get('blocking_nodes', []) or []) or '-'}",
                f"  · capture_provider_split_contract={audit_json.get('capture_provider_split_contract') or '-'}",
                f"  · headless_frame_schema={audit_json.get('headless_frame_schema') or '-'}",
                f"  · headless_template_probe={audit_json.get('headless_template_probe_prototype') or '-'} candidates={','.join(str(x) for x in audit_json.get('headless_template_probe_candidate_nodes', []) or []) or '-'}",
                f"  · headless_node_adapter={audit_json.get('template_match_headless_node_adapter') or '-'} request_schema={audit_json.get('headless_template_probe_request_schema') or '-'} ready={','.join(str(x) for x in audit_json.get('headless_template_request_ready_nodes', []) or []) or '-'} blocked={','.join(str(x) for x in audit_json.get('headless_template_blocked_nodes', []) or []) or '-'}",
                f"  · capture_current_worker_safe={audit_json.get('capture_provider_current_worker_safe')}",
                "",
                "Blocking node details",
            ])
            blocking = audit_json.get("blocking_node_requirements") if isinstance(audit_json.get("blocking_node_requirements"), list) else []
            if not blocking:
                lines.append("  · none")
            for item in blocking[:30]:
                if isinstance(item, dict):
                    lines.append(
                        "  · "
                        f"{item.get('node_id')} op={item.get('op')} "
                        f"services={','.join(str(x) for x in item.get('required_services', []) or []) or '-'} "
                        f"reasons={';'.join(str(x) for x in item.get('blocking_reasons', []) or []) or '-'}"
                    )
        else:
            lines.append("runtime_service_requirements.json missing. Run: python main.py worker-eligibility --check")
        lines.extend(["", "Capture Provider audit"])
        capture_audit = capture_provider_audit_json if isinstance(capture_provider_audit_json, dict) else (audit_json.get("capture_provider_audit") if isinstance(audit_json, dict) and isinstance(audit_json.get("capture_provider_audit"), dict) else {})
        if isinstance(capture_audit, dict) and capture_audit:
            lines.append(f"  · schema_version={capture_audit.get('schema_version', '-')}")
            lines.append(f"  · capture_provider_split_contract={capture_audit.get('capture_provider_split_contract', '-')}")
            lines.append(f"  · headless_frame_schema={capture_audit.get('headless_frame_schema', '-')}")
            lines.append(f"  · headless_template_probe={capture_audit.get('headless_template_probe_prototype') or '-'} candidates={','.join(str(x) for x in capture_audit.get('headless_template_probe_candidate_nodes', []) or []) or '-'}")
            adapter = capture_audit.get('headless_template_node_adapter') if isinstance(capture_audit.get('headless_template_node_adapter'), dict) else {}
            lines.append(f"  · headless_node_adapter={adapter.get('adapter', capture_audit.get('template_match_headless_node_adapter', '')) or '-'} request_schema={capture_audit.get('headless_template_probe_request_schema') or adapter.get('request_schema', '-') or '-'} ready={','.join(str(x) for x in capture_audit.get('headless_template_request_ready_nodes', adapter.get('request_ready_nodes', [])) or []) or '-'} blocked={','.join(str(x) for x in capture_audit.get('headless_template_blocked_nodes', adapter.get('blocked_nodes', [])) or []) or '-'}")
            lines.append(f"  · current_worker_safe={capture_audit.get('current_capture_path_worker_safe')}")
            lines.append(f"  · current_surfaces={','.join(str(x) for x in capture_audit.get('required_current_surfaces', []) or []) or '-'}")
            lines.append(f"  · proposed_headless={','.join(str(x) for x in capture_audit.get('proposed_headless_providers', []) or []) or '-'}")
            for item in (capture_audit.get("provider_items", []) or [])[:12]:
                if isinstance(item, dict):
                    cap = item.get("capture_source") if isinstance(item.get("capture_source"), dict) else {}
                    lines.append(f"    · node={item.get('node_id')} source={cap.get('source') or '-'} provider={item.get('resolved_provider_id') or item.get('provider_id')} surface={item.get('current_frame_surface')} headless_candidate={item.get('headless_frame_candidate')} headless_template_probe={item.get('headless_template_probe_prototype') or '-'}")
        else:
            lines.append("  · capture_provider_audit.json missing. Run: python main.py worker-eligibility --check")
        candidate_json = headless_template_candidates_json if isinstance(headless_template_candidates_json, dict) else (capture_audit.get("headless_template_node_adapter") if isinstance(capture_audit, dict) and isinstance(capture_audit.get("headless_template_node_adapter"), dict) else {})
        lines.extend(["", "Headless Template Node Adapter"])
        if isinstance(candidate_json, dict) and candidate_json:
            lines.append(f"  · adapter={candidate_json.get('adapter', '-')}")
            lines.append(f"  · request_schema={candidate_json.get('request_schema', '-')}")
            lines.append(f"  · candidates={candidate_json.get('candidate_count', 0)} ready={candidate_json.get('request_ready_count', 0)} blocked={candidate_json.get('blocked_count', 0)}")
            for item in (candidate_json.get("candidates", []) or [])[:12]:
                if isinstance(item, dict):
                    lines.append(f"    · node={item.get('node_id')} ready={item.get('request_ready')} template_exists={item.get('template_path_exists')} provider={item.get('capture_provider_id')} proposed={item.get('proposed_headless_provider')} missing={','.join(str(x) for x in item.get('missing_requirements', []) or []) or '-'}")
        else:
            lines.append("  · headless_template_candidates.json missing. Run: python main.py headless-template-candidates --check")
        lines.extend(["", "Screen MSS Headless Capture Smoke"])
        if isinstance(screen_headless_capture_json, dict) and screen_headless_capture_json:
            frame = screen_headless_capture_json.get("frame_manifest") if isinstance(screen_headless_capture_json.get("frame_manifest"), dict) else {}
            lines.append(f"  · schema_version={screen_headless_capture_json.get('schema_version', '-')}")
            lines.append(f"  · contract={screen_headless_capture_json.get('contract', '-')}")
            lines.append(f"  · ok={screen_headless_capture_json.get('ok')} captured={screen_headless_capture_json.get('captured')} real={screen_headless_capture_json.get('real_capture_available')} synthetic_fallback={screen_headless_capture_json.get('synthetic_fallback')}")
            lines.append(f"  · provider={screen_headless_capture_json.get('provider_id') or '-'} frame={frame.get('width', '-')}x{frame.get('height', '-')} {frame.get('pixel_format', '-')}")
            lines.append(f"  · region={frame.get('region', '-')} warning={screen_headless_capture_json.get('warning') or '-'} error={screen_headless_capture_json.get('error') or '-'}")
        else:
            lines.append("  · screen_headless_capture_smoke.json missing. Run: python main.py screen-headless-capture --check")
        lines.extend(["", "Headless Template Coordinate / Parity Guard"])
        if isinstance(headless_template_parity_json, dict) and headless_template_parity_json:
            recognition = headless_template_parity_json.get("recognition") if isinstance(headless_template_parity_json.get("recognition"), dict) else {}
            center = recognition.get("center") if isinstance(recognition.get("center"), dict) else {}
            box = recognition.get("box") if isinstance(recognition.get("box"), dict) else {}
            lines.append(f"  · schema_version={headless_template_parity_json.get('schema_version', '-')}")
            lines.append(f"  · guard={headless_template_parity_json.get('guard', '-')} contract={headless_template_parity_json.get('coordinate_contract', '-')}")
            lines.append(f"  · ok={headless_template_parity_json.get('ok')} matched={headless_template_parity_json.get('matched')} score={headless_template_parity_json.get('score')}")
            lines.append(f"  · center=({center.get('x')},{center.get('y')}) box=({box.get('left')},{box.get('top')})-({box.get('right')},{box.get('bottom')})")
        else:
            lines.append("  · headless_template_parity.json missing. Run: python main.py headless-template-parity --check")
        headless_coord_focus = []
        if isinstance(debug_surface_summary, dict):
            raw_focus = debug_surface_summary.get("headless_template_coordinate_focus", [])
            headless_coord_focus = raw_focus if isinstance(raw_focus, list) else []
        if headless_coord_focus:
            lines.append("  · debug_surface_summary.headless_template_coordinate_focus / last_headless_template_coordinate_focus:")
            for item in headless_coord_focus[:8]:
                if isinstance(item, dict):
                    center = item.get("center") if isinstance(item.get("center"), dict) else {}
                    offset = item.get("region_offset") if isinstance(item.get("region_offset"), dict) else {}
                    lines.append(f"    · node={item.get('node_id')} provider={item.get('provider') or '-'} center=({center.get('x')},{center.get('y')}) offset=({offset.get('x')},{offset.get('y')}) contract={item.get('coordinate_contract') or '-'}")
        lines.extend(["", "Headless Template ActionTarget Dry-run Integration"])
        if isinstance(headless_template_action_target_json, dict) and headless_template_action_target_json:
            action_target_summary = headless_template_action_target_json.get("focus") if isinstance(headless_template_action_target_json.get("focus"), dict) else {}
            target = action_target_summary.get("target_xy") if isinstance(action_target_summary.get("target_xy"), dict) else {}
            inp = action_target_summary.get("input_xy") if isinstance(action_target_summary.get("input_xy"), dict) else {}
            lines.append(f"  · schema_version={headless_template_action_target_json.get('schema_version', '-')}")
            lines.append(f"  · integration={headless_template_action_target_json.get('integration', '-')}")
            lines.append(f"  · ok={headless_template_action_target_json.get('ok')} target=({target.get('x')},{target.get('y')}) input=({inp.get('x')},{inp.get('y')})")
            lines.append(f"  · backend={action_target_summary.get('input_backend') or '-'} dry_run={action_target_summary.get('input_dry_run')} real_input={action_target_summary.get('real_input_enabled')} provider={action_target_summary.get('provider') or '-'}")
        else:
            lines.append("  · headless_template_action_target_dry_run.json missing. Run: python main.py headless-template-action-target --check")
        action_target_focus = []
        if isinstance(debug_surface_summary, dict):
            raw_focus = debug_surface_summary.get("headless_template_action_target_focus", [])
            action_target_focus = raw_focus if isinstance(raw_focus, list) else []
        if action_target_focus:
            lines.append("  · debug_surface_summary.headless_template_action_target_focus / last_headless_template_action_target_focus:")
            for item in action_target_focus[:8]:
                if isinstance(item, dict):
                    rec = item.get("recognition_center") if isinstance(item.get("recognition_center"), dict) else {}
                    tgt = item.get("target_xy") if isinstance(item.get("target_xy"), dict) else {}
                    lines.append(f"    · target={item.get('target_node')} source={item.get('source_kind')} rec=({rec.get('x')},{rec.get('y')}) target=({tgt.get('x')},{tgt.get('y')}) contract={item.get('coordinate_contract') or '-'}")
        lines.extend(["", "Debug Surface focus"])
        if not worker_focus:
            lines.append("  · none")
        for item in worker_focus[:8]:
            lines.append(
                "  · "
                f"eligible={item.get('worker_eligible')} "
                f"boundary={item.get('worker_boundary_contract') or '-'} "
                f"fallback={item.get('fallback_reason') or '-'}"
            )
        lines.extend(["", "Capture Provider focus"])
        if not capture_focus:
            lines.append("  · none")
        for item in capture_focus[:8]:
            lines.append(
                "  · "
                f"contract={item.get('capture_provider_split_contract') or '-'} "
                f"headless_frame={item.get('headless_frame_schema') or '-'} "
                f"current_worker_safe={item.get('current_capture_path_worker_safe')} "
                f"blocking={','.join(str(x) for x in item.get('blocking_nodes', []) or []) or '-'} "
                f"headless_template_probe={item.get('headless_template_probe_prototype') or '-'} "
                f"headless_node_adapter={item.get('template_match_headless_node_adapter') or '-'}"
            )
        if screen_headless_capture_text:
            lines.extend(["", "Raw screen_headless_capture_smoke.txt", "--------------------------------------", screen_headless_capture_text.strip()])
        if headless_template_parity_text:
            lines.extend(["", "Raw headless_template_parity.txt", "--------------------------------", headless_template_parity_text.strip()])
        if headless_template_action_target_text:
            lines.extend(["", "Raw headless_template_action_target_dry_run.txt", "------------------------------------------------", headless_template_action_target_text.strip()])
        if headless_template_candidates_text:
            lines.extend(["", "Raw headless_template_candidates.txt", "------------------------------------", headless_template_candidates_text.strip()])
        if capture_provider_audit_text:
            lines.extend(["", "Raw capture_provider_audit.txt", "------------------------------", capture_provider_audit_text.strip()])
        if audit_text:
            lines.extend(["", "Raw runtime_service_requirements.txt", "------------------------------------", audit_text.strip()])
        return "\n".join(lines).rstrip() + "\n"

    def _build_project_bundle_surface_text(
        self,
        base: Path,
        manifest_path: Path | None,
        manifest: dict[str, Any] | list[Any] | None,
    ) -> str:
        """Build the V4.18.2 Project Bundle action manifest tab."""
        lines = [
            "Project Bundle UI Surface v1",
            "Project Bundle Action Surface v1",
            "============================",
            f"base_dir: {base}",
            f"manifest: {manifest_path if manifest_path is not None else 'missing'}",
            "surface: project_bundle_manifest.json",
            "mode: action_surface_read_only_payload",
            "runtime_semantics_changed: False",
            "runner_reads_bundle_directly: False",
            "",
        ]
        if not isinstance(manifest, dict):
            lines.append("project_bundle_manifest.json missing. Run: python main.py project-bundle --self-test")
            return "\n".join(lines).rstrip() + "\n"
        files = manifest.get("files") if isinstance(manifest.get("files"), list) else []
        missing = manifest.get("missing_files") if isinstance(manifest.get("missing_files"), list) else []
        audit = manifest.get("resource_audit") if isinstance(manifest.get("resource_audit"), dict) else {}
        boundary = manifest.get("boundary") if isinstance(manifest.get("boundary"), dict) else {}
        lines.extend([
            "Manifest summary",
            f"  · schema_version={manifest.get('schema_version', '-')}",
            f"  · project_name={manifest.get('project_name', '-')}",
            f"  · source_project={manifest.get('source_project', '-')}",
            f"  · project_file={manifest.get('project_file', '-')}",
            f"  · files={len(files)} missing_files={len(missing)}",
            f"  · audit_summary={audit.get('summary', {})}",
            "",
            "Action hints",
            "  · 点击 打开Bundle目录 可查看复制后的 resources/ 与 project.blueprint_v2.json",
            "  · 点击 打开Manifest 可查看 project_bundle_manifest.json 原文",
            "  · 若 missing_files > 0，请先补齐资源路径再重新导出",
            "",
            "Boundary",
            f"  · runtime_semantics_changed={boundary.get('runtime_semantics_changed', False)}",
            f"  · runner_reads_bundle_directly={boundary.get('runner_reads_bundle_directly', False)}",
            f"  · blueprint_paths_rewritten={boundary.get('blueprint_v2_is_copied_with_rewritten_relative_paths', False)}",
            "",
            "Files",
        ])
        if not files:
            lines.append("  · none")
        for file_info in files[:40]:
            if not isinstance(file_info, dict):
                continue
            lines.append(
                "  · "
                f"{file_info.get('bundle_path', '-')} "
                f"size={file_info.get('size_bytes', 0)} sha256={str(file_info.get('sha256', ''))[:12]}... "
                f"from={file_info.get('original', '-') }"
            )
        lines.extend(["", "Missing files"])
        if not missing:
            lines.append("  · none")
        for ref in missing[:40]:
            if not isinstance(ref, dict):
                continue
            lines.append(
                "  · "
                f"{ref.get('owner_kind', '-')}:{ref.get('owner_id', '-')} "
                f"{ref.get('field_path', '-')} value={ref.get('value', '-')}"
            )
        return "\n".join(lines).rstrip() + "\n"

    def _scope_summary_line(self, payload: dict[str, Any] | list[Any] | None) -> str:
        if not isinstance(payload, dict):
            return "  - scope_focus: missing"
        items = payload.get("scope_focus")
        if not isinstance(items, list):
            return "  - scope_focus: missing"
        contract = payload.get("scope_contract") if isinstance(payload.get("scope_contract"), dict) else {}
        rule = str(contract.get("rule", "Watcher 默认不全局；Global 等 DetectionBus。") or "")
        return f"  - scope_focus: OK count={len(items)} rule={rule}"

    def _build_scope_surface_text(self, base: Path, payload: dict[str, Any] | list[Any] | None) -> str:
        if not isinstance(payload, dict):
            return ""
        items = payload.get("scope_focus")
        contract = payload.get("scope_contract") if isinstance(payload.get("scope_contract"), dict) else {}
        lines = [
            "Watcher / Monitor Scope Contract v1",
            "===================================",
            f"base_dir: {base}",
            "",
            "规则",
            f"  · 默认范围：{contract.get('default_scope', 'inline')}",
            f"  · Monitor 接管：{contract.get('monitor_owned_scope', 'connected_or_explicit_watchers_only')}",
            f"  · Global：{contract.get('global_scope', 'global_future_requires_detection_bus')}",
            f"  · 运行语义：{contract.get('runtime_semantics', 'ui_contract_only')}",
            f"  · {contract.get('rule', 'Watcher 默认不全局；Monitor 只调度连接/显式订阅 Watcher；ActionTarget 只消费指定或上游事件。')}",
            "",
            "Scope focus",
        ]
        if not isinstance(items, list) or not items:
            lines.append("  · 暂无 scope_focus。请先运行带 Watcher / Monitor 的蓝图。")
            return "\n".join(lines).rstrip() + "\n"
        for item in items[:24]:
            if not isinstance(item, dict):
                continue
            owners = ", ".join(str(x) for x in item.get("owner_monitor_nodes", []) if x) or "-"
            consumers = ", ".join(str(x) for x in item.get("consumed_by", []) if x) or "-"
            final_targets = item.get("final_targets") if isinstance(item.get("final_targets"), list) else []
            final = "-"
            if final_targets and isinstance(final_targets[0], dict):
                final = f"({final_targets[0].get('x')},{final_targets[0].get('y')}) {final_targets[0].get('coordinate_space', '')}".strip()
            lines.extend([
                f"  · watcher={item.get('watcher_name', '-')}",
                f"    watch_node={item.get('watch_node', '-')} op={item.get('watch_op', '-')}",
                f"    scope_type={item.get('scope_type', '-')} lifecycle={item.get('lifecycle', '-')}",
                f"    owner_monitor_nodes={owners}",
                f"    consumed_by={consumers} final={final}",
                f"    global_enabled={item.get('global_enabled')} state={item.get('global_state', '-')}",
                f"    rule={item.get('range_rule', '-')}",
            ])
        return "\n".join(lines).rstrip() + "\n"


    def _latest_state_assert_brief(self, result: Any) -> str:
        try:
            for node_id in reversed(list((getattr(result, "data_outputs", {}) or {}).keys())):
                outputs = (getattr(result, "data_outputs", {}) or {}).get(node_id)
                if isinstance(outputs, dict) and isinstance(outputs.get("state_assert"), dict):
                    item = outputs.get("state_assert") or {}
                    return f"{node_id} expected={item.get('expected_state') or '<any>'} current={item.get('current_state')} matched={item.get('matched')}"
        except Exception:
            pass
        return "-"

    def _state_machine_summary_line(self, surface: dict[str, Any] | list[Any] | None, state_artifact: dict[str, Any] | list[Any] | None, scope_artifact: dict[str, Any] | list[Any] | None) -> str:
        state_focus = []
        assert_focus = []
        if isinstance(surface, dict):
            state_focus = surface.get("state_machine_focus") if isinstance(surface.get("state_machine_focus"), list) else []
            assert_focus = surface.get("state_assert_focus") if isinstance(surface.get("state_assert_focus"), list) else []
        state_item = state_focus[-1] if state_focus and isinstance(state_focus[-1], dict) else {}
        current = state_item.get("current_state", "")
        active = state_item.get("active_scope", "")
        transitions = state_item.get("transition_count", 0)
        if not state_item and isinstance(state_artifact, dict):
            items = state_artifact.get("items") if isinstance(state_artifact.get("items"), list) else []
            raw = items[-1] if items and isinstance(items[-1], dict) else {}
            current = raw.get("current_state", "")
            active = raw.get("active_scope", "")
            transitions = raw.get("transition_count", 0)
        scopes = 0
        if isinstance(scope_artifact, dict):
            items = scope_artifact.get("items") if isinstance(scope_artifact.get("items"), list) else []
            raw_scope = items[-1] if items and isinstance(items[-1], dict) else {}
            scopes = raw_scope.get("scope_count", 0)
        return f"  - current_state={current or '-'} active_scope={active or '-'} transitions={transitions} asserts={len(assert_focus)} scopes={scopes}"

    def _build_state_machine_surface_text(self, base: Path, surface: dict[str, Any] | list[Any] | None, state_artifact: dict[str, Any] | list[Any] | None, scope_artifact: dict[str, Any] | list[Any] | None) -> str:
        if not isinstance(surface, dict) and not isinstance(state_artifact, dict) and not isinstance(scope_artifact, dict):
            return ""
        state_focus = surface.get("state_machine_focus") if isinstance(surface, dict) and isinstance(surface.get("state_machine_focus"), list) else []
        assert_focus = surface.get("state_assert_focus") if isinstance(surface, dict) and isinstance(surface.get("state_assert_focus"), list) else []
        scope_focus = surface.get("monitor_scope_focus_v1") if isinstance(surface, dict) and isinstance(surface.get("monitor_scope_focus_v1"), list) else []
        state_item = state_focus[-1] if state_focus and isinstance(state_focus[-1], dict) else {}
        scope_item = scope_focus[-1] if scope_focus and isinstance(scope_focus[-1], dict) else {}
        lines = [
            "StateMachine / MonitorScope Debug Surface",
            "=========================================",
            f"base_dir: {base}",
            "",
            "当前状态",
            f"  · current_state: {state_item.get('current_state', '-')}",
            f"  · initial_state: {state_item.get('initial_state', '-')}",
            f"  · active_scope: {state_item.get('active_scope', scope_item.get('active_scope', '-'))}",
            f"  · transition_count: {state_item.get('transition_count', 0)}",
            f"  · transition_path: {state_item.get('transition_path') or '-'}",
            f"  · scope_count: {scope_item.get('scope_count', 0)}",
            "",
            "状态转移",
        ]
        transitions = state_item.get("transitions") if isinstance(state_item.get("transitions"), list) else []
        if transitions:
            for item in transitions[:24]:
                if isinstance(item, dict):
                    lines.append(f"  · {item.get('from_state')} -> {item.get('to_state')} scope={item.get('scope')} node={item.get('node_id')} reason={item.get('reason', '')}")
        else:
            lines.append("  · 暂无状态转移。")
        lines.extend(["", "状态断言"])
        if assert_focus:
            for item in assert_focus[:24]:
                if isinstance(item, dict):
                    lines.append(f"  · node={item.get('node_id')} expected={item.get('expected_state') or '<any>'} current={item.get('current_state')} scope={item.get('active_scope')} matched={item.get('matched')} outcome={item.get('outcome')}")
        else:
            lines.append("  · 暂无 state.assert 记录。")
        lines.extend(["", "Monitor scopes"])
        scopes = scope_item.get("scopes") if isinstance(scope_item.get("scopes"), list) else []
        if scopes:
            for scope in scopes[:24]:
                if isinstance(scope, dict):
                    states = ",".join(str(x) for x in scope.get("state_ids", []) if x) or "*"
                    lines.append(f"  · {scope.get('scope_id')} title={scope.get('title', '')} enabled={scope.get('enabled')} states={states}")
        else:
            lines.append("  · 暂无 monitor scope 记录。")
        return "\n".join(lines).rstrip() + "\n"


    def _read_optional_text(self, path: Path) -> str:
        try:
            if path.exists():
                size = path.stat().st_size
                if size <= 262144:
                    return path.read_text(encoding="utf-8")
                with path.open("r", encoding="utf-8", errors="replace") as stream:
                    head = stream.read(65536)
                return (
                    head
                    + f"\n\n... [文件共 {size} 字节，界面仅展示前 64 KiB 摘要；完整文本见 {path}] ...\n"
                )
        except Exception as exc:
            return f"[ERROR] 读取失败：{path}\n{exc}\n"
        return ""

    def _read_optional_json(self, path: Path) -> dict[str, Any] | list[Any] | None:
        try:
            if path.exists():
                return json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            return {"error": f"failed to read {path}: {exc}"}
        return None

    def _safe_build_surface_text(self, label: str, builder, fallback: str) -> str:
        """Keep stale or malformed optional artifacts from breaking the Qt shell."""
        try:
            return builder() or fallback
        except Exception as exc:
            message = f"{label} surface build failed: {type(exc).__name__}: {exc}"
            self.append_log(message)
            return (
                f"{label} Surface Error\n"
                f"{'=' * (len(label) + 14)}\n"
                f"{message}\n\n"
                "其余编辑、运行与调试界面仍可继续使用。请重新生成 runs/latest 后刷新。\n"
            )

    def _missing_artifact_text(self, path: Path) -> str:
        return (
            f"[MISSING] {path}\n\n"
            "还没有找到对应调试产物。\n"
            "请先运行：自检运行 / 识别运行 / 输入运行，或执行 scripts/run_all_debug_to_log.bat。\n"
        )

    @staticmethod
    def _build_runtime_recognition_surface_text(
        recognition: dict[str, Any] | list[Any] | None,
        targets: dict[str, Any] | list[Any] | None = None,
        node_results: dict[str, Any] | list[Any] | None = None,
    ) -> str:
        """Human-readable projection of canonical runtime perception facts.

        This is diagnostics-only.  It reads already-produced debug artifacts and
        never re-runs perception, chooses a provider, mutates RuntimePlan, or
        grants input authority.
        """
        def _items(payload: dict[str, Any] | list[Any] | None) -> list[dict[str, Any]]:
            if isinstance(payload, dict):
                raw = payload.get("items", [])
            elif isinstance(payload, list):
                raw = payload
            else:
                raw = []
            return [dict(item) for item in raw if isinstance(item, dict)]

        recognition_items = _items(recognition)
        target_items = _items(targets)
        node_items = _items(node_results)
        lines = [
            "Canonical Runtime Recognition",
            "=============================",
            f"recognition_count={len(recognition_items)} target_count={len(target_items)}",
            "",
        ]
        if not recognition_items:
            lines.append("没有 RecognitionResult。")
        rec_display = (
            recognition_items
            if len(recognition_items) <= 120
            else [*recognition_items[:50], *recognition_items[-50:]]
        )
        if len(recognition_items) > 120:
            lines.append(f"... recognition_count={len(recognition_items)}，仅展示前 50 与后 50 条（完整数据见 recognition_results.json） ...")
        for item in rec_display:
            metadata = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
            candidates = item.get("candidates")
            if not isinstance(candidates, list):
                candidates = metadata.get("candidates") if isinstance(metadata.get("candidates"), list) else []
            origin = str(item.get("evidence_origin", metadata.get("evidence_origin", "")) or "-")
            provider = str(item.get("headless_runtime_provider", metadata.get("provider_id", "")) or "-")
            lines.append(
                "  - "
                f"node={item.get('node_id', item.get('source_node', '-'))} "
                f"op={item.get('op', '-')} matched={bool(item.get('matched', item.get('hit', False)))} "
                f"score={item.get('score')} threshold={item.get('threshold')} "
                f"origin={origin} provider={provider}"
            )
            lines.append(
                "    · "
                f"matched_template={item.get('matched_template', metadata.get('matched_template', '')) or '-'} "
                f"matched_index={item.get('matched_index', metadata.get('matched_index', -1))} "
                f"selection_mode={item.get('selection_mode', metadata.get('selection_mode', '')) or '-'} "
                f"candidates={len(candidates)}"
            )
            if "wait_attempts" in item or "wait_attempts" in metadata:
                lines.append(
                    "    · "
                    f"wait_attempts={item.get('wait_attempts', metadata.get('wait_attempts', 0))} "
                    f"wait_matched_at={item.get('wait_matched_at', metadata.get('wait_matched_at', 0))} "
                    f"wait_timeout={item.get('wait_timeout', metadata.get('wait_timeout', False))} "
                    f"wait_outcome={item.get('wait_outcome', metadata.get('wait_outcome', '')) or '-'}"
                )
            for candidate in candidates:
                if not isinstance(candidate, dict):
                    continue
                lines.append(
                    "      · "
                    f"[{candidate.get('index', '-')}] "
                    f"name={candidate.get('name') or '-'} "
                    f"resource={candidate.get('resource_id') or '-'} "
                    f"matched={bool(candidate.get('matched', False))} "
                    f"score={candidate.get('score')} threshold={candidate.get('threshold')} "
                    f"priority={candidate.get('priority')} source={candidate.get('candidate_source') or '-'}"
                )
        if target_items:
            lines.extend(["", "ActionTarget:"])
            target_display = (
                target_items
                if len(target_items) <= 120
                else [*target_items[:50], *target_items[-50:]]
            )
            if len(target_items) > 120:
                lines.append(f"  ... target_count={len(target_items)}，仅展示前 50 与后 50 条（完整数据见 action_targets.json） ...")
            for item in target_display:
                metadata = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
                recognition_meta = metadata.get("recognition") if isinstance(metadata.get("recognition"), dict) else {}
                lines.append(
                    "  - "
                    f"node={item.get('node_id', item.get('created_by', '-'))} "
                    f"source={item.get('source_kind') or '-'} "
                    f"xy=({item.get('x')},{item.get('y')}) space={item.get('coordinate_space') or '-'} "
                    f"origin={metadata.get('evidence_origin', recognition_meta.get('evidence_origin', '')) or '-'} "
                    f"matched_template={recognition_meta.get('matched_template') or '-'} "
                    f"matched_index={recognition_meta.get('matched_index', -1)}"
                )
        input_rows: list[dict[str, Any]] = []
        for node in node_items:
            value = node.get("input_result")
            if isinstance(value, dict) and value:
                input_rows.append(value)
        if input_rows:
            lines.extend(["", "InputResult:"])
            input_display = (
                input_rows
                if len(input_rows) <= 120
                else [*input_rows[:50], *input_rows[-50:]]
            )
            if len(input_rows) > 120:
                lines.append(f"  ... input_count={len(input_rows)}，仅展示前 50 与后 50 条 ...")
            for item in input_display:
                lines.append(
                    "  - "
                    f"action={item.get('action') or '-'} backend={item.get('backend') or '-'} "
                    f"dry_run={item.get('dry_run')} real_input={item.get('real_input_enabled')} "
                    f"ok={item.get('ok')}"
                )
        return "\n".join(lines).rstrip() + "\n"

    def _json_summary_line(self, name: str, payload: dict[str, Any] | list[Any] | None) -> str:
        if payload is None:
            return f"  - {name}: missing"
        if isinstance(payload, dict):
            schema = payload.get("schema_version", "-")
            count = payload.get("count")
            if count is None:
                for key in ("items", "recognition_results", "action_targets", "coordinate_transforms", "node_results"):
                    value = payload.get(key)
                    if isinstance(value, list):
                        count = len(value)
                        break
                    if isinstance(value, dict):
                        count = len(value)
                        break
            suffix = f" count={count}" if count is not None else ""
            return f"  - {name}: OK schema={schema}{suffix}"
        if isinstance(payload, list):
            return f"  - {name}: OK list count={len(payload)}"
        return f"  - {name}: OK"


    def _build_watcher_monitor_surface_text(
        self,
        base: Path,
        watcher_events: dict[str, Any] | list[Any] | None,
        monitor_events: dict[str, Any] | list[Any] | None,
        watcher_summary: dict[str, Any] | list[Any] | None,
    ) -> str:
        """Build a compact V4.15.1 fallback surface from JSON event logs."""
        if watcher_events is None and monitor_events is None and watcher_summary is None:
            return ""
        def count(payload: dict[str, Any] | list[Any] | None) -> int:
            if isinstance(payload, dict):
                value = payload.get("items")
                if isinstance(value, list):
                    return len(value)
                raw = payload.get("count")
                try:
                    return int(raw)
                except Exception:
                    return 0
            if isinstance(payload, list):
                return len(payload)
            return 0
        lines = [
            "Watcher / Monitor UI Surface v1",
            "=================================",
            f"base_dir: {base}",
            "",
            self._json_summary_line("watcher_events.json", watcher_events),
            self._json_summary_line("monitor_events.json", monitor_events),
            self._json_summary_line("watcher_monitor_summary.json", watcher_summary),
            "",
            f"Watcher events: {count(watcher_events)}",
            f"Monitor events: {count(monitor_events)}",
        ]
        if isinstance(watcher_summary, dict):
            lines.extend([
                "",
                f"watcher_hit_count={watcher_summary.get('watcher_hit_count', 0)}",
                f"watcher_miss_count={watcher_summary.get('watcher_miss_count', 0)}",
                f"monitor_found_count={watcher_summary.get('monitor_found_count', 0)}",
                f"monitor_timeout_count={watcher_summary.get('monitor_timeout_count', 0)}",
            ])
        return "\n".join(lines).rstrip() + "\n"


    def open_capture_preview_dialog(self) -> None:
        pixmap = self._latest_capture_pixmap
        if pixmap is None or pixmap.isNull():
            self.append_log("没有可打开的截图预览。")
            return

        dialog = QDialog(self)
        dialog.setWindowTitle(f"截图预览 - {pixmap.width()} x {pixmap.height()}")
        dialog.resize(1100, 720)
        layout = QVBoxLayout(dialog)

        info = QLabel(
            f"原始尺寸：{pixmap.width()} x {pixmap.height()}。"
            "此窗口独立显示截图，不会撑大 Runtime / Debug Dock。"
        )
        info.setWordWrap(True)
        layout.addWidget(info)

        image_label = QLabel()
        image_label.setAlignment(Qt.AlignCenter)
        image_label.setPixmap(pixmap)

        scroll = QScrollArea()
        scroll.setWidgetResizable(False)
        scroll.setWidget(image_label)
        layout.addWidget(scroll, 1)

        close_button = QPushButton("关闭")
        close_button.clicked.connect(dialog.accept)
        layout.addWidget(close_button, 0, Qt.AlignRight)
        dialog.exec()

    def set_safety_quarantine_state(self, safety: dict[str, Any] | None) -> None:
        info = dict(safety or {})
        quarantined = bool(info.get("quarantined", False))
        self.safety_recovery_button.setVisible(quarantined)
        self.safety_recovery_button.setEnabled(quarantined)
        if quarantined:
            reason = str(info.get("reason", "") or "HOST_RESTART_INPUT_SAFETY_UNCERTAIN")
            run_id = str(info.get("run_id", "") or "-")
            self.safety_recovery_button.setToolTip(
                f"当前处于安全阻断（reason={reason}, run_id={run_id}）。点击打开人工确认恢复流程。"
            )

    def _build_runtime_plan_summary(self, plan: RuntimePlan) -> str:
        project_name = getattr(plan, "project_name", "<unknown>")
        project_resources = [r for r in plan.resources if r.source == "blueprint_v2_resource"]
        resource_node_refs = [r for r in plan.resources if r.source == "blueprint_v2_resource_node_ref"]
        resource_node_fallbacks = [r for r in plan.resources if r.source == "blueprint_v2_resource_node"]
        other_resources = [
            r for r in plan.resources
            if r.source not in {
                "blueprint_v2_resource",
                "blueprint_v2_resource_node_ref",
                "blueprint_v2_resource_node",
            }
        ]
        source_counts: dict[str, int] = {}
        for resource in plan.resources:
            source_counts[resource.source] = source_counts.get(resource.source, 0) + 1

        lines = [
            "RuntimePlan 预览",
            "",
            f"项目      : {project_name}",
            f"入口      : {plan.entry_node}",
            f"节点      : {len(plan.nodes)}",
            f"连线      : {len(plan.edges)}",
            f"运行资源  : {len(plan.resources)}",
            f"项目资源  : {len(project_resources)}",
            f"资源节点  : {len(resource_node_refs) + len(resource_node_fallbacks)}",
            f"监视器    : {len(plan.watchers)}",
            "",
            "资源来源统计",
        ]
        if source_counts:
            for source, count in sorted(source_counts.items()):
                lines.append(f"  · {source}: {count}")
        else:
            lines.append("  · 无")
        def format_binding_item(binding) -> str:
            resource_text = f" resource_id={binding.resource_id}" if getattr(binding, "resource_id", "") else ""
            return (
                f"{getattr(binding, 'source_node', '')}.{getattr(binding, 'source_port', '')}"
                f" ({getattr(binding, 'source_type', '')}){resource_text}"
            )

        condition_group_nodes = [node for node in plan.nodes if getattr(node, "op", "") == "condition_group"]
        lines.extend(["", "ConditionGroup 绑定摘要"])
        if not condition_group_nodes:
            lines.append("  · 无")
        for node in condition_group_nodes:
            lines.append(f"  · {node.id}")
            for case_index in range(1, 6):
                prefix = f"case_{case_index}"
                port = f"{prefix}_bool"
                params = getattr(node, "params", {}) or {}
                binding = (getattr(node, "input_bindings", {}) or {}).get(port)
                if isinstance(binding, list):
                    refs = ", ".join(format_binding_item(item) for item in binding) or "UNBOUND"
                    connected = bool(binding)
                elif binding is not None:
                    refs = format_binding_item(binding)
                    connected = True
                else:
                    refs = "UNBOUND"
                    connected = False
                exec_connected = bool(plan.outgoing_exec_edges(node.id, prefix))
                lines.append(
                    f"      {prefix}: enabled={params.get(prefix + '_enabled')} type={params.get(prefix + '_type')} "
                    f"input={refs} exec_out={'yes' if exec_connected else 'no'}"
                )
            lines.append(f"      none_matched_out={'yes' if plan.outgoing_exec_edges(node.id, 'none_matched') else 'no'}")

        wait_any_nodes = [node for node in plan.nodes if getattr(node, "op", "") == "wait_any"]
        lines.extend(["", "WaitAny 绑定摘要"])
        if not wait_any_nodes:
            lines.append("  · 无")
        for node in wait_any_nodes:
            lines.append(f"  · {node.id}")
            params = getattr(node, "params", {}) or {}
            lines.append(
                f"      timeout_ms={params.get('timeout_ms')} interval_ms={params.get('interval_ms')} max_attempts={params.get('max_attempts')}"
            )
            for condition_index in range(1, 6):
                prefix = f"condition_{condition_index}"
                port = f"{prefix}_bool"
                binding = (getattr(node, "input_bindings", {}) or {}).get(port)
                if isinstance(binding, list):
                    refs = ", ".join(format_binding_item(item) for item in binding) or "UNBOUND"
                elif binding is not None:
                    refs = format_binding_item(binding)
                else:
                    refs = "UNBOUND"
                lines.append(
                    f"      {prefix}: enabled={params.get(prefix + '_enabled')} type={params.get(prefix + '_type')} "
                    f"input={refs}"
                )
            lines.append(f"      success_out={'yes' if plan.outgoing_exec_edges(node.id, 'success') else 'no'}")
            lines.append(f"      timeout_out={'yes' if plan.outgoing_exec_edges(node.id, 'timeout') else 'no'}")

        lines.extend(["", "运行节点"])
        for node in plan.nodes:
            lines.append(f"  · {node.id} op={node.op} source={node.source_node}")
            if getattr(node, "input_bindings", None):
                for port, binding in node.input_bindings.items():
                    if isinstance(binding, list):
                        refs = ", ".join(format_binding_item(item) for item in binding)
                    else:
                        refs = format_binding_item(binding)
                    lines.append(f"      input {port} <- {refs}")

        def append_resource_group(title: str, resources: list) -> None:
            lines.extend(["", title])
            if not resources:
                lines.append("  · 无")
                return
            for resource in resources:
                source_resource = ""
                if isinstance(resource.value, dict) and resource.value.get("__resource_id"):
                    source_resource = f" -> {resource.value.get('__resource_id')}"
                missing_resource = ""
                if isinstance(resource.value, dict) and resource.value.get("__missing_resource_id"):
                    missing_resource = f" missing={resource.value.get('__missing_resource_id')}"
                lines.append(
                    f"  · {resource.id} type={resource.resource_type} source={resource.source}"
                    f"{source_resource}{missing_resource}"
                )

        append_resource_group("项目资源（blueprint_v2.resources）", project_resources)
        append_resource_group("资源节点输出（已绑定资源库）", resource_node_refs)
        append_resource_group("资源节点输出（未绑定 / fallback）", resource_node_fallbacks)
        append_resource_group("其他运行资源", other_resources)
        return "\n".join(lines)


def _to_pretty_text(value: Any) -> str:
    import json

    return json.dumps(value, ensure_ascii=False, indent=2)

# V4.20.6 surface marker: last_headless_template_coordinate_focus
