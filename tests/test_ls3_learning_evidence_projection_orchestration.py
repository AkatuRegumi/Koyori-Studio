from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw
import pytest

from automation_studio.human_demonstration_episode_evidence import (
    build_human_demonstration_episode,
    make_scene_anchor,
)
from automation_studio.human_demonstration_visual_anchor_evidence import (
    HUMAN_DEMONSTRATION_VISUAL_ANCHOR_CONTRACT,
    HUMAN_DEMONSTRATION_VISUAL_ANCHOR_SCHEMA,
    compute_visual_anchor_record_hash,
    validate_visual_anchor_record,
)
from automation_studio.learning_session_provenance import (
    LEARNING_PURPOSE_PRODUCT,
    LEARNING_PURPOSE_VALIDATION,
    LearningSessionService,
    LearningTargetIdentity,
)
from automation_studio.resident_grounding_review_ingress import (
    REQUEST_PENDING,
    ResidentGroundingReviewIngressError,
    ResidentGroundingReviewIngressService,
    normalize_grounding_review_provenance,
)
from automation_studio.resident_learning_evidence_projection import (
    RESIDENT_LEARNING_EVIDENCE_PROJECTION_CONTRACT,
    ResidentLearningEvidenceProjectionOrchestrationService,
    build_learning_evidence_cohort_provenance,
)
from automation_studio.resident_local_control import (
    CONTROL_LEARNING_PROJECTION_STATUS,
    ResidentLocalControlServer,
)


class _Clock:
    def __init__(self, value: int = 1_000_000) -> None:
        self.value = value

    def __call__(self) -> int:
        self.value += 1
        return self.value


class _Foreground:
    def __init__(self) -> None:
        self.current = {
            "hwnd": 4242,
            "process_id": 77,
            "process_executable": r"C:\Games\demo.exe",
            "title": "Demo",
        }

    def __call__(self) -> dict[str, Any]:
        return {"current": dict(self.current)}


def _sha(path: Path) -> str:
    return "sha256:" + sha256(path.read_bytes()).hexdigest()


def _write_image(path: Path, *, square: tuple[int, int, int, int] | None) -> None:
    image = Image.new("RGB", (64, 48), (245, 245, 245))
    if square is not None:
        ImageDraw.Draw(image).rectangle(square, fill=(20, 40, 220))
    image.save(path, format="PNG")


def _provenance(*, session_id: str, intent: str = "teach inventory", purpose: str = LEARNING_PURPOSE_PRODUCT) -> dict[str, Any]:
    foreground = _Foreground()
    learning = LearningSessionService(foreground_provider=foreground, now_ms=_Clock())
    learning.begin_manual(
        session_id=session_id,
        target=LearningTargetIdentity(
            hwnd=4242,
            process_id=77,
            process_executable=r"C:\Games\demo.exe",
            window_binding_ref="window.demo.exact",
        ),
        demonstration_intent=intent,
        purpose=purpose,
    )
    return learning.provenance()


