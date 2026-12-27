from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from automation_studio.koyori_desktop_shell_controller import (
    KoyoriDesktopShellController,
    KoyoriDesktopStatus,
)
from automation_studio.koyori_project_asset_index import (
    KoyoriProjectAssetEntry,
    KoyoriProjectAssetIndexStore,
    KoyoriProjectAssetLocator,
    KoyoriProjectStableIdentity,
    OWNERSHIP_EXTERNAL,
    OWNERSHIP_INTERNAL,
)
from automation_studio.koyori_project_context import (
    KoyoriProjectContextStore,
    ROLE_OBSERVATION_BLUEPRINT,
    ROLE_WINDOW_TARGET,
)
from automation_studio.koyori_project_manifest import create_koyori_project_manifest


ROOT = Path(__file__).resolve().parents[1]


def _desktop_status(*, connected: bool) -> KoyoriDesktopStatus:
    return KoyoriDesktopStatus(
        connected=connected,
        process_state="RUNNING" if connected else "OFFLINE",
        process_id=1234 if connected else 0,
        started_at_ms=1 if connected else 0,
        updated_at_ms=2 if connected else 0,
        learning_state="IDLE",
        learning_mode="",
        learning_session_id="",
        learning_target_hwnd=0,
        observation_state="ACTIVE" if connected else "OFFLINE",
        last_error="",
        status_age_ms=0,
    )


def _make_project(tmp_path: Path) -> tuple[Path, Path, str, int, str]:
    root = tmp_path / "project"
    manifest = create_koyori_project_manifest(
        root,
        display_name="OC9 Two Player Project",
        project_id_factory=lambda: "kproj_" + "9" * 32,
    )
    index = KoyoriProjectAssetIndexStore(manifest)
    index.create()

    observation_path = root / "Blueprints" / "scene_observation.blueprint_v2.json"
    observation_path.parent.mkdir(parents=True)
    observation_path.write_text('{"schema":"blueprint_v2"}\n', encoding="utf-8")
    observation = KoyoriProjectAssetEntry(
        asset_id="asset.observation.scene",
        asset_kind="saved_blueprint",
        ownership=OWNERSHIP_INTERNAL,
        stable_identity=KoyoriProjectStableIdentity(
            identity_type="saved_blueprint",
            identity={
                "blueprint_id": "observation.scene",
                "content_hash": "sha256:" + "1" * 64,
            },
        ),
        locator=KoyoriProjectAssetLocator(
            ownership=OWNERSHIP_INTERNAL,
            relative_path="Blueprints/scene_observation.blueprint_v2.json",
        ),
        fingerprint={},
        authority="saved_blueprint",
        display_name="场景观察",
        tags=("observation",),
    )

    profile_id = "window.target.oc9"
    profile_revision = 3
    profile_hash = "sha256:" + "2" * 64
    repo_path = tmp_path / "shared" / "window_profiles.json"
    repo_path.parent.mkdir(parents=True)
    repo_path.write_text("{}\n", encoding="utf-8")
    target = KoyoriProjectAssetEntry(
        asset_id="asset.window.oc9",
        asset_kind="product_window_target",
        ownership=OWNERSHIP_EXTERNAL,
        stable_identity=KoyoriProjectStableIdentity(
            identity_type="window_target_profile",
            identity={
                "profile_id": profile_id,
                "profile_revision": profile_revision,
                "content_hash": profile_hash,
            },
        ),
        locator=KoyoriProjectAssetLocator(
            ownership=OWNERSHIP_EXTERNAL,
            location_hint=str(repo_path.resolve()),
            repository_hint="window_target_profile_repository",
        ),
        fingerprint={
            "content_hash": profile_hash,
            "revision": profile_revision,
        },
        authority="window_target_profile_repository",
        display_name="当前游戏窗口",
        tags=("gameplay", "window_target"),
    )

    index.add_asset(observation, expected_revision=0)
    index.add_asset(target, expected_revision=1)
    context = KoyoriProjectContextStore(manifest)
    context.create()
    context.set_selection(
        ROLE_OBSERVATION_BLUEPRINT,
        observation.asset_id,
        expected_revision=0,
    )
    context.set_selection(
        ROLE_WINDOW_TARGET,
        target.asset_id,
        expected_revision=1,
    )
    return (
        manifest.manifest_path,
        observation_path,
        profile_id,
        profile_revision,
        profile_hash,
    )


