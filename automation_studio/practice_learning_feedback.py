from __future__ import annotations

"""LF1 source-aware learning feedback adapters for AutonomousPracticeEpisode.

LF1 deliberately does *not* turn practice into capability truth.  It reads the
append-only AP2 evidence source and projects three bounded, review-oriented
candidate families:

* recurrence evidence across independent PracticeSessions;
* hard-sample candidates from explicit practice failures;
* strategy candidates from repeated perception-backed canonical successes.

All projections are derived from AP2 source records.  This module does not write
StrategyMemory, TrainingDatasetProject, LearnedCapability registries, Blueprints,
RuntimePlan, Runner or InputOwnership.  A single successful practice episode is
therefore never sufficient to promote or install anything.
"""

from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
import math
import time
from typing import Any, Mapping, Sequence

from automation_studio.autonomous_practice_episode import (
    AUTONOMOUS_PRACTICE_EPISODE_SCHEMA,
    AUTONOMOUS_PRACTICE_SOURCE_CLASS,
    OUTCOME_FAILURE,
    OUTCOME_NO_ACTION,
    OUTCOME_SUCCESS,
    AutonomousPracticeEpisodeEvidenceStore,
    validate_autonomous_practice_episode,
)
from automation_studio.identity_memory_repository import deep_freeze, deep_thaw, sha256_payload, stable_text


PRACTICE_LEARNING_FEEDBACK_SCHEMA = "practice_learning_feedback_snapshot_v0_1"
PRACTICE_LEARNING_FEEDBACK_CONTRACT = (
    "source_aware_readonly_adapter_from_autonomous_practice_episode_to_independent_session_recurrence_"
    "hard_sample_candidate_and_strategy_candidate_review_required_single_success_never_promotes_"
    "no_strategy_memory_write_no_training_dataset_mutation_no_capability_admission_no_blueprint_runtimeplan_"
    "runner_inputownership_or_direct_input_authority_v0_1"
)
PRACTICE_RECURRENCE_CANDIDATE_SCHEMA = "practice_recurrence_candidate_v0_1"
PRACTICE_HARD_SAMPLE_CANDIDATE_SCHEMA = "practice_hard_sample_candidate_v0_1"
PRACTICE_STRATEGY_CANDIDATE_SCHEMA = "practice_strategy_candidate_v0_1"
PRACTICE_LEARNING_FEEDBACK_STATUS_SCHEMA = "practice_learning_feedback_status_v0_1"
PRACTICE_LEARNING_FEEDBACK_QUERY_SCHEMA = "practice_learning_feedback_query_v0_1"
CAPABILITY_EXPERIENCE_RANKING_SCHEMA = "capability_experience_ranking_v0_1"
CAPABILITY_EXPERIENCE_RANKING_CONTRACT = (
    "readonly_verified_ap2_and_strategy_memory_exact_revision_ranking_"
    "bounded_decay_transient_reexploration_no_permanent_ban_no_mutation_or_execution_authority_v0_1"
)
TACTICAL_MATCH_RANKING_SCHEMA = "tactical_match_strategy_ranking_v0_1"
TACTICAL_MATCH_RANKING_CONTRACT = (
    "readonly_verified_cross_match_strategy_ranking_and_opponent_prior_calibration_"
    "requires_verified_match_truth_and_confirmed_release_no_permanent_ban_no_execution_authority_v0_1"
)

FEEDBACK_RECURRENCE = "recurrence"
FEEDBACK_HARD_SAMPLE = "hard_sample"
FEEDBACK_STRATEGY_CANDIDATE = "strategy_candidate"
FEEDBACK_KINDS = frozenset({FEEDBACK_RECURRENCE, FEEDBACK_HARD_SAMPLE, FEEDBACK_STRATEGY_CANDIDATE})

MIN_INDEPENDENT_SESSIONS_FOR_RECURRENCE = 2
MIN_INDEPENDENT_SESSIONS_FOR_STRATEGY_CANDIDATE = 2
MAX_QUERY_LIMIT = 1000
DEFAULT_EXPERIENCE_MAX_AGE_MS = 7 * 24 * 60 * 60 * 1000
DEFAULT_TRANSIENT_FAILURE_REEXPLORE_MS = 24 * 60 * 60 * 1000


class PracticeLearningFeedbackError(ValueError):
    pass


def _id(prefix: str, payload: Any, *, length: int = 32) -> str:
    digest = sha256(sha256_payload(payload).encode("utf-8")).hexdigest()
    return f"{prefix}.{digest[:length]}"


def _capability_ids(episode: Mapping[str, Any]) -> tuple[str, ...]:
    proposal = episode.get("proposal") if isinstance(episode.get("proposal"), Mapping) else {}
    values = proposal.get("capability_ids", []) if isinstance(proposal, Mapping) else []
    result = sorted({stable_text(item) for item in list(values or []) if stable_text(item)})
    return tuple(result)


def _learning_signature(episode: Mapping[str, Any]) -> dict[str, Any]:
    environment = episode.get("environment") if isinstance(episode.get("environment"), Mapping) else {}
    return {
        "goal_spec_id": stable_text(episode.get("goal_spec_id")),
        "goal_spec_hash": stable_text(episode.get("goal_spec_hash")),
        "goal_intent": stable_text(episode.get("goal_intent")),
        "composition_family": stable_text(episode.get("composition_family")),
        "side_effect_policy": stable_text(episode.get("side_effect_policy")),
        "target_profile_id": stable_text(environment.get("target_profile_id")),
        "capability_ids": list(_capability_ids(episode)),
    }


def _signature_id(signature: Mapping[str, Any]) -> str:
    return _id("practice.learning.signature", dict(signature), length=24)


def _source_ref(episode: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "source_class": AUTONOMOUS_PRACTICE_SOURCE_CLASS,
        "episode_id": stable_text(episode.get("episode_id")),
        "episode_content_hash": stable_text(episode.get("content_hash")),
        "session_id": stable_text(episode.get("session_id")),
        "attempt_sequence": int(episode.get("attempt_sequence", 0) or 0),
        "terminal_at_ms": int(episode.get("terminal_at_ms", 0) or 0),
    }


