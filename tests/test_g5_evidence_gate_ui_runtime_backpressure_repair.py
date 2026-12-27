from __future__ import annotations

import ast
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load(name: str) -> dict:
    return json.loads((ROOT / "examples" / name).read_text(encoding="utf-8"))


def test_evidence_blueprints_fail_closed_and_keep_input_live_test_off_semantics() -> None:
    for name in (
        "g5_evidence_gate_wgc_ui.blueprint_v2.json",
        "g5_evidence_gate_dxgi_ui.blueprint_v2.json",
    ):
        project = _load(name)
        node_ids = {node["id"] for node in project["nodes"]}
        assert "failed" not in node_ids
        failure_edges = [
            edge for edge in project["edges"]
            if edge.get("src_port") == "failure"
        ]
        assert failure_edges == []
        assert "Input Live Test disabled" in project["settings"]["description"]
        assert project["settings"]["real_input"] is False


def test_qt_runtime_worker_has_latest_only_viewmodel_projection_budget() -> None:
    path = ROOT / "automation_studio" / "ui_qt" / "runtime_worker.py"
    source = path.read_text(encoding="utf-8")
    ast.parse(source)
    for marker in (
        "QT_VIEWMODEL_UI_MAX_HZ = 4.0",
        "QT_VIEWMODEL_EMIT_MIN_INTERVAL_SECONDS",
        "def _should_emit_view_model",
        "view.terminal or lifecycle_changed or interval_elapsed",
        "if self._should_emit_view_model(view)",
    ):
        assert marker in source
    assert "execute_canonical_application_run" in source
    assert "from automation_studio.runtime_plan.runner" not in source


def test_input_live_test_wording_does_not_imply_capture_authority() -> None:
    island = (ROOT / "automation_studio" / "ui_qt" / "widgets" / "runtime_command_island.py").read_text(encoding="utf-8")
    assert "输入实测：关闭" in island
    assert "输入实测：开启" in island
    assert "不控制真实截图或 GPU 识别" in island
    assert "CaptureTransport" in island


def test_capture_fault_event_preserves_stable_reason_and_separate_detail() -> None:
    source = (ROOT / "automation_studio" / "capture_backend_v2_runtime.py").read_text(encoding="utf-8")
    ast.parse(source)
    assert 'detail: str = ""' in source
    assert '"detail": self.detail' in source
    assert 'detail=error_detail' in source


def test_repaired_evidence_blueprints_compile_through_standard_runtime_plan_chain() -> None:
    from automation_studio.blueprint_v2.serializer import load_blueprint_v2
    from automation_studio.nodes.builtin import default_registry
    from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan

    for name in (
        "g5_evidence_gate_wgc_ui.blueprint_v2.json",
        "g5_evidence_gate_dxgi_ui.blueprint_v2.json",
    ):
        path = ROOT / "examples" / name
        plan = compile_blueprint_v2_to_runtime_plan(
            load_blueprint_v2(path),
            default_registry(),
            source_path=path,
        )
        assert plan.entry_node == "start"
        compiled_ids = {node.id for node in plan.nodes}
        assert "scene" in compiled_ids
        assert "failed" not in compiled_ids
