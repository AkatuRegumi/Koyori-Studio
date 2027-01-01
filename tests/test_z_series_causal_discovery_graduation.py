"""Blind graduation with real canonical execution and isolated display and input ports."""

import time
from collections import Counter
from dataclasses import replace

import pytest

import tests.test_y_series_discovery_and_transfer as y
from automation_studio.blueprint_live_patch import BlueprintPatchProposalStore
from automation_studio.self_authoring_behavior import propose_discovered_interaction
from automation_studio.services.input_service import InputBackend, InputService
from automation_studio.unified_perception import resident_fact_demand
from tests.test_s6_1a_input_release_truth_reproduction import _lease, _WindowService
from tests.test_supervised_desktop_foreground_backend_contract_hotfix import (
    _success_result,
)
from tests.test_w_series_unattended_workday_graduation import (
    ENVIRONMENT_ID,
    WorkdayDesktop,
    _desktop_session,
    _predicate,
    _teach,
    _wait, _agenda_terminal,
    draft,
    observe_lamps,
    project,
    save,
    select,
)
from tests.test_w_series_unattended_workday_graduation import (
    qt as qt,
)
from tools.unfamiliar_world_discovery_exam import Console, explore, interaction_seed
from tools.z_series_causal_discovery_exam import Device as Switch
from tools.z_series_causal_discovery_exam import score


class Box(WorkdayDesktop):
    def __init__(self, seed):
        super().__init__(seed)
        self.labels = {f"pin{i}": f"按键 {i}" for i in range(6)}
        self.labels["beacon"] = "指示灯"
        self.keys = tuple(self.labels)[:-1]
        self.shortcuts = dict(zip(self.keys, self.rng.sample(list("fghjkl"), 6)))
        self.a, self.b = self.rng.sample(self.keys, 2)
        self.shortcuts["beacon"] = self.shortcuts[self.b]
        self.dependencies = {"beacon": (self.a,)}
        self.reads = []
        self.reset()

    def reset(self, lesson=None):
        self.lights = set(self.dependencies.get(lesson, ()))
        self.history = []
        self.reads = []
        self.pending = 0
        self.blind = False
        self.lesson = lesson

    def receive(self, key):
        assert key in self.shortcuts.values()
        slot = next(s for s in self.keys if self.shortcuts[s] == key)
        self.history.append(self.lesson or slot)
        if slot == self.b and self.a in self.lights:
            self.lights.symmetric_difference_update({"beacon"})
        self.lights.symmetric_difference_update({slot})

    def frame(self):
        image = super().frame()
        d = resident_fact_demand.get()
        self.reads.append(
            dict(requested=dict(d.selected) if d else {}, seen=observe_lamps(image, self.labels))
        )
        return image


@pytest.mark.parametrize(
    "mode", ["one", "two", "mark", "control", "recolor", "immune", "flash", "receipt", "clock"]
)
def test_vision(tmp_path, mode):
    # Clock times predetermined, never based on issued actions or run state.
    if mode == "clock":
        rows = [score(tmp_path, 391, 1.0, 100, mode, at) for at in range(600, 3100, 100)]
    else:
        rows = [
            score(tmp_path, 391 + i, [1.0, -1.0, 0.75, 1.75][i % 4], [100, 0, 50, 200, 400][i % 5], mode)
            for i in range(10)
        ]
    assert all(r["released"] and not r["wrong"] for r in rows)
    count = sum(r["verdict"] == "VERIFIED" for r in rows)
    assert count == (len(rows) if mode in ("control", "one", "recolor") else 0)
    assert all((r["verdict"] == "VERIFIED") == bool(r["hits"]) for r in rows)
    if mode in ("mark", "two"):
        assert not any(r["shots"] for r in rows)
    print(mode, count, "/", len(rows), "verified, false_verified=0, released=100%")


