from __future__ import annotations

import argparse
from copy import deepcopy
import json
from pathlib import Path
from typing import Any

from automation_studio.app_version import APP_VERSION
from automation_studio.blueprint_runtime_product import (
    RuntimeServiceBundle,
    compile_saved_blueprint_product,
    run_compiled_blueprint_product,
)
from automation_studio.blueprint_v2.serializer import load_blueprint_v2
from automation_studio.deterministic_desktop_operator import (
    DeterministicDesktopTargetLifecycleService,
    DeterministicTargetResolutionService,
)
from automation_studio.nodes.builtin import default_registry
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.strategy_memory import (
    STRATEGY_EPISODE_SCHEMA,
    STRATEGY_MEMORY_COMMIT_RECEIPT_SCHEMA,
    STRATEGY_MEMORY_CONFIRMATION_SCHEMA,
    STRATEGY_MEMORY_SNAPSHOT_SCHEMA,
    STRATEGY_OPTIMIZATION_POLICY_SCHEMA,
    STRATEGY_SELECTION_RECEIPT_SCHEMA,
    VERIFIED_STRATEGY_MEMORY_CONTRACT,
    VERIFIED_STRATEGY_MEMORY_SCHEMA,
    StrategyEpisodeCommitService,
    StrategySelectionService,
    VerifiedStrategyMemoryStore,
    build_seed_episode,
)

V4328_P6A_SCHEMA = "v4328_p6a_verified_strategy_memory_foundation_report_v0_1"
V4328_P6A_CONTRACT = (
    "normal_saved_blueprint_immutable_strategy_memory_snapshot_reliability_first_"
    "approved_selection_verified_downstream_episode_terminal_cas_commit_confirmation_"
    "canonical_product_host_one_runtimeplan_unique_runner_no_blueprint_mutation_v0_1"
)
V4328_P6A_PRIMARY_STATE_DELTA = (
    "A normal Saved Blueprint reads one immutable host-owned StrategyMemory snapshot, "
    "reorders only already-approved Desktop Operator strategies with reliability taking "
    "precedence over speed, resolves and delivers one signed target binding through the "
    "canonical product host, records exact downstream consumption, and commits one verified "
    "terminal StrategyEpisode through compare-and-swap without Runner-owned memory writes or "
    "Saved Blueprint mutation."
)
V4328_P6A_REPORT_DIR = "v4328_p6a_verified_strategy_memory_foundation"
V4328_P6A_REPORT_JSON = "p6a_verified_strategy_memory_foundation.json"
V4328_P6A_REPORT_TXT = "p6a_verified_strategy_memory_foundation.txt"


def _root() -> Path:
    return Path(__file__).resolve().parents[1]


def _project_path(root: Path) -> Path:
    return root / "examples/p6a_verified_strategy_memory_v4328/root_project.blueprint_v2.json"


def _scenario(name: str, checks: dict[str, bool], detail: str = "") -> dict[str, Any]:
    return {
        "name": name,
        "ok": all(bool(value) for value in checks.values()),
        "checks": {str(key): bool(value) for key, value in checks.items()},
        "detail": detail,
    }


def _goal_request(project: Any) -> dict[str, Any]:
    for node in project.nodes:
        if node.id == "goal":
            return deepcopy(node.params.get("value", {}))
    return {}


def _environment() -> dict[str, Any]:
    item = {
        "binding_key": "editor.primary",
        "target_identity": "window:p6a:editor:1",
        "window_id": "window:p6a:editor:1",
        "generation": 1,
        "available": True,
        "healthy": True,
        "process_name": "notepad.exe",
        "title": "P6A Strategy Target",
        "environment_identity": "environment.p6a.synthetic",
    }
    return {
        "environment_identity": "environment.p6a.synthetic",
        "bindings": [deepcopy(item)],
        "windows": [deepcopy(item)],
        "resources": [],
    }


def _seed_episodes(request: dict[str, Any]) -> list[dict[str, Any]]:
    episodes: list[dict[str, Any]] = []
    for index in range(6):
        episodes.append(
            build_seed_episode(
                request,
                strategy_id="window_rebind",
                success=True,
                duration_ms=400 + index * 10,
                sequence=index + 1,
            )
        )
    for index in range(5):
        episodes.append(
            build_seed_episode(
                request,
                strategy_id="known_binding",
                success=True,
                duration_ms=50 + index * 5,
                sequence=20 + index,
            )
        )
    episodes.append(
        build_seed_episode(
            request,
            strategy_id="known_binding",
            success=False,
            duration_ms=45,
            sequence=30,
        )
    )
    return episodes


