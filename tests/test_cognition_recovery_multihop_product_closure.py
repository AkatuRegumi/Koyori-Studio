from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
from tests.ic5_fixtures import owned_run, with_effect_boundary
import threading
import time
from typing import Any

from automation_studio.behavior_learning import BehaviorLearningEvidenceStore
from automation_studio.behavior_promotion import BehaviorPromotionRequest, BehaviorPromotionService
from automation_studio.behavior_reliability import BehaviorReliabilityEvaluator
from automation_studio.behavior_reuse import REUSE_MODE_LEARNED, compose_reused_or_self_authored_behavior
from automation_studio.blueprint_draft_authoring import BLUEPRINT_DRAFT_MATERIALIZATION_SCHEMA
from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.capability_discovery import build_capability_catalog_snapshot
from automation_studio.cognition_activation_ingress import CognitionActivationIngress
from automation_studio.cognition_candidate_final_admission import CognitionCandidateFinalAdmissionBridge
from automation_studio.environment_goal_contract import (
    ENVIRONMENT_GOAL_REQUEST_SCHEMA,
    TARGET_DESCRIPTOR_SCHEMA,
    canonicalize_environment_goal_request,
    semantic_goal_id,
)
from automation_studio.learned_behavior_library import LearnedBehaviorLibraryRepository
from automation_studio.learned_capability_registry import LearnedCapabilityRegistryRepository
from automation_studio.nodes.builtin import default_registry
from automation_studio.phase12d_self_authoring_surface import EXPECTED_TEXT, TITLE
from automation_studio.resident_application_host import HOST_STATE_IDLE, ResidentApplicationHost
from automation_studio.resident_environment_context import OBSERVATION_MODE_ON_DEMAND, ResidentEnvironmentContext
from automation_studio.resident_local_control import CONTROL_COGNITION_CANDIDATE_ACTIVATE, ResidentLocalControlServer
from automation_studio.resident_request_inbox import ResidentRequestInbox, ResidentRunOptions, ResidentRunSavedBlueprintRequest
from automation_studio.resident_visual_context import RESIDENT_VISUAL_ARTIFACT_SCHEMA, RESIDENT_VISUAL_CONTEXT_CONTRACT
from automation_studio.strategy_memory import STRATEGY_MEMORY_SNAPSHOT_SCHEMA


ROOT = Path(__file__).resolve().parents[1]
SEED = ROOT / "examples" / "phase12d_self_authoring_product_gate" / "environment_seed.blueprint_v2.json"
CAPABILITY_A = "cap.zzz.root.failed"
CAPABILITY_B = "cap.aaa.recovery.first"
CAPABILITY_C = "cap.aab.recovery.second"


def _goal() -> dict[str, Any]:
    raw = {
        "schema": ENVIRONMENT_GOAL_REQUEST_SCHEMA,
        "goal_id": "",
        "intent": "type_text",
        "requested_state": EXPECTED_TEXT,
        "target": {
            "schema": TARGET_DESCRIPTOR_SCHEMA,
            "kind": "window",
            "binding_key": "",
            "resource_key": "",
            "application_id": "",
            "process_name": "",
            "title_contains": TITLE,
            "expected_identity": "",
            "metadata": {},
        },
        "side_effect_policy": "SEND_INPUT",
        "preferred_strategies": ["typed_keyboard_input"],
        "constraints": {},
        "metadata": {},
    }
    raw["goal_id"] = semantic_goal_id(raw)
    return canonicalize_environment_goal_request(raw)


def _node(node_id: str, spec: str, params: dict[str, Any], x: int, y: int) -> dict[str, Any]:
    return {
        "id": node_id,
        "spec": spec,
        "title": node_id,
        "position": {"x": x, "y": y},
        "params": params,
        "enabled": True,
        "note": "",
        "ui": {},
    }


def _edge(edge_id: str, kind: str, src_node: str, src_port: str, dst_node: str, dst_port: str) -> dict[str, Any]:
    return {
        "id": edge_id,
        "kind": kind,
        "src_node": src_node,
        "src_port": src_port,
        "dst_node": dst_node,
        "dst_port": dst_port,
        "enabled": True,
        "label": "",
        "note": "",
    }


