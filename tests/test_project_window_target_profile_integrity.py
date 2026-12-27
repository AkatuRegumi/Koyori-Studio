from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import shutil
from types import SimpleNamespace

import pytest

from automation_studio.gameplay_trial_workbench import project_gameplay_workbench_defaults
from automation_studio.koyori_project_asset_adoption import (
    KoyoriProjectAssetAdoptionError,
    adopt_window_target_profile,
)
from automation_studio.koyori_project_asset_resolution import KoyoriProjectAssetResolver
from automation_studio.koyori_project_asset_index import KoyoriProjectAssetLocator, OWNERSHIP_INTERNAL
from automation_studio.koyori_project_context import ROLE_WINDOW_TARGET, load_project_context_store
from automation_studio.koyori_project_home import KoyoriProjectHomeStore
from automation_studio.koyori_project_recovery import (
    KoyoriProjectRecoveryError,
    commit_project_asset_relink,
    diagnose_project_role,
    preview_project_asset_relink,
)
from automation_studio.koyori_project_workbench_context import load_koyori_project_workbench_context
from automation_studio.product_window_target_binding import ProductWindowTargetAuthority, WindowTargetProfile
from automation_studio.window_target_profile_repository import WindowTargetProfileRepository


@pytest.fixture(params=("visual_target", "menu_alert"))
def target(request, tmp_path):
    home = KoyoriProjectHomeStore(tmp_path / "home")
    project = home.create_project(tmp_path / "project", display_name=request.param)
    repository = WindowTargetProfileRepository(tmp_path / "shared" / "profiles.json")
    authority = ProductWindowTargetAuthority(
        repository=repository,
        window_service=SimpleNamespace(list_windows=lambda: pytest.fail("No real window enumeration")),
    )
    profile = authority.register_profile(WindowTargetProfile(
        profile_id=f"window:{request.param}", display_name=request.param,
        title_mode="exact", title_value=f"Target {request.param}",
    ))
    adopt_window_target_profile(project.manifest_path, profile.to_dict(), repository_path=repository.path)
    store = load_project_context_store(project.manifest_path)
    return SimpleNamespace(project=project, repository=repository, profile=profile, store=store, authority=authority)


def _write_profiles(repository, profiles):
    state = repository.load()
    repository.compare_and_swap(
        {"revision": state["revision"] + 1, "profiles": profiles}, expected_revision=state["revision"],
    )


def _role(target):
    return load_koyori_project_workbench_context(target.project.manifest_path, roles=(ROLE_WINDOW_TARGET,)).role(ROLE_WINDOW_TARGET)


def test_normal_profile_is_verified_without_creating_runtime_authority(target):
    before = (target.store.path.read_bytes(), target.store.asset_index_store.path.read_bytes(), target.repository.path.read_bytes())
    role = _role(target)
    assert role.status == "RESOLVED" and role.exact_identity_verified
    assert role.stable_identity["profile_id"] == target.profile.profile_id
    assert diagnose_project_role(target.project.manifest_path, ROLE_WINDOW_TARGET).healthy
    # The generic locator resolver remains domain-agnostic.
    generic = KoyoriProjectAssetResolver(target.store.asset_index_store).resolve_asset(role.asset_id)
    assert generic.status == "RESOLVED" and not generic.exact_identity_verified
    snapshot = target.authority.snapshot().to_dict()
    assert snapshot["status"] == "UNBOUND" and snapshot["runtime_lease"] == {}
    assert not snapshot["input_authority"] and not snapshot["capture_authority"]
    assert before == (target.store.path.read_bytes(), target.store.asset_index_store.path.read_bytes(), target.repository.path.read_bytes())


@pytest.mark.parametrize("change,expected", (
    ("deleted", "MISSING"), ("other-profile", "MISSING"), ("revision", "DRIFTED"),
    ("content", "DRIFTED"), ("duplicate", "AMBIGUOUS"), ("volatile", "AMBIGUOUS"),
    ("malformed", "AMBIGUOUS"), ("repository-missing", "MISSING"),
))
def test_profile_integrity_drives_workbench_and_recovery_status(target, change, expected):
    profile = target.profile.to_dict()
    if change == "deleted":
        _write_profiles(target.repository, [])
    elif change == "other-profile":
        other = WindowTargetProfile.from_dict({**profile, "profile_id": "other", "content_hash": ""})
        _write_profiles(target.repository, [other.to_dict()])
    elif change == "revision":
        _write_profiles(target.repository, [target.profile.with_revision(2).to_dict()])
    elif change == "content":
        changed = WindowTargetProfile.from_dict(replace(target.profile, title_value="Changed target", content_hash="").to_dict())
        _write_profiles(target.repository, [changed.to_dict()])
    elif change == "duplicate":
        _write_profiles(target.repository, [profile, profile])
    elif change == "volatile":
        _write_profiles(target.repository, [{**profile, "hwnd": 123}])
    elif change == "malformed":
        target.repository.path.write_text("not json", encoding="utf-8")
    else:
        target.repository.path.unlink()
    before = (target.store.path.read_bytes(), target.store.asset_index_store.path.read_bytes())
    role = _role(target)
    assert role.status == expected and not role.exact_identity_verified
    diagnosis = diagnose_project_role(target.project.manifest_path, ROLE_WINDOW_TARGET)
    assert diagnosis.status == expected and not diagnosis.healthy
    defaults = project_gameplay_workbench_defaults(target.project.manifest_path)
    assert defaults["window_target_status"] == expected
    assert defaults["window_target_resolved_path"] == ""
    assert before == (target.store.path.read_bytes(), target.store.asset_index_store.path.read_bytes())


