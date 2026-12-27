from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
import hashlib
import json
import re
import unicodedata
from queue import Empty, Queue
from threading import Thread
from time import monotonic
from typing import Any, Callable

from automation_studio.environment_goal_contract import (
    ENVIRONMENT_GOAL_REQUEST_SCHEMA,
    REQUEST_SIDE_EFFECT_CLASSES,
    TARGET_DESCRIPTOR_ALLOWED_KEYS,
    TARGET_DESCRIPTOR_IDENTITY_KEYS,
    TARGET_DESCRIPTOR_SCHEMA,
    EnvironmentGoalContractError,
    canonicalize_environment_goal_request,
    normalize_environment_goal_constraints,
    normalize_environment_goal_request,
    normalize_target_descriptor,
    semantic_environment_goal_payload,
    semantic_goal_id,
    semantic_goal_sha256,
    thaw_json,
)

USER_GOAL_TEXT_SCHEMA = "user_goal_text_v0_1"
GOAL_ADAPTER_PROFILE_SCHEMA = "goal_adapter_profile_v0_1"
GOAL_ADAPTER_RECEIPT_SCHEMA = "goal_adapter_receipt_v0_1"
GOAL_ADAPTER_RESULT_SCHEMA = "natural_language_goal_adapter_result_v0_1"
GOAL_ADMISSION_RESULT_SCHEMA = "adapted_goal_admission_result_v0_1"
CONSTRAINED_GOAL_MODEL_REQUEST_SCHEMA = "constrained_goal_model_request_v0_1"
CONSTRAINED_GOAL_MODEL_CANDIDATE_SCHEMA = "goal_model_candidate_v0_1"
CONSTRAINED_GOAL_MODEL_PROVIDER_RESULT_SCHEMA = "constrained_goal_model_provider_result_v0_1"
NATURAL_LANGUAGE_GOAL_ADAPTER_CONTRACT = (
    "host_owned_narrow_natural_language_to_typed_environment_goal_request_and_"
    "target_descriptor_exact_profile_allowlist_no_input_no_shell_no_memory_write_"
    "no_blueprint_mutation_v0_1"
)
CONSTRAINED_LLM_GOAL_ADAPTER_CONTRACT = (
    "host_owned_schema_constrained_language_model_candidate_to_typed_environment_goal_"
    "request_and_target_descriptor_exact_provider_provenance_same_admission_no_provider_"
    "direct_execution_no_input_no_shell_no_memory_write_no_blueprint_mutation_v0_1"
)
SUPPORTED_ADAPTER_MODES = ("deterministic_phrase_map", "schema_constrained_llm")
ADAPTATION_DISPOSITIONS = ("ACCEPT", "ACCEPT_WITH_NORMALIZATION", "NEEDS_CLARIFICATION", "REJECT")
ADMITTED_ADAPTATION_DISPOSITIONS = frozenset({"ACCEPT", "ACCEPT_WITH_NORMALIZATION"})

_FORBIDDEN_KEYS = frozenset(
    {
        "shell",
        "command",
        "cmd",
        "powershell",
        "python",
        "script",
        "code",
        "argv",
        "executable",
        "executable_path",
        "executable_args",
        "tool_call",
        "tool_calls",
        "provider_call",
        "input_backend",
        "mouse",
        "keyboard",
    }
)
_FORBIDDEN_TEXT_PATTERNS = (
    re.compile(r"\b(?:cmd|powershell|python|bash|sh)\b", re.IGNORECASE),
    re.compile(r"(?:执行|运行|调用).{0,8}(?:命令|脚本|代码|shell)", re.IGNORECASE),
)
_CANDIDATE_ALLOWED_KEYS = frozenset(
    {
        "schema",
        "intent",
        "requested_state",
        "target",
        "side_effect_policy",
        "preferred_strategies",
        "constraints",
        "ambiguity_status",
        "confidence",
    }
)
_TARGET_DESCRIPTOR_ALLOWED_KEYS = TARGET_DESCRIPTOR_ALLOWED_KEYS
_TARGET_DESCRIPTOR_IDENTITY_KEYS = TARGET_DESCRIPTOR_IDENTITY_KEYS



def _canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _stable_id(prefix: str, *parts: Any) -> str:
    digest = _sha256_text("\x1f".join(_canonical_json(part) for part in parts))[:20]
    return f"{prefix}.{digest}"


def _normalize_text(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", str(value or ""))
    return " ".join(normalized.strip().split())


def _normalized_match_key(value: str) -> str:
    return _normalize_text(value).casefold()


def _forbidden_key_path(value: Any, path: str = "$") -> str:
    if isinstance(value, dict):
        for raw_key, child in value.items():
            key = str(raw_key or "").strip().casefold()
            child_path = f"{path}.{raw_key}"
            if key in _FORBIDDEN_KEYS:
                return child_path
            nested = _forbidden_key_path(child, child_path)
            if nested:
                return nested
    elif isinstance(value, list):
        for index, child in enumerate(value):
            nested = _forbidden_key_path(child, f"{path}[{index}]")
            if nested:
                return nested
    return ""


def _contains_forbidden_text(text: str) -> bool:
    return any(pattern.search(text or "") for pattern in _FORBIDDEN_TEXT_PATTERNS)


def _string_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item or "").strip() for item in value if str(item or "").strip()]


def _text_payload_error(payload: Any) -> str:
    if not isinstance(payload, dict):
        return "USER_GOAL_TEXT_MISSING"
    if str(payload.get("schema", "") or "") != USER_GOAL_TEXT_SCHEMA:
        return "USER_GOAL_TEXT_SCHEMA_INVALID"
    if not _normalize_text(str(payload.get("text", "") or "")):
        return "USER_GOAL_TEXT_EMPTY"
    if not str(payload.get("locale", "") or "").strip():
        return "USER_GOAL_TEXT_LOCALE_MISSING"
    if _forbidden_key_path(payload):
        return "USER_GOAL_TEXT_FORBIDDEN_FIELD"
    return ""


def _profile_common_error(profile: Any) -> str:
    if not isinstance(profile, dict):
        return "GOAL_ADAPTER_PROFILE_MISSING"
    if str(profile.get("schema", "") or "") != GOAL_ADAPTER_PROFILE_SCHEMA:
        return "GOAL_ADAPTER_PROFILE_SCHEMA_INVALID"
    if str(profile.get("adapter_mode", "") or "") not in SUPPORTED_ADAPTER_MODES:
        return "GOAL_ADAPTER_MODE_UNSUPPORTED"
    if not str(profile.get("profile_id", "") or "").strip():
        return "GOAL_ADAPTER_PROFILE_ID_MISSING"
    if _forbidden_key_path(profile):
        return "GOAL_ADAPTER_PROFILE_FORBIDDEN_FIELD"
    if int(profile.get("max_text_length", 0) or 0) <= 0:
        return "GOAL_ADAPTER_MAX_TEXT_LENGTH_INVALID"
    if not _string_list(profile.get("allowed_locales")):
        return "GOAL_ADAPTER_ALLOWED_LOCALES_MISSING"
    if not _string_list(profile.get("intent_allowlist")):
        return "GOAL_ADAPTER_INTENT_ALLOWLIST_MISSING"
    if not _string_list(profile.get("target_kind_allowlist")):
        return "GOAL_ADAPTER_TARGET_KIND_ALLOWLIST_MISSING"
    side_effects = _string_list(profile.get("side_effect_allowlist"))
    if not side_effects:
        return "GOAL_ADAPTER_SIDE_EFFECT_ALLOWLIST_MISSING"
    if any(item not in REQUEST_SIDE_EFFECT_CLASSES for item in side_effects):
        return "GOAL_ADAPTER_SIDE_EFFECT_ALLOWLIST_INVALID"
    try:
        minimum_confidence = float(profile.get("minimum_confidence", 0.0) or 0.0)
    except Exception:
        return "GOAL_ADAPTER_MINIMUM_CONFIDENCE_INVALID"
    if minimum_confidence < 0.0 or minimum_confidence > 1.0:
        return "GOAL_ADAPTER_MINIMUM_CONFIDENCE_INVALID"
    return ""


