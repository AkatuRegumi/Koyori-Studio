"""Home projection of Resident controls and canonical run evidence."""
import json
import re
from datetime import datetime
from functools import partial
from pathlib import Path

from PySide6.QtCore import QSignalBlocker, QSize, QTimer, QUrl, Qt
from PySide6.QtGui import QDesktopServices, QIcon, QImageReader, QPixmap
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QDialogButtonBox, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QMessageBox,
    QListWidget, QListWidgetItem, QPlainTextEdit, QPushButton, QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from automation_studio.product_run_viewmodel import (
    LIFECYCLE_PAUSED, LIFECYCLE_RUNNING, LIFECYCLE_STOPPING, TERMINAL_LIFECYCLE_STATES,
)
from automation_studio.run_health_summary import EFFECT_STATE_LABELS, public_task_progress, task_progress_lines, task_progress_headline
from automation_studio.run_reports import read_recent_canonical_run_summaries, recognition_anomaly_line, recognition_health_lines
from automation_studio.run_storage_settings import resolve_canonical_run_output_dir
from automation_studio.run_reports import (
    remaining_verified_work, read_resume_plan, completed_run_durations, duration_group, estimate_from_history,
    summarize_canonical_run_record,
)
from automation_studio.visual_aim import visual_aim_lines
from automation_studio.runtime_plan.diagnostics import bounded_failure_summary_text
from automation_studio.runtime_plan.recognition_flight_recorder import (
    MAX_SAMPLES_PER_RUN, MAX_SNAPSHOT_EDGE, public_recognition_health,
)
from automation_studio.ui_qt.single_flight_read import SingleFlightRead
from automation_studio.ui_qt.widgets.authored_skill_review_panel import show_authored_skill_run_review
from automation_studio.ui_qt.widgets.recognition_repair_actions import RecognitionRepairActions


_STATE = {
    "CREATED": "等待启动", "COMPILING": "编译中", "MATERIALIZING": "准备中", "READY": "已就绪",
    "RUNNING": "运行中", "PAUSED": "已暂停", "STOPPING": "正在停止", "SUCCEEDED": "已完成",
    "COMPLETED": "已完成", "FAILED": "失败", "CANCELLED": "已取消", "STOPPED": "已停止", "TIMEOUT": "超时",
}


def _mode(row):
    return "干跑" if row["dry_run"] else "实跑" if row["real_input"] else "仅观察"


def _state(value):
    return _STATE.get(value.upper(), value or "—")


def _review_available(row):
    return (row["live"] and row["effect_state"] == "VERIFIED" and row["real_input"] and not row["dry_run"]
            and row["cleanup_complete"] is True and row["terminal_input_release_confirmed"] is True)


def _record_source(row):
    if _review_available(row):
        return "本轮可审阅"
    return "本轮记录" if row["live"] else "历史归档 · 只读"


def _read_resident(controller):
    active = []
    for run_id in controller.active_run_ids():
        snapshot = controller.run_snapshot(run_id=run_id)
        if snapshot["found"] and snapshot["run"]["lifecycle_state"] not in TERMINAL_LIFECYCLE_STATES:
            active.append({key: snapshot["run"][key] for key in ("run_id", "project_name", "lifecycle_state")})
            active[-1]["progress"] = public_task_progress(snapshot["run"].get("task_progress"))
            active[-1]["duration_group"] = duration_group(summarize_canonical_run_record(snapshot["run"], {}))
    return active, controller.completed_run_summaries()


def _time(row):
    return datetime.fromisoformat(row["finished_at"]).astimezone()


