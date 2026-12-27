from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from automation_studio.cognition_activation_ingress import CognitionActivationIngress
from automation_studio.learned_capability_registry import LearnedCapabilityRegistryResult
from automation_studio.resident_application_host import ResidentApplicationHost
from automation_studio.resident_cognition_observation_activation import ResidentRA2BoundedObservationActivation
from automation_studio.resident_local_control import (
    CONTROL_UNRESOLVED_WORK_RESUME,
    ResidentLocalControlServer,
)
from automation_studio.strategy_memory import STRATEGY_MEMORY_SNAPSHOT_SCHEMA
from automation_studio.unresolved_work import (
    NEXT_ACTOR_RESIDENT,
    NEXT_ACTOR_USER,
    PENDING_KIND_OBSERVATION,
    PENDING_KIND_RETRY_AFTER_FAILURE,
    PENDING_KIND_USER_DECISION,
    RESUME_ROUTE_FRESH_RESIDENT_REQUEST,
    RESUME_ROUTE_USER_DECISION,
)


class EmptyRegistry:
    def query(self, query, *, ensure_current=True):
        return LearnedCapabilityRegistryResult(
            query_id=query.query_id,
            registry_revision="registry.cf1.1",
            matches=(),
        )


def _strategy_snapshot() -> dict:
    return {
        "schema": STRATEGY_MEMORY_SNAPSHOT_SCHEMA,
        "revision": 1,
        "captured_at_ns": 1,
        "performance": [],
        "episode_count": 0,
        "snapshot_hash": "sha256:" + "a" * 64,
        "snapshot_id": "strategy.snapshot.cf1",
    }


def _scene(frame: int, *, confidence: float, fresh: bool = True) -> dict:
    return {
        "frame_id": f"frame-{frame}",
        "coordinate_space": "screen",
        "observed_at_ms": 20_000 + frame,
        "fresh": fresh,
        "confidence_summary": {"decision_confidence": confidence},
        "perception": {
            "frame_manifest": {
                "frame_id": f"frame-{frame}",
                "materialization_id": f"mat-{frame}",
                "source_generation": frame,
                "backend_generation": 1,
                "device_generation": 1,
                "window_generation": 1,
                "coordinate_space": "screen",
                "captured_at_monotonic": 200.0 + frame,
            },
            "conflict_summary": {"conflicts": [], "held_count": 0, "rejected_count": 0},
        },
    }


def _ra2_payload(*, disposition: str, goal_ref: str = "goal.cf1", subject_ref: str = "subject.cf1") -> dict:
    if disposition == "REQUEST_OBSERVATION":
        reason = "OBSERVATION_REQUIRED"
    elif disposition in {"SUSPEND_UNRESOLVED", "SUSPENDED"}:
        reason = "AMBIGUITY_REMAINS_UNRESOLVED"
    else:
        reason = disposition
    return {
        "activation_kind": "RA2_SCENE_AMBIGUITY",
        "ok": True,
        "activated": True,
        "reason": reason,
        "source_ref": "ra2-scene-source:sha256:" + "1" * 64,
        "proposal_only": True,
        "execution_authority": False,
        "runtime_plan_authority": False,
        "runner_authority": False,
        "input_authority": False,
        "capture_authority": False,
        "automatic_retry": False,
        "ra2_result": {
            "ok": True,
            "terminal_reason": reason,
            "disposition": disposition,
            "ambiguity_evidence": {
                "goal_ref": goal_ref,
                "subject_ref": subject_ref,
                "scene_ref": "scene-ambiguity:sha256:" + "2" * 64,
                "conflict_refs": [],
                "source_evidence_refs": ["scene-source:sha256:" + "3" * 64],
            },
            "final_state": {
                "goal_ref": goal_ref,
                "root_request_id": f"ra2.product:{goal_ref}:{subject_ref}",
                "cognitive_state_id": "old-process-state-must-not-return",
                "beliefs": [{"proposition": "old-process-belief-must-not-return"}],
            },
            "observation_request_ref": "ra2-observation-request:sha256:" + "4" * 64,
        },
        "scene_state": {"old": "scene-must-not-return"},
    }


def _server(host: ResidentApplicationHost, tmp_path: Path, *, fresh_scene: dict) -> tuple[ResidentLocalControlServer, list[int]]:
    calls = [0]

    def fresh_once():
        calls[0] += 1
        return SimpleNamespace(
            ok=True,
            reason="OBSERVATION_FRESH_CYCLE_OK",
            scene_state=dict(fresh_scene),
            to_dict=lambda: {
                "ok": True,
                "reason": "OBSERVATION_FRESH_CYCLE_OK",
                "observation_session_id": f"cf1-session-{calls[0]}",
                "scene_state": dict(fresh_scene),
            },
        )

    # The fresh observation authority remains the Resident Host.  Replacing the
    # provider in this focused test changes only the deterministic observation fact.
    host.observe_environment_fresh_once = fresh_once  # type: ignore[method-assign]
    ingress = CognitionActivationIngress(
        capability_registry=EmptyRegistry(),
        strategy_snapshot_provider=_strategy_snapshot,
    )
    mediator = ResidentRA2BoundedObservationActivation(
        cognition_ingress=ingress,
        fresh_observation_provider=host.observe_environment_fresh_once,
    )
    server = ResidentLocalControlServer(
        host,
        object(),
        state_dir=tmp_path / "control",
        request_process_stop=lambda _reason: None,
        started_at_ms=1,
        cognition_activation_ingress=ingress,
        ra2_observation_activation=mediator,
    )
    return server, calls


