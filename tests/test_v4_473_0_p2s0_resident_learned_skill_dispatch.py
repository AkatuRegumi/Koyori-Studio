from __future__ import annotations

import ast
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import time

import pytest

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
    ResidentLearnedSkillDispatchError,
    dispatch_resident_learned_skill_once,
    execute_resident_learned_skill_dispatch_plan,
    plan_resident_learned_skill_dispatch,
    resident_learned_skill_dispatch_authority_facts,
)


REGRESSION_META = {
    "tiers": ("focused", "resident", "learned_capability", "player2"),
    "area": "v473_p2s0_resident_learned_skill_dispatch",
    "serial": True,
    "parallel_safe": False,
    "writes": ("tmp_path",),
    "source_chain": True,
    "materializes_shared_artifact": False,
}

ROOT = Path(__file__).resolve().parents[1]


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
        nodes=[
            BlueprintV2Node(
                id="skill_log",
                spec="core.log",
                params={"message": message},
            )
        ],
        blueprint_interface=BlueprintInterfaceDefinition(
            interface_id=f"interface.{capability_id}",
            definition_document_id=f"definition.{capability_id}",
            revision_or_hash=f"sha256:{capability_id}-interface-v1",
            ports=[
                BlueprintInterfacePort(
                    "start", "Start", "input", "exec", "exec", required=True
                ),
                BlueprintInterfacePort(
                    "completed", "Completed", "output", "exec", "exec"
                ),
            ],
            bindings=[
                BlueprintInterfaceBinding("start", "skill_log", "exec_in"),
                BlueprintInterfaceBinding("completed", "skill_log", "success"),
            ],
        ),
        settings={"real_input": False, "dry_run": True},
        meta={"p2s0_skill": True},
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


def _register_skill(
    library: LearnedBehaviorLibraryRepository,
    *,
    capability_id: str,
    display_name: str,
    semantic_tag: str,
    message: str,
) -> Path:
    target = (
        library.assets_dir
        / capability_id.replace(".", "_")
        / "capability.blueprint_v2.json"
    )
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
        learning_scope_id="scope.p2s0",
        goal_id=f"goal.{semantic_tag}",
        environment_contract={
            "contract_id": "environment.p2s0",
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
        source_behavior_definition_digest=(
            "sha256:" + sha256(capability_id.encode("utf-8")).hexdigest()
        ),
        source_catalog_revision="catalog.p2s0",
        promotion_policy_id="p2s0.fixture",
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
                source_kind="p2s0_fixture",
                source_reference=f"fixture:{capability_id}",
                evidence_ids=(f"evidence.{capability_id}",),
                membership_policy_id="p2s0.fixture",
            )
        ]
    )
    assert registered.ok is True
    return target.resolve()


def _library_fixture(tmp_path: Path, *, ambiguous: bool = False):
    library = LearnedBehaviorLibraryRepository(tmp_path / "library")
    target = _register_skill(
        library,
        capability_id="capability.p2s0.open_menu",
        display_name="Open Menu Reusable Skill",
        semantic_tag="open_menu",
        message="p2s0_open_menu_skill_executed",
    )
    decoy = _register_skill(
        library,
        capability_id="capability.p2s0.decoy",
        display_name=("Open Menu Reusable Skill" if ambiguous else "Use Potion Reusable Skill"),
        semantic_tag=("open_menu" if ambiguous else "use_potion"),
        message="p2s0_decoy_skill_executed",
    )
    unregistered = library.assets_dir / "unregistered.blueprint_v2.json"
    save_blueprint_v2(
        _skill_project(
            capability_id="capability.p2s0.unregistered",
            display_name="Open Menu Unregistered Contamination",
            semantic_tag="open_menu",
            message="must_never_be_selected",
        ),
        unregistered,
    )
    registry = LearnedCapabilityRegistryRepository(
        library.root,
        library_repository=library,
    )
    registry.synchronize()
    return library, registry, target, decoy, unregistered.resolve()


def _session_with_action() -> tuple[BrainTaskKernel, object, BrainTaskWorkItem]:
    kernel = BrainTaskKernel()
    session = kernel.create_session(
        session_id="brain.task.session.p2s0",
        goal_ref="goal:p2s0:open_menu",
        goal_summary="Open the menu using a learned reusable Player-2 skill.",
        constraints=("Reuse an admitted current learned skill when available.",),
    )
    work = BrainTaskWorkItem(
        work_ref="brain.work.p2s0.open_menu",
        work_kind="ACTION_PROPOSAL",
        route_ticket_id="route.ticket.p2s0.open_menu",
        route_owner=ACTION_ROUTE_OWNER,
        route_effect="PROPOSE_LOCAL_CANONICAL_ACTION",
        source_turn_id="turn.p2s0.open_menu",
        summary="Open the menu now.",
        subject_ref="semantic_action:open_menu",
        candidate_ref="",
        provider_id="fixture.p2s0",
        model_id="fixture-model",
        evidence_refs=("evidence:p2s0:menu_closed",),
        constraint_refs=(),
        created_at_ms=int(time.time() * 1000),
        arguments={"semantic_action": "open_menu"},
    )
    session.outstanding_work[work.work_ref] = work
    return kernel, session, work


