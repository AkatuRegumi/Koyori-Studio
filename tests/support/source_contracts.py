"""Lexical AST boundaries for product architecture tests, not text slicing."""

from __future__ import annotations

import ast
from collections.abc import Iterator
from pathlib import Path


def runner_sources() -> tuple[Path, ...]:
    """The entry point and every private part of the unique Runner."""
    package = Path(__file__).resolve().parents[2] / "automation_studio" / "runtime_plan"
    return (package / "runner.py", *sorted(package.glob("_runner_*.py")))


def runner_source_text() -> str:
    return "\n".join(path.read_text(encoding="utf-8") for path in runner_sources())


def qualified_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        owner = qualified_name(node.value)
        return f"{owner}.{node.attr}" if owner else ""
    return ""


def scope_nodes(node: ast.AST) -> Iterator[ast.AST]:
    """Exclude nested definitions, which own separate callbacks/authorities."""
    yield node
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        yield from scope_nodes(child)


def scope_calls(node: ast.AST) -> list[ast.Call]:
    return [item for item in scope_nodes(node) if isinstance(item, ast.Call)]


def call_names(node: ast.AST) -> set[str]:
    return {qualified_name(item.func) for item in scope_calls(node)} - {""}


def function_calling(source: str, *required_calls: str) -> ast.FunctionDef | ast.AsyncFunctionDef:
    """Find a callback by its public product operations, not its private name."""
    matches = [
        node
        for node in ast.walk(ast.parse(source))
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and set(required_calls) <= call_names(node)
    ]
    assert len(matches) == 1, (
        f"Expected one lexical callback for {required_calls}, found "
        f"{[(node.name, node.lineno) for node in matches]}"
    )
    return matches[0]


def keyword_values(call: ast.Call) -> dict[str, str]:
    assert all(keyword.arg is not None for keyword in call.keywords), "Unresolved **kwargs"
    return {keyword.arg: ast.unparse(keyword.value) for keyword in call.keywords}
