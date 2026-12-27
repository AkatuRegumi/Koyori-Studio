from __future__ import annotations

import json
from typing import Any, Callable, Mapping

from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QHeaderView, QLabel, QPlainTextEdit,
    QPushButton, QStyle, QTableWidget, QTableWidgetItem, QVBoxLayout,
)


class BodyProprioceptionDialog(QDialog):
    """Presentation only; the supplier is the same typed Resident read as Brain."""

    def __init__(self, supplier: Callable[[], Mapping[str, Any]], parent=None) -> None:
        super().__init__(parent)
        self._supplier = supplier
        self.setWindowTitle("Koyori 身体状态")
        self.resize(1180, 640)
        layout = QVBoxLayout(self)
        self.status = QLabel(self)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.table = QTableWidget(0, 9, self)
        self.table.setHorizontalHeaderLabels(["能力", "存在", "配置", "有效", "授权", "占用", "来源", "时效 / 代际", "原因"])
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(8, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.table)
        self.details = QPlainTextEdit(self)
        self.details.setReadOnly(True)
        self.details.setMaximumHeight(230)
        self.details.hide()
        layout.addWidget(self.details)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        self.refresh_button = QPushButton(self)
        self.refresh_button.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_BrowserReload))
        self.refresh_button.setToolTip("刷新身体状态")
        buttons.addButton(self.refresh_button, QDialogButtonBox.ButtonRole.ActionRole)
        self.raw_button = QPushButton("高级 / 原始事实", self)
        self.raw_button.setCheckable(True)
        buttons.addButton(self.raw_button, QDialogButtonBox.ButtonRole.ActionRole)
        buttons.rejected.connect(self.reject)
        self.refresh_button.clicked.connect(self.refresh)
        self.raw_button.toggled.connect(self.details.setVisible)
        layout.addWidget(buttons)
        self.refresh()

    def refresh(self) -> None:
        self.table.setRowCount(0)
        self.details.clear()
        try:
            payload = dict(self._supplier())
            labels = {"window_target": "绑定目标", "observation": "视觉 / 感知",
                      "output_transport": "输出方式", "input": "输入 / 释放",
                      "practice_permission": "练习许可", "device_health": "设备健康"}
            capabilities = payload["capabilities"]
            for key, row in capabilities.items():
                index = self.table.rowCount()
                self.table.insertRow(index)
                flags = ["是" if row.get(field) is True else "否" if row.get(field) is False else "未知"
                         for field in ("capability_exists", "configured", "currently_valid", "authorized", "occupied")]
                facts = dict(row.get("facts") or {})
                freshness = dict(row.get("freshness") or {})
                age = freshness.get("age_ms", facts.get("age_ms"))
                lineage = dict(row.get("generation") or {})
                generation = next((lineage[name] for name in (
                    "context", "window", "health", "revision", "run_id", "host_epoch"
                ) if lineage.get(name) not in (None, "")), None)
                timing = f"{age:.0f} ms" if isinstance(age, (int, float)) else "未知"
                timing += f" / {generation}" if generation is not None else " / 未知"
                values = [labels.get(key, key), *flags, row.get("source", ""), timing,
                          row.get("unavailable_reason", "")]
                for column, value in enumerate(values):
                    item = QTableWidgetItem(str(value))
                    item.setToolTip(str(value))
                    self.table.setItem(index, column, item)
            self.status.setText(f"Resident · {payload.get('host_state', '未知')} · epoch={payload.get('host_epoch') or '未知'}"
                                f" · {'同源快照' if payload.get('coherent') else '读取期间来源变化'}")
            self.details.setPlainText(json.dumps(payload, ensure_ascii=False, indent=2))
        except Exception as exc:
            self.table.setRowCount(0)
            self.status.setText(f"身体状态未知：{type(exc).__name__}: {exc}")