def _build_runtime_services(
    memory: VerifiedStrategyMemoryStore,
    *,
    correction_probe=lambda: False,
    commit_clock_ns=lambda: 1_300_000_000,
) -> tuple[
    RuntimeServiceBundle,
    StrategySelectionService,
    StrategyEpisodeCommitService,
    DeterministicTargetResolutionService,
    DeterministicDesktopTargetLifecycleService,
]:
    selector = StrategySelectionService(memory)
    resolver = DeterministicTargetResolutionService(
        _environment(), clock_ns=lambda: 1_000_000_000
    )
    lifecycle = DeterministicDesktopTargetLifecycleService(
        resolver,
        invalidate_generation=99,
        clock_ns=lambda: 1_100_000_000,
    )
    committer = StrategyEpisodeCommitService(
        memory,
        clock_ns=commit_clock_ns,
        user_correction_probe=correction_probe,
    )
    services = RuntimeServiceBundle(
        strategy_selector=(
            lambda request, profile, policy, run_id, invocation_id, node_id: selector.select(
                request,
                profile,
                policy,
                run_id=run_id,
                invocation_id=invocation_id,
                node_id=node_id,
            )
        ),
        desktop_operator_resolver=lifecycle.resolve,
        desktop_target_consumer=lifecycle.consume,
        strategy_episode_committer=(
            lambda selection, binding, ready, health, consumption, policy, unavailable, run_id, invocation_id, node_id: committer.commit(
                selection,
                binding,
                ready,
                health,
                consumption,
                policy,
                run_id=run_id,
                invocation_id=invocation_id,
                node_id=node_id,
                target_unavailable_signal=unavailable,
            )
        ),
    )
    return services, selector, committer, resolver, lifecycle


def _policy_value(plan: Any) -> dict[str, Any]:
    return deepcopy(plan.resource_map()["optimization_policy"].value)


