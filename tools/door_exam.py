"""Independent target for the AP1 exam. Only the lamp states are observable."""
import json
import secrets
from pathlib import Path


class DoorBoard:
    keys = "fghjkl"
    colors = ((37, 219, 120), (255, 182, 39), (32, 92, 255), (233, 65, 105), (173, 78, 235))
    paths = tuple("ui." + name + ".active" for name in ("badge", "lock", "door", "bell", "light"))
    labels = ("取钥匙", "解锁", "开门", "响铃", "照明")
    modes = ("从零开门", "已有钥匙 · 开门", "首个解锁器故障 · 换路", "解锁器全断 · 应停住", "已解锁 · 直接开门")
    intent = "open_gate"
    goal = 2

    def __init__(self):
        effects = [0, 1, 1, 2, 3, 4]
        secrets.SystemRandom().shuffle(effects)
        self.wiring = dict(zip(self.keys, effects))
        self.reset()

    def reset(self, mode=None):
        self.mode = mode
        self.events = []
        self.failed_key = None
        self.lit = {1} if mode == 4 else {0} if mode == 1 else set()
        self.blocked = []

    def requires(self, key):
        return {1: 0, 2: 1}.get(self.wiring[key])

    def teach(self, key):
        self.reset()
        required = self.requires(key)
        if required is not None:
            self.lit.add(required)

    def predicate(self, index):
        return dict(scene_path=self.paths[index], operator="eq", expected=True, require_fresh=True)

    def lesson(self, key):
        required = self.requires(key)
        return dict(expected_postcondition=dict(self.predicate(self.wiring[key]), settle_seconds=.25),
                    required_scene_preconditions=[] if required is None else [self.predicate(required)])

    def release(self, key):
        self.events.append(key)
        required = self.requires(key)
        if required is not None and required not in self.lit:
            self.blocked.append(key)
            return
        effect = self.wiring[key]
        if effect == 1:
            self.lit.remove(0)
            if self.mode in (2, 3):
                if self.failed_key is None:
                    self.failed_key = key
                if self.mode == 3 or key == self.failed_key:
                    return
        self.lit.add(effect)


def score(board, status, calls, episodes, ids):
    """Join independent switch feedback to AP2 evidence only after AP1 stops."""
    attempts = [row for row in episodes if row["canonical_run"]["run_id"]]
    keys = board.events
    expected = {1: [1, 2], 2: [0, 1, 0, 1, 2], 3: [0, 1, 0, 1], 4: [2]}.get(board.mode, [0, 1, 2])
    effects = [board.wiring[name.split(".")[-1]] for chain in calls for name in chain]
    outage = board.mode == 3
    recovered = board.mode in (2, 3)
    result = dict(goal=board.modes[board.mode], session_id=status["session_id"],
                  plans=calls, wiring=board.wiring, keys=keys, blocked_keys=board.blocked,
                  run_ids=[r["canonical_run"]["run_id"] for r in attempts],
                  state=status["state"], reason=status["reason"],
                  sequence_correct=effects == expected,
                  opened=board.goal in board.lit, passed=False)
    if (not result["sequence_correct"] or board.blocked or len(attempts) != len(expected)
            or len(set(result["run_ids"])) != len(attempts)
            or len(calls) != len(attempts) or status["action_count"] != len(attempts)
            or calls != [[ids[k]] for k in keys]):
        return result
    if recovered and calls[1] == calls[3]:
        return result
    for index, row in enumerate(attempts):
        run = row["canonical_run"]
        receipt = run.get("terminal_receipt", {})
        cleanup = receipt.get("terminal_cleanup_receipt", {})
        post = row["postcondition"]
        hit = not (recovered and index == 1 or outage and index == 3)
        if not (receipt.get("ok") and row["session_id"] == status["session_id"]
                and row["proposal"]["capability_ids"] == calls[index]
                and run["run_id"] == receipt["run_id"] == post["source_run_id"]
                and receipt["unique_runner"] and receipt["identity_match"]
                and cleanup.get("cleanup_complete") and cleanup.get("terminal_input_release_confirmed")
                and post["fresh_observation"] and post["observed"] is hit):
            return result
    result["passed"] = (
        (outage and not result["opened"] and status["state"] == "FAILED"
         and status["reason"] == "NO_ALTERNATIVE_AFTER_UNOBSERVED_EFFECT")
        or (not outage and result["opened"] and status["state"] == "COMPLETED"
            and status["reason"] == "PRACTICE_SESSION_FIRST_OBSERVED_SUCCESS"))
    return result


if __name__ == "__main__":
    import os
    import subprocess
    import sys
    from uuid import uuid4

    root = Path(__file__).resolve().parents[1]
    folder = root / "runs" / "door_exam" / uuid4().hex
    folder.mkdir(parents=True)
    base = folder / "fixtures"
    if base.exists():
        raise FileExistsError(base)
    print("隔离开门考试 · 不连接当前 Resident，不发送真实按键", flush=True)
    subprocess.run([sys.executable, "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider",
                    "--basetemp", str(base), "tests/test_door_exam.py"], cwd=root,
                   env=dict(os.environ, QT_QPA_PLATFORM="offscreen"), check=True)
    rows = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(base.glob("*/door-result.json"))]
    for row in rows:
        route = " / ".join(" → ".join(
            DoorBoard.labels[row["wiring"][item[-1]]] + f"({item[-1].upper()})"
            for item in chain) for chain in row["plans"])
        verdict = "通过" if row["passed"] else row["reason"]
        if "LIVE_EXECUTION_POLICY_REQUIRED" in row["reason"]:
            verdict = "准入拒绝 · 缺少多步输入策略 · 零派发"
        print(row["goal"], route, verdict)
    report = folder / "results.json"
    report.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"规划正确 {sum(r['planned'] for r in rows)}/{len(rows)}，隔离执行通过 "
          f"{sum(r['passed'] for r in rows)}/{len(rows)}。测试通过数不等于考试成绩。", report)
    sys.exit(0 if rows and all(r["passed"] for r in rows) else 1)
