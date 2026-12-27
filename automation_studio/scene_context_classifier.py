from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

SCENE_CONTEXT_CLASSIFIER_SCHEMA = "scene_context_classifier_profile_v0_1"
SCENE_CONTEXT_CLASSIFIER_CONTRACT = (
    "readonly_observer_signal_scene_room_phase_classifier_previous_cycle_context_"
    "activation_fail_closed_no_runner_no_input_no_capture_no_model_approval_v0_1"
)
OBSERVER_ACTIVATION_CONTEXT_SCHEMA = "observer_context_activation_v0_1"
DEFAULT_SCENE_CONTEXT_KEYS = ("scene_id", "room_id", "phase_id", "ui_state", "scene_state")


def _bounded_confidence(value: Any) -> float:
    return max(0.0, min(1.0, float(value or 0.0)))


@dataclass(frozen=True)
class SceneContextSignalPredicate:
    observer_id: str
    matched: bool = True
    minimum_confidence: float = 0.0
    scalar_min: float | None = None
    scalar_max: float | None = None

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "SceneContextSignalPredicate":
        if not isinstance(value, Mapping):
            raise TypeError("scene context classifier predicate must be an object")
        allowed = {"observer_id", "matched", "minimum_confidence", "scalar_min", "scalar_max"}
        unknown = set(value) - allowed
        if unknown:
            raise ValueError(
                "scene context classifier predicate contains unsupported fields: "
                + ", ".join(sorted(str(item) for item in unknown))
            )
        observer_id = str(value.get("observer_id", "") or "").strip()
        if not observer_id:
            raise ValueError("scene context classifier predicate observer_id is required")
        scalar_min = value.get("scalar_min")
        scalar_max = value.get("scalar_max")
        parsed_min = float(scalar_min) if scalar_min is not None else None
        parsed_max = float(scalar_max) if scalar_max is not None else None
        if parsed_min is not None and parsed_max is not None and parsed_min > parsed_max:
            raise ValueError("scene context classifier predicate scalar_min must be <= scalar_max")
        return cls(
            observer_id=observer_id,
            matched=bool(value.get("matched", True)),
            minimum_confidence=_bounded_confidence(value.get("minimum_confidence", 0.0)),
            scalar_min=parsed_min,
            scalar_max=parsed_max,
        )

    def matches(self, record: Mapping[str, Any] | None) -> bool:
        if record is None:
            return False
        observed_match = bool(record.get("matched", False))
        if observed_match is not self.matched:
            return False
        if float(record.get("confidence", record.get("score", 0.0)) or 0.0) < self.minimum_confidence:
            return False
        if self.scalar_min is None and self.scalar_max is None:
            return True
        measurement = record.get("measurement", {})
        if not isinstance(measurement, Mapping) or measurement.get("value") is None:
            return False
        scalar = float(measurement.get("value"))
        if self.scalar_min is not None and scalar < self.scalar_min:
            return False
        if self.scalar_max is not None and scalar > self.scalar_max:
            return False
        return True

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "observer_id": self.observer_id,
            "matched": self.matched,
            "minimum_confidence": self.minimum_confidence,
        }
        if self.scalar_min is not None:
            payload["scalar_min"] = self.scalar_min
        if self.scalar_max is not None:
            payload["scalar_max"] = self.scalar_max
        return payload


