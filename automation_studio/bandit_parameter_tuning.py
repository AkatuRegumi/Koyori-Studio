"""Prepare one explicitly authorized trial from a completed L2 comparison."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path

from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_LIVE_AUTO, CanonicalApplicationRunRequest,
)
from automation_studio.l2_replay_variant_comparison import (
    L2_VARIANT_QUALIFICATION, blueprint_file_sha256, replay_variant_prescreen_reason, save_relocated_variant,
)
from automation_studio.strategy_decision_projection import project_contextual_bandit


@dataclass(frozen=True)
class BanditArm:
    strategy_id: str
    blueprint: Path
    blueprint_sha256: str

    def verify(self) -> None:
        if blueprint_file_sha256(self.blueprint) != self.blueprint_sha256:
            raise ValueError(f"BANDIT_BLUEPRINT_HASH_MISMATCH: {self.strategy_id}")


@dataclass(frozen=True)
class L2BanditArmPool:
    arms: tuple[BanditArm, ...]
    l2_report_digest: str
    memory_scope_id: str
    strategy_set_revision: str

    @property
    def baseline(self):
        return self.arms[0]


@dataclass(frozen=True)
class BanditTrial:
    arm: BanditArm
    memory_scope_id: str
    strategy_set_revision: str
    expected_revision: int
    baseline_duration_ms: float | None
    l2_report_digest: str

    def request_options(self):
        self.arm.verify()
        return {"source_surface": "bandit_parameter_trial", "strategy_memory_commit_authorized": False,
                "expected_source_sha256": self.arm.blueprint_sha256}

    def record(self, application, outcome, *, expected_run_id):
        if outcome.run_id != expected_run_id or Path(outcome.request.project_path).resolve() != self.arm.blueprint:
            return None
        if outcome.request.expected_source_sha256 != self.arm.blueprint_sha256:
            return None
        return application.record_bandit_variant_episode(outcome,
            memory_scope_id=self.memory_scope_id, strategy_set_revision=self.strategy_set_revision,
            strategy_id=self.arm.strategy_id, expected_revision=self.expected_revision,
            baseline_duration_ms=self.baseline_duration_ms, l2_report_digest=self.l2_report_digest)


def load_l2_bandit_arm_pool(comparison_report_path):
    raw = Path(comparison_report_path).read_bytes()
    report = json.loads(raw)
    if (not isinstance(report, dict) or report.get("qualification") != L2_VARIANT_QUALIFICATION
            or any(report.get(field) is not False for field in ("real_input", "second_runner", "strategy_memory_mutated"))
            or report.get("cancelled")):
        raise ValueError("BANDIT_L2_PRESCREEN_REQUIRED")
    arms = []
    rows = report.get("variants", [])
    if not rows or rows[0].get("id") != "baseline" or rows[0].get("prescreen_verdict") != "admitted":
        raise ValueError("BANDIT_L2_BASELINE_NOT_ADMITTED")
    baseline = rows[0]
    for row in rows:
        if row.get("prescreen_verdict") != "admitted":
            continue
        if (row.get("compile_ok") is not True or row.get("repeat_equal") is not True
                or replay_variant_prescreen_reason(row, baseline)):
            raise ValueError("BANDIT_L2_ADMISSION_INCONSISTENT")
        arm = BanditArm(row["id"], Path(row["blueprint"]).resolve(), row["blueprint_sha256"])
        arm.verify()
        arms.append(arm)
    source = Path(report["blueprint"]).resolve()
    if (arms[0].blueprint != source or len({arm.strategy_id for arm in arms}) != len(arms)
            or len({arm.blueprint for arm in arms}) != len(arms)):
        raise ValueError("BANDIT_L2_ARM_IDENTITY_INVALID")
    identity = sorted((arm.strategy_id, arm.blueprint_sha256) for arm in arms)
    return L2BanditArmPool(tuple(arms), "sha256:" + sha256(raw).hexdigest(),
        "bandit." + sha256(source.as_posix().encode()).hexdigest(),
        "bandit:" + sha256(json.dumps(identity).encode()).hexdigest())


def select_next_bandit_arm(arm_pool, strategy_snapshot, *, context_partition=None, policy="ucb1", seed=None, **bounds):
    result = project_contextual_bandit((arm.strategy_id for arm in arm_pool.arms), strategy_snapshot,
        memory_scope_id=arm_pool.memory_scope_id, strategy_set_revision=arm_pool.strategy_set_revision,
        context_partition=context_partition, policy=policy, seed=seed, **bounds)
    selected = next((arm for arm in arm_pool.arms if arm.strategy_id == result["strategy_id"]), None)
    result["trial"] = BanditTrial(selected, result["memory_scope_id"], result["strategy_set_revision"],
        strategy_snapshot["revision"], result["baseline_duration_ms"], arm_pool.l2_report_digest) if selected else None
    return result


def run_bandit_parameter_trial(application, comparison_report_path, *, operator_confirmed_real_input,
                              execution_mode=APPLICATION_MODE_LIVE_AUTO, max_steps=None, run_timeout_ms=None,
                              cancellation_event=None, services=None, **selection):
    if operator_confirmed_real_input is not True:
        raise ValueError("BANDIT_EXPLICIT_REAL_INPUT_CONFIRMATION_REQUIRED")
    training_enabled = selection.get("training_enabled", None)
    pool = load_l2_bandit_arm_pool(comparison_report_path)
    projected = select_next_bandit_arm(pool, application.strategy_memory_context_snapshot(), **selection)
    trial = projected["trial"]
    if trial is None:
        raise ValueError("BANDIT_NO_ACTIVE_ARMS")
    req_opts = dict(trial.request_options())
    if training_enabled is False:
        req_opts["strategy_memory_commit_authorized"] = False
    outcome = application.run(CanonicalApplicationRunRequest(trial.arm.blueprint,
        execution_mode=execution_mode, operator_confirmed_real_input=True,
        training_enabled=training_enabled,
        max_steps=max_steps, run_timeout_ms=run_timeout_ms, cancellation_event=cancellation_event,
        **req_opts), services=services)
    commit = (
        None
        if training_enabled is False
        else trial.record(application, outcome, expected_run_id=outcome.run_id)
    )
    return {"outcome": outcome, "commit": commit, "trial": trial,
            "next": select_next_bandit_arm(pool, application.strategy_memory_context_snapshot(), **selection)}


def export_winning_bandit_variant(arm_pool, strategy_id, destination_path):
    arm = next((arm for arm in arm_pool.arms if arm.strategy_id == strategy_id), None)
    if arm is None:
        raise ValueError("BANDIT_ARM_NOT_ADMITTED")
    destination = Path(destination_path).resolve()
    if destination == arm_pool.baseline.blueprint:
        raise ValueError("BANDIT_BASELINE_OVERWRITE_FORBIDDEN")
    arm.verify()
    save_relocated_variant(arm.blueprint, destination)
    return destination
