from __future__ import annotations

"""PJF10 C-end Project recovery / diagnostics.

This layer gives normal-user meaning to configured-but-broken Project assets and
performs one explicit, verified external relink through the already-sealed PJF3
resolver.  It does not search the filesystem, guess replacements, mutate domain
payloads, change runtime state, or create a second resolution authority.

Internal Project assets remain Project-relative.  If an internal asset is
missing/drifted, recovery is intentionally guidance-only: restore the original
Project-owned payload or explicitly adopt another domain asset through the
existing PJF9 adoption path.
"""

from dataclasses import dataclass, field, replace
from pathlib import Path
from types import MappingProxyType
from typing import Any, Mapping

from automation_studio.koyori_project_asset_index import (
    KoyoriProjectAssetEntry,
    KoyoriProjectAssetIndexStore,
    KoyoriProjectStableIdentity,
    OWNERSHIP_EXTERNAL,
    OWNERSHIP_INTERNAL,
)
from automation_studio.koyori_project_asset_resolution import (
    KoyoriProjectAssetResolution,
    KoyoriProjectAssetResolutionError,
    KoyoriProjectAssetResolver,
    KoyoriProjectRelinkCandidate,
    RESOLUTION_AMBIGUOUS,
    RESOLUTION_DRIFTED,
    RESOLUTION_MISSING,
    RESOLUTION_RESOLVED,
)
from automation_studio.koyori_project_context import (
    ROLE_GAMEPLAY_BLUEPRINT,
    ROLE_MODEL_RESOURCE,
    ROLE_OBSERVATION_BLUEPRINT,
    ROLE_TRAINING_DATASET,
    ROLE_WINDOW_TARGET,
    load_project_context_store,
    ROLE_REPLAY_DATASET, ROLE_REVIEWED_ASSET_LIBRARY, ROLE_VIDEO_MASK_ENVIRONMENT, ROLE_VIDEO_CANDIDATE_ROOT,
)
from automation_studio.koyori_project_home import (
    KoyoriProjectHomeError,
    KoyoriProjectHomeProject,
    KoyoriProjectHomeStore,
)
from automation_studio.product_window_target_binding import (
    ProductWindowTargetError,
    WINDOW_TARGET_PROFILE_NOT_FOUND,
    load_window_target_profile_descriptor,
)
from automation_studio.training_dataset_project import AnnotationProjectStore
from automation_studio.window_target_profile_repository import (
    WindowTargetProfileRepository,
)


RECOVERY_SCHEMA = "koyori_project_recovery_v0_1"
RECOVERY_CONTRACT = (
    "human_readable_project_asset_recovery_over_existing_pjf2_pjf3_pjf5_truth_"
    "explicit_external_relink_only_no_filesystem_search_no_guess_no_internal_"
    "locator_rewrite_no_payload_mutation_no_runtimeplan_no_runner_no_capture_no_"
    "input_no_model_approval_no_learning_promotion_no_backend_select_v0_1"
)

RECOVERY_HEALTHY = "HEALTHY"
RECOVERY_NEEDS_RELINK = "NEEDS_RELINK"
RECOVERY_INTERNAL_RESTORE = "INTERNAL_RESTORE_REQUIRED"
RECOVERY_UNSUPPORTED = "UNSUPPORTED"

_ROLE_LABELS = {
    ROLE_TRAINING_DATASET: "训练素材",
    ROLE_MODEL_RESOURCE: "识别模型",
    ROLE_OBSERVATION_BLUEPRINT: "观察配置",
    ROLE_WINDOW_TARGET: "游戏窗口配置",
    ROLE_GAMEPLAY_BLUEPRINT: "动作 / Gameplay Blueprint",
    ROLE_REPLAY_DATASET: "录像来源",
    ROLE_REVIEWED_ASSET_LIBRARY: "已审核素材库",
    ROLE_VIDEO_MASK_ENVIRONMENT: "离线视频模型环境",
    ROLE_VIDEO_CANDIDATE_ROOT: "候选数据根目录",
}