def test_unrelated_profile_update_does_not_invalidate_selected_profile(target):
    other = WindowTargetProfile.from_dict({
        **target.profile.to_dict(), "profile_id": "other", "content_hash": "",
    })
    _write_profiles(target.repository, [target.profile.to_dict(), other.to_dict()])
    assert _role(target).exact_identity_verified


@pytest.mark.parametrize("change", ("absent", "revision", "different-content"))
def test_adoption_rejects_profile_not_matching_durable_repository_without_writes(target, change):
    supplied = target.profile.to_dict()
    if change == "absent":
        supplied = WindowTargetProfile.from_dict({**supplied, "profile_id": "absent", "content_hash": ""}).to_dict()
    elif change == "revision":
        supplied = target.profile.with_revision(2).to_dict()
    else:
        supplied = WindowTargetProfile.from_dict(replace(target.profile, title_value="Wrong", content_hash="").to_dict()).to_dict()
    before = (target.store.path.read_bytes(), target.store.asset_index_store.path.read_bytes(), target.repository.path.read_bytes())
    with pytest.raises(KoyoriProjectAssetAdoptionError):
        adopt_window_target_profile(target.project.manifest_path, supplied, repository_path=target.repository.path, replace_selection=True)
    assert before == (target.store.path.read_bytes(), target.store.asset_index_store.path.read_bytes(), target.repository.path.read_bytes())


def test_explicit_relink_reuses_exact_profile_and_never_binds_window(target, tmp_path):
    destination = tmp_path / "moved" / "profiles.json"
    destination.parent.mkdir()
    shutil.move(str(target.repository.path), destination)
    assert _role(target).status == "MISSING"
    preview = preview_project_asset_relink(target.project.manifest_path, ROLE_WINDOW_TARGET, destination)
    assert preview.can_commit
    commit_project_asset_relink(target.project.manifest_path, ROLE_WINDOW_TARGET, destination, confirmed_preview=preview)
    assert _role(target).exact_identity_verified
    assert target.authority.snapshot().status == "UNBOUND"


def test_relink_rejects_profile_changed_after_confirmation_without_index_write(target, tmp_path):
    destination = tmp_path / "moved" / "profiles.json"
    destination.parent.mkdir()
    shutil.move(str(target.repository.path), destination)
    preview = preview_project_asset_relink(target.project.manifest_path, ROLE_WINDOW_TARGET, destination)
    assert preview.can_commit
    _write_profiles(WindowTargetProfileRepository(destination), [target.profile.with_revision(2).to_dict()])
    before = (target.store.path.read_bytes(), target.store.asset_index_store.path.read_bytes())
    with pytest.raises(KoyoriProjectRecoveryError, match="CANDIDATE_NOT_VERIFIED"):
        commit_project_asset_relink(target.project.manifest_path, ROLE_WINDOW_TARGET, destination, confirmed_preview=preview)
    assert before == (target.store.path.read_bytes(), target.store.asset_index_store.path.read_bytes())
    assert _role(target).status == "MISSING"


@pytest.mark.parametrize("change,expected", (
    ("incomplete", "AMBIGUOUS"), ("boolean-revision", "AMBIGUOUS"),
    ("empty-hash", "AMBIGUOUS"), ("boolean-fingerprint", "DRIFTED"),
))
def test_malformed_index_identity_cannot_claim_exact_profile_match(target, change, expected):
    index = target.store.asset_index_store.load().index
    selected_id = target.store.load().selections[ROLE_WINDOW_TARGET]
    selected = next(asset for asset in index.assets if asset.asset_id == selected_id)
    identity = dict(selected.stable_identity.identity)
    fingerprint = dict(selected.fingerprint)
    if change == "incomplete":
        identity.pop("profile_revision")
    elif change == "boolean-revision":
        identity["profile_revision"] = True
    elif change == "empty-hash":
        identity["content_hash"] = ""
    else:
        fingerprint["revision"] = True
    altered = replace(selected, stable_identity=replace(selected.stable_identity, identity=identity), fingerprint=fingerprint)
    target.store.asset_index_store.compare_and_swap_write(
        replace(index, index_revision=index.index_revision + 1,
                assets=tuple(altered if asset.asset_id == selected_id else asset for asset in index.assets)),
        expected_revision=index.index_revision,
    )
    before = (target.store.path.read_bytes(), target.store.asset_index_store.path.read_bytes())
    role = _role(target)
    assert role.status == expected and not role.exact_identity_verified
    assert not diagnose_project_role(target.project.manifest_path, ROLE_WINDOW_TARGET).healthy
    assert before == (target.store.path.read_bytes(), target.store.asset_index_store.path.read_bytes())


def test_internal_repository_move_uses_formal_relative_locator(target, tmp_path):
    root = Path(target.project.project_root)
    internal = root / "Assets" / "profiles.json"
    internal.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(target.repository.path, internal)
    index = target.store.asset_index_store.load().index
    selected_id = target.store.load().selections[ROLE_WINDOW_TARGET]
    assets = tuple(replace(asset, ownership=OWNERSHIP_INTERNAL, locator=KoyoriProjectAssetLocator(
        ownership=OWNERSHIP_INTERNAL, relative_path=internal.relative_to(root).as_posix(),
    )) if asset.asset_id == selected_id else asset for asset in index.assets)
    target.store.asset_index_store.compare_and_swap_write(
        replace(index, index_revision=index.index_revision + 1, assets=assets), expected_revision=index.index_revision,
    )
    destination = tmp_path / "moved-project"
    shutil.move(str(root), destination)
    manifest = destination / Path(target.project.manifest_path).name
    role = load_koyori_project_workbench_context(manifest, roles=(ROLE_WINDOW_TARGET,)).role(ROLE_WINDOW_TARGET)
    assert role.status == "RESOLVED" and role.exact_identity_verified
    assert Path(role.resolved_path) == destination / "Assets" / "profiles.json"
