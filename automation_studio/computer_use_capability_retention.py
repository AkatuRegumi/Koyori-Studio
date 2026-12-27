"""Explicitly retain verified desktop tasks and reuse only exact admitted revisions."""

from dataclasses import dataclass, replace
from hashlib import sha256
import json
from pathlib import Path, PureWindowsPath
from tempfile import TemporaryDirectory

from automation_studio.blueprint_runtime_product import compile_saved_blueprint_product
from automation_studio.blueprint_v2 import load_blueprint_v2, project_uid, save_blueprint_v2
from automation_studio.canonical_application_run_service import APPLICATION_MODE_LIVE_AUTO, CanonicalApplicationRunRequest
from automation_studio.cognitive_state import create_cognitive_state
from automation_studio.computer_use_action import (
    DESKTOP_INPUT, ComputerUseRejection, DesktopObservation, _high_impact_keys, _key,
    bind_desktop_replay_interface, compose_verified_desktop_blueprint, window_policy,
)
from automation_studio.deliberation_operation_scheduler import DeliberationBudget
from automation_studio.input_backend_registry import FOREGROUND_POINTER_MODES
from automation_studio.learned_behavior_library import LearnedBehaviorLibraryManifestAsset
from automation_studio.learned_capability_manifest import (
    LEARNED_CAPABILITY_MANIFEST_CONTRACT, LEARNED_CAPABILITY_MANIFEST_SCHEMA,
    LearnedCapabilityManifest, compute_learned_capability_content_hash, learned_capability_revision_id,
    learned_capability_port_signatures,
    load_learned_capability_manifest, manifest_path_for_blueprint, save_learned_capability_manifest,
    validate_manifest_blueprint_integrity,
)
from automation_studio.learned_capability_registry import (
    LearnedCapabilityRegistryEntry, LearnedCapabilityRegistryQuery,
    create_default_learned_capability_registry_repository,
)
from automation_studio.model_free_deliberation import ModelFreeDeliberationResult, ModelFreeDeliberationLoop


FAMILY = "desktop_computer_use"
ORIGIN = "computer_use_verified_replay"
AUTHORED_ORIGIN = "authored_saved_blueprint"


def _file_hash(path: Path) -> str:
    return "sha256:" + sha256(path.read_bytes()).hexdigest()


def _requirements(project, actions, policy):
    goals = [value for node in project.nodes
             if node.spec == "data.literal" and isinstance(value := node.params.get("value"), dict)
             and value.get("schema") == "environment_goal_request_v0_1"]
    targets = [goal["target"] for goal in goals]
    selectors = sorted({(target["process_name"], target.get("title_contains", "")) for target in targets})
    tools = sorted({(a.params["provider_id"], a.params["capability_id"]) for a in actions if a.kind == "mcp_call"})
    required_actions = {a.kind for a in actions}
    if any(goal["side_effect_policy"] == "FOCUS_WINDOW" for goal in goals):
        required_actions.add("focus_window")
    return {
        "execution_scope": policy.scope, "monitor_index": policy.monitor_index,
        "window_selectors": [list(selector) for selector in selectors],
        "read_only_mcp": [list(pair) for pair in tools],
        "actions": sorted(required_actions),
    }


