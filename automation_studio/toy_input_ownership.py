from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

TOY_INPUT_OWNERSHIP_SCHEMA = "toy_input_ownership_report_v0_1"
TOY_INPUT_OWNERSHIP_CONTRACT = "toy_input_ownership_foundation_v0_1"
TOY_INPUT_OWNERSHIP_JSON = "toy_input_ownership.json"
TOY_INPUT_OWNERSHIP_TXT = "toy_input_ownership.txt"

CONFLICTING_KEY_PAIRS = frozenset({frozenset({"left", "right"}), frozenset({"up", "down"})})


@dataclass
class ToyBehaviorTraceEntry:
    event: str
    owner: str
    key: str = ""
    reason: str = ""
    held_keys: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        return {
            "event": self.event,
            "owner": self.owner,
            "key": self.key,
            "reason": self.reason,
            "held_keys": list(self.held_keys),
        }


@dataclass
class ToyInputOwnership:
    current_owner: str | None = None
    held_keys: set[str] = field(default_factory=set)
    actual_keys: set[str] = field(default_factory=set)
    trace: list[ToyBehaviorTraceEntry] = field(default_factory=list)

    def _record(self, event: str, owner: str, key: str = "", reason: str = "") -> None:
        self.trace.append(
            ToyBehaviorTraceEntry(
                event=event,
                owner=owner,
                key=key,
                reason=reason,
                held_keys=tuple(sorted(self.held_keys)),
            )
        )

    @staticmethod
    def _has_conflict(keys: set[str]) -> bool:
        for pair in CONFLICTING_KEY_PAIRS:
            if pair.issubset(keys):
                return True
        return False

    def acquire(self, owner: str) -> bool:
        if self.current_owner is None:
            self.current_owner = owner
            self._record("acquire", owner, reason="input_lease_acquired")
            return True
        if self.current_owner == owner:
            self._record("acquire", owner, reason="input_lease_already_owned")
            return True
        self._record("reject", owner, reason=f"input_owner_conflict:{self.current_owner}")
        return False

    def key_down(self, owner: str, key: str) -> bool:
        if not self.acquire(owner):
            return False
        proposed = set(self.held_keys)
        proposed.add(key)
        if self._has_conflict(proposed):
            self._record("reject", owner, key=key, reason="conflicting_key_state_rejected")
            return False
        self.held_keys.add(key)
        self.actual_keys.add(key)
        self._record("key_down", owner, key=key, reason="key_state_applied")
        return True

    def key_up(self, owner: str, key: str, reason: str = "key_state_released") -> bool:
        if self.current_owner is not None and self.current_owner != owner:
            self._record("reject", owner, key=key, reason=f"input_owner_conflict:{self.current_owner}")
            return False
        self.held_keys.discard(key)
        self.actual_keys.discard(key)
        self._record("key_up", owner, key=key, reason=reason)
        if not self.held_keys and self.current_owner == owner:
            self.current_owner = None
            self._record("release_owner", owner, reason="all_keys_released")
        return True

    def release_owner(self, owner: str, reason: str) -> bool:
        if self.current_owner is not None and self.current_owner != owner:
            self._record("reject", owner, reason=f"input_owner_conflict:{self.current_owner}")
            return False
        for key in sorted(self.held_keys):
            self.actual_keys.discard(key)
            self._record("key_up", owner, key=key, reason=reason)
        self.held_keys.clear()
        if self.current_owner == owner:
            self.current_owner = None
        self._record("release_owner", owner, reason=reason)
        return True

    def release_all(self, reason: str = "emergency_release_all") -> None:
        owner = self.current_owner or "system"
        for key in sorted(self.held_keys):
            self._record("key_up", owner, key=key, reason=reason)
        self.held_keys.clear()
        self.actual_keys.clear()
        self.current_owner = None
        self._record("release_all", owner, reason=reason)

    def reconcile(self) -> dict[str, Any]:
        stale = sorted(self.actual_keys - self.held_keys)
        missing = sorted(self.held_keys - self.actual_keys)
        for key in stale:
            self.actual_keys.discard(key)
            self._record("reconcile_key_up", self.current_owner or "system", key=key, reason="stale_actual_key_released")
        for key in missing:
            self.actual_keys.add(key)
            self._record("reconcile_key_down", self.current_owner or "system", key=key, reason="missing_actual_key_applied")
        return {"stale_actual_keys": stale, "missing_actual_keys": missing, "clean": not stale and not missing}

    @property
    def clean(self) -> bool:
        return self.current_owner is None and not self.held_keys and not self.actual_keys

    def trace_dicts(self) -> list[dict[str, Any]]:
        return [entry.to_dict() for entry in self.trace]