def _deterministic_profile_error(profile: Any) -> str:
    common = _profile_common_error(profile)
    if common:
        return common
    if str(profile.get("adapter_mode", "") or "") != "deterministic_phrase_map":
        return "GOAL_ADAPTER_MODE_NOT_DETERMINISTIC"
    if not isinstance(profile.get("phrase_mappings"), list) or not profile.get("phrase_mappings"):
        return "GOAL_ADAPTER_MAPPINGS_MISSING"
    if not bool(profile.get("require_exact_phrase_match", True)):
        return "GOAL_ADAPTER_NON_EXACT_MATCH_UNSUPPORTED"
    return ""


def _constrained_profile_error(profile: Any) -> str:
    common = _profile_common_error(profile)
    if common:
        return common
    if str(profile.get("adapter_mode", "") or "") != "schema_constrained_llm":
        return "GOAL_ADAPTER_MODE_NOT_SCHEMA_CONSTRAINED_LLM"
    if not str(profile.get("model_provider_id", "") or "").strip():
        return "GOAL_ADAPTER_MODEL_PROVIDER_ID_MISSING"
    if not str(profile.get("model_id", "") or "").strip():
        return "GOAL_ADAPTER_MODEL_ID_MISSING"
    if str(profile.get("response_schema_id", "") or "") != CONSTRAINED_GOAL_MODEL_CANDIDATE_SCHEMA:
        return "GOAL_ADAPTER_RESPONSE_SCHEMA_UNSUPPORTED"
    timeout_ms = int(profile.get("provider_timeout_ms", 0) or 0)
    if timeout_ms < 1 or timeout_ms > 120_000:
        return "GOAL_ADAPTER_PROVIDER_TIMEOUT_INVALID"
    if int(profile.get("max_candidate_count", 0) or 0) != 1:
        return "GOAL_ADAPTER_MAX_CANDIDATE_COUNT_UNSUPPORTED"
    if not bool(profile.get("require_schema_constrained_output", False)):
        return "GOAL_ADAPTER_SCHEMA_CONSTRAINT_REQUIRED"
    if bool(profile.get("allow_provider_fallback", False)):
        return "GOAL_ADAPTER_PROVIDER_FALLBACK_FORBIDDEN"
    if not _string_list(profile.get("preferred_strategy_allowlist")):
        return "GOAL_ADAPTER_STRATEGY_ALLOWLIST_MISSING"
    return ""


@dataclass(frozen=True)
class NaturalLanguageGoalAdapterResult:
    ok: bool
    environment_goal_request: dict[str, Any] = field(default_factory=dict)
    target_descriptor: dict[str, Any] = field(default_factory=dict)
    adapter_receipt: dict[str, Any] = field(default_factory=dict)
    error_code: str = ""
    detail: str = ""
    llm_used: bool = False
    provider_id: str = ""
    model_id: str = ""
    provider_request_id: str = ""
    provider_request_sha256: str = ""
    provider_response_sha256: str = ""
    provider_finish_reason: str = ""
    provider_elapsed_ms: int = 0
    provider_timeout_ms: int = 0
    schema_constrained: bool = False
    disposition: str = "REJECT"
    clarification_code: str = ""
    clarification_prompt: str = ""
    contract: str = NATURAL_LANGUAGE_GOAL_ADAPTER_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": GOAL_ADAPTER_RESULT_SCHEMA,
            "contract": self.contract,
            "ok": self.ok,
            "environment_goal_request": thaw_json(self.environment_goal_request),
            "target_descriptor": thaw_json(self.target_descriptor),
            "adapter_receipt": thaw_json(self.adapter_receipt),
            "error_code": self.error_code,
            "detail": self.detail,
            "llm_used": self.llm_used,
            "provider_id": self.provider_id,
            "model_id": self.model_id,
            "provider_request_id": self.provider_request_id,
            "provider_request_sha256": self.provider_request_sha256,
            "provider_response_sha256": self.provider_response_sha256,
            "provider_finish_reason": self.provider_finish_reason,
            "provider_elapsed_ms": int(self.provider_elapsed_ms),
            "provider_timeout_ms": int(self.provider_timeout_ms),
            "schema_constrained": self.schema_constrained,
            "disposition": self.disposition,
            "clarification_code": self.clarification_code,
            "clarification_prompt": self.clarification_prompt,
            "provider_direct_execution": False,
            "real_input": False,
            "shell_enabled": False,
            "memory_write": False,
            "blueprint_mutated": False,
        }


@dataclass(frozen=True)
class AdaptedGoalAdmissionResult:
    ok: bool
    admitted_goal_request: dict[str, Any] = field(default_factory=dict)
    goal_id: str = ""
    target_kind: str = ""
    receipt_id: str = ""
    error_code: str = ""
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": GOAL_ADMISSION_RESULT_SCHEMA,
            "ok": self.ok,
            "admitted_goal_request": thaw_json(self.admitted_goal_request),
            "goal_id": self.goal_id,
            "target_kind": self.target_kind,
            "receipt_id": self.receipt_id,
            "error_code": self.error_code,
            "detail": self.detail,
            "real_input": False,
            "shell_enabled": False,
            "memory_write": False,
            "blueprint_mutated": False,
        }


@dataclass(frozen=True)
class ConstrainedGoalModelProviderResult:
    ok: bool
    provider_id: str
    model_id: str
    request_id: str
    candidate: dict[str, Any] = field(default_factory=dict)
    candidate_count: int = 0
    finish_reason: str = ""
    schema_constrained: bool = False
    tool_call_count: int = 0
    direct_execution: bool = False
    side_effect_performed: bool = False
    error_code: str = ""
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": CONSTRAINED_GOAL_MODEL_PROVIDER_RESULT_SCHEMA,
            "ok": self.ok,
            "provider_id": self.provider_id,
            "model_id": self.model_id,
            "request_id": self.request_id,
            "candidate": deepcopy(self.candidate),
            "candidate_count": int(self.candidate_count),
            "finish_reason": self.finish_reason,
            "schema_constrained": bool(self.schema_constrained),
            "tool_call_count": int(self.tool_call_count),
            "direct_execution": bool(self.direct_execution),
            "side_effect_performed": bool(self.side_effect_performed),
            "error_code": self.error_code,
            "detail": self.detail,
        }


ConstrainedGoalModelProvider = Callable[[dict[str, Any]], ConstrainedGoalModelProviderResult]