_SUPPORTED_DOMAIN_IDENTITIES = {
    "annotation_project",
    "window_target_profile",
}


class KoyoriProjectRecoveryError(ValueError):
    pass


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


@dataclass(frozen=True, slots=True)
class KoyoriProjectRecoveryItem:
    role: str
    label: str
    asset_id: str
    asset_kind: str
    ownership: str
    status: str
    resolution_reason: str
    current_locator: str
    recovery_state: str
    title: str
    summary: str
    next_label: str
    relink_supported: bool
    candidate_mode: str
    stable_identity_type: str
    stable_identity: Mapping[str, Any] = field(default_factory=dict)
    expected_fingerprint: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "stable_identity",
            MappingProxyType(dict(self.stable_identity or {})),
        )
        object.__setattr__(
            self,
            "expected_fingerprint",
            MappingProxyType(dict(self.expected_fingerprint or {})),
        )

    @property
    def healthy(self) -> bool:
        return self.status == RESOLUTION_RESOLVED

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": RECOVERY_SCHEMA,
            "contract": RECOVERY_CONTRACT,
            "role": self.role,
            "label": self.label,
            "asset_id": self.asset_id,
            "asset_kind": self.asset_kind,
            "ownership": self.ownership,
            "status": self.status,
            "resolution_reason": self.resolution_reason,
            "current_locator": self.current_locator,
            "recovery_state": self.recovery_state,
            "title": self.title,
            "summary": self.summary,
            "next_label": self.next_label,
            "relink_supported": bool(self.relink_supported),
            "candidate_mode": self.candidate_mode,
            "stable_identity_type": self.stable_identity_type,
            "stable_identity": dict(self.stable_identity),
            "expected_fingerprint": dict(self.expected_fingerprint),
        }


@dataclass(frozen=True, slots=True)
class KoyoriProjectRelinkPreview:
    item: KoyoriProjectRecoveryItem
    manifest_path: str
    project_id: str
    context_revision: int
    index_revision: int
    candidate_path: str
    status: str
    reason: str
    exact_identity_verified: bool
    can_commit: bool
    observed_fingerprint: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "observed_fingerprint",
            MappingProxyType(dict(self.observed_fingerprint or {})),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "item": self.item.to_dict(),
            "manifest_path": self.manifest_path,
            "project_id": self.project_id,
            "context_revision": self.context_revision,
            "index_revision": self.index_revision,
            "candidate_path": self.candidate_path,
            "status": self.status,
            "reason": self.reason,
            "exact_identity_verified": bool(self.exact_identity_verified),
            "can_commit": bool(self.can_commit),
            "observed_fingerprint": dict(self.observed_fingerprint),
        }


@dataclass(frozen=True, slots=True)
class KoyoriProjectRelinkCommit:
    role: str
    asset_id: str
    old_locator: str
    new_locator: str
    index_revision: int
    status: str
    exact_identity_verified: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "role": self.role,
            "asset_id": self.asset_id,
            "old_locator": self.old_locator,
            "new_locator": self.new_locator,
            "index_revision": int(self.index_revision),
            "status": self.status,
            "exact_identity_verified": bool(self.exact_identity_verified),
        }


def _selected_asset(
    project_manifest_path: str | Path,
    role: str,
) -> tuple[
    Any,
    KoyoriProjectAssetIndexStore,
    KoyoriProjectAssetEntry,
]:
    context_store = load_project_context_store(project_manifest_path)
    context = context_store.load()
    asset_id = _stable_text(context.selections.get(role))
    if not asset_id:
        raise KoyoriProjectRecoveryError(
            f"KOYORI_PROJECT_RECOVERY_ROLE_UNSET:{role}"
        )
    index_store = context_store.asset_index_store
    index = index_store.load().index
    asset = next(
        (item for item in index.assets if item.asset_id == asset_id),
        None,
    )
    if asset is None:
        raise KoyoriProjectRecoveryError(
            f"KOYORI_PROJECT_RECOVERY_SELECTED_ASSET_NOT_INDEXED:{asset_id}"
        )
    return context_store, index_store, asset


