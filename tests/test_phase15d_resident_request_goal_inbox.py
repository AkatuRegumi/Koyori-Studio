from __future__ import annotations

import ast
from copy import deepcopy
from pathlib import Path
import threading
import time
from types import SimpleNamespace

from automation_studio.blueprint_v2 import BlueprintV2Node, load_blueprint_v2, save_blueprint_v2
from automation_studio.blueprint_v2.models import Position
from automation_studio.canonical_product_run_service_v4254 import V4254_MINIMAL_PROJECT
from automation_studio.nodes.builtin import default_registry
from automation_studio.project_editing_identity import assign_new_project_editing_identity
from automation_studio.resident_application_host import HOST_STATE_IDLE, ResidentApplicationHost
from automation_studio.resident_request_inbox import (
    REQUEST_AUTHORING_FAILED,
    REQUEST_DUPLICATE_ID,
    REQUEST_HOST_REJECTED,
    REQUEST_INBOX_BUSY,
    REQUEST_KIND_NATURAL_LANGUAGE_GOAL,
    REQUEST_KIND_RUN_SAVED_BLUEPRINT,
    REQUEST_RUN_ACCEPTED,
    ResidentNaturalLanguageGoalRequest,
    ResidentRequestInbox,
    ResidentRunOptions,
    ResidentRunSavedBlueprintRequest,
)

ROOT = Path(__file__).resolve().parents[1]
PROJECT = ROOT / V4254_MINIMAL_PROJECT
BASE_SEED = ROOT / "examples" / "phase13d_learned_behavior_reuse_product_gate" / "environment_seed.blueprint_v2.json"
TITLE = "Automation Studio Phase 13D Learned Behavior Surface"
TOKEN = "KOYORI_PHASE15D_RESIDENT_GOAL_OK"
PHRASE = "请在目标窗口输入 Phase15D 的测试文本"


def _wait_for_idle(host: ResidentApplicationHost, timeout: float = 4.0):
    deadline = time.monotonic() + timeout
    last = host.health()
    while time.monotonic() < deadline:
        last = host.health()
        if last.state == HOST_STATE_IDLE and not last.run_thread_alive:
            return last
        time.sleep(0.005)
    raise AssertionError(f"resident host did not return to IDLE: {last.to_dict()}")


def _deterministic_profile() -> dict:
    return {
        "schema": "goal_adapter_profile_v0_1",
        "profile_id": "goal.adapter.phase15d.deterministic",
        "adapter_mode": "deterministic_phrase_map",
        "allowed_locales": ["zh-CN"],
        "intent_allowlist": ["type_text"],
        "target_kind_allowlist": ["window"],
        "side_effect_allowlist": ["SEND_INPUT"],
        "max_text_length": 512,
        "require_exact_phrase_match": True,
        "phrase_mappings": [
            {
                "mapping_id": "mapping.phase15d.type_text",
                "phrase": PHRASE,
                "locale": "zh-CN",
                "intent": "type_text",
                "requested_state": TOKEN,
                "target": {
                    "schema": "target_descriptor_v0_1",
                    "kind": "window",
                    "title_contains": TITLE,
                },
                "side_effect_policy": "SEND_INPUT",
                "preferred_strategies": ["typed_keyboard_input"],
                "constraints": {},
            }
        ],
    }


def _saved_seed(tmp_path: Path) -> Path:
    project = load_blueprint_v2(BASE_SEED)
    assign_new_project_editing_identity(project)
    project.nodes.append(
        BlueprintV2Node(
            "phase15d_goal_profile",
            "resource.goal_adapter_profile",
            "Goal Adapter Profile",
            Position(-520, 420),
            deepcopy(_deterministic_profile()),
        )
    )
    path = tmp_path / "phase15d_environment_seed.blueprint_v2.json"
    save_blueprint_v2(project, path)
    return path