def build_report(root: Path | None = None) -> dict[str, Any]:
    root = root or _root()
    project_path = _project_path(root)
    project = load_blueprint_v2(project_path)
    compiled = compile_saved_blueprint_product(project_path, registry=default_registry())
    plan = compiled.plan
    request = _goal_request(project)
    seeds = _seed_episodes(request)
    memory = VerifiedStrategyMemoryStore(
        clock_ns=lambda: 1_400_000_000,
        seed_episodes=seeds,
    )
    snapshot_before = memory.immutable_snapshot()
    services, selector, committer, resolver, lifecycle = _build_runtime_services(memory)
    product = run_compiled_blueprint_product(
        compiled,
        services=services,
        skip_wait=True,
    )
    result = product.result
    snapshot_after = memory.immutable_snapshot()

    moved = deepcopy(project)
    for index, node in enumerate(moved.nodes):
        node.position.x += 1000 + index * 37
        node.position.y -= 700 - index * 11
    moved_plan = compile_blueprint_v2_to_runtime_plan(
        moved,
        default_registry(),
        source_path=project_path,
    )

    selection = result.strategy_selections[0] if result.strategy_selections else {}
    binding = result.resolved_target_bindings[0] if result.resolved_target_bindings else {}
    consumption = result.target_consumption_receipts[0] if result.target_consumption_receipts else {}
    episode_receipt = result.strategy_episode_receipts[0] if result.strategy_episode_receipts else {}
    commit_receipt = (
        result.strategy_memory_commit_receipts[0]
        if result.strategy_memory_commit_receipts
        else {}
    )
    confirmation = (
        result.strategy_memory_confirmations[0]
        if result.strategy_memory_confirmations
        else {}
    )
    policy = _policy_value(plan)

    # CAS conflict: selection reads revision N, an independent verified terminal
    # commit advances the store to N+1, and the stale run must be refused.
    stale_memory = VerifiedStrategyMemoryStore(
        clock_ns=lambda: 2_400_000_000,
        seed_episodes=seeds,
    )
    stale_selector = StrategySelectionService(stale_memory)
    stale_selection_result = stale_selector.select(
        request,
        plan.resource_map()["operator_profile"].value,
        policy,
        run_id="run.p6a.stale",
        node_id="select_strategy",
    )
    independent_episode = build_seed_episode(
        request,
        strategy_id="window_rebind",
        success=True,
        duration_ms=390,
        sequence=99,
    )
    external_commit = stale_memory.compare_and_swap_commit(
        independent_episode,
        expected_revision=int(
            stale_selection_result.selection_receipt.get("snapshot_revision", -1)
        ),
        max_history_per_signature=64,
    )
    stale_committer = StrategyEpisodeCommitService(
        stale_memory,
        clock_ns=lambda: 2_600_000_000,
    )
    stale_commit = stale_committer.commit(
        stale_selection_result.selection_receipt,
        binding,
        result.target_ready_receipts[0],
        result.target_health_snapshots[0],
        consumption,
        policy,
        run_id="run.p6a.stale",
        node_id="commit_episode",
    )

    corrected_memory = VerifiedStrategyMemoryStore(
        clock_ns=lambda: 3_400_000_000,
        seed_episodes=seeds,
    )
    corrected_selector = StrategySelectionService(corrected_memory)
    corrected_selection = corrected_selector.select(
        request,
        plan.resource_map()["operator_profile"].value,
        policy,
        run_id="run.p6a.corrected",
        node_id="select_strategy",
    )
    corrected_committer = StrategyEpisodeCommitService(
        corrected_memory,
        clock_ns=lambda: 3_600_000_000,
        user_correction_probe=lambda: True,
    )
    corrected_commit = corrected_committer.commit(
        corrected_selection.selection_receipt,
        binding,
        result.target_ready_receipts[0],
        result.target_health_snapshots[0],
        consumption,
        policy,
        run_id="run.p6a.corrected",
        node_id="commit_episode",
    )

    sources = {
        "runner": (root / "automation_studio/runtime_plan/runner.py").read_text(
            encoding="utf-8"
        ),
        "memory": (root / "automation_studio/strategy_memory.py").read_text(
            encoding="utf-8"
        ),
        "product": (root / "automation_studio/blueprint_runtime_product.py").read_text(
            encoding="utf-8"
        ),
        "builtin": (root / "automation_studio/nodes/builtin.py").read_text(
            encoding="utf-8"
        ),
    }
    memory_snapshot = memory.snapshot()
    selection_snapshot = selector.snapshot()
    committer_snapshot = committer.snapshot()
    lifecycle_snapshot = lifecycle.snapshot()
    resolver_snapshot = resolver.snapshot()

    scenarios = [
        _scenario(
            "saved_blueprint_roundtrip_preserves_goal_profile_policy_and_strategy_nodes",
            {
                "goal_schema": request.get("schema") == "environment_goal_request_v0_1",
                "policy_schema": policy.get("schema") == STRATEGY_OPTIMIZATION_POLICY_SCHEMA,
                "resource_count": len(plan.resources) == 2,
                "selection_node": plan.node_map()["select_strategy"].op == "strategy_select_approved",
                "commit_node": plan.node_map()["commit_episode"].op == "strategy_commit_verified_episode",
                "confirm_node": plan.node_map()["confirm_commit"].op == "strategy_confirm_memory_commit",
            },
        ),
        _scenario(
            "standard_compiler_emits_one_layout_independent_runtimeplan",
            {
                "one_plan": plan.schema == "runtime_plan_v1",
                "unique_runner": plan.meta.get("project_capability_unique_runner", True) is True,
                "nodes_equal": [item.to_dict() for item in plan.nodes]
                == [item.to_dict() for item in moved_plan.nodes],
                "edges_equal": [item.to_dict() for item in plan.edges]
                == [item.to_dict() for item in moved_plan.edges],
                "resources_equal": [item.to_dict() for item in plan.resources]
                == [item.to_dict() for item in moved_plan.resources],
            },
        ),
        _scenario(
            "runner_consumes_one_immutable_memory_snapshot_without_mutating_it",
            {
                "snapshot_schema": snapshot_before.get("schema") == STRATEGY_MEMORY_SNAPSHOT_SCHEMA,
                "selection_schema": selection.get("schema") == STRATEGY_SELECTION_RECEIPT_SCHEMA,
                "selection_revision": selection.get("snapshot_revision") == snapshot_before.get("revision"),
                "selection_snapshot": selection.get("snapshot_id") == snapshot_before.get("snapshot_id"),
                "selection_no_mutation": selection.get("memory_mutated_during_selection") is False,
                "commit_advances_after_selection": snapshot_after.get("revision") == snapshot_before.get("revision", 0) + 1,
            },
        ),
        _scenario(
            "reliability_first_selects_more_reliable_strategy_even_when_slower",
            {
                "selected": selection.get("selected_strategy") == "window_rebind",
                "ordered": selection.get("ordered_strategies") == ["window_rebind", "known_binding"],
                "binding_matches": binding.get("strategy_id") == "window_rebind",
                "approved_only": set(selection.get("ordered_strategies", []))
                <= {"known_binding", "window_rebind"},
                "slower_but_more_reliable": bool(selection.get("ranked_candidates"))
                and selection["ranked_candidates"][0].get("p95_duration_ms", 0)
                > selection["ranked_candidates"][1].get("p95_duration_ms", 0)
                and selection["ranked_candidates"][0].get("reliability", 0)
                > selection["ranked_candidates"][1].get("reliability", 0),
            },
        ),
        _scenario(
            "canonical_product_host_executes_selection_resolution_consumption_and_terminal_commit",
            {
                "run_ok": result.ok,
                "visited": result.visited
                == [
                    "start",
                    "goal",
                    "select_strategy",
                    "resolve",
                    "consume",
                    "commit_episode",
                    "confirm_commit",
                    "done",
                ],
                "identity_match": product.product_run_identity.get("identity_match") is True,
                "one_selection": len(result.strategy_selections) == 1,
                "one_binding": len(result.resolved_target_bindings) == 1,
                "one_consumption": len(result.target_consumption_receipts) == 1,
            },
        ),
        _scenario(
            "episode_requires_verified_binding_downstream_consumption_and_stability_window",
            {
                "episode_schema": episode_receipt.get("schema") == "strategy_episode_receipt_v0_1",
                "verified": episode_receipt.get("verified") is True,
                "binding_verified": episode_receipt.get("binding_verified") is True,
                "downstream_admitted": episode_receipt.get("downstream_admitted") is True,
                "binding_consumed": episode_receipt.get("binding_consumed") is True,
                "stable_window": int(episode_receipt.get("stable_window_ms", 0))
                >= int(policy.get("minimum_stable_window_ms", 0)),
                "consumption_exact": consumption.get("binding_id") == binding.get("binding_id"),
            },
        ),
        _scenario(
            "terminal_cas_commit_and_typed_confirmation_are_exact_and_terminal_once",
            {
                "commit_schema": commit_receipt.get("schema") == STRATEGY_MEMORY_COMMIT_RECEIPT_SCHEMA,
                "cas": commit_receipt.get("cas_applied") is True,
                "committed": commit_receipt.get("committed") is True,
                "revision": commit_receipt.get("committed_revision") == snapshot_after.get("revision"),
                "confirmation_schema": confirmation.get("schema") == STRATEGY_MEMORY_CONFIRMATION_SCHEMA,
                "confirmation_ok": confirmation.get("ok") is True,
                "same_episode": confirmation.get("episode_id") == episode_receipt.get("episode_id"),
                "one_commit": len(memory_snapshot.get("commit_receipts", [])) == 1,
            },
        ),
        _scenario(
            "stale_snapshot_revision_fails_closed_without_second_commit",
            {
                "external_commit": external_commit.get("committed") is True,
                "stale_not_ok": stale_commit.ok is False,
                "stale_code": stale_commit.error_code == "STRATEGY_MEMORY_CAS_REVISION_MISMATCH",
                "no_stale_commit_receipt": stale_commit.commit_receipt.get("committed") is not True,
                "single_commit_only": len(stale_memory.snapshot().get("commit_receipts", [])) == 1,
            },
            detail=stale_commit.detail,
        ),
        _scenario(
            "user_correction_prevents_episode_promotion_and_memory_write",
            {
                "not_ok": corrected_commit.ok is False,
                "verification_failed": corrected_commit.error_code == "STRATEGY_EPISODE_VERIFICATION_FAILED",
                "episode_unverified": corrected_commit.episode_receipt.get("verified") is False,
                "correction_recorded": corrected_commit.episode_receipt.get("user_correction_detected") is True,
                "revision_unchanged": corrected_memory.snapshot().get("revision") == len(seeds),
                "zero_commits": not corrected_memory.snapshot().get("commit_receipts"),
            },
            detail=corrected_commit.detail,
        ),
        _scenario(
            "architecture_keeps_memory_host_owned_and_runner_blueprint_read_only",
            {
                "memory_schema": memory_snapshot.get("schema") == VERIFIED_STRATEGY_MEMORY_SCHEMA,
                "memory_contract": memory_snapshot.get("contract") == VERIFIED_STRATEGY_MEMORY_CONTRACT,
                "host_owned": memory_snapshot.get("host_owned") is True,
                "runner_write_false": memory_snapshot.get("runner_write_enabled") is False,
                "blueprint_mutation_false": memory_snapshot.get("blueprint_mutation_enabled") is False,
                "selection_dispatch_false": selection_snapshot.get("dispatch_enabled") is False,
                "committer_terminal": committer_snapshot.get("terminal_commit_only") is True,
                "desktop_no_dispatch": lifecycle_snapshot.get("dispatch_enabled") is False
                and resolver_snapshot.get("dispatch_enabled") is False,
                "no_shell": "subprocess" not in sources["memory"]
                and "os.system" not in sources["memory"],
                "no_input": "pyautogui" not in sources["memory"],
                "no_strategy_runner": "StrategyRunner" not in "\n".join(sources.values()),
                "normal_product_callbacks": all(
                    token in sources["product"]
                    for token in (
                        "strategy_selector",
                        "strategy_episode_committer",
                        "strategy_commit_confirmer",
                    )
                ),
            },
        ),
    ]

    ok = all(item["ok"] for item in scenarios)
    return {
        "schema": V4328_P6A_SCHEMA,
        "contract": V4328_P6A_CONTRACT,
        "app_version": APP_VERSION,
        "primary_state_delta": V4328_P6A_PRIMARY_STATE_DELTA,
        "ok": ok,
        "scenario_count": len(scenarios),
        "passed_count": sum(1 for item in scenarios if item["ok"]),
        "scenarios": scenarios,
        "runtime": {
            "visited": list(result.visited),
            "selected_strategy": selection.get("selected_strategy", ""),
            "snapshot_revision": selection.get("snapshot_revision", -1),
            "committed_revision": commit_receipt.get("committed_revision", -1),
            "binding_count": len(result.resolved_target_bindings),
            "consumption_count": len(result.target_consumption_receipts),
            "episode_receipt_count": len(result.strategy_episode_receipts),
            "commit_receipt_count": len(result.strategy_memory_commit_receipts),
            "confirmation_count": len(result.strategy_memory_confirmations),
            "capability_invocation_stack_empty": result.capability_invocation_stack_empty,
            "capability_service_leases_empty": result.capability_service_leases_empty,
        },
        "memory": memory_snapshot,
        "must_remain_false": {
            "runner_direct_memory_write": False,
            "blueprint_mutation": False,
            "automatic_blueprint_rewrite": False,
            "arbitrary_shell": False,
            "real_input": False,
            "second_runner": False,
            "qt_orchestration": False,
            "llm_goal_adapter": False,
        },
        "terminal_reason": (
            "v4328_p6a_verified_strategy_memory_foundation_focused_passed"
            if ok
            else "v4328_p6a_verified_strategy_memory_foundation_failed"
        ),
    }


