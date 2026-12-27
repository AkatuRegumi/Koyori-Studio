from __future__ import annotations

import ast
from copy import deepcopy
from pathlib import Path

import pytest

from automation_studio.learned_capability_registry import (
    LearnedCapabilityRegistryEntry,
    LearnedCapabilityRegistryMatch,
    LearnedCapabilityRegistryQuery,
    LearnedCapabilityRegistryResult,
)
from automation_studio.product_run_trace import (
    ProductRunFailureCause,
    ProductRunTerminalExplanation,
    ProductRunTrace,
)
from automation_studio.resident_visual_context import (
    RESIDENT_VISUAL_ARTIFACT_SCHEMA,
    RESIDENT_VISUAL_CONTEXT_CONTRACT,
)
from automation_studio.strategy_memory import STRATEGY_MEMORY_SNAPSHOT_SCHEMA
from automation_studio.verified_execution_failure_deliberation import (
    RA1_ARBITER_SUBMISSION_PRESENT,
    RA1_BACKGROUND_THREAD_PRESENT,
    RA1_EXECUTION_AUTHORITY,
    RA1_EXTERNAL_ADVICE_AUTOMATIC,
    RA1_INPUT_AUTHORITY,
    RA1_LEARNED_CAPABILITY_WRITE_AUTHORITY,
    RA1_MODEL_REASONING_AUTOMATIC,
    RA1_RUNTIME_PLAN_AUTHORITY,
    RA1_STRATEGY_MEMORY_WRITE_AUTHORITY,
    RepeatedVerifiedFailureGate,
    VerifiedExecutionFailureDeliberationError,
    VerifiedExecutionFailureDeliberator,
    project_verified_execution_failure,
)


class FakeRegistry:
    def __init__(self, result: LearnedCapabilityRegistryResult):
        self.result = result
        self.calls = 0

    def query(self, query, *, ensure_current=True):
        self.calls += 1
        assert query.query_id == self.result.query_id
        return self.result


def _entry(capability_id: str, revision: str = "1", seed: str = "a") -> LearnedCapabilityRegistryEntry:
    return LearnedCapabilityRegistryEntry(
        entry_key=f"{capability_id}@{revision}",
        capability_id=capability_id,
        revision=revision,
        content_hash="sha256:" + seed * 64,
        intent_family="demo.intent",
        intent_signature={"goal": "demo"},
        effect_signature={"state": "done"},
        applicability={"scene": "demo"},
        admission_state="approved",
        display_name=capability_id,
        description="ra1 fixture",
        semantic_tags=("demo",),
        role_tags=("action",),
        side_effect_policy="OBSERVE",
        input_signatures=(),
        output_signatures=(),
        applicability_terms=(),
        semantic_tokens=("demo",),
        manifest_relative_path=f"manifests/{capability_id}.json",
        manifest_sha256="sha256:" + "c" * 64,
        blueprint_relative_path=f"assets/{capability_id}.blueprint_v2.json",
        blueprint_sha256="sha256:" + "d" * 64,
        provenance={},
    )


def _registry_result(*pairs: tuple[LearnedCapabilityRegistryEntry, int]) -> LearnedCapabilityRegistryResult:
    return LearnedCapabilityRegistryResult(
        query_id="query.ra1",
        registry_revision="registry.ra1.1",
        matches=tuple(
            LearnedCapabilityRegistryMatch(entry=entry, score=score, reasons=("intent_family",))
            for entry, score in pairs
        ),
    )


def _strategy_snapshot(*rows: dict) -> dict:
    return {
        "schema": STRATEGY_MEMORY_SNAPSHOT_SCHEMA,
        "revision": 3,
        "captured_at_ns": 111,
        "performance": [deepcopy(row) for row in rows],
        "episode_count": sum(int(row.get("verified_episode_count", 0)) for row in rows),
        "snapshot_hash": "sha256:" + "e" * 64,
        "snapshot_id": "strategy.snapshot.ra1",
    }