def _available_skill_snapshot() -> dict[str, Any]:
    return {
        "entry_count": 2,
        "entries": [
            {
                "capability_id": "internal.capability.open_menu",
                "entry_key": "internal.capability.open_menu@r1",
                "display_name": "打开菜单",
                "description": "打开当前界面的菜单",
                "availability": "AVAILABLE",
                "integrity_ok": True,
            },
            {
                "capability_id": "internal.capability.revoked",
                "display_name": "旧技能",
                "availability": "REVOKED",
                "integrity_ok": True,
            },
        ],
    }


def test_oc9_default_resident_launch_stays_player2_off_and_explicit_setup_uses_project_observation(
    tmp_path: Path,
) -> None:
    controller = KoyoriDesktopShellController(
        project_root=tmp_path,
        state_dir=tmp_path / "state",
    )
    default_observation = (
        tmp_path / "examples" / "koyori_resident_virtual_desktop_context.blueprint_v2.json"
    )
    default_observation.parent.mkdir(parents=True)
    default_observation.write_text("{}\n", encoding="utf-8")
    selected_observation = tmp_path / "project_observation.blueprint_v2.json"
    selected_observation.write_text("{}\n", encoding="utf-8")

    ordinary = controller.resident_launch_command()
    explicit = controller.resident_launch_command(
        player2_live_input_enabled=True,
        observation_blueprint=selected_observation,
    )

    assert "--player2-live-input" not in ordinary
    assert "--player2-live-input" in explicit
    assert str(selected_observation.resolve()) in explicit
    assert str(default_observation.resolve()) in ordinary


