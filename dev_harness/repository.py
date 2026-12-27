from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .ast_index import build_repository_index
from .models import FileRecord, RepositoryIndexSummary


@dataclass(frozen=True)
class RepositoryIndex:
    repo_root: Path
    records: tuple[FileRecord, ...]
    summary: RepositoryIndexSummary

    @classmethod
    def build(cls, repo_root: Path) -> "RepositoryIndex":
        root = repo_root.resolve()
        records, summary = build_repository_index(root)

        return cls(
            repo_root=root,
            records=records,
            summary=summary,
        )

    @property
    def source_records(self) -> tuple[FileRecord, ...]:
        return tuple(
            record
            for record in self.records
            if not record.is_test
        )

    @property
    def test_records(self) -> tuple[FileRecord, ...]:
        return tuple(
            record
            for record in self.records
            if record.is_test
        )

    def find_by_path(self, path: str) -> FileRecord | None:
        normalized = path.replace("\\", "/")

        for record in self.records:
            if record.path == normalized:
                return record

        return None

    def find_by_module(self, module: str) -> FileRecord | None:
        for record in self.records:
            if record.module == module:
                return record

        return None

    def find_symbol(self, symbol: str) -> tuple[FileRecord, ...]:
        result = []

        for record in self.records:
            if any(item.name == symbol for item in record.symbols):
                result.append(record)

        return tuple(result)
