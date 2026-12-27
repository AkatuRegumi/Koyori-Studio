from __future__ import annotations

"""Guided editor for the Phase 14C Self-Authoring Environment Seed contract.

The widget edits only the typed authoring contract.  It never resolves runtime
window identity, dispatches input, calls a model provider, or saves a file.
"""

from copy import deepcopy
import json
from typing import Any

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from automation_studio.self_authoring_ui_environment_seed import (
    SelfAuthoringUiEnvironmentSeedError,
    SelfAuthoringUiEnvironmentSeedRequest,
)


def _csv(values: Any) -> str:
    return ", ".join(str(item) for item in list(values or []) if str(item).strip())


def _csv_list(text: str) -> tuple[str, ...]:
    result: list[str] = []
    seen: set[str] = set()
    for raw in str(text or "").replace("\n", ",").split(","):
        token = raw.strip()
        if token and token not in seen:
            seen.add(token)
            result.append(token)
    return tuple(result)


def _json_text(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True)


def _parse_json(text: str, *, field_name: str, allow_empty_object: bool = False) -> Any:
    raw = str(text or "").strip()
    if not raw and allow_empty_object:
        return {}
    if not raw:
        raise SelfAuthoringUiEnvironmentSeedError(
            "SELF_AUTHORING_UI_ENVIRONMENT_JSON_EMPTY", field_name
        )
    try:
        return json.loads(raw)
    except Exception as exc:
        raise SelfAuthoringUiEnvironmentSeedError(
            "SELF_AUTHORING_UI_ENVIRONMENT_JSON_INVALID",
            f"{field_name}: {exc}",
        ) from exc