def _current_locator(asset: KoyoriProjectAssetEntry) -> str:
    if asset.ownership == OWNERSHIP_INTERNAL:
        return asset.locator.relative_path
    return asset.locator.location_hint


def _candidate_mode(asset: KoyoriProjectAssetEntry) -> str:
    if asset.stable_identity.identity_type == "annotation_project":
        return "directory"
    return "file"


def _external_relink_supported(asset: KoyoriProjectAssetEntry) -> bool:
    if asset.ownership != OWNERSHIP_EXTERNAL:
        return False
    if _stable_text(dict(asset.fingerprint).get("sha256")):
        return True
    return asset.stable_identity.identity_type in _SUPPORTED_DOMAIN_IDENTITIES


def _human_recovery(
    asset: KoyoriProjectAssetEntry,
    resolution: KoyoriProjectAssetResolution,
) -> tuple[str, str, str, str]:
    label = _ROLE_LABELS.get(asset.asset_kind, asset.display_name or asset.asset_id)
    if resolution.status == RESOLUTION_RESOLVED:
        return (
            RECOVERY_HEALTHY,
            f"{asset.display_name or label} 可以正常使用",
            "Project 当前能够解析到这项素材。",
            "",
        )

    if asset.ownership == OWNERSHIP_INTERNAL:
        if resolution.status == RESOLUTION_MISSING:
            summary = (
                "这是 Project 自己管理的内部素材，但文件已经不在 Project 记录的位置。"
                "为了保持可移植语义，Koyori 不会把内部 locator 改成别处的绝对路径。"
            )
        elif resolution.status == RESOLUTION_DRIFTED:
            summary = (
                "Project 内部位置还存在文件，但内容已经和记录的素材不一致。"
                "Koyori 不会自动接受变化后的文件。"
            )
        else:
            summary = (
                "这项 Project 内部素材目前无法唯一解析。"
                "Koyori 不会猜测另一个文件来替代它。"
            )
        return (
            RECOVERY_INTERNAL_RESTORE,
            f"{asset.display_name or label} 需要恢复",
            summary,
            "恢复 Project 内原素材，或回到对应工作台显式选择新素材",
        )

    if _external_relink_supported(asset):
        if resolution.status == RESOLUTION_MISSING:
            title = f"{asset.display_name or label} 的原位置找不到了"
            summary = (
                "这是一项外部素材。你可以告诉 Koyori 它现在的新位置；"
                "Koyori 会先验证是不是同一个素材，再只修复 Project 中这一条引用。"
            )
        elif resolution.status == RESOLUTION_DRIFTED:
            title = f"{asset.display_name or label} 已经和原记录不一致"
            summary = (
                "当前路径仍存在，但文件内容或领域身份不再匹配。"
                "请选择原素材的新位置；验证不通过时不会修改 Project。"
            )
        else:
            title = f"{asset.display_name or label} 的位置需要重新确认"
            summary = (
                "当前外部引用无法唯一确认。请显式选择候选位置；"
                "只有验证为同一素材时才允许修复。"
            )
        return (
            RECOVERY_NEEDS_RELINK,
            title,
            summary,
            "找到它的新位置…",
        )

    return (
        RECOVERY_UNSUPPORTED,
        f"{asset.display_name or label} 需要人工处理",
        (
            "这项外部素材没有可由通用恢复层安全验证的指纹/领域身份。"
            "Koyori 不会只因为文件名相似就修改引用。"
        ),
        "回到对应工作台重新确认素材",
    )


