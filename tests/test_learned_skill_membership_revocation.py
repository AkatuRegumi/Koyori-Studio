from __future__ import annotations

from pathlib import Path

import pytest

from automation_studio.learned_behavior_library import (
    LearnedBehaviorLibraryError, LearnedBehaviorLibraryRepository, LearnedBehaviorLibraryManifestAsset,
)
from automation_studio.learned_capability_registry import (
    LearnedCapabilityRegistryError, LearnedCapabilityRegistryQuery, LearnedCapabilityRegistryRepository,
)
from automation_studio.reviewed_learned_capability_admission import ReviewedLearnedCapabilityAdmissionError
from automation_studio.resident_local_control import (
    CONTROL_LEARNED_SKILL_LIBRARY_SNAPSHOT, CONTROL_LEARNED_SKILL_LIBRARY_REVOKE,
    RESIDENT_LOCAL_CONTROL_OPERATIONS, RESIDENT_LOCAL_CONTROL_READ_ONLY_OPERATIONS,
    ResidentLocalControlServer,
)
from tests.test_v4_500_0_verified_gameplay_skill_binding import _services


@pytest.fixture(params=[("enemy.present", False), ("measurements.health.value", 0.0)])
def installed(tmp_path, request):
    # Existing recording-only execution/effect fixture; no capture or real input.
    service, body_ref, inbox, host, library, _ = _services(tmp_path)
    path, expected = request.param
    verified = service.verify(
        body_action_ref=body_ref, backend_id="targeted_win32_message",
        capability_id="capability.generic.bounded", display_name="Bounded verified skill",
        goal_intent="complete_bounded_goal",
        expected_postcondition={"scene_path": path, "operator": "eq", "expected": expected,
                                "require_fresh": True, "settle_seconds": 0.0},
        operator_confirmed_real_input=True,
    )
    candidate = verified["candidate"]
    admitted = service.approve_and_admit(
        candidate_id=candidate["candidate_id"], expected_candidate_hash=candidate["candidate_hash"],
    )
    registry = LearnedCapabilityRegistryRepository(library.root, library_repository=library)
    entry = registry.query(LearnedCapabilityRegistryQuery.create("query.before")).matches[0].entry
    return service, candidate, admitted, library, registry, entry, inbox, host


def revoke_payload(library, entry):
    return {
        "capability_id": entry.capability_id, "learned_capability_revision": entry.revision,
        "expected_content_hash": entry.content_hash,
        "expected_library_revision": library.load().state["revision"],
        "human_confirmed": True, "reason": "Human revocation",
    }


def test_exact_revocation_survives_reopen_preserves_assets_and_removes_discovery(installed):
    service, candidate, _, library, registry, entry, inbox, host = installed
    before = {p: p.read_bytes() for p in library.root.rglob("*") if p.is_file()}
    canonical_count, observation_count = len(inbox.requests), host.observation_count
    args = revoke_payload(library, entry)
    result = library.revoke_membership(**args)
    assert result["ok"] and result["changed"]
    assert result["library_revision"] == args["expected_library_revision"] + 1
    assert result["entry"]["enabled"] is False
    assert result["entry"]["revocation"]["human_confirmed"] is True
    assert result["assets_deleted"] is False
    assert all(p.read_bytes() == value for p, value in before.items() if p != library.path)
    reopened = LearnedBehaviorLibraryRepository(library.root)
    assert reopened.snapshot()["entries"][0]["availability"] == "REVOKED"
    assert reopened.discoverable_asset_paths() == ()
    assert registry.query(LearnedCapabilityRegistryQuery.create("query.after")).matches == ()
    assert service.candidate(candidate["candidate_id"])["status"] == "ADMITTED"  # historical review
    assert len(inbox.requests) == canonical_count and host.observation_count == observation_count
    args["expected_library_revision"] = result["library_revision"]
    old_bytes = library.path.read_bytes()
    assert library.revoke_membership(**args)["idempotent"] is True
    assert library.path.read_bytes() == old_bytes


def test_cached_registry_entry_cannot_resolve_after_revocation(installed):
    _, _, _, library, registry, entry, _, _ = installed
    assert registry.resolve_blueprint_path(entry).is_file()
    library.revoke_membership(**revoke_payload(library, entry))
    with pytest.raises(LearnedCapabilityRegistryError, match="MEMBERSHIP_DISABLED"):
        registry.resolve_blueprint_path(entry)


@pytest.mark.parametrize("change,error", [
    ({"human_confirmed": False}, "CONFIRMATION_REQUIRED"),
    ({"human_confirmed": "true"}, "CONFIRMATION_REQUIRED"),
    ({"expected_library_revision": 0}, "STALE_REVIEW"),
    ({"expected_library_revision": True}, "REVISION_INVALID"),
    ({"expected_content_hash": "sha256:wrong"}, "CONTENT_MISMATCH"),
    ({"capability_id": "capability.other"}, "MEMBERSHIP_NOT_FOUND"),
    ({"learned_capability_revision": "different"}, "MEMBERSHIP_NOT_FOUND"),
    ({"capability_id": ""}, "IDENTITY_REQUIRED"),
])
def test_invalid_or_stale_revocation_never_writes(installed, change, error):
    _, _, _, library, _, entry, _, _ = installed
    before = library.path.read_bytes()
    with pytest.raises(LearnedBehaviorLibraryError, match=error):
        library.revoke_membership(**{**revoke_payload(library, entry), **change})
    assert library.path.read_bytes() == before


def test_old_candidate_reapproval_cannot_restore_revoked_membership(installed):
    service, candidate, _, library, _, entry, _, _ = installed
    library.revoke_membership(**revoke_payload(library, entry))
    before = library.path.read_bytes()
    with pytest.raises(ReviewedLearnedCapabilityAdmissionError, match="MEMBERSHIP_REVOKED"):
        service.approve_and_admit(
            candidate_id=candidate["candidate_id"], expected_candidate_hash=candidate["candidate_hash"],
        )
    assert library.path.read_bytes() == before


