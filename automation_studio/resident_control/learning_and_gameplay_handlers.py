from __future__ import annotations

"""Human demonstration, gameplay I/O, learned capability authoring/admission IPC handlers."""

from copy import deepcopy
from typing import Any, Mapping

from automation_studio.resident_control.common import UNHANDLED
from automation_studio.resident_local_control import (
    AL2_AMBIENT_REALIZATION_CONTROL_CONTRACT,
    AMBIENT_LEARNING_REALIZATION_SOURCE_KIND,
    AUTHORITY_EXPLICIT_HUMAN_ADMISSION,
    AUTHORITY_EXPLICIT_HUMAN_REVIEW,
    ActionRealizationError,
    ActionRealizationService,
    AmbientLearningActionRealizationProvider,
    CONTROL_AMBIENT_REALIZATION_AUTHOR_DRAFT,
    CONTROL_AMBIENT_REALIZATION_CANDIDATES,
    CONTROL_BODY_VOCABULARY_CATALOG,
    CONTROL_BODY_VOCABULARY_IMPORT,
    CONTROL_BODY_VOCABULARY_REMOVE,
    CONTROL_BODY_VOCABULARY_RESOLVE,
    CONTROL_DEMONSTRATION_REALIZATION_AUTHOR_DRAFT,
    CONTROL_DEMONSTRATION_REALIZATION_REVIEW_PENDING,
    CONTROL_DEMONSTRATION_REALIZATION_REVIEW_STATUS,
    CONTROL_DEMONSTRATION_REALIZATION_REVIEW_SUBMIT,
    CONTROL_DEMONSTRATION_REALIZATION_VERIFICATION_ARM,
    CONTROL_DETERMINISTIC_BODY_ACTION_AUTHOR,
    CONTROL_GAMEPLAY_IO_AUTHOR_DYNAMIC_SCENE_ENTITY_TARGET,
    CONTROL_GAMEPLAY_IO_AUTHOR_METER_OBSERVATION,
    CONTROL_GAMEPLAY_IO_AUTHOR_OBSERVATION,
    CONTROL_GAMEPLAY_IO_AUTHOR_OUTPUT_TEST,
    CONTROL_GAMEPLAY_IO_AUTHOR_PATCH_TEMPLATE_OBSERVATION,
    CONTROL_GAMEPLAY_IO_AUTHOR_TEMPORAL_OBSERVATION,
    CONTROL_GAMEPLAY_IO_CATALOG,
    CONTROL_GAMEPLAY_IO_INSPECT_OBSERVATION,
    CONTROL_GAMEPLAY_SKILL_APPROVE,
    CONTROL_GAMEPLAY_SKILL_BINDING_STATUS,
    CONTROL_GAMEPLAY_SKILL_CANDIDATES,
    CONTROL_GAMEPLAY_SKILL_VERIFY,
    CONTROL_GAMEPLAY_TARGET_SKILL_CANCEL,
    CONTROL_GAMEPLAY_TARGET_SKILL_INVOKE,
    CONTROL_GAMEPLAY_TARGET_SKILL_PREVIEW,
    CONTROL_GAMEPLAY_TARGET_SKILL_STATUS,
    CONTROL_HUMAN_DEMONSTRATION_ABORT,
    CONTROL_HUMAN_DEMONSTRATION_BEGIN,
    CONTROL_HUMAN_DEMONSTRATION_END,
    CONTROL_HUMAN_DEMONSTRATION_STATUS,
    CONTROL_LEARNED_CAPABILITY_ADMISSION_STATUS,
    CONTROL_LEARNED_CAPABILITY_ADMISSION_SUBMIT,
    CONTROL_LEARNED_CAPABILITY_CANDIDATE_AUTHORING_RESET,
    CONTROL_LEARNED_CAPABILITY_CANDIDATE_GROUNDING_SUBMIT,
    CONTROL_LEARNED_CAPABILITY_CANDIDATE_PENDING_GROUNDING,
    CONTROL_LEARNED_CAPABILITY_CANDIDATE_REVIEW_SUBMIT,
    CONTROL_LEARNED_CAPABILITY_CANDIDATE_STATUS,
    CONTROL_LEARNED_CAPABILITY_CANDIDATE_VERIFICATION_ARM,
    CONTROL_LEARNED_CAPABILITY_CANDIDATE_VERIFICATION_DISARM,
    CONTROL_LEARNED_CAPABILITY_PENDING_ADMISSION,
    CONTROL_LEARNED_SKILL_LIBRARY_REVOKE,
    CONTROL_LEARNED_SKILL_LIBRARY_SNAPSHOT,
    EVENT_CAPABILITY_ADMISSION_COMMITTED,
    EVENT_HUMAN_REVIEW_COMMITTED,
    _activity_safe_hash,
    _activity_safe_ref,
    _as_mapping,
    _strict_keys,
)