def diagnose_project_role(
    project_manifest_path: str | Path,
    role: str,
) -> KoyoriProjectRecoveryItem:
    _context_store, index_store, asset = _selected_asset(
        project_manifest_path,
        role,
    )
    resolution = KoyoriProjectAssetResolver(index_store).resolve_asset(
        asset.asset_id
    )
    if role == ROLE_WINDOW_TARGET:
        resolution = verify_project_window_target_resolution(asset, resolution)
    if role in (ROLE_REPLAY_DATASET,ROLE_REVIEWED_ASSET_LIBRARY,ROLE_VIDEO_MASK_ENVIRONMENT,ROLE_VIDEO_CANDIDATE_ROOT):
        from .koyori_project_video_resources import verify_video_resource_resolution
        resolution=verify_video_resource_resolution(role,asset,resolution,_context_store.load().project_id)
    recovery_state, title, summary, next_label = _human_recovery(
        asset,
        resolution,
    )
    return KoyoriProjectRecoveryItem(
        role=role,
        label=_ROLE_LABELS.get(role, role),
        asset_id=asset.asset_id,
        asset_kind=asset.asset_kind,
        ownership=asset.ownership,
        status=resolution.status,
        resolution_reason=resolution.reason,
        current_locator=_current_locator(asset),
        recovery_state=recovery_state,
        title=title,
        summary=summary,
        next_label=next_label,
        relink_supported=_external_relink_supported(asset),
        candidate_mode=_candidate_mode(asset),
        stable_identity_type=asset.stable_identity.identity_type,
        stable_identity=dict(asset.stable_identity.identity),
        expected_fingerprint=dict(asset.fingerprint),
    )


def diagnose_project_recovery(
    project_manifest_path: str | Path,
) -> tuple[KoyoriProjectRecoveryItem, ...]:
    context_store = load_project_context_store(project_manifest_path)
    context = context_store.load()
    ordered_roles = (
        ROLE_TRAINING_DATASET,
        ROLE_MODEL_RESOURCE,
        ROLE_OBSERVATION_BLUEPRINT,
        ROLE_WINDOW_TARGET,
        ROLE_GAMEPLAY_BLUEPRINT,
        ROLE_REPLAY_DATASET, ROLE_REVIEWED_ASSET_LIBRARY, ROLE_VIDEO_MASK_ENVIRONMENT, ROLE_VIDEO_CANDIDATE_ROOT,
    )
    items: list[KoyoriProjectRecoveryItem] = []
    for role in ordered_roles:
        if _stable_text(context.selections.get(role)):
            items.append(diagnose_project_role(project_manifest_path, role))
    return tuple(items)


def _annotation_candidate(
    asset: KoyoriProjectAssetEntry,
    candidate_path: Path,
) -> KoyoriProjectRelinkCandidate:
    root = candidate_path
    if root.is_file() and root.name == "annotation_project.json":
        root = root.parent
    project = AnnotationProjectStore(root).load(verify_frame_files=True)
    identity = KoyoriProjectStableIdentity(
        identity_type="annotation_project",
        identity={"project_id": project.project_id},
    )
    expected = dict(asset.fingerprint)
    observed: dict[str, Any] = {}
    if "revision" in expected:
        observed["revision"] = int(getattr(project, "revision", -1))
    if "project_hash" in expected:
        observed["project_hash"] = str(
            getattr(project, "project_hash", "") or ""
        )
    return KoyoriProjectRelinkCandidate(
        location_hint=root.resolve(strict=False).as_posix(),
        repository_hint=asset.locator.repository_hint,
        observed_stable_identity=identity,
        observed_fingerprint=observed,
    )


