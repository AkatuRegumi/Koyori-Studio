from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from automation_studio.resident_environment_context import (
    OBSERVATION_MODE_LOW_FREQUENCY,
    OBSERVATION_MODE_ON_DEMAND,
    ResidentEnvironmentContext,
)
from automation_studio.runtime_model_admission_product import (
    inspect_runtime_model_admission_context,
    submit_runtime_model_admission,
)
from automation_studio.scene_state_postcondition_verification import read_scene_path
from automation_studio.unified_perception import APPROVED_RGB_LINEAR_MODEL_OBSERVER
from automation_studio.semantic_observation_product_contract import (
    inspect_semantic_observation_facts,
    refresh_semantic_observation_projection,
)
from test_product_window_target_binding_wb4 import _StaticProvider, _MutableWindowService, _window, _wait_until
from test_v4357_rm2_runtime_model_admission_enforcement import (
    _copy_rm2_fixture, _admit_all,
)


def _project(tmp_path: Path, semantic_path: str) -> Path:
    import json
    import hashlib

    target = _copy_rm2_fixture(tmp_path)
    payload = json.loads(target.read_text(encoding="utf-8"))
    profile = next(r for r in payload["resources"] if r["resource_type"] == "observer_profile")
    profile["value"]["observers"][0]["observer_type"] = APPROVED_RGB_LINEAR_MODEL_OBSERVER
    profile["value"]["observers"][0]["params"] = {}
    profile["value"]["observers"][0]["output"] = {
        "kind": "presence_flag", "scene_path": semantic_path, "present_value": True,
    }
    metadata = next(r for r in payload["resources"] if r["resource_type"] == "model_resource")["value"]
    artifact = tmp_path / "models" / "layer6a_fake_yolo.pt"
    artifact.write_text(json.dumps({
        "schema": "approved_rgb_linear_classifier_model_v0_1",
        "model_id": metadata["model_resource_id"], "weights": [0, 0, 0],
        "bias": 1, "threshold": 0.5,
    }), encoding="utf-8")
    metadata["compatible_observer_types"] = [APPROVED_RGB_LINEAR_MODEL_OBSERVER]
    metadata["artifact_descriptor"] = {
        "kind": "approved_rgb_linear_classifier_artifact_v0_1",
        "path": "models/layer6a_fake_yolo.pt", "sha256": hashlib.sha256(artifact.read_bytes()).hexdigest(),
    }
    target.write_text(json.dumps(payload), encoding="utf-8")
    _admit_all(target)
    return target


def _revoke(target: Path) -> None:
    context = inspect_runtime_model_admission_context(target)
    row = context["bindings"][0]
    submit_runtime_model_admission(
        target, action="revoke", observer_profile_id=row["observer_profile_id"],
        observer_id=row["observer_id"],
        expected_target_blueprint_sha256=context["target_blueprint_sha256"],
        expected_model_resource_id=row["model_resource_id"],
        expected_resource_revision=row["resource_revision"],
        expected_artifact_sha256=row["artifact_sha256"],
        expected_admission_revision=row["admission_revision"], reason="explicit test revoke",
    )


