from __future__ import annotations

from pathlib import Path
from typing import Any

import cv2
import numpy as np
import pytest

from automation_studio.blueprint_runtime_product import (
    RuntimeServiceBundle,
    compile_saved_blueprint_product,
    run_compiled_blueprint_product,
)
from automation_studio.blueprint_v2 import (
    BlueprintV2Edge,
    BlueprintV2Node,
    BlueprintV2Project,
    load_blueprint_v2,
    save_blueprint_v2,
    validate_blueprint_v2,
)
from automation_studio.native_gpu_observer import _dispatch_multi_instance_gpu_color
from automation_studio.nodes import ParamSpec, default_registry
from automation_studio.nodes.execution_context import NodeExecutionContextAdmissionError
from automation_studio.nodes.param_validation import (
    explicit_float_param,
    explicit_int_param,
    validate_param_value_diagnostics,
)
from automation_studio.runner_managed_controller_task_v4210 import (
    RunnerManagedMoveToExecutor,
)
from automation_studio.runtime_plan import compile_blueprint_v2_to_runtime_plan
from automation_studio.runtime_plan.headless_multi_template_action_target import (
    _match_multi,
)
from automation_studio.runtime_plan.headless_template_probe import (
    FrameSnapshot,
    match_multi_template_on_headless_frame,
    match_template_on_headless_frame,
)
from automation_studio.runtime_plan.headless_template_runtime import (
    analyze_gated_headless_template_runtime_routing,
)
from automation_studio.runtime_plan.models import (
    RuntimeInputBinding,
    RuntimeNode,
    RuntimePlan,
    explicit_float_value,
    explicit_int_value,
)
from automation_studio.runtime_plan.run_control import RunControl
from automation_studio.runtime_plan.runner import (
    RuntimeProbeResult,
    run_minimal_runtime_plan,
)
from automation_studio.runtime_plan.yolo_runtime import build_yolo_backend_request
from automation_studio.scene_condition_evaluator import evaluate_scene_state_conditions
from automation_studio.semantic_real_toy_moveto_v4209 import SimulatedToyWorld
from automation_studio.ui_qt.widgets.guided_resource_editor import ObserverProfileTable
from automation_studio.unified_perception import (
    DeclarativeObserverProfile,
    RGB_COLOR_REGION_OBSERVER,
)


def _save_reopen_validate(tmp_path: Path, name: str, project: BlueprintV2Project) -> BlueprintV2Project:
    path = tmp_path / name
    save_blueprint_v2(project, path)
    reopened = load_blueprint_v2(path)
    validation = validate_blueprint_v2(reopened, default_registry())
    assert validation.ok, [d.to_dict() for d in validation.diagnostics]
    return reopened


def _make_formal_probe_condition_group_project() -> BlueprintV2Project:
    return BlueprintV2Project(
        name="p1_a1_formal_probe_condition_group",
        entry_node="start",
        nodes=[
            BlueprintV2Node(id="start", spec="core.start"),
            BlueprintV2Node(id="tpl_res", spec="resource.template_image", params={"path": "tpl.png"}),
            BlueprintV2Node(id="cap_src", spec="resource.capture_source", params={"source": "screen"}),
            BlueprintV2Node(
                id="tpl_probe",
                spec="vision.template_match",
                params={"threshold": 0.7, "mock_hit": True, "mock_score": 0.99},
            ),
            BlueprintV2Node(
                id="predicate",
                spec="condition.from_recognition",
                params={"min_score": 0.7, "require_match": True},
            ),
            BlueprintV2Node(
                id="cond",
                spec="logic.condition_group",
                params={
                    "evaluation_mode": "priority",
                    "case_1_enabled": True,
                    "case_1_name": "found_target",
                    "case_1_type": "bool",
                    "case_1_bool": False,
                    "case_1_mock_hit": True,
                    "case_1_mock_score": 0.99,
                },
            ),
            BlueprintV2Node(id="log_hit", spec="core.log", params={"message": "hit"}),
            BlueprintV2Node(id="log_miss", spec="core.log", params={"message": "miss"}),
        ],
        edges=[
            BlueprintV2Edge(id="e_start", kind="exec", src_node="start", src_port="success", dst_node="cond", dst_port="exec_in"),
            BlueprintV2Edge(id="e_tpl", kind="resource", src_node="tpl_res", src_port="template", dst_node="tpl_probe", dst_port="template"),
            BlueprintV2Edge(id="e_cap", kind="resource", src_node="cap_src", src_port="capture_source", dst_node="tpl_probe", dst_port="capture_source"),
            BlueprintV2Edge(id="e_pred_rec", kind="data", src_node="tpl_probe", src_port="result", dst_node="predicate", dst_port="recognition"),
            BlueprintV2Edge(id="e_cond_b", kind="data", src_node="predicate", src_port="result", dst_node="cond", dst_port="case_1_bool"),
            BlueprintV2Edge(id="e_case1", kind="exec", src_node="cond", src_port="case_1", dst_node="log_hit", dst_port="exec_in"),
            BlueprintV2Edge(id="e_none", kind="exec", src_node="cond", src_port="none_matched", dst_node="log_miss", dst_port="exec_in"),
        ],
    )