def _projection(kernel: BrainTaskKernel, session, *, fresh: bool = True, extra=()):
    now = int(time.time() * 1000)
    facts = []
    if fresh:
        facts.append(
            create_brain_context_source_fact(
                kind="FRESH_EVIDENCE",
                ref="evidence:p2s0:menu_closed",
                source_schema="p2s0_scene_fact_v0_1",
                payload={"ui": {"menu_open": False}, "semantic_action": "open_menu"},
                summary="Current fresh scene says the menu is closed and can be opened.",
                observed_at_ms=now,
                expires_at_ms=now + 120_000,
                freshness="FRESH",
                priority=100,
                provenance_refs=("frame:p2s0:1",),
                relevance_terms=("open", "menu", "open_menu"),
            )
        )
    facts.extend(kernel.outstanding_work_source_facts(session.session_id, now_ms=now))
    facts.extend(extra)
    return project_brain_context(
        goal_ref=session.goal_ref,
        goal_summary=session.goal_summary,
        constraints=session.constraints,
        source_facts=tuple(facts),
        now_ms=now,
        projection_id="brain.context.projection.p2s0",
    )


def test_p2s0_product_owned_registry_selection_finds_target_without_internal_identity_leak(tmp_path: Path) -> None:
    _library, registry, _target, _decoy, unregistered = _library_fixture(tmp_path)
    kernel, session, work = _session_with_action()
    plan = plan_resident_learned_skill_dispatch(
        kernel,
        registry,
        session_id=session.session_id,
        work_ref=work.work_ref,
        current_projection=_projection(kernel, session),
        max_candidates=8,
    )
    safe = plan.safe_dict()
    serialized = json.dumps(safe, ensure_ascii=False, sort_keys=True)

    assert safe["candidate_count"] == 2
    assert safe["selected_display_name"] == "Open Menu Reusable Skill"
    assert safe["directory_crawl"] is False
    assert safe["ephemeral_be5_binding_product_owned"] is True
    assert safe["internal_binding_exposed"] is False
    assert safe["filesystem_locator_exposed"] is False
    assert safe["artifact_digest_exposed"] is False
    assert safe["registry_storage_identity_exposed"] is False
    assert safe["brain_reauthoring_invoked"] is False
    assert "capability.p2s0.open_menu" not in serialized
    assert "entry_key" not in serialized
    assert "blueprint_sha" not in serialized
    assert "manifest_sha" not in serialized
    assert str(unregistered) not in serialized
    assert all(row["display_name"] != "Open Menu Unregistered Contamination" for row in safe["candidates"])


def test_p2s0_dispatch_reuses_existing_be5_and_returns_sanitized_recent_action_fact(tmp_path: Path) -> None:
    _library, registry, _target, _decoy, _unregistered = _library_fixture(tmp_path)
    kernel, session, work = _session_with_action()
    projection = _projection(kernel, session)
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

    assert outcome.be5_result.session_id == session.session_id
    assert outcome.be5_result.status == "EFFECT_UNKNOWN"
    assert outcome.be5_result.execution_completed is True
    assert outcome.be5_result.retry_safe is False
    assert not kernel.session(session.session_id).pending_work()

    fact = outcome.recent_action_fact
    assert fact.kind == "RECENT_ACTION_RESULT"
    payload = fact.payload
    assert payload["selected_display_name"] == "Open Menu Reusable Skill"
    assert payload["status"] == "EFFECT_UNKNOWN"
    assert payload["effect_known"] is False
    assert payload["blind_retry_allowed"] is False
    serialized = json.dumps(fact.to_dict(), ensure_ascii=False, sort_keys=True)
    for forbidden in (
        "binding_id",
        "project_path",
        "project_sha256",
        "entry_key",
        "manifest_sha256",
        "blueprint_sha256",
        "capability.p2s0.open_menu",
    ):
        assert forbidden not in serialized

    next_projection = _projection(kernel, session, extra=(fact,))
    recent = [item for item in next_projection.selected if item.source.kind == "RECENT_ACTION_RESULT"]
    assert recent
    assert recent[0].source.ref == outcome.be5_result.result_id
    assert recent[0].source.payload["selected_display_name"] == "Open Menu Reusable Skill"


