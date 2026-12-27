from __future__ import annotations

from automation_studio.action_effect_verification import causal_verdict_matches

"""V4.500 verified gameplay-skill semantic binding.

This product boundary closes one missing link only:

    existing BodyVocabulary physical primitive
    + explicit saved OutputTransport
    + current product-owned environment/target facts
    + canonical real execution
    + fresh observed SceneState postcondition
    -> durable VERIFIED_PENDING_REVIEW candidate
    -> explicit human approval
    -> existing source-neutral ReviewedLearnedCapabilityAdmissionService

It does not infer gameplay meaning from a key, mutate BodyVocabulary, select an
input backend automatically, capture pixels, construct RuntimePlan, invoke a
Runner directly, mutate the derived LearnedCapability registry/index, or grant
automatic promotion authority.
"""

from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import tempfile
import threading
import time
import uuid
from typing import Any, Callable, Mapping, Sequence

from automation_studio.blueprint_v2 import load_blueprint_v2, save_blueprint_v2
from automation_studio.blueprint_v2.models import (
    BlueprintInterfaceBinding,
    BlueprintInterfaceDefinition,
    BlueprintInterfacePort,
)
from automation_studio.canonical_authoring_contract import (
    BlueprintAuthoringCompileError,
    compile_blueprint_authoring_preview,
    validate_blueprint_authoring_document,
)
from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_APPROVED_REAL_INPUT,
    _PreparedObservationAdmission,
)
from automation_studio.canonical_interface_authoring import canonical_interface_revision
from automation_studio.gameplay_io_profiles import GameplayIOProfileService
from automation_studio.guided_teaching_product_postcondition_verification import (
    guided_teaching_postcondition_contract_ref,
    normalize_guided_teaching_postcondition_contract,
)
from automation_studio.scene_state_postcondition_verification import (
    is_scene_transition_operator,
    read_scene_path,
    scene_state_predicate_satisfied,
)
from automation_studio.nodes import NodeRegistry
from automation_studio.project_capability_authoring import derive_current_capability_export
from automation_studio.project_editing_identity import duplicate_project_with_new_identity
from automation_studio.product_run_viewmodel import (
    LIFECYCLE_SUCCEEDED,
    PRODUCT_RUN_IDENTITY_SCHEMA,
)
from automation_studio.resident_request_inbox import (
    REQUEST_RUN_ACCEPTED,
    ResidentRequestInbox,
    ResidentRunOptions,
    ResidentRunSavedBlueprintRequest,
)
from automation_studio.reviewed_learned_capability_admission import (
    REVIEWED_LEARNED_CAPABILITY_ADMISSION_CONTRACT,
    REVIEWED_LEARNED_CAPABILITY_ADMISSION_SCHEMA,
    ReviewedLearnedCapabilityAdmissionService,
)
from automation_studio.saved_blueprint_executable_identity import (
    SavedBlueprintExecutableIdentityError,
    capture_saved_blueprint_executable_identity,
    verify_current_saved_blueprint_executable_identity,
)
from automation_studio.body_vocabulary import BodyVocabularyService
from automation_studio.scene_state_postcondition_verification import SceneStatePostconditionVerifier


VERIFIED_GAMEPLAY_SKILL_BINDING_SCHEMA = "verified_gameplay_skill_binding_v0_1"
VERIFIED_GAMEPLAY_SKILL_BINDING_CONTRACT = (
    "exact_body_vocabulary_primitive_plus_explicit_outputtransport_plus_product_owned_environment_"
    "canonical_saved_blueprint_unique_runner_then_fresh_scenestate_postcondition_to_durable_review_candidate_"
    "then_explicit_human_review_to_existing_source_neutral_reviewed_learnedcapability_admission_"
    "no_key_semantic_inference_no_second_runner_no_direct_input_no_capture_no_registry_direct_mutation_"
    "no_backend_autoselection_no_automatic_promotion_v0_1"
)
VERIFIED_GAMEPLAY_SKILL_CANDIDATE_SCHEMA = "verified_gameplay_skill_candidate_v0_1"
VERIFIED_GAMEPLAY_SKILL_CANDIDATE_CONTRACT = (
    "durable_exact_verified_gameplay_skill_evidence_pending_explicit_human_review_v0_1"
)
STATUS_VERIFIED_PENDING_REVIEW = "VERIFIED_PENDING_REVIEW"
STATUS_ADMITTED = "ADMITTED"
DEFAULT_RUN_WAIT_TIMEOUT_MS = 30_000
MAX_RUN_WAIT_TIMEOUT_MS = 120_000

_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,240}$")
_SAFE_NAME_RE = re.compile(r"[^0-9A-Za-z._-]+")


class VerifiedGameplaySkillBindingError(ValueError):
    def __init__(self, code: str, detail: str = "") -> None:
        self.code = str(code or "VERIFIED_GAMEPLAY_SKILL_ERROR")
        self.detail = str(detail or "")
        super().__init__(f"{self.code}: {self.detail}" if self.detail else self.code)


def _text(value: Any, *, code: str, allow_empty: bool = False, maximum: int = 2048) -> str:
    result = str(value or "").strip()
    if not result and allow_empty:
        return ""
    if not result or len(result) > maximum or any(ord(ch) < 32 for ch in result):
        raise VerifiedGameplaySkillBindingError(code)
    return result


def _stable_id(value: Any, *, code: str) -> str:
    result = _text(value, code=code, maximum=240)
    if not _ID_RE.fullmatch(result):
        raise VerifiedGameplaySkillBindingError(code, result)
    return result


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False, default=str)


def _sha256_payload(value: Any) -> str:
    return "sha256:" + sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _file_sha256(path: Path) -> str:
    return "sha256:" + sha256(path.read_bytes()).hexdigest()


def _safe_component(value: str) -> str:
    result = _SAFE_NAME_RE.sub("_", str(value or "")).strip("._-")
    return result[:96] or "gameplay_skill"


def _atomic_write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(dict(payload), ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n"
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            prefix=f".{path.name}.",
            suffix=".tmp",
            dir=path.parent,
            delete=False,
        ) as handle:
            temporary = Path(handle.name)
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        temporary = None
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


def _read_json_mapping(path: Path) -> dict[str, Any]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise VerifiedGameplaySkillBindingError(
            "VERIFIED_GAMEPLAY_SKILL_CANDIDATE_READ_FAILED",
            f"{type(exc).__name__}:{exc}",
        ) from exc
    if not isinstance(raw, Mapping):
        raise VerifiedGameplaySkillBindingError("VERIFIED_GAMEPLAY_SKILL_CANDIDATE_OBJECT_REQUIRED")
    return dict(raw)


def _candidate_hash(candidate: Mapping[str, Any]) -> str:
    material = {
        key: deepcopy(value)
        for key, value in dict(candidate).items()
        if key not in {
            "candidate_hash",
            "status",
            "human_review_approved",
            "learned_capability_mutated",
            "admission_result",
            "review",
        }
    }
    return _sha256_payload(material)


def _normalize_scene_preconditions(value: Sequence[Mapping[str, Any]] | None) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for raw in list(value or []):
        if not isinstance(raw, Mapping):
            raise VerifiedGameplaySkillBindingError("VERIFIED_GAMEPLAY_SKILL_PRECONDITION_OBJECT_REQUIRED")
        item = dict(raw)
        if item.get("scope", "scene") != "scene":
            raise VerifiedGameplaySkillBindingError("VERIFIED_GAMEPLAY_SKILL_SCENE_PRECONDITION_REQUIRED")
        normalized = normalize_guided_teaching_postcondition_contract(
            {
                "scene_path": item.get("scene_path"),
                "operator": item.get("operator"),
                "expected": deepcopy(item.get("expected")),
                "require_fresh": item.get("require_fresh", True),
                "settle_seconds": 0.0,
            }
        )
        if is_scene_transition_operator(str(normalized.get("operator", "") or "")):
            raise VerifiedGameplaySkillBindingError(
                "VERIFIED_GAMEPLAY_SKILL_PRECONDITION_TRANSITION_UNSUPPORTED"
            )
        result.append(
            {
                "kind": "scene_state_predicate",
                "scene_path": normalized["scene_path"],
                "operator": normalized["operator"],
                "expected": deepcopy(normalized.get("expected")),
                "require_fresh": True,
            }
        )
    return result


def _validate_bound_review(candidate: Mapping[str, Any]) -> None:
    """A human approval cannot upgrade a scene proof to an instance promise."""
    semantic = candidate.get("semantic_contract", {})
    effect = semantic.get("effect_signature", {})
    verification = semantic.get("verification", {})
    if effect.get("scope", "scene") == verification.get("scope", "scene") == "scene":
        return
    from automation_studio.target_bound_semantics import rebind_temporal_target
    result = candidate.get("postcondition_verification", {})
    identity = result.get("observation_identity", {})
    before = identity.get("bound_target_before", {})
    after = identity.get("bound_target_after", {})
    try:
        if (effect.get("scope") != "bound_target" or verification.get("scope") != "bound_target"
                or result.get("verification_contract") != verification
                or result.get("observed") is not True
                or before != candidate.get("bound_target")
                or before.get("entity_role") != semantic.get("applicability", {}).get("action_affordance", {}).get("target_role")
                or rebind_temporal_target(result.get("scene_state", {}), before) != after):
            raise ValueError("instance evidence mismatch")
    except (ValueError, TypeError, AttributeError) as exc:
        raise VerifiedGameplaySkillBindingError("VERIFIED_GAMEPLAY_SKILL_INSTANCE_REVIEW_EVIDENCE_REQUIRED") from exc


def describe_verified_gameplay_effect(candidate: Mapping[str, Any]) -> str:
    """Display the existing review promise, without inferring an effect scope."""
    verification = candidate.get("semantic_contract", {}).get("verification", {})
    if verification.get("scope", "scene") != "bound_target":
        return "效果范围：场景级；不证明效果属于选定实例，也不证明整体任务完成。"
    target = candidate.get("bound_target", {})
    return ("效果范围：选定实例（bound_target）\n"
            + "Track：" + str(target.get("track_id", "未证明"))
            + "\n实体相对效果路径：" + str(verification.get("scene_path", "未提供"))
            + "\n审核只批准已验证的实例效果；不会自动瞄准，也不证明整体任务完成。")


