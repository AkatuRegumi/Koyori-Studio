"""Post-teaching transfer: no registry injection or live desktop input."""
from dataclasses import replace
import json
from types import SimpleNamespace
import time
from random import Random

from PIL import Image
import pytest

from automation_studio.blueprint_live_patch import BlueprintPatchProposalStore
from automation_studio.blueprint_v2 import load_blueprint_v2
from automation_studio.canonical_application_run_service import (
    CanonicalApplicationRunRequest, CanonicalApplicationRunService, APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
)
from automation_studio.learned_capability_composition import propose_window_click
from automation_studio.learned_capability_registry import (
    LearnedCapabilityRegistryEntry,
    LearnedCapabilityRegistryRepository,
)
from automation_studio.reviewed_learned_capability_admission import ReviewedLearnedCapabilityAdmissionService
from tests.test_recognition_capability_lifecycle import (
    app, test_exported_effect_produces_causal_review_and_replays_without_provider as teach,
)
from tests.test_stepwise_visual import (
    installed, reuse, WindowCapture, _lease, _WindowService, _services, InputService, InputBackend,
    BACKEND, _success_result, _permit, recording_observation_port, _asset, _icon,
)


@pytest.mark.parametrize("text,expected", [("1 / 3", 2), ("3／3", 0), ("4/3", None), ("? / 3", None)])
def test_accepted_ocr_counter(text, expected, monkeypatch):
    from tests import test_koyori_backend_bc3_ocr_unified_perception_adapter as ocr

    profile = ocr._profile_payload()
    profile["observers"][0]["params"].update(match_mode="non_empty", expected_text="")
    monkeypatch.setattr(ocr, "_profile_payload", lambda: profile)
    from automation_studio.unified_perception import SceneFactDemand, resident_fact_demand
    demand = SceneFactDemand(("ocr_primary",), {"text.primary.remaining"}, lambda: "")
    token = resident_fact_demand.set(demand)
    try:
        scene, *_ = ocr._observe_text_scene(text=text)
    finally:
        resident_fact_demand.reset(token)
    assert demand.selected == {"text.primary.remaining": "ocr_primary"}
    assert scene["text"]["primary"].get("remaining") == expected


