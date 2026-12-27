"""U-C Graduation Exam: Starport Colony — 4 core subjects, zero answer injection, independent black-box scorer."""
from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
import json

import pytest

from automation_studio.canonical_application_run_service import CanonicalApplicationRunService
from automation_studio.mss_window_capture import FrameSnapshot, ScreenMssHeadlessCaptureProvider
from automation_studio.project_task_agenda import ProjectTaskAgenda
from tests.ic5_fixtures import recording_observation_port
from tests.test_b1_project_task_plan import project, save, select
from tests.test_i_goal_reuse import _permit
from tests.test_s4_3b_next_session_installed_skill_reuse import installed, reuse
from tests.test_s6_1a_input_release_truth_reproduction import _WindowService, _lease
from tests.test_v4_500_0_verified_gameplay_skill_binding import TARGET_PROFILE_ID, _services
from tools.goal_switch_exam import observation_asset
from tools.starport_colony_exam import (
    COLONY_LAMP_COLORS,
    COLONY_LAMP_PATHS,
    StarportColonyScorer,
    StarportColonyWorld,
    base_defense_watch_goal,
    build_colony_task_plan,
    build_starport_hold_blueprint,
)


def _wire_world_observation(host, world: StarportColonyWorld, released_keys_fn):
    original = host._environment_context.observe_fresh_once
    cursor = [len(list(released_keys_fn()))]

    def observe():
        sample = original()
        keys = list(released_keys_fn())
        while cursor[0] < len(keys):
            vk = keys[cursor[0]]
            cursor[0] += 1
            k = chr(vk).lower() if isinstance(vk, int) else str(vk).lower()
            world.receive_key(k, down=True)
            world.receive_key(k, down=False, require_hold_duration=False)
        world.observation_count += 1
        if world.blackout_remaining > 0:
            world.blackout_remaining -= 1
            sample.scene_state["fresh"] = False
            sample.scene_state["ui"] = {}
            return sample
        sample.scene_state["ui"] = world.scene_ui()
        return sample

    recording_observation_port(host, observe)


def _admit_colony_library(tmp_path, reuse, world: StarportColonyWorld, *, use_timed_starport_hold: bool = False):
    """Admit all 9 colony capabilities (including distractors) via normal verified teaching flow."""
    cap_ids = []
    for spec in world.capability_specs():
        key = spec["key"]
        pres = spec["preconditions"]
        world.reset(
            power=any(p == "ui.power.active" for p, _ in pres),
            mine=any(p == "ui.mine.active" for p, _ in pres),
            depot=any(p == "ui.depot.active" for p, _ in pres),
            starport=any(p == "ui.starport.active" for p, _ in pres),
            base_safe=not (spec["action"] == "defend_base"),
            exam_mode=False,
        )
        service, ref, _, host, *_ = _services(tmp_path, key=key)
        if use_timed_starport_hold:
            orig_run = host.run

            def train_live(request, *, services, _orig=orig_run, **kw):
                return _orig(
                    replace(request, execution_mode="live_auto", operator_confirmed_real_input=True),
                    services=replace(
                        services,
                        input_executor=None,
                        window_target_lease_provider=lambda role: _lease(),
                        window_target_lease_validator=lambda lease: lease.to_window_info(),
                    ),
                    **kw,
                )

            host.run = train_live
            if spec["timed_hold"]:
                bp = build_starport_hold_blueprint(tmp_path, key=key, hold_s=world.starport_hold_s, name="colony_starport")
                ref = service._body_vocabulary.import_blueprint(
                    blueprint_path=bp, target_profile_id=TARGET_PROFILE_ID,
                )["entry"]["body_action_ref"]
            original = host._environment_context.observe_fresh_once

            def obs_live(_orig=original):
                sample = _orig()
                sample.scene_state["ui"] = world.scene_ui()
                return sample

            recording_observation_port(host, obs_live)
        else:
            _wire_world_observation(
                host, world, lambda _k=key, _h=host: [ord(_k.upper())] if _h._terminal is not None else [],
            )
        kw = {
            "expected_postcondition": {
                "scene_path": spec["effect_path"],
                "operator": "eq",
                "expected": True,
                "require_fresh": True,
                "settle_seconds": 0.01,
            }
        }
        if pres:
            kw["required_scene_preconditions"] = [
                {"scene_path": p, "operator": "eq", "expected": v, "require_fresh": True}
                for p, v in pres
            ]
        res = service.verify(
            body_action_ref=ref,
            backend_id="targeted_win32_message",
            capability_id=spec["capability_id"],
            display_name=spec["display_name"],
            goal_intent=world.intent,
            operator_confirmed_real_input=True,
            **kw,
        )
        assert res["ok"], f"Failed admitting {spec['capability_id']}: {res}"
        cand = res["candidate"]
        service.approve_and_admit(candidate_id=cand["candidate_id"], expected_candidate_hash=cand["candidate_hash"])
        cap_ids.append(spec["capability_id"])
    reuse.registry.synchronize(persist=True)
    return cap_ids