def _trace(run_id: str, *, reason: str = "target verification failed", classification: str = "runner_failure", truncated=False) -> ProductRunTrace:
    cause = ProductRunFailureCause(
        sequence=7,
        phase="runner",
        kind="controller_failure",
        event="controller_task_finished",
        reason=reason,
        entity_id="task:demo",
        caused_by_sequence=6,
    )
    return ProductRunTrace(
        schema="product_run_trace_v0_1",
        contract="canonical_ordered_bounded_phase_controller_control_failure_causality_v0_1",
        revision=9,
        run_id=run_id,
        entries=(),
        phase_spans=(),
        failure_chain=(cause,),
        terminal_explanation=ProductRunTerminalExplanation(
            classification=classification,
            summary="failed",
            terminal_reason="canonical_product_run_runner_failed",
            terminal_state="FAILED",
            failure_phase="runner",
            last_successful_phase="materialization",
            primary_cause_sequence=7,
            cause_chain_sequences=(6, 7),
            input_cleanup_confirmed=True,
        ),
        dropped_entry_count=0,
        truncated=truncated,
    )


def _receipt(run_id: str, *, ok=False, runner_started=True, identity_match=True) -> dict:
    return {
        "schema": "canonical_product_run_service_v0_1",
        "contract": "saved_blueprint_standard_compiler_unique_runner_single_product_run_identity_v0_1",
        "run_id": run_id,
        "source_blueprint_path": "demo.blueprint_v2.json",
        "project_name": "demo",
        "entry_node": "start",
        "ok": ok,
        "phase": "finished",
        "run_state": "failed",
        "terminal_reason": "canonical_product_run_runner_failed",
        "error": "",
        "runner_started": runner_started,
        "runner_run_id": run_id,
        "identity_match": identity_match,
        "runtime_event_count": 10,
        "product_event_count": 3,
        "runner_event_count": 7,
        "service_diagnostic_keys": [],
        "standard_compiler": True,
        "unique_runner": True,
        "second_runner": False,
        "qt_required": False,
    }


def _result(run_id: str) -> dict:
    return {
        "run_id": run_id,
        "ok": False,
        "run_state": "failed",
        "error": "",
        "visited_count": 4,
        "trace_count": 8,
        "controller_result_count": 1,
    }


def _scene(frame: int) -> dict:
    return {
        "frame_id": f"frame-{frame}",
        "coordinate_space": "screen",
        "observed_at_ms": 1000 + frame,
        "fresh": True,
        "perception": {
            "frame_manifest": {
                "frame_id": f"frame-{frame}",
                "materialization_id": "mat-1",
                "source_generation": 1,
                "backend_generation": 1,
                "device_generation": 1,
                "window_generation": 1,
                "coordinate_space": "screen",
                "captured_at_monotonic": 10.0 + frame,
            }
        },
    }


def _visual(frame: int) -> dict:
    return {
        "schema": RESIDENT_VISUAL_ARTIFACT_SCHEMA,
        "contract": RESIDENT_VISUAL_CONTEXT_CONTRACT,
        "artifact_id": f"resident.visual.{frame}",
        "path": f"ignored-{frame}.png",
        "mime_type": "image/png",
        "width": 10,
        "height": 10,
        "byte_size": 100,
        "sha256": __import__("hashlib").sha256(str(frame).encode("ascii")).hexdigest(),
        "created_at_ms": 1000 + frame,
        "expires_at_ms": 2000 + frame,
        "source_observation_session_id": "obs-1",
        "source_frame_manifest": {
            "frame_id": f"frame-{frame}",
            "materialization_id": "mat-1",
            "source_generation": 1,
            "backend_generation": 1,
            "device_generation": 1,
            "window_generation": 1,
            "coordinate_space": "screen",
        },
        "role": "desktop_full",
        "source_region_screen": {},
        "source_region_frame": {},
        "ephemeral": True,
        "durable_memory": False,
        "raw_pixel_payload_in_control_response": False,
        "framelease_persisted": False,
        "live_capture_state_persisted": False,
        "second_capture_producer": False,
        "model_invoked": False,
        "execution_authority": False,
        "input_authority": False,
        "shell_authority": False,
    }