def _validated_candidate(
    candidate: Any,
    profile: dict[str, Any],
) -> tuple[dict[str, Any], str, str]:
    if not isinstance(candidate, dict):
        return {}, "LLM_GOAL_CANDIDATE_MISSING", "provider candidate must be an object"
    additional = sorted(str(key) for key in set(candidate) - _CANDIDATE_ALLOWED_KEYS)
    if additional:
        return {}, "LLM_GOAL_CANDIDATE_ADDITIONAL_FIELD", ",".join(additional)
    forbidden_path = _forbidden_key_path(candidate)
    if forbidden_path:
        return {}, "LLM_GOAL_CANDIDATE_FORBIDDEN_FIELD", forbidden_path
    if str(candidate.get("schema", "") or "") != CONSTRAINED_GOAL_MODEL_CANDIDATE_SCHEMA:
        return {}, "LLM_GOAL_CANDIDATE_SCHEMA_INVALID", "candidate schema mismatch"
    if str(candidate.get("ambiguity_status", "") or "") != "unambiguous":
        return {}, "LLM_GOAL_CANDIDATE_AMBIGUOUS", "candidate must be unambiguous"
    try:
        confidence = float(candidate.get("confidence", 0.0) or 0.0)
    except Exception:
        return {}, "LLM_GOAL_CANDIDATE_CONFIDENCE_INVALID", "confidence is not numeric"
    if confidence < 0.0 or confidence > 1.0:
        return {}, "LLM_GOAL_CANDIDATE_CONFIDENCE_INVALID", "confidence outside 0..1"
    try:
        minimum_confidence = float(profile.get("minimum_confidence", 0.0) or 0.0)
    except Exception:
        minimum_confidence = -1.0
    if minimum_confidence < 0.0 or minimum_confidence > 1.0:
        return {}, "GOAL_ADAPTER_MINIMUM_CONFIDENCE_INVALID", "profile minimum confidence invalid"
    if confidence < minimum_confidence:
        return {}, "GOAL_ADAPTER_CONFIDENCE_BELOW_MINIMUM", f"{confidence} < {minimum_confidence}"

    intent = str(candidate.get("intent", "") or "").strip()
    requested_state = str(candidate.get("requested_state", "") or "").strip()
    side_effect_policy = str(candidate.get("side_effect_policy", "") or "").strip()
    preferred_strategies = _string_list(candidate.get("preferred_strategies"))
    if not intent:
        return {}, "LLM_GOAL_CANDIDATE_INTENT_MISSING", "intent missing"
    try:
        target = normalize_target_descriptor(candidate.get("target", {}))
    except EnvironmentGoalContractError as exc:
        code = str(exc).split(":", 1)[0]
        return {}, code, str(exc)
    try:
        constraints = normalize_environment_goal_constraints(candidate.get("constraints", {}))
    except EnvironmentGoalContractError as exc:
        code = str(exc).split(":", 1)[0]
        return {}, code, str(exc)

    target_kind = str(target.get("kind", "") or "").strip()
    if intent not in set(_string_list(profile.get("intent_allowlist"))):
        return {}, "GOAL_ADAPTER_INTENT_NOT_ALLOWED", intent
    if target_kind not in set(_string_list(profile.get("target_kind_allowlist"))):
        return {}, "GOAL_ADAPTER_TARGET_KIND_NOT_ALLOWED", target_kind
    if side_effect_policy not in REQUEST_SIDE_EFFECT_CLASSES:
        return {}, "SIDE_EFFECT_POLICY_UNSUPPORTED", side_effect_policy
    if side_effect_policy not in set(_string_list(profile.get("side_effect_allowlist"))):
        return {}, "GOAL_ADAPTER_SIDE_EFFECT_NOT_ALLOWED", side_effect_policy
    if not preferred_strategies:
        return {}, "GOAL_ADAPTER_STRATEGIES_MISSING", "candidate has no preferred strategies"
    strategy_allowlist = set(_string_list(profile.get("preferred_strategy_allowlist")))
    if any(strategy not in strategy_allowlist for strategy in preferred_strategies):
        return {}, "GOAL_ADAPTER_STRATEGY_NOT_ALLOWED", ",".join(preferred_strategies)

    return {
        "schema": CONSTRAINED_GOAL_MODEL_CANDIDATE_SCHEMA,
        "intent": intent,
        "requested_state": requested_state,
        "target": target,
        "side_effect_policy": side_effect_policy,
        "preferred_strategies": preferred_strategies,
        "constraints": constraints,
        "ambiguity_status": "unambiguous",
        "confidence": confidence,
    }, "", ""


def _build_adapted_result(
    *,
    text: str,
    locale: str,
    profile: dict[str, Any],
    candidate: dict[str, Any],
    run_id: str,
    invocation_id: str,
    node_id: str,
    adapter_mode: str,
    mapping_id: str = "",
    llm_used: bool = False,
    provider_id: str = "",
    model_id: str = "",
    provider_request_id: str = "",
    provider_request_sha256: str = "",
    provider_response_sha256: str = "",
    provider_finish_reason: str = "",
    provider_elapsed_ms: int = 0,
    provider_timeout_ms: int = 0,
    schema_constrained: bool = False,
    disposition: str = "ACCEPT",
    contract: str = NATURAL_LANGUAGE_GOAL_ADAPTER_CONTRACT,
) -> NaturalLanguageGoalAdapterResult:
    profile_id = str(profile.get("profile_id", "") or "")
    source_hash = _sha256_text(f"{locale}\n{text}")
    target = deepcopy(candidate["target"])
    intent = str(candidate["intent"])
    requested_state = str(candidate.get("requested_state", "") or "")
    target_kind = str(target.get("kind", "") or "")
    candidate_hash = _sha256_text(_canonical_json(candidate))

    # Goal identity is semantic. Raw wording, profile identity, model identity and
    # provider request/response hashes are provenance only and therefore do not
    # fragment Strategy Memory for equivalent requests. Preferred strategies are
    # advisory hints and likewise do not define the user's goal identity.
    semantic_request = {
        "schema": ENVIRONMENT_GOAL_REQUEST_SCHEMA,
        "goal_id": "",
        "intent": intent,
        "requested_state": requested_state,
        "target": deepcopy(target),
        "side_effect_policy": str(candidate["side_effect_policy"]),
        "preferred_strategies": list(candidate["preferred_strategies"]),
        "constraints": deepcopy(candidate.get("constraints", {})),
        "metadata": {},
    }
    goal_id = semantic_goal_id(semantic_request)
    semantic_sha256 = semantic_goal_sha256(semantic_request)
    receipt_id = _stable_id("goal_adapter_receipt", run_id, invocation_id, node_id, goal_id)

    constraints = {
        **deepcopy(candidate.get("constraints", {})),
        "adapter_profile_id": profile_id,
        "adapter_receipt_id": receipt_id,
        "source_locale": locale,
        "adapter_mode": adapter_mode,
        "candidate_sha256": candidate_hash,
        "provider_id": provider_id if llm_used else "",
        "model_id": model_id if llm_used else "",
        "provider_request_id": provider_request_id if llm_used else "",
        "provider_request_sha256": provider_request_sha256 if llm_used else "",
        "provider_response_sha256": provider_response_sha256 if llm_used else "",
        "provider_finish_reason": provider_finish_reason if llm_used else "",
        "schema_constrained": bool(schema_constrained) if llm_used else False,
    }
    goal_request = normalize_environment_goal_request(
        {
            "schema": ENVIRONMENT_GOAL_REQUEST_SCHEMA,
            "goal_id": goal_id,
            "intent": intent,
            "requested_state": requested_state,
            "target": deepcopy(target),
            "side_effect_policy": str(candidate["side_effect_policy"]),
            "preferred_strategies": list(candidate["preferred_strategies"]),
            "constraints": constraints,
            "metadata": {},
        }
    )
    target_hash = _sha256_text(_canonical_json(target))
    receipt = {
        "schema": GOAL_ADAPTER_RECEIPT_SCHEMA,
        "receipt_id": receipt_id,
        "profile_id": profile_id,
        "adapter_mode": adapter_mode,
        "mapping_id": mapping_id,
        "source_text_sha256": source_hash,
        "source_locale": locale,
        "goal_id": goal_id,
        "semantic_goal_sha256": semantic_sha256,
        "intent": intent,
        "requested_state": requested_state,
        "target_kind": target_kind,
        "target_descriptor_sha256": target_hash,
        "candidate_sha256": candidate_hash,
        "candidate_payload": deepcopy(candidate) if llm_used else {},
        "candidate_count": 1,
        "ambiguity_status": "unambiguous",
        "confidence": float(candidate.get("confidence", 1.0)),
        "run_id": str(run_id or ""),
        "invocation_id": str(invocation_id or ""),
        "node_id": str(node_id or ""),
        "llm_used": bool(llm_used),
        "provider_id": provider_id,
        "model_id": model_id,
        "provider_request_id": provider_request_id,
        "provider_request_sha256": provider_request_sha256,
        "provider_response_sha256": provider_response_sha256,
        "provider_finish_reason": provider_finish_reason,
        "provider_elapsed_ms": int(provider_elapsed_ms),
        "provider_timeout_ms": int(provider_timeout_ms),
        "schema_constrained": bool(schema_constrained),
        "adaptation_disposition": disposition,
        "provider_direct_execution": False,
        "real_input": False,
        "shell_enabled": False,
        "memory_write": False,
        "blueprint_mutated": False,
    }
    return NaturalLanguageGoalAdapterResult(
        True,
        environment_goal_request=goal_request,
        target_descriptor=target,
        adapter_receipt=receipt,
        detail=(
            "schema-constrained model candidate admitted to typed goal contracts"
            if llm_used
            else "exact approved natural-language mapping adapted to typed goal contracts"
        ),
        llm_used=bool(llm_used),
        provider_id=provider_id,
        model_id=model_id,
        provider_request_id=provider_request_id,
        provider_request_sha256=provider_request_sha256,
        provider_response_sha256=provider_response_sha256,
        provider_finish_reason=provider_finish_reason,
        provider_elapsed_ms=int(provider_elapsed_ms),
        provider_timeout_ms=int(provider_timeout_ms),
        schema_constrained=bool(schema_constrained),
        disposition=disposition,
        contract=contract,
    )


