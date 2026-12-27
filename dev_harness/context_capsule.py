from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, ConfigDict

from .repository import RepositoryIndex
from .retrieval import (
    RankedFile,
    rank_direct_consumers,
    rank_direct_dependencies,
    rank_direct_tests,
)
from .seed_resolver import SeedCandidate, resolve_seed
from .selection import select_current_first


class ContextAuthority(BaseModel):
    model_config = ConfigDict(frozen=True)

    path: str
    reason: str


class ContextCapsule(BaseModel):
    model_config = ConfigDict(frozen=True)

    task_text: str
    seed: SeedCandidate

    dependencies: tuple[RankedFile, ...]
    consumers: tuple[RankedFile, ...]
    tests: tuple[RankedFile, ...]
    authorities: tuple[ContextAuthority, ...]

    selected_paths: tuple[str, ...]

    candidate_count: int
    selected_count: int

    read_only: bool = True
    graph_depth: int = 1


DEFAULT_AUTHORITIES = (
    (
        "KOYORI_KEY_SOURCE_READING_INDEX.md",
        "current source-reading authority",
    ),
    (
        "automation_studio/architecture_guard.py",
        "architecture boundary authority",
    ),
    (
        "CURRENT_CORE_ROADMAP_AND_HANDOFF.md",
        "current core roadmap authority",
    ),
)


def _existing_authorities(
    repo_root: Path,
) -> tuple[ContextAuthority, ...]:
    result = []

    for path, reason in DEFAULT_AUTHORITIES:
        if (repo_root / path).exists():
            result.append(
                ContextAuthority(
                    path=path,
                    reason=reason,
                )
            )

    return tuple(result)


def build_context_capsule(
    task_text: str,
    repository: RepositoryIndex,
    *,
    dependency_limit: int = 6,
    consumer_limit: int = 4,
    test_limit: int = 6,
) -> ContextCapsule:
    seed_resolution = resolve_seed(
        task_text,
        repository,
        limit=10,
    )

    if seed_resolution.selected is None:
        raise ValueError(
            f"CONTEXT_SEED_NOT_RESOLVED: {task_text}"
        )

    seed_record = repository.find_by_path(
        seed_resolution.selected.path
    )

    if seed_record is None:
        raise ValueError(
            "CONTEXT_SEED_RECORD_NOT_FOUND: "
            f"{seed_resolution.selected.path}"
        )

    # Retrieve a broad one-hop candidate set first.
    # Dependencies use their final budget here because
    # rank_direct_dependencies owns package-topology diversity.
    # Broad retrieval followed by generic current-first trimming
    # would erase that structural coverage.
    dependency_candidates = rank_direct_dependencies(
        task_text,
        seed_record,
        repository,
        limit=dependency_limit,
    )

    consumer_candidates = rank_direct_consumers(
        task_text,
        seed_record,
        repository,
        limit=50,
    )

    test_candidates = rank_direct_tests(
        task_text,
        seed_record,
        repository,
        limit=50,
    )

    # Then apply current-first context budgeting.
    dependencies = select_current_first(
        dependency_candidates,
        limit=dependency_limit,
        max_versionish=1,
    )

    consumers = select_current_first(
        consumer_candidates,
        limit=consumer_limit,
        max_versionish=1,
    )

    tests = select_current_first(
        test_candidates,
        limit=test_limit,
        max_versionish=2,
    )

    authorities = _existing_authorities(
        repository.repo_root
    )

    ordered_paths = [
        seed_resolution.selected.path,
        *(item.path for item in dependencies),
        *(item.path for item in consumers),
        *(item.path for item in tests),
        *(item.path for item in authorities),
    ]

    selected_paths = tuple(dict.fromkeys(ordered_paths))

    return ContextCapsule(
        task_text=task_text,
        seed=seed_resolution.selected,
        dependencies=dependencies,
        consumers=consumers,
        tests=tests,
        authorities=authorities,
        selected_paths=selected_paths,
        candidate_count=len(repository.records),
        selected_count=len(selected_paths),
    )