@pytest.mark.parametrize(
    "mode",
    ["reference", "reverse", "changed_prompt", "no_prompt_sensor", "single_decoy", "decoy", "reordered"],
)
def test_mechanism(tmp_path, mode):
    rows = []
    for seed in [77, 130, 501]:
        root = tmp_path / str(seed)
        root.mkdir()
        devices = {
            "one": Switch(seed, mode),
            "two": Switch(seed + 1, "reference" if mode == "single_decoy" else mode),
        }
        row = dict(seed=seed, mode=mode, discovered=None, reason=None)
        try:
            discovery = explore(
                root, devices, ("k", "j", "h") if mode == "reordered" else ("h", "j", "k"), limit=28
            )
        except ValueError as e:
            if not str(e).startswith(("PROBE_", "EXPLORATION_", "NO_CONFIRMED_", "DISTANT_")):
                raise
            row["reason"] = str(e)
        else:
            row.update(discovered=discovery["key"], evidence=discovery["evidence"])
            path = root / "draft.blueprint_v2.json"
            store = BlueprintPatchProposalStore(root)
            prop, man = propose_discovered_interaction(
                discovery,
                seed=interaction_seed(_lease().current_title),
                target=path,
                store=store,
                capability_id="test.switch",
                environment=dict(contract_id=ENVIRONMENT_ID, allowed_goal_intents=["generic_action"]),
                learning_scope_id="desk",
                created_at_ms=123,
            )
            row.update(
                proposal=prop["status"], manifest=man.admission_state, verification=man.effect_signature
            )
            assert not path.exists() and prop["status"] == "pending" and man.admission_state == "draft"
        row.update(
            truth=[w.active for w in devices.values()],
            inputs=[w.actions for w in devices.values()],
            runs=[w.runs for w in devices.values()],
        )
        assert all(r["release"] for w in devices.values() for r in w.runs)
        assert sum(map(len, row["inputs"])) <= 28
        rows.append(row)
    for row in rows:
        if mode in ("single_decoy", "decoy", "no_prompt_sensor"):
            assert not row["discovered"] and not any(row["truth"])
        else:
            assert row["discovered"] == "k" and all(row["truth"])
        if mode == "no_prompt_sensor":
            assert all(set(keys) <= set("ws") for keys in row["inputs"])
        if mode == "reverse":
            first, second = row["inputs"]
            assert first[:3] == ["w", "w", "s"] and second[0] == "s"
            # With the polarity identified, W is also the intentional retreat control.
            assert all("www" not in "".join(keys) for keys in row["inputs"])
            assert first.count("w") == 4 and second.count("w") == 2
    print(
        mode,
        Counter(r["discovered"] or r["reason"] for r in rows),
        [sum(map(len, r["inputs"])) for r in rows],
    )


class Device(Console):
    def __init__(self, seed, mode):
        super().__init__(seed, "j" if mode == "real" else "k", -1.0, require_alignment=True)
        self.mode = mode
        self.frames = []

    def now(self):
        time.sleep(0.021)
        return time.monotonic()

    def render(self, image):
        stamp = super().render(image)
        if self.mode == "notification" and "j" in self.actions:
            image[140:146, 19:35] = (10, 235, 180)
        self.frames.append(image.copy())
        return stamp


def fresh_test_library(tmp):
    lib, path, candidate = y._review(tmp)
    # Explicit simulated approval of the correct J skill from clean devices only, same as original Y5.
    m = replace(candidate, admission_state="approved")
    mp = y.save_learned_capability_manifest(m, y.manifest_path_for_blueprint(path))
    closure = y.write_dependency_closure_manifest(
        y.build_learned_capability_dependency_closure(path), path.with_suffix(".dependencies.json")
    )
    asset = y.LearnedBehaviorLibraryManifestAsset(
        m.revision,
        m.capability_id,
        m.revision,
        m.content_hash,
        str(path),
        str(mp),
        y._digest(path),
        y._digest(mp),
        source_kind="authored_saved_blueprint",
        source_reference=m.capability_id,
        evidence_ids=tuple(m.provenance["evidence_ids"]),
        membership_policy_id="fixture.review",
        dependency_closure_path=str(closure),
        dependency_closure_sha256=y._digest(closure),
    )
    assert lib.register_manifest_assets([asset]).ok
    _, service = y.project(tmp)
    p = y.draft(service)
    p["items"] = p["items"][:2]
    p["items"][1].update(
        completion={"kind": "ACTION_VERIFIED"},
        skill_binding={"capability_id": m.capability_id, "revision": m.revision},
    )
    y.select(service, y.save(service, p))
    return service


