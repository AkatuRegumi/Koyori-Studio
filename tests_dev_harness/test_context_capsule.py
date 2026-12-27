from dev_harness.context_capsule import build_context_capsule


TASK = "检查 canonical application dry-run input materialization"


def test_context_capsule_resolves_expected_seed(repo_index):
    capsule = build_context_capsule(
        TASK,
        repo_index,
    )

    assert (
        capsule.seed.path
        == "automation_studio/canonical_application_run_service.py"
    )


def test_context_capsule_finds_exact_task_test(repo_index):
    capsule = build_context_capsule(
        TASK,
        repo_index,
    )

    paths = {
        item.path
        for item in capsule.tests
    }

    assert (
        "tests/test_canonical_application_dry_run_input_materialization.py"
        in paths
    )


def test_context_capsule_contains_runtime_dependency(repo_index):
    capsule = build_context_capsule(
        TASK,
        repo_index,
    )

    dependency_modules = {
        item.module
        for item in capsule.dependencies
    }

    assert (
        "automation_studio.runtime_plan.run_control"
        in dependency_modules
    )


def test_context_capsule_has_hard_file_budget(repo_index):
    capsule = build_context_capsule(
        TASK,
        repo_index,
    )

    assert capsule.selected_count <= 20


def test_context_capsule_excludes_historical_snapshots(repo_index):
    capsule = build_context_capsule(
        TASK,
        repo_index,
    )

    assert all(
        "historical_snapshots" not in path
        for path in capsule.selected_paths
    )


def test_context_capsule_is_read_only_and_depth_one(repo_index):
    capsule = build_context_capsule(
        TASK,
        repo_index,
    )

    assert capsule.read_only is True
    assert capsule.graph_depth == 1


def test_context_capsule_is_deterministic(repo_index):
    first = build_context_capsule(
        TASK,
        repo_index,
    )

    second = build_context_capsule(
        TASK,
        repo_index,
    )

    assert first == second