@dataclass(frozen=True)
class SceneContextRule:
    rule_id: str
    priority: int
    context: dict[str, Any]
    all_of: tuple[SceneContextSignalPredicate, ...]
    none_of: tuple[SceneContextSignalPredicate, ...] = ()

    @classmethod
    def from_dict(
        cls,
        value: Mapping[str, Any],
        *,
        allowed_context_keys: Iterable[str] = DEFAULT_SCENE_CONTEXT_KEYS,
    ) -> "SceneContextRule":
        if not isinstance(value, Mapping):
            raise TypeError("scene context classifier rule must be an object")
        allowed = {"rule_id", "priority", "context", "all_of", "none_of"}
        unknown = set(value) - allowed
        if unknown:
            raise ValueError(
                "scene context classifier rule contains unsupported fields: "
                + ", ".join(sorted(str(item) for item in unknown))
            )
        rule_id = str(value.get("rule_id", "") or "").strip()
        if not rule_id:
            raise ValueError("scene context classifier rule_id is required")
        raw_context = value.get("context", {})
        if not isinstance(raw_context, Mapping) or not raw_context:
            raise ValueError(f"scene context classifier rule {rule_id!r} requires non-empty context")
        allowed_keys = {str(item) for item in allowed_context_keys}
        context: dict[str, Any] = {}
        for raw_key, raw_value in raw_context.items():
            key = str(raw_key or "").strip()
            if key not in allowed_keys:
                raise ValueError(f"scene context classifier rule {rule_id!r} unsupported context key: {key}")
            if isinstance(raw_value, (Mapping, list, tuple, set)):
                raise ValueError(f"scene context classifier rule {rule_id!r} context values must be scalar")
            context[key] = raw_value
        raw_all = value.get("all_of", [])
        raw_none = value.get("none_of", [])
        if not isinstance(raw_all, list) or not raw_all:
            raise ValueError(f"scene context classifier rule {rule_id!r} requires non-empty all_of")
        if not isinstance(raw_none, list):
            raise TypeError(f"scene context classifier rule {rule_id!r} none_of must be a list")
        return cls(
            rule_id=rule_id,
            priority=int(value.get("priority", 0) or 0),
            context=context,
            all_of=tuple(SceneContextSignalPredicate.from_dict(dict(item)) for item in raw_all),
            none_of=tuple(SceneContextSignalPredicate.from_dict(dict(item)) for item in raw_none),
        )

    @property
    def observer_ids(self) -> tuple[str, ...]:
        return tuple(sorted({item.observer_id for item in (*self.all_of, *self.none_of)}))

    def matches(self, observations: Mapping[str, Mapping[str, Any]]) -> bool:
        if not all(predicate.matches(observations.get(predicate.observer_id)) for predicate in self.all_of):
            return False
        if any(predicate.matches(observations.get(predicate.observer_id)) for predicate in self.none_of):
            return False
        return True

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "priority": self.priority,
            "context": dict(self.context),
            "all_of": [item.to_dict() for item in self.all_of],
            "none_of": [item.to_dict() for item in self.none_of],
        }


@dataclass(frozen=True)
class SceneContextClassifierProfile:
    profile_id: str
    rules: tuple[SceneContextRule, ...]
    confirmation_frames: int = 1
    max_context_age_ms: int = 1000
    reset_on_source_identity_change: bool = True
    schema_version: str = SCENE_CONTEXT_CLASSIFIER_SCHEMA

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "SceneContextClassifierProfile":
        if not isinstance(value, Mapping):
            raise TypeError("scene_context_classifier_profile must be an object")
        allowed = {
            "schema_version",
            "profile_id",
            "rules",
            "confirmation_frames",
            "max_context_age_ms",
            "reset_on_source_identity_change",
        }
        unknown = set(value) - allowed
        if unknown:
            raise ValueError(
                "scene_context_classifier_profile contains unsupported fields: "
                + ", ".join(sorted(str(item) for item in unknown))
            )
        schema = str(value.get("schema_version", SCENE_CONTEXT_CLASSIFIER_SCHEMA) or SCENE_CONTEXT_CLASSIFIER_SCHEMA)
        if schema != SCENE_CONTEXT_CLASSIFIER_SCHEMA:
            raise ValueError(f"scene_context_classifier_profile.schema_version must equal {SCENE_CONTEXT_CLASSIFIER_SCHEMA!r}")
        profile_id = str(value.get("profile_id", "") or "").strip()
        if not profile_id:
            raise ValueError("scene_context_classifier_profile.profile_id is required")
        raw_rules = value.get("rules", [])
        if not isinstance(raw_rules, list) or not raw_rules:
            raise ValueError("scene_context_classifier_profile.rules must be a non-empty list")
        rules = tuple(SceneContextRule.from_dict(dict(item)) for item in raw_rules)
        rule_ids = [item.rule_id for item in rules]
        if len(set(rule_ids)) != len(rule_ids):
            raise ValueError("scene_context_classifier_profile.rule_id values must be unique")
        confirmation_frames = max(1, min(120, int(value.get("confirmation_frames", 1) or 1)))
        max_context_age_ms = max(1, min(120000, int(value.get("max_context_age_ms", 1000) or 1)))
        reset = bool(value.get("reset_on_source_identity_change", True))
        if not reset:
            raise ValueError("scene_context_classifier_profile.reset_on_source_identity_change must be true")
        return cls(
            profile_id=profile_id,
            rules=rules,
            confirmation_frames=confirmation_frames,
            max_context_age_ms=max_context_age_ms,
            reset_on_source_identity_change=True,
            schema_version=schema,
        )

    @property
    def observer_ids(self) -> tuple[str, ...]:
        return tuple(sorted({observer_id for rule in self.rules for observer_id in rule.observer_ids}))

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "profile_id": self.profile_id,
            "rules": [item.to_dict() for item in self.rules],
            "confirmation_frames": self.confirmation_frames,
            "max_context_age_ms": self.max_context_age_ms,
            "reset_on_source_identity_change": True,
        }