@pytest.mark.parametrize("semantic_path", ["ui.panel.open", "facts.alert.active"])
@pytest.mark.parametrize("failure", ["missing", "hash_drift", "revoked", "worker_failure"])
@pytest.mark.parametrize("mode", [OBSERVATION_MODE_ON_DEMAND, OBSERVATION_MODE_LOW_FREQUENCY])
@pytest.mark.parametrize("operation", ["observe_fresh_once", "observe_fresh_with_detached_visual_frame", "detach_visual_frame"])
def test_failed_model_observation_withholds_previous_semantic_truth(
    tmp_path: Path, semantic_path: str, failure: str, mode: str, operation: str,
) -> None:
    target = _project(tmp_path, semantic_path)
    artifact = tmp_path / "models" / "layer6a_fake_yolo.pt"
    original = artifact.read_bytes()
    worker_fails = False
    from automation_studio.approved_model_runtime_product import LoadedRgbLinearModel
    original_infer = LoadedRgbLinearModel.infer
    providers = []

    def infer(model, *args, **kwargs):
        if worker_fails:
            raise RuntimeError("MODEL_WORKER_UNAVAILABLE")
        return original_infer(model, *args, **kwargs)

    def create_provider(*args, **kwargs):
        provider = _StaticProvider()
        providers.append(provider)
        return provider

    service = _MutableWindowService([_window(7357, pid=47357,
        title="Automation Studio V4.253 Approved Model Runtime Toy")])
    with patch.object(LoadedRgbLinearModel, "infer", infer), \
         patch("automation_studio.capture_backend_product.create_explicit_mss_provider", create_provider):
        context = ResidentEnvironmentContext(capture_window_service=service)
        context.configure(mode=mode, source_blueprint_path=target, low_frequency_interval_ms=60_000)
        try:
            if mode == OBSERVATION_MODE_LOW_FREQUENCY:
                _wait_until(lambda: bool(context.snapshot().last_observation))
            initial = context.observe_fresh_once()
            assert initial.ok, context.snapshot().last_error
            assert read_scene_path(initial.scene_state, semantic_path) == (True, True)
            if failure == "missing":
                artifact.unlink()
            elif failure == "hash_drift":
                artifact.write_bytes(b"invalid replacement")
            elif failure == "revoked":
                _revoke(target)
            else:
                worker_fails = True
            failed = getattr(context, operation)()
            if isinstance(failed, tuple):
                assert not failed[1].ok and failed[1].payload == b""
                failed = failed[0]
            assert not failed.ok
            if hasattr(failed, "scene_state"):
                assert failed.scene_state == {}
            else:
                assert failed.payload == b""
            snapshot = context.snapshot()
            assert snapshot.last_observation == {}
            assert snapshot.last_observation_lineage == {}
            assert snapshot.last_error
            projection = inspect_semantic_observation_facts(target, environment=snapshot.to_dict())
            rows = refresh_semantic_observation_projection(projection, snapshot.to_dict())["rows"]
            assert rows and all(not row["authoring_value_available"] for row in rows)
            if mode == OBSERVATION_MODE_ON_DEMAND and operation == "observe_fresh_once":
                from test_v4_500_0_verified_gameplay_skill_binding import _services, _postcondition, CAPABILITY_ID
                from automation_studio.verified_gameplay_skill_binding import VerifiedGameplaySkillBindingError

                skill, body_ref, inbox, host, library, verifier_calls = _services(tmp_path)
                host.observe_environment_fresh_once = context.observe_fresh_once
                with pytest.raises(VerifiedGameplaySkillBindingError, match="PRE_ACTION_SCENE_UNAVAILABLE"):
                    skill.verify(
                        body_action_ref=body_ref, backend_id="targeted_win32_message",
                        capability_id=CAPABILITY_ID, display_name="Generic model-dependent skill",
                        description="Missing dependency admission", goal_intent="bounded_action",
                        expected_postcondition=_postcondition(),
                        required_scene_preconditions=[{"scene_path": semantic_path, "operator": "eq", "expected": True}],
                        operator_confirmed_real_input=True,
                    )
                assert inbox.requests == [] and verifier_calls == []
                assert library.load().state["revision"] == 0
            artifact.write_bytes(original)
            worker_fails = False
            if failure == "revoked":
                _admit_all(target)
            context.configure(mode=mode, source_blueprint_path=target, low_frequency_interval_ms=60_000)
            if mode == OBSERVATION_MODE_LOW_FREQUENCY:
                _wait_until(lambda: bool(context.snapshot().last_observation))
            restored = context.observe_fresh_once()
            assert restored.ok, restored.to_dict()
            assert read_scene_path(restored.scene_state, semantic_path) == (True, True)
        finally:
            context.close()
    assert all(provider.closed for provider in providers)


@pytest.mark.parametrize("failure", ["missing", "hash_drift", "revoked"])
def test_model_invalidated_during_capture_cannot_publish_paired_scene(tmp_path: Path, failure: str) -> None:
    target = _project(tmp_path, "facts.alert.active")
    artifact = tmp_path / "models" / "layer6a_fake_yolo.pt"
    pending = False
    publications = []

    class ChangingProvider(_StaticProvider):
        def capture_frame(self, **kwargs):
            nonlocal pending
            frame = super().capture_frame(**kwargs)
            if pending:
                pending = False
                if failure == "missing":
                    artifact.unlink()
                elif failure == "hash_drift":
                    artifact.write_bytes(b"replacement")
                else:
                    _revoke(target)
            return frame

    service = _MutableWindowService([_window(7357, pid=47357,
        title="Automation Studio V4.253 Approved Model Runtime Toy")])
    with patch("automation_studio.capture_backend_product.create_explicit_mss_provider", side_effect=lambda *args, **kwargs: ChangingProvider()):
        context = ResidentEnvironmentContext(
            capture_window_service=service,
            visual_projection_observer=lambda scene, session: publications.append(scene),
        )
        try:
            context.configure(mode=OBSERVATION_MODE_LOW_FREQUENCY, source_blueprint_path=target,
                low_frequency_interval_ms=60_000)
            _wait_until(lambda: bool(context.snapshot().last_observation))
            with context._session_cycle_lock:
                pass
            count = len(publications)
            pending = True
            observation, visual = context.observe_fresh_with_detached_visual_frame()
            assert not observation.ok and observation.scene_state == {}
            assert not visual.ok and visual.payload == b""
            assert context.snapshot().last_observation == {}
            assert len(publications) == count
        finally:
            context.close()


