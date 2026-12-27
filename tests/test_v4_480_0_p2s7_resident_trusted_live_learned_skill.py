from __future__ import annotations

import ast
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
import time

import pytest

from automation_studio.blueprint_runtime_product import (
    RuntimeServiceBundle,
    compile_saved_blueprint_product,
)
from automation_studio.blueprint_v2 import (
    BlueprintInterfaceBinding,
    BlueprintInterfaceDefinition,
    BlueprintInterfacePort,
    BlueprintV2Edge,
    BlueprintV2Node,
    BlueprintV2Project,
    BlueprintV2Resource,
    assign_new_project_editing_identity,
    save_blueprint_v2,
)
from automation_studio.brain_action_closed_loop import ACTION_ROUTE_OWNER
from automation_studio.brain_task_session import BrainTaskKernel, BrainTaskWorkItem
from automation_studio.canonical_application_run_service import (
    APPLICATION_MODE_APPROVED_REAL_INPUT,
    CanonicalApplicationRunRequest,
    CanonicalApplicationRunService,
)
from automation_studio.learned_behavior_library import (
    LearnedBehaviorLibraryManifestAsset,
    LearnedBehaviorLibraryRepository,
)
from automation_studio.learned_capability_manifest import (
    build_promoted_learned_capability_manifest,
    manifest_path_for_blueprint,
    save_learned_capability_manifest,
)
from automation_studio.learned_capability_registry import LearnedCapabilityRegistryRepository
from automation_studio.player1_physical_activity import (
    STATE_IDLE,
    Player1PhysicalActivityService,
)
from automation_studio.product_window_target_binding import ResolvedRuntimeWindowLease
from automation_studio.project_capability_authoring import derive_current_capability_export
from automation_studio.resident_player2_live_execution import (
    ResidentPlayer2LiveExecutionError,
    ResidentPlayer2LiveExecutionMaterializer,
    ResidentTrustedLivePlayer2ActionHandoffService,
    p2s7_live_execution_authority_facts,
)
from automation_studio.services.input_service import InputBackend, InputResult, InputService


ROOT = Path(__file__).resolve().parents[1]
TEST_ATOMIC_BACKEND_ID = "bound_foreground_pyautogui"


class _Clock:
    def __init__(self) -> None:
        # Existing atomic-input authorization uses a monotonic millisecond
        # validity window. Keep the injected input_now_ms in that same domain.
        self.value = int(time.monotonic() * 1000)

    def __call__(self) -> int:
        return int(self.value)

    def advance(self, ms: int) -> None:
        self.value += int(ms)


class _ActivityBackend:
    supported = True

    def __init__(self) -> None:
        self.physical = None
        self.injected = None

    def start(self, physical_callback, injected_callback) -> bool:
        self.physical = physical_callback
        self.injected = injected_callback
        return True

    def close(self, *, timeout_s: float = 1.0) -> None:
        return None

    def diagnostics(self) -> dict:
        return {
            "backend": "p2s7_test_activity",
            "supported": True,
            "ready": True,
            "keyboard_hook_installed": True,
            "mouse_hook_installed": True,
            "hook_thread_alive": True,
            "noninjected_only_for_player1": True,
        }


class _FakeInputBackend(InputBackend):
    name = "bound_foreground_pyautogui"
    def __init__(self) -> None:
        self.requests = []
        self._catalog = InputService()

    def execute(self, request):
        self.requests.append(request)
        return InputResult(
            ok=True,
            action=str(getattr(request, "action", "") or ""),
            backend=str(getattr(request, "backend", "") or ""),
            target_mode=str(getattr(request, "target_mode", "") or ""),
            coordinate_space=str(getattr(request, "coordinate_space", "") or ""),
            key=str(getattr(request, "key", "") or ""),
            hwnd=int(getattr(request, "hwnd", 0) or 0),
            window_title=str(getattr(request, "window_title", "") or ""),
            dry_run=False,
            requires_foreground=True,
            foreground_activated=True,
            safety_confirmed=True,
            real_input_enabled=True,
            output_backend_v1=True,
            metadata={"p2s7_fake_real_dispatch": True},
        )



