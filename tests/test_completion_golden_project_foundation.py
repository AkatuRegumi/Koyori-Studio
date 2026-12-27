"""Compile-only Project acceptance assets; never a live Gameplay qualification."""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path
import shutil

import pytest

from automation_studio import blueprint_runtime_product
from automation_studio.blueprint_v2.serializer import load_blueprint_v2, save_blueprint_v2
from automation_studio.gameplay_trial_workbench import project_gameplay_workbench_defaults
from automation_studio.koyori_project_asset_adoption import adopt_gameplay_blueprint
from automation_studio.koyori_project_context import KoyoriProjectContextError, ROLE_GAMEPLAY_BLUEPRINT, ROLE_WINDOW_TARGET
from automation_studio.koyori_project_home import KoyoriProjectHomeStore
from automation_studio.koyori_project_manifest import KOYORI_PROJECT_MANIFEST_FILENAME
from automation_studio.koyori_project_workbench_context import load_koyori_project_workbench_context
from automation_studio.project_editing_identity import materialize_project_editing_identity, project_uid


ROOT = Path(__file__).resolve().parents[1]
GOLDEN_SOURCES = (
    "layer6q_rendered_pixel_arena.blueprint_v2.json",
    "canonical_keyboard_menu_preissue_preemption.blueprint_v2.json",
)


@pytest.fixture(params=GOLDEN_SOURCES, ids=("visual-encounter", "keyboard-menu-preemption"))
def golden_project(request, tmp_path: Path, monkeypatch):
    source = ROOT / "examples" / request.param
    source_hash = sha256(source.read_bytes()).hexdigest()
    home = KoyoriProjectHomeStore(tmp_path / "home")
    project = home.create_project(tmp_path / "project", display_name=source.stem)
    blueprint = load_blueprint_v2(source)
    identity = materialize_project_editing_identity(blueprint)
    saved = Path(project.project_root) / "Blueprints" / "gameplay.blueprint_v2.json"
    save_blueprint_v2(blueprint, saved)
    adoption = adopt_gameplay_blueprint(project.manifest_path, saved)

    def no_execution(*args, **kwargs):
        pytest.fail("Golden foundation may compile Saved Blueprint, never execute Runner")

    monkeypatch.setattr(blueprint_runtime_product, "run_minimal_runtime_plan", no_execution)
    yield project, saved, identity.project_uid, adoption
    assert sha256(source.read_bytes()).hexdigest() == source_hash


def test_golden_saved_project_is_resolved_and_uses_standard_compiler(golden_project) -> None:
    project, saved, uid, adoption = golden_project
    snapshot = load_koyori_project_workbench_context(project.manifest_path)
    role = snapshot.role(ROLE_GAMEPLAY_BLUEPRINT)
    assert role.configured and role.status == "RESOLVED"
    assert role.asset_id == adoption.asset_id
    assert snapshot.optional_resolved_path(ROLE_GAMEPLAY_BLUEPRINT) == saved.resolve()
    assert role.stable_identity["project_uid"] == uid
    compiled = blueprint_runtime_product.compile_saved_blueprint_product(saved)
    assert compiled.plan.nodes and compiled.plan.edges
    assert compiled.plan.entry_node == compiled.project.entry_node
    assert project_uid(compiled.project) == uid
    assert compiled.plan.meta["runtime_plan_handbuilt"] is False
    assert compiled.plan.meta["product_path"] == "saved_blueprint_v2_to_runtime_plan_to_unique_runner"
    assert snapshot.role(ROLE_WINDOW_TARGET).configured is False


def test_golden_project_move_and_reopen_preserve_identity_and_selection(golden_project, tmp_path: Path) -> None:
    project, saved, uid, adoption = golden_project
    before = load_koyori_project_workbench_context(project.manifest_path)
    moved = tmp_path / "moved-project"
    shutil.move(project.project_root, moved)
    manifest = moved / KOYORI_PROJECT_MANIFEST_FILENAME
    reopened = KoyoriProjectHomeStore(tmp_path / "new-home").open_project(manifest)
    after = load_koyori_project_workbench_context(manifest)
    assert reopened.project_id == project.project_id == after.project_id
    assert after.context_revision == before.context_revision
    assert after.role(ROLE_GAMEPLAY_BLUEPRINT).asset_id == adoption.asset_id
    resolved = after.optional_resolved_path(ROLE_GAMEPLAY_BLUEPRINT)
    assert resolved == moved / "Blueprints" / saved.name
    assert project_uid(load_blueprint_v2(resolved)) == uid
    compiled = blueprint_runtime_product.compile_saved_blueprint_product(resolved)
    assert compiled.plan.meta["source_blueprint_path"] == str(resolved)
    assert Path(project_gameplay_workbench_defaults(manifest)["gameplay_blueprint_path"]) == resolved


def test_golden_missing_selected_blueprint_never_substitutes_another_asset(golden_project) -> None:
    project, saved, _, adoption = golden_project
    other = saved.with_name("unselected.blueprint_v2.json")
    shutil.copy2(saved, other)
    saved.unlink()
    snapshot = load_koyori_project_workbench_context(project.manifest_path)
    selected = snapshot.role(ROLE_GAMEPLAY_BLUEPRINT)
    assert selected.configured and selected.asset_id == adoption.asset_id
    assert selected.status == "MISSING"
    # The diagnostic locator may still show the missing original path. It is
    # not an admitted usable path and must never become the unselected copy.
    assert Path(selected.resolved_path) == saved.resolve()
    with pytest.raises(KoyoriProjectContextError, match="SELECTION_UNRESOLVED"):
        snapshot.optional_resolved_path(ROLE_GAMEPLAY_BLUEPRINT)
    defaults = project_gameplay_workbench_defaults(project.manifest_path)
    assert defaults["gameplay_blueprint_configured"] is True
    assert defaults["gameplay_blueprint_path"] == ""