def test_explicit_failed_provider_result_cannot_commit_as_success() -> None:
    class Runtime:
        scene_state_provider = staticmethod(lambda: {
            "ok": False, "error": "MODEL_WORKER_UNAVAILABLE", "scene_state": {"fresh": True},
        })

    with pytest.raises(RuntimeError, match="MODEL_WORKER_UNAVAILABLE"):
        ResidentEnvironmentContext._observe_runtime(Runtime())


def test_dependency_validation_hashes_unchanged_artifact_once_and_rejects_re_admission_revision(tmp_path: Path) -> None:
    from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
    from automation_studio.approved_model_runtime_product import (
        ApprovedModelRuntimeError, materialize_approved_model_runtime,
        validate_approved_model_runtime_dependencies, _sha256,
    )

    target = _project(tmp_path, "ui.panel.open")
    compiled = compile_saved_blueprint_product(target)
    runtime = materialize_approved_model_runtime(compiled.project, compiled.plan, source_blueprint_path=target)
    signatures = {}
    try:
        with patch("automation_studio.approved_model_runtime_product._sha256", wraps=_sha256) as digest:
            for _ in range(5):
                validate_approved_model_runtime_dependencies(runtime,
                    source_blueprint_path=target, artifact_signatures=signatures)
            # The unchanged model artifact needs one digest. The exact
            # Saved Blueprint admission identity must be rehashed on *every*
            # validation: editing that file cannot inherit the old permission.
            hashed_paths = [call.args[0] for call in digest.call_args_list]
            artifact = runtime.model.artifact_path
            assert hashed_paths.count(artifact) == 1
            assert hashed_paths.count(target) == 5
            assert len(hashed_paths) == 6
        _revoke(target)
        _admit_all(target)
        with pytest.raises(ApprovedModelRuntimeError, match="IDENTITY_MISMATCH"):
            validate_approved_model_runtime_dependencies(runtime,
                source_blueprint_path=target, artifact_signatures=signatures)
    finally:
        runtime.close()


@pytest.mark.parametrize("stack", [False, True])
@pytest.mark.parametrize("failure", ["missing", "hash_drift", "revoked"])
def test_existing_single_and_stack_model_runtimes_share_dependency_validation(tmp_path: Path, stack: bool, failure: str) -> None:
    from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
    from automation_studio.approved_model_runtime_product import (
        ApprovedModelRuntimeError, materialize_approved_model_runtime,
        validate_approved_model_runtime_dependencies,
    )
    from test_v4357_rm2_runtime_model_admission_enforcement import _FakePersistentSession
    from test_layer6b_multi_model_observer_stack_product_closure import _write_layer6b_project

    target = _write_layer6b_project(tmp_path) if stack else _copy_rm2_fixture(tmp_path)
    _admit_all(target)
    compiled = compile_saved_blueprint_product(target)
    runtime = materialize_approved_model_runtime(compiled.project, compiled.plan,
        source_blueprint_path=target, persistent_yolo_session_factory=_FakePersistentSession)
    signatures = {}
    try:
        validate_approved_model_runtime_dependencies(runtime,
            source_blueprint_path=target, artifact_signatures=signatures)
        models = list(runtime.models_by_observer.values()) if stack else [runtime.model]
        if failure == "missing":
            models[-1].artifact_path.unlink()
        elif failure == "hash_drift":
            models[-1].artifact_path.write_bytes(b"drift")
        else:
            _revoke(target)
        expected = {"missing": "ARTIFACT_NOT_FOUND", "hash_drift": "HASH_MISMATCH", "revoked": "ADMISSION_REQUIRED"}[failure]
        with pytest.raises(ApprovedModelRuntimeError, match=expected):
            validate_approved_model_runtime_dependencies(runtime,
                source_blueprint_path=target, artifact_signatures=signatures)
    finally:
        runtime.close()