def verify_project_window_target_resolution(
    asset: KoyoriProjectAssetEntry,
    resolution: KoyoriProjectAssetResolution,
) -> KoyoriProjectAssetResolution:
    """Project status adapter over the existing typed descriptor authority."""
    if resolution.status != RESOLUTION_RESOLVED:
        return resolution
    expected = dict(asset.stable_identity.identity)
    required = {"profile_id", "profile_revision", "content_hash"}
    if (
        asset.stable_identity.identity_type != "window_target_profile"
        or not required.issubset(expected)
        or not isinstance(expected.get("profile_id"), str)
        or not _stable_text(expected.get("profile_id"))
        or type(expected.get("profile_revision")) is not int
        or expected["profile_revision"] < 1
        or not isinstance(expected.get("content_hash"), str)
        or not _stable_text(expected.get("content_hash"))
    ):
        return replace(
            resolution, status=RESOLUTION_AMBIGUOUS, exact_identity_verified=False,
            reason="WINDOW_TARGET_PROFILE_IDENTITY_INCOMPLETE",
        )
    path = Path(resolution.resolved_path)
    if not path.is_file():
        return replace(
            resolution, status=RESOLUTION_AMBIGUOUS, exact_identity_verified=False,
            reason="WINDOW_TARGET_PROFILE_REPOSITORY_FILE_REQUIRED",
        )
    try:
        profile = load_window_target_profile_descriptor(
            WindowTargetProfileRepository(path), _stable_text(expected["profile_id"])
        )
    except ProductWindowTargetError as exc:
        return replace(
            resolution,
            status=(RESOLUTION_MISSING if exc.code == WINDOW_TARGET_PROFILE_NOT_FOUND else RESOLUTION_AMBIGUOUS),
            exact_identity_verified=False, reason=str(exc)[:512],
        )
    except (ValueError, OSError) as exc:
        return replace(
            resolution, status=RESOLUTION_AMBIGUOUS, exact_identity_verified=False,
            reason=f"WINDOW_TARGET_PROFILE_REPOSITORY_INVALID:{type(exc).__name__}:{exc}"[:512],
        )
    observed_identity = {
        "profile_id": profile.profile_id,
        "profile_revision": profile.profile_revision,
        "content_hash": profile.content_hash,
    }
    observed = {
        **dict(resolution.observed_fingerprint),
        "content_hash": profile.content_hash,
        "revision": profile.profile_revision,
    }
    matches = expected == observed_identity and all(
        type(observed.get(key)) is type(value) and observed.get(key) == value
        for key, value in asset.fingerprint.items()
    )
    return replace(
        resolution, status=RESOLUTION_RESOLVED if matches else RESOLUTION_DRIFTED,
        observed_fingerprint=observed, fingerprint_checked=bool(asset.fingerprint),
        exact_identity_verified=matches,
        reason="WINDOW_TARGET_PROFILE_IDENTITY_MATCH" if matches else "WINDOW_TARGET_PROFILE_IDENTITY_OR_FINGERPRINT_CHANGED",
    )


def _window_target_candidate(
    asset: KoyoriProjectAssetEntry,
    candidate_path: Path,
) -> KoyoriProjectRelinkCandidate:
    expected_identity = dict(asset.stable_identity.identity)
    expected_profile_id = _stable_text(expected_identity.get("profile_id"))
    profile = load_window_target_profile_descriptor(
        WindowTargetProfileRepository(candidate_path), expected_profile_id
    )
    identity = KoyoriProjectStableIdentity(
        identity_type="window_target_profile",
        identity={
            "profile_id": profile.profile_id,
            "profile_revision": int(profile.profile_revision),
            "content_hash": profile.content_hash,
        },
    )
    observed = {
        "content_hash": profile.content_hash,
        "revision": int(profile.profile_revision),
    }
    return KoyoriProjectRelinkCandidate(
        location_hint=candidate_path.resolve(strict=False).as_posix(),
        repository_hint=asset.locator.repository_hint,
        observed_stable_identity=identity,
        observed_fingerprint=observed,
    )


def build_project_relink_candidate(
    project_manifest_path: str | Path,
    role: str,
    candidate_path: str | Path,
) -> KoyoriProjectRelinkCandidate:
    _context_store, _index_store, asset = _selected_asset(
        project_manifest_path,
        role,
    )
    if asset.ownership != OWNERSHIP_EXTERNAL:
        raise KoyoriProjectRecoveryError(
            "KOYORI_PROJECT_RECOVERY_EXTERNAL_RELINK_ONLY"
        )
    candidate = Path(candidate_path).expanduser().resolve(strict=False)
    if not candidate.exists():
        raise KoyoriProjectRecoveryError(
            f"KOYORI_PROJECT_RECOVERY_CANDIDATE_NOT_FOUND:{candidate}"
        )

    if _stable_text(dict(asset.fingerprint).get("sha256")):
        return KoyoriProjectRelinkCandidate(
            location_hint=candidate.as_posix(),
            repository_hint=asset.locator.repository_hint,
        )

    identity_type = asset.stable_identity.identity_type
    if identity_type == "annotation_project":
        return _annotation_candidate(asset, candidate)
    if identity_type == "window_target_profile":
        if not candidate.is_file():
            raise KoyoriProjectRecoveryError(
                "KOYORI_PROJECT_RECOVERY_WINDOW_TARGET_REPOSITORY_FILE_REQUIRED"
            )
        return _window_target_candidate(asset, candidate)

    raise KoyoriProjectRecoveryError(
        "KOYORI_PROJECT_RECOVERY_DOMAIN_CANDIDATE_UNSUPPORTED:"
        f"{identity_type}"
    )


