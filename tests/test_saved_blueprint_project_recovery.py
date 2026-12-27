"""Saved asset recovery and compile-only acceptance, never live execution."""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path
import shutil

import pytest

from automation_studio import blueprint_runtime_product
from automation_studio.blueprint_v2.serializer import load_blueprint_v2, save_blueprint_v2
from automation_studio.koyori_project_asset_adoption import adopt_gameplay_blueprint
from automation_studio.koyori_project_context import ROLE_GAMEPLAY_BLUEPRINT, load_project_context_store
from automation_studio.koyori_project_home import KoyoriProjectHomeStore
from automation_studio.koyori_project_recovery import (
    KoyoriProjectRecoveryError, commit_project_asset_relink,
    preview_project_asset_relink, recover_recent_project_location,
)
from automation_studio.koyori_project_workbench_context import load_koyori_project_workbench_context
from automation_studio.project_editing_identity import materialize_project_editing_identity, project_uid


@pytest.fixture(params=(
    "layer6q_rendered_pixel_arena.blueprint_v2.json",
    "canonical_keyboard_menu_preissue_preemption.blueprint_v2.json",
), ids=("visual-encounter", "keyboard-menu"))
def saved_project(request, tmp_path, monkeypatch):
    source = Path(__file__).resolve().parents[1] / "examples" / request.param
    before_hash = sha256(source.read_bytes()).hexdigest()
    home = KoyoriProjectHomeStore(tmp_path / "home")
    project = home.create_project(tmp_path / "project", display_name=source.stem)
    blueprint = load_blueprint_v2(source)
    identity = materialize_project_editing_identity(blueprint)
    saved = tmp_path / "external" / "gameplay.blueprint_v2.json"
    save_blueprint_v2(blueprint, saved)
    adoption = adopt_gameplay_blueprint(project.manifest_path, saved)
    monkeypatch.setattr(blueprint_runtime_product, "run_minimal_runtime_plan", lambda *args, **kwargs: pytest.fail("Compile only"))
    yield home, project, saved, adoption, identity.project_uid
    assert sha256(source.read_bytes()).hexdigest() == before_hash


def test_saved_blueprint_relink_and_project_relocation_use_same_formal_asset(saved_project, tmp_path):
    home, project, saved, adoption, uid = saved_project
    store = load_project_context_store(project.manifest_path)
    before_context = store.load().to_dict()
    before_asset = next(asset for asset in store.asset_index_store.load().index.assets if asset.asset_id == adoption.asset_id)
    before_hash = sha256(saved.read_bytes()).hexdigest()
    moved = tmp_path / "new-external" / saved.name
    moved.parent.mkdir()
    shutil.move(str(saved), moved)
    missing = load_koyori_project_workbench_context(project.manifest_path)
    assert missing.role(ROLE_GAMEPLAY_BLUEPRINT).status == "MISSING"
    preview = preview_project_asset_relink(project.manifest_path, ROLE_GAMEPLAY_BLUEPRINT, moved)
    committed = commit_project_asset_relink(project.manifest_path, ROLE_GAMEPLAY_BLUEPRINT, moved, confirmed_preview=preview)
    assert committed.asset_id == adoption.asset_id
    assert committed.exact_identity_verified
    relocated = tmp_path / "relocated-project"
    shutil.move(project.project_root, relocated)
    reopened = recover_recent_project_location(home, project.project_id, relocated)
    assert len(home.recent_projects()) == 1
    assert home.continue_project().project_id == project.project_id
    fresh_store = load_project_context_store(reopened.manifest_path)
    assert fresh_store.load().to_dict() == before_context
    asset = next(asset for asset in fresh_store.asset_index_store.load().index.assets if asset.asset_id == adoption.asset_id)
    assert asset.stable_identity.to_dict() == before_asset.stable_identity.to_dict()
    assert dict(asset.fingerprint) == dict(before_asset.fingerprint)
    snapshot = load_koyori_project_workbench_context(reopened.manifest_path)
    resolved = snapshot.optional_resolved_path(ROLE_GAMEPLAY_BLUEPRINT)
    assert resolved == moved.resolve()
    assert sha256(resolved.read_bytes()).hexdigest() == before_hash
    assert project_uid(load_blueprint_v2(resolved)) == uid
    compiled = blueprint_runtime_product.compile_saved_blueprint_product(resolved)
    assert compiled.plan.nodes and compiled.plan.edges
    assert compiled.plan.meta["runtime_plan_handbuilt"] is False


def test_changed_blueprint_after_confirmation_is_not_silently_readopted(saved_project, tmp_path):
    _home, project, saved, _adoption, _uid = saved_project
    store = load_project_context_store(project.manifest_path)
    moved = tmp_path / "moved.blueprint_v2.json"
    shutil.move(str(saved), moved)
    preview = preview_project_asset_relink(project.manifest_path, ROLE_GAMEPLAY_BLUEPRINT, moved)
    before_index = store.asset_index_store.load().index.to_dict()
    blueprint = load_blueprint_v2(moved)
    blueprint.name += " edited after confirmation"
    save_blueprint_v2(blueprint, moved)
    with pytest.raises(KoyoriProjectRecoveryError, match="CANDIDATE_NOT_VERIFIED"):
        commit_project_asset_relink(project.manifest_path, ROLE_GAMEPLAY_BLUEPRINT, moved, confirmed_preview=preview)
    assert store.asset_index_store.load().index.to_dict() == before_index
    assert load_koyori_project_workbench_context(project.manifest_path).role(ROLE_GAMEPLAY_BLUEPRINT).status == "MISSING"