def _make_inline_mock_condition_group_project(case_type: str = "template_match") -> BlueprintV2Project:
    return BlueprintV2Project(
        name=f"p1_a1_inline_mock_{case_type}",
        entry_node="start",
        nodes=[
            BlueprintV2Node(id="start", spec="core.start"),
            BlueprintV2Node(
                id="cond",
                spec="logic.condition_group",
                params={
                    "case_1_enabled": True,
                    "case_1_name": "inline_case",
                    "case_1_type": case_type,
                    "case_1_min_score": 0.8,
                    "case_1_mock_hit": True,
                    "case_1_mock_score": 0.99,
                    "case_1_mock_x": 120,
                    "case_1_mock_y": 240,
                },
            ),
            BlueprintV2Node(id="log_hit", spec="core.log", params={"message": "hit"}),
            BlueprintV2Node(id="log_miss", spec="core.log", params={"message": "miss"}),
        ],
        edges=[
            BlueprintV2Edge(id="e_start", kind="exec", src_node="start", src_port="success", dst_node="cond", dst_port="exec_in"),
            BlueprintV2Edge(id="e_case1", kind="exec", src_node="cond", src_port="case_1", dst_node="log_hit", dst_port="exec_in"),
            BlueprintV2Edge(id="e_none", kind="exec", src_node="cond", src_port="none_matched", dst_node="log_miss", dst_port="exec_in"),
        ],
    )


def _make_scene_state_condition_group_project(*, hp_low_threshold: float = 0.30) -> BlueprintV2Project:
    return BlueprintV2Project(
        name="p1_a1_scene_state_condition_group",
        entry_node="start",
        nodes=[
            BlueprintV2Node(id="start", spec="core.start"),
            BlueprintV2Node(
                id="scene_src",
                spec="orchestrator.scene_state_source",
                params={"source_id": "scene_main", "required_fresh": True},
            ),
            BlueprintV2Node(
                id="scene_eval",
                spec="orchestrator.scene_condition_evaluator",
                params={"hp_low_threshold": hp_low_threshold},
            ),
            BlueprintV2Node(
                id="cond",
                spec="logic.condition_group",
                params={
                    "case_1_enabled": True,
                    "case_1_name": "scene_fresh",
                    "case_1_type": "expression",
                    "case_1_expression": "bool(last_scene_fresh)",
                },
            ),
            BlueprintV2Node(id="log_low", spec="core.log", params={"message": "low"}),
            BlueprintV2Node(id="log_ok", spec="core.log", params={"message": "ok"}),
        ],
        edges=[
            BlueprintV2Edge(id="e_s1", kind="exec", src_node="start", src_port="success", dst_node="scene_src", dst_port="exec_in"),
            BlueprintV2Edge(id="e_s2", kind="exec", src_node="scene_src", src_port="success", dst_node="scene_eval", dst_port="exec_in"),
            BlueprintV2Edge(id="e_d1", kind="data", src_node="scene_src", src_port="scene_state", dst_node="scene_eval", dst_port="scene_state"),
            BlueprintV2Edge(id="e_s3", kind="exec", src_node="scene_eval", src_port="success", dst_node="cond", dst_port="exec_in"),
            BlueprintV2Edge(id="e_c1", kind="exec", src_node="cond", src_port="case_1", dst_node="log_low", dst_port="exec_in"),
            BlueprintV2Edge(id="e_cn", kind="exec", src_node="cond", src_port="none_matched", dst_node="log_ok", dst_port="exec_in"),
        ],
    )