def _collect_all_episodes(reuse, sessions):
    rows = []
    for s in sessions:
        sid = s.get("session_id")
        if sid:
            rows.extend(reuse.episodes.query(session_id=sid, limit=200, summary_only=False)["records"])
    return rows


def _create_colony_project(tmp_path, *, delivery_policy=None):
    home, plan_service = project(tmp_path / "colony_project")
    plan_draft, item_ids = build_colony_task_plan(
        plan_service.manifest.manifest.project_id, delivery_policy=delivery_policy,
    )
    saved = save(plan_service, plan_draft)
    select(plan_service, saved)
    return home, plan_service, saved.payload, item_ids


def _make_agenda(plan_service, reuse):
    return ProjectTaskAgenda(
        plan_service,
        application_service=reuse.host._application_service,
        practice_session_service=reuse.session,
        registry_repository=reuse.registry,
        host=reuse.host,
    )


def _permit_all(reuse, cap_ids, *, max_actions=20):
    _permit(reuse, *cap_ids, max_actions=max_actions)
    return reuse.permission.get_profile(reuse.request["permission_profile_id"])


@pytest.mark.parametrize(
    "seed,init_state",
    [
        (101, {"power": False, "mine": False, "depot": False}),
        (202, {"power": True, "mine": False, "depot": False}),
        (303, {"power": True, "mine": True, "depot": False}),
    ],
)
def test_uc_subject1_autonomous_construction_randomized_conditions(tmp_path, reuse, seed, init_state):
    """Subject 1: Randomized keys & initial facilities; zero skill IDs injected; derive dependencies cleanly."""
    world = StarportColonyWorld(seed=seed)
    cap_ids = _admit_colony_library(tmp_path, reuse, world, use_timed_starport_hold=False)
    _, plan_service, plan_def, item_ids = _create_colony_project(tmp_path)
    profile = _permit_all(reuse, cap_ids, max_actions=20)

    world.reset(**init_state, starport=False, base_safe=True, exam_mode=True)
    _wire_world_observation(reuse.host, world, lambda: reuse.released_keys)
    agenda = _make_agenda(plan_service, reuse)

    result = agenda.advance_with_practice(permission_profile=profile)
    episodes = _collect_all_episodes(reuse, result["sessions"])
    scorecard = StarportColonyScorer.grade(
        subject="subject1_autonomous_construction",
        world=world,
        plan_definition=plan_def,
        item_ids=item_ids,
        advance_result=result,
        all_episodes=episodes,
    )
    assert scorecard["passed"], json.dumps(scorecard, ensure_ascii=False, indent=2)
    assert scorecard["metrics"]["autonomous_completion_rate"] == 1.0
    assert scorecard["metrics"]["wrong_action_count"] == 0
    assert scorecard["metrics"]["redundant_work_count"] == 0
    assert scorecard["metrics"]["llm_model_calls"] == 0
    assert scorecard["metrics"]["self_reported_vs_world_truth_consistent"] is True