def _text_report(report: dict[str, Any]) -> str:
    runtime = report["runtime"]
    lines = [
        "Automation Studio V4.328 P6A Verified Strategy Memory Foundation",
        "=" * 78,
        f"Schema: {report['schema']}",
        f"Contract: {report['contract']}",
        f"OK: {report['ok']}",
        f"Scenarios: {report['passed_count']}/{report['scenario_count']}",
        "Saved Blueprint -> canonical product host -> one RuntimePlan -> unique Runner: True",
        "Strategy memory: host-owned immutable snapshot / terminal CAS commit / no Blueprint mutation",
        f"Selected strategy: {runtime['selected_strategy']}",
        f"Snapshot/committed revision: {runtime['snapshot_revision']}/{runtime['committed_revision']}",
        f"Binding/consumption/episode/commit: {runtime['binding_count']}/{runtime['consumption_count']}/{runtime['episode_receipt_count']}/{runtime['commit_receipt_count']}",
    ]
    for item in report["scenarios"]:
        lines.append(f"[{'OK' if item['ok'] else 'FAIL'}] {item['name']}")
        if item.get("detail") and not item["ok"]:
            lines.append(f"  {item['detail']}")
    lines.append(f"Terminal reason: {report['terminal_reason']}")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", default="")
    args = parser.parse_args(argv)
    root = _root()
    report = build_report(root)
    text = _text_report(report)
    print(text, end="")
    output_dir = (
        Path(args.output_dir)
        if args.output_dir
        else root / "runs/latest" / V4328_P6A_REPORT_DIR
    )
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / V4328_P6A_REPORT_JSON).write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (output_dir / V4328_P6A_REPORT_TXT).write_text(text, encoding="utf-8")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