def test_a1_condition_group_real_observation_uses_formal_probe_and_ignores_mock(tmp_path: Path) -> None:
    _save_reopen_validate(tmp_path, "formal_probe_cond.json", _make_formal_probe_condition_group_project())
    compiled_product = compile_saved_blueprint_product(tmp_path / "formal_probe_cond.json")

    def _real_miss_probe(node: RuntimeNode, plan: RuntimePlan) -> RuntimeProbeResult:
        return RuntimeProbeResult(
            ok=True,
            matched=False,
            detail="real_capture_miss",
            recognition_result={
                "schema_version": "recognition_result_v1",
                "evidence_origin": "real_capture",
                "fresh": True,
                "ok": True,
                "matched": False,
                "hit": False,
                "score": 0.15,
                "source_node": node.id,
            },
        )

    miss_run = run_compiled_blueprint_product(
        compiled_product,
        services=RuntimeServiceBundle(probe_executor=_real_miss_probe),
    )
    assert miss_run.result.ok, miss_run.result.error
    assert "log_miss" in miss_run.result.visited
    assert "log_hit" not in miss_run.result.visited

    def _real_hit_probe(node: RuntimeNode, plan: RuntimePlan) -> RuntimeProbeResult:
        return RuntimeProbeResult(
            ok=True,
            matched=True,
            detail="real_capture_hit",
            recognition_result={
                "schema_version": "recognition_result_v1",
                "evidence_origin": "real_capture",
                "fresh": True,
                "ok": True,
                "matched": True,
                "hit": True,
                "score": 0.94,
                "point": {"x": 300, "y": 200},
                "center": {"x": 300, "y": 200},
                "source_node": node.id,
            },
        )

    hit_run = run_compiled_blueprint_product(
        compiled_product,
        services=RuntimeServiceBundle(probe_executor=_real_hit_probe),
    )
    assert hit_run.result.ok, hit_run.result.error
    assert "log_hit" in hit_run.result.visited
    assert "log_miss" not in hit_run.result.visited


