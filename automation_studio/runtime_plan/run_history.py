"""Diagnostic retention for one Runner invocation."""

from collections import deque
from typing import Iterable, TypeVar

T = TypeVar("T")
RUN_HISTORY_LIMIT = 1024
DETECTION_HISTORY_LIMIT = 256


class RunHistory(deque[T]):
    """Keep an ordered window without reusing its cumulative positions."""

    def __init__(self, limit: int | None = None, entries: Iterable[T] = ()) -> None:
        super().__init__(maxlen=limit)
        self.total = 0
        self.extend(entries)

    def extend(self, entries: Iterable[T]) -> None:
        for item in entries:
            self.append(item)

    def append(self, item: T) -> None:
        super().append(item)
        self.total += 1

    def retention(self) -> dict[str, int]:
        return {"total": self.total, "retained": len(self), "omitted": self.total - len(self)}