class _FakeInputService(InputService):
    def __init__(self) -> None:
        super().__init__()
        recording_backend = _FakeInputBackend()
        self.register_backend(recording_backend)
        self.requests = recording_backend.requests

class _FakeWindowService:
    is_windows = True

    def is_window_minimized(self, _hwnd: int) -> bool:
        return False


def _file_sha(path: Path) -> str:
    return "sha256:" + sha256(path.read_bytes()).hexdigest()


def _atomic_skill_project() -> BlueprintV2Project:
    capability_id = "capability.p2s7.atomic.open_menu"
    project = BlueprintV2Project(
        name="Open Menu Atomic Reusable Skill",
        entry_node="press_menu",
        nodes=[
            BlueprintV2Node(
                id="press_menu",
                spec="input.key_press",
                params={"key": "f1", "duration": 0.02},
            ),
            BlueprintV2Node(
                id="output_transport_node",
                spec="resource.output_transport",
                params={"resource_id": "p2s7_output_transport"},
            ),
        ],
        edges=[
            BlueprintV2Edge(
                id="r_output_press_menu",
                kind="resource",
                src_node="output_transport_node",
                src_port="output_transport",
                dst_node="press_menu",
                dst_port="output_transport",
            )
        ],
        resources=[
            BlueprintV2Resource(
                id="p2s7_output_transport",
                resource_type="output_transport",
                name="P2S7 Explicit Atomic OutputTransport",
                value={
                    "schema": "output_transport_resource_v0_1",
                    "transport_id": "transport:p2s7-atomic-open-menu",
                    "backend_id": TEST_ATOMIC_BACKEND_ID,
                    "enabled": True,
                    "fallback_policy": "none",
                    "settings": {
                        "foreground_activation_mode": "if_needed",
                        "foreground_settle_ms": 50,
                        "post_action_pause_ms": 0,
                    },
                    "resource_revision": "rev-0001",
                },
                note="Historical fixture updated to the OutputTransport sole-authority contract.",
            )
        ],
        blueprint_interface=BlueprintInterfaceDefinition(
            interface_id=f"interface.{capability_id}",
            definition_document_id=f"definition.{capability_id}",
            revision_or_hash=f"sha256:{capability_id}-interface-v1",
            ports=[
                BlueprintInterfacePort("start", "Start", "input", "exec", "exec", required=True),
                BlueprintInterfacePort("completed", "Completed", "output", "exec", "exec"),
            ],
            bindings=[
                BlueprintInterfaceBinding("start", "press_menu", "exec_in"),
                BlueprintInterfaceBinding("completed", "press_menu", "success"),
            ],
        ),
        settings={"real_input": False, "dry_run": True},
        meta={"p2s7_validation": True},
    )
    assign_new_project_editing_identity(project)
    export = derive_current_capability_export(project, capability_id=capability_id)
    export.display_name = "Open Menu Atomic Reusable Skill"
    export.description = "One exact atomic keypress for P2S7 trusted-live validation."
    export.metadata = {
        "capability_tags": ["open_menu", "player2_reusable"],
        "role_tags": ["resident_action"],
        "side_effect_policy": "INPUT",
    }
    project.project_capability_exports = [export]
    return project


