from __future__ import annotations

from dataclasses import dataclass
import ctypes
from ctypes import wintypes
import json
from pathlib import Path
import sys
from typing import Any, Iterable, Mapping

from automation_studio.background_work_diagnostics import observe_background_work

from PySide6.QtCore import QAbstractNativeEventFilter, QObject, Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from automation_studio.services.process_integrity import probe_process_integrity
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QGridLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QVBoxLayout,
    QWidget,
)


GLOBAL_RUNTIME_HOTKEY_CONTRACT = "global_runtime_hotkeys_v0_1"
RUNTIME_HOTKEY_CONFIGURATION_SCHEMA = "runtime_hotkey_configuration_v0_1"
WINDOWS_REGISTER_HOTKEY_BACKEND = "windows_register_hotkey_v0_1"
QT_APPLICATION_SHORTCUT_FALLBACK = "qt_application_shortcut_fallback_v0_1"

WM_HOTKEY = 0x0312
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000


@dataclass(frozen=True)
class GlobalHotkeyBinding:
    action_id: str
    label: str
    sequence: str
    native_id: int
    native_modifiers: int
    native_virtual_key: int
    enabled: bool = True


DEFAULT_RUNTIME_HOTKEYS: tuple[GlobalHotkeyBinding, ...] = (
    GlobalHotkeyBinding(
        action_id="runtime.run",
        label="运行当前蓝图",
        sequence="Ctrl+Alt+F9",
        native_id=0xA901,
        native_modifiers=MOD_CONTROL | MOD_ALT,
        native_virtual_key=0x78,  # VK_F9
    ),
    GlobalHotkeyBinding(
        action_id="runtime.pause_resume",
        label="暂停 / 继续",
        sequence="Ctrl+Alt+F10",
        native_id=0xA902,
        native_modifiers=MOD_CONTROL | MOD_ALT,
        native_virtual_key=0x79,  # VK_F10
    ),
    GlobalHotkeyBinding(
        action_id="runtime.stop",
        label="停止当前 Worker",
        sequence="Ctrl+Alt+F11",
        native_id=0xA903,
        native_modifiers=MOD_CONTROL | MOD_ALT,
        native_virtual_key=0x7A,  # VK_F11
    ),
    GlobalHotkeyBinding(
        action_id="runtime.cancel",
        label="取消当前 Worker",
        sequence="Ctrl+Alt+Shift+F11",
        native_id=0xA904,
        native_modifiers=MOD_CONTROL | MOD_ALT | MOD_SHIFT,
        native_virtual_key=0x7A,  # VK_F11
    ),
    GlobalHotkeyBinding(
        action_id="runtime.monitor",
        label="显示运行监视器",
        sequence="Ctrl+Alt+F12",
        native_id=0xA905,
        native_modifiers=MOD_CONTROL | MOD_ALT,
        native_virtual_key=0x7B,  # VK_F12
    ),
)


@dataclass(frozen=True)
class RuntimeHotkeyBindingPreference:
    action_id: str
    enabled: bool
    sequence: str


@dataclass(frozen=True)
class RuntimeHotkeyConfiguration:
    prefer_system_wide: bool
    bindings: tuple[RuntimeHotkeyBindingPreference, ...]


def _portable_sequence(sequence: str) -> str:
    text = str(sequence or "").strip()
    if not text:
        return ""
    # Qt/Windows do not consistently preserve physical numpad identity when a
    # QKeySequenceEdit receives NumLock-on digit keys.  Our recorder emits an
    # explicit Num+ token; keep it intact as the durable product representation.
    if any(token.casefold() == "num" for token in text.split("+")):
        return text
    return QKeySequence(text).toString(QKeySequence.SequenceFormat.PortableText).strip()


def display_runtime_hotkey_sequence(sequence: str) -> str:
    """Human-facing label for one durable hotkey sequence.

    Num is an internal physical-key discriminator, not a second key the
    user must press. Render Num+2 as 小键盘 2 rather than 小键盘 + 2.
    """

    portable = _portable_sequence(sequence)
    tokens = [token.strip() for token in portable.split("+") if token.strip()]
    if not tokens:
        return ""

    displayed: list[str] = []
    index = 0
    while index < len(tokens):
        token = tokens[index]
        folded = token.casefold()
        if folded == "num" and index + 1 < len(tokens):
            displayed.append(f"小键盘 {tokens[index + 1]}")
            index += 2
            continue
        if folded == "meta":
            displayed.append("Win")
        else:
            displayed.append(token)
        index += 1
    return " + ".join(displayed)


def default_runtime_hotkey_configuration() -> RuntimeHotkeyConfiguration:
    return RuntimeHotkeyConfiguration(
        prefer_system_wide=True,
        bindings=tuple(
            RuntimeHotkeyBindingPreference(
                action_id=binding.action_id,
                enabled=True,
                sequence=binding.sequence,
            )
            for binding in DEFAULT_RUNTIME_HOTKEYS
        ),
    )