def test_a1_scene_state_observation_isolates_inline_scene_params_under_real_observation(tmp_path: Path) -> None:
    reopened = _save_reopen_validate(tmp_path, "scene_cond.json", _make_scene_state_condition_group_project(hp_low_threshold=0.30))
    compiled_plan = compile_blueprint_v2_to_runtime_plan(reopened, default_registry())

    def _fresh_scene_provider(*, node: RuntimeNode, plan: RuntimePlan, run_control: RunControl) -> dict[str, Any]:
        return {
            "ok": True,
            "scene_state": {
                "schema_version": "scene_state_v0_1",
                "frame_id": "frame-101",
                "fresh": True,
                "observed_at_ms": 1000,
                "player": {"hp_ratio": 0.15, "position": {"x": 10.0, "y": 20.0}},
                "inventory": {"potion_available": True, "potion_cooldown_ready": True},
                "entities": [],
            },
            "detail": "real_scene_observed",
        }

    ok_run = run_minimal_runtime_plan(
        compiled_plan,
        scene_state_provider=_fresh_scene_provider,
        initial_variable_store={"last_scene_fresh": True},
    )
    assert ok_run.ok, ok_run.error
    assert ok_run.data_outputs["scene_eval"]["scene_fresh"] is True
    assert "use_potion" in [c["intent_kind"] for c in ok_run.data_outputs["scene_eval"]["candidates"]]

    # Unbound SceneConditionEvaluator with poisoned inline params.scene_state must NOT
    # treat inline mock scene_state as fresh under real observation mode.
    unbound_plan = RuntimePlan(
        project_name="unbound_scene_eval",
        entry_node="scene_eval",
        nodes=[
            RuntimeNode(
                id="scene_eval",
                op="scene_condition_evaluator",
                task_type="diagnostic",
                params={
                    "scene_state": {"fresh": True, "player": {"hp_ratio": 0.1}},
                    "hp_low_threshold": 0.3,
                },
            )
        ],
        edges=[],
        settings={"real_perception": True},
    )
    unbound_res = run_minimal_runtime_plan(unbound_plan)
    assert unbound_res.data_outputs["scene_eval"]["scene_fresh"] is False
    assert unbound_res.data_outputs["scene_eval"]["candidates"] == []
    assert "freshness" in str(unbound_res.data_outputs["scene_eval"]["result"]["detail"])


@pytest.mark.parametrize("case_type", ["template_match", "color_match"])
def test_a1_rejects_inline_mock_condition_group_in_real_observation_but_allows_dry_run_and_self_check(
    tmp_path: Path, case_type: str
) -> None:
    project = _make_inline_mock_condition_group_project(case_type=case_type)
    reopened = _save_reopen_validate(tmp_path, f"inline_{case_type}.json", project)
    compiled_product = compile_saved_blueprint_product(tmp_path / f"inline_{case_type}.json")
    compiled_plan = compile_blueprint_v2_to_runtime_plan(reopened, default_registry())

    # Product entrypoint refuses inline mock template/color ConditionGroup under real_perception/probe_executor
    with pytest.raises((ValueError, NodeExecutionContextAdmissionError)):
        run_compiled_blueprint_product(
            compiled_product,
            execution_settings={"real_perception": True},
        )

    # Direct minimal Runner under probe_executor or dry_run=False fails closed too
    def _unused_probe(node: RuntimeNode, plan: RuntimePlan) -> RuntimeProbeResult:
        raise AssertionError("inline mock condition_group must reject before probing")

    runner_blocked = run_minimal_runtime_plan(compiled_plan, probe_executor=_unused_probe)
    assert not runner_blocked.ok
    assert "CONDITION_GROUP_INLINE_MOCK_FORBIDDEN_IN_REAL_OBSERVATION" in runner_blocked.error

    dry_false_plan = compile_blueprint_v2_to_runtime_plan(reopened, default_registry())
    dry_false_plan.settings["dry_run"] = False
    dry_false_blocked = run_minimal_runtime_plan(dry_false_plan)
    assert not dry_false_blocked.ok
    assert "CONDITION_GROUP_INLINE_MOCK_FORBIDDEN_IN_REAL_OBSERVATION" in dry_false_blocked.error

    # Isolation boundary: dry-run demo mode & self_check keep working
    dry_run_ok = run_minimal_runtime_plan(compiled_plan)
    assert dry_run_ok.ok, dry_run_ok.error
    assert "log_hit" in dry_run_ok.visited

    self_check_ok = run_minimal_runtime_plan(compiled_plan, self_check=True)
    assert self_check_ok.ok, self_check_ok.error
    assert "log_hit" in self_check_ok.visited


