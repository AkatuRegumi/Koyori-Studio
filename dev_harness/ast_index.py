from __future__ import annotations

import ast
import os
import tokenize
from io import BytesIO
from pathlib import Path

from .models import (
    FileRecord,
    ImportRef,
    RepositoryIndexSummary,
    SymbolInfo,
)


DEFAULT_EXCLUDED_PARTS = frozenset(
    {
        "__pycache__",
        "historical_snapshots",
        ".venv",
        ".venv-harness",
        ".venv-training",
    }
)


def _allowed(path: Path) -> bool:
    return not any(part in DEFAULT_EXCLUDED_PARTS for part in path.parts)


def _module_name(repo_root: Path, path: Path) -> str:
    relative = path.relative_to(repo_root)

    parts = list(relative.with_suffix("").parts)

    if parts and parts[-1] == "__init__":
        parts = parts[:-1]

    return ".".join(parts)


def _public_symbols(tree: ast.AST) -> tuple[SymbolInfo, ...]:
    result: list[SymbolInfo] = []

    for node in getattr(tree, "body", ()):
        if isinstance(node, ast.ClassDef) and not node.name.startswith("_"):
            result.append(SymbolInfo(name=node.name, kind="class"))

        elif isinstance(node, ast.AsyncFunctionDef) and not node.name.startswith("_"):
            result.append(SymbolInfo(name=node.name, kind="async_function"))

        elif isinstance(node, ast.FunctionDef) and not node.name.startswith("_"):
            result.append(SymbolInfo(name=node.name, kind="function"))

    return tuple(result)


def _internal_imports(tree: ast.AST) -> tuple[ImportRef, ...]:
    result: list[ImportRef] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("automation_studio"):
                    result.append(
                        ImportRef(
                            module=alias.name,
                            symbol=None,
                        )
                    )

        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""

            if module.startswith("automation_studio"):
                for alias in node.names:
                    result.append(
                        ImportRef(
                            module=module,
                            symbol=alias.name,
                        )
                    )

    # deterministic + duplicate-free
    unique = {
        (item.module, item.symbol): item
        for item in result
    }

    return tuple(
        unique[key]
        for key in sorted(
            unique,
            key=lambda item: (item[0], item[1] or ""),
        )
    )


def read_python_tree(path: Path) -> tuple[bytes, ast.Module | None, dict | None]:
    """Shared non-executing parser, including bounded failure locations.

    Never import the scanned module or include its source line in diagnostics.
    The legacy index and the detailed capability-map index use this same parser.
    """
    try:
        data = path.read_bytes()
    except OSError as exc:
        return b"", None, {"code": "READ_ERROR", "error_type": type(exc).__name__}
    try:
        encoding, _ = tokenize.detect_encoding(BytesIO(data).readline)
        tree = ast.parse(data.decode(encoding), filename=path.name)
        return data, tree, None
    except (UnicodeError, SyntaxError, LookupError) as exc:
        return data, None, {
            "code": "PARSE_ERROR", "error_type": type(exc).__name__,
            "line": getattr(exc, "lineno", None), "column": getattr(exc, "offset", None),
        }


SOURCE_SUFFIXES = frozenset({
    ".py", ".pyi", ".c", ".cc", ".cpp", ".h", ".hpp", ".cu", ".rs",
    ".js", ".jsx", ".ts", ".tsx", ".html", ".ps1", ".bat", ".cmd", ".sh", ".cmake",
})
AUDIT_EXCLUDED_DIRS = DEFAULT_EXCLUDED_PARTS | frozenset({
    ".git", ".dev_harness", ".pytest_cache", ".mypy_cache", ".ruff_cache",
    "venv", "env", "ocr_env", "node_modules", "site-packages", "dist", "build",
    "runs", "run_outputs", "artifacts", "resident_state", "conversation_sessions",
    "generated_blueprints", "training_runs", "wandb", "model_cache", ".cache",
    "assets", "pilot_assets", ".aws", ".codex", ".agents",
})