def preview_project_asset_relink(
    project_manifest_path: str | Path,
    role: str,
    candidate_path: str | Path,
) -> KoyoriProjectRelinkPreview:
    store = load_project_context_store(project_manifest_path)
    context = store.load()
    index = store.asset_index_store.load().index
    item = diagnose_project_role(project_manifest_path, role)
    if not item.relink_supported:
        raise KoyoriProjectRecoveryError(
            f"KOYORI_PROJECT_RECOVERY_RELINK_UNSUPPORTED:{role}"
        )
    _context_store, index_store, asset = _selected_asset(
        project_manifest_path,
        role,
    )
    candidate = build_project_relink_candidate(
        project_manifest_path,
        role,
        candidate_path,
    )
    result = KoyoriProjectAssetResolver(index_store).evaluate_relink_candidates(
        asset.asset_id,
        [candidate],
    )
    preview = KoyoriProjectRelinkPreview(
        item=item,
        manifest_path=store.manifest_document.manifest_path.as_posix(),
        project_id=context.project_id,
        context_revision=context.context_revision,
        index_revision=index.index_revision,
        candidate_path=candidate.location_hint,
        status=result.status,
        reason=result.reason,
        exact_identity_verified=result.exact_identity_verified,
        can_commit=bool(
            result.status == RESOLUTION_RESOLVED
            and result.exact_identity_verified
        ),
        observed_fingerprint=dict(result.observed_fingerprint),
    )
    _require_relink_preview_current(project_manifest_path, role, candidate_path, preview)
    return preview


def _require_relink_preview_current(
    project_manifest_path: str | Path,
    role: str,
    candidate_path: str | Path,
    preview: KoyoriProjectRelinkPreview,
) -> None:
    store = load_project_context_store(project_manifest_path)
    candidate_location = Path(candidate_path).expanduser().resolve(strict=False).as_posix()
    if candidate_location != preview.candidate_path:
        candidate_location = build_project_relink_candidate(
            project_manifest_path, role, candidate_path,
        ).location_hint
    context = store.load()
    index = store.asset_index_store.load().index
    if (
        store.manifest_document.manifest_path.as_posix() != preview.manifest_path
        or context.project_id != preview.project_id
        or context.context_revision != preview.context_revision
        or index.index_revision != preview.index_revision
        or role != preview.item.role
        or context.selections.get(role) != preview.item.asset_id
        or candidate_location != preview.candidate_path
    ):
        raise KoyoriProjectRecoveryError(
            "KOYORI_PROJECT_RECOVERY_RELINK_PREVIEW_CHANGED"
        )


