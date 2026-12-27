from copy import deepcopy
import json
from pathlib import Path

import pytest

from automation_studio.architecture_guard import guard_project_and_compiled_plan
from automation_studio.blueprint_v2 import (
    BlueprintV2Node, BlueprintV2Resource, load_blueprint_v2, make_blank_project, save_blueprint_v2,
)
from automation_studio.nodes import default_registry
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.task_outline_authoring import (
    FILL_SCHEMA, OUTLINE_SCHEMA, apply_outline_ai_fill, export_outline_ai_prompt, materialize_outline_scaffold,
)
from tests.test_task_flow_timed_directional_action import execute, isolated_inputs, isolated_services, owner


REGRESSION_META = {
    "tiers": ("focused",), "area": "task_outline_authoring", "serial": True,
    "parallel_safe": False, "writes": ("tmp_path",), "source_chain": True,
    "materializes_shared_artifact": False,
}


def stage(order, title, goal, routes, hold=()):
    sid = f"stage_{order:02d}"
    return {
        "stage_id": sid, "order": order, "title": title, "goal": goal,
        "exits": {name: {"label": label, "target_stage_id": target} for name, label, target in routes},
        "hold_keys": list(hold), "group_id": f"outline_group_{sid}",
        "position": {"x": 0, "y": (order - 1) * 1800}, "filled": False,
    }


def match_outline():
    fail = ("failure", "异常", "__failed__")
    return {"schema": OUTLINE_SCHEMA, "entry_stage_id": "stage_01", "loop_mode": "continuous", "stages": [
        stage(1, "检查角色上限", "判断是否还能继续匹配",
              [("ok", "继续", "stage_02"), ("limit", "上限", "stage_05"), fail]),
        stage(2, "开始匹配", "进入匹配", [("ok", "继续", "stage_03"), fail]),
        stage(3, "等待20秒", "等待进入游戏", [("ok", "继续", "stage_04"), fail]),
        stage(4, "游戏内行动", "自动攻击，执行技能，识别游戏结束",
              [("game_end", "游戏结束", "__loop_entry__"), fail], hold=("x",)),
        stage(5, "换人", "换到下一个角色", [("ok", "继续", "__loop_entry__"), fail]),
    ]}


def resource_project():
    project = make_blank_project()
    project.resources = load_blueprint_v2("examples/task_flow_timed_directional_action.blueprint_v2.json").resources
    policy = next(r for r in project.resources if r.id == "policy")
    policy.value["allowed_actions"] = ["key_press"]
    project.resources.append(BlueprintV2Resource("pool", "weighted_action_pool", "技能池", {
        "schema_version": "weighted_action_pool_v1",
        "actions": [{"action_id": "q", "name": "技能 Q", "key": "q", "enabled": True, "weight": 1,
                     "cooldown_ms": 0, "hold_ms": 0, "wait_ms": 0}],
    }))
    return project


def source(node, port):
    return {"from": node, "from_port": port}


def match_fill():
    return {"schema": FILL_SCHEMA, "stages": {"stage_04": {
        "nodes": [
            {"id": "cast", "spec": "input.weighted_action_pool", "resources": {"weighted_action_pool": "pool"}},
            {"id": "wait", "spec": "core.wait", "params": {"seconds": 0.1}},
        ],
        "entry_node": "cast", "edges": [
            source("cast", port) | {"to": "wait", "to_port": "exec_in"} for port in ("success", "no_available_action")
        ],
        "exit_bindings": {
            "game_end": [source("wait", "success")],
            "failure": [source("wait", "failure"), source("cast", "failure"),
                        source("cast", "cancelled_before_issue"), source("cast", "reposition_required")],
        },
    }}}


