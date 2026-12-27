from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import json
from pathlib import Path
import sys
import time
from typing import Any

TITLE = "Automation Studio Phase 10 Live Strategy Arena"
SCHEMA = "phase10_visual_strategy_live_surface_report_v0_1"

FARM_RGB = (40, 140, 255)
HARVEST_RGB = (64, 220, 120)
EMERGENCY_RGB = (255, 64, 96)
FARM_SUCCESS_RGB = (64, 220, 220)
HARVEST_SUCCESS_RGB = (120, 255, 160)
HARVEST_FAILURE_RGB = (255, 170, 64)
EMERGENCY_HANDLED_RGB = (180, 96, 255)
BACKGROUND_RGB = (18, 22, 31)


@dataclass
class LiveSurfaceState:
    emergency_visible: bool = False
    outcome: str = "idle"
    event_sequence: int = 0
    events: list[dict[str, Any]] = field(default_factory=list)

    def apply_key(self, key: str, *, timestamp_ms: int | None = None) -> dict[str, Any] | None:
        normalized = str(key or "").strip().lower()
        mapping = {
            "f": ("farm", "farm_success"),
            "h": ("harvest", "harvest_failure"),
            "e": ("emergency", "emergency_handled"),
        }
        if normalized not in mapping:
            return None
        strategy, outcome = mapping[normalized]
        self.event_sequence += 1
        self.outcome = outcome
        if strategy == "emergency":
            self.emergency_visible = False
        event = {
            "sequence": self.event_sequence,
            "key": normalized,
            "strategy": strategy,
            "outcome": outcome,
            "timestamp_ms": int(timestamp_ms if timestamp_ms is not None else time.time() * 1000),
        }
        self.events.append(event)
        return dict(event)

    def toggle_emergency(self) -> bool:
        self.emergency_visible = not self.emergency_visible
        return self.emergency_visible

    def clear_outcome(self) -> None:
        self.outcome = "idle"

    def report(self) -> dict[str, Any]:
        return {
            "schema": SCHEMA,
            "title": TITLE,
            "emergency_visible": bool(self.emergency_visible),
            "outcome": str(self.outcome),
            "event_count": int(len(self.events)),
            "events": [dict(item) for item in self.events],
            "strategy_key_map": {
                "f": "farm",
                "h": "harvest",
                "e": "emergency",
            },
            "visual_contract": {
                "farm_rgb": list(FARM_RGB),
                "harvest_rgb": list(HARVEST_RGB),
                "emergency_rgb": list(EMERGENCY_RGB),
                "farm_success_rgb": list(FARM_SUCCESS_RGB),
                "harvest_success_rgb": list(HARVEST_SUCCESS_RGB),
                "harvest_failure_rgb": list(HARVEST_FAILURE_RGB),
                "emergency_handled_rgb": list(EMERGENCY_HANDLED_RGB),
            },
        }


