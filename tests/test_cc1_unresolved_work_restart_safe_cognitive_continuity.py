from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path

import pytest

from automation_studio.unresolved_work import (
    NEXT_ACTOR_RESIDENT,
    NEXT_ACTOR_USER,
    PENDING_KIND_CLARIFICATION,
    PENDING_KIND_RETRY_AFTER_FAILURE,
    RESUME_ROUTE_FRESH_RESIDENT_REQUEST,
    RESUME_ROUTE_USER_DECISION,
    STATUS_ABANDONED,
    STATUS_RESOLVED,
    UnresolvedWorkError,
    UnresolvedWorkService,
)
from automation_studio.unresolved_work_repository import (
    UnresolvedWorkRepository,
    UnresolvedWorkRepositoryError,
)


def _digest(text: str) -> str:
    return "sha256:" + sha256(text.encode("utf-8")).hexdigest()


def _service(tmp_path: Path, now: list[int] | None = None) -> UnresolvedWorkService:
    clock = now or [1_000]
    return UnresolvedWorkService(
        UnresolvedWorkRepository(tmp_path / "continuity" / "unresolved.json"),
        now_ms=lambda: clock[0],
    )


def _create(service: UnresolvedWorkService, *, work_id: str = "work.alpha", scope: str = "local_owner"):
    return service.create_unresolved(
        work_id=work_id,
        root_request_id="request.root.1",
        goal_ref="goal.ref.open_inventory",
        goal_sha256=_digest("open inventory"),
        current_stage="WAITING_FOR_CLARIFICATION",
        reason="MISSING_TARGET_ITEM",
        pending_kind=PENDING_KIND_CLARIFICATION,
        required_next_actor=NEXT_ACTOR_USER,
        allowed_resume_route=RESUME_ROUTE_USER_DECISION,
        user_scope_id=scope,
        evidence_refs=("receipt:abc", "scene:7"),
        dialogue_hashes=(_digest("which item?"),),
    )


def test_cc1_survives_restart_and_discovers_metadata_read_only(tmp_path: Path) -> None:
    service = _service(tmp_path)
    created = _create(service)

    restarted = _service(tmp_path)
    snapshot = restarted.startup_discover()

    assert snapshot.repository_revision == 1
    assert [item.work_id for item in snapshot.records] == [created.work_id]
    payload = snapshot.to_dict()
    assert payload["read_only"] is True
    assert payload["old_request_resumed"] is False
    assert payload["old_run_resumed"] is False
    assert payload["runtime_state_restored"] is False
    assert payload["input_ownership_restored"] is False
    assert payload["framelease_restored"] is False
    assert payload["mcp_session_restored"] is False


def test_cc1_continuation_is_fresh_proposal_only(tmp_path: Path) -> None:
    service = _service(tmp_path)
    created = _create(service)
    proposal = service.prepare_fresh_continuation(created.work_id).to_dict()

    assert proposal["fresh_request_required"] is True
    assert proposal["explicit_user_or_policy_decision_required"] is True
    assert proposal["old_request_resumed"] is False
    assert proposal["old_run_resumed"] is False
    assert proposal["runtime_plan_restored"] is False
    assert proposal["runner_restored"] is False
    assert proposal["input_ownership_restored"] is False
    assert proposal["held_input_restored"] is False
    assert proposal["framelease_restored"] is False
    assert proposal["capture_subscription_restored"] is False
    assert proposal["mcp_session_restored"] is False
    assert proposal["worker_process_restored"] is False
    assert proposal["execution_authority"] is False


def test_cc1_record_updates_are_revisioned_and_stale_record_update_fails(tmp_path: Path) -> None:
    clock = [1_000]
    service = _service(tmp_path, clock)
    created = _create(service)
    clock[0] = 2_000
    updated = service.update_unresolved(
        created.work_id,
        current_stage="READY_FOR_FRESH_REQUEST",
        reason="USER_CLARIFIED",
        pending_kind=PENDING_KIND_RETRY_AFTER_FAILURE,
        required_next_actor=NEXT_ACTOR_RESIDENT,
        allowed_resume_route=RESUME_ROUTE_FRESH_RESIDENT_REQUEST,
        evidence_refs=("receipt:abc",),
        dialogue_hashes=(_digest("clarified"),),
        expected_record_revision=1,
    )
    assert updated.record_revision == 2
    assert updated.created_at_ms == created.created_at_ms
    assert updated.updated_at_ms == 2_000
    assert updated.content_hash != created.content_hash

    with pytest.raises(UnresolvedWorkError, match="RECORD_REVISION_CONFLICT"):
        service.update_unresolved(
            created.work_id,
            current_stage="stale",
            reason="stale",
            pending_kind=PENDING_KIND_CLARIFICATION,
            required_next_actor=NEXT_ACTOR_USER,
            allowed_resume_route=RESUME_ROUTE_USER_DECISION,
            expected_record_revision=1,
        )


def test_cc1_repository_cas_fails_closed(tmp_path: Path) -> None:
    service = _service(tmp_path)
    _create(service)
    repo = service.repository
    state = repo.load()
    target = dict(state)
    target["revision"] = 1
    with pytest.raises(UnresolvedWorkRepositoryError, match="REVISION_CONFLICT"):
        repo.compare_and_swap(target, expected_revision=0)