def test_scaffold_prompt_and_assembled_route(tmp_path):
    reg = default_registry()
    original = resource_project()
    scaffold = materialize_outline_scaffold(original, match_outline(), reg)
    assert "task_outline" not in original.meta and not original.nodes
    assert len(scaffold.groups) == 5
    assert all(n.spec != "input.key_down" for n in scaffold.nodes)
    assert compile_blueprint_v2_to_runtime_plan(scaffold, reg)
    outline = scaffold.meta["task_outline"]
    whole = export_outline_ai_prompt(scaffold, outline, reg)
    one = export_outline_ai_prompt(scaffold, outline, reg, stage_id="stage_04")
    assert len(one) < len(whole)
    assert one.count("\n## ") == 4
    assert "pool (weighted_action_pool)" in one and "hold_keys=[\"x\"]" in one
    assert "template/resource/template_image!" in one and "cancelled_before_issue/exec/exec" in one
    assert "task_outline_fill_v0_1" in one
    assert "- stage_02：" not in one.split("## 2. 本次填充范围")[1].split("## 3.")[0]

    fill = "以下是阶段实现\n```json\n" + json.dumps(match_fill()) + "\n```\n"
    candidate = apply_outline_ai_fill(scaffold, fill, reg)
    nodes = {node.id: node for node in candidate.nodes}
    assert candidate.meta["task_outline"]["stages"][3]["filled"]
    assert not scaffold.meta["task_outline"]["stages"][3]["filled"]
    group = next(g for g in candidate.groups if g.id == "outline_group_stage_04")
    assert "stage_04__cast" in group.node_ids
    assert nodes["stage_04__outline_hold_0"].params["key"] == "x"
    for name in ("failure", "game_end"):
        release = f"stage_04__outline_release_{name}_0"
        assert nodes[release].spec == "input.key_up" and nodes[release].params["key"] == "x"
        assert any(e.src_node == f"stage_04__outline_exit_{name}" and e.dst_node == release for e in candidate.edges)
    assert set(next(r for r in candidate.resources if r.id == "policy").value["allowed_actions"]) == {
        "key_down", "key_up", "key_press",
    }
    assert {e.dst_port for e in candidate.edges if e.dst_node == "stage_04__cast" and e.kind == "resource"} == {
        "weighted_action_pool", "output_transport", "supervised_desktop_io_policy",
    }
    path = tmp_path / "outline.blueprint_v2.json"
    save_blueprint_v2(candidate, path)
    reopened = load_blueprint_v2(path)
    assert reopened.meta["task_outline"] == candidate.meta["task_outline"]
    assert compile_blueprint_v2_to_runtime_plan(reopened, reg, source_path=path)
    report = guard_project_and_compiled_plan(path, reg)
    assert report.ok, [issue.format() for issue in report.errors]
    updated = deepcopy(reopened.meta["task_outline"])
    updated["stages"][3]["title"] = "新的说明"
    edited = materialize_outline_scaffold(reopened, updated, reg, source_path=path)
    assert next(n for n in edited.nodes if n.id == "stage_04__cast") == nodes["stage_04__cast"]
    assert edited.meta["task_outline"]["stages"][3]["filled"]


@pytest.mark.parametrize("case,match", [
    ("spec", "不支持节点 spec"), ("exit", "必须逐一对应"), ("resource", "资源 'missing' 不存在"),
    ("port", "没有这个输出端口"), ("dangling", "执行出口未连接"),
])
def test_bad_fill_does_not_mutate_blueprint(case, match):
    reg = default_registry()
    scaffold = materialize_outline_scaffold(resource_project(), match_outline(), reg)
    before = deepcopy(scaffold.to_dict())
    fill = match_fill()
    body = fill["stages"]["stage_04"]
    if case == "spec":
        body["nodes"][0]["spec"] = "guess.fake"
    elif case == "exit":
        del body["exit_bindings"]["failure"]
    elif case == "resource":
        body["nodes"][0]["resources"]["weighted_action_pool"] = "missing"
    elif case == "port":
        body["edges"][0]["from_port"] = "guess"
    else:
        body["edges"].pop()
    with pytest.raises(ValueError, match=match):
        apply_outline_ai_fill(scaffold, fill, reg)
    assert scaffold.to_dict() == before


def test_outline_does_not_change_legacy_serialization(tmp_path):
    reg = default_registry()
    legacy = load_blueprint_v2("examples/task_flow_timed_directional_action.blueprint_v2.json")
    before, after = (tmp_path / name for name in ("before.json", "after.json"))
    save_blueprint_v2(legacy, before)
    with pytest.raises(ValueError, match="保留原入口"):
        materialize_outline_scaffold(legacy, match_outline(), reg)
    save_blueprint_v2(legacy, after)
    assert before.read_bytes() == after.read_bytes()