class DeterministicNaturalLanguageGoalAdapter:
    """Host-owned exact phrase adapter retained as the P7A deterministic mode."""

    def adapt(
        self,
        user_goal_text: dict[str, Any],
        profile: dict[str, Any],
        run_id: str,
        invocation_id: str,
        node_id: str,
    ) -> NaturalLanguageGoalAdapterResult:
        text_error = _text_payload_error(user_goal_text)
        if text_error:
            return NaturalLanguageGoalAdapterResult(False, error_code=text_error, detail=text_error)
        profile_error = _deterministic_profile_error(profile)
        if profile_error:
            return NaturalLanguageGoalAdapterResult(False, error_code=profile_error, detail=profile_error)

        text = _normalize_text(str(user_goal_text.get("text", "") or ""))
        locale = str(user_goal_text.get("locale", "") or "").strip()
        max_text_length = int(profile.get("max_text_length", 0) or 0)
        if len(text) > max_text_length:
            return NaturalLanguageGoalAdapterResult(
                False, error_code="USER_GOAL_TEXT_TOO_LONG", detail=f"text length {len(text)} exceeds {max_text_length}"
            )
        if _contains_forbidden_text(text):
            return NaturalLanguageGoalAdapterResult(
                False,
                error_code="USER_GOAL_TEXT_FORBIDDEN_INTENT",
                detail="natural-language request contains executable shell/code intent outside the typed request boundary",
            )
        if locale not in set(_string_list(profile.get("allowed_locales"))):
            return NaturalLanguageGoalAdapterResult(
                False, error_code="USER_GOAL_LOCALE_NOT_ALLOWED", detail=f"locale {locale!r} is not allowed"
            )

        key = _normalized_match_key(text)
        candidates: list[dict[str, Any]] = []
        for raw_mapping in list(profile.get("phrase_mappings", []) or []):
            if not isinstance(raw_mapping, dict):
                continue
            phrase = _normalize_text(str(raw_mapping.get("phrase", "") or ""))
            mapping_locale = str(raw_mapping.get("locale", "") or "").strip()
            if mapping_locale == locale and _normalized_match_key(phrase) == key:
                candidates.append(deepcopy(raw_mapping))
        if not candidates:
            return NaturalLanguageGoalAdapterResult(
                False,
                error_code="USER_GOAL_PHRASE_UNMAPPED",
                detail="no exact profile-approved phrase mapping exists",
                disposition="NEEDS_CLARIFICATION",
                clarification_code="NO_APPROVED_MAPPING",
                clarification_prompt="当前输入没有唯一的已批准目标映射；请明确目标或使用已配置的表达。",
            )
        if len(candidates) != 1:
            return NaturalLanguageGoalAdapterResult(
                False,
                error_code="USER_GOAL_PHRASE_AMBIGUOUS",
                detail=f"exact phrase matched {len(candidates)} mappings",
                disposition="NEEDS_CLARIFICATION",
                clarification_code="MULTIPLE_APPROVED_MAPPINGS",
                clarification_prompt="当前输入对应多个已批准目标；请补充信息以唯一确定目标。",
            )

        mapping = candidates[0]
        forbidden_path = _forbidden_key_path(mapping)
        if forbidden_path:
            return NaturalLanguageGoalAdapterResult(
                False, error_code="GOAL_ADAPTER_MAPPING_FORBIDDEN_FIELD", detail=f"forbidden field at {forbidden_path}"
            )
        candidate = {
            "schema": CONSTRAINED_GOAL_MODEL_CANDIDATE_SCHEMA,
            "intent": str(mapping.get("intent", "") or "").strip(),
            "requested_state": str(mapping.get("requested_state", "") or "").strip(),
            "target": deepcopy(mapping.get("target", {})),
            "side_effect_policy": str(mapping.get("side_effect_policy", "OBSERVE") or "OBSERVE").strip(),
            "preferred_strategies": _string_list(mapping.get("preferred_strategies")),
            "constraints": deepcopy(mapping.get("constraints", {})),
            "ambiguity_status": "unambiguous",
            "confidence": 1.0,
        }
        # Deterministic profiles historically did not need an explicit strategy allowlist.
        deterministic_profile = deepcopy(profile)
        deterministic_profile["preferred_strategy_allowlist"] = list(candidate["preferred_strategies"])
        validated, code, detail = _validated_candidate(candidate, deterministic_profile)
        if code:
            return NaturalLanguageGoalAdapterResult(False, error_code=code, detail=detail)
        mapping_id = str(mapping.get("mapping_id", "") or "").strip() or _stable_id(
            "goal_mapping", str(profile.get("profile_id", "") or ""), locale, text, validated["target"]
        )
        canonical_phrase = str(mapping.get("phrase", "") or "").strip()
        disposition = (
            "ACCEPT"
            if str(user_goal_text.get("text", "") or "") == canonical_phrase
            else "ACCEPT_WITH_NORMALIZATION"
        )
        return _build_adapted_result(
            text=text,
            locale=locale,
            profile=profile,
            candidate=validated,
            run_id=run_id,
            invocation_id=invocation_id,
            node_id=node_id,
            adapter_mode="deterministic_phrase_map",
            mapping_id=mapping_id,
            disposition=disposition,
        )


def _invoke_provider_with_timeout(
    provider: ConstrainedGoalModelProvider,
    request: dict[str, Any],
    timeout_ms: int,
) -> tuple[ConstrainedGoalModelProviderResult | None, int, bool, Exception | None]:
    """Invoke one candidate-only provider behind the configured wait budget.

    Canonical external providers expose ``invoke_bounded`` and own a process-
    isolated lifecycle, so the adapter calls that host boundary directly. The
    historical plain-callable path remains only for focused compatibility
    fixtures and keeps its older daemon-thread late-result fencing semantics.
    """

    bounded = getattr(provider, "invoke_bounded", None)
    if callable(bounded):
        try:
            value = bounded(deepcopy(request), int(timeout_ms))
        except Exception as exc:
            return None, 0, False, exc
        if not isinstance(value, tuple) or len(value) != 4:
            return None, 0, False, TypeError("bounded provider host must return a 4-tuple invocation outcome")
        result, elapsed_ms, timed_out, exception = value
        return result, int(elapsed_ms or 0), bool(timed_out), exception

    result_queue: Queue[tuple[str, Any]] = Queue(maxsize=1)
    started = monotonic()

    def worker() -> None:
        try:
            value = provider(deepcopy(request))
            try:
                result_queue.put_nowait(("result", value))
            except Exception:
                pass
        except Exception as exc:  # provider failure is converted to a typed refusal
            try:
                result_queue.put_nowait(("error", exc))
            except Exception:
                pass

    thread = Thread(
        target=worker,
        name=f"goal-model-provider-{str(request.get('request_id', '') or '')[-12:]}",
        daemon=True,
    )
    thread.start()
    try:
        kind, value = result_queue.get(timeout=max(0.001, timeout_ms / 1000.0))
    except Empty:
        elapsed_ms = max(0, int((monotonic() - started) * 1000))
        return None, elapsed_ms, True, None
    elapsed_ms = max(0, int((monotonic() - started) * 1000))
    if kind == "error":
        return None, elapsed_ms, False, value
    return value, elapsed_ms, False, None