def _canonical_success_eligible(episode: Mapping[str, Any]) -> bool:
    """Only V4.501+ perception-backed AP2 success may support positive learning.

    Legacy v0.1 AP2 records remain durable/readable evidence, but their historical
    success label meant canonical execution success rather than proven world-state
    success.  They therefore cannot silently become positive recurrence/strategy
    support under the stronger V4.501 semantics.
    """

    outcome = episode.get("outcome") if isinstance(episode.get("outcome"), Mapping) else {}
    run = episode.get("canonical_run") if isinstance(episode.get("canonical_run"), Mapping) else {}
    environment = episode.get("environment") if isinstance(episode.get("environment"), Mapping) else {}
    postcondition = episode.get("postcondition") if isinstance(episode.get("postcondition"), Mapping) else {}
    run_id = stable_text(run.get("run_id"))
    from automation_studio.action_effect_verification import terminal_receipt_truth
    receipt = run.get("terminal_receipt") or {}
    proof = postcondition.get("verification") or {}
    return bool(
        stable_text(episode.get("schema")) == AUTONOMOUS_PRACTICE_EPISODE_SCHEMA
        and stable_text(outcome.get("class")) == OUTCOME_SUCCESS
        and run_id
        and stable_text(run.get("lifecycle_state")) == "SUCCEEDED"
        and stable_text(run.get("result_hash")).startswith("sha256:")
        and stable_text(run.get("receipt_hash")).startswith("sha256:")
        and postcondition.get("observed") is True
        and postcondition.get("fresh_observation") is True
        and stable_text(postcondition.get("source_run_id")) == run_id
        and stable_text(postcondition.get("verification_hash")).startswith("sha256:")
        and stable_text(environment.get("after_scene_hash")).startswith("sha256:")
        and _capability_ids(episode)
        and isinstance(receipt, Mapping) and isinstance(proof, Mapping)
        and receipt.get("run_id") == run_id
        and run.get("receipt_hash") == sha256_payload(receipt)
        and postcondition.get("verification_hash") == sha256_payload(proof)
        and terminal_receipt_truth(receipt, postcondition_verification=proof)["verified_learning_eligible"]
    )


def _canonical_failure_eligible(episode: Mapping[str, Any]) -> bool:
    """Only clean canonical runs with causal rejection or verified failure inform negative ranking.

    Unverified runs, uncertain observations, cancellations, human takeovers,
    emergency stops, and unconfirmed terminal input releases are excluded.
    """

    if stable_text(episode.get("schema")) != AUTONOMOUS_PRACTICE_EPISODE_SCHEMA:
        return False
    outcome = episode.get("outcome") if isinstance(episode.get("outcome"), Mapping) else {}
    if stable_text(outcome.get("class")) != OUTCOME_FAILURE:
        return False
    run = episode.get("canonical_run") if isinstance(episode.get("canonical_run"), Mapping) else {}
    run_id = stable_text(run.get("run_id"))
    receipt = run.get("terminal_receipt")
    if not run_id or not isinstance(receipt, Mapping) or receipt.get("run_id") != run_id:
        return False
    if run.get("receipt_hash") != sha256_payload(receipt):
        return False
    postcondition = episode.get("postcondition") if isinstance(episode.get("postcondition"), Mapping) else {}
    raw_proof = postcondition.get("verification")
    proof = raw_proof if isinstance(raw_proof, Mapping) and raw_proof else None
    if proof is not None and postcondition.get("verification_hash") != sha256_payload(proof):
        return False
    from automation_studio.action_effect_verification import terminal_receipt_truth

    truth = terminal_receipt_truth(receipt, postcondition_verification=proof)
    if truth["body_clean"] is not True or truth["interrupted"] is not False:
        return False
    return truth["effect_state"] == "REJECTED" or truth["run_state"] == "failed"


def _entry_keys(episode: Mapping[str, Any]) -> tuple[str, ...]:
    proposal = episode.get("proposal") if isinstance(episode.get("proposal"), Mapping) else {}
    raw = proposal.get("capability_entry_keys")
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        return ()
    result: list[str] = []
    for item in raw:
        key = stable_text(item)
        if "@" in key:
            cap_id, rev = key.split("@", 1)
            if cap_id.strip() and rev.strip() and key not in result:
                result.append(key)
    return tuple(result)


def _median_int(values: Sequence[int]) -> float | None:
    if not values:
        return None
    ordered = sorted(int(v) for v in values)
    mid = len(ordered) // 2
    if len(ordered) % 2 == 1:
        return float(ordered[mid])
    return (ordered[mid - 1] + ordered[mid]) / 2.0


_VOLATILE_CONTEXT_PREFIXES = (
    "perception",
    "frame_manifest",
    "observation_manifest",
    "fresh",
    "observed_at",
    "captured_at",
    "expires_at",
    "timestamp",
    "sequence",
    "noise",
    "coordinate_space",
    "source_",
    "window_",
    "frame_",
    "run_",
    "evidence_id",
)

_ENVELOPE_TOP_KEYS = frozenset({
    "schema",
    "schema_version",
    "contract",
    "observation_id",
    "expires_at_ms",
    "observations",
    "perception",
    "temporal_scene",
    "coordinate_reference",
    "evidence_ids",
    "entities",
    "entity_counts_by_id",
    "capture_source_id",
    "observer_profile_id",
    "source_id",
    "target_profile_id",
})

_PRIORITY_STATE_ROOTS = (
    "ui",
    "facts",
    "measurements",
    "scene_context",
    "scene_id",
    "room_id",
    "phase_id",
    "ui_state",
    "entity_counts",
)


def extract_scene_context_features(
    scene_state: Mapping[str, Any] | None,
    *,
    max_keys: int = 32,
) -> dict[str, Any]:
    """Extract compact, deterministic state features from SceneState for contextual ranking.

    Prioritizes semantic state roots (ui/facts/measurements/scene_context) and excludes
    protocol envelopes, raw observer telemetry, timestamps, and frame IDs so real
    UnifiedPerceptionEngine SceneStates preserve state-discriminating signals cleanly.
    """

    if not isinstance(scene_state, Mapping) or max_keys <= 0:
        return {}
    features: dict[str, Any] = {}

    def _emit(full: str, val: Any, depth: int) -> None:
        if val is None or len(features) >= max_keys:
            return
        if isinstance(val, Mapping):
            _walk(val, full, depth + 1)
        elif isinstance(val, bool):
            features[full] = val
        elif isinstance(val, int):
            features[full] = val
        elif isinstance(val, float) and math.isfinite(val):
            features[full] = round(val, 2)
        elif isinstance(val, str):
            text = val.strip()
            if text and len(text) <= 64 and not text.startswith("sha256:"):
                features[full] = text

    def _walk(node: Mapping[str, Any], prefix: str, depth: int) -> None:
        if depth > 4 or len(features) >= max_keys:
            return
        for raw_key in sorted(node.keys(), key=str):
            if len(features) >= max_keys:
                return
            key = stable_text(raw_key)
            if not key or key.startswith("_"):
                continue
            low = key.lower()
            if any(low == p or low.startswith(p) for p in _VOLATILE_CONTEXT_PREFIXES):
                continue
            full = f"{prefix}.{key}" if prefix else key
            _emit(full, node[raw_key], depth)

    ordered_top_keys: list[str] = [k for k in _PRIORITY_STATE_ROOTS if k in scene_state]
    for raw_key in sorted(scene_state.keys(), key=str):
        key = stable_text(raw_key)
        if not key or key.startswith("_") or key in _ENVELOPE_TOP_KEYS or key in ordered_top_keys:
            continue
        low = key.lower()
        if any(low == p or low.startswith(p) for p in _VOLATILE_CONTEXT_PREFIXES):
            continue
        val = scene_state[raw_key]
        if key == "navigation" and isinstance(val, Mapping) and not val.get("target_id") and not val.get("target_track_id"):
            continue
        if key == "player" and isinstance(val, Mapping) and not val.get("position") and not val.get("facing_x"):
            continue
        ordered_top_keys.append(key)

    for key in ordered_top_keys:
        if len(features) >= max_keys:
            break
        _emit(key, scene_state[key], 0)
    return features


