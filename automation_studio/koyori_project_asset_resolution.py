from __future__ import annotations

"""PJF3 Koyori Project asset resolution + explicit relink.

This layer resolves PJF2 locators without becoming a second domain authority.

Rules:
- internal assets resolve only from the PJF1 manifest directory + relative locator;
- external assets resolve only from their explicit location_hint;
- no directory crawling, guessing, repository probing, or silent substitution;
- generic exact-byte SHA-256 verification is supported for file assets when the
  PJF2 fingerprint declares a `sha256` field;
- domain-specific fingerprints remain owned by their existing authorities;
- relink is explicit, external-only, CAS-guarded, and changes locator metadata
  only after exact-byte or caller-supplied authority observation verification.

PJF3 still has no RuntimePlan, Runner, Capture, Input, model approval,
LearnedCapability promotion, live-window lease, or backend-selection authority.
"""

from copy import deepcopy
from dataclasses import dataclass, replace
from hashlib import sha256
from pathlib import Path
from types import MappingProxyType
from typing import Any, Mapping, Sequence

from automation_studio.koyori_project_asset_index import (
    KoyoriProjectAssetEntry,
    KoyoriProjectAssetIndex,
    KoyoriProjectAssetIndexDocument,
    KoyoriProjectAssetIndexError,
    KoyoriProjectAssetIndexStore,
    KoyoriProjectAssetLocator,
    KoyoriProjectStableIdentity,
    OWNERSHIP_EXTERNAL,
    OWNERSHIP_INTERNAL,
)


RESOLUTION_RESOLVED = "RESOLVED"
RESOLUTION_MISSING = "MISSING"
RESOLUTION_DRIFTED = "DRIFTED"
RESOLUTION_AMBIGUOUS = "AMBIGUOUS"
SUPPORTED_RESOLUTION_STATUSES = frozenset(
    {
        RESOLUTION_RESOLVED,
        RESOLUTION_MISSING,
        RESOLUTION_DRIFTED,
        RESOLUTION_AMBIGUOUS,
    }
)


class KoyoriProjectAssetResolutionError(ValueError):
    pass


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _json_mapping(value: Mapping[str, Any] | None) -> Mapping[str, Any]:
    payload = dict(value or {})
    return MappingProxyType(deepcopy(payload))


