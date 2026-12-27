from __future__ import annotations

"""Source-neutral reviewed Strategy Memory episode admission.

This module is deliberately outside any specific review workflow.  A caller may
submit only an already-human-approved, terminally verified strategy-artifact
fact.  The module derives a content-addressed StrategyEpisode and commits it to
the existing host-owned VerifiedStrategyMemoryStore through its existing CAS
contract.  It never fabricates ActiveIntent or dispatch-evidence provenance and
never enables automatic strategy promotion.
"""

from copy import deepcopy
from hashlib import sha256
import json
import time
from typing import Any, Mapping

from automation_studio.strategy_memory import (
    STRATEGY_MEMORY_COMMIT_RECEIPT_SCHEMA,
    STRATEGY_EPISODE_SCHEMA,
)


REVIEWED_STRATEGY_EPISODE_ADMISSION_SCHEMA = "reviewed_strategy_episode_admission_v0_1"
REVIEWED_STRATEGY_EPISODE_ADMISSION_CONTRACT = (
    "source_neutral_explicit_human_reviewed_verified_terminal_strategy_artifact_to_content_addressed_"
    "strategy_episode_existing_verified_strategy_memory_cas_commit_no_activeintent_or_dispatch_evidence_"
    "fabrication_no_blueprint_mutation_no_runner_write_no_automatic_promotion_v0_1"
)
REVIEWED_STRATEGY_EPISODE_RESULT_SCHEMA = "reviewed_strategy_episode_admission_result_v0_1"
REVIEWED_STRATEGY_MEMORY_SCOPE_PREFIX = "reviewed_strategy_artifact"
REVIEWED_STRATEGY_IDENTITY_REVISION = "reviewed_strategy_artifact_identity_v0_1"
MAX_SOURCE_REFS = 256


class ReviewedStrategyEpisodeAdmissionError(ValueError):
    pass


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
        default=str,
    )


def _semantic_hash(value: Any) -> str:
    return "sha256:" + sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _text(value: Any, *, code: str, max_chars: int = 4096) -> str:
    result = str(value or "").strip()
    if not result or len(result) > max_chars or any(ord(ch) < 32 for ch in result):
        raise ReviewedStrategyEpisodeAdmissionError(code)
    return result


def _sha256_text(value: Any, *, code: str) -> str:
    text = _text(value, code=code, max_chars=80)
    if not text.startswith("sha256:") or len(text) != 71:
        raise ReviewedStrategyEpisodeAdmissionError(code)
    try:
        int(text[7:], 16)
    except ValueError as exc:
        raise ReviewedStrategyEpisodeAdmissionError(code) from exc
    return text.lower()


