from __future__ import annotations

from hashlib import sha256
from pathlib import Path

import pytest

import automation_studio.human_demonstration_episode_evidence as hd1
from automation_studio.human_demonstration_episode_evidence import (
    HumanDemonstrationEpisodeEvidenceStore,
    HumanDemonstrationEvidenceError,
    build_human_demonstration_episode,
    make_scene_anchor,
    resolve_human_demonstration_repository_location,
)


def _sha(text: str) -> str:
    return "sha256:" + sha256(text.encode("utf-8")).hexdigest()


def _scene(scene_id: str, offset: int, phase: str, *, menu_open: bool) -> dict:
    return make_scene_anchor(
        sequence=0 if phase == "before" else 1,
        offset_ms=offset,
        phase=phase,
        scene_state_id=scene_id,
        scene_state={
            "fresh": True,
            "observation_id": scene_id,
            "facts": {"menu_open": menu_open, "selected_item": "potion" if menu_open else ""},
        },
    )


def _episode(*, episode_id: str = "demo.episode.1", session_id: str = "demo.session.1") -> dict:
    return build_human_demonstration_episode(
        episode_id=episode_id,
        session_id=session_id,
        source_kind="resident_supervised_human_demonstration",
        started_at_ms=1_000,
        ended_at_ms=1_400,
        environment_ref="environment.demo.inventory",
        window_binding_ref="window.binding.demo",
        correlation_refs=["request:demo:1"],
        artifact_hashes=[_sha("optional-video-evidence")],
        input_events=[
            {"sequence": 0, "offset_ms": 100, "device": "keyboard", "action": "key_down", "control": "e"},
            {"sequence": 1, "offset_ms": 120, "device": "keyboard", "action": "key_up", "control": "e"},
            {"sequence": 2, "offset_ms": 250, "device": "mouse", "action": "mouse_down", "control": "left", "x": 420, "y": 315, "coordinate_space": "bound_client"},
            {"sequence": 3, "offset_ms": 280, "device": "mouse", "action": "mouse_up", "control": "left", "x": 420, "y": 315, "coordinate_space": "bound_client"},
        ],
        scene_anchors=[
            _scene("scene.before.1", 0, "before", menu_open=False),
            _scene("scene.after.1", 400, "after", menu_open=True),
        ],
        recorded_at_ms=2_000,
    )


def test_hd1_episode_is_raw_evidence_not_capability_truth(tmp_path: Path) -> None:
    store = HumanDemonstrationEpisodeEvidenceStore(tmp_path)
    episode = _episode()
    result = store.append(episode, expected_repository_revision=0)
    assert result["committed"] is True
    assert result["episode_is_capability"] is False
    assert result["segmentation_performed"] is False
    assert result["capability_induction_performed"] is False
    assert result["promotion_performed"] is False
    assert result["runtime_execution_performed"] is False
    assert result["input_dispatched"] is False

    diagnostics = store.diagnostics()
    assert diagnostics["raw_input_is_capability_truth"] is False
    assert diagnostics["segmentation_authority"] is False
    assert diagnostics["capability_induction_authority"] is False
    assert diagnostics["learned_capability_registry_authority"] is False
    assert diagnostics["runner_authority"] is False
    assert diagnostics["input_observation_authority"] is False
    assert diagnostics["input_dispatch_authority"] is False


def test_hd1_durable_cas_snapshot_is_immutable_and_restart_safe(tmp_path: Path) -> None:
    store = HumanDemonstrationEpisodeEvidenceStore(tmp_path)
    first = _episode()
    store.append(first, expected_repository_revision=0)
    snap = store.snapshot()
    assert snap.repository_revision == 1
    assert len(snap.records) == 1
    assert snap.records[0]["episode_id"] == "demo.episode.1"
    with pytest.raises(TypeError):
        snap.records[0]["input_events"] = ()  # type: ignore[index]

    restored = HumanDemonstrationEpisodeEvidenceStore(tmp_path)
    snap2 = restored.snapshot()
    assert snap2.repository_revision == 1
    assert snap2.records[0]["content_hash"] == first["content_hash"]

    with pytest.raises(HumanDemonstrationEvidenceError, match="REVISION_CONFLICT"):
        restored.append(_episode(episode_id="demo.episode.2", session_id="demo.session.2"), expected_repository_revision=0)


