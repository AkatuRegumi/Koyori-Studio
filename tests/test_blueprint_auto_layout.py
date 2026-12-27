from copy import deepcopy
from itertools import combinations

from PySide6.QtCore import QRectF

from automation_studio.blueprint_auto_layout import arrange_blueprint
from automation_studio.blueprint_v2 import (
    BlueprintV2Edge, BlueprintV2Group, BlueprintV2Node, BlueprintV2Project, load_blueprint_v2, save_blueprint_v2,
)
from automation_studio.blueprint_v2.models import Position
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from tests.test_blueprint_debug_navigation import app, shell
from tests.test_subblueprint_inline_expand_ux_qt import _make_parent_with_instances


def test_auto_layout_reorders_parallel_branches_and_lines_up_their_suppliers():
    branches = [f"branch_{index}" for index in range(8)]
    watches = [f"monitor_{index}" for index in range(8)]
    resources = [f"region_{index}" for index in range(8)]
    ids = ["start", "shared", *branches, *watches, *resources]
    project = BlueprintV2Project(name="Parallel monitoring", entry_node="start")
    project.nodes = [
        BlueprintV2Node(node, "resource.region" if node in [*resources, "shared"] else "vision.ocr_read")
        for node in ids
    ]
    project.edges = [
        *[BlueprintV2Edge(f"in_{i}", "exec", "start", "success", branch, "exec_in")
          for i, branch in enumerate(branches)],
        *[BlueprintV2Edge(f"exec_{i}", "exec", branch, "success", watches[-1 - i], "exec_in")
          for i, branch in enumerate(branches)],
        *[BlueprintV2Edge(f"local_{i}", "resource", resource, "region", watches[i], "region")
          for i, resource in enumerate(resources)],
        *[BlueprintV2Edge(f"shared_{i}", "resource", "shared", "region", branch, "region")
          for i, branch in enumerate(branches)],
    ]
    bounds = {node: (0, 0, 250, 90) for node in ids}
    bounds.update({node: (0, 0, 300, 260 + 12 * i) for i, node in enumerate(watches)})
    project.groups = [BlueprintV2Group("shared_resources", width=350, height=180, node_ids=["shared"])]
    before = deepcopy(project.to_dict())
    positions, groups = arrange_blueprint(project, bounds)
    rects = {node: QRectF(pos.x, pos.y, *bounds[node][2:]) for node, pos in positions.items()}
    assert all(not a.intersects(b) for a, b in combinations(rects.values(), 2))
    arcs = [(branches[i], watches[-1 - i]) for i in range(8)]
    crossings = sum(
        (rects[a].center().y() - rects[b].center().y()) * (rects[c].center().y() - rects[d].center().y()) < 0
        for (a, c), (b, d) in combinations(arcs, 2)
    )
    assert crossings < 7  # Alphabetical ordering crosses all 28 pairs.
    assert positions["shared"].x < min(positions[node].x for node in branches)
    frame = QRectF(groups["shared_resources"].x, groups["shared_resources"].y, 350, 180)
    assert frame.contains(rects["shared"])
    assert all(not frame.intersects(rects[node]) for node in ids if node != "shared")
    assert all(positions[r].x < positions[w].x for r, w in zip(resources, watches))
    assert project.to_dict() == before


def test_auto_layout_keeps_card_geometry_graph_and_single_undo(shell, tmp_path):
    path, child_path = _make_parent_with_instances(tmp_path, two_instances=True)
    child = load_blueprint_v2(child_path)
    child.edges = [edge for edge in child.edges if edge.id != "e_res"]
    save_blueprint_v2(child, child_path)
    project = load_blueprint_v2(path)
    project.edges[0].src_port = "success"
    project.nodes += [
        BlueprintV2Node("ocr", "vision.ocr_read", position=Position(-400, 5)),
        BlueprintV2Node("number", "data.parse_scalar", position=Position(30, 60)),
        BlueprintV2Node("value", "data.literal", params={"value": 42}),
        BlueprintV2Node("roi", "resource.region", params={"space": "capture", "width": 160, "height": 80}),
        BlueprintV2Node("isolated", "core.log"),
    ]
    project.edges += [
        BlueprintV2Edge("after_child", "exec", "inst_b", "out_exec", "ocr", "exec_in"),
        BlueprintV2Edge("after_ocr", "exec", "ocr", "success", "number", "exec_in"),
        BlueprintV2Edge("ocr_retry", "exec", "ocr", "failure", "inst_a", "in_exec"),
        BlueprintV2Edge("scalar", "data", "value", "value", "number", "value"),
        BlueprintV2Edge("ocr_roi", "resource", "roi", "region", "ocr", "region"),
    ]
    project.groups += [
        BlueprintV2Group("work", position=Position(-500, 5), width=1560, height=430, node_ids=["inst_a", "inst_b", "ocr"]),
        BlueprintV2Group("empty", position=Position(-500, 5)),
    ]
    save_blueprint_v2(project, path)
    child_bytes = child_path.read_bytes()
    shell.load_project(path)
    before = shell.project.to_dict()
    plan_before = compile_blueprint_v2_to_runtime_plan(shell.project, shell.registry, source_path=path).to_dict()

    canvas = shell.canvas
    items = canvas._node_items | canvas._instance_items
    bounds = {key: item.boundingRect().getRect() for key, item in items.items()}
    positions, group_positions = arrange_blueprint(shell.project, bounds)
    shuffled = deepcopy(shell.project)
    shuffled.nodes.reverse()
    shuffled.edges.reverse()
    shuffled.subblueprint_instances.reverse()
    assert arrange_blueprint(shuffled, bounds) == (positions, group_positions)

    menu = next(action.menu() for action in shell.menuBar().actions() if action.text() == "画布")
    arrange = next(action for action in menu.actions() if action.text() == "自动整理排版")
    history_size = len(shell.undo_stack)
    arrange.trigger()
    after = shell.project.to_dict()
    assert after != before and len(shell.undo_stack) == history_size + 1
    assert shell.dirty
    for collection in ("nodes", "subblueprint_instances", "groups"):
        for previous, current in zip(before[collection], after[collection]):
            key = current.get("id", current.get("instance_id"))
            expected = group_positions if collection == "groups" else positions
            assert current == {**previous, "position": expected[key].to_dict()}
    assert {k: v for k, v in before.items() if k not in {"nodes", "subblueprint_instances", "groups"}} == {
        k: v for k, v in after.items() if k not in {"nodes", "subblueprint_instances", "groups"}
    }

    x = {key: point.x for key, point in positions.items()}
    assert x["start"] < x["inst_a"] < x["inst_b"] < x["ocr"] < x["number"]
    assert x["roi"] < x["ocr"] and x["value"] < x["number"]
    rects = shell._group_object_rects(shell.project, canvas=canvas)
    assert all(not a.intersects(b) for a, b in combinations(rects.values(), 2))
    for group in shell.project.groups:
        frame = QRectF(group.position.x, group.position.y, group.width, group.height)
        assert all(frame.contains(rect) if key in group.node_ids else not frame.intersects(rect)
                   for key, rect in rects.items())
    assert compile_blueprint_v2_to_runtime_plan(shell.project, shell.registry, source_path=path).to_dict() == plan_before
    assert child_path.read_bytes() == child_bytes

    arrange.trigger()
    assert shell.project.to_dict() == after and len(shell.undo_stack) == history_size + 1
    shell.undo()
    assert shell.project.to_dict() == before
    shell.redo()
    assert shell.project.to_dict() == after