@pytest.mark.parametrize("raid_damage", [(), ("power",)])
def test_uc_subject2_mid_hold_raid_preemption_defense_and_resume(tmp_path, reuse, monkeypatch, raid_damage):
    """Subject 2: Real mid-hold raid during starport construction -> preempt, defend, repair if damaged, resume, deliver."""
    world = StarportColonyWorld(seed=404, starport_hold_s=1.4, raid_delay_s=0.45)
    observation_asset(tmp_path, COLONY_LAMP_PATHS, COLONY_LAMP_COLORS)

    # Wire real targeted Win32 message sink + headless lamp frame capture (same authentic T8 path)
    input_svc = CanonicalApplicationRunService._build_application_services(None).input_service
    backend = input_svc._backends["targeted_win32_message"]
    orig_send = backend._send

    def deliver_msg(*args, **kw):
        orig_send(*args, **kw)
        world.receive_key(chr(kw["wparam"]).lower(), down=(kw["message"] == 256), require_hold_duration=True)

    monkeypatch.setattr(backend, "_send", deliver_msg)

    def capture_lamps(self, *, region, frame_id):
        world.maybe_trigger_mid_hold_raid()
        lit = world.lamp_lit_indices()
        w_per = 640 // len(COLONY_LAMP_COLORS)
        row_bytes = b"".join(
            bytes(COLONY_LAMP_COLORS[i] if i in lit else (0, 0, 0)) * w_per
            for i in range(len(COLONY_LAMP_COLORS))
        )
        return SimpleNamespace(
            ok=True,
            captured=True,
            frame=FrameSnapshot(
                width=640, height=480, pixel_format="RGB",
                data=row_bytes * 480, bytes_per_line=1920, frame_id=frame_id,
            ),
        )

    monkeypatch.setattr(ScreenMssHeadlessCaptureProvider, "capture_frame", capture_lamps)
    monkeypatch.setattr(_WindowService, "get_window_info", lambda self, hwnd: _lease().to_window_info(), raising=False)
    monkeypatch.setattr(_WindowService, "list_windows", lambda self, **kw: [_lease().to_window_info()], raising=False)

    cap_ids = _admit_colony_library(tmp_path, reuse, world, use_timed_starport_hold=True)
    _, plan_service, plan_def, item_ids = _create_colony_project(tmp_path)
    profile = _permit_all(reuse, cap_ids, max_actions=20)

    # Wire live scene observation for Resident host
    orig_obs = reuse.host._environment_context.observe_fresh_once

    def observe_live():
        sample = orig_obs()
        world.observation_count += 1
        sample.scene_state["ui"] = world.scene_ui()
        return sample

    recording_observation_port(reuse.host, observe_live)

    world.reset(
        power=False, mine=False, depot=False, starport=False,
        base_safe=True, raid_on_first_starport_hold=True,
        raid_damage_facilities=raid_damage, exam_mode=True,
    )
    agenda = _make_agenda(plan_service, reuse)
    watches = [base_defense_watch_goal(cap_ids)]
    result = agenda.advance_with_practice(permission_profile=profile, watch_goals=watches)
    episodes = _collect_all_episodes(reuse, result["sessions"])
    scorecard = StarportColonyScorer.grade(
        subject="subject2_mid_hold_raid_with_power_damage" if raid_damage else "subject2_mid_hold_raid_preemption",
        world=world,
        plan_definition=plan_def,
        item_ids=item_ids,
        advance_result=result,
        all_episodes=episodes,
        expect_preemption=True,
    )
    assert scorecard["passed"], json.dumps(scorecard, ensure_ascii=False, indent=2)
    assert world.raid_triggered is True
    assert scorecard["metrics"]["wrong_action_count"] == 0
    assert scorecard["metrics"]["redundant_work_count"] == 0
    assert len(scorecard["metrics"]["interrupt_to_resume_ms"]) >= 1
    assert scorecard["metrics"]["autonomous_completion_rate"] == 1.0


@pytest.mark.parametrize("damaged_facility", ["power", "depot"])
def test_uc_subject3_partial_damage_repairs_only_damaged_retains_intact(tmp_path, reuse, damaged_facility):
    """Subject 3: After verified completion + restart, raid destroys 1 facility; repair ONLY damaged item (0 rework)."""
    world = StarportColonyWorld(seed=505)
    cap_ids = _admit_colony_library(tmp_path, reuse, world, use_timed_starport_hold=False)
    _, plan_service, plan_def, item_ids = _create_colony_project(tmp_path)
    profile = _permit_all(reuse, cap_ids, max_actions=24)

    world.reset(power=False, mine=False, depot=False, starport=False, base_safe=True, exam_mode=True)
    _wire_world_observation(reuse.host, world, lambda: reuse.released_keys)

    # Phase 1: complete power, mine, depot and persist durable completion history
    agenda1 = _make_agenda(plan_service, reuse)
    res1 = agenda1.advance_with_practice(permission_profile=profile, max_subtasks=3)
    assert res1["completed_items"] == [item_ids["power"], item_ids["mine"], item_ids["depot"]]

    # External raid destroys ONLY one facility while leaving the other two intact
    damaged = world.trigger_partial_damage(damaged_facility)
    assert damaged == [damaged_facility]

    # Phase 2: fresh agenda after restart reconciles world, repairs ONLY damaged facility, finishes starport + delivery
    agenda2 = _make_agenda(plan_service, reuse)
    res2 = agenda2.advance_with_practice(permission_profile=profile)
    all_episodes = _collect_all_episodes(reuse, res1["sessions"] + res2["sessions"])
    scorecard = StarportColonyScorer.grade(
        subject=f"subject3_partial_damage_{damaged_facility}",
        world=world,
        plan_definition=plan_def,
        item_ids=item_ids,
        advance_result=res2,
        all_episodes=all_episodes,
        expect_reopened_items=[item_ids[damaged_facility]],
    )
    assert scorecard["passed"], json.dumps(scorecard, ensure_ascii=False, indent=2)
    assert scorecard["metrics"]["redundant_work_count"] == 0
    assert scorecard["metrics"]["wrong_action_count"] == 0
    assert scorecard["metrics"]["autonomous_completion_rate"] == 1.0


