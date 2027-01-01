"""Bounded projection of the Runner's verifier and capability terminal facts."""

from itertools import islice
from time import monotonic

from automation_studio.action_effect_verification import (
    ACTION_EFFECT_VERIFICATION_OP, ACTION_EFFECT_VERIFICATION_SCHEMA, causal_verdict_matches,
)
from automation_studio.bounded_cycle_gate import BOUNDED_CYCLE_GATE_OP
from automation_studio.capability_recovery import RECOVERY_BUDGET, RECOVERY_COUNTER, RECOVERY_EXHAUSTED, RETRY_EXHAUSTED

from .diagnostics import bounded_failure_summary_text
from .run_history import RunHistory

MAX_TASK_PROGRESS_STAGES = 32
_RECENT_STAGES = 20
_ANOMALOUS_STAGES = 8


def capability_sequence(plan, nodes):
    """Read the serial invoke/completed routes emitted by the composition author."""
    entries = {item.entry_runtime_node_id: item for item in plan.capability_definitions
               if item.output_port_bindings.get("completed", {}).get("edge_kind") == "exec"}
    def next_node(node_id, port):
        edges = plan.outgoing_exec_edges(node_id, port)
        return edges[0].dst_node if len(edges) == 1 else ""

    def through_waits(node_id):
        seen = set()
        while (node_id in nodes and node_id not in entries and nodes[node_id].op in {"noop", "wait", "data_literal"}
               and node_id not in seen):
            seen.add(node_id)
            node_id = next_node(node_id, "success")
        return node_id

    current = first = through_waits(plan.entry_node)
    if not entries:
        # A standalone Saved Blueprint must have one unambiguous whole-task
        # return edge. Local retry / dispatch budgets are not business rounds.
        gates = [n for n in nodes.values() if n.enabled and n.op == BOUNDED_CYCLE_GATE_OP]
        if len(gates) == 1 and any(n.enabled and n.op == ACTION_EFFECT_VERIFICATION_OP for n in nodes.values()):
            gate = gates[0]
            terminal = nodes.get(next_node(gate.id, "completed"))
            if (first and first != gate.id and through_waits(next_node(gate.id, "continue")) == first
                    and terminal and terminal.op == "log" and not plan.outgoing_exec_edges(terminal.id)
                    and not gate.params.get("complete_on_dispatch_budget")):
                return (), gate.id, 1 + gate.params["max_cycles"]
        return (), "", 1
    stages, seen = [], set()
    gate, rounds = "", 1
    while current in nodes and current not in seen:
        seen.add(current)
        node = nodes[current]
        if not node.enabled:
            break
        if current in entries:
            definition = entries[current]
            stages.append(definition.instance_path)
            completed = definition.output_port_bindings["completed"]
            current = through_waits(next_node(completed["runtime_node_id"], completed["runtime_port_id"]))
        elif node.op == BOUNDED_CYCLE_GATE_OP and not gate:
            if through_waits(next_node(current, "continue")) != first:
                break
            gate, rounds = current, 1 + node.params["max_cycles"]
            current = through_waits(next_node(current, "completed"))
        elif node.op == "log" and (len(stages) >= 2 or (stages and gate)) and not plan.outgoing_exec_edges(current):
            return tuple(stages), gate, rounds
        else:
            break
    return (), "", 1


def _evidence(state, reason, *, node_id="", proof=None):
    return {"state": state, "reason": bounded_failure_summary_text(reason),
            "node_id": node_id, "causal_verification": proof or {}}


