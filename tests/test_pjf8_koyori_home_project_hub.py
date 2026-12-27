from __future__ import annotations

import ast
import json
from pathlib import Path
import shutil

import pytest

from automation_studio.koyori_desktop_shell_controller import (
    KoyoriDesktopShellController,
)
from automation_studio.koyori_project_context import (
    KOYORI_PROJECT_CONTEXT_FILENAME,
)
from automation_studio.koyori_project_home import (
    KOYORI_PROJECT_HOME_FILENAME,
    KoyoriProjectHomeError,
    KoyoriProjectHomeStore,
    RECENT_AVAILABLE,
    RECENT_MISSING,
    project_home_authority_facts,
)
from automation_studio.koyori_project_manifest import (
    KOYORI_PROJECT_MANIFEST_FILENAME,
)


def _store(tmp_path: Path, *, now: int = 1000) -> KoyoriProjectHomeStore:
    ticks = iter(range(now, now + 100))
    return KoyoriProjectHomeStore(
        tmp_path / "state",
        now_ms=lambda: next(ticks),
    )


def test_pjf8_new_project_composes_existing_manifest_index_and_context(
    tmp_path: Path,
) -> None:
    store = _store(tmp_path)
    root = tmp_path / "projects" / "dnf"

    project = store.create_project(root, display_name="DNF Project")

    assert project.display_name == "DNF Project"
    assert project.asset_count == 0
    assert project.relationship_count == 0
    assert project.context_selection_count == 0
    assert (root / KOYORI_PROJECT_MANIFEST_FILENAME).is_file()
    assert (root / "project_asset_index.json").is_file()
    assert (root / KOYORI_PROJECT_CONTEXT_FILENAME).is_file()

    state = store.load()
    assert state.active_project_id == project.project_id
    assert len(state.entries) == 1
    assert state.entries[0].manifest_path == (
        root / KOYORI_PROJECT_MANIFEST_FILENAME
    ).resolve().as_posix()
    assert (store.state_dir / KOYORI_PROJECT_HOME_FILENAME).is_file()


def test_pjf8_new_project_rejects_nonempty_directory_without_touching_user_files(
    tmp_path: Path,
) -> None:
    store = _store(tmp_path)
    root = tmp_path / "nonempty"
    root.mkdir()
    sentinel = root / "keep.txt"
    sentinel.write_text("keep me", encoding="utf-8")

    with pytest.raises(
        KoyoriProjectHomeError,
        match="NEW_ROOT_NOT_EMPTY",
    ):
        store.create_project(root, display_name="Must Fail")

    assert sentinel.read_text(encoding="utf-8") == "keep me"
    assert not (root / KOYORI_PROJECT_MANIFEST_FILENAME).exists()


def test_pjf8_open_project_only_updates_home_state_not_project_truth(
    tmp_path: Path,
) -> None:
    creator = _store(tmp_path / "creator")
    root = tmp_path / "project"
    created = creator.create_project(root, display_name="Portable")

    project_files = [
        root / KOYORI_PROJECT_MANIFEST_FILENAME,
        root / "project_asset_index.json",
        root / KOYORI_PROJECT_CONTEXT_FILENAME,
    ]
    before = {path.name: path.read_bytes() for path in project_files}

    other = _store(tmp_path / "other", now=5000)
    opened = other.open_project(created.manifest_path)

    assert opened.project_id == created.project_id
    assert {path.name: path.read_bytes() for path in project_files} == before
    assert other.load().active_project_id == created.project_id


def test_pjf8_moved_project_is_reopened_once_and_recent_entry_is_relinked_by_project_id(
    tmp_path: Path,
) -> None:
    store = _store(tmp_path)
    original = tmp_path / "original"
    project = store.create_project(original, display_name="Move Me")

    moved = tmp_path / "moved" / "MoveMe"
    moved.parent.mkdir(parents=True)
    shutil.move(str(original), moved)

    recents = store.recent_projects()
    assert len(recents) == 1
    assert recents[0].status == RECENT_MISSING

    with pytest.raises(
        KoyoriProjectHomeError,
        match="ACTIVE_PROJECT_UNAVAILABLE",
    ):
        store.continue_project()

    reopened = store.register_existing_project(moved)
    assert reopened.project_id == project.project_id
    state = store.load()
    assert len(state.entries) == 1
    assert state.entries[0].manifest_path == (
        moved / KOYORI_PROJECT_MANIFEST_FILENAME
    ).resolve().as_posix()
    assert store.recent_projects()[0].status == RECENT_AVAILABLE
    assert store.continue_project().project_root == moved.resolve().as_posix()