def retain_computer_use_blueprint(loop, *, confirmed: bool, display_name: str, semantic_tags=(), registry=None):
    """Publish an unedited export of verified steps after explicit operator approval."""
    if confirmed is not True:
        raise ComputerUseRejection("COMPUTER_USE_RETENTION_CONFIRMATION_REQUIRED")
    actions, evidence = loop.retention_evidence()
    display_name = display_name.strip()
    if not display_name:
        raise ComputerUseRejection("COMPUTER_USE_CAPABILITY_NAME_REQUIRED")
    registry = registry if registry is not None else create_default_learned_capability_registry_repository()
    library = registry.library_repository
    goal = loop.session.goal_summary
    triggers = {tag.strip() for tag in semantic_tags if tag.strip()} | {goal}
    tags = set(triggers)
    project = compose_verified_desktop_blueprint(actions, loop.policy)
    project.name = display_name
    required = _requirements(project, actions, loop.policy)
    tags.update(process for process, _ in required["window_selectors"])
    tags.update(f"{provider}/{tool}" for provider, tool in required["read_only_mcp"])
    identity = json.dumps([loop.session.session_id, display_name, sorted(tags)], ensure_ascii=False)
    capability_id = "computer.use." + sha256(identity.encode()).hexdigest()[:24]
    export = bind_desktop_replay_interface(project, capability_id)
    interface = project.blueprint_interface
    inputs, outputs = learned_capability_port_signatures(project)
    effect = "FOCUS_WINDOW" if "focus_window" in required["actions"] else "OBSERVE"
    project.project_capability_exports = [replace(export, display_name=display_name, description=goal,
        metadata={"capability_tags": sorted(tags), "side_effect_policy": effect})]
    library.assets_dir.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=library.assets_dir, prefix=".computer_use_") as folder:
        staged = Path(folder) / "asset"
        path = staged / "capability.blueprint_v2.json"
        save_blueprint_v2(project, path)
        compile_saved_blueprint_product(path)
        blueprint_hash = _file_hash(path)
        data = {
            "schema": LEARNED_CAPABILITY_MANIFEST_SCHEMA, "contract": LEARNED_CAPABILITY_MANIFEST_CONTRACT,
            "capability_id": capability_id, "intent_family": FAMILY, "admission_state": "approved",
            "display_name": display_name, "description": goal, "semantic_tags": sorted(tags),
            "intent_signature": {"goal": goal, "exact_goal_or_trigger": sorted(map(_normalize_trigger, triggers))},
            "typed_inputs": [port.to_dict() for port in inputs], "typed_outputs": [port.to_dict() for port in outputs],
            "verification": {"kind": "canonical_step_receipts", "run_ids": list(evidence),
                             "terminal_input_release_confirmed": True},
            "effect_signature": {"kind": "verified_desktop_blueprint"}, "applicability": required,
            "provenance": {"source_kind": ORIGIN, "session_id": loop.session.session_id},
            "side_effect_policy": effect,
            "executable_blueprint_ref": {
                "blueprint_sha256": blueprint_hash, "project_uid": project_uid(project),
                "capability_export_id": export.capability_id,
                "capability_export_revision": export.capability_revision_or_hash,
                "interface_id": interface.interface_id, "interface_revision": interface.revision_or_hash,
                "definition_document_id": interface.definition_document_id, "relative_locator": path.name,
            },
        }
        data["content_hash"] = compute_learned_capability_content_hash(data)
        data["revision"] = learned_capability_revision_id(capability_id=capability_id,
            behavior_revision_id=loop.session.session_id, content_hash=data["content_hash"])
        manifest = LearnedCapabilityManifest.from_dict(data)
        destination = library.destination_for_capability_revision(capability_id, manifest.revision)
        save_learned_capability_manifest(manifest, manifest_path_for_blueprint(path))
        try:
            staged.rename(destination.parent)
        except FileExistsError:
            # Repeated approval publishes the same immutable artifact pair.
            existing = load_learned_capability_manifest(manifest_path_for_blueprint(destination))
            if existing.to_dict() != manifest.to_dict():
                raise ComputerUseRejection("COMPUTER_USE_RETENTION_ASSET_CONFLICT")
            validate_manifest_blueprint_integrity(existing, destination)
    manifest_path = manifest_path_for_blueprint(destination)
    registration = library.register_manifest_assets([LearnedBehaviorLibraryManifestAsset(
        membership_revision_id=manifest.revision, capability_id=capability_id,
        learned_capability_revision=manifest.revision, learned_capability_content_hash=manifest.content_hash,
        asset_path=str(destination), manifest_path=str(manifest_path), blueprint_sha256=blueprint_hash,
        manifest_sha256=_file_hash(manifest_path), source_kind=ORIGIN, source_reference=loop.session.session_id,
        evidence_ids=evidence, membership_policy_id="computer_use_explicit_retention",
    )])
    if not registration.ok:
        raise ComputerUseRejection(registration.error_code)
    registry.synchronize()
    return manifest


@dataclass(frozen=True)
class ComputerUseReuseDecision:
    deliberation: ModelFreeDeliberationResult
    registry_root: Path
    entry: LearnedCapabilityRegistryEntry | None
    memory_revision: int | None
    rejection: str = ""