def test_review_window_and_plan(reuse, tmp_path, app, monkeypatch):
    source = tmp_path / "lesson"
    source.mkdir()
    with monkeypatch.context() as patch:
        teach(source, patch, app, "template_present")
    repository = LearnedCapabilityRegistryRepository(source / "library")
    row, = repository.synchronize(persist=False)["entries"]
    store = BlueprintPatchProposalStore(tmp_path / "state")
    path = tmp_path / "trial.blueprint_v2.json"
    lease = _lease()
    proposal = propose_window_click(repository, row, path, store, title=lease.current_title,
                                    effect_path="ui.signal", region=[0, 0, 16, 15], button_region=[18, 0, 60, 58])
    assert not path.exists()
    store.mark_status(proposal["proposal_id"], "applied")
    project = load_blueprint_v2(path)
    images = {r.id: Image.open(tmp_path / r.value["path"]).convert("RGB")
              for r in project.resources if r.resource_type == "template_image"}
    capture = WindowCapture()
    calls = []

    class Backend(InputBackend):
        name = BACKEND

        def execute(self, request):
            assert request.hwnd == 4242 and request.action == "mouse_click"
            if request.dispatch_preparation_completed:
                assert request.dispatch_preparation_completed(time.monotonic())["admitted"]
            assert request.dispatch_final_admission(time.monotonic())["admitted"]
            calls.append(request.action)
            capture.image.paste(images["effect_template"], (1, 1))
            return _success_result(request, foreground_activated=True)

    class Windows(_WindowService):
        def list_windows(self, **kwargs):
            return [lease.to_window_info()]

        def get_window_info(self, hwnd):
            assert hwnd == 4242
            return lease.to_window_info()

    def services(request):
        inputs = InputService()
        inputs.register_backend(Backend())
        return replace(_services(capture), input_window_service=Windows(), input_service=inputs,
                       window_target_lease_provider=lambda role: lease,
                       window_target_lease_validator=lambda incoming: lease.to_window_info())

    monkeypatch.setattr(CanonicalApplicationRunService, "_build_application_services", staticmethod(services))
    capture.image.paste("black", (0, 0, 80, 60))
    capture.image.paste(images["replay_template_001"], (21, 6))
    result = reuse.app.run(CanonicalApplicationRunRequest(
        project_path=path, execution_mode=APPLICATION_MODE_SUPERVISED_LIVE_BROAD_DESKTOP,
        operator_confirmed_real_input=True, player1_activity_takeover_enabled=False))
    assert result.receipt.ok, (result.receipt.error, result.receipt.failure_provenance)
    assert result.receipt.semantic_verification["state"] == "VERIFIED"
    review = ReviewedLearnedCapabilityAdmissionService(library_repository=reuse.library)
    capability = project.project_capability_exports[0].capability_id
    candidate = review.propose_saved_run(run_ref=result.run_id, capability_id=capability, evidence_owner=reuse.app)
    review.approve_authored_candidate(candidate_id=candidate["candidate_id"],
        expected_candidate_hash=candidate["candidate_hash"], human_review_confirmed=True,
        review_ref="window trial", evidence_owner=reuse.app)
    _permit(reuse, capability)
    from PySide6.QtWidgets import QLineEdit, QPlainTextEdit, QPushButton, QMessageBox
    from automation_studio.practice_control_center import open_practice_control_center
    profile = reuse.permission.get_profile(reuse.profile.profile_id).to_dict()
    controller = SimpleNamespace(window_target_status=dict, practice_session_status=dict,
        learned_skill_library_snapshot=lambda **kw: reuse.library.snapshot(),
        practice_permission_profiles=lambda: [profile])
    errors = []
    monkeypatch.setattr(QMessageBox, "critical", lambda *args: errors.append(args[-1]))
    dialog = open_practice_control_center(None, controller)
    buttons = {b.text(): b for b in dialog.findChildren(QPushButton)}
    buttons["载入选中配置"].click()
    fields = dialog.findChildren(QLineEdit)
    next(f for f in fields if "触发词" in f.placeholderText()).setText("Verify the indicator")
    buttons["从能力库填入目标"].click()
    buttons["生成练习会话 JSON"].click()
    assert not errors
    request = next(json.loads(f.toPlainText()) for f in dialog.findChildren(QPlainTextEdit)
                   if "stepwise_verified_goal" in f.toPlainText())
    dialog.close()
    app.processEvents()
    assert request["goals"][0]["goal_predicate"]["scene_path"] == "ui.signal"
    assert len(calls) == 1
    capture.image.paste("black", (0, 0, 16, 15))
    observe = reuse.host._environment_context.observe_fresh_once

    def sample():
        time.sleep(.02)
        item = observe()
        item.scene_state["ui"] = {"signal": capture.image.crop((1, 1, 12, 13)) == images["effect_template"]}
        return item

    recording_observation_port(reuse.host, sample)
    assert reuse.session.start(request).accepted
    end = reuse.session.wait_terminal(timeout_s=15)
    assert end["reason"] == "PRACTICE_SESSION_FIRST_OBSERVED_SUCCESS", (
        end["reason"], [o.receipt.error for o in reuse.outcomes], [a.reason for a in reuse.admissions])
    assert calls == ["mouse_click"] * 2