def _register_atomic_skill(library: LearnedBehaviorLibraryRepository) -> None:
    capability_id = "capability.p2s7.atomic.open_menu"
    target = library.assets_dir / "p2s7_atomic_open_menu" / "capability.blueprint_v2.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    project = _atomic_skill_project()
    save_blueprint_v2(project, target)
    blueprint_sha = _file_sha(target)
    manifest = build_promoted_learned_capability_manifest(
        project=project,
        blueprint_path=target,
        capability_id=capability_id,
        behavior_revision_id="behavior.capability.p2s7.atomic.open_menu",
        learning_scope_id="scope.p2s7",
        goal_id="goal.open_menu",
        environment_contract={
            "contract_id": "environment.p2s7",
            "allowed_goal_intents": ["open_menu"],
            "allowed_side_effect_policies": ["INPUT"],
            "composition_family": "resident_player2_action",
            "action_affordance": {"semantic_action": "open_menu"},
            "verification": {
                "scene_path": "facts.open_menu.ok",
                "operator": "truthy",
                "expected": True,
            },
        },
        source_blueprint_sha256=blueprint_sha,
        source_behavior_definition_digest=(
            "sha256:" + sha256(capability_id.encode("utf-8")).hexdigest()
        ),
        source_catalog_revision="catalog.p2s7",
        promotion_policy_id="p2s7.fixture",
        evidence_ids=("evidence.p2s7.atomic",),
        created_at_ms=1,
    )
    manifest_path = manifest_path_for_blueprint(target)
    save_learned_capability_manifest(manifest, manifest_path)
    result = library.register_manifest_assets(
        [
            LearnedBehaviorLibraryManifestAsset(
                membership_revision_id="membership.capability.p2s7.atomic.open_menu",
                capability_id=capability_id,
                learned_capability_revision=manifest.revision,
                learned_capability_content_hash=manifest.content_hash,
                asset_path=str(target),
                manifest_path=str(manifest_path),
                blueprint_sha256=blueprint_sha,
                manifest_sha256=_file_sha(manifest_path),
                source_kind="p2s7_fixture",
                source_reference="fixture:p2s7_atomic_open_menu",
                evidence_ids=("evidence.p2s7.atomic",),
                membership_policy_id="p2s7.fixture",
            )
        ]
    )
    assert result.ok is True


class _FreshScene:
    def __init__(self, clock: _Clock) -> None:
        self.clock = clock
        self.calls = 0

    def __call__(self):
        self.calls += 1
        frame = f"frame_p2s7_{self.calls:03d}"
        return {
            "ok": True,
            "reason": "P2S7_TEST_FRESH_SCENE",
            "scene_state": {
                "schema": "p2s7_scene_v0_1",
                "frame_id": frame,
                "observed_at_ms": self.clock(),
                "semantic_action": "open_menu",
                "facts": {
                    "recommended_semantic_action": "open_menu",
                    "current_need": "open_menu",
                    "open_menu": {"ok": True},
                },
                "perception": {
                    "frame_manifest": {
                        "frame_id": frame,
                        "captured_at_monotonic": float(700 + self.calls),
                        "materialization_id": "p2s7_fixture",
                        "source_generation": 1,
                        "backend_generation": 1,
                        "device_generation": 1,
                        "window_generation": 1,
                        "coordinate_space": "toy_state",
                    }
                },
            },
        }


def _window_authority():
    lease = ResolvedRuntimeWindowLease(
        lease_id="lease.p2s7.primary",
        profile_id="profile.p2s7.primary",
        profile_content_hash="sha256:" + ("1" * 64),
        binding_generation=1,
        window_generation=1,
        resolved_at_ms=1,
        resolved_hwnd=424242,
        process_id=8080,
        current_title="P2S7 Fake Game Window",
        window_class="P2S7FakeWindow",
        process_executable="p2s7-fake-game.exe",
        client_rect={"left": 10, "top": 10, "right": 810, "bottom": 610, "width": 800, "height": 600},
        window_rect={"left": 0, "top": 0, "right": 820, "bottom": 640, "width": 820, "height": 640},
        dpi=96,
    )
    info = SimpleNamespace(
        hwnd=lease.resolved_hwnd,
        process_id=lease.process_id,
        title=lease.current_title,
        class_name=lease.window_class,
        process_executable=lease.process_executable,
        client_rect=SimpleNamespace(width=800, height=600),
    )

    def provider(role: str):
        assert role == "primary"
        return lease

    def validator(candidate):
        assert candidate.lease_id == lease.lease_id
        return info

    return lease, provider, validator


def _add_work(session, clock: _Clock) -> BrainTaskWorkItem:
    work = BrainTaskWorkItem(
        work_ref="brain.work.p2s7.1",
        work_kind="ACTION_PROPOSAL",
        route_ticket_id="route.ticket.p2s7.1",
        route_owner=ACTION_ROUTE_OWNER,
        route_effect="ACTION_PROPOSAL_CANDIDATE",
        source_turn_id="turn.p2s7.1",
        summary="Use the learned open-menu Player-2 skill.",
        subject_ref="goal:p2s7:play",
        candidate_ref="candidate.p2s7.1",
        provider_id="fixture.p2s7",
        model_id="fixture",
        evidence_refs=("evidence.p2s7.1",),
        constraint_refs=(),
        created_at_ms=clock(),
        arguments={},
    )
    session.outstanding_work[work.work_ref] = work
    return work


