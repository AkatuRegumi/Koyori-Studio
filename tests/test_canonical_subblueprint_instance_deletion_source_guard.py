from __future__ import annotations

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_canvas_delete_contract_includes_canonical_instances() -> None:
    for relative in (
        "automation_studio/ui_qt/canvas/graph_canvas.py",
        "automation_studio/ui_qt/canvas/graph_canvas_input_profile.py",
    ):
        text = (ROOT / relative).read_text(encoding="utf-8")
        assert "instance_delete_requested = Signal(str)" in text
        assert "graph_objects_delete_requested = Signal(object, object, object)" in text
        assert "instance_ids = self.selected_instance_ids()" in text
        assert "self.instance_delete_requested.emit(instance_ids[0])" in text
        assert "self.graph_objects_delete_requested.emit(node_ids, instance_ids, edge_ids)" in text


def test_mainwindow_routes_and_deletes_instances_without_deleting_definitions() -> None:
    text = (ROOT / "automation_studio/ui_qt/main_window.py").read_text(encoding="utf-8")
    assert "canvas.instance_delete_requested.connect(route(self._delete_subblueprint_instance))" in text
    assert "canvas.graph_objects_delete_requested.connect(route(self._delete_many_graph_objects))" in text
    assert "def _delete_subblueprint_instance(self, instance_id: str)" in text
    assert "self.project.subblueprint_instances = [" in text
    assert "子蓝图定义引用和定义文件会保留" in text
