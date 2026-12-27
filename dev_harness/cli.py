from __future__ import annotations

from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

from .context_capsule import build_context_capsule
from .repository import RepositoryIndex
from .seed_resolver import resolve_seed


app = typer.Typer(
    help="Koyori Development Harness (development-only, read-only by default).",
    no_args_is_help=True,
)

console = Console()


def _repo_root() -> Path:
    return Path.cwd().resolve()


@app.command()
def doctor() -> None:
    root = _repo_root()

    checks = {
        "repo_root": root,
        "automation_studio": (root / "automation_studio").exists(),
        "tests": (root / "tests").exists(),
        "architecture_guard": (
            root / "automation_studio" / "architecture_guard.py"
        ).exists(),
        "key_source_index": (
            root / "KOYORI_KEY_SOURCE_READING_INDEX.md"
        ).exists(),
    }

    table = Table(title="DH0 Harness Doctor")
    table.add_column("Check")
    table.add_column("Value")

    for key, value in checks.items():
        table.add_row(key, str(value))

    console.print(table)

    if not all(
        (
            checks["automation_studio"],
            checks["tests"],
            checks["architecture_guard"],
        )
    ):
        raise typer.Exit(code=1)

    console.print("[green]DH0_DOCTOR_OK[/green]")


@app.command("index")
def index_command(
    limit: int = typer.Option(12, min=1, max=100),
) -> None:
    repository = RepositoryIndex.build(_repo_root())
    summary = repository.summary

    console.print("\n[bold]Repository index summary[/bold]")
    console.print(f"indexed_files : {summary.indexed_files}")
    console.print(f"source_files  : {summary.source_files}")
    console.print(f"test_files    : {summary.test_files}")
    console.print(f"parse_failures: {summary.parse_failures}")
    console.print(f"skipped_files : {summary.skipped_files}")

    table = Table(
        title=f"First {min(limit, len(repository.records))} indexed files"
    )
    table.add_column("Path")
    table.add_column("Module")
    table.add_column("Symbols", justify="right")
    table.add_column("Imports", justify="right")

    for record in repository.records[:limit]:
        table.add_row(
            record.path,
            record.module,
            str(len(record.symbols)),
            str(len(record.imports)),
        )

    console.print(table)
    console.print("[green]DH0_INDEX_OK[/green]")


@app.command()
def inspect(
    task: str = typer.Argument(...),
    limit: int = typer.Option(10, min=1, max=50),
) -> None:
    repository = RepositoryIndex.build(_repo_root())

    result = resolve_seed(
        task,
        repository,
        limit=limit,
    )

    console.print(f"\n[bold]Task[/bold]\n{task}")

    if result.selected is None:
        console.print("[red]NO_SEED_RESOLVED[/red]")
        raise typer.Exit(code=2)

    console.print("\n[bold green]Selected seed[/bold green]")
    console.print(result.selected.path)
    console.print(f"score = {result.selected.score}")
    console.print(
        "reasons = " + ", ".join(result.selected.reasons)
    )

    table = Table(title="Seed candidates")
    table.add_column("Score", justify="right")
    table.add_column("Path")
    table.add_column("Reasons")

    for candidate in result.candidates:
        table.add_row(
            str(candidate.score),
            candidate.path,
            ", ".join(candidate.reasons),
        )

    console.print(table)
    console.print("[green]DH0_SEED_RESOLUTION_OK[/green]")


@app.command()
def capsule(
    task: str = typer.Argument(...),
    json_output: bool = typer.Option(
        False,
        "--json",
        help="Print the complete capsule as JSON.",
    ),
) -> None:
    repository = RepositoryIndex.build(_repo_root())

    result = build_context_capsule(
        task,
        repository,
    )

    if json_output:
        console.print_json(
            result.model_dump_json(indent=2)
        )
        return

    console.print(f"\n[bold]Task[/bold]\n{result.task_text}")

    console.print("\n[bold green]Seed[/bold green]")
    console.print(
        f"{result.seed.path}  score={result.seed.score}"
    )

    def render_ranked(title, items):
        table = Table(title=title)
        table.add_column("Score", justify="right")
        table.add_column("Path")
        table.add_column("Reasons")

        for item in items:
            table.add_row(
                str(item.score),
                item.path,
                ", ".join(item.reasons),
            )

        console.print(table)

    render_ranked(
        "Direct dependencies",
        result.dependencies,
    )

    render_ranked(
        "Direct consumers",
        result.consumers,
    )

    render_ranked(
        "Relevant tests",
        result.tests,
    )

    authority_table = Table(title="Authorities")
    authority_table.add_column("Path")
    authority_table.add_column("Reason")

    for item in result.authorities:
        authority_table.add_row(
            item.path,
            item.reason,
        )

    console.print(authority_table)

    console.print(
        f"\n[bold]Context budget[/bold] "
        f"{result.selected_count}/20 files"
    )

    console.print(
        f"Repository candidates: {result.candidate_count}"
    )

    console.print(
        "[green]DH0_CONTEXT_CAPSULE_OK[/green]"
    )


