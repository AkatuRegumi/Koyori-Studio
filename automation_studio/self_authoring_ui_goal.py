from __future__ import annotations

"""Normal-product Goal authoring bridge for the sealed self-authoring backend.

Phase 14B gives the Qt workbench one bounded authoring operation:

    saved/clean environment seed + natural-language Goal
      -> existing Goal Adapter / Admission
      -> reuse-first composition when explicit learned assets are supplied,
         otherwise the sealed Phase 12 self-authoring fallback
      -> NEW normal Saved Blueprint v2

This module owns authoring only.  It never executes the generated Blueprint,
creates a RuntimePlan execution route, creates a Runner, dispatches input,
promotes a behavior, or writes learning/strategy memory.
"""

from copy import deepcopy
from dataclasses import dataclass, field
from hashlib import sha256
import json
from pathlib import Path
import time
from typing import Any, Iterable

from automation_studio.behavior_reuse import (
    BehaviorReuseDraftResult,
    compose_reused_or_self_authored_behavior,
)
from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.goal_model_provider_host import (
    BoundedGoalModelProviderHost,
    create_default_bounded_goal_model_provider_host,
)
from automation_studio.natural_language_goal_adapter import (
    USER_GOAL_TEXT_SCHEMA,
    AdaptedGoalAdmissionResult,
    ConstrainedLLMNaturalLanguageGoalAdapter,
    DeterministicNaturalLanguageGoalAdapter,
    NaturalLanguageGoalAdapterResult,
    admit_adapted_goal,
)
from automation_studio.nodes import NodeRegistry
from automation_studio.self_authoring_ui_readiness import (
    SelfAuthoringUiReadiness,
    inspect_self_authoring_ui_readiness,
    single_goal_adapter_profile,
)


SELF_AUTHORING_UI_GOAL_REQUEST_SCHEMA = "self_authoring_ui_goal_request_v0_1"
SELF_AUTHORING_UI_GOAL_RESULT_SCHEMA = "self_authoring_ui_goal_result_v0_1"
SELF_AUTHORING_UI_GOAL_CONTRACT = (
    "normal_qt_saved_clean_environment_seed_plus_user_goal_text_to_existing_goal_adapter_"
    "admission_reuse_first_or_sealed_self_authoring_new_normal_saved_blueprint_no_overwrite_"
    "no_runtimeplan_execution_no_runner_no_direct_input_no_promotion_no_memory_write_v0_1"
)


class SelfAuthoringUiGoalError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        self.code = str(code or "SELF_AUTHORING_UI_GOAL_ERROR")
        self.detail = str(detail or "")
        super().__init__(f"{self.code}: {self.detail}" if self.detail else self.code)


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def _stable_id(prefix: str, value: Any) -> str:
    return f"{prefix}.{sha256(_canonical_json(value).encode('utf-8')).hexdigest()[:24]}"


@dataclass(frozen=True, slots=True)
class SelfAuthoringUiGoalRequest:
    seed_blueprint_path: Path
    target_blueprint_path: Path
    raw_goal_text: str
    locale: str
    learned_behavior_paths: tuple[Path, ...] = field(default_factory=tuple)
    request_id: str = ""
    schema: str = SELF_AUTHORING_UI_GOAL_REQUEST_SCHEMA
    contract: str = SELF_AUTHORING_UI_GOAL_CONTRACT

    def __post_init__(self) -> None:
        if not _stable_text(self.raw_goal_text):
            raise SelfAuthoringUiGoalError("SELF_AUTHORING_UI_GOAL_TEXT_EMPTY")
        if not _stable_text(self.locale):
            raise SelfAuthoringUiGoalError("SELF_AUTHORING_UI_GOAL_LOCALE_EMPTY")
        seed = Path(self.seed_blueprint_path).expanduser().resolve(strict=False)
        target = Path(self.target_blueprint_path).expanduser().resolve(strict=False)
        if not seed.exists() or not seed.is_file():
            raise SelfAuthoringUiGoalError("SELF_AUTHORING_UI_SEED_MISSING", str(seed))
        if target == seed:
            raise SelfAuthoringUiGoalError("SELF_AUTHORING_UI_TARGET_IS_SEED", str(target))
        if target.exists():
            raise SelfAuthoringUiGoalError("SELF_AUTHORING_UI_TARGET_ALREADY_EXISTS", str(target))

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "request_id": self.request_id,
            "seed_blueprint_path": Path(self.seed_blueprint_path).as_posix(),
            "target_blueprint_path": Path(self.target_blueprint_path).as_posix(),
            "raw_goal_text": self.raw_goal_text,
            "locale": self.locale,
            "learned_behavior_paths": [Path(item).as_posix() for item in self.learned_behavior_paths],
            "execution_requested": False,
            "input_authority": False,
        }


@dataclass(slots=True)
class SelfAuthoringUiGoalResult:
    request_id: str
    readiness: SelfAuthoringUiReadiness
    adapter: NaturalLanguageGoalAdapterResult
    admission: AdaptedGoalAdmissionResult
    composition: BehaviorReuseDraftResult
    saved_path: Path
    schema: str = SELF_AUTHORING_UI_GOAL_RESULT_SCHEMA
    contract: str = SELF_AUTHORING_UI_GOAL_CONTRACT

    @property
    def goal_id(self) -> str:
        return str(self.admission.goal_id or "")

    @property
    def mode(self) -> str:
        return str(self.composition.mode or "")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "request_id": self.request_id,
            "goal_id": self.goal_id,
            "mode": self.mode,
            "readiness": self.readiness.to_dict(),
            "adapter": self.adapter.to_dict(),
            "admission": self.admission.to_dict(),
            "composition": self.composition.to_dict(),
            "saved_path": self.saved_path.as_posix(),
            "authority": {
                "provider_candidate_only": True,
                "blueprint_authoring": True,
                "runtime_plan_execution": False,
                "runner_created": False,
                "direct_input": False,
                "promotion_performed": False,
                "behavior_learning_write": False,
                "strategy_memory_write": False,
            },
        }