def test_pjf8_continue_never_substitutes_another_recent_project(
    tmp_path: Path,
) -> None:
    store = _store(tmp_path)
    first = store.create_project(
        tmp_path / "first",
        display_name="First",
    )
    second = store.create_project(
        tmp_path / "second",
        display_name="Second",
    )
    assert store.load().active_project_id == second.project_id

    shutil.rmtree(Path(second.project_root))

    with pytest.raises(
        KoyoriProjectHomeError,
        match="ACTIVE_PROJECT_UNAVAILABLE",
    ):
        store.continue_project()

    # A healthy older recent exists, but Home must not silently substitute it.
    available = {
        row.entry.project_id: row.status
        for row in store.recent_projects()
    }
    assert available[first.project_id] == RECENT_AVAILABLE
    assert available[second.project_id] == RECENT_MISSING
    assert store.load().active_project_id == second.project_id


def test_pjf8_home_state_exact_schema_fails_closed(tmp_path: Path) -> None:
    store = _store(tmp_path)
    project = store.create_project(
        tmp_path / "project",
        display_name="Schema",
    )
    payload = store.load().to_dict()
    payload["hidden_runner"] = True
    store.path.write_text(
        json.dumps(payload),
        encoding="utf-8",
    )

    with pytest.raises(
        KoyoriProjectHomeError,
        match="STATE_ADDITIONAL_FIELD:hidden_runner",
    ):
        store.load()

    assert project.project_id


def test_pjf8_controller_activates_project_context_without_runtime_mutation(
    tmp_path: Path,
) -> None:
    store = _store(tmp_path / "home")
    project = store.create_project(
        tmp_path / "project",
        display_name="Controller Context",
    )
    controller = KoyoriDesktopShellController(
        project_root=tmp_path,
        state_dir=tmp_path / "resident_state",
    )

    result = controller.activate_koyori_project(project.manifest_path)

    assert result["project_id"] == project.project_id
    assert result["display_name"] == "Controller Context"
    assert result["runtime_mutated"] is False
    assert result["window_target_mutated"] is False
    assert result["project_asset_mutated"] is False
    assert controller.koyori_project_manifest_path == Path(
        project.manifest_path
    ).resolve()
    assert controller.diagnostics()["koyori_project_context_loaded"] is True

    controller.clear_koyori_project()
    assert controller.koyori_project_manifest_path is None


def test_pjf8_real_start_shell_is_home_first_and_direct_tools_are_advanced() -> None:
    root = Path(__file__).resolve().parents[1]
    source = (
        root / "automation_studio" / "koyori_desktop_shell.py"
    ).read_text(encoding="utf-8")
    normal_start = (root / "start_koyori.bat").read_text(encoding="utf-8")
    admin_start = (root / "start_koyori_as_admin.bat").read_text(
        encoding="utf-8"
    )

    assert 'subtitle = QLabel("コヨリ 主页 · 项目中心", central)' in source
    assert '"项目主页"' in source
    assert '"继续上次项目"' in source
    assert '"打开最近项目"' in source
    assert '"新建项目…"' in source
    assert '"打开项目…"' in source
    assert '"导入现有项目…"' in source
    assert '"训练与模型"' in source
    assert '"实机试跑与动作教学"' in source
    assert '"Advanced / Developer Tools · 直接工作台与 Resident 控制"' in source
    assert "project_home.continue_project()" in source
    assert "controller.activate_koyori_project" in source
    assert source.index('"项目主页"') < source.index(
        '"Advanced / Developer Tools · 直接工作台与 Resident 控制"'
    )

    # Existing start entrypoints are retained; they now land on Home instead of
    # being deleted/replaced with a second launcher.
    assert "-m automation_studio.koyori_desktop_shell" in normal_start
    assert "automation_studio.koyori_desktop_shell" in admin_start


def test_pjf8_home_authority_surface_has_no_execution_or_domain_truth() -> None:
    assert project_home_authority_facts() == {
        "data_only": True,
        "recent_project_location_hint_authority": True,
        "new_project_composition_authority": True,
        "project_manifest_semantic_authority": False,
        "asset_index_semantic_authority": False,
        "project_context_semantic_authority": False,
        "asset_payload_mutation_authority": False,
        "runner_authority": False,
        "runtime_plan_authority": False,
        "capture_authority": False,
        "input_authority": False,
        "input_ownership_authority": False,
        "model_approval_authority": False,
        "learned_capability_promotion_authority": False,
        "automatic_backend_selection": False,
        "silent_fallback": False,
    }

    source_path = (
        Path(__file__).resolve().parents[1]
        / "automation_studio"
        / "koyori_project_home.py"
    )
    tree = ast.parse(source_path.read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)

    assert {
        name for name in imported if name.startswith("automation_studio.")
    } == {
        "automation_studio.koyori_project_asset_index",
        "automation_studio.koyori_project_context",
        "automation_studio.koyori_project_manifest",
    }

    source = source_path.read_text(encoding="utf-8")
    for forbidden in (
        "RuntimePlanRunner(",
        "InputService(",
        "CaptureService(",
        "ReviewedLearnedCapabilityAdmissionService(",
        "submit_saved_blueprint(",
    ):
        assert forbidden not in source
