from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from typing import Any, Mapping

from PIL import Image, ImageDraw
import pytest

from automation_studio.learning_session_provenance import LearningSessionService
from automation_studio.resident_ambient_learning_evidence_consolidation import (
    AMBIENT_STABLE_PATTERN_SCHEMA,
    RESIDENT_AMBIENT_LEARNING_CONSOLIDATION_CONTRACT,
    ResidentAmbientLearningEvidenceConsolidationError,
    ResidentAmbientLearningEvidenceConsolidationService,
)
from automation_studio.resident_grounding_review_ingress import ResidentGroundingReviewIngressService
from automation_studio.resident_learning_evidence_projection import ResidentLearningEvidenceProjectionOrchestrationService
from automation_studio.resident_learning_orchestration import AmbientLearningObservationRepository
from automation_studio.resident_local_control import (
    CONTROL_LEARNING_AMBIENT_CONSOLIDATION_STATUS,
    ResidentLocalControlServer,
)


class _Clock:
    def __init__(self, value: int = 1_000_000) -> None:
        self.value = value

    def __call__(self) -> int:
        return int(self.value)

    def advance(self, value: int) -> None:
        self.value += int(value)


class _Foreground:
    def __init__(self, *, hwnd: int, pid: int, exe: str) -> None:
        self.current = {"hwnd": hwnd, "process_id": pid, "process_executable": exe, "title": "ignored"}

    def __call__(self) -> dict[str, Any]:
        return {"current": dict(self.current)}