def _fixture(tmp_path: Path, *, live_permission: bool, application_run_owner=None):
    clock = _Clock()
    backend = _ActivityBackend()
    activity = Player1PhysicalActivityService(
        quiet_period_ms=250,
        now_ms=clock,
        backend=backend,
    )
    activity.start()
    clock.advance(251)
    assert activity.snapshot().state == STATE_IDLE

    library = LearnedBehaviorLibraryRepository(tmp_path / "library")
    _register_atomic_skill(library)
    registry = LearnedCapabilityRegistryRepository(
        library.root,
        library_repository=library,
    )
    registry.synchronize()

    _lease, provider, validator = _window_authority()
    live = ResidentPlayer2LiveExecutionMaterializer(
        session_permission=live_permission,
        window_target_lease_provider=provider,
        window_target_lease_validator=validator,
    )
    scene = _FreshScene(clock)
    handoff = ResidentTrustedLivePlayer2ActionHandoffService(
        registry,
        scene,
        activity,
        live,
        max_turns_per_session=8,
        application_run_owner=application_run_owner or CanonicalApplicationRunService(),
    )
    kernel = BrainTaskKernel()
    session = kernel.create_session(
        session_id="brain.task.session.p2s7",
        goal_ref="goal:p2s7:play",
        goal_summary="Use admitted learned Player-2 skills under product-owned live authority.",
        constraints=("Current scene and process-session permission are required.",),
        now_ms=clock(),
    )
    return clock, activity, live, scene, handoff, kernel, session


def test_p2s7_atomic_authorization_uses_injected_runtime_clock_domain(tmp_path: Path) -> None:
    target = tmp_path / "clock_domain_atomic.blueprint_v2.json"
    project = _atomic_skill_project()
    save_blueprint_v2(project, target)
    compiled = compile_saved_blueprint_product(target)

    injected_now = 123_456_789
    services = RuntimeServiceBundle(input_now_ms=lambda: injected_now)
    request = CanonicalApplicationRunRequest(
        project_path=target,
        execution_mode=APPLICATION_MODE_APPROVED_REAL_INPUT,
        operator_confirmed_real_input=True,
        emergency_stop_armed=True,
        human_takeover_priority=True,
        requested_run_id="run.p2s7.clock_domain",
        source_surface="p2s7_clock_domain_regression",
    )
    updated = CanonicalApplicationRunService._apply_run_scoped_atomic_authorization(
        request,
        compiled=compiled,
        run_id="run.p2s7.clock_domain",
        services=services,
    )
    authorization = updated.atomic_input_authorization
    assert authorization is not None
    assert authorization.issued_at_ms == injected_now
    assert authorization.expires_at_ms == injected_now + 30_000


def test_p2s7_live_input_is_disabled_by_default_and_brain_cannot_override() -> None:
    _lease, provider, validator = _window_authority()
    live = ResidentPlayer2LiveExecutionMaterializer(
        session_permission=False,
        window_target_lease_provider=provider,
        window_target_lease_validator=validator,
    )
    assert live.execution_settings() == {
        "real_input": False,
        "dry_run": True,
        "supervised_broad_desktop": False,
    }
    diag = live.diagnostics()
    assert diag["session_permission"] is False
    assert diag["default_live_input_enabled"] is False
    assert diag["brain_permission_authority"] is False


