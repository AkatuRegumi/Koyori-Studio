from __future__ import annotations

from copy import deepcopy
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from automation_studio.environment_goal_contract import REQUEST_SIDE_EFFECT_CLASSES
from automation_studio.natural_language_goal_adapter import (
    CONSTRAINED_GOAL_MODEL_CANDIDATE_SCHEMA,
    GOAL_ADAPTER_PROFILE_SCHEMA,
    validate_goal_adapter_profile_for_authoring,
)


def _csv(value: Any) -> str:
    return ", ".join(str(item) for item in (value or []) if str(item).strip())


def _csv_list(text: str) -> list[str]:
    values: list[str] = []
    seen: set[str] = set()
    for raw in str(text or "").replace("\n", ",").split(","):
        token = raw.strip()
        if token and token not in seen:
            seen.add(token)
            values.append(token)
    return values


def _set_combo(combo: QComboBox, value: str) -> None:
    index = combo.findText(str(value or ""))
    if index < 0 and value:
        combo.addItem(str(value))
        index = combo.findText(str(value))
    combo.setCurrentIndex(max(0, index))


class GoalPhraseMappingDialog(QDialog):
    """Structured deterministic phrase mapping editor.

    The dialog only authors typed request intent/target/constraints.  It never
    resolves a runtime window, HWND, coordinate or execution permission.
    """

    def __init__(self, mapping: dict[str, Any] | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("编辑批准短语映射")
        self.resize(700, 760)
        self._original = deepcopy(mapping or {})
        target = deepcopy(self._original.get("target", {}) if isinstance(self._original.get("target"), dict) else {})
        constraints = deepcopy(self._original.get("constraints", {}) if isinstance(self._original.get("constraints"), dict) else {})

        root = QVBoxLayout(self)
        form = QFormLayout()
        root.addLayout(form)

        self.mapping_id = QLineEdit(str(self._original.get("mapping_id", "") or ""))
        self.phrase = QLineEdit(str(self._original.get("phrase", "") or ""))
        self.locale = QComboBox(); self.locale.setEditable(True)
        self.locale.addItems(["zh-CN", "en-US", "ja-JP"]); _set_combo(self.locale, str(self._original.get("locale", "zh-CN") or "zh-CN"))
        self.intent = QLineEdit(str(self._original.get("intent", "") or ""))
        self.requested_state = QLineEdit(str(self._original.get("requested_state", "") or ""))
        form.addRow("Mapping ID", self.mapping_id)
        form.addRow("批准表达", self.phrase)
        form.addRow("语言", self.locale)
        form.addRow("Intent", self.intent)
        form.addRow("请求状态", self.requested_state)

        target_title = QLabel("目标描述符（只描述用户目标，不保存运行时 HWND/PID/坐标）")
        target_title.setWordWrap(True); target_title.setStyleSheet("font-weight: 600; color: #93c5fd;")
        root.addWidget(target_title)
        target_form = QFormLayout(); root.addLayout(target_form)
        self.target_kind = QComboBox(); self.target_kind.addItems(["window", "application", "resource"]); _set_combo(self.target_kind, str(target.get("kind", "window") or "window"))
        self.binding_key = QLineEdit(str(target.get("binding_key", "") or ""))
        self.resource_key = QLineEdit(str(target.get("resource_key", "") or ""))
        self.application_id = QLineEdit(str(target.get("application_id", "") or ""))
        self.process_name = QLineEdit(str(target.get("process_name", "") or ""))
        self.title_contains = QLineEdit(str(target.get("title_contains", "") or ""))
        self.expected_identity = QLineEdit(str(target.get("expected_identity", "") or ""))
        target_form.addRow("目标类型", self.target_kind)
        target_form.addRow("Binding Key", self.binding_key)
        target_form.addRow("Resource Key", self.resource_key)
        target_form.addRow("Application ID", self.application_id)
        target_form.addRow("进程名称", self.process_name)
        target_form.addRow("标题包含", self.title_contains)
        target_form.addRow("预期身份", self.expected_identity)

        self.side_effect = QComboBox(); self.side_effect.addItems(sorted(REQUEST_SIDE_EFFECT_CLASSES)); _set_combo(self.side_effect, str(self._original.get("side_effect_policy", "OBSERVE") or "OBSERVE"))
        self.preferred_strategies = QLineEdit(_csv(self._original.get("preferred_strategies", [])))
        form2 = QFormLayout(); root.addLayout(form2)
        form2.addRow("请求副作用类别", self.side_effect)
        form2.addRow("策略提示（逗号分隔）", self.preferred_strategies)

        constraints_title = QLabel("语义约束")
        constraints_title.setStyleSheet("font-weight: 600; color: #93c5fd;")
        root.addWidget(constraints_title)
        constraint_form = QFormLayout(); root.addLayout(constraint_form)
        self.operator_presence = QCheckBox(); self.operator_presence.setChecked(bool(constraints.get("operator_presence_required", False)))
        self.exact_application = QCheckBox(); self.exact_application.setChecked(bool(constraints.get("exact_application_allowlist_required", False)))
        self.no_shell = QCheckBox(); self.no_shell.setChecked(bool(constraints.get("no_arbitrary_shell", True)))
        self.environment_identity = QLineEdit(str(constraints.get("environment_identity", "") or ""))
        self.risk = QComboBox(); self.risk.addItems(["unspecified", "conservative", "balanced", "aggressive"]); _set_combo(self.risk, str(constraints.get("risk_preference", "unspecified") or "unspecified"))
        self.deadline_ms = QSpinBox(); self.deadline_ms.setRange(0, 2_147_483_647); self.deadline_ms.setValue(int(constraints.get("deadline_ms", 0) or 0))
        self.time_budget_ms = QSpinBox(); self.time_budget_ms.setRange(0, 2_147_483_647); self.time_budget_ms.setValue(int(constraints.get("time_budget_ms", 0) or 0))
        constraint_form.addRow("要求操作者在场", self.operator_presence)
        constraint_form.addRow("要求精确应用白名单", self.exact_application)
        constraint_form.addRow("禁止任意 Shell", self.no_shell)
        constraint_form.addRow("环境身份", self.environment_identity)
        constraint_form.addRow("风险偏好", self.risk)
        constraint_form.addRow("Deadline ms（0=未设置）", self.deadline_ms)
        constraint_form.addRow("时间预算 ms（0=未设置）", self.time_budget_ms)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept); buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def mapping_value(self) -> dict[str, Any]:
        result = deepcopy(self._original)
        result.update({
            "mapping_id": self.mapping_id.text().strip(),
            "phrase": self.phrase.text().strip(),
            "locale": self.locale.currentText().strip(),
            "intent": self.intent.text().strip(),
            "requested_state": self.requested_state.text().strip(),
            "target": {
                "schema": "target_descriptor_v0_1",
                "kind": self.target_kind.currentText().strip(),
                "binding_key": self.binding_key.text().strip(),
                "resource_key": self.resource_key.text().strip(),
                "application_id": self.application_id.text().strip(),
                "process_name": self.process_name.text().strip(),
                "title_contains": self.title_contains.text().strip(),
                "expected_identity": self.expected_identity.text().strip(),
                "metadata": deepcopy((self._original.get("target", {}) or {}).get("metadata", {})) if isinstance(self._original.get("target"), dict) else {},
            },
            "side_effect_policy": self.side_effect.currentText().strip(),
            "preferred_strategies": _csv_list(self.preferred_strategies.text()),
        })
        original_constraints = self._original.get("constraints", {})
        constraints = deepcopy(original_constraints if isinstance(original_constraints, dict) else {})
        for key in ("operator_presence_required", "exact_application_allowlist_required", "no_arbitrary_shell", "environment_identity", "risk_preference", "deadline_ms", "time_budget_ms"):
            constraints.pop(key, None)
        constraints["operator_presence_required"] = bool(self.operator_presence.isChecked())
        constraints["exact_application_allowlist_required"] = bool(self.exact_application.isChecked())
        constraints["no_arbitrary_shell"] = bool(self.no_shell.isChecked())
        if self.environment_identity.text().strip(): constraints["environment_identity"] = self.environment_identity.text().strip()
        if self.risk.currentText().strip() not in {"", "unspecified"}: constraints["risk_preference"] = self.risk.currentText().strip()
        if self.deadline_ms.value() > 0: constraints["deadline_ms"] = int(self.deadline_ms.value())
        if self.time_budget_ms.value() > 0: constraints["time_budget_ms"] = int(self.time_budget_ms.value())
        result["constraints"] = constraints
        return result