@pytest.mark.parametrize("case", ["queue", "queue_twins", "duplicate", "busy", "lost", "delay", "twins", "missing"])
def test_print_station(reuse, monkeypatch, case):
    """Only pixels cross the simulated printer boundary. Neither order nor action IDs are in the goal."""
    random = Random(case)
    names = ["load", "print", "spare", "sort", "help"]
    random.shuffle(names)
    env = reuse.host.begin_fresh_cognition_applicability_context().environment_contract_id
    assets = [_asset(reuse.library.root, name,
                     "job.empty" if name in ("print", "spare") else "job." + name,
                     "job.load" if name in ("print", "spare") else "", env, mode="normal") for name in names]
    assert reuse.library.register_manifest_assets(assets).ok
    _permit(reuse, *names, max_actions=9)
    reuse.request["completion_policy"] = "stepwise_verified_goal"
    goal = reuse.request["goals"][0]
    goal.update(goal_intent="generic_action", composition_family="verified_visual_click",
                remaining_path="job.remaining", item_id_path="job.ticket", capability_ids=names,
                goal_predicate=dict(kind="scene_state_predicate", scene_path="job.empty",
                                    operator="eq", expected=True, require_fresh=True))
    if case != "delay":
        goal["verification_policy"] = dict(verification_window_ms=750, sample_interval_ms=70,
            availability=[dict(scene_path="job.busy", operator="eq", expected=False)])
    remaining = 4 if case in ("queue", "duplicate", "queue_twins") else 1
    loaded, due = False, None
    calls, centers = [], {}
    attempts = 0
    icons = {name: _icon(name) for name in names}
    # Five disjoint slots in the skills' approved search region.
    slots = [24, 32, 40, 48, 56]

    def render():
        nonlocal remaining, loaded, due
        if due and time.monotonic() >= due:
            remaining -= 1
            loaded, due = False, None
        image = Image.new("RGB", (80,60))
        for name, x in centers.items():
            image.paste(icons[name], (x-4, 24))
        if loaded and case in ("twins", "queue_twins"):
            image.paste(icons["print"], (centers["sort"]-4,24))
        for i in range(remaining):
            image.putpixel((i,1), (255,255,255))
        image.putpixel((0,3), (91 if case == "duplicate" else remaining + 20, 0, 0))
        for i,flag in enumerate((loaded, bool(due), remaining == 0)):
            image.putpixel((i,2), (255*int(flag),0,0))
        return image

    class Printer(WindowCapture):
        def capture_frame(self, **kwargs):
            self.image = render()
            return super().capture_frame(**kwargs)

    original = reuse.host._environment_context.observe_fresh_once

    def observe():
        nonlocal attempts
        attempts += 1
        item = original()
        frame = render()
        job = dict(zip(("load","busy","empty"), (bool(frame.getpixel((i,2))[0]) for i in range(3))))
        if attempts > 1 and case != "missing":
            job["remaining"] = sum(bool(frame.getpixel((i,1))[0]) for i in range(5))
        job["ticket"] = frame.getpixel((0,3))[0]
        item.scene_state["job"] = job
        return item

    recording_observation_port(reuse.host, observe)

    class Backend(InputBackend):
        name = BACKEND

        def execute(self, request):
            nonlocal loaded, due
            assert request.hwnd == 4242 and request.action == "mouse_click"
            if request.dispatch_preparation_completed:
                assert request.dispatch_preparation_completed(time.monotonic())["admitted"]
            assert request.dispatch_final_admission(time.monotonic())["admitted"]
            x = request.metadata["action_target"]["x"]
            button = next(name for name, center in centers.items() if x == center)
            calls.append(button)
            if button == "load":
                loaded = True
            elif loaded and button in ("print", "spare"):
                assert due is None
                due = time.monotonic() + {"delay": 1.8, "busy": 30}.get(case, .01)
            return _success_result(request, foreground_activated=True)

    class Windows(_WindowService):
        def list_windows(self, **kwargs):
            return [_lease().to_window_info()]

        def get_window_info(self, hwnd):
            return _lease().to_window_info()

    def services(request):
        random.shuffle(slots)
        centers.clear()
        centers.update(zip(names, slots))
        if not loaded:
            centers.pop("spare")
            centers.pop("print")
        elif case == "lost":
            centers.pop("spare")
            centers.pop("print")
        inputs = InputService()
        inputs.register_backend(Backend())
        return replace(_services(Printer()), input_service=inputs, input_window_service=Windows())

    monkeypatch.setattr(CanonicalApplicationRunService, "_build_application_services", staticmethod(services))
    assert reuse.session.start(reuse.request).accepted
    end = reuse.session.wait_terminal(timeout_s=15)
    assert all(o.receipt.terminal_cleanup_receipt["terminal_input_release_confirmed"] for o in reuse.outcomes)
    if case == "missing":
        assert not calls and "REMAINING_COUNT_UNAVAILABLE" in end["reason"]
    elif case == "busy":
        assert len(calls) == 2 and end["state"] == "OBSERVATION_UNCERTAIN", (calls, end["reason"])
    elif case == "lost":
        assert calls == ["load"] and end["reason"] == "NO_ALTERNATIVE_AFTER_UNOBSERVED_EFFECT"
    elif case == "duplicate":
        assert calls.count("print") == 1 and end["reason"] == "STEPWISE_ITEM_ID_MISSING_OR_REPEATED"
    else:
        assert end["reason"] == "PRACTICE_SESSION_FIRST_OBSERVED_SUCCESS", (calls, end["reason"], end["last_postcondition_verification"].get("reason"))
        assert remaining == 0 and calls == ["load", "spare" if "twins" in case else "print"] * (4 if case.startswith("queue") else 1)
        if case == "queue_twins":
            assert len(reuse.outcomes) == 9