class ConstrainedLLMNaturalLanguageGoalAdapter:
    """Host-owned adapter around one schema-constrained language-model provider.

    The provider may only return a typed candidate. It receives no input, shell,
    Blueprint mutation, StrategyMemory write or Provider execution authority.
    """

    def __init__(self, provider: ConstrainedGoalModelProvider | None) -> None:
        self._provider = provider

    @staticmethod
    def _result(*args: Any, **kwargs: Any) -> NaturalLanguageGoalAdapterResult:
        kwargs.setdefault("contract", CONSTRAINED_LLM_GOAL_ADAPTER_CONTRACT)
        return NaturalLanguageGoalAdapterResult(*args, **kwargs)

    def adapt(
        self,
        user_goal_text: dict[str, Any],
        profile: dict[str, Any],
        run_id: str,
        invocation_id: str,
        node_id: str,
    ) -> NaturalLanguageGoalAdapterResult:
        text_error = _text_payload_error(user_goal_text)
        if text_error:
            return self._result(False, error_code=text_error, detail=text_error, llm_used=True)
        profile_error = _constrained_profile_error(profile)
        if profile_error:
            return self._result(False, error_code=profile_error, detail=profile_error, llm_used=True)
        if self._provider is None:
            return self._result(
                False,
                error_code="CONSTRAINED_GOAL_MODEL_PROVIDER_UNAVAILABLE",
                detail="host-owned schema-constrained goal model provider is unavailable",
                llm_used=True,
            )

        text = _normalize_text(str(user_goal_text.get("text", "") or ""))
        locale = str(user_goal_text.get("locale", "") or "").strip()
        max_text_length = int(profile.get("max_text_length", 0) or 0)
        if len(text) > max_text_length:
            return self._result(
                False,
                error_code="USER_GOAL_TEXT_TOO_LONG",
                detail=f"text length {len(text)} exceeds {max_text_length}",
                llm_used=True,
            )
        if _contains_forbidden_text(text):
            return self._result(
                False,
                error_code="USER_GOAL_TEXT_FORBIDDEN_INTENT",
                detail="natural-language request contains executable shell/code intent outside the typed request boundary",
                llm_used=True,
            )
        if locale not in set(_string_list(profile.get("allowed_locales"))):
            return self._result(
                False,
                error_code="USER_GOAL_LOCALE_NOT_ALLOWED",
                detail=f"locale {locale!r} is not allowed",
                llm_used=True,
            )

        provider_id = str(profile.get("model_provider_id", "") or "").strip()
        model_id = str(profile.get("model_id", "") or "").strip()
        profile_id = str(profile.get("profile_id", "") or "").strip()
        source_hash = _sha256_text(f"{locale}\n{text}")
        request_id = _stable_id(
            "goal_model_request", run_id, invocation_id, node_id, profile_id, provider_id, model_id, source_hash
        )
        request = {
            "schema": CONSTRAINED_GOAL_MODEL_REQUEST_SCHEMA,
            "request_id": request_id,
            "run_id": str(run_id or ""),
            "invocation_id": str(invocation_id or ""),
            "node_id": str(node_id or ""),
            "provider_id": provider_id,
            "model_id": model_id,
            "user_goal_text": {
                "schema": USER_GOAL_TEXT_SCHEMA,
                "text": text,
                "locale": locale,
                "source_text_sha256": source_hash,
            },
            "response_schema": {
                "schema_id": CONSTRAINED_GOAL_MODEL_CANDIDATE_SCHEMA,
                "additional_properties": False,
                "candidate_count": 1,
                "intent_allowlist": _string_list(profile.get("intent_allowlist")),
                "target_kind_allowlist": _string_list(profile.get("target_kind_allowlist")),
                "side_effect_allowlist": _string_list(profile.get("side_effect_allowlist")),
                "preferred_strategy_allowlist": _string_list(profile.get("preferred_strategy_allowlist")),
            },
            "timeout_ms": int(profile.get("provider_timeout_ms", 0) or 0),
            "execution_authority": {
                "provider_direct_execution": False,
                "real_input": False,
                "shell": False,
                "strategy_memory_write": False,
                "blueprint_mutation": False,
            },
        }
        provider_timeout_ms = int(profile.get("provider_timeout_ms", 0) or 0)
        request_hash = _sha256_text(_canonical_json(request))
        provider_result, provider_elapsed_ms, provider_timed_out, provider_exception = (
            _invoke_provider_with_timeout(self._provider, request, provider_timeout_ms)
        )
        if provider_timed_out:
            return self._result(
                False,
                error_code="CONSTRAINED_GOAL_MODEL_PROVIDER_TIMEOUT",
                detail=f"provider exceeded {provider_timeout_ms} ms; late result is ignored",
                llm_used=True,
                provider_id=provider_id,
                model_id=model_id,
                provider_request_id=request_id,
                provider_request_sha256=request_hash,
                provider_elapsed_ms=provider_elapsed_ms,
                provider_timeout_ms=provider_timeout_ms,
                schema_constrained=True,
            )
        if provider_exception is not None:
            return self._result(
                False,
                error_code="CONSTRAINED_GOAL_MODEL_PROVIDER_EXCEPTION",
                detail=f"{type(provider_exception).__name__}: {provider_exception}",
                llm_used=True,
                provider_id=provider_id,
                model_id=model_id,
                provider_request_id=request_id,
                provider_request_sha256=request_hash,
                provider_elapsed_ms=provider_elapsed_ms,
                provider_timeout_ms=provider_timeout_ms,
                schema_constrained=True,
            )
        if not isinstance(provider_result, ConstrainedGoalModelProviderResult):
            return self._result(
                False,
                error_code="CONSTRAINED_GOAL_MODEL_PROVIDER_RESULT_INVALID",
                detail=f"expected ConstrainedGoalModelProviderResult, got {type(provider_result).__name__}",
                llm_used=True,
                provider_id=provider_id,
                model_id=model_id,
                provider_request_id=request_id,
                provider_request_sha256=request_hash,
                provider_elapsed_ms=provider_elapsed_ms,
                provider_timeout_ms=provider_timeout_ms,
                schema_constrained=True,
            )
        if provider_result.provider_id != provider_id or provider_result.model_id != model_id:
            return self._result(
                False,
                error_code="CONSTRAINED_GOAL_MODEL_PROVIDER_IDENTITY_MISMATCH",
                detail="provider/model identity does not match the Saved profile",
                llm_used=True,
                provider_id=provider_result.provider_id,
                model_id=provider_result.model_id,
                provider_request_id=provider_result.request_id,
                provider_request_sha256=request_hash,
                provider_elapsed_ms=provider_elapsed_ms,
                provider_timeout_ms=provider_timeout_ms,
                schema_constrained=provider_result.schema_constrained,
            )
        if provider_result.request_id != request_id:
            return self._result(
                False,
                error_code="CONSTRAINED_GOAL_MODEL_REQUEST_ID_MISMATCH",
                detail="provider result does not reference the exact request",
                llm_used=True,
                provider_id=provider_id,
                model_id=model_id,
                provider_request_id=provider_result.request_id,
                provider_request_sha256=request_hash,
                provider_elapsed_ms=provider_elapsed_ms,
                provider_timeout_ms=provider_timeout_ms,
                schema_constrained=provider_result.schema_constrained,
            )
        if not provider_result.ok:
            return self._result(
                False,
                error_code=provider_result.error_code or "CONSTRAINED_GOAL_MODEL_PROVIDER_FAILED",
                detail=provider_result.detail or provider_result.error_code,
                llm_used=True,
                provider_id=provider_id,
                model_id=model_id,
                provider_request_id=request_id,
                schema_constrained=provider_result.schema_constrained,
            )
        if not provider_result.schema_constrained:
            return self._result(
                False,
                error_code="CONSTRAINED_GOAL_MODEL_SCHEMA_CONSTRAINT_MISSING",
                detail="provider did not attest schema-constrained output",
                llm_used=True,
                provider_id=provider_id,
                model_id=model_id,
                provider_request_id=request_id,
            )
        if provider_result.finish_reason != "schema_complete":
            return self._result(
                False,
                error_code="CONSTRAINED_GOAL_MODEL_FINISH_REASON_INVALID",
                detail=f"finish_reason={provider_result.finish_reason!r}",
                llm_used=True,
                provider_id=provider_id,
                model_id=model_id,
                provider_request_id=request_id,
                provider_request_sha256=request_hash,
                provider_finish_reason=provider_result.finish_reason,
                provider_elapsed_ms=provider_elapsed_ms,
                provider_timeout_ms=provider_timeout_ms,
                schema_constrained=True,
            )
        if provider_result.candidate_count != 1:
            return self._result(
                False,
                error_code="CONSTRAINED_GOAL_MODEL_CANDIDATE_COUNT_INVALID",
                detail=f"candidate_count={provider_result.candidate_count}",
                llm_used=True,
                provider_id=provider_id,
                model_id=model_id,
                provider_request_id=request_id,
                provider_request_sha256=request_hash,
                provider_elapsed_ms=provider_elapsed_ms,
                provider_timeout_ms=provider_timeout_ms,
                schema_constrained=True,
            )
        if provider_result.tool_call_count or provider_result.direct_execution or provider_result.side_effect_performed:
            return self._result(
                False,
                error_code="CONSTRAINED_GOAL_MODEL_DIRECT_EXECUTION_FORBIDDEN",
                detail="provider reported a tool call, direct execution or side effect",
                llm_used=True,
                provider_id=provider_id,
                model_id=model_id,
                provider_request_id=request_id,
                provider_request_sha256=request_hash,
                provider_elapsed_ms=provider_elapsed_ms,
                provider_timeout_ms=provider_timeout_ms,
                schema_constrained=True,
            )

        candidate, code, detail = _validated_candidate(provider_result.candidate, profile)
        if code:
            return self._result(
                False,
                error_code=code,
                detail=detail,
                llm_used=True,
                provider_id=provider_id,
                model_id=model_id,
                provider_request_id=request_id,
                provider_request_sha256=request_hash,
                provider_response_sha256=_sha256_text(_canonical_json(provider_result.to_dict())),
                provider_finish_reason=provider_result.finish_reason,
                provider_elapsed_ms=provider_elapsed_ms,
                provider_timeout_ms=provider_timeout_ms,
                schema_constrained=True,
            )
        response_hash = _sha256_text(_canonical_json(provider_result.to_dict()))
        return _build_adapted_result(
            text=text,
            locale=locale,
            profile=profile,
            candidate=candidate,
            run_id=run_id,
            invocation_id=invocation_id,
            node_id=node_id,
            adapter_mode="schema_constrained_llm",
            llm_used=True,
            provider_id=provider_id,
            model_id=model_id,
            provider_request_id=request_id,
            provider_request_sha256=request_hash,
            provider_response_sha256=response_hash,
            provider_finish_reason=provider_result.finish_reason,
            provider_elapsed_ms=provider_elapsed_ms,
            provider_timeout_ms=provider_timeout_ms,
            schema_constrained=True,
            contract=CONSTRAINED_LLM_GOAL_ADAPTER_CONTRACT,
        )


