from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping

from automation_studio.approved_model_runtime_product import (
    MODEL_STACK_OBSERVER_EXECUTION_CANONICAL,
    MODEL_STACK_RESIDENCY_CANONICAL,
    materialize_approved_model_runtime,
    validate_approved_model_runtime_dependencies,
    retain_approved_model_dependency_validator,
)
from automation_studio.capture_backend_product import materialize_capture_backend_product
from automation_studio.product_window_target_binding import ResolvedRuntimeWindowLease

READ_ONLY_PERCEPTION_PRODUCT_SCHEMA = "read_only_perception_product_v0_1"
READ_ONLY_PERCEPTION_PRODUCT_CONTRACT = (
    "shared_saved_blueprint_approved_model_then_capture_perception_materialization_"
    "no_runner_no_input_authority_v0_1"
)


@dataclass
class ReadOnlyPerceptionProductRuntime:
    """One shared product composition for read-only perception resources.

    The object owns no Runner or input authority.  It simply keeps the approved
    model runtime (when declared by the Saved Blueprint) and the existing capture /
    UnifiedPerception runtime together so long-lived Resident observation and the
    canonical product host cannot drift into separate materialization recipes.
    """

    capture_runtime: Any | None
    model_runtime: Any | None
    closed: bool = False
    close_errors: list[str] = field(default_factory=list)
    source_blueprint_path: Path | None = None
    _artifact_signatures: dict[Path, tuple[int, ...]] = field(default_factory=dict, repr=False)

    def validate_observation_dependencies(self) -> None:
        if self.model_runtime is None:
            return
        if self.source_blueprint_path is None:
            raise RuntimeError("MODEL_RUNTIME_SOURCE_IDENTITY_REQUIRED")
        validate_approved_model_runtime_dependencies(
            self.model_runtime, source_blueprint_path=self.source_blueprint_path,
            artifact_signatures=self._artifact_signatures,
        )

    def retain_dependency_validator(self) -> Callable[[], None]:
        if self.model_runtime is None or self.source_blueprint_path is None:
            raise ValueError("OBSERVATION_MODEL_DEPENDENCY_REQUIRED")
        validate_model = retain_approved_model_dependency_validator(self.model_runtime,
            source_blueprint_path=self.source_blueprint_path, artifact_signatures=self._artifact_signatures)
        session = self.scene_source.capture_session
        fields = ("source_generation", "backend_generation", "device_generation", "window_generation")
        generations = tuple(getattr(session, key) for key in fields)

        def validate():
            validate_model()
            if tuple(getattr(session, key) for key in fields) != generations:
                raise ValueError("CAPTURE_SOURCE_GENERATION_MISMATCH")
        return validate

    @property
    def observer_registry(self) -> Any | None:
        return getattr(self.model_runtime, "observer_registry", None)

    @property
    def scene_source(self) -> Any | None:
        return getattr(self.capture_runtime, "scene_source", None)

    @property
    def scene_state_provider(self) -> Any | None:
        return getattr(self.capture_runtime, "scene_state_provider", None)

    @property
    def observation_barrier_awaiter(self) -> Any | None:
        return getattr(self.capture_runtime, "observation_barrier_awaiter", None)

    @property
    def latest_scene_state_peek(self) -> Any | None:
        return getattr(self.capture_runtime, "latest_scene_state_peek", None)

    @property
    def scene_state_prefetcher(self) -> Any | None:
        return getattr(self.capture_runtime, "scene_state_prefetcher", None)

    def materialization_fact(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        fact: dict[str, Any] = {
            "schema": READ_ONLY_PERCEPTION_PRODUCT_SCHEMA,
            "contract": READ_ONLY_PERCEPTION_PRODUCT_CONTRACT,
            "capture_runtime_present": self.capture_runtime is not None,
            "approved_model_runtime_present": self.model_runtime is not None,
            "runner_authority": False,
            "input_authority": False,
            "second_capture_producer": False,
        }
        child = getattr(self.capture_runtime, "materialization_fact", None)
        if callable(child):
            try:
                value = child(*args, **kwargs)
            except TypeError:
                value = child()
            if isinstance(value, Mapping):
                fact.update(dict(value))
                fact["shared_read_only_perception_contract"] = READ_ONLY_PERCEPTION_PRODUCT_CONTRACT
                fact["approved_model_runtime_present"] = self.model_runtime is not None
                fact["runner_authority"] = False
                fact["input_authority"] = False
                fact["second_capture_producer"] = False
        return fact

    @staticmethod
    def _child_summary(runtime: Any | None) -> dict[str, Any]:
        if runtime is None:
            return {}
        summary = getattr(runtime, "summary", None)
        if not callable(summary):
            return {}
        value = summary()
        return dict(value) if isinstance(value, Mapping) else {}

    def close(self, reason: str = "read_only_perception_product_close") -> None:
        if self.closed:
            return
        self.closed = True
        errors: list[str] = []
        # Stop capture / observer activity before tearing down model sessions.
        for name, runtime in (("capture", self.capture_runtime), ("model", self.model_runtime)):
            if runtime is None:
                continue
            close = getattr(runtime, "close", None)
            if not callable(close):
                continue
            try:
                try:
                    close(reason)
                except TypeError:
                    close()
            except Exception as exc:  # cleanup must continue to the other child
                errors.append(f"{name}:{type(exc).__name__}:{exc}")
        self.close_errors.extend(errors)
        if errors:
            raise RuntimeError("READ_ONLY_PERCEPTION_CLOSE_FAILED:" + "|".join(errors))

    def summary(self) -> dict[str, Any]:
        capture_summary = self._child_summary(self.capture_runtime)
        model_summary = self._child_summary(self.model_runtime)
        # Preserve the established capture-runtime summary surface for Resident
        # diagnostics while adding explicit composition metadata.  This keeps
        # callers source-compatible without reviving a second materializer.
        return {
            **capture_summary,
            "shared_read_only_perception_schema": READ_ONLY_PERCEPTION_PRODUCT_SCHEMA,
            "shared_read_only_perception_contract": READ_ONLY_PERCEPTION_PRODUCT_CONTRACT,
            "capture_runtime_present": self.capture_runtime is not None,
            "approved_model_runtime_present": self.model_runtime is not None,
            "approved_model_runtime": model_summary,
            "closed": bool(self.closed),
            "close_errors": list(self.close_errors),
            "runner_authority": False,
            "input_authority": False,
            "second_capture_producer": False,
        }


def materialize_read_only_perception_product(
    project: Any,
    plan: Any,
    *,
    source_blueprint_path: str | Path,
    run_id: str,
    external_scene_state_provider_present: bool = False,
    window_service: Any | None = None,
    windows_capture_module: Any | None = None,
    mss_provider: Any | None = None,
    telemetry_clock_ns: Any | None = None,
    product_clock: Callable[[], float] | None = None,
    observer_registry: Any | None = None,
    ocr_backend_registry: Any | None = None,
    capture_provider_registry: Any | None = None,
    capture_diagnostics_observer: Any | None = None,
    frame_data_plane_publisher: Any | None = None,
    scene_state_projection_observer: Any | None = None,
    perception_diagnostics_observer: Any | None = None,
    observer_activation_context_provider: Any | None = None,
    persistent_yolo_session_factory: Any | None = None,
    model_stack_observer_execution_mode: str = MODEL_STACK_OBSERVER_EXECUTION_CANONICAL,
    model_stack_residency_mode: str = MODEL_STACK_RESIDENCY_CANONICAL,
    window_target_lease_provider: Callable[[str], ResolvedRuntimeWindowLease] | None = None,
    window_target_lease_validator: Callable[[ResolvedRuntimeWindowLease], Any] | None = None,
) -> ReadOnlyPerceptionProductRuntime:
    """Materialize the canonical read-only perception resource stack once.

    `observer_registry` remains an explicit host override for tests / approved
    host integrations.  When omitted, a Saved Blueprint ModelResource is
    materialized first and its frozen registry is injected into CaptureBackend.
    """

    model_runtime = None
    capture_runtime = None
    try:
        model_runtime = materialize_approved_model_runtime(
            project,
            plan,
            source_blueprint_path=source_blueprint_path,
            external_scene_state_provider_present=bool(external_scene_state_provider_present),
            persistent_yolo_session_factory=persistent_yolo_session_factory,
            ocr_backend_registry=ocr_backend_registry,
            model_stack_observer_execution_mode=model_stack_observer_execution_mode,
            model_stack_residency_mode=model_stack_residency_mode,
        )
        if not external_scene_state_provider_present:
            effective_registry = observer_registry
            if effective_registry is None and model_runtime is not None:
                effective_registry = getattr(model_runtime, "observer_registry", None)
            capture_runtime = materialize_capture_backend_product(
                plan,
                run_id=str(run_id or "read_only_perception_product"),
                window_service=window_service,
                windows_capture_module=windows_capture_module,
                mss_provider=mss_provider,
                telemetry_clock_ns=telemetry_clock_ns,
                product_clock=product_clock,
                observer_registry=effective_registry,
                ocr_backend_registry=ocr_backend_registry,
                capture_provider_registry=capture_provider_registry,
                capture_diagnostics_observer=capture_diagnostics_observer,
                frame_data_plane_publisher=frame_data_plane_publisher,
                scene_state_projection_observer=scene_state_projection_observer,
                perception_diagnostics_observer=perception_diagnostics_observer,
                observer_activation_context_provider=observer_activation_context_provider,
                window_target_lease_provider=window_target_lease_provider,
                window_target_lease_validator=window_target_lease_validator,
            )
        runtime = ReadOnlyPerceptionProductRuntime(
            capture_runtime=capture_runtime,
            model_runtime=model_runtime,
            source_blueprint_path=Path(source_blueprint_path).resolve(),
        )
        source = runtime.scene_source
        if source is not None:
            validate_target = source.observation_commit_validator

            def validate_commit() -> None:
                if validate_target is not None:
                    validate_target()
                runtime.validate_observation_dependencies()

            # Reuse the existing dependency proofs at the transaction boundary,
            # not merely before/after returning an already committed SceneState.
            source.observation_commit_validator = validate_commit
        return runtime
    except Exception:
        # Materialization is transactional: if capture construction fails after a
        # model session was admitted, close the model before propagating failure.
        if capture_runtime is not None:
            try:
                capture_runtime.close()
            except Exception:
                pass
        if model_runtime is not None:
            try:
                model_runtime.close()
            except Exception:
                pass
        raise


__all__ = [
    "READ_ONLY_PERCEPTION_PRODUCT_SCHEMA",
    "READ_ONLY_PERCEPTION_PRODUCT_CONTRACT",
    "ReadOnlyPerceptionProductRuntime",
    "materialize_read_only_perception_product",
]