def _file_sha256(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return "sha256:" + digest.hexdigest()


def _is_probable_uri(text: str) -> bool:
    return "://" in text


def _absolute_external_path(location_hint: str) -> Path | None:
    text = _stable_text(location_hint)
    if not text or _is_probable_uri(text):
        return None
    candidate = Path(text).expanduser()
    if not candidate.is_absolute():
        return None
    return candidate.resolve(strict=False)


@dataclass(frozen=True, slots=True)
class KoyoriProjectAssetResolution:
    asset_id: str
    status: str
    ownership: str
    resolved_path: str
    expected_fingerprint: Mapping[str, Any]
    observed_fingerprint: Mapping[str, Any]
    fingerprint_checked: bool
    exact_identity_verified: bool
    reason: str

    def __post_init__(self) -> None:
        if self.status not in SUPPORTED_RESOLUTION_STATUSES:
            raise KoyoriProjectAssetResolutionError(
                "KOYORI_PROJECT_ASSET_RESOLUTION_STATUS_UNSUPPORTED"
            )
        if self.ownership not in {OWNERSHIP_INTERNAL, OWNERSHIP_EXTERNAL}:
            raise KoyoriProjectAssetResolutionError(
                "KOYORI_PROJECT_ASSET_RESOLUTION_OWNERSHIP_UNSUPPORTED"
            )
        object.__setattr__(
            self,
            "expected_fingerprint",
            _json_mapping(self.expected_fingerprint),
        )
        object.__setattr__(
            self,
            "observed_fingerprint",
            _json_mapping(self.observed_fingerprint),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "asset_id": self.asset_id,
            "status": self.status,
            "ownership": self.ownership,
            "resolved_path": self.resolved_path,
            "expected_fingerprint": deepcopy(dict(self.expected_fingerprint)),
            "observed_fingerprint": deepcopy(dict(self.observed_fingerprint)),
            "fingerprint_checked": bool(self.fingerprint_checked),
            "exact_identity_verified": bool(self.exact_identity_verified),
            "reason": self.reason,
        }


@dataclass(frozen=True, slots=True)
class KoyoriProjectRelinkCandidate:
    location_hint: str
    repository_hint: str = ""
    observed_stable_identity: KoyoriProjectStableIdentity | None = None
    observed_fingerprint: Mapping[str, Any] | None = None

    def __post_init__(self) -> None:
        location_hint = _stable_text(self.location_hint)
        if not location_hint:
            raise KoyoriProjectAssetResolutionError(
                "KOYORI_PROJECT_RELINK_LOCATION_HINT_REQUIRED"
            )
        object.__setattr__(self, "location_hint", location_hint)
        object.__setattr__(self, "repository_hint", _stable_text(self.repository_hint))
        if (
            self.observed_stable_identity is not None
            and not isinstance(self.observed_stable_identity, KoyoriProjectStableIdentity)
        ):
            raise KoyoriProjectAssetResolutionError(
                "KOYORI_PROJECT_RELINK_OBSERVED_IDENTITY_INVALID"
            )
        object.__setattr__(
            self,
            "observed_fingerprint",
            _json_mapping(self.observed_fingerprint),
        )


class KoyoriProjectAssetResolver:
    """Read-only locator resolver plus explicit external relink transaction."""

    def __init__(self, store: KoyoriProjectAssetIndexStore) -> None:
        if not isinstance(store, KoyoriProjectAssetIndexStore):
            raise KoyoriProjectAssetResolutionError(
                "KOYORI_PROJECT_ASSET_INDEX_STORE_REQUIRED"
            )
        self.store = store

    @staticmethod
    def _find_asset(
        index: KoyoriProjectAssetIndex,
        asset_id: str,
    ) -> KoyoriProjectAssetEntry:
        target = _stable_text(asset_id)
        for item in index.assets:
            if item.asset_id == target:
                return item
        raise KoyoriProjectAssetResolutionError(
            f"KOYORI_PROJECT_ASSET_NOT_INDEXED:{target}"
        )

    def _path_for_asset(self, asset: KoyoriProjectAssetEntry) -> tuple[Path | None, str]:
        if asset.ownership == OWNERSHIP_INTERNAL:
            root = self.store.project_root.resolve(strict=False)
            resolved = (root / asset.locator.relative_path).resolve(strict=False)
            try:
                resolved.relative_to(root)
            except ValueError:
                return None, "INTERNAL_LOCATOR_ESCAPES_PROJECT_ROOT"
            return resolved, ""

        resolved = _absolute_external_path(asset.locator.location_hint)
        if resolved is None:
            if _is_probable_uri(asset.locator.location_hint):
                return None, "EXTERNAL_NON_FILESYSTEM_HINT_REQUIRES_DOMAIN_RESOLVER"
            return None, "EXTERNAL_LOCATION_HINT_NOT_ABSOLUTE"
        return resolved, ""

    @staticmethod
    def _generic_fingerprint_result(
        asset: KoyoriProjectAssetEntry,
        path: Path,
    ) -> tuple[dict[str, Any], bool, bool, str]:
        expected = dict(asset.fingerprint)
        expected_sha = _stable_text(expected.get("sha256"))
        if not expected_sha:
            return {}, False, False, "DOMAIN_FINGERPRINT_NOT_EVALUATED"
        if not path.is_file():
            return {}, False, False, "GENERIC_SHA256_REQUIRES_FILE"
        observed = {"sha256": _file_sha256(path)}
        if observed["sha256"] != expected_sha:
            return observed, True, False, "SHA256_MISMATCH"
        return observed, True, True, "SHA256_MATCH"

    def resolve_asset(self, asset_id: str) -> KoyoriProjectAssetResolution:
        document = self.store.load()
        asset = self._find_asset(document.index, asset_id)
        path, path_reason = self._path_for_asset(asset)
        if path is None:
            return KoyoriProjectAssetResolution(
                asset_id=asset.asset_id,
                status=RESOLUTION_AMBIGUOUS,
                ownership=asset.ownership,
                resolved_path="",
                expected_fingerprint=asset.fingerprint,
                observed_fingerprint={},
                fingerprint_checked=False,
                exact_identity_verified=False,
                reason=path_reason,
            )
        if not path.exists():
            return KoyoriProjectAssetResolution(
                asset_id=asset.asset_id,
                status=RESOLUTION_MISSING,
                ownership=asset.ownership,
                resolved_path=path.as_posix(),
                expected_fingerprint=asset.fingerprint,
                observed_fingerprint={},
                fingerprint_checked=False,
                exact_identity_verified=False,
                reason="LOCATOR_PATH_MISSING",
            )

        observed, checked, verified, fingerprint_reason = self._generic_fingerprint_result(
            asset,
            path,
        )
        if checked and not verified:
            status = RESOLUTION_DRIFTED
        else:
            status = RESOLUTION_RESOLVED
        return KoyoriProjectAssetResolution(
            asset_id=asset.asset_id,
            status=status,
            ownership=asset.ownership,
            resolved_path=path.as_posix(),
            expected_fingerprint=asset.fingerprint,
            observed_fingerprint=observed,
            fingerprint_checked=checked,
            exact_identity_verified=verified,
            reason=fingerprint_reason if dict(asset.fingerprint) else "LOCATOR_PATH_PRESENT",
        )

    @staticmethod
    def _candidate_identity_matches(
        asset: KoyoriProjectAssetEntry,
        candidate: KoyoriProjectRelinkCandidate,
    ) -> bool:
        observed = candidate.observed_stable_identity
        if observed is None:
            return False
        return observed.to_dict() == asset.stable_identity.to_dict()

    @staticmethod
    def _candidate_domain_fingerprint_matches(
        asset: KoyoriProjectAssetEntry,
        candidate: KoyoriProjectRelinkCandidate,
    ) -> bool:
        expected = dict(asset.fingerprint)
        if not expected:
            return True
        observed = dict(candidate.observed_fingerprint or {})
        if not observed:
            return False
        return all(observed.get(key) == value for key, value in expected.items())

    def _verify_relink_candidate(
        self,
        asset: KoyoriProjectAssetEntry,
        candidate: KoyoriProjectRelinkCandidate,
    ) -> KoyoriProjectAssetResolution:
        if asset.ownership != OWNERSHIP_EXTERNAL:
            raise KoyoriProjectAssetResolutionError(
                "KOYORI_PROJECT_RELINK_EXTERNAL_ONLY"
            )

        path = _absolute_external_path(candidate.location_hint)
        if path is None:
            reason = (
                "EXTERNAL_NON_FILESYSTEM_HINT_REQUIRES_DOMAIN_RESOLVER"
                if _is_probable_uri(candidate.location_hint)
                else "EXTERNAL_LOCATION_HINT_NOT_ABSOLUTE"
            )
            return KoyoriProjectAssetResolution(
                asset_id=asset.asset_id,
                status=RESOLUTION_AMBIGUOUS,
                ownership=asset.ownership,
                resolved_path="",
                expected_fingerprint=asset.fingerprint,
                observed_fingerprint=candidate.observed_fingerprint,
                fingerprint_checked=False,
                exact_identity_verified=False,
                reason=reason,
            )
        if not path.exists():
            return KoyoriProjectAssetResolution(
                asset_id=asset.asset_id,
                status=RESOLUTION_MISSING,
                ownership=asset.ownership,
                resolved_path=path.as_posix(),
                expected_fingerprint=asset.fingerprint,
                observed_fingerprint=candidate.observed_fingerprint,
                fingerprint_checked=False,
                exact_identity_verified=False,
                reason="RELINK_CANDIDATE_MISSING",
            )

        expected_sha = _stable_text(dict(asset.fingerprint).get("sha256"))
        if expected_sha and path.is_file():
            observed_sha = _file_sha256(path)
            observed = {"sha256": observed_sha}
            if observed_sha != expected_sha:
                return KoyoriProjectAssetResolution(
                    asset_id=asset.asset_id,
                    status=RESOLUTION_DRIFTED,
                    ownership=asset.ownership,
                    resolved_path=path.as_posix(),
                    expected_fingerprint=asset.fingerprint,
                    observed_fingerprint=observed,
                    fingerprint_checked=True,
                    exact_identity_verified=False,
                    reason="RELINK_SHA256_MISMATCH",
                )
            return KoyoriProjectAssetResolution(
                asset_id=asset.asset_id,
                status=RESOLUTION_RESOLVED,
                ownership=asset.ownership,
                resolved_path=path.as_posix(),
                expected_fingerprint=asset.fingerprint,
                observed_fingerprint=observed,
                fingerprint_checked=True,
                exact_identity_verified=True,
                reason="RELINK_EXACT_BYTE_SHA256_MATCH",
            )

        identity_ok = self._candidate_identity_matches(asset, candidate)
        fingerprint_ok = self._candidate_domain_fingerprint_matches(asset, candidate)
        if not identity_ok:
            return KoyoriProjectAssetResolution(
                asset_id=asset.asset_id,
                status=RESOLUTION_DRIFTED,
                ownership=asset.ownership,
                resolved_path=path.as_posix(),
                expected_fingerprint=asset.fingerprint,
                observed_fingerprint=candidate.observed_fingerprint,
                fingerprint_checked=bool(candidate.observed_fingerprint),
                exact_identity_verified=False,
                reason="RELINK_DOMAIN_IDENTITY_MISMATCH_OR_MISSING",
            )
        if not fingerprint_ok:
            return KoyoriProjectAssetResolution(
                asset_id=asset.asset_id,
                status=RESOLUTION_DRIFTED,
                ownership=asset.ownership,
                resolved_path=path.as_posix(),
                expected_fingerprint=asset.fingerprint,
                observed_fingerprint=candidate.observed_fingerprint,
                fingerprint_checked=True,
                exact_identity_verified=False,
                reason="RELINK_DOMAIN_FINGERPRINT_MISMATCH_OR_MISSING",
            )
        return KoyoriProjectAssetResolution(
            asset_id=asset.asset_id,
            status=RESOLUTION_RESOLVED,
            ownership=asset.ownership,
            resolved_path=path.as_posix(),
            expected_fingerprint=asset.fingerprint,
            observed_fingerprint=candidate.observed_fingerprint,
            fingerprint_checked=bool(dict(asset.fingerprint)),
            exact_identity_verified=True,
            reason="RELINK_DOMAIN_AUTHORITY_OBSERVATION_MATCH",
        )

    def evaluate_relink_candidates(
        self,
        asset_id: str,
        candidates: Sequence[KoyoriProjectRelinkCandidate],
    ) -> KoyoriProjectAssetResolution:
        document = self.store.load()
        asset = self._find_asset(document.index, asset_id)
        if asset.ownership != OWNERSHIP_EXTERNAL:
            raise KoyoriProjectAssetResolutionError(
                "KOYORI_PROJECT_RELINK_EXTERNAL_ONLY"
            )
        if not candidates:
            return KoyoriProjectAssetResolution(
                asset_id=asset.asset_id,
                status=RESOLUTION_MISSING,
                ownership=asset.ownership,
                resolved_path="",
                expected_fingerprint=asset.fingerprint,
                observed_fingerprint={},
                fingerprint_checked=False,
                exact_identity_verified=False,
                reason="NO_EXPLICIT_RELINK_CANDIDATES",
            )

        results = [self._verify_relink_candidate(asset, candidate) for candidate in candidates]
        verified = [item for item in results if item.status == RESOLUTION_RESOLVED and item.exact_identity_verified]
        if len(verified) == 1:
            return verified[0]
        if len(verified) > 1:
            return KoyoriProjectAssetResolution(
                asset_id=asset.asset_id,
                status=RESOLUTION_AMBIGUOUS,
                ownership=asset.ownership,
                resolved_path="",
                expected_fingerprint=asset.fingerprint,
                observed_fingerprint={},
                fingerprint_checked=True,
                exact_identity_verified=False,
                reason="MULTIPLE_VERIFIED_RELINK_CANDIDATES",
            )
        if any(item.status == RESOLUTION_DRIFTED for item in results):
            return KoyoriProjectAssetResolution(
                asset_id=asset.asset_id,
                status=RESOLUTION_DRIFTED,
                ownership=asset.ownership,
                resolved_path="",
                expected_fingerprint=asset.fingerprint,
                observed_fingerprint={},
                fingerprint_checked=True,
                exact_identity_verified=False,
                reason="NO_VERIFIED_RELINK_CANDIDATE",
            )
        if any(item.status == RESOLUTION_AMBIGUOUS for item in results):
            return KoyoriProjectAssetResolution(
                asset_id=asset.asset_id,
                status=RESOLUTION_AMBIGUOUS,
                ownership=asset.ownership,
                resolved_path="",
                expected_fingerprint=asset.fingerprint,
                observed_fingerprint={},
                fingerprint_checked=False,
                exact_identity_verified=False,
                reason="RELINK_CANDIDATE_REQUIRES_DOMAIN_RESOLVER",
            )
        return KoyoriProjectAssetResolution(
            asset_id=asset.asset_id,
            status=RESOLUTION_MISSING,
            ownership=asset.ownership,
            resolved_path="",
            expected_fingerprint=asset.fingerprint,
            observed_fingerprint={},
            fingerprint_checked=False,
            exact_identity_verified=False,
            reason="ALL_EXPLICIT_RELINK_CANDIDATES_MISSING",
        )

    def relink_external_asset(
        self,
        asset_id: str,
        candidate: KoyoriProjectRelinkCandidate,
        *,
        expected_revision: int,
    ) -> KoyoriProjectAssetIndexDocument:
        document = self.store.load()
        current = document.index
        if current.index_revision != expected_revision:
            raise KoyoriProjectAssetResolutionError(
                "KOYORI_PROJECT_RELINK_REVISION_CONFLICT:"
                f"expected={expected_revision}:observed={current.index_revision}"
            )
        asset = self._find_asset(current, asset_id)
        result = self._verify_relink_candidate(asset, candidate)
        if result.status != RESOLUTION_RESOLVED or not result.exact_identity_verified:
            raise KoyoriProjectAssetResolutionError(
                "KOYORI_PROJECT_RELINK_VERIFICATION_FAILED:"
                f"{result.status}:{result.reason}"
            )

        repository_hint = candidate.repository_hint or asset.locator.repository_hint
        updated_asset = replace(
            asset,
            locator=KoyoriProjectAssetLocator(
                ownership=OWNERSHIP_EXTERNAL,
                location_hint=candidate.location_hint,
                repository_hint=repository_hint,
            ),
        )
        updated_assets = tuple(
            updated_asset if item.asset_id == asset.asset_id else item
            for item in current.assets
        )
        next_index = KoyoriProjectAssetIndex(
            project_id=current.project_id,
            index_revision=current.index_revision + 1,
            assets=updated_assets,
            relationships=current.relationships,
        )
        return self.store.compare_and_swap_write(
            next_index,
            expected_revision=expected_revision,
        )


def asset_resolution_authority_facts() -> dict[str, bool]:
    return {
        "data_only": True,
        "locator_resolution_authority": True,
        "explicit_relink_metadata_authority": True,
        "automatic_search_authority": False,
        "directory_crawl": False,
        "domain_asset_semantic_authority": False,
        "resource_store_authority": False,
        "asset_payload_mutation_authority": False,
        "runner_authority": False,
        "runtime_plan_authority": False,
        "capture_authority": False,
        "input_authority": False,
        "input_ownership_authority": False,
        "model_approval_authority": False,
        "learned_capability_promotion_authority": False,
        "window_runtime_lease_authority": False,
        "automatic_backend_selection": False,
        "silent_repair": False,
    }


__all__ = [
    "KoyoriProjectAssetResolution",
    "KoyoriProjectAssetResolutionError",
    "KoyoriProjectAssetResolver",
    "KoyoriProjectRelinkCandidate",
    "RESOLUTION_AMBIGUOUS",
    "RESOLUTION_DRIFTED",
    "RESOLUTION_MISSING",
    "RESOLUTION_RESOLVED",
    "SUPPORTED_RESOLUTION_STATUSES",
    "asset_resolution_authority_facts",
]