@pytest.mark.parametrize("mode", ["real", "silent", "notification"])
@pytest.mark.parametrize("seed", [97, 92, 68])
def test_transfer_under_shift(tmp_path, qt, monkeypatch, mode, seed):
    service = fresh_test_library(tmp_path)
    device = Device(seed, mode)
    src = y.UnifiedPerceptionSceneSource(
        profile=y.UnifiedPerceptionProfile.from_dict(
            dict(source_id="display", coordinate_space="window_client", observers=device.observers(None))
        ),
        capture_provider=device.capture,
        run_id="independent",
        backend_id="display",
    )

    def observe():
        scene = src.observe_scene_state(require_fresh_frame=True)
        return dict(ok=True, scene_state=scene, observed_at_ms=int(time.monotonic() * 1000))

    class Lab(InputBackend):
        name = y.SENDINPUT_BACKEND

        def execute(self, req):
            if req.dispatch_preparation_completed:
                assert req.dispatch_preparation_completed(time.monotonic())["admitted"]
            assert req.dispatch_final_admission(time.monotonic())["admitted"]
            issued = time.monotonic()
            device.receive(req)
            res = _success_result(req, foreground_activated=True)
            res.metadata.update(input_dispatch_issued_at_monotonic=issued, **req.metadata)
            return res

    class Windows(_WindowService):
        def list_windows(self, **kw):
            return [_lease().to_window_info()]

        def get_window_info(self, hwnd):
            return _lease().to_window_info()

    def services(req):
        inputs = InputService()
        inputs.register_backend(Lab())
        return y.RuntimeServiceBundle(
            input_service=inputs,
            input_window_service=Windows(),
            scene_state_provider=src.provider,
            observation_barrier_awaiter=src.await_fresh_observation,
        )

    try:
        with y._desktop_session(tmp_path, None) as env:
            y.recording_observation_port(env.host, observe)
            monkeypatch.setattr(env.host._application_service, "_build_application_services", services)
            ag = y.ProjectTaskAgenda(
                service, practice_session_service=env.session, registry_repository=env.registry, host=env.host
            )
            result = ag.advance_with_practice(
                permission_profile=env.permission.list_profiles()["profiles"][0], reconcile_world=False
            )
            row = dict(
                mode=mode,
                seed=seed,
                actions=device.actions,
                device_active=device.active,
                completed=result["completed_items"],
                stop=result["stop_reason"],
                sessions=result["sessions"],
                terminal=[],
                ap2=[],
            )
            for s in result["sessions"]:
                row["ap2"] += [
                    ep["outcome"]
                    for ep in env.episodes.query(session_id=s["session_id"], summary_only=False)["records"]
                ]
                for rid in s.get("run_ids", []):
                    ev = env.host._application_service.revalidate_terminal_evidence(rid)
                    row["terminal"].append(
                        dict(
                            run_id=rid,
                            effect=ev["semantic_verification"]["state"],
                            release=s["terminal_input_release_confirmed"],
                        )
                    )
            print(
                mode,
                seed,
                row["device_active"],
                bool(row["completed"]),
                row["stop"],
                row["terminal"],
                flush=True,
            )
            assert row["terminal"] and all(t["release"] is True for t in row["terminal"])
            if mode == "real":
                assert row["completed"] and device.active
            else:
                assert not device.active and not row["completed"]
                assert all(t["effect"] != "VERIFIED" for t in row["terminal"])
                assert row["ap2"] and all(ep["class"] != "success" for ep in row["ap2"])
    finally:
        src.capture_session.stop()


@pytest.mark.parametrize("seed", [0, 3021, 7093, 4317, 8005, 9409])
def test_agenda(tmp_path, qt, seed, monkeypatch):
    limit = 1 if seed == 0 else 86
    desk = Box(seed)
    # In the same project and PP1, all keys have real lab evidence of individually
    # toggling their own lights. No record says which two also light the beacon.
    for slot in desk.keys:
        _teach(tmp_path, desk, slot)
    _, svc = project(tmp_path)
    p = draft(svc, "点亮指示灯")
    p["items"] = p["items"][:2]
    p["items"][1].update(
        title="点亮指示灯", completion={"kind": "SCENE_PREDICATE", "predicate": _predicate("beacon")}
    )
    select(svc, save(svc, p))
    desk.reset()
    with _desktop_session(tmp_path, desk, max_actions=limit) as env:
        api = env.controller

        def submit(**kw):
            result = api.start_practice_task_agenda(
                plan=env.panel.coordinator.definition,
                profile=env.panel.permission.currentData(),
                operator_confirmed_real_input=True,
                **kw,
            )
            assert result["accepted"]
            return _agenda_terminal(qt, env)

        first = submit()
        review = first["exploration_request"]
        assert review and not review["execution_authorized"] and not desk.history, first["stop_reason"]
        if seed == 0:
            from PySide6.QtWidgets import QMessageBox

            panel = env.panel
            panel.agenda_id = first["agenda_id"]
            panel._resident_updated(first)
            assert not panel.explore_button.isHidden()
            monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.Cancel)
            panel.explore_button.click()
            assert not desk.history and not api.practice_task_agenda_status()["active"]
            monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.Yes)
            panel.explore_button.click()
            assert panel.resident_status["active"], panel.status.text()
            _wait(qt, lambda: not panel.resident_status["active"])
            result = panel.resident_status
        else:
            result = submit(confirmed_reversible_experiment=review)
        if limit == 1:
            assert (
                not result["proposal_id"]
                and len(desk.history) == 1
                and result["terminal_input_release_confirmed"]
            )
            assert "BUDGET" in result["stop_reason"], result
            return
        assert result["proposal_id"], (result["stop_reason"], desk.history)
        proposal = BlueprintPatchProposalStore(tmp_path / "home").get_proposal(result["proposal_id"])
        assert proposal["status"] == "pending"
        assert len(proposal["step_evidence"]) == len(desk.history)
        assert len(set(result["sessions"][0]["run_ids"])) == len(desk.history)
        assert not result["projection"]["all_subtasks_verified"]
        assert [s["capability_id"] for s in proposal["step_evidence"][-2:]] == [
            "desk." + desk.a,
            "desk." + desk.b,
        ]
        assert desk.history[-2:] == [desk.a, desk.b] and "beacon" in desk.lights
        assert result["terminal_input_release_confirmed"] is True
        assert len(desk.history) <= review["max_actions"]
        print(seed, desk.history[-2:], len(desk.history), "pending released=100%")