def _deterministic_mapping_candidate_for_admission(
    profile: dict[str, Any],
    mapping_id: str,
) -> tuple[dict[str, Any], str, str]:
    matches = [
        deepcopy(item)
        for item in list(profile.get("phrase_mappings", []) or [])
        if isinstance(item, dict) and str(item.get("mapping_id", "") or "").strip() == mapping_id
    ]
    if len(matches) != 1:
        return {}, "GOAL_ADMISSION_MAPPING_NOT_UNIQUE", f"mapping_id={mapping_id!r} count={len(matches)}"
    mapping = matches[0]
    candidate = {
        "schema": CONSTRAINED_GOAL_MODEL_CANDIDATE_SCHEMA,
        "intent": str(mapping.get("intent", "") or "").strip(),
        "requested_state": str(mapping.get("requested_state", "") or "").strip(),
        "target": deepcopy(mapping.get("target", {})),
        "side_effect_policy": str(mapping.get("side_effect_policy", "OBSERVE") or "OBSERVE").strip(),
        "preferred_strategies": _string_list(mapping.get("preferred_strategies")),
        "constraints": deepcopy(mapping.get("constraints", {})),
        "ambiguity_status": "unambiguous",
        "confidence": 1.0,
    }
    admission_profile = deepcopy(profile)
    # P7A historically derives this narrow allowlist from the exact approved
    # mapping. Admission independently reconstructs the same bounded set.
    admission_profile["preferred_strategy_allowlist"] = list(candidate["preferred_strategies"])
    return _validated_candidate(candidate, admission_profile)


def _candidate_matches_canonical_request(
    candidate: dict[str, Any],
    request: dict[str, Any],
) -> tuple[bool, str]:
    candidate_request = {
        "schema": ENVIRONMENT_GOAL_REQUEST_SCHEMA,
        "goal_id": request.get("goal_id", ""),
        "intent": str(candidate.get("intent", "") or ""),
        "requested_state": str(candidate.get("requested_state", "") or ""),
        "target": deepcopy(candidate.get("target", {})),
        "side_effect_policy": str(candidate.get("side_effect_policy", "") or ""),
        "preferred_strategies": list(candidate.get("preferred_strategies", []) or []),
        "constraints": deepcopy(candidate.get("constraints", {})),
        "metadata": {},
    }
    try:
        expected_semantic = semantic_environment_goal_payload(candidate_request)
    except EnvironmentGoalContractError as exc:
        return False, str(exc)
    if expected_semantic != semantic_environment_goal_payload(request):
        return False, "candidate semantic goal differs from admitted request"
    if list(candidate.get("preferred_strategies", []) or []) != list(request.get("preferred_strategies", []) or []):
        return False, "candidate preferred strategies differ from admitted request"
    return True, ""


