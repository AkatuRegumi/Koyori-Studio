from __future__ import annotations

"""Recording-only V4.481 P2S8 supervised learned-skill live product gate.

This validates the normal Resident Player-2 chain with an admitted learned Saved
Blueprint carrying the existing supervised_desktop_io_policy. No OS input is
emitted: the irreversible boundary is replaced only by a recording InputService,
while canonical authorization, DesktopActuationProduct, shared InputOwnership and
the unique Runner remain real product code.
"""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from automation_studio.blueprint_runtime_product import RuntimeServiceBundle
from automation_studio.canonical_application_run_service import CanonicalApplicationRunService
from automation_studio.resident_application_host import ResidentApplicationHost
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
    APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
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
from automation_studio.player1_physical_activity import Player1PhysicalActivityService
from automation_studio.project_capability_authoring import derive_current_capability_export
from automation_studio.resident_player2_live_execution import (
    ResidentPlayer2LiveExecutionMaterializer,
    ResidentTrustedLivePlayer2ActionHandoffService,
)
from automation_studio.services.input_service import InputResult, InputService
from automation_studio.supervised_desktop_io import (
    SUPERVISED_DESKTOP_IO_POLICY_SCHEMA,
    SUPERVISED_DESKTOP_REAL_MODE,
)


class _Clock:
    def __init__(self) -> None:
        self.value = int(time.monotonic() * 1000)

    def __call__(self) -> int:
        return int(self.value)

    def advance(self, ms: int) -> None:
        self.value += int(ms)


class _ActivityBackend:
    supported = True

    def start(self, physical_callback, injected_callback) -> bool:
        self.physical_callback = physical_callback
        self.injected_callback = injected_callback
        return True

    def close(self, *, timeout_s: float = 1.0) -> None:
        return None

    def diagnostics(self) -> dict:
        return {
            "backend": "p2s8_toy_activity",
            "supported": True,
            "ready": True,
            "keyboard_hook_installed": True,
            "mouse_hook_installed": True,
            "hook_thread_alive": True,
            "noninjected_only_for_player1": True,
        }


class _RecordingInputService:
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

    def backend_spec(self, backend_id):
        return InputService().backend_spec(backend_id)

    def preflight_backend_transport_settings(self, backend_id, settings):
        return InputService().preflight_backend_transport_settings(backend_id, settings)

    def available_backends(self):
        return InputService().available_backends()


class _WindowService:
    is_windows = True

    def is_window_minimized(self, _hwnd: int) -> bool:
        return False


def _file_sha(path: Path) -> str:
    return "sha256:" + sha256(path.read_bytes()).hexdigest()


