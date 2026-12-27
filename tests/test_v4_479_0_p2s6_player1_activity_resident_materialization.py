from __future__ import annotations

import ast
from hashlib import sha256
from pathlib import Path
import time

from automation_studio.canonical_application_run_service import CanonicalApplicationRunService
from automation_studio.blueprint_v2 import (
    BlueprintInterfaceBinding,
    BlueprintInterfaceDefinition,
    BlueprintInterfacePort,
    BlueprintV2Node,
    BlueprintV2Project,
    assign_new_project_editing_identity,
    save_blueprint_v2,
)
from automation_studio.brain_action_closed_loop import ACTION_ROUTE_OWNER
from automation_studio.brain_task_session import BrainTaskKernel, BrainTaskWorkItem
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
    STATE_ACTIVE,
    STATE_IDLE,
    STATE_UNKNOWN,
    Player1PhysicalActivityService,
    player1_physical_activity_authority_facts,
)
from automation_studio.player2_resident_action_handoff import STATUS_OWNERSHIP_DENIED
from automation_studio.project_capability_authoring import derive_current_capability_export
from automation_studio.resident_player2_safe_handoff import (
    ResidentSafePlayer2ActionHandoffService,
    p2s6_resident_safe_handoff_authority_facts,
)
from dev_harness.recorded_desktop import RecordedActivityBackend as _FakeActivityBackend


ROOT = Path(__file__).resolve().parents[1]


class _Clock:
    def __init__(self, now_ms: int | None = None) -> None:
        self.value = int(now_ms or int(time.time() * 1000))

    def __call__(self) -> int:
        return int(self.value)

    def advance(self, delta_ms: int) -> int:
        self.value += int(delta_ms)
        return self.value


def _file_sha(path: Path) -> str:
    return "sha256:" + sha256(path.read_bytes()).hexdigest()