def test_sc4_visual_click_accepts_window_yolo_and_rejects_missing_model():
    from types import SimpleNamespace
    from automation_studio.blueprint_v2 import BlueprintV2Edge, BlueprintV2Node, BlueprintV2Project, BlueprintV2Resource
    from automation_studio.semantic_composition_product_closure import (
        SemanticCompositionProductClosureError,
        _require_visual_click,
    )

    project = BlueprintV2Project("yolo_click", "start")
    project.resources.extend([
        BlueprintV2Resource("cap", "capture_source", "Cap", {"source_kind": "window_client", "target_role": "primary"}),
        BlueprintV2Resource("pol", "supervised_desktop_io_policy", "Pol", {"capture_scope": "window"}),
        BlueprintV2Resource("mod", "yolo_model", "Mod", {"path": "weights/button.pt"}),
    ])
    project.nodes.extend([
        BlueprintV2Node("start", "core.start"),
        BlueprintV2Node("cap_n", "resource.capture_source", params={"resource_id": "cap"}),
        BlueprintV2Node("pol_n", "resource.supervised_desktop_io_policy", params={"resource_id": "pol"}),
        BlueprintV2Node("mod_n", "resource.yolo_model", params={"resource_id": "mod"}),
        BlueprintV2Node("detect", "vision.yolo_detect"),
        BlueprintV2Node("target", "target.from_recognition", params={"require_match": True, "max_issue_source_frame_age_ms": 1500}),
        BlueprintV2Node("click", "input.click_target"),
    ])
    project.edges.extend([
        BlueprintV2Edge("e1", "exec", "start", "success", "detect", "exec_in"),
        BlueprintV2Edge("e2", "resource", "cap_n", "capture_source", "detect", "capture_source"),
        BlueprintV2Edge("e3", "resource", "mod_n", "model", "detect", "model"),
        BlueprintV2Edge("e4", "data", "detect", "result", "target", "recognition"),
        BlueprintV2Edge("e5", "exec", "detect", "success", "target", "exec_in"),
        BlueprintV2Edge("e6", "data", "target", "target", "click", "target"),
        BlueprintV2Edge("e7", "exec", "target", "success", "click", "exec_in"),
        BlueprintV2Edge("e8", "resource", "pol_n", "supervised_desktop_io_policy", "click", "supervised_desktop_io_policy"),
    ])
    manifest = SimpleNamespace(
        admission_state="approved",
        side_effect_policy="SEND_INPUT",
        applicability={"composition_family": "verified_visual_click"},
    )
    closure = {"root_blueprint_sha256": "sha256:test"}
    _require_visual_click(project, manifest, closure)

    # Removing model link must fail closed.
    project.edges = [e for e in project.edges if e.id != "e3"]
    with pytest.raises(SemanticCompositionProductClosureError, match="SC4_MATCHED_CLICK_TARGET_REQUIRED"):
        _require_visual_click(project, manifest, closure)