def test_manifest_reregistration_cannot_restore_revoked_membership(installed):
    _, _, _, library, _, entry, _, _ = installed
    membership = library.load().state["entries"][0]
    asset = LearnedBehaviorLibraryManifestAsset(
        membership_revision_id=membership["membership_revision_id"],
        capability_id=entry.capability_id, learned_capability_revision=entry.revision,
        learned_capability_content_hash=entry.content_hash,
        asset_path=str(library.root / membership["relative_path"]),
        manifest_path=str(library.root / membership["manifest_relative_path"]),
        blueprint_sha256=membership["promoted_asset_sha256"], manifest_sha256=membership["manifest_sha256"],
        source_kind=membership["origin_kind"], source_reference=membership["source_reference"],
        evidence_ids=tuple(membership["evidence_ids"]), membership_policy_id=membership["membership_policy_id"],
        dependency_closure_path=str(library.root / membership["dependency_closure_relative_path"]),
        dependency_closure_sha256=membership["dependency_closure_sha256"],
    )
    library.revoke_membership(**revoke_payload(library, entry))
    before = library.path.read_bytes()
    with pytest.raises(LearnedBehaviorLibraryError, match="MEMBERSHIP_REVOKED"):
        library.register_manifest_assets([asset])
    assert library.path.read_bytes() == before


@pytest.mark.parametrize("asset", ["blueprint", "manifest", "closure"])
def test_integrity_drift_is_visible_and_never_changes_membership(installed, asset):
    _, _, admitted, library, registry, entry, _, _ = installed
    keys = {"blueprint": "library_blueprint_path", "manifest": "library_manifest_path",
            "closure": "dependency_closure_path"}
    path = Path(admitted["admission"][keys[asset]])
    before = library.path.read_bytes()
    path.write_bytes(path.read_bytes() + b"\n")
    snapshot = library.snapshot(validate_assets=True)
    assert snapshot["entries"][0]["availability"] == "UNAVAILABLE"
    assert snapshot["entries"][0]["integrity_ok"] is False
    assert library.path.read_bytes() == before
    with pytest.raises(LearnedCapabilityRegistryError, match="HASH_MISMATCH"):
        registry.resolve_blueprint_path(entry)
    # Broken assets remain revocable, without repairing or deleting them.
    assert library.revoke_membership(**revoke_payload(library, entry))["ok"]


def test_normal_typed_control_uses_existing_library_authority(installed, tmp_path):
    _, _, _, library, registry, entry, inbox, host = installed
    server = ResidentLocalControlServer(
        host, inbox, state_dir=tmp_path / "control", request_process_stop=lambda _reason: None,
        started_at_ms=1, learned_capability_registry_repository=registry,
    )
    assert CONTROL_LEARNED_SKILL_LIBRARY_SNAPSHOT in RESIDENT_LOCAL_CONTROL_OPERATIONS
    assert CONTROL_LEARNED_SKILL_LIBRARY_SNAPSHOT in RESIDENT_LOCAL_CONTROL_READ_ONLY_OPERATIONS
    assert CONTROL_LEARNED_SKILL_LIBRARY_REVOKE in RESIDENT_LOCAL_CONTROL_OPERATIONS
    assert CONTROL_LEARNED_SKILL_LIBRARY_REVOKE not in RESIDENT_LOCAL_CONTROL_READ_ONLY_OPERATIONS
    snapshot = server._dispatch(CONTROL_LEARNED_SKILL_LIBRARY_SNAPSHOT, {"limit": 1})
    assert "state" not in snapshot
    assert snapshot["entries"][0]["availability"] == "AVAILABLE"
    assert snapshot["entries"][0]["display_name"] == "Bounded verified skill"
    before = library.path.read_bytes()
    with pytest.raises(ValueError):
        server._dispatch(CONTROL_LEARNED_SKILL_LIBRARY_REVOKE, {**revoke_payload(library, entry), "path": "other"})
    assert library.path.read_bytes() == before
    assert server._dispatch(CONTROL_LEARNED_SKILL_LIBRARY_REVOKE, revoke_payload(library, entry))["ok"]


def test_two_repository_instances_reject_stale_commit(installed):
    _, _, _, library, _, entry, _, _ = installed
    other = LearnedBehaviorLibraryRepository(library.root)
    stale = revoke_payload(library, entry)
    library.revoke_membership(**stale)
    before = library.path.read_bytes()
    with pytest.raises(LearnedBehaviorLibraryError, match="STALE_REVIEW"):
        other.revoke_membership(**stale)
    assert library.path.read_bytes() == before


def test_atomic_write_failure_keeps_previous_membership(installed, monkeypatch):
    _, _, _, library, _, entry, _, _ = installed
    import automation_studio.learned_behavior_library as module
    before = library.path.read_bytes()
    monkeypatch.setattr(module.os, "replace", lambda *args: (_ for _ in ()).throw(OSError("disk failure")))
    with pytest.raises(OSError, match="disk failure"):
        library.revoke_membership(**revoke_payload(library, entry))
    assert library.path.read_bytes() == before
    assert library.load().state["entries"][0]["enabled"] is True
    assert not list(library.root.glob(".*.tmp"))


def test_library_projection_is_readonly_and_unknown_integrity_not_available(installed):
    _, _, _, library, _, _, _, _ = installed
    before = library.path.read_bytes()
    snapshot = library.snapshot(validate_assets=False)
    assert snapshot["entries"][0]["availability"] == "NOT_CHECKED"
    assert library.path.read_bytes() == before
