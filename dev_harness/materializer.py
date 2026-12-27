from __future__ import annotations

import re
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from .context_capsule import ContextCapsule
from .repository import RepositoryIndex


TOKEN_PATTERN = re.compile(r"[A-Za-z0-9]+")


class MaterializedSection(BaseModel):
    model_config = ConfigDict(frozen=True)

    path: str
    mode: str
    chars: int
    content: str


class MaterializedContext(BaseModel):
    model_config = ConfigDict(frozen=True)

    task_text: str
    sections: tuple[MaterializedSection, ...]
    selected_files: int
    total_chars: int
    char_budget: int


def _task_terms(task_text: str) -> tuple[str, ...]:
    terms = {
        item.lower()
        for item in TOKEN_PATTERN.findall(task_text)
        if len(item) >= 3
    }

    return tuple(sorted(terms))


def _merge_ranges(
    ranges: list[tuple[int, int]],
) -> list[tuple[int, int]]:
    if not ranges:
        return []

    ranges.sort()

    merged = [ranges[0]]

    for start, end in ranges[1:]:
        old_start, old_end = merged[-1]

        if start <= old_end + 1:
            merged[-1] = (
                old_start,
                max(old_end, end),
            )
        else:
            merged.append((start, end))

    return merged


def _snippet_text(
    text: str,
    task_text: str,
    *,
    max_chars: int,
) -> tuple[str, str]:
    if len(text) <= max_chars:
        return text, "full"

    lines = text.splitlines()
    terms = _task_terms(task_text)

    ranges: list[tuple[int, int]] = []

    # Always preserve some file-level orientation.
    ranges.append((0, min(len(lines), 70)))

    hit_count = 0

    for index, line in enumerate(lines):
        lowered = line.lower()

        if terms and any(term in lowered for term in terms):
            ranges.append(
                (
                    max(0, index - 6),
                    min(len(lines), index + 10),
                )
            )

            hit_count += 1

            if hit_count >= 16:
                break

    merged = _merge_ranges(ranges)

    chunks: list[str] = []
    used = 0

    for start, end in merged:
        header = f"\n# [lines {start + 1}-{end}]\n"
        body = "\n".join(lines[start:end])
        chunk = header + body + "\n"

        if used + len(chunk) > max_chars:
            remaining = max_chars - used

            if remaining > 0:
                chunks.append(chunk[:remaining])

            break

        chunks.append(chunk)
        used += len(chunk)

    return "".join(chunks), "snippets"


def materialize_context(
    capsule: ContextCapsule,
    repository: RepositoryIndex,
    *,
    total_char_budget: int = 60000,
    per_file_char_budget: int = 7000,
) -> MaterializedContext:
    sections: list[MaterializedSection] = []
    used = 0

    for relative_path in capsule.selected_paths:
        if used >= total_char_budget:
            break

        path = repository.repo_root / relative_path

        if not path.exists() or not path.is_file():
            continue

        try:
            text = path.read_text(
                encoding="utf-8",
                errors="replace",
            )
        except OSError:
            continue

        available = min(
            per_file_char_budget,
            total_char_budget - used,
        )

        if available <= 0:
            break

        content, mode = _snippet_text(
            text,
            capsule.task_text,
            max_chars=available,
        )

        section = MaterializedSection(
            path=relative_path,
            mode=mode,
            chars=len(content),
            content=content,
        )

        sections.append(section)
        used += section.chars

    return MaterializedContext(
        task_text=capsule.task_text,
        sections=tuple(sections),
        selected_files=len(sections),
        total_chars=used,
        char_budget=total_char_budget,
    )


def render_materialized_markdown(
    context: MaterializedContext,
) -> str:
    parts = [
        "# Koyori Development Harness Context\n",
        f"## Task\n\n{context.task_text}\n",
        (
            "## Context budget\n\n"
            f"- files: {context.selected_files}\n"
            f"- chars: {context.total_chars}/{context.char_budget}\n"
        ),
    ]

    for section in context.sections:
        parts.append(
            "\n---\n\n"
            f"## `{section.path}`\n\n"
            f"materialization: `{section.mode}`  \n"
            f"chars: `{section.chars}`\n\n"
            "```text\n"
            f"{section.content}\n"
            "```\n"
        )

    return "".join(parts)