def test_phase15d_run_saved_blueprint_request_uses_existing_resident_host_and_canonical_run(tmp_path: Path) -> None:
    host = ResidentApplicationHost(journal_path=tmp_path / "resident.json")
    inbox = ResidentRequestInbox(host)
    result = inbox.submit(
        ResidentRunSavedBlueprintRequest(
            project_path=PROJECT,
            request_id="request.saved.phase15d",
            run=ResidentRunOptions(
                execution_mode="dry_run",
                skip_wait=True,
                max_steps=32,
                requested_run_id="run.saved.phase15d",
                source_surface="phase15d_inbox_test",
            ),
        )
    )

    assert result.accepted is True
    assert result.reason == REQUEST_RUN_ACCEPTED
    assert result.kind == REQUEST_KIND_RUN_SAVED_BLUEPRINT
    assert result.run_id == "run.saved.phase15d"
    assert result.queued is False
    _wait_for_idle(host)
    snapshot = host.snapshot(result.run_id)
    assert snapshot is not None and snapshot.terminal is True
    assert inbox.snapshot("request.saved.phase15d") == result
    host.shutdown()


def test_phase15d_natural_language_goal_reuses_phase14_authoring_then_runs_normal_saved_blueprint(tmp_path: Path) -> None:
    seed = _saved_seed(tmp_path)
    target = tmp_path / "resident_authored_goal.blueprint_v2.json"
    host = ResidentApplicationHost(journal_path=tmp_path / "resident.json")
    inbox = ResidentRequestInbox(host, registry=default_registry())

    result = inbox.submit(
        ResidentNaturalLanguageGoalRequest(
            seed_blueprint_path=seed,
            target_blueprint_path=target,
            raw_goal_text=PHRASE,
            locale="zh-CN",
            learned_behavior_paths=(),
            request_id="request.nl.phase15d",
            run=ResidentRunOptions(
                execution_mode="dry_run",
                skip_wait=True,
                max_steps=128,
                requested_run_id="run.nl.phase15d",
                source_surface="phase15d_natural_language_goal",
            ),
        )
    )

    assert result.accepted is True
    assert result.reason == REQUEST_RUN_ACCEPTED
    assert result.kind == REQUEST_KIND_NATURAL_LANGUAGE_GOAL
    assert result.authoring_completed is True
    assert result.authoring_mode == "self_authoring_fallback"
    assert result.authoring_request_id == "request.nl.phase15d"
    assert result.authored_blueprint_path == target.resolve(strict=False).as_posix()
    assert target.is_file()
    authored = load_blueprint_v2(target)
    assert authored.meta.get("contains_goal_behavior") is True

    _wait_for_idle(host)
    snapshot = host.snapshot("run.nl.phase15d")
    assert snapshot is not None and snapshot.terminal is True
    payload = result.to_dict()
    assert payload["runtime_plan_persisted"] is False
    assert payload["mutable_execution_persisted"] is False
    assert payload["raw_goal_text_persisted"] is False
    assert payload["direct_input_authority"] is False
    host.shutdown()


def test_phase15d_default_natural_goal_path_consumes_indexed_learned_library_candidates_before_authoring(tmp_path: Path) -> None:
    candidate_a = (tmp_path / "learned-a.blueprint_v2.json").resolve(strict=False)
    candidate_b = (tmp_path / "learned-b.blueprint_v2.json").resolve(strict=False)
    candidate_a.write_text("{}", encoding="utf-8")
    candidate_b.write_text("{}", encoding="utf-8")
    captured = {}

    def fake_authorer(request, registry, **kwargs):  # type: ignore[no-untyped-def]
        captured["learned"] = tuple(Path(item).resolve(strict=False) for item in request.learned_behavior_paths)
        captured["request_id"] = request.request_id
        source = load_blueprint_v2(PROJECT)
        save_blueprint_v2(source, request.target_blueprint_path)
        return SimpleNamespace(
            saved_path=Path(request.target_blueprint_path).resolve(strict=False),
            mode="learned_behavior_reuse",
            request_id=request.request_id,
        )

    host = ResidentApplicationHost(journal_path=tmp_path / "resident.json")
    inbox = ResidentRequestInbox(
        host,
        goal_authorer=fake_authorer,
        learned_behavior_path_provider=lambda: (candidate_a, candidate_b),
    )
    target = tmp_path / "reuse-parent.blueprint_v2.json"
    result = inbox.submit(
        ResidentNaturalLanguageGoalRequest(
            seed_blueprint_path=PROJECT,
            target_blueprint_path=target,
            raw_goal_text="resident learned reuse",
            locale="zh-CN",
            request_id="request.learned.phase15d",
            run=ResidentRunOptions(
                execution_mode="dry_run",
                skip_wait=True,
                max_steps=32,
                requested_run_id="run.learned.phase15d",
            ),
        )
    )

    assert result.accepted is True
    assert result.authoring_mode == "learned_behavior_reuse"
    assert result.learned_candidate_count == 2
    assert captured["learned"] == (candidate_a, candidate_b)
    assert captured["request_id"] == "request.learned.phase15d"
    _wait_for_idle(host)
    host.shutdown()