def runtime_hotkey_configuration_from_dict(payload: Mapping[str, Any] | None) -> RuntimeHotkeyConfiguration:
    defaults = default_runtime_hotkey_configuration()
    payload = payload if isinstance(payload, Mapping) else {}
    raw_bindings = payload.get("bindings", {})
    raw_by_action: dict[str, Mapping[str, Any]] = {}
    if isinstance(raw_bindings, Mapping):
        raw_by_action = {
            str(action_id): value
            for action_id, value in raw_bindings.items()
            if isinstance(value, Mapping)
        }
    elif isinstance(raw_bindings, list):
        for value in raw_bindings:
            if not isinstance(value, Mapping):
                continue
            action_id = str(value.get("action_id", "") or "")
            if action_id:
                raw_by_action[action_id] = value

    normalized: list[RuntimeHotkeyBindingPreference] = []
    for default in defaults.bindings:
        raw = raw_by_action.get(default.action_id, {})
        enabled = bool(raw.get("enabled", default.enabled))
        raw_sequence = raw.get("sequence", default.sequence)
        sequence = _portable_sequence(str(raw_sequence or ""))
        normalized.append(
            RuntimeHotkeyBindingPreference(
                action_id=default.action_id,
                enabled=enabled,
                sequence=sequence,
            )
        )
    return RuntimeHotkeyConfiguration(
        prefer_system_wide=bool(payload.get("prefer_system_wide", defaults.prefer_system_wide)),
        bindings=tuple(normalized),
    )


def runtime_hotkey_configuration_to_dict(configuration: RuntimeHotkeyConfiguration) -> dict[str, Any]:
    return {
        "schema_version": RUNTIME_HOTKEY_CONFIGURATION_SCHEMA,
        "prefer_system_wide": bool(configuration.prefer_system_wide),
        "bindings": {
            item.action_id: {
                "enabled": bool(item.enabled),
                "sequence": str(item.sequence or ""),
            }
            for item in configuration.bindings
        },
    }