class HomeRunHistoryDialog(QDialog):
    def __init__(self, controller, parent=None, *, proposal_store=None):
        super().__init__(parent)
        self.controller = controller
        self.proposal_store = proposal_store
        self.setWindowTitle("运行记录与实时控制")
        self.resize(1120, 620)
        self.live_rows = []
        self.archive_rows = []
        self.records = []
        self._command_pending = False
        layout = QVBoxLayout(self)

        activity = QGroupBox("当前活动运行")
        activity_layout = QHBoxLayout(activity)
        self.active_runs = QComboBox()
        self.active_runs.currentIndexChanged.connect(self._update_command_buttons)
        activity_layout.addWidget(self.active_runs, 1)
        self.command_buttons = {}
        for command, label in (("pause", "暂停"), ("resume", "继续"), ("stop", "停止")):
            button = self.command_buttons[command] = QPushButton(label)
            button.clicked.connect(partial(self._command, command))
            activity_layout.addWidget(button)
        layout.addWidget(activity)
        self.control_status = QLabel()
        self.control_status.setTextFormat(Qt.PlainText)
        self.control_status.setWordWrap(True)
        layout.addWidget(self.control_status)

        header = QHBoxLayout()
        header.addWidget(QLabel("最近运行记录"), 1)
        refresh = QPushButton("刷新")
        refresh.clicked.connect(self.refresh)
        header.addWidget(refresh)
        layout.addLayout(header)
        split = QSplitter()
        self.history = QTableWidget(0, 6)
        self.history.setHorizontalHeaderLabels(("结束时间", "蓝图", "模式", "终态", "效果", "耗时"))
        self.history.verticalHeader().hide()
        self.history.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.history.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.history.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.history.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.history.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.history.currentCellChanged.connect(self._selection_changed)
        split.addWidget(self.history)
        detail = QWidget()
        detail_layout = QVBoxLayout(detail)
        detail_layout.setContentsMargins(8, 0, 0, 0)
        self.details = QPlainTextEdit(readOnly=True)
        detail_layout.addWidget(self.details, 1)
        self.anomalies = QListWidget()
        self.anomalies.setIconSize(QSize(96, 56))
        self.anomalies.setMaximumHeight(176)
        self.anomalies.itemActivated.connect(self._show_anomaly_snapshot)
        detail_layout.addWidget(self.anomalies)
        self.recognition_repair = RecognitionRepairActions(detail)
        detail_layout.addWidget(self.recognition_repair)
        self.copy_context = QPushButton("复制失败排查上下文")
        self.copy_context.clicked.connect(self._copy_context)
        self.open_evidence = QPushButton("打开证据目录")
        self.open_evidence.clicked.connect(self._open_evidence)
        self.review_run = QPushButton("审阅并发布到能力库…")
        self.review_run.clicked.connect(self._review)
        self.resume_rounds = QPushButton()
        self.resume_rounds.clicked.connect(self._resume_rounds)
        for button in (self.copy_context, self.open_evidence, self.review_run, self.resume_rounds):
            detail_layout.addWidget(button)
        split.addWidget(detail)
        split.setSizes([700, 400])
        layout.addWidget(split, 1)
        close = QDialogButtonBox(QDialogButtonBox.Close)
        close.rejected.connect(self.reject)
        layout.addWidget(close)

        self.resident_reader = SingleFlightRead(self)
        self.resident_reader.ready.connect(self._show_resident)
        self.resident_reader.failed.connect(self._resident_unavailable)
        self.archive_reader = SingleFlightRead(self)
        self.archive_reader.ready.connect(self._show_archive)
        self.archive_reader.failed.connect(lambda _: self.control_status.setText("无法读取运行归档"))
        self.command_job = SingleFlightRead(self)
        self.command_job.ready.connect(self._command_finished)
        self.command_job.failed.connect(self._command_failed)
        self.poll = QTimer(self, interval=1000)
        self.poll.timeout.connect(self._refresh_resident)
        self.finished.connect(self._finished)
        self._show_active([], "正在读取 Resident…")
        self._selection_changed()
        self.refresh()
        self.poll.start()

    def refresh(self):
        self._refresh_resident()
        self.archive_reader.request(lambda: read_recent_canonical_run_summaries(resolve_canonical_run_output_dir()))

    def _refresh_resident(self):
        self.resident_reader.request(partial(_read_resident, self.controller))

    def _show_active(self, active, empty_text="当前无运行中任务"):
        if active and active == [self.active_runs.itemData(i) for i in range(self.active_runs.count())]:
            return
        previous = self.active_runs.currentData()
        with QSignalBlocker(self.active_runs):
            self.active_runs.clear()
            for row in active:
                headline = task_progress_headline(row.get("progress"))
                self.active_runs.addItem(f"{row['project_name']} · {_state(row['lifecycle_state'])} · {headline} · {row['run_id']}", row)
                if previous and row["run_id"] == previous["run_id"]:
                    self.active_runs.setCurrentIndex(self.active_runs.count() - 1)
            if not active:
                self.active_runs.addItem(empty_text)
        self._update_command_buttons()

    def _show_resident(self, snapshot):
        active, self.live_rows = snapshot
        self._update_history()
        durations = completed_run_durations(self.records)
        for row in active:
            row["progress"] = estimate_from_history(row["progress"], durations.get(row["duration_group"], ()))
        self._show_active(active)

    def _resident_unavailable(self, _error):
        self.live_rows = []
        self._show_active([], "无法读取 Resident · 可查看本地归档")
        self._update_history()

    def _show_archive(self, rows):
        self.archive_rows = rows
        self._update_history()

    def _update_command_buttons(self):
        row = self.active_runs.currentData()
        state = row["lifecycle_state"] if row and not self._command_pending else ""
        self.command_buttons["pause"].setEnabled(state == LIFECYCLE_RUNNING)
        self.command_buttons["resume"].setEnabled(state == LIFECYCLE_PAUSED)
        self.command_buttons["stop"].setEnabled(bool(state) and state != LIFECYCLE_STOPPING)

    def _command(self, command, _checked=False):
        row = self.active_runs.currentData()
        self._command_pending = self.command_job.request(partial(
            self.controller.command_application_run, run_id=row["run_id"], command=command,
            reason="Home 运行记录与实时控制",
        ))
        self._update_command_buttons()

    def _command_finished(self, response):
        self._command_pending = False
        self.control_status.setText(
            "Resident 已接收控制命令" if response["accepted"]
            else f"控制命令未生效 · {bounded_failure_summary_text(response.get('reason'))}"
        )
        self._refresh_resident()
        self._update_command_buttons()

    def _command_failed(self, error):
        self._command_pending = False
        self.control_status.setText(f"控制命令失败 · {bounded_failure_summary_text(str(error))}")
        self._update_command_buttons()

    def _update_history(self):
        by_id = {row["run_id"]: dict(row, live=False) for row in self.archive_rows}
        for row in self.live_rows:
            run_id = row["run_id"]
            archived = by_id.get(run_id, {})
            by_id[run_id] = {**archived, **row, "live": True,
                             "recognition_health": archived.get("recognition_health") or row.get("recognition_health") or {}}
        rows = sorted(by_id.values(), key=_time, reverse=True)
        if self.records == rows:
            return
        previous = self._selected()
        self.records = rows
        with QSignalBlocker(self.history):
            self.history.setRowCount(len(rows))
            selected = 0
            for index, row in enumerate(rows):
                duration = row.get("elapsed_ms")
                values = (_time(row).strftime("%m-%d %H:%M:%S"),
                          f"{row['project_name'] or Path(row['source_blueprint_path']).name or row['run_id']} · {_record_source(row)}",
                          _mode(row), _state(row["run_state"]),
                          EFFECT_STATE_LABELS.get(row["effect_state"], row["effect_state"]),
                          "—" if duration is None else f"{duration / 1000:.3f} 秒")
                for column, value in enumerate(values):
                    item = QTableWidgetItem(value)
                    item.setToolTip(value)
                    self.history.setItem(index, column, item)
                if previous and row["run_id"] == previous["run_id"]:
                    selected = index
            if rows:
                self.history.selectRow(selected)
        self._selection_changed()

    def _selected(self):
        index = self.history.currentRow()
        return self.records[index] if index >= 0 else None

    def _context(self, row):
        return {
            "run_id": row["run_id"],
            "blueprint_file": bounded_failure_summary_text(Path(row["source_blueprint_path"]).name),
            "blueprint_sha256": row["source_blueprint_sha256"],
            "recognition_anomalies": public_recognition_health(row.get("recognition_health") or {})["anomalies"],
            "task_progress": public_task_progress(row.get("task_progress")),
            "visual_aim": row.get("visual_aim") or {},
            **{key: row[key] for key in (
                "run_state", "effect_state", "real_input", "dry_run", "elapsed_ms",
                "terminal_reason", "error", "failure_provenance", "cleanup_complete",
                "terminal_input_release_confirmed",
            )},
        }

    def _selection_changed(self):
        row = self._selected()
        self.recognition_repair.set_run(row, self.proposal_store)
        health = (row or {}).get("recognition_health") or {}
        progress_lines = task_progress_lines((row or {}).get("task_progress"))
        anomalies = health.get("anomalies", [])[:MAX_SAMPLES_PER_RUN]
        self.anomalies.clear()
        self.anomalies.setVisible(bool(anomalies))
        self.copy_context.setEnabled(bool(row and (row["failure_provenance"] or row["error"] or anomalies or progress_lines)))
        self.open_evidence.setEnabled(bool(row and row.get("evidence_dir")))
        self.review_run.setEnabled(bool(row and _review_available(row)))
        remaining = remaining_verified_work(row or {})
        self.resume_rounds.setVisible(bool(remaining))
        self.resume_rounds.setText(f"安全续做剩余 {remaining} 轮…")
        if row is None:
            self.details.setPlainText("暂无运行记录")
            return
        flag = {True: "已确认", False: "未确认", None: "未记录"}
        lines = [
            row["source_blueprint_path"], f"Run ID  {row['run_id']}",
            _record_source(row),
            f"终态  {_state(row['run_state'])}    效果  {EFFECT_STATE_LABELS.get(row['effect_state'], row['effect_state'])}",
            f"终态清理  {flag[row['cleanup_complete']]}    释键  {flag[row['terminal_input_release_confirmed']]}",
        ]
        if progress_lines:
            lines += ["", *progress_lines]
        if aim_lines := visual_aim_lines(row.get("visual_aim")):
            lines += ["", *aim_lines]
        if row["terminal_reason"] or row["error"]:
            lines += ["", f"原因  {row['terminal_reason']}", row["error"]]
        if failure := row["failure_provenance"]:
            lines += ["", "失败节点", *(f"{key}  {value}" for key, value in failure.items())]
        if health_lines := recognition_health_lines(health):
            lines += ["", *health_lines]
        for sample in anomalies:
            item = QListWidgetItem(recognition_anomaly_line(sample))
            image = self._anomaly_snapshot(row.get("evidence_dir"), sample.get("snapshot"))
            if not image.isNull():
                item.setIcon(QIcon(image))
                item.setData(Qt.UserRole, image)
            self.anomalies.addItem(item)
        self.details.setPlainText("\n".join(lines))

    @staticmethod
    def _anomaly_snapshot(evidence_dir, reference):
        if not evidence_dir or not reference or not re.fullmatch(r"flight_recorder/[0-9]{2}\.jpg", reference):
            return QPixmap()
        root = Path(evidence_dir).resolve()
        path = (root / reference).resolve()
        if path.parent != root / "flight_recorder":
            return QPixmap()
        reader = QImageReader(str(path))
        size = reader.size()
        if size.isValid() and max(size.width(), size.height()) <= MAX_SNAPSHOT_EDGE:
            return QPixmap.fromImage(reader.read())
        return QPixmap()

    def _show_anomaly_snapshot(self, item):
        image = item.data(Qt.UserRole)
        if image is None:
            return
        dialog = QDialog(self)
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.setWindowTitle(item.text())
        label = QLabel()
        label.setPixmap(image)
        QVBoxLayout(dialog).addWidget(label)
        dialog.show()

    def _copy_context(self):
        QApplication.clipboard().setText(json.dumps(self._context(self._selected()), ensure_ascii=False, indent=2))
        self.control_status.setText("失败排查上下文已复制")

    def _open_evidence(self):
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(self._selected()["evidence_dir"])):
            self.control_status.setText("无法打开证据目录")

    def _resume_rounds(self):
        try:
            if self.controller.safety_recovery_status()["quarantined"]:
                self.control_status.setText("安全隔离中，请先在本机处理安全恢复")
                return
            plan = read_resume_plan(self._selected()["run_id"])
        except (OSError, RuntimeError, ValueError) as exc:
            self.control_status.setText(f"不能续做 · {exc}")
            return
        if QMessageBox.question(
            self, "确认重新授权并续做",
            f"{plan['path']}\n已验证 {plan['verified']} / {plan['target']} 轮，在 {plan['stage']} 中断。"
            f"\n{plan['reason']}\n中断轮可能已经产生副作用，请先核对当前页面，确认可从该轮开头重新操作。"
            f"\n重新解析目标窗口并获取新画面，允许本次发送真实键鼠输入，续做剩余 {plan['remaining']} 轮？"
            "\n可随时人工接管或急停。",
            QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel,
        ) != QMessageBox.Yes:
            return
        self._command_pending = self.command_job.request(partial(
            self.controller.submit_saved_blueprint, project_path=plan["path"], approved_real_input=True,
            resumed_from_run_id=plan["run_id"],
        ))
        self._update_command_buttons()

    def _review(self):
        show_authored_skill_run_review(self.controller, self._selected()["run_id"], self)

    def _finished(self):
        self.poll.stop()
        self.resident_reader.close()
        self.archive_reader.close()
        self.command_job.close()
        self.recognition_repair.job.close()
