from __future__ import annotations

import ast
from pathlib import Path
from typing import Any


SOURCE = Path("automation_studio/ui_qt/panels/runtime_debug_panel.py")
MAIN_WINDOW_SOURCE = Path("automation_studio/ui_qt/main_window.py")


def _method_node() -> tuple[str, ast.FunctionDef]:
    text = SOURCE.read_text(encoding="utf-8")
    tree = ast.parse(text)
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "_build_worker_eligibility_surface_text":
            return text, node
    raise AssertionError("_build_worker_eligibility_surface_text not found")


def _method_source() -> str:
    text, node = _method_node()
    return ast.get_source_segment(text, node) or ""


def _load_isolated_method():
    _, node = _method_node()
    module = ast.Module(body=[node], type_ignores=[])
    ast.fix_missing_locations(module)
    namespace: dict[str, Any] = {"Path": Path, "Any": Any}
    exec(compile(module, str(SOURCE), "exec"), namespace)
    return namespace["_build_worker_eligibility_surface_text"]


def test_worker_eligibility_coordinate_focus_reads_declared_debug_surface_summary() -> None:
    method = _method_source()

    assert "debug_surface_json" not in method
    assert 'isinstance(debug_surface_summary, dict)' in method
    assert 'debug_surface_summary.get("headless_template_coordinate_focus", [])' in method
    assert "debug_surface_summary.headless_template_coordinate_focus" in method


def test_worker_eligibility_coordinate_focus_executes_without_name_error(tmp_path: Path) -> None:
    method = _load_isolated_method()
    summary = {
        "headless_template_coordinate_focus": [
            {
                "node_id": "template_match",
                "provider": "screen_mss_headless",
                "center": {"x": 359, "y": 215},
                "region_offset": {"x": 320, "y": 180},
                "coordinate_contract": "screen_center_from_frame_region_offset_v0_1",
            }
        ]
    }

    text = method(None, tmp_path, "", {}, summary)

    assert "debug_surface_summary.headless_template_coordinate_focus" in text
    assert "node=template_match" in text
    assert "provider=screen_mss_headless" in text
    assert "center=(359,215)" in text
    assert "offset=(320,180)" in text


def test_worker_eligibility_action_target_focus_does_not_shadow_worker_focus(tmp_path: Path) -> None:
    method = _load_isolated_method()
    summary = {
        "worker_eligibility_focus": [
            {
                "worker_eligible": False,
                "worker_boundary_contract": "runtime_worker_boundary_v0_1",
                "fallback_reason": "capture_service_required",
            }
        ]
    }
    action_target = {
        "focus": {
            "target_xy": {"x": 359, "y": 215},
            "input_xy": {"x": 359, "y": 215},
            "input_backend": "dry_run",
            "input_dry_run": True,
            "real_input_enabled": False,
            "provider": "screen_mss_headless",
        }
    }

    text = method(
        None,
        tmp_path,
        "",
        {},
        summary,
        headless_template_action_target_json=action_target,
    )

    assert "Debug Surface focus" in text
    assert "boundary=runtime_worker_boundary_v0_1" in text
    assert "backend=dry_run" in text


def _load_isolated_named_method(name: str):
    text = SOURCE.read_text(encoding="utf-8")
    tree = ast.parse(text)
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == name:
            node.decorator_list = []
            module = ast.Module(body=[node], type_ignores=[])
            ast.fix_missing_locations(module)
            namespace: dict[str, Any] = {"Path": Path, "Any": Any}
            exec(compile(module, str(SOURCE), "exec"), namespace)
            return namespace[name]
    raise AssertionError(f"{name} not found")


def test_runtime_recognition_surface_exposes_real_multitemplate_evidence() -> None:
    method = _load_isolated_named_method("_build_runtime_recognition_surface_text")
    recognition = {
        "schema_version": "debug_artifacts_v1",
        "items": [
            {
                "node_id": "wait_multi_template_match",
                "op": "wait_multi_template_match",
                "matched": True,
                "score": 0.9956,
                "threshold": 0.85,
                "evidence_origin": "real_capture",
                "headless_runtime_provider": "screen_mss_headless",
                "matched_template": "merchant",
                "matched_index": 1,
                "selection_mode": "priority_then_score",
                "wait_attempts": 12,
                "wait_matched_at": 12,
                "wait_timeout": False,
                "wait_outcome": "found",
                "candidates": [
                    {
                        "index": 0,
                        "name": "item",
                        "resource_id": "template_image_2",
                        "matched": False,
                        "score": 0.4312,
                        "threshold": 0.85,
                        "priority": 0,
                        "candidate_source": "resource_binding",
                    },
                    {
                        "index": 1,
                        "name": "merchant",
                        "resource_id": "template_image_3",
                        "matched": True,
                        "score": 0.9956,
                        "threshold": 0.85,
                        "priority": 1,
                        "candidate_source": "resource_binding",
                    },
                ],
            }
        ],
    }
    targets = {
        "items": [
            {
                "node_id": "target_from_recognition",
                "source_kind": "headless_multi_template_match",
                "x": 640,
                "y": 360,
                "coordinate_space": "screen",
                "metadata": {
                    "evidence_origin": "real_capture",
                    "recognition": {
                        "matched_template": "merchant",
                        "matched_index": 1,
                    },
                },
            }
        ]
    }
    node_results = {
        "items": [
            {
                "node_id": "click_target",
                "input_result": {
                    "action": "mouse_click",
                    "backend": "dry_run",
                    "dry_run": True,
                    "real_input_enabled": False,
                    "ok": True,
                },
            }
        ]
    }

    text = method(recognition, targets, node_results)

    assert "origin=real_capture" in text
    assert "provider=screen_mss_headless" in text
    assert "matched_template=merchant matched_index=1" in text
    assert "wait_attempts=12 wait_matched_at=12 wait_timeout=False wait_outcome=found" in text
    assert "[0] name=item resource=template_image_2 matched=False score=0.4312" in text
    assert "[1] name=merchant resource=template_image_3 matched=True score=0.9956" in text
    assert "source=headless_multi_template_match" in text
    assert "dry_run=True real_input=False ok=True" in text


def test_qt_canonical_result_projection_keeps_runner_evidence_maps() -> None:
    source = MAIN_WINDOW_SOURCE.read_text(encoding="utf-8")
    tree = ast.parse(source)
    method_source = ""
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "_handle_runtime_worker_finished":
            method_source = ast.get_source_segment(source, node) or ""
            break
    assert method_source
    for key in (
        '"visited"',
        '"recognition_results"',
        '"action_targets"',
        '"input_results"',
        '"data_outputs"',
        '"run_control"',
    ):
        assert key in method_source
    assert 'getattr(result, "recognition_results", {})' in method_source
    assert 'getattr(result, "action_targets", {})' in method_source
    assert 'getattr(result, "input_results", {})' in method_source


def test_runtime_debug_loader_projects_recognition_artifact_into_recognition_tabs() -> None:
    source = SOURCE.read_text(encoding="utf-8")
    tree = ast.parse(source)
    method_source = ""
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "load_debug_surface_from_dir":
            method_source = ast.get_source_segment(source, node) or ""
            break
    assert method_source
    assert "recognition_results.json" in method_source
    assert "self.recognition_json_text.setPlainText" in method_source
    assert "self._build_runtime_recognition_surface_text" in method_source