def test_propose_window_click_accepts_custom_node_observer_and_resource_ids(tmp_path, app, monkeypatch):
    """User-authored blueprints with arbitrary node/observer/resource IDs must work without step_001_* hardcoding."""
    from automation_studio.blueprint_v2.serializer import save_blueprint_v2

    source = tmp_path / "lesson"
    source.mkdir()
    with monkeypatch.context() as patch:
        teach(source, patch, app, "template_present")
    repository = LearnedCapabilityRegistryRepository(source / "library")
    row, = repository.synchronize(persist=False)["entries"]
    entry = LearnedCapabilityRegistryEntry.from_dict(row)
    bp_path, closure = repository.resolve_blueprint_bundle(entry)
    project = load_blueprint_v2(bp_path)

    # Rename every hardcoded node ID, observer ID, and resource ID to custom user-authored names
    rename_nodes = {
        "step_001_wait_template": "find_button",
        "step_001_observe": "observe_ui",
        "step_001_recognized_target": "pick_button",
        "step_001_action": "click_button",
        "step_001_verify_effect": "verify_signal",
        "capture": "cap_res",
        "capture_transport": "cap_tr_res",
        "output": "out_res",
        "policy": "pol_res",
    }
    rename_resources = {"capture": "cap_res", "capture_transport": "cap_tr_res", "output": "out_res", "policy": "pol_res"}
    for res in project.resources:
        if res.id in rename_resources:
            res.id = rename_resources[res.id]
    for node in project.nodes:
        if node.id in rename_nodes:
            node.id = rename_nodes[node.id]
        if node.params.get("resource_id") in rename_resources:
            node.params["resource_id"] = rename_resources[node.params["resource_id"]]
        if node.spec == "orchestrator.scene_state_source":
            for obs in node.params["perception_profile"]["observers"]:
                if obs["observer_id"] == "replay_button":
                    obs["observer_id"] = "custom_button_obs"
                elif obs["observer_id"] == "replay_effect":
                    obs["observer_id"] = "custom_effect_obs"
    for edge in project.edges:
        edge.src_node = rename_nodes.get(edge.src_node, edge.src_node)
        edge.dst_node = rename_nodes.get(edge.dst_node, edge.dst_node)

    # Save modified blueprint into a temporary copy and stub resolve_blueprint_bundle + integrity check
    custom_bp = tmp_path / "custom_src" / bp_path.name
    custom_bp.parent.mkdir(parents=True)
    for dep in closure.get("dependencies", ()):
        rel = dep["relative_locator"]
        dst = custom_bp.parent / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes((bp_path.parent / rel).read_bytes())
    save_blueprint_v2(project, custom_bp)
    monkeypatch.setattr(repository, "resolve_blueprint_bundle", lambda _e: (custom_bp, closure))
    monkeypatch.setattr(
        "automation_studio.learned_capability_composition.validate_manifest_blueprint_integrity",
        lambda _m, p: load_blueprint_v2(p),
    )
    monkeypatch.setattr(
        "automation_studio.learned_capability_composition.verify_materialized_dependency_closure",
        lambda _s, _c: None,
    )

    store = BlueprintPatchProposalStore(tmp_path / "state")
    target_path = tmp_path / "custom_trial.blueprint_v2.json"
    proposal = propose_window_click(
        repository, row, target_path, store,
        title="Custom Window", effect_path="ui.custom_done",
        region=[0, 0, 16, 15], button_region=[18, 0, 60, 58],
    )
    assert proposal["status"] == "pending"
    store.mark_status(proposal["proposal_id"], "applied")
    converted = load_blueprint_v2(target_path)
    assert converted.settings["execution_scope"] == "WINDOW"
    assert any(n.id == "find_button" and n.spec == "vision.wait_template_match" for n in converted.nodes)

