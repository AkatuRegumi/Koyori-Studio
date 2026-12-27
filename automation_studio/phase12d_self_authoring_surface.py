from __future__ import annotations

"""Self-owned real external target used only for the Phase 12D product gate.

The surface exposes no success API to Automation Studio.  It is an ordinary
window with a text field.  The independent JSON report is gate ground truth for
human/test verification only; the product Blueprint must observe the visible
screen through the normal capture/perception chain.
"""

import argparse
import json
from pathlib import Path
import sys
import time
from typing import Any

TITLE = "Automation Studio Phase 12D Self-Authoring Surface"
EXPECTED_TEXT = "KOYORI_PHASE12D_OK"
SCHEMA = "phase12d_self_authoring_surface_ground_truth_v0_1"
SUCCESS_RGB = (38, 220, 95)


def _write_report(path: Path, state: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema": SCHEMA,
        "title": TITLE,
        "expected_text": EXPECTED_TEXT,
        "observed_text": str(state.get("observed_text", "") or ""),
        "success": bool(state.get("success", False)),
        "text_change_count": int(state.get("text_change_count", 0) or 0),
        "event_sequence": int(state.get("event_sequence", 0) or 0),
        "updated_at_epoch_ms": int(time.time() * 1000),
        "ground_truth_only": True,
        "hidden_success_api": False,
    }
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Phase 12D self-authoring real target surface")
    parser.add_argument("--report", default="runs/latest/phase12d_self_authoring_surface_report.json")
    args = parser.parse_args(argv)
    report_path = Path(args.report).resolve()

    try:
        from PySide6.QtCore import QEvent, QTimer, Qt
        from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QVBoxLayout, QWidget
    except Exception as exc:  # pragma: no cover - environment readiness path
        print(f"[FAIL] PySide6 unavailable: {type(exc).__name__}: {exc}")
        return 2

    state: dict[str, Any] = {
        "observed_text": "",
        "success": False,
        "text_change_count": 0,
        "event_sequence": 0,
    }

    class Surface(QWidget):
        def __init__(self) -> None:
            super().__init__()
            self.setWindowTitle(TITLE)
            self.setFixedSize(760, 460)
            self.setObjectName("phase12dSurface")

            layout = QVBoxLayout(self)
            layout.setContentsMargins(42, 42, 42, 42)
            layout.setSpacing(22)

            title = QLabel("Phase 12D · Self-Authoring Target")
            title.setAlignment(Qt.AlignmentFlag.AlignCenter)
            title.setStyleSheet("font-size: 26px; font-weight: 700;")
            layout.addWidget(title)

            self.status = QLabel("Waiting for the generated Blueprint to type the requested token")
            self.status.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.status.setWordWrap(True)
            self.status.setStyleSheet("font-size: 16px;")
            layout.addWidget(self.status)

            self.edit = QLineEdit()
            self.edit.setObjectName("phase12dTargetInput")
            self.edit.setPlaceholderText("Generated behavior types here…")
            self.edit.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.edit.setStyleSheet(
                "QLineEdit { font-size: 24px; padding: 14px; border: 2px solid #738096; "
                "border-radius: 10px; background: white; color: #111827; }"
            )
            layout.addWidget(self.edit)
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
            state["success"] = str(text) == EXPECTED_TEXT
            if state["success"]:
                r, g, b = SUCCESS_RGB
                self.setStyleSheet(f"#phase12dSurface {{ background: rgb({r},{g},{b}); }}")
                self.status.setText("VERIFIED · exact requested text received")
                self.status.setStyleSheet("font-size: 20px; font-weight: 700; color: #08130b;")
            else:
                self.setStyleSheet("#phase12dSurface { background: rgb(244,247,251); }")
                self.status.setText("Waiting for the generated Blueprint to type the requested token")
                self.status.setStyleSheet("font-size: 16px; color: #27364b;")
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