def _failure(
    run_id: str,
    frame: int,
    *,
    reason="target verification failed",
    attempted_capability_ref="learned-capability:cap.failed@1",
    attempt_binding_ref="attempt-binding:stable:cap.failed",
):
    return project_verified_execution_failure(
        receipt=_receipt(run_id),
        run_trace=_trace(run_id, reason=reason),
        result_summary=_result(run_id),
        scene_state=_scene(frame),
        visual_artifacts=[_visual(frame)],
        goal_ref="goal:demo",
        attempted_capability_id="cap.failed",
        attempted_capability_ref=attempted_capability_ref,
        attempt_binding_ref=attempt_binding_ref,
    )


def test_ra1_verified_failure_projection_requires_canonical_failed_runner_trace_result_fresh_scene_and_visual() -> None:
    evidence = _failure("run-1", 1)
    assert evidence.verified is True
    assert evidence.execution_authority is False
    assert evidence.receipt_ref.startswith("canonical-receipt:sha256:")
    assert evidence.result_ref.startswith("canonical-result:sha256:")
    assert evidence.trace_ref.startswith("product-run-trace:sha256:")
    assert evidence.scene_state_ref.startswith("scene-state:sha256:")
    assert evidence.approved_visual_evidence[0].evidence_ref.startswith("approved-visual:")
    assert "ignored-1.png" not in repr(evidence.to_dict())

    with pytest.raises(VerifiedExecutionFailureDeliberationError, match="FAILED_CANONICAL_RECEIPT"):
        project_verified_execution_failure(
            receipt=_receipt("run-ok", ok=True), run_trace=_trace("run-ok"), result_summary=_result("run-ok"),
            scene_state=_scene(2), visual_artifacts=[_visual(2)], goal_ref="goal:demo",
            attempted_capability_id="cap.failed", attempted_capability_ref="capability:cap.failed@1",
            attempt_binding_ref="binding:ok",
        )

    stale = _scene(2); stale["fresh"] = False
    with pytest.raises(VerifiedExecutionFailureDeliberationError, match="FRESH_SCENE_STATE_REQUIRED"):
        project_verified_execution_failure(
            receipt=_receipt("run-stale"), run_trace=_trace("run-stale"), result_summary=_result("run-stale"),
            scene_state=stale, visual_artifacts=[_visual(2)], goal_ref="goal:demo",
            attempted_capability_id="cap.failed", attempted_capability_ref="capability:cap.failed@1",
            attempt_binding_ref="binding:stale",
        )


def test_ra1_rejects_cancel_timeout_truncated_or_identity_mismatched_failure_evidence() -> None:
    for classification in ("cancelled", "timeout"):
        with pytest.raises(VerifiedExecutionFailureDeliberationError, match="VERIFIED_RUNNER_FAILURE_REQUIRED"):
            project_verified_execution_failure(
                receipt=_receipt("run-x"), run_trace=_trace("run-x", classification=classification), result_summary=_result("run-x"),
                scene_state=_scene(3), visual_artifacts=[_visual(3)], goal_ref="goal:demo",
                attempted_capability_id="cap.failed", attempted_capability_ref="capability:cap.failed@1",
                attempt_binding_ref="binding:x",
            )
    with pytest.raises(VerifiedExecutionFailureDeliberationError, match="TRUNCATED_FAILURE_TRACE_REJECTED"):
        project_verified_execution_failure(
            receipt=_receipt("run-t"), run_trace=_trace("run-t", truncated=True), result_summary=_result("run-t"),
            scene_state=_scene(4), visual_artifacts=[_visual(4)], goal_ref="goal:demo",
            attempted_capability_id="cap.failed", attempted_capability_ref="capability:cap.failed@1",
            attempt_binding_ref="binding:t",
        )
    with pytest.raises(VerifiedExecutionFailureDeliberationError, match="RUN_IDENTITY_MATCH_REQUIRED"):
        project_verified_execution_failure(
            receipt=_receipt("run-i", identity_match=False), run_trace=_trace("run-i"), result_summary=_result("run-i"),
            scene_state=_scene(5), visual_artifacts=[_visual(5)], goal_ref="goal:demo",
            attempted_capability_id="cap.failed", attempted_capability_ref="capability:cap.failed@1",
            attempt_binding_ref="binding:i",
        )


