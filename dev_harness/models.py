from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field


class TaskSpec(BaseModel):
    model_config = ConfigDict(frozen=True)

    text: str = Field(min_length=1)
    repo_root: Path
    read_only: bool = True


class SymbolInfo(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    kind: str


class ImportRef(BaseModel):
    model_config = ConfigDict(frozen=True)

    module: str
    symbol: str | None = None


class FileRecord(BaseModel):
    model_config = ConfigDict(frozen=True)

    path: str
    module: str
    is_test: bool
    symbols: tuple[SymbolInfo, ...] = ()
    imports: tuple[ImportRef, ...] = ()


class RepositoryIndexSummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    indexed_files: int
    source_files: int
    test_files: int
    parse_failures: int
    skipped_files: int
