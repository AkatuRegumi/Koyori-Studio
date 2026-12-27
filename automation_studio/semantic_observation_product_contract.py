from __future__ import annotations

"""Compile-time contract for Resident semantic observation sources.

This module is deliberately read-only.  It inspects a normal Saved Blueprint v2
through the standard compiler and reports which semantic SceneState paths the
configured ObserverProfile declares it can produce.  It owns no Capture, Runner,
Input, Learning, or model-inference authority.
"""

from dataclasses import dataclass
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from typing import Any, Mapping, Sequence

from automation_studio.blueprint_v2.serializer import load_blueprint_v2
from automation_studio.nodes.builtin import default_registry
from automation_studio.runtime_plan.compiler import compile_blueprint_v2_to_runtime_plan
from automation_studio.scene_state_postcondition_verification import (
    is_scene_transition_operator,
    normalize_scene_state_postcondition_contract,
    read_scene_path,
    scene_state_predicate_satisfied,
)
from automation_studio.scene_state_source import (
    DEFAULT_SCENE_STATE_MAX_AGE_MS,
    project_scene_state_age_validity,
)


SEMANTIC_OBSERVATION_PRODUCT_CONTRACT_SCHEMA = "semantic_observation_product_contract_v0_1"
SEMANTIC_OBSERVATION_PRODUCT_CONTRACT = (
    "normal_saved_blueprint_standard_compiler_declared_observer_scene_paths_"
    "read_only_preflight_no_capture_no_runner_no_input_v0_1"
)


@dataclass(frozen=True)
class SemanticObservationSourceContract:
    source_blueprint_path: str
    blueprint_sha256: str
    observation_mode: str
    declared_semantic_scene_paths: tuple[str, ...]
    observer_ids: tuple[str, ...]
    model_resource_ids: tuple[str, ...]
    capture_source_ids: tuple[str, ...]
    scene_source_count: int
    schema: str = SEMANTIC_OBSERVATION_PRODUCT_CONTRACT_SCHEMA
    contract: str = SEMANTIC_OBSERVATION_PRODUCT_CONTRACT

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "contract": self.contract,
            "source_blueprint_path": self.source_blueprint_path,
            "blueprint_sha256": self.blueprint_sha256,
            "observation_mode": self.observation_mode,
            "declared_semantic_scene_paths": list(self.declared_semantic_scene_paths),
            "observer_ids": list(self.observer_ids),
            "model_resource_ids": list(self.model_resource_ids),
            "capture_source_ids": list(self.capture_source_ids),
            "scene_source_count": int(self.scene_source_count),
            "runner_authority": False,
            "input_authority": False,
            "capture_materialized": False,
            "model_runtime_materialized": False,
            "learning_authority": False,
        }