def test_phase15d_authoring_failure_does_not_submit_a_run_or_create_hidden_queue(tmp_path: Path) -> None:
    host = ResidentApplicationHost(journal_path=tmp_path / "resident.json")

    def fail_authorer(*args, **kwargs):  # type: ignore[no-untyped-def]
        raise RuntimeError("synthetic authoring failure")

    inbox = ResidentRequestInbox(host, goal_authorer=fail_authorer)
    result = inbox.submit(
        ResidentNaturalLanguageGoalRequest(
            seed_blueprint_path=PROJECT,
            target_blueprint_path=tmp_path / "must-not-exist.blueprint_v2.json",
            raw_goal_text="fail",
            locale="zh-CN",
            learned_behavior_paths=(),
            request_id="request.authoring.failure",
        )
    )

    assert result.accepted is False
    assert result.reason == REQUEST_AUTHORING_FAILED
    assert host.health().active_run_id == ""
    health = inbox.health().to_dict()
    assert health["request_queue_enabled"] is False
    assert health["durable_request_queue_enabled"] is False
    assert health["runtime_plan_queue_enabled"] is False
    host.shutdown()


def test_phase15d_host_busy_is_rejected_not_queued(tmp_path: Path) -> None:
    host = ResidentApplicationHost(journal_path=tmp_path / "resident.json")
    inbox = ResidentRequestInbox(host)
    first = inbox.submit(
        ResidentRunSavedBlueprintRequest(
            PROJECT,
            run=ResidentRunOptions(
                execution_mode="dry_run",
                skip_wait=False,
                max_steps=32,
                requested_run_id="run.phase15d.busy.first",
            ),
            request_id="request.phase15d.busy.first",
        )
    )
    assert first.accepted is True

    second = inbox.submit(
        ResidentRunSavedBlueprintRequest(
            PROJECT,
            run=ResidentRunOptions(
                execution_mode="dry_run",
                skip_wait=True,
                max_steps=32,
                requested_run_id="run.phase15d.busy.second",
            ),
            request_id="request.phase15d.busy.second",
        )
    )
    assert second.accepted is False
    assert second.reason == REQUEST_HOST_REJECTED
    assert second.host_submission["reason"] == "HOST_BUSY"
    assert second.queued is False

    host.command(first.run_id, "cancel", reason="phase15d busy test cleanup")
    _wait_for_idle(host)
    host.shutdown()


def test_phase15d_concurrent_request_materialization_is_nonqueued_and_fails_closed(tmp_path: Path) -> None:
    host = ResidentApplicationHost(journal_path=tmp_path / "resident.json")
    entered = threading.Event()
    release = threading.Event()

    def slow_authorer(request, registry, **kwargs):  # type: ignore[no-untyped-def]
        entered.set()
        assert release.wait(timeout=3.0)
        source = load_blueprint_v2(PROJECT)
        save_blueprint_v2(source, request.target_blueprint_path)
        return SimpleNamespace(
            saved_path=Path(request.target_blueprint_path).resolve(strict=False),
            mode="self_authoring_fallback",
            request_id=request.request_id,
        )

    inbox = ResidentRequestInbox(host, goal_authorer=slow_authorer)
    first_result = {}

    def submit_first():
        first_result["value"] = inbox.submit(
            ResidentNaturalLanguageGoalRequest(
                seed_blueprint_path=PROJECT,
                target_blueprint_path=tmp_path / "slow.blueprint_v2.json",
                raw_goal_text="slow",
                locale="zh-CN",
                learned_behavior_paths=(),
                request_id="request.phase15d.slow",
                run=ResidentRunOptions(
                    execution_mode="dry_run",
                    skip_wait=True,
                    max_steps=32,
                    requested_run_id="run.phase15d.slow",
                ),
            )
        )

    thread = threading.Thread(target=submit_first)
    thread.start()
    assert entered.wait(timeout=2.0)
    second = inbox.submit(
        ResidentRunSavedBlueprintRequest(
            PROJECT,
            request_id="request.phase15d.noqueue",
            run=ResidentRunOptions(execution_mode="dry_run", skip_wait=True, max_steps=32),
        )
    )
    assert second.accepted is False
    assert second.reason == REQUEST_INBOX_BUSY
    assert second.queued is False
    release.set()
    thread.join(timeout=4.0)
    assert not thread.is_alive()
    assert first_result["value"].accepted is True
    _wait_for_idle(host)
    host.shutdown()