def _register_open_menu(library: LearnedBehaviorLibraryRepository) -> None:
    capability_id = "capability.p2s6.open_menu"
    target = library.assets_dir / "p2s6_open_menu" / "capability.blueprint_v2.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    project = BlueprintV2Project(
        name="Open Menu Reusable Skill",
        entry_node="skill_log",
        nodes=[
            BlueprintV2Node(
                id="skill_log",
                spec="core.log",
                params={"message": "p2s6_open_menu"},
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
                BlueprintInterfaceBinding("start", "skill_log", "exec_in"),
                BlueprintInterfaceBinding("completed", "skill_log", "success"),
            ],
        ),
        settings={"real_input": False, "dry_run": True},
        meta={"p2s6_validation": True},
    )
    assign_new_project_editing_identity(project)
    export = derive_current_capability_export(project, capability_id=capability_id)
    export.display_name = "Open Menu Reusable Skill"
    export.description = "P2S6 reusable open menu learned skill."
    export.metadata = {
        "capability_tags": ["open_menu", "player2_reusable"],
        "role_tags": ["resident_action"],
        "side_effect_policy": "OBSERVE",
    }
    project.project_capability_exports = [export]
    save_blueprint_v2(project, target)
    blueprint_sha = _file_sha(target)
    manifest = build_promoted_learned_capability_manifest(
        project=project,
        blueprint_path=target,
        capability_id=capability_id,
        behavior_revision_id="behavior.capability.p2s6.open_menu",
        learning_scope_id="scope.p2s6",
        goal_id="goal.open_menu",
        environment_contract={
            "contract_id": "environment.p2s6",
            "allowed_goal_intents": ["open_menu"],
            "allowed_side_effect_policies": ["OBSERVE"],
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
        source_catalog_revision="catalog.p2s6",
        promotion_policy_id="p2s6.fixture",
        evidence_ids=("evidence.p2s6.open_menu",),
        created_at_ms=1,
    )
    manifest_path = manifest_path_for_blueprint(target)
    save_learned_capability_manifest(manifest, manifest_path)
    result = library.register_manifest_assets(
        [
            LearnedBehaviorLibraryManifestAsset(
                membership_revision_id="membership.capability.p2s6.open_menu",
                capability_id=capability_id,
                learned_capability_revision=manifest.revision,
                learned_capability_content_hash=manifest.content_hash,
                asset_path=str(target),
                manifest_path=str(manifest_path),
                blueprint_sha256=blueprint_sha,
                manifest_sha256=_file_sha(manifest_path),
                source_kind="p2s6_fixture",
                source_reference="fixture:capability.p2s6.open_menu",
                evidence_ids=("evidence.p2s6.open_menu",),
                membership_policy_id="p2s6.fixture",
            )
        ]
    )
    assert result.ok is True


class _FreshScene:
    def __init__(self, clock: _Clock, *, action: str = "open_menu") -> None:
        self.clock = clock
        self.action = action
        self.calls = 0

    def __call__(self):
        self.calls += 1
        frame = f"frame_p2s6_{self.calls:03d}"
        return {
            "ok": True,
            "reason": "P2S6_TEST_FRESH_SCENE",
            "scene_state": {
                "schema": "p2s6_scene_v0_1",
                "frame_id": frame,
                "observed_at_ms": self.clock(),
                "semantic_action": self.action,
                "facts": {
                    "recommended_semantic_action": self.action,
                    "current_need": self.action,
                    self.action: {"ok": True},
                },
                "perception": {
                    "frame_manifest": {
                        "frame_id": frame,
                        "captured_at_monotonic": float(self.calls + 100),
                        "materialization_id": "p2s6_fixture",
                        "source_generation": 1,
                        "backend_generation": 1,
                        "device_generation": 1,
                        "window_generation": 1,
                        "coordinate_space": "toy_state",
                    }
                },
            },
        }


def _fixture(tmp_path: Path, *, activity_ready: bool = True):
    clock = _Clock()
    backend = _FakeActivityBackend(ready=activity_ready)
    activity = Player1PhysicalActivityService(
        quiet_period_ms=750,
        now_ms=clock,
        backend=backend,
    )
    activity.start()

    library = LearnedBehaviorLibraryRepository(tmp_path / "library")
    _register_open_menu(library)
    registry = LearnedCapabilityRegistryRepository(
        library.root,
        library_repository=library,
    )
    registry.synchronize()

    scene = _FreshScene(clock)
    handoff = ResidentSafePlayer2ActionHandoffService(
        registry,
        scene,
        activity,
        max_turns_per_session=8,
        application_run_owner=CanonicalApplicationRunService(),
    )
    kernel = BrainTaskKernel()
    session = kernel.create_session(
        session_id="brain.task.session.p2s6",
        goal_ref="goal:p2s6:play",
        goal_summary="Reuse one learned Player-2 skill safely.",
        constraints=("Use current product-owned scene evidence.",),
        now_ms=clock(),
    )
    return clock, backend, activity, scene, handoff, kernel, session


def _add_work(session, *, index: int, clock: _Clock) -> BrainTaskWorkItem:
    work = BrainTaskWorkItem(
        work_ref=f"brain.work.p2s6.{index}",
        work_kind="ACTION_PROPOSAL",
        route_ticket_id=f"route.ticket.p2s6.{index}",
        route_owner=ACTION_ROUTE_OWNER,
        route_effect="ACTION_PROPOSAL_CANDIDATE",
        source_turn_id=f"turn.p2s6.{index}",
        summary="Use the learned open-menu Player-2 skill.",
        subject_ref="goal:p2s6:play",
        candidate_ref=f"candidate.p2s6.{index}",
        provider_id="fixture.p2s6",
        model_id="fixture",
        evidence_refs=(f"evidence.p2s6.{index}",),
        constraint_refs=(),
        created_at_ms=clock(),
        arguments={},
    )
    session.outstanding_work[work.work_ref] = work
    return work


def test_p2s6_player1_source_starts_unknown_then_idle_after_quiet_period() -> None:
    clock = _Clock()
    backend = _FakeActivityBackend()
    source = Player1PhysicalActivityService(
        quiet_period_ms=750,
        now_ms=clock,
        backend=backend,
    )
    first = source.start()
    assert first.state == STATE_UNKNOWN
    assert first.fail_closed is True

    clock.advance(751)
    settled = source.snapshot()
    assert settled.state == STATE_IDLE
    assert settled.player1_idle is True
    assert settled.fail_closed is False


def test_p2s6_injected_events_do_not_wake_player1_but_physical_events_do() -> None:
    clock = _Clock()
    backend = _FakeActivityBackend()
    source = Player1PhysicalActivityService(
        quiet_period_ms=750,
        now_ms=clock,
        backend=backend,
    )
    source.start()
    clock.advance(751)
    assert source.snapshot().state == STATE_IDLE

    backend.emit_injected("keyboard")
    injected = source.snapshot()
    assert injected.state == STATE_IDLE
    assert injected.injected_keyboard_event_count == 1
    assert injected.keyboard_physical_event_count == 0
    assert source.takeover_requested() is False

    backend.emit_physical("mouse")
    physical = source.snapshot()
    assert physical.state == STATE_ACTIVE
    assert physical.mouse_physical_event_count == 1
    assert source.takeover_requested() is True

    clock.advance(751)
    assert source.snapshot().state == STATE_IDLE


def test_p2s6_unavailable_activity_source_remains_unknown_and_fail_closed() -> None:
    clock = _Clock()
    backend = _FakeActivityBackend(ready=False)
    source = Player1PhysicalActivityService(
        quiet_period_ms=0,
        now_ms=clock,
        backend=backend,
    )
    snapshot = source.start()
    assert snapshot.state == STATE_UNKNOWN
    assert snapshot.source_ready is False
    assert snapshot.fail_closed is True
    assert source.takeover_requested() is True


def test_p2s6_idle_source_executes_through_sealed_p2s5_and_keeps_shared_input_clean(tmp_path: Path) -> None:
    clock, _backend, activity, scene, handoff, kernel, session = _fixture(tmp_path)
    clock.advance(751)
    assert activity.snapshot().state == STATE_IDLE
    work = _add_work(session, index=1, clock=clock)

    result = handoff.consume(
        kernel,
        session_id=session.session_id,
        work_ref=work.work_ref,
        now_ms=clock(),
        max_candidates=8,
        max_steps=20,
        run_timeout_ms=5_000,
    )

    assert result.executed is True
    assert result.status == "EXECUTED_CLEAN"
    assert result.p2s4_outcome is not None
    assert result.p2s4_outcome.player2_outcome is not None
    assert result.p2s4_outcome.player2_outcome.turn is not None
    assert (
        result.p2s4_outcome.player2_outcome.turn.dispatch.plan.selected_display_name
        == "Open Menu Reusable Skill"
    )
    assert scene.calls == 1
    assert handoff.physical_hid_input_ownership.clean is True
    assert handoff.diagnostics()["preaction_activity_check_count"] == 1
    assert handoff.diagnostics()["player1_activity"]["state"] == STATE_IDLE


def test_p2s6_physical_player1_activity_denies_before_body_and_preserves_pending_work(tmp_path: Path) -> None:
    clock, backend, activity, scene, handoff, kernel, session = _fixture(tmp_path)
    clock.advance(751)
    backend.emit_physical("keyboard")
    assert activity.snapshot().state == STATE_ACTIVE
    work = _add_work(session, index=1, clock=clock)

    result = handoff.consume(
        kernel,
        session_id=session.session_id,
        work_ref=work.work_ref,
        now_ms=clock(),
        max_candidates=8,
    )

    assert result.executed is False
    assert result.status == STATUS_OWNERSHIP_DENIED
    assert result.pause_required is True
    assert session.outstanding_work[work.work_ref].status == "PENDING"
    assert handoff.physical_hid_input_ownership.clean is True
    assert scene.calls == 1
    assert handoff.input_coexistence.player1_active is True


def test_p2s6_unknown_player1_state_also_denies_instead_of_defaulting_idle(tmp_path: Path) -> None:
    clock, _backend, activity, _scene, handoff, kernel, session = _fixture(
        tmp_path,
        activity_ready=False,
    )
    assert activity.snapshot().state == STATE_UNKNOWN
    work = _add_work(session, index=1, clock=clock)

    result = handoff.consume(
        kernel,
        session_id=session.session_id,
        work_ref=work.work_ref,
        now_ms=clock(),
        max_candidates=8,
    )

    assert result.status == STATUS_OWNERSHIP_DENIED
    assert result.executed is False
    assert session.outstanding_work[work.work_ref].status == "PENDING"
    assert handoff.input_coexistence.player1_active is True
    assert handoff.physical_hid_input_ownership.clean is True


def test_p2s6_live_takeover_callback_shares_the_same_physical_activity_source(tmp_path: Path) -> None:
    clock, backend, activity, _scene, handoff, _kernel, _session = _fixture(tmp_path)
    clock.advance(751)
    services = handoff._runtime_services(None)
    callback = services.supervised_desktop_human_takeover_requested
    assert callable(callback)
    assert callback() is False

    backend.emit_injected("mouse")
    assert callback() is False

    backend.emit_physical("mouse")
    assert callback() is True
    assert handoff.diagnostics()["live_takeover_check_count"] == 3


def test_p2s6_authority_inventory_and_resident_product_composition_have_no_second_body_path() -> None:
    activity = player1_physical_activity_authority_facts()
    assert activity["windows_injected_input_ignored"] is True
    assert activity["startup_unknown_until_quiet_period"] is True
    assert activity["unknown_blocks_player2"] is True
    assert activity["event_listener_is_scheduler"] is False
    assert activity["input_authority"] is False
    assert activity["runner_authority"] is False

    handoff = p2s6_resident_safe_handoff_authority_facts()
    assert handoff["sealed_p2s5_reused"] is True
    assert handoff["one_shared_physical_hid_inputownership"] is True
    assert handoff["preaction_fence_and_live_takeover_share_same_activity_source"] is True
    assert handoff["second_input_truth"] is False
    assert handoff["second_registry"] is False
    assert handoff["second_runtime"] is False
    assert handoff["second_runner"] is False
    assert handoff["direct_brain_input_authority"] is False

    source = (ROOT / "automation_studio" / "resident_product_process.py").read_text(
        encoding="utf-8"
    )
    tree = ast.parse(source)
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
        elif isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)

    assert "automation_studio.player1_physical_activity" in imported
    assert "automation_studio.resident_player2_safe_handoff" in imported
    assert "Player1PhysicalActivityService(" in source
    assert (
        "ResidentSafePlayer2ActionHandoffService(" in source
        or "ResidentTrustedLivePlayer2ActionHandoffService(" in source
        or "ResidentSingleCapturePlayer2ActionHandoffService(" in source
    )
    assert "cognition_capability_registry," in source
    assert "fresh_player2_scene," in source
    assert "player2_action_handoff=self._resident_player2_action_handoff" in source
    assert '"resident_player2_action_handoff_second_runner": False' in source
    assert '"resident_player2_action_handoff_second_input_truth": False' in source

    forbidden_direct_imports = {
        "automation_studio.runtime_plan.runner",
        "automation_studio.services.input_service",
        "automation_studio.desktop_actuation_product",
    }
    assert not imported.intersection(forbidden_direct_imports)