def test_ra1_visual_approval_gate_is_reference_only_and_requires_scene_identity_match() -> None:
    bad = _visual(6)
    bad["raw_pixel_payload_in_control_response"] = True
    with pytest.raises(VerifiedExecutionFailureDeliberationError, match="AUTHORITY_OR_RAW_PAYLOAD_INVALID"):
        project_verified_execution_failure(
            receipt=_receipt("run-v"), run_trace=_trace("run-v"), result_summary=_result("run-v"),
            scene_state=_scene(6), visual_artifacts=[bad], goal_ref="goal:demo",
            attempted_capability_id="cap.failed", attempted_capability_ref="capability:cap.failed@1",
            attempt_binding_ref="binding:v",
        )
    mismatch = _visual(6)
    mismatch["source_frame_manifest"]["frame_id"] = "other-frame"
    with pytest.raises(VerifiedExecutionFailureDeliberationError, match="SCENE_IDENTITY_MISMATCH"):
        project_verified_execution_failure(
            receipt=_receipt("run-v2"), run_trace=_trace("run-v2"), result_summary=_result("run-v2"),
            scene_state=_scene(6), visual_artifacts=[mismatch], goal_ref="goal:demo",
            attempted_capability_id="cap.failed", attempted_capability_ref="capability:cap.failed@1",
            attempt_binding_ref="binding:v2",
        )


def test_ra1_repeated_gate_requires_distinct_run_and_strictly_newer_scene() -> None:
    gate = RepeatedVerifiedFailureGate(required_repetitions=2)
    first = _failure("run-1", 10)
    one = gate.observe(first)
    assert one.triggered is False and one.streak_count == 1
    duplicate = gate.observe(first)
    assert duplicate.triggered is False and duplicate.reason_code == "DUPLICATE_RUN_IGNORED"
    second = _failure("run-2", 11)
    two = gate.observe(second)
    assert two.triggered is True
    assert two.distinct_run_ids == ("run-1", "run-2")

    gate2 = RepeatedVerifiedFailureGate(required_repetitions=2)
    gate2.observe(_failure("run-a", 20))
    older = _failure("run-b", 19)
    with pytest.raises(VerifiedExecutionFailureDeliberationError, match="SCENE_NOT_STRICTLY_NEWER"):
        gate2.observe(older)


def test_ra1_different_failure_fingerprint_resets_consecutive_streak() -> None:
    gate = RepeatedVerifiedFailureGate(required_repetitions=2)
    gate.observe(_failure("run-1", 30, reason="reason A"))
    changed = gate.observe(_failure("run-2", 31, reason="reason B"))
    assert changed.triggered is False
    assert changed.streak_count == 1
    assert changed.distinct_run_ids == ("run-2",)


def test_ra1_failure_fingerprint_distinguishes_capability_revision_and_attempt_binding() -> None:
    base = _failure(
        "run-1",
        32,
        attempted_capability_ref="learned-capability:cap.failed@1",
        attempt_binding_ref="attempt-binding:stable:A",
    )
    changed_revision = _failure(
        "run-2",
        33,
        attempted_capability_ref="learned-capability:cap.failed@2",
        attempt_binding_ref="attempt-binding:stable:A",
    )
    changed_binding = _failure(
        "run-3",
        34,
        attempted_capability_ref="learned-capability:cap.failed@1",
        attempt_binding_ref="attempt-binding:stable:B",
    )
    assert base.failure_fingerprint != changed_revision.failure_fingerprint
    assert base.failure_fingerprint != changed_binding.failure_fingerprint

    gate = RepeatedVerifiedFailureGate(required_repetitions=2)
    gate.observe(base)
    reset = gate.observe(changed_revision)
    assert reset.triggered is False
    assert reset.streak_count == 1
    assert reset.distinct_run_ids == ("run-2",)


