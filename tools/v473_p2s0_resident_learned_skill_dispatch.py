from __future__ import annotations

"""V4.473.0 P2S0 deterministic product-path validation.

This is a harmless Toy-only/local validation.  It proves the new product bridge
from one pending Resident ACTION_PROPOSAL to an existing admitted learned skill
and then through the already-sealed BE5 canonical action path.  No provider,
real input, network, or background scheduler is used.
"""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import shutil
import sys
import tempfile
import time
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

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
from automation_studio.brain_context_projection import (
    create_brain_context_source_fact,
    project_brain_context,
)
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
from automation_studio.project_capability_authoring import derive_current_capability_export
from automation_studio.resident_learned_skill_dispatch import (
    dispatch_resident_learned_skill_once,
    resident_learned_skill_dispatch_authority_facts,
)


REPORT_SCHEMA = "v473_p2s0_resident_learned_skill_dispatch_report_v0_1"
TARGET_DISPLAY = "Open Menu Reusable Skill"
DECOY_DISPLAY = "Use Potion Reusable Skill"


def _file_sha(path: Path) -> str:
    return "sha256:" + sha256(path.read_bytes()).hexdigest()


def _skill_project(
    *,
    capability_id: str,
    display_name: str,
    semantic_tag: str,
    message: str,
) -> BlueprintV2Project:
    project = BlueprintV2Project(
        name=display_name,
        entry_node="skill_log",
        nodes=[BlueprintV2Node(id="skill_log", spec="core.log", params={"message": message})],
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
        meta={"p2s0_validation": True},
    )
    assign_new_project_editing_identity(project)
    export = derive_current_capability_export(project, capability_id=capability_id)
    export.display_name = display_name
    export.description = f"Reusable learned Player-2 skill: {display_name}"
    export.metadata = {
        "capability_tags": [semantic_tag, "player2_reusable"],
        "role_tags": ["resident_action"],
        "side_effect_policy": "OBSERVE",
    }
    project.project_capability_exports = [export]
    return project


def _register(
    library: LearnedBehaviorLibraryRepository,
    *,
    capability_id: str,
    display_name: str,
    semantic_tag: str,
    message: str,
) -> Path:
    target = library.assets_dir / capability_id.replace(".", "_") / "capability.blueprint_v2.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    project = _skill_project(
        capability_id=capability_id,
        display_name=display_name,
        semantic_tag=semantic_tag,
        message=message,
    )
    save_blueprint_v2(project, target)
    blueprint_sha = _file_sha(target)
    manifest = build_promoted_learned_capability_manifest(
        project=project,
        blueprint_path=target,
        capability_id=capability_id,
        behavior_revision_id=f"behavior.{capability_id}",
        learning_scope_id="scope.p2s0.validation",
        goal_id=f"goal.{semantic_tag}",
        environment_contract={
            "contract_id": "environment.p2s0.validation",
            "allowed_goal_intents": [semantic_tag],
            "allowed_side_effect_policies": ["OBSERVE"],
            "composition_family": "resident_player2_action",
            "action_affordance": {"semantic_action": semantic_tag},
            "verification": {
                "scene_path": f"facts.{semantic_tag}.ok",
                "operator": "truthy",
                "expected": True,
            },
        },
        source_blueprint_sha256=blueprint_sha,
        source_behavior_definition_digest="sha256:" + sha256(capability_id.encode("utf-8")).hexdigest(),
        source_catalog_revision="catalog.p2s0.validation",
        promotion_policy_id="p2s0.validation",
        evidence_ids=(f"evidence.{capability_id}",),
        created_at_ms=1,
    )
    manifest_path = manifest_path_for_blueprint(target)
    save_learned_capability_manifest(manifest, manifest_path)
    registered = library.register_manifest_assets(
        [
            LearnedBehaviorLibraryManifestAsset(
                membership_revision_id=f"membership.{capability_id}",
                capability_id=capability_id,
                learned_capability_revision=manifest.revision,
                learned_capability_content_hash=manifest.content_hash,
                asset_path=str(target),
                manifest_path=str(manifest_path),
                blueprint_sha256=blueprint_sha,
                manifest_sha256=_file_sha(manifest_path),
                source_kind="p2s0_validation",
                source_reference=f"validation:{capability_id}",
                evidence_ids=(f"evidence.{capability_id}",),
                membership_policy_id="p2s0.validation",
            )
        ]
    )
    if not registered.ok:
        raise RuntimeError(registered.error_code or "P2S0_REGISTER_FAILED")
    return target.resolve()