def _scenario(name: str, outcome: str, reason: str, ok: bool, io: ToyInputOwnership) -> dict[str, Any]:
    return {
        "name": name,
        "ok": bool(ok),
        "outcome": outcome,
        "reason": reason,
        "input_clean": io.clean,
        "held_keys": sorted(io.held_keys),
        "actual_keys": sorted(io.actual_keys),
        "current_owner": io.current_owner,
        "trace": io.trace_dicts(),
    }


def _single_owner_exclusive() -> dict[str, Any]:
    io = ToyInputOwnership()
    acquired = io.acquire("motion_controller")
    rejected = not io.acquire("combat_controller")
    io.release_owner("motion_controller", "test_cleanup")
    return _scenario("single_owner_exclusive", "conflict_rejected", "second_owner_rejected_while_lease_active", acquired and rejected and io.clean, io)


def _conflicting_keys_rejected() -> dict[str, Any]:
    io = ToyInputOwnership()
    left = io.key_down("motion_controller", "left")
    right_rejected = not io.key_down("motion_controller", "right")
    io.release_owner("motion_controller", "test_cleanup")
    return _scenario("conflicting_keys_rejected", "conflict_rejected", "left_right_conflict_rejected", left and right_rejected and io.clean, io)


def _stop_releases_keys() -> dict[str, Any]:
    io = ToyInputOwnership()
    io.key_down("motion_controller", "left")
    released = io.release_owner("motion_controller", "stop_releases_input")
    return _scenario("stop_releases_keys", "released", "stop_releases_input", released and io.clean, io)


def _cancel_releases_keys() -> dict[str, Any]:
    io = ToyInputOwnership()
    io.key_down("motion_controller", "right")
    released = io.release_owner("motion_controller", "cancel_releases_input")
    return _scenario("cancel_releases_keys", "released", "cancel_releases_input", released and io.clean, io)


def _timeout_releases_keys() -> dict[str, Any]:
    io = ToyInputOwnership()
    io.key_down("motion_controller", "left")
    released = io.release_owner("motion_controller", "timeout_releases_input")
    return _scenario("timeout_releases_keys", "released", "timeout_releases_input", released and io.clean, io)


def _failure_releases_keys() -> dict[str, Any]:
    io = ToyInputOwnership()
    io.key_down("motion_controller", "right")
    released = io.release_owner("motion_controller", "controller_failure_releases_input")
    return _scenario("controller_failure_releases_keys", "released", "controller_failure_releases_input", released and io.clean, io)


def _emergency_release_all() -> dict[str, Any]:
    io = ToyInputOwnership()
    io.key_down("motion_controller", "left")
    io.release_all("emergency_release_all")
    return _scenario("emergency_release_all", "released", "emergency_release_all", io.clean, io)


def _reconciler_releases_stale_actual_key() -> dict[str, Any]:
    io = ToyInputOwnership(current_owner="motion_controller", held_keys=set(), actual_keys={"left"})
    report = io.reconcile()
    io.release_all("test_cleanup")
    ok = report["stale_actual_keys"] == ["left"] and io.clean
    return _scenario("reconciler_releases_stale_actual_key", "reconciled", "stale_actual_key_released", ok, io)


def run_toy_input_ownership_matrix() -> dict[str, Any]:
    scenarios = [
        _single_owner_exclusive(),
        _conflicting_keys_rejected(),
        _stop_releases_keys(),
        _cancel_releases_keys(),
        _timeout_releases_keys(),
        _failure_releases_keys(),
        _emergency_release_all(),
        _reconciler_releases_stale_actual_key(),
    ]
    passed = sum(1 for item in scenarios if item.get("ok"))
    all_inputs_released = all(item.get("input_clean") for item in scenarios)
    trace_records_release_reason = all(any(entry.get("reason") for entry in item.get("trace", [])) for item in scenarios)
    ok = passed == len(scenarios) and all_inputs_released and trace_records_release_reason
    return {
        "schema_version": TOY_INPUT_OWNERSHIP_SCHEMA,
        "contract": TOY_INPUT_OWNERSHIP_CONTRACT,
        "ok": ok,
        "source": "toy_behavior_controller_input_lease",
        "scenario_count": len(scenarios),
        "passed_scenario_count": passed,
        "real_input": False,
        "continuous_real_input": False,
        "ordinary_runner_integration": False,
        "game_window_required": False,
        "single_owner_exclusive": scenarios[0]["ok"],
        "conflicting_key_state_rejected": scenarios[1]["ok"],
        "stop_releases_input": scenarios[2]["ok"],
        "cancel_releases_input": scenarios[3]["ok"],
        "timeout_releases_input": scenarios[4]["ok"],
        "controller_failure_releases_input": scenarios[5]["ok"],
        "emergency_release_all": scenarios[6]["ok"],
        "stale_actual_key_reconciled": scenarios[7]["ok"],
        "all_inputs_released": all_inputs_released,
        "behavior_trace_records_owner": all(item.get("trace") and all("owner" in entry for entry in item.get("trace", [])) for item in scenarios),
        "behavior_trace_records_release_reason": trace_records_release_reason,
        "scenarios": scenarios,
        "terminal_reason": "toy_input_ownership_verified" if ok else "toy_input_ownership_failed",
    }


