from pathlib import Path

import pytest

from automation_studio.blueprint_v2 import make_blank_project, make_minimal_demo_project
from automation_studio.ui_qt.documents import DocumentManager


def test_manager_tracks_active_document_and_close_replacement() -> None:
    manager = DocumentManager()
    first = manager.add_document(make_blank_project())
    second = manager.add_document(make_minimal_demo_project())

    assert manager.active_document.document_id == second.document_id
    manager.activate(first.document_id)
    assert manager.active_document.document_id == first.document_id

    manager.close(first.document_id)
    assert manager.active_document.document_id == second.document_id


def test_manager_deduplicates_open_paths(tmp_path: Path) -> None:
    manager = DocumentManager()
    path = tmp_path / "Demo.blueprint_v2.json"
    first = manager.add_document(make_blank_project(), project_path=path)
    duplicate = manager.add_document(make_minimal_demo_project(), project_path=Path(str(path).upper()))

    assert duplicate is first
    assert len(manager) == 1


def test_manager_rejects_path_collision_and_supports_ordering(tmp_path: Path) -> None:
    manager = DocumentManager()
    first = manager.add_document(make_blank_project(), project_path=tmp_path / "a.json")
    second = manager.add_document(make_blank_project(), project_path=tmp_path / "b.json")

    with pytest.raises(ValueError):
        manager.set_path(second.document_id, tmp_path / "A.JSON")

    manager.reorder([second.document_id, first.document_id])
    assert [document.document_id for document in manager.documents] == [second.document_id, first.document_id]


def test_manager_reorder_requires_each_document_exactly_once() -> None:
    manager = DocumentManager()
    first = manager.add_document(make_blank_project())
    second = manager.add_document(make_blank_project())

    with pytest.raises(ValueError):
        manager.reorder([first.document_id, first.document_id])
    with pytest.raises(ValueError):
        manager.reorder([first.document_id])

    assert [item.document_id for item in manager.documents] == [first.document_id, second.document_id]
