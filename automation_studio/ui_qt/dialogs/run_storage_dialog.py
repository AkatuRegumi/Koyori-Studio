import os
import sqlite3
from typing import Callable

from PySide6.QtCore import QThread
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout,
    QLabel, QLineEdit, QMessageBox, QPushButton, QVBoxLayout,
)

from automation_studio.canonical_application_run_service import get_canonical_application_run_service
from automation_studio.run_reports import compress_existing_canonical_evidence
from automation_studio.run_storage_settings import (
    RUN_OUTPUT_DIR_ENV, RUNS_ROOT_ENV, RunStorageSettings, load_run_storage_settings,
    resolve_canonical_run_output_dir, resolve_runs_root, save_run_storage_settings,
)


class _StorageJob(QThread):
    def __init__(self, dialog, action, callback):
        super().__init__(dialog)
        self.action = action
        self.callback = callback
        self.result = {}
        self.error = ""

    def run(self):
        try:
            self.result = self.callback()
        except (OSError, RuntimeError, ValueError, sqlite3.Error) as exc:
            self.error = str(exc)


class RunStorageDialog(QDialog):
    def __init__(
        self, parent=None, *,
        on_saved: Callable[[], None] | None = None,
        is_running: Callable[[], bool] | None = None,
    ):
        super().__init__(parent)
        self._on_saved = on_saved if on_saved is not None else getattr(parent, "refresh_run_storage_settings", None)
        self._is_running = is_running if is_running is not None else getattr(parent, "_runtime_worker_is_running", None)
        self.setWindowTitle("运行日志存储与优化")
        settings = load_run_storage_settings()
        self._job = None
        self.root = QLineEdit(settings.runs_root)
        self.root.setPlaceholderText("默认使用仓库 runs 目录")
        browse = QPushButton("浏览…")
        browse.clicked.connect(self._browse)
        reset = QPushButton("恢复默认")
        reset.clicked.connect(self.root.clear)
        folder = QHBoxLayout()
        folder.addWidget(self.root, 1)
        folder.addWidget(browse)
        folder.addWidget(reset)
        self.effective = QLabel()
        self.effective.setWordWrap(True)
        self.compress = QCheckBox("新运行证据使用 gzip 无损压缩（.json.gz）")
        self.compress.setChecked(settings.compress_canonical_evidence)
        self.apply_button = QPushButton("保存设置")
        self.apply_button.clicked.connect(self._save)
        form = QFormLayout()
        form.addRow("运行日志根目录", folder)
        form.addRow("当前生效路径", self.effective)
        form.addRow(self.compress)
        form.addRow(self.apply_button)

        self.compress_history_button = QPushButton("压缩历史运行证据 (.json → .json.gz)…")
        self.compress_history_button.clicked.connect(self._compress_history)
        self.compact_button = QPushButton("回收运行日志库空闲空间 (SQLite)")
        self.compact_button.clicked.connect(self._compact_journal)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.close_buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        self.close_buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.compress_history_button)
        layout.addWidget(self.compact_button)
        layout.addWidget(self.status)
        layout.addWidget(self.close_buttons)
        self._show_effective()

    def _show_effective(self):
        root_override = f"（由 {RUNS_ROOT_ENV} 覆盖）" if os.environ.get(RUNS_ROOT_ENV) else ""
        output_override = f"（由 {RUN_OUTPUT_DIR_ENV} 覆盖）" if os.environ.get(RUN_OUTPUT_DIR_ENV) else ""
        self.effective.setText(f"{resolve_runs_root()}{root_override}\n"
                               f"主运行报告：{resolve_canonical_run_output_dir()}{output_override}")

    def _browse(self):
        folder = QFileDialog.getExistingDirectory(self, "选择运行日志目录", self.root.text() or str(resolve_runs_root()))
        if folder:
            self.root.setText(folder)

    def _save(self):
        try:
            save_run_storage_settings(RunStorageSettings(self.root.text().strip(), self.compress.isChecked()))
        except (OSError, ValueError) as exc:
            self.status.setText(str(exc))
            return
        if self._on_saved is not None:
            self._on_saved()
        self._show_effective()
        self.status.setText("已保存运行日志设置。")

    def _compress_history(self):
        directory = resolve_runs_root() / "latest" / "canonical_runs"
        if QMessageBox.question(self, "压缩历史运行证据",
                f"仅处理以下目录中的运行归档。逐份无损校验通过后，用 gzip 文件替换原 JSON。\n{directory}",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
            self._start("gzip", lambda: compress_existing_canonical_evidence(directory))

    def _compact_journal(self):
        if self._is_running is not None and self._is_running():
            self.status.setText("有活动运行，请在运行结束后回收日志库空间。")
            return
        if QMessageBox.question(self, "回收运行日志库空闲空间",
                "整理共享的 SQLite 运行日志库，保留运行记录，并为旧库启用增量回收。",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
            self._start("sqlite", self._compact_current_journal)

    def _compact_current_journal(self):
        service = get_canonical_application_run_service()
        try:
            return service.compact_task_journal()
        finally:
            # Outside a run host, keep the journal writer only for this job.
            if self._is_running is None:
                service.close_task_journal()

    def _start(self, action, callback):
        self._job = _StorageJob(self, action, callback)
        self._job.finished.connect(self._finished)
        self._set_busy(True)
        self.status.setText("正在处理运行日志…")
        self._job.start()

    def _set_busy(self, busy):
        for control in (self.apply_button, self.compress_history_button, self.compact_button, self.close_buttons):
            control.setEnabled(not busy)

    def reject(self):
        if self._job is None:
            super().reject()

    def _finished(self):
        job = self._job
        self._job = None
        self._set_busy(False)
        result = job.result
        if job.error:
            self.status.setText(f"整理失败 · {job.error}")
        elif job.action == "sqlite" and not result["ok"]:
            reason = result["error_code"]
            self.status.setText({
                "RESIDENT_RUN_JOURNAL_ACTIVE_RUN_PRESENT": "有活动运行，请在运行结束后回收日志库空间。",
                "RESIDENT_RUN_JOURNAL_SQLITE_REQUIRED": "当前 Workbench 没有可整理的 SQLite 日志库。",
                "APPLICATION_TASK_JOURNAL_BUSY": "日志库由另一个 Workbench 持有，请在对应窗口操作。",
            }.get(reason, reason))
        else:
            before = result["bytes_before"] / 1024**2
            after = result["bytes_after"] / 1024**2
            message = f"{before:.2f} MiB → {after:.2f} MiB，节省 {before - after:.2f} MiB"
            if job.action == "gzip":
                message += (f"。已压缩 {result['converted_count']}，跳过 {result['skipped_count']}，"
                            f"失败 {result['failed_count']}。")
            self.status.setText(message)
        job.deleteLater()