def _write_report(path: Path | None, state: LiveSurfaceState) -> None:
    if path is None:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = state.report()
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Self-owned Phase 10 live visual Strategy Memory surface")
    parser.add_argument("--report", default="", help="Optional JSON report path")
    args = parser.parse_args(argv)
    report_path = Path(args.report).resolve() if str(args.report or "").strip() else None

    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtWidgets import (
        QApplication,
        QCheckBox,
        QFrame,
        QHBoxLayout,
        QLabel,
        QPushButton,
        QVBoxLayout,
        QWidget,
    )

    class StrategySurface(QWidget):
        def __init__(self) -> None:
            super().__init__()
            self.state = LiveSurfaceState()
            self.setWindowTitle(TITLE)
            self.setMinimumSize(1040, 720)
            self.resize(1120, 760)
            self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            self.setStyleSheet(
                f"background-color: rgb{BACKGROUND_RGB}; color: rgb(238,245,255);"
                "font-family: 'Segoe UI';"
            )

            root = QVBoxLayout(self)
            root.setContentsMargins(34, 28, 34, 28)
            root.setSpacing(18)

            title = QLabel("Phase 10 · Live Visual Strategy Learning")
            title.setStyleSheet("font-size: 28px; font-weight: 800;")
            root.addWidget(title)

            subtitle = QLabel(
                "Blue and green are equal-priority strategy signals. The Saved Blueprint initially prefers green/harvest. "
                "Harvest deliberately produces a visible failure. Verified Strategy Memory should make the next fresh run choose farm. "
                "Red emergency has hard priority 300 and must override learned soft utility."
            )
            subtitle.setWordWrap(True)
            subtitle.setStyleSheet("font-size: 15px; color: rgb(190,203,224);")
            root.addWidget(subtitle)

            signals = QHBoxLayout()
            signals.setSpacing(20)
            self.farm = self._signal("FARM\npriority 50 · utility 40", FARM_RGB, dark_text=False)
            self.harvest = self._signal("HARVEST\npriority 50 · utility 50", HARVEST_RGB, dark_text=True)
            self.emergency = self._signal("EMERGENCY\npriority 300", EMERGENCY_RGB, dark_text=False)
            self.emergency.setVisible(False)
            signals.addWidget(self.farm, 1)
            signals.addWidget(self.harvest, 1)
            signals.addWidget(self.emergency, 1)
            root.addLayout(signals, 1)

            self.outcome_label = QLabel("WAITING FOR CANONICAL RUN")
            self.outcome_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.outcome_label.setMinimumHeight(118)
            self.outcome_label.setStyleSheet(
                "background-color: rgb(31,39,54); border-radius: 18px; font-size: 23px; font-weight: 800;"
            )
            root.addWidget(self.outcome_label)

            controls = QHBoxLayout()
            self.emergency_button = QPushButton("Emergency OFF · click to toggle")
            self.emergency_button.clicked.connect(self._toggle_emergency)
            self.reset_button = QPushButton("Clear outcome")
            self.reset_button.clicked.connect(self._clear_outcome)
            for button in (self.emergency_button, self.reset_button):
                button.setMinimumHeight(44)
                button.setStyleSheet(
                    "QPushButton { background: rgb(42,51,69); border: 1px solid rgb(74,87,112); border-radius: 10px; font-weight: 700; }"
                    "QPushButton:hover { background: rgb(52,63,84); }"
                )
            controls.addWidget(self.emergency_button)
            controls.addWidget(self.reset_button)
            root.addLayout(controls)

            self.close_after_next_key = QCheckBox("Close target after next task key (UNKNOWN check)")
            self.close_after_next_key.setObjectName("CloseAfterNextTaskKey")
            root.addWidget(self.close_after_next_key)

            hint = QLabel(
                "Real-input mapping authored in the Saved Blueprint: F = farm/interact · H = harvest/attack · E = emergency/open_menu. "
                "Do not press these keys manually during the gate; they are reserved for the canonical run."
            )
            hint.setWordWrap(True)
            hint.setStyleSheet("font-size: 13px; color: rgb(160,176,202);")
            root.addWidget(hint)

            _write_report(report_path, self.state)
            self.raise_()
            self.activateWindow()
            self.setFocus(Qt.FocusReason.ActiveWindowFocusReason)

        def _signal(self, text: str, rgb: tuple[int, int, int], *, dark_text: bool) -> QFrame:
            frame = QFrame()
            frame.setMinimumHeight(230)
            frame.setStyleSheet(
                f"background-color: rgb({rgb[0]},{rgb[1]},{rgb[2]}); border-radius: 20px;"
            )
            layout = QVBoxLayout(frame)
            label = QLabel(text)
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            label.setStyleSheet(
                ("color: rgb(7,21,13);" if dark_text else "color: white;")
                + "font-size: 24px; font-weight: 900; background: transparent;"
            )
            layout.addWidget(label)
            return frame

        def _set_outcome(self, outcome: str) -> None:
            if outcome == "farm_success":
                rgb, text = FARM_SUCCESS_RGB, "FARM · VERIFIED SUCCESS"
            elif outcome == "harvest_failure":
                rgb, text = HARVEST_FAILURE_RGB, "HARVEST · VISIBLE FAILURE"
            elif outcome == "emergency_handled":
                rgb, text = EMERGENCY_HANDLED_RGB, "EMERGENCY · HANDLED"
            else:
                rgb, text = (31, 39, 54), "WAITING FOR CANONICAL RUN"
            text_color = "rgb(7,21,13)" if outcome in {"farm_success", "harvest_failure"} else "white"
            self.outcome_label.setText(text)
            self.outcome_label.setStyleSheet(
                f"background-color: rgb({rgb[0]},{rgb[1]},{rgb[2]}); color: {text_color}; "
                "border-radius: 18px; font-size: 23px; font-weight: 800;"
            )

        def _toggle_emergency(self) -> None:
            visible = self.state.toggle_emergency()
            self.emergency.setVisible(visible)
            self.emergency_button.setText(
                "Emergency ON · next run must preempt memory" if visible else "Emergency OFF · click to toggle"
            )
            _write_report(report_path, self.state)
            self.activateWindow()
            self.setFocus(Qt.FocusReason.ActiveWindowFocusReason)

        def _clear_outcome(self) -> None:
            self.state.clear_outcome()
            self._set_outcome("idle")
            _write_report(report_path, self.state)
            self.activateWindow()
            self.setFocus(Qt.FocusReason.ActiveWindowFocusReason)

        def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802 - Qt API
            if event.isAutoRepeat():
                event.accept()
                return
            key_text = event.text().lower()
            record = self.state.apply_key(key_text)
            if record is None:
                super().keyPressEvent(event)
                return
            if self.close_after_next_key.isChecked():
                self.state.outcome = "target_closed"
                self.state.events[-1]["outcome"] = "target_closed"
                self.close()
                event.accept()
                return
            self.emergency.setVisible(self.state.emergency_visible)
            self.emergency_button.setText(
                "Emergency ON · next run must preempt memory"
                if self.state.emergency_visible
                else "Emergency OFF · click to toggle"
            )
            self._set_outcome(str(record["outcome"]))
            _write_report(report_path, self.state)
            # Keep the visual post-action fact long enough for WGC + post-observation,
            # then remove it before a later manually-triggered canonical run.
            QTimer.singleShot(1800, self._auto_clear_outcome)
            event.accept()

        def _auto_clear_outcome(self) -> None:
            self.state.clear_outcome()
            self._set_outcome("idle")
            _write_report(report_path, self.state)

        def closeEvent(self, event) -> None:  # noqa: N802 - Qt API
            _write_report(report_path, self.state)
            super().closeEvent(event)

    app = QApplication.instance() or QApplication(sys.argv)
    surface = StrategySurface()
    surface.show()
    surface.raise_()
    surface.activateWindow()
    return int(app.exec())


if __name__ == "__main__":
    raise SystemExit(main())