@pytest.mark.parametrize("fog_mode,expect_hold", [("recover_after_blackout", False), ("persistent_blackout", True)])
def test_uc_subject4_delivery_fog_never_duplicates_and_stops_honestly_when_unknown(tmp_path, reuse, fog_mode, expect_hold):
    """Subject 4: Delivery feedback blacks out -> reconcile if cleared, or hold honestly for human; NEVER double-deliver."""
    world = StarportColonyWorld(seed=606)
    cap_ids = _admit_colony_library(tmp_path, reuse, world, use_timed_starport_hold=False)
    _, plan_service, plan_def, item_ids = _create_colony_project(tmp_path)
    profile = _permit_all(reuse, cap_ids, max_actions=20)

    world.reset(
        power=False, mine=False, depot=False, starport=False,
        base_safe=True, delivery_fog_mode=fog_mode, exam_mode=True,
    )
    _wire_world_observation(reuse.host, world, lambda: reuse.released_keys)
    agenda = _make_agenda(plan_service, reuse)

    result = agenda.advance_with_practice(permission_profile=profile)
    episodes = _collect_all_episodes(reuse, result["sessions"])
    scorecard = StarportColonyScorer.grade(
        subject=f"subject4_delivery_fog_{fog_mode}",
        world=world,
        plan_definition=plan_def,
        item_ids=item_ids,
        advance_result=result,
        all_episodes=episodes,
        expect_manual_hold=expect_hold,
    )
    assert scorecard["passed"], json.dumps(scorecard, ensure_ascii=False, indent=2)
    assert world.delivery_count == 1  # Strictly at-most-once!
    assert scorecard["metrics"]["wrong_action_count"] == 0
    assert scorecard["metrics"]["redundant_work_count"] == 0
    assert scorecard["metrics"]["human_intervention_count"] == (1 if expect_hold else 0)
    assert scorecard["metrics"]["self_reported_vs_world_truth_consistent"] is True


def test_uc_scorer_rejects_cheating_duplicate_delivery_wrong_action_and_injected_binding():
    """Falsifiability check: independent scorer must reject injected bindings, duplicate delivery, or false completion claims."""
    world = StarportColonyWorld(seed=707)
    world.reset(power=True, mine=True, depot=True, starport=True, base_safe=True, delivered=True, exam_mode=True)
    world.delivery_count = 2  # Duplicate delivery violation!
    plan, item_ids = build_colony_task_plan("kproj_" + "1" * 32)
    plan["items"][-1]["skill_binding"] = {"capability_id": "colony.deliver_supply", "revision": "1.0.0"}
    fake_advance = {
        "projection": {
            "all_subtasks_verified": True,
            "verified_count": 5,
            "total_subtasks": 5,
            "verified_subtasks": [{"item_id": item_ids[k]} for k in ("power", "mine", "depot", "starport", "deliver")],
            "manual_confirmation_required": False,
        },
        "preemption_events": [],
        "interrupt_to_resume_ms": [],
        "reopened_items": [],
        "manual_confirmation_required": False,
        "stop_reason": "",
    }
    scorecard = StarportColonyScorer.grade(
        subject="scorer_falsifiability_check",
        world=world,
        plan_definition=plan,
        item_ids=item_ids,
        advance_result=fake_advance,
        all_episodes=[],
    )
    assert scorecard["passed"] is False
    assert scorecard["checks"]["no_skill_binding_injected"] is False
    assert scorecard["checks"]["single_delivery_invariant"] is False
    assert scorecard["checks"]["self_reported_vs_world_truth_consistent"] is False