def _png(path: Path, *, rect: tuple[int, int, int, int] | None, value: int) -> None:
    image = Image.new("RGB", (64, 48), (0, 0, 0))
    if rect is not None:
        draw = ImageDraw.Draw(image)
        draw.rectangle(rect, fill=(value, value // 2, min(255, value + 20)))
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, format="PNG")


def _file_hex(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def _ambient_provenance(*, session_id: str, hwnd: int, pid: int, exe: str, clock: _Clock) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    foreground = _Foreground(hwnd=hwnd, pid=pid, exe=exe)
    learning = LearningSessionService(foreground_provider=foreground, idle_probe=lambda: 999_999, now_ms=clock)
    learning.begin_ambient(
        session_id=session_id,
        allowed_process_executables=[exe],
        idle_threshold_ms=60_000,
    )
    return learning.provenance(), learning.current_eligibility(refresh=True), foreground.current


def _paired(path: Path, *, sequence: int) -> dict[str, Any]:
    return {
        "ok": True,
        "reason": "READY",
        "scene_state": {
            "fresh": True,
            "observation_id": f"scene.{sequence}",
            "frame_id": f"frame.{sequence}",
            "observed_at_ms": 1_000 + sequence,
        },
        "artifacts": [
            {
                "path": str(path),
                "sha256": _file_hex(path),
                "mime_type": "image/png",
                "width": 64,
                "height": 48,
                "byte_size": path.stat().st_size,
                "role": "foreground_window",
                "source_frame_manifest": {"frame_id": f"frame.{sequence}"},
                "source_region_screen": {"left": 0, "top": 0, "right": 64, "bottom": 48, "width": 64, "height": 48},
                "source_region_frame": {"left": 0, "top": 0, "right": 64, "bottom": 48, "width": 64, "height": 48},
            }
        ],
        "single_detached_source_frame": True,
        "second_capture_producer": False,
        "execution_authority": False,
        "input_authority": False,
    }


def _session_pair(
    repo: AmbientLearningObservationRepository,
    service: ResidentAmbientLearningEvidenceConsolidationService,
    root: Path,
    *,
    session: str,
    hwnd: int,
    pid: int,
    exe: str = r"C:\Games\ambient-demo.exe",
    before_rect: tuple[int, int, int, int] | None = None,
    after_rect: tuple[int, int, int, int] | None = (8, 8, 23, 23),
    before_value: int = 80,
    after_value: int = 180,
    clock_start: int = 1_000_000,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    clock = _Clock(clock_start)
    provenance, eligibility, foreground = _ambient_provenance(
        session_id=session, hwnd=hwnd, pid=pid, exe=exe, clock=clock
    )
    paths = []
    for index, (rect, value) in enumerate(((before_rect, before_value), (after_rect, after_value))):
        path = root / f"{session}-{index}.png"
        _png(path, rect=rect, value=value)
        paths.append(path)
    receipts = []
    for index, path in enumerate(paths):
        clock.advance(1000)
        receipt = repo.append(
            learning_provenance=provenance,
            eligibility=eligibility,
            foreground=foreground,
            paired_evidence=_paired(path, sequence=hwnd * 10 + index),
            recorded_at_ms=clock(),
        ).to_dict()
        service.enqueue_ambient_observation_receipt(receipt, learning_provenance=provenance)
        receipts.append(receipt)
    return provenance, receipts[0], receipts[1]


def _services(tmp_path: Path) -> tuple[AmbientLearningObservationRepository, ResidentAmbientLearningEvidenceConsolidationService]:
    repo = AmbientLearningObservationRepository(tmp_path / "ambient")
    service = ResidentAmbientLearningEvidenceConsolidationService(
        tmp_path / "consolidation",
        ambient_observation_repository_root=repo.root,
        now_ms=_Clock(),
        poll_interval_ms=100,
    )
    return repo, service


def test_three_independent_ambient_sessions_form_one_stable_exact_signature_pattern(tmp_path: Path) -> None:
    repo, service = _services(tmp_path)
    for index in range(3):
        _session_pair(
            repo, service, tmp_path / "source",
            session=f"ambient.session.{index}", hwnd=4000 + index, pid=700 + index,
            after_value=120 + index * 30, clock_start=1_000_000 + index * 10_000,
        )
    result = service.process_pending_once()
    assert result["materialized_transition_count"] == 3
    assert result["materialized_stable_pattern_count"] == 1
    status = service.status()
    assert status["stable_pattern_count"] == 1
    summary = status["stable_patterns"][0]
    assert summary["distinct_learning_session_count"] == 3
    pattern = __import__("json").loads(Path(summary["pattern_path"]).read_text(encoding="utf-8"))
    assert pattern["schema"] == AMBIENT_STABLE_PATTERN_SCHEMA
    assert pattern["minimum_three_independent_sessions_proven"] is True
    assert pattern["transition_support_signature_is_semantic_identity"] is False
    assert pattern["human_demonstration_claimed"] is False
    assert pattern["grounding_review_bridge_available"] is False


def test_two_sessions_are_not_promoted_to_stable_ambient_pattern(tmp_path: Path) -> None:
    repo, service = _services(tmp_path)
    for index in range(2):
        _session_pair(repo, service, tmp_path / "source", session=f"ambient.two.{index}", hwnd=5000 + index, pid=800 + index)
    service.process_pending_once()
    assert service.status()["transition_count"] == 2
    assert service.status()["stable_pattern_count"] == 0


def test_repeated_occurrences_inside_one_session_do_not_fake_independent_sessions(tmp_path: Path) -> None:
    repo, service = _services(tmp_path)
    clock = _Clock()
    provenance, eligibility, foreground = _ambient_provenance(
        session_id="ambient.one", hwnd=6001, pid=900, exe=r"C:\Games\ambient-demo.exe", clock=clock
    )
    rects = [None, (8, 8, 23, 23), None, (8, 8, 23, 23)]
    for index, rect in enumerate(rects):
        path = tmp_path / "single" / f"{index}.png"
        _png(path, rect=rect, value=180)
        clock.advance(1000)
        receipt = repo.append(
            learning_provenance=provenance, eligibility=eligibility, foreground=foreground,
            paired_evidence=_paired(path, sequence=index), recorded_at_ms=clock(),
        ).to_dict()
        service.enqueue_ambient_observation_receipt(receipt, learning_provenance=provenance)
    service.process_pending_once()
    assert service.status()["transition_count"] == 3
    assert service.status()["stable_pattern_count"] == 0


def test_application_scope_is_part_of_cross_session_recurrence_boundary(tmp_path: Path) -> None:
    repo, service = _services(tmp_path)
    for index, exe in enumerate((r"C:\Games\a.exe", r"C:\Games\a.exe", r"C:\Games\b.exe")):
        _session_pair(repo, service, tmp_path / "source", session=f"ambient.scope.{index}", hwnd=7000 + index, pid=1000 + index, exe=exe)
    service.process_pending_once()
    assert service.status()["stable_pattern_count"] == 0


def test_foreground_identity_change_inside_session_becomes_explicit_residual_not_transition(tmp_path: Path) -> None:
    repo, service = _services(tmp_path)
    clock = _Clock()
    provenance, eligibility, foreground = _ambient_provenance(
        session_id="ambient.focus-change", hwnd=8001, pid=1100, exe=r"C:\Games\ambient-demo.exe", clock=clock
    )
    first = tmp_path / "focus" / "a.png"
    second = tmp_path / "focus" / "b.png"
    _png(first, rect=None, value=0)
    _png(second, rect=(8, 8, 23, 23), value=200)
    r1 = repo.append(learning_provenance=provenance, eligibility=eligibility, foreground=foreground, paired_evidence=_paired(first, sequence=1), recorded_at_ms=clock()).to_dict()
    service.enqueue_ambient_observation_receipt(r1, learning_provenance=provenance)
    changed_foreground = dict(foreground)
    changed_foreground["hwnd"] = 8999
    clock.advance(1000)
    r2 = repo.append(learning_provenance=provenance, eligibility=eligibility, foreground=changed_foreground, paired_evidence=_paired(second, sequence=2), recorded_at_ms=clock()).to_dict()
    service.enqueue_ambient_observation_receipt(r2, learning_provenance=provenance)
    result = service.process_pending_once()
    assert result["materialized_transition_count"] == 0
    assert result["continuity_residual_count"] == 1
    assert service.status()["recent_continuity_residuals"][0]["reason"] == "EXACT_FOREGROUND_CONTINUITY_NOT_PROVEN"


def test_no_visual_change_can_be_recorded_but_never_becomes_stable_pattern(tmp_path: Path) -> None:
    repo, service = _services(tmp_path)
    for index in range(3):
        _session_pair(
            repo, service, tmp_path / "source", session=f"ambient.static.{index}", hwnd=9000 + index, pid=1200 + index,
            before_rect=(8, 8, 23, 23), after_rect=(8, 8, 23, 23), before_value=150, after_value=150,
        )
    service.process_pending_once()
    status = service.status()
    assert status["transition_count"] == 3
    assert status["visual_change_transition_count"] == 0
    assert status["stable_pattern_count"] == 0


def test_within_session_same_signature_alternatives_remain_ambiguous_when_pattern_exists(tmp_path: Path) -> None:
    repo, service = _services(tmp_path)
    # First session has three alternating transitions with the same changed support region.
    clock = _Clock()
    provenance, eligibility, foreground = _ambient_provenance(session_id="ambient.amb.0", hwnd=10001, pid=1300, exe=r"C:\Games\ambient-demo.exe", clock=clock)
    for index, rect in enumerate((None, (8, 8, 23, 23), None, (8, 8, 23, 23))):
        path = tmp_path / "amb" / f"0-{index}.png"
        _png(path, rect=rect, value=200)
        clock.advance(1000)
        receipt = repo.append(learning_provenance=provenance, eligibility=eligibility, foreground=foreground, paired_evidence=_paired(path, sequence=index), recorded_at_ms=clock()).to_dict()
        service.enqueue_ambient_observation_receipt(receipt, learning_provenance=provenance)
    for index in (1, 2):
        _session_pair(repo, service, tmp_path / "amb", session=f"ambient.amb.{index}", hwnd=10001 + index, pid=1300 + index)
    service.process_pending_once()
    status = service.status()
    assert status["stable_pattern_count"] == 1
    pattern = __import__("json").loads(Path(status["stable_patterns"][0]["pattern_path"]).read_text(encoding="utf-8"))
    assert pattern["within_session_transition_identity_ambiguous"] is True
    first = next(item for item in pattern["session_member_options"] if item["source_learning_session_id"] == "ambient.amb.0")
    assert first["transition_option_count"] >= 2


def test_durable_source_tamper_fails_closed(tmp_path: Path) -> None:
    repo, service = _services(tmp_path)
    _provenance, _before, after = _session_pair(repo, service, tmp_path / "source", session="ambient.tamper", hwnd=11001, pid=1400)
    path = repo.samples_root / f"{after['evidence_hash'].removeprefix('sha256:')}.json"
    data = __import__("json").loads(path.read_text(encoding="utf-8"))
    data["recorded_at_ms"] += 1
    path.write_text(__import__("json").dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    with pytest.raises(ResidentAmbientLearningEvidenceConsolidationError):
        service.process_pending_once()


def test_ls3_ambient_lane_forwards_to_ls4_without_human_demonstration_conversion(tmp_path: Path) -> None:
    repo, ambient = _services(tmp_path)
    grounding = ResidentGroundingReviewIngressService(tmp_path / "grounding", now_ms=_Clock())
    ls3 = ResidentLearningEvidenceProjectionOrchestrationService(
        tmp_path / "projection", visual_artifact_root=tmp_path / "manual-visual", grounding_review_ingress=grounding,
        ambient_consolidation_sink=ambient, now_ms=_Clock(),
    )
    clock = _Clock()
    provenance, eligibility, foreground = _ambient_provenance(session_id="ambient.forward", hwnd=12001, pid=1500, exe=r"C:\Games\ambient-demo.exe", clock=clock)
    path = tmp_path / "forward.png"
    _png(path, rect=None, value=0)
    receipt = repo.append(learning_provenance=provenance, eligibility=eligibility, foreground=foreground, paired_evidence=_paired(path, sequence=1), recorded_at_ms=clock()).to_dict()
    result = ls3.enqueue_ambient_observation_receipt(receipt, learning_provenance=provenance)
    assert result["ambient_consolidation_forwarded"] is True
    assert result["converted_to_human_demonstration"] is False
    assert ambient.status()["observation_count"] == 1
    assert ls3.status()["ambient_hd3_hd9a_projection_performed"] is False


def test_local_control_exposes_ambient_consolidation_status_without_execution_authority(tmp_path: Path) -> None:
    _repo, service = _services(tmp_path)
    server = ResidentLocalControlServer(
        object(), object(), state_dir=tmp_path / "resident", request_process_stop=lambda _reason: None,
        started_at_ms=1, now_ms=_Clock(), ambient_learning_consolidation_service=service,
    )
    status = server._dispatch(CONTROL_LEARNING_AMBIENT_CONSOLIDATION_STATUS, {})
    assert status["contract"] == RESIDENT_AMBIENT_LEARNING_CONSOLIDATION_CONTRACT
    assert status["human_demonstration_synthesized"] is False
    assert status["runner_authority"] is False
    assert status["capture_authority"] is False
    assert status["input_dispatch_authority"] is False


def test_ls4_architecture_guard_has_no_runner_capture_input_registry_model_or_hd_synthesis_imports() -> None:
    source = Path("automation_studio/resident_ambient_learning_evidence_consolidation.py").read_text(encoding="utf-8")
    forbidden = (
        "runtime_plan.runner",
        "learned_capability_registry",
        "HumanDemonstrationEpisodeEvidenceStore",
        "HumanDemonstrationRecordingSessionService",
        "CaptureService",
        "input_backend",
        "pyautogui",
        "ollama",
        "OpenAI",
    )
    for token in forbidden:
        assert token not in source