def _window_matches(window, process, title):
    return (PureWindowsPath(window.process_executable).name.casefold() == process.casefold()
            and title.casefold() in window.title.casefold())


def _scope_observation(loop):
    geometry = loop.capture.scope_geometry(loop.policy.monitor_index)
    return DesktopObservation("", tuple(geometry["region"]), geometry, 0, (), 0)


def _authored_replay_requirements(path, capability_id):
    """Re-read the pinned graph; authored metadata cannot narrow its input footprint."""
    project = load_blueprint_v2(path)
    if not any(export.enabled and export.capability_id == capability_id
               and export.metadata.get("computer_use_review_goal") for export in project.project_capability_exports):
        raise ComputerUseRejection("COMPUTER_USE_RETENTION_REPLAY_EXPORT_REQUIRED")
    actions_by_spec = {spec: kind for kind, (spec, _) in DESKTOP_INPUT.items() if kind != "right_click"}
    passive = {
        "core.start", "core.log", "core.wait", "core.fail", "data.literal", "desktop.resolve_target",
        "desktop.admit_target_binding", "desktop.consume_target_binding", "orchestrator.scene_state_source",
        "vision.wait_template_match", "vision.ocr_read", "target.from_recognition",
        "target.from_scene_state",
        "target.from_structured_geometry", "perception.await_fresh_observation", "perception.verify_action_effect",
        "resource.template_image", "resource.region", "resource.capture_source", "resource.capture_transport",
        "resource.output_transport", "resource.supervised_desktop_io_policy", "resource.desktop_operator_profile",
    }
    if project.subblueprint_instances or project.watchers or any(
        node.spec not in passive and node.spec not in actions_by_spec for node in project.nodes
    ):
        raise ComputerUseRejection("COMPUTER_USE_RETENTION_UNSUPPORTED_REPLAY_NODE")
    resources = {row.id: row for row in project.resources}
    actions, windows = set(), set()
    for node in project.nodes:
        if node.spec in {"resource.capture_source", "resource.capture_transport", "resource.output_transport"}:
            resource = resources.get(node.params.get("resource_id"))
            if resource is None or node.spec != f"resource.{resource.resource_type}":
                raise ComputerUseRejection("COMPUTER_USE_RETENTION_REPLAY_RESOURCE_REQUIRED")
        action = actions_by_spec.get(node.spec)
        if action:
            if action in {"double_click", "drag"} and node.params.get("button", "left") != "left":
                raise ComputerUseRejection("COMPUTER_USE_RETENTION_ACTION_NOT_ALLOWED")
            if action == "click":
                button = node.params.get("button", "left")
                if button not in {"left", "right"}:
                    raise ComputerUseRejection("COMPUTER_USE_RETENTION_ACTION_NOT_ALLOWED")
                action = "right_click" if button == "right" else "click"
            if any(edge.kind == "data" and edge.dst_node == node.id
                   and edge.dst_port not in {"target", "from_target", "to_target"} for edge in project.edges):
                raise ComputerUseRejection("COMPUTER_USE_RETENTION_DYNAMIC_INPUT_NOT_ALLOWED")
            key_field = {"key_press": ("key", ""), "hotkey": ("keys", "+"),
                         "key_sequence": ("sequence", ",")}.get(action)
            if key_field:
                field, separator = key_field
                value = node.params.get(field, "")
                keys = value.replace(",", " ").split() if action == "key_sequence" else (
                    value.split(separator) if separator else [value])
                if _high_impact_keys(_key(key.strip()) for key in keys):
                    raise ComputerUseRejection("COMPUTER_USE_RETENTION_ACTION_REQUIRES_CONFIRMATION")
            actions.add(action)
        value = node.params.get("value")
        if node.spec == "data.literal" and isinstance(value, dict) and value.get("schema") == "environment_goal_request_v0_1":
            target = value.get("target", {})
            if (value.get("preferred_strategies") != ["window_rebind"]
                    or value.get("side_effect_policy") not in {"OBSERVE", "FOCUS_WINDOW"}
                    or target.get("kind") != "window" or not target.get("process_name")):
                raise ComputerUseRejection("COMPUTER_USE_RETENTION_REPLAY_WINDOW_REQUIRED")
            windows.add((target["process_name"], target.get("title_contains", "")))
            if value["side_effect_policy"] == "FOCUS_WINDOW":
                actions.add("focus_window")
    sources = [row.value for row in resources.values() if row.resource_type == "capture_source"]
    scope = project.settings.get("execution_scope")
    if len(sources) != 1 or not windows or scope not in {"DISPLAY", "DESKTOP"}:
        raise ComputerUseRejection("COMPUTER_USE_RETENTION_SCOPE_CHANGED")
    if sources[0].get("source_kind") != {"DISPLAY": "display", "DESKTOP": "virtual_desktop"}[scope]:
        raise ComputerUseRejection("COMPUTER_USE_RETENTION_SCOPE_CHANGED")
    for row in resources.values():
        if (row.resource_type == "output_transport" and row.value.get("backend_id") != "foreground_pyautogui"
                or row.resource_type == "capture_transport" and row.value.get("provider_id") != "mss_virtual_desktop"):
            raise ComputerUseRejection("COMPUTER_USE_RETENTION_UNSUPPORTED_REPLAY_TRANSPORT")
        if (row.resource_type == "output_transport"
                and row.value.get("settings", {}).get("pointer_mode", "set_cursor_pos") not in FOREGROUND_POINTER_MODES):
            raise ComputerUseRejection("FOREGROUND_POINTER_MODE_INVALID")
    return {"execution_scope": scope, "monitor_index": sources[0].get("monitor_index", 0),
            "actions": sorted(actions), "window_selectors": sorted(windows), "read_only_mcp": []}