def test_cc1_scope_isolation_and_terminal_records_leave_startup_snapshot(tmp_path: Path) -> None:
    clock = [1_000]
    service = _service(tmp_path, clock)
    owner = _create(service, work_id="work.owner", scope="local_owner")
    guest = _create(service, work_id="work.guest", scope="guest")

    assert [r.work_id for r in service.startup_discover(user_scope_id="guest").records] == [guest.work_id]

    clock[0] = 3_000
    resolved = service.mark_terminal(
        owner.work_id,
        terminal_state=STATUS_RESOLVED,
        expected_record_revision=owner.record_revision,
        reason="FRESH_CONTINUATION_COMPLETED",
    )
    assert resolved.status == STATUS_RESOLVED
    assert resolved.terminal_state == STATUS_RESOLVED
    assert [r.work_id for r in service.startup_discover().records] == [guest.work_id]

    clock[0] = 4_000
    abandoned = service.mark_terminal(
        guest.work_id,
        terminal_state=STATUS_ABANDONED,
        expected_record_revision=guest.record_revision,
        reason="USER_ABANDONED",
    )
    assert abandoned.status == STATUS_ABANDONED
    assert service.startup_discover().records == ()


def test_cc1_state_never_accepts_live_runtime_fields(tmp_path: Path) -> None:
    service = _service(tmp_path)
    created = _create(service)
    path = service.repository.path
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["records"][0]["runtime_plan"] = {"nodes": []}
    # Recompute repository hash to prove field-level validation, not just corruption hash, rejects it.
    from automation_studio.unresolved_work_repository import _state_hash  # type: ignore

    payload["state_hash"] = _state_hash(payload)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")

    with pytest.raises(UnresolvedWorkError, match="FORBIDDEN_RUNTIME_FIELD"):
        service.startup_discover()

    assert created.work_id == "work.alpha"


def test_cc1_dialogue_is_hash_only_not_raw_text(tmp_path: Path) -> None:
    service = _service(tmp_path)
    secret = "DO_NOT_PERSIST_RAW_DIALOGUE_987654321"
    service.create_unresolved(
        work_id="work.hashonly",
        root_request_id="request.2",
        goal_ref="goal.hashonly",
        goal_sha256=_digest("goal"),
        current_stage="WAITING",
        reason="NEED_USER_DECISION",
        pending_kind=PENDING_KIND_CLARIFICATION,
        required_next_actor=NEXT_ACTOR_USER,
        allowed_resume_route=RESUME_ROUTE_USER_DECISION,
        dialogue_hashes=(_digest(secret),),
    )
    raw = service.repository.path.read_text(encoding="utf-8")
    assert secret not in raw
    assert _digest(secret) in raw


def test_cc1_corruption_unknown_schema_and_invalid_hash_fail_closed(tmp_path: Path) -> None:
    service = _service(tmp_path)
    _create(service)
    path = service.repository.path

    path.write_text("{truncated", encoding="utf-8")
    with pytest.raises(UnresolvedWorkRepositoryError, match="READ_FAILED"):
        service.startup_discover()

    service = _service(tmp_path / "other")
    _create(service)
    path = service.repository.path
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["schema"] = "future_unknown"
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(UnresolvedWorkRepositoryError, match="SCHEMA_INVALID"):
        service.startup_discover()


def test_cc1_source_has_no_execution_imports_or_hidden_resume_api() -> None:
    root = Path(__file__).resolve().parents[1]
    source = (root / "automation_studio" / "unresolved_work.py").read_text(encoding="utf-8")
    repository = (root / "automation_studio" / "unresolved_work_repository.py").read_text(encoding="utf-8")
    combined = source + "\n" + repository

    forbidden_imports = (
        "runtime_plan.runner",
        "canonical_product_run_service",
        "canonical_application_run_service",
        "input_ownership",
        "resident_local_control",
        "external_agent",
        "mcp",
    )
    for token in forbidden_imports:
        assert f"import {token}" not in combined
        assert f"from automation_studio.{token}" not in combined

    assert "def resume_old_run" not in combined
    assert "def restore_runtime_plan" not in combined
    assert "fresh_request_required" in source
    assert "old_run_resumed" in source


def test_cc1_resident_host_discovers_unresolved_work_on_startup_without_resuming(tmp_path: Path) -> None:
    from automation_studio.resident_application_host import ResidentApplicationHost

    path = tmp_path / "resident" / "unresolved.json"
    service = UnresolvedWorkService(UnresolvedWorkRepository(path), now_ms=lambda: 1_000)
    created = _create(service, work_id="work.resident.startup")

    host = ResidentApplicationHost(
        process_id=4242,
        now_ms=lambda: 2_000,
        unresolved_work_path=path,
    )
    try:
        snapshot = host.unresolved_work_startup_snapshot()
        assert snapshot["available"] is True
        assert snapshot["unresolved_count"] == 1
        assert snapshot["records"][0]["work_id"] == created.work_id
        assert snapshot["old_request_resumed"] is False
        assert snapshot["old_run_resumed"] is False
        assert snapshot["runtime_state_restored"] is False

        continuation = host.prepare_unresolved_work_continuation(created.work_id)
        assert continuation["fresh_request_required"] is True
        assert continuation["execution_authority"] is False
        assert continuation["old_run_resumed"] is False
        assert host.health().active_run_id == ""
    finally:
        host.shutdown(timeout=0.1)