def _write_learnable_source(
    path: Path,
    *,
    label: str,
    fail_at_runtime: bool,
    goal: dict[str, Any],
    environment_contract: dict[str, Any],
    catalog_revision: str,
) -> Path:
    # Structurally keep one normal success sink so BehaviorPromotion derives the
    # canonical reusable boundary.  Runtime condition deterministically selects
    # core.fail for A/B and the success sink for C.
    payload = {
        "schema": "blueprint_v2",
        "schema_version": 1,
        "name": f"Multi-hop Recovery {label}",
        "entry_node": "start",
        "settings": {},
        "nodes": [
            _node("start", "core.start", {}, 0, 0),
            _node(
                "compare",
                "logic.compare",
                {
                    "left": "1",
                    "operator": "==",
                    "right": "2",
                    "value_type": "number",
                },
                260,
                0,
            ),
            _node("branch", "logic.branch", {}, 520, 0),
            _node("fail", "core.fail", {"reason": f"MULTIHOP_{label}_FAILED"}, 800, -100),
            _node("success", "core.log", {"message": f"{label} verified success sink"}, 800, 100),
        ],
        "edges": [
            _edge("e_start_compare", "exec", "start", "success", "compare", "exec_in"),
            _edge("e_compare_branch", "exec", "compare", "success", "branch", "exec_in"),
            _edge("e_compare_condition", "data", "compare", "result", "branch", "condition"),
            _edge("e_branch_fail", "exec", "branch", "true", "fail", "exec_in"),
            _edge("e_branch_success", "exec", "branch", "false", "success", "exec_in"),
        ],
        "resources": [],
        "groups": [],
        "watchers": [],
        "meta": {
            "self_authoring_draft": {
                "schema": BLUEPRINT_DRAFT_MATERIALIZATION_SCHEMA,
                "proposal_id": f"proposal.multihop.{label.lower()}",
                "recipe_id": f"recipe.multihop.{label.lower()}",
                "goal_id": goal["goal_id"],
                "catalog_revision": catalog_revision,
                "seed_source_sha256": "sha256:" + "1" * 64,
            },
            "self_authoring_environment_contract": environment_contract,
            "self_authoring_environment_seed_only": False,
            "contains_goal_behavior": True,
        },
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def _verified_success_receipt(path: Path, run_id: str) -> dict:
    return owned_run(path, run_id)[1].receipt.to_dict()



def _promote(
    root: Path,
    *,
    registry,
    library: LearnedBehaviorLibraryRepository,
    source: Path,
    capability_id: str,
    catalog_revision: str,
) -> tuple[Path, str]:
    from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
    save_blueprint_v2(with_effect_boundary(load_blueprint_v2(source)), source)
    store = BehaviorLearningEvidenceStore()
    for index in range(3):
        observed = store.observe_terminal_receipt(
            source,
            _verified_success_receipt(source, f"fixture.{capability_id}.{index}"),
            application_run_owner=owned_run(source, f"fixture.{capability_id}.{index}")[0],
        )
        assert observed.committed is True
    evidence = store.evidence()[0]
    evaluator = BehaviorReliabilityEvaluator(store)
    assessment = evaluator.assess_revision(
        evidence.behavior_revision_id,
        current_catalog_revision=catalog_revision,
        verify_source_integrity=True,
    )
    assert assessment.promotion_eligible is True
    destination = library.destination_for_revision(evidence.behavior_revision_id)
    promotion = BehaviorPromotionService(evaluator, registry).promote(
        BehaviorPromotionRequest(
            behavior_revision_id=evidence.behavior_revision_id,
            destination_path=destination,
            capability_id=capability_id,
            display_name=capability_id,
            explicit_promotion_requested=True,
            request_id=f"promotion.{capability_id}",
        ),
        current_catalog_revision=catalog_revision,
    )
    registered = library.register_promotion(promotion)
    assert registered.ok is True
    return Path(destination), promotion.capability_revision_or_hash


class _FreshSceneFactory:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._generation = 0

    def next_scene(self) -> dict[str, Any]:
        with self._lock:
            self._generation += 1
            frame = self._generation
        return {
            "frame_id": f"frame-{frame}",
            "coordinate_space": "screen",
            "observed_at_ms": 10_000 + frame,
            "fresh": True,
            "confidence_summary": {"decision_confidence": 1.0},
            "perception": {
                "frame_manifest": {
                    "frame_id": f"frame-{frame}",
                    "materialization_id": f"mat-{frame}",
                    "source_generation": frame,
                    "backend_generation": 1,
                    "device_generation": 1,
                    "window_generation": 1,
                    "coordinate_space": "screen",
                    "captured_at_monotonic": 100.0 + frame,
                },
                "conflict_summary": {"conflicts": [], "held_count": 0, "rejected_count": 0},
            },
        }

    def __call__(self, _path: Path, session_id: str):
        owner = self

        class Runtime:
            closed = False

            @property
            def scene_state_provider(self):
                def provider() -> dict[str, Any]:
                    assert self.closed is False
                    return {"ok": True, "scene_state": owner.next_scene()}

                return provider

            def close(self, _reason: str = "") -> None:
                self.closed = True

            def summary(self) -> dict[str, Any]:
                return {
                    "session_id": session_id,
                    "closed": self.closed,
                    "active_lease_count": 0,
                }

        return Runtime()


def _visual_for_scene(scene_state: dict[str, Any]) -> dict[str, Any]:
    manifest = dict(scene_state["perception"]["frame_manifest"])
    frame = int(manifest["source_generation"])
    return {
        "schema": RESIDENT_VISUAL_ARTIFACT_SCHEMA,
        "contract": RESIDENT_VISUAL_CONTEXT_CONTRACT,
        "artifact_id": f"resident.visual.multihop.{frame}",
        "path": f"ignored-multihop-{frame}.png",
        "mime_type": "image/png",
        "width": 10,
        "height": 10,
        "byte_size": 100,
        "sha256": sha256(f"multihop-{frame}".encode("ascii")).hexdigest(),
        "created_at_ms": int(scene_state["observed_at_ms"]),
        "expires_at_ms": int(scene_state["observed_at_ms"]) + 5_000,
        "source_observation_session_id": f"obs-{frame}",
        "source_frame_manifest": manifest,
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


def _strategy_snapshot() -> dict[str, Any]:
    return {
        "schema": STRATEGY_MEMORY_SNAPSHOT_SCHEMA,
        "revision": 1,
        "captured_at_ns": 1,
        "performance": [],
        "episode_count": 0,
        "snapshot_hash": "sha256:" + "a" * 64,
        "snapshot_id": "strategy.snapshot.multihop-recovery",
    }


def _wait_host_submission_ready(host: ResidentApplicationHost, *, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    last = host.health()
    while time.monotonic() < deadline:
        last = host.health()
        safety = dict(last.canonical_safety or {})
        if (
            last.state == HOST_STATE_IDLE
            and last.accepting_submissions is True
            and last.active_run_id == ""
            and last.run_thread_alive is False
            and not bool(safety.get("quarantined", False))
        ):
            return
        time.sleep(0.005)
    raise AssertionError(f"Resident Host did not become submission-ready: {last.to_dict()}")


def _submit_run(inbox: ResidentRequestInbox, path: Path, run_id: str) -> None:
    submission = inbox.submit(
        ResidentRunSavedBlueprintRequest(
            project_path=path,
            run=ResidentRunOptions(
                execution_mode="dry_run",
                max_steps=64,
                run_timeout_ms=5_000,
                requested_run_id=run_id,
                source_surface="multi_hop_recovery_product_closure",
            ),
            request_id=f"request.{run_id}",
        )
    )
    assert submission.accepted is True, submission.to_dict()


def test_verified_failure_recovery_can_cross_one_real_execution_hop_and_reenter_ra1(tmp_path: Path) -> None:
    registry = default_registry()
    goal = _goal()
    seed = load_blueprint_v2(SEED)
    seed.meta["self_authoring_environment_contract"]["verification"]["operator"] = "=="
    seed_path = tmp_path / "environment_seed.blueprint_v2.json"
    from automation_studio.blueprint_v2 import save_blueprint_v2
    save_blueprint_v2(seed, seed_path)
    environment_contract = dict(seed.meta["self_authoring_environment_contract"])
    catalog_revision = build_capability_catalog_snapshot(registry).catalog_revision

    library = LearnedBehaviorLibraryRepository(tmp_path / "library")
    promoted: dict[str, tuple[Path, str]] = {}
    for label, capability_id, fail_at_runtime in (
        ("A", CAPABILITY_A, True),
        ("B", CAPABILITY_B, True),
        ("C", CAPABILITY_C, False),
    ):
        source = _write_learnable_source(
            tmp_path / f"source-{label}.blueprint_v2.json",
            label=label,
            fail_at_runtime=fail_at_runtime,
            goal=goal,
            environment_contract=environment_contract,
            catalog_revision=catalog_revision,
        )
        promoted[capability_id] = _promote(
            tmp_path,
            registry=registry,
            library=library,
            source=source,
            capability_id=capability_id,
            catalog_revision=catalog_revision,
        )

    capability_registry = LearnedCapabilityRegistryRepository(
        library.root,
        library_repository=library,
    )
    capability_registry.synchronize()

    # A is a normal learned-behavior reuse parent. It fails twice through the
    # canonical product path to satisfy RA1's repeated verified-failure gate.
    parent_a = tmp_path / "parent-a.blueprint_v2.json"
    reused = compose_reused_or_self_authored_behavior(
        goal,
        registry,
        seed_blueprint_path=seed_path,
        learned_behavior_paths=[promoted[CAPABILITY_A][0]],
        target_path=parent_a,
    )
    assert reused.mode == REUSE_MODE_LEARNED
    compiled_a = compile_saved_blueprint_product(parent_a)
    assert compiled_a.plan.meta["product_path"] == "saved_blueprint_v2_to_runtime_plan_to_unique_runner"
    assert compiled_a.plan.meta.get("second_runner", False) is False

    scene_factory = _FreshSceneFactory()
    environment_context = ResidentEnvironmentContext(session_factory=scene_factory)
    unresolved_work_path = tmp_path / "unresolved-work.json"
    from automation_studio.canonical_application_run_service import CanonicalApplicationRunService
    from tests.ic5_fixtures import effect_services
    app = CanonicalApplicationRunService()
    def services(request):
        project = load_blueprint_v2(request.project_path)
        selected = project.meta.get("behavior_reuse", {}).get("selected_capability_id")
        # The recording environment makes A/B fail on fresh effect evidence,
        # after their genuinely verified training runs; C observes the effect.
        return effect_services(negative=selected in {CAPABILITY_A, CAPABILITY_B}, project=project)
    app._build_application_services = services
    host = ResidentApplicationHost(
        application_service=app,
        environment_context=environment_context,
        journal_path=tmp_path / "resident-journal.json",
        unresolved_work_path=unresolved_work_path,
    )
    inbox = ResidentRequestInbox(host, registry=registry, project_root=tmp_path)
    ingress = CognitionActivationIngress(
        capability_registry=capability_registry,
        strategy_snapshot_provider=_strategy_snapshot,
    )
    bridge = CognitionCandidateFinalAdmissionBridge(
        capability_registry=capability_registry,
        node_registry=registry,
    )
    server = ResidentLocalControlServer(
        host,
        inbox,
        state_dir=tmp_path / "control",
        request_process_stop=lambda _reason: None,
        started_at_ms=1,
        cognition_activation_ingress=ingress,
        cognition_candidate_final_admission=bridge,
    )

    host.configure_environment_observation(
        mode=OBSERVATION_MODE_ON_DEMAND,
        source_blueprint_path=SEED,
    )

    def failure_evidence_provider() -> dict[str, Any]:
        observed = host.observe_environment_fresh_once()
        assert observed.ok is True
        scene = dict(observed.scene_state or {})
        return {
            "ok": True,
            "scene_state": scene,
            "artifacts": [_visual_for_scene(scene)],
        }

    host.configure_cognition_activation(
        ingress=ingress,
        failure_evidence_provider=failure_evidence_provider,
    )

    try:
        _submit_run(inbox, parent_a, "run.multihop.a1")
        _wait_host_submission_ready(host)
        assert ingress.latest_ra1_candidate_envelope() is None

        _submit_run(inbox, parent_a, "run.multihop.a2")
        _wait_host_submission_ready(host)
        candidate_b = ingress.latest_ra1_candidate_envelope()
        assert candidate_b is not None
        assert candidate_b.source_run_id == "run.multihop.a2"
        assert candidate_b.intent_candidate.capability_ref.startswith(f"capability:{CAPABILITY_B}@")

        unresolved_b = host.unresolved_work_snapshot()
        assert unresolved_b["unresolved_count"] == 1
        pending_b = unresolved_b["records"][0]
        assert pending_b["root_request_id"] == "canonical-run:run.multihop.a2"
        assert pending_b["goal_ref"] == goal["goal_id"]
        assert pending_b["current_stage"] == "RA1_RECOVERY_REQUIRES_EXPLICIT_FRESH_CONTINUATION"
        assert pending_b["pending_kind"] == "RETRY_AFTER_FAILURE"
        assert pending_b["required_next_actor"] == "USER"
        assert pending_b["allowed_resume_route"] == "USER_DECISION"
        assert "intent_candidate_id" not in pending_b
        assert "runtime_plan" not in pending_b
        assert "input_ownership" not in pending_b

        activation_b = server._dispatch(
            CONTROL_COGNITION_CANDIDATE_ACTIVATE,
            {
                "intent_candidate_id": candidate_b.intent_candidate.intent_candidate_id,
                "source_run_id": candidate_b.source_run_id,
                "run": {
                    "execution_mode": "dry_run",
                    "max_steps": 64,
                    "run_timeout_ms": 5_000,
                    "requested_run_id": "run.multihop.b1",
                    "source_surface": "multi_hop_recovery_explicit_activation",
                },
                "request_id": "request.run.multihop.b1",
            },
        )
        assert activation_b["submitted"] is True, activation_b
        assert activation_b["candidate_retired"] is True
        assert activation_b["unresolved_work_terminalized"] is True
        assert activation_b["unresolved_work"]["terminal_state"] == "RESOLVED"
        assert host.unresolved_work_snapshot()["unresolved_count"] == 0
        recovery_b = Path(activation_b["admission"]["saved_blueprint_path"])
        assert recovery_b.is_file()
        recovery_meta = dict(load_blueprint_v2(recovery_b).meta or {})
        assert recovery_meta["behavior_reuse"]["selected_capability_id"] == CAPABILITY_B
        assert recovery_meta["cognition_candidate_admission"]["automatic_submission"] is False
        _wait_host_submission_ready(host)

        # B failed once.  RA1 has recognized the new recovery provenance but has
        # not reached the repeated-failure threshold, so it must not auto-retry.
        assert ingress.latest_ra1_candidate_envelope() is None
        after_b1 = ingress.health()["last_result"]["ra1_result"]
        assert after_b1["failure_evidence"]["attempted_capability_id"] == CAPABILITY_B
        assert after_b1["failure_evidence"]["attempted_capability_ref"].startswith(
            f"learned-capability:{CAPABILITY_B}@"
        )
        assert after_b1["failure_evidence"]["attempt_binding_ref"]
        assert after_b1["gate"]["triggered"] is False

        # This is an independent explicit product request of the same materialized
        # recovery Blueprint, not an automatic cognition retry.  It proves the
        # next verified failure re-enters the existing RA1 gate with exact B identity.
        _submit_run(inbox, recovery_b, "run.multihop.b2")
        _wait_host_submission_ready(host)

        after_b2 = ingress.health()["last_result"]["ra1_result"]
        failure_b = after_b2["failure_evidence"]
        assert failure_b["attempted_capability_id"] == CAPABILITY_B
        assert failure_b["attempted_capability_ref"].startswith(f"learned-capability:{CAPABILITY_B}@")
        assert failure_b["attempt_binding_ref"] == after_b1["failure_evidence"]["attempt_binding_ref"]
        assert after_b2["gate"]["triggered"] is True
        assert after_b2["gate"]["streak_count"] == 2
        assert after_b2["gate"]["distinct_run_ids"] == ["run.multihop.b1", "run.multihop.b2"]
        assert after_b2["gate"]["newest_run_id"] == "run.multihop.b2"

        candidate_c = ingress.latest_ra1_candidate_envelope()
        assert candidate_c is not None
        assert candidate_c.source_run_id == "run.multihop.b2"
        assert candidate_c.intent_candidate.capability_ref.startswith(f"capability:{CAPABILITY_C}@")
        assert CAPABILITY_A not in candidate_c.intent_candidate.capability_ref
        assert CAPABILITY_B not in candidate_c.intent_candidate.capability_ref

        unresolved_c = host.unresolved_work_snapshot()
        assert unresolved_c["unresolved_count"] == 1
        pending_c = unresolved_c["records"][0]
        assert pending_c["root_request_id"] == "canonical-run:run.multihop.b2"
        assert pending_c["pending_kind"] == "RETRY_AFTER_FAILURE"

        # The second hop is still only a proposal.  Nothing executes C until a new
        # explicit activation operation occurs.
        health = ingress.health()
        assert health["ra1_candidate_claimed"] is False
        assert health["execution_authority"] is False
        assert health["runtime_plan_authority"] is False
        assert health["input_authority"] is False
        assert host.health().active_run_id == ""
    finally:
        host.shutdown()

    # Restart discovers only durable unfinished-work metadata.  The old process-local
    # cognition candidate, RuntimePlan, Runner, InputOwnership and capture lifetime are
    # never restored or auto-resumed.
    restarted = ResidentApplicationHost(
        process_id=4343,
        journal_path=tmp_path / "resident-restarted-journal.json",
        unresolved_work_path=unresolved_work_path,
    )
    try:
        startup = restarted.unresolved_work_startup_snapshot()
        assert startup["available"] is True
        assert startup["unresolved_count"] == 1
        assert startup["records"][0]["root_request_id"] == "canonical-run:run.multihop.b2"
        assert startup["old_request_resumed"] is False
        assert startup["old_run_resumed"] is False
        assert startup["runtime_state_restored"] is False
        continuation = restarted.prepare_unresolved_work_continuation(startup["records"][0]["work_id"])
        assert continuation["fresh_request_required"] is True
        assert continuation["explicit_user_or_policy_decision_required"] is True
        assert continuation["execution_authority"] is False
        assert continuation["old_run_resumed"] is False
        assert restarted.health().active_run_id == ""
    finally:
        restarted.shutdown(timeout=0.1)
