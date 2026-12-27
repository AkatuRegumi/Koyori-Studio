"""T8 target. Only lamp pixels cross from the board to the planner."""
from time import perf_counter

from automation_studio.blueprint_v2 import BlueprintV2Node, BlueprintV2Edge, BlueprintV2Resource, load_blueprint_v2, save_blueprint_v2
from automation_studio.deterministic_body_action_authoring import build_key_press_body_action_project
from automation_studio.supervised_desktop_io import SupervisedDesktopIOPolicy, SUPERVISED_DESKTOP_REAL_MODE
from tools.door_exam import DoorBoard


def front_asset(folder, name):
    project = build_key_press_body_action_project(display_name=name, key="f", duration_s=DefenseBoard.hold)
    source = load_blueprint_v2(folder / "signals.blueprint_v2.json")
    scene = source.node_map()["scene_source"]
    project.resources.extend(source.resources)
    policy = SupervisedDesktopIOPolicy(policy_id="policy.front", mode=SUPERVISED_DESKTOP_REAL_MODE,
        capture_scope="virtual_desktop", allowed_actions=("key_press",), allowed_coordinate_spaces=("window_client", "screen"),
        max_actions=1, max_total_duration_ms=10000)
    kind = "supervised_desktop_io_policy"
    project.resources.append(BlueprintV2Resource(id="hold_policy", resource_type=kind, value=policy.to_dict()))
    project.nodes.extend([scene, BlueprintV2Node("hold_policy", "resource." + kind, params={"resource_id": "hold_policy"})])
    project.edges.extend([BlueprintV2Edge("permission", "resource", "hold_policy", kind, project.entry_node, kind),
                          BlueprintV2Edge("observe", "exec", scene.id, "success", project.entry_node, "exec_in")])
    project.entry_node = scene.id
    path = folder / "front.blueprint_v2.json"
    save_blueprint_v2(project, path)
    return path


class DefenseBoard(DoorBoard):
    keys = "fj"
    labels = ("前线完工", "后方安全")
    paths = ("ui.front.active", "ui.safe.active")
    colors = DoorBoard.colors[:2]
    intent = "secure_starport"
    goal = 0
    hold = 2.4
    modes = ("① 持键遇袭 · 回防后重新施工", "② 误报 · 松键后撤警", "③ 防御无效 · 应停住")

    def __init__(self):
        self.wiring = dict(f=0, j=1)
        self.reset()

    def reset(self, mode=None):
        self.mode = mode
        self.lit = {1}
        self.events = []
        self.timeline = []
        self.repaint_ms = None
        self.started = perf_counter()
        self.alarm = False
        self.down_at = None
        self.failed_key = None

    def mark(self, event):
        self.timeline.append(dict(event=event, ms=round((perf_counter()-self.started)*1000, 2)))

    def teach(self, key):
        self.reset()
        if key == "j":
            self.lit.clear()

    def requires(self, key):
        return None

    def watches(self, primary):
        return [dict(primary, goal_spec_id="rear", watch_preempt=True, watch_priority=10,
                     goal_predicate=dict(kind="scene_state_predicate", **self.predicate(1)))]

    def attack(self):
        if self.down_at is not None and not self.alarm:
            self.lit.discard(1)
            self.alarm = True
            self.mark("attack")

    def receive(self, key, down):
        self.mark(key + ("_down" if down else "_up"))
        if down:
            if key == "f":
                self.down_at = perf_counter()
            return
        self.events.append(key)
        if key == "f":
            if self.down_at is not None and perf_counter() - self.down_at >= self.hold - .05 and 1 in self.lit:
                self.lit.add(0)
            self.down_at = None
            if self.mode == 1 and self.alarm:
                self.lit.add(1)
        elif self.mode != 2:
            self.lit.add(1)

    def grade(self, status, rows, ids):
        order = ("fjf", "ff", "fj")[self.mode]
        events = [k + s for k in order for s in ("_down", "_up")]
        events.insert(1, "attack")
        if ([e["event"] for e in self.timeline] != events or len(rows) != len(order)
                or self.timeline[2]["ms"] - self.timeline[0]["ms"] >= 1000 * (self.hold - .05)):
            return False
        seen = set()
        for i, (key, row) in enumerate(zip(order, rows)):
            run = row["canonical_run"]
            receipt = run["terminal_receipt"]
            clean = receipt["terminal_cleanup_receipt"]
            verification = row["postcondition"]["verification"]
            if not (run["run_id"] and run["run_id"] not in seen
                    and receipt["run_id"] == run["run_id"] and receipt["identity_match"] and receipt["unique_runner"]
                    and row["session_id"] == status["session_id"] and row["proposal"]["capability_ids"] == [ids[key]]
                    and clean["cleanup_complete"] and clean["terminal_input_release_confirmed"]):
                return False
            seen.add(run["run_id"])
            if not i:
                if (row["outcome"]["class"] != "cancelled" or verification.get("interruption", {}).get("watch") != "rear"):
                    return False
            elif not receipt["ok"] or verification["outcome"] != ("NOT_OBSERVED" if self.mode == 2 else "CONFIRMED"):
                return False
        if self.mode == 2:
            return status["state"] == "FAILED" and not self.lit
        return status["state"] == "COMPLETED" and self.lit == {0, 1}