def _adapt_goal(
    text: str,
    locale: str,
    profile: dict[str, Any],
    *,
    request_id: str,
    provider_host: BoundedGoalModelProviderHost | None,
    project_root: str | Path | None,
) -> NaturalLanguageGoalAdapterResult:
    mode = _stable_text(profile.get("adapter_mode"))
    payload = {"schema": USER_GOAL_TEXT_SCHEMA, "text": text, "locale": locale}
    if mode == "deterministic_phrase_map":
        adapter = DeterministicNaturalLanguageGoalAdapter()
    elif mode == "schema_constrained_llm":
        host = provider_host or create_default_bounded_goal_model_provider_host(project_root=project_root)
        diagnostics = host.diagnostics()
        if diagnostics.get("registry_blocked") is True:
            raise SelfAuthoringUiGoalError(
                "SELF_AUTHORING_UI_PROVIDER_REGISTRY_BLOCKED",
                str(diagnostics.get("registry_error", "") or ""),
            )
        provider_id = _stable_text(profile.get("model_provider_id"))
        model_id = _stable_text(profile.get("model_id"))
        provider = host.resolve(provider_id, model_id)
        if provider is None:
            raise SelfAuthoringUiGoalError(
                "SELF_AUTHORING_UI_PROVIDER_NOT_REGISTERED",
                f"{provider_id}/{model_id}",
            )
        adapter = ConstrainedLLMNaturalLanguageGoalAdapter(provider)
    else:
        raise SelfAuthoringUiGoalError("SELF_AUTHORING_UI_ADAPTER_MODE_UNSUPPORTED", mode)

    adapted = adapter.adapt(
        payload,
        deepcopy(profile),
        run_id=request_id,
        invocation_id=f"{request_id}:goal_adapter",
        node_id="self_authoring_ui_goal_adapter",
    )
    if not adapted.ok:
        detail = adapted.detail or adapted.clarification_prompt or adapted.error_code
        raise SelfAuthoringUiGoalError(adapted.error_code or "SELF_AUTHORING_UI_GOAL_ADAPTATION_FAILED", detail)
    return adapted


def author_goal_to_new_blueprint(
    request: SelfAuthoringUiGoalRequest,
    registry: NodeRegistry,
    *,
    provider_host: BoundedGoalModelProviderHost | None = None,
    project_root: str | Path | None = None,
) -> SelfAuthoringUiGoalResult:
    """Author one new normal Saved Blueprint from a stable saved environment seed."""

    seed_path = Path(request.seed_blueprint_path).expanduser().resolve(strict=False)
    target_path = Path(request.target_blueprint_path).expanduser().resolve(strict=False)
    if target_path.exists():
        raise SelfAuthoringUiGoalError("SELF_AUTHORING_UI_TARGET_ALREADY_EXISTS", str(target_path))

    seed_project = load_blueprint_v2(seed_path)
    readiness = inspect_self_authoring_ui_readiness(
        seed_project,
        registry,
        project_path=seed_path,
        dirty=False,
    )
    if not readiness.ready:
        misses = [item.check_id for item in readiness.checks if not item.ok]
        raise SelfAuthoringUiGoalError(
            "SELF_AUTHORING_UI_SEED_NOT_READY",
            ",".join(misses),
        )

    profile = single_goal_adapter_profile(seed_project)
    request_id = _stable_text(request.request_id) or _stable_id(
        "self_authoring_ui_goal",
        {
            "seed": seed_path.as_posix(),
            "target": target_path.as_posix(),
            "text": request.raw_goal_text,
            "locale": request.locale,
            "time_ns": time.time_ns(),
        },
    )
    adapted = _adapt_goal(
        request.raw_goal_text,
        request.locale,
        profile,
        request_id=request_id,
        provider_host=provider_host,
        project_root=project_root,
    )
    admission = admit_adapted_goal(
        adapted.environment_goal_request,
        adapted.target_descriptor,
        adapted.adapter_receipt,
        deepcopy(profile),
    )
    if not admission.ok:
        raise SelfAuthoringUiGoalError(
            admission.error_code or "SELF_AUTHORING_UI_GOAL_ADMISSION_FAILED",
            admission.detail,
        )

    composition = compose_reused_or_self_authored_behavior(
        admission.admitted_goal_request,
        registry,
        seed_blueprint_path=seed_path,
        learned_behavior_paths=tuple(Path(item).expanduser().resolve(strict=False) for item in request.learned_behavior_paths),
        target_path=target_path,
    )
    saved_path = Path(composition.saved_path).expanduser().resolve(strict=False)
    if saved_path != target_path or not saved_path.exists():
        raise SelfAuthoringUiGoalError(
            "SELF_AUTHORING_UI_SAVED_BLUEPRINT_IDENTITY_MISMATCH",
            f"expected={target_path} actual={saved_path}",
        )
    return SelfAuthoringUiGoalResult(
        request_id=request_id,
        readiness=readiness,
        adapter=adapted,
        admission=admission,
        composition=composition,
        saved_path=saved_path,
    )


__all__ = [
    "SELF_AUTHORING_UI_GOAL_REQUEST_SCHEMA",
    "SELF_AUTHORING_UI_GOAL_RESULT_SCHEMA",
    "SELF_AUTHORING_UI_GOAL_CONTRACT",
    "SelfAuthoringUiGoalError",
    "SelfAuthoringUiGoalRequest",
    "SelfAuthoringUiGoalResult",
    "author_goal_to_new_blueprint",
]
