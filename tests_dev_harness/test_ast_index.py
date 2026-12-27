def test_repository_index_finds_canonical_application_service(repo_index):
    target = repo_index.find_by_path(
        "automation_studio/canonical_application_run_service.py"
    )

    assert target is not None

    symbol_names = {
        symbol.name
        for symbol in target.symbols
    }

    assert "CanonicalApplicationRunService" in symbol_names
    assert "run_canonical_application" in symbol_names

    assert repo_index.summary.indexed_files > 0
    assert repo_index.summary.source_files > 0
    assert repo_index.summary.test_files > 0


def test_repository_index_captures_runtime_plan_dependency(repo_index):
    target = repo_index.find_by_path(
        "automation_studio/canonical_application_run_service.py"
    )

    assert target is not None

    imports = {
        (item.module, item.symbol)
        for item in target.imports
    }

    assert (
        "automation_studio.runtime_plan.run_control",
        "RunControl",
    ) in imports


def test_repository_index_excludes_historical_snapshots(repo_index):
    assert all(
        "historical_snapshots" not in record.path
        for record in repo_index.records
    )