def test_p2s7_explicit_session_permission_executes_atomic_learned_skill_through_existing_product(tmp_path: Path) -> None:
    clock, _activity, live, scene, handoff, kernel, session = _fixture(
        tmp_path,
        live_permission=True,
    )
    fake_input = _FakeInputService()
    fake_window = _FakeWindowService()
    services = RuntimeServiceBundle(
        input_service=fake_input,
        input_window_service=fake_window,
        capture_window_service=fake_window,
        input_now_ms=clock,
        input_sleep_fn=lambda _seconds: None,
    )
    work = _add_work(session, clock)

    result = handoff.consume(
        kernel,
        session_id=session.session_id,
        work_ref=work.work_ref,
        services=services,
        now_ms=clock(),
        max_candidates=8,
        max_steps=20,
        run_timeout_ms=5_000,
    )

    assert result.executed is True
    assert result.status == "EXECUTED_CLEAN"
    assert len(fake_input.requests) == 1
    request = fake_input.requests[0]
    assert request.action == "key_press"
    assert request.key == "f1"
    assert request.backend == TEST_ATOMIC_BACKEND_ID
    assert request.real_input_enabled is True
    assert request.safety_confirmed is True
    assert result.p2s4_outcome is not None
    assert result.p2s4_outcome.player2_outcome is not None
    turn = result.p2s4_outcome.player2_outcome.turn
    assert turn is not None
    assert turn.dispatch.plan.selected_display_name == "Open Menu Atomic Reusable Skill"
    assert handoff.physical_hid_input_ownership.clean is True
    assert scene.calls == 1

    live_diag = live.diagnostics()
    assert live_diag["session_permission"] is True
    assert live_diag["application_run_owner_required"] is True
    assert result.p2s4_outcome.player2_outcome.turn.dispatch.be5_result.terminal_cleanup_receipt["cleanup_complete"] is True
    assert live_diag["fallback_present"] is False


def test_p2s7_caller_cannot_smuggle_live_execution_settings_when_session_permission_is_off(tmp_path: Path) -> None:
    clock, _activity, _live, _scene, handoff, kernel, session = _fixture(
        tmp_path,
        live_permission=False,
    )
    work = _add_work(session, clock)
    with pytest.raises(
        ResidentPlayer2LiveExecutionError,
        match="P2S7_CALLER_LIVE_EXECUTION_SETTING_OVERRIDE_FORBIDDEN",
    ):
        handoff.consume(
            kernel,
            session_id=session.session_id,
            work_ref=work.work_ref,
            execution_settings={"real_input": True},
            now_ms=clock(),
        )
    assert session.outstanding_work[work.work_ref].status == "PENDING"
    assert handoff.physical_hid_input_ownership.clean is True


def test_p2s7_compiled_materializer_is_service_only_and_does_not_add_second_runner_or_input_truth() -> None:
    facts = p2s7_live_execution_authority_facts()
    assert facts["explicit_process_session_permission_required"] is True
    assert facts["default_live_input_enabled"] is False
    assert facts["brain_cannot_grant_permission"] is True
    assert facts["saved_blueprint_policy_is_authority"] is True
    assert facts["product_window_target_authority_reused"] is True
    assert facts["desktop_actuation_product_reused"] is True
    assert facts["second_input_truth"] is False
    assert facts["second_runtime"] is False
    assert facts["second_runner"] is False
    assert facts["hidden_fallback"] is False

    runtime_source = (ROOT / "automation_studio" / "blueprint_runtime_product.py").read_text(
        encoding="utf-8"
    )
    assert "compiled_actuation_service_materializer" in runtime_source
    assert "run_minimal_runtime_plan(" in runtime_source

    live_source = (ROOT / "automation_studio" / "resident_player2_live_execution.py").read_text(
        encoding="utf-8"
    )
    tree = ast.parse(live_source)
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
        elif isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
    assert "automation_studio.runtime_plan.runner" not in imported
    assert "automation_studio.services.input_service" not in imported
    assert "automation_studio.desktop_actuation_product" not in imported


def test_p2s7_resident_product_cli_permission_is_explicit_and_default_off() -> None:
    source = (ROOT / "automation_studio" / "resident_product_process.py").read_text(
        encoding="utf-8"
    )
    assert '"--player2-live-input"' in source
    assert "action=\"store_true\"" in source
    assert "player2_live_input_enabled: bool = False" in source
    assert "session_permission=bool(player2_live_input_enabled)" in source
    assert (
        "ResidentTrustedLivePlayer2ActionHandoffService(" in source
        or "ResidentSingleCapturePlayer2ActionHandoffService(" in source
    )
