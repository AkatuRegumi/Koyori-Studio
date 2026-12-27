from __future__ import annotations

import re
from typing import TypeVar

from .retrieval import RankedFile


T = TypeVar("T", bound=RankedFile)

VERSIONISH_PATTERN = re.compile(
    r"(?:^|_)(?:v\d+|phase\d+[a-z]*|hotfix\d*|closure\d*)(?:_|$)",
    re.IGNORECASE,
)


def is_versionish_path(path: str) -> bool:
    stem = path.rsplit("/", 1)[-1].rsplit(".", 1)[0]
    return VERSIONISH_PATTERN.search(stem) is not None


def select_current_first(
    items: tuple[T, ...],
    *,
    limit: int,
    max_versionish: int,
) -> tuple[T, ...]:
    """
    Prefer current/general product artifacts.

    Version/phase-specific evidence is allowed, but may only consume a
    bounded number of default context slots.
    """

    current = [
        item
        for item in items
        if not is_versionish_path(item.path)
    ]

    versionish = [
        item
        for item in items
        if is_versionish_path(item.path)
    ]

    selected: list[T] = []

    for item in current:
        if len(selected) >= limit:
            break
        selected.append(item)

    remaining = limit - len(selected)

    if remaining > 0 and max_versionish > 0:
        selected.extend(
            versionish[: min(remaining, max_versionish)]
        )

    return tuple(selected)