def discover_audit_sources(
    repo_root: Path, *, excluded_paths: tuple[str, ...] = (),
) -> tuple[tuple[Path, ...], tuple[dict, ...]]:
    """Inventory current tracked AND untracked source, not just Git HEAD.

    Opaque excluded directories are reported without claiming a file count.
    Native/script files remain visible as unsupported-for-AST, not silently lost.
    Symlinks are not followed; neither private assets nor environments are crawled.
    """
    root = repo_root.resolve()
    files, excluded = [], []
    ignored_suffix_counts: dict[str, int] = {}
    def inaccessible(error: OSError) -> None:
        try:
            relative = Path(error.filename).relative_to(root).as_posix()
        except (TypeError, ValueError):
            relative = "<unresolved-directory>"
        excluded.append({"path": relative, "reason": "DIRECTORY_READ_FAILED",
                         "error_type": type(error).__name__, "descendant_count": None})
    def link_or_reparse(path: Path) -> bool:
        try:
            return path.is_symlink() or bool(getattr(path.lstat(), "st_file_attributes", 0) & 0x400)
        except OSError:
            return True  # Never follow an uninspectable link boundary.
    prefixes = tuple(p.replace("\\", "/").strip("/") for p in excluded_paths)
    def explicit(path: str) -> bool:
        return any(path == p or path.startswith(p + "/") for p in prefixes)
    for directory, dirs, names in os.walk(root, followlinks=False, onerror=inaccessible):
        parent = Path(directory)
        kept = []
        for name in sorted(dirs):
            path = parent / name
            relative = path.relative_to(root).as_posix()
            reason = ("SYMLINK_OR_REPARSE_NOT_FOLLOWED" if link_or_reparse(path) else
                      "GENERATED_OUTPUT" if explicit(relative) else
                      "ENVIRONMENT_PRIVATE_DATA_BUILD_OR_HISTORY" if (name in AUDIT_EXCLUDED_DIRS
                          or (path / "pyvenv.cfg").is_file() or name.startswith("pytest-of-")) else
                      "COMPILED_NATIVE_OUTPUT" if relative.startswith("native/") and name == "bin" else "")
            if reason:
                excluded.append({"path": relative, "reason": reason, "descendant_count": None})
            else:
                kept.append(name)
        dirs[:] = kept
        for name in sorted(names):
            path = parent / name
            relative = path.relative_to(root).as_posix()
            declaration = name.endswith((".blueprint_v2.json", ".learned_capability_manifest.json"))
            if path.suffix.lower() not in SOURCE_SUFFIXES and name != "CMakeLists.txt" and not declaration:
                suffix = path.suffix.lower() or "<no extension>"
                ignored_suffix_counts[suffix] = ignored_suffix_counts.get(suffix, 0) + 1
                continue
            if explicit(relative) or link_or_reparse(path):
                excluded.append({"path": relative, "reason": "OUTPUT_OR_SYMLINK_NOT_READ", "descendant_count": None})
            else:
                files.append(path)
    excluded.append({"path": "<non-source-file-types>", "reason": "OUTSIDE_DECLARED_SOURCE_SUFFIXES",
                     "descendant_count": sum(ignored_suffix_counts.values()),
                     "suffix_counts": dict(sorted(ignored_suffix_counts.items()))})
    return tuple(sorted(files, key=lambda p: p.relative_to(root).as_posix())), tuple(sorted(excluded, key=lambda r: r["path"]))


def build_repository_index(
    repo_root: Path,
) -> tuple[tuple[FileRecord, ...], RepositoryIndexSummary]:
    repo_root = repo_root.resolve()

    roots = (
        repo_root / "automation_studio",
        repo_root / "tests",
    )

    records: list[FileRecord] = []
    parse_failures = 0
    skipped_files = 0

    for base in roots:
        if not base.exists():
            continue

        for path in sorted(base.rglob("*.py")):
            if not _allowed(path):
                skipped_files += 1
                continue

            _data, tree, failure = read_python_tree(path)
            if failure is not None:
                parse_failures += 1
                continue

            relative = path.relative_to(repo_root)

            records.append(
                FileRecord(
                    path=relative.as_posix(),
                    module=_module_name(repo_root, path),
                    is_test=relative.parts[0] == "tests",
                    symbols=_public_symbols(tree),
                    imports=_internal_imports(tree),
                )
            )

    records.sort(key=lambda item: item.path)

    source_files = sum(not record.is_test for record in records)
    test_files = sum(record.is_test for record in records)

    summary = RepositoryIndexSummary(
        indexed_files=len(records),
        source_files=source_files,
        test_files=test_files,
        parse_failures=parse_failures,
        skipped_files=skipped_files,
    )

    return tuple(records), summary
