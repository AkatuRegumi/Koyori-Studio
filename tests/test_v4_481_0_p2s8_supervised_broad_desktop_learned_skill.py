from __future__ import annotations

from automation_studio.canonical_application_run_service import CanonicalApplicationRunService

import ast
from hashlib import sha256
from pathlib import Path
import time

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
    APPLICATION_MODE_LIVE_AUTO,
    APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
    CanonicalApplicationRunRequest,
    resolve_saved_blueprint_live_execution_request,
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
from automation_studio.project_capability_authoring import derive_current_capability_export
from automation_studio.resident_player2_live_execution import (
    ResidentPlayer2LiveExecutionMaterializer,
    ResidentTrustedLivePlayer2ActionHandoffService,
    p2s8_supervised_live_execution_authority_facts,
)
from automation_studio.services.input_service import InputBackend, InputResult, InputService
from automation_studio.supervised_desktop_io import (
    SUPERVISED_DESKTOP_IO_POLICY_SCHEMA,
    SUPERVISED_DESKTOP_REAL_MODE,
)


ROOT = Path(__file__).resolve().parents[1]


class _Clock:
    def __init__(self) -> None:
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
            "backend": "p2s8_test_activity",
            "supported": True,
            "ready": True,
            "keyboard_hook_installed": True,
            "mouse_hook_installed": True,
            "hook_thread_alive": True,
            "noninjected_only_for_player1": True,
        }


class _RecordingInputBackend(InputBackend):
    name = "foreground_pyautogui"
    def __init__(self) -> None:
        self.requests = []

    def execute(self, request):
        self.requests.append(request)
        return InputResult(
            ok=True,
            action=str(getattr(request, "action", "") or ""),
            backend=str(getattr(request, "backend", "") or ""),
            target_mode=str(getattr(request, "target_mode", "") or ""),
            coordinate_space=str(getattr(request, "coordinate_space", "") or ""),
            key=str(getattr(request, "key", "") or ""),
            hwnd=int(getattr(request, "hwnd", 0) or 0) or None,
            window_title=str(getattr(request, "window_title", "") or ""),
            dry_run=False,
            requires_foreground=True,
            foreground_activated=True,
            safety_confirmed=True,
            real_input_enabled=True,
            output_backend_v1=True,
            metadata={"p2s8_recording_only": True},
        )



class _RecordingInputService(InputService):
    def __init__(self) -> None:
        super().__init__()
        recording_backend = _RecordingInputBackend()
        self.register_backend(recording_backend)
        self.requests = recording_backend.requests

class _FakeWindowService:
    is_windows = True

    def is_window_minimized(self, _hwnd: int) -> bool:
        return False


def _file_sha(path: Path) -> str:
    return "sha256:" + sha256(path.read_bytes()).hexdigest()


