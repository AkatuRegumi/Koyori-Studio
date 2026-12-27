from __future__ import annotations

import argparse
from pathlib import Path
import sys

from PySide6.QtWidgets import QApplication

from automation_studio import APP_NAME
from automation_studio.layer5h_real_model_roundtrip import resolve_latest_training_model
from automation_studio.ui_qt.yolo_prelabeling import YOLOPrelabelingWindow
from automation_studio.ui_qt.styles import apply_modern_theme


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Open Layer 5E review with latest Layer 5H trained model")
    parser.add_argument("project_root")
    parser.add_argument("--training-root", default="runs/latest/layer5h_real_training")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    blueprint, resource_id, _ = resolve_latest_training_model(args.training_root)
    app = QApplication.instance() or QApplication(sys.argv)
    apply_modern_theme(app)
    window = YOLOPrelabelingWindow(Path(args.project_root), blueprint, resource_id)
    window.setWindowTitle(f"{APP_NAME} — Real Model Round-trip Review")
    window.show()
    return int(app.exec())


if __name__ == "__main__":
    raise SystemExit(main())