def _recording_result(
    visual_root: Path,
    *,
    tag: str,
    session_id: str,
    intent: str = "teach inventory",
    purpose: str = LEARNING_PURPOSE_PRODUCT,
    square: tuple[int, int, int, int] = (8, 8, 22, 20),
) -> dict[str, Any]:
    visual_root.mkdir(parents=True, exist_ok=True)
    before_path = visual_root / f"{tag}_before.png"
    after_path = visual_root / f"{tag}_after.png"
    _write_image(before_path, square=None)
    _write_image(after_path, square=square)

    anchors = [
        make_scene_anchor(
            sequence=0,
            offset_ms=0,
            phase="before",
            scene_state_id=f"scene.{tag}.before",
            scene_state={"fresh": True, "facts": {"stage": "steady"}, "entities": []},
        ),
        make_scene_anchor(
            sequence=1,
            offset_ms=1000,
            phase="after",
            scene_state_id=f"scene.{tag}.after",
            scene_state={"fresh": True, "facts": {"stage": "steady"}, "entities": []},
        ),
    ]
    episode = build_human_demonstration_episode(
        episode_id=f"ls3.fixture.{tag}",
        session_id=f"ls3.fixture.recording.{tag}",
        source_kind="resident_supervised_human_demonstration",
        started_at_ms=10_000 + len(tag),
        ended_at_ms=11_000 + len(tag),
        environment_ref="resident.learning.manual",
        window_binding_ref="window.demo.exact",
        input_events=[
            {"sequence": 0, "offset_ms": 100, "device": "keyboard", "action": "key_down", "control": "VK_A"},
            {"sequence": 1, "offset_ms": 140, "device": "keyboard", "action": "key_up", "control": "VK_A"},
        ],
        scene_anchors=anchors,
        correlation_refs=[f"learning-orchestration:{session_id}"],
        artifact_hashes=[_sha(before_path), _sha(after_path)],
        recorded_at_ms=12_000 + len(tag),
    )
    visual_anchors = []
    for index, (scene, path) in enumerate(zip(anchors, (before_path, after_path))):
        visual_anchors.append({
            "anchor_sequence": index,
            "offset_ms": int(scene["offset_ms"]),
            "phase": str(scene["phase"]),
            "scene_state_id": str(scene["scene_state_id"]),
            "scene_state_hash": str(scene["scene_state_hash"]),
            "artifact_sha256": _sha(path),
            "artifact_relative_path": path.name,
            "artifact_byte_size": path.stat().st_size,
            "artifact_width": 64,
            "artifact_height": 48,
            "artifact_mime_type": "image/png",
            "artifact_role": "foreground_window",
            "source_artifact_id": f"visual.{tag}.{index}",
            "source_frame_manifest": {"frame_id": f"frame:{tag}:{index}"},
            "source_region_screen": {"left": 0, "top": 0, "right": 64, "bottom": 48, "width": 64, "height": 48},
            "source_region_frame": {"left": 0, "top": 0, "right": 64, "bottom": 48, "width": 64, "height": 48},
            "identity_fields_compared": ["frame_id"],
            "scene_visual_identity_proven": True,
        })
    visual = {
        "schema": HUMAN_DEMONSTRATION_VISUAL_ANCHOR_SCHEMA,
        "contract": HUMAN_DEMONSTRATION_VISUAL_ANCHOR_CONTRACT,
        "source_episode_id": episode["episode_id"],
        "source_episode_content_hash": episode["content_hash"],
        "anchor_evidence": visual_anchors,
        "recorded_at_ms": 13_000 + len(tag),
        "visual_pixels_are_semantic_state": False,
        "causal_attribution_claimed": False,
        "capability_candidate_formed": False,
        "capability_induction_performed": False,
        "registry_mutated": False,
        "blueprint_materialized": False,
        "runtime_plan_constructed": False,
        "runner_invoked": False,
        "capture_owned": False,
        "second_capture_producer": False,
        "input_observed": False,
        "input_dispatched": False,
    }
    visual["content_hash"] = compute_visual_anchor_record_hash(visual)
    visual = validate_visual_anchor_record(visual)
    return {
        "ok": True,
        "committed": True,
        "episode": episode,
        "visual_evidence_requested": True,
        "visual_evidence_committed": True,
        "visual_evidence": {"ok": True, "committed": True, "record": visual},
        "learning_session_gate_bound": True,
        "learning_session_provenance": _provenance(session_id=session_id, intent=intent, purpose=purpose),
        "second_capture_producer": False,
        "input_dispatched": False,
    }


def _service(tmp_path: Path) -> tuple[ResidentLearningEvidenceProjectionOrchestrationService, ResidentGroundingReviewIngressService, Path]:
    visual_root = tmp_path / "visual"
    grounding = ResidentGroundingReviewIngressService(tmp_path / "grounding", now_ms=_Clock())
    service = ResidentLearningEvidenceProjectionOrchestrationService(
        tmp_path / "projection",
        visual_artifact_root=visual_root,
        grounding_review_ingress=grounding,
        now_ms=_Clock(),
        poll_interval_ms=50,
    )
    return service, grounding, visual_root


def test_three_independent_manual_product_learning_episodes_auto_project_to_hd9a_and_gr1(tmp_path: Path) -> None:
    service, grounding, visual_root = _service(tmp_path)
    for index, tag in enumerate(("a", "bb", "ccc"), start=1):
        service.enqueue_manual_recording_result(
            _recording_result(visual_root, tag=tag, session_id=f"learning.manual.{index}")
        )
    result = service.process_pending_once()
    assert result["projected_episode_count"] == 3
    assert result["materialized_batch_count"] == 1
    status = service.status()
    assert status["source_state_counts"]["HD7_READY"] == 3
    assert status["automatic_grouping_eligible_ready_source_count"] == 0
    assert status["automatic_grouping_ready_cohort_count"] == 0
    assert status["largest_ready_cohort_size"] == 0
    assert status["projection_failed_count"] == 0
    assert status["batch_count"] == 1
    assert status["review_request_count"] == 1
    pending = grounding.pending()
    assert pending["pending_request_count"] == 1
    request = pending["pending_requests"][0]
    assert request["state"] == REQUEST_PENDING
    assert request["source_hd9a_stable_core_count"] >= 1
    source_provenance = request["learning_provenance"]["source_learning_provenance"]
    assert source_provenance["schema"] == "learning_evidence_projection_cohort_provenance_v0_1"
    assert len(source_provenance["source_learning_provenances"]) == 3
    assert source_provenance["cohort_scope_is_semantic_truth"] is False