def validate_toy_input_ownership(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if payload.get("schema_version") != TOY_INPUT_OWNERSHIP_SCHEMA:
        errors.append("schema_version_mismatch")
    if payload.get("contract") != TOY_INPUT_OWNERSHIP_CONTRACT:
        errors.append("contract_mismatch")
    for key in (
        "real_input",
        "continuous_real_input",
        "ordinary_runner_integration",
        "game_window_required",
    ):
        if payload.get(key) is not False:
            errors.append(f"{key}_must_be_false")
    for key in (
        "single_owner_exclusive",
        "conflicting_key_state_rejected",
        "stop_releases_input",
        "cancel_releases_input",
        "timeout_releases_input",
        "controller_failure_releases_input",
        "emergency_release_all",
        "stale_actual_key_reconciled",
        "all_inputs_released",
        "behavior_trace_records_owner",
        "behavior_trace_records_release_reason",
    ):
        if payload.get(key) is not True:
            errors.append(f"{key}_must_be_true")
    if int(payload.get("passed_scenario_count", 0)) != int(payload.get("scenario_count", -1)):
        errors.append("not_all_scenarios_passed")
    if payload.get("ok") is not True:
        errors.append("ok_must_be_true")
    return not errors, errors


def render_toy_input_ownership(payload: dict[str, Any]) -> str:
    lines = [
        "Toy InputOwnership Foundation",
        "=============================",
        f"Schema: {payload.get('schema_version', '')}",
        f"Contract: {payload.get('contract', '')}",
        f"OK: {payload.get('ok')}",
        f"Source: {payload.get('source', '')}",
        f"Scenarios: {payload.get('passed_scenario_count')}/{payload.get('scenario_count')}",
        f"Real input: {payload.get('real_input')}",
        f"Continuous real input: {payload.get('continuous_real_input')}",
        f"Ordinary Runner integration: {payload.get('ordinary_runner_integration')}",
        "",
        "Safety gates:",
        f"  single owner exclusive: {payload.get('single_owner_exclusive')}",
        f"  conflicting key state rejected: {payload.get('conflicting_key_state_rejected')}",
        f"  stop releases input: {payload.get('stop_releases_input')}",
        f"  cancel releases input: {payload.get('cancel_releases_input')}",
        f"  timeout releases input: {payload.get('timeout_releases_input')}",
        f"  controller failure releases input: {payload.get('controller_failure_releases_input')}",
        f"  emergency release all: {payload.get('emergency_release_all')}",
        f"  stale actual key reconciled: {payload.get('stale_actual_key_reconciled')}",
        f"  all inputs released: {payload.get('all_inputs_released')}",
        f"  behavior trace records owner: {payload.get('behavior_trace_records_owner')}",
        f"  behavior trace records release reason: {payload.get('behavior_trace_records_release_reason')}",
        "",
        "Scenarios:",
    ]
    for item in payload.get("scenarios", []):
        status = "OK" if item.get("ok") else "FAILED"
        lines.append(
            f"  [{status}] {item.get('name')}: outcome={item.get('outcome')} "
            f"reason={item.get('reason')} input_clean={item.get('input_clean')} "
            f"owner={item.get('current_owner')} held={item.get('held_keys')} actual={item.get('actual_keys')}"
        )
    return "\n".join(lines) + "\n"


def write_toy_input_ownership(payload: dict[str, Any], output_dir: str | Path = "runs/latest/toy_input_ownership") -> tuple[Path, Path]:
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / TOY_INPUT_OWNERSHIP_JSON
    text_path = out / TOY_INPUT_OWNERSHIP_TXT
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    text_path.write_text(render_toy_input_ownership(payload), encoding="utf-8")
    return json_path, text_path


__all__ = [
    "TOY_INPUT_OWNERSHIP_SCHEMA",
    "TOY_INPUT_OWNERSHIP_CONTRACT",
    "ToyInputOwnership",
    "run_toy_input_ownership_matrix",
    "validate_toy_input_ownership",
    "render_toy_input_ownership",
    "write_toy_input_ownership",
]