def test_oc9_project_preview_reuses_project_window_and_library_without_exposing_internal_capability_ids(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manifest_path, observation_path, profile_id, revision, profile_hash = _make_project(
        tmp_path
    )
    controller = KoyoriDesktopShellController(
        project_root=tmp_path,
        state_dir=tmp_path / "state",
        koyori_project_manifest_path=manifest_path,
    )
    monkeypatch.setattr(controller, "status", lambda: _desktop_status(connected=True))
    monkeypatch.setattr(
        controller,
        "window_target_profiles",
        lambda: [
            {
                "profile_id": profile_id,
                "profile_revision": revision,
                "content_hash": profile_hash,
            }
        ],
    )
    monkeypatch.setattr(
        controller,
        "learned_skill_library_snapshot",
        lambda **_kwargs: _available_skill_snapshot(),
    )
    controller.state_dir.mkdir(parents=True, exist_ok=True)
    controller.status_path.write_text(
        json.dumps(
            {
                "resident_player2_live_input_session_permission": False,
                "resident_player2_action_handoff_materialized": True,
                "resident_player2_observation_yield_handoff_materialized": True,
            }
        ),
        encoding="utf-8",
    )

    preview = controller.player2_normal_product_setup_preview()

    assert preview["ready_to_prepare"] is True
    assert preview["project_name"] == "OC9 Two Player Project"
    assert preview["observation_name"] == "场景观察"
    assert preview["window_target_name"] == "当前游戏窗口"
    assert preview["available_skill_count"] == 1
    assert preview["available_skills"] == [
        {
            "display_name": "打开菜单",
            "description": "打开当前界面的菜单",
        }
    ]
    assert preview["human_takeover_priority"] is True
    assert preview["player1_activity_priority"] is True
    assert preview["fresh_observation_required"] is True
    assert preview["canonical_unique_runner_required"] is True
    serialized = json.dumps(preview, ensure_ascii=False)
    assert "internal.capability.open_menu" not in serialized
    assert "entry_key" not in serialized
    assert str(observation_path.resolve()) not in serialized


def test_oc9_project_preview_fails_closed_on_window_target_identity_drift(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manifest_path, _observation, profile_id, revision, profile_hash = _make_project(
        tmp_path
    )
    controller = KoyoriDesktopShellController(
        project_root=tmp_path,
        state_dir=tmp_path / "state",
        koyori_project_manifest_path=manifest_path,
    )
    monkeypatch.setattr(controller, "status", lambda: _desktop_status(connected=True))
    monkeypatch.setattr(
        controller,
        "window_target_profiles",
        lambda: [
            {
                "profile_id": profile_id,
                "profile_revision": revision + 1,
                "content_hash": profile_hash,
            }
        ],
    )
    monkeypatch.setattr(
        controller,
        "learned_skill_library_snapshot",
        lambda **_kwargs: _available_skill_snapshot(),
    )

    preview = controller.player2_normal_product_setup_preview()

    assert preview["ready_to_prepare"] is False
    assert preview["status"] == "BLOCKED"
    assert preview["window_target_profile_exact"] is False
    assert preview["automatic_fallback"] is False
    assert any("不再一致" in item for item in preview["blockers"])


def test_oc9_explicit_prepare_only_restarts_existing_resident_permission_and_rebinds_exact_project_target(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    observation_path = tmp_path / "scene.blueprint_v2.json"
    observation_path.write_text("{}\n", encoding="utf-8")
    controller = KoyoriDesktopShellController(
        project_root=tmp_path,
        state_dir=tmp_path / "state",
    )
    controller.state_dir.mkdir(parents=True, exist_ok=True)
    controller.status_path.write_text(
        json.dumps(
            {
                "resident_player2_live_input_session_permission": True,
                "resident_player2_action_handoff_materialized": True,
                "resident_player2_observation_yield_handoff_materialized": True,
            }
        ),
        encoding="utf-8",
    )
    exact = {
        "project_id": "kproj_" + "9" * 32,
        "project_display_name": "OC9 Project",
        "context_revision": 2,
        "observation_path": str(observation_path.resolve()),
        "observation_display_name": "Scene Observation",
        "window_target_display_name": "Game Window",
        "window_target_profile_id": "window.target.oc9",
        "window_target_profile_revision": 4,
        "window_target_profile_content_hash": "sha256:" + "4" * 64,
    }
    monkeypatch.setattr(controller, "_player2_project_setup_inputs", lambda: dict(exact))
    monkeypatch.setattr(controller, "status", lambda: _desktop_status(connected=True))

    calls: dict[str, Any] = {}
    monkeypatch.setattr(
        controller,
        "stop_resident",
        lambda **kwargs: calls.setdefault("stop", dict(kwargs)) or _desktop_status(connected=False),
    )

    def fake_ensure(**kwargs: Any) -> KoyoriDesktopStatus:
        calls["ensure"] = dict(kwargs)
        return _desktop_status(connected=True)

    monkeypatch.setattr(controller, "ensure_resident_running", fake_ensure)
    monkeypatch.setattr(
        controller,
        "window_target_profiles",
        lambda: [
            {
                "profile_id": exact["window_target_profile_id"],
                "profile_revision": exact["window_target_profile_revision"],
                "content_hash": exact["window_target_profile_content_hash"],
            }
        ],
    )

    def fake_bind(profile_id: str) -> dict[str, Any]:
        calls["bind"] = profile_id
        return {
            "status": "BOUND_RESOLVED",
            "active_profile_id": profile_id,
            "active_profile": {
                "profile_revision": exact["window_target_profile_revision"],
                "content_hash": exact["window_target_profile_content_hash"],
            },
        }

    monkeypatch.setattr(controller, "bind_window_target_profile", fake_bind)
    monkeypatch.setattr(
        controller,
        "learned_skill_library_snapshot",
        lambda **_kwargs: _available_skill_snapshot(),
    )

    result = controller.restart_resident_for_player2(timeout_s=1.0)

    assert result["status"] == "PLAYER2_READY"
    assert calls["ensure"]["player2_live_input_enabled"] is True
    assert (
        Path(calls["ensure"]["observation_blueprint"]).resolve()
        == observation_path.resolve()
    )
    assert calls["bind"] == exact["window_target_profile_id"]
    assert result["permission_persists_across_restart"] is False
    assert result["human_takeover_priority"] is True
    assert result["direct_input_authority"] is False
    assert result["second_runner"] is False
    assert result["second_capture_producer"] is False


def test_oc9_failed_post_start_validation_stops_the_opted_in_process_session(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    observation_path = tmp_path / "scene.blueprint_v2.json"
    observation_path.write_text("{}\n", encoding="utf-8")
    controller = KoyoriDesktopShellController(
        project_root=tmp_path,
        state_dir=tmp_path / "state",
    )
    exact = {
        "project_id": "kproj_" + "9" * 32,
        "project_display_name": "OC9 Project",
        "context_revision": 2,
        "observation_path": str(observation_path.resolve()),
        "observation_display_name": "Scene Observation",
        "window_target_display_name": "Game Window",
        "window_target_profile_id": "window.target.oc9",
        "window_target_profile_revision": 4,
        "window_target_profile_content_hash": "sha256:" + "4" * 64,
    }
    monkeypatch.setattr(
        controller,
        "_player2_project_setup_inputs",
        lambda: dict(exact),
    )
    status_calls = {"count": 0}

    def fake_status() -> KoyoriDesktopStatus:
        status_calls["count"] += 1
        return _desktop_status(connected=status_calls["count"] > 1)

    monkeypatch.setattr(controller, "status", fake_status)
    monkeypatch.setattr(
        controller,
        "ensure_resident_running",
        lambda **_kwargs: _desktop_status(connected=True),
    )
    monkeypatch.setattr(
        controller,
        "window_target_profiles",
        lambda: [
            {
                "profile_id": exact["window_target_profile_id"],
                "profile_revision": exact["window_target_profile_revision"] + 1,
                "content_hash": exact["window_target_profile_content_hash"],
            }
        ],
    )
    stopped: list[str] = []
    monkeypatch.setattr(
        controller,
        "stop_resident",
        lambda **kwargs: stopped.append(str(kwargs.get("reason", "")))
        or _desktop_status(connected=False),
    )

    with pytest.raises(
        RuntimeError,
        match="KOYORI_PLAYER2_PROJECT_WINDOW_TARGET_PROFILE_DRIFTED",
    ):
        controller.restart_resident_for_player2(timeout_s=1.0)

    assert stopped == ["desktop_shell_player2_prepare_failed_cleanup"]


def test_oc9_shell_presents_one_explicit_project_player2_action_without_internal_ids() -> None:
    source = (
        ROOT / "automation_studio" / "koyori_desktop_shell.py"
    ).read_text(encoding="utf-8")
    region = source.split(
        "        def prepare_player2_from_project(self) -> None:", 1
    )[1].split("        def open_practice_control_center", 1)[0]

    assert 'QPushButton("第二玩家 · 自动准备"' in source
    assert "restart_resident_for_player2()" in region
    assert "只为这一轮 Resident 进程显式开启第二玩家真实输入许可" in region
    assert "你的键盘和鼠标始终拥有优先权" in region
    assert "capability_id" not in region
    assert "--player2-live-input" not in region
    assert "RuntimePlan" not in region
    assert "runner.py" not in region


def test_oc9_keeps_sealed_player2_body_as_two_scene_family_authority() -> None:
    controller = (
        ROOT / "automation_studio" / "koyori_desktop_shell_controller.py"
    ).read_text(encoding="utf-8")

    assert "ResidentPlayer2LiveExecutionMaterializer" not in controller
    assert "InputOwnership" not in controller
    assert "runtime_plan.runner" not in controller


def test_oc9_living_checklist_has_one_active_or_one_sealed_state_after_oc8() -> None:
    checklist = (
        ROOT / "TEMP_KOYORI_ORGAN_MATURITY_COMPLETION_CHECKLIST.md"
    ).read_text(encoding="utf-8")
    active, ledger = checklist.split("# Completed Ledger", 1)

    assert "## OC8 — LWX / MT5 Read Facet Consolidation" not in active
    assert ledger.count("OC8 LWX / MT5 Read Facet Consolidation — SEALED") == 1

    active_count = active.count("## OC9 — Player-2 Normal Product Reachability")
    sealed_count = ledger.count("OC9 Player-2 Normal Product Reachability — SEALED")
    assert (active_count, sealed_count) in {(1, 0), (0, 1)}