def build_verified_gameplay_semantic_contract(
    *,
    goal_intent: str,
    environment_contract_id: str,
    body_action_ref: str,
    physical_control: str,
    expected_postcondition: Mapping[str, Any],
    required_scene_preconditions: Sequence[Mapping[str, Any]] | None = None,
    target_role: str = "",
) -> dict[str, Any]:
    goal = _stable_id(goal_intent, code="VERIFIED_GAMEPLAY_SKILL_GOAL_INTENT_INVALID")
    environment = _text(
        environment_contract_id,
        code="VERIFIED_GAMEPLAY_SKILL_ENVIRONMENT_CONTRACT_REQUIRED",
        maximum=4096,
    )
    body_ref = _text(body_action_ref, code="VERIFIED_GAMEPLAY_SKILL_BODY_ACTION_REF_REQUIRED")
    control = _text(physical_control, code="VERIFIED_GAMEPLAY_SKILL_PHYSICAL_CONTROL_REQUIRED", maximum=128)
    postcondition = normalize_guided_teaching_postcondition_contract(expected_postcondition)
    if postcondition.get("scope") == "bound_target" and not target_role:
        raise VerifiedGameplaySkillBindingError("TARGET_SKILL_SELECTED_REVIEW_ROLE_REQUIRED")
    if postcondition.get("verification_policy", {}).get("alternatives"):
        # A review cannot claim the primary numeric effect based on a different
        # terminal fact. Practice acceptance alternatives grant no library promise.
        raise VerifiedGameplaySkillBindingError("VERIFIED_GAMEPLAY_SKILL_ALTERNATIVE_EFFECT_NOT_A_PRIMARY_PROMISE")
    preconditions = [
        {"kind": "environment_contract", "contract_id": environment},
        {"kind": "side_effect_policy", "one_of": ["SEND_INPUT"]},
        *_normalize_scene_preconditions([
            *(required_scene_preconditions or []),
            *postcondition.get("verification_policy", {}).get("preconditions", []),
            *postcondition.get("verification_policy", {}).get("availability", []),
        ]),
    ]
    return {
        "intent_family": goal,
        "intent_signature": {
            "goal_intent": goal,
            "environment_contract_id": environment,
            "action_kind": "key_press",
            "body_action_ref": body_ref,
            "physical_control": control,
        },
        "preconditions": preconditions,
        "effect_signature": {
            "kind": "verified_scene_state_transition",
            "scene_path": postcondition["scene_path"],
            "operator": postcondition["operator"],
            "expected": deepcopy(postcondition.get("expected")),
            **({"scope": "bound_target"} if postcondition.get("scope") == "bound_target" else {}),
        },
        "verification": deepcopy(postcondition),
        "applicability": {
            "environment_contract_id": environment,
            "composition_family": "verified_atomic_side_effect",
            "allowed_goal_intents": [goal],
            "allowed_side_effect_policies": ["SEND_INPUT"],
            "action_affordance": {
                "kind": "body_vocabulary_key_press",
                "body_action_ref": body_ref,
                "physical_control": control,
                "postcondition_verified_before_admission": True,
                **({"target_role": _stable_id(target_role, code="TARGET_SKILL_TARGET_ROLE_INVALID")} if target_role else {}),
            },
        },
        "side_effect_policy": "SEND_INPUT",
        "semantic_tags": ["gameplay", "verified_postcondition", goal],
        "role_tags": ["gameplay", "interactive_action"],
    }


