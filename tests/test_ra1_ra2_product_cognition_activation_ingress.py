from __future__ import annotations

import ast
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

from automation_studio.blueprint_v2.serializer import load_blueprint_v2, save_blueprint_v2
from automation_studio.canonical_product_run_service_v4254 import V4254_MINIMAL_PROJECT
from automation_studio.canonical_application_run_service import CanonicalApplicationRunRequest
from automation_studio.cognition_activation_ingress import (
    ACTIVATION_RA1,
    ACTIVATION_RA2,
    CognitionActivationIngress,
)
from automation_studio.learned_capability_registry import (
    LearnedCapabilityRegistryEntry,
    LearnedCapabilityRegistryMatch,
    LearnedCapabilityRegistryResult,
)
from automation_studio.product_run_trace import (
    ProductRunFailureCause,
    ProductRunTerminalExplanation,
    ProductRunTrace,
)
from automation_studio.resident_application_host import ResidentApplicationHost
from automation_studio.resident_cognition_observation_activation import ResidentRA2BoundedObservationActivation
from automation_studio.resident_local_control import (
    CONTROL_COGNITION_AMBIGUITY,
    ResidentLocalControlServer,
)
from automation_studio.resident_visual_context import (
    RESIDENT_VISUAL_ARTIFACT_SCHEMA,
    RESIDENT_VISUAL_CONTEXT_CONTRACT,
    ResidentVisualContextService,
)
from automation_studio.strategy_memory import STRATEGY_MEMORY_SNAPSHOT_SCHEMA


ROOT = Path(__file__).resolve().parents[1]


class EmptyRegistry:
    def __init__(self) -> None:
        self.calls = 0

    def query(self, query, *, ensure_current=True):
        self.calls += 1
        return LearnedCapabilityRegistryResult(
            query_id=query.query_id,
            registry_revision="registry.product-cognition.1",
            matches=(),
        )




class AlternateRegistry:
    def __init__(self) -> None:
        self.calls = 0
        self.entry = LearnedCapabilityRegistryEntry(
            entry_key="cap.alternate@rev-2",
            capability_id="cap.alternate",
            revision="rev-2",
            content_hash="sha256:" + "1" * 64,
            intent_family="recovery",
            intent_signature={"goal": "product-cognition"},
            effect_signature={"state": "recovered"},
            applicability={},
            admission_state="approved",
            display_name="Alternate",
            description="alternate fixture",
            semantic_tags=("recovery",),
            role_tags=("action",),
            side_effect_policy="OBSERVE",
            input_signatures=("input:exec:exec",),
            output_signatures=("output:exec:exec",),
            applicability_terms=(),
            semantic_tokens=("recovery",),
            manifest_relative_path="manifests/alternate.json",
            manifest_sha256="sha256:" + "2" * 64,
            blueprint_relative_path="assets/alternate.blueprint_v2.json",
            blueprint_sha256="sha256:" + "3" * 64,
            provenance={},
        )

    def query(self, query, *, ensure_current=True):
        self.calls += 1
        return LearnedCapabilityRegistryResult(
            query_id=query.query_id,
            registry_revision="registry.product-cognition.alternate",
            matches=(LearnedCapabilityRegistryMatch(entry=self.entry, score=100, reasons=("fixture",)),),
        )

def _strategy_snapshot() -> dict:
    return {
        "schema": STRATEGY_MEMORY_SNAPSHOT_SCHEMA,
        "revision": 1,
        "captured_at_ns": 1,
        "performance": [],
        "episode_count": 0,
        "snapshot_hash": "sha256:" + "a" * 64,
        "snapshot_id": "strategy.snapshot.product-cognition",
    }


def _trace(run_id: str) -> ProductRunTrace:
    cause = ProductRunFailureCause(
        sequence=7,
        phase="runner",
        kind="controller_failure",
        event="controller_task_finished",
        reason="target verification failed",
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
            classification="runner_failure",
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
        truncated=False,
    )