def test_two_episodes_project_individually_but_do_not_fake_recurrence_or_review(tmp_path: Path) -> None:
    service, grounding, visual_root = _service(tmp_path)
    for index, tag in enumerate(("one", "two"), start=1):
        service.enqueue_manual_recording_result(
            _recording_result(visual_root, tag=tag, session_id=f"learning.manual.two.{index}")
        )
    service.process_pending_once()
    assert service.status()["source_state_counts"]["HD7_READY"] == 2
    assert service.status()["batch_count"] == 0
    assert grounding.pending()["pending_request_count"] == 0
    first = service.source_for_learning_session(
        learning_session_id="learning.manual.two.1"
    )
    assert first["found"] is True
    cohort = service.cohort_progress(cohort_key=first["source"]["cohort_key"])
    assert cohort["source_count"] == 2
    assert cohort["ready_unconsumed_source_count"] == 2
    assert cohort["automatic_batch_size"] == 3
    assert cohort["remaining_ready_sources_for_next_batch"] == 1
    assert cohort["batch_count"] == 0
    assert cohort["projection_performed"] is False


def test_missing_demonstration_intent_never_auto_groups_unrelated_product_learning(tmp_path: Path) -> None:
    service, grounding, visual_root = _service(tmp_path)
    for index, tag in enumerate(("x", "yy", "zzz"), start=1):
        service.enqueue_manual_recording_result(
            _recording_result(visual_root, tag=tag, session_id=f"learning.manual.no-intent.{index}", intent="")
        )
    service.process_pending_once()
    status = service.status()
    assert status["source_state_counts"]["HD7_READY"] == 3
    assert status["batch_count"] == 0
    assert grounding.pending()["pending_request_count"] == 0


def test_validation_learning_is_preserved_as_non_product_source_but_not_projected_into_product_pipeline(tmp_path: Path) -> None:
    service, grounding, visual_root = _service(tmp_path)
    entry = service.enqueue_manual_recording_result(
        _recording_result(
            visual_root,
            tag="validation",
            session_id="learning.manual.validation",
            purpose=LEARNING_PURPOSE_VALIDATION,
        )
    )
    assert entry["state"] == "FILTERED_NON_PRODUCT"
    result = service.process_pending_once()
    assert result["projected_episode_count"] == 0
    assert grounding.pending()["pending_request_count"] == 0


def test_ambient_receipt_stays_separate_and_is_never_synthesized_into_human_demonstration(tmp_path: Path) -> None:
    service, _grounding, _visual_root = _service(tmp_path)
    provenance = _provenance(session_id="learning.manual.for-shape")
    receipt = {
        "evidence_id": "ambient.1",
        "evidence_hash": "sha256:" + "1" * 64,
        "recorded_at_ms": 123,
        "source_learning_session_id": provenance["session_id"],
        "human_demonstration_claimed": False,
    }
    accepted = service.enqueue_ambient_observation_receipt(receipt, learning_provenance=provenance)
    assert accepted["converted_to_human_demonstration"] is False
    status = service.status()
    assert status["ambient_receipt_count"] == 1
    assert status["ambient_converted_to_human_demonstration"] is False
    assert status["ambient_hd3_hd9a_projection_performed"] is False


def test_cohort_provenance_exact_source_tamper_fails_closed_in_gr1(tmp_path: Path) -> None:
    sources = [
        _provenance(session_id=f"learning.manual.provenance.{index}") for index in range(3)
    ]
    cohort = build_learning_evidence_cohort_provenance(
        cohort_key="sha256:" + "a" * 64,
        source_learning_provenances=sources,
        demonstration_intent="teach inventory",
    )
    normalized = normalize_grounding_review_provenance(cohort)
    assert normalized["semantic_review_eligible"] is True
    tampered = deepcopy(cohort)
    tampered["source_learning_provenances"][0]["demonstration_intent"] = "tampered"
    with pytest.raises(ResidentGroundingReviewIngressError):
        normalize_grounding_review_provenance(tampered)