def _replay_requirements(entry, path):
    if entry.provenance.get("source_kind") == AUTHORED_ORIGIN:
        return _authored_replay_requirements(path, entry.capability_id)
    return entry.applicability


def _check_policy(required, loop):
    policy = loop.policy
    if not policy.confirmed_real_input:
        raise ComputerUseRejection("COMPUTER_USE_RETENTION_INPUT_AUTHORIZATION_REQUIRED")
    if required["execution_scope"] != policy.scope or required["monitor_index"] != policy.monitor_index:
        raise ComputerUseRejection("COMPUTER_USE_RETENTION_SCOPE_CHANGED")
    if set(required["actions"]) - set(policy.allowed_actions) or set(required["actions"]) & set(policy.sensitive_actions):
        raise ComputerUseRejection("COMPUTER_USE_RETENTION_ACTION_NOT_ALLOWED")
    if not policy.any_visible_window:
        for process, _ in required["window_selectors"]:
            if not any(rule.process.casefold() == process.casefold() and not rule.sensitive for rule in policy.windows):
                raise ComputerUseRejection("COMPUTER_USE_RETENTION_WINDOW_NOT_ALLOWED")
    if required["window_selectors"]:
        windows = loop.windows.list_windows()
        scope = _scope_observation(loop)
        for process, title in required["window_selectors"]:
            matches = [window for window in windows if _window_matches(window, process, title)]
            if matches and all(window_policy(window, scope, policy) != ("", False) for window in matches):
                raise ComputerUseRejection("COMPUTER_USE_RETENTION_WINDOW_NOT_ALLOWED")
    for pair in map(tuple, required["read_only_mcp"]):
        if pair not in policy.approved_external_capabilities:
            raise ComputerUseRejection("COMPUTER_USE_RETENTION_MCP_NOT_ALLOWED")
        approved = loop.external_integration_host.capability_policy_snapshot(*pair)
        if not approved or not approved["allow_invoke"] or approved["side_effect_class"] != "OBSERVE":
            raise ComputerUseRejection("COMPUTER_USE_RETENTION_MCP_NOT_READ_ONLY")


def _resolve(registry, entry, revision, root):
    origin = entry.provenance.get("source_kind")
    if origin not in {ORIGIN, AUTHORED_ORIGIN}:
        raise ComputerUseRejection("COMPUTER_USE_RETENTION_REPLAY_EXPORT_REQUIRED")
    return registry.resolve_exact_entry(entry, expected_registry_revision=revision, expected_root=root,
                                        expected_origin_kind=origin)


def _normalize_trigger(text):
    return " ".join(text.casefold().split())