def test_reuse_template_reference_and_wire_data_from_formal_ports():
    reg = default_registry()
    source_path = Path("examples/scene_units_tactical_trial.blueprint_v2.json")
    project = make_blank_project()
    project.resources = [r for r in load_blueprint_v2(source_path).resources
                         if r.id in {"win", "cap", "cap_transport", "exit_png", "output", "policy"}]
    ref = BlueprintV2Node("existing_template", "resource.template_image", params={"resource_id": "exit_png"})
    project.nodes.append(ref)
    outline = {"schema": OUTLINE_SCHEMA, "entry_stage_id": "stage_01", "loop_mode": "finite", "stages": [
        stage(1, "检查并点击", "检测目标后点击", [("ok", "完成", "__done__"), ("failure", "失败", "__failed__")]),
    ]}
    project = materialize_outline_scaffold(project, outline, reg, source_path=source_path)
    fill = {"schema": FILL_SCHEMA, "stages": {"stage_01": {
        "nodes": [
            {"id": "match", "spec": "vision.template_match", "resources": {"template": "exit_png"}},
            {"id": "target", "spec": "target.from_recognition"},
            {"id": "click", "spec": "input.click_target"},
        ],
        "entry_node": "match", "edges": [
            source("match", "success") | {"to": "target", "to_port": "exec_in"},
            source("target", "success") | {"to": "click", "to_port": "exec_in"},
            source("match", "result") | {"to": "target", "to_port": "recognition"},
            source("target", "target") | {"to": "click", "to_port": "target"},
        ],
        "exit_bindings": {"ok": [source("click", "success")], "failure": [
            source("match", "failure"), source("target", "failure"),
            source("click", "failure"), source("click", "cancelled_before_issue"),
        ]},
    }}}
    candidate = apply_outline_ai_fill(project, fill, reg, source_path=source_path)
    assert [e.src_node for e in candidate.edges if e.dst_node == "stage_01__match" and e.dst_port == "template"] == [
        "existing_template",
    ]
    assert any(e.dst_node == "stage_01__match" and e.dst_port == "capture_source" for e in candidate.edges)
    assert len([e for e in candidate.edges if e.kind == "data"]) == 2
    policy = next(r for r in candidate.resources if r.id == "policy")
    original_policy = next(r for r in project.resources if r.id == "policy")
    assert set(policy.value["allowed_actions"]) == set(original_policy.value["allowed_actions"]) | {"mouse_click"}


@pytest.mark.parametrize("terminal", ["completed", "failed", "stopped"])
def test_saved_stage_releases_key_before_each_terminal(owner, tmp_path, monkeypatch, terminal):
    reg = default_registry()
    succeed = terminal == "completed"
    outline = {"schema": OUTLINE_SCHEMA, "entry_stage_id": "stage_01", "loop_mode": "finite", "stages": [
        stage(1, "动作阶段", "等待一次，选择完成或失败", [
            ("ok", "结束", "__done__"), ("failure", "失败", "__failed__"),
        ], hold=("x",)),
    ]}
    project = materialize_outline_scaffold(resource_project(), outline, reg)
    fill = {"schema": FILL_SCHEMA, "stages": {"stage_01": {
        "nodes": [{"id": "check", "spec": "logic.branch", "params": {"default_condition": succeed}}],
        "entry_node": "check", "edges": [], "exit_bindings": {
            "ok": [source("check", "true")],
            "failure": [source("check", "false"), source("check", "failure")],
        },
    }}}
    candidate = apply_outline_ai_fill(project, fill, reg)
    path = tmp_path / "held.blueprint_v2.json"
    save_blueprint_v2(candidate, path)
    if terminal == "stopped":
        original = owner._record_task_evidence

        def stop_in_stage(evidence):
            original(evidence)
            if evidence.get("event") == "node_enter" and evidence.get("node_id") == "stage_01__check":
                assert owner.command(evidence["run_id"], "stop").accepted

        monkeypatch.setattr(owner, "_record_task_evidence", stop_in_stage)
    service, ports = isolated_inputs(monkeypatch)
    outcome = execute(owner, path, isolated_services(service))
    assert outcome.receipt.ok is succeed, outcome.receipt.error
    assert outcome.receipt.run_state == terminal
    assert outcome.receipt.unique_runner and outcome.receipt.standard_compiler
    assert not ports.held and outcome.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"]
    assert [(event["action"], event["key"]) for event in ports.events] == [("key_down", "x"), ("key_up", "x")]
    if terminal != "stopped":
        exit_id = "ok" if succeed else "failure"
        assert outcome.result.visited[-2].endswith(f"outline_release_{exit_id}_0")