class TaskProgressRecorder:
    """Summarize actual stage visits before the latest-value outputs are overwritten."""

    def __init__(self, plan, nodes, initial_variable_store=None):
        self.sequence, self.gate, self.target_rounds = capability_sequence(plan, nodes)
        self._offset = (initial_variable_store or {}).get(f"__bounded_cycle_gate__:{self.gate}", {}).get(
            "started_cycles", 0) if self.gate else 0
        self.target_rounds -= self._offset
        self._started = monotonic()
        self.recovery_budget = plan.settings.get(RECOVERY_BUDGET, 0)
        self.verifier_ids = {node.id for node in nodes.values()
                             if node.enabled and node.op == ACTION_EFFECT_VERIFICATION_OP
                             and not node.params.get("calibration_only")}
        self._stage_checks = {stage_id: set() for stage_id in self.sequence}
        for node_id in self.verifier_ids:
            owner = nodes[node_id].provenance.get("instance_path", "").partition("/")[0]
            if owner in self._stage_checks:
                self._stage_checks[owner].add(node_id)
        self.round_index = 1
        self.completed_rounds = self.verified_rounds = 0
        self._last_completed_round = 0
        self._round_stages = {}
        self._active_stage = ""
        self._seen_checks = set()
        self._stage_effects = {}
        self._effects = {}
        self._last_action = ""
        self._recent = RunHistory(_RECENT_STAGES)
        self._anomalies = RunHistory(_ANOMALOUS_STAGES)

    @property
    def enabled(self):
        return bool(self.sequence or self.verifier_ids)

    def _record_stage(self, stage_id, execution_state, effect, detail=""):
        row = {"stage_id": stage_id, "round_index": self.round_index, "execution_state": execution_state,
               "effect_state": effect["state"], "detail": bounded_failure_summary_text(detail or effect["reason"])}
        record = (self._recent.total, row)
        self._recent.append(record)
        if execution_state != "completed" or effect["state"] != "VERIFIED":
            self._anomalies.append(record)

    def live(self, node_id, recognition):
        return {"current_node": node_id, "current_stage": self._active_stage,
                "current_round": self.round_index, "target_rounds": self.target_rounds,
                "completed_rounds": self.completed_rounds, "verified_rounds": self.verified_rounds,
                "overall_verdict": "running", "recognition": recognition, "started_monotonic": self._started}

    def begin_stage(self, stage_id, data_outputs):
        if stage_id not in self._stage_checks:
            return
        round_index = 1 + data_outputs.get(self.gate, {}).get("started_cycles", self._offset) - self._offset
        if round_index != self.round_index:
            self.round_index = round_index
            self._round_stages.clear()
        self._active_stage = stage_id
        self._seen_checks.clear()
        self._stage_effects.clear()
        self._last_action = ""

    def record_action(self, canonical_action):
        if canonical_action and (not self.sequence or self._active_stage):
            self._last_action = canonical_action["action_id"]

    def record_verifier(self, node_id, output, *, run_id, action_id):
        if self.sequence and node_id not in self._stage_checks.get(self._active_stage, ()):
            return
        proof = output["causal_verification"]
        if output["schema_version"] == ACTION_EFFECT_VERIFICATION_SCHEMA and causal_verdict_matches(
            proof, run_id=run_id, action_id=action_id,
        ):
            state = "VERIFIED" if proof["outcome"] == "CONFIRMED" else "REJECTED"
            effect = _evidence(state, proof["reason"], node_id=node_id, proof=proof)
        else:
            effect = _evidence("UNKNOWN", output["reason"], node_id=node_id)
        self._seen_checks.add(node_id)
        self._stage_effects[effect["state"]] = effect
        if not self.sequence:
            execution_state = ("interrupted" if output["reason"] == "ACTION_EFFECT_VERIFICATION_CANCELLED"
                               else "completed" if output["verified"] else "failed")
            self._record_stage(node_id, execution_state, effect)

    def _verification(self, required):
        for state in ("REJECTED", "UNKNOWN"):
            if state in self._stage_effects:
                return self._stage_effects[state]
        if not required:
            return _evidence("UNVERIFIED", "未配置效果断言")
        if not required.issubset(self._seen_checks):
            return _evidence("UNVERIFIED", "尚有未执行的效果断言")
        effect = self._stage_effects["VERIFIED"]
        if self._last_action != effect["causal_verification"]["action_id"]:
            return _evidence("UNVERIFIED", "最后一次输入之后没有效果断言")
        return effect

    def end_stage(self, terminal_result):
        stage_id = terminal_result["instance_path"]
        if stage_id != self._active_stage:
            return
        effect = self._verification(self._stage_checks[stage_id])
        status = terminal_result["status"]
        if status in {"CANCELLED", "STOPPED", "TIMED_OUT"}:
            execution_state = "interrupted"
        elif status == "SUCCEEDED" and terminal_result["terminal_port"] == "completed":
            execution_state = "completed"
        else:
            execution_state = "failed"
        self._record_stage(stage_id, execution_state, effect,
                           terminal_result["reason"] if execution_state != "completed" else "")
        # Keep the miss in diagnostic history. Only the last result of this
        # stage contributes to the effect verdict for its round.
        self._round_stages[stage_id] = (execution_state, effect)
        self._active_stage = ""
        if (stage_id == self.sequence[-1] and self.round_index > self._last_completed_round
                and len(self._round_stages) == len(self.sequence)):
            if all(execution == "completed" for execution, _effect in self._round_stages.values()):
                self._last_completed_round = self.round_index
                self.completed_rounds += 1
                round_effects = {check["state"]: check for _, check in self._round_stages.values()}
                self._effects.update(round_effects)
                self.verified_rounds += round_effects.keys() == {"VERIFIED"}

    def record_round_gate(self, node_id, outcome):
        if self.sequence or node_id != self.gate or outcome not in {"continue", "completed"}:
            return
        effect = self._verification(self.verifier_ids)
        self._effects[effect["state"]] = effect
        self.completed_rounds += 1
        self.verified_rounds += effect["state"] == "VERIFIED"
        if outcome == "continue":
            self.round_index += 1
            self._seen_checks.clear()
            self._stage_effects.clear()
            self._last_action = ""

    def finish(self, *, ok, variable_store=None, error=""):
        round_index = self.round_index
        if self.sequence:
            completed, verified = self.completed_rounds, self.verified_rounds
            effects = {**self._effects, **{effect["state"]: effect for _, effect in self._round_stages.values()}}
            verification = next((effects[state] for state in ("REJECTED", "UNKNOWN", "UNVERIFIED")
                                 if state in effects), None)
            if verification is None:
                verification = (effects["VERIFIED"] if verified == self.target_rounds
                                else _evidence("UNVERIFIED", "尚有未验证的轮次"))
            pending = (item for item in self.sequence if item not in self._round_stages)
            if completed < self.target_rounds and self._last_completed_round == round_index:
                round_index += 1
                pending = iter(self.sequence)
            verified_stage = "VERIFIED" in effects
        elif self.gate:
            completed, verified = self.completed_rounds, self.verified_rounds
            effects = {**self._effects, **self._stage_effects}
            verification = next((effects[k] for k in ("REJECTED", "UNKNOWN", "UNVERIFIED") if k in effects),
                                effects.get("VERIFIED") if verified == self.target_rounds
                                else _evidence("UNVERIFIED", "尚有未验证的轮次"))
            pending = iter(sorted(self.verifier_ids - self._seen_checks))
            verified_stage = "VERIFIED" in effects
        else:
            verification = self._verification(self.verifier_ids)
            completed, verified = int(ok), int(ok and verification["state"] == "VERIFIED")
            pending = iter(sorted(self.verifier_ids - self._seen_checks))
            verified_stage = "VERIFIED" in self._stage_effects

        # Include unvisited stages in the current round. Preserve a small window
        # of earlier anomalies even if many successful steps followed them.
        rows = dict(self._anomalies)
        rows.update(self._recent)
        for stage_id in islice(pending, min(_RECENT_STAGES, MAX_TASK_PROGRESS_STAGES - len(rows))):
            rows[self._recent.total + len(rows)] = {
                "stage_id": stage_id, "round_index": round_index, "execution_state": "not_started",
                "effect_state": "UNVERIFIED", "detail": "未执行",
            }
        progress = {
            "target_rounds": self.target_rounds, "completed_rounds": completed, "verified_rounds": verified,
            "has_verified_stage": verified_stage,
            "stages": [rows[index] for index in sorted(rows)],
        }
        if self.recovery_budget:
            progress.update(recovery_budget=self.recovery_budget,
                            recovery_attempts=(variable_store or {}).get(RECOVERY_COUNTER, 0))
            outcome = {
                RECOVERY_EXHAUSTED: "budget_exhausted", RETRY_EXHAUSTED: "retry_limit_exhausted",
            }.get(error.partition(";")[0])
            if outcome:
                progress["recovery_outcome"] = outcome
        return progress, verification