class RuntimeHotkeyPreferenceStore:
    """Durable UI preference only; it owns no Runtime or input authority."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or (Path.cwd() / "config" / "runtime_hotkeys.json")

    def load(self) -> RuntimeHotkeyConfiguration:
        if not self.path.exists():
            return default_runtime_hotkey_configuration()
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(payload, Mapping):
                return runtime_hotkey_configuration_from_dict(payload)
        except Exception:
            pass
        return default_runtime_hotkey_configuration()

    def save(self, configuration: RuntimeHotkeyConfiguration) -> None:
        normalized = runtime_hotkey_configuration_from_dict(
            runtime_hotkey_configuration_to_dict(configuration)
        )
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(
                runtime_hotkey_configuration_to_dict(normalized),
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )


def _windows_native_hotkey(sequence: str) -> tuple[int, int] | None:
    """Translate one portable Qt key sequence into RegisterHotKey modifiers/VK."""

    portable = _portable_sequence(sequence)
    tokens = [token.strip() for token in portable.split("+") if token.strip()]
    lowered = [token.casefold() for token in tokens]
    if "num" in lowered:
        modifiers = 0
        for token in lowered:
            if token == "ctrl":
                modifiers |= MOD_CONTROL
            elif token == "alt":
                modifiers |= MOD_ALT
            elif token == "shift":
                modifiers |= MOD_SHIFT
            elif token in {"meta", "win"}:
                modifiers |= MOD_WIN
        key_tokens = [
            token
            for token in tokens
            if token.casefold() not in {"ctrl", "alt", "shift", "meta", "win", "num"}
        ]
        if len(key_tokens) != 1:
            return None
        label = key_tokens[0]
        if len(label) == 1 and label.isdigit():
            return modifiers, 0x60 + int(label)
        virtual_key = {
            "multiply": 0x6A,
            "add": 0x6B,
            "subtract": 0x6D,
            "decimal": 0x6E,
            "divide": 0x6F,
        }.get(label.casefold(), 0)
        if not virtual_key:
            return None
        return modifiers, virtual_key

    qsequence = QKeySequence(portable)
    if qsequence.isEmpty() or qsequence.count() != 1:
        return None
    combo = qsequence[0]
    key = int(combo.key())
    modifiers = combo.keyboardModifiers()
    native_modifiers = 0
    if modifiers & Qt.KeyboardModifier.ControlModifier:
        native_modifiers |= MOD_CONTROL
    if modifiers & Qt.KeyboardModifier.AltModifier:
        native_modifiers |= MOD_ALT
    if modifiers & Qt.KeyboardModifier.ShiftModifier:
        native_modifiers |= MOD_SHIFT
    if modifiers & Qt.KeyboardModifier.MetaModifier:
        native_modifiers |= MOD_WIN
    if (
        modifiers & Qt.KeyboardModifier.KeypadModifier
        or modifiers & Qt.KeyboardModifier.GroupSwitchModifier
    ):
        return None

    f1 = int(Qt.Key.Key_F1)
    f24 = int(Qt.Key.Key_F24)
    if f1 <= key <= f24:
        virtual_key = 0x70 + (key - f1)
    elif 0x30 <= key <= 0x39 or 0x41 <= key <= 0x5A:
        # Windows VK_0..9 / VK_A..Z share their ASCII code points.
        virtual_key = key
    else:
        virtual_key = {
            int(Qt.Key.Key_Backspace): 0x08,
            int(Qt.Key.Key_Tab): 0x09,
            int(Qt.Key.Key_Return): 0x0D,
            int(Qt.Key.Key_Enter): 0x0D,
            int(Qt.Key.Key_Escape): 0x1B,
            int(Qt.Key.Key_Space): 0x20,
            int(Qt.Key.Key_PageUp): 0x21,
            int(Qt.Key.Key_PageDown): 0x22,
            int(Qt.Key.Key_End): 0x23,
            int(Qt.Key.Key_Home): 0x24,
            int(Qt.Key.Key_Left): 0x25,
            int(Qt.Key.Key_Up): 0x26,
            int(Qt.Key.Key_Right): 0x27,
            int(Qt.Key.Key_Down): 0x28,
            int(Qt.Key.Key_Insert): 0x2D,
            int(Qt.Key.Key_Delete): 0x2E,
        }.get(key, 0)
    if not virtual_key:
        return None
    return native_modifiers, int(virtual_key)


def _qt_enum_int(value: Any) -> int:
    """Return a stable integer value for PySide enum/flag objects across versions."""

    return int(getattr(value, "value", value))


def _qt_key_sequence(sequence: str) -> QKeySequence:
    portable = _portable_sequence(sequence)
    tokens = [token.strip() for token in portable.split("+") if token.strip()]
    lowered = [token.casefold() for token in tokens]
    if "num" not in lowered:
        return QKeySequence(portable)

    modifiers = _qt_enum_int(Qt.KeyboardModifier.KeypadModifier)
    for token in lowered:
        if token == "ctrl":
            modifiers |= _qt_enum_int(Qt.KeyboardModifier.ControlModifier)
        elif token == "alt":
            modifiers |= _qt_enum_int(Qt.KeyboardModifier.AltModifier)
        elif token == "shift":
            modifiers |= _qt_enum_int(Qt.KeyboardModifier.ShiftModifier)
        elif token in {"meta", "win"}:
            modifiers |= _qt_enum_int(Qt.KeyboardModifier.MetaModifier)

    key_tokens = [
        token
        for token in tokens
        if token.casefold() not in {"ctrl", "alt", "shift", "meta", "win", "num"}
    ]
    if len(key_tokens) != 1:
        return QKeySequence()
    label = key_tokens[0]
    if len(label) == 1 and label.isdigit():
        key = _qt_enum_int(Qt.Key.Key_0) + int(label)
    else:
        key = {
            "multiply": _qt_enum_int(Qt.Key.Key_Asterisk),
            "add": _qt_enum_int(Qt.Key.Key_Plus),
            "subtract": _qt_enum_int(Qt.Key.Key_Minus),
            "decimal": _qt_enum_int(Qt.Key.Key_Period),
            "divide": _qt_enum_int(Qt.Key.Key_Slash),
        }.get(label.casefold(), 0)
    if not key:
        return QKeySequence()
    return QKeySequence(int(modifiers) | int(key))


def validate_runtime_hotkey_configuration(configuration: RuntimeHotkeyConfiguration) -> list[str]:
    problems: list[str] = []
    seen: dict[str, str] = {}
    labels = {binding.action_id: binding.label for binding in DEFAULT_RUNTIME_HOTKEYS}
    for item in configuration.bindings:
        if not item.enabled:
            continue
        sequence = _portable_sequence(item.sequence)
        label = labels.get(item.action_id, item.action_id)
        if not sequence:
            problems.append(f"{label}：启用时必须设置快捷键。")
            continue
        key = sequence.casefold()
        previous = seen.get(key)
        if previous:
            problems.append(
                f"快捷键冲突：{sequence} 同时分配给 {previous} 与 {label}。"
            )
        else:
            seen[key] = label
    return problems


def runtime_hotkey_bindings_from_configuration(
    configuration: RuntimeHotkeyConfiguration,
) -> tuple[GlobalHotkeyBinding, ...]:
    preferences = {item.action_id: item for item in configuration.bindings}
    effective: list[GlobalHotkeyBinding] = []
    for default in DEFAULT_RUNTIME_HOTKEYS:
        preference = preferences.get(
            default.action_id,
            RuntimeHotkeyBindingPreference(default.action_id, True, default.sequence),
        )
        sequence = _portable_sequence(preference.sequence)
        native = _windows_native_hotkey(sequence) if preference.enabled else None
        effective.append(
            GlobalHotkeyBinding(
                action_id=default.action_id,
                label=default.label,
                sequence=sequence,
                native_id=default.native_id,
                native_modifiers=(native[0] if native is not None else 0),
                native_virtual_key=(native[1] if native is not None else 0),
                enabled=bool(preference.enabled and sequence),
            )
        )
    return tuple(effective)


_NUMPAD_VK_LABELS: dict[int, str] = {
    **{0x60 + index: str(index) for index in range(10)},
    0x6A: "Multiply",
    0x6B: "Add",
    0x6D: "Subtract",
    0x6E: "Decimal",
    0x6F: "Divide",
}


def _modifier_prefix(modifiers: Qt.KeyboardModifiers) -> list[str]:
    parts: list[str] = []
    if modifiers & Qt.KeyboardModifier.ControlModifier:
        parts.append("Ctrl")
    if modifiers & Qt.KeyboardModifier.AltModifier:
        parts.append("Alt")
    if modifiers & Qt.KeyboardModifier.ShiftModifier:
        parts.append("Shift")
    if modifiers & Qt.KeyboardModifier.MetaModifier:
        parts.append("Meta")
    return parts


def _hotkey_sequence_from_key_data(
    *,
    key: int,
    modifiers: Qt.KeyboardModifiers,
    native_virtual_key: int = 0,
) -> str:
    """Build one recorded shortcut while preserving physical numpad identity."""

    modifier_only_keys = {
        int(Qt.Key.Key_Control),
        int(Qt.Key.Key_Alt),
        int(Qt.Key.Key_Shift),
        int(Qt.Key.Key_Meta),
    }
    if int(key) in modifier_only_keys:
        return ""

    parts = _modifier_prefix(modifiers)
    native_virtual_key = int(native_virtual_key or 0)
    numpad_label = _NUMPAD_VK_LABELS.get(native_virtual_key)
    keypad_modifier = bool(modifiers & Qt.KeyboardModifier.KeypadModifier)
    if numpad_label is None and keypad_modifier:
        if _qt_enum_int(Qt.Key.Key_0) <= int(key) <= int(Qt.Key.Key_9):
            numpad_label = chr(ord("0") + (int(key) - _qt_enum_int(Qt.Key.Key_0)))
        elif int(key) == _qt_enum_int(Qt.Key.Key_Period):
            numpad_label = "Decimal"
        elif int(key) == _qt_enum_int(Qt.Key.Key_Plus):
            numpad_label = "Add"
        elif int(key) == _qt_enum_int(Qt.Key.Key_Minus):
            numpad_label = "Subtract"
        elif int(key) == _qt_enum_int(Qt.Key.Key_Asterisk):
            numpad_label = "Multiply"
        elif int(key) == _qt_enum_int(Qt.Key.Key_Slash):
            numpad_label = "Divide"

    if numpad_label is not None:
        parts.append("Num")
        parts.append(numpad_label)
        return "+".join(parts)

    key_label = QKeySequence(int(key)).toString(
        QKeySequence.SequenceFormat.PortableText
    ).strip()
    if not key_label:
        return ""
    parts.append(key_label)
    return "+".join(parts)


class RuntimeHotkeySequenceRecorder(QLineEdit):
    """Single-key recorder that keeps numpad keys distinct from main-row digits."""

    def __init__(self, sequence: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._canonical_sequence = ""
        self.setReadOnly(True)
        self.setClearButtonEnabled(True)
        self.setPlaceholderText("点击后直接按下要录制的按键")
        self.setToolTip(
            "这是按键录制器：点击输入框后直接按目标按键；主键盘数字与小键盘数字会分别记录。"
        )
        self.textChanged.connect(self._on_display_text_changed)
        self.set_sequence(sequence)

    def _on_display_text_changed(self, text: str) -> None:
        if not str(text or ""):
            self._canonical_sequence = ""

    def set_sequence(self, sequence: str) -> None:
        self._canonical_sequence = _portable_sequence(sequence)
        self.setText(display_runtime_hotkey_sequence(self._canonical_sequence))

    def sequence(self) -> str:
        if not str(self.text() or ""):
            return ""
        return str(self._canonical_sequence or "")

    def keyPressEvent(self, event) -> None:  # noqa: N802
        sequence = _hotkey_sequence_from_key_data(
            key=int(event.key()),
            modifiers=event.modifiers(),
            native_virtual_key=int(event.nativeVirtualKey() or 0),
        )
        if sequence:
            self.set_sequence(sequence)
            event.accept()
            return
        event.accept()


class RuntimeHotkeySettingsDialog(QDialog):
    """Small product UI for remapping or disabling runtime command hotkeys."""

    def __init__(
        self,
        configuration: RuntimeHotkeyConfiguration,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("运行热键设置")
        self.setModal(True)
        self.resize(560, 360)
        self._enabled_edits: dict[str, QCheckBox] = {}
        self._sequence_edits: dict[str, RuntimeHotkeySequenceRecorder] = {}

        root = QVBoxLayout(self)
        explanation = QLabel(
            "可单独关闭或重绑每个运行命令。关闭“系统全局”后，快捷键只在 Automation Studio 内生效，"
            "不会在游戏获得焦点时抢占按键。"
        )
        explanation.setWordWrap(True)
        root.addWidget(explanation)

        self.system_wide_toggle = QCheckBox("启用 Windows 系统全局热键（游戏聚焦时也响应）")
        self.system_wide_toggle.setChecked(bool(configuration.prefer_system_wide))
        root.addWidget(self.system_wide_toggle)

        grid = QGridLayout()
        grid.addWidget(QLabel("启用"), 0, 0)
        grid.addWidget(QLabel("命令"), 0, 1)
        grid.addWidget(QLabel("快捷键"), 0, 2)
        preferences = {item.action_id: item for item in configuration.bindings}
        for row, binding in enumerate(DEFAULT_RUNTIME_HOTKEYS, start=1):
            preference = preferences.get(
                binding.action_id,
                RuntimeHotkeyBindingPreference(binding.action_id, True, binding.sequence),
            )
            enabled = QCheckBox()
            enabled.setChecked(bool(preference.enabled))
            sequence = RuntimeHotkeySequenceRecorder(preference.sequence)
            sequence.setEnabled(enabled.isChecked())
            enabled.toggled.connect(sequence.setEnabled)
            grid.addWidget(enabled, row, 0)
            grid.addWidget(QLabel(binding.label), row, 1)
            grid.addWidget(sequence, row, 2)
            self._enabled_edits[binding.action_id] = enabled
            self._sequence_edits[binding.action_id] = sequence
        root.addLayout(grid)

        hint = QLabel(
            "提示：若某个自定义按键无法映射到 Windows RegisterHotKey，它会明确降级为应用内快捷键，"
            "不会偷偷换成其他全局按键。"
        )
        hint.setWordWrap(True)
        root.addWidget(hint)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save
            | QDialogButtonBox.StandardButton.Cancel
            | QDialogButtonBox.StandardButton.RestoreDefaults
        )
        buttons.accepted.connect(self._accept_validated)
        buttons.rejected.connect(self.reject)
        restore = buttons.button(QDialogButtonBox.StandardButton.RestoreDefaults)
        if restore is not None:
            restore.setText("恢复默认")
            restore.clicked.connect(self._restore_defaults)
        root.addWidget(buttons)

    def _configuration_from_controls(self) -> RuntimeHotkeyConfiguration:
        return RuntimeHotkeyConfiguration(
            prefer_system_wide=self.system_wide_toggle.isChecked(),
            bindings=tuple(
                RuntimeHotkeyBindingPreference(
                    action_id=binding.action_id,
                    enabled=self._enabled_edits[binding.action_id].isChecked(),
                    sequence=self._sequence_edits[binding.action_id].sequence(),
                )
                for binding in DEFAULT_RUNTIME_HOTKEYS
            ),
        )

    def result_configuration(self) -> RuntimeHotkeyConfiguration:
        return self._configuration_from_controls()

    def _accept_validated(self) -> None:
        problems = validate_runtime_hotkey_configuration(self._configuration_from_controls())
        if problems:
            QMessageBox.warning(self, "运行热键设置无效", "\n".join(problems))
            return
        self.accept()

    def _restore_defaults(self) -> None:
        defaults = default_runtime_hotkey_configuration()
        self.system_wide_toggle.setChecked(defaults.prefer_system_wide)
        for item in defaults.bindings:
            self._enabled_edits[item.action_id].setChecked(item.enabled)
            self._sequence_edits[item.action_id].set_sequence(item.sequence)


class _WindowsHotkeyEventFilter(QAbstractNativeEventFilter):
    def __init__(self, owner: "GlobalRuntimeHotkeyManager") -> None:
        super().__init__()
        self.owner = owner

    def nativeEventFilter(self, event_type, message):  # noqa: N802
        if not self.owner.system_wide_enabled:
            return False, 0
        event_name = bytes(event_type).decode("ascii", "ignore") if isinstance(event_type, (bytes, bytearray)) else str(event_type)
        if "windows" not in event_name.lower() and "generic_MSG" not in event_name:
            return False, 0
        try:
            address = int(message)
            msg = wintypes.MSG.from_address(address)
        except Exception:
            return False, 0
        if int(msg.message) != WM_HOTKEY:
            return False, 0
        native_id = int(msg.wParam)
        action_id = self.owner.action_for_native_id(native_id)
        if not action_id:
            return False, 0
        binding = next((b for b in self.owner.bindings if b.native_id == native_id), None)
        if binding is None or ((int(msg.lParam) >> 16) & 0xFFFF) != binding.native_virtual_key or (
                int(msg.lParam) & 0xF) != (binding.native_modifiers & 0xF):
            return False, 0  # Queued WM_HOTKEY from a previous key mapping.
        self.owner._emit_triggered(action_id, source="system_wide")
        return True, 0


def runtime_hotkey_binding_status(row: Mapping[str, Any]) -> str:
    """Shared UI wording from actual registration facts, never requested scope."""
    scope = ("关闭" if not row.get("enabled", True) else "未注册" if not row.get("registered", True)
             else "系统" if row.get("system_wide") else "应用")
    text = f"{display_runtime_hotkey_sequence(str(row.get('sequence', ''))) or '-'} · {row.get('label', row.get('action_id', '-'))} [{scope}]"
    if row.get("error"):
        text += " · " + str(row["error"])
    return text


def runtime_hotkey_start_safety(snapshot: Mapping[str, Any]) -> dict[str, Any]:
    rows = {r.get("action_id"): r for r in snapshot.get("bindings", []) if isinstance(r, Mapping)}
    required = bool(snapshot.get("prefer_system_wide") and rows.get("runtime.run", {}).get("enabled"))
    missing = [action for action in ("runtime.stop", "runtime.cancel")
               if not (rows.get(action, {}).get("registered") and rows[action].get("system_wide"))]
    run_registered = bool(rows.get("runtime.run", {}).get("registered") and rows["runtime.run"].get("system_wide"))
    ready = run_registered and not missing and not snapshot.get("registration_in_progress") and not snapshot.get("release_errors")
    labels = {"runtime.stop":"停止", "runtime.cancel":"取消"}
    detail = "、".join(labels[a] for a in missing)
    reason = (f"全局热键真实运行已阻止：{detail}缺少系统级注册。" if missing else
              "全局热键真实运行已阻止：运行热键没有有效系统级注册。" if not run_registered else
              "全局热键真实运行已阻止：热键注册正在变更或旧注册未能释放。")
    return {"required":required, "ready":ready, "missing_actions":missing,
            "reason":"" if ready or not required else reason}


class GlobalRuntimeHotkeyManager(QObject):
    """Register runtime controls globally on Windows with a Qt fallback.

    The manager owns only UI command routing. It never calls Runner, RuntimePlan,
    input backends or Watcher services directly. On Windows it prefers Win32
    RegisterHotKey with MOD_NOREPEAT; failed or unsupported registrations fall
    back to Qt.ApplicationShortcut. Disabled bindings create no shortcut at all.
    """

    triggered = Signal(str)
    status_changed = Signal(dict)

    def __init__(
        self,
        application: QApplication,
        shortcut_parent: QWidget,
        *,
        bindings: Iterable[GlobalHotkeyBinding] = DEFAULT_RUNTIME_HOTKEYS,
        prefer_system_wide: bool = True,
    ) -> None:
        super().__init__(shortcut_parent)
        self.application = application
        self.shortcut_parent = shortcut_parent
        self.bindings = tuple(bindings)
        self.prefer_system_wide = bool(prefer_system_wide)
        self.system_wide_enabled = False
        self._registered_native_ids: set[int] = set()
        self._native_action_by_id = {binding.native_id: binding.action_id for binding in self.bindings}
        self._qt_shortcuts: list[QShortcut] = []
        self._registration_rows: list[dict[str, Any]] = []
        self._native_filter: _WindowsHotkeyEventFilter | None = None
        self._last_trigger: dict[str, Any] = {}
        self._user32 = None
        self._registration_in_progress = False
        self._registration_epoch = 0
        self._release_errors: list[dict[str, Any]] = []

    def _windows_api(self):
        if self._user32 is None:
            api = ctypes.WinDLL("user32", use_last_error=True)
            api.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
            api.RegisterHotKey.restype = wintypes.BOOL
            api.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
            api.UnregisterHotKey.restype = wintypes.BOOL
            self._user32 = api
        return self._user32

    @observe_background_work("qt.global_hotkeys.register", counter="registration_calls")
    def register(self) -> dict[str, Any]:
        self._registration_in_progress = True
        try:
            self._register()
        finally:
            self._registration_in_progress = False
            self.status_changed.emit(self.status_snapshot())
        return self.status_snapshot()

    def _register(self) -> dict[str, Any]:
        if not self.unregister():
            return self.status_snapshot()
        self._native_action_by_id = {b.native_id:b.action_id for b in self.bindings}
        native_available = bool(self.prefer_system_wide and sys.platform == "win32")
        if native_available:
            self._native_filter = _WindowsHotkeyEventFilter(self)
            self.application.installNativeEventFilter(self._native_filter)

        for binding in self.bindings:
            row = {
                "action_id": binding.action_id,
                "label": binding.label,
                "sequence": binding.sequence,
                "backend": "",
                "registered": False,
                "system_wide": False,
                "enabled": bool(binding.enabled),
                "error": "",
                "error_code": "",
                "native_attempted": False,
                "native_registered": False,
                "win32_error_code": None,
            }
            if not binding.enabled:
                row["backend"] = "disabled"
                self._registration_rows.append(row)
                continue

            native_supported = bool(binding.native_virtual_key)
            outcome = self._register_windows_binding(binding) if native_available and native_supported else {
                "native_attempted":False, "native_registered":False, "win32_error_code":None,
                "error_code":"NATIVE_SEQUENCE_UNSUPPORTED" if native_available else "NATIVE_PLATFORM_UNAVAILABLE"}
            row.update(outcome)
            if outcome["native_registered"]:
                row.update(
                    backend=WINDOWS_REGISTER_HOTKEY_BACKEND,
                    registered=True,
                    system_wide=True,
                )
            else:
                if self.prefer_system_wide:
                    labels = {"HOTKEY_ALREADY_REGISTERED":"组合键已被占用", "INVALID_HOTKEY":"无效热键或参数",
                        "ACCESS_DENIED":"系统拒绝访问", "WIN32_REGISTRATION_FAILED":"系统注册失败",
                        "WIN32_API_UNAVAILABLE":"Win32 注册接口调用失败", "NATIVE_SEQUENCE_UNSUPPORTED":"组合键不能映射为系统热键",
                        "NATIVE_PLATFORM_UNAVAILABLE":"当前平台不支持系统热键"}
                    row["error"] = labels.get(row["error_code"], "系统注册失败")
                    if row["win32_error_code"] is not None:
                        row["error"] += f"（Win32 {row['win32_error_code']}）"
                else:
                    row["error_code"] = ""  # Explicit application mode is not a native failure.
                fallback = self._register_qt_fallback(binding)
                row.update(
                    backend=QT_APPLICATION_SHORTCUT_FALLBACK if fallback else "unregistered",
                    registered=fallback,
                    system_wide=False,
                )
                if not fallback:
                    row["error"] = (row["error"] + "；" if row["error"] else "") + "应用快捷键无效或注册失败"
                    row["error_code"] = row["error_code"] or "QT_SHORTCUT_INVALID"
            self._registration_rows.append(row)

        self.system_wide_enabled = bool(self._registered_native_ids)
        self._registration_in_progress = False
        snapshot = self.status_snapshot()
        self.status_changed.emit(snapshot)
        return snapshot

    def unregister(self) -> bool:
        self._release_errors = []
        if sys.platform == "win32" and self._registered_native_ids:
            for native_id in tuple(self._registered_native_ids):
                try:
                    api = self._windows_api()
                    ctypes.set_last_error(0)
                    ok = bool(api.UnregisterHotKey(None, int(native_id)))
                    code = ctypes.get_last_error() if not ok else 0
                except Exception:
                    ok, code = False, None
                if ok or code == 1419:  # ERROR_HOTKEY_NOT_REGISTERED: already gone.
                    self._registered_native_ids.discard(native_id)
                else:
                    self._release_errors.append({"native_id":native_id,"action_id":self._native_action_by_id.get(native_id,""),
                                                 "win32_error_code":code})
            if self._registered_native_ids:
                # Keep the filter and application Stop/Cancel paths alive. Never
                # replace mappings whose old native ownership could not be released.
                for row in self._registration_rows:
                    if row.get("system_wide"):
                        b = next((b for b in self.bindings if b.action_id == row["action_id"]), None)
                        if b and b.native_id not in self._registered_native_ids:
                            restored = self._register_windows_binding(b)
                            row.update(restored)
                            if not restored["native_registered"]:
                                fallback = self._register_qt_fallback(b)
                                row.update(registered=fallback,system_wide=False,
                                    backend=QT_APPLICATION_SHORTCUT_FALLBACK if fallback else "unregistered",
                                    error=f"恢复旧系统注册失败（Win32 {restored['win32_error_code']}）；请检查实际作用域")
                self.system_wide_enabled = True
                self.status_changed.emit(self.status_snapshot())
                return False
        self._registered_native_ids.clear()
        self.system_wide_enabled = False
        for shortcut in self._qt_shortcuts:
            shortcut.setEnabled(False)
            shortcut.deleteLater()
        self._qt_shortcuts.clear()
        if self._native_filter is not None:
            try:
                self.application.removeNativeEventFilter(self._native_filter)
            except Exception:
                pass
            self._native_filter = None
        self._registration_rows.clear()
        self._registration_epoch += 1
        self.status_changed.emit(self.status_snapshot())
        return True

    def reconfigure(self, *, bindings: Iterable[GlobalHotkeyBinding], prefer_system_wide: bool) -> dict[str, Any]:
        if not self.unregister():
            return {**self.status_snapshot(), "configuration_applied":False}
        self.bindings = tuple(bindings)
        self.prefer_system_wide = bool(prefer_system_wide)
        return {**self.register(), "configuration_applied":True}

    def action_for_native_id(self, native_id: int) -> str:
        if int(native_id) not in self._registered_native_ids:
            return ""
        return str(self._native_action_by_id.get(int(native_id), "") or "")

    def _register_windows_binding(self, binding: GlobalHotkeyBinding) -> dict[str, Any]:
        outcome = {"native_attempted":False,"native_registered":False,"win32_error_code":None,"error_code":""}
        try:
            user32 = self._windows_api()
            ctypes.set_last_error(0)
            outcome["native_attempted"] = True
            ok = bool(user32.RegisterHotKey(
                    None,
                    int(binding.native_id),
                    int(binding.native_modifiers | MOD_NOREPEAT),
                    int(binding.native_virtual_key),
                ))
            code = ctypes.get_last_error() if not ok else 0  # Capture before any other API call.
        except Exception as exc:
            code = getattr(exc,"winerror",None)
            return {**outcome,"win32_error_code":code if type(code) is int else None,"error_code":"WIN32_API_UNAVAILABLE"}
        if ok:
            self._registered_native_ids.add(int(binding.native_id))
        return {**outcome,"native_registered":ok,"win32_error_code":code,
                "error_code":"" if ok else {1409:"HOTKEY_ALREADY_REGISTERED",1422:"INVALID_HOTKEY",
                    87:"INVALID_HOTKEY",5:"ACCESS_DENIED"}.get(code,"WIN32_REGISTRATION_FAILED")}

    def _register_qt_fallback(self, binding: GlobalHotkeyBinding) -> bool:
        sequence = _qt_key_sequence(binding.sequence)
        if sequence.isEmpty() or any(int(sequence[i].key()) == int(Qt.Key.Key_unknown) for i in range(sequence.count())):
            return False
        try:
            shortcut = QShortcut(sequence, self.shortcut_parent)
            shortcut.setContext(Qt.ShortcutContext.ApplicationShortcut)
            epoch = self._registration_epoch
            shortcut.activated.connect(lambda action_id=binding.action_id:
                self._emit_triggered(action_id, source="application") if epoch == self._registration_epoch else None)
        except Exception:
            return False
        self._qt_shortcuts.append(shortcut)
        return True

    @observe_background_work("qt.global_hotkeys.trigger", counter="control_requests")
    def _emit_triggered(self, action_id: str, *, source: str) -> None:
        self._last_trigger = {"action_id": str(action_id), "source": str(source)}
        self.triggered.emit(str(action_id))

    def status_snapshot(self) -> dict[str, Any]:
        system_count = sum(1 for row in self._registration_rows if row.get("system_wide"))
        fallback_count = sum(
            1 for row in self._registration_rows if row.get("backend") == QT_APPLICATION_SHORTCUT_FALLBACK
        )
        disabled_count = sum(1 for row in self._registration_rows if row.get("backend") == "disabled")
        snapshot = {
            "schema_version": "global_runtime_hotkey_status_v0_2",
            "contract": GLOBAL_RUNTIME_HOTKEY_CONTRACT,
            "active": bool(system_count or fallback_count),
            "platform": sys.platform,
            "host_process_integrity": probe_process_integrity(),
            "prefer_system_wide": bool(self.prefer_system_wide),
            "system_wide_enabled": bool(system_count),
            "system_wide_count": system_count,
            "application_fallback_count": fallback_count,
            "disabled_count": disabled_count,
            "bindings": [dict(row) for row in self._registration_rows],
            "last_trigger": dict(self._last_trigger),
            "registration_in_progress":self._registration_in_progress,
            "release_errors":[dict(r) for r in self._release_errors],
            "runtime_semantics_changed": False,
            "global_watcher_scheduler_enabled": False,
        }
        snapshot["system_run_safety"] = runtime_hotkey_start_safety(snapshot)
        return snapshot

    def close(self) -> None:
        self.unregister()


__all__ = [
    "DEFAULT_RUNTIME_HOTKEYS",
    "GLOBAL_RUNTIME_HOTKEY_CONTRACT",
    "GlobalHotkeyBinding",
    "GlobalRuntimeHotkeyManager",
    "QT_APPLICATION_SHORTCUT_FALLBACK",
    "RUNTIME_HOTKEY_CONFIGURATION_SCHEMA",
    "RuntimeHotkeyBindingPreference",
    "RuntimeHotkeyConfiguration",
    "RuntimeHotkeyPreferenceStore",
    "RuntimeHotkeySequenceRecorder",
    "RuntimeHotkeySettingsDialog",
    "WINDOWS_REGISTER_HOTKEY_BACKEND",
    "default_runtime_hotkey_configuration",
    "display_runtime_hotkey_sequence",
    "runtime_hotkey_bindings_from_configuration",
    "runtime_hotkey_binding_status",
    "runtime_hotkey_start_safety",
    "runtime_hotkey_configuration_from_dict",
    "runtime_hotkey_configuration_to_dict",
    "validate_runtime_hotkey_configuration",
]
