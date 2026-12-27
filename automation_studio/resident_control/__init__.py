from __future__ import annotations

"""Domain-scoped IPC dispatch handlers for ResidentLocalControlServer."""

from automation_studio.resident_control.common import UNHANDLED
from automation_studio.resident_control.learning_and_gameplay_handlers import (
    dispatch_learning_and_gameplay_operation,
)
from automation_studio.resident_control.practice_and_ledger_handlers import (
    dispatch_practice_and_ledger_operation,
)
from automation_studio.resident_control.teaching_handlers import (
    dispatch_teaching_operation,
)

__all__ = [
    "UNHANDLED",
    "dispatch_teaching_operation",
    "dispatch_practice_and_ledger_operation",
    "dispatch_learning_and_gameplay_operation",
]