def test_a1_rejects_missing_probe_and_mock_or_stale_recognition_and_target() -> None:
    # 1. Bound formal probe without probe_executor in real_perception fails closed
    bound_probe_plan = RuntimePlan(
        project_name="bound_probe_missing_executor",
        entry_node="cond",
        nodes=[
            RuntimeNode(id="tpl", op="template_match", task_type="probe", params={"mock_hit": True, "mock_score": 0.99}),
            RuntimeNode(
                id="cond",
                op="condition_group",
                task_type="branch",
                params={"case_1_enabled": True, "case_1_type": "bool"},
                input_bindings={"case_1_bool": RuntimeInputBinding(source_node="tpl", source_port="result", port="case_1_bool", source_type="recognition_result")},
            ),
        ],
        edges=[],
        settings={"real_perception": True},
    )
    missing_probe = run_minimal_runtime_plan(bound_probe_plan)
    assert not missing_probe.ok
    assert "CONDITION_REAL_PROBE_REQUIRED" in missing_probe.error

    # 2. Mock recognition fed into ConditionGroup recognition_result case fails closed
    mock_rec_plan = RuntimePlan(
        project_name="mock_rec_to_cond_group",
        entry_node="cond",
        nodes=[
            RuntimeNode(
                id="cond",
                op="condition_group",
                task_type="branch",
                params={"case_1_enabled": True, "case_1_type": "recognition_result", "case_1_min_score": 0.5},
                input_bindings={"recognition": RuntimeInputBinding(source_node="upstream_rec", source_port="result", port="recognition", source_type="recognition_result")},
            ),
        ],
        edges=[],
        settings={"real_perception": True},
    )
    mock_rec_res = run_minimal_runtime_plan(
        mock_rec_plan,
        initial_recognition_results={
            "upstream_rec": {"evidence_origin": "mock", "matched": True, "score": 0.99, "mock": True}
        },
    )
    assert not mock_rec_res.ok
    assert "CONDITION_REAL_RECOGNITION_REQUIRED" in mock_rec_res.error

    # 3. Stale recognition (fresh=False) fed into WaitAny recognition_result fails closed
    stale_wait_plan = RuntimePlan(
        project_name="stale_rec_to_wait_any",
        entry_node="w",
        nodes=[
            RuntimeNode(
                id="w",
                op="wait_any",
                task_type="branch",
                params={"condition_1_enabled": True, "condition_1_type": "recognition_result", "condition_1_min_score": 0.5, "timeout_ms": 0},
                input_bindings={"recognition": RuntimeInputBinding(source_node="upstream_rec", source_port="result", port="recognition", source_type="recognition_result")},
            ),
        ],
        edges=[],
        settings={"real_perception": True},
    )
    stale_rec_res = run_minimal_runtime_plan(
        stale_wait_plan,
        initial_recognition_results={
            "upstream_rec": {"evidence_origin": "real_capture", "fresh": False, "matched": True, "score": 0.99}
        },
    )
    assert not stale_rec_res.ok
    assert "CONDITION_FRESH_RECOGNITION_REQUIRED" in stale_rec_res.error

    # 4. Stale ActionTarget fed into ConditionGroup action_target_exists fails closed
    stale_target_plan = RuntimePlan(
        project_name="stale_target_to_cond_group",
        entry_node="cond",
        nodes=[
            RuntimeNode(
                id="cond",
                op="condition_group",
                task_type="branch",
                params={"case_1_enabled": True, "case_1_type": "action_target_exists"},
                input_bindings={"target": RuntimeInputBinding(source_node="upstream_tgt", source_port="target", port="target", source_type="action_target")},
            ),
        ],
        edges=[],
        settings={"real_perception": True},
    )
    stale_tgt_res = run_minimal_runtime_plan(
        stale_target_plan,
        initial_data_outputs={
            "upstream_tgt": {
                "target": {
                    "schema_version": "action_target_v1",
                    "ok": True,
                    "x": 100,
                    "y": 200,
                    "fresh": False,
                    "evidence_origin": "real_capture",
                }
            }
        },
    )
    assert not stale_tgt_res.ok
    assert "CONDITION_FRESH_TARGET_REQUIRED" in stale_tgt_res.error


