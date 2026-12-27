from __future__ import annotations

import re
from collections import defaultdict
from pathlib import PurePosixPath

from pydantic import BaseModel, ConfigDict

from .models import FileRecord
from .repository import RepositoryIndex


TOKEN_PATTERN = re.compile(r"[A-Za-z0-9]+")
VERSIONISH_PATTERN = re.compile(
    r"(?:^|_)(?:v\d+|phase\d+[a-z]*|hotfix\d*|closure\d*)(?:_|$)",
    re.IGNORECASE,
)


class RankedFile(BaseModel):
    model_config = ConfigDict(frozen=True)

    path: str
    module: str
    score: int
    reasons: tuple[str, ...]


def _tokens(value: str) -> set[str]:
    value = value.replace("_", " ").replace("-", " ")

    return {
        item.lower()
        for item in TOKEN_PATTERN.findall(value)
        if item
    }


def _stem_tokens(record: FileRecord) -> set[str]:
    return _tokens(PurePosixPath(record.path).stem)


def _symbol_tokens(names: set[str]) -> set[str]:
    result: set[str] = set()

    for name in names:
        result.update(_tokens(name))

    return result


def _version_penalty(record: FileRecord) -> tuple[int, str | None]:
    stem = PurePosixPath(record.path).stem

    if VERSIONISH_PATTERN.search(stem):
        return -12, "versionish_penalty"

    return 0, None


def _dependency_domain(module: str) -> str:
    parts = module.split(".")

    # automation_studio.foo.bar -> foo
    # automation_studio.foo     -> __root__
    if len(parts) >= 3:
        return parts[1]

    return "__root__"