def test_explicit_restart_resume_uses_one_current_scene_and_resolves_same_ra2_work(tmp_path: Path) -> None:
    unresolved_path = tmp_path / "unresolved.json"
    first = ResidentApplicationHost(
        process_id=9101,
        journal_path=tmp_path / "journal-a.json",
        unresolved_work_path=unresolved_path,
    )
    try:
        created = first.record_cognition_ambiguity_unresolved_work(_ra2_payload(disposition="REQUEST_OBSERVATION"))
        assert created["recorded"] is True
        assert created["pending_kind"] == PENDING_KIND_OBSERVATION
        assert created["required_next_actor"] == NEXT_ACTOR_RESIDENT
        assert created["allowed_resume_route"] == RESUME_ROUTE_FRESH_RESIDENT_REQUEST
        work_id = created["work_id"]
    finally:
        first.shutdown(timeout=0.1)

    restarted = ResidentApplicationHost(
        process_id=9102,
        journal_path=tmp_path / "journal-b.json",
        unresolved_work_path=unresolved_path,
    )
    try:
        assert restarted.unresolved_work_startup_snapshot()["unresolved_count"] == 1
        server, calls = _server(restarted, tmp_path, fresh_scene=_scene(50, confidence=0.99, fresh=True))
        result = server._dispatch(CONTROL_UNRESOLVED_WORK_RESUME, {"work_id": work_id})

        assert result["ok"] is True
        assert result["resumed"] is True
        assert result["explicit_resume"] is True
        assert result["fresh_request_created"] is True
        assert result["fresh_observation_performed"] is True
        assert calls[0] == 1
        assert result["old_request_resumed"] is False
        assert result["old_run_resumed"] is False
        assert result["old_cognitive_state_restored"] is False
        assert result["old_scene_state_restored"] is False
        assert result["automatic_resume"] is False
        assert result["automatic_retry"] is False
        assert result["execution_authority"] is False
        assert result["runtime_plan_authority"] is False
        assert result["runner_authority"] is False
        assert result["input_authority"] is False
        assert result["capture_authority"] is False

        fresh_activation = result["fresh_activation"]
        assert fresh_activation["ra2_result"]["disposition"] == "NO_ACTION"
        fresh_state = fresh_activation["ra2_result"]["final_state"]
        assert fresh_state["cognitive_state_id"].startswith("cog.")
        assert fresh_state["cognitive_state_id"] != "old-process-state-must-not-return"
        assert fresh_activation["unresolved_work"]["terminalized"] is True
        assert fresh_activation["unresolved_work"]["work_id"] == work_id
        assert restarted.unresolved_work_snapshot()["unresolved_count"] == 0

        encoded = json.dumps(result, sort_keys=True)
        assert "old-process-state-must-not-return" not in encoded
        assert "old-process-belief-must-not-return" not in encoded
        assert "scene-must-not-return" not in encoded
    finally:
        restarted.shutdown(timeout=0.1)


def test_explicit_restart_resume_updates_same_ra2_work_when_fresh_ambiguity_remains(tmp_path: Path) -> None:
    unresolved_path = tmp_path / "unresolved.json"
    first = ResidentApplicationHost(
        process_id=9201,
        journal_path=tmp_path / "journal-a.json",
        unresolved_work_path=unresolved_path,
    )
    try:
        created = first.record_cognition_ambiguity_unresolved_work(_ra2_payload(disposition="REQUEST_OBSERVATION"))
        work_id = created["work_id"]
        revision = created["record_revision"]
    finally:
        first.shutdown(timeout=0.1)

    restarted = ResidentApplicationHost(
        process_id=9202,
        journal_path=tmp_path / "journal-b.json",
        unresolved_work_path=unresolved_path,
    )
    try:
        server, calls = _server(restarted, tmp_path, fresh_scene=_scene(60, confidence=0.10, fresh=True))
        result = server._dispatch(CONTROL_UNRESOLVED_WORK_RESUME, {"work_id": work_id})
        assert result["resumed"] is True
        assert calls[0] == 1
        assert result["fresh_activation"]["ra2_result"]["disposition"] in {"REQUEST_OBSERVATION", "QUERY_CAPABILITY_REGISTRY", "REQUEST_MODEL_REASONING"}
        continuity = result["fresh_activation"]["unresolved_work"]
        assert continuity["recorded"] is True
        assert continuity["terminalized"] is False
        assert continuity["work_id"] == work_id
        assert continuity["record_revision"] == revision + 1
        current = restarted.unresolved_work_snapshot()
        assert current["unresolved_count"] == 1
        assert current["records"][0]["work_id"] == work_id
        assert current["records"][0]["record_revision"] == revision + 1
    finally:
        restarted.shutdown(timeout=0.1)


