from dev_harness.seed_resolver import resolve_seed


def test_seed_resolver_finds_canonical_application_run_service(repo_index):
    result = resolve_seed(
        "检查 canonical application dry-run input materialization",
        repo_index,
    )

    assert result.selected is not None

    assert (
        result.selected.path
        == "automation_studio/canonical_application_run_service.py"
    )

    assert result.selected.score > 0


def test_seed_resolver_finds_resident_application_host(repo_index):
    result = resolve_seed(
        "检查 resident application host 的生命周期入口",
        repo_index,
    )

    assert result.selected is not None

    assert (
        result.selected.path
        == "automation_studio/resident_application_host.py"
    )


def test_seed_resolver_primary_candidates_are_not_tests(repo_index):
    result = resolve_seed(
        "canonical application run",
        repo_index,
    )

    assert result.candidates

    assert all(
        not candidate.path.startswith("tests/")
        for candidate in result.candidates
    )


def test_seed_resolver_is_deterministic(repo_index):
    first = resolve_seed(
        "检查 canonical application dry-run input materialization",
        repo_index,
    )

    second = resolve_seed(
        "检查 canonical application dry-run input materialization",
        repo_index,
    )

    assert first == second