def _supervised_skill_project() -> BlueprintV2Project:
    capability_id = "capability.p2s8.supervised.open_menu"
    policy_resource_id = "p2s8_supervised_policy"
    output_transport_resource_id = "p2s8_output_transport"

    project = BlueprintV2Project(
        name="Open Menu Supervised Reusable Skill",
        entry_node="press_menu",
        nodes=[
            BlueprintV2Node(
                id="policy",
                spec="resource.supervised_desktop_io_policy",
                params={"resource_id": policy_resource_id},
            ),
            BlueprintV2Node(
                id="output_transport",
                spec="resource.output_transport",
                params={"resource_id": output_transport_resource_id},
            ),
            BlueprintV2Node(
                id="press_menu",
                spec="input.key_press",
                params={"key": "f2", "duration": 0.02},
            ),
        ],
        edges=[
            BlueprintV2Edge(
                id="r_policy_press",
                kind="resource",
                src_node="policy",
                src_port="supervised_desktop_io_policy",
                dst_node="press_menu",
                dst_port="supervised_desktop_io_policy",
            ),
            BlueprintV2Edge(
                id="r_output_transport_press",
                kind="resource",
                src_node="output_transport",
                src_port="output_transport",
                dst_node="press_menu",
                dst_port="output_transport",
            )
        ],
        resources=[
            BlueprintV2Resource(
                id=policy_resource_id,
                resource_type="supervised_desktop_io_policy",
                name="P2S8 supervised learned-skill policy",
                value={
                    "schema": SUPERVISED_DESKTOP_IO_POLICY_SCHEMA,
                    "policy_id": "p2s8.supervised.learned_skill",
                    "mode": SUPERVISED_DESKTOP_REAL_MODE,
                    "capture_scope": "virtual_desktop",
                    "window_binding_id": "",
                    "monitor_index": 0,
                    "allowed_actions": ["key_press"],
                    "allowed_coordinate_spaces": ["screen"],
                    "max_actions": 1,
                    "max_total_duration_ms": 5_000,
                    "max_actions_per_second": 10,
                    "max_action_burst": 1,
                    "max_target_age_ms": 1_500,
                    "require_fresh_action_target": True,
                    "require_operator_presence": False,
                    "require_emergency_stop": False,
                    "allow_human_takeover": True,
                    "resource_revision": "rev-0001",
                },
            ),
            BlueprintV2Resource(
                id=output_transport_resource_id,
                resource_type="output_transport",
                name="P2S8 explicit foreground output",
                value={
                    "schema": "output_transport_resource_v0_1",
                    "transport_id": "output_transport:p2s8_foreground",
                    "backend_id": "foreground_pyautogui",
                    "enabled": True,
                    "fallback_policy": "none",
                    "settings": {},
                    "resource_revision": "rev-0001",
                },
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
        settings={"real_input": False, "dry_run": True, "supervised_broad_desktop": False},
        meta={"p2s8_validation": True},
    )
    assign_new_project_editing_identity(project)
    export = derive_current_capability_export(project, capability_id=capability_id)
    export.display_name = "Open Menu Supervised Reusable Skill"
    export.description = "One supervised learned keypress for P2S8 product validation."
    export.metadata = {
        "capability_tags": ["open_menu", "player2_reusable", "supervised_desktop"],
        "role_tags": ["resident_action"],
        "side_effect_policy": "INPUT",
    }
    project.project_capability_exports = [export]
    return project


def _register_supervised_skill(library: LearnedBehaviorLibraryRepository) -> None:
    capability_id = "capability.p2s8.supervised.open_menu"
    target = library.assets_dir / "p2s8_supervised_open_menu" / "capability.blueprint_v2.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    project = _supervised_skill_project()
    save_blueprint_v2(project, target)
    blueprint_sha = _file_sha(target)
    manifest = build_promoted_learned_capability_manifest(
        project=project,
        blueprint_path=target,
        capability_id=capability_id,
        behavior_revision_id="behavior.capability.p2s8.supervised.open_menu",
        learning_scope_id="scope.p2s8",
        goal_id="goal.open_menu",
        environment_contract={
            "contract_id": "environment.p2s8",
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
        source_catalog_revision="catalog.p2s8",
        promotion_policy_id="p2s8.fixture",
        evidence_ids=("evidence.p2s8.supervised",),
        created_at_ms=1,
    )
    manifest_path = manifest_path_for_blueprint(target)
    save_learned_capability_manifest(manifest, manifest_path)
    result = library.register_manifest_assets(
        [
            LearnedBehaviorLibraryManifestAsset(
                membership_revision_id="membership.capability.p2s8.supervised.open_menu",
                capability_id=capability_id,
                learned_capability_revision=manifest.revision,
                learned_capability_content_hash=manifest.content_hash,
                asset_path=str(target),
                manifest_path=str(manifest_path),
                blueprint_sha256=blueprint_sha,
                manifest_sha256=_file_sha(manifest_path),
                source_kind="p2s8_fixture",
                source_reference="fixture:p2s8_supervised_open_menu",
                evidence_ids=("evidence.p2s8.supervised",),
                membership_policy_id="p2s8.fixture",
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
        frame = f"frame_p2s8_{self.calls:03d}"
        return {
            "ok": True,
            "reason": "P2S8_TEST_FRESH_SCENE",
            "scene_state": {
                "schema": "p2s8_scene_v0_1",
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
                        "captured_at_monotonic": float(1100 + self.calls),
                        "materialization_id": "p2s8_fixture",
                        "source_generation": 1,
                        "backend_generation": 1,
                        "device_generation": 1,
                        "window_generation": 1,
                        "coordinate_space": "screen",
                    }
                },
            },
        }


def _add_work(session, clock: _Clock) -> BrainTaskWorkItem:
    work = BrainTaskWorkItem(
        work_ref="brain.work.p2s8.1",
        work_kind="ACTION_PROPOSAL",
        route_ticket_id="route.ticket.p2s8.1",
        route_owner=ACTION_ROUTE_OWNER,
        route_effect="ACTION_PROPOSAL_CANDIDATE",
        source_turn_id="turn.p2s8.1",
        summary="Use the learned supervised open-menu Player-2 skill.",
        subject_ref="goal:p2s8:play",
        candidate_ref="candidate.p2s8.1",
        provider_id="fixture.p2s8",
        model_id="fixture",
        evidence_refs=("evidence.p2s8.1",),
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
    _register_supervised_skill(library)
    registry = LearnedCapabilityRegistryRepository(
        library.root,
        library_repository=library,
    )
    registry.synchronize()

    live = ResidentPlayer2LiveExecutionMaterializer(
        session_permission=live_permission,
        window_target_lease_provider=None,
        window_target_lease_validator=None,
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
        session_id="brain.task.session.p2s8",
        goal_ref="goal:p2s8:play",
        goal_summary="Use admitted supervised Player-2 skills under product-owned live authority.",
        constraints=("Current scene, Player-1 idle and process-session permission are required.",),
        now_ms=clock(),
    )
    return clock, activity, live, scene, handoff, kernel, session


def test_p2s8_supervised_policy_resolves_to_existing_canonical_live_family_and_runtime_clock(tmp_path: Path) -> None:
    target = tmp_path / "p2s8_supervised.blueprint_v2.json"
    save_blueprint_v2(_supervised_skill_project(), target)
    compiled = compile_saved_blueprint_product(target)
    clock = _Clock()
    takeover = lambda: False

    request = CanonicalApplicationRunRequest(
        project_path=target,
        execution_mode=APPLICATION_MODE_LIVE_AUTO,
        operator_confirmed_real_input=True,
        source_surface="p2s8_test",
    )
    resolved = resolve_saved_blueprint_live_execution_request(request)
    assert resolved.normalized_mode() == APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP

    live = ResidentPlayer2LiveExecutionMaterializer(
        session_permission=True,
        window_target_lease_provider=None,
        window_target_lease_validator=None,
    )
    services = RuntimeServiceBundle(
        input_now_ms=clock,
        supervised_desktop_human_takeover_requested=takeover,
    )
    materialized = CanonicalApplicationRunService._apply_run_scoped_supervised_authorization(
        resolved, compiled=compiled, run_id="run.p2s8.clock", services=services,
    )
    auth = materialized.supervised_desktop_authorization
    assert auth is not None
    assert auth.issued_at_ms == clock() - 1
    assert materialized.supervised_desktop_human_takeover_requested is takeover
    assert live.diagnostics()["application_run_owner_required"] is True


def test_p2s8_explicit_session_permission_executes_supervised_learned_skill_through_unique_product_path(tmp_path: Path) -> None:
    clock, _activity, live, scene, handoff, kernel, session = _fixture(
        tmp_path,
        live_permission=True,
    )
    input_service = _RecordingInputService()
    services = RuntimeServiceBundle(
        input_service=input_service,
        input_window_service=_FakeWindowService(),
        capture_window_service=_FakeWindowService(),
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
    assert len(input_service.requests) == 1
    request = input_service.requests[0]
    assert request.action == "key_press"
    assert request.key == "f2"
    assert request.backend == "foreground_pyautogui"
    assert request.real_input_enabled is False  # authorization lives in metadata; fake request input flags are backend-owned
    assert request.metadata["supervised_desktop_io"] is True
    assert request.metadata["real_input_confirmed"] is True
    assert result.p2s4_outcome is not None
    assert result.p2s4_outcome.player2_outcome is not None
    turn = result.p2s4_outcome.player2_outcome.turn
    assert turn is not None
    assert turn.dispatch.plan.selected_display_name == "Open Menu Supervised Reusable Skill"
    assert handoff.physical_hid_input_ownership.clean is True
    assert scene.calls == 1

    diag = live.diagnostics()
    assert diag["session_permission"] is True
    assert diag["application_run_owner_required"] is True
    assert result.p2s4_outcome.player2_outcome.turn.dispatch.be5_result.terminal_cleanup_receipt["cleanup_complete"] is True
    assert diag["supervised_broad_desktop_supported_here"] is True
    assert diag["fallback_present"] is False


def test_p2s8_authority_inventory_reuses_supervised_product_without_new_runner() -> None:
    facts = p2s8_supervised_live_execution_authority_facts()
    assert facts["sealed_p2s7_reused"] is True
    assert facts["supervised_broad_desktop_supported"] is True
    assert facts["canonical_supervised_authorization_reused"] is True
    assert facts["fresh_action_target_guard_reused"] is True
    assert facts["output_dispatch_final_admission_reused"] is True
    assert facts["player1_takeover_callback_reused"] is True
    assert facts["shared_physical_hid_inputownership_reused"] is True
    assert facts["process_session_permission_required"] is True
    assert facts["default_live_input_enabled"] is False
    assert facts["second_input_truth"] is False
    assert facts["second_runtime"] is False
    assert facts["second_runner"] is False
    assert facts["hidden_fallback"] is False

    source = (ROOT / "automation_studio" / "resident_player2_live_execution.py").read_text(
        encoding="utf-8"
    )
    tree = ast.parse(source)
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
        elif isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
    assert "automation_studio.runtime_plan.runner" not in imported
    assert "automation_studio.services.input_service" not in imported
    assert "automation_studio.desktop_actuation_product" not in imported


def test_p2s8_default_off_still_uses_the_sealed_p2s7_dry_run_settings(tmp_path: Path) -> None:
    _clock, _activity, live, _scene, _handoff, _kernel, _session = _fixture(
        tmp_path,
        live_permission=False,
    )
    assert live.execution_settings() == {
        "real_input": False,
        "dry_run": True,
        "supervised_broad_desktop": False,
    }
    assert live.diagnostics()["session_permission"] is False