@app.command("capability-map")
def capability_map_command(
    output: Path = typer.Option(Path("docs/generated/product_capability_map"), help="Dedicated generated output directory."),
    previous: Path | None = typer.Option(None, help="Previous capability_graph.json for potential impact comparison."),
) -> None:
    """Index current source and evidence without starting product services."""
    from .capability_map import write_capability_map
    result = write_capability_map(_repo_root(), output, previous=previous)
    coverage = result["coverage"]
    console.print({"output": result["output"], "files": coverage["candidate_files"],
                   "python_ast": coverage["python_ast_parsed"], "features": result["features"],
                   "failures": len(coverage["failures"]), "catalog": result["catalog_status"],
                   "input_fingerprint": result["input_fingerprint"]})


@app.command("capability-query")
def capability_query_command(
    feature: str | None = typer.Option(None, help="Exact stable feature ID."),
    file: str | None = typer.Option(None, help="Repository-relative source file."),
    symbol: str | None = typer.Option(None, help="Exact qualified symbol within --file."),
    issue: str | None = typer.Option(None, help="P0 or CEND ID; current ledger references only."),
    category: str | None = typer.Option(None, help="Maintenance file classification."),
    limit: int = typer.Option(40, min=1, max=200),
    calls: bool = typer.Option(False, help="Read the full on-disk AST index locally; print only this file/symbol's bounded call references."),
    graph: Path = typer.Option(Path("docs/generated/product_capability_map/capability_graph.json")),
) -> None:
    """Small offline queries; never print or import the complete AST inventory."""
    import json
    from .capability_map_maintenance import query_map
    if sum(bool(value) for value in (feature, file, issue, category)) > 1 or (symbol and not file):
        raise typer.BadParameter("Choose one of --feature / --file [--symbol] / --issue / --category")
    data = json.loads(graph.read_text(encoding="utf-8"))
    result = query_map(data, feature=feature, path=file, symbol=symbol, issue=issue, category=category, limit=limit)
    if calls or (file and symbol and result.get('status')=='AMBIGUOUS_OR_MISSING_SYMBOL'):
        if not file:
            raise typer.BadParameter("--calls requires --file")
        from .capability_map_semantics import decoded_call_references, decoded_definitions
        index = json.loads(graph.with_name('source_index.json').read_text(encoding='utf-8'))
        if any(index['provenance'].get(key) != data['provenance'].get(key) for key in ('input_fingerprint','annotation_fingerprint','head')):
            raise typer.BadParameter('SOURCE_INDEX_SNAPSHOT_MISMATCH: regenerate the map before querying calls')
        record = next((row for row in index['files'] if row['path']==file), None)
        definitions = [row for row in decoded_definitions(index,record) if row['qualified_name']==symbol] if record and symbol else []
        if len(definitions)==1 and result.get('status')=='AMBIGUOUS_OR_MISSING_SYMBOL':
            result = query_map(data,path=file,limit=limit)
            result.update(resolved_symbol=definitions[0], symbol=symbol, direct_features=[],
                          qualification='EXACT_SYMBOL_LOCATED; FILE_LEVEL_POTENTIAL_IMPACT_ONLY')
        rows = decoded_call_references(index,record) if record and calls else []
        rows = [row for row in rows if not symbol or row[0]==symbol or row[0].startswith(symbol+'.')]
        result['exact_call_references'] = rows[:limit]
        result['exact_call_references_total'] = len(rows)
        result['call_columns'] = ['scope','expression','line','target_path','target_symbol_id','proof_or_unknown_reason']
    typer.echo(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    app()