def run_validation(output_dir: str | Path | None = None) -> dict[str, Any]:
    root = Path(output_dir).expanduser().resolve() if output_dir is not None else Path(tempfile.mkdtemp(prefix="koyori-p2s0-"))
    root.mkdir(parents=True, exist_ok=True)
    library = LearnedBehaviorLibraryRepository(root / "library")
    target = _register(
        library,
        capability_id="capability.p2s0.validation.open_menu",
        display_name=TARGET_DISPLAY,
        semantic_tag="open_menu",
        message="p2s0_target_executed",
    )
    decoy = _register(
        library,
        capability_id="capability.p2s0.validation.use_potion",
        display_name=DECOY_DISPLAY,
        semantic_tag="use_potion",
        message="p2s0_decoy_executed",
    )
    unregistered = library.assets_dir / "unregistered.blueprint_v2.json"
    save_blueprint_v2(
        _skill_project(
            capability_id="capability.p2s0.validation.unregistered",
            display_name="Open Menu Unregistered Contamination",
            semantic_tag="open_menu",
            message="must_never_execute",
        ),
        unregistered,
    )

    registry = LearnedCapabilityRegistryRepository(library.root, library_repository=library)
    registry.synchronize()

    kernel = BrainTaskKernel()
    session = kernel.create_session(
        session_id="brain.task.session.p2s0.validation",
        goal_ref="goal:p2s0:open_menu",
        goal_summary="Open the menu using a learned reusable Player-2 skill.",
        constraints=("Reuse a current admitted learned skill when available.",),
    )
    now = int(time.time() * 1000)
    work = BrainTaskWorkItem(
        work_ref="brain.work.p2s0.validation.open_menu",
        work_kind="ACTION_PROPOSAL",
        route_ticket_id="route.ticket.p2s0.validation.open_menu",
        route_owner=ACTION_ROUTE_OWNER,
        route_effect="PROPOSE_LOCAL_CANONICAL_ACTION",
        source_turn_id="turn.p2s0.validation.open_menu",
        summary="Open the menu now.",
        subject_ref="semantic_action:open_menu",
        candidate_ref="",
        provider_id="p2s0.validation",
        model_id="none",
        evidence_refs=("evidence:p2s0:menu_closed",),
        constraint_refs=(),
        created_at_ms=now,
        arguments={"semantic_action": "open_menu"},
    )
    session.outstanding_work[work.work_ref] = work
    fresh = create_brain_context_source_fact(
        kind="FRESH_EVIDENCE",
        ref="evidence:p2s0:menu_closed",
        source_schema="p2s0_validation_scene_v0_1",
        payload={"ui": {"menu_open": False}, "semantic_action": "open_menu"},
        summary="Current fresh scene says the menu is closed and can be opened.",
        observed_at_ms=now,
        expires_at_ms=now + 120_000,
        freshness="FRESH",
        priority=100,
        provenance_refs=("frame:p2s0:validation",),
        relevance_terms=("open", "menu", "open_menu"),
    )
    projection = project_brain_context(
        goal_ref=session.goal_ref,
        goal_summary=session.goal_summary,
        constraints=session.constraints,
        source_facts=(fresh,) + kernel.outstanding_work_source_facts(session.session_id, now_ms=now),
        now_ms=now,
        projection_id="brain.context.projection.p2s0.validation",
    )

    outcome = dispatch_resident_learned_skill_once(
        kernel,
        registry,
        session_id=session.session_id,
        work_ref=work.work_ref,
        current_projection=projection,
        max_candidates=8,
        max_steps=20,
        run_timeout_ms=5_000,
        application_run_owner=CanonicalApplicationRunService(),
    )
    safe = outcome.safe_dict()
    safe_serialized = json.dumps(safe, ensure_ascii=False, sort_keys=True)
    authority = resident_learned_skill_dispatch_authority_facts()
    selected_ok = outcome.plan.selected_display_name == TARGET_DISPLAY
    unregistered_hidden = "Open Menu Unregistered Contamination" not in safe_serialized
    private_identity_hidden = all(
        token not in safe_serialized
        for token in (
            "capability.p2s0.validation.open_menu",
            str(target),
            str(decoy),
            str(unregistered),
            outcome.plan.binding.binding_id,
            outcome.plan.binding.project_sha256,
            outcome.plan.selected_entry.entry_key,
        )
    )
    work_resolved = not kernel.session(session.session_id).pending_work()
    safe_loopback = (
        outcome.recent_action_fact.kind == "RECENT_ACTION_RESULT"
        and outcome.recent_action_fact.payload.get("selected_display_name") == TARGET_DISPLAY
        and "binding_id" not in json.dumps(outcome.recent_action_fact.to_dict(), sort_keys=True)
    )
    result_semantics_ok = (
        outcome.be5_result.status == "EFFECT_UNKNOWN"
        and outcome.be5_result.execution_completed
        and not outcome.be5_result.retry_safe
    )
    gates = {
        "two_registered_candidates_and_unregistered_contamination": len(outcome.plan.candidates) == 2 and unregistered_hidden,
        "product_owned_semantic_selection": selected_ok,
        "exact_selected_asset_resolution": bool(outcome.plan.selected_path.is_file()),
        "private_identity_not_projected": private_identity_hidden,
        "existing_be5_canonical_dispatch": result_semantics_ok,
        "same_resident_session_work_resolved": work_resolved,
        "sanitized_recent_action_result_loopback": safe_loopback,
        "no_second_runtime_scheduler_provider_or_reauthoring": (
            authority["second_runtime_present"] is False
            and authority["background_scheduler_present"] is False
            and authority["provider_invocation_present"] is False
            and authority["brain_reauthoring_present"] is False
            and authority["automatic_retry"] is False
        ),
    }
    report = {
        "schema": REPORT_SCHEMA,
        "ok": all(gates.values()),
        "gates": gates,
        "facts": {
            "candidate_count": len(outcome.plan.candidates),
            "selected_display_name": outcome.plan.selected_display_name,
            "result_status": outcome.be5_result.status,
            "execution_completed": outcome.be5_result.execution_completed,
            "retry_safe": outcome.be5_result.retry_safe,
            "pending_work_after": len(kernel.session(session.session_id).pending_work()),
            "directory_crawl": False,
            "provider_calls": 0,
            "brain_reauthoring_calls": 0,
            "real_input": False,
            "background_scheduler": False,
            "second_runtime": False,
            "canonical_product_service_reused": True,
            "standard_compiler_required": True,
            "unique_runner_required": True,
        },
        "safe_outcome": safe,
    }
    report_path = root / "v473_p2s0_report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    report["report_path"] = str(report_path)
    return report


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", default="")
    args = parser.parse_args()
    output_dir = Path(args.output_dir).expanduser().resolve() if args.output_dir else None
    report = run_validation(output_dir)
    print(
        "[P2S0 PRODUCT] "
        f"ok={report['ok']} candidates={report['facts']['candidate_count']} "
        f"selected={report['facts']['selected_display_name']!r} "
        f"status={report['facts']['result_status']} "
        f"pending_after={report['facts']['pending_work_after']}"
    )
    print(f"[REPORT] {report['report_path']}")
    if report["ok"]:
        print("[OK] P2S0 Resident learned skill dispatch product path passed.")
        return 0
    print("[ERROR] P2S0 Resident learned skill dispatch product path failed.")
    for name, ok in report["gates"].items():
        if not ok:
            print(f"  - {name}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