def test_a2_explicit_zero_thresholds_preserved_through_param_spec_save_reopen_compile_and_execute(
    tmp_path: Path,
) -> None:
    # 1. Helper & ParamSpec boundary contracts: explicit 0 != None/"" vs out-of-range
    assert explicit_float_value(0, 0.85) == 0.0
    assert explicit_float_value(0.0, 0.85) == 0.0
    assert explicit_float_value(None, 0.85) == 0.85
    assert explicit_float_value("", 0.85) == 0.85
    assert explicit_int_value(0, 1) == 0
    assert explicit_int_value(None, 1) == 1
    assert explicit_int_value("", 1) == 1

    assert explicit_float_param(0, 0.30) == 0.0
    assert explicit_float_param(None, 0.30) == 0.30
    assert explicit_int_param(0, 1) == 0
    assert explicit_int_param("", 1) == 1

    registry = default_registry()
    tpl_spec = registry.get("vision.template_match")
    assert tpl_spec is not None
    thr_param = next(p for p in tpl_spec.params if p.name == "threshold")
    assert validate_param_value_diagnostics(thr_param, 0.0) == ()
    assert len(validate_param_value_diagnostics(thr_param, -0.1)) == 1
    assert validate_param_value_diagnostics(ParamSpec("stop_radius", "r", "float", default=8.0, min_value=0.0, max_value=10000.0), 0.0) == ()

    # 2. SceneConditionEvaluator: hp_low_threshold=0.0 & stop_radius=0.0 survive save -> reopen -> compile -> execute
    scene_project = _make_scene_state_condition_group_project(hp_low_threshold=0.0)
    reopened_scene = _save_reopen_validate(tmp_path, "zero_scene.json", scene_project)
    compiled_scene = compile_blueprint_v2_to_runtime_plan(reopened_scene, default_registry())
    scene_eval_node = compiled_scene.node_map()["scene_eval"]
    assert scene_eval_node.params["hp_low_threshold"] == 0.0

    def _low_hp_probe(*, node: RuntimeNode, plan: RuntimePlan, run_control: RunControl) -> dict[str, Any]:
        return {
            "ok": True,
            "scene_state": {
                "schema_version": "scene_state_v0_1",
                "frame_id": "frame-hp-020",
                "fresh": True,
                "observed_at_ms": 2000,
                "player": {"hp_ratio": 0.20, "position": {"x": 100.0, "y": 100.0}},
                "inventory": {"potion_available": True, "potion_cooldown_ready": True},
                "entities": [],
            },
        }

    # With hp_low_threshold=0.0, hp_ratio=0.20 is NOT <= 0.0 so use_potion must NOT trigger!
    # (Before A2 fix, 0.0 was replaced with 0.30 and wrongly emitted use_potion.)
    scene_run = run_minimal_runtime_plan(compiled_scene, scene_state_provider=_low_hp_probe)
    assert scene_run.ok, scene_run.error
    intents = [c["intent_kind"] for c in scene_run.data_outputs["scene_eval"]["candidates"]]
    assert "use_potion" not in intents
    assert scene_run.data_outputs["scene_eval"]["result"]["diagnostics"]["hp_low_threshold"] == 0.0

    scene_eval_zero_radius = evaluate_scene_state_conditions(
        {
            "fresh": True,
            "observed_at_ms": 1000,
            "player": {"hp_ratio": 0.20, "position": {"x": 50.0, "y": 60.0}},
            "inventory": {"potion_available": True, "potion_cooldown_ready": True},
            "navigation": {
                "move_requested": True,
                "target_visible": True,
                "target_id": "target-1",
                "target_position": {"x": 55.0, "y": 60.0},
                "stop_radius": 0.0,
            },
        },
        now_ms=1050,
        hp_low_threshold=0.0,
    )
    assert scene_eval_zero_radius.diagnostics["hp_low_threshold"] == 0.0
    move_candidates = [c for c in scene_eval_zero_radius.candidates if c.intent_kind == "move_to"]
    assert len(move_candidates) == 1
    assert move_candidates[0].payload["stop_radius"] == 0.0

    # 3. Template match threshold=0.0 & ConditionGroup case_1_min_score=0.0 survive save -> reopen -> compile -> execute
    tpl_cond_project = _make_formal_probe_condition_group_project()
    tpl_cond_project.node_map()["tpl_probe"].params["threshold"] = 0.0
    reopened_tpl = _save_reopen_validate(tmp_path, "zero_tpl.json", tpl_cond_project)
    compiled_tpl = compile_blueprint_v2_to_runtime_plan(reopened_tpl, default_registry())
    assert compiled_tpl.node_map()["tpl_probe"].params["threshold"] == 0.0

    inline_zero_project = _make_inline_mock_condition_group_project("template_match")
    inline_zero_project.node_map()["cond"].params.update(
        {
            "case_1_min_score": 0.0,
            "case_1_mock_hit": True,
            "case_1_mock_score": 0.10,
        }
    )
    reopened_inline = _save_reopen_validate(tmp_path, "zero_inline_min_score.json", inline_zero_project)
    compiled_inline = compile_blueprint_v2_to_runtime_plan(reopened_inline, default_registry())
    inline_run = run_minimal_runtime_plan(compiled_inline)
    assert inline_run.ok
    assert "log_hit" in inline_run.visited
    assert inline_run.recognition_results["cond"]["threshold"] == 0.0

    # 4. Headless template runtime / probe / multi-template zero thresholds
    tpl_png = tmp_path / "tiny_tpl.png"
    img = np.zeros((16, 16, 3), dtype=np.uint8)
    img[4:12, 4:12] = 200
    img[5:7, 5:7] = 70  # Flat templates are rejected before threshold evaluation.
    cv2.imwrite(str(tpl_png), img[4:12, 4:12])
    raw_bgra = np.zeros((16, 16, 4), dtype=np.uint8)
    raw_bgra[:, :, :3] = img
    raw_bgra[:, :, 3] = 255
    frame = FrameSnapshot(
        width=16,
        height=16,
        pixel_format="bgra8",
        data=raw_bgra.tobytes(),
        bytes_per_line=16 * 4,
        frame_id=1,
        provider_id="synthetic_zero_test",
        source="synthetic_screen_test",
        coordinate_space="screen",
        region=(0, 0, 16, 16),
    )
    single_probe = match_template_on_headless_frame(frame=frame, template_path=tpl_png, threshold=0.0)
    assert single_probe.threshold == 0.0
    multi_probe = match_multi_template_on_headless_frame(
        frame=frame,
        candidates=[{"name": "c0", "path": str(tpl_png), "threshold": 0.0}],
        threshold=0.85,
    )
    assert multi_probe.recognition_result["candidates"][0]["threshold"] == 0.0
    mt_node = RuntimeNode(
        id="mt",
        op="multi_template_match",
        task_type="probe",
        params={"threshold": 0.0, "templates": [{"name": "c0", "path": str(tpl_png), "threshold": 0.0}]},
    )
    mt_res = _match_multi(frame, mt_node)
    assert mt_res.recognition_result["candidates"][0]["threshold"] == 0.0

    tpl_plan = RuntimePlan(
        project_name="zero_tpl_rt",
        entry_node="tpl",
        nodes=[
            RuntimeNode(
                id="tpl",
                op="template_match",
                task_type="probe",
                params={"path": str(tpl_png), "threshold": 0.0, "coordinate_space": "screen"},
            )
        ],
        edges=[],
    )
    routing = analyze_gated_headless_template_runtime_routing(
        tpl_plan, project_root=tmp_path, require_real_capture_provider=False
    )
    adapted_reqs = list(routing.get("adapter", {}).get("requests", []) or [])
    if adapted_reqs:
        assert adapted_reqs[0]["threshold"] == 0.0

    # 5. YOLO confidence_threshold=0.0 & iou_threshold=0.0 survive compile -> request build
    yolo_node = RuntimeNode(
        id="y1",
        op="yolo_detect",
        task_type="probe",
        params={"confidence_threshold": 0.0, "iou_threshold": 0.0, "model_resource_id": "m1"},
    )
    yolo_plan = RuntimePlan(project_name="zero_yolo", entry_node="y1", nodes=[yolo_node], edges=[])
    yolo_req = build_yolo_backend_request(yolo_node, yolo_plan)
    assert yolo_req.confidence_threshold == 0.0
    assert yolo_req.iou_threshold == 0.0

    # 6. Connected components merge_gap_px=0 & density_threshold=0.0 (floor 0.05, NOT 0.65)
    cc_profile = DeclarativeObserverProfile.from_dict(
        {
            "observer_id": "obs_zero",
            "observer_type": RGB_COLOR_REGION_OBSERVER,
            "params": {
                "target_rgb": [10, 20, 30],
                "component_density_threshold": 0.0,
                "component_merge_gap_px": 0,
            },
        }
    )
    assert cc_profile.params["component_density_threshold"] == pytest.approx(0.05)
    assert cc_profile.params["component_merge_gap_px"] == 0
    cc_default = DeclarativeObserverProfile.from_dict(
        {
            "observer_id": "obs_def",
            "observer_type": RGB_COLOR_REGION_OBSERVER,
            "params": {"target_rgb": [10, 20, 30]},
        }
    )
    assert cc_default.params["component_density_threshold"] == pytest.approx(0.65)
    assert cc_default.params["component_merge_gap_px"] == 1

    class _MockGpuClient:
        error_type = RuntimeError

        def __init__(self) -> None:
            self.calls = 0

        def observe_color_region(self, **kwargs: Any) -> dict[str, Any]:
            self.calls += 1
            return {
                "frame_id": 7,
                "matched": True,
                "bbox_present": True,
                "bbox_x": 0,
                "bbox_y": 0,
                "bbox_width": 10,
                "bbox_height": 10,  # density = 10/100 = 0.10 >= 0.05 floor (would split if 0.65!)
                "match_count": 10,
                "confidence": 0.9,
            }

    gpu_client = _MockGpuClient()
    gpu_out = _dispatch_multi_instance_gpu_color(
        client=gpu_client,
        surface_token="surf",
        observer_type=RGB_COLOR_REGION_OBSERVER,
        target_rgb=(10, 20, 30),
        tolerance=5,
        root_region=(0, 0, 10, 10),
        current_host_frame_id=7,
        command_timeout_ms=1000.0,
        params={"component_density_threshold": 0.0, "component_merge_gap_px": 0},
    )
    assert gpu_client.calls == 1
    assert gpu_out["instance_count"] == 1
    assert gpu_out["component_query_count"] == 1
    ui_adv_zero = ObserverProfileTable._advanced_defaults(
        {"component_density_threshold": 0.0, "component_merge_gap_px": 0}
    )
    assert ui_adv_zero["component_density_threshold"] == 0.0
    assert ui_adv_zero["component_merge_gap_px"] == 0

    # 7. Controller task stop_radius=0.0 preserved (not 18.0)
    captured_stop_radius: list[float] = []
    world = SimulatedToyWorld(player_x=100.0, target_x=100.0)

    class _FakeInputSink:
        input_clean = True
        real_input = False
        receipts: list[dict[str, Any]] = []

        def release_all(self, _reason: str = "") -> bool:
            return True

    def _capture_pre_run(controller: Any) -> None:
        captured_stop_radius.append(float(controller.config.stop_radius))

    controller_executor = RunnerManagedMoveToExecutor(
        scene_source=world,
        input_sink=_FakeInputSink(),
        pre_run=_capture_pre_run,
        now_ms=lambda: world.current_ms,
    )
    controller_res = controller_executor(
        node=RuntimeNode(id="ctrl", op="controller_task", task_type="input", params={"stop_radius": 0.0}),
        plan=RuntimePlan(project_name="zero_ctrl", entry_node="ctrl", nodes=[], edges=[]),
        run_control=RunControl(),
        event_callback=lambda _: None,
    )
    assert controller_res.ok
    assert captured_stop_radius == [0.0]
