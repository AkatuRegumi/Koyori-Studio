from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class SubBlueprintNavigationFrame:
    """One editor-only parent -> child navigation hop.

    The frame deliberately stores document ids and paths instead of Blueprint v2
    data. Navigation history belongs to the workspace session and must never leak
    into a project file or RuntimePlan.
    """

    parent_document_id: str
    parent_node_id: str
    child_document_id: str
    reference_id: str
    parent_path: Path
    child_path: Path
    parent_instance_id: str = ""
    target_object_id: str = ""
    target_object_kind: str = ""
    instance_path: str = ""


class SubBlueprintNavigationHistory:
    """LIFO navigation history for multi-document SubBlueprint editing."""

    def __init__(self) -> None:
        self._frames: list[SubBlueprintNavigationFrame] = []

    @property
    def depth(self) -> int:
        return len(self._frames)

    @property
    def frames(self) -> tuple[SubBlueprintNavigationFrame, ...]:
        return tuple(self._frames)

    def push(self, frame: SubBlueprintNavigationFrame) -> None:
        if self._frames and self._frames[-1] == frame:
            return
        self._frames.append(frame)

    def peek_for_child(self, child_document_id: str) -> SubBlueprintNavigationFrame | None:
        target = str(child_document_id or "")
        for frame in reversed(self._frames):
            if frame.child_document_id == target:
                return frame
        return None

    def pop_for_child(self, child_document_id: str) -> SubBlueprintNavigationFrame | None:
        target = str(child_document_id or "")
        for index in range(len(self._frames) - 1, -1, -1):
            frame = self._frames[index]
            if frame.child_document_id == target:
                del self._frames[index:]
                return frame
        return None

    def remove_document(self, document_id: str) -> None:
        target = str(document_id or "")
        self._frames = [
            frame
            for frame in self._frames
            if frame.parent_document_id != target and frame.child_document_id != target
        ]

    def clear(self) -> None:
        self._frames.clear()


__all__ = [
    "SubBlueprintNavigationFrame",
    "SubBlueprintNavigationHistory",
]