def _context_similarity_weight(
    current_context: Mapping[str, Any],
    episode_context: Mapping[str, Any] | None,
) -> tuple[float, bool]:
    """Return (weight in [0.05, 1.0], exact_overlap_matched)."""
    if not current_context:
        return 1.0, False
    if not isinstance(episode_context, Mapping) or not episode_context:
        return 0.5, False
    common = [k for k in current_context if k in episode_context]
    if not common:
        return 0.5, False
    matches = sum(1 for k in common if episode_context[k] == current_context[k])
    mismatches = len(common) - matches
    sim = matches / len(common)
    return round(0.05 + 0.95 * (sim * sim) * (0.35 ** mismatches), 6), mismatches == 0


@dataclass(frozen=True, slots=True)
class _ScoringEvidence:
    keys: tuple[str, ...]
    target: str
    intent: str
    terminal_ms: int
    success: bool
    duration: int | None
    run_id: str
    episode_id: str
    context: Mapping[str, Any] | None


def _scoring_evidence(raw):
    """Extract immutable facts only. Age, scene similarity and exploration stay live."""
    keys = _entry_keys(raw)
    if not keys:
        return None
    success = _canonical_success_eligible(raw)
    if not success and not _canonical_failure_eligible(raw):
        return None
    env = raw.get("environment") or {}
    duration = raw.get("duration_ms")
    ctx = env.get("context_features")
    return _ScoringEvidence(
        keys, stable_text(env.get("target_profile_id")), stable_text(raw.get("goal_intent")),
        int(raw.get("terminal_at_ms", 0) or 0), success,
        duration if type(duration) is int and duration >= 0 else None,
        stable_text(raw["canonical_run"]["run_id"]), stable_text(raw.get("episode_id")),
        deep_freeze(ctx) if isinstance(ctx, Mapping) else None,
    )