def admit_adapted_goal(
    environment_goal_request: Any,
    target_descriptor: Any,
    adapter_receipt: Any,
    goal_adapter_profile: Any = None,
) -> AdaptedGoalAdmissionResult:
    if not isinstance(environment_goal_request, dict):
        return AdaptedGoalAdmissionResult(False, error_code="ADAPTED_GOAL_REQUEST_MISSING", detail="request missing")
    if not isinstance(target_descriptor, dict):
        return AdaptedGoalAdmissionResult(False, error_code="ADAPTED_TARGET_DESCRIPTOR_MISSING", detail="target missing")
    if not isinstance(adapter_receipt, dict):
        return AdaptedGoalAdmissionResult(False, error_code="GOAL_ADAPTER_RECEIPT_MISSING", detail="receipt missing")
    if not isinstance(goal_adapter_profile, dict):
        return AdaptedGoalAdmissionResult(
            False,
            error_code="GOAL_ADAPTER_PROFILE_REQUIRED_FOR_ADMISSION",
            detail="goal admission requires the exact saved GoalAdapterProfile resource",
        )

    adapter_mode = str(adapter_receipt.get("adapter_mode", "") or "")
    if adapter_mode == "deterministic_phrase_map":
        profile_error = _deterministic_profile_error(goal_adapter_profile)
    elif adapter_mode == "schema_constrained_llm":
        profile_error = _constrained_profile_error(goal_adapter_profile)
    else:
        return AdaptedGoalAdmissionResult(False, error_code="GOAL_ADAPTER_RECEIPT_MODE_UNSUPPORTED", detail=adapter_mode)
    if profile_error:
        return AdaptedGoalAdmissionResult(False, error_code=profile_error, detail=profile_error)

    try:
        request = canonicalize_environment_goal_request(environment_goal_request)
    except EnvironmentGoalContractError as exc:
        return AdaptedGoalAdmissionResult(False, error_code=str(exc).split(":", 1)[0], detail=str(exc))
    try:
        target = normalize_target_descriptor(target_descriptor)
    except EnvironmentGoalContractError as exc:
        return AdaptedGoalAdmissionResult(False, error_code=str(exc).split(":", 1)[0], detail=str(exc))
    if request != environment_goal_request:
        return AdaptedGoalAdmissionResult(
            False,
            error_code="ADAPTED_GOAL_REQUEST_NOT_CANONICAL",
            detail="runtime adapted goal request must already be the canonical EnvironmentGoalRequest snapshot",
        )
    if target != target_descriptor:
        return AdaptedGoalAdmissionResult(
            False,
            error_code="ADAPTED_TARGET_DESCRIPTOR_NOT_CANONICAL",
            detail="runtime target descriptor must already be canonical",
        )
    if str(adapter_receipt.get("schema", "") or "") != GOAL_ADAPTER_RECEIPT_SCHEMA:
        return AdaptedGoalAdmissionResult(False, error_code="GOAL_ADAPTER_RECEIPT_SCHEMA_INVALID", detail="receipt schema invalid")
    if _forbidden_key_path(request) or _forbidden_key_path(target):
        return AdaptedGoalAdmissionResult(False, error_code="ADAPTED_GOAL_FORBIDDEN_FIELD", detail="adapted goal contains forbidden executable field")

    goal_id = str(request.get("goal_id", "") or "")
    receipt_goal_id = str(adapter_receipt.get("goal_id", "") or "")
    receipt_id = str(adapter_receipt.get("receipt_id", "") or "")
    expected_goal_id = semantic_goal_id(request)
    expected_semantic_sha256 = semantic_goal_sha256(request)
    if not goal_id or goal_id != expected_goal_id:
        return AdaptedGoalAdmissionResult(
            False,
            error_code="ADAPTED_GOAL_SEMANTIC_ID_MISMATCH",
            detail="goal_id is not derived from the canonical semantic request",
        )
    if goal_id != receipt_goal_id:
        return AdaptedGoalAdmissionResult(False, error_code="ADAPTED_GOAL_ID_MISMATCH", detail="request and receipt goal_id mismatch")
    if str(adapter_receipt.get("semantic_goal_sha256", "") or "") != expected_semantic_sha256:
        return AdaptedGoalAdmissionResult(
            False,
            error_code="ADAPTED_GOAL_SEMANTIC_HASH_MISMATCH",
            detail="receipt semantic goal hash does not match canonical request",
        )
    if request.get("target") != target:
        return AdaptedGoalAdmissionResult(False, error_code="ADAPTED_TARGET_MISMATCH", detail="request target and descriptor differ")
    expected_target_hash = _sha256_text(_canonical_json(target))
    if str(adapter_receipt.get("target_descriptor_sha256", "") or "") != expected_target_hash:
        return AdaptedGoalAdmissionResult(False, error_code="ADAPTED_TARGET_HASH_MISMATCH", detail="target descriptor hash mismatch")

    constraints = request.get("constraints", {})
    if str(constraints.get("adapter_receipt_id", "") or "") != receipt_id:
        return AdaptedGoalAdmissionResult(False, error_code="ADAPTED_RECEIPT_LINK_MISMATCH", detail="request does not reference exact adapter receipt")
    profile_id = str(goal_adapter_profile.get("profile_id", "") or "")
    if str(adapter_receipt.get("profile_id", "") or "") != profile_id:
        return AdaptedGoalAdmissionResult(False, error_code="GOAL_ADAPTER_PROFILE_RECEIPT_MISMATCH", detail="receipt profile_id differs from saved profile")
    if str(constraints.get("adapter_profile_id", "") or "") != profile_id:
        return AdaptedGoalAdmissionResult(False, error_code="GOAL_ADAPTER_PROFILE_REQUEST_MISMATCH", detail="request profile linkage differs from saved profile")
    if str(constraints.get("adapter_mode", "") or "") != adapter_mode:
        return AdaptedGoalAdmissionResult(False, error_code="GOAL_ADAPTER_MODE_REQUEST_MISMATCH", detail="request adapter mode differs from receipt")
    if adapter_receipt.get("ambiguity_status") != "unambiguous" or int(adapter_receipt.get("candidate_count", 0) or 0) != 1:
        return AdaptedGoalAdmissionResult(False, error_code="ADAPTED_GOAL_NOT_UNAMBIGUOUS", detail="adapter result is not uniquely resolved")
    disposition = str(adapter_receipt.get("adaptation_disposition", "ACCEPT") or "ACCEPT")
    if disposition not in ADMITTED_ADAPTATION_DISPOSITIONS:
        return AdaptedGoalAdmissionResult(
            False,
            error_code="ADAPTED_GOAL_DISPOSITION_NOT_ADMITTED",
            detail=f"adaptation disposition {disposition!r} requires a new command/new run",
        )
    try:
        confidence = float(adapter_receipt.get("confidence", 0.0) or 0.0)
        minimum_confidence = float(goal_adapter_profile.get("minimum_confidence", 0.0) or 0.0)
    except Exception:
        return AdaptedGoalAdmissionResult(False, error_code="GOAL_ADAPTER_CONFIDENCE_INVALID", detail="confidence is not numeric")
    if confidence < minimum_confidence:
        return AdaptedGoalAdmissionResult(
            False,
            error_code="GOAL_ADMISSION_CONFIDENCE_BELOW_MINIMUM",
            detail=f"confidence={confidence} minimum={minimum_confidence}",
        )
    if any(bool(adapter_receipt.get(key, False)) for key in ("provider_direct_execution", "real_input", "shell_enabled", "memory_write", "blueprint_mutated")):
        return AdaptedGoalAdmissionResult(False, error_code="ADAPTED_GOAL_SIDE_EFFECT_FACT_INVALID", detail="adapter receipt claims forbidden side effects")

    if str(request.get("intent", "") or "") not in set(_string_list(goal_adapter_profile.get("intent_allowlist"))):
        return AdaptedGoalAdmissionResult(False, error_code="GOAL_ADMISSION_INTENT_NOT_ALLOWED", detail=str(request.get("intent", "") or ""))
    target_kind = str(target.get("kind", "") or "")
    if target_kind not in set(_string_list(goal_adapter_profile.get("target_kind_allowlist"))):
        return AdaptedGoalAdmissionResult(False, error_code="GOAL_ADMISSION_TARGET_KIND_NOT_ALLOWED", detail=target_kind)
    side_effect = str(request.get("side_effect_policy", "") or "")
    if side_effect not in set(_string_list(goal_adapter_profile.get("side_effect_allowlist"))):
        return AdaptedGoalAdmissionResult(False, error_code="GOAL_ADMISSION_SIDE_EFFECT_NOT_ALLOWED", detail=side_effect)

    llm_used = bool(adapter_receipt.get("llm_used", False))
    if adapter_mode == "deterministic_phrase_map":
        if llm_used:
            return AdaptedGoalAdmissionResult(False, error_code="DETERMINISTIC_ADAPTER_LLM_FACT_INVALID", detail="deterministic adapter cannot claim LLM use")
        mapping_id = str(adapter_receipt.get("mapping_id", "") or "")
        if not mapping_id:
            return AdaptedGoalAdmissionResult(False, error_code="GOAL_ADMISSION_MAPPING_ID_MISSING", detail="deterministic receipt has no mapping_id")
        candidate, code, detail = _deterministic_mapping_candidate_for_admission(goal_adapter_profile, mapping_id)
        if code:
            return AdaptedGoalAdmissionResult(False, error_code=code, detail=detail)
        matches, mismatch = _candidate_matches_canonical_request(candidate, request)
        if not matches:
            return AdaptedGoalAdmissionResult(False, error_code="GOAL_ADMISSION_MAPPING_REQUEST_MISMATCH", detail=mismatch)
    else:
        if not llm_used or not bool(adapter_receipt.get("schema_constrained", False)):
            return AdaptedGoalAdmissionResult(False, error_code="LLM_ADAPTER_SCHEMA_FACT_INVALID", detail="LLM adapter must be schema constrained")
        for key in (
            "provider_id",
            "model_id",
            "provider_request_id",
            "provider_request_sha256",
            "provider_response_sha256",
            "provider_finish_reason",
        ):
            if not str(adapter_receipt.get(key, "") or "").strip():
                return AdaptedGoalAdmissionResult(False, error_code="LLM_ADAPTER_PROVIDER_PROVENANCE_MISSING", detail=key)
        if str(adapter_receipt.get("provider_id", "") or "") != str(goal_adapter_profile.get("model_provider_id", "") or ""):
            return AdaptedGoalAdmissionResult(False, error_code="LLM_ADAPTER_PROVIDER_NOT_PROFILE_BOUND", detail="provider_id differs from saved profile")
        if str(adapter_receipt.get("model_id", "") or "") != str(goal_adapter_profile.get("model_id", "") or ""):
            return AdaptedGoalAdmissionResult(False, error_code="LLM_ADAPTER_MODEL_NOT_PROFILE_BOUND", detail="model_id differs from saved profile")
        candidate_payload = adapter_receipt.get("candidate_payload")
        if not isinstance(candidate_payload, dict) or _forbidden_key_path(candidate_payload):
            return AdaptedGoalAdmissionResult(False, error_code="LLM_ADAPTER_CANDIDATE_PAYLOAD_INVALID", detail="candidate payload missing or forbidden")
        candidate_hash = _sha256_text(_canonical_json(candidate_payload))
        if candidate_hash != str(adapter_receipt.get("candidate_sha256", "") or ""):
            return AdaptedGoalAdmissionResult(False, error_code="LLM_ADAPTER_CANDIDATE_HASH_MISMATCH", detail="candidate hash mismatch")
        if candidate_hash != str(constraints.get("candidate_sha256", "") or ""):
            return AdaptedGoalAdmissionResult(False, error_code="LLM_ADAPTER_REQUEST_CANDIDATE_LINK_MISMATCH", detail="goal request does not reference exact candidate")
        validated_candidate, code, detail = _validated_candidate(candidate_payload, goal_adapter_profile)
        if code:
            return AdaptedGoalAdmissionResult(False, error_code=code, detail=detail)
        matches, mismatch = _candidate_matches_canonical_request(validated_candidate, request)
        if not matches:
            return AdaptedGoalAdmissionResult(False, error_code="LLM_ADAPTER_CANDIDATE_REQUEST_MISMATCH", detail=mismatch)
        for key in (
            "provider_id",
            "model_id",
            "provider_request_id",
            "provider_request_sha256",
            "provider_response_sha256",
            "provider_finish_reason",
        ):
            if str(constraints.get(key, "") or "") != str(adapter_receipt.get(key, "") or ""):
                return AdaptedGoalAdmissionResult(False, error_code="LLM_ADAPTER_PROVIDER_PROVENANCE_LINK_MISMATCH", detail=key)
        if constraints.get("schema_constrained") is not True:
            return AdaptedGoalAdmissionResult(False, error_code="LLM_ADAPTER_SCHEMA_PROVENANCE_LINK_MISMATCH", detail="goal request does not preserve schema-constrained provider provenance")

    # Detached canonical snapshot: downstream consumers receive a fresh value that
    # cannot share nested mutable objects with adapter/provider input structures.
    admitted_snapshot = canonicalize_environment_goal_request(request)
    return AdaptedGoalAdmissionResult(
        True,
        admitted_goal_request=admitted_snapshot,
        goal_id=goal_id,
        target_kind=target_kind,
        receipt_id=receipt_id,
        detail="canonical typed EnvironmentGoalRequest independently admitted against the exact saved profile",
    )


