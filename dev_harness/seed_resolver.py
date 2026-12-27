from __future__ import annotations

import re
from pathlib import PurePosixPath

from pydantic import BaseModel, ConfigDict

from .models import FileRecord
from .repository import RepositoryIndex


TOKEN_PATTERN = re.compile(r"[A-Za-z0-9]+")
VERSIONISH_PATTERN = re.compile(
    r"(?:^|_)(?:v\d+|phase\d+[a-z]*|hotfix\d*|closure\d*)(?:_|$)",
    re.IGNORECASE,
)

GENERIC_SUFFIX_TOKENS = frozenset(
    {
        "service",
        "product",
        "handler",
        "controller",
        "manager",
        "provider",
        "host",
        "gate",
        "foundation",
        "closure",
        "module",
        "runtime",
    }
)


class SeedCandidate(BaseModel):
    model_config = ConfigDict(frozen=True)

    path: str
    module: str
    score: int
    reasons: tuple[str, ...]


class SeedResolution(BaseModel):
    model_config = ConfigDict(frozen=True)

    task_text: str
    selected: SeedCandidate | None
    candidates: tuple[SeedCandidate, ...]


def _tokens(value: str) -> tuple[str, ...]:
    normalized = value.replace("_", " ").replace("-", " ")

    return tuple(
        token.lower()
        for token in TOKEN_PATTERN.findall(normalized)
        if token
    )


def _stem(record: FileRecord) -> str:
    return PurePosixPath(record.path).stem


def _score_source_record(
    task_text: str,
    record: FileRecord,
) -> SeedCandidate | None:
    task_tokens = set(_tokens(task_text))
    if not task_tokens:
        return None

    stem = _stem(record)
    stem_tokens = set(_tokens(stem))
    module_tokens = set(_tokens(record.module))

    symbol_tokens: set[str] = set()
    for symbol in record.symbols:
        symbol_tokens.update(_tokens(symbol.name))

    overlap = task_tokens & stem_tokens

    if not overlap:
        return None

    score = 0
    reasons: list[str] = []

    # Filename is the strongest deterministic signal.
    filename_score = len(overlap) * 10
    score += filename_score
    reasons.append(f"filename_token_overlap={len(overlap)}")

    normalized_task = " ".join(_tokens(task_text))
    normalized_stem = " ".join(_tokens(stem))

    if normalized_stem and normalized_stem in normalized_task:
        score += 50
        reasons.append("exact_stem_phrase")

    # Remove generic architectural suffixes and ask whether the actual
    # domain identity of the filename is represented in the task.
    core_stem_tokens = stem_tokens - GENERIC_SUFFIX_TOKENS

    if (
        len(core_stem_tokens) >= 2
        and core_stem_tokens.issubset(task_tokens)
    ):
        score += 30
        reasons.append("core_filename_identity")

    module_overlap = task_tokens & module_tokens
    if module_overlap:
        score += len(module_overlap) * 2
        reasons.append(
            f"module_token_overlap={len(module_overlap)}"
        )

    symbol_overlap = task_tokens & symbol_tokens
    if symbol_overlap:
        score += len(symbol_overlap) * 3
        reasons.append(
            f"public_symbol_token_overlap={len(symbol_overlap)}"
        )

    # Current generic product modules should normally beat old
    # version/phase-specific implementation artifacts when both match.
    if VERSIONISH_PATTERN.search(stem):
        score -= 20
        reasons.append("versionish_penalty")

    return SeedCandidate(
        path=record.path,
        module=record.module,
        score=score,
        reasons=tuple(reasons),
    )


def resolve_seed(
    task_text: str,
    repository: RepositoryIndex,
    *,
    limit: int = 10,
) -> SeedResolution:
    candidates: list[SeedCandidate] = []

    # Primary seeds intentionally come only from current product source.
    # Tests become evidence later, not the primary implementation seed.
    for record in repository.source_records:
        candidate = _score_source_record(task_text, record)

        if candidate is not None:
            candidates.append(candidate)

    candidates.sort(
        key=lambda item: (
            -item.score,
            item.path,
        )
    )

    limited = tuple(candidates[:limit])

    return SeedResolution(
        task_text=task_text,
        selected=limited[0] if limited else None,
        candidates=limited,
    )