def test_ra1_attempted_capability_ref_must_match_exact_capability_id() -> None:
    with pytest.raises(VerifiedExecutionFailureDeliberationError, match="CAPABILITY_REF_ID_MISMATCH"):
        project_verified_execution_failure(
            receipt=_receipt("run-ref-mismatch"),
            run_trace=_trace("run-ref-mismatch"),
            result_summary=_result("run-ref-mismatch"),
            scene_state=_scene(35),
            visual_artifacts=[_visual(35)],
            goal_ref="goal:demo",
            attempted_capability_id="cap.failed",
            attempted_capability_ref="learned-capability:cap.other@1",
            attempt_binding_ref="attempt-binding:stable:mismatch",
        )


def test_ra1_defensive_reselection_check_uses_exact_capability_identity_not_substring() -> None:
    contains_failed_name = _entry("cap.failed.alternate", seed="9")
    registry = FakeRegistry(_registry_result((contains_failed_name, 500)))
    deliberator = VerifiedExecutionFailureDeliberator(
        capability_registry=registry,
        strategy_snapshot_provider=lambda: _strategy_snapshot(),
    )
    query = LearnedCapabilityRegistryQuery.create("query.ra1")
    deliberator.observe_and_deliberate(failure_evidence=_failure("run-sub-1", 36), capability_query=query)
    result = deliberator.observe_and_deliberate(failure_evidence=_failure("run-sub-2", 37), capability_query=query)
    assert result.ok is True
    assert result.terminal_reason == "ALTERNATE_CANDIDATE_AVAILABLE"
    assert result.alternate_intent_candidate is not None
    assert result.alternate_intent_candidate.capability_ref == "capability:cap.failed.alternate@1"


def test_ra1_first_failure_does_not_deliberate_or_query_registry() -> None:
    failed = _entry("cap.failed", seed="1")
    alternate = _entry("cap.alternate", seed="2")
    registry = FakeRegistry(_registry_result((failed, 500), (alternate, 450)))
    deliberator = VerifiedExecutionFailureDeliberator(
        capability_registry=registry,
        strategy_snapshot_provider=lambda: _strategy_snapshot(),
    )
    result = deliberator.observe_and_deliberate(
        failure_evidence=_failure("run-1", 40),
        capability_query=LearnedCapabilityRegistryQuery.create("query.ra1", intent_families=["demo.intent"]),
    )
    assert result.ok is True
    assert result.terminal_reason == "WAITING_FOR_REPEATED_VERIFIED_FAILURE"
    assert result.alternate_intent_candidate is None
    assert registry.calls == 0


