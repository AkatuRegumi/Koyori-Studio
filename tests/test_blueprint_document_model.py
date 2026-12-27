from pathlib import Path

from automation_studio.blueprint_v2 import make_blank_project
from automation_studio.ui_qt.documents import BlueprintDocument, CanvasViewState, normalize_document_path


def test_document_keeps_editor_state_outside_blueprint_payload(tmp_path: Path) -> None:
    project = make_blank_project()
    document = BlueprintDocument(project=project, project_path=tmp_path / "A.blueprint_v2.json", dirty=True, untitled_index=2)
    document.selected_node_ids = ["start"]
    document.last_recognition_result = {"node_id": "start", "matched": True}
    document.view_state = CanvasViewState(scale=1.5, center_x=120, center_y=-40, selected_node_ids=["start"])

    assert document.project is project
    assert document.tab_title() == "A.blueprint_v2.json *"
    assert document.tab_title(running=True) == "▶ A.blueprint_v2.json *"
    assert "selected_node_ids" not in project.to_dict()
    assert document.view_state.to_dict()["scale"] == 1.5
    assert document.last_recognition_result["node_id"] == "start"


def test_normalize_document_path_is_case_and_separator_stable(tmp_path: Path) -> None:
    left = normalize_document_path(tmp_path / "Folder" / "Demo.JSON")
    right = normalize_document_path(str(tmp_path / "folder" / "demo.json").replace("/", "\\"))
    assert left == right


def test_canvas_view_state_round_trip_is_detached_from_input_payload() -> None:
    payload = {
        "scale": 1.75,
        "center_x": 33.5,
        "center_y": -18.25,
        "selected_node_ids": ["a", "b"],
        "selected_edge_ids": ["edge_1"],
        "selected_group_id": "group_1",
    }
    state = CanvasViewState.from_dict(payload)
    payload["selected_node_ids"].append("mutated")

    assert state.to_dict() == {
        "scale": 1.75,
        "center_x": 33.5,
        "center_y": -18.25,
        "selected_node_ids": ["a", "b"],
        "selected_edge_ids": ["edge_1"],
        "selected_group_id": "group_1",
    }