@dataclass
class SceneContextClassifier:
    profile: SceneContextClassifierProfile
    _source_identity: tuple[tuple[str, Any], ...] = ()
    _candidate_rule_id: str = ""
    _candidate_hits: int = 0
    _confirmed_rule_id: str = ""
    _confirmed_context: dict[str, Any] = field(default_factory=dict)
    _confirmed_at_monotonic: float = 0.0
    _generation: int = 0
    _last_reason: str = "classifier_not_observed"
    _last_matched_rule_ids: tuple[str, ...] = ()
    _update_count: int = 0
    _reset_count: int = 0

    def _identity_tuple(self, source_identity: Mapping[str, Any] | None) -> tuple[tuple[str, Any], ...]:
        if not isinstance(source_identity, Mapping):
            return ()
        keys = ("materialization_id", "source_generation", "backend_generation", "device_generation", "window_generation")
        return tuple((key, source_identity.get(key)) for key in keys)

    def reset(self, reason: str) -> None:
        self._candidate_rule_id = ""
        self._candidate_hits = 0
        self._confirmed_rule_id = ""
        self._confirmed_context = {}
        self._confirmed_at_monotonic = 0.0
        self._generation += 1
        self._last_reason = str(reason or "classifier_reset")
        self._last_matched_rule_ids = ()
        self._reset_count += 1

    def update(
        self,
        observation_records: Iterable[Mapping[str, Any]],
        *,
        observed_at_monotonic: float,
        source_identity: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        self._update_count += 1
        identity = self._identity_tuple(source_identity)
        if self._source_identity and identity != self._source_identity:
            self.reset("capture_source_identity_changed")
        self._source_identity = identity

        by_id: dict[str, Mapping[str, Any]] = {}
        for raw in observation_records:
            if not isinstance(raw, Mapping):
                continue
            observer_id = str(raw.get("observer_id", "") or "")
            if observer_id:
                by_id[observer_id] = raw

        matched = [rule for rule in self.profile.rules if rule.matches(by_id)]
        matched.sort(key=lambda item: (-int(item.priority), item.rule_id))
        self._last_matched_rule_ids = tuple(item.rule_id for item in matched)
        if not matched:
            self._candidate_rule_id = ""
            self._candidate_hits = 0
            self._confirmed_rule_id = ""
            self._confirmed_context = {}
            self._confirmed_at_monotonic = 0.0
            self._generation += 1
            self._last_reason = "no_rule_matched"
            return self.summary(now_monotonic=observed_at_monotonic)

        winner = matched[0]
        if winner.rule_id == self._confirmed_rule_id:
            self._candidate_rule_id = winner.rule_id
            self._candidate_hits = self.profile.confirmation_frames
            self._confirmed_context = dict(winner.context)
            self._confirmed_at_monotonic = float(observed_at_monotonic)
            self._last_reason = "confirmed_context_refreshed"
            return self.summary(now_monotonic=observed_at_monotonic)

        if winner.rule_id == self._candidate_rule_id:
            self._candidate_hits += 1
        else:
            self._candidate_rule_id = winner.rule_id
            self._candidate_hits = 1
            self._confirmed_rule_id = ""
            self._confirmed_context = {}
            self._confirmed_at_monotonic = 0.0

        if self._candidate_hits >= self.profile.confirmation_frames:
            self._confirmed_rule_id = winner.rule_id
            self._confirmed_context = dict(winner.context)
            self._confirmed_at_monotonic = float(observed_at_monotonic)
            self._generation += 1
            self._last_reason = "context_confirmed"
        else:
            self._last_reason = "context_confirmation_pending"
        return self.summary(now_monotonic=observed_at_monotonic)

    def activation_context(self, *, now_monotonic: float) -> dict[str, Any]:
        age_ms = (
            max(0.0, (float(now_monotonic) - self._confirmed_at_monotonic) * 1000.0)
            if self._confirmed_at_monotonic > 0.0
            else None
        )
        fresh = bool(
            self._confirmed_rule_id
            and age_ms is not None
            and age_ms <= float(self.profile.max_context_age_ms)
        )
        reason = self._last_reason
        if self._confirmed_rule_id and not fresh:
            reason = "classifier_context_stale"
        return {
            "schema_version": OBSERVER_ACTIVATION_CONTEXT_SCHEMA,
            "fresh": fresh,
            "context": dict(self._confirmed_context) if fresh else {},
            "generation": f"scene_context_classifier:{self._generation}:{self._confirmed_rule_id or 'none'}",
            "reason": reason,
        }

    def summary(self, *, now_monotonic: float) -> dict[str, Any]:
        activation = self.activation_context(now_monotonic=now_monotonic)
        age_ms = (
            max(0.0, (float(now_monotonic) - self._confirmed_at_monotonic) * 1000.0)
            if self._confirmed_at_monotonic > 0.0
            else None
        )
        return {
            "contract": SCENE_CONTEXT_CLASSIFIER_CONTRACT,
            "profile_id": self.profile.profile_id,
            "observer_ids": list(self.profile.observer_ids),
            "matched_rule_ids": list(self._last_matched_rule_ids),
            "candidate_rule_id": self._candidate_rule_id,
            "candidate_hits": int(self._candidate_hits),
            "confirmation_frames": int(self.profile.confirmation_frames),
            "confirmed_rule_id": self._confirmed_rule_id,
            "confirmed_context": dict(self._confirmed_context),
            "context_age_ms": age_ms,
            "context_fresh": bool(activation["fresh"]),
            "activation_context": activation,
            "reason": str(activation["reason"]),
            "generation": str(activation["generation"]),
            "update_count": int(self._update_count),
            "reset_count": int(self._reset_count),
            "previous_cycle_activation": True,
            "same_capture_frame_signal_source": True,
            "runner_authority": False,
            "runtime_plan_authority": False,
            "input_authority": False,
            "capture_session_authority": False,
            "model_approval_authority": False,
            "automatic_model_replacement": False,
            "model_output_direct_action": False,
        }


DEFAULT_SCENE_CONTEXT_CLASSIFIER_PROFILE = {
    "schema_version": SCENE_CONTEXT_CLASSIFIER_SCHEMA,
    "profile_id": "",
    "rules": [
        {
            "rule_id": "example_scene",
            "priority": 0,
            "context": {"scene_id": "example_scene"},
            "all_of": [{"observer_id": "scene_anchor", "matched": True, "minimum_confidence": 0.5}],
            "none_of": [],
        }
    ],
    "confirmation_frames": 1,
    "max_context_age_ms": 1000,
    "reset_on_source_identity_change": True,
}


__all__ = [
    "SCENE_CONTEXT_CLASSIFIER_SCHEMA",
    "SCENE_CONTEXT_CLASSIFIER_CONTRACT",
    "OBSERVER_ACTIVATION_CONTEXT_SCHEMA",
    "DEFAULT_SCENE_CONTEXT_KEYS",
    "SceneContextSignalPredicate",
    "SceneContextRule",
    "SceneContextClassifierProfile",
    "SceneContextClassifier",
    "DEFAULT_SCENE_CONTEXT_CLASSIFIER_PROFILE",
]