def _file_sha256(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return "sha256:" + digest.hexdigest()


def _stable_text(value: Any) -> str:
    return str(value or "").strip()


def semantic_fact_human_label(scene_path: Any) -> str:
    """Return one stable normal-user label for an existing canonical SceneState fact."""

    path = _stable_text(scene_path)
    if path.startswith("measurements.") and len(path.split(".")) >= 2:
        suffix = path[len("measurements."):]
        if suffix.endswith(".value"):
            suffix = suffix[:-len(".value")]
        return "Meter · " + suffix
    if path.startswith("observations.") and path.endswith(".matched"):
        observer_id = path[len("observations."):-len(".matched")]
        if observer_id.startswith("template_"):
            return "Template · " + observer_id[len("template_"):] + " · 是否出现"
        if observer_id.startswith("yolo_"):
            return "检测 · " + observer_id[len("yolo_"):] + " · 是否识别"
        return "观察器 · " + observer_id + " · 是否命中"
    if path.startswith("facts."):
        return "事实 · " + path[len("facts."):]
    if path.startswith("ui."):
        return "界面 · " + path[len("ui."):]
    return path


def _ordinary_authoring_scalar(value: Any) -> bool:
    """Keep the C-end transition picker to values the existing eq form can show safely."""

    if isinstance(value, bool):
        return True
    if isinstance(value, int):
        return not isinstance(value, bool)
    if isinstance(value, float):
        return value == value and value not in {float("inf"), float("-inf")}
    return isinstance(value, str)


def project_semantic_transition_choices(
    *,
    declared_scene_paths: Sequence[str],
    before_observation: Mapping[str, Any],
    after_observation: Mapping[str, Any],
    expected_source_blueprint_path: str | Path = "",
) -> dict[str, Any]:
    """Project changed declared facts from two explicit fresh observations.

    The projection proposes *choices* only. It never claims that a changed fact is
    the learned capability's meaning; the human must select one before HD10C can
    author the existing predicate/effect contract.
    """

    before = dict(before_observation or {})
    after = dict(after_observation or {})
    before_scene = before.get("scene_state")
    after_scene = after.get("scene_state")
    before_scene = dict(before_scene) if isinstance(before_scene, Mapping) else {}
    after_scene = dict(after_scene) if isinstance(after_scene, Mapping) else {}

    expected_source = str(Path(expected_source_blueprint_path).expanduser().resolve(strict=False)) if str(expected_source_blueprint_path or "").strip() else ""
    before_source = _stable_text(before.get("source_blueprint_path"))
    after_source = _stable_text(after.get("source_blueprint_path"))
    source_match = bool(before_source and after_source and before_source == after_source)
    if expected_source:
        source_match = source_match and before_source == expected_source

    before_frame_id = _stable_text(before_scene.get("frame_id"))
    after_frame_id = _stable_text(after_scene.get("frame_id"))
    observations_ready = bool(
        before.get("ok") is True
        and after.get("ok") is True
        and before_scene.get("fresh") is True
        and after_scene.get("fresh") is True
        and before_frame_id
        and after_frame_id
        and before_frame_id != after_frame_id
        and source_match
    )
    choices: list[dict[str, Any]] = []
    if observations_ready:
        seen: set[str] = set()
        for raw_path in declared_scene_paths:
            declared_path = _stable_text(raw_path)
            authoring_path = semantic_authoring_scene_path(declared_path)
            if not authoring_path or authoring_path in seen:
                continue
            seen.add(authoring_path)
            before_found, before_value = read_scene_path(before_scene, authoring_path)
            after_found, after_value = read_scene_path(after_scene, authoring_path)
            if (
                not before_found
                or not after_found
                or before_value == after_value
                or not _ordinary_authoring_scalar(before_value)
                or not _ordinary_authoring_scalar(after_value)
            ):
                continue
            choices.append(
                {
                    "scene_path": authoring_path,
                    "declared_scene_path": declared_path,
                    "label": semantic_fact_human_label(authoring_path),
                    "before_expected": deepcopy(before_value),
                    "after_expected": deepcopy(after_value),
                    "operator": "eq",
                    "human_confirmation_required": True,
                    "semantic_truth_claimed": False,
                }
            )

    return {
        "schema": "semantic_transition_choice_projection_v0_1",
        "ready": observations_ready,
        "reason": (
            "SEMANTIC_TRANSITION_CHOICES_READY"
            if observations_ready
            else "SEMANTIC_TRANSITION_OBSERVATION_PAIR_NOT_READY"
        ),
        "source_blueprint_path": before_source if source_match else "",
        "before_frame_id": before_frame_id,
        "after_frame_id": after_frame_id,
        "choice_count": len(choices),
        "choices": choices,
        "human_confirmation_required": True,
        "automatic_semantic_grounding": False,
        "review_authority": False,
        "verification_authority": False,
        "goal_success_authority": False,
        "runner_authority": False,
        "input_authority": False,
        "learning_authority": False,
    }


def semantic_authoring_scene_path(scene_path: Any) -> str:
    """Project a declared SceneState fact to the scalar leaf used by predicates.

    Scalar measurements are stored in canonical SceneState as
    measurements.<key> = {value, unit, evidence_ids}.  The observer's declared
    scene_path names that measurement container, while numeric pre/effect
    predicates must target its existing .value leaf.  Other semantic facts are
    already predicate-ready and pass through unchanged.
    """

    path = _stable_text(scene_path)
    if path.startswith("measurements.") and not path.endswith(".value"):
        return path + ".value"
    return path


def _semantic_freshness_max_age_ms(environment: Mapping[str, Any]) -> int:
    try:
        interval = int(environment.get("low_frequency_interval_ms", 0) or 0)
    except (TypeError, ValueError):
        interval = 0
    return max(DEFAULT_SCENE_STATE_MAX_AGE_MS, max(0, interval) * 3)


def _semantic_scene_age_validity(
    scene: Mapping[str, Any],
    *,
    environment: Mapping[str, Any],
    now_ms: float | None,
) -> dict[str, Any]:
    max_age_ms = _semantic_freshness_max_age_ms(environment)
    if now_ms is None or "low_frequency_interval_ms" not in environment:
        return {
            "status": "UNASSESSED",
            "is_current": scene.get("fresh") is True,
            "observed_at_ms": scene.get("observed_at_ms", 0),
            "age_ms": 0.0,
            "max_age_ms": max_age_ms,
            "reason": (
                "monotonic_age_not_requested"
                if now_ms is None
                else "resident_cadence_unavailable"
            ),
        }
    return project_scene_state_age_validity(
        scene,
        now_ms=float(now_ms),
        max_age_ms=max_age_ms,
    ).to_dict()


def _source_identity_equivalent(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    """Compare the canonical Saved Blueprint/Layer identity without mtime noise."""

    keys = (
        "schema",
        "source_blueprint_path",
        "sha256",
        "byte_size",
        "observation_layer_stack_sha256",
        "observation_layers",
    )
    return bool(left and right) and all(
        deepcopy(left.get(key)) == deepcopy(right.get(key)) for key in keys
    )


def refresh_semantic_observation_projection(
    projection: Mapping[str, Any],
    environment: Mapping[str, Any] | None,
    *,
    now_ms: float | None = None,
) -> dict[str, Any]:
    """Refresh visible fact values from an already-published Resident snapshot.

    This is a value-only projection refresh for normal UI polling.  It does not
    compile Blueprint sources, capture pixels, run observers, materialize models,
    submit a Runner job, or claim fresh verification authority.  It only follows
    the latest Resident-published SceneState when the exact source/layer identity
    still matches the identity that was inspected originally.
    """

    result = deepcopy(dict(projection or {}))
    snapshot = dict(environment or {})
    expected = dict(result.get("configured_source_identity") or {})
    configured = dict(snapshot.get("configured_source_identity") or {})
    observed = dict(snapshot.get("last_observation_source_identity") or {})
    scene = snapshot.get("last_observation")
    scene = scene if isinstance(scene, Mapping) else {}
    age_validity = _semantic_scene_age_validity(
        scene,
        environment=snapshot,
        now_ms=now_ms,
    )

    if not expected or not configured:
        source_status = "UNCONFIGURED"
    elif not _source_identity_equivalent(configured, expected):
        source_status = "CONFIGURATION_MISMATCH"
    elif not scene:
        source_status = "NO_OBSERVATION"
    elif not observed or not observed.get("schema"):
        source_status = "OBSERVATION_IDENTITY_UNKNOWN"
    elif not _source_identity_equivalent(observed, configured):
        source_status = "OBSERVATION_SOURCE_MISMATCH"
    else:
        source_status = "MATCHED_SNAPSHOT"

    rows: list[dict[str, Any]] = []
    for raw in list(result.get("rows", []) or []):
        row = dict(raw) if isinstance(raw, Mapping) else {}
        scene_path = _stable_text(row.get("scene_path"))
        authoring_path = _stable_text(row.get("authoring_scene_path")) or semantic_authoring_scene_path(scene_path)
        found, value = read_scene_path(scene, scene_path) if source_status == "MATCHED_SNAPSHOT" else (False, None)
        authoring_found, authoring_value = (
            read_scene_path(scene, authoring_path)
            if source_status == "MATCHED_SNAPSHOT"
            else (False, None)
        )
        if source_status != "MATCHED_SNAPSHOT":
            status = source_status
        elif not authoring_found:
            status = "MISSING"
        elif age_validity.get("status") == "STALE":
            status = "STALE"
        elif age_validity.get("status") == "UNKNOWN":
            status = "FRESHNESS_UNKNOWN"
        elif scene.get("fresh") is False:
            status = "STALE"
        elif scene.get("fresh") is not True:
            status = "FRESHNESS_UNKNOWN"
        else:
            status = "LAST_OBSERVED"
        authoring_available = bool(authoring_found) and status == "LAST_OBSERVED"
        row.update({
            "authoring_scene_path": authoring_path,
            "value_available": bool(found),
            "value": deepcopy(value) if found else None,
            "authoring_value_available": authoring_available,
            "authoring_value": deepcopy(authoring_value) if authoring_available else None,
            "status": status,
        })
        rows.append(row)

    result.update({
        "source_status": source_status,
        "rows": rows,
        "configured_source_identity": deepcopy(configured),
        "last_observation_source_identity": deepcopy(observed),
        "frame_id": str(scene.get("frame_id", "")) if source_status == "MATCHED_SNAPSHOT" else "",
        "observed_at_ms": scene.get("observed_at_ms") if source_status == "MATCHED_SNAPSHOT" else None,
        "fresh_at_publication": scene.get("fresh") if source_status == "MATCHED_SNAPSHOT" else None,
        "freshness_state": str(age_validity.get("status", "")),
        "scene_age_ms": float(age_validity.get("age_ms", 0.0) or 0.0),
        "freshness_max_age_ms": int(age_validity.get("max_age_ms", 0) or 0),
        "freshness_reason": str(age_validity.get("reason", "")),
        "read_only": True,
        "observation_triggered": False,
        "capture_materialized": False,
        "model_runtime_materialized": False,
        "runner_authority": False,
        "input_authority": False,
        "goal_success_authority": False,
    })
    return result


def _semantic_paths_from_perception_profile(profile: Mapping[str, Any]) -> tuple[set[str], set[str]]:
    paths: set[str] = set()
    observer_ids: set[str] = set()
    for raw in list(profile.get("observers", []) or []):
        if not isinstance(raw, Mapping) or raw.get("enabled", True) is not True:
            continue
        observer_id = _stable_text(raw.get("observer_id"))
        if observer_id:
            observer_ids.add(observer_id)
        output = raw.get("output")
        if not isinstance(output, Mapping):
            continue
        scene_path = _stable_text(output.get("scene_path"))
        if scene_path:
            paths.add(scene_path)
            continue

        # Entity-position observers intentionally project geometry into the
        # neutral SceneState entity/navigation surfaces rather than a custom
        # semantic path.  The same Resident SceneState also preserves each
        # observer's exact matched/absent record under observations.<id>.matched.
        # Expose that already-existing typed boolean as the ordinary authoring
        # presence fact instead of inventing a second Template/YOLO interpreter.
        if _stable_text(output.get("kind")) == "entity_position" and observer_id:
            paths.add(f"observations.{observer_id}.matched")
    return paths, observer_ids


def semantic_observation_contract_from_plan(
    plan: Any,
    *,
    source_blueprint_path: str | Path,
    blueprint_sha256: str = "",
) -> SemanticObservationSourceContract:
    source_path = Path(source_blueprint_path).expanduser().resolve(strict=False)
    semantic_paths: set[str] = set()
    observer_ids: set[str] = set()
    model_resource_ids: set[str] = set()
    capture_source_ids: set[str] = set()
    observation_modes: set[str] = set()
    scene_source_count = 0

    for node in list(getattr(plan, "nodes", []) or []):
        if not bool(getattr(node, "enabled", True)) or _stable_text(getattr(node, "op", "")) != "scene_state_source":
            continue
        scene_source_count += 1
        params = dict(getattr(node, "params", {}) or {})
        profile = dict(params.get("perception_profile", {}) or {})
        if profile:
            mode = _stable_text(profile.get("observation_mode")) or "observer_scene"
            observation_modes.add(mode)
            paths, ids = _semantic_paths_from_perception_profile(profile)
            semantic_paths.update(paths)
            observer_ids.update(ids)
        capture_source_id = _stable_text(params.get("capture_source_id"))
        if capture_source_id:
            capture_source_ids.add(capture_source_id)
        for binding in [
            dict(params.get("compiled_model_binding", {}) or {}),
            *[
                dict(item)
                for item in list(params.get("compiled_model_bindings", []) or [])
                if isinstance(item, Mapping)
            ],
        ]:
            model_resource_id = _stable_text(binding.get("model_resource_id"))
            if model_resource_id:
                model_resource_ids.add(model_resource_id)

    if not observation_modes:
        observation_mode = "unconfigured"
    elif len(observation_modes) == 1:
        observation_mode = next(iter(observation_modes))
    else:
        observation_mode = "mixed"

    return SemanticObservationSourceContract(
        source_blueprint_path=str(source_path),
        blueprint_sha256=_stable_text(blueprint_sha256),
        observation_mode=observation_mode,
        declared_semantic_scene_paths=tuple(sorted(semantic_paths)),
        observer_ids=tuple(sorted(observer_ids)),
        model_resource_ids=tuple(sorted(model_resource_ids)),
        capture_source_ids=tuple(sorted(capture_source_ids)),
        scene_source_count=scene_source_count,
    )


def inspect_semantic_observation_blueprint(
    source_blueprint_path: str | Path,
    *,
    observation_layer_paths: Sequence[str | Path] | None = None,
) -> SemanticObservationSourceContract:
    path = Path(source_blueprint_path).expanduser().resolve(strict=False)
    project = load_blueprint_v2(path)
    if observation_layer_paths:
        from automation_studio.observation_layer_composition import (
            compose_observation_authoring_layers,
        )

        project, _composition = compose_observation_authoring_layers(
            project,
            source_blueprint_path=path,
            layer_paths=tuple(observation_layer_paths),
        )
    plan = compile_blueprint_v2_to_runtime_plan(
        project,
        default_registry(),
        source_path=path,
    )
    return semantic_observation_contract_from_plan(
        plan,
        source_blueprint_path=path,
        blueprint_sha256=_file_sha256(path),
    )


def inspect_semantic_observation_facts(
    source_blueprint_path: str | Path,
    *,
    observation_layer_paths: Sequence[str | Path] | None = None,
    environment: Mapping[str, Any] | None = None,
    required_scene_paths: Sequence[str] = (),
    now_ms: float | None = None,
) -> dict[str, Any]:
    """Project declarations and a published snapshot, never observe or verify a Goal.

    Even LAST_OBSERVED is a historical sample, not a new freshness/admission
    assertion. Source mismatch hides values rather than borrowing another run's
    or another Project's observation.
    """
    from automation_studio.scene_state_postcondition_verification import read_scene_path

    path = Path(source_blueprint_path).expanduser().resolve(strict=False)
    layers = tuple(Path(item).expanduser().resolve(strict=False) for item in (observation_layer_paths or ()))
    files = (path, *layers)
    before = tuple(_file_sha256(item) for item in files)
    contract = inspect_semantic_observation_blueprint(path, observation_layer_paths=layers)
    if before != tuple(_file_sha256(item) for item in files) or contract.blueprint_sha256 != before[0]:
        raise ValueError("SEMANTIC_OBSERVATION_SOURCE_CHANGED_DURING_INSPECTION")

    snapshot = dict(environment or {})
    configured = dict(snapshot.get("configured_source_identity") or {})
    observed = dict(snapshot.get("last_observation_source_identity") or {})
    scene = snapshot.get("last_observation")
    scene = scene if isinstance(scene, Mapping) else {}
    age_validity = _semantic_scene_age_validity(
        scene,
        environment=snapshot,
        now_ms=now_ms,
    )
    expected_layers = [(str(item), fingerprint) for item, fingerprint in zip(layers, before[1:])]
    configured_layers = [
        (str(row.get("path", "")), str(row.get("sha256", "")))
        for row in configured.get("observation_layers", ()) if isinstance(row, Mapping)
    ]
    if not configured:
        source_status = "UNCONFIGURED"
    elif (
        str(snapshot.get("source_blueprint_path", "")) != str(path)
        or str(configured.get("source_blueprint_path", "")) != str(path)
        or configured.get("sha256") != before[0]
        or not configured.get("schema")
        or configured.get("byte_size") != path.stat().st_size
        or configured_layers != expected_layers
    ):
        source_status = "CONFIGURATION_MISMATCH"
    elif not scene:
        source_status = "NO_OBSERVATION"
    elif not observed or not observed.get("schema"):
        source_status = "OBSERVATION_IDENTITY_UNKNOWN"
    elif any(observed.get(key) != configured.get(key) for key in (
        "schema", "source_blueprint_path", "sha256", "byte_size",
        "observation_layer_stack_sha256", "observation_layers",
    )):
        source_status = "OBSERVATION_SOURCE_MISMATCH"
    else:
        source_status = "MATCHED_SNAPSHOT"

    required = {str(item).strip() for item in required_scene_paths if str(item).strip()}
    declared = set(contract.declared_semantic_scene_paths)
    rows = []
    for scene_path in sorted(declared | required):
        found, value = read_scene_path(scene, scene_path) if source_status == "MATCHED_SNAPSHOT" else (False, None)
        authoring_path = semantic_authoring_scene_path(scene_path)
        authoring_found, authoring_value = (
            read_scene_path(scene, authoring_path)
            if source_status == "MATCHED_SNAPSHOT"
            else (False, None)
        )
        if source_status != "MATCHED_SNAPSHOT":
            status = source_status
        elif not authoring_found:
            status = "MISSING"
        elif age_validity.get("status") == "STALE":
            status = "STALE"
        elif age_validity.get("status") == "UNKNOWN":
            status = "FRESHNESS_UNKNOWN"
        elif scene.get("fresh") is False:
            status = "STALE"
        elif scene.get("fresh") is not True:
            status = "FRESHNESS_UNKNOWN"
        else:
            status = "LAST_OBSERVED"
        authoring_available = bool(authoring_found) and status == "LAST_OBSERVED"
        rows.append({
            "scene_path": scene_path,
            "authoring_scene_path": authoring_path,
            "declared": any(scene_path == root or scene_path.startswith(root + ".") for root in declared),
            "required_by_goal": scene_path in required or authoring_path in required,
            "value_available": found,
            "value": deepcopy(value) if found else None,
            "authoring_value_available": authoring_available,
            "authoring_value": deepcopy(authoring_value) if authoring_available else None,
            "status": status,
        })
    return {
        "source_contract": contract.to_dict(), "source_status": source_status, "rows": rows,
        "configured_source_identity": deepcopy(configured),
        "last_observation_source_identity": deepcopy(observed),
        "frame_id": str(scene.get("frame_id", "")) if source_status == "MATCHED_SNAPSHOT" else "",
        "observed_at_ms": scene.get("observed_at_ms") if source_status == "MATCHED_SNAPSHOT" else None,
        "fresh_at_publication": scene.get("fresh") if source_status == "MATCHED_SNAPSHOT" else None,
        "freshness_state": str(age_validity.get("status", "")),
        "scene_age_ms": float(age_validity.get("age_ms", 0.0) or 0.0),
        "freshness_max_age_ms": int(age_validity.get("max_age_ms", 0) or 0),
        "freshness_reason": str(age_validity.get("reason", "")),
        "read_only": True, "observation_triggered": False, "capture_materialized": False,
        "model_runtime_materialized": False, "runner_authority": False, "input_authority": False,
        "goal_success_authority": False,
    }


def project_semantic_predicate_preview(
    scene_state: Mapping[str, Any] | None,
    predicate: Mapping[str, Any],
    *,
    role: str,
    now_ms: float | None = None,
    max_age_ms: int = DEFAULT_SCENE_STATE_MAX_AGE_MS,
) -> dict[str, Any]:
    """Project one fresh SceneState predicate for authoring feedback only.

    This deliberately reuses the source-neutral canonical predicate normalizer and
    evaluator.  It never observes, runs, admits, promotes or mutates anything.  A
    transition effect can expose only its fresh pre-action baseline here; the real
    before/after verdict remains owned by SceneStatePostconditionVerifier after a
    canonical run.
    """

    normalized_role = _stable_text(role).lower()
    if normalized_role not in {"precondition", "effect"}:
        raise ValueError("SEMANTIC_PREDICATE_PREVIEW_ROLE_UNSUPPORTED")
    if not isinstance(predicate, Mapping):
        raise ValueError("SEMANTIC_PREDICATE_PREVIEW_OBJECT_REQUIRED")

    normalized = normalize_scene_state_postcondition_contract(
        {
            "scene_path": predicate.get("scene_path"),
            "operator": predicate.get("operator"),
            "expected": deepcopy(predicate.get("expected")),
            "require_fresh": True,
            "settle_seconds": 0.0,
        }
    )
    transition = is_scene_transition_operator(normalized["operator"])
    if normalized_role == "precondition" and transition:
        raise ValueError("SEMANTIC_PREDICATE_PREVIEW_PRECONDITION_TRANSITION_UNSUPPORTED")

    scene = deepcopy(dict(scene_state or {})) if isinstance(scene_state, Mapping) else {}
    age_validity = (
        project_scene_state_age_validity(
            scene,
            now_ms=float(now_ms),
            max_age_ms=max_age_ms,
        ).to_dict()
        if now_ms is not None
        else {
            "status": "UNASSESSED",
            "is_current": scene.get("fresh") is True,
            "age_ms": 0.0,
            "max_age_ms": int(max_age_ms),
            "reason": "monotonic_age_not_requested",
        }
    )
    fresh = scene.get("fresh") is True and age_validity.get("status") not in {"STALE", "UNKNOWN"}
    found, actual = read_scene_path(scene, normalized["scene_path"])

    if not fresh:
        status = "STALE" if age_validity.get("status") == "STALE" else "NOT_FRESH"
        satisfied: bool | None = None
    elif not found:
        status = "MISSING"
        satisfied = False if normalized_role == "precondition" else None
    elif transition:
        status = "BASELINE_READY"
        satisfied = None
    else:
        satisfied = scene_state_predicate_satisfied(
            normalized["operator"],
            actual,
            deepcopy(normalized.get("expected")),
        )
        status = "SATISFIED" if satisfied else "NOT_SATISFIED"

    return {
        "schema": "semantic_predicate_authoring_preview_v0_1",
        "role": normalized_role,
        "status": status,
        "predicate": deepcopy(normalized),
        "path_found": bool(found),
        "actual": deepcopy(actual) if found else None,
        "fresh": bool(fresh),
        "freshness_state": str(age_validity.get("status", "")),
        "scene_age_ms": float(age_validity.get("age_ms", 0.0) or 0.0),
        "freshness_max_age_ms": int(age_validity.get("max_age_ms", 0) or 0),
        "freshness_reason": str(age_validity.get("reason", "")),
        "transition": bool(transition),
        "satisfied": satisfied,
        "frame_id": _stable_text(scene.get("frame_id")),
        "observed_at_ms": scene.get("observed_at_ms"),
        "read_only": True,
        "observation_triggered": False,
        "verification_authority": False,
        "goal_success_authority": False,
        "runner_authority": False,
        "input_authority": False,
        "learning_authority": False,
    }


__all__ = [
    "SEMANTIC_OBSERVATION_PRODUCT_CONTRACT_SCHEMA",
    "SEMANTIC_OBSERVATION_PRODUCT_CONTRACT",
    "SemanticObservationSourceContract",
    "semantic_observation_contract_from_plan",
    "inspect_semantic_observation_blueprint",
    "inspect_semantic_observation_facts",
    "project_semantic_predicate_preview",
    "project_semantic_transition_choices",
    "refresh_semantic_observation_projection",
    "semantic_authoring_scene_path",
    "semantic_fact_human_label",
]