def project_capability_experience_scores(
    *,
    practice_episodes: Sequence[Mapping[str, Any] | _ScoringEvidence | None] = (),
    strategy_memory_snapshot: Mapping[str, Any] | None = None,
    target_profile_id: str = "",
    goal_intent: str = "",
    current_context_features: Mapping[str, Any] | None = None,
    current_belief_posteriors: Mapping[str, float] | None = None,
    exploration_bonus: float = 0.0,
    now_ms: int | None = None,
    max_evidence_age_ms: int = DEFAULT_EXPERIENCE_MAX_AGE_MS,
    transient_failure_reexplore_ms: int = DEFAULT_TRANSIENT_FAILURE_REEXPLORE_MS,
) -> dict[str, Any]:
    """Build read-only, exact-revision (optionally context-conditioned) experience scores.

    Supports both global O-series reliability/speed ranking and Contextual Bandit /
    UCB1 state-conditioned ranking over verified AP2 + StrategyMemory evidence.
    Capabilities are never banned, removed, or mutated; new revisions start neutral.
    """

    current_ms = int(time.time() * 1000) if now_ms is None else int(now_ms)
    max_age = max(0, int(max_evidence_age_ms))
    reexplore_age = max(0, int(transient_failure_reexplore_ms))
    ucb_c = max(0.0, float(exploration_bonus or 0.0))
    wanted_target = stable_text(target_profile_id)
    wanted_intent = stable_text(goal_intent)
    merged_context: dict[str, Any] = dict(current_context_features or {})
    if isinstance(current_belief_posteriors, Mapping) and current_belief_posteriors:
        best_h = max(
            ((stable_text(k), float(v)) for k, v in current_belief_posteriors.items() if stable_text(k)),
            key=lambda item: item[1],
            default=("", 0.0),
        )
        if best_h[0] and best_h[1] >= 0.5:
            merged_context["belief.leading"] = best_h[0]

    buckets: dict[str, dict[str, Any]] = {}
    seen_runs_per_key: dict[str, set[str]] = {}
    considered_ap2 = 0
    ignored_ap2 = 0
    considered_strategy = 0
    ignored_strategy = 0

    def _bucket(entry_key: str) -> dict[str, Any]:
        row = buckets.get(entry_key)
        if row is None:
            cap_id, rev = entry_key.split("@", 1)
            row = {
                "entry_key": entry_key,
                "capability_id": cap_id,
                "revision": rev,
                "verified_successes": 0,
                "verified_failures": 0,
                "weighted_successes": 0.0,
                "weighted_failures": 0.0,
                "context_matched_episodes": 0,
                "success_durations_ms": [],
                "last_terminal_at_ms": 0,
                "source_episode_ids": [],
                "sources": set(),
            }
            buckets[entry_key] = row
        return row

    def _record_observation(
        entry_key: str,
        *,
        success: bool,
        weight: float,
        context_matched: bool,
        duration_ms: int | None,
        terminal_at_ms: int,
        run_id: str,
        episode_id: str,
        source: str,
    ) -> None:
        if run_id:
            seen = seen_runs_per_key.setdefault(entry_key, set())
            if run_id in seen:
                return
            seen.add(run_id)
        row = _bucket(entry_key)
        if success:
            row["verified_successes"] += 1
            row["weighted_successes"] += float(weight)
            if duration_ms is not None and duration_ms >= 0:
                row["success_durations_ms"].append(int(duration_ms))
        else:
            row["verified_failures"] += 1
            row["weighted_failures"] += float(weight)
        if context_matched:
            row["context_matched_episodes"] += 1
        if terminal_at_ms > row["last_terminal_at_ms"]:
            row["last_terminal_at_ms"] = terminal_at_ms
        if episode_id and episode_id not in row["source_episode_ids"]:
            row["source_episode_ids"].append(episode_id)
            if len(row["source_episode_ids"]) > 16:
                row["source_episode_ids"] = row["source_episode_ids"][-16:]
        row["sources"].add(source)

    for raw in practice_episodes or ():
        evidence = _scoring_evidence(deep_thaw(raw)) if isinstance(raw, Mapping) else raw
        if not isinstance(evidence, _ScoringEvidence):
            ignored_ap2 += 1
            continue
        ep_target = evidence.target
        if wanted_target and ep_target and ep_target != wanted_target:
            ignored_ap2 += 1
            continue
        ep_intent = evidence.intent
        if wanted_intent and ep_intent and ep_intent != wanted_intent:
            ignored_ap2 += 1
            continue
        terminal_at_ms = evidence.terminal_ms
        if max_age > 0 and terminal_at_ms > 0 and (current_ms - terminal_at_ms) > max_age:
            ignored_ap2 += 1
            continue
        considered_ap2 += 1
        weight, ctx_matched = _context_similarity_weight(merged_context, evidence.context)
        for key in evidence.keys:
            _record_observation(
                key,
                success=evidence.success,
                weight=weight,
                context_matched=ctx_matched,
                duration_ms=evidence.duration,
                terminal_at_ms=terminal_at_ms,
                run_id=evidence.run_id,
                episode_id=evidence.episode_id,
                source="ap2",
            )

    if isinstance(strategy_memory_snapshot, Mapping):
        for raw in list(strategy_memory_snapshot.get("episodes", []) or []):
            if not isinstance(raw, Mapping):
                ignored_strategy += 1
                continue
            if raw.get("verified") is not True or raw.get("user_correction_detected") is True:
                ignored_strategy += 1
                continue
            outcome_label = stable_text(raw.get("outcome"))
            if outcome_label == "verified_success" and raw.get("success") is True:
                is_success = True
            elif outcome_label == "verified_failure" and raw.get("success") is False:
                is_success = False
            else:
                ignored_strategy += 1
                continue
            if raw.get("episode_kind") == "bandit_parameter_trial":
                ignored_strategy += 1
                continue
            strategy_id = stable_text(raw.get("strategy_id"))
            revision = stable_text(raw.get("strategy_set_revision"))
            if not strategy_id or not revision or ":g3:" in revision:
                ignored_strategy += 1
                continue
            completed_at_ns = int(raw.get("completed_at_ns", 0) or 0)
            terminal_at_ms = completed_at_ns // 1_000_000 if completed_at_ns > 0 else int(raw.get("terminal_at_ms", 0) or 0)
            if max_age > 0 and terminal_at_ms > 0 and (current_ms - terminal_at_ms) > max_age:
                ignored_strategy += 1
                continue
            considered_strategy += 1
            entry_key = f"{strategy_id}@{revision}"
            run_id = stable_text(raw.get("run_id"))
            episode_id = stable_text(raw.get("episode_id"))
            raw_dur = raw.get("duration_ms")
            dur_ms = int(raw_dur) if isinstance(raw_dur, int) and not isinstance(raw_dur, bool) and raw_dur >= 0 else None
            sm_weight = 0.5 if merged_context else 1.0
            _record_observation(
                entry_key,
                success=is_success,
                weight=sm_weight,
                context_matched=False,
                duration_ms=dur_ms,
                terminal_at_ms=terminal_at_ms,
                run_id=run_id,
                episode_id=episode_id,
                source="strategy_memory",
            )

    total_weighted_obs = sum(
        float(row["weighted_successes"]) + float(row["weighted_failures"])
        for row in buckets.values()
    )
    scores: dict[str, dict[str, Any]] = {}
    for entry_key in sorted(buckets):
        row = buckets[entry_key]
        succ = int(row["verified_successes"])
        fail = int(row["verified_failures"])
        w_succ = float(row["weighted_successes"])
        w_fail = float(row["weighted_failures"])
        last_ts = int(row["last_terminal_at_ms"])
        reexplore_eligible = bool(
            succ == 0
            and fail == 1
            and reexplore_age > 0
            and last_ts > 0
            and (current_ms - last_ts) >= reexplore_age
        )
        base_reliability = 0.5 if reexplore_eligible else round((w_succ + 1.0) / (w_succ + w_fail + 2.0), 6)
        ucb_bonus = (
            round(ucb_c * math.sqrt(math.log(max(1.0, total_weighted_obs) + 1.0) / (w_succ + w_fail + 1.0)), 6)
            if ucb_c > 0.0
            else 0.0
        )
        effective_reliability = round(min(1.0, base_reliability + ucb_bonus), 6) if ucb_bonus > 0.0 else base_reliability
        median_ms = _median_int(row["success_durations_ms"])
        scores[entry_key] = {
            "entry_key": entry_key,
            "capability_id": row["capability_id"],
            "revision": row["revision"],
            "verified_successes": succ,
            "verified_failures": fail,
            "weighted_successes": round(w_succ, 6),
            "weighted_failures": round(w_fail, 6),
            "context_matched_episodes": int(row["context_matched_episodes"]),
            "reliability_score": effective_reliability,
            "base_reliability_score": base_reliability,
            "ucb_bonus": ucb_bonus,
            "median_duration_ms": median_ms,
            "last_terminal_at_ms": last_ts,
            "reexplore_eligible": reexplore_eligible,
            "sources": sorted(row["sources"]),
            "source_episode_ids": list(row["source_episode_ids"]),
        }

    return {
        "schema": CAPABILITY_EXPERIENCE_RANKING_SCHEMA,
        "contract": CAPABILITY_EXPERIENCE_RANKING_CONTRACT,
        "now_ms": current_ms,
        "max_evidence_age_ms": max_age,
        "transient_failure_reexplore_ms": reexplore_age,
        "target_profile_id": wanted_target,
        "goal_intent": wanted_intent,
        "context_conditioned": bool(merged_context),
        "exploration_bonus": ucb_c,
        "scores": scores,
        "scored_entry_count": len(scores),
        "considered_ap2_episodes": considered_ap2,
        "ignored_ap2_episodes": ignored_ap2,
        "considered_strategy_episodes": considered_strategy,
        "ignored_strategy_episodes": ignored_strategy,
        "read_only": True,
        "permanent_ban_allowed": False,
        "strategy_memory_mutated": False,
        "capability_registry_mutated": False,
        "execution_authority": False,
    }