def test_hd1_exact_scene_hash_and_freshness_fail_closed() -> None:
    episode = _episode()
    episode["scene_anchors"][0]["scene_state"]["facts"]["menu_open"] = True
    with pytest.raises(HumanDemonstrationEvidenceError, match="SCENE_STATE_HASH_MISMATCH"):
        hd1.validate_human_demonstration_episode(episode)

    episode = _episode()
    episode["scene_anchors"][0]["fresh"] = False
    with pytest.raises(HumanDemonstrationEvidenceError, match="SCENE_STATE_NOT_FRESH"):
        hd1.validate_human_demonstration_episode(episode)


def test_hd1_requires_before_after_state_transition_evidence() -> None:
    episode = _episode()
    episode["scene_anchors"][0]["phase"] = "during"
    episode["scene_anchors"][0]["scene_state_hash"] = hd1.sha256_payload(episode["scene_anchors"][0]["scene_state"])
    episode["content_hash"] = hd1.compute_human_demonstration_episode_content_hash(episode)
    with pytest.raises(HumanDemonstrationEvidenceError, match="BOUNDARY_ANCHORS_REQUIRED"):
        hd1.validate_human_demonstration_episode(episode)


def test_hd1_input_stream_is_ordered_but_not_semantically_labeled() -> None:
    episode = _episode()
    assert [x["action"] for x in episode["input_events"]] == ["key_down", "key_up", "mouse_down", "mouse_up"]
    assert "capability_id" not in episode
    assert "semantic_action" not in episode
    assert "segment" not in episode

    broken = _episode()
    broken["input_events"][1]["sequence"] = 7
    broken["content_hash"] = hd1.compute_human_demonstration_episode_content_hash(broken)
    with pytest.raises(HumanDemonstrationEvidenceError, match="INPUT_SEQUENCE_NOT_CONTIGUOUS"):
        hd1.validate_human_demonstration_episode(broken)


def test_hd1_duplicate_identity_and_content_are_rejected(tmp_path: Path) -> None:
    store = HumanDemonstrationEpisodeEvidenceStore(tmp_path)
    first = _episode()
    store.append(first, expected_repository_revision=0)
    with pytest.raises(HumanDemonstrationEvidenceError, match="EPISODE_ID_ALREADY_EXISTS"):
        store.append(first, expected_repository_revision=1)

    same_content_new_id = dict(first)
    same_content_new_id["episode_id"] = "demo.episode.copy"
    same_content_new_id["content_hash"] = hd1.compute_human_demonstration_episode_content_hash(same_content_new_id)
    # content hash includes episode identity, so a distinct episode remains a distinct evidence record.
    store.append(same_content_new_id, expected_repository_revision=1)
    assert store.snapshot().repository_revision == 2


def test_hd1_repository_is_relocatable_via_application_data_root(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv(hd1.HUMAN_DEMONSTRATION_ROOT_ENV, raising=False)
    monkeypatch.setenv(hd1.AUTOMATION_STUDIO_DATA_ROOT_ENV, str(tmp_path / "data"))
    location = resolve_human_demonstration_repository_location()
    assert Path(location.root) == (tmp_path / "data" / "learned_knowledge" / "human_demonstration").resolve()
    assert location.source == "application_data_root_env"
    assert location.relocatable is True
    assert location.os_fallback is False


def test_hd1_has_no_execution_registry_or_global_hook_authority() -> None:
    source = Path(hd1.__file__).read_text(encoding="utf-8")
    forbidden_import_tokens = (
        "from automation_studio.runtime_plan.runner",
        "import automation_studio.runtime_plan.runner",
        "from automation_studio.canonical_application_run_service",
        "from automation_studio.learned_capability_registry",
        "import automation_studio.learned_capability_registry",
        "from automation_studio.behavior_promotion",
        "import pynput",
        "from pynput",
        "SetWindowsHookEx",
        "import pyautogui",
    )
    for token in forbidden_import_tokens:
        assert token not in source
    assert "Raw human input is evidence, not capability truth." in source


def test_hd1_rejects_hidden_capability_fields() -> None:
    episode = _episode()
    episode["capability_id"] = "this.must.not.be.accepted"
    with pytest.raises(HumanDemonstrationEvidenceError, match="EPISODE_ADDITIONAL_FIELD"):
        hd1.validate_human_demonstration_episode(episode)