def test_ra1_second_equivalent_verified_failure_forms_alternate_candidate_and_excludes_failed_capability() -> None:
    failed = _entry("cap.failed", seed="3")
    alternate = _entry("cap.alternate", seed="4")
    registry = FakeRegistry(_registry_result((failed, 999), (alternate, 500)))
    snapshot = _strategy_snapshot(
        {"strategy_id": "cap.failed", "reliability": 1.0, "verified_episode_count": 100, "optimization_state": "promoted"},
        {"strategy_id": "cap.alternate", "reliability": 0.6, "verified_episode_count": 2, "optimization_state": "neutral"},
    )
    original_snapshot = deepcopy(snapshot)
    deliberator = VerifiedExecutionFailureDeliberator(
        capability_registry=registry,
        strategy_snapshot_provider=lambda: snapshot,
    )
    query = LearnedCapabilityRegistryQuery.create("query.ra1", intent_families=["demo.intent"])
    deliberator.observe_and_deliberate(failure_evidence=_failure("run-1", 50), capability_query=query)
    result = deliberator.observe_and_deliberate(failure_evidence=_failure("run-2", 51), capability_query=query)

    assert result.ok is True
    assert result.terminal_reason == "ALTERNATE_CANDIDATE_AVAILABLE"
    assert result.gate.triggered is True
    assert result.failed_capability_excluded is True
    assert result.alternate_intent_candidate is not None
    assert result.alternate_intent_candidate.capability_ref == "capability:cap.alternate@1"
    assert result.alternate_intent_candidate.execution_authority is False
    assert result.alternate_intent_candidate.runtime_plan_created is False
    assert result.alternate_intent_candidate.input_authority is False
    assert result.arbiter_submission is False
    assert result.model_reasoning_used is False
    assert result.external_advice_used is False
    assert snapshot == original_snapshot


def test_ra1_no_alternate_capability_is_bounded_no_action_not_unchanged_retry() -> None:
    failed = _entry("cap.failed", seed="5")
    registry = FakeRegistry(_registry_result((failed, 999)))
    deliberator = VerifiedExecutionFailureDeliberator(
        capability_registry=registry,
        strategy_snapshot_provider=lambda: _strategy_snapshot(),
    )
    query = LearnedCapabilityRegistryQuery.create("query.ra1")
    deliberator.observe_and_deliberate(failure_evidence=_failure("run-1", 60), capability_query=query)
    result = deliberator.observe_and_deliberate(failure_evidence=_failure("run-2", 61), capability_query=query)
    assert result.ok is True
    assert result.terminal_reason == "NO_ALTERNATE_CAPABILITY"
    assert result.alternate_intent_candidate is None
    assert result.failed_capability_excluded is True


def test_ra1_budget_cancel_and_model_external_absence_remain_d2_d3_bounded() -> None:
    alternate = _entry("cap.alternate", seed="6")
    registry = FakeRegistry(_registry_result((alternate, 500)))
    deliberator = VerifiedExecutionFailureDeliberator(
        capability_registry=registry,
        strategy_snapshot_provider=lambda: _strategy_snapshot(),
    )
    query = LearnedCapabilityRegistryQuery.create("query.ra1")
    deliberator.observe_and_deliberate(failure_evidence=_failure("run-1", 70), capability_query=query)
    result = deliberator.observe_and_deliberate(
        failure_evidence=_failure("run-2", 71),
        capability_query=query,
        cancel_requested=lambda: True,
    )
    assert result.ok is False
    assert result.terminal_reason == "CANCELLED"
    assert result.model_reasoning_used is False
    assert result.external_advice_used is False
    assert result.automatic_retry is False


def test_ra1_architecture_flags_and_source_have_no_execution_or_d4_adapter_authority() -> None:
    assert RA1_EXECUTION_AUTHORITY is False
    assert RA1_RUNTIME_PLAN_AUTHORITY is False
    assert RA1_INPUT_AUTHORITY is False
    assert RA1_ARBITER_SUBMISSION_PRESENT is False
    assert RA1_MODEL_REASONING_AUTOMATIC is False
    assert RA1_EXTERNAL_ADVICE_AUTOMATIC is False
    assert RA1_STRATEGY_MEMORY_WRITE_AUTHORITY is False
    assert RA1_LEARNED_CAPABILITY_WRITE_AUTHORITY is False
    assert RA1_BACKGROUND_THREAD_PRESENT is False

    path = Path(__file__).parents[1] / "automation_studio" / "verified_execution_failure_deliberation.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    imports = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.add(node.module)
    assert not any(name.startswith("automation_studio.runtime_plan") for name in imports)
    assert "automation_studio.canonical_product_run_service" not in imports
    assert "automation_studio.canonical_application_run_service" not in imports
    assert "automation_studio.reasoning_resource_adapters" not in imports
