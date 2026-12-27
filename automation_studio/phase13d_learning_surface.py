from __future__ import annotations

"""Self-owned external surface for the Phase 13D learned-Behavior reuse gate.

The surface has no Automation Studio success API.  Product behavior must still
observe visible state through the normal capture/perception chain.  For repeated
learning evidence, an exact success is automatically cleared after a short delay;
the JSON file is independent gate ground truth only and retains historical
success_count/last_success_text across clears.
"""

import argparse
import json
from pathlib import Path
import sys
import time
from typing import Any

TITLE = "Automation Studio Phase 13D Learned Behavior Surface"
EXPECTED_TEXT = "KOYORI_PHASE13D_LEARNED_OK"
SCHEMA = "phase13d_learned_behavior_surface_ground_truth_v0_1"
SUCCESS_RGB = (38, 220, 95)
RESET_DELAY_MS = 2500


def _write_report(path: Path, state: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema": SCHEMA,
        "title": TITLE,
        "expected_text": EXPECTED_TEXT,
        "observed_text": str(state.get("observed_text", "") or ""),
        "current_success": bool(state.get("current_success", False)),
        "success_count": int(state.get("success_count", 0) or 0),
        "last_success_text": str(state.get("last_success_text", "") or ""),
        "last_success_at_epoch_ms": int(state.get("last_success_at_epoch_ms", 0) or 0),
        "reset_count": int(state.get("reset_count", 0) or 0),
        "text_change_count": int(state.get("text_change_count", 0) or 0),
        "event_sequence": int(state.get("event_sequence", 0) or 0),
        "ready_for_next_run": bool(state.get("ready_for_next_run", True)),
        "updated_at_epoch_ms": int(time.time() * 1000),
        "ground_truth_only": True,
        "hidden_success_api": False,
        "automatic_reset_only_for_gate_repeatability": True,
    }
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Phase 13D learned Behavior target surface")
    parser.add_argument("--report", default="runs/latest/phase13d_learning_surface_report.json")
    args = parser.parse_args(argv)
    report_path = Path(args.report).resolve()

    try:
        from PySide6.QtCore import QEvent, QTimer, Qt
        from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QVBoxLayout, QWidget
    except Exception as exc:  # pragma: no cover
        print(f"[FAIL] PySide6 unavailable: {type(exc).__name__}: {exc}")
        return 2

    state: dict[str, Any] = {
        "observed_text": "",
        "current_success": False,
        "success_count": 0,
        "last_success_text": "",
        "last_success_at_epoch_ms": 0,
        "reset_count": 0,
        "text_change_count": 0,
        "event_sequence": 0,
        "ready_for_next_run": True,
    }

    class Surface(QWidget):
        def __init__(self) -> None:
            super().__init__()
            self.setWindowTitle(TITLE)
            self.setFixedSize(760, 460)
            self.setObjectName("phase13dSurface")
            self._reset_timer = QTimer(self)
            self._reset_timer.setSingleShot(True)
            self._reset_timer.timeout.connect(self._reset_after_success)

            layout = QVBoxLayout(self)
            layout.setContentsMargins(42, 42, 42, 42)
            layout.setSpacing(22)
            title = QLabel("Phase 13D · Learned Behavior Reuse")
            title.setAlignment(Qt.AlignmentFlag.AlignCenter)
            title.setStyleSheet("font-size: 26px; font-weight: 700;")
            layout.addWidget(title)

            self.status = QLabel("READY · run the self-authored Behavior")
            self.status.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.status.setWordWrap(True)
            self.status.setStyleSheet("font-size: 17px;")
            layout.addWidget(self.status)

            self.edit = QLineEdit()
            self.edit.setObjectName("phase13dTargetInput")
            self.edit.setPlaceholderText("Behavior types here…")
            self.edit.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.edit.setStyleSheet(
                "QLineEdit { font-size: 22px; padding: 14px; border: 2px solid #738096; "
                "border-radius: 10px; background: white; color: #111827; }"
            )
            layout.addWidget(self.edit)
            self.counter = QLabel("Verified successes: 0")
            self.counter.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.counter.setStyleSheet("font-size: 16px;")
            layout.addWidget(self.counter)
            layout.addStretch(1)

            self.edit.textChanged.connect(self._on_text_changed)
            _write_report(report_path, state)
            QTimer.singleShot(80, self._activate_input)

        def _activate_input(self) -> None:
            self.raise_()
            self.activateWindow()
            self.edit.setFocus(Qt.FocusReason.ActiveWindowFocusReason)

        def _on_text_changed(self, text: str) -> None:
            state["observed_text"] = str(text)
            state["text_change_count"] = int(state["text_change_count"]) + 1
            state["event_sequence"] = int(state["event_sequence"]) + 1
            exact = str(text) == EXPECTED_TEXT
            state["current_success"] = exact
            if exact and bool(state.get("ready_for_next_run", True)):
                state["success_count"] = int(state["success_count"]) + 1
                state["last_success_text"] = str(text)
                state["last_success_at_epoch_ms"] = int(time.time() * 1000)
                state["ready_for_next_run"] = False
                r, g, b = SUCCESS_RGB
                self.setStyleSheet(f"#phase13dSurface {{ background: rgb({r},{g},{b}); }}")
                self.status.setText(
                    f"VERIFIED #{state['success_count']} · auto-resetting in {RESET_DELAY_MS/1000:.1f}s"
                )
                self.status.setStyleSheet("font-size: 20px; font-weight: 700; color: #08130b;")
                self.counter.setText(f"Verified successes: {state['success_count']}")
                self._reset_timer.start(RESET_DELAY_MS)
            elif not exact and bool(state.get("ready_for_next_run", True)):
                self.setStyleSheet("#phase13dSurface { background: rgb(244,247,251); }")
                self.status.setText("READY · run the Behavior when this field is empty")
                self.status.setStyleSheet("font-size: 17px; color: #27364b;")
            _write_report(report_path, state)

        def _reset_after_success(self) -> None:
            state["ready_for_next_run"] = True
            state["current_success"] = False
            state["reset_count"] = int(state["reset_count"]) + 1
            self.setStyleSheet("#phase13dSurface { background: rgb(244,247,251); }")
            self.status.setText("READY · previous success recorded; run again")
            self.status.setStyleSheet("font-size: 17px; color: #27364b;")
            self.edit.blockSignals(True)
            self.edit.clear()
            self.edit.blockSignals(False)
            state["observed_text"] = ""
            state["event_sequence"] = int(state["event_sequence"]) + 1
            self.edit.setFocus(Qt.FocusReason.ActiveWindowFocusReason)
            _write_report(report_path, state)

        def changeEvent(self, event: Any) -> None:  # noqa: N802
            super().changeEvent(event)
            if event.type() == QEvent.Type.ActivationChange and self.isActiveWindow():
                QTimer.singleShot(25, lambda: self.edit.setFocus(Qt.FocusReason.ActiveWindowFocusReason))

        def closeEvent(self, event: Any) -> None:  # noqa: N802
            _write_report(report_path, state)
            super().closeEvent(event)

    app = QApplication.instance() or QApplication(sys.argv)
    surface = Surface()
    surface.show()
    surface.raise_()
    surface.activateWindow()
    return int(app.exec())


if __name__ == "__main__":
    raise SystemExit(main())