def test_durable_restart_does_not_duplicate_already_materialized_batch_or_review_request(tmp_path: Path) -> None:
    service, grounding, visual_root = _service(tmp_path)
    for index, tag in enumerate(("r1", "r22", "r333"), start=1):
        service.enqueue_manual_recording_result(
            _recording_result(visual_root, tag=tag, session_id=f"learning.manual.restart.{index}")
        )
    service.process_pending_once()
    assert service.status()["batch_count"] == 1
    second = ResidentLearningEvidenceProjectionOrchestrationService(
        tmp_path / "projection",
        visual_artifact_root=visual_root,
        grounding_review_ingress=grounding,
        now_ms=_Clock(2_000_000),
    )
    second.process_pending_once()
    assert second.status()["batch_count"] == 1
    assert grounding.pending()["pending_request_count"] == 1


def test_local_control_exposes_learning_projection_status_without_runtime_authority(tmp_path: Path) -> None:
    service, _grounding, _visual_root = _service(tmp_path)
    server = ResidentLocalControlServer(
        object(), object(), state_dir=tmp_path / "resident", request_process_stop=lambda _reason: None,
        started_at_ms=1, now_ms=_Clock(), learning_evidence_projection_service=service,
    )
    status = server._dispatch(CONTROL_LEARNING_PROJECTION_STATUS, {})
    assert status["contract"] == RESIDENT_LEARNING_EVIDENCE_PROJECTION_CONTRACT
    assert status["runner_authority"] is False
    assert status["input_dispatch_authority"] is False
    assert status["semantic_truth_authority"] is False


def test_ls3_architecture_guard_has_no_runner_capture_input_registry_or_model_authority_imports() -> None:
    source = Path("automation_studio/resident_learning_evidence_projection.py").read_text(encoding="utf-8")
    forbidden = (
        "runtime_plan.runner",
        "learned_capability_registry",
        "CaptureService",
        "input_backend",
        "pyautogui",
        "ollama",
        "OpenAI",
    )
    for token in forbidden:
        assert token not in source


def test_ls2_manual_stop_notifies_ls3_sink_without_creating_second_observer(tmp_path: Path) -> None:
    from automation_studio.resident_learning_orchestration import (
        AmbientLearningObservationRepository,
        ResidentLearningOrchestrationService,
    )

    foreground = _Foreground()
    clock = _Clock()
    learning = LearningSessionService(foreground_provider=foreground, now_ms=clock)
    learning.begin_manual(
        session_id="learning.manual.sink",
        target=LearningTargetIdentity(
            hwnd=4242,
            process_id=77,
            process_executable=r"C:\Games\demo.exe",
            window_binding_ref="window.demo.exact",
        ),
        demonstration_intent="teach inventory",
    )
    committed = _recording_result(
        tmp_path / "visual", tag="sink", session_id="learning.manual.sink"
    )

    class Recording:
        def __init__(self) -> None:
            self.active = False

        def begin(self, **_kwargs: Any) -> dict[str, Any]:
            self.active = True
            return {"active": True}

        def status(self) -> dict[str, Any]:
            return {"active": self.active}

        def end(self, *, timeout_s: float = 2.0) -> dict[str, Any]:
            self.active = False
            return deepcopy(committed)

        def abort(self, *, reason: str, timeout_s: float = 2.0) -> dict[str, Any]:
            self.active = False
            return {"committed": False, "reason": reason}

    class Sink:
        def __init__(self) -> None:
            self.manual: list[dict[str, Any]] = []

        def enqueue_manual_recording_result(self, value: Mapping[str, Any]) -> None:
            self.manual.append(deepcopy(dict(value)))

    sink = Sink()
    recording = Recording()
    orchestrator = ResidentLearningOrchestrationService(
        learning_session_service=learning,
        human_demonstration_recording=recording,
        ambient_evidence_provider=lambda: {},
        foreground_provider=foreground,
        ambient_repository=AmbientLearningObservationRepository(tmp_path / "ambient"),
        now_ms=clock,
        evidence_projection_sink=sink,
    )
    orchestrator.reconcile_once()
    assert recording.active is True
    terminal = orchestrator.prepare_learning_stop()
    assert terminal["manual_recording_terminal_action"] == "committed"
    assert len(sink.manual) == 1
    assert sink.manual[0]["episode"]["episode_id"] == committed["episode"]["episode_id"]
    status = orchestrator.status()
    assert status["projection_notification_count"] == 1
    assert status["second_input_observer"] is False