def test_p2s0_split_plan_executes_only_against_the_projection_it_was_planned_from(tmp_path: Path) -> None:
    _library, registry, _target, _decoy, _unregistered = _library_fixture(tmp_path)
    kernel, session, work = _session_with_action()
    projection = _projection(kernel, session)
    plan = plan_resident_learned_skill_dispatch(
        kernel,
        registry,
        session_id=session.session_id,
        work_ref=work.work_ref,
        current_projection=projection,
        max_candidates=8,
    )

    different = project_brain_context(
        goal_ref=session.goal_ref,
        goal_summary=session.goal_summary + " Different projection identity.",
        constraints=session.constraints,
        source_facts=tuple(
            item.source
            for item in projection.selected
            if item.source.kind not in {"GOAL", "AUTHORITY", "CONSTRAINT"}
        ),
        now_ms=int(time.time() * 1000),
        projection_id="brain.context.projection.p2s0.changed",
    )
    with pytest.raises(
        ResidentLearnedSkillDispatchError,
        match="P2S0_PLAN_PROJECTION_DIGEST_MISMATCH",
    ):
        execute_resident_learned_skill_dispatch_plan(
            kernel,
            registry,
            plan,
            current_projection=different,
            max_steps=20,
            run_timeout_ms=5_000,
            application_run_owner=CanonicalApplicationRunService(),
        )
    assert kernel.session(session.session_id).outstanding_work[work.work_ref].status == "PENDING"


def test_p2s0_split_plan_cannot_be_rehomed_to_a_different_registry_root(tmp_path: Path) -> None:
    _library, registry, _target, _decoy, _unregistered = _library_fixture(tmp_path)
    kernel, session, work = _session_with_action()
    projection = _projection(kernel, session)
    plan = plan_resident_learned_skill_dispatch(
        kernel,
        registry,
        session_id=session.session_id,
        work_ref=work.work_ref,
        current_projection=projection,
        max_candidates=8,
    )
    other_library = LearnedBehaviorLibraryRepository(tmp_path / "other_library")
    other_registry = LearnedCapabilityRegistryRepository(
        other_library.root,
        library_repository=other_library,
    )

    with pytest.raises(
        ResidentLearnedSkillDispatchError,
        match="P2S0_PLAN_REGISTRY_ROOT_MISMATCH",
    ):
        execute_resident_learned_skill_dispatch_plan(
            kernel,
            other_registry,
            plan,
            current_projection=projection,
            application_run_owner=CanonicalApplicationRunService(),
        )
    assert kernel.session(session.session_id).outstanding_work[work.work_ref].status == "PENDING"


def test_p2s0_split_plan_fails_closed_when_registry_revision_changes(tmp_path: Path) -> None:
    library, registry, _target, _decoy, _unregistered = _library_fixture(tmp_path)
    kernel, session, work = _session_with_action()
    projection = _projection(kernel, session)
    plan = plan_resident_learned_skill_dispatch(
        kernel,
        registry,
        session_id=session.session_id,
        work_ref=work.work_ref,
        current_projection=projection,
        max_candidates=8,
    )

    _register_skill(
        library,
        capability_id="capability.p2s0.newly_promoted_after_plan",
        display_name="Newly Promoted After Plan",
        semantic_tag="later_skill",
        message="later_skill",
    )
    registry.synchronize()

    with pytest.raises(
        ResidentLearnedSkillDispatchError,
        match="P2S0_PLAN_REGISTRY_REVISION_CHANGED",
    ):
        execute_resident_learned_skill_dispatch_plan(
            kernel,
            registry,
            plan,
            current_projection=projection,
            max_steps=20,
            run_timeout_ms=5_000,
            application_run_owner=CanonicalApplicationRunService(),
        )
    assert kernel.session(session.session_id).outstanding_work[work.work_ref].status == "PENDING"


def test_p2s0_split_plan_rechecks_selected_asset_before_canonical_execution(tmp_path: Path) -> None:
    _library, registry, target, _decoy, _unregistered = _library_fixture(tmp_path)
    kernel, session, work = _session_with_action()
    projection = _projection(kernel, session)
    plan = plan_resident_learned_skill_dispatch(
        kernel,
        registry,
        session_id=session.session_id,
        work_ref=work.work_ref,
        current_projection=projection,
        max_candidates=8,
    )
    target.write_text(target.read_text(encoding="utf-8") + "\n", encoding="utf-8")

    with pytest.raises(
        ResidentLearnedSkillDispatchError,
        match="P2S0_SELECTED_SKILL_INTEGRITY_INVALID",
    ):
        execute_resident_learned_skill_dispatch_plan(
            kernel,
            registry,
            plan,
            current_projection=projection,
            max_steps=20,
            run_timeout_ms=5_000,
            application_run_owner=CanonicalApplicationRunService(),
        )
    assert kernel.session(session.session_id).outstanding_work[work.work_ref].status == "PENDING"