def profile_supported_modes() -> tuple[str, ...]:
    return SUPPORTED_ADAPTER_MODES


def forbidden_field_names() -> frozenset[str]:
    return _FORBIDDEN_KEYS


def validate_goal_adapter_profile_for_authoring(profile: Any) -> list[str]:
    """Return deterministic, field-oriented authoring errors without granting runtime authority."""

    if not isinstance(profile, dict):
        return ["GOAL_ADAPTER_PROFILE_MISSING"]
    mode = str(profile.get("adapter_mode", "") or "")
    base_error = (
        _deterministic_profile_error(profile)
        if mode == "deterministic_phrase_map"
        else _constrained_profile_error(profile)
        if mode == "schema_constrained_llm"
        else _profile_common_error(profile) or "GOAL_ADAPTER_MODE_UNSUPPORTED"
    )
    errors: list[str] = []
    if base_error:
        errors.append(base_error)
        return errors
    if mode != "deterministic_phrase_map":
        return errors

    seen_ids: set[str] = set()
    seen_phrases: set[tuple[str, str]] = set()
    allowed_locales = set(_string_list(profile.get("allowed_locales")))
    for index, raw_mapping in enumerate(list(profile.get("phrase_mappings", []) or [])):
        path = f"phrase_mappings[{index}]"
        if not isinstance(raw_mapping, dict):
            errors.append(f"{path}: GOAL_ADAPTER_MAPPING_OBJECT_REQUIRED")
            continue
        mapping_id = str(raw_mapping.get("mapping_id", "") or "").strip()
        phrase = _normalize_text(str(raw_mapping.get("phrase", "") or ""))
        locale = str(raw_mapping.get("locale", "") or "").strip()
        if not mapping_id:
            errors.append(f"{path}.mapping_id: GOAL_ADAPTER_MAPPING_ID_MISSING")
        elif mapping_id in seen_ids:
            errors.append(f"{path}.mapping_id: GOAL_ADAPTER_MAPPING_ID_DUPLICATE")
        else:
            seen_ids.add(mapping_id)
        if not phrase:
            errors.append(f"{path}.phrase: GOAL_ADAPTER_MAPPING_PHRASE_MISSING")
        if locale not in allowed_locales:
            errors.append(f"{path}.locale: GOAL_ADAPTER_MAPPING_LOCALE_NOT_ALLOWED")
        phrase_key = (locale, _normalized_match_key(phrase))
        if phrase and locale:
            if phrase_key in seen_phrases:
                errors.append(f"{path}.phrase: GOAL_ADAPTER_MAPPING_PHRASE_AMBIGUOUS")
            else:
                seen_phrases.add(phrase_key)
        candidate = {
            "schema": CONSTRAINED_GOAL_MODEL_CANDIDATE_SCHEMA,
            "intent": str(raw_mapping.get("intent", "") or "").strip(),
            "requested_state": str(raw_mapping.get("requested_state", "") or "").strip(),
            "target": deepcopy(raw_mapping.get("target", {})),
            "side_effect_policy": str(raw_mapping.get("side_effect_policy", "OBSERVE") or "OBSERVE").strip(),
            "preferred_strategies": _string_list(raw_mapping.get("preferred_strategies")),
            "constraints": deepcopy(raw_mapping.get("constraints", {})),
            "ambiguity_status": "unambiguous",
            "confidence": 1.0,
        }
        mapping_profile = deepcopy(profile)
        mapping_profile["preferred_strategy_allowlist"] = list(candidate["preferred_strategies"])
        _validated, code, detail = _validated_candidate(candidate, mapping_profile)
        if code:
            errors.append(f"{path}: {code}: {detail}")
    return errors


def normalize_user_goal_text(text: str) -> str:
    return _normalize_text(text)
