from __future__ import annotations

"""External pixel-only surface for the visual-target click product gate.

This module is deliberately outside Automation Studio's execution path.  It
renders one uniquely coloured rectangle, accepts ordinary OS mouse input and
writes local ground truth.  It exposes no coordinates, callbacks or IPC to the
Runner.
"""

from dataclasses import dataclass, field
from datetime import datetime, timezone
import argparse
import json
from pathlib import Path
import time
from typing import Any, Sequence

SURFACE_SCHEMA = "visual_target_click_external_ground_truth_v0_1"
SURFACE_TITLE = "Automation Studio Visual Target Click Closure Surface"
DEFAULT_TARGET_RGB = (32, 92, 255)
DEFAULT_COMPLETION_RGB = (0, 224, 255)
DEFAULT_REQUIRED_HITS = 2


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass(slots=True)
class VisualTargetClickGroundTruth:
    required_hits: int = DEFAULT_REQUIRED_HITS
    target_rgb: tuple[int, int, int] = DEFAULT_TARGET_RGB
    completion_rgb: tuple[int, int, int] = DEFAULT_COMPLETION_RGB
    started_monotonic: float = field(default_factory=time.monotonic)
    started_at: str = field(default_factory=_utc_now)
    hits: list[dict[str, Any]] = field(default_factory=list)
    misses: list[dict[str, Any]] = field(default_factory=list)
    completed_at: str = ""
    closed_at: str = ""

    @property
    def completed(self) -> bool:
        return len(self.hits) >= int(self.required_hits)

    def record_hit(
        self,
        *,
        target_index: int,
        pointer_x: float,
        pointer_y: float,
        center_x: float,
        center_y: float,
    ) -> None:
        if self.completed:
            return
        now = time.monotonic()
        self.hits.append(
            {
                "target_index": int(target_index),
                "pointer": {"x": float(pointer_x), "y": float(pointer_y)},
                "target_center": {"x": float(center_x), "y": float(center_y)},
                "center_error_px": float(
                    ((pointer_x - center_x) ** 2 + (pointer_y - center_y) ** 2) ** 0.5
                ),
                "elapsed_ms": round((now - self.started_monotonic) * 1000.0, 3),
                "recorded_at": _utc_now(),
            }
        )
        if self.completed and not self.completed_at:
            self.completed_at = _utc_now()

    def record_miss(self, *, pointer_x: float, pointer_y: float) -> None:
        if self.completed:
            return
        self.misses.append(
            {
                "pointer": {"x": float(pointer_x), "y": float(pointer_y)},
                "elapsed_ms": round((time.monotonic() - self.started_monotonic) * 1000.0, 3),
                "recorded_at": _utc_now(),
            }
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": SURFACE_SCHEMA,
            "window_title": SURFACE_TITLE,
            "pixel_only_external_target": True,
            "hidden_control_api": False,
            "required_hits": int(self.required_hits),
            "hit_count": len(self.hits),
            "miss_count": len(self.misses),
            "completed": self.completed,
            "target_rgb": list(self.target_rgb),
            "completion_rgb": list(self.completion_rgb),
            "started_at": self.started_at,
            "completed_at": self.completed_at,
            "closed_at": self.closed_at,
            "hits": list(self.hits),
            "misses": list(self.misses),
        }

    def write(self, path: str | Path) -> Path:
        output = Path(path)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(
            json.dumps(self.to_dict(), ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        return output


def _parse_rgb(raw: str) -> tuple[int, int, int]:
    values = tuple(int(item.strip()) for item in str(raw).split(","))
    if len(values) != 3 or any(item < 0 or item > 255 for item in values):
        raise argparse.ArgumentTypeError("RGB must contain three comma-separated values in range 0..255")
    return values


def _target_rect_for_index(index: int, width: int, height: int) -> tuple[int, int, int, int]:
    target_width = max(160, min(240, width // 4))
    target_height = max(100, min(150, height // 4))
    margin = 48
    placements = (
        (max(margin, width - target_width - margin), margin),
        (margin, max(margin, height - target_height - margin)),
        (max(margin, (width - target_width) // 2), max(margin, (height - target_height) // 2)),
    )
    left, top = placements[index % len(placements)]
    return left, top, target_width, target_height


def run_surface(
    *,
    report_path: str | Path,
    required_hits: int = DEFAULT_REQUIRED_HITS,
    target_rgb: tuple[int, int, int] = DEFAULT_TARGET_RGB,
    completion_rgb: tuple[int, int, int] = DEFAULT_COMPLETION_RGB,
    width: int = 960,
    height: int = 640,
) -> int:
    try:
        from PySide6.QtCore import QPointF, QRectF, Qt
        from PySide6.QtGui import QColor, QFont, QPainter
        from PySide6.QtWidgets import QApplication, QWidget
    except Exception as exc:  # pragma: no cover - exercised on the Windows product gate
        raise RuntimeError("PySide6 is required to launch the external target surface") from exc

    if int(required_hits) < 1:
        raise ValueError("required_hits must be positive")

    truth = VisualTargetClickGroundTruth(
        required_hits=int(required_hits),
        target_rgb=tuple(target_rgb),
        completion_rgb=tuple(completion_rgb),
    )
    output = Path(report_path)

    class Surface(QWidget):
        def __init__(self) -> None:
            super().__init__()
            self.setWindowTitle(SURFACE_TITLE)
            self.resize(int(width), int(height))
            self.setMinimumSize(720, 480)
            self.setAttribute(Qt.WA_OpaquePaintEvent, True)
            self.setMouseTracking(True)
            truth.write(output)

        def _target_rect(self) -> QRectF:
            left, top, rect_width, rect_height = _target_rect_for_index(
                len(truth.hits), self.width(), self.height()
            )
            return QRectF(float(left), float(top), float(rect_width), float(rect_height))

        def paintEvent(self, event) -> None:  # noqa: N802 - Qt API
            painter = QPainter(self)
            painter.setRenderHint(QPainter.Antialiasing, False)
            if truth.completed:
                painter.fillRect(self.rect(), QColor(*truth.completion_rgb))
                painter.setPen(QColor(3, 19, 26))
                painter.setFont(QFont("Segoe UI", 24, QFont.Weight.Bold))
                painter.drawText(
                    self.rect(),
                    Qt.AlignCenter,
                    f"VISUAL TARGET CLICK COMPLETE\n{len(truth.hits)} / {truth.required_hits}",
                )
                return

            painter.fillRect(self.rect(), QColor(18, 22, 30))
            target = self._target_rect()
            painter.fillRect(target, QColor(*truth.target_rgb))
            painter.setPen(QColor(230, 236, 246))
            painter.setFont(QFont("Segoe UI", 14, QFont.Weight.DemiBold))
            painter.drawText(
                QRectF(24.0, 18.0, max(300.0, self.width() - 48.0), 54.0),
                Qt.AlignLeft | Qt.AlignVCenter,
                f"External pixel-only target · hit {len(truth.hits) + 1} / {truth.required_hits}",
            )

        def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt API
            if event.button() != Qt.LeftButton or truth.completed:
                return
            point: QPointF = event.position()
            target = self._target_rect()
            if target.contains(point):
                center = target.center()
                truth.record_hit(
                    target_index=len(truth.hits),
                    pointer_x=point.x(),
                    pointer_y=point.y(),
                    center_x=center.x(),
                    center_y=center.y(),
                )
            else:
                truth.record_miss(pointer_x=point.x(), pointer_y=point.y())
            truth.write(output)
            self.update()

        def closeEvent(self, event) -> None:  # noqa: N802 - Qt API
            truth.closed_at = _utc_now()
            truth.write(output)
            super().closeEvent(event)

    app = QApplication.instance() or QApplication([])
    surface = Surface()
    surface.show()
    exit_code = int(app.exec())
    if not truth.closed_at:
        truth.closed_at = _utc_now()
        truth.write(output)
    return exit_code


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Launch the external pixel-only visual target surface")
    parser.add_argument(
        "--report",
        default="runs/latest/visual_target_click_product_surface_ground_truth.json",
        help="Local ground-truth JSON path",
    )
    parser.add_argument("--hits", type=int, default=DEFAULT_REQUIRED_HITS)
    parser.add_argument("--target-rgb", type=_parse_rgb, default=DEFAULT_TARGET_RGB)
    parser.add_argument("--completion-rgb", type=_parse_rgb, default=DEFAULT_COMPLETION_RGB)
    parser.add_argument("--width", type=int, default=960)
    parser.add_argument("--height", type=int, default=640)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return run_surface(
        report_path=args.report,
        required_hits=args.hits,
        target_rgb=args.target_rgb,
        completion_rgb=args.completion_rgb,
        width=args.width,
        height=args.height,
    )


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "SURFACE_SCHEMA",
    "SURFACE_TITLE",
    "DEFAULT_TARGET_RGB",
    "DEFAULT_COMPLETION_RGB",
    "DEFAULT_REQUIRED_HITS",
    "VisualTargetClickGroundTruth",
    "main",
    "run_surface",
]
