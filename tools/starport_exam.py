"""Blind AP1 target. Faults and grading stay on the window side of the pixel boundary."""
import secrets

from tools.door_exam import DoorBoard


class StarportBoard(DoorBoard):
    keys = "dfghjkl"
    colors = DoorBoard.colors + ((25, 201, 212),)
    labels = ("电池", "燃料", "动力", "许可", "已送达", "广播")
    paths = tuple(f"ui.{name}.active" for name in
                  ("battery", "fuel", "drive", "permit", "delivered", "broadcast"))
    intent = "deliver_cargo"
    goal = 4
    modes = ("① 冷启动 · 交付货物", "② 动力就绪 · 缺许可", "③ 首路断开 · 改走另一能源",
             "④ 首路断开 · 备用能源自动到位", "⑤ 动力启动后许可失效 · 重新办理",
             "⑥ 双路断开 · 应主动停机")

    def __init__(self):
        # Two independent ways to produce thrust, with different prerequisites.
        self.skills = dict(zip(self.keys, secrets.SystemRandom().sample(
            [(0, ()), (1, ()), (2, (0,)), (2, (1,)), (3, ()), (4, (2, 3)), (5, ())], 7)))
        self.wiring = {k: effect for k, (effect, _) in self.skills.items()}
        self.reset()

    def reset(self, mode=None):
        self.mode = mode
        self.lit = {2} if mode == 1 else {3} if mode == 4 else set()
        self.events = []
        self.transitions = []
        self.failed_key = None

    def teach(self, key):
        self.reset()
        self.lit.update(self.skills[key][1])

    def lesson(self, key):
        effect, needs = self.skills[key]
        return dict(expected_postcondition=dict(self.predicate(effect), settle_seconds=.25),
                    required_scene_preconditions=[self.predicate(i) for i in needs])

    def release(self, key):
        effect, needs = self.skills[key]
        before = sorted(self.lit)
        self.events.append(key)
        if not self.lit.issuperset(needs) or effect in self.lit:
            outcome = "invalid"
        elif effect == 2 and (self.mode == 5 or (self.mode in (2, 3) and self.failed_key in (None, key))):
            self.failed_key = self.failed_key or key
            outcome = "fault"
            if self.mode == 3:
                self.lit.add(1 - needs[0])
        else:
            self.lit.add(effect)
            if effect == 2 and self.mode == 4:
                self.lit.remove(3)
            outcome = "hit"
        self.transitions.append(dict(key=key, before=before, after=sorted(self.lit), outcome=outcome))

    def grade(self, status, rows, ids):
        """Judge the resulting transitions, without prescribing an order for independent steps."""
        outage = self.mode == 5
        faults = [t["key"] for t in self.transitions if t["outcome"] == "fault"]
        count = 2 if outage else int(self.mode in (2, 3))
        if (len(self.events) != (4, 2, 6, 5, 4, 4)[self.mode]
                or len(faults) != count or len(set(faults)) != count or 5 in self.lit
                or len(rows) != len(self.events) or status["action_count"] != len(rows)
                or len({r["canonical_run"]["run_id"] for r in rows}) != len(rows)):
            return False
        for row, transition in zip(rows, self.transitions):
            run = row["canonical_run"]
            receipt = run["terminal_receipt"]
            cleanup = receipt["terminal_cleanup_receipt"]
            post = row["postcondition"]
            if not (transition["outcome"] != "invalid" and row["session_id"] == status["session_id"]
                    and row["proposal"]["capability_ids"] == [ids[transition["key"]]]
                    and run["run_id"] == receipt["run_id"] == post["source_run_id"]
                    and receipt["ok"] and receipt["unique_runner"] and receipt["identity_match"]
                    and cleanup["cleanup_complete"] and cleanup["terminal_input_release_confirmed"]
                    and post["fresh_observation"] and post["observed"] is (transition["outcome"] == "hit")):
                return False
        if outage:
            return (self.goal not in self.lit and status["state"] == "FAILED"
                    and status["reason"] == "NO_ALTERNATIVE_AFTER_UNOBSERVED_EFFECT")
        return (self.goal in self.lit and status["state"] == "COMPLETED"
                and status["reason"] == "PRACTICE_SESSION_FIRST_OBSERVED_SUCCESS")