def _receipt(run_id: str) -> dict:
    return {
        "schema": "canonical_product_run_service_v0_1",
        "contract": "saved_blueprint_standard_compiler_unique_runner_single_product_run_identity_v0_1",
        "run_id": run_id,
        "source_blueprint_path": "demo.blueprint_v2.json",
        "project_name": "demo",
        "entry_node": "start",
        "ok": False,
        "phase": "finished",
        "run_state": "failed",
        "terminal_reason": "canonical_product_run_runner_failed",
        "error": "",
        "runner_started": True,
        "runner_run_id": run_id,
        "identity_match": True,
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


def _scene(frame: int, *, confidence: float = 0.4, fresh: bool = True) -> dict:
    return {
        "frame_id": f"frame-{frame}",
        "coordinate_space": "screen",
        "observed_at_ms": 1000 + frame,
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
                "captured_at_monotonic": 10.0 + frame,
            },
            "conflict_summary": {"conflicts": [], "held_count": 0, "rejected_count": 0},
        },
    }


def _visual(frame: int) -> dict:
    import hashlib

    return {
        "schema": RESIDENT_VISUAL_ARTIFACT_SCHEMA,
        "contract": RESIDENT_VISUAL_CONTEXT_CONTRACT,
        "artifact_id": f"resident.visual.{frame}",
        "path": f"ignored-{frame}.png",
        "mime_type": "image/png",
        "width": 10,
        "height": 10,
        "byte_size": 100,
        "sha256": hashlib.sha256(str(frame).encode("ascii")).hexdigest(),
        "created_at_ms": 1000 + frame,
        "expires_at_ms": 2000 + frame,
        "source_observation_session_id": "obs-1",
        "source_frame_manifest": {
            "frame_id": f"frame-{frame}",
            "materialization_id": f"mat-{frame}",
            "source_generation": frame,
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


def _saved_reuse_blueprint(tmp_path: Path) -> Path:
    source = ROOT / V4254_MINIMAL_PROJECT
    project = load_blueprint_v2(source)
    project = deepcopy(project)
    project.meta = dict(project.meta or {})
    project.meta["behavior_reuse"] = {
        "schema": "behavior_reuse_metadata_v0_1",
        "contract": "fixture",
        "mode": "learned_behavior_reuse",
        "goal_id": "goal:product-cognition",
        "selected_capability_id": "cap.failed",
        "selected_capability_revision_or_hash": "rev-1",
        "selected_behavior_revision_id": "behavior-rev-1",
        "selected_source_blueprint_sha256": "b" * 64,
        "runtime_authority": False,
        "input_authority": False,
    }
    target = tmp_path / "product_cognition_reuse.blueprint_v2.json"
    save_blueprint_v2(project, target)
    return target


def test_product_owned_ingress_consumes_finalized_canonical_failure_once_and_stops_at_ra1_proposal(tmp_path: Path) -> None:
    registry = EmptyRegistry()
    ingress = CognitionActivationIngress(
        capability_registry=registry,
        strategy_snapshot_provider=_strategy_snapshot,
    )
    source = _saved_reuse_blueprint(tmp_path)

    first = ingress.consume_finalized_failure(
        source_blueprint_path=source,
        receipt=_receipt("product-run-1"),
        run_trace=_trace("product-run-1"),
        result_summary=_result("product-run-1"),
        scene_state=_scene(1),
        visual_artifacts=[_visual(1)],
    )
    assert first.activation_kind == ACTIVATION_RA1
    assert first.ok is True and first.activated is True
    assert first.ra1_result["terminal_reason"] == "WAITING_FOR_REPEATED_VERIFIED_FAILURE"
    assert first.ra1_result["candidate_only"] is True
    assert first.execution_authority is False
    assert first.runtime_plan_authority is False
    assert first.runner_authority is False
    assert first.controller_authority is False
    assert first.input_authority is False
    assert first.capture_authority is False
    assert first.arbiter_submission is False
    assert registry.calls == 0

    duplicate = ingress.consume_finalized_failure(
        source_blueprint_path=source,
        receipt=_receipt("product-run-1"),
        run_trace=_trace("product-run-1"),
        result_summary=_result("product-run-1"),
        scene_state=_scene(2),
        visual_artifacts=[_visual(2)],
    )
    assert duplicate.activated is False
    assert duplicate.reason == "RA1_DUPLICATE_FINALIZED_RUN_IGNORED"


def test_product_ingress_retains_exact_latest_ra1_alternate_candidate_for_explicit_final_admission(tmp_path: Path) -> None:
    registry = AlternateRegistry()
    ingress = CognitionActivationIngress(
        capability_registry=registry,
        strategy_snapshot_provider=_strategy_snapshot,
    )
    source = _saved_reuse_blueprint(tmp_path)
    first = ingress.consume_finalized_failure(
        source_blueprint_path=source,
        receipt=_receipt("product-run-candidate-1"),
        run_trace=_trace("product-run-candidate-1"),
        result_summary=_result("product-run-candidate-1"),
        scene_state=_scene(10),
        visual_artifacts=[_visual(10)],
    )
    assert first.ra1_result["alternate_intent_candidate"] is None
    assert ingress.latest_ra1_candidate_envelope() is None

    second = ingress.consume_finalized_failure(
        source_blueprint_path=source,
        receipt=_receipt("product-run-candidate-2"),
        run_trace=_trace("product-run-candidate-2"),
        result_summary=_result("product-run-candidate-2"),
        scene_state=_scene(11),
        visual_artifacts=[_visual(11)],
    )
    assert second.ra1_result["alternate_intent_candidate"] is not None
    envelope = ingress.latest_ra1_candidate_envelope()
    assert envelope is not None
    assert envelope.source_run_id == "product-run-candidate-2"
    assert envelope.intent_candidate.capability_ref == "capability:cap.alternate@rev-2"
    assert envelope.source_scene_projection["frame_id"] == "frame-11"
    assert envelope.execution_authority is False
    assert envelope.runtime_plan_authority is False
    assert envelope.input_authority is False


def test_product_owned_ingress_consumes_current_scene_ambiguity_and_returns_ra2_disposition_only() -> None:
    registry = EmptyRegistry()
    ingress = CognitionActivationIngress(
        capability_registry=registry,
        strategy_snapshot_provider=_strategy_snapshot,
    )
    result = ingress.consume_current_scene_ambiguity(
        scene_state=_scene(20, confidence=0.2),
        goal_ref="goal:inspect-current-scene",
        subject_ref="scene:current",
        semantic_terms=("inspect", "current"),
    )
    assert result.activation_kind == ACTIVATION_RA2
    assert result.activated is True
    assert result.ok is True
    assert result.ra2_result["disposition"] == "QUERY_CAPABILITY_REGISTRY"
    assert result.ra2_result["candidate_only"] is True
    assert result.ra2_result["execution_authority"] is False
    assert result.ra2_result["runtime_plan_created"] is False
    assert result.ra2_result["input_authority"] is False
    assert result.ra2_result["arbiter_submission"] is False
    assert result.ra2_result["automatic_capture"] is False
    assert registry.calls == 1


def test_resident_host_has_normal_post_terminal_ra1_caller_and_forwards_only_finalized_evidence(tmp_path: Path) -> None:
    class RecordingIngress:
        def __init__(self):
            self.calls = []

        def consume_finalized_failure(self, **kwargs):
            self.calls.append(kwargs)
            return SimpleNamespace(to_dict=lambda: {"ok": True})

    class Receipt:
        ok = False
        runner_started = True
        run_state = "failed"

        def to_dict(self):
            return _receipt("host-run-1")

    fake_ingress = RecordingIngress()
    host = ResidentApplicationHost(journal_path=tmp_path / "resident.json")
    host.configure_cognition_activation(
        ingress=fake_ingress,
        failure_evidence_provider=lambda: {
            "ok": True,
            "scene_state": _scene(30),
            "artifacts": [_visual(30)],
        },
    )
    outcome = SimpleNamespace(
        receipt=Receipt(),
        run_trace=_trace("host-run-1"),
        view_model=SimpleNamespace(result_summary=tuple(_result("host-run-1").items())),
    )
    ticket = SimpleNamespace(source_blueprint_path="ignored-by-recording-ingress")
    host._activate_finalized_failure_cognition(ticket=ticket, outcome=outcome)
    assert len(fake_ingress.calls) == 1
    assert fake_ingress.calls[0]["receipt"]["run_id"] == "host-run-1"
    assert fake_ingress.calls[0]["scene_state"]["frame_id"] == "frame-30"
    assert len(fake_ingress.calls[0]["visual_artifacts"]) == 1

    host_source = (ROOT / "automation_studio" / "resident_application_host.py").read_text(encoding="utf-8")
    tree = ast.parse(host_source)
    execute_fn = next(
        node for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == "_execute_reserved"
    )
    called = {
        node.func.attr
        for node in ast.walk(execute_fn)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
    }
    assert "_execute_reserved_body" in called
    body = next(node for node in ast.walk(tree)
                if isinstance(node, ast.FunctionDef) and node.name == "_execute_reserved_body")
    assert any(isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
               and call.func.attr == "_activate_finalized_failure_cognition" for call in ast.walk(body))
    from unittest.mock import Mock
    capture = Mock()
    host.configure_cognition_activation(ingress=fake_ingress, failure_evidence_provider=capture)
    outcome.receipt.run_state = "cancelled"
    host._activate_finalized_failure_cognition(ticket=ticket, outcome=outcome)
    capture.assert_not_called()
    assert len(fake_ingress.calls) == 1
    host.shutdown()


def test_resident_host_blocks_new_submission_until_post_terminal_product_sequence_is_released(tmp_path: Path) -> None:
    host = ResidentApplicationHost(journal_path=tmp_path / "resident.json")
    host._active_run_id = "post-terminal-cognition-run"
    rejected = host.submit(
        CanonicalApplicationRunRequest(
            project_path=ROOT / V4254_MINIMAL_PROJECT,
            execution_mode="dry_run",
            requested_run_id="must-not-overlap",
            max_steps=32,
        )
    )
    assert rejected.accepted is False
    assert rejected.reason == "HOST_BUSY"
    assert rejected.run_id == "post-terminal-cognition-run"
    host._active_run_id = ""
    host.shutdown()


def test_resident_typed_control_has_non_test_product_ra2_scene_caller(tmp_path: Path) -> None:
    registry = EmptyRegistry()
    ingress = CognitionActivationIngress(
        capability_registry=registry,
        strategy_snapshot_provider=_strategy_snapshot,
    )

    class Snapshot:
        def to_dict(self):
            return {"last_observation": _scene(40, confidence=0.25)}

    class FakeHost:
        def environment_snapshot(self):
            return Snapshot()

        def observe_environment_fresh_once(self):
            return SimpleNamespace(
                ok=True,
                reason="OBSERVATION_FRESH_CYCLE_OK",
                scene_state=_scene(41, confidence=0.9),
                to_dict=lambda: {
                    "ok": True,
                    "reason": "OBSERVATION_FRESH_CYCLE_OK",
                    "observation_session_id": "test-session",
                    "scene_state": _scene(41, confidence=0.9),
                },
            )

    fake_host = FakeHost()
    mediator = ResidentRA2BoundedObservationActivation(
        cognition_ingress=ingress,
        fresh_observation_provider=fake_host.observe_environment_fresh_once,
    )
    server = ResidentLocalControlServer(
        fake_host,
        object(),
        state_dir=tmp_path,
        request_process_stop=lambda _reason: None,
        started_at_ms=1,
        cognition_activation_ingress=ingress,
        ra2_observation_activation=mediator,
    )
    response = server._dispatch(
        CONTROL_COGNITION_AMBIGUITY,
        {
            "goal_ref": "goal:control-scene",
            "subject_ref": "scene:current",
            "semantic_terms": ["scene"],
            "refresh_observation": False,
        },
    )
    assert response["activation_kind"] == ACTIVATION_RA2
    assert response["activated"] is True
    assert response["ra2_result"]["candidate_only"] is True
    assert response["execution_authority"] is False
    assert response["capture_authority"] is False
    assert response["arbiter_submission"] is False


def test_resident_visual_context_pairs_scene_and_detached_artifact_identity_for_ra1(tmp_path: Path) -> None:
    scene = _scene(50)

    class Snapshot:
        def to_dict(self):
            return {"last_observation": deepcopy(scene)}

    class FakeHost:
        def environment_snapshot(self):
            return Snapshot()

    service = ResidentVisualContextService(
        FakeHost(),
        object(),
        state_dir=tmp_path,
    )
    service.materialize_evidence_set = lambda **_kwargs: {
        "schema": "resident_visual_context_v0_1",
        "contract": RESIDENT_VISUAL_CONTEXT_CONTRACT,
        "ok": True,
        "reason": "VISUAL_CONTEXT_OK",
        "artifacts": [_visual(50)],
        "single_detached_source_frame": True,
    }
    paired = service.materialize_cognition_evidence()
    assert paired["ok"] is True
    assert paired["scene_state"]["frame_id"] == "frame-50"
    assert paired["artifacts"][0]["source_frame_manifest"]["frame_id"] == "frame-50"
    assert paired["second_capture_producer"] is False
    assert paired["framelease_escaped"] is False
    assert paired["execution_authority"] is False

    mismatch = _visual(51)
    service.materialize_evidence_set = lambda **_kwargs: {
        "ok": True,
        "artifacts": [mismatch],
        "single_detached_source_frame": True,
    }
    rejected = service.materialize_cognition_evidence()
    assert rejected["ok"] is False
    assert rejected["reason"] == "COGNITION_SCENE_VISUAL_IDENTITY_MISMATCH"


def test_resident_visual_context_prefers_atomic_scene_frame_pair_over_mutable_latest_snapshot(tmp_path: Path) -> None:
    scene = _scene(60)
    manifest = dict(scene["perception"]["frame_manifest"])
    payload = bytes([12, 34, 56] * 8 * 6)

    class AtomicHost:
        def observe_environment_fresh_with_detached_visual_frame(self):
            detached_manifest = {
                **manifest,
                "content_size": [8, 6],
                "capture_region": [0, 0, 8, 6],
                "pixel_format": "RGB",
                "byte_size": len(payload),
            }
            observation = SimpleNamespace(
                to_dict=lambda: {
                    "ok": True,
                    "reason": "OBSERVATION_FRESH_CYCLE_OK",
                    "scene_state": deepcopy(scene),
                    "session_summary": {
                        "paired_detached_visual_requested": True,
                        "second_capture_producer": False,
                    },
                }
            )
            detached = SimpleNamespace(
                ok=True,
                reason="VISUAL_FRAME_OK",
                payload=payload,
                frame_manifest=detached_manifest,
                detached_at_ms=1234,
                to_dict=lambda: {
                    "ok": True,
                    "reason": "VISUAL_FRAME_OK",
                    "observation_session_id": "atomic-session",
                    "frame_manifest": detached_manifest,
                    "payload_byte_size": len(payload),
                    "payload_exposed_in_mapping": False,
                    "second_capture_producer": False,
                    "framelease_escaped": False,
                },
            )
            return observation, detached

        def environment_snapshot(self):
            raise AssertionError("atomic cognition evidence must not re-read mutable latest SceneState")

        def detach_environment_visual_frame(self, *, refresh_observation: bool = True):
            raise AssertionError("atomic cognition evidence must not start a second visual detach cycle")

    service = ResidentVisualContextService(AtomicHost(), object(), state_dir=tmp_path)
    paired = service.materialize_cognition_evidence()
    assert paired["ok"] is True, paired
    assert paired["scene_state"]["frame_id"] == "frame-60"
    assert paired["artifacts"][0]["source_frame_manifest"]["frame_id"] == "frame-60"
    assert paired["single_detached_source_frame"] is True
    assert paired["second_capture_producer"] is False
    assert paired["framelease_escaped"] is False


def test_cognition_ingress_and_product_callers_import_no_execution_authority() -> None:
    for relative in (
        "automation_studio/cognition_activation_ingress.py",
        "automation_studio/resident_application_host.py",
        "automation_studio/resident_local_control.py",
    ):
        path = ROOT / relative
        tree = ast.parse(path.read_text(encoding="utf-8"))
        modules = set()
        names = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                modules.add(str(node.module or ""))
                names.update(alias.name for alias in node.names)
        assert not any(module.endswith("runtime_plan.runner") for module in modules)
        assert "RuntimePlan" not in names
        assert "InputService" not in names
        assert "IntentArbiter" not in names
        assert "run_canonical_product" not in names

    host_text = (ROOT / "automation_studio" / "resident_application_host.py").read_text(encoding="utf-8")
    control_text = (ROOT / "automation_studio" / "resident_local_control.py").read_text(encoding="utf-8")
    process_text = (ROOT / "automation_studio" / "resident_product_process.py").read_text(encoding="utf-8")
    assert "ingress.consume_finalized_failure(" in host_text
    assert "self._ra2_observation_activation.activate(" in control_text
    assert "self._cognition_activation_ingress = CognitionActivationIngress(" in process_text
    assert "self._host.configure_cognition_activation(" in process_text
    assert "cognition_activation_ingress=self._cognition_activation_ingress" in process_text
    assert "ra2_observation_activation=self._ra2_observation_activation" in process_text