def dispatch_learning_and_gameplay_operation(self: Any, operation: str, payload: Mapping[str, Any]) -> Any:
    if operation == CONTROL_HUMAN_DEMONSTRATION_BEGIN:
        _strict_keys(
            payload,
            allowed={"episode_id", "session_id", "environment_ref", "window_binding_ref", "target_hwnd", "correlation_refs", "artifact_hashes", "scene_sample_interval_ms", "record_visual_evidence"},
            required={"episode_id", "session_id", "environment_ref", "window_binding_ref", "target_hwnd"},
        )
        if self._human_demonstration_recording is None:
            raise RuntimeError("HUMAN_DEMONSTRATION_RECORDING_UNAVAILABLE")
        refs = payload.get("correlation_refs", [])
        hashes = payload.get("artifact_hashes", [])
        if not isinstance(refs, list) or not isinstance(hashes, list):
            raise ValueError("HUMAN_DEMONSTRATION_LIST_FIELDS_REQUIRED")
        return self._human_demonstration_recording.begin(
            episode_id=str(payload.get("episode_id", "") or ""),
            session_id=str(payload.get("session_id", "") or ""),
            environment_ref=str(payload.get("environment_ref", "") or ""),
            window_binding_ref=str(payload.get("window_binding_ref", "") or ""),
            target_hwnd=int(payload.get("target_hwnd", 0) or 0),
            correlation_refs=[str(x) for x in refs],
            artifact_hashes=[str(x) for x in hashes],
            scene_sample_interval_ms=int(payload.get("scene_sample_interval_ms", 1000) or 1000),
            record_visual_evidence=bool(payload.get("record_visual_evidence", False)),
        )

    if operation == CONTROL_HUMAN_DEMONSTRATION_STATUS:
        _strict_keys(payload, allowed=set())
        if self._human_demonstration_recording is None:
            raise RuntimeError("HUMAN_DEMONSTRATION_RECORDING_UNAVAILABLE")
        return self._human_demonstration_recording.status()

    if operation == CONTROL_HUMAN_DEMONSTRATION_END:
        _strict_keys(payload, allowed={"timeout_s"})
        if self._human_demonstration_recording is None:
            raise RuntimeError("HUMAN_DEMONSTRATION_RECORDING_UNAVAILABLE")
        return self._human_demonstration_recording.end(timeout_s=float(payload.get("timeout_s", 2.0) or 2.0))

    if operation == CONTROL_HUMAN_DEMONSTRATION_ABORT:
        _strict_keys(payload, allowed={"reason", "timeout_s"})
        if self._human_demonstration_recording is None:
            raise RuntimeError("HUMAN_DEMONSTRATION_RECORDING_UNAVAILABLE")
        return self._human_demonstration_recording.abort(
            reason=str(payload.get("reason", "explicit_abort") or "explicit_abort"),
            timeout_s=float(payload.get("timeout_s", 2.0) or 2.0),
        )


    if operation == CONTROL_LEARNED_CAPABILITY_CANDIDATE_STATUS:
        _strict_keys(payload, allowed=set())
        service = self._learned_capability_grounding_verification_service
        if service is None:
            raise RuntimeError("RESIDENT_LEARNED_CAPABILITY_GROUNDING_VERIFICATION_UNAVAILABLE")
        return service.status()

    if operation == CONTROL_LEARNED_CAPABILITY_CANDIDATE_PENDING_GROUNDING:
        _strict_keys(payload, allowed={"source_set_hash"})
        service = self._learned_capability_grounding_verification_service
        if service is None:
            raise RuntimeError("RESIDENT_LEARNED_CAPABILITY_GROUNDING_VERIFICATION_UNAVAILABLE")
        source_set_hash = str(payload.get("source_set_hash", "") or "").strip() or None
        return service.pending_grounding(source_set_hash=source_set_hash)

    if operation == CONTROL_AMBIENT_REALIZATION_CANDIDATES:
        _strict_keys(payload, allowed={"source_set_hash", "resolution_id"})
        service = self._learned_capability_grounding_verification_service
        if service is None:
            raise RuntimeError("RESIDENT_LEARNED_CAPABILITY_GROUNDING_VERIFICATION_UNAVAILABLE")
        source_set_hash = str(payload.get("source_set_hash", "") or "").strip() or None
        resolution_filter = str(payload.get("resolution_id", "") or "").strip()
        if source_set_hash is None:
            status = service.status()
            source_set_hash = str(status.get("latest_source_set_hash", "") or "").strip() or None
        if source_set_hash is None:
            return {
                "contract": AL2_AMBIENT_REALIZATION_CONTROL_CONTRACT,
                "source_set_hash": "",
                "candidate_count": 0,
                "candidates": [],
                "residual_count": 0,
                "residuals": [],
                "explicit_hd10c_grounding_required": True,
                "ambient_provenance_preserved": True,
                "input_inference_performed": False,
                "blueprint_materialized": False,
                "runtime_plan_constructed": False,
                "runner_invoked": False,
                "input_authority": False,
            }
        try:
            projection = service.projection("hd10c", source_set_hash=source_set_hash)
        except Exception as exc:
            return {
                "contract": AL2_AMBIENT_REALIZATION_CONTROL_CONTRACT,
                "source_set_hash": source_set_hash,
                "candidate_count": 0,
                "candidates": [],
                "residual_count": 1,
                "residuals": [{
                    "reason": "AL2_EXPLICIT_HD10C_GROUNDING_NOT_AVAILABLE",
                    "detail": f"{type(exc).__name__}:{exc}",
                }],
                "explicit_hd10c_grounding_required": True,
                "ambient_provenance_preserved": True,
                "input_inference_performed": False,
                "blueprint_materialized": False,
                "runtime_plan_constructed": False,
                "runner_invoked": False,
                "input_authority": False,
            }
        realization = ActionRealizationService([AmbientLearningActionRealizationProvider()])
        candidates: list[dict[str, Any]] = []
        residuals: list[dict[str, Any]] = []
        resolutions = list(projection.get("capability_candidate_grounding_resolutions", []) or [])
        for item in resolutions:
            if not isinstance(item, Mapping):
                continue
            resolution_id = str(item.get("capability_candidate_grounding_resolution_id", "") or "")
            if resolution_filter and resolution_id != resolution_filter:
                continue
            try:
                result = realization.realize(
                    source_kind=AMBIENT_LEARNING_REALIZATION_SOURCE_KIND,
                    source_payload={"projection": projection, "resolution_id": resolution_id},
                ).to_dict()
                candidates.extend(deepcopy(list(result.get("candidates", []) or [])))
            except ActionRealizationError as exc:
                residuals.append({
                    "resolution_id": resolution_id,
                    "reason": exc.code,
                    "detail": exc.detail,
                })
        return {
            "contract": AL2_AMBIENT_REALIZATION_CONTROL_CONTRACT,
            "source_set_hash": source_set_hash,
            "source_hd10c_projection_hash": str(projection.get("projection_hash", "") or ""),
            "candidate_count": len(candidates),
            "candidates": candidates,
            "residual_count": len(residuals),
            "residuals": residuals,
            "explicit_hd10c_grounding_required": True,
            "ambient_provenance_preserved": True,
            "ambient_rewritten_as_human_demonstration": False,
            "input_inference_performed": False,
            "blueprint_materialized": False,
            "runtime_plan_constructed": False,
            "runner_invoked": False,
            "capture_authority": False,
            "input_authority": False,
            "registry_mutated": False,
            "admission_performed": False,
        }

    if operation == CONTROL_AMBIENT_REALIZATION_AUTHOR_DRAFT:
        _strict_keys(
            payload,
            allowed={
                "source_set_hash",
                "source_capability_candidate_grounding_resolution_id",
                "target_path",
                "project_name",
                "seed_blueprint_path",
                "human_primitive_correction",
            },
            required={
                "source_capability_candidate_grounding_resolution_id",
                "target_path",
                "human_primitive_correction",
            },
        )
        service = self._ambient_realization_authoring_service
        if service is None:
            raise RuntimeError("RESIDENT_AMBIENT_REALIZATION_AUTHORING_UNAVAILABLE")
        correction = payload.get("human_primitive_correction")
        if not isinstance(correction, Mapping):
            raise ValueError("RESIDENT_AMBIENT_REALIZATION_HUMAN_CORRECTION_OBJECT_REQUIRED")
        seed_path = str(payload.get("seed_blueprint_path", "") or "").strip() or None
        return service.author_draft(
            source_set_hash=str(payload.get("source_set_hash", "") or ""),
            resolution_id=str(payload["source_capability_candidate_grounding_resolution_id"]),
            target_path=str(payload["target_path"]),
            project_name=str(payload.get("project_name", "") or ""),
            seed_blueprint_path=seed_path,
            human_primitive_correction=dict(correction),
        )

    if operation == CONTROL_DETERMINISTIC_BODY_ACTION_AUTHOR:
        _strict_keys(
            payload,
            allowed={"display_name", "key", "duration_s", "note"},
            required={"display_name", "key"},
        )
        service = self._deterministic_body_action_authoring_service
        if service is None:
            raise RuntimeError("RESIDENT_DETERMINISTIC_BODY_ACTION_AUTHORING_UNAVAILABLE")
        return service.author_key_press(
            display_name=str(payload["display_name"]),
            key=str(payload["key"]),
            duration_s=float(payload.get("duration_s", 0.0) or 0.0),
            note=str(payload.get("note", "") or ""),
        )

    if operation == CONTROL_BODY_VOCABULARY_CATALOG:
        _strict_keys(
            payload,
            allowed={"current_target_profile_id"},
            required=set(),
        )
        service = self._body_vocabulary_service
        if service is None:
            raise RuntimeError("RESIDENT_BODY_VOCABULARY_UNAVAILABLE")
        return service.catalog(
            current_target_profile_id=str(payload.get("current_target_profile_id", "") or "")
        )

    if operation == CONTROL_BODY_VOCABULARY_IMPORT:
        _strict_keys(
            payload,
            allowed={"blueprint_path", "target_profile_id", "display_name"},
            required={"blueprint_path"},
        )
        service = self._body_vocabulary_service
        if service is None:
            raise RuntimeError("RESIDENT_BODY_VOCABULARY_UNAVAILABLE")
        return service.import_blueprint(
            blueprint_path=str(payload["blueprint_path"]),
            target_profile_id=str(payload.get("target_profile_id", "") or ""),
            display_name=str(payload.get("display_name", "") or ""),
        )

    if operation == CONTROL_BODY_VOCABULARY_REMOVE:
        _strict_keys(
            payload,
            allowed={"body_action_ref"},
            required={"body_action_ref"},
        )
        service = self._body_vocabulary_service
        if service is None:
            raise RuntimeError("RESIDENT_BODY_VOCABULARY_UNAVAILABLE")
        return service.remove(
            body_action_ref=str(payload["body_action_ref"]),
        )

    if operation == CONTROL_BODY_VOCABULARY_RESOLVE:
        _strict_keys(
            payload,
            allowed={"body_action_ref", "current_target_profile_id"},
            required={"body_action_ref"},
        )
        service = self._body_vocabulary_service
        if service is None:
            raise RuntimeError("RESIDENT_BODY_VOCABULARY_UNAVAILABLE")
        return service.resolve(
            body_action_ref=str(payload["body_action_ref"]),
            current_target_profile_id=str(payload.get("current_target_profile_id", "") or ""),
        )

    if operation == CONTROL_GAMEPLAY_IO_CATALOG:
        _strict_keys(payload, allowed=set())
        service = self._gameplay_io_profile_service
        if service is None:
            raise RuntimeError("RESIDENT_GAMEPLAY_IO_PROFILE_UNAVAILABLE")
        return service.catalog()

    if operation == CONTROL_GAMEPLAY_IO_AUTHOR_OBSERVATION:
        _strict_keys(
            payload,
            allowed={"provider_id", "source_kind"},
            required={"provider_id"},
        )
        service = self._gameplay_io_profile_service
        if service is None:
            raise RuntimeError("RESIDENT_GAMEPLAY_IO_PROFILE_UNAVAILABLE")
        return service.author_observation_profile(
            provider_id=str(payload["provider_id"]),
            **({"source_kind": str(payload["source_kind"])} if "source_kind" in payload else {}),
        )

    if operation == CONTROL_GAMEPLAY_IO_AUTHOR_TEMPORAL_OBSERVATION:
        _strict_keys(payload, allowed={"source_blueprint_path", "expected_source_blueprint_sha256", "temporal_scene_profile"},
            required={"source_blueprint_path", "expected_source_blueprint_sha256", "temporal_scene_profile"})
        if self._gameplay_io_profile_service is None:
            raise RuntimeError("RESIDENT_GAMEPLAY_IO_PROFILE_UNAVAILABLE")
        if not isinstance(payload["temporal_scene_profile"], Mapping):
            raise ValueError("temporal_scene_profile must be an object")
        return self._gameplay_io_profile_service.author_temporal_observation_profile(
            source_blueprint_path=str(payload["source_blueprint_path"]),
            expected_source_blueprint_sha256=str(payload["expected_source_blueprint_sha256"]),
            temporal_scene_profile=dict(payload["temporal_scene_profile"]))

    if operation == CONTROL_GAMEPLAY_IO_AUTHOR_METER_OBSERVATION:
        _strict_keys(
            payload,
            allowed={
                "provider_id",
                "measurement_key",
                "target_rgb",
                "tolerance",
                "sample_region",
                "source_blueprint_path",
            },
            required={
                "provider_id",
                "measurement_key",
                "target_rgb",
                "tolerance",
                "sample_region",
            },
        )
        service = self._gameplay_io_profile_service
        if service is None:
            raise RuntimeError("RESIDENT_GAMEPLAY_IO_PROFILE_UNAVAILABLE")
        target_rgb = payload.get("target_rgb")
        if not isinstance(target_rgb, list):
            raise ValueError("target_rgb must be an array")
        sample_region = payload.get("sample_region")
        if not isinstance(sample_region, Mapping):
            raise ValueError("sample_region must be an object")
        return service.author_meter_observation_profile(
            provider_id=str(payload["provider_id"]),
            measurement_key=str(payload["measurement_key"]),
            target_rgb=target_rgb,
            tolerance=payload["tolerance"],
            sample_region=dict(sample_region),
            source_blueprint_path=(
                str(payload.get("source_blueprint_path", "") or "") or None
            ),
        )

    if operation == CONTROL_GAMEPLAY_IO_AUTHOR_PATCH_TEMPLATE_OBSERVATION:
        _strict_keys(
            payload,
            allowed={
                "provider_id",
                "template_key",
                "template_rgb",
                "minimum_similarity",
                "anchor_tolerance",
                "search_region",
                "source_blueprint_path",
                "entity_role",
            },
            required={"provider_id", "template_key", "template_rgb"},
        )
        service = self._gameplay_io_profile_service
        if service is None:
            raise RuntimeError("RESIDENT_GAMEPLAY_IO_PROFILE_UNAVAILABLE")
        template_rgb = payload.get("template_rgb")
        if not isinstance(template_rgb, list):
            raise ValueError("template_rgb must be an array")
        search_region = payload.get("search_region")
        if search_region is not None and not isinstance(search_region, Mapping):
            raise ValueError("search_region must be an object")
        return service.author_patch_template_observation_profile(
            provider_id=str(payload["provider_id"]),
            template_key=str(payload["template_key"]),
            template_rgb=template_rgb,
            minimum_similarity=payload.get("minimum_similarity", 0.98),
            anchor_tolerance=payload.get("anchor_tolerance", 24),
            search_region=(
                dict(search_region)
                if isinstance(search_region, Mapping)
                else None
            ),
            source_blueprint_path=(
                str(payload.get("source_blueprint_path", "") or "") or None
            ),
            entity_role=str(payload.get("entity_role", "target") or "target"),
        )

    if operation == CONTROL_GAMEPLAY_IO_AUTHOR_DYNAMIC_SCENE_ENTITY_TARGET:
        _strict_keys(
            payload,
            allowed={
                "source_blueprint_path",
                "entity_id",
                "entity_role",
                "source_observer_ids",
                "observation_layer_paths",
            },
            required={
                "source_blueprint_path",
                "entity_id",
                "entity_role",
            },
        )
        service = self._gameplay_io_profile_service
        if service is None:
            raise RuntimeError("RESIDENT_GAMEPLAY_IO_PROFILE_UNAVAILABLE")
        source_observer_ids = payload.get("source_observer_ids", [])
        if not isinstance(source_observer_ids, list) or any(
            not isinstance(item, str) for item in source_observer_ids
        ):
            raise ValueError("source_observer_ids must be an array of strings")
        observation_layer_paths = payload.get("observation_layer_paths", [])
        if not isinstance(observation_layer_paths, list) or any(
            not isinstance(item, str) for item in observation_layer_paths
        ):
            raise ValueError("observation_layer_paths must be an array of strings")
        return service.author_dynamic_scene_entity_target(
            source_blueprint_path=str(payload["source_blueprint_path"]),
            entity_id=str(payload["entity_id"]),
            entity_role=str(payload["entity_role"]),
            source_observer_ids=source_observer_ids,
            observation_layer_paths=observation_layer_paths,
        )

    if operation == CONTROL_GAMEPLAY_IO_INSPECT_OBSERVATION:
        _strict_keys(
            payload,
            allowed={"source_blueprint_path"},
            required={"source_blueprint_path"},
        )
        service = self._gameplay_io_profile_service
        if service is None:
            raise RuntimeError("RESIDENT_GAMEPLAY_IO_PROFILE_UNAVAILABLE")
        return service.inspect_observation_blueprint(
            source_blueprint_path=str(payload["source_blueprint_path"]),
        )

    if operation == CONTROL_GAMEPLAY_IO_AUTHOR_OUTPUT_TEST:
        _strict_keys(
            payload,
            allowed={"body_blueprint_path", "backend_id"},
            required={"body_blueprint_path", "backend_id"},
        )
        service = self._gameplay_io_profile_service
        if service is None:
            raise RuntimeError("RESIDENT_GAMEPLAY_IO_PROFILE_UNAVAILABLE")
        return service.author_output_test_variant(
            body_blueprint_path=str(payload["body_blueprint_path"]),
            backend_id=str(payload["backend_id"]),
        )

    if operation == CONTROL_LEARNED_SKILL_LIBRARY_SNAPSHOT:
        _strict_keys(payload, allowed={"limit"})
        repository = self._learned_capability_registry_repository
        if repository is None:
            raise RuntimeError("LEARNED_CAPABILITY_REGISTRY_UNAVAILABLE")
        result = repository.library_repository.snapshot(validate_assets=True)
        if result.get("ok") is not True:
            raise RuntimeError(str(result.get("error_code") or "LEARNED_BEHAVIOR_LIBRARY_BLOCKED"))
        limit = max(1, min(1000, int(payload.get("limit", 256))))
        result["entries"] = result["entries"][:limit]
        result.pop("state", None)
        result["read_only"] = True
        result["truncated"] = result["entry_count"] > limit
        return result

    if operation == CONTROL_LEARNED_SKILL_LIBRARY_REVOKE:
        _strict_keys(
            payload,
            allowed={"capability_id", "learned_capability_revision", "expected_content_hash",
                     "expected_library_revision", "human_confirmed", "reason"},
            required={"capability_id", "learned_capability_revision", "expected_content_hash",
                      "expected_library_revision", "human_confirmed"},
        )
        repository = self._learned_capability_registry_repository
        if repository is None:
            raise RuntimeError("LEARNED_CAPABILITY_REGISTRY_UNAVAILABLE")
        # Mutate membership truth only. Derived caches refresh from its revision.
        return repository.library_repository.revoke_membership(**dict(payload))

    if operation in {CONTROL_GAMEPLAY_TARGET_SKILL_STATUS, CONTROL_GAMEPLAY_TARGET_SKILL_CANCEL}:
        _strict_keys(payload, allowed={"preview_ref"}, required={"preview_ref"})
        service = self._verified_gameplay_skill_binding_service
        if service is None:
            raise RuntimeError("RESIDENT_VERIFIED_GAMEPLAY_SKILL_BINDING_UNAVAILABLE")
        return (service.target_skill_invocation_status(preview_ref=str(payload["preview_ref"]))
            if operation == CONTROL_GAMEPLAY_TARGET_SKILL_STATUS else
            service.cancel_target_skill_invocation(preview_ref=str(payload["preview_ref"])))

    if operation in {CONTROL_GAMEPLAY_TARGET_SKILL_PREVIEW, CONTROL_GAMEPLAY_TARGET_SKILL_INVOKE}:
        service = self._verified_gameplay_skill_binding_service
        if service is None:
            raise RuntimeError("RESIDENT_VERIFIED_GAMEPLAY_SKILL_BINDING_UNAVAILABLE")
        if operation == CONTROL_GAMEPLAY_TARGET_SKILL_PREVIEW:
            _strict_keys(payload, allowed={"project_manifest_path", "target_ref"}, required={"project_manifest_path"})
            return service.preview_target_skills(project_manifest_path=str(payload["project_manifest_path"]),
                target_ref=str(payload.get("target_ref", "")), catalog_provider=self._installed_skill_product_projection)
        _strict_keys(payload, allowed={"project_manifest_path", "preview_ref", "skill_ref", "operator_confirmed_real_input"},
            required={"project_manifest_path", "preview_ref", "skill_ref", "operator_confirmed_real_input"})
        return service.invoke_target_skill_once(project_manifest_path=str(payload["project_manifest_path"]),
            preview_ref=str(payload["preview_ref"]), skill_ref=str(payload["skill_ref"]),
            operator_confirmed_real_input=payload["operator_confirmed_real_input"],
            catalog_provider=self._installed_skill_product_projection)

    if operation == CONTROL_GAMEPLAY_SKILL_BINDING_STATUS:
        _strict_keys(payload, allowed=set())
        service = self._verified_gameplay_skill_binding_service
        if service is None:
            return {
                "available": False,
                "reason": "RESIDENT_VERIFIED_GAMEPLAY_SKILL_BINDING_UNAVAILABLE",
                "execution_authority": False,
                "admission_authority": False,
            }
        return service.status()

    if operation == CONTROL_GAMEPLAY_SKILL_CANDIDATES:
        _strict_keys(payload, allowed={"limit"})
        service = self._verified_gameplay_skill_binding_service
        if service is None:
            raise RuntimeError("RESIDENT_VERIFIED_GAMEPLAY_SKILL_BINDING_UNAVAILABLE")
        return service.list_candidates(limit=int(payload.get("limit", 100) or 100))

    if operation == CONTROL_GAMEPLAY_SKILL_VERIFY:
        if "teaching_blueprint_path" in payload:
            _strict_keys(payload, allowed={"teaching_blueprint_path", "expected_blueprint_sha256", "expected_target",
                "project_manifest_path", "operator_confirmed_real_input", "requested_run_id"}, required={
                    "teaching_blueprint_path", "expected_blueprint_sha256", "expected_target", "operator_confirmed_real_input", "requested_run_id"})
            if not isinstance(payload["operator_confirmed_real_input"], bool):
                raise ValueError("operator_confirmed_real_input must be boolean")
            service = self._verified_gameplay_skill_binding_service
            if service is None:
                raise RuntimeError("RESIDENT_VERIFIED_GAMEPLAY_SKILL_BINDING_UNAVAILABLE")
            return service.verify_teaching_candidate(blueprint_path=payload["teaching_blueprint_path"],
                expected_blueprint_sha256=payload["expected_blueprint_sha256"], expected_target=payload["expected_target"],
                project_manifest_path=payload.get("project_manifest_path", ""),
                requested_run_id=payload["requested_run_id"],
                operator_confirmed_real_input=payload["operator_confirmed_real_input"])
        _strict_keys(
            payload,
            allowed={
                "body_action_ref", "backend_id", "capability_id", "display_name",
                "description", "goal_intent", "expected_postcondition",
                "required_scene_preconditions", "operator_confirmed_real_input",
                "operator_confirmed_target_preparation", "run_wait_timeout_ms",
                "target_role",
                "bound_target",
            },
            required={
                "body_action_ref", "backend_id", "capability_id", "display_name",
                "goal_intent", "expected_postcondition", "operator_confirmed_real_input",
            },
        )
        service = self._verified_gameplay_skill_binding_service
        if service is None:
            raise RuntimeError("RESIDENT_VERIFIED_GAMEPLAY_SKILL_BINDING_UNAVAILABLE")
        expected = payload.get("expected_postcondition")
        if not isinstance(expected, Mapping):
            raise ValueError("expected_postcondition must be an object")
        if "bound_target" in payload and not isinstance(payload["bound_target"], Mapping):
            raise ValueError("bound_target must be an object")
        preconditions = payload.get("required_scene_preconditions", [])
        if not isinstance(preconditions, list) or any(
            not isinstance(item, Mapping) for item in preconditions
        ):
            raise ValueError("required_scene_preconditions must be an array of objects")
        if not isinstance(payload["operator_confirmed_real_input"], bool):
            raise ValueError("operator_confirmed_real_input must be boolean")
        if "operator_confirmed_target_preparation" in payload and not isinstance(
            payload["operator_confirmed_target_preparation"], bool
        ):
            raise ValueError("operator_confirmed_target_preparation must be boolean")
        return service.verify(
            body_action_ref=str(payload["body_action_ref"]),
            backend_id=str(payload["backend_id"]),
            capability_id=str(payload["capability_id"]),
            display_name=str(payload["display_name"]),
            description=str(payload.get("description", "") or ""),
            goal_intent=str(payload["goal_intent"]),
            expected_postcondition=dict(expected),
            required_scene_preconditions=[dict(item) for item in preconditions],
            target_role=str(payload.get("target_role", "")),
            bound_target=payload.get("bound_target"),
            operator_confirmed_real_input=bool(payload["operator_confirmed_real_input"]),
            operator_confirmed_target_preparation=bool(
                payload.get("operator_confirmed_target_preparation", False)
            ),
            run_wait_timeout_ms=int(payload.get("run_wait_timeout_ms", 30000) or 30000),
        )

    if operation == CONTROL_GAMEPLAY_SKILL_APPROVE:
        _strict_keys(
            payload,
            allowed={"candidate_id", "expected_candidate_hash", "human_notes"},
            required={"candidate_id", "expected_candidate_hash"},
        )
        service = self._verified_gameplay_skill_binding_service
        if service is None:
            raise RuntimeError("RESIDENT_VERIFIED_GAMEPLAY_SKILL_BINDING_UNAVAILABLE")
        result = service.approve_and_admit(
            candidate_id=str(payload["candidate_id"]),
            expected_candidate_hash=str(payload["expected_candidate_hash"]),
            human_notes=str(payload.get("human_notes", "") or ""),
        )
        self._activity_append(
            event_key=(
                "human-review:verified-gameplay-skill:"
                + str(payload["candidate_id"])
                + ":"
                + _activity_safe_hash(result)
            ),
            event_type=EVENT_HUMAN_REVIEW_COMMITTED,
            subject_ref=_activity_safe_ref("review", str(payload["candidate_id"])),
            parent_refs=(),
            source_refs=(),
            outcome="approved",
            authority_class=AUTHORITY_EXPLICIT_HUMAN_REVIEW,
        )
        admission = dict(result.get("admission", {}) or {})
        if bool(admission.get("learned_capability_admitted", False)):
            self._activity_append(
                event_key=(
                    "capability-admission:verified-gameplay-skill:"
                    + str(admission.get("capability_id", "") or "")
                    + ":"
                    + str(admission.get("learned_capability_revision", "") or "")
                ),
                event_type=EVENT_CAPABILITY_ADMISSION_COMMITTED,
                subject_ref=_activity_safe_ref(
                    "capability", str(admission.get("capability_id", "") or "")
                ),
                parent_refs=(
                    _activity_safe_ref("review", str(payload["candidate_id"])),
                ),
                source_refs=(),
                outcome="admitted",
                authority_class=AUTHORITY_EXPLICIT_HUMAN_ADMISSION,
            )
        return result

    if operation == CONTROL_DEMONSTRATION_REALIZATION_AUTHOR_DRAFT:
        _strict_keys(
            payload,
            allowed={
                "source_set_hash",
                "source_capability_candidate_grounding_resolution_id",
                "target_path",
                "project_name",
                "seed_blueprint_path",
            },
            required={
                "source_capability_candidate_grounding_resolution_id",
                "target_path",
            },
        )
        service = self._demonstration_realization_authoring_service
        if service is None:
            raise RuntimeError("RESIDENT_DEMONSTRATION_REALIZATION_AUTHORING_UNAVAILABLE")
        seed_path = str(payload.get("seed_blueprint_path", "") or "").strip() or None
        return service.author_draft(
            source_set_hash=str(payload.get("source_set_hash", "") or ""),
            resolution_id=str(
                payload["source_capability_candidate_grounding_resolution_id"]
            ),
            target_path=str(payload["target_path"]),
            project_name=str(payload.get("project_name", "") or ""),
            seed_blueprint_path=seed_path,
        )

    if operation == CONTROL_DEMONSTRATION_REALIZATION_REVIEW_STATUS:
        _strict_keys(payload, allowed=set(), required=set())
        service = self._demonstration_realization_review_service
        if service is None:
            raise RuntimeError("RESIDENT_DEMONSTRATION_REALIZATION_REVIEW_UNAVAILABLE")
        return service.status()

    if operation == CONTROL_DEMONSTRATION_REALIZATION_REVIEW_PENDING:
        _strict_keys(payload, allowed=set(), required=set())
        service = self._demonstration_realization_review_service
        if service is None:
            raise RuntimeError("RESIDENT_DEMONSTRATION_REALIZATION_REVIEW_UNAVAILABLE")
        return service.pending()

    if operation == CONTROL_DEMONSTRATION_REALIZATION_REVIEW_SUBMIT:
        _strict_keys(
            payload,
            allowed={"review_id", "decision", "human_notes"},
            required={"review_id", "decision"},
        )
        service = self._demonstration_realization_review_service
        if service is None:
            raise RuntimeError("RESIDENT_DEMONSTRATION_REALIZATION_REVIEW_UNAVAILABLE")
        result = service.submit_review(
            review_id=str(payload["review_id"]),
            decision=str(payload["decision"]),
            human_notes=str(payload.get("human_notes", "") or ""),
        )
        self._activity_append(
            event_key=f"human-review:demonstration-realization:{payload['review_id']}:{_activity_safe_hash(result)}",
            event_type=EVENT_HUMAN_REVIEW_COMMITTED,
            subject_ref=_activity_safe_ref("review", str(payload["review_id"])),
            parent_refs=(),
            source_refs=(),
            outcome=str(payload["decision"]),
            authority_class=AUTHORITY_EXPLICIT_HUMAN_REVIEW,
        )
        return result

    if operation == CONTROL_DEMONSTRATION_REALIZATION_VERIFICATION_ARM:
        _strict_keys(
            payload,
            allowed={"review_id", "blueprint_root"},
            required={"review_id"},
        )
        service = self._learned_capability_grounding_verification_service
        if service is None:
            raise RuntimeError("RESIDENT_LEARNED_CAPABILITY_GROUNDING_VERIFICATION_UNAVAILABLE")
        blueprint_root = str(payload.get("blueprint_root", "") or "").strip() or None
        return service.arm_reviewed_demonstration_realization(
            review_id=str(payload["review_id"]),
            blueprint_root=blueprint_root,
        )

    if operation == CONTROL_LEARNED_CAPABILITY_CANDIDATE_AUTHORING_RESET:
        _strict_keys(
            payload,
            allowed={"source_set_hash", "reason"},
            required={"source_set_hash"},
        )
        service = self._learned_capability_grounding_verification_service
        if service is None:
            raise RuntimeError("RESIDENT_LEARNED_CAPABILITY_GROUNDING_VERIFICATION_UNAVAILABLE")
        return service.reset_pre_verification_authoring(
            source_set_hash=str(payload["source_set_hash"]),
            reason=str(payload.get("reason", "") or "pre_verification_contract_revision"),
        )

    if operation == CONTROL_LEARNED_CAPABILITY_CANDIDATE_GROUNDING_SUBMIT:
        _strict_keys(
            payload,
            allowed={
                "source_set_hash",
                "source_capability_candidate_admission_assessment_id",
                "source_capability_candidate_proposal_id",
                "authority_kind",
                "authority_reference",
                "evidence_refs",
                "resolutions",
            },
            required={
                "source_set_hash",
                "source_capability_candidate_admission_assessment_id",
                "source_capability_candidate_proposal_id",
                "authority_kind",
                "authority_reference",
                "evidence_refs",
                "resolutions",
            },
        )
        service = self._learned_capability_grounding_verification_service
        if service is None:
            raise RuntimeError("RESIDENT_LEARNED_CAPABILITY_GROUNDING_VERIFICATION_UNAVAILABLE")
        evidence_refs = payload.get("evidence_refs")
        if not isinstance(evidence_refs, (list, tuple)) or any(not isinstance(item, str) for item in evidence_refs):
            raise ValueError("evidence_refs must be an array of strings")
        resolutions = _as_mapping(payload.get("resolutions"), name="resolutions")
        return service.submit_grounding(
            source_set_hash=str(payload["source_set_hash"]),
            source_capability_candidate_admission_assessment_id=str(
                payload["source_capability_candidate_admission_assessment_id"]
            ),
            source_capability_candidate_proposal_id=str(
                payload["source_capability_candidate_proposal_id"]
            ),
            authority_kind=str(payload["authority_kind"]),
            authority_reference=str(payload["authority_reference"]),
            evidence_refs=tuple(str(item) for item in evidence_refs),
            resolutions=resolutions,
        )

    if operation == CONTROL_LEARNED_CAPABILITY_CANDIDATE_REVIEW_SUBMIT:
        _strict_keys(
            payload,
            allowed={
                "source_set_hash",
                "source_capability_candidate_grounding_resolution_id",
                "authority_kind",
                "authority_reference",
                "evidence_refs",
                "reviews",
            },
            required={
                "source_set_hash",
                "source_capability_candidate_grounding_resolution_id",
                "authority_kind",
                "authority_reference",
                "evidence_refs",
                "reviews",
            },
        )
        service = self._learned_capability_grounding_verification_service
        if service is None:
            raise RuntimeError("RESIDENT_LEARNED_CAPABILITY_GROUNDING_VERIFICATION_UNAVAILABLE")
        evidence_refs = payload.get("evidence_refs")
        if not isinstance(evidence_refs, (list, tuple)) or any(not isinstance(item, str) for item in evidence_refs):
            raise ValueError("evidence_refs must be an array of strings")
        reviews = _as_mapping(payload.get("reviews"), name="reviews")
        result = service.submit_review(
            source_set_hash=str(payload["source_set_hash"]),
            source_capability_candidate_grounding_resolution_id=str(
                payload["source_capability_candidate_grounding_resolution_id"]
            ),
            authority_kind=str(payload["authority_kind"]),
            authority_reference=str(payload["authority_reference"]),
            evidence_refs=tuple(str(item) for item in evidence_refs),
            reviews=reviews,
        )
        binding = dict(result.get("binding") or {}) if isinstance(result, Mapping) else {}
        binding_id = str(binding.get("capability_candidate_verified_evidence_binding_id", "") or "")
        source_refs = [
            _activity_safe_ref("source-set", str(payload["source_set_hash"])),
            _activity_safe_ref(
                "grounding-resolution",
                str(payload["source_capability_candidate_grounding_resolution_id"]),
            ),
        ]
        source_refs.extend(_activity_safe_ref("evidence", str(item)) for item in evidence_refs if str(item))
        self._activity_append(
            event_key=f"human-review:learned-capability:{binding_id or _activity_safe_hash(result)}",
            event_type=EVENT_HUMAN_REVIEW_COMMITTED,
            subject_ref=_activity_safe_ref(
                "verified-evidence-binding",
                binding_id or str(payload["source_capability_candidate_grounding_resolution_id"]),
            ),
            subject_hash=str(result.get("hd10d_projection_hash", "") or "") if isinstance(result, Mapping) else "",
            parent_refs=(
                _activity_safe_ref(
                    "grounding-resolution",
                    str(payload["source_capability_candidate_grounding_resolution_id"]),
                ),
            ),
            source_refs=tuple(source_refs),
            outcome="REVIEW_COMMITTED",
            authority_class=AUTHORITY_EXPLICIT_HUMAN_REVIEW,
        )
        return result

    if operation == CONTROL_LEARNED_CAPABILITY_CANDIDATE_VERIFICATION_ARM:
        _strict_keys(
            payload,
            allowed={
                "source_set_hash",
                "source_capability_candidate_grounding_resolution_id",
                "blueprint_path",
                "blueprint_root",
            },
            required={
                "source_set_hash",
                "source_capability_candidate_grounding_resolution_id",
                "blueprint_path",
            },
        )
        service = self._learned_capability_grounding_verification_service
        if service is None:
            raise RuntimeError("RESIDENT_LEARNED_CAPABILITY_GROUNDING_VERIFICATION_UNAVAILABLE")
        return service.arm_verification(
            source_set_hash=str(payload["source_set_hash"]),
            source_capability_candidate_grounding_resolution_id=str(
                payload["source_capability_candidate_grounding_resolution_id"]
            ),
            blueprint_path=str(payload["blueprint_path"]),
            blueprint_root=(
                str(payload.get("blueprint_root", "") or "").strip() or None
            ),
        )

    if operation == CONTROL_LEARNED_CAPABILITY_CANDIDATE_VERIFICATION_DISARM:
        _strict_keys(payload, allowed={"arm_id"}, required={"arm_id"})
        service = self._learned_capability_grounding_verification_service
        if service is None:
            raise RuntimeError("RESIDENT_LEARNED_CAPABILITY_GROUNDING_VERIFICATION_UNAVAILABLE")
        return service.disarm_verification(arm_id=str(payload["arm_id"]))

    if operation == CONTROL_LEARNED_CAPABILITY_ADMISSION_STATUS:
        _strict_keys(payload, allowed=set())
        service = self._learned_capability_admission_installation_service
        if service is None:
            raise RuntimeError("RESIDENT_LEARNED_CAPABILITY_ADMISSION_INSTALLATION_UNAVAILABLE")
        return service.status()

    if operation == CONTROL_LEARNED_CAPABILITY_PENDING_ADMISSION:
        _strict_keys(payload, allowed={"source_set_hash"})
        service = self._learned_capability_admission_installation_service
        if service is None:
            raise RuntimeError("RESIDENT_LEARNED_CAPABILITY_ADMISSION_INSTALLATION_UNAVAILABLE")
        source_set_hash = str(payload.get("source_set_hash", "") or "").strip() or None
        return service.pending_admission(source_set_hash=source_set_hash)

    if operation == CONTROL_LEARNED_CAPABILITY_ADMISSION_SUBMIT:
        _strict_keys(
            payload,
            allowed={
                "source_set_hash",
                "source_hd10d_projection_hash",
                "source_capability_candidate_verified_evidence_binding_id",
                "decision",
                "authority_kind",
                "authority_reference",
                "evidence_refs",
                "policy_id",
                "policy_revision_or_hash",
                "note",
            },
            required={
                "source_set_hash",
                "source_hd10d_projection_hash",
                "source_capability_candidate_verified_evidence_binding_id",
                "decision",
                "authority_kind",
                "authority_reference",
            },
        )
        service = self._learned_capability_admission_installation_service
        if service is None:
            raise RuntimeError("RESIDENT_LEARNED_CAPABILITY_ADMISSION_INSTALLATION_UNAVAILABLE")
        evidence_refs = payload.get("evidence_refs", [])
        if not isinstance(evidence_refs, (list, tuple)) or any(not isinstance(item, str) for item in evidence_refs):
            raise ValueError("evidence_refs must be an array of strings")
        result = service.submit_admission(
            source_set_hash=str(payload["source_set_hash"]),
            source_hd10d_projection_hash=str(payload["source_hd10d_projection_hash"]),
            source_capability_candidate_verified_evidence_binding_id=str(
                payload["source_capability_candidate_verified_evidence_binding_id"]
            ),
            decision=str(payload["decision"]),
            authority_kind=str(payload["authority_kind"]),
            authority_reference=str(payload["authority_reference"]),
            evidence_refs=tuple(str(item) for item in evidence_refs),
            policy_id=str(payload.get("policy_id", "") or ""),
            policy_revision_or_hash=str(payload.get("policy_revision_or_hash", "") or ""),
            note=str(payload.get("note", "") or ""),
        )
        admission = dict(result.get("admission") or {}) if isinstance(result, Mapping) else {}
        capability_id = str(admission.get("capability_id", "") or "")
        admission_id = str(admission.get("admission_id", "") or "")
        subject = _activity_safe_ref("capability", capability_id) if capability_id else _activity_safe_ref("admission", admission_id or str(payload["source_capability_candidate_verified_evidence_binding_id"]))
        source_refs = [
            _activity_safe_ref("source-set", str(payload["source_set_hash"])),
            _activity_safe_ref("binding", str(payload["source_capability_candidate_verified_evidence_binding_id"])),
            _activity_safe_ref("hd10d", str(payload["source_hd10d_projection_hash"])),
        ]
        source_refs.extend(_activity_safe_ref("evidence", str(item)) for item in evidence_refs if str(item))
        self._activity_append(
            event_key=f"capability-admission:{admission_id or _activity_safe_hash(result)}",
            event_type=EVENT_CAPABILITY_ADMISSION_COMMITTED,
            subject_ref=subject,
            subject_revision=str(admission.get("learned_capability_revision", "") or ""),
            subject_hash=str(admission.get("hd11a_projection_hash", "") or admission.get("hd10e_projection_hash", "") or ""),
            parent_refs=((_activity_safe_ref("admission", admission_id),) if admission_id else ()),
            source_refs=tuple(source_refs),
            outcome=str(admission.get("decision", payload["decision"])),
            authority_class=AUTHORITY_EXPLICIT_HUMAN_ADMISSION,
        )
        return result

    return UNHANDLED