def _hard_sample_stage(episode: Mapping[str, Any]) -> str:
    run = episode.get("canonical_run") if isinstance(episode.get("canonical_run"), Mapping) else {}
    blueprint = episode.get("blueprint") if isinstance(episode.get("blueprint"), Mapping) else {}
    proposal = episode.get("proposal") if isinstance(episode.get("proposal"), Mapping) else {}
    postcondition = episode.get("postcondition") if isinstance(episode.get("postcondition"), Mapping) else {}
    if stable_text(run.get("run_id")):
        if (
            stable_text(episode.get("schema")) == AUTONOMOUS_PRACTICE_EPISODE_SCHEMA
            and stable_text(run.get("lifecycle_state")) == "SUCCEEDED"
            and (
                stable_text(postcondition.get("verification_ref"))
                or postcondition.get("fresh_observation") is True
            )
            and postcondition.get("observed") is not True
        ):
            return "post_action_postcondition_failure"
        return "canonical_execution_failure"
    if stable_text(blueprint.get("blueprint_ref")):
        return "pre_submission_or_admission_failure"
    if stable_text(proposal.get("proposal_ref")):
        return "semantic_or_materialization_failure"
    return "pre_action_environment_or_planning_failure"


class PracticeLearningFeedbackService:
    """Deterministic read-only LF1 projection over durable AP2 evidence."""

    execution_authority = False
    capability_promotion_authority = False
    strategy_memory_write_authority = False
    training_dataset_mutation_authority = False
    capability_admission_authority = False
    blueprint_authority = False
    runtime_plan_authority = False
    runner_authority = False
    input_ownership_authority = False
    direct_input_authority = False

    def __init__(self, episode_store: AutonomousPracticeEpisodeEvidenceStore) -> None:
        self._episodes = episode_store

    def _source_records(self) -> tuple[int, list[dict[str, Any]], str]:
        snapshot = self._episodes.snapshot()
        records: list[dict[str, Any]] = []
        for raw in snapshot.records:
            records.append(validate_autonomous_practice_episode(deep_thaw(raw)))
        records.sort(key=lambda item: (int(item.get("terminal_at_ms", 0) or 0), stable_text(item.get("episode_id"))))
        return int(snapshot.repository_revision), records, stable_text(snapshot.state_hash)

    @staticmethod
    def _group(records: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
        groups: dict[str, dict[str, Any]] = {}
        for episode in records:
            signature = _learning_signature(episode)
            signature_id = _signature_id(signature)
            bucket = groups.setdefault(signature_id, {"signature": signature, "episodes": []})
            bucket["episodes"].append(episode)
        return groups

    @staticmethod
    def _recurrence_candidates(groups: Mapping[str, Mapping[str, Any]]) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for signature_id, bucket in groups.items():
            signature = deepcopy(dict(bucket["signature"]))
            episodes = list(bucket["episodes"])
            for outcome_class in (OUTCOME_SUCCESS, OUTCOME_FAILURE, OUTCOME_NO_ACTION):
                support = [
                    item
                    for item in episodes
                    if (
                        _canonical_success_eligible(item)
                        if outcome_class == OUTCOME_SUCCESS
                        else stable_text((item.get("outcome") or {}).get("class")) == outcome_class
                    )
                ]
                sessions = sorted({stable_text(item.get("session_id")) for item in support if stable_text(item.get("session_id"))})
                if len(sessions) < MIN_INDEPENDENT_SESSIONS_FOR_RECURRENCE:
                    continue
                refs = [_source_ref(item) for item in support]
                items.append(
                    {
                        "schema": PRACTICE_RECURRENCE_CANDIDATE_SCHEMA,
                        "contract": PRACTICE_LEARNING_FEEDBACK_CONTRACT,
                        "feedback_kind": FEEDBACK_RECURRENCE,
                        "recurrence_candidate_id": _id(
                            "practice.recurrence",
                            {"signature_id": signature_id, "outcome_class": outcome_class},
                        ),
                        "learning_signature_id": signature_id,
                        "learning_signature": signature,
                        "outcome_class": outcome_class,
                        "support_count": len(support),
                        "independent_session_count": len(sessions),
                        "independent_session_ids": sessions,
                        "source_episodes": refs,
                        "source_episode_set_hash": sha256_payload(refs),
                        "minimum_independent_sessions": MIN_INDEPENDENT_SESSIONS_FOR_RECURRENCE,
                        "candidate_only": True,
                        "authoritative": False,
                        "capability_truth": False,
                        "human_or_verified_review_required": True,
                        "automatic_promotion_performed": False,
                    }
                )
        items.sort(key=lambda item: (item["learning_signature_id"], item["outcome_class"]))
        return items

    @staticmethod
    def _hard_sample_candidates(records: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for episode in records:
            outcome = episode.get("outcome") if isinstance(episode.get("outcome"), Mapping) else {}
            if stable_text(outcome.get("class")) != OUTCOME_FAILURE:
                continue
            environment = episode.get("environment") if isinstance(episode.get("environment"), Mapping) else {}
            run = episode.get("canonical_run") if isinstance(episode.get("canonical_run"), Mapping) else {}
            postcondition = episode.get("postcondition") if isinstance(episode.get("postcondition"), Mapping) else {}
            source = _source_ref(episode)
            items.append(
                {
                    "schema": PRACTICE_HARD_SAMPLE_CANDIDATE_SCHEMA,
                    "contract": PRACTICE_LEARNING_FEEDBACK_CONTRACT,
                    "feedback_kind": FEEDBACK_HARD_SAMPLE,
                    "hard_sample_candidate_id": _id(
                        "practice.hard.sample",
                        {"episode_id": source["episode_id"], "content_hash": source["episode_content_hash"]},
                    ),
                    "learning_signature_id": _signature_id(_learning_signature(episode)),
                    "learning_signature": _learning_signature(episode),
                    "source_episode": source,
                    "failure_reason": stable_text(outcome.get("reason")),
                    "failure_stage": _hard_sample_stage(episode),
                    "before_scene_ref": stable_text(environment.get("before_scene_ref")),
                    "before_scene_hash": stable_text(environment.get("before_scene_hash")),
                    "decision_scene_ref": stable_text(environment.get("decision_scene_ref")),
                    "decision_scene_hash": stable_text(environment.get("decision_scene_hash")),
                    "after_scene_ref": stable_text(environment.get("after_scene_ref")),
                    "after_scene_hash": stable_text(environment.get("after_scene_hash")),
                    "postcondition_verification_ref": stable_text(postcondition.get("verification_ref")),
                    "postcondition_verification_hash": stable_text(postcondition.get("verification_hash")),
                    "postcondition_observed": postcondition.get("observed") is True,
                    "postcondition_fresh_observation": postcondition.get("fresh_observation") is True,
                    "postcondition_source_run_id": stable_text(postcondition.get("source_run_id")),
                    "postcondition_evidence_refs": [
                        stable_text(item)
                        for item in list(postcondition.get("evidence_refs", []) or [])
                        if stable_text(item)
                    ],
                    "canonical_run_id": stable_text(run.get("run_id")),
                    "result_ref": stable_text(run.get("result_ref")),
                    "receipt_ref": stable_text(run.get("receipt_ref")),
                    "capability_ids": list(_capability_ids(episode)),
                    "authoritative": False,
                    "training_workbench_candidate": True,
                    "training_workbench_review_required": True,
                    "training_dataset_mutated": False,
                    "frame_or_annotation_materialization_required": True,
                    "capability_truth": False,
                    "automatic_promotion_performed": False,
                }
            )
        items.sort(key=lambda item: (item["source_episode"]["terminal_at_ms"], item["hard_sample_candidate_id"]))
        return items

    @staticmethod
    def _strategy_candidates(groups: Mapping[str, Mapping[str, Any]]) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for signature_id, bucket in groups.items():
            signature = deepcopy(dict(bucket["signature"]))
            episodes = list(bucket["episodes"])
            successes = [item for item in episodes if _canonical_success_eligible(item)]
            success_sessions = sorted({stable_text(item.get("session_id")) for item in successes if stable_text(item.get("session_id"))})
            if len(success_sessions) < MIN_INDEPENDENT_SESSIONS_FOR_STRATEGY_CANDIDATE:
                continue
            failures = [
                item
                for item in episodes
                if stable_text((item.get("outcome") or {}).get("class")) == OUTCOME_FAILURE
            ]
            no_actions = [
                item
                for item in episodes
                if stable_text((item.get("outcome") or {}).get("class")) == OUTCOME_NO_ACTION
            ]
            support_refs = [_source_ref(item) for item in successes]
            counterexample_refs = [_source_ref(item) for item in failures]
            no_action_refs = [_source_ref(item) for item in no_actions]
            items.append(
                {
                    "schema": PRACTICE_STRATEGY_CANDIDATE_SCHEMA,
                    "contract": PRACTICE_LEARNING_FEEDBACK_CONTRACT,
                    "feedback_kind": FEEDBACK_STRATEGY_CANDIDATE,
                    "strategy_candidate_id": _id("practice.strategy.candidate", {"signature_id": signature_id}),
                    "candidate_revision_hash": sha256_payload(
                        {
                            "support": support_refs,
                            "counterexamples": counterexample_refs,
                            "no_action": no_action_refs,
                        }
                    ),
                    "learning_signature_id": signature_id,
                    "learning_signature": signature,
                    "support_count": len(successes),
                    "independent_success_session_count": len(success_sessions),
                    "independent_success_session_ids": success_sessions,
                    "source_episodes": support_refs,
                    "counterexample_count": len(failures),
                    "counterexample_episodes": counterexample_refs,
                    "no_action_count": len(no_actions),
                    "no_action_episodes": no_action_refs,
                    "minimum_independent_sessions": MIN_INDEPENDENT_SESSIONS_FOR_STRATEGY_CANDIDATE,
                    "candidate_only": True,
                    "authoritative": False,
                    "capability_truth": False,
                    "verified_admission_required": True,
                    "human_review_required": True,
                    "strategy_memory_mutated": False,
                    "capability_registry_mutated": False,
                    "automatic_promotion_performed": False,
                }
            )
        items.sort(key=lambda item: item["strategy_candidate_id"])
        return items

    def _build(self) -> dict[str, Any]:
        source_revision, records, source_state_hash = self._source_records()
        groups = self._group(records)
        recurrence = self._recurrence_candidates(groups)
        hard_samples = self._hard_sample_candidates(records)
        strategies = self._strategy_candidates(groups)
        payload = {
            "schema": PRACTICE_LEARNING_FEEDBACK_SCHEMA,
            "contract": PRACTICE_LEARNING_FEEDBACK_CONTRACT,
            "source_class": AUTONOMOUS_PRACTICE_SOURCE_CLASS,
            "source_repository_revision": source_revision,
            "source_repository_state_hash": source_state_hash,
            "source_episode_count": len(records),
            "recurrence_candidates": recurrence,
            "hard_sample_candidates": hard_samples,
            "strategy_candidates": strategies,
            "recurrence_candidate_count": len(recurrence),
            "hard_sample_candidate_count": len(hard_samples),
            "strategy_candidate_count": len(strategies),
            "minimum_independent_sessions_for_recurrence": MIN_INDEPENDENT_SESSIONS_FOR_RECURRENCE,
            "minimum_independent_sessions_for_strategy_candidate": MIN_INDEPENDENT_SESSIONS_FOR_STRATEGY_CANDIDATE,
            "single_success_can_promote": False,
            "derived_projection_only": True,
            "restart_rebuild_from_ap2": True,
            "human_or_verified_admission_required": True,
            "strategy_memory_mutated": False,
            "training_dataset_mutated": False,
            "capability_registry_mutated": False,
            "automatic_promotion_performed": False,
            "execution_authority": False,
            "runtime_plan_authority": False,
            "runner_authority": False,
            "input_ownership_authority": False,
            "direct_input_authority": False,
        }
        payload["projection_hash"] = sha256_payload(payload)
        return payload

    def status(self) -> dict[str, Any]:
        try:
            snapshot = self._build()
            return {
                "schema": PRACTICE_LEARNING_FEEDBACK_STATUS_SCHEMA,
                "available": True,
                "source_class": AUTONOMOUS_PRACTICE_SOURCE_CLASS,
                "source_repository_revision": snapshot["source_repository_revision"],
                "source_episode_count": snapshot["source_episode_count"],
                "recurrence_candidate_count": snapshot["recurrence_candidate_count"],
                "hard_sample_candidate_count": snapshot["hard_sample_candidate_count"],
                "strategy_candidate_count": snapshot["strategy_candidate_count"],
                "single_success_can_promote": False,
                "derived_projection_only": True,
                "restart_rebuild_from_ap2": True,
                "strategy_memory_mutated": False,
                "training_dataset_mutated": False,
                "capability_registry_mutated": False,
                "automatic_promotion_performed": False,
                "execution_authority": False,
                "runtime_plan_authority": False,
                "runner_authority": False,
                "input_ownership_authority": False,
                "direct_input_authority": False,
            }
        except Exception as exc:
            return {
                "schema": PRACTICE_LEARNING_FEEDBACK_STATUS_SCHEMA,
                "available": False,
                "reason": "PRACTICE_LEARNING_FEEDBACK_SOURCE_UNAVAILABLE",
                "error": f"{type(exc).__name__}:{exc}",
                "source_class": AUTONOMOUS_PRACTICE_SOURCE_CLASS,
                "derived_projection_only": True,
                "execution_authority": False,
            }

    @staticmethod
    def _bounded_limit(limit: int) -> int:
        try:
            value = int(limit)
        except Exception as exc:
            raise PracticeLearningFeedbackError("PRACTICE_LEARNING_FEEDBACK_LIMIT_INVALID") from exc
        if value < 1:
            raise PracticeLearningFeedbackError("PRACTICE_LEARNING_FEEDBACK_LIMIT_INVALID")
        return min(MAX_QUERY_LIMIT, value)

    @staticmethod
    def _matches(item: Mapping[str, Any], *, goal_spec_id: str, capability_id: str) -> bool:
        signature = item.get("learning_signature") if isinstance(item.get("learning_signature"), Mapping) else {}
        if goal_spec_id and stable_text(signature.get("goal_spec_id")) != goal_spec_id:
            return False
        if capability_id:
            capabilities = {stable_text(value) for value in list(signature.get("capability_ids", []) or [])}
            if capability_id not in capabilities:
                return False
        return True

    def snapshot(self, *, limit: int = 200) -> dict[str, Any]:
        bounded = self._bounded_limit(limit)
        payload = self._build()
        for key in ("recurrence_candidates", "hard_sample_candidates", "strategy_candidates"):
            values = list(payload[key])
            payload[key] = values[-bounded:]
        payload["output_limit_per_family"] = bounded
        payload["read_only"] = True
        return payload

    def query(
        self,
        *,
        feedback_kind: str = "",
        goal_spec_id: str = "",
        capability_id: str = "",
        limit: int = 200,
    ) -> dict[str, Any]:
        kind = stable_text(feedback_kind)
        if kind and kind not in FEEDBACK_KINDS:
            raise PracticeLearningFeedbackError("PRACTICE_LEARNING_FEEDBACK_KIND_INVALID")
        goal = stable_text(goal_spec_id)
        capability = stable_text(capability_id)
        bounded = self._bounded_limit(limit)
        snapshot = self._build()
        selected: list[dict[str, Any]] = []
        families = (
            (FEEDBACK_RECURRENCE, snapshot["recurrence_candidates"]),
            (FEEDBACK_HARD_SAMPLE, snapshot["hard_sample_candidates"]),
            (FEEDBACK_STRATEGY_CANDIDATE, snapshot["strategy_candidates"]),
        )
        for family_kind, values in families:
            if kind and family_kind != kind:
                continue
            for item in values:
                if self._matches(item, goal_spec_id=goal, capability_id=capability):
                    selected.append(deepcopy(dict(item)))
        selected.sort(
            key=lambda item: (
                stable_text(item.get("feedback_kind")),
                stable_text(item.get("recurrence_candidate_id") or item.get("hard_sample_candidate_id") or item.get("strategy_candidate_id")),
            )
        )
        selected = selected[:bounded]
        return {
            "schema": PRACTICE_LEARNING_FEEDBACK_QUERY_SCHEMA,
            "contract": PRACTICE_LEARNING_FEEDBACK_CONTRACT,
            "source_repository_revision": snapshot["source_repository_revision"],
            "feedback_kind": kind,
            "goal_spec_id": goal,
            "capability_id": capability,
            "items": selected,
            "item_count": len(selected),
            "limit": bounded,
            "read_only": True,
            "strategy_memory_mutated": False,
            "training_dataset_mutated": False,
            "capability_registry_mutated": False,
            "automatic_promotion_performed": False,
        }

    def experience_ranking(
        self,
        *,
        strategy_memory_snapshot: Mapping[str, Any] | None = None,
        target_profile_id: str = "",
        goal_intent: str = "",
        now_ms: int | None = None,
        max_evidence_age_ms: int = DEFAULT_EXPERIENCE_MAX_AGE_MS,
        transient_failure_reexplore_ms: int = DEFAULT_TRANSIENT_FAILURE_REEXPLORE_MS,
    ) -> dict[str, Any]:
        """Project read-only, exact-revision capability experience scores from AP2 + StrategyMemory."""

        source_revision, records, _ = self._source_records()
        projection = project_capability_experience_scores(
            practice_episodes=records,
            strategy_memory_snapshot=strategy_memory_snapshot,
            target_profile_id=target_profile_id,
            goal_intent=goal_intent,
            now_ms=now_ms,
            max_evidence_age_ms=max_evidence_age_ms,
            transient_failure_reexplore_ms=transient_failure_reexplore_ms,
        )
        projection["source_repository_revision"] = source_revision
        return projection


def _match_record_eligible(record: Any) -> bool:
    """Only independently verified, clean-release match records may inform cross-match strategy adaptation."""
    if not isinstance(record, Mapping):
        return False
    match_id = stable_text(record.get("match_id"))
    strategy_id = stable_text(record.get("strategy_id"))
    outcome = stable_text(record.get("outcome")).upper()
    return bool(
        match_id
        and strategy_id
        and outcome in {"WIN", "LOSS", "DRAW"}
        and record.get("verified_match_truth") is True
        and record.get("all_releases_confirmed") is True
        and record.get("self_reported_vs_world_truth_consistent") is True
    )


def rank_tactical_strategies_from_matches(
    match_records: Sequence[Mapping[str, Any]],
    *,
    candidate_strategies: Sequence[str],
    opponent_context: str = "",
    exploration_bonus: float = 0.25,
    decay_half_life_matches: int = 8,
) -> dict[str, Any]:
    """Rank tactical opening/posture strategies across verified completed matches (read-only).

    Unverified, inconsistent, or unconfirmed-release matches are ignored. No strategy
    is permanently banned: UCB exploration and Laplace smoothing preserve bounded re-exploration.
    """
    candidates = list(dict.fromkeys(stable_text(s) for s in candidate_strategies if stable_text(s)))
    if not candidates:
        raise PracticeLearningFeedbackError("TACTICAL_RANKING_CANDIDATES_REQUIRED")
    ucb_c = max(0.0, min(2.0, float(exploration_bonus)))
    half_life = max(1, int(decay_half_life_matches))
    wanted_ctx = stable_text(opponent_context)

    eligible: list[Mapping[str, Any]] = []
    ignored = 0
    for rec in match_records or ():
        if _match_record_eligible(rec):
            eligible.append(rec)
        else:
            ignored += 1

    buckets: dict[str, dict[str, float | int]] = {
        sid: {"wins": 0, "losses": 0, "draws": 0, "w_wins": 0.0, "w_losses": 0.0}
        for sid in candidates
    }
    total_eligible = len(eligible)
    for idx, rec in enumerate(eligible):
        sid = stable_text(rec.get("strategy_id"))
        if sid not in buckets:
            continue
        age = max(0, (total_eligible - 1) - idx)
        recency_w = 0.5 ** (age / float(half_life))
        rec_ctx = stable_text(rec.get("opponent_context"))
        if wanted_ctx:
            ctx_w = 1.0 if rec_ctx == wanted_ctx else (0.6 if not rec_ctx else 0.35)
        else:
            ctx_w = 1.0
        weight = recency_w * ctx_w
        outcome = stable_text(rec.get("outcome")).upper()
        row = buckets[sid]
        if outcome == "WIN":
            row["wins"] = int(row["wins"]) + 1
            row["w_wins"] = float(row["w_wins"]) + weight
        elif outcome == "LOSS":
            row["losses"] = int(row["losses"]) + 1
            row["w_losses"] = float(row["w_losses"]) + weight
        else:
            row["draws"] = int(row["draws"]) + 1
            row["w_wins"] = float(row["w_wins"]) + 0.5 * weight
            row["w_losses"] = float(row["w_losses"]) + 0.5 * weight

    total_w_obs = sum(float(r["w_wins"]) + float(r["w_losses"]) for r in buckets.values())
    scores: dict[str, dict[str, Any]] = {}
    for sid in candidates:
        row = buckets[sid]
        w_w = float(row["w_wins"])
        w_l = float(row["w_losses"])
        posterior = round((w_w + 1.0) / (w_w + w_l + 2.0), 6)
        bonus = (
            round(ucb_c * math.sqrt(math.log(max(1.0, total_w_obs) + 2.0) / (w_w + w_l + 1.0)), 6)
            if ucb_c > 0.0 and total_w_obs > 0.0
            else 0.0
        )
        ucb_score = round(min(2.0, posterior + bonus), 6)
        scores[sid] = {
            "strategy_id": sid,
            "wins": int(row["wins"]),
            "losses": int(row["losses"]),
            "draws": int(row["draws"]),
            "weighted_wins": round(w_w, 6),
            "weighted_losses": round(w_l, 6),
            "posterior_win_rate": posterior,
            "ucb_bonus": bonus,
            "ucb_score": ucb_score,
        }

    ranked = sorted(
        candidates,
        key=lambda sid: (
            -float(scores[sid]["ucb_score"]),
            -float(scores[sid]["posterior_win_rate"]),
            candidates.index(sid),
        ),
    )
    return {
        "schema": TACTICAL_MATCH_RANKING_SCHEMA,
        "contract": TACTICAL_MATCH_RANKING_CONTRACT,
        "opponent_context": wanted_ctx,
        "recommended_strategy_id": ranked[0],
        "ranked_strategy_ids": ranked,
        "scores": scores,
        "considered_matches": len(eligible),
        "ignored_matches": ignored,
        "read_only": True,
        "permanent_ban_allowed": False,
        "execution_authority": False,
    }


def derive_opponent_priors_from_matches(
    match_records: Sequence[Mapping[str, Any]],
    *,
    hypothesis_ids: Sequence[str],
    default_priors: Mapping[str, float] | None = None,
    decay_half_life_matches: int = 8,
    smoothing_alpha: float = 1.0,
) -> dict[str, float]:
    """Calibrate Bayesian opponent-opening priors from verified prior matches (strictly positive)."""
    hids = list(dict.fromkeys(stable_text(h) for h in hypothesis_ids if stable_text(h)))
    if not hids:
        raise PracticeLearningFeedbackError("OPPONENT_PRIORS_HYPOTHESES_REQUIRED")
    alpha = max(0.1, float(smoothing_alpha))
    half_life = max(1, int(decay_half_life_matches))
    base: dict[str, float] = {}
    for h in hids:
        raw = float((default_priors or {}).get(h, 1.0 / len(hids)))
        base[h] = max(1e-4, raw)
    base_sum = sum(base.values())
    weights = {h: alpha * (base[h] / base_sum) for h in hids}

    eligible = [rec for rec in (match_records or ()) if _match_record_eligible(rec)]
    total = len(eligible)
    for idx, rec in enumerate(eligible):
        obs = stable_text(rec.get("observed_opponent_opening"))
        if obs not in weights:
            continue
        age = max(0, (total - 1) - idx)
        weights[obs] += 0.5 ** (age / float(half_life))

    total_w = sum(weights.values())
    priors = {h: round(weights[h] / total_w, 6) for h in hids}
    top_h = max(hids, key=lambda h: priors[h])
    residual = round(1.0 - sum(priors.values()), 6)
    priors[top_h] = max(1e-4, round(priors[top_h] + residual, 6))
    return priors


__all__ = [
    "PRACTICE_LEARNING_FEEDBACK_SCHEMA",
    "PRACTICE_LEARNING_FEEDBACK_CONTRACT",
    "PRACTICE_RECURRENCE_CANDIDATE_SCHEMA",
    "PRACTICE_HARD_SAMPLE_CANDIDATE_SCHEMA",
    "PRACTICE_STRATEGY_CANDIDATE_SCHEMA",
    "PRACTICE_LEARNING_FEEDBACK_STATUS_SCHEMA",
    "PRACTICE_LEARNING_FEEDBACK_QUERY_SCHEMA",
    "CAPABILITY_EXPERIENCE_RANKING_SCHEMA",
    "CAPABILITY_EXPERIENCE_RANKING_CONTRACT",
    "TACTICAL_MATCH_RANKING_SCHEMA",
    "TACTICAL_MATCH_RANKING_CONTRACT",
    "FEEDBACK_RECURRENCE",
    "FEEDBACK_HARD_SAMPLE",
    "FEEDBACK_STRATEGY_CANDIDATE",
    "FEEDBACK_KINDS",
    "MIN_INDEPENDENT_SESSIONS_FOR_RECURRENCE",
    "MIN_INDEPENDENT_SESSIONS_FOR_STRATEGY_CANDIDATE",
    "DEFAULT_EXPERIENCE_MAX_AGE_MS",
    "DEFAULT_TRANSIENT_FAILURE_REEXPLORE_MS",
    "extract_scene_context_features",
    "project_capability_experience_scores",
    "rank_tactical_strategies_from_matches",
    "derive_opponent_priors_from_matches",
    "PracticeLearningFeedbackError",
    "PracticeLearningFeedbackService",
]
