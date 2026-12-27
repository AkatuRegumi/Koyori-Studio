from pathlib import Path

import pytest

from dev_harness.repository import RepositoryIndex


ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="session")
def repo_index() -> RepositoryIndex:
    return RepositoryIndex.build(ROOT)