def test_user_decision_unresolved_work_never_auto_converts_into_fresh_resident_cognition(tmp_path: Path) -> None:
    host = ResidentApplicationHost(
        process_id=9301,
        journal_path=tmp_path / "journal.json",
        unresolved_work_path=tmp_path / "unresolved.json",
    )
    try:
        created = host.record_cognition_ambiguity_unresolved_work(_ra2_payload(disposition="SUSPEND_UNRESOLVED"))
        assert created["pending_kind"] == PENDING_KIND_USER_DECISION
        assert created["required_next_actor"] == NEXT_ACTOR_USER
        assert created["allowed_resume_route"] == RESUME_ROUTE_USER_DECISION
        server, calls = _server(host, tmp_path, fresh_scene=_scene(70, confidence=0.99, fresh=True))
        result = server._dispatch(CONTROL_UNRESOLVED_WORK_RESUME, {"work_id": created["work_id"]})
        assert result["ok"] is False
        assert result["resumed"] is False
        assert result["reason"] == "UNRESOLVED_WORK_EXPLICIT_USER_DECISION_REQUIRED"
        assert result["fresh_request_created"] is False
        assert result["fresh_observation_performed"] is False
        assert calls[0] == 0
        assert result["automatic_resume"] is False
        assert result["execution_authority"] is False
        assert host.unresolved_work_snapshot()["unresolved_count"] == 1
    finally:
        host.shutdown(timeout=0.1)



def test_ra1_restart_recovery_user_decision_never_auto_reconstructs_candidate_or_run(tmp_path: Path) -> None:
    host = ResidentApplicationHost(
        process_id=9351,
        journal_path=tmp_path / "journal.json",
        unresolved_work_path=tmp_path / "unresolved.json",
    )
    try:
        record = host._unresolved_work_service.create_unresolved  # focused CC1 fixture only
        created = record(
            work_id="work.cf1.ra1",
            root_request_id="canonical-run:run.failed.before.restart",
            goal_ref="goal.cf1.ra1",
            goal_sha256="sha256:" + "8" * 64,
            current_stage="RA1_RECOVERY_REQUIRES_EXPLICIT_FRESH_CONTINUATION",
            reason="VERIFIED_FAILURE_HAS_ALTERNATE_RECOVERY_PROPOSAL",
            pending_kind=PENDING_KIND_RETRY_AFTER_FAILURE,
            required_next_actor=NEXT_ACTOR_USER,
            allowed_resume_route=RESUME_ROUTE_USER_DECISION,
            evidence_refs=("receipt:old-failure",),
        )
        server, calls = _server(host, tmp_path, fresh_scene=_scene(75, confidence=0.99, fresh=True))
        result = server._dispatch(CONTROL_UNRESOLVED_WORK_RESUME, {"work_id": created.work_id})
        assert result["ok"] is False
        assert result["resumed"] is False
        assert result["reason"] == "UNRESOLVED_WORK_EXPLICIT_USER_DECISION_REQUIRED"
        assert calls[0] == 0
        assert result["old_request_resumed"] is False
        assert result["old_run_resumed"] is False
        assert result["old_cognitive_state_restored"] is False
        assert result["automatic_resume"] is False
        assert result["execution_authority"] is False
        assert host.unresolved_work_snapshot()["unresolved_count"] == 1
    finally:
        host.shutdown(timeout=0.1)

def test_fresh_resident_route_with_unrecognized_context_fails_closed_without_observation(tmp_path: Path) -> None:
    host = ResidentApplicationHost(
        process_id=9401,
        journal_path=tmp_path / "journal.json",
        unresolved_work_path=tmp_path / "unresolved.json",
    )
    try:
        service = host._unresolved_work_service  # focused product-boundary fixture only
        record = service.create_unresolved(
            work_id="work.cf1.unknown",
            root_request_id="unknown.product.request",
            goal_ref="goal.cf1.unknown",
            goal_sha256="sha256:" + "9" * 64,
            current_stage="UNKNOWN_FRESH_RESIDENT_STAGE",
            reason="UNKNOWN_CONTEXT",
            pending_kind=PENDING_KIND_OBSERVATION,
            required_next_actor=NEXT_ACTOR_RESIDENT,
            allowed_resume_route=RESUME_ROUTE_FRESH_RESIDENT_REQUEST,
            evidence_refs=("evidence.cf1.unknown",),
        )
        server, calls = _server(host, tmp_path, fresh_scene=_scene(80, confidence=0.99, fresh=True))
        result = server._dispatch(CONTROL_UNRESOLVED_WORK_RESUME, {"work_id": record.work_id})
        assert result["ok"] is False
        assert result["resumed"] is False
        assert result["reason"] == "UNRESOLVED_WORK_FRESH_CONTINUATION_CONTEXT_UNAVAILABLE"
        assert calls[0] == 0
        assert result["automatic_resume"] is False
        assert result["execution_authority"] is False
    finally:
        host.shutdown(timeout=0.1)