def rank_direct_dependencies(
    task_text: str,
    seed: FileRecord,
    repository: RepositoryIndex,
    *,
    limit: int = 6,
) -> tuple[RankedFile, ...]:
    task_tokens = _tokens(task_text)

    grouped: dict[str, set[str]] = defaultdict(set)

    for item in seed.imports:
        if item.symbol:
            grouped[item.module].add(item.symbol)
        else:
            grouped[item.module]

    ranked: list[RankedFile] = []

    for module, imported_symbols in grouped.items():
        record = repository.find_by_module(module)

        if record is None or record.is_test:
            continue

        score = 30
        reasons = ["direct_seed_dependency"]

        filename_overlap = task_tokens & _stem_tokens(record)

        if filename_overlap:
            score += len(filename_overlap) * 10
            reasons.append(
                f"filename_token_overlap={len(filename_overlap)}"
            )

        imported_symbol_overlap = (
            task_tokens & _symbol_tokens(imported_symbols)
        )

        if imported_symbol_overlap:
            score += len(imported_symbol_overlap) * 5
            reasons.append(
                "imported_symbol_token_overlap="
                f"{len(imported_symbol_overlap)}"
            )

        if imported_symbols:
            score += min(len(imported_symbols), 5)
            reasons.append(
                f"seed_imported_symbols={len(imported_symbols)}"
            )

        domain = _dependency_domain(module)

        if domain != "__root__":
            score += 3
            reasons.append(
                f"subpackage_domain={domain}"
            )

        penalty, reason = _version_penalty(record)
        score += penalty

        if reason:
            reasons.append(reason)

        ranked.append(
            RankedFile(
                path=record.path,
                module=record.module,
                score=score,
                reasons=tuple(reasons),
            )
        )

    ranked.sort(
        key=lambda item: (
            -item.score,
            item.path,
        )
    )

    if len(ranked) <= limit:
        return tuple(ranked)

    # Preserve some package-topology diversity so a group of
    # root-level modules cannot consume the whole context budget.
    selected: list[RankedFile] = []
    selected_paths: set[str] = set()

    best_by_domain: dict[str, RankedFile] = {}

    for item in ranked:
        domain = _dependency_domain(item.module)

        if domain == "__root__":
            continue

        if domain not in best_by_domain:
            best_by_domain[domain] = item

    structural = sorted(
        best_by_domain.values(),
        key=lambda item: (
            -item.score,
            item.path,
        ),
    )

    structural_budget = min(
        len(structural),
        max(1, limit // 2),
    )

    for item in structural[:structural_budget]:
        selected.append(item)
        selected_paths.add(item.path)

    for item in ranked:
        if len(selected) >= limit:
            break

        if item.path in selected_paths:
            continue

        selected.append(item)
        selected_paths.add(item.path)

    selected.sort(
        key=lambda item: (
            -item.score,
            item.path,
        )
    )

    return tuple(selected)


def rank_direct_consumers(
    task_text: str,
    seed: FileRecord,
    repository: RepositoryIndex,
    *,
    limit: int = 4,
) -> tuple[RankedFile, ...]:
    task_tokens = _tokens(task_text)
    ranked: list[RankedFile] = []

    for record in repository.source_records:
        if record.path == seed.path:
            continue

        imported_symbols = {
            item.symbol
            for item in record.imports
            if item.module == seed.module and item.symbol
        }

        imports_seed_module = any(
            item.module == seed.module
            for item in record.imports
        )

        if not imports_seed_module:
            continue

        score = 20
        reasons = ["direct_seed_importer"]

        filename_overlap = task_tokens & _stem_tokens(record)

        if filename_overlap:
            score += len(filename_overlap) * 10
            reasons.append(
                f"filename_token_overlap={len(filename_overlap)}"
            )

        symbol_overlap = (
            task_tokens & _symbol_tokens(imported_symbols)
        )

        if symbol_overlap:
            score += len(symbol_overlap) * 5
            reasons.append(
                f"imported_symbol_token_overlap={len(symbol_overlap)}"
            )

        if imported_symbols:
            score += min(len(imported_symbols), 6)
            reasons.append(
                f"seed_symbols_imported={len(imported_symbols)}"
            )

        penalty, reason = _version_penalty(record)
        score += penalty

        if reason:
            reasons.append(reason)

        ranked.append(
            RankedFile(
                path=record.path,
                module=record.module,
                score=score,
                reasons=tuple(reasons),
            )
        )

    ranked.sort(
        key=lambda item: (
            -item.score,
            item.path,
        )
    )

    return tuple(ranked[:limit])


def rank_direct_tests(
    task_text: str,
    seed: FileRecord,
    repository: RepositoryIndex,
    *,
    limit: int = 6,
) -> tuple[RankedFile, ...]:
    task_tokens = _tokens(task_text)
    ranked: list[RankedFile] = []

    for record in repository.test_records:
        imported_symbols = {
            item.symbol
            for item in record.imports
            if item.module == seed.module and item.symbol
        }

        imports_seed_module = any(
            item.module == seed.module
            for item in record.imports
        )

        if not imports_seed_module:
            continue

        score = 25
        reasons = ["direct_test_of_seed"]

        filename_overlap = task_tokens & _stem_tokens(record)

        if filename_overlap:
            score += len(filename_overlap) * 15
            reasons.append(
                f"filename_token_overlap={len(filename_overlap)}"
            )

        symbol_overlap = (
            task_tokens & _symbol_tokens(imported_symbols)
        )

        if symbol_overlap:
            score += len(symbol_overlap) * 5
            reasons.append(
                f"imported_symbol_token_overlap={len(symbol_overlap)}"
            )

        if imported_symbols:
            score += min(len(imported_symbols), 5)
            reasons.append(
                f"seed_symbols_imported={len(imported_symbols)}"
            )

        penalty, reason = _version_penalty(record)
        score += penalty

        if reason:
            reasons.append(reason)

        ranked.append(
            RankedFile(
                path=record.path,
                module=record.module,
                score=score,
                reasons=tuple(reasons),
            )
        )

    ranked.sort(
        key=lambda item: (
            -item.score,
            item.path,
        )
    )

    return tuple(ranked[:limit])