def normalize_reviewed_strategy_episode_admission(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise ReviewedStrategyEpisodeAdmissionError("REVIEWED_STRATEGY_ADMISSION_OBJECT_REQUIRED")
    item = deepcopy(dict(value))
    if item.get("schema") != REVIEWED_STRATEGY_EPISODE_ADMISSION_SCHEMA:
        raise ReviewedStrategyEpisodeAdmissionError("REVIEWED_STRATEGY_ADMISSION_SCHEMA_UNSUPPORTED")
    if item.get("contract") != REVIEWED_STRATEGY_EPISODE_ADMISSION_CONTRACT:
        raise ReviewedStrategyEpisodeAdmissionError("REVIEWED_STRATEGY_ADMISSION_CONTRACT_UNSUPPORTED")

    for key in (
        "source_kind",
        "source_subject_id",
        "review_id",
        "strategy_artifact_ref",
        "run_ref",
    ):
        item[key] = _text(item.get(key), code=f"REVIEWED_STRATEGY_ADMISSION_{key.upper()}_INVALID")
    item["source_subject_hash"] = _sha256_text(
        item.get("source_subject_hash"), code="REVIEWED_STRATEGY_ADMISSION_SOURCE_SUBJECT_HASH_INVALID"
    )
    item["strategy_artifact_hash"] = _sha256_text(
        item.get("strategy_artifact_hash"), code="REVIEWED_STRATEGY_ADMISSION_ARTIFACT_HASH_INVALID"
    )

    review_revision = item.get("review_revision")
    if isinstance(review_revision, bool) or not isinstance(review_revision, int) or review_revision < 1:
        raise ReviewedStrategyEpisodeAdmissionError("REVIEWED_STRATEGY_ADMISSION_REVIEW_REVISION_INVALID")

    refs = item.get("source_refs")
    if not isinstance(refs, list) or not refs or len(refs) > MAX_SOURCE_REFS:
        raise ReviewedStrategyEpisodeAdmissionError("REVIEWED_STRATEGY_ADMISSION_SOURCE_REFS_INVALID")
    normalized_refs: list[str] = []
    for ref in refs:
        text = _text(ref, code="REVIEWED_STRATEGY_ADMISSION_SOURCE_REF_INVALID")
        if text not in normalized_refs:
            normalized_refs.append(text)
    item["source_refs"] = normalized_refs

    for key in (
        "human_review_approved",
        "verified_terminal_success",
        "semantic_effect_verified",
        "source_neutral",
    ):
        if item.get(key) is not True:
            raise ReviewedStrategyEpisodeAdmissionError(
                f"REVIEWED_STRATEGY_ADMISSION_{key.upper()}_REQUIRED"
            )
    for key in (
        "active_intent_fabricated",
        "dispatch_evidence_fabricated",
        "blueprint_mutated",
        "automatic_promotion_requested",
    ):
        if item.get(key) is not False:
            raise ReviewedStrategyEpisodeAdmissionError(
                f"REVIEWED_STRATEGY_ADMISSION_{key.upper()}_MUST_BE_FALSE"
            )
    return item


def build_reviewed_strategy_episode(
    admission_value: Any,
    *,
    snapshot_revision: int,
    completed_at_ns: int | None = None,
) -> dict[str, Any]:
    admission = normalize_reviewed_strategy_episode_admission(admission_value)
    if isinstance(snapshot_revision, bool) or not isinstance(snapshot_revision, int) or snapshot_revision < 0:
        raise ReviewedStrategyEpisodeAdmissionError("REVIEWED_STRATEGY_ADMISSION_SNAPSHOT_REVISION_INVALID")

    source_kind = admission["source_kind"]
    artifact_hash = admission["strategy_artifact_hash"]
    identity_payload = {
        "source_kind": source_kind,
        "source_subject_id": admission["source_subject_id"],
        "source_subject_hash": admission["source_subject_hash"],
        "review_id": admission["review_id"],
        "review_revision": admission["review_revision"],
        "strategy_artifact_hash": artifact_hash,
        "run_ref": admission["run_ref"],
    }
    episode_digest = _semantic_hash(identity_payload)[7:39]
    artifact_digest = artifact_hash[7:39]
    return {
        "schema": STRATEGY_EPISODE_SCHEMA,
        "episode_id": f"reviewed.strategy.episode.{episode_digest}",
        "memory_scope_id": f"{REVIEWED_STRATEGY_MEMORY_SCOPE_PREFIX}:{source_kind}",
        "strategy_set_revision": REVIEWED_STRATEGY_IDENTITY_REVISION,
        "strategy_id": f"reviewed.strategy.artifact.{artifact_digest}",
        "verified": True,
        "success": True,
        "duration_ms": 0,
        "dispatch_issued": False,
        "downstream_admitted": False,
        "binding_consumed": False,
        "stable_window_ms": 0,
        "minimum_stable_window_ms": 0,
        "user_correction_detected": True,
        "immediate_target_loss": False,
        "completed_at_ns": int(time.monotonic_ns() if completed_at_ns is None else completed_at_ns),
        "snapshot_revision": snapshot_revision,
        "source_neutral_reviewed_episode": True,
        "reviewed_episode_admission_schema": REVIEWED_STRATEGY_EPISODE_ADMISSION_SCHEMA,
        "reviewed_episode_admission_contract": REVIEWED_STRATEGY_EPISODE_ADMISSION_CONTRACT,
        "reviewed_source_kind": source_kind,
        "reviewed_source_subject_id": admission["source_subject_id"],
        "reviewed_source_subject_hash": admission["source_subject_hash"],
        "review_id": admission["review_id"],
        "review_revision": admission["review_revision"],
        "strategy_artifact_ref": admission["strategy_artifact_ref"],
        "strategy_artifact_hash": artifact_hash,
        "source_refs": deepcopy(admission["source_refs"]),
        "run_ref": admission["run_ref"],
        "human_review_approved": True,
        "verified_terminal_success": True,
        "semantic_effect_verified": True,
        "active_intent_fabricated": False,
        "dispatch_evidence_fabricated": False,
        "blueprint_mutated": False,
        "runner_wrote_memory": False,
        "automatic_promotion_performed": False,
    }


def _existing_commit_for_episode(snapshot: Mapping[str, Any], episode_id: str,
    expected_episode: Mapping[str, Any]) -> dict[str, Any] | None:
    matches = [
        deepcopy(dict(item))
        for item in list(snapshot.get("commit_receipts", []) or [])
        if isinstance(item, Mapping) and str(item.get("episode_id", "") or "") == episode_id
    ]
    if len(matches) > 1:
        raise ReviewedStrategyEpisodeAdmissionError("REVIEWED_STRATEGY_ADMISSION_DUPLICATE_COMMIT_RECEIPTS")
    if not matches:
        return None
    episodes = [dict(item) for item in snapshot.get("episodes", []) if item.get("episode_id") == episode_id]
    def identity(item):
        return {k: v for k, v in item.items() if k not in {"completed_at_ns", "snapshot_revision"}}
    if (len(episodes) != 1 or identity(episodes[0]) != identity(expected_episode)
        or matches[0].get("ok") is not True or matches[0].get("committed") is not True):
        raise ReviewedStrategyEpisodeAdmissionError("REVIEWED_STRATEGY_EXACT_EPISODE_CONFLICT")
    return matches[0]


def admit_reviewed_strategy_episode(
    memory_store: Any,
    admission_value: Any,
    *,
    expected_revision: int,
    completed_at_ns: int | None = None,
    review_owner: Any = None,
) -> dict[str, Any]:
    admission = normalize_reviewed_strategy_episode_admission(admission_value)
    revalidate = getattr(review_owner, "revalidate_reviewed_admission", None)
    if not callable(revalidate):
        raise ReviewedStrategyEpisodeAdmissionError("REVIEWED_STRATEGY_REVIEW_OWNER_REQUIRED")
    terminal_learning_evidence = revalidate(admission)
    from automation_studio.action_effect_verification import terminal_receipt_truth
    if not isinstance(terminal_learning_evidence, Mapping) or not terminal_receipt_truth(
        terminal_learning_evidence.get("canonical_terminal_receipt") or {},
        postcondition_verification=terminal_learning_evidence.get("postcondition_verification"))["verified_learning_eligible"]:
        raise ReviewedStrategyEpisodeAdmissionError("REVIEWED_STRATEGY_FORMAL_TERMINAL_EVIDENCE_REQUIRED")
    snapshot_fn = getattr(memory_store, "snapshot", None)
    cas_fn = getattr(memory_store, "compare_and_swap_commit", None)
    if not callable(snapshot_fn) or not callable(cas_fn):
        raise ReviewedStrategyEpisodeAdmissionError("REVIEWED_STRATEGY_MEMORY_AUTHORITY_REQUIRED")
    if isinstance(expected_revision, bool) or not isinstance(expected_revision, int) or expected_revision < 0:
        raise ReviewedStrategyEpisodeAdmissionError("REVIEWED_STRATEGY_ADMISSION_EXPECTED_REVISION_INVALID")

    episode = build_reviewed_strategy_episode(
        admission_value,
        snapshot_revision=expected_revision,
        completed_at_ns=completed_at_ns,
    )
    episode["terminal_learning_evidence"] = deepcopy(dict(terminal_learning_evidence))
    episode_id = str(episode["episode_id"])
    before = dict(snapshot_fn() or {})
    existing = _existing_commit_for_episode(before, episode_id, episode)
    if existing is not None:
        return {
            "schema": REVIEWED_STRATEGY_EPISODE_RESULT_SCHEMA,
            "contract": REVIEWED_STRATEGY_EPISODE_ADMISSION_CONTRACT,
            "ok": True,
            "changed": False,
            "idempotent": True,
            "episode": deepcopy(episode),
            "commit_receipt": existing,
            "observed_revision": int(before.get("revision", 0) or 0),
            "strategy_memory_mutated": False,
            "active_intent_fabricated": False,
            "dispatch_evidence_fabricated": False,
            "automatic_promotion_performed": False,
        }

    revalidate(admission)
    commit = dict(
        cas_fn(
            episode,
            expected_revision=expected_revision,
            max_history_per_signature=64,
            optimization_policy=None,
        )
        or {}
    )
    if commit.get("ok") is True and commit.get("committed") is True:
        if commit.get("schema") != STRATEGY_MEMORY_COMMIT_RECEIPT_SCHEMA:
            raise ReviewedStrategyEpisodeAdmissionError("REVIEWED_STRATEGY_ADMISSION_COMMIT_RECEIPT_INVALID")
        return {
            "schema": REVIEWED_STRATEGY_EPISODE_RESULT_SCHEMA,
            "contract": REVIEWED_STRATEGY_EPISODE_ADMISSION_CONTRACT,
            "ok": True,
            "changed": True,
            "idempotent": False,
            "episode": deepcopy(episode),
            "commit_receipt": deepcopy(commit),
            "observed_revision": int(commit.get("committed_revision", expected_revision + 1) or 0),
            "strategy_memory_mutated": True,
            "active_intent_fabricated": False,
            "dispatch_evidence_fabricated": False,
            "automatic_promotion_performed": False,
        }

    # A concurrent exact retry may have won the CAS between the initial snapshot
    # and our write.  Re-read and accept only the exact same deterministic episode.
    after = dict(snapshot_fn() or {})
    existing = _existing_commit_for_episode(after, episode_id, episode)
    if existing is not None:
        return {
            "schema": REVIEWED_STRATEGY_EPISODE_RESULT_SCHEMA,
            "contract": REVIEWED_STRATEGY_EPISODE_ADMISSION_CONTRACT,
            "ok": True,
            "changed": False,
            "idempotent": True,
            "episode": deepcopy(episode),
            "commit_receipt": existing,
            "observed_revision": int(after.get("revision", 0) or 0),
            "strategy_memory_mutated": False,
            "active_intent_fabricated": False,
            "dispatch_evidence_fabricated": False,
            "automatic_promotion_performed": False,
        }

    return {
        "schema": REVIEWED_STRATEGY_EPISODE_RESULT_SCHEMA,
        "contract": REVIEWED_STRATEGY_EPISODE_ADMISSION_CONTRACT,
        "ok": False,
        "changed": False,
        "idempotent": False,
        "episode": deepcopy(episode),
        "commit_receipt": deepcopy(commit),
        "observed_revision": int(after.get("revision", before.get("revision", 0)) or 0),
        "error_code": str(commit.get("error_code", "") or "REVIEWED_STRATEGY_ADMISSION_COMMIT_FAILED"),
        "strategy_memory_mutated": False,
        "active_intent_fabricated": False,
        "dispatch_evidence_fabricated": False,
        "automatic_promotion_performed": False,
    }


__all__ = [
    "REVIEWED_STRATEGY_EPISODE_ADMISSION_SCHEMA",
    "REVIEWED_STRATEGY_EPISODE_ADMISSION_CONTRACT",
    "REVIEWED_STRATEGY_EPISODE_RESULT_SCHEMA",
    "REVIEWED_STRATEGY_MEMORY_SCOPE_PREFIX",
    "REVIEWED_STRATEGY_IDENTITY_REVISION",
    "ReviewedStrategyEpisodeAdmissionError",
    "normalize_reviewed_strategy_episode_admission",
    "build_reviewed_strategy_episode",
    "admit_reviewed_strategy_episode",
]