class SelfAuthoringEnvironmentSeedDialog(QDialog):
    def __init__(
        self,
        existing_contract: dict[str, Any] | None = None,
        *,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("配置 Self-Authoring Environment Seed")
        self.resize(760, 840)
        self._existing = deepcopy(existing_contract or {})

        action = self._existing.get("action_affordance", {})
        if not isinstance(action, dict):
            action = {}
        verification = self._existing.get("verification", {})
        if not isinstance(verification, dict):
            verification = {}

        root = QVBoxLayout(self)
        intro = QLabel(
            "这里只作者化 Environment Seed 契约与资源-only 边界。"
            "它不会创建 RuntimePlan、Runner、输入权限，也不会自动运行。"
        )
        intro.setWordWrap(True)
        root.addWidget(intro)

        form = QFormLayout()
        root.addLayout(form)

        self.contract_id = QLineEdit(str(self._existing.get("contract_id", "") or ""))
        self.composition_family = QLineEdit(
            str(self._existing.get("composition_family", "verified_atomic_side_effect") or "verified_atomic_side_effect")
        )
        self.composition_family.setReadOnly(True)
        self.allowed_intents = QLineEdit(_csv(self._existing.get("allowed_goal_intents", [])))
        self.allowed_side_effects = QLineEdit(
            _csv(self._existing.get("allowed_side_effect_policies", []))
        )
        form.addRow("Environment Contract ID", self.contract_id)
        form.addRow("Composition Family", self.composition_family)
        form.addRow("允许的 Goal Intent（逗号分隔）", self.allowed_intents)
        form.addRow("允许的 Side Effect（逗号分隔）", self.allowed_side_effects)

        action_title = QLabel("动作能力约束")
        action_title.setStyleSheet("font-weight: 600;")
        root.addWidget(action_title)
        action_form = QFormLayout()
        root.addLayout(action_form)
        self.action_tags = QLineEdit(_csv(action.get("required_tags", [])))
        bindings = action.get("goal_parameter_bindings", {})
        if not isinstance(bindings, dict):
            bindings = {}
        self.goal_param_name = QLineEdit(
            next(iter(bindings.keys()), "") if bindings else ""
        )
        self.goal_param_source = QLineEdit(
            str(next(iter(bindings.values()), "requested_state") or "requested_state")
        )
        self.goal_param_source.setReadOnly(True)
        literals = action.get("literal_params", {})
        self.literal_params = QPlainTextEdit(_json_text(literals if isinstance(literals, dict) else {}))
        self.literal_params.setMaximumHeight(120)
        action_form.addRow("Required Capability Tags", self.action_tags)
        action_form.addRow("Goal 参数名", self.goal_param_name)
        action_form.addRow("绑定来源", self.goal_param_source)
        action_form.addRow("Literal Params (JSON object)", self.literal_params)

        verification_title = QLabel("后验验证")
        verification_title.setStyleSheet("font-weight: 600;")
        root.addWidget(verification_title)
        verification_form = QFormLayout()
        root.addLayout(verification_form)
        self.scene_path = QLineEdit(str(verification.get("scene_path", "") or ""))
        self.operator = QComboBox()
        self.operator.addItems(["==", "!=", ">", ">=", "<", "<=", "truthy", "falsy"])
        current_operator = str(verification.get("operator", ">=") or ">=")
        index = self.operator.findText(current_operator)
        self.operator.setCurrentIndex(index if index >= 0 else 0)
        self.expected = QPlainTextEdit(_json_text(verification.get("expected")))
        self.expected.setMaximumHeight(100)
        self.require_fresh = QCheckBox()
        self.require_fresh.setChecked(bool(verification.get("require_fresh", True)))
        self.settle_seconds = QDoubleSpinBox()
        self.settle_seconds.setRange(0.0, 10.0)
        self.settle_seconds.setDecimals(3)
        self.settle_seconds.setSingleStep(0.05)
        self.settle_seconds.setValue(float(verification.get("settle_seconds", 0.25) or 0.0))
        verification_form.addRow("SceneState Path", self.scene_path)
        verification_form.addRow("Operator", self.operator)
        verification_form.addRow("Expected (JSON)", self.expected)
        verification_form.addRow("要求 Fresh SceneState", self.require_fresh)
        verification_form.addRow("Post-action Settle (s)", self.settle_seconds)

        terminal_form = QFormLayout()
        root.addLayout(terminal_form)
        self.success_message = QLineEdit(
            str(self._existing.get("success_message", "SELF_AUTHORED_GOAL_VERIFIED") or "SELF_AUTHORED_GOAL_VERIFIED")
        )
        self.failure_reason = QLineEdit(
            str(self._existing.get("failure_reason", "SELF_AUTHORED_POSTCONDITION_FAILED") or "SELF_AUTHORED_POSTCONDITION_FAILED")
        )
        terminal_form.addRow("Success Message", self.success_message)
        terminal_form.addRow("Failure Reason", self.failure_reason)

        help_label = QLabel(
            "提示：Goal 参数目前只允许绑定 sealed requested_state。"
            "动作能力通过 Capability Tags + ParamSpec + Supervised I/O Policy 唯一匹配；"
            "不要在这里保存 HWND/PID/固定坐标等运行时身份。"
        )
        help_label.setWordWrap(True)
        root.addWidget(help_label)

        self.issue_label = QLabel("")
        self.issue_label.setWordWrap(True)
        self.issue_label.setStyleSheet("color: #fca5a5;")
        root.addWidget(self.issue_label)

        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self._try_accept)
        self.buttons.rejected.connect(self.reject)
        root.addWidget(self.buttons)

    def request_value(self) -> SelfAuthoringUiEnvironmentSeedRequest:
        literal_params = _parse_json(
            self.literal_params.toPlainText(),
            field_name="action_literal_params",
            allow_empty_object=True,
        )
        if not isinstance(literal_params, dict):
            raise SelfAuthoringUiEnvironmentSeedError(
                "SELF_AUTHORING_UI_ENVIRONMENT_LITERAL_PARAMS_OBJECT_REQUIRED"
            )
        expected = _parse_json(
            self.expected.toPlainText(),
            field_name="verification_expected",
        )
        goal_param_name = self.goal_param_name.text().strip()
        bindings: tuple[tuple[str, str], ...] = (
            ((goal_param_name, "requested_state"),) if goal_param_name else ()
        )
        request = SelfAuthoringUiEnvironmentSeedRequest(
            contract_id=self.contract_id.text().strip(),
            composition_family=self.composition_family.text().strip(),
            allowed_goal_intents=_csv_list(self.allowed_intents.text()),
            allowed_side_effect_policies=_csv_list(self.allowed_side_effects.text()),
            action_required_tags=_csv_list(self.action_tags.text()),
            action_goal_parameter_bindings=bindings,
            action_literal_params=tuple(sorted(literal_params.items())),
            verification_scene_path=self.scene_path.text().strip(),
            verification_operator=self.operator.currentText().strip(),
            verification_expected=expected,
            verification_require_fresh=bool(self.require_fresh.isChecked()),
            verification_settle_seconds=float(self.settle_seconds.value()),
            success_message=self.success_message.text().strip(),
            failure_reason=self.failure_reason.text().strip(),
        )
        request.environment_contract()
        return request

    def _try_accept(self) -> None:
        try:
            self.request_value()
        except Exception as exc:
            self.issue_label.setText(f"无法应用：{type(exc).__name__}: {exc}")
            return
        self.issue_label.setText("")
        self.accept()


__all__ = ["SelfAuthoringEnvironmentSeedDialog"]