def test_p2s0_requires_fresh_current_evidence_before_registry_to_body_handoff(tmp_path: Path) -> None:
    _library, registry, *_ = _library_fixture(tmp_path)
    kernel, session, work = _session_with_action()
    with pytest.raises(ResidentLearnedSkillDispatchError, match="P2S0_FRESH_CURRENT_EVIDENCE_REQUIRED"):
        plan_resident_learned_skill_dispatch(
            kernel,
            registry,
            session_id=session.session_id,
            work_ref=work.work_ref,
            current_projection=_projection(kernel, session, fresh=False),
        )


def test_p2s0_ambiguous_learned_skill_match_fails_closed_without_execution(tmp_path: Path) -> None:
    _library, registry, *_ = _library_fixture(tmp_path, ambiguous=True)
    kernel, session, work = _session_with_action()
    with pytest.raises(ResidentLearnedSkillDispatchError, match="P2S0_AMBIGUOUS_LEARNED_SKILL_MATCH"):
        plan_resident_learned_skill_dispatch(
            kernel,
            registry,
            session_id=session.session_id,
            work_ref=work.work_ref,
            current_projection=_projection(kernel, session),
            max_candidates=8,
        )
    assert kernel.session(session.session_id).pending_work()


def test_p2s0_selected_asset_drift_fails_closed_instead_of_falling_to_decoy(tmp_path: Path) -> None:
    _library, registry, target, _decoy, _unregistered = _library_fixture(tmp_path)
    kernel, session, work = _session_with_action()
    target.write_text(target.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    with pytest.raises(ResidentLearnedSkillDispatchError, match="P2S0_SELECTED_SKILL_INTEGRITY_INVALID"):
        plan_resident_learned_skill_dispatch(
            kernel,
            registry,
            session_id=session.session_id,
            work_ref=work.work_ref,
            current_projection=_projection(kernel, session),
            max_candidates=8,
        )
    assert kernel.session(session.session_id).pending_work()


def test_p2s0_direct_tool_entry_bootstraps_repository_root_and_runs(tmp_path: Path) -> None:
    tool = ROOT / "tools" / "v473_p2s0_resident_learned_skill_dispatch.py"
    completed = subprocess.run(
        [
            sys.executable,
            str(tool),
            "--output-dir",
            str(tmp_path / "direct-tool"),
        ],
        cwd=ROOT,
        text=True,
        capture_output=True,
        timeout=30,
        check=False,
    )
    assert completed.returncode == 0, completed.stdout + "\n" + completed.stderr
    assert "[OK] P2S0 Resident learned skill dispatch product path passed." in completed.stdout


def test_p2s0_authority_inventory_proves_bridge_is_not_second_runtime_scheduler_or_authoring_path() -> None:
    facts = resident_learned_skill_dispatch_authority_facts()
    assert facts["brain_task_session_reused"] is True
    assert facts["learned_behavior_library_reused"] is True
    assert facts["learned_capability_registry_reused"] is True
    assert facts["decisive_current_grounding_required"] is True
    assert facts["goal_summary_cannot_alone_make_skill_applicable"] is True
    assert facts["plan_execute_split_available"] is True
    assert facts["plan_projection_identity_pinned"] is True
    assert facts["plan_registry_root_pinned"] is True
    assert facts["plan_registry_revision_pinned"] is True
    assert facts["selected_asset_reverified_before_execution"] is True
    assert facts["ephemeral_be5_binding_product_owned"] is True
    assert facts["brain_action_closed_loop_reused"] is True
    assert facts["canonical_product_service_reused"] is True
    assert facts["standard_compiler_required"] is True
    assert facts["unique_runner_required"] is True
    assert facts["second_runtime_present"] is False
    assert facts["background_scheduler_present"] is False
    assert facts["provider_invocation_present"] is False
    assert facts["brain_reauthoring_present"] is False
    assert facts["direct_runner_authority"] is False
    assert facts["direct_input_authority"] is False
    assert facts["automatic_retry"] is False

    source = (ROOT / "automation_studio" / "resident_learned_skill_dispatch.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported_modules = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported_modules.add(node.module or "")
    forbidden = (
        "runtime_plan",
        "runner",
        "input_service",
        "desktop_actuation",
        "brain_provider_host",
        "brain_authored",
        "product_owned_skill_library_selection",
    )
    assert not any(fragment in name for name in imported_modules for fragment in forbidden)
    assert "automation_studio.brain_action_closed_loop" in imported_modules
    assert "automation_studio.learned_capability_registry" in imported_modules
