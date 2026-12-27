from dev_harness.context_capsule import build_context_capsule
from dev_harness.materializer import materialize_context
from dev_harness.selection import is_versionish_path


TASK = "检查 canonical application dry-run input materialization"


def test_current_first_consumer_budget(repo_index):
    capsule = build_context_capsule(TASK, repo_index)

    versionish = [
        item
        for item in capsule.consumers
        if is_versionish_path(item.path)
    ]

    assert len(versionish) <= 1


def test_current_first_test_budget(repo_index):
    capsule = build_context_capsule(TASK, repo_index)

    versionish = [
        item
        for item in capsule.tests
        if is_versionish_path(item.path)
    ]

    assert len(versionish) <= 2


def test_materializer_keeps_hard_total_budget(repo_index):
    capsule = build_context_capsule(TASK, repo_index)

    materialized = materialize_context(
        capsule,
        repo_index,
        total_char_budget=60000,
        per_file_char_budget=7000,
    )

    assert materialized.total_chars <= 60000


def test_materializer_contains_seed(repo_index):
    capsule = build_context_capsule(TASK, repo_index)
    materialized = materialize_context(capsule, repo_index)

    paths = {
        section.path
        for section in materialized.sections
    }

    assert (
        "automation_studio/canonical_application_run_service.py"
        in paths
    )


def test_materializer_contains_exact_task_test(repo_index):
    capsule = build_context_capsule(TASK, repo_index)
    materialized = materialize_context(capsule, repo_index)

    paths = {
        section.path
        for section in materialized.sections
    }

    assert (
        "tests/test_canonical_application_dry_run_input_materialization.py"
        in paths
    )