def deliberate_computer_use_reuse(loop, *, registry):
    """Use the existing D1/D2/D3 path. A candidate grants no execution rights."""
    memory_revision = None

    def snapshot():
        nonlocal memory_revision
        state = loop.application.strategy_memory_context_snapshot()
        memory_revision = state["revision"]
        return state

    session = loop.session
    root = registry.root
    query = LearnedCapabilityRegistryQuery.create(
        f"computer.use.lookup.{session.session_id}",
        intent_families=(FAMILY,), allowed_admission_states=("approved",),
        required_applicability={"execution_scope": loop.policy.scope, "monitor_index": loop.policy.monitor_index},
        semantic_terms=(session.goal_summary,),
        required_intent_signature={"exact_goal_or_trigger": _normalize_trigger(session.goal_summary)},
    )
    deliberation = ModelFreeDeliberationLoop(
        initial_state=create_cognitive_state(goal_ref=session.goal_ref, root_request_id=session.session_id,
                                             evidence_refs=(session.goal_ref,)),
        budget=DeliberationBudget(max_cycles=5, max_model_calls=0, max_external_consults=0,
            max_memory_queries=1, max_capability_queries=1, max_observation_requests=0, wall_clock_ms=5000),
        capability_registry=registry, capability_query=query, strategy_snapshot_provider=snapshot,
        cancel_requested=session.cancellation_event.is_set,
        ensure_registry_current=registry.library_repository.path.is_file(),
    ).run()
    if deliberation.intent_candidate is None:
        return ComputerUseReuseDecision(deliberation, root, None, memory_revision)
    key = deliberation.selected_capability_ref.removeprefix("capability:")
    state = registry.load()
    if not state or state["registry_revision"] != deliberation.registry_revision:
        return ComputerUseReuseDecision(deliberation, root, None, memory_revision, "LEARNED_CAPABILITY_REGISTRY_REVISION_CHANGED")
    row = next(item for item in state["entries"] if item["entry_key"] == key)
    entry = LearnedCapabilityRegistryEntry.from_dict(row)
    try:
        path = _resolve(registry, entry, deliberation.registry_revision, root)
        _check_policy(_replay_requirements(entry, path), loop)
    except (ValueError, OSError) as exc:
        return ComputerUseReuseDecision(deliberation, root, None, memory_revision, str(exc))
    return ComputerUseReuseDecision(deliberation, root, entry, memory_revision)


def execute_retained_computer_use_capability(loop, decision: ComputerUseReuseDecision, *, registry):
    """Run the pinned candidate once. Only a causal verdict can earn a CAS receipt."""
    entry = decision.entry
    if entry is None or decision.memory_revision is None:
        raise ComputerUseRejection("COMPUTER_USE_RETENTION_NO_ADMITTED_CANDIDATE")
    revision = decision.deliberation.registry_revision
    path = _resolve(registry, entry, revision, decision.registry_root)
    required = _replay_requirements(entry, path)
    _check_policy(required, loop)
    policy = loop.policy

    def check_window(window):
        reason, sensitive = window_policy(window, _scope_observation(loop), policy)
        if reason or sensitive:
            return reason or "COMPUTER_USE_RETENTION_WINDOW_REQUIRES_CONFIRMATION"
        if not any(_window_matches(window, process, title) for process, title in required["window_selectors"]):
            return "COMPUTER_USE_RETENTION_WINDOW_SELECTOR_CHANGED"
        return ""

    def check_admission():
        _resolve(registry, entry, revision, decision.registry_root)
        _check_policy(required, loop)

    session = loop.session
    outcome = loop.application.run(CanonicalApplicationRunRequest(
        path, execution_scope=policy.scope if required["window_selectors"] else None,
        execution_mode=APPLICATION_MODE_LIVE_AUTO,
        operator_confirmed_real_input=policy.confirmed_real_input, source_surface="computer_use_d3",
        task_id=session.session_id, goal_ref=session.goal_ref, cancellation_event=session.cancellation_event,
        expected_source_sha256=entry.blueprint_sha256, execution_admission_check=check_admission,
        strategy_memory_commit_authorized=False,
    ), services=replace(loop.services, desktop_handoff_window_check=check_window))
    commit = loop.application.record_retained_capability_episode(
        outcome, capability_id=entry.capability_id, revision=entry.revision, expected_revision=decision.memory_revision,
    )
    return outcome, commit