def commit_project_asset_relink(
    project_manifest_path: str | Path,
    role: str,
    candidate_path: str | Path,
    *,
    confirmed_preview: KoyoriProjectRelinkPreview,
) -> KoyoriProjectRelinkCommit:
    if not isinstance(confirmed_preview, KoyoriProjectRelinkPreview) or not confirmed_preview.can_commit:
        raise KoyoriProjectRecoveryError(
            "KOYORI_PROJECT_RECOVERY_CONFIRMED_PREVIEW_REQUIRED"
        )
    _require_relink_preview_current(project_manifest_path, role, candidate_path, confirmed_preview)
    preview = preview_project_asset_relink(
        project_manifest_path,
        role,
        candidate_path,
    )
    if not preview.can_commit or preview.observed_fingerprint != confirmed_preview.observed_fingerprint:
        raise KoyoriProjectRecoveryError(
            "KOYORI_PROJECT_RECOVERY_CANDIDATE_NOT_VERIFIED:"
            f"{preview.status}:{preview.reason}"
        )

    _context_store, index_store, asset = _selected_asset(
        project_manifest_path,
        role,
    )
    old_locator = _current_locator(asset)
    candidate = build_project_relink_candidate(
        project_manifest_path,
        role,
        candidate_path,
    )
    _require_relink_preview_current(project_manifest_path, role, candidate_path, confirmed_preview)
    document = KoyoriProjectAssetResolver(index_store).relink_external_asset(
        confirmed_preview.item.asset_id,
        candidate,
        expected_revision=confirmed_preview.index_revision,
    )
    after = KoyoriProjectAssetResolver(index_store).resolve_asset(asset.asset_id)
    if after.status != RESOLUTION_RESOLVED:
        raise KoyoriProjectRecoveryError(
            "KOYORI_PROJECT_RECOVERY_POST_RELINK_NOT_RESOLVED:"
            f"{after.status}:{after.reason}"
        )
    return KoyoriProjectRelinkCommit(
        role=role,
        asset_id=asset.asset_id,
        old_locator=old_locator,
        new_locator=after.resolved_path,
        index_revision=document.index.index_revision,
        status=after.status,
        exact_identity_verified=preview.exact_identity_verified,
    )


def recover_recent_project_location(
    home_store: KoyoriProjectHomeStore,
    project_id: str,
    candidate_manifest_or_root: str | Path,
) -> KoyoriProjectHomeProject:
    expected_id = _stable_text(project_id)
    state = home_store.load()
    entry = next(
        (item for item in state.entries if item.project_id == expected_id),
        None,
    )
    if entry is None:
        raise KoyoriProjectRecoveryError(
            f"KOYORI_PROJECT_RECOVERY_RECENT_NOT_FOUND:{expected_id}"
        )
    try:
        project = home_store.inspect_project(candidate_manifest_or_root)
    except Exception as exc:
        raise KoyoriProjectRecoveryError(
            "KOYORI_PROJECT_RECOVERY_PROJECT_CANDIDATE_INVALID:"
            f"{type(exc).__name__}:{exc}"
        ) from exc
    if project.project_id != expected_id:
        raise KoyoriProjectRecoveryError(
            "KOYORI_PROJECT_RECOVERY_PROJECT_ID_MISMATCH:"
            f"expected={expected_id}:observed={project.project_id}"
        )
    return home_store.open_project(project.manifest_path)


def project_recovery_authority_facts() -> dict[str, bool]:
    return {
        "data_only": True,
        "human_recovery_projection_authority": True,
        "explicit_external_relink_delegation": True,
        "recent_project_location_recovery": True,
        "filesystem_search_authority": False,
        "automatic_candidate_selection": False,
        "internal_locator_rewrite_authority": False,
        "domain_asset_payload_mutation_authority": False,
        "asset_resolution_authority": False,
        "runner_authority": False,
        "runtime_plan_authority": False,
        "capture_authority": False,
        "input_authority": False,
        "input_ownership_authority": False,
        "model_approval_authority": False,
        "learned_capability_promotion_authority": False,
        "window_runtime_lease_authority": False,
        "automatic_backend_selection": False,
        "silent_fallback": False,
    }


__all__ = [
    "KoyoriProjectRecoveryError",
    "KoyoriProjectRecoveryItem",
    "KoyoriProjectRelinkCommit",
    "KoyoriProjectRelinkPreview",
    "RECOVERY_HEALTHY",
    "RECOVERY_INTERNAL_RESTORE",
    "RECOVERY_NEEDS_RELINK",
    "RECOVERY_SCHEMA",
    "RECOVERY_UNSUPPORTED",
    "build_project_relink_candidate",
    "commit_project_asset_relink",
    "diagnose_project_recovery",
    "diagnose_project_role",
    "preview_project_asset_relink",
    "project_recovery_authority_facts",
    "recover_recent_project_location",
    "verify_project_window_target_resolution",
]