def test_phase15d_request_ids_are_idempotency_keys_with_bounded_history(tmp_path: Path) -> None:
    host = ResidentApplicationHost(journal_path=tmp_path / "resident.json")
    inbox = ResidentRequestInbox(host, history_retention=2)
    for index in range(2):
        result = inbox.submit(
            ResidentRunSavedBlueprintRequest(
                PROJECT,
                request_id=f"request.phase15d.{index}",
                run=ResidentRunOptions(
                    execution_mode="dry_run",
                    skip_wait=True,
                    max_steps=32,
                    requested_run_id=f"run.phase15d.{index}",
                ),
            )
        )
        assert result.accepted is True
        _wait_for_idle(host)

    duplicate = inbox.submit(
        ResidentRunSavedBlueprintRequest(PROJECT, request_id="request.phase15d.1")
    )
    assert duplicate.accepted is False
    assert duplicate.reason == REQUEST_DUPLICATE_ID

    third = inbox.submit(
        ResidentRunSavedBlueprintRequest(
            PROJECT,
            request_id="request.phase15d.2",
            run=ResidentRunOptions(
                execution_mode="dry_run",
                skip_wait=True,
                max_steps=32,
                requested_run_id="run.phase15d.2",
            ),
        )
    )
    assert third.accepted is True
    _wait_for_idle(host)
    assert [item.request_id for item in inbox.recent()] == ["request.phase15d.1", "request.phase15d.2"]
    assert inbox.snapshot("request.phase15d.0") is None
    host.shutdown()


def test_phase15d_resident_request_inbox_has_no_runner_runtimeplan_or_input_authority() -> None:
    path = ROOT / "automation_studio" / "resident_request_inbox.py"
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported_modules = set()
    imported_names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported_modules.add(str(node.module or ""))
            imported_names.update(alias.name for alias in node.names)

    assert not any(module.endswith("runtime_plan.runner") for module in imported_modules)
    for forbidden in (
        "RuntimePlan",
        "InputService",
        "RuntimeServiceBundle",
        "run_canonical_product",
        "run_compiled_blueprint_product",
        "compile_saved_blueprint_product",
    ):
        assert forbidden not in imported_names
    assert "author_goal_to_new_blueprint" in imported_names
    assert "learned_behavior_paths_for_goal_authoring" in imported_names
    assert "ResidentApplicationHost" in imported_names


def test_phase15d_natural_goal_text_is_not_written_to_resident_run_journal(tmp_path: Path) -> None:
    secret_goal = "PHASE15D_RAW_GOAL_MUST_NOT_ENTER_RUN_JOURNAL"
    target = tmp_path / "journal-safe.blueprint_v2.json"

    def fake_authorer(request, registry, **kwargs):  # type: ignore[no-untyped-def]
        source = load_blueprint_v2(PROJECT)
        save_blueprint_v2(source, request.target_blueprint_path)
        return SimpleNamespace(
            saved_path=Path(request.target_blueprint_path).resolve(strict=False),
            mode="self_authoring_fallback",
            request_id=request.request_id,
        )

    journal = tmp_path / "resident.json"
    host = ResidentApplicationHost(journal_path=journal)
    inbox = ResidentRequestInbox(host, goal_authorer=fake_authorer)
    result = inbox.submit(
        ResidentNaturalLanguageGoalRequest(
            seed_blueprint_path=PROJECT,
            target_blueprint_path=target,
            raw_goal_text=secret_goal,
            locale="zh-CN",
            learned_behavior_paths=(),
            request_id="request.phase15d.journal.safe",
            run=ResidentRunOptions(
                execution_mode="dry_run",
                skip_wait=True,
                max_steps=32,
                requested_run_id="run.phase15d.journal.safe",
            ),
        )
    )
    assert result.accepted is True
    _wait_for_idle(host)
    assert secret_goal.encode("utf-8") not in journal.read_bytes()
    host.shutdown()
