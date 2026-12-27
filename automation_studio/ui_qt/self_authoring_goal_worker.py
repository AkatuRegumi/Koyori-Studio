from __future__ import annotations

"""Thin Qt worker around the Phase 14B authoring-only service."""

from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import QObject, Signal, Slot

from automation_studio.nodes.builtin import default_registry
from automation_studio.self_authoring_ui_goal import (
    SelfAuthoringUiGoalRequest,
    author_goal_to_new_blueprint,
)


@dataclass(frozen=True, slots=True)
class SelfAuthoringGoalWorkerRequest:
    seed_path: Path
    target_path: Path
    raw_goal_text: str
    locale: str
    learned_behavior_paths: tuple[Path, ...] = field(default_factory=tuple)
    project_root: Path | None = None


class SelfAuthoringGoalWorker(QObject):
    succeeded = Signal(object)
    failed = Signal(str)

    def __init__(self, request: SelfAuthoringGoalWorkerRequest) -> None:
        super().__init__()
        self._request = request

    @Slot()
    def run(self) -> None:
        try:
            result = author_goal_to_new_blueprint(
                SelfAuthoringUiGoalRequest(
                    seed_blueprint_path=self._request.seed_path,
                    target_blueprint_path=self._request.target_path,
                    raw_goal_text=self._request.raw_goal_text,
                    locale=self._request.locale,
                    learned_behavior_paths=self._request.learned_behavior_paths,
                ),
                default_registry(),
                project_root=self._request.project_root,
            )
        except Exception as exc:
            self.failed.emit(f"{type(exc).__name__}: {exc}")
            return
        self.succeeded.emit(result)


__all__ = ["SelfAuthoringGoalWorkerRequest", "SelfAuthoringGoalWorker"]
