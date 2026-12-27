"""Qt UI package for Automation Studio.

Keep this package initializer intentionally light.

`python -m automation_studio.ui_qt.app` imports the package before executing
`ui_qt.app`.  If this file eagerly imports `.app`, Python's runpy emits:

    RuntimeWarning: 'automation_studio.ui_qt.app' found in sys.modules ...

Use lazy attribute loading so CLI/module execution stays warning-free.
"""

from __future__ import annotations

from typing import Any

__all__ = ["run_qt_shell"]


def __getattr__(name: str) -> Any:
    if name == "run_qt_shell":
        from .app import run_qt_shell

        return run_qt_shell
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