class VerifiedGameplaySkillBindingService:
    def __init__(
        self,
        *,
        project_root: str | Path,
        repository_root: str | Path,
        node_registry: NodeRegistry,
        body_vocabulary_service: BodyVocabularyService,
        gameplay_io_profile_service: GameplayIOProfileService,
        request_inbox: ResidentRequestInbox,
        resident_host: Any,
        postcondition_verifier: Callable[[Mapping[str, Any]], Mapping[str, Any]],
        admission_service: ReviewedLearnedCapabilityAdmissionService,
        now_ms: Callable[[], int] | None = None,
        sleep_fn: Callable[[float], None] | None = None,
        capability_registry: Any = None,
        player1_activity: Any = None,
        health_admission: Callable[..., Any] | None = None,
    ) -> None:
        self.project_root = Path(project_root).expanduser().resolve(strict=False)
        self.repository_root = Path(repository_root).expanduser().resolve(strict=False)
        self.candidate_root = self.repository_root / "candidates"
        self.blueprint_root = self.project_root / "generated_blueprints" / "verified_gameplay_skills"
        self._registry = node_registry
        self._body_vocabulary = body_vocabulary_service
        self._gameplay_io = gameplay_io_profile_service
        self._inbox = request_inbox
        self._host = resident_host
        self._postcondition_verifier = postcondition_verifier
        self._admission = admission_service
        self._now_ms = now_ms or (lambda: int(time.time() * 1000))
        self._sleep = sleep_fn or time.sleep
        self._lock = threading.RLock()
        self._capability_registry = capability_registry
        self._player1_activity = player1_activity
        self._health_admission = health_admission
        self._target_previews: dict[str, dict[str, Any]] = {}

    def _target_project(self, manifest_path: str) -> dict[str, Any]:
        from automation_studio.koyori_project_workbench_context import load_koyori_project_workbench_context
        from automation_studio.koyori_project_context import ROLE_WINDOW_TARGET, ROLE_OBSERVATION_BLUEPRINT
        if not manifest_path:
            raise ValueError("TARGET_SKILL_PROJECT_REQUIRED")
        context = load_koyori_project_workbench_context(manifest_path,
            roles=(ROLE_WINDOW_TARGET, ROLE_OBSERVATION_BLUEPRINT)).to_dict()
        roles = context["roles"]
        if any(row.get("status") != "RESOLVED" or not row.get("exact_identity_verified")
               for row in roles.values()):
            raise ValueError("TARGET_SKILL_PROJECT_RESOURCES_UNRESOLVED")
        target = self._target_snapshot()
        profile = target.get("active_profile") or {}
        if any(roles[ROLE_WINDOW_TARGET]["stable_identity"].get(k) != profile.get(k)
               for k in ("profile_id", "profile_revision", "content_hash")):
            raise ValueError("TARGET_SKILL_PROJECT_WINDOW_MISMATCH")
        environment = self._host.environment_snapshot().to_dict()
        if Path(roles[ROLE_OBSERVATION_BLUEPRINT]["resolved_path"]).resolve() != Path(
                environment.get("source_blueprint_path", "")).resolve():
            raise ValueError("TARGET_SKILL_PROJECT_OBSERVATION_MISMATCH")
        return context

    @staticmethod
    def _current_target_scene(scene: Mapping[str, Any]) -> dict[str, Any]:
        from automation_studio.scene_state_source import project_scene_state_age_validity
        value = deepcopy(dict(scene))
        if not project_scene_state_age_validity(value, now_ms=time.monotonic() * 1000).is_current:
            raise ValueError("TARGET_SKILL_FRESH_SCENE_REQUIRED")
        manifest = value.get("perception", {}).get("frame_manifest", {})
        stamp = manifest.get("captured_at_monotonic", 0)
        if not isinstance(stamp, (int, float)) or not 0 <= time.monotonic() - stamp <= 2:
            raise ValueError("TARGET_SKILL_FRESH_FRAME_REQUIRED")
        return value

    @staticmethod
    def _target_binding(scene, entity):
        from automation_studio.target_bound_semantics import build_semantic_action_target_binding, rebind_temporal_target
        binding = build_semantic_action_target_binding(target_ref=entity, entity=entity,
            scene_identity=deepcopy(scene.get("temporal_scene", {}).get("source_identity", {})), frame_id=str(scene["frame_id"]),
            coordinate_space=scene["coordinate_space"], evidence_ids=entity.get("evidence_ids", []))
        binding.update(model_bindings=scene.get("temporal_scene", {}).get("source_identity", {}).get("model_bindings"),
            source_provenance=deepcopy(entity.get("source_provenance", [])),
            track_origin={key: entity.get(key) for key in ("first_seen_frame_id", "first_seen_ms")})
        return rebind_temporal_target(scene, binding)

    def _target_skill(self, item, catalog, scene, binding):
        from automation_studio.learned_capability_registry import LearnedCapabilityRegistryEntry
        from automation_studio.learned_capability_manifest import load_learned_capability_manifest
        from automation_studio.learned_capability_semantic_contract import project_learned_capability_semantics
        from automation_studio.resident_learned_skill_dispatch import resolve_confirmed_learned_skill
        entry = LearnedCapabilityRegistryEntry.from_dict(item["registry_entry"])
        if item.get("currently_reusable_candidate") is not True or entry.admission_state not in {"approved", "promoted"}:
            raise ValueError("NO_ADMITTED_SKILL")
        path = resolve_confirmed_learned_skill(self._capability_registry, entry,
            registry_revision=catalog["registry_revision"], registry_root=self._capability_registry.root)
        manifest = load_learned_capability_manifest(self._capability_registry.root / entry.manifest_relative_path)
        review = manifest.provenance.get("review", {})
        learning = manifest.provenance.get("terminal_learning_evidence", {})
        from automation_studio.action_effect_verification import terminal_receipt_truth
        if (review.get("explicit_human_review") is not True or review.get("decision") != "APPROVE"
                or not terminal_receipt_truth(learning.get("canonical_terminal_receipt", {}),
                    postcondition_verification=learning.get("postcondition_verification"))["verified_learning_eligible"]):
            raise ValueError("TARGET_SKILL_FORMAL_REVIEW_AND_VERIFICATION_REQUIRED")
        if manifest.verification.get("scope") == "bound_target":
            instance_proof = learning.get("postcondition_verification", {})
            _validate_bound_review({"semantic_contract": {"effect_signature": manifest.effect_signature,
                "verification": manifest.verification, "applicability": manifest.applicability},
                "postcondition_verification": instance_proof,
                "bound_target": instance_proof.get("observation_identity", {}).get("bound_target_before")})
        self._admission.require_enabled_membership(capability_id=entry.capability_id,
            revision=entry.revision, content_hash=entry.content_hash)
        semantic = project_learned_capability_semantics(manifest)
        affordance = manifest.applicability.get("action_affordance", {})
        # A reviewed scene-wide key binding is not automatically applicable to
        # every detected object. Target role must be explicitly declared by its
        # existing reviewed semantic contract, never guessed from prose/tags.
        scoped = manifest.verification.get("scope") == "bound_target"
        semantic_valid = semantic.planning_eligible or (scoped and
            semantic.ineligibility_reasons == ("bound_target_context_required",))
        if (manifest.side_effect_policy != "SEND_INPUT" or not semantic_valid
                or affordance.get("target_role") != binding["entity_role"]
                or manifest.effect_signature.get("kind") != "verified_scene_state_transition"):
            raise ValueError("NO_ADMITTED_TARGET_SKILL")
        for predicate in semantic.required_state_predicates:
            found, actual = read_scene_path(scene, predicate.scene_path)
            if not found or not scene_state_predicate_satisfied(predicate.operator, actual, predicate.expected):
                raise ValueError("TARGET_SKILL_PRECONDITION_NOT_SATISFIED")
        verification = normalize_guided_teaching_postcondition_contract(manifest.verification)
        from automation_studio.scene_state_postcondition_verification import read_postcondition_value
        found, baseline, _ = read_postcondition_value(scene, verification, binding)
        if not found or baseline is None:
            raise ValueError("TARGET_SKILL_EFFECT_BASELINE_UNAVAILABLE")
        if not is_scene_transition_operator(verification["operator"]) and scene_state_predicate_satisfied(
                verification["operator"], baseline, verification.get("expected")):
            raise ValueError("TARGET_SKILL_EFFECT_ALREADY_SATISFIED")
        # The separate authoritative-negative contract owns target absence.
        # A single YOLO miss/retained Track cannot satisfy an absence promise.
        if (verification["scene_path"].startswith("navigation.target")
                and (verification["operator"] == "falsy" or verification.get("expected") is False)):
            raise ValueError("TARGET_SKILL_AUTHORITATIVE_ABSENCE_VERIFIER_REQUIRED")
        key_only = (affordance.get("kind") == "body_vocabulary_key_press"
                    and manifest.intent_signature.get("action_kind") == "key_press")
        control_semantics = {
            "target_directed": False if key_only else None,
            "description": ("此技能发送按键，不会因选中目标自动瞄准或转向；实际作用仍由游戏当前状态决定。"
                            if key_only else "尚未证明此技能会将选定目标传入动作控制；正式输入仍需通过 ActionTarget 校验。"),
        }
        return {"entry": entry, "path": path, "verification": verification,
            "control_semantics": control_semantics,
            "preconditions": [p.to_dict() for p in semantic.required_state_predicates]}

    def preview_target_skills(self, *, project_manifest_path: str, catalog_provider,
                              target_ref: str = "") -> dict[str, Any]:
        """Read-only explicit selection over existing SceneState/Library owners."""
        from automation_studio.target_bound_semantics import rebind_temporal_target
        project = self._target_project(project_manifest_path)
        scene = self._current_target_scene(self._host.current_committed_scene_state().get("scene_state", {}))
        context = SceneStatePostconditionVerifier.observation_context(self._host)
        source_revision = self._host.environment_snapshot().to_dict().get("configuration_revision")
        if not isinstance(source_revision, int) or isinstance(source_revision, bool):
            raise ValueError("TARGET_SKILL_SOURCE_REVISION_UNKNOWN")
        targets, bindings = [], {}
        for entity in scene.get("entities", []):
            try:
                binding = self._target_binding(scene, entity)
            except ValueError:
                continue
            ref = _sha256_payload({"track": binding["track_id"], "lineage": binding["scene_identity"],
                "model": binding["model_bindings"]})
            bindings[ref] = binding
            labels = [p.get("class_label") for p in binding["source_provenance"] if p.get("class_label")]
            targets.append({"target_ref": ref, "display_name": "/".join(labels) or binding["entity_role"],
                "track_id": binding["track_id"], "entity_id": binding["entity_id"],
                "position": binding["position"], "frame_id": scene["frame_id"],
                "observed_at_ms": scene["observed_at_ms"], "source": deepcopy(scene["temporal_scene"]["source_identity"])})
        result = {"schema": VERIFIED_GAMEPLAY_SKILL_BINDING_SCHEMA, "targets": targets,
            "skills": [], "ready": False, "reason": "SELECT_TARGET" if targets else "NO_CURRENT_TARGET",
            "preview_ref": "", "read_only": True, "input_authority": False}
        if not target_ref:
            return result
        if target_ref not in bindings:
            raise ValueError("TARGET_SKILL_SELECTION_EXPIRED")
        binding = rebind_temporal_target(scene, bindings[target_ref])
        catalog = catalog_provider()
        candidates, rejected = {}, []
        for item in catalog.get("items", [])[:256]:
            try:
                candidate = self._target_skill(item, catalog, scene, binding)
                ref = uuid.uuid4().hex
                candidates[ref] = candidate
                result["skills"].append({"skill_ref": ref, "display_name": item["display_name"],
                    "revision": item["revision"], "admission_state": candidate["entry"].admission_state,
                    "source": "Reviewed LearnedCapability Library", "preconditions": candidate["preconditions"],
                    "expected_effect": candidate["verification"],
                    "control_semantics": candidate["control_semantics"]})
            except (ValueError, OSError) as exc:
                rejected.append(str(exc).split(":", 1)[0])
        if not candidates:
            result.update(reason="NO_ADMITTED_SKILL", blocking_reasons=sorted(set(rejected)))
            return result
        if self._player1_activity is None or self._health_admission is None:
            result.update(reason="TARGET_SKILL_SAFETY_OWNER_UNAVAILABLE")
            return result
        health = self._health_admission(workload="continuous_visual")
        health = health.to_dict() if hasattr(health, "to_dict") else dict(health)
        activity = self._player1_activity.snapshot()
        result["admission_preview"] = {"device_health": health,
            "player1_state": getattr(activity, "state", "IDLE" if not activity.fail_closed else "UNKNOWN"),
            "player1_handback_required": bool(activity.fail_closed), "input_ownership_acquired": False}
        if health.get("admitted") is not True:
            result.update(reason="TARGET_SKILL_DEVICE_HEALTH_REJECTED")
            return result
        try:
            SceneStatePostconditionVerifier.application_boundary(self._host)
        except ValueError:
            result.update(reason="TARGET_SKILL_APPLICATION_BUSY")
            return result
        if result["admission_preview"]["player1_state"] == "UNKNOWN":
            result.update(reason="TARGET_SKILL_PLAYER1_ACTIVE_OR_UNKNOWN")
            return result
        ref = uuid.uuid4().hex
        with self._lock:
            while len(self._target_previews) >= 32:
                retired = next((key for key, item in self._target_previews.items()
                    if not item.get("claimed") or item.get("finished")), None)
                if retired is None:
                    raise ValueError("TARGET_SKILL_PREVIEW_CAPACITY_REACHED")
                self._target_previews.pop(retired)
            self._target_previews[ref] = {"project": project, "context": context,
                "source_revision": source_revision,
                "target": self._target_identity(self._target_snapshot()), "binding": binding,
                "candidates": candidates, "registry_revision": catalog["registry_revision"],
                "expires": time.monotonic() + 30, "claimed": False, "run_timeout_ms": 5000}
        result.update(ready=True, reason="READY_FOR_EXPLICIT_CONFIRMATION", preview_ref=ref,
            selected_target=next(t for t in targets if t["target_ref"] == target_ref),
            run_timeout_ms=5000, expires_in_ms=30000, execution_ready=not activity.fail_closed,
            source_revision=source_revision)
        return result

    def invoke_target_skill_once(self, *, preview_ref: str, skill_ref: str,
                                 project_manifest_path: str, operator_confirmed_real_input: bool,
                                 catalog_provider) -> dict[str, Any]:
        """One consumed user confirmation, existing Inbox/Owner and verifier only."""
        from automation_studio.target_bound_semantics import rebind_temporal_target, target_entity_matches
        if operator_confirmed_real_input is not True:
            raise ValueError("TARGET_SKILL_EXPLICIT_REAL_INPUT_CONFIRMATION_REQUIRED")
        with self._lock:
            preview = self._target_previews.get(preview_ref)
            if preview is None or preview["claimed"] or time.monotonic() > preview["expires"]:
                return {"status": "NOT_EXECUTED", "reason": "TARGET_SKILL_CONFIRMATION_EXPIRED_OR_CONSUMED"}
            preview["claimed"] = True
            candidate = preview["candidates"].get(skill_ref)
        result = {"schema": VERIFIED_GAMEPLAY_SKILL_BINDING_SCHEMA, "status": "ADMISSION_REJECTED",
            "submitted": False, "run_id": "", "reason": "", "automatic_retry": False,
            "learned_capability_mutated": False, "executed": False}
        preview["result"] = result
        try:
            if candidate is None:
                raise ValueError("TARGET_SKILL_NOT_IN_PREVIEW")
            if self._player1_activity is None or self._health_admission is None:
                raise ValueError("TARGET_SKILL_SAFETY_OWNER_UNAVAILABLE")
            # Existing Player-1 quiet-period handback, bounded by this explicit
            # request. This does not simulate input or override active control.
            deadline = min(preview["expires"], time.monotonic() + 5)
            while self._player1_activity.snapshot().fail_closed:
                if preview.get("cancel_requested"):
                    raise ValueError("TARGET_SKILL_CANCELLED_BEFORE_SUBMISSION")
                if time.monotonic() >= deadline:
                    raise ValueError("TARGET_SKILL_PLAYER1_ACTIVE_OR_UNKNOWN")
                self._sleep(.05)
            if self._target_project(project_manifest_path) != preview["project"]:
                raise ValueError("TARGET_SKILL_PROJECT_CHANGED")
            if SceneStatePostconditionVerifier.observation_context(self._host) != preview["context"]:
                raise ValueError("TARGET_SKILL_OBSERVATION_CHANGED")
            # Compilation and static application services must not consume the
            # final Before's TTL. The existing Host opens its exact reservation's
            # one-use prepared-observation boundary before the unique Runner.
            scene: dict[str, Any] = {}
            binding: dict[str, Any] = {}
            dependency_guard = self._host.retain_observation_dependency_validator()
            pre_context = SceneStatePostconditionVerifier.observation_context(self._host)
            boundary = SceneStatePostconditionVerifier.application_boundary(self._host)
            run_id = "run.target-skill." + uuid.uuid4().hex
            result.update(skill={"display_name": candidate["entry"].display_name,
                "revision": candidate["entry"].revision},
                control_semantics=deepcopy(candidate["control_semantics"]),
                task_progress={"evaluated": False, "reason": "TARGET_SKILL_NO_TASK_GOAL_EVALUATION"})
            from automation_studio.resident_learned_skill_dispatch import resolve_confirmed_learned_skill

            # Refresh the existing catalog once before submission. Exact issue
            # checks resolve only the retained entry, not every semantic index.
            catalog = catalog_provider()
            rows = [row for row in catalog.get("items", []) if row.get("entry_key") == candidate["entry"].entry_key]
            if (catalog.get("registry_revision") != preview["registry_revision"] or len(rows) != 1
                    or rows[0]["registry_entry"] != candidate["entry"].to_dict()):
                raise ValueError("TARGET_SKILL_REGISTRY_CHANGED")
            def revalidate(*, require_baseline=True):
                dependency_guard()
                if preview.get("cancel_requested"):
                    raise ValueError("TARGET_SKILL_CANCELLED")
                if time.monotonic() >= preview["expires"]:
                    raise ValueError("TARGET_SKILL_CONFIRMATION_EXPIRED")
                if self._target_project(project_manifest_path) != preview["project"]:
                    raise ValueError("TARGET_SKILL_PROJECT_CHANGED")
                if self._target_identity(self._target_snapshot()) != preview["target"]:
                    raise ValueError("TARGET_SKILL_WINDOW_CHANGED")
                if SceneStatePostconditionVerifier.observation_context(self._host) != pre_context:
                    raise ValueError("TARGET_SKILL_OBSERVATION_CHANGED")
                if self._host.environment_snapshot().to_dict().get("configuration_revision") != preview["source_revision"]:
                    raise ValueError("TARGET_SKILL_SOURCE_REVISION_CHANGED")
                SceneStatePostconditionVerifier.revalidate_application_boundary(self._host, boundary)
                admission = self._health_admission(workload="continuous_visual")
                admission = admission.to_dict() if hasattr(admission, "to_dict") else dict(admission)
                if admission.get("admitted") is not True:
                    raise ValueError("TARGET_SKILL_DEVICE_HEALTH_REJECTED")
                if self._player1_activity.snapshot().fail_closed:
                    raise ValueError("TARGET_SKILL_PLAYER1_ACTIVE_OR_UNKNOWN")
                if require_baseline:
                    if not scene or not binding:
                        raise ValueError("TARGET_SKILL_PREPARED_BASELINE_REQUIRED")
                    self._current_target_scene(scene)
                resolve_confirmed_learned_skill(self._capability_registry, candidate["entry"],
                    registry_revision=preview["registry_revision"], registry_root=self._capability_registry.root)
                self._admission.require_enabled_membership(capability_id=candidate["entry"].capability_id,
                    revision=candidate["entry"].revision, content_hash=candidate["entry"].content_hash)

            def acquire_final_before(actual_run_id):
                nonlocal scene, binding, dependency_guard
                if actual_run_id != run_id or scene:
                    raise ValueError("TARGET_SKILL_BASELINE_RUN_BINDING_REJECTED")
                revalidate(require_baseline=False)
                observed = self._host.observe_environment_fresh_once()
                if not observed.ok:
                    raise ValueError("TARGET_SKILL_FRESH_OBSERVATION_FAILED")
                final_scene = self._current_target_scene(observed.scene_state)
                final_binding = rebind_temporal_target(final_scene, preview["binding"])
                # Reprove the existing reviewed skill and dynamic preconditions
                # against the final target; this creates no new review/permission.
                self._target_skill(rows[0], catalog, final_scene, final_binding)
                scene, binding = final_scene, final_binding
                dependency_guard = self._host.retain_observation_dependency_validator()
                result.update(target=deepcopy(binding), pre_frame_id=scene["frame_id"])
                revalidate()
                return scene

            def final_admission(request, moment):
                try:
                    revalidate()
                    # A pointer-target skill must name this exact selected
                    # instance; an unrelated first detection cannot be consumed.
                    metadata = dict(request.metadata or {})
                    if (metadata.get("run_id") or metadata.get("atomic_input_run_id")) != run_id:
                        raise ValueError("TARGET_SKILL_INPUT_RUN_MISMATCH")
                    action_target = metadata.get("action_target") or {}
                    if request.action.startswith("mouse"):
                        target_meta = action_target.get("metadata", {})
                        if not target_entity_matches(binding, {
                            "track_id": target_meta.get("target_track_id"),
                            "entity_id": target_meta.get("target_entity_id")}):
                            raise ValueError("TARGET_SKILL_INPUT_TARGET_MISMATCH")
                        manifest = scene["perception"]["frame_manifest"]
                        if (str(target_meta.get("source_frame_id", "")) != str(binding["frame_id"])
                                or target_meta.get("source_frame_captured_at_monotonic") != manifest.get("captured_at_monotonic")
                                or any(target_meta.get(key) != binding["scene_identity"].get(key)
                                    for key in ("materialization_id", "source_generation", "backend_generation", "device_generation", "window_generation"))):
                            raise ValueError("TARGET_SKILL_INPUT_FRAME_MISMATCH")
                    latest = self._host.current_committed_scene_state().get("scene_state", {})
                    current = binding
                    current_scene = scene
                    if latest:
                        current_scene = self._current_target_scene(latest)
                        current = rebind_temporal_target(current_scene, binding)
                        if current["position"] != binding["position"]:
                            raise ValueError("TARGET_SKILL_MOVED_BEFORE_ISSUE")
                    for predicate in candidate["preconditions"]:
                        found, actual = read_scene_path(current_scene, predicate["scene_path"])
                        if not found or not scene_state_predicate_satisfied(predicate["operator"], actual, predicate.get("expected")):
                            raise ValueError("TARGET_SKILL_PRECONDITION_NOT_SATISFIED")
                    return {"ok": True, "admitted": True, "outcome": "success",
                        "reason": "TARGET_SKILL_FINAL_ADMISSION_OK", "issue_boundary_monotonic": moment,
                        "target_binding": current}
                except (ValueError, OSError) as exc:
                    return {"ok": False, "admitted": False, "outcome": "cancelled_before_issue",
                        "reason": str(exc).split(":", 1)[0], "issue_boundary_monotonic": moment}

            revalidate(require_baseline=False)
            pinned = capture_saved_blueprint_executable_identity(candidate["path"])
            result["run_id"] = run_id
            submission = self._inbox.submit(ResidentRunSavedBlueprintRequest(
                    project_path=candidate["path"], request_id="target-skill:" + preview_ref,
                    run=ResidentRunOptions(execution_mode="live_auto", operator_confirmed_real_input=True,
                        emergency_stop_armed=True, human_takeover_priority=True,
                        requested_run_id=run_id, run_timeout_ms=preview["run_timeout_ms"], max_steps=None,
                        source_surface="gameplay_target_skill"),
                    request_admission_check=lambda: revalidate(require_baseline=False),
                    execution_admission_check=_PreparedObservationAdmission(acquire_final_before, revalidate),
                    input_dispatch_admission_check=final_admission))
            if not submission.accepted:
                raise ValueError("TARGET_SKILL_CANONICAL_SUBMISSION_REJECTED")
            if submission.host_submission.get("run_id") != run_id:
                raise ValueError("TARGET_SKILL_CANONICAL_RUN_ID_MISMATCH")
            result.update(submitted=True, run_id=run_id, status="EFFECT_UNKNOWN")
            terminal = self._wait_terminal(run_id, preview["run_timeout_ms"] + 500)
            receipt = self._host.revalidate_terminal_evidence(run_id)
            from automation_studio.action_effect_verification import terminal_receipt_truth
            truth = terminal_receipt_truth(receipt)
            from automation_studio.product_run_viewmodel import thaw_value
            actuation = thaw_value(terminal.input_ownership_summary.details)
            result.update(run={"lifecycle_state": terminal.lifecycle_state,
                "terminal_reason": terminal.terminal_reason, "receipt": receipt},
                input_cleanup=truth, actuation=actuation)
            rows = ([actuation.get("last_input_result", {})] if isinstance(actuation, Mapping) else [])
            if isinstance(actuation, Mapping):
                rows.extend(row.get("input_result", {}) for row in actuation.get("receipts", []) if isinstance(row, Mapping))
            issued = any(row.get("metadata", {}).get("output_dispatch_lifecycle", {}).get("issued_at_monotonic")
                or any(event.get("sent_count", 0) > 0 for event in row.get("metadata", {}).get("sendinput_scancode", {}).get("events", []))
                for row in rows)
            result["executed"] = bool(issued)
            if not issued:
                refusal = next((row.get("error") for row in rows if row.get("error")), None) or receipt.get("error")
                result.update(status="ADMISSION_REJECTED" if refusal or terminal.lifecycle_state != LIFECYCLE_SUCCEEDED else "NOT_EXECUTED",
                    reason=refusal or "TARGET_SKILL_NO_ISSUED_INPUT_EVIDENCE")
                return result
            if not truth.get("body_clean"):
                result.update(status="INPUT_CLEANUP_FAILED", reason="TARGET_SKILL_PHYSICAL_RELEASE_UNCONFIRMED")
                return result
            verify_current_saved_blueprint_executable_identity(candidate["path"], pinned)
            verification = dict(self._postcondition_verifier({
                "run": {"run_id": run_id, "lifecycle_state": terminal.lifecycle_state},
                "expected_postcondition": candidate["verification"], "before_scene_state": scene,
                "before_observation_context": pre_context, "bound_target": binding}) or {})
            result.update(verification=verification,
                post_frame_id=verification.get("observation_identity", {}).get("scene_frame_id", ""))
            if verification.get("fresh_observation"):
                self._host.revalidate_postcondition_evidence(run_id, expected_verification=verification)
            authoritative = terminal_receipt_truth(receipt, postcondition_verification=verification)
            result["selected_instance_effect"] = {
                "state": ("CONFIRMED" if authoritative["verified_learning_eligible"]
                          and candidate["verification"].get("scope") == "bound_target" else "UNKNOWN"),
                "scope": candidate["verification"].get("scope", "scene"),
            }
            if authoritative["verified_learning_eligible"]:
                result.update(status="EXECUTED_EFFECT_VERIFIED", reason="TARGET_SKILL_EFFECT_VERIFIED")
            elif authoritative["effect_state"] == "REJECTED":
                result.update(status="EXECUTED_EFFECT_NOT_VERIFIED", reason=verification.get("reason", ""))
            else:
                result.update(status="EFFECT_UNKNOWN", reason=verification.get("reason", ""))
            return result
        except (ValueError, OSError, RuntimeError) as exc:
            result["reason"] = str(exc).split(":", 1)[0]
            return result
        finally:
            preview["finished"] = True

    def target_skill_invocation_status(self, *, preview_ref: str) -> dict[str, Any]:
        with self._lock:
            item = self._target_previews.get(preview_ref, {})
            result = item.get("result", {})
            if item.get("finished") and result.get("submitted") and not result.get("run"):
                run_id = result["run_id"]
                terminal = self._host.snapshot(run_id)
                if terminal is None or not terminal.terminal:
                    return {"finished": False, "claimed": True, "expired": True, "result": deepcopy(result)}
                from automation_studio.action_effect_verification import terminal_receipt_truth
                receipt = self._host.revalidate_terminal_evidence(run_id)
                truth = terminal_receipt_truth(receipt)
                result.update(status="EFFECT_UNKNOWN" if truth["body_clean"] else "INPUT_CLEANUP_FAILED",
                    input_cleanup=truth, run={"lifecycle_state": terminal.lifecycle_state, "receipt": receipt},
                    executed=None, reason="TARGET_SKILL_LATE_TERMINAL_EFFECT_NOT_VERIFIED")
            return {"finished": bool(item.get("finished")), "claimed": bool(item.get("claimed")),
                "expired": time.monotonic() > item.get("expires", 0),
                "result": deepcopy(item.get("result", {}))}

    def cancel_target_skill_invocation(self, *, preview_ref: str) -> dict[str, Any]:
        with self._lock:
            item = self._target_previews.get(preview_ref)
            if not item:
                return {"accepted": False, "reason": "TARGET_SKILL_CONFIRMATION_NOT_FOUND"}
            item["cancel_requested"] = True
            item["claimed"] = True
            run_id = item.get("result", {}).get("run_id", "")
        if run_id:
            try:
                self._host.command(run_id, "cancel", reason="explicit target skill cancellation")
            except ValueError:
                pass  # Before submission, the consumed ticket's cancel flag blocks admission.
        return {"accepted": True, "run_id": run_id, "terminal_confirmed": False}

    def status(self) -> dict[str, Any]:
        candidates = self.list_candidates(limit=512)
        return {
            "schema": VERIFIED_GAMEPLAY_SKILL_BINDING_SCHEMA,
            "contract": VERIFIED_GAMEPLAY_SKILL_BINDING_CONTRACT,
            "available": True,
            "candidate_count": len(candidates["candidates"]),
            "pending_review_count": sum(
                1 for item in candidates["candidates"]
                if item.get("status") == STATUS_VERIFIED_PENDING_REVIEW
            ),
            "admitted_count": sum(
                1 for item in candidates["candidates"]
                if item.get("status") == STATUS_ADMITTED
            ),
            "body_vocabulary_mutation_authority": False,
            "output_backend_autoselection": False,
            "fresh_pre_action_observation_required": True,
            "scene_precondition_gate_before_real_input": True,
            "direct_capture_authority": False,
            "direct_input_authority": False,
            "runtime_plan_authority": False,
            "direct_runner_authority": False,
            "registry_direct_mutation_authority": False,
            "semantic_index_direct_mutation_authority": False,
            "automatic_promotion_authority": False,
        }

    def _candidate_path(self, candidate_id: str) -> Path:
        cid = _stable_id(candidate_id, code="VERIFIED_GAMEPLAY_SKILL_CANDIDATE_ID_INVALID")
        return self.candidate_root / f"{_safe_component(cid)}.json"

    def _target_snapshot(self) -> dict[str, Any]:
        provider = getattr(self._host, "window_target_snapshot", None)
        if not callable(provider):
            raise VerifiedGameplaySkillBindingError("VERIFIED_GAMEPLAY_SKILL_WINDOW_TARGET_UNAVAILABLE")
        raw = provider()
        if hasattr(raw, "to_dict"):
            raw = raw.to_dict()
        target = dict(raw or {}) if isinstance(raw, Mapping) else {}
        if str(target.get("status", "") or "") != "BOUND_RESOLVED":
            raise VerifiedGameplaySkillBindingError(
                "VERIFIED_GAMEPLAY_SKILL_WINDOW_TARGET_NOT_RESOLVED",
                str(target.get("status", "") or ""),
            )
        return target

    def _current_environment_contract(self) -> dict[str, Any]:
        provider = getattr(self._host, "current_observation_applicability_facts", None)
        if not callable(provider):
            raise VerifiedGameplaySkillBindingError("VERIFIED_GAMEPLAY_SKILL_ENVIRONMENT_CONTEXT_UNAVAILABLE")
        raw = provider()
        facts = dict(raw or {}) if isinstance(raw, Mapping) else {}
        environment = str(facts.get("environment_contract_id", "") or "").strip()
        if not environment:
            raise VerifiedGameplaySkillBindingError("VERIFIED_GAMEPLAY_SKILL_ENVIRONMENT_ID_UNAVAILABLE")
        return facts

    def _materialize_capability_blueprint(
        self,
        *,
        output_variant_path: str | Path,
        capability_id: str,
        display_name: str,
        description: str,
        body_binding: Mapping[str, Any],
        backend_id: str,
        semantic_contract: Mapping[str, Any],
    ) -> dict[str, Any]:
        source = Path(output_variant_path).expanduser().resolve(strict=False)
        if not source.is_file():
            raise VerifiedGameplaySkillBindingError("VERIFIED_GAMEPLAY_SKILL_OUTPUT_VARIANT_MISSING", str(source))
        source_sha = _file_sha256(source)
        identity_seed = {
            "source_sha256": source_sha,
            "capability_id": capability_id,
            "display_name": display_name,
            "description": description,
            "body_action_ref": str(body_binding.get("body_action_ref", "") or ""),
            "backend_id": backend_id,
            "semantic_contract": deepcopy(dict(semantic_contract)),
        }
        suffix = _sha256_payload(identity_seed)[7:23]
        target = self.blueprint_root / f"{_safe_component(capability_id)}.{suffix}.blueprint_v2.json"

        if target.is_file():
            project = load_blueprint_v2(target)
        else:
            source_project = load_blueprint_v2(source)
            project = duplicate_project_with_new_identity(source_project)
            project.name = display_name
            body_nodes = [
                node for node in project.nodes
                if bool(getattr(node, "enabled", True))
                and str(getattr(node, "spec", "") or "") == "input.key_press"
            ]
            if len(body_nodes) != 1:
                raise VerifiedGameplaySkillBindingError(
                    "VERIFIED_GAMEPLAY_SKILL_EXACT_BODY_ACTION_NODE_REQUIRED",
                    f"matched={len(body_nodes)}",
                )
            body_node = body_nodes[0]
            interface_seed = _sha256_payload(
                {
                    "capability_id": capability_id,
                    "body_node_id": body_node.id,
                    "source_sha256": source_sha,
                }
            )[7:31]
            interface = BlueprintInterfaceDefinition(
                interface_id=f"interface:{interface_seed}",
                definition_document_id=f"blueprint:{interface_seed}",
                revision_or_hash="",
                description="Verified gameplay skill canonical invocation interface.",
                ports=[
                    BlueprintInterfacePort(
                        interface_port_id="invoke",
                        display_name="Invoke",
                        direction="input",
                        edge_kind="exec",
                        port_type="exec",
                        required=True,
                        multiple=False,
                    ),
                    BlueprintInterfacePort(
                        interface_port_id="completed",
                        display_name="Completed",
                        direction="output",
                        edge_kind="exec",
                        port_type="exec",
                        required=False,
                        multiple=False,
                    ),
                ],
                bindings=[
                    BlueprintInterfaceBinding(
                        interface_port_id="invoke",
                        internal_node_id=project.entry_node,
                        internal_port_id="exec_in",
                    ),
                    BlueprintInterfaceBinding(
                        interface_port_id="completed",
                        internal_node_id=body_node.id,
                        internal_port_id="success",
                    ),
                ],
            )
            interface.revision_or_hash = canonical_interface_revision(interface)
            project.blueprint_interface = interface
            export = derive_current_capability_export(project, capability_id=capability_id)
            export.display_name = display_name
            export.description = description
            export.metadata = {
                "schema": "verified_gameplay_skill_export_v0_1",
                "source_kind": "verified_gameplay_body_vocabulary_binding",
                "body_action_ref": str(body_binding.get("body_action_ref", "") or ""),
                "body_action_blueprint_sha256": str(body_binding.get("blueprint_sha256", "") or ""),
                "output_backend_id": backend_id,
                "semantic_declaration_hash": _sha256_payload(dict(semantic_contract)),
                "semantic_effect_verified_at_authoring": False,
                "automatic_promotion": False,
            }
            project.project_capability_exports = [export]
            project.meta = deepcopy(dict(project.meta or {}))
            project.meta.update(
                {
                    "purpose": "verified_gameplay_skill_binding",
                    "source_body_action_ref": str(body_binding.get("body_action_ref", "") or ""),
                    "source_body_action_blueprint_sha256": str(body_binding.get("blueprint_sha256", "") or ""),
                    "output_backend_id": backend_id,
                    "semantic_contract_declared_before_execution": True,
                    "semantic_effect_verified": False,
                    "automatic_promotion": False,
                    "second_runner": False,
                    "ui_execution_authority": False,
                }
            )

            validation = validate_blueprint_authoring_document(
                project,
                self._registry,
                source_path=target,
            )
            if not validation.ok:
                raise VerifiedGameplaySkillBindingError(
                    "VERIFIED_GAMEPLAY_SKILL_STANDARD_VALIDATION_FAILED",
                    "; ".join(str(item) for item in validation.errors[:20]),
                )
            try:
                compile_blueprint_authoring_preview(
                    project,
                    self._registry,
                    source_path=target,
                )
            except BlueprintAuthoringCompileError as exc:
                raise VerifiedGameplaySkillBindingError(
                    "VERIFIED_GAMEPLAY_SKILL_STANDARD_COMPILE_FAILED",
                    f"{exc.code}:{exc}",
                ) from exc

            target.parent.mkdir(parents=True, exist_ok=True)
            save_blueprint_v2(project, target)

        from automation_studio.body_vocabulary import observed_key_press
        reopened = load_blueprint_v2(target)
        exports = [
            item for item in reopened.project_capability_exports
            if bool(getattr(item, "enabled", True))
        ]
        if len(exports) != 1 or str(exports[0].capability_id or "") != capability_id:
            raise VerifiedGameplaySkillBindingError("VERIFIED_GAMEPLAY_SKILL_CAPABILITY_EXPORT_MISMATCH")
        if reopened.blueprint_interface is None:
            raise VerifiedGameplaySkillBindingError("VERIFIED_GAMEPLAY_SKILL_INTERFACE_MISSING")
        validation = validate_blueprint_authoring_document(
            reopened,
            self._registry,
            source_path=target,
        )
        if not validation.ok:
            raise VerifiedGameplaySkillBindingError(
                "VERIFIED_GAMEPLAY_SKILL_REOPEN_VALIDATION_FAILED",
                "; ".join(str(item) for item in validation.errors[:20]),
            )
        try:
            compile_blueprint_authoring_preview(
                reopened,
                self._registry,
                source_path=target,
            )
        except BlueprintAuthoringCompileError as exc:
            raise VerifiedGameplaySkillBindingError(
                "VERIFIED_GAMEPLAY_SKILL_REOPEN_COMPILE_FAILED",
                f"{exc.code}:{exc}",
            ) from exc

        return {
            "blueprint_path": str(target),
            "blueprint_sha256": _file_sha256(target),
            "source_output_variant_path": str(source),
            "source_output_variant_sha256": source_sha,
            "observed_press": observed_key_press(reopened) is not None,
            "standard_validation_ok": True,
            "standard_compile_preview_ok": True,
            "canonical_interface": True,
            "project_capability_export": True,
        }

    def _observe_pre_action_scene(self) -> dict[str, Any]:
        """Acquire one fresh pre-action SceneState through Resident ownership only."""

        try:
            observed = self._host.observe_environment_fresh_once()
        except Exception as exc:
            raise VerifiedGameplaySkillBindingError(
                "VERIFIED_GAMEPLAY_SKILL_PRE_ACTION_OBSERVATION_FAILED",
                f"{type(exc).__name__}:{exc}",
            ) from exc
        if hasattr(observed, "to_dict") and callable(observed.to_dict):
            observed = observed.to_dict()
        if isinstance(observed, Mapping):
            ok = observed.get("ok") is True
            reason = str(observed.get("reason", "") or "")
            scene_raw = observed.get("scene_state")
        else:
            ok = bool(getattr(observed, "ok", False))
            reason = str(getattr(observed, "reason", "") or "")
            scene_raw = getattr(observed, "scene_state", None)
        if not ok or not isinstance(scene_raw, Mapping):
            raise VerifiedGameplaySkillBindingError(
                "VERIFIED_GAMEPLAY_SKILL_PRE_ACTION_SCENE_UNAVAILABLE",
                reason or "fresh SceneState unavailable",
            )
        scene = deepcopy(dict(scene_raw))
        if scene.get("fresh") is not True:
            raise VerifiedGameplaySkillBindingError(
                "VERIFIED_GAMEPLAY_SKILL_PRE_ACTION_SCENE_NOT_FRESH"
            )
        return scene

    def _observe_transition_baseline(self) -> dict[str, Any]:
        """Compatibility alias for callers/tests that still name the transition baseline."""

        return self._observe_pre_action_scene()

    def _wait_terminal(self, run_id: str, timeout_ms: int) -> Any:
        deadline = time.monotonic() + float(timeout_ms) / 1000.0
        latest = self._host.snapshot(run_id)
        while latest is None or not bool(getattr(latest, "terminal", False)):
            if time.monotonic() >= deadline:
                try:
                    self._host.command(
                        run_id,
                        "cancel",
                        reason="VERIFIED_GAMEPLAY_SKILL_CANONICAL_RUN_WAIT_TIMEOUT",
                    )
                except Exception:
                    pass
                raise VerifiedGameplaySkillBindingError(
                    "VERIFIED_GAMEPLAY_SKILL_CANONICAL_RUN_WAIT_TIMEOUT"
                )
            self._sleep(0.01)
            latest = self._host.snapshot(run_id)
        return latest

    @staticmethod
    def _target_identity(target):
        lease = target.get("runtime_lease") or {}
        return {**{k: target.get(k) for k in ("status", "active_profile_id", "binding_generation",
            "window_generation", "resident_pid")}, "lease": {k: lease.get(k) for k in (
                "lease_id", "profile_content_hash", "runtime_hwnd", "runtime_pid")}}

    def _revalidate_teaching_source(self, path, expected_sha, expected_target=None, project_context=None, *, revalidate_graph=True):
        from automation_studio.gameplay_teaching_blueprint_candidate import GameplayTeachingBlueprintCandidate
        candidate = GameplayTeachingBlueprintCandidate.open(path, registry=self._registry)
        facts = candidate.practice_facts(revalidate_graph=revalidate_graph)
        if facts["blueprint_sha256"] != expected_sha:
            raise VerifiedGameplaySkillBindingError("GAMEPLAY_TEACHING_BLUEPRINT_DRIFT")
        if expected_target is not None and self._target_identity(self._target_snapshot()) != expected_target:
            raise VerifiedGameplaySkillBindingError("GAMEPLAY_TEACHING_TARGET_AUTHORIZATION_CHANGED")
        if expected_target is not None:
            environment = self._host.environment_snapshot().to_dict()
            if (Path(environment.get("source_blueprint_path", "")).resolve() != Path(path).resolve()
                    or environment.get("observation_layer_paths")):
                raise VerifiedGameplaySkillBindingError("GAMEPLAY_TEACHING_OBSERVATION_SOURCE_MISMATCH",
                    "请明确使用此技能的观察配置；不复用含义不同的同名观察字段")
        if project_context is not None:
            from automation_studio.koyori_project_workbench_context import load_koyori_project_workbench_context
            from automation_studio.koyori_project_context import ROLE_WINDOW_TARGET
            current = load_koyori_project_workbench_context(project_context["manifest_path"], roles=(ROLE_WINDOW_TARGET,)).to_dict()
            if current != project_context:
                raise VerifiedGameplaySkillBindingError("GAMEPLAY_TEACHING_PROJECT_CONTEXT_CHANGED")
            role = current["roles"][ROLE_WINDOW_TARGET]
            profile = self._target_snapshot().get("active_profile") or {}
            if (role["status"] != "RESOLVED" or not role["exact_identity_verified"]
                    or any(role["stable_identity"].get(k) != profile.get(k)
                        for k in ("profile_id", "profile_revision", "content_hash"))):
                raise VerifiedGameplaySkillBindingError("GAMEPLAY_TEACHING_PROJECT_TARGET_INCOMPATIBLE",
                    "当前窗口与 Project 保存的目标／版本不兼容；不会发送输入")
        return facts

    def verify_teaching_candidate(self, *, blueprint_path, expected_blueprint_sha256,
            expected_target, project_manifest_path="", operator_confirmed_real_input=False, requested_run_id=""):
        """Adapt exact reviewed teaching to the existing verification/admission flow."""
        if not isinstance(expected_target, Mapping) or not expected_target.get("runtime_lease"):
            raise VerifiedGameplaySkillBindingError("GAMEPLAY_TEACHING_EXACT_TARGET_CONFIRMATION_REQUIRED")
        context = None
        if project_manifest_path:
            from automation_studio.koyori_project_workbench_context import load_koyori_project_workbench_context
            from automation_studio.koyori_project_context import ROLE_WINDOW_TARGET
            context = load_koyori_project_workbench_context(project_manifest_path, roles=(ROLE_WINDOW_TARGET,)).to_dict()
        target = self._target_identity(expected_target)
        facts = self._revalidate_teaching_source(blueprint_path, expected_blueprint_sha256, target, context)
        return self.verify(body_action_ref="", backend_id=facts["output_backend_id"],
            capability_id=facts["capability_id"], display_name=facts["display_name"],
            goal_intent=facts["semantic_action"], expected_postcondition=facts["postcondition"],
            required_scene_preconditions=facts["preconditions"],
            operator_confirmed_real_input=operator_confirmed_real_input,
            run_wait_timeout_ms=facts["run_timeout_ms"],
            _teaching_source={"blueprint_path": str(blueprint_path), "blueprint_sha256": expected_blueprint_sha256,
                "target": target, "project_context": context,
                "requested_run_id": _stable_id(requested_run_id, code="GAMEPLAY_TEACHING_RUN_ID_REQUIRED")})

    def verify(
        self,
        *,
        body_action_ref: str,
        backend_id: str,
        capability_id: str,
        display_name: str,
        goal_intent: str,
        expected_postcondition: Mapping[str, Any],
        description: str = "",
        required_scene_preconditions: Sequence[Mapping[str, Any]] | None = None,
        operator_confirmed_real_input: bool = False,
        operator_confirmed_target_preparation: bool = False,
        run_wait_timeout_ms: int = DEFAULT_RUN_WAIT_TIMEOUT_MS,
        _teaching_source: Mapping[str, Any] | None = None,
        target_role: str = "",
        bound_target: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        if operator_confirmed_real_input is not True:
            raise VerifiedGameplaySkillBindingError(
                "VERIFIED_GAMEPLAY_SKILL_REAL_INPUT_CONFIRMATION_REQUIRED"
            )
        ref = (_text(body_action_ref, code="VERIFIED_GAMEPLAY_SKILL_BODY_ACTION_REF_REQUIRED")
            if _teaching_source is None else "teaching:" + str(_teaching_source["blueprint_sha256"]))
        backend = _stable_id(backend_id, code="VERIFIED_GAMEPLAY_SKILL_BACKEND_ID_INVALID")
        capability = _stable_id(capability_id, code="VERIFIED_GAMEPLAY_SKILL_CAPABILITY_ID_INVALID")
        name = _text(display_name, code="VERIFIED_GAMEPLAY_SKILL_DISPLAY_NAME_REQUIRED", maximum=240)
        desc = _text(
            description,
            code="VERIFIED_GAMEPLAY_SKILL_DESCRIPTION_INVALID",
            allow_empty=True,
            maximum=2000,
        )
        if isinstance(run_wait_timeout_ms, bool):
            raise VerifiedGameplaySkillBindingError("VERIFIED_GAMEPLAY_SKILL_RUN_TIMEOUT_INVALID")
        timeout_ms = int(run_wait_timeout_ms)
        if timeout_ms < 1 or timeout_ms > MAX_RUN_WAIT_TIMEOUT_MS:
            raise VerifiedGameplaySkillBindingError("VERIFIED_GAMEPLAY_SKILL_RUN_TIMEOUT_INVALID")

        with self._lock:
            target = self._target_snapshot()
            target_profile_id = str(target.get("active_profile_id", "") or "").strip()
            if not target_profile_id:
                raise VerifiedGameplaySkillBindingError("VERIFIED_GAMEPLAY_SKILL_TARGET_PROFILE_ID_MISSING")
            if _teaching_source is None:
                body = self._body_vocabulary.resolve(body_action_ref=ref, current_target_profile_id=target_profile_id)
                if body.get("ok") is not True:
                    raise VerifiedGameplaySkillBindingError("VERIFIED_GAMEPLAY_SKILL_BODY_ACTION_RESOLUTION_FAILED")
                physical_control = str(body.get("physical_control", "") or "").strip()
            else:
                facts = self._revalidate_teaching_source(_teaching_source["blueprint_path"],
                    _teaching_source["blueprint_sha256"], _teaching_source["target"], _teaching_source["project_context"])
                body = {"blueprint_sha256": facts["blueprint_sha256"]}
                physical_control = facts["physical_control"]
            environment_facts = self._current_environment_contract()
            environment_id = str(environment_facts["environment_contract_id"])
            postcondition = normalize_guided_teaching_postcondition_contract(expected_postcondition)
            semantic = build_verified_gameplay_semantic_contract(
                goal_intent=goal_intent,
                environment_contract_id=environment_id,
                body_action_ref=ref,
                physical_control=physical_control,
                expected_postcondition=postcondition,
                required_scene_preconditions=required_scene_preconditions,
                target_role=target_role,
            )
            scene_preconditions = [p for p in semantic["preconditions"] if p.get("kind") == "scene_state_predicate"]

            if _teaching_source is None:
                output_variant = self._gameplay_io.author_output_test_variant(
                    body_blueprint_path=str(body["blueprint_path"]), backend_id=backend)
                if output_variant.get("ok") is not True:
                    raise VerifiedGameplaySkillBindingError("VERIFIED_GAMEPLAY_SKILL_OUTPUT_VARIANT_FAILED")
                capability_blueprint = self._materialize_capability_blueprint(
                    output_variant_path=str(output_variant["blueprint_path"]), capability_id=capability,
                    display_name=name, description=desc, body_binding=body, backend_id=backend, semantic_contract=semantic)
            else:
                capability_blueprint = {"blueprint_path": facts["blueprint_path"], "blueprint_sha256": facts["blueprint_sha256"]}
                semantic["intent_signature"].update(action_kind="semantic_action", semantic_action=goal_intent)
                semantic["applicability"]["action_affordance"].update(kind="reviewed_game_control_profile", semantic_action=goal_intent)
                semantic["intent_signature"].pop("body_action_ref", None)
                semantic["applicability"]["action_affordance"].pop("body_action_ref", None)
            path = Path(capability_blueprint["blueprint_path"])
            try:
                pinned = capture_saved_blueprint_executable_identity(path)
            except SavedBlueprintExecutableIdentityError as exc:
                raise VerifiedGameplaySkillBindingError(
                    "VERIFIED_GAMEPLAY_SKILL_EXECUTABLE_IDENTITY_PIN_FAILED",
                    exc.code,
                ) from exc

            # Player-1 verification always starts from one fresh canonical
            # SceneState owned by Resident.  This is the sole pre-action evidence
            # source for both explicit preconditions and delta_* baselines.
            before_application_boundary = SceneStatePostconditionVerifier.application_boundary(self._host)
            pre_action_scene = self._observe_pre_action_scene()
            selected_binding = {}
            if postcondition.get("scope") == "bound_target":
                from automation_studio.target_bound_semantics import rebind_temporal_target
                from automation_studio.scene_state_postcondition_verification import read_postcondition_value
                selected_binding = rebind_temporal_target(pre_action_scene, bound_target or {})
                if not target_role or selected_binding.get("entity_role") != target_role:
                    raise ValueError("TARGET_SKILL_SELECTED_REVIEW_ROLE_REQUIRED")
                found, value, _ = read_postcondition_value(pre_action_scene, postcondition, selected_binding)
                if not found or value is None:
                    raise ValueError("TARGET_SKILL_EFFECT_BASELINE_UNAVAILABLE")
            if target_role:
                entities = [e for e in pre_action_scene.get("entities", []) if e.get("role") == target_role]
                if not entities:
                    raise ValueError("TARGET_SKILL_CURRENT_ROLE_NOT_OBSERVED")
                for entity in entities:
                    self._target_binding(pre_action_scene, entity)
            pre_action_scene_hash = _sha256_payload(pre_action_scene)
            precondition_verification: list[dict[str, Any]] = []
            for predicate in scene_preconditions:
                found, actual = read_scene_path(
                    pre_action_scene,
                    str(predicate.get("scene_path", "") or ""),
                )
                passed = bool(
                    found
                    and scene_state_predicate_satisfied(
                        str(predicate.get("operator", "") or ""),
                        actual,
                        deepcopy(predicate.get("expected")),
                    )
                )
                precondition_verification.append(
                    {
                        "scene_path": str(predicate.get("scene_path", "") or ""),
                        "operator": str(predicate.get("operator", "") or ""),
                        "expected": deepcopy(predicate.get("expected")),
                        "path_found": bool(found),
                        "actual": deepcopy(actual),
                        "satisfied": bool(passed),
                        "fresh_scene": True,
                    }
                )

            failed_preconditions = [
                item for item in precondition_verification
                if item.get("satisfied") is not True
            ]
            if failed_preconditions:
                return {
                    "schema": VERIFIED_GAMEPLAY_SKILL_BINDING_SCHEMA,
                    "contract": VERIFIED_GAMEPLAY_SKILL_BINDING_CONTRACT,
                    "ok": False,
                    "stage": "precondition_verification",
                    "reason": "VERIFIED_GAMEPLAY_SKILL_PRECONDITION_NOT_SATISFIED",
                    "pre_action_scene_hash": pre_action_scene_hash,
                    "precondition_verification": precondition_verification,
                    "canonical_submission_performed": False,
                    "candidate_created": False,
                    "learned_capability_mutated": False,
                }

            transition_baseline_scene: dict[str, Any] = {}
            if postcondition:
                transition_baseline_scene = deepcopy(pre_action_scene)
            before_observation_context = (
                SceneStatePostconditionVerifier.observation_context(self._host)
                if postcondition else {}
            )

            options = ResidentRunOptions(
                max_steps=None,
                run_timeout_ms=timeout_ms,
                execution_mode=("live_auto" if _teaching_source is not None or capability_blueprint["observed_press"]
                                else APPLICATION_MODE_APPROVED_REAL_INPUT),
                operator_confirmed_real_input=True,
                operator_confirmed_target_preparation=bool(operator_confirmed_target_preparation),
                emergency_stop_armed=True,
                human_takeover_priority=True,
                source_surface="verified_gameplay_skill_binding_v500",
                requested_run_id=(_teaching_source["requested_run_id"] if _teaching_source else ""),
            )
            def revalidate_admission():
                SceneStatePostconditionVerifier.revalidate_application_boundary(self._host, before_application_boundary)
                if _teaching_source is not None:
                    # Exact bytes were structurally reviewed above. Revalidate
                    # hash/dependencies/target here; never materialize an authoring
                    # draft (or temporary files) from an execution admission hook.
                    self._revalidate_teaching_source(_teaching_source["blueprint_path"],
                        _teaching_source["blueprint_sha256"], _teaching_source["target"], _teaching_source["project_context"],
                        revalidate_graph=False)
                    verify_current_saved_blueprint_executable_identity(path, pinned)

            submission = self._inbox.submit(
                ResidentRunSavedBlueprintRequest(project_path=path, run=options,
                    request_admission_check=revalidate_admission,
                    execution_admission_check=revalidate_admission)
            )
            if not submission.accepted or submission.reason != REQUEST_RUN_ACCEPTED:
                raise VerifiedGameplaySkillBindingError(
                    "VERIFIED_GAMEPLAY_SKILL_CANONICAL_SUBMISSION_REJECTED",
                    str(submission.reason or ""),
                )
            run_id = str(submission.host_submission.get("run_id", "") or "")
            if not run_id:
                raise VerifiedGameplaySkillBindingError("VERIFIED_GAMEPLAY_SKILL_RUN_ID_MISSING")
            terminal = self._wait_terminal(run_id, timeout_ms)
            terminal_receipt = self._host.revalidate_terminal_evidence(run_id)
            from automation_studio.product_run_viewmodel import thaw_value
            actuation = thaw_value(terminal.input_ownership_summary.details)
            actuation = actuation if isinstance(actuation, dict) else {}
            run_payload = {
                "run_id": str(getattr(terminal, "run_id", run_id) or run_id),
                "lifecycle_state": str(getattr(terminal, "lifecycle_state", "") or ""),
                "terminal_reason": str(getattr(terminal, "terminal_reason", "") or ""),
                "blueprint_identity_schema": str(
                    getattr(terminal, "blueprint_identity_schema", "") or ""
                ),
                "blueprint_identity": str(
                    getattr(terminal, "blueprint_identity", "") or ""
                ),
                "canonical_product_service": True,
                "unique_runner": True,
                "second_runner": False,
                "canonical_owner_receipt": deepcopy(terminal_receipt),
                "actuation": deepcopy(actuation),
            }
            if run_payload["lifecycle_state"] != LIFECYCLE_SUCCEEDED:
                return {
                    "schema": VERIFIED_GAMEPLAY_SKILL_BINDING_SCHEMA,
                    "contract": VERIFIED_GAMEPLAY_SKILL_BINDING_CONTRACT,
                    "ok": False,
                    "stage": "canonical_run",
                    "reason": "VERIFIED_GAMEPLAY_SKILL_CANONICAL_RUN_FAILED",
                    "run": run_payload,
                    "candidate_created": False,
                    "learned_capability_mutated": False,
                }
            try:
                verify_current_saved_blueprint_executable_identity(path, pinned)
            except SavedBlueprintExecutableIdentityError as exc:
                raise VerifiedGameplaySkillBindingError(
                    "VERIFIED_GAMEPLAY_SKILL_EXECUTABLE_IDENTITY_DRIFT",
                    exc.code,
                ) from exc
            if (
                run_payload["blueprint_identity_schema"] != PRODUCT_RUN_IDENTITY_SCHEMA
                or run_payload["blueprint_identity"] != str(pinned["blueprint_identity"])
            ):
                raise VerifiedGameplaySkillBindingError(
                    "VERIFIED_GAMEPLAY_SKILL_CANONICAL_BLUEPRINT_IDENTITY_MISMATCH"
                )

            verification_request: dict[str, Any] = {
                "run": run_payload,
                "expected_postcondition": postcondition,
            }
            if transition_baseline_scene:
                verification_request["before_scene_state"] = deepcopy(
                    transition_baseline_scene
                )
            if before_observation_context:
                verification_request["before_observation_context"] = before_observation_context
            if selected_binding:
                verification_request["bound_target"] = selected_binding
            verification = dict(
                self._postcondition_verifier(verification_request)
                or {}
            )
            from automation_studio.action_effect_verification import terminal_receipt_truth
            resolver = getattr(self._host, "revalidate_terminal_evidence", None)
            if not callable(resolver):
                raise VerifiedGameplaySkillBindingError("VERIFIED_GAMEPLAY_SKILL_APPLICATION_OWNER_REQUIRED")
            receipt = resolver(run_id)
            if _teaching_source is not None:
                self._revalidate_teaching_source(path, _teaching_source["blueprint_sha256"])
                # A dry run, or a graph reaching success without actuation, cannot
                # establish a practiced input capability. Read only owner receipt.
                from automation_studio.product_run_viewmodel import thaw_value
                input_facts = thaw_value(terminal.input_ownership_summary.details)
                if not isinstance(input_facts, dict) or input_facts.get("real_input") is not True or not input_facts.get("receipt_count"):
                    return {"ok": False, "stage": "canonical_run", "reason": "GAMEPLAY_TEACHING_REAL_ACTUATION_REQUIRED",
                        "run": run_payload, "candidate_created": False, "learned_capability_mutated": False}
            producer_receipt = getattr(self._host, "revalidate_postcondition_evidence", None)
            try:
                if not callable(producer_receipt):
                    raise ValueError("CAUSAL_VERIFICATION_PRODUCER_RECEIPT_REQUIRED")
                producer_receipt(run_id, expected_verification=verification)
            except ValueError:
                return {"ok": False, "stage": "postcondition_verification",
                    "reason": "VERIFIED_GAMEPLAY_SKILL_CAUSAL_PRODUCER_REQUIRED",
                    "candidate_created": False, "learned_capability_mutated": False,
                    "run": run_payload, "postcondition_verification": verification}
            if not terminal_receipt_truth(receipt, postcondition_verification=verification)["verified_learning_eligible"]:
                return {"ok": False, "stage": "postcondition_verification",
                    "reason": "VERIFIED_GAMEPLAY_SKILL_TERMINAL_CAUSAL_RELEASE_REQUIRED",
                    "candidate_created": False, "learned_capability_mutated": False,
                    "run": run_payload, "postcondition_verification": verification}
            if (
                verification.get("observed") is not True
                or verification.get("fresh_observation") is not True
                or str(verification.get("source_run_id", "") or "") != run_id
                or not isinstance(verification.get("verification_contract"), Mapping)
                or dict(verification.get("verification_contract") or {}) != postcondition
                or not causal_verdict_matches(verification.get("causal_verification"),
                    run_id=run_id, action_id=run_id, effect_contract=postcondition)
                or verification.get("causal_verification", {}).get("outcome") != "CONFIRMED"
            ):
                return {
                    "schema": VERIFIED_GAMEPLAY_SKILL_BINDING_SCHEMA,
                    "contract": VERIFIED_GAMEPLAY_SKILL_BINDING_CONTRACT,
                    "ok": False,
                    "stage": "postcondition_verification",
                    "reason": str(
                        verification.get("reason", "")
                        or "VERIFIED_GAMEPLAY_SKILL_POSTCONDITION_NOT_OBSERVED"
                    ),
                    "run": run_payload,
                    "postcondition_verification": verification,
                    "candidate_created": False,
                    "learned_capability_mutated": False,
                }
            contract_ref = guided_teaching_postcondition_contract_ref(postcondition)
            if str(verification.get("verification_contract_ref", "") or "") != contract_ref:
                raise VerifiedGameplaySkillBindingError(
                    "VERIFIED_GAMEPLAY_SKILL_POSTCONDITION_CONTRACT_REF_MISMATCH"
                )

            evidence_refs = [
                str(item)
                for item in list(verification.get("evidence_refs", []) or [])
                if str(item or "").strip()
            ]
            source_refs = list(
                dict.fromkeys(
                    [
                        (f"body-vocabulary:{ref}" if _teaching_source is None else f"saved-blueprint:{ref}"),
                        f"canonical-run:{run_id}",
                        f"scene-state-pre-action:{pre_action_scene_hash}",
                        *evidence_refs,
                    ]
                )
            )
            created_at_ms = int(self._now_ms())
            candidate_basis = {
                "capability_id": capability,
                "blueprint_sha256": capability_blueprint["blueprint_sha256"],
                "run_id": run_id,
                "verification_contract_ref": contract_ref,
                "verification_evidence_refs": evidence_refs,
            }
            candidate_id = "gameplay.skill.candidate." + _sha256_payload(candidate_basis)[7:39]
            candidate = {
                "schema": VERIFIED_GAMEPLAY_SKILL_CANDIDATE_SCHEMA,
                "contract": VERIFIED_GAMEPLAY_SKILL_CANDIDATE_CONTRACT,
                "candidate_id": candidate_id,
                "candidate_hash": "",
                "status": STATUS_VERIFIED_PENDING_REVIEW,
                "created_at_ms": created_at_ms,
                "capability_id": capability,
                "display_name": name,
                "description": desc,
                "body_action_ref": ref,
                "body_action_blueprint_sha256": str(body.get("blueprint_sha256", "") or ""),
                "physical_control": physical_control,
                "target_profile_id": target_profile_id,
                "target_binding_generation": int(target.get("binding_generation", 0) or 0),
                "target_window_generation": int(target.get("window_generation", 0) or 0),
                "environment_contract_id": environment_id,
                "output_backend_id": backend,
                "capability_blueprint_path": str(path),
                "capability_blueprint_sha256": capability_blueprint["blueprint_sha256"],
                "verified_executable_identity": deepcopy(pinned),
                "run": run_payload,
                "pre_action_scene_hash": pre_action_scene_hash,
                "canonical_owner_receipt": deepcopy(receipt),
                "precondition_verification": deepcopy(precondition_verification),
                "postcondition_verification": verification,
                "semantic_contract": semantic,
                "source_refs": source_refs,
                "human_review_required": True,
                "human_review_approved": False,
                "learned_capability_mutated": False,
                "registry_direct_mutation_performed": False,
                "semantic_index_direct_mutation_performed": False,
                "automatic_promotion_performed": False,
            }
            if _teaching_source is not None:
                candidate["teaching_source"] = deepcopy(dict(_teaching_source))
                candidate["source_kind"] = "gameplay_teaching_blueprint_practice"
                candidate["source_refs"] = list(dict.fromkeys([*source_refs,
                    "teaching-evidence:" + _sha256_payload(facts["evidence"]),
                    *["teaching-record:" + r["record"]["record_id"] + ":" + str(r["record"]["revision"])
                        for r in facts["evidence"]["records"]]]))
            if selected_binding:
                candidate["bound_target"] = deepcopy(selected_binding)
            candidate["candidate_hash"] = _candidate_hash(candidate)
            candidate_path = self._candidate_path(candidate_id)
            candidate_created = False
            if candidate_path.exists():
                existing = _read_json_mapping(candidate_path)
                if existing.get("candidate_hash") != candidate["candidate_hash"]:
                    raise VerifiedGameplaySkillBindingError(
                        "VERIFIED_GAMEPLAY_SKILL_CANDIDATE_CONFLICT",
                        candidate_id,
                    )
                candidate = existing
            else:
                _atomic_write_json(candidate_path, candidate)
                candidate_created = True

            return {
                "schema": VERIFIED_GAMEPLAY_SKILL_BINDING_SCHEMA,
                "contract": VERIFIED_GAMEPLAY_SKILL_BINDING_CONTRACT,
                "ok": True,
                "stage": "verified_pending_review",
                "candidate": deepcopy(candidate),
                "candidate_path": str(candidate_path),
                "run": run_payload,
                "pre_action_scene_hash": pre_action_scene_hash,
                "precondition_verification": deepcopy(precondition_verification),
                "postcondition_verification": verification,
                "candidate_created": candidate_created,
                "human_review_required": True,
                "learned_capability_mutated": False,
                "registry_direct_mutation_performed": False,
                "automatic_promotion_performed": False,
            }

    def candidate(self, candidate_id: str) -> dict[str, Any]:
        path = self._candidate_path(candidate_id)
        if not path.is_file():
            raise VerifiedGameplaySkillBindingError("VERIFIED_GAMEPLAY_SKILL_CANDIDATE_NOT_FOUND")
        candidate = _read_json_mapping(path)
        expected = _candidate_hash(candidate)
        if str(candidate.get("candidate_hash", "") or "") != expected:
            raise VerifiedGameplaySkillBindingError("VERIFIED_GAMEPLAY_SKILL_CANDIDATE_HASH_MISMATCH")
        return candidate

    def list_candidates(self, *, limit: int = 100) -> dict[str, Any]:
        bounded = max(1, min(1000, int(limit or 100)))
        items: list[dict[str, Any]] = []
        if self.candidate_root.is_dir():
            for path in sorted(
                self.candidate_root.glob("*.json"),
                key=lambda item: item.stat().st_mtime_ns,
                reverse=True,
            ):
                try:
                    candidate = _read_json_mapping(path)
                    if candidate.get("schema") != VERIFIED_GAMEPLAY_SKILL_CANDIDATE_SCHEMA:
                        continue
                    if str(candidate.get("candidate_hash", "") or "") != _candidate_hash(candidate):
                        continue
                    items.append(candidate)
                except Exception:
                    continue
                if len(items) >= bounded:
                    break
        return {
            "schema": "verified_gameplay_skill_candidate_list_v0_1",
            "candidates": items,
            "candidate_count": len(items),
            "read_only": True,
            "admission_authority": False,
            "execution_authority": False,
        }

    def revalidate_reviewed_admission(self, admission: Mapping[str, Any]) -> dict[str, Any]:
        candidate = self.candidate(str(admission.get("source_subject_id", "")))
        _validate_bound_review(candidate)
        if candidate.get("teaching_source"):
            source = candidate["teaching_source"]
            self._revalidate_teaching_source(source["blueprint_path"], source["blueprint_sha256"])
            run_id = candidate["run"]["run_id"]
            self._host.revalidate_terminal_evidence(run_id, expected_receipt=candidate["canonical_owner_receipt"])
            self._host.revalidate_postcondition_evidence(run_id, expected_verification=candidate["postcondition_verification"])
        review = candidate.get("review") or {}
        from automation_studio.action_effect_verification import terminal_receipt_truth
        if (candidate.get("candidate_hash") != admission.get("source_subject_hash")
            or review.get("human_review_approved") is not True
            or review.get("review_id") != admission.get("review_id")
            or review.get("review_revision") != admission.get("review_revision")
            or candidate.get("capability_blueprint_sha256") != admission.get("blueprint_sha256")
            or candidate.get("semantic_contract") != admission.get("semantic_contract")
            or (candidate.get("run") or {}).get("run_id") != admission.get("run_ref")
            or not terminal_receipt_truth(candidate.get("canonical_owner_receipt") or {},
                postcondition_verification=candidate.get("postcondition_verification") or {})["verified_learning_eligible"]):
            raise VerifiedGameplaySkillBindingError("VERIFIED_GAMEPLAY_SKILL_EXACT_REVIEWED_SOURCE_REQUIRED")
        return {"canonical_terminal_receipt": deepcopy(candidate["canonical_owner_receipt"]),
            "postcondition_verification": deepcopy(candidate["postcondition_verification"]),
            "review_id": review["review_id"], "review_revision": review["review_revision"],
            "source_binding_hash": candidate["candidate_hash"]}

    def approve_and_admit(
        self,
        *,
        candidate_id: str,
        expected_candidate_hash: str,
        human_notes: str = "",
    ) -> dict[str, Any]:
        with self._lock:
            candidate = self.candidate(candidate_id)
            _validate_bound_review(candidate)
            expected = _text(
                expected_candidate_hash,
                code="VERIFIED_GAMEPLAY_SKILL_EXPECTED_CANDIDATE_HASH_REQUIRED",
                maximum=100,
            )
            if expected != str(candidate.get("candidate_hash", "") or ""):
                raise VerifiedGameplaySkillBindingError(
                    "VERIFIED_GAMEPLAY_SKILL_STALE_REVIEW_CANDIDATE"
                )
            if candidate.get("status") == STATUS_ADMITTED:
                admission = dict(candidate.get("admission_result", {}) or {})
                self._admission.require_enabled_membership(
                    capability_id=str(admission.get("capability_id", "")),
                    revision=str(admission.get("learned_capability_revision", "")),
                    content_hash=str(admission.get("learned_capability_content_hash", "")),
                )
                return {
                    "schema": VERIFIED_GAMEPLAY_SKILL_BINDING_SCHEMA,
                    "contract": VERIFIED_GAMEPLAY_SKILL_BINDING_CONTRACT,
                    "ok": True,
                    "stage": "admitted",
                    "candidate": candidate,
                    "admission": deepcopy(dict(candidate.get("admission_result", {}) or {})),
                    "idempotent": True,
                }

            blueprint = Path(str(candidate.get("capability_blueprint_path", "") or "")).resolve(strict=False)
            if not blueprint.is_file():
                raise VerifiedGameplaySkillBindingError(
                    "VERIFIED_GAMEPLAY_SKILL_CAPABILITY_BLUEPRINT_MISSING"
                )
            actual_sha = _file_sha256(blueprint)
            if actual_sha != str(candidate.get("capability_blueprint_sha256", "") or ""):
                raise VerifiedGameplaySkillBindingError(
                    "VERIFIED_GAMEPLAY_SKILL_CAPABILITY_BLUEPRINT_DRIFT"
                )
            if candidate.get("teaching_source"):
                source = candidate["teaching_source"]
                facts = self._revalidate_teaching_source(source["blueprint_path"], source["blueprint_sha256"])
                verify_current_saved_blueprint_executable_identity(blueprint, candidate["verified_executable_identity"])
                body = {"blueprint_sha256": facts["blueprint_sha256"]}
            else:
                body = self._body_vocabulary.resolve(
                    body_action_ref=str(candidate["body_action_ref"]), current_target_profile_id=str(candidate["target_profile_id"]))
            if str(body.get("blueprint_sha256", "") or "") != str(
                candidate.get("body_action_blueprint_sha256", "") or ""
            ):
                raise VerifiedGameplaySkillBindingError(
                    "VERIFIED_GAMEPLAY_SKILL_SOURCE_BODY_ACTION_DRIFT"
                )

            review_decided_at_ms = int(self._now_ms())
            review_id = (
                "gameplay.skill.review."
                + _sha256_payload(
                    {
                        "candidate_id": candidate["candidate_id"],
                        "candidate_hash": candidate["candidate_hash"],
                        "notes": str(human_notes or ""),
                    }
                )[7:39]
            )
            admission_payload = {
                "schema": REVIEWED_LEARNED_CAPABILITY_ADMISSION_SCHEMA,
                "contract": REVIEWED_LEARNED_CAPABILITY_ADMISSION_CONTRACT,
                "source_kind": str(candidate.get("source_kind") or "verified_gameplay_skill_binding"),
                "source_subject_id": str(candidate["candidate_id"]),
                "source_subject_hash": str(candidate["candidate_hash"]),
                "source_refs": list(candidate.get("source_refs", []) or []),
                "review_id": review_id,
                "review_revision": 1,
                "review_decided_at_ms": review_decided_at_ms,
                "capability_id": str(candidate["capability_id"]),
                "blueprint_path": str(blueprint),
                "blueprint_sha256": actual_sha,
                "run_ref": str(dict(candidate.get("run", {}) or {}).get("run_id", "") or ""),
                "semantic_contract": deepcopy(dict(candidate["semantic_contract"])),
                "human_review_approved": True,
                "verified_terminal_success": True,
                "semantic_effect_verified": True,
                "source_neutral": True,
                "source_blueprint_mutated": False,
                "hd12c_human_demonstration_relabelled": False,
                "source_specific_hd12c_route_reused": False,
                "automatic_promotion_requested": False,
            }
            if (candidate.get("review") or {}).get("human_review_approved") is True:
                review_id = candidate["review"]["review_id"]
                review_decided_at_ms = candidate["review"]["review_decided_at_ms"]
                admission_payload.update(review_id=review_id, review_decided_at_ms=review_decided_at_ms)
            candidate["review"] = {"review_id": review_id, "review_revision": 1,
                "review_decided_at_ms": review_decided_at_ms, "human_notes": str(human_notes or ""),
                "human_review_approved": True}
            _atomic_write_json(self._candidate_path(candidate_id), candidate)
            admission = self._admission.admit(admission_payload, review_owner=self)
            candidate["status"] = STATUS_ADMITTED
            candidate["review"] = {
                "review_id": review_id,
                "review_revision": 1,
                "review_decided_at_ms": review_decided_at_ms,
                "human_notes": str(human_notes or ""),
                "human_review_approved": True,
            }
            candidate["admission_result"] = deepcopy(admission)
            candidate["human_review_approved"] = True
            candidate["learned_capability_mutated"] = bool(
                admission.get("learned_capability_library_mutated", False)
            )
            _atomic_write_json(self._candidate_path(str(candidate["candidate_id"])), candidate)

            return {
                "schema": VERIFIED_GAMEPLAY_SKILL_BINDING_SCHEMA,
                "contract": VERIFIED_GAMEPLAY_SKILL_BINDING_CONTRACT,
                "ok": True,
                "stage": "admitted",
                "candidate": deepcopy(candidate),
                "admission": deepcopy(admission),
                "idempotent": bool(admission.get("idempotent", False)),
                "registry_direct_mutation_performed": False,
                "semantic_index_direct_mutation_performed": False,
                "automatic_promotion_performed": False,
                "runtime_plan_constructed_by_binding_service": False,
                "direct_runner_invoked_by_binding_service": False,
                "direct_input_invoked_by_binding_service": False,
                "direct_capture_invoked_by_binding_service": False,
            }


__all__ = [
    "DEFAULT_RUN_WAIT_TIMEOUT_MS",
    "MAX_RUN_WAIT_TIMEOUT_MS",
    "STATUS_ADMITTED",
    "STATUS_VERIFIED_PENDING_REVIEW",
    "VERIFIED_GAMEPLAY_SKILL_BINDING_CONTRACT",
    "VERIFIED_GAMEPLAY_SKILL_BINDING_SCHEMA",
    "VERIFIED_GAMEPLAY_SKILL_CANDIDATE_CONTRACT",
    "VERIFIED_GAMEPLAY_SKILL_CANDIDATE_SCHEMA",
    "VerifiedGameplaySkillBindingError",
    "VerifiedGameplaySkillBindingService",
    "build_verified_gameplay_semantic_contract",
]