def _project() -> BlueprintV2Project:
    capability_id = "capability.p2s8.toy.supervised.open_menu"
    policy_resource_id = "p2s8_toy_supervised_policy"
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
                id="press_menu",
                spec="input.key_press",
                params={"key": "f2", "duration": 0.02},
            ),
            BlueprintV2Node(id="output_transport", spec="resource.output_transport", params={"resource_id": "supervised_output_transport"}),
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
            BlueprintV2Edge(id="supervised_transport", kind="resource", src_node="output_transport", src_port="output_transport", dst_node="press_menu", dst_port="output_transport"),
        ],
        resources=[
            BlueprintV2Resource(
                id=policy_resource_id,
                resource_type="supervised_desktop_io_policy",
                name="P2S8 toy supervised policy",
                value={
                    "schema": SUPERVISED_DESKTOP_IO_POLICY_SCHEMA,
                    "policy_id": "p2s8.toy.supervised.learned_skill",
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
            BlueprintV2Resource(id="supervised_output_transport", resource_type="output_transport", name="Supervised OutputTransport", value={"schema": "output_transport_resource_v0_1", "transport_id": "transport:supervised-open-menu", "backend_id": "foreground_pyautogui", "enabled": True, "fallback_policy": "none", "settings": {}, "resource_revision": "rev-0001"}),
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
        settings={
            "real_input": False,
            "dry_run": True,
            "supervised_broad_desktop": False,
        },
        meta={"p2s8_toy": True},
    )
    assign_new_project_editing_identity(project)
    export = derive_current_capability_export(project, capability_id=capability_id)
    export.display_name = "Open Menu Supervised Reusable Skill"
    export.description = "P2S8 recording-only supervised learned skill."
    export.metadata = {
        "capability_tags": ["open_menu", "player2_reusable", "supervised_desktop"],
        "role_tags": ["resident_action"],
        "side_effect_policy": "INPUT",
    }
    project.project_capability_exports = [export]
    return project


def _install_skill(library: LearnedBehaviorLibraryRepository) -> None:
    capability_id = "capability.p2s8.toy.supervised.open_menu"
    target = library.assets_dir / "p2s8_toy_supervised_open_menu" / "capability.blueprint_v2.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    project = _project()
    save_blueprint_v2(project, target)
    blueprint_sha = _file_sha(target)
    manifest = build_promoted_learned_capability_manifest(
        project=project,
        blueprint_path=target,
        capability_id=capability_id,
        behavior_revision_id="behavior.capability.p2s8.toy.supervised.open_menu",
        learning_scope_id="scope.p2s8.toy",
        goal_id="goal.open_menu",
        environment_contract={
            "contract_id": "environment.p2s8.toy",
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
        source_catalog_revision="catalog.p2s8.toy",
        promotion_policy_id="p2s8.toy",
        evidence_ids=("evidence.p2s8.toy.supervised",),
        created_at_ms=1,
    )
    manifest_path = manifest_path_for_blueprint(target)
    save_learned_capability_manifest(manifest, manifest_path)
    result = library.register_manifest_assets(
        [
            LearnedBehaviorLibraryManifestAsset(
                membership_revision_id="membership.capability.p2s8.toy.supervised.open_menu",
                capability_id=capability_id,
                learned_capability_revision=manifest.revision,
                learned_capability_content_hash=manifest.content_hash,
                asset_path=str(target),
                manifest_path=str(manifest_path),
                blueprint_sha256=blueprint_sha,
                manifest_sha256=_file_sha(manifest_path),
                source_kind="p2s8_toy",
                source_reference="fixture:p2s8_toy_supervised_open_menu",
                evidence_ids=("evidence.p2s8.toy.supervised",),
                membership_policy_id="p2s8.toy",
            )
        ]
    )
    if not result.ok:
        raise RuntimeError("P2S8_TOY_LIBRARY_REGISTRATION_FAILED")


class _Scene:
    def __init__(self, clock: _Clock) -> None:
        self.clock = clock
        self.calls = 0

    def __call__(self):
        self.calls += 1
        frame = f"frame_p2s8_toy_{self.calls:03d}"
        return {
            "ok": True,
            "reason": "P2S8_TOY_FRESH_SCENE",
            "scene_state": {
                "schema": "p2s8_toy_scene_v0_1",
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
                        "captured_at_monotonic": float(1300 + self.calls),
                        "materialization_id": "p2s8_toy",
                        "source_generation": 1,
                        "backend_generation": 1,
                        "device_generation": 1,
                        "window_generation": 1,
                        "coordinate_space": "screen",
                    }
                },
            },
        }


def _work(session, clock: _Clock) -> BrainTaskWorkItem:
    work = BrainTaskWorkItem(
        work_ref="brain.work.p2s8.toy.1",
        work_kind="ACTION_PROPOSAL",
        route_ticket_id="route.ticket.p2s8.toy.1",
        route_owner=ACTION_ROUTE_OWNER,
        route_effect="ACTION_PROPOSAL_CANDIDATE",
        source_turn_id="turn.p2s8.toy.1",
        summary="Use the admitted supervised learned open-menu skill.",
        subject_ref="goal:p2s8:toy",
        candidate_ref="candidate.p2s8.toy.1",
        provider_id="fixture.p2s8.toy",
        model_id="fixture",
        evidence_refs=("evidence.p2s8.toy.1",),
        constraint_refs=(),
        created_at_ms=clock(),
        arguments={},
    )
    session.outstanding_work[work.work_ref] = work
    return work


def run(output_dir: Path) -> dict:
    output_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="koyori_v481_p2s8_") as raw:
        tmp = Path(raw)
        clock = _Clock()
        activity = Player1PhysicalActivityService(
            quiet_period_ms=200,
            now_ms=clock,
            backend=_ActivityBackend(),
        )
        activity.start()
        clock.advance(201)

        library = LearnedBehaviorLibraryRepository(tmp / "library")
        _install_skill(library)
        registry = LearnedCapabilityRegistryRepository(
            library.root,
            library_repository=library,
        )
        registry.synchronize()

        live = ResidentPlayer2LiveExecutionMaterializer(
            session_permission=True,
            window_target_lease_provider=None,
            window_target_lease_validator=None,
        )
        scene = _Scene(clock)
        application = CanonicalApplicationRunService()
        host = ResidentApplicationHost(application_service=application, journal_path=tmp / "journal.json", unresolved_work_path=tmp / "unresolved.json")
        handoff = ResidentTrustedLivePlayer2ActionHandoffService(
            registry,
            scene,
            activity,
            live,
            max_turns_per_session=8,
            application_run_owner=host,
        )
        kernel = BrainTaskKernel()
        session = kernel.create_session(
            session_id="brain.task.session.p2s8.toy",
            goal_ref="goal:p2s8:toy",
            goal_summary="Use supervised learned Player-2 skills under trusted live authority.",
            constraints=("Current scene, Player-1 idle and process permission are required.",),
            now_ms=clock(),
        )
        work = _work(session, clock)
        input_service = _RecordingInputService()
        window_service = _WindowService()

        result = handoff.consume(
            kernel,
            session_id=session.session_id,
            work_ref=work.work_ref,
            services=RuntimeServiceBundle(
                input_service=input_service,
                input_window_service=window_service,
                capture_window_service=window_service,
                input_now_ms=clock,
                input_sleep_fn=lambda _seconds: None,
            ),
            now_ms=clock(),
            max_candidates=8,
            max_steps=20,
            run_timeout_ms=5_000,
        )

        requests = list(input_service.requests)
        first = requests[0] if requests else None
        p2s4 = result.p2s4_outcome
        p2s3 = p2s4.player2_outcome if p2s4 is not None else None
        selected = p2s3.skill_plan.selected_display_name if p2s3 is not None else ""
        be5 = p2s3.turn.dispatch.be5_result if p2s3 is not None and p2s3.turn is not None else None
        live_diag = live.diagnostics()
        run_snapshot = application.snapshot(be5.run_id) if be5 is not None else None

        report = {
            "schema": "v481_p2s8_supervised_learned_skill_report_v0_1",
            "ok": bool(
                result.executed
                and result.status == "EXECUTED_CLEAN"
                and len(requests) == 1
                and first is not None
                and first.action == "key_press"
                and first.key == "f2"
                and first.backend == "foreground_pyautogui"
                and bool(first.metadata.get("supervised_desktop_io", False))
                and bool(first.metadata.get("real_input_confirmed", False))
                and selected == "Open Menu Supervised Reusable Skill"
                and handoff.physical_hid_input_ownership.clean
                and run_snapshot is not None and host.journal_snapshot()["history"][-1]["execution_mode"] == APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP
                and run_snapshot is not None and run_snapshot.terminal
                and be5.terminal_cleanup_receipt.get("terminal_input_release_confirmed") is True
                and live_diag.get("brain_permission_authority") is False
                and live_diag.get("fallback_present") is False
            ),
            "status": result.status,
            "selected_skill": selected,
            "real_dispatch_count": len(requests),
            "backend": str(getattr(first, "backend", "") or "") if first is not None else "",
            "key": str(getattr(first, "key", "") or "") if first is not None else "",
            "supervised_metadata": bool(first.metadata.get("supervised_desktop_io", False)) if first is not None else False,
            "real_input_confirmed": bool(first.metadata.get("real_input_confirmed", False)) if first is not None else False,
            "scene_calls": scene.calls,
            "be5_status": str(getattr(be5, "status", "") or ""),
            "be5_error": str(getattr(be5, "error", "") or ""),
            "input_clean": handoff.physical_hid_input_ownership.clean,
            "session_permission": live_diag.get("session_permission"),
            "last_mode": host.journal_snapshot()["history"][-1]["execution_mode"] if run_snapshot is not None else "",
            "brain_permission_authority": live_diag.get("brain_permission_authority"),
            "fallback_present": live_diag.get("fallback_present"),
            "live_execution": live_diag,
        }
        host.shutdown()
        activity.close(timeout_s=0.1)

    report_path = output_dir / "v481_p2s8_supervised_learned_skill_report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--output-dir",
        default=str(ROOT / "runs" / "latest" / "v481_p2s8_supervised_learned_skill"),
    )
    args = parser.parse_args()
    output_dir = Path(args.output_dir).resolve()
    report = run(output_dir)
    print(
        "[P2S8 PRODUCT] "
        f"ok={report['ok']} status={report['status']} selected={report['selected_skill']!r} "
        f"real_dispatches={report['real_dispatch_count']} backend={report['backend']} "
        f"key={report['key']} supervised={report['supervised_metadata']} "
        f"confirmed={report['real_input_confirmed']} last_mode={report['last_mode']} "
        f"be5={report['be5_status']} input_clean={report['input_clean']}"
    )
    print(f"[REPORT] {output_dir / 'v481_p2s8_supervised_learned_skill_report.json'}")
    if report["ok"]:
        print("[OK] P2S8 supervised learned-skill live product path passed recording-only.")
        return 0
    print("[ERROR] P2S8 supervised learned-skill live product path failed.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
