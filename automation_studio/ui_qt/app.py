from __future__ import annotations

import argparse
import sys
from typing import Optional

from automation_studio import APP_NAME, APP_VERSION


def run_qt_shell(project_path: Optional[str] = None) -> int:
    try:
        from PySide6.QtWidgets import QApplication
    except ImportError as exc:
        print("[ERROR] PySide6 未安装。")
        print("请先运行 setup_qt_keep_open.bat，或手动执行：pip install -r requirements_qt.txt")
        print(f"detail: {exc}")
        return 1

    from .main_window import ModularShellWindow
    from .styles import apply_modern_theme

    app = QApplication.instance() or QApplication(sys.argv[:1])
    from .background_responsiveness import install_background_responsiveness_probe
    install_background_responsiveness_probe(app)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(APP_VERSION)
    apply_modern_theme(app)

    win = ModularShellWindow(project_path=project_path)
    win.show()
    return int(app.exec())


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=f"{APP_NAME} {APP_VERSION} Qt 工作台外壳")
    parser.add_argument("--project", default="", help="可选：blueprint_v2 项目路径")
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    return run_qt_shell(project_path=args.project or None)


if __name__ == "__main__":
    raise SystemExit(main())