class GoalAdapterProfileEditor(QWidget):
    """Guided GoalAdapterProfile authoring with lossless unknown-key preservation."""

    def __init__(self, profile: dict[str, Any] | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._original = deepcopy(profile or {})
        root = QVBoxLayout(self); root.setContentsMargins(0, 0, 0, 0); root.setSpacing(8)
        form = QFormLayout(); root.addLayout(form)

        self.profile_id = QLineEdit(str(self._original.get("profile_id", "goal.adapter.default") or "goal.adapter.default"))
        self.mode = QComboBox(); self.mode.addItems(["deterministic_phrase_map", "schema_constrained_llm"]); _set_combo(self.mode, str(self._original.get("adapter_mode", "deterministic_phrase_map") or "deterministic_phrase_map"))
        self.allowed_locales = QLineEdit(_csv(self._original.get("allowed_locales", ["zh-CN", "en-US"])))
        self.intent_allowlist = QLineEdit(_csv(self._original.get("intent_allowlist", ["observe"])))
        self.target_kind_allowlist = QLineEdit(_csv(self._original.get("target_kind_allowlist", ["window"])))
        self.side_effects = QListWidget(); self.side_effects.setSelectionMode(QAbstractItemView.MultiSelection); self.side_effects.setMaximumHeight(130)
        selected_effects = set(str(item) for item in (self._original.get("side_effect_allowlist", ["OBSERVE"]) or []))
        for effect in sorted(REQUEST_SIDE_EFFECT_CLASSES):
            item = QListWidgetItem(effect); self.side_effects.addItem(item); item.setSelected(effect in selected_effects)
        self.minimum_confidence = QDoubleSpinBox(); self.minimum_confidence.setRange(0.0, 1.0); self.minimum_confidence.setDecimals(3); self.minimum_confidence.setSingleStep(0.05); self.minimum_confidence.setValue(float(self._original.get("minimum_confidence", 0.0) or 0.0))
        self.max_text_length = QSpinBox(); self.max_text_length.setRange(1, 4096); self.max_text_length.setValue(int(self._original.get("max_text_length", 256) or 256))
        form.addRow("配置 ID", self.profile_id)
        form.addRow("适配模式", self.mode)
        form.addRow("允许语言（逗号分隔）", self.allowed_locales)
        form.addRow("Intent 白名单", self.intent_allowlist)
        form.addRow("目标类型白名单", self.target_kind_allowlist)
        form.addRow("请求副作用白名单", self.side_effects)
        form.addRow("最低置信度", self.minimum_confidence)
        form.addRow("最大文本长度", self.max_text_length)

        llm_note = QLabel("schema_constrained_llm 仅作者化配置；Phase 11C 完成 bounded provider host 前，默认 Canonical 产品路径仍 fail-closed。")
        llm_note.setWordWrap(True); llm_note.setStyleSheet("color: #fbbf24;")
        root.addWidget(llm_note)
        llm_form = QFormLayout(); root.addLayout(llm_form)
        self.model_provider_id = QLineEdit(str(self._original.get("model_provider_id", "") or ""))
        self.model_id = QLineEdit(str(self._original.get("model_id", "") or ""))
        self.provider_timeout_ms = QSpinBox(); self.provider_timeout_ms.setRange(1, 120000); self.provider_timeout_ms.setValue(int(self._original.get("provider_timeout_ms", 5000) or 5000))
        self.strategy_allowlist = QLineEdit(_csv(self._original.get("preferred_strategy_allowlist", ["known_binding", "window_rebind"])))
        llm_form.addRow("Provider ID", self.model_provider_id)
        llm_form.addRow("Model ID", self.model_id)
        llm_form.addRow("Provider Timeout ms", self.provider_timeout_ms)
        llm_form.addRow("模型策略候选白名单", self.strategy_allowlist)

        title = QLabel("确定性批准短语映射")
        title.setStyleSheet("font-weight: 600; color: #93c5fd;"); root.addWidget(title)
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(["Mapping ID", "表达", "语言", "Intent", "目标类型", "目标摘要", "副作用"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows); self.table.setSelectionMode(QAbstractItemView.SingleSelection); self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setMinimumHeight(180)
        root.addWidget(self.table)
        row = QHBoxLayout(); root.addLayout(row)
        add_btn = QPushButton("新增映射"); edit_btn = QPushButton("编辑映射"); delete_btn = QPushButton("删除映射")
        add_btn.clicked.connect(self._add_mapping); edit_btn.clicked.connect(self._edit_mapping); delete_btn.clicked.connect(self._delete_mapping)
        row.addWidget(add_btn); row.addWidget(edit_btn); row.addWidget(delete_btn); row.addStretch(1)
        self.issue_label = QLabel(); self.issue_label.setWordWrap(True); self.issue_label.setStyleSheet("color: #fca5a5;"); root.addWidget(self.issue_label)
        self._mappings = [deepcopy(item) for item in (self._original.get("phrase_mappings", []) or []) if isinstance(item, dict)]
        self._refresh_table()

    def _target_summary(self, mapping: dict[str, Any]) -> str:
        target = mapping.get("target", {}) if isinstance(mapping.get("target"), dict) else {}
        for key in ("binding_key", "resource_key", "application_id", "process_name", "title_contains", "expected_identity"):
            if str(target.get(key, "") or "").strip(): return f"{key}={target.get(key)}"
        return "-"

    def _refresh_table(self) -> None:
        self.table.setRowCount(len(self._mappings))
        for row, mapping in enumerate(self._mappings):
            target = mapping.get("target", {}) if isinstance(mapping.get("target"), dict) else {}
            values = [mapping.get("mapping_id", ""), mapping.get("phrase", ""), mapping.get("locale", ""), mapping.get("intent", ""), target.get("kind", ""), self._target_summary(mapping), mapping.get("side_effect_policy", "")]
            for column, value in enumerate(values): self.table.setItem(row, column, QTableWidgetItem(str(value or "")))
        self.table.resizeColumnsToContents()

    def _add_mapping(self) -> None:
        dialog = GoalPhraseMappingDialog(parent=self)
        if dialog.exec() == QDialog.Accepted:
            self._mappings.append(dialog.mapping_value()); self._refresh_table(); self.table.selectRow(len(self._mappings)-1)

    def _edit_mapping(self) -> None:
        row = self.table.currentRow()
        if row < 0 or row >= len(self._mappings): return
        dialog = GoalPhraseMappingDialog(self._mappings[row], self)
        if dialog.exec() == QDialog.Accepted:
            self._mappings[row] = dialog.mapping_value(); self._refresh_table(); self.table.selectRow(row)

    def _delete_mapping(self) -> None:
        row = self.table.currentRow()
        if 0 <= row < len(self._mappings):
            del self._mappings[row]; self._refresh_table()

    def candidate_profile(self) -> tuple[dict[str, Any], list[str]]:
        profile = deepcopy(self._original)
        profile.update({
            "schema": GOAL_ADAPTER_PROFILE_SCHEMA,
            "profile_id": self.profile_id.text().strip(),
            "adapter_mode": self.mode.currentText().strip(),
            "model_provider_id": self.model_provider_id.text().strip(),
            "model_id": self.model_id.text().strip(),
            "response_schema_id": CONSTRAINED_GOAL_MODEL_CANDIDATE_SCHEMA,
            "provider_timeout_ms": int(self.provider_timeout_ms.value()),
            "max_candidate_count": 1,
            "require_schema_constrained_output": True,
            "allow_provider_fallback": False,
            "preferred_strategy_allowlist": _csv_list(self.strategy_allowlist.text()),
            "allowed_locales": _csv_list(self.allowed_locales.text()),
            "intent_allowlist": _csv_list(self.intent_allowlist.text()),
            "target_kind_allowlist": _csv_list(self.target_kind_allowlist.text()),
            "side_effect_allowlist": [item.text() for item in self.side_effects.selectedItems()],
            "minimum_confidence": float(self.minimum_confidence.value()),
            "max_text_length": int(self.max_text_length.value()),
            "require_exact_phrase_match": self.mode.currentText() == "deterministic_phrase_map",
            "phrase_mappings": deepcopy(self._mappings) if self.mode.currentText() == "deterministic_phrase_map" else [],
        })
        issues = validate_goal_adapter_profile_for_authoring(profile)
        self.issue_label.setText("\n".join(f"• {item}" for item in issues))
        return profile, issues


__all__ = ["GoalAdapterProfileEditor", "GoalPhraseMappingDialog"]
